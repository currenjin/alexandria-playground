# Kafka Connect: 주문 변경을 별도 DB로 복제하기

주문 DB의 변경을 Debezium PostgreSQL source로 읽어 Kafka에 저장하고, Debezium JDBC sink로 별도 조회 DB에 반영한다. SQL 한 번이 WAL·source task·Kafka·sink task를 거치는 경로를 직접 확인하는 로컬 예제다. 단일 브로커·단일 worker를 사용하며 운영용 배포 구성은 아니다.

## 실행

필요한 도구는 Docker, `docker compose up --wait`를 지원하는 Compose, Python 3.9 이상, Make다. Python 외부 패키지나 호스트의 Java·PostgreSQL·Kafka 설치는 필요 없다.

```bash
cd poc-kafka-connect
make verify
make sink
```

`make verify`는 컨테이너를 시작하고 source·sink를 등록한 뒤 실제 통합 테스트를 실행한다. 최초 실행에서는 이미지를 내려받으므로 시간이 더 걸린다. 완료 후 조회 DB에는 다음 행 하나가 남는다.

```json
[[104, "DELIVERED", 12000]]
```

이 명령은 예제 테이블의 주문 `104`, `105`를 수정하고 worker를 재시작한다. 다른 프로젝트의 DB·컨테이너에는 접속하지 않는다. Compose 프로젝트 이름은 `alexandria-kafka-connect`이며 데이터는 프로젝트별 named volume에 보관한다.

## 구성과 역할

```mermaid
flowchart TD
    DB[(source-db: orders)] -->|WAL 기반 logical replication| ST
    subgraph Worker[connect: 하나의 worker JVM]
        SC[PostgreSQL source connector] -. task 설정 .-> ST[Debezium source task]
        ST --> CV[JSON converter + producer]
        JC[JDBC sink connector] -. task 설정 .-> SK[consumer + JDBC sink task]
    end
    CV --> K[Kafka: lab.public.orders]
    K --> SK
    SK -->|upsert / delete| VIEW[(sink-db: orders_projection)]
```

점선은 task 설정 관계, 실선은 데이터 이동이다. 실제 task 할당과 실행은 Connect가 조정한다. Connector와 task는 이 예제에서 같은 JVM에 있지만, worker와 브로커는 별도 컨테이너다.

| 구성 | 담당 | 확인 지점 |
|---|---|---|
| `source-db` | 원본 `public.orders`, WAL, publication·slot | `make source` |
| `orders-source` | snapshot 후 `pgoutput` 스트림 읽기 | REST의 source task 상태·오프셋 |
| `kafka` | 업무 토픽과 Connect 내부 토픽 저장 | `make events` |
| `orders-sink` | Kafka 이벤트를 조회 테이블에 반영 | REST의 sink task 상태·오프셋 |
| `sink-db` | `public.orders_projection` 저장 | `make sink` |

호스트에는 Connect REST의 `127.0.0.1:18083`만 연다. Kafka와 두 DB는 Compose 내부에서만 접근한다. 포트 충돌 시 `CONNECT_PORT=18084 make verify`처럼 지정하면 Compose와 Python 도구가 같은 값을 사용한다.

이미지는 Kafka `4.1.0`, Debezium Connect `3.3.2.Final`, PostgreSQL `17.6-alpine`의 multi-architecture manifest digest로 고정했다. 최신 버전 추천이 아니라 재현할 버전의 명시이며, 버전을 바꾸면 커넥터 설정과 테스트를 다시 확인한다.

## 먼저 자동으로 확인하는 흐름

| 검증 | 실제로 확인하는 결과 |
|---|---|
| 초기 snapshot | 첫 Kafka 이벤트의 `op=r`, 주문 `104`가 조회 DB에 존재 |
| Insert | `105`를 원본에 추가하면 조회 DB에도 추가 |
| Update | `104`를 `PAID`로 바꾸면 조회 DB도 변경 |
| Delete | 원본에서 `105`를 지우면 조회 DB에서도 삭제 |
| Sink pause/resume | source가 `SHIPPED` 변경의 정확한 DB transaction ID까지 체크포인트를 저장해도, 멈춘 sink의 행은 `PAID` 유지. Resume 후 `SHIPPED`로 변경 |
| Worker restart | source·sink 등록과 위치가 남고, 재시작 뒤 `DELIVERED` 변경도 반영. 최종 행은 기본 키 `104` 하나 |

시간을 고정해 기다리는 대신 REST와 실제 목적지 행을 조건이 맞을 때까지 조회한다. `RUNNING` 상태만 보고 복제 완료라고 판정하지 않는다. Sink pause 검사는 이전 변경의 늦은 offset flush를 새 변경의 진척으로 잘못 세지 않도록 해당 트랜잭션 ID를 대조한다.

```bash
make test      # Docker 없이 실행하는 계약 검사. 실제 pipeline 검사는 1개 skip
make verify    # 계약 검사 + 실제 Docker pipeline 검사, skip 없이 실행
```

## 직접 따라가기

컨테이너만 시작하고 작업을 따로 등록할 수도 있다.

```bash
make up
make register
make status
make source
```

열린 psql에서 다음 SQL을 실행한다. `\q`로 나와 `make sink`를 실행하면 복제 결과를 볼 수 있다. 전달은 비동기이므로 SQL 성공 직후 조회에서는 이전 상태가 보일 수 있다.

```sql
UPDATE public.orders SET status = 'PAID' WHERE id = 104;
INSERT INTO public.orders VALUES (105, 'CREATED', 5000);
DELETE FROM public.orders WHERE id = 105;
```

`make events`는 Kafka에서 **첫 이벤트 하나를 처음부터** 읽는다. 최신 이벤트나 전체 변경 이력 조회 명령이 아니며, 초기 snapshot의 `r`과 `schema`·`payload` 형태를 확인할 때 쓴다. `make positions`는 source의 DB 위치와 sink의 Kafka 위치를 나란히 출력한다.

전체 레코드를 직접 읽고 싶으면 Kafka 컨테이너의 CLI를 사용한다. 아래 명령은 종료할 때까지 기다리므로 확인 후 Ctrl+C로 끝낸다.

```bash
docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server kafka:9092 --topic lab.public.orders \
  --from-beginning --property print.key=true --property print.offset=true
```

## 설정을 읽는 순서

**플러그인 설치와 작업 등록은 별개다.** 사용한 Debezium 이미지에는 PostgreSQL source와 JDBC sink 플러그인이 포함되어 있다. `make register`는 `/connector-plugins`에서 두 클래스를 확인하고 JSON 설정을 REST `PUT /connectors/{name}/config`로 등록한다. 같은 명령을 다시 실행해도 같은 이름의 작업 설정을 갱신한다.

- [`init/source.sql`](init/source.sql)은 원본 테이블·초기 행, 읽기·replication 계정, `orders_publication`을 준비한다. `wal_level=logical`은 DB 시작 설정이다.
- [`connectors/source.json`](connectors/source.json)의 `publication.autocreate.mode=disabled`는 이미 준비한 publication을 쓰는 선택이다. `orders_slot`은 DB 쪽 객체이고, `lab`은 출력 토픽 이름의 prefix다.
- [`compose.yaml`](compose.yaml)의 JSON converter는 키·값에 schema를 포함한다. 문자열 JSON만 쓰는 producer와 같은 포맷이라고 가정하면 안 된다.
- [`connectors/sink.json`](connectors/sink.json)의 `collection.name.format=orders_projection`은 목적지 테이블을 정한다. 이 설정은 **Debezium JDBC sink**의 설정이며 다른 JDBC 커넥터의 `table.name.format`과 혼용하지 않는다.
- `primary.key.mode=record_key`, `primary.key.fields=id`, `insert.mode=upsert`는 같은 주문 키의 재전달을 현재 행 갱신으로 처리한다. `delete.enabled=true`는 삭제 반영을 활성화한다.
- 이 JDBC sink는 native Debezium envelope를 읽으므로 `ExtractNewRecordState` SMT를 추가하지 않았다. 다른 sink를 쓸 때는 지원 포맷을 따로 확인한다.
- `schema.evolution=basic`은 최초 이벤트에 맞춰 테이블을 만들기 위한 학습 편의 설정이다. 실제 서비스의 DDL migration 정책을 대신하지 않는다.

## 재개 위치와 보장 범위

DB slot의 WAL 보존, Connect source의 offset, Kafka 파티션 offset, sink consumer의 committed offset은 별개다. Worker 재시작 시 설정·상태·source 위치는 Kafka의 `_connect-configs`, `_connect-status`, `_connect-offsets`를 사용한다. Sink의 Kafka 읽기 위치는 별도의 consumer group에 저장된다.

이 예제는 at-least-once 복제다. 동일 기본 키에 동일 상태를 upsert하면 행이 추가되지 않지만, 포인트 적립·결제 같은 누적 효과의 exactly-once를 보장하지 않는다. 최신 행 하나가 있다는 결과만으로 메시지가 한 번만 전달됐다고 판단하지 않는다.

자동 검사는 정상 재시작과 후속 변경을 확인한다. 임의의 실패 지점에서 강제 종료, 전원 차단, 다중 worker 인계, WAL 만료·DB failover까지 검증한 것은 아니다. 단일 복제본, 평문 통신, 예제용 비밀번호이므로 공용 서버에 공개하지 않는다.

## 종료와 초기화

```bash
make down     # 이 예제의 컨테이너·네트워크 정리. named volume은 유지
make up       # 보관한 Kafka·DB 데이터로 다시 시작
make reset    # 이 예제의 컨테이너와 모든 named/anonymous volume 삭제
```

`make up`의 healthy는 인프라 준비 상태다. 보관된 connector의 복구는 비동기이므로 `make status`에서 connector와 task가 모두 RUNNING으로 돌아왔는지 확인한다.

`make reset`은 원본·조회 DB와 Kafka의 학습 데이터를 삭제한다. Docker 엔진 전체를 정리하는 명령은 사용하지 않는다. 문제가 생기면 먼저 `make status`에서 connector와 **각 task** 상태를 보고 `make logs`로 원인을 확인한다.

## 더 읽기

- [Kafka Wiki 14장: Connect](https://currenjin.github.io/wiki/kafka/#connect)
- [Kafka Wiki 15장: WAL·Debezium](https://currenjin.github.io/wiki/kafka/#wal-principle)
- [Debezium PostgreSQL 3.3.2.Final 공식 원문](https://github.com/debezium/debezium/blob/v3.3.2.Final/documentation/modules/ROOT/pages/connectors/postgresql.adoc)
- [Debezium JDBC sink 3.3.2.Final 공식 원문](https://github.com/debezium/debezium/blob/v3.3.2.Final/documentation/modules/ROOT/pages/connectors/jdbc.adoc)
- [검증 범위와 실제 결과](docs/verification.md)

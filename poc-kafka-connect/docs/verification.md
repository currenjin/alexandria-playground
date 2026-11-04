# 실행 검증

검증일: 2026-11-04. 이 기록은 실제 로컬 Docker 실행 결과이며 예상 출력을 만든 것이 아니다. 학습 예제의 정상 전달·pause·재시작을 확인한 범위와, 운영 보장의 범위를 구분한다.

## 사용한 구성

- Apache Kafka 4.1.0, KRaft 단일 브로커.
- Debezium Connect 3.3.2.Final, Kafka Connect runtime 4.1.0, worker JVM 하나.
- PostgreSQL source·sink 각각 17.6-alpine.
- 이미지는 `compose.yaml`에 multi-architecture manifest digest로 고정했다. 실제 실행은 linux/arm64였으며 amd64 이미지는 manifest 존재만 확인했다.

## 실제 실행 결과

```bash
docker compose config --quiet
make verify
python3 scripts/lab.py verify
```

Compose 구문 검사 성공. Kafka·source-db·sink-db·connect가 모두 healthy가 되었고, `make verify`는 **5 tests, 0 failures, 0 errors, 0 skips**로 통과했다. 같은 데이터를 유지한 재실행과 `make reset`으로 초기화한 뒤의 재실행도 통과했다.

별도 CLI 실행의 실제 반환값 중 주요 필드는 다음과 같다. Source·sink offset은 실행마다 달라지므로 고정된 정답으로 쓰지 않는다.

```json
{
  "result": "PASS",
  "checks": [
    "snapshot", "insert", "update", "delete",
    "sink_pause_resume", "worker_restart"
  ],
  "rows": [[104, "DELIVERED", 12000]],
  "snapshot_operation": "r"
}
```

두 작업 모두 connector와 task 0의 `RUNNING`을 확인했다. Source 위치에는 PostgreSQL LSN·transaction ID가, sink 위치에는 토픽·파티션·Kafka offset이 들어 있음을 실제 REST 응답으로 확인했다. 두 위치의 숫자를 동일한 의미로 비교하지 않는다.

추가로 `make down` → `make up` 후 재등록 없이 두 connector·task가 RUNNING으로 돌아오고, 조회 행과 두 offset이 유지되는지 확인했다. Worker REST가 healthy가 된 직후에는 connector가 잠시 UNASSIGNED일 수 있으므로 최종 상태까지 기다렸다. Kafka CLI의 `print.key`·`print.offset` 출력에서 첫 snapshot 레코드도 직접 확인했다. 실행한 호스트 Python은 3.9.6이다.

## 검사 설계와 RED

1. CLI 구현 전 계약·통합 검사 4개가 모두 실패했다. 구현 후 실제 worker를 통해 통과했다.
2. Sink 일시정지 검사의 source 진척을 단순한 offset 변화로만 판단하면 이전 변경의 늦은 flush를 잘못 세는 틈이 있어, 정확한 DB transaction ID를 대조하도록 보강했다. 해당 판별 함수가 없는 상태의 RED를 확인한 뒤 과거 transaction·빈 위치·현재 transaction을 검사했다.
3. 누락된 플러그인은 connector 쓰기 전에 거절하는지, connector만 RUNNING이고 task가 FAILED인 경우 실패로 보고하는지 실제 loopback HTTP 서버로 오류를 주입해 검사했다. 이는 드문 API 오류에 대한 계약 검사이고, 정상 복제 검사는 실제 Kafka·두 DB·Connect를 사용한다.
4. 통합 검사는 테스트용 행 104·105를 사용하고, 고정 sleep 후 성공을 가정하지 않는다. 실제 목적지 행과 source 체크포인트의 조건을 기다린다.

## 확인하지 않은 보장

- Worker 재시작은 정상 종료·재시작이다. 임의의 commit 직전 강제 종료나 전원 차단을 재현한 시험은 아니다.
- 현재 행을 upsert하는 복제다. 누적 업무 효과의 exactly-once나 레코드가 한 번만 전달되었다는 보장은 검사하지 않는다.
- 다중 worker 배분·브로커 복제 장애·WAL 만료·DB failover·운영 TLS/인증·성능 부하·대규모 스키마 변경은 범위 밖이다.
- 예제 비밀번호와 단일 복제본은 로컬 학습용이다. 목적지 자동 DDL 생성은 운영 migration 권고가 아니다.

## 독립 검토와 종료

독립 읽기 전용 코드 검토는 기준 `66c8ee1`에 대한 staged 변경 13개 경로 전체를 읽고 PASS로 판정했다. 보안·논리 차단 지적은 없었고, reviewer는 테스트 실행을 재현하지 않고 제공된 실제 실행 기록을 읽은 범위다. 정상 등록과 일시적으로 빈 task 목록의 계약 검사를 추가하는 제안은 비차단 보강 후보로 남겼다. 정상 등록·task 준비 완료 자체는 실제 통합 검사에서 기다리고 확인한다.

검토 이후 변경은 이 검증 기록과 README의 비동기 복구 안내, 계획 상태 정리다. 실행 코드·Compose·커넥터 설정·테스트는 변경하지 않았다. 테스트 컨테이너·프로젝트 볼륨은 `make reset`으로 정리했으며, 저장소의 `make verify`로 다시 시작할 수 있다.

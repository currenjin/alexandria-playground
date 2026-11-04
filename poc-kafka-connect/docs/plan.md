# Kafka Connect 예제 범위

`poc-kafka-connect`는 PostgreSQL 주문 변경을 Kafka Connect의 Debezium source와 JDBC sink로 별도 PostgreSQL에 반영한다. 기존 프로젝트의 코드나 인프라는 변경하지 않는다.

## 완료 기준

- [x] 별도 Compose 프로젝트와 내부 네트워크에서 Kafka 4.1.0, Debezium 3.3.2.Final worker, PostgreSQL 17.6 source/sink 실행.
- [x] 브로커·DB 포트는 호스트에 공개하지 않고 Connect REST만 loopback으로 공개.
- [x] Source는 준비한 publication·replication 계정·pgoutput을 사용한다. Sink는 record_key 기반 upsert·delete와 native Debezium envelope를 사용한다.
- [x] 신규 초기 snapshot, insert, update, delete, sink pause/resume, worker restart 후 후속 변경을 실제 SQL·REST·Kafka 레코드로 검증.
- [x] 구성 확인과 실패 상태의 단위/계약 검사를 RED부터 실행.
- [x] 실행·관측·정리 명령, 역할도와 보장 한계를 한국어 README에 설명하고 루트 프로젝트 목록에 연결.
- [x] 독립 검토와 최종 실행 결과 기록. 커밋·원격 파일은 게시 후 별도로 확인한다.

환경을 단순화하기 위해 source·sink를 같은 distributed worker JVM에 등록한다. 목적지는 검색 엔진 대신 별도 PostgreSQL을 사용해 SQL로 결과를 확인한다. 자동 schema evolution은 학습 편의 기능이며 운영 migration 정책이 아니다.

## 검증한 1차 자료

- Debezium 3.3.2.Final PostgreSQL connector: <https://github.com/debezium/debezium/blob/v3.3.2.Final/documentation/modules/ROOT/pages/connectors/postgresql.adoc>
- Debezium 3.3.2.Final JDBC sink: native envelope, record_key, upsert·delete, `collection.name.format`. <https://github.com/debezium/debezium/blob/v3.3.2.Final/documentation/modules/ROOT/pages/connectors/jdbc.adoc>
- 공식 컨테이너 소스에서 PostgreSQL·JDBC 플러그인 포함 확인: <https://github.com/debezium/container-images/blob/main/connect/3.3/Dockerfile>. `main`은 이동 문서이며 실제 실행은 정확한 3.3.2.Final 이미지로 고정한다.
- 이미지 manifest에서 세 이미지의 linux/arm64·linux/amd64 제공 확인. Debezium 이미지의 Kafka runtime 4.1.0과 Apache Kafka 이미지의 appuser 소유 데이터 디렉터리는 실제 컨테이너로 조회했다.

이 예제는 단일 브로커·단일 worker의 로컬 학습용이다. end-to-end exactly-once나 운영 보안 구성을 제공하지 않는다.

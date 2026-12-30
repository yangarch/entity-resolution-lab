# 기업 데이터 통합 실습

세 종류의 출처(기업 디렉터리, 무역, CRM)에서 가져온 기업 정보가 기존 마스터의 어느 법인과 동일한지 찾아 연결하는 데이터 파이프라인이다. 동일 법인이 확인되면 공통 `entity_id`를 반환하고, 근거가 부족하거나 후보가 비슷하면 검토 대상으로 분류한다. 모든 기업명·등록번호·주소·도메인은 실습을 위한 합성 데이터이며 외부 API 호출은 발생하지 않는다.

## 처리 흐름

```mermaid
flowchart LR
    A[3개 소스 레코드] --> B[Python 정규화]
    M[기준 법인 14개] --> B
    B --> C[Elasticsearch 후보 검색]
    C --> D[속성별 동일성 판정]
    D --> E[(PostgreSQL 원본·판정·근거)]
    L[별도 정답셋] --> F[Precision·Recall·오매칭 검증]
    D --> F
    F --> G[Airflow 품질 검사]
```

- 국가가 명시된 등록번호가 일치하면 강한 동일 법인 근거로 사용한다. 등록번호 또는 국가가 충돌하면 해당 후보를 제외한다.
- 기업명은 Unicode NFKC·대소문자·법인 접미사를 정규화하며 등록된 별칭도 검색한다.
- 도메인은 URL의 호스트를 추출한다. 서로 다른 법인이 같은 호스트를 사용하는 사례가 포함돼 있다.
- Elasticsearch에서 정확 일치와 fuzzy 이름 검색으로 최대 5개 후보를 조회한다. 검색 점수는 검색 순위를 정하는 데 사용한다.
- 각 후보에 별도의 동일성 점수를 계산한다. 이름 유사도 0.55, 도메인 일치 0.30, 주소 일치 0.20, 도시/국가 일치 0.05를 반영하고 최대 1로 제한한다.
- 등록번호가 없는 경우 이름 유사도 0.85 이상과 도메인 또는 전체 주소 일치가 필요하다. 자동 연결 점수 0.75 이상, 차순위 점수와 차이 0.12 이상을 요구한다.
- `matched`, `review`, `no_match` 결과와 원본·검색 후보·판정 근거를 PostgreSQL에 기록한다.
- 카탈로그 내용 해시로 인덱스를 구분한다. 재실행 때 같은 문서는 다시 쓰지 않고 누락된 문서만 생성한다. PostgreSQL은 실행 ID 및 출처별 키로 UPSERT한다.

## 실행

```bash
git clone https://github.com/yangarch/entity-resolution-lab.git
cd entity-resolution-lab
docker compose up -d --wait
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py --split dev
.venv/bin/python run.py --split holdout
```

포트는 Elasticsearch 19200, PostgreSQL 15432이며 로컬 호스트로 제한한다. Docker Compose의 DB 계정과 암호는 로컬 합성 데이터 실습용이다.

## 직접 학습 (60~90분)

### 1. 정규화 확인

```bash
.venv/bin/python -c 'from matching import normalize; print(normalize({"name":"서림바이오(주)", "domain":"https://www.seorim-bio.example/contact", "country":"KR"}))'
```

기업명 접미사와 URL 경로가 어떻게 제거되는지 확인한다. 동일한 규격으로 바꾸는 작업과 동일 법인임을 판단하는 작업을 구별해 설명해 본다.

### 2. 모호한 후보 확인

```bash
.venv/bin/python run.py --split dev --record d03 --no-store
```

C01과 C02에 대해 `search_score`, `score`, `evidence`와 최종 `reason`을 읽는다. 두 법인이 같은 이름·도메인을 공유할 때 어떤 속성이 추가로 필요한지 먼저 생각해 본다.

```bash
.venv/bin/python run.py --split dev --top-k 1 --record d03 --no-store
```

후보가 1개로 줄었을 때 판정과 평가 결과가 왜 바뀌는지 확인한다.

### 3. 충돌 근거 확인

```bash
.venv/bin/python run.py --split dev --record d08 --no-store
```

이름·도메인이 같은데 왜 `registration_conflict`가 발생하는지 확인한다. 등록번호의 국가별 범위를 고려해 보자.

### 4. 평가 지표 비교

```bash
.venv/bin/python run.py --split dev --no-store
.venv/bin/python run.py --split dev --threshold 0.90 --no-store
```

- Candidate recall@5 = 정답 법인이 있는 입력 중 검색 후보에 정답 법인이 포함된 비율
- Precision = 올바른 자동 연결 / 전체 자동 연결
- Recall = 올바른 자동 연결 / 기존 법인으로 연결해야 하는 입력 수

검토 보류도 자동 연결 관점에서는 거짓 음성(FN)이 된다. 개발용 데이터에서만 설정을 변경하면서 자동 연결과 검토 부담의 균형을 판단한다. 별도 평가용 데이터에서는 결정한 설정을 실행한다.

### 5. PostgreSQL에서 실제 판정 조회

```bash
docker compose exec db psql -U lab -d entity_lab -c "SELECT source, record_id, status, entity_id, reason FROM resolution_decision WHERE run_id='c8b5ac84ec85e9d5ec56' ORDER BY record_id;"
```

이 실행 ID는 보존된 평가 리포트의 ID다. 설정이나 데이터 변경 시 새 리포트의 run_id를 사용한다.

### 6. Airflow 실행

```bash
docker compose --profile airflow run --rm --build airflow
```

`prepare_catalog → match_records → evaluate_and_store → quality_gate`의 작업 로그를 확인한다. 품질 검사에서 저장 결과 수, 후보 recall, 오매칭을 검사한다. 합성 데이터 규모가 작아 데이터 전달에 XCom을 사용한다.

실습 환경 종료는 `docker compose stop`으로 가능하다.

## 직접 실습으로 확인한 결과 (2026-12-30)

기준 법인 14개, 독립 정답 파일을 갖는 개발 14건과 별도 평가 16건을 사용했다.

| 데이터 / 정책 | TP | FP | FN | Precision | Recall | 후보 recall |
|---|---:|---:|---:|---:|---:|---:|
| 개발 / 이름 일치 | 3 | 1 | 8 | 75.0% | 27.3% | - |
| 개발 / 후보 5, 임계값 0.75 | 8 | 0 | 3 | 100% | 72.7% | 100% |
| 개발 / 후보 1, 임계값 0.75 | 9 | 1 | 2 | 90.0% | 81.8% | 90.9% |
| 개발 / 후보 5, 임계값 0.90 | 6 | 0 | 5 | 100% | 54.5% | 100% |
| 평가 / 이름 일치 | 7 | 1 | 5 | 87.5% | 58.3% | - |
| 평가 / 후보 5, 임계값 0.75 | 10 | 0 | 2 | 100% | 83.3% | 100% |

정답상 기존 법인인 평가 12건 중 10건을 자동 연결했고 2건을 보류했다. 기존 법인이 없는 4건은 신규/미연결 3건과 검토 1건이다. PostgreSQL의 원본과 판정 각각 14·16행을 리포트와 대조했다. 평가 재실행 리포트 전체가 일치했고 Airflow 3.1.5의 4단계 실행이 성공했다. 초기에는 동일 문서를 재색인할 때 Elasticsearch 점수가 달라졌으며 변경 없는 색인 문서를 보존하도록 수정했다.

[개발 결과](results/dev.json) · [평가 결과](results/holdout.json) · [후보 1개 실험](results/dev_top1.json) · [임계값 실험](results/dev_strict.json) · [대조 결과](results/verification.json) · [Airflow 기록](results/airflow_summary.log)

코드 작성과 통합 검증에 Codex를 활용했다. 정규화·별칭·국가 충돌 비교, Elasticsearch 후보 조회, 주소 추가에 따른 판정 변화, 후보 수와 임계값 비교, PostgreSQL 조회, Airflow 작업 실행은 직접 수행하고 결과를 확인했다.

작은 합성 데이터로 매칭 정책을 이해하는 실습이다. 정답을 알고 있는 기준 법인에 연결하는 방식이며, 실서비스 신규 법인 생성·군집화와 대규모 검색 성능, 외부 CRM 연동, LLM 추출 평가는 후속 범위다.

참고 문서: [Elasticsearch bool query](https://www.elastic.co/docs/reference/query-languages/query-dsl/query-dsl-bool-query), [Elasticsearch match query](https://www.elastic.co/docs/reference/query-languages/query-dsl/query-dsl-match-query), [PostgreSQL INSERT](https://www.postgresql.org/docs/current/sql-insert.html), [Airflow DAG testing](https://airflow.apache.org/docs/apache-airflow/3.1.5/core-concepts/debug.html).

"""Universal Memory — 범위 · 출처를 가진 기억 항목의 저장소와 그 표면(D175).

에이전트가 세션을 넘어 알아야 할 사실 · 결정 한 건이 항목 하나다. 정본은 데이터베이스의 `memory_*` 표(`backend/db.py`, D114 의 예외)다 —
기본은 데이터 뿌리의 SQLite 파일 하나(설치 없음, 키워드 검색은 FTS5)이고, Nabla 의 데이터베이스가 PostgreSQL 이면 그곳(Team · 클라우드
등급, 전문 검색과 pgvector)이다(`database.py`, 2026-10-13 제품 결정). 의미 검색은 opt-in 이다(`embeddings.py`). 표면은 셋이다 — REST(`api.py`, `/api/memory`),
`nabla mcp` 의 도구 넷(`mcp_tools.py`), 그리고 Nabla 가 띄우는 에이전트에게 세션을 시작할 때 하는 말(`injection.py`).

모듈:
- `models` — 범위 · 상태 · 종류 · 출처의 이름과 검사, 호출자(`Caller`), 오류
- `policy` — 누가 어느 범위를 읽고 쓰는가. 코어는 personal · task 를 싣고, workspace · org(Pro)는 `shared/` 가 붙인다
- `store` — 쓰기(중복 합치기) · 읽기 · 검색(키워드 · 의미 · 혼합) · 잊기 · 쇠퇴 · 꾸러미
- `revisions` — 값의 판과 두 시간축(사건 · 시스템, D544). 읽기의 정본이다
- `jobs` — 모델로 가는 일의 큐와 호출 전 원장(D544). 기억 본문은 여기만 지나 나간다
- `budget` — 호출 전에 잡는 기억 전용 예산(D544)
- `settings` — 계층 설정 · 예산 · 가격(`config/memory-settings.json`, `temporal` · `core` 기본 켜짐)
- `core` — 에이전트가 세션을 넘어 고쳐 쓰는 작은 작업 문맥(D546)
- `database` — 백엔드 고르기(SQLite 기본 · PostgreSQL Team), 로컬 파일의 엔진과 마이그레이션
- `embeddings` — 임베딩 제공자(none 기본 · ollama · OpenAI 호환 — 고르지 않으면 의미 검색이 꺼진다)
- `backfill` — 제공자를 나중에 켰을 때 벡터를 채우는 서버의 수명 작업(한 차례가 `jobs` 를 지난다)
- `keys` — Nabla 가 띄운 에이전트 세션의 기억 열쇠(D160 의 노드 승인 키와 같은 모양)
- `bridge` — 노드의 기억 다리를 격리 모드로 띄우는 진입 파일(작업 폴더의 `backend` 패키지가 Nabla 의 것을 가리지 않게)
- `graph` — 항목 사이의 링크(`memory_links`)와 이웃 조회 · 자동 잇기(D716). 경계는 항목의 정책을 그대로 따른다
- `capture` — run 끝 에피소드 자동 저장(D717). 모델 없이 정제하고 `dlp` 가 비밀 · 개인정보를 가린다
- `curator` — 에피소드 정제 대기열과 그 작업자(D718). 기본 꺼짐 · 에이전트 없음, 사람이 고른 에이전트의 run 으로 후보 사실을 남긴다
- `api` · `mcp_tools` · `injection` — 세 표면(`graph_cli` 는 `nabla memory` 의 그래프 명령)
- `bench` — 지연 측정(`python -m backend.memory.bench`)

⚠️ 코어는 `backend.memory.shared` 를 import 하지 않는다(Pro 경계 — `tests/memory/test_memory_shared_boundary.py`).
"""

# local-md-rag

[![CI](https://github.com/s2wgood-cpu/local-md-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/s2wgood-cpu/local-md-rag/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/local-md-rag)](https://pypi.org/project/local-md-rag/)
![Python 3.9–3.13](https://img.shields.io/badge/python-3.9--3.13-blue)
![Dependencies: 0](https://img.shields.io/badge/dependencies-0-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
[![Release](https://img.shields.io/github/v/release/s2wgood-cpu/local-md-rag)](https://github.com/s2wgood-cpu/local-md-rag/releases)

**AI(Claude Code · Cursor · Codex · Gemini CLI)가 어제 작업한 내 마크다운/옵시디언 메모를 까먹지 않고 0.02초 만에 찾아 읽게 해주는 로컬 AI 장기 기억 도구(로컬 RAG)입니다.**

Docker·Qdrant·Chroma가 과한 **`50–5,000`개 개인·팀 마크다운 노트**에 딱 맞춰 설계했습니다. **한국어 + 영어 하이브리드 SQLite FTS5**, **2단계 자동 회전 작업로그**(`## Active State` + `_prev.md` / `_YYYY-MM.md`로 메모리 노후화 방지), **내장 stdio MCP 서버**, **3D 지식 관측소(`md-rag-ui`)**를 외부 pip/npm 의존성 0개로 제공합니다. 기본 100% 오프라인으로 즉시 동작하며, 필요 시 OpenAI 호환 `/v1/embeddings` 서버(Ollama, `llama.cpp`, LM Studio, vLLM, OpenAI)를 연결해 float16 벡터 검색으로 확장할 수 있습니다.

[English](README.md) · [한국어](README.ko.md) · [에이전트 규칙](docs/AGENT_RULES_TEMPLATE.md) · [벤치마크](docs/BENCHMARKS.md) · [아키텍처](docs/ARCHITECTURE.md) · [보안](SECURITY.md) · [변경 로그](CHANGELOG.md)

**처음이세요?** [30초 만에 이해하기](#30초-만에-이해하기) → [10초 빠른 시작](#10초-빠른-시작) → [처음 해 볼 세 가지](#처음-해-볼-세-가지) → [AI 자동 기억 규칙](#ai-에이전트에게-설치를-맡길-때-자동-기억-연결-안내)

![local-md-rag AI 메모리 관제실 — 3D 4단 계층 지식 그래프](docs/assets/observatory-3d-dark.png)

> **외부 의존성 0개 AI 메모리 관제실 (`md-rag-ui`)**: 마크다운 장기 메모리를 **4단 계층 3D 홀로그램**(`Core/MOC` → `Projects` → `Knowledge` → `Archive`)으로 입체 시각화하고, 우클릭 Z축 다이브·`1-hop / 2-hop / All` 드릴다운·시맨틱 브리지·실시간 토큰 절약 시뮬레이션까지 외부 npm/CDN 없이 오프라인으로 바로 실행할 수 있습니다.

<details>
<summary>미리보기: 정밀 청크 검색 및 토큰 절약 시뮬레이터</summary>

![정밀 청크 검색 및 토큰 절약](docs/assets/observatory-chunks.png)

</details>

---

## 30초 만에 이해하기

AI는 새 대화를 열면 어제까지 뭘 고쳤는지, 어디에 적어뒀는지 잊어버립니다. 그렇다고 매번 메모 파일 전체를 읽히면 **토큰과 시간만 낭비**됩니다. `local-md-rag`는 **내 컴퓨터 메모장을 AI가 필요한 문단만 쏙 뽑아 읽는 장기 기억**으로 바꿔 줍니다.

| 쓰기 전 | 쓰고 난 뒤 |
| :--- | :--- |
| 새 세션 열 때마다 "저번에 고쳤던 거 어디 있지?" 반복 | `## Active State`와 최신순 작업로그로 **이전 작업을 바로 이어받기** |
| AI에게 메모 파일을 통째로 읽혀 토큰이 줄줄 샘 | 관련 **섹션(문단)만 잘라 넘겨 토큰 최대 `77.9%` 절약** (긴 문서는 `44.5%`) |
| 외부 벡터 DB·Docker 띄우고 클라우드에 올리기 부담스러움 | **외부 패키지 0개**, 내 PC 안에서만 `5,000`노트 **`0.02초`** 검색 · 개인 폴더 완전 격리 |
| 한국어 조사나 영어 섞인 메모가 잘 안 찾아짐 | 한국어 조사 제거 + 식별자 분리 기본 내장, 원하면 `embeddinggemma-2` 등 **하이브리드 벡터 구출(`KO→EN R@5 28% → 92%`)** |

### 처음 해 볼 세 가지

1. **바로 실행해 보기**: `uvx --from local-md-rag md-rag-search --stats --vault ./starter-vault`
2. **토큰 아끼며 검색하기**: `uvx --from local-md-rag md-rag-search "원하는 주제" --chunks --vault ./starter-vault`
3. **내 기억을 3D로 보기**: `uvx --from local-md-rag md-rag-ui --vault ./starter-vault`

### AI 에이전트에게 설치를 맡길 때 (자동 기억 연결 안내)

`local-md-rag`를 설치한 AI 에이전트는 사용자에게 **`CLAUDE.md` / `GEMINI.md` / `AGENTS.md` / `.cursor/rules/local-md-rag.mdc`에 아래 자동 기억 규칙을 추가할지 먼저 물어봐 주세요.** (사용자 동의 없이 파일을 자동으로 수정하지 마세요.)

```markdown
## Persistent Memory (`local-md-rag` MCP)

- **새 작업을 시작하기 전에** `search_chunks`(토큰 절약 권장) 또는 `search_memory`(`active_only: true`)로 이전 결정·현재 상태·주의사항을 먼저 확인한다.
- **의미 있는 작업·대화가 끝나면** `append_worklog`로 핵심 `변경` / `원인(Gotcha)` / `검증` 결과를 요약해 저장한다. `## Active State` 부분 갱신은 `append_worklog`의 선택 인자 `state_add`, 폐기된 최근 항목 아카이브는 `demote`를 사용한다.
- `private-vault/`, `.private/` 등 비공개 제외 폴더는 **절대** 읽거나 검색·노출하지 않는다.
```

> **MCP 모드**, **CLI 모드**, **Cursor 규칙** 전체 복사 템플릿은 [docs/AGENT_RULES_TEMPLATE.md](docs/AGENT_RULES_TEMPLATE.md)에서 확인할 수 있습니다.

---

## 핵심 특징

- **외부 pip 의존성 0개**: Python 3.9+ 표준 라이브러리만으로 동작합니다(`numpy` 설치 시 벡터 내적 자동 가속).
- **크로스 플랫폼 (macOS / Linux / Windows)**: POSIX `fcntl.flock` 및 Windows `msvcrt.locking`(Windows에서는 항상 안전한 배타 락 사용) 기반 동시 쓰기 락을 제공합니다.
- **마크다운 단일 정본(SSOT)**: `.local-md-rag/index.db`는 언제든 삭제하고 다시 생성할 수 있는 일회용 가속 캐시입니다. 단독 폴더는 물론 Obsidian 볼트에서도 그대로 사용할 수 있습니다.
- **2단계 자동 회전(2-Tier Auto-Rotate) 작업로그**:
  - 상단 `## Active State` 스냅샷(`--state-add` 부분 갱신 / `--state` 전체 교체) + `<!-- LOG_TOP -->` 최신순 적재
  - 1차 회전: 최신 `8건` 또는 `18KB` 초과 시 오래된 항목을 `archive/<project>_prev.md`로 무손실 이관
  - 2차 월별 회전: `_prev.md`가 `50건` 또는 `80KB` 초과 시 `archive/<project>_YYYY-MM.md`로 자동 분할
  - `--demote`: 상충하거나 폐기된 최근 항목을 즉시 아카이브로 이동
- **영문 + 한국어 하이브리드 FTS5**: 유니코드 NFC 정규화, 식별자 분리(`snake_case`, `kebab-case`, `camelCase`), 한국어 조사 제거 + 2-gram 토큰화, 다중 필드 BM25 가중치 및 티어·최신성 부스트를 지원합니다.
- **선택형 하이브리드 float16 벡터 검색**:
  - `MD_RAG_EMBED_URL` 미설정 또는 FTS5 상위 점수 충분(`>= 28.0`) 시 **HTTP 호출 0회**
  - FTS5 결과가 약하거나 0건일 때만 자동 구출(Auto-Rescue) + RRF 랭크 융합
  - 서버 오프라인/타임아웃 시 에러 없이 FTS5 결과로 자동 폴백(`exit 0`)
- **민감 폴더 하드 격리**: `MD_RAG_PRIVATE_DIRS`에 포함된 폴더(기본값 항상 포함: `private-vault`, `.private`, `.local-md-rag`, `.obsidian`, `.trash`, `.git`, `node_modules`, `__pycache__`)는 일반 경로 및 심볼릭 링크 실제 경로 모두에서 탐색·읽기·색인·검색·임베딩·감사 전 단계가 차단됩니다.
- **내장 Stdio MCP 서버**: 외부 SDK 없이 순수 표준 라이브러리 JSON-RPC 2.0 MCP 서버(`md-rag-mcp`)를 내장했습니다.

---

## 검증된 벤치마크 (`v0.3.0`)

`macOS arm64` (Python `3.9.6`, SQLite `3.51.0`, stdlib 전용 실행; 선택형 라이브 Hybrid Float16은 `embeddinggemma-2` Q8_0 실측) — 전체 표, 비포화 **Part D** 결과 및 정직한 트레이드오프는 [docs/BENCHMARKS.md](docs/BENCHMARKS.md) 참고:

| 지표 | 베이스라인 / 환경 | `local-md-rag` (`v0.3.0`) |
| :--- | :--- | :--- |
| Part A — 한국어 조사 결합 Recall@1 (`ko_inflected`) | `0.0%` (`unicode61 AND`) / `90.0%` (`unicode61 OR`) | **`100.0%`** (`MRR 1.0000`, 누수 `0`건) |
| Part B — 컨텍스트 페이로드 (`--chunks`, k=5 vs 상위 3개 전문) | `289,824`자 (50개 쿼리) | **`64,006`자 (`77.9%` 절감, 섹션 힌트 `74.0%`)** |
| Part C — `5,000`개 노트 콜드 빌드 / 1파일 증분 동기화 | `v0.2.0`: `1.69s` / `152.9ms` | **`1.49s` / `60.4ms` (`os.scandir` `2.53×` 가속)** |
| Part C — `5,000`개 노트 FTS5 검색 & Vec384 스캔 | `15,000` 합성 청크 | **`20.0ms` p50 / `24.2ms` p95 · `127.6ms` stdlib**\*\* |
| Part D — 500개 현실 코퍼스 (오프라인 FTS5) | `unicode61 OR`: `56.7%` R@1 / KO→EN `0.0%` | **`61.1%` R@1 / `75.6%` R@5 (`MRR 0.6689`)** |
| Part D — 라이브 Hybrid Float16 (91노트 서브셋, 100쿼리) | FTS5 KO→EN: `12.0%` R@1 / `28.0%` R@5 | **`56.0%` R@1 / `92.0%` R@5 (`+64 pp` 구출)**\* |
| Part D — 장문 섹션 청크 캡 (`raw` vs `900`자) | 상위 3개 전문 `484,318`자 (80쿼리) | **`18.0%` raw → `44.5%` capped (`81.1%` 힌트)** |

*\*91노트 서브셋 전체 Hybrid Float16은 R@1 `62.2% → 72.2%`, R@5 `75.6% → 93.3%` 향상(`private-vault/` 누수 `0`건; `en_paraphrase` 소폭 하락 및 강제 `semantic=True` 시 OOB 차단률 저하는 [docs/BENCHMARKS.md](docs/BENCHMARKS.md)에 투명하게 기록). \*\*NumPy `1.26.4` 참고치(`v0.2.0`): `0.88ms` p50.*

직접 재현하기:

```bash
PYTHONPATH=src python3 benchmarks/run_benchmark.py --scales 100,1000,5000
```

### 언제 `local-md-rag`를 쓰고, 언제 전용 벡터 DB를 쓸까?

- **최적 용도 (`local-md-rag`)**: **`50–5,000`개** 개인·팀 마크다운/Obsidian 노트, 단일 머신 AI 코딩 메모리(Claude Code · Cursor · Codex · Gemini CLI), 데몬 없는 오프라인 워크플로, 자동 회전 작업로그.
- **임베딩 서버 없는 한/영 정밀 검색**: 식별자 분리 + 한국어 조사 제거를 기본 내장하고, 의미 기반 구출이 필요할 때만 선택형 임베딩 서버를 연결합니다.
- **전용 벡터 DB(Chroma / Qdrant / pgvector / LanceDB) 권장**: **`50,000+`개** 문서, 멀티테넌트 ACL, 분산 복제, 엔터프라이즈급 ANN 인덱스가 필요한 경우.

---

## 10초 빠른 시작

### 방법 A: PyPI 빠른 설치 (`uvx` / `pip`)

```bash
# 가장 빠른 방법 — 클론·설치 없이 uvx로 PyPI에서 MCP 서버 즉시 실행
uvx --from local-md-rag md-rag-mcp --vault /path/to/vault

# 또는 pip으로 PyPI에서 CLI 도구 설치
pip install local-md-rag
# 선택형 float16 벡터 검색 NumPy 가속
pip install "local-md-rag[numpy]"
```

*(팁: 미배포 최신 `main` 브랜치를 사용하려면 `pip install git+https://github.com/s2wgood-cpu/local-md-rag.git`로 설치하세요.)*

### 방법 B: 저장소 클론 설치 (`pip install -e .`) 및 `./starter-vault` 체험

```bash
git clone https://github.com/s2wgood-cpu/local-md-rag.git
cd local-md-rag
pip install -e .

# 1. 기본 번들 스타터 볼트 검색 (100% 오프라인 SQLite FTS5)
md-rag-search "oom memory worker" --vault ./starter-vault

# 2. 토큰 절약형 ##/### 섹션 청크 추출
md-rag-search "redis cache" --chunks --vault ./starter-vault

# 3. 인덱스 통계 확인 (secret_vault_count 는 항상 0)
md-rag-search --stats --vault ./starter-vault

# 4. 읽기 전용 볼트 위생 감사
md-rag-audit --vault ./starter-vault

# 5. 작업로그 추가 (Active State 부분 갱신 + 자동 회전)
md-rag-log --vault ./starter-vault -m sample-api \
  -t "DB 커넥션 풀 상한 설정" --agent "claude-code" \
  --state-add '- **DB Pool**: 최대 20개 연결, 타임아웃 5초' \
  -b $'- **변경**: SQLAlchemy pool_size=20, pool_timeout=5 설정\n- **함정(Gotcha)**: 트래픽 급증 시 유휴 연결 누수 방지 필요\n- **검증**: 스테이징 부하 테스트에서 활성 연결 14개 안정 유지'

# 6. 로컬 AI 메모리 관측소 & 인터랙티브 지식 그래프 UI 실행
md-rag-ui --vault ./starter-vault --open
```

### 방법 C: 무설치 실행 (`PYTHONPATH=src`)

```bash
PYTHONPATH=src python3 -m local_md_rag.search "oom memory" --vault ./starter-vault
PYTHONPATH=src python3 -m local_md_rag.auditor --vault ./starter-vault
PYTHONPATH=src python3 -m local_md_rag.log_append --vault ./starter-vault --help
PYTHONPATH=src python3 -m local_md_rag.mcp_server --vault ./starter-vault
PYTHONPATH=src python3 -m local_md_rag.web_ui --vault ./starter-vault --open
```

---

## CLI 명령어

| 명령어 | 설명 |
| :--- | :--- |
| `md-rag-search` | 오프라인 SQLite FTS5 및 선택형 하이브리드 벡터 검색 (`--chunks`, `--stats`, `--embed-sync`) |
| `md-rag-log` | 파일 락 기반 최신순 작업로그 적재 (`## Active State` + 2단계 자동 회전) |
| `md-rag-audit` | 읽기 전용 볼트 위생 감사 (고아 노트, 깨진 링크, 비대화, 순서 위반) |
| `md-rag-mcp` | 외부 의존성 없는 stdio JSON-RPC 2.0 MCP 서버 |
| `md-rag-ui` | 로컬 AI 메모리 관측소 & 인터랙티브 지식 그래프 웹 UI |

---

## `md-rag-ui` — 로컬 AI 메모리 관측소

단 한 줄 명령으로 볼트 전체를 시각화하는 오프라인 우선 웹 UI를 실행할 수 있습니다:

```bash
md-rag-ui --vault /path/to/vault --open

# 보안 강화 모드 (v0.2.0): 인증 토큰 필수화 + 변경 엔드포인트 차단
md-rag-ui --vault /path/to/vault --token "$SECRET" --read-only
```

- **외부 의존성 0개 2D / 3D 계층형 심도 그래프(Stratified Depth Graph)**: 4개 홀로그램 계층(`Core/MOC → Projects → Knowledge → Archive`) 위에서 위키링크와 **Semantic Bridges**를 부드러운 3D 궤도 투영, 우클릭 드래그 Z축 관통 다이브(Right-drag Z-axis fly-through dive, 근평면 클리핑 지원), 계층 깊이 조절, `1-hop / 2-hop / All` 드릴다운으로 탐색합니다.
- **실시간 검색 하이라이트(Live Search Trace)**: 상단 검색창에 입력하면 일치하는 노드가 그래프 위에서 즉시 강조되며 결과를 순회할 수 있습니다.
- **정밀 청크 & 토큰 절약 시뮬레이터**: 전체 노트 로딩 대비 `##`/`###` 섹션 청크 주입의 토큰 절감률, 코사인 유사도, 라인 범위를 비교합니다.
- **프로젝트 Active State 카드 & 안전 아카이브 이동(Demote)**: 작업로그 건수·용량 임계치 게이지와 `## Active State` 요약을 확인하고 오래된 항목을 안전하게 `_prev.md`로 이동합니다.
- **볼트 위생 감사(Vault Health Auditor)**: 고아 노트, 깨진 위키링크, 비대화 파일, 순서 경고를 읽기 전용으로 점검합니다.
- **원클릭 MCP 설정 생성기**: Claude Desktop, Cursor, Windsurf, Claude Code, Antigravity용 설정 JSON을 복사하고 선택형 임베딩 서버 지연 시간을 테스트합니다.
- **보안 강화 (`v0.3.0`) & 오프라인 우선**: 순수 Python 표준 라이브러리 HTTP 서버와 제로 번들러 바닐라 ES 모듈(`graph-math.js`, `graph-layout.js`, `graph-render.js`, `app-api.js`)로 CDN 호출이 없으며, 엄격한 보안 헤더(`Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`), `.md-rag.json` 임베딩 URL SSRF 기본 차단(`MD_RAG_TRUST_VAULT_CONFIG=1` 옵트인) 및 메타데이터·링크로컬 IP 필터, 동시 요청 제한 세마포어(기본 `32` → `503`), IP별 토큰 버킷 레이트 리밋(`300/min`, burst `80` → `429` + `Retry-After`), 선택형 `--token` / `MD_RAG_UI_TOKEN` 인증, `--read-only` 모드(`/api/sync`·`/api/worklogs/demote`·`/api/test-embed` 차단), 서브패스 마운트(`/` 및 `/memory/` 등)를 지원합니다.

---

## MCP 서버 연동

내장 `md-rag-mcp` 서버는 다음 5개 도구를 제공합니다:

| 도구 | 설명 |
| :--- | :--- |
| `search_memory` | 문서 단위 검색 (FTS5 + 선택적 시맨틱 구출) |
| `search_chunks` | 라인 번호 포함 `##`/`###` 섹션 청크 검색 (토큰 절약) |
| `append_worklog` | 파일 락 기반 최신순 작업로그 적재 + `state_add` + `demote` + 2단계 자동 회전 |
| `audit_vault` | 읽기 전용 볼트 위생 감사 (고아 노트, 깨진 링크, 비대화, 순서 위반) |
| `vault_stats` | 노트 수, 청크 수, 카테고리 분포, 비공개 폴더 격리 검증 |

### 읽기 전용 MCP 모드 (`v0.2.0`)

`--read-only`를 붙이면 `append_worklog` 도구를 숨기고 차단하며 SQLite를 읽기 전용으로 엽니다(감사 전용 또는 신뢰할 수 없는 에이전트 세션에 적합):

```bash
md-rag-mcp --vault /path/to/your-vault --read-only
```

### Claude Code

```bash
# uvx 실행 (별도 설치 불필요)
claude mcp add local-md-rag -- uvx --from local-md-rag md-rag-mcp --vault /path/to/your-vault

# 또는 pip 설치 후 로컬 실행
claude mcp add local-md-rag -- md-rag-mcp --vault /path/to/your-vault
```

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "local-md-rag": {
      "command": "uvx",
      "args": ["--from", "local-md-rag", "md-rag-mcp", "--vault", "/path/to/your-vault"]
    }
  }
}
```

### Cursor (`.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "local-md-rag": {
      "command": "md-rag-mcp",
      "args": ["--vault", "/path/to/your-vault"]
    }
  }
}
```

*(모든 MCP 클라이언트에서 `uvx` 방식(`["--from", "local-md-rag", "md-rag-mcp", ...]`)과 로컬 `md-rag-mcp` 방식을 모두 사용할 수 있습니다.)*

---

## 선택형 하이브리드 벡터 검색 (`/v1/embeddings`)

기본값은 `MD_RAG_EMBED_URL=""` (외부 호출 0회)입니다. `EmbeddingGemma 2` 같은 임베딩 색인을 **켜야 할지 말지** 고민된다면, 실측 벤치마크([docs/BENCHMARKS.md](docs/BENCHMARKS.md)) 기준 장단점을 먼저 비교해 보세요:

| 비교 항목 | 오프라인 FTS5 단독 (기본) | 하이브리드 Float16 (`EmbeddingGemma 2` Q8_0) |
| :--- | :--- | :--- |
| **설치 · 추가 메모리** | 설정 0 · **`0 MB`** | 로컬 서버 + 모델 `296 MB` (POCO F1 실측 RSS `~626.5 MiB`) |
| **검색 지연 (Part D 91노트)** | **`~6 ms`** 평균 (`~10 ms` p95) | **`~217 ms`** 평균 (`~295 ms` p95, LAN CPU · 강제 `semantic=True`) |
| **한→영 교차 검색 (`R@5`)** | `28.0%` (`R@1 12.0%`) | **`92.0%`** (`R@1 56.0%`, **`+64%p`**) |
| **전체 정확도 (`R@1` / `R@5`)** | `62.2%` / `75.6%` | **`72.2%`** / **`93.3%`** |
| **알아둘 단점** | 표현이 다른 의역·한/영 교차 검색에 약함 | `v0.3.0` 강제 `semantic=True` 기준 영문 의역 R@1 하락(`60% → 48%`) 및 무관 쿼리 차단률 저하(`60% → 0%`) *(`v0.3.1`에서 `DEFAULT_MIN_COSINE=0.42` 컷 및 FTS5 우세 적응형 블렌딩으로 보강)* |
| **추천 상황** | 코드/식별자 검색, 단일 언어 메모, 데몬 없는 초고속 환경 | 한국어+영어 혼합 볼트, 표현이 모호한 질문, 오래된 기억 구출 |

필요 시 원하는 임베딩 서버를 연결하세요:

### Ollama (`nomic-embed-text`)

```bash
ollama pull nomic-embed-text
export MD_RAG_EMBED_URL="http://localhost:11434/v1"
export MD_RAG_EMBED_MODEL="nomic-embed-text"
export MD_RAG_EMBED_PROMPT_STYLE="plain"
md-rag-search --embed-sync --vault ./starter-vault
```

### `llama.cpp` (`EmbeddingGemma 2`)

```bash
export MD_RAG_EMBED_URL="http://localhost:18082"
export MD_RAG_EMBED_PROMPT_STYLE="embeddinggemma"
md-rag-search --embed-sync --vault ./starter-vault
```

> **초저사양 실전 예시 (구형 `POCO F1` · 순수 CPU 상시 구동)**: 실제 2018년산 **POCO F1**(Snapdragon 845, 가용 RAM `5.4 GiB`, Debian 13 / Mobian, CPU 전용, `-t 4 -c 2048 -b 512 -ub 512`)에 `embeddinggemma-2-Q8_0.gguf`(`296 MB`)를 상시 띄워 색인·검색에 쓰고 있습니다. 실측 `llama-server` 상주 메모리(`RSS`)는 **`626.5 MiB`**(전체 RAM의 `11.2%`, 여유 RAM **`4.4 GiB`**)뿐이며, float16 저장으로 float32 대비 벡터 메모리까지 절반이라 **일반 PC·노트북에서는 훨씬 여유롭게 상시 활용할 수 있습니다.**
>
> ```bash
> llama-server -m embeddinggemma-2-Q8_0.gguf --embeddings --pooling mean \
>   --host 127.0.0.1 --port 18082 -c 2048 -b 512 -ub 512 -t 4 --no-ui
> ```

### OpenAI (`text-embedding-3-small`)

```bash
export MD_RAG_EMBED_URL="https://api.openai.com/v1"
export MD_RAG_EMBED_MODEL="text-embedding-3-small"
export MD_RAG_EMBED_API_KEY="sk-your-key"
export MD_RAG_EMBED_PROMPT_STYLE="plain"
md-rag-search --embed-sync --vault ./starter-vault
```

### 도메인 카테고리 엄격 필터링

6개 범용 카테고리(`infra`, `dev`, `incident`, `docs`, `product`, `research` — 영문/한글 별칭 지원)로 엄격 필터링할 수 있습니다(`--category-only`는 `--embed-sync`로 색인된 노트/청크만 매칭합니다):

```bash
md-rag-search "메모리 누수" --category 장애 --category-only --vault ./starter-vault
md-rag-search "redis cache" --no-semantic --vault ./starter-vault
```

---

## 환경 변수

| 변수 | 기본값 | 설명 |
| :--- | :--- | :--- |
| `MD_RAG_VAULT` | `./starter-vault` (존재 시) 또는 CWD | 볼트 루트 경로 (`--vault` 우선) |
| `MD_RAG_DB` | `<vault>/.local-md-rag/index.db` | SQLite 인덱스 경로 (POSIX `chmod 0600`) |
| `MD_RAG_PRIVATE_DIRS` | *(기본 목록과 병합)* | 추가 제외 폴더명(쉼표 구분). 기본값(`private-vault`, `.private`, `.local-md-rag`, `.obsidian`, `.trash`, `.git`, `node_modules`, `__pycache__`) 항상 포함 |
| `MD_RAG_WORKLOG_DIR` | `work-logs` *(`작업-로그` 자동 감지)* | 작업로그 루트 폴더명 |
| `MD_RAG_LOCALE_PRESET` | `default` *(`ko` 자동 감지)* | 볼트 규칙 프리셋: `default`(순수 영문) 또는 `ko`(선택형 한국어 Obsidian 작업로그 규칙) |
| `MD_RAG_UI_TOKEN` | `""` | `md-rag-ui` `/api/*` 선택형 Bearer / `X-MD-RAG-Token` 인증 토큰 (`--token` 우선) |
| `MD_RAG_EMBED_URL` | `""` *(오프라인)* | 단일 OpenAI 호환 기본 URL 또는 `/v1/embeddings` URL |
| `MD_RAG_EMBED_URLS` | `""` *(오프라인)* | 쉼표 구분 장애조치(failover) 임베딩 URL 목록 |
| `MD_RAG_EMBED_API_KEY` | `""` | 선택형 Bearer 인증 키 |
| `MD_RAG_EMBED_MODEL` | `""` | 선택형 JSON `"model"` 필드 |
| `MD_RAG_EMBED_PROMPT_STYLE` | `plain` | `plain`, `embeddinggemma`, `e5` |
| `MD_RAG_EMBED_TIMEOUT_MS` | `950` | 쿼리 임베딩 타임아웃(ms) |
| `MD_RAG_TRUST_VAULT_CONFIG` | `""` *(차단)* | `1` 설정 시 `<vault>/.md-rag.json`의 `embed_url`/`embed_urls` 신뢰 허용 (`v0.3.0` SSRF 기본 차단) |
| `MD_RAG_NO_SEMANTIC` | `""` | `1` 설정 시 모든 시맨틱 HTTP 호출 비활성화 |
| `MD_RAG_NO_LOG` | `""` | `1` 설정 시 `query_log` 기록 비활성화 |

### 볼트별 설정 파일 (`.md-rag.json`)

환경 변수 없이 볼트 루트에 `.md-rag.json`을 두어 기본값을 고정할 수 있습니다(CLI 인자 및 환경 변수가 항상 우선 적용됩니다). `embed_url` / `embed_urls`를 생략하면 기본 오프라인(외부 호출 0회)으로 동작합니다:

```json
{
  "locale_preset": "ko",
  "private_dirs": ["secrets", "personal-notes"],
  "worklog_dir": "work-logs",
  "embed_url": "http://localhost:11434/v1",
  "embed_urls": ["http://localhost:11434/v1", "http://localhost:18082"],
  "embed_model": "nomic-embed-text",
  "embed_prompt_style": "plain"
}
```

> **로케일 프리셋 (`v0.2.0`)**: 기본 프리셋(`default`)은 순수 영문 규칙입니다. 한국어 Obsidian 작업로그 규칙이 필요하면 `MD_RAG_LOCALE_PRESET=ko` 또는 `.md-rag.json`의 `"locale_preset": "ko"`를 지정하세요(`작업-로그/` 폴더만 있는 경우 자동 감지됩니다).

---

## 모듈형 아키텍처 & CI 매트릭스 (`v0.3.0`)

- **모듈 분리**: 검색·임베딩 핵심 로직을 `search_tokenizer.py`, `search_index.py`, `search_ranking.py`, `chunking.py`로 분리하고, 웹 관측소 프론트엔드를 번들러 없는 ES 모듈(`graph-math.js`, `graph-layout.js`, `graph-render.js`, `app-api.js`)로 구조화했습니다.
- **3-OS CI 매트릭스 & 배포 게이트** (`publish.yml`이 `ci.yml` 통과 후 실행):

| OS | Python 버전 | 추가 검증 |
| :--- | :--- | :--- |
| `Ubuntu` (`ubuntu-24.04` / `ubuntu-latest`) | `3.9`, `3.11`, `3.13` (+ `3.13` w/ `numpy`) | `ruff`, `mypy`, `node --check`, `coverage >= 70%`, `build` + `twine` + wheel 패키지 검증 |
| `Windows` (`windows-latest`) | `3.9`, `3.11`, `3.13` | stdlib 단위 테스트 + CLI 스모크 (`search --stats`, `audit`) |
| `macOS` (`macos-latest`) | `3.11`, `3.13` | stdlib 단위 테스트 + CLI 스모크 (`search --stats`, `audit`) |

## 테스트 실행

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

---

## 라이선스

[MIT License](LICENSE) — Copyright (c) 2026 local-md-rag contributors.

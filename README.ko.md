# local-md-rag

**외부 의존성 0개(Zero-Dependency) 로컬 마크다운 RAG & 자동 회전 AI 장기 메모리 엔진 — Claude Code, Cursor, Codex, Gemini CLI, Obsidian 완벽 호환.**

기본적으로 **SQLite FTS5 100% 오프라인**으로 즉시 동작하며, 필요할 때 OpenAI 호환 `/v1/embeddings` 서버(Ollama, `llama.cpp`, LM Studio, vLLM, OpenAI)를 연결해 **하이브리드 float16 벡터 검색**으로 확장할 수 있습니다.

[English](README.md) · [한국어](README.ko.md) · [아키텍처](docs/ARCHITECTURE.md) · [에이전트 규칙 템플릿](docs/AGENT_RULES_TEMPLATE.md)

![local-md-rag AI 메모리 관제실 — 3D 4단 계층 지식 그래프](docs/assets/observatory-3d-dark.png)

> **외부 의존성 0개 AI 메모리 관제실 (`md-rag-ui`)**: 마크다운 장기 메모리를 **4단 계층 3D 홀로그램**(`Core/MOC` → `Projects` → `Knowledge` → `Archive`)으로 입체 시각화하고, 우클릭 Z축 다이브·`1-hop / 2-hop / All` 드릴다운·시맨틱 브리지·실시간 토큰 절약 시뮬레이션까지 외부 npm/CDN 없이 오프라인으로 바로 실행할 수 있습니다.

<details>
<summary>미리보기: 정밀 청크 검색 및 토큰 절약 시뮬레이터</summary>

![정밀 청크 검색 및 토큰 절약](docs/assets/observatory-chunks.png)

</details>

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

## 60초 빠른 시작

### 방법 A: 패키지 설치 (`pip install -e .`)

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

### 방법 B: 무설치 실행 (`PYTHONPATH=src`)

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
```

- **외부 의존성 0개 2D / 3D 계층형 심도 그래프(Stratified Depth Graph)**: 4개 홀로그램 계층(`Core/MOC → Projects → Knowledge → Archive`) 위에서 위키링크와 **Semantic Bridges**를 부드러운 3D 궤도 투영, 우클릭 드래그 Z축 관통 다이브(Right-drag Z-axis fly-through dive, 근평면 클리핑 지원), 계층 깊이 조절, `1-hop / 2-hop / All` 드릴다운으로 탐색합니다.
- **실시간 검색 하이라이트(Live Search Trace)**: 상단 검색창에 입력하면 일치하는 노드가 그래프 위에서 즉시 강조되며 결과를 순회할 수 있습니다.
- **정밀 청크 & 토큰 절약 시뮬레이터**: 전체 노트 로딩 대비 `##`/`###` 섹션 청크 주입의 토큰 절감률, 코사인 유사도, 라인 범위를 비교합니다.
- **프로젝트 Active State 카드 & 안전 아카이브 이동(Demote)**: 작업로그 건수·용량 임계치 게이지와 `## Active State` 요약을 확인하고 오래된 항목을 안전하게 `_prev.md`로 이동합니다.
- **볼트 위생 감사(Vault Health Auditor)**: 고아 노트, 깨진 위키링크, 비대화 파일, 순서 경고를 읽기 전용으로 점검합니다.
- **원클릭 MCP 설정 생성기**: Claude Desktop, Cursor, Windsurf, Claude Code, Antigravity용 설정 JSON을 복사하고 선택형 임베딩 서버 지연 시간을 테스트합니다.
- **100% 외부 의존성 0개 & 오프라인 우선**: 순수 Python 표준 라이브러리 HTTP 서버와 바닐라 HTML/CSS/JS로 구성되어 CDN 호출이 없으며, 로컬 CSRF/Origin 보호와 서브패스 마운트(`/` 및 `/memory/` 등)를 지원합니다.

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

### Claude Code

```bash
claude mcp add local-md-rag -- md-rag-mcp --vault /path/to/your-vault
```

### Claude Desktop (`claude_desktop_config.json`)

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

---

## 선택형 하이브리드 벡터 검색 (`/v1/embeddings`)

기본값은 `MD_RAG_EMBED_URL=""` (외부 호출 0회)입니다. 필요 시 원하는 임베딩 서버를 연결하세요:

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
| `MD_RAG_EMBED_URL` | `""` *(오프라인)* | 단일 OpenAI 호환 기본 URL 또는 `/v1/embeddings` URL |
| `MD_RAG_EMBED_URLS` | `""` *(오프라인)* | 쉼표 구분 장애조치(failover) 임베딩 URL 목록 |
| `MD_RAG_EMBED_API_KEY` | `""` | 선택형 Bearer 인증 키 |
| `MD_RAG_EMBED_MODEL` | `""` | 선택형 JSON `"model"` 필드 |
| `MD_RAG_EMBED_PROMPT_STYLE` | `plain` | `plain`, `embeddinggemma`, `e5` |
| `MD_RAG_EMBED_TIMEOUT_MS` | `950` | 쿼리 임베딩 타임아웃(ms) |
| `MD_RAG_NO_SEMANTIC` | `""` | `1` 설정 시 모든 시맨틱 HTTP 호출 비활성화 |
| `MD_RAG_NO_LOG` | `""` | `1` 설정 시 `query_log` 기록 비활성화 |

### 볼트별 설정 파일 (`.md-rag.json`)

환경 변수 없이 볼트 루트에 `.md-rag.json`을 두어 기본값을 고정할 수 있습니다(CLI 인자 및 환경 변수가 항상 우선 적용됩니다). `embed_url` / `embed_urls`를 생략하면 기본 오프라인(외부 호출 0회)으로 동작합니다:

```json
{
  "private_dirs": ["secrets", "personal-notes"],
  "worklog_dir": "work-logs",
  "embed_url": "http://localhost:11434/v1",
  "embed_urls": ["http://localhost:11434/v1", "http://localhost:18082"],
  "embed_model": "nomic-embed-text",
  "embed_prompt_style": "plain"
}
```

---

## 테스트 실행

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

---

## 라이선스

[MIT License](LICENSE) — Copyright (c) 2026 local-md-rag contributors.

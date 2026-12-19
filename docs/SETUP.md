# 설치·실행·테스트

로컬 실행(Docker Compose·WSL), 환경 변수, 테스트 실행, 자주 생기는 문제와 해결 방법입니다.

[← README로 돌아가기](../README.md)


## 시작하기

### 사전 요구사항

- Python 3.11+
- Node.js 18+
- Docker & Docker Compose (PostgreSQL + pgvector 포함)
- [Ollama](https://ollama.com) 설치
- [Tavily API Key](https://tavily.com) (선택, 웹검색 보완 기능)
- [국가법령정보 Open API Key](https://www.law.go.kr/LSO/openApi/openApiIntroPage.do) (법령 자동 수집 시 필요)

### 1단계: 환경변수 설정

`.env` 파일을 프로젝트 루트에 생성합니다.

```env
# Database (Docker Compose 기준 호스트 포트 5433)
DATABASE_URL=postgresql://postgres:postgres@localhost:5433/tax_db

# JWT
JWT_SECRET=replace-with-a-long-random-secret   # 생성: python -c "import secrets; print(secrets.token_urlsafe(48))"
JWT_EXPIRE_MIN=1440

# 생성 LLM: OpenRouter GPT-6 Luna 유료 모델 (키는 실제 .env에만 입력)
LLM_PROVIDER=openrouter
LLM_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_API_KEY=
CHAT_MODEL=openai/gpt-6-luna
# 필요할 때 작업별로 오버라이드 (아래 설명 참고)
# LLM_TASK_TOOL_SELECTION_REASONING_EFFORT=low

# Ollama 임베딩 — 실행 환경에 따라 아래 "Ollama 연결 설정" 참고
OLLAMA_BASE_URL=http://localhost:11434
EMBED_MODEL=qwen3-embedding:4b
# 아래 두 값은 생성 LLM을 Ollama로 되돌릴 때만 적용
OLLAMA_NUM_CTX=4096
OLLAMA_KEEP_ALIVE_SEC=-1

# 외부 API (선택)
TAVILY_API_KEY=tvly-xxxxxxxxxxxxxxxx
LAW_API_KEY=your-law-api-key-here
```

> JWT_SECRET 생성: `python -c "import secrets; print(secrets.token_hex(32))"`

운영 LLM 호출은 `ANSWER`, `HISTORY_ANSWER`, `QUERY_CLASSIFICATION`,
`TOOL_SELECTION`, `DOCUMENT_CLASSIFICATION`, `QUESTION_PLANNING`, `ANSWER_JUDGE`, `FACT_READING`(채팅 계산의 대화 사실 읽기), `AGENT`(실험 에이전트 모드), `EVALUATION_JUDGE`(평가 판정)의 10개 작업으로 구분합니다. 기본은 모두
`LLM_PROVIDER`/`CHAT_MODEL`을 상속하므로 OpenRouter GPT-6 Luna 하나로 실행됩니다.
각 작업에 `LLM_TASK_<작업명>_PROVIDER`, `_MODEL`, `_BASE_URL`, `_API_KEY`,
`_REASONING_EFFORT`, `_THINK_ENABLED`, `_TIMEOUT_SEC`, `_TEMPERATURE`, `_MAX_TOKENS`를
개별 설정할 수 있습니다. 예를 들어 도구 선택만 로컬 Ollama로 전환하려면 실제 `.env`에
`LLM_TASK_TOOL_SELECTION_PROVIDER=ollama`, `LLM_TASK_TOOL_SELECTION_MODEL=qwen3.5:9b`를
설정합니다. 이때 Ollama 주소는 기본 `OLLAMA_BASE_URL`을 사용하고 모델을 미리 설치해야 합니다.

**Claude API로 바꾸기**: `.env`에 `ANTHROPIC_API_KEY`(Claude Console에서 발급)를 넣고, 바꿀 작업에만
`LLM_TASK_<작업명>_PROVIDER=anthropic`과 `_MODEL`을 준다. 나머지 작업은 그대로 OpenRouter를 쓴다.

```bash
ANTHROPIC_API_KEY=...                       # 직접 .env에 넣는다
LLM_TASK_ANSWER_PROVIDER=anthropic          # 채팅 답변만 Claude
LLM_TASK_ANSWER_MODEL=claude-sonnet-5-5     # 또는 claude-haiku-5-5, claude-opus-5-5
LLM_TASK_EVALUATION_JUDGE_PROVIDER=openrouter   # 평가 판정은 답변과 다른 계열로
```

Claude 쪽 차이: `temperature`는 보내지 않고(현재 모델이 받지 않음) 생각 깊이를 `effort`로 정한다(짧은 분류·도구 선택 `low`,
그 밖 `medium`, `_REASONING_EFFORT`로 바꿈). JSON 출력의 길이·범위 제약은 설명 문구로 옮겨 보내고 검증은 기존 모델 클래스가 한다.
Opus 5.5·Sonnet 5.5·Fable은 안전 분류기가 거절하면 같은 호출 안에서 다른 모델로 넘기는 서버 측 대체(beta)를 켠다. 비용은
토큰 수에 공식 단가를 곱해 기록한다(`anthropic_provider.PRICES`). 여러 턴을 도는 작업(`AGENT`)은 한 모델로 묶어 둔다.

**그 밖의 제공자**: `openai`, `gemini`, `deepseek`, `glm`(Z.ai), `qwen`(Alibaba Model Studio 국제판)도 같은 방법으로 고른다. 키는
`OPENAI_API_KEY`·`GEMINI_API_KEY`·`DEEPSEEK_API_KEY`·`GLM_API_KEY`·`QWEN_API_KEY`, 모델 이름은 각 제공자의 모델 목록에 있는 이름 그대로 쓴다
(`/api/health/dependencies`가 목록에 없으면 `model_missing`으로 알린다). 기본 주소는 `config.REMOTE_LLM_PROVIDERS`에 있고, 중국 본토 주소
(`open.bigmodel.cn`, `dashscope.aliyuncs.com`) 등은 `LLM_TASK_<작업>_BASE_URL`로 바꾼다.

| 제공자 | JSON 출력 | `REASONING_EFFORT` | 비용 기록 |
|---|---|---|---|
| openrouter·openai·gemini | 스키마 강제(`json_schema`) | 보냄 | OpenRouter만 응답의 비용, 나머지는 토큰 수만 |
| qwen | 스키마 강제(문서상 일부 모델만 지원) | 보내지 않음(온도 사용) | 토큰 수만 |
| deepseek·glm | JSON 객체 모드 + 스키마를 지시문에 넣음 | 보내지 않음(온도 사용) | 토큰 수만 |
| anthropic | 스키마 강제(제약은 설명으로) | `effort`로 바꿔 보냄 | 공식 단가로 계산 |

OpenAI 직접 호출은 출력 한도를 `max_completion_tokens`로 보낸다. 제공자별 차이는 2026-12-19에 각 공식 문서로 확인한 것이며 실제 호출로는
확인하지 않았다. JSON 객체 모드 제공자는 형식이 어긋날 수 있으므로 판정·분류 작업에 쓰기 전에 작은 실측으로 확인한다.
직접 OpenAI provider를 쓰는 작업은 `OPENAI_API_KEY` 또는 해당 작업의 `_API_KEY`가 필요합니다.
`REASONING_EFFORT`는 지원하는 원격 모델에 전달하고, 로컬 Ollama의 추론 사용 여부는
`THINK_ENABLED=true|false`로 제어합니다. 작업별 `MAX_TOKENS`는 기존 호출값을 덮어쓰지만
원격 호출에는 `LLM_REMOTE_MAX_TOKENS` 전역 상한이 계속 적용됩니다. 설정 변경 후 백엔드를
재시작하고 `python dev/probe_chat_routing.py`로 비식별 점검을 수행하세요.
`TEMPERATURE`는 해당 모델이 허용할 때만 전달되며 Luna처럼 추론 모델에서는 적용되지 않습니다.
`/api/health/dependencies`의 `llm_tasks`는 10개 작업 상태를, 기존 `llm`/`routing_llm`은
답변/도구 선택 상태를 표시합니다.

OpenRouter 키를 발급받아 **실제 `.env`의 `OPENROUTER_API_KEY`에만** 입력한 후 WSL에서
`source venv-wsl/bin/activate`와 `bash ops/up.sh backend`를 실행합니다.
키가 비어 있으면 LLM 상태는 `configuration_missing`이며 답변 생성은 사용할 수 없습니다.
`openai/gpt-6-luna`는 OpenRouter의 **유료** 생성 모델입니다. 크레딧·사용량 한도를 확인하고
[OpenRouter 모델 페이지](https://openrouter.ai/openai/gpt-6-luna)에서 현재 가격을 확인하세요.
기존 Qwen 무료 엔드포인트의 제공자 측 429를 피하려는 전환이며 유료 모델도 429가 완전히 없어지는 것은 아닙니다.
Luna 요청에는 `temperature`를 보내지 않습니다. 기본 추론 수준은 최종 답변·과거법령 설명·인용 추출·도구 선택은
`low`, 업로드 문서 분류는 `none`입니다. 각 작업의 `_REASONING_EFFORT`로 조정할 수 있습니다.
도구 선택 1,024·검색어 분류 1,024·인용 추출 2,048·과거법령 설명 4,096토큰으로 구분하며,
원격 생성의 **1회 출력** 상한은 `LLM_REMOTE_MAX_TOKENS=8192`입니다. 이는 입력 컨텍스트 한도가 아닙니다.
출력 길이 제한으로 끝난 생성은 이어 쓰지 않고 실패로 처리합니다(쟁점 단위 생성·Judge의 출력 예산은
`claim_verification`의 `GENERATION_MAX_TOKENS`·`JUDGE_MAX_TOKENS`). 429·연결 오류는 출력 길이 중단으로 취급하지 않습니다.
각 원격 요청에는 `LLM_TIMEOUT_SEC=180`의 전체 응답 제한 시간도 적용합니다.
HTTP 429만 응답 시작 전 최대 두 번 재시도합니다. `Retry-After`가 4초를 넘으면 즉시 안내하며,
중간 스트림 오류·시간 초과·잔액 부족은 자동 재호출하지 않습니다. 429/잔액/시간 초과는 UI에 구분해 전달합니다.
단일 법령·조문 원문 요청은 파서로 바로 조회하여 도구 선택 LLM 호출을 생략합니다.
사용량은 제공자가 반환하는 토큰 수·비용 등 숫자 메타데이터만 로그에 기록합니다.
Compose 채팅의 LangSmith 추적은 `CHAT_TRACING_ENABLED=true`로 켭니다. 채팅 요청과 스트림 전체를
`chat_request`/`chat_stream` 루트 실행으로 기록하고 내부 LangChain 단계도 함께 추적합니다.
실제 `.env`에 `LANGSMITH_API_KEY`가 있어야 하며 기존 `LANGSMITH_PROJECT`로 기록합니다.
질문·답변·검색 근거가 LangSmith에 전송되므로 민감정보 전송 정책을 확인하세요.
LangSmith의 월간 추적 한도가 소진되면 앱은 동작해도 새 추적은 원격에 저장되지 않을 수 있습니다.
합성 추적 확인은 `docker exec tax_backend python -m dev.probe_langsmith_chat`으로 수행합니다.
모델 전환 시 WSL 가상환경에서 `PYTHONPATH=. python dev/probe_openrouter_model.py <모델 ID>`로 비식별 일반·스트리밍·JSON Schema 응답을 확인합니다.
`--pipeline`을 붙이면 실제 도구 인자 추출과 인용·과거법령 JSON Schema도 합성 입력으로 검사합니다(유료 API 호출).
구조화 응답이 비어 있거나 유효한 JSON이 아니면 한 번만 재시도하고, 두 번 모두 실패하면
완료된 답변으로 취급하지 않습니다. 이는 법령 인용·계산 결과의 정확도 보증을 뜻하지 않습니다.
질문·대화 이력·검색된 법령/사용자 문서 발췌문은 외부 제공자에게 전송되므로 민감한 실사용자
세무 자료는 제공자 데이터 정책을 검토하기 전에는 보내지 마세요. 임베딩은 기존 Ollama와
2560차원 DB 벡터를 그대로 사용하며, 생성 LLM만 전환합니다.

### 2단계: Ollama 임베딩 모델 설치

```bash
ollama pull qwen3-embedding:4b
```

현재 생성·계획·Judge는 OpenRouter를 사용하므로 로컬 생성 모델 설치가 필요하지 않습니다.
Ollama의 `qwen3.5:9b`는 생성 또는 개별 작업을 Ollama로 전환할 때만 설치합니다.

#### 실행 환경별 Ollama 연결 설정

`OLLAMA_BASE_URL`은 FastAPI가 **어디서 실행되는지**를 기준으로 설정합니다.

| 실행 환경 | 설정 예시 | 설명 |
|----------|----------|------|
| Windows에서 FastAPI 직접 실행 | `http://localhost:11434` | FastAPI와 Ollama가 같은 호스트에서 실행 |
| Windows Ollama + WSL2 Docker | `http://ollama.windows.host:11434` | 실행 스크립트가 현재 Windows IP를 별칭에 자동 연결 |
| Linux 운영 서버의 Compose Ollama | `http://ollama:11434` | Docker 내부 DNS의 서비스명 사용 권장 |
| 별도 GPU 추론 서버 | `http://inference.internal:11434` | 사설 DNS 또는 내부 로드밸런서 사용 |

현재 개발 환경은 **Windows에서 Ollama를 실행하고 WSL2에서 Docker를 실행**합니다. WSL2의
`localhost`는 Windows 호스트가 아니며 NAT 게이트웨이 IP도 재시작 후 달라질 수 있습니다.
이를 해결하기 위해 전용 실행 스크립트가 매번 현재 주소를 탐지합니다.

```bash
# WSL: Windows IP·Ollama 필수 모델 확인, Graph 사용 시 Neo4j 준비, 현재 provider로 실행
source venv-wsl/bin/activate
bash ops/up.sh backend frontend
```

스크립트는 탐지한 IP를 `OLLAMA_WINDOWS_IP`로 Compose에 전달하고, 컨테이너에는 고정된
`ollama.windows.host` 별칭을 등록합니다. 애플리케이션은 변동 가능한 실제 IP를 알 필요가 없습니다.

```text
WSL 기본 게이트웨이 자동 탐지 (예: 172.x.x.1)
        ↓
ollama.windows.host 별칭으로 Compose에 주입
        ↓
FastAPI → http://ollama.windows.host:11434
```

`.env`의 `OLLAMA_BASE_URL=http://localhost:11434`는 Docker 없이 FastAPI를 직접 실행할 때
사용합니다. Docker 환경에서는 Compose가 위 별칭 주소로 덮어씁니다. 운영 환경에서는 동일한
설정 인터페이스를 유지하되 Compose 서비스명(`http://ollama:11434`) 또는 사설 DNS를 사용합니다.

### 3단계: DB 실행 및 자동 마이그레이션

현재 서비스는 OpenRouter 생성과 Windows Ollama 임베딩을 사용합니다. `.env`에 앞 절의 모델 역할을
명시하고 WSL에서 다음 명령으로 백엔드·프런트엔드를 재빌드합니다.

```bash
cd '/mnt/c/Users/Laptop PC/Desktop/tax_assistant'
source venv-wsl/bin/activate
bash ops/up.sh backend frontend
```

스크립트는 GraphRAG가 켜진 경우 Neo4j를 먼저 기동·확인합니다. 모델 이름·provider는 바꾸지 않습니다.
새로운 환경은 코드 기본값이 Ollama이므로 OpenRouter 설정과 키를
별도로 입력해야 합니다.

`docker compose up -d --build`를 직접 실행하면 현재 Windows 주소를 알 수 없으므로 의도적으로
설정 오류를 반환합니다. 자동 탐지 없이 직접 실행해야 한다면 먼저 `OLLAMA_WINDOWS_IP`를
명시적으로 export해야 합니다.

```bash
export OLLAMA_WINDOWS_IP="$(ip -4 route show default | awk 'NR == 1 { print $3 }')"
docker compose -f docker-compose.yml up -d --build backend frontend
```

이 직접 실행은 그래프 의존성 확인을 자동으로 하지 않으므로 일반 개발·재빌드는 WSL 스크립트를 사용합니다.

Docker 실행 후 웹 서비스는 **http://localhost:3001**에서 접속합니다. 호스트 3001 포트를 프런트엔드 Nginx의 80 포트에 연결하며 `/api` 요청은 Docker 내부의 백엔드 `backend:8000`으로 전달합니다. 백엔드 직접 접근과 API 문서는 호스트의 **http://localhost:8001**(`127.0.0.1` 바인딩)을 사용합니다. Vite 개발 서버 포트는 기존 5173을 유지하고 API 프록시는 호스트 8001을 사용합니다.

백엔드는 시작 전에 자동으로 `alembic upgrade head`를 실행합니다. 새 DB에는 전체 스키마와
세율 시드가 생성되고, 기존 DB에는 적용되지 않은 revision만 반영됩니다. 마이그레이션이
실패하면 API 서버는 시작하지 않으므로 불완전한 스키마로 서비스되는 것을 방지합니다.

이 프로젝트는 기존 `asyncpg` 기반 데이터 접근 계층을 유지하면서, 마이그레이션에만
Alembic + SQLAlchemy + psycopg를 사용합니다. 최초 baseline revision은 기존 SQL 기반 DB를
데이터 손실 없이 Alembic 관리 체계로 편입하고, 빈 DB에서는 전체 스키마를 생성합니다.

```bash
# 현재 적용된 revision 확인
docker exec tax_backend alembic current

# 코드의 최신 revision 확인
docker exec tax_backend alembic heads

# 전체 revision 이력 확인
docker exec tax_backend alembic history

# 새 DB 변경 revision 생성
docker exec tax_backend alembic revision -m "add new field"
```

> 앞으로의 DB 변경은 `db/migrations/*.sql`을 직접 실행하지 않고 새 Alembic revision의
> `upgrade()`와 `downgrade()`에 작성합니다. 이미 배포된 revision 파일은 수정하지 않습니다.

### 4단계: 법령 데이터 수집 (선택)

```bash
# 세법 전체 자동 탐색 + 저장 (임베딩 없이 먼저 확인)
python scripts/ingest_laws.py

# 임베딩까지 함께 생성
python scripts/ingest_laws.py --embed

# 특정 법령 1개만 테스트
python scripts/ingest_laws.py --law 소득세법 --embed

# 법령해석례(유권해석) 수집 — 세무 관련 키워드 지정
python scripts/ingest_interpretations.py --query 소득세 --embed
python scripts/ingest_interpretations.py --all-tax-keywords --embed

# 법령 개정 자동 동기화 (cron·작업 스케줄러 등록 권장)
python scripts/sync_laws.py --embed
```

### 5단계: 백엔드 실행

```bash
pip install -r requirements.txt
uvicorn main:app --reload --port 8001
```

### 6단계: 프론트엔드 실행

```bash
cd frontend
npm install
npm run dev
# http://localhost:5173
```

---

### 지인에게 공유하기(Cloudflare 빠른 터널)

이 PC에서 돌아가는 서비스를 HTTPS 주소로 몇 사람에게 공유하는 방법입니다. PC가 켜져 있고 Docker 서비스와 Ollama가
실행 중일 때만 접속됩니다.

1. `.env`에 `SIGNUP_INVITE_CODE`(가입 초대 코드), `CHAT_DAILY_LIMIT_PER_USER`(이용자당 하루 질문 수, 기본 20),
   `CHAT_DAILY_LIMIT_TOTAL`(서비스 전체 하루 질문 수, 0이면 제한 없음), `COOKIE_SECURE=true`, `CHAT_TRACING_ENABLED=false`를 둡니다.
2. WSL에서 `./ops/up.sh backend frontend`, Windows에서 Ollama를 실행합니다.
3. PowerShell에서 `powershell -ExecutionPolicy Bypass -File ops/share-tunnel.ps1`을 실행하고 출력된
   `https://….trycloudflare.com` 주소와 초대 코드를 공유합니다. 창을 닫으면 공유가 끝나고, 다시 열면 주소가 바뀝니다.

DB(5433)·프런트엔드(3001)·pgAdmin(5050) 포트는 이 PC에서만 열리며 pgAdmin은 `--profile admin`으로만 뜹니다. 질문 한도는 답변이 시작되기
전에 기록되므로 중단한 답변도 1회로 셉니다(`chat_usage`). 백업은 WSL에서 `./ops/backup-db.sh`(최근 3개 보관, `backups/`). 백업 파일은 같은
PC에 있으므로 다른 저장소에도 복사해 두세요. 고정 주소가 필요하면 Cloudflare 계정·도메인으로 이름 있는 터널을 만들거나 서버로 옮깁니다.

### Vercel에 화면 배포하기(백엔드는 이 PC)

화면은 Vercel에서, 백엔드는 이 PC에서 고정 주소(Tailscale Funnel 등)로 엽니다. Vercel이 `/api/*` 요청을 백엔드로 넘겨주므로
브라우저에는 같은 사이트라서 로그인 쿠키가 그대로 동작합니다(`frontend/vercel.json`).

1. Vercel에서 GitHub 저장소를 가져오고 **Root Directory를 `frontend`**로 지정합니다. 빌드 설정은 `vercel.json`이 정합니다
   (`npm ci` → `npm run build` → `dist`). 업로드 한도는 `frontend/.env.production`의 `VITE_MAX_UPLOAD_MB=4`입니다.
2. `frontend/vercel.json`의 `REPLACE-WITH-BACKEND-HOST`를 백엔드 고정 주소(예: `pc-name.tailnet-name.ts.net`)로 바꿔 푸시합니다.
   바꾸기 전에는 화면만 열리고 로그인 화면에 "데모 서버가 꺼져 있습니다"가 표시됩니다.
3. 백엔드 `.env`는 `COOKIE_SECURE=true`, `MAX_UPLOAD_MB=4`. 답변 스트림은 15초마다 SSE 주석을 보내 Vercel의 120초 무응답 차단을 피합니다.

### 다른 AI 도구에 MCP로 붙이기

`app/mcp_server.py`는 이 프로젝트의 공식 세법 근거 도구를 [MCP](https://modelcontextprotocol.io)로 내보낸다. 답은 연결한 AI 도구의 모델이 쓰고,
이 서버는 근거만 찾아 준다(모델 호출 없음, 비용은 로컬 임베딩과 무료 공식 API뿐).

| 도구 | 하는 일 | 밖으로 나가는 요청 |
|---|---|---|
| `search_law` | 저장된 세법 조문 검색(벡터·키워드·조문 관계) | 없음 |
| `read_article` | 조문 원문. `as_of`면 그날 시행본(저장 세법은 보관소, 그 밖의 법령은 국가법령정보 시행일별 조회) | 저장되지 않은 법령일 때 법령명 |
| `read_addenda` | 부칙(시행일·적용례·경과조치) | 법령명 |
| `follow_references` | 위임·인용 조문 후보 | 없음 |
| `search_interpretations` | 법제처 해석례·조세심판원 결정·대법원 판례 후보(`source`로 선택) | 법령 용어 키워드 |
| `read_interpretation` | 그중 한 건의 전문(검색 결과의 `id`를 넘긴다) | 사건 id |

빠진 것: 사용자가 올린 문서(사용자 인증이 필요), 계산기(사실마다 사용자 말을 인용해 증명하는데 MCP 서버는 원래 질문을 보지 못한다).
호출마다 독립적으로 동작하므로 요청마다 세션이 없는 클라이언트에서도 쓸 수 있다. 백엔드(`ops/up.sh backend`)가 떠 있어야 한다.

**한 번에 등록(권장)** — 프로젝트 폴더의 WSL·리눅스·맥 터미널에서 실행한다. 설치된 도구만 찾아 설정 파일에 `tax-law`를 더하고(다른 서버·설정은
그대로, 원래 파일은 `.bak-시각`으로 백업), 주석이 든 JSON처럼 안전하게 고칠 수 없는 파일은 건너뛰고 알린다.

```bash
python3 scripts/setup_mcp_clients.py            # 미리보기(아무것도 쓰지 않음)
python3 scripts/setup_mcp_clients.py --apply    # 등록
python3 scripts/setup_mcp_clients.py --remove --apply   # 되돌리기
```

대상(설정 형식은 각 공식 문서 2026-12-19 기준): Claude Desktop, VS Code(GitHub Copilot)와 확장 Cline·Roo Code, Cursor, Windsurf, Zed,
Kiro(옛 Amazon Q CLI 포함), GitHub Copilot CLI, OpenCode, Codex, Gemini CLI, Qwen Code, Goose, Continue, Junie, LM Studio. WSL에서 실행하면 Windows
앱과 WSL 안의 도구를 함께 설정한다(`--here`면 WSL만). Goose·Continue는 YAML에서 이 항목만 고치고(항목이 두 칸 들여쓰기가 아니면 건너뜀),
Continue는 `config.yaml`이 이미 있을 때만, Zed는 설정 파일에 주석이 없을 때만 고친다. Claude Code와 Hermes Agent는 각자의 `mcp add` 명령을,
화면에서만 등록하는 JetBrains AI Assistant·Cherry Studio(JSON 붙여 넣기·가져오기)와 Unsloth Studio(명령·인자 칸)는 넣을 값을 출력한다. 도구를 나중에 설치했으면 다시 실행한다. 각 도구는 다시 시작해야(Hermes는 `/reload mcp`) 도구 6개가 보인다.

**직접 설정할 때(stdio)** — 도구가 실행할 명령은 `ops/mcp-stdio.sh`다. 백엔드가 꺼져 있으면 `./ops/up.sh backend`로 켜라는 안내를 남기고 끝난다.
Windows 도구는 `wsl`로 시작한다(아래 경로는 이 PC 기준). WSL·리눅스·맥 도구는 `"command": "bash"`, `args`에 스크립트 경로만 둔다.

```jsonc
// Claude Desktop / Cursor / Windsurf / Gemini CLI / LM Studio: "mcpServers", VS Code: "servers"(+ "type": "stdio")
{ "mcpServers": { "tax-law": { "command": "wsl",
    "args": ["-e", "bash", "/mnt/c/Users/Laptop PC/Desktop/tax_assistant/ops/mcp-stdio.sh"] } } }
```

```bash
claude mcp add -s user tax-law -- wsl -e bash "/mnt/c/Users/Laptop PC/Desktop/tax_assistant/ops/mcp-stdio.sh"   # Claude Code
hermes mcp add tax-law --command wsl --args -e bash "/mnt/c/Users/Laptop PC/Desktop/tax_assistant/ops/mcp-stdio.sh"  # Hermes Agent
# Codex (~/.codex/config.toml): [mcp_servers.tax-law] command = "wsl", args = [위와 같은 3개]
# OpenCode (~/.config/opencode/opencode.json): "mcp": {"servers": {"tax-law": {"type": "local", "command": ["wsl", 위 3개]}}}
```

WSL 안에서 도는 도구(Codex·OpenCode·Hermes를 WSL에 설치한 경우)는 `wsl -e` 없이 `bash /mnt/c/…/ops/mcp-stdio.sh`다. 목록에 없는 도구도
stdio MCP를 받으면 같은 명령을 넣으면 되고, URL만 받으면 아래 HTTP 방식을 쓴다.

**URL로 붙는 도구(Streamable HTTP)** — `.env`에 `MCP_TOKEN`(24자 이상 임의 문자열)을 넣고 `./ops/up.sh mcp`로 `tax_mcp` 컨테이너를 띄운다.
주소는 `http://127.0.0.1:8765/mcp`, 요청마다 `Authorization: Bearer <MCP_TOKEN>` 헤더가 필요하다(없으면 401). 이 PC 안에서만 열린다.

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # 토큰 만들기 → .env의 MCP_TOKEN=에 직접 붙여 넣는다
claude mcp add --transport http tax-law http://127.0.0.1:8765/mcp --header "Authorization: Bearer <MCP_TOKEN>"
```

**Docker로 띄운 웹 앱(Open WebUI·LibreChat·n8n)** — 컨테이너 안의 `127.0.0.1`은 그 컨테이너 자신이고, `tax_mcp`는 이 PC의 127.0.0.1에만 열려
있어 `host.docker.internal`로도 닿지 않는다. 앱 컨테이너를 이 프로젝트의 Docker 네트워크에 붙이고 컨테이너 이름으로 부른다
(2026-12-19 확인: 같은 네트워크의 다른 컨테이너에서 `http://<이름>:8765/mcp`가 토큰 없이 401, 토큰과 함께 도구 6개).

```bash
docker network connect tax_assistant_default <앱 컨테이너 이름>   # 주소: http://tax_mcp:8765/mcp
```

| 앱 | 등록 위치 | 넣을 값 |
|---|---|---|
| Open WebUI | 관리자 Settings → Integrations → Tools의 Connectors **+** → MCP(Streamable HTTP) | URL `http://tax_mcp:8765/mcp`, Auth **Bearer**, Key `<MCP_TOKEN>` |
| LibreChat | `librechat.yaml` | 아래 YAML(`allowedAddresses`가 없으면 사설 주소가 막힌다) |
| n8n | AI Agent의 **MCP Client Tool** 노드 | Endpoint `http://tax_mcp:8765/mcp`, Server Transport **HTTP Streamable**, Authentication **Bearer Auth** |

```yaml
# librechat.yaml
mcpSettings:
  allowedAddresses:
    - "tax_mcp:8765"
mcpServers:
  tax-law:
    type: streamable-http
    url: http://tax_mcp:8765/mcp
    requiresOAuth: false
    headers:
      Authorization: "Bearer ${TAX_MCP_TOKEN}"   # LibreChat의 .env에 TAX_MCP_TOKEN=<MCP_TOKEN>
```

**Unsloth Studio** — 채팅 도구 막대의 MCP → Add custom MCP. 명령으로 붙일 때는 *URL or executable*에 `wsl`, *Arguments*에 `-e`, `bash`,
`/mnt/c/…/ops/mcp-stdio.sh`(등록 스크립트가 출력하는 값). 원격·LAN 접근을 켜 두면 명령 방식이 꺼지므로 그때는 URL `http://127.0.0.1:8765/mcp`와
*Custom headers*의 `Authorization: Bearer <MCP_TOKEN>`을 쓴다. Studio를 Docker로 띄웠다면 위의 웹 앱과 같다.

**아직 안 되는 것**: ChatGPT·claude.ai 웹·모바일처럼 인터넷의 HTTPS 주소로 붙는 원격 커넥터(로컬 명령을 실행할 수 없다). 공개 주소(터널)와 OAuth 인증 서버가
필요하다. 국가법령정보 API로 받은 원문을 다른 서비스에 다시 내보내도 되는지 이용 약관을 먼저 확인해야 한다(확인하지 않았다).
로그에는 API 키가 남지 않는다(`app/core/log_redaction.py`가 `OC=` 값을 가린다).

### 다른 PC로 옮기기(서버용 PC: Windows·리눅스·맥)

법령을 다시 수집하거나 임베딩하지 않고 DB(법령·과거 시행본·벡터·회원·대화)와 Neo4j 그래프를 그대로 옮깁니다. 두 덤프 형식은 OS·CPU 종류와 무관합니다.
`ops/` 스크립트는 WSL·리눅스·맥을 스스로 판별합니다(`ops/lib/platform.sh`). 서버에 GPU가 없어도 되지만 질문 임베딩이 CPU에서 돌면 느려질 수 있으니
처음에 계산 질문 하나로 시간을 재 봅니다. 권장: 메모리 32GB, 디스크 여유 60GB 이상.

**1. 서버 준비(한 번)** — 서버 종류에 맞는 것 하나

| | Docker | Ollama | 꺼지지 않게 |
|---|---|---|---|
| Windows | WSL2 Ubuntu 24.04, `/etc/wsl.conf`에 `[boot] systemd=true`, WSL 안에 Docker Engine·compose(`sudo systemctl enable docker`). `%USERPROFILE%\.wslconfig`는 이 PC가 `memory=24GB`, `swap=16GB`, `processors=8`, `vmIdleTimeout=-1` | Ollama for Windows, 사용자 환경 변수 `OLLAMA_HOST=0.0.0.0`, 방화벽에서 `ollama.exe` 들어오는 연결 허용 | 작업 스케줄러에 로그온 시 `conhost.exe --headless wsl.exe -d Ubuntu -e sleep infinity`(이 PC의 "WSL Ubuntu KeepAlive") |
| 리눅스 | Docker Engine·compose 플러그인, `sudo systemctl enable docker` | (가) 호스트에 설치: systemd 서비스에 `OLLAMA_HOST=0.0.0.0`(`systemctl edit ollama`), 방화벽에서 11434를 외부에 닫음. (나) compose 서비스: `.env`에 `COMPOSE_FILE=docker-compose.yml:docker-compose.ollama.yml`, NVIDIA GPU면 그 파일의 `gpus: all` 주석 해제 | 컨테이너는 `restart: unless-stopped`, Ollama는 systemd |
| 맥 | Docker Desktop(설정에서 메모리 16GB 이상, 로그인 시 시작) | Ollama 앱을 맥에 직접 설치(Docker 안에서는 GPU를 못 씀). 설정 불필요: 컨테이너는 `host-gateway`로 닿음 | 시스템 설정에서 잠자기 끄기(또는 `caffeinate -s`), Ollama 로그인 시 시작 |

- 모델: `ollama pull qwen3-embedding:4b`(compose 서비스면 `docker compose up -d ollama && docker compose exec ollama ollama pull qwen3-embedding:4b`).
  ID가 옛 PC와 같은지(`df5bd2e3c74c`) 가져오기 스크립트가 확인합니다. **다르면 옮긴 벡터와 질문 벡터가 맞지 않습니다.**
- 저장소를 clone하고 가상환경을 만듭니다: `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt`(Windows WSL은 이 PC처럼
  `venv-wsl`도 됨, 실행 스크립트가 둘 다 찾음), `sh dev/install-git-hooks.sh`. 맥은 기본 bash 3.2로도 스크립트가 돕니다.
- 같은 장비라도 계산 장치가 바뀌면(NVIDIA → CPU·Metal) 벡터가 미세하게 다를 수 있습니다. GPU 없는 리눅스(CPU)로 옮긴 시험에서는 최솟값이
  0.9954~0.9967(이 PC GPU 0.998)로 기준을 넘었고 조문 검색 결과도 같았습니다(상위 5개 0.832 = 0.832). 대신 검색 1회가 0.33초 → 1.2초로 느려집니다.
  4번의 벡터 검사가 0.995 아래면 `scripts/reindex_vectors.py`로 현행 조문·항을 서버에서 다시 임베딩하고, 전후로 조문 검색 평가셋
  (`evaluation/embedding_probe.py --mode issue`)을 비교합니다.

**2. 옛 PC에서 내보내기**: `./ops/export.sh`(Windows는 WSL에서). `transfer/YYYYMMDD-HHMM/`에 DB 덤프(약 3.5GB), Neo4j 덤프(약 2.4GB), 임베딩
모델 digest, 커밋, 체크섬이 생깁니다(이 PC 6분). Neo4j는 덤프하는 약 1분 동안 멈춥니다. 이 폴더와 `.env`를 USB나 `scp`로 서버 저장소에 복사합니다. `.env`에는 API 키와
비밀값이 있으므로 Git·메신저로 보내지 않고, 회원 정보가 든 덤프도 옮긴 뒤 지웁니다.

**3. 서버에서 가져오기**: `./ops/import.sh transfer/YYYYMMDD-HHMM`(Windows는 WSL에서). 체크섬 → Ollama 모델 digest → DB 복원(이미 법령이 있으면
`--force` 없이는 멈춤) → Neo4j 적재 → `ops/up.sh backend frontend` 순서입니다. 백엔드가 뜰 때 Alembic이 스키마를 최신으로 올립니다.

**4. 열기 전에 확인**

```bash
curl -fsS http://localhost:3001/api/health/ready
docker exec -w /app -e PYTHONPATH=/app tax_backend python scripts/check_vector_identity.py   # 같은 모델이면 최솟값 0.995 이상(옛 PC 0.998)
docker exec -w /app -e PYTHONPATH=/app tax_backend python scripts/audit_law_data.py
```

마지막으로 웹에서 계산 질문 하나와 분석 질문 하나를 보냅니다(분석 질문은 유료 모델 호출). 확인이 끝나면 외부 주소(터널 또는 Tailscale Funnel)를
서버에서 열고(빠른 터널은 Windows `ops/share-tunnel.ps1`, 리눅스·맥 `ops/share-tunnel.sh`), 옛 PC의 서비스는 끕니다(`./ops/down.sh`). 두 PC가 동시에 회원을 받으면 대화와 가입이 갈라집니다. 서버에서도 `./ops/backup-db.sh`를 정기적으로
돌리고(리눅스·맥은 cron, Windows는 작업 스케줄러에서 `wsl -e`) 백업을 서버 밖으로 복사합니다.

## 테스트

> 테스트 도구는 `requirements-dev.txt`에 있습니다(서비스 이미지는 `requirements.txt`만 설치). 테스트는 개발자의 `.env`를 읽지 않고
> DB에 연결하지 않으므로 어느 PC에서나 CI와 같은 결과가 나옵니다(`tests/conftest.py`).
> `.github/workflows/ci.yml`이 push/PR마다 비밀값 검사·컴파일 검사(`compileall`)·전체 테스트를 자동 실행합니다.
> 커밋 전에 API 키나 `.env`의 비밀값(`*KEY*`·`*SECRET*`·`*PASSWORD*`·`*TOKEN*`)이 섞이면 막으려면 clone마다 한 번
> `sh dev/install-git-hooks.sh`를 실행합니다(`scripts/check_secrets.py --staged`, 값은 출력하지 않음).

### 전체 테스트 실행

```bash
pip install -r requirements-dev.txt   # 처음 한 번
python -m pytest -q
```

백엔드 구현 변경 후 현재 코드로 이미지를 재빌드하고 실행합니다. 프런트엔드 변경은 `frontend/`에서
`npm test`와 `npm run build`를 수행합니다. WSL 가상환경의 로컬 단위 검사와 실제 생성/웹/세무 정답 검수를 구분합니다.
마지막 완료 수치는 맨 위 요약을 참고하며 문서만 변경한 작업에서는 전체 테스트 수를 새 실행 결과로 보고하지 않습니다.

### 상세 출력

```bash
pytest -v
```

```
tests/test_parser.py::test_normalize_text_strips_whitespace PASSED
tests/test_parser.py::test_parse_articles_skips_deleted PASSED
tests/test_ingestion.py::test_make_hash_is_deterministic PASSED
tests/test_jwt.py::test_create_access_token_sub_claim PASSED
tests/test_api_auth.py::test_signup_duplicate_email_returns_409 PASSED
...
```

### 특정 파일만 실행

```bash
pytest tests/test_parser.py -v              # XML 파싱 로직
pytest tests/test_ingestion.py -v           # 수집·개정 감지 유틸
pytest tests/test_api_service.py -v         # 국가법령정보 API XML 파싱 (법령 + 법령해석례)
pytest tests/test_interpretation_service.py -v  # 유권해석 수집 파이프라인
pytest tests/test_hybrid_search_priority.py -v  # 법령 위계 우선순위 분류
pytest tests/test_calculator.py -v          # 세금 계산기 공통 세율 구간·공제 로직
pytest tests/test_income_tax.py tests/test_capital_gains.py tests/test_retirement.py tests/test_virtual_asset.py \
       tests/test_inheritance.py tests/test_gift_tax.py tests/test_vat_penalty.py -v   # 세목별 계산기·공식 사례
pytest tests/test_income_tax_chat.py tests/test_capital_gains_chat.py tests/test_inheritance_chat.py \
       tests/test_gift_chat.py tests/test_vat_penalty_chat.py -v   # 채팅 질문 → 계산기 입력·되묻기
pytest tests/test_calculator_engine.py tests/test_tools.py -v   # 계산기·공통 도구 호출
pytest tests/test_citation_guard.py -v      # 답변 인용·수치 검증 후처리
pytest tests/test_tax_schedule.py -v        # 세무 일정 계산
pytest tests/test_jwt.py -v                 # JWT 토큰
pytest tests/test_api_auth.py -v            # 인증 API
pytest tests/test_api_upload.py -v          # 업로드 API
pytest tests/test_api_chat.py -v            # 채팅 API
pytest tests/test_api_law.py -v             # 조문 원문 뷰어 API
pytest tests/test_law_reference.py -v        # 조·항·호·목 법령 참조 파서
pytest tests/test_api_tax_schedule.py -v    # 세무 일정 API
```

### 실패한 테스트만 재실행

```bash
pytest --lf
```

### 테스트 구성

| 파일 | 테스트 대상 | 비고 |
|------|-------------|------|
| `test_parser.py` | XML 파싱, 조문번호 포맷, law_type 태그(법종구분) 파싱 | DB·외부 의존 없음 |
| `test_ingestion.py` | SHA-256 해시, 세목 추론, 개정 감지(`_supersede_stale_versions`) | DB·외부 의존 없음 |
| `test_api_service.py` | 법령/법령해석례 검색·본문조회 XML 파싱 | DB·외부 의존 없음 |
| `test_interpretation_service.py` | 유권해석 수집·세목 추론·본문 조합 | DB·외부 의존 없음 (API/DB mock) |
| `test_hybrid_search_priority.py` | law_type → (우선순위, source_type) 분류 | DB·외부 의존 없음 |
| `test_calculator.py` | 세금 계산기 공통 세율 구간·공제 로직 | 시드 데이터 mock |
| `test_income_tax.py`, `test_capital_gains.py`, `test_retirement.py`, `test_virtual_asset.py`, `test_inheritance.py`, `test_gift_tax.py`, `test_vat_penalty.py` | 세목별 계산 산식·국세청 공식 사례(가상자산은 법조문 산식) | 세율 파라미터 직접 주입 |
| `test_income_tax_chat.py`, `test_capital_gains_chat.py`, `test_inheritance_chat.py`, `test_gift_chat.py`, `test_vat_penalty_chat.py` | 채팅 질문의 계산기 입력 해석·가정·되묻기 | LLM mock |
| `test_chat_calculator_reading.py` | 채팅 점검에서 찾은 해석 오류(보유 N년, 1주택 부정, 같은 해 먼저 양도, 보증금·종교인소득, "가산세 포함 얼마", "한 달 안에")와 6개 세목의 모델 선택 생략 | LLM mock |
| `test_calculator_engine.py`, `test_tools.py` | 공통 도구 선택·계산 실행·사용자 격리·실패 경계 | LLM/DB mock |
| `test_citation_guard.py` | 조문 인용 실존 검증, 계산 금액 일치 검증 | DB·외부 의존 없음 |
| `test_tax_schedule.py` | 사업자 유형별 신고 기한 계산 | DB·외부 의존 없음 |
| `test_jwt.py` | JWT 토큰 생성 및 클레임 검증 | DB·외부 의존 없음 |
| `test_api_auth.py` | 회원가입·로그인 유효성 검사 및 응답 코드 | 서비스 레이어 mock |
| `test_api_upload.py` | 인증 확인(401), 파일 형식 검사(400), 정상 업로드 | 서비스 레이어 mock |
| `test_api_calculator.py` | 인증 확인(401), 유효성 검사(422), 부가세·가산세 계산 응답 | DB mock |
| `test_penalty_option.py` | 세목 계산기의 가산세 옵션·종합소득세의 가상자산 분리과세·채팅 경로 | 세율 파라미터 직접 주입 |
| `test_calculator_finish.py` | 퇴직소득 과세이연·입주권 비과세·비교과세·간주임대료·종교인소득·영세율 가산세·과소신고 신고세액공제 | 세율 파라미터 직접 주입 |
| `test_api_chat.py` | 인증 확인(401), 유효성 검사(422), 계산기 메타데이터·스트리밍 이벤트 | 서비스 레이어 mock |
| `test_api_law.py` | 조문 원문 뷰어 조회(200)·404 | 서비스 레이어 mock |
| `test_law_reference.py` | 조·항·호·목 구조 파싱, 가지번호 구분, 조문번호 정규화 | DB·외부 의존 없음 |
| `test_api_tax_schedule.py` | 인증 확인(401), 사업자 유형별 일정 응답 | 서비스 레이어 mock |

| `test_chat_service.py` | 세목 키워드 매칭(겹침 억제), 평가용 고정 근거 프롬프트 조립, 계산기 메타 | LLM mock |
| `test_past_tax_tables.py` | 2021-01-01부터의 과거 세율표(Alembic 0022) 누진공제 연속성·법정 금액, 그때 없던 규정(주택 2년 미만 단기세율, 사적연금 15% 분리과세, 개편 전 간이과세) | 세율 파라미터 직접 주입 |
| `test_chat_routing.py` | 되묻기 답변의 계산 이어가기, 복합 질문 쟁점의 세목 분리, 과세 사건 날짜(`tax_date`)와 자료 없는 날짜 안내, 참고 계산 스트리밍 저장 | LLM mock |
| `test_hybrid_search.py` | 컨텍스트 포맷, 우선순위 정렬, 조문번호 fast path | DB·임베딩 mock |
| `test_clause_splitter.py` | 조문 항(項) 분할, 분할 대상 판정 | DB·외부 의존 없음 |
| `test_pdf_chunking.py` | PDF 조문 경계 인식 청킹 | DB·외부 의존 없음 |

> API 테스트는 실제 DB·Ollama 없이 실행됩니다. 서비스 레이어를 mock으로 대체하여 HTTP 계층의 동작을 검증합니다.

### 요소별 품질 평가 및 hard negative 검증

```bash
# 합성 파싱·관계·산술 계약과 오답 반례 — DB/모델 불필요
python scripts/evaluate.py run --split all

# 실제 검색/Graph 비교: 미검수 라벨 진단이므로 통과가 아니라 exit 2 예상
python scripts/evaluate.py run --dataset evaluation/datasets/retrieval.json --mode live --include-draft

# 모든 평가 영역 수집. 생성 호출은 --allow-generation으로 별도 허용
python scripts/evaluate.py suite --mode live --include-draft --output evaluation/runs/review-batch
```
새 결과는 Git/Docker 빌드에서 제외되는 `evaluation/runs/`에 보존합니다. 정답 데이터와 관측 결과는 별도 파일이며, 미판정 후보는 오답으로 간주하지 않습니다.
쟁점별 검색 후보 추적은 `python evaluation/issue_retrieval_probe.py /tmp/issue-retrieval.json --all`, 현행 법령 데이터의 읽기 전용 감사는 `python scripts/audit_law_data.py`로 실행할 수 있습니다. 두 진단은 백엔드 컨테이너에서 실행하며 DB를 수정하지 않습니다. 제목 일치 보완은 공식 법률 조문 후보를 최대 2건 추가하며 최종 관련성·시점·주장 검증을 대신하지 않습니다.
출처·기준일·검수 이력이 없는 기존 39문항은 draft로 이관했습니다. 합성 계약 통과를 세무 정답률로 표시하지 않습니다.
답변의 의미·법적 적용은 기준별 인간 검수를 요구하며 키워드/인용 존재만으로 통과시키지 않습니다. 반복 실행은 `--repeat N`, 동일 데이터셋 비교는 `compare`를 사용합니다.
기존 `eval_rag.py`·`eval_graph_rag.py`는 제거했습니다. 실행 명령은 `scripts/evaluate.py`로 통일하고, CLI 구현은 `evaluation/cli.py`에 둡니다. 과거 결과 파일은 보존합니다.
스키마·판정 기준·검수·재현 방법은 [평가 파이프라인 문서](../evaluation/README.md)를 참고하세요.

### 에이전트 모드 평가(실험)

```bash
# 프롬프트 주입 회귀(무료: 지시를 따르는 가짜 모델·모두 승인하는 가짜 Judge, 코드 방어 문항이 뚫리면 exit 1)
python evaluation/agent_injection.py --output evaluation/runs/agent-injection/free

# 정답셋·채팅 계산을 에이전트로(유료, --yes-paid 없이는 예상 호출 수만 출력)
python evaluation/gold_eval.py --mode agent --repeat 3 --split dev --limit 10 --output evaluation/runs/gold-agent/<이름>
python -m evaluation.chat_flexibility --mode agent --repeat 3 --output evaluation/runs/chat-flexibility-agent/<이름>

# 저장된 두 실행 비교(무료): Wilson 구간, McNemar 정확검정, 부트스트랩 차이 구간, 시간·비용
python evaluation/compare_modes.py --a evaluation/runs/gold/<워크플로> --b evaluation/runs/gold-agent/<에이전트> --split dev --output evaluation/runs/compare/<이름>
```

## 환경 변수

| 변수명 | 필수 | 기본값 | 설명 |
|--------|------|--------|------|
| `DATABASE_URL` | ✅ | `postgresql://postgres:postgres@localhost:5432/tax_db` | PostgreSQL 연결 URL |
| `JWT_SECRET` | ✅ | — | JWT 서명 비밀키 (32바이트 이상 권장) |
| `JWT_EXPIRE_MIN` | — | `1440` | JWT 만료 시간 (분, 기본 24시간) |
| `COOKIE_SECURE` | — | `false` | `true` 설정 시 HTTPS 전용 쿠키 (운영 환경에서 활성화) |
| `OLLAMA_BASE_URL` | — | `http://localhost:11434` | FastAPI 기준 Ollama 주소. WSL2 Docker 개발환경은 Windows 게이트웨이, 운영 Compose는 `http://ollama:11434` 권장 |
| `CHAT_MODEL` | — | `qwen3.5:9b` | 코드 기본값. 현행 서비스는 `openai/gpt-6-luna` 명시; 10개 작업이 상속 |
| `LLM_TASK_<작업명>_PROVIDER` | — | `LLM_PROVIDER` 값 | 각 AI 작업의 provider 독립 선택 |
| `LLM_TASK_<작업명>_MODEL` | — | `CHAT_MODEL` 값 | 각 AI 작업의 모델 독립 선택 |
| `LLM_TASK_<작업명>_REASONING_EFFORT` | — | Luna 작업별 `none`/`low` | 원격 추론 수준; 모델 지원값 사용 |
| `LLM_TASK_<작업명>_THINK_ENABLED` | — | `THINK_ENABLED` 값 | 로컬 Ollama thinking 여부 |
| `LLM_TASK_<작업명>_BASE_URL`·`API_KEY`·`TIMEOUT_SEC`·`TEMPERATURE`·`MAX_TOKENS` | — | 공통 설정 또는 호출값 | 작업별 연결·출력 설정 |
| `CHAT_ANSWER_MODE` | — | `direct` | 채팅 분석 답변 방식. `direct`: 질문으로 한 번 검색하고 2026-09-27 지시문으로 결론을 먼저 쓰는 답변 한 번(검사는 근거 패널에 표시만, 막지 않음). `verified`: 쟁점별 검색과 주장 검사·Judge를 통과한 주장만 공개(12-05 이전 기본값). 계산기·원문·문서 조회·과거 법령 경로는 두 방식이 같다 |
| `MCP_TOKEN` | MCP HTTP 사용 시 | 없음 | `tax_mcp`(MCP Streamable HTTP)의 Bearer 토큰, 24자 이상. 비어 있으면 그 서비스만 시작하지 않는다 |
| `AGENT_DECIDER` | — | `json` | 실험 에이전트 모드의 행동 선택 방식: `json`(구조화 출력) 또는 `native`(provider tool calling). 채팅에는 아직 연결되지 않음 |
| `AGENT_MAX_STEPS`·`AGENT_MAX_SUBMISSIONS`·`AGENT_TIME_LIMIT_SEC`·`AGENT_MAX_COST` | — | `12`·`2`·`240`·`0`(제한 없음) | 에이전트 한 질문의 단계·제출·시간·provider 보고 비용 한도 |
| `AGENT_OUTSIDE_LAW` | — | `true` | 에이전트의 `read_article`이 저장된 세법에 없는 법령(민법 등)의 지목된 조문을 국가법령정보 API에서 읽을지. 법령명만 밖으로 나가며 `LAW_API_KEY`가 필요하다 |
| `AGENT_LIVE_INTERPRETATIONS` | — | `true` | 에이전트에 법제처 해석례 검색·읽기 도구(`search_interpretations`·`read_interpretation`)를 줄지. 검색 키워드가 국가법령정보 API로 나가며 `LAW_API_KEY`가 필요하다. 정답셋 평가(`gold_eval.py`)는 `--live-interpretations`를 주지 않으면 끈다 |
| `AGENT_PROVISIONAL` | — | `false` | 에이전트가 근거로 확정되지 않은 법적 결론을 답 없음 대신 "잠정 결론(공식 근거로 확정되지 않은 해석 의견)"으로 표시해 내보낼지. Judge만 보류했고 반박하지 않았으며 코드 검사에 걸리지 않은 결론만 해당하고, 세액·수치는 내보내지 않는다. 평가는 `gold_eval.py --provisional` |
| `LLM_PROVIDER` | — | `ollama` | 코드 기본값. 현행 서비스는 `openrouter` 명시. `openai`·`openai-compatible`도 지원 |
| `LLM_BASE_URL` | — | provider별 기본값 | OpenRouter 사용 시 `https://openrouter.ai/api/v1` |
| `OPENROUTER_API_KEY` | OpenRouter 사용 시 | — | OpenRouter 인증 키. 실제 `.env`에만 입력 |
| `EMBED_MODEL` | — | `qwen3-embedding:4b` | 임베딩 모델명 |
| `EMBEDDING_PROVIDER` | — | `ollama` | 임베딩 provider. `ollama` 또는 `openai-compatible` |
| `EMBEDDING_BASE_URL` | — | Ollama 주소 | 활성 임베딩 provider 주소 |
| `SEARCH_LEXICAL_BACKEND` | — | `bm25` | 공식 현행 쟁점 키워드 검색; `trigram`은 기존 경로 |
| `SEARCH_BM25_TITLE_WEIGHT` | — | `2` | 제목/본문 BM25의 제목 가중치 |
| `SEARCH_RRF_K` · `SEARCH_LEXICAL_WEIGHT` | — | `10` · `0.5` | BM25 경로 RRF 상수·키워드 가중치 |
| `SEARCH_FUZZY_ENABLED` · `SEARCH_REGEX_ENABLED` · `SEARCH_MMR_ENABLED` | — | `true` | 쟁점 검색의 개별 알고리즘 활성화 |
| `SEARCH_MMR_LAMBDA` | — | `0.85` | 순위 관련성과 중복도 비중 |
| `GRAPH_RAG_ENABLED` | — | `false` | 코드 기본 비활성, 사용 환경에서 현행 Graph 보충 활성화 |
| `ANSWER_JUDGE_MODE` | — | `shadow` | 의미 평가 모드. 법적 주장 등은 shadow에서도 의미 검사를 공개 조건으로 사용 |
| `CLAIM_SIGNAL_GATE` | — | `judge` | 단어 기반 추정 검사(세목·주체·범위 표현)를 Judge 확인 지점으로 전달(`judge`)하거나 직접 차단(`block`, 이전 동작) |
| `THINK_ENABLED` | — | `false` | Qwen3 계열 모델의 Think 모드 활성화 |
| `OLLAMA_NUM_CTX` | — | `4096` | 모든 chat 호출의 컨텍스트 길이 — 12GB GPU에서 생성·임베딩 동시 적재를 위한 기본값 |
| `OLLAMA_KEEP_ALIVE_SEC` | — | `-1` | Ollama 채팅 LLM의 유휴 언로드 대기시간(초). 임베딩 요청에는 적용하지 않음 |
| `EMBED_DIM` | — | `2560` | 임베딩 차원 수 (모델과 DB 일치 필수) |
| `SIMILARITY_THRESHOLD` | — | `0.4` | 검색 결과 최소 유사도 (0~1, 낮출수록 더 많은 결과 반환) |
| `MAX_UPLOAD_MB` | — | `50` | 사용자 문서 업로드 최대 크기 (MB) |
| `TAVILY_API_KEY` | — | — | Tavily 검색 API 키 (없으면 웹검색 생략) |
| `LAW_API_KEY` | — | — | 국가법령정보 Open API 키 (법령 수집 시 필요) |

## 트러블슈팅

### Windows Ollama에 WSL2/Docker 백엔드가 연결되지 않음

```text
httpx.ConnectError: [Errno 111] Connection refused
urllib.error.URLError: <urlopen error [Errno 111] Connection refused>
```

**원인**: Windows, WSL2, Docker 컨테이너는 각각 네트워크 경계가 다릅니다. 특히 WSL2 NAT
환경에서 `localhost`는 호출 주체 자신을 가리키므로, Windows에서 실행 중인 Ollama에 도달하지
못합니다. `host.docker.internal`도 Docker 실행 방식에 따라 Windows가 아니라 WSL/Docker
호스트 게이트웨이를 가리킬 수 있습니다.

다음 순서로 어느 네트워크 구간에서 실패하는지 확인합니다.

```powershell
# 1. Windows: Ollama 프로세스와 API 확인
Get-Process ollama
Invoke-RestMethod http://localhost:11434/api/tags
```

```bash
# 2. WSL2: Windows 게이트웨이 탐지 및 API 확인
WINDOWS_HOST_IP="$(ip -4 route show default | awk 'NR == 1 { print $3 }')"
curl --connect-timeout 3 "http://${WINDOWS_HOST_IP}:11434/api/tags"

# 3. 정상 실행 스크립트로 주소 재탐지 및 컨테이너 재생성
bash ops/up.sh

# 4. 컨테이너: 별칭, 실제 환경변수와 연결 확인
docker exec tax_backend getent hosts ollama.windows.host
docker exec tax_backend printenv OLLAMA_BASE_URL
docker exec tax_backend python -c "
import os, urllib.request
base = os.environ['OLLAMA_BASE_URL'].rstrip('/')
print(urllib.request.urlopen(base + '/api/tags', timeout=5).status)
"
```

Windows에서는 정상인데 WSL2에서 실패한다면 Ollama가 loopback에만 바인딩됐을 가능성이 있습니다.
Windows 사용자 환경변수에 `OLLAMA_HOST=0.0.0.0:11434`를 설정하고 Ollama를 완전히 재시작합니다.
외부 인터페이스 바인딩 시에는 Windows 방화벽에서 11434 포트를 공용망 전체에 노출하지 말고
Docker/WSL 사설 네트워크로 접근 범위를 제한합니다.

```powershell
[Environment]::SetEnvironmentVariable("OLLAMA_HOST", "0.0.0.0:11434", "User")
```

연결은 되지만 모델 호출이 실패하면 필수 모델을 확인합니다.

```bash
ollama list
ollama pull qwen3-embedding:4b
```

`ops/up.sh`는 WSL 게이트웨이 IP 변경을 자동 반영하고(리눅스·맥은 `host-gateway`), Ollama 연결 또는 필수 모델
검사에 실패하면 불완전한 상태로 Compose를 실행하지 않습니다. 시작한 뒤 백엔드 컨테이너에서 Ollama가 보이지 않으면 경고합니다.
Ollama를 Compose 서비스로 실행하려면 `.env`에 `COMPOSE_FILE=docker-compose.yml:docker-compose.ollama.yml`을 둡니다
(아래 "다른 PC로 옮기기").

### 백엔드가 Alembic 오류로 계속 재시작됨

```
tax_backend  Restarting
FAILED: alembic upgrade head
```

백엔드는 마이그레이션 성공 후에만 FastAPI를 시작합니다. 따라서 migration SQL, DB 권한,
revision 그래프에 문제가 있으면 의도적으로 서버 시작을 중단합니다.

```bash
# 1. 실제 마이그레이션 오류 확인
docker compose logs --tail=150 backend

# 2. 코드가 가진 최신 revision 확인
docker compose run --rm backend alembic heads

# 3. DB에 적용된 revision 확인(백엔드가 실행 중일 때)
docker exec tax_backend alembic current

# 4. 미적용 revision 수동 재실행
docker compose run --rm backend alembic upgrade head
```

다음과 같은 임시 복구는 데이터와 코드의 실제 스키마를 불일치시키므로 사용하지 않습니다.

```text
alembic_version 테이블 직접 UPDATE
문제가 발생한 revision 파일 삭제
기존 db/migrations/*.sql 수동 재실행
운영 DB 볼륨 삭제 후 재생성
```

새 revision이 여러 갈래로 생성되어 `Multiple head revisions`가 발생했다면 먼저 그래프를
확인하고 merge revision을 생성합니다.

```bash
docker compose run --rm backend alembic heads
docker compose run --rm backend alembic merge heads -m "merge migration heads"
docker compose run --rm backend alembic upgrade head
```

> 최초 `20260719_0001` baseline은 기존 SQL 기반 DB를 채택하기 위한 마이그레이션이므로
> 데이터 보호를 위해 파괴적인 downgrade를 지원하지 않습니다. 이후 revision은 가능한 경우
> 명시적인 `downgrade()`를 함께 작성합니다.

### pgvector 확장 오류
```
could not open extension control file ... vector.control
```
```bash
# pgvector가 포함된 이미지로 실행 (docker-compose.yml 기준)
docker compose up -d
# pgvector/pgvector:pg17 이미지 사용 확인
```

### PostgreSQL 연결 오류 (포트 확인)
```
ConnectionRefusedError: [Errno 111] Connect call failed ('127.0.0.1', 5432)
```
```
# docker-compose.yml에서 호스트 포트는 5433
# .env의 DATABASE_URL 포트를 5433으로 설정
DATABASE_URL=postgresql://postgres:postgres@localhost:5433/tax_db
```

### 임베딩 차원 불일치
```
ValueError: 임베딩 차원 불일치: 예상 2560, 실제 768
```
```bash
# .env의 EMBED_MODEL과 DB VECTOR(2560)이 일치하는지 확인
# 모델 변경 시 DB를 재초기화하거나 EMBED_DIM을 맞춰야 함
```

### 예전 개발 중 문제 해결 기록

답변을 로컬 Ollama로 만들던 시기(2026-07~09)의 문제와 해결 기록 9건(모델 재적재, 분류 LLM, 웹검색 임계값, 긴 조문 희석, 조문번호 직접 조회, PDF 청킹, `num_predict` 잘림, 반복 평가, provider 종속)은 [보관 기록](ai/archive/2026-09/SETUP_dev_history.md)으로 옮겼다.

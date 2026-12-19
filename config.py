"""
config.py — 환경변수 중앙 관리
모든 설정값은 여기서만 읽어서, 다른 모듈은 이 파일만 import합니다.
"""
import os
import math
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()

# ── DB ─────────────────────────────────────────────────────────
DATABASE_URL: str = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/tax_db",
)

# ── 생성 LLM (Ollama, OpenRouter 또는 OpenAI 호환 서버) ───────────────
LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "ollama").lower()
# Remote model providers a task can choose with LLM_TASK_<NAME>_PROVIDER: default address and key variable.
# All but anthropic speak the OpenAI chat format; their differences live in openai_compatible.py.
REMOTE_LLM_PROVIDERS: dict[str, tuple[str, str]] = {
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "anthropic": ("https://api.anthropic.com", "ANTHROPIC_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "deepseek": ("https://api.deepseek.com", "DEEPSEEK_API_KEY"),
    "glm": ("https://api.z.ai/api/paas/v4", "GLM_API_KEY"),
    "qwen": ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "QWEN_API_KEY"),
}
LLM_PROVIDERS = frozenset(REMOTE_LLM_PROVIDERS) | {"ollama", "openai-compatible"}
PROVIDER_API_KEYS: dict[str, str] = {name: os.getenv(env, "") for name, (_, env) in REMOTE_LLM_PROVIDERS.items()}
LLM_BASE_URL: str = os.getenv(
    "LLM_BASE_URL", REMOTE_LLM_PROVIDERS.get(LLM_PROVIDER, ("http://localhost:8000/v1",))[0])
LLM_API_KEY: str = os.getenv("LLM_API_KEY", "local")
OPENROUTER_API_KEY: str = PROVIDER_API_KEYS["openrouter"]
OPENAI_API_KEY: str = PROVIDER_API_KEYS["openai"]
ANTHROPIC_API_KEY: str = PROVIDER_API_KEYS["anthropic"]
LLM_TIMEOUT_SEC: float = float(os.getenv("LLM_TIMEOUT_SEC", "180"))
# Paid/remote providers always have an output budget (including reasoning tokens).
LLM_REMOTE_MAX_TOKENS: int = int(os.getenv("LLM_REMOTE_MAX_TOKENS", "8192"))
# OpenRouter caps only the free ":free" model variants (20 requests per minute); paid models have no
# platform request cap. Pacing every paid call to 18/min made parallel issue calls wait 3.3 s each.
OPENROUTER_REQUESTS_PER_MINUTE: int = int(os.getenv("OPENROUTER_REQUESTS_PER_MINUTE", "18"))
OPENROUTER_PAID_REQUESTS_PER_MINUTE: int = int(os.getenv("OPENROUTER_PAID_REQUESTS_PER_MINUTE", "0"))
if OPENROUTER_REQUESTS_PER_MINUTE < 0 or OPENROUTER_PAID_REQUESTS_PER_MINUTE < 0:
    raise ValueError("OPENROUTER_REQUESTS_PER_MINUTE values must be nonnegative")
if LLM_REMOTE_MAX_TOKENS <= 0:
    raise ValueError("LLM_REMOTE_MAX_TOKENS must be positive")
LLM_DEVICE: str = os.getenv("LLM_DEVICE", "auto").lower()

# ── Ollama (임베딩 및 기존 생성 LLM 호환) ─────────────────────
OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
CHAT_MODEL: str      = os.getenv("CHAT_MODEL",  "qwen3.5:9b")          # LLM
LLM_TASK_NAMES = (
    "answer", "history_answer", "query_classification",
    "tool_selection", "document_classification", "question_planning", "answer_judge", "fact_reading",
    "agent", "evaluation_judge",
)
_DEFAULT_EFFORT = {
    "answer": "low", "history_answer": "low",
    "query_classification": "low", "tool_selection": "low", "document_classification": "none",
    "question_planning": "low", "answer_judge": "low", "fact_reading": "low",
    "agent": "low", "evaluation_judge": "low",
}
_VALID_EFFORT = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}


@dataclass(frozen=True)
class LLMTaskSettings:
    provider: str
    model: str
    base_url: str
    timeout_sec: float
    reasoning_effort: str | None
    think_enabled: bool
    temperature: float | None
    max_tokens: int | None
    api_key: str = field(repr=False)


def _task_settings(name: str) -> LLMTaskSettings:
    prefix = f"LLM_TASK_{name.upper()}_"
    provider = os.getenv(prefix + "PROVIDER", LLM_PROVIDER).lower()
    if name == "evaluation_judge" and os.getenv("GOLD_JUDGE_MODEL", "").strip() and not os.getenv(prefix + "MODEL"):
        # Older name for the evaluation judge model, an OpenRouter model id.
        provider = os.getenv(prefix + "PROVIDER", "openrouter").lower()
    if provider not in LLM_PROVIDERS:
        raise ValueError(f"Unsupported {prefix}PROVIDER: {provider}")
    model = os.getenv(prefix + "MODEL", (os.getenv("GOLD_JUDGE_MODEL", "").strip() if name == "evaluation_judge" else "")
                      or CHAT_MODEL)
    default_url = OLLAMA_BASE_URL if provider == "ollama" else (
        LLM_BASE_URL if provider == LLM_PROVIDER else
        REMOTE_LLM_PROVIDERS.get(provider, ("http://localhost:8000/v1",))[0]
    )
    base_url = os.getenv(prefix + "BASE_URL", default_url)
    default_key = PROVIDER_API_KEYS.get(provider, LLM_API_KEY)
    effort_default = (
        _DEFAULT_EFFORT[name] if model in {"openai/gpt-6-luna", "gpt-6-luna"} else
        "minimal" if model in {"openai/gpt-5-nano", "gpt-5-nano"} else ""
    )
    effort = os.getenv(prefix + "REASONING_EFFORT", effort_default).lower() or None
    if effort is not None and effort not in _VALID_EFFORT:
        raise ValueError(f"Unsupported {prefix}REASONING_EFFORT: {effort}")
    timeout = float(os.getenv(prefix + "TIMEOUT_SEC", str(LLM_TIMEOUT_SEC)))
    max_tokens_raw = os.getenv(prefix + "MAX_TOKENS", "")
    max_tokens = int(max_tokens_raw) if max_tokens_raw else None
    temperature_raw = os.getenv(prefix + "TEMPERATURE", "")
    temperature = float(temperature_raw) if temperature_raw else None
    if timeout <= 0 or (max_tokens is not None and max_tokens <= 0):
        raise ValueError(f"{prefix}TIMEOUT_SEC and MAX_TOKENS must be positive")
    return LLMTaskSettings(
        provider=provider, model=model, base_url=base_url, timeout_sec=timeout,
        reasoning_effort=effort,
        think_enabled=os.getenv(prefix + "THINK_ENABLED", str(THINK_ENABLED)).lower() == "true",
        temperature=temperature, max_tokens=max_tokens,
        api_key=os.getenv(prefix + "API_KEY", default_key),
    )


EMBED_MODEL: str     = os.getenv("EMBED_MODEL", "qwen3-embedding:4b")  # 임베딩
EMBEDDING_PROVIDER: str = os.getenv("EMBEDDING_PROVIDER", "ollama").lower()
EMBEDDING_BASE_URL: str = os.getenv("EMBEDDING_BASE_URL", OLLAMA_BASE_URL)
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", EMBED_MODEL)
EMBEDDING_DEVICE: str = os.getenv("EMBEDDING_DEVICE", "auto").lower()
EMBEDDING_TIMEOUT_SEC: float = float(os.getenv("EMBEDDING_TIMEOUT_SEC", "300"))
THINK_ENABLED: bool  = os.getenv("THINK_ENABLED", "false").lower() == "true"  # 기본 비활성화

# Call sites select a fixed task name; arbitrary request input cannot choose a provider.
LLM_TASK_SETTINGS: dict[str, LLMTaskSettings] = {name: _task_settings(name) for name in LLM_TASK_NAMES}

# Independent gold calibration is required before enabling semantic release gates.
ANSWER_JUDGE_MODE = os.getenv("ANSWER_JUDGE_MODE", "shadow").lower()
if ANSWER_JUDGE_MODE not in {"shadow", "enforce"}:
    raise ValueError("ANSWER_JUDGE_MODE must be shadow or enforce")
# Agent mode (experimental, ADR-084): not used by the chat unless selected; the limits stop a run.
AGENT_DECIDER = os.getenv("AGENT_DECIDER", "json").lower()   # json: structured output, native: provider tool calls
if AGENT_DECIDER not in {"json", "native"}:
    raise ValueError("AGENT_DECIDER must be json or native")
AGENT_MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "12"))
AGENT_MAX_SUBMISSIONS = int(os.getenv("AGENT_MAX_SUBMISSIONS", "2"))
AGENT_TIME_LIMIT_SEC = float(os.getenv("AGENT_TIME_LIMIT_SEC", "240"))
AGENT_MAX_COST = float(os.getenv("AGENT_MAX_COST", "0"))     # provider-reported cost per question; 0 = no limit
# read_article may read a named article of a law the database does not hold from the official law API.
AGENT_OUTSIDE_LAW = os.getenv("AGENT_OUTSIDE_LAW", "true").lower() == "true"
# The agent may search and read 법제처 interpretations through the official law API (two more tools).
AGENT_LIVE_INTERPRETATIONS = os.getenv("AGENT_LIVE_INTERPRETATIONS", "true").lower() == "true"
# Show a legal conclusion the sources do not settle as a labelled provisional opinion instead of no answer.
AGENT_PROVISIONAL = os.getenv("AGENT_PROVISIONAL", "false").lower() == "true"
if AGENT_MAX_STEPS <= 0 or AGENT_MAX_SUBMISSIONS <= 0 or AGENT_TIME_LIMIT_SEC <= 0 or AGENT_MAX_COST < 0:
    raise ValueError("AGENT_MAX_STEPS, AGENT_MAX_SUBMISSIONS and AGENT_TIME_LIMIT_SEC must be positive")
# Checks that guess meaning from words (claim_verification.SIGNAL_CHECKS) are
# verified by the claim Judge ("judge") or withhold claims directly ("block").
CLAIM_SIGNAL_GATE = os.getenv("CLAIM_SIGNAL_GATE", "judge").lower()
if CLAIM_SIGNAL_GATE not in {"judge", "block"}:
    raise ValueError("CLAIM_SIGNAL_GATE must be judge or block")
# Rates/thresholds/periods absent from the cited text: "signal" (the Judge confirms) until the official-answer
# set measures how often it flags correct claims; "block" withholds on its own.
CLAIM_FIGURE_GATE = os.getenv("CLAIM_FIGURE_GATE", "signal").lower()
if CLAIM_FIGURE_GATE not in {"signal", "block"}:
    raise ValueError("CLAIM_FIGURE_GATE must be signal or block")

# Calibrated abstention (evaluation/abstention_calibration.py). Empty = not calibrated, no effect.
# An answer whose risk score is above the threshold gets a notice ("notice") or is withheld ("hold").
_risk = os.getenv("ANSWER_RISK_THRESHOLD", "").strip()
ANSWER_RISK_THRESHOLD: float | None = float(_risk) if _risk else None
ANSWER_RISK_SCORE = os.getenv("ANSWER_RISK_SCORE", "combined").lower()
if ANSWER_RISK_SCORE not in {"combined", "uncovered", "withheld", "unanswered", "flagged"}:
    raise ValueError("ANSWER_RISK_SCORE is not a known score")
ANSWER_RISK_ACTION = os.getenv("ANSWER_RISK_ACTION", "notice").lower()
if ANSWER_RISK_ACTION not in {"notice", "hold"}:
    raise ValueError("ANSWER_RISK_ACTION must be notice or hold")

# Delegated provisions: a statute article that leaves a requirement to the enforcement decree brings the decree
# articles that cite it ("법 제89조…") into the issue's evidence, ranked by similarity to the question.
SEARCH_DELEGATION_ENABLED = os.getenv("SEARCH_DELEGATION_ENABLED", "true").lower() in {"1", "true", "yes"}
SEARCH_DELEGATION_LIMIT = int(os.getenv("SEARCH_DELEGATION_LIMIT", "2"))


# 모든 chat 모델 호출에서 동일한 num_ctx를 사용해야 함 — 값이 다르면
# Ollama가 요청마다 모델을 리로드하여 호출당 4~10초가 추가됨
OLLAMA_NUM_CTX: int = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
# 유휴 시 모델 언로드 금지 (-1) — 5분 유휴 후 콜드 스타트(27~48초) 방지
OLLAMA_KEEP_ALIVE: int = int(os.getenv("OLLAMA_KEEP_ALIVE_SEC", "-1"))
# Ollama 임베딩 모델을 마지막 사용 뒤 올려 두는 시간(초). Ollama 기본 5분이 지나면 다음 첫 질문이 재적재로
# 6.4초 늦어졌다(2026-11-07). 그래픽 메모리 약 3.4GB를 그동안 쓴다. -1은 Ollama가 멈출 때까지.
EMBEDDING_KEEP_ALIVE: int = int(os.getenv("EMBEDDING_KEEP_ALIVE_SEC", "3600"))

# ── RAG 파라미터 ────────────────────────────────────────────────
CHUNK_SIZE: int         = 800
CHUNK_OVERLAP: int      = 100
TOP_K: int              = 5
MEMORY_TURNS: int       = 3     # 채팅 메모리 최근 N 턴
# How the chat writes an analysis answer. direct (default): one conclusion-first answer over the search results with the
# 2026-09-27 prompt; the checks are shown beside it and withhold nothing. verified: the claim workflow (checks, Judge, release).
CHAT_ANSWER_MODE: str   = os.getenv("CHAT_ANSWER_MODE", "direct").lower()
if CHAT_ANSWER_MODE not in {"direct", "verified"}:
    raise ValueError("CHAT_ANSWER_MODE must be direct or verified")
GRAPH_RAG_ENABLED: bool = os.getenv("GRAPH_RAG_ENABLED", "false").lower() == "true"
HISTORY_GRAPH_RAG_ENABLED: bool = os.getenv("HISTORY_GRAPH_RAG_ENABLED", "false").lower() == "true"
GRAPH_TIMEOUT_SEC: float = float(os.getenv("GRAPH_TIMEOUT_SEC", "3"))
# Issues whose sufficiency check and answer run at once. A plan has up to 12 issues; with 4, the fifth
# waited for a free slot (2026-11-07: about 19 s of a 103 s answer). Each slot is one model call.
ANSWER_ISSUE_CONCURRENCY: int = int(os.getenv("ANSWER_ISSUE_CONCURRENCY", "8"))
NEO4J_URI: str = os.getenv("NEO4J_URI", "bolt://neo4j:7687")
NEO4J_USER: str = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD: str = os.getenv("NEO4J_PASSWORD", "")
NEO4J_DATABASE: str = os.getenv("NEO4J_DATABASE", "neo4j")
SIMILARITY_THRESHOLD: float = float(os.getenv("SIMILARITY_THRESHOLD", "0.4"))
SEARCH_QUERY_INSTRUCTION_ENABLED: bool = os.getenv("SEARCH_QUERY_INSTRUCTION_ENABLED", "false").lower() in {"1", "true", "yes"}
SEARCH_LEXICAL_BACKEND: str = os.getenv('SEARCH_LEXICAL_BACKEND', 'bm25')
SEARCH_BM25_REFRESH_SEC: float = float(os.getenv('SEARCH_BM25_REFRESH_SEC', '60'))
SEARCH_BM25_TITLE_WEIGHT: float = float(os.getenv('SEARCH_BM25_TITLE_WEIGHT', '2'))
SEARCH_RRF_K: int = int(os.getenv('SEARCH_RRF_K', '10'))
SEARCH_LEXICAL_WEIGHT: float = float(os.getenv('SEARCH_LEXICAL_WEIGHT', '0.5'))
SEARCH_EMBED_CACHE_TTL_SEC: float = float(os.getenv('SEARCH_EMBED_CACHE_TTL_SEC', '600'))
SEARCH_EMBED_CACHE_SIZE: int = int(os.getenv('SEARCH_EMBED_CACHE_SIZE', '512'))
SEARCH_FUZZY_ENABLED: bool = os.getenv('SEARCH_FUZZY_ENABLED', 'true').lower() in {'1', 'true', 'yes'}
SEARCH_REGEX_ENABLED: bool = os.getenv('SEARCH_REGEX_ENABLED', 'true').lower() in {'1', 'true', 'yes'}
SEARCH_MMR_ENABLED: bool = os.getenv('SEARCH_MMR_ENABLED', 'true').lower() in {'1', 'true', 'yes'}
SEARCH_MMR_LAMBDA: float = float(os.getenv('SEARCH_MMR_LAMBDA', '0.85'))
if not math.isfinite(SEARCH_MMR_LAMBDA) or not 0 <= SEARCH_MMR_LAMBDA <= 1:
    raise ValueError('SEARCH_MMR_LAMBDA must be between 0 and 1')
if SEARCH_LEXICAL_BACKEND not in {'bm25', 'trigram'}:
    raise ValueError("SEARCH_LEXICAL_BACKEND must be either 'bm25' or 'trigram'")
if (not all(math.isfinite(v) for v in (SEARCH_BM25_REFRESH_SEC, SEARCH_EMBED_CACHE_TTL_SEC,
                                     SEARCH_BM25_TITLE_WEIGHT, SEARCH_LEXICAL_WEIGHT))
        or SEARCH_BM25_TITLE_WEIGHT < 0
        or SEARCH_BM25_REFRESH_SEC <= 0 or SEARCH_EMBED_CACHE_TTL_SEC < 0 or SEARCH_EMBED_CACHE_SIZE < 0):
    raise ValueError('Search refresh must be positive; cache limits must be nonnegative')
if SEARCH_RRF_K < 1 or not 0 < SEARCH_LEXICAL_WEIGHT <= 1:
    raise ValueError('RRF k must be positive and lexical weight must be in (0, 1]')

# ── 업로드 제한 ─────────────────────────────────────────────────
MAX_UPLOAD_MB: int = int(os.getenv("MAX_UPLOAD_MB", "50"))  # 사용자 문서 최대 크기 (MB)

# ── 임베딩 차원 ─────────────────────────────────────────────────
# qwen3-embedding:4b = 2560차원 → init_db.sql도 함께 수정 필요
EMBED_DIM: int = 2560

if EMBEDDING_PROVIDER not in {"ollama", "openai-compatible"}:
    raise ValueError("EMBEDDING_PROVIDER must be either 'ollama' or 'openai-compatible'")
for name, value in {
    "LLM_DEVICE": LLM_DEVICE,
    "EMBEDDING_DEVICE": EMBEDDING_DEVICE,
}.items():
    if value not in {"auto", "cpu", "gpu"}:
        raise ValueError(f"{name} must be one of 'auto', 'cpu', or 'gpu'")

# ── 쿠키 보안 ───────────────────────────────────────────────────
COOKIE_SECURE: bool = os.getenv("COOKIE_SECURE", "false").lower() == "true"

# ── 공유 링크 보호 ──────────────────────────────────────────────
# Each answer costs 10-20 paid model calls; 0 means no limit (usage_limits.py).
CHAT_DAILY_LIMIT_PER_USER: int = int(os.getenv("CHAT_DAILY_LIMIT_PER_USER", "20"))
CHAT_DAILY_LIMIT_TOTAL: int = int(os.getenv("CHAT_DAILY_LIMIT_TOTAL", "0"))
if CHAT_DAILY_LIMIT_PER_USER < 0 or CHAT_DAILY_LIMIT_TOTAL < 0:
    raise ValueError("CHAT_DAILY_LIMIT values must be nonnegative")
# When set, sign-up requires this code, so only the people given it can create accounts.
SIGNUP_INVITE_CODE: str = os.getenv("SIGNUP_INVITE_CODE", "")
# Trial accounts for visitors without an invite (portfolio demo): one per click, few questions.
GUEST_ENABLED: bool = os.getenv("GUEST_ENABLED", "true").lower() == "true"
GUEST_DAILY_LIMIT: int = int(os.getenv("GUEST_DAILY_LIMIT", "3"))
GUEST_ACCOUNTS_PER_CLIENT_PER_DAY: int = int(os.getenv("GUEST_ACCOUNTS_PER_CLIENT_PER_DAY", "3"))
GUEST_RETENTION_DAYS: int = int(os.getenv("GUEST_RETENTION_DAYS", "1"))

# ── JWT ────────────────────────────────────────────────────────
JWT_SECRET: str     = os.environ.get("JWT_SECRET", "")
if not JWT_SECRET:
    raise ValueError("JWT_SECRET 환경변수가 설정되지 않았습니다. .env 파일을 확인하세요.")
JWT_ALGORITHM: str  = "HS256"
JWT_EXPIRE_MIN: int = int(os.getenv("JWT_EXPIRE_MIN", "1440"))  # 기본 24시간

# ── Tavily ─────────────────────────────────────────────────────
TAVILY_API_KEY: str = os.getenv("TAVILY_API_KEY", "")

# ── 국가법령정보 Open API ────────────────────────────────────────
# 발급: https://www.law.go.kr/LSO/openApi/openApiIntroPage.do
LAW_API_KEY: str = os.getenv("LAW_API_KEY", "")

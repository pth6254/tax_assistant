# 세션 인수인계

맨 위의 "현재 인계"는 항상 최신 하나만 두고 60줄을 넘기지 않는다. 세션을 마칠 때 덮어쓰고, 끝난 세션 기록은 아래에 날짜별로 둔다.
이 파일이 300줄을 넘으면 오래된 세션 기록부터 [archive/](archive)로 옮긴다(`tests/test_doc_sizes.py`가 검사한다).
작성 형식과 다른 문서와의 역할 구분은 [AGENTS.md](../../AGENTS.md#문서-역할과-작성-형식)를 따른다.
2026-11-08까지의 인계와 세션 기록: [archive/HANDOFF_until_2026-11-08.md](archive/HANDOFF_until_2026-11-08.md).

## 현재 인계 — 2026-12-03

**상태**: `main`에 직접 커밋하고 푸시는 요청이 있을 때만 한다. 계산기 7종(공식 계산 사례로 검증)과 쟁점별 근거 답변이 이 PC의 Docker에서
돌고, 임시 터널로 지인에게 공유할 수 있다(초대 코드·하루 질문 한도). **세무 정답률은 아직 재지 않았다**: 공식 회답 정답셋·실행기·보류 보정기는
구현돼 있고 실행 전이다. 에이전트 모드(실험, [ADR-084](DECISIONS.md))는 도구·장부·루프(JSON·native 어댑터)·제출 검사까지 만들었고, 루프는 가짜 모델로만 확인했다. 12-03 이 PC에서 도구를 실데이터로 확인했고(위임 조회 결함 수정), 주입 회귀·tool calling 무료 단계도 통과했다. 실모델은 tool calling 5회와 스모크 3문항만 돌렸고 채팅 연결은 아직이다. 12-03에 `read_article`이 DB에 없는 법령의 지목된 조문을 국가법령정보 API에서 읽게 했고, 법제처 해석례 검색·읽기 도구를 더했다(도구 7개, 실제 API로 확인, 정답셋 평가에서는 해석례 도구 기본 꺼짐).
수치는 [CURRENT_STATUS.md](CURRENT_STATUS.md), 결정은 [DECISIONS.md](DECISIONS.md), 순서와 채택 기준은 [ROADMAP.md](ROADMAP.md).

### 다음 작업

| # | 작업 | 실모델 비용 |
|---|---|---|
| A0 | (완료 12-03) tool calling 확인: `openai/gpt-6-luna`가 provider 고유 tool calling 5개 시나리오 모두 통과(실비용 $0.00037, `evaluation/runs/tool-calling-probe/paid`). 남은 것: A3에서 `AGENT_DECIDER=native`도 쓸지 결정해 ADR-084에 기록 | 없음 |
| A1 | (구현됨) 평가 실행기 `--mode agent --repeat k`, 주입 회귀 `agent_injection.py`, 비교 `compare_modes.py`. PC에서 `python evaluation/agent_injection.py --output evaluation/runs/agent-injection/free`(무료) 확인. 워크플로 기준선은 `answer_usage`(비용)가 기록되는 지금 코드로 다시 돌려야 비용 비교가 된다 | 없음(실행은 유료) |
| A2 | (완료 12-03) 실서비스 도구 확인 9항목 모두 정상(`evaluation/runs/agent-tool-check/sources`에 이후 항목까지 포함). 위임 조회가 해석례를 위임 조문으로 내놓고 정답셋 숨김을 우회하던 결함을 고쳤다(`0aca09c`). 검색 결과에 종류(법률·시행령·시행규칙·해석례) 표시를 더했다(`94efb75`) | 없음 |
| A3 | 12-05 같은 개발용 19문항 비교(CURRENT_STATUS) 결과에 따라 **채팅 기본 답변을 예전 단일 답변으로 되돌렸다**(`CHAT_ANSWER_MODE=direct`, ADR-085, 실서비스 질문 2개 확인). 되돌리려면 `CHAT_ANSWER_MODE=verified`. 다음: ① 웹 화면에서 분석 질문 몇 개 확인 ② 일반 사용자 질문 평가셋으로 direct와 verified 비교(자동 카드 `auto build --resume` 후 `auto run --answer-mode direct|chat`) ③ 결과에 따라 질문 유형별로 나눌지. 에이전트·합친 방식·잠정 결론은 채팅에 연결하지 않는다 | 있음(②는 승인 필요) |
| A5 | (완료) 공식 API 근거 도구: DB 밖 조문·그 과거 시행본, 부칙(`read_addenda`), 법제처 해석례·조세심판원 결정·대법원 판례. 실제 API 33항목 확인(`evaluation/runs/agent-tool-check/sources`). 해석 자료 도구의 효과는 정답셋으로 잴 수 없다(평가에서 끔): 따로 고른 질문이 필요 | 없음 |
| A6 | (완료 12-03 `fc97a7d`) 제출 처리 수정 5건과 보류 이유 기록. 남은 제안(승인 전): 조문이 저장되지 않은 세법 11개 수집(CURRENT_STATUS; 지금은 `read_article`이 공식 API에서 현행본만 읽고 검색은 안 됨) | 없음 |
| A8 | (12-19 구현) 작업별 모델 선택 + 제공자 Claude·OpenAI·Gemini·DeepSeek·GLM·Qwen(ADR-087·088). 다음: ① `.env`에 쓸 제공자 키(예: `ANTHROPIC_API_KEY`)를 넣고 `LLM_TASK_ANSWER_PROVIDER=anthropic`·`_MODEL=claude-sonnet-5-5`(또는 haiku-5-5)로 바꾼 뒤 재빌드 ② 채팅 질문 2~3개로 실제 확인(몇 센트) ③ 같은 19문항으로 luna와 비교(Sonnet 약 $0.7, Haiku 약 $0.04, 추정) | 있음(승인 필요) |
| A9 | (12-19) MCP 등록 스크립트(파일 18개 + 명령·붙여 넣기 값, 웹 앱은 Docker 네트워크 안내)로 이 PC의 Claude Code·VS Code·Cursor·OpenCode·Copilot CLI에 `tax-law` 등록. Codex·Hermes는 설치 후 스크립트 재실행. 다음: 각 앱에서 도구 호출 확인, ChatGPT·claude.ai 웹용 원격 커넥터(공개 HTTPS·인증·법령 API 이용 약관 확인 필요) | 없음 |
| A7 | (12-05 구현) MCP 서버 `app/mcp_server.py`, 연결 방법 SETUP "다른 AI 도구에 MCP로 붙이기". 다음: ① 쓰는 AI 도구에 실제로 붙여 보기 ② 국가법령정보 이용 약관(재제공) 확인 ③ 원격 커넥터가 필요하면 공개 HTTPS(터널)와 OAuth ④ 계산기를 값 직접 입력 방식으로 추가할지 결정 | 없음 |
| A4 | 채팅 연결(`AGENT_MODE` 같은 플래그, SSE 진행 표시) — 비교 결과가 나온 뒤 | 없음 |
| 1 | (12-05 정답셋 재생성 완료: 호 단위 비교, 유효 34문항 = 개발 19·시험 15, CURRENT_STATUS) 다음: 공식 회답 정답셋 시험. 개발용 10문항 먼저(워크플로 약 70~110회 호출, 에이전트 약 50~150회), 결과를 보고 개발용 19문항 전체. 시험용 15문항은 설정을 고정한 뒤 한 번만. 문항을 늘리려면 해석례를 더 수집해야 한다(지금 207건) | 있음(승인 필요) |
| 2 | 배포 D1: Tailscale 로그인 → Funnel → `frontend/vercel.json` 백엔드 주소 → Vercel 연결 → 외부 확인. DB 백업을 다른 저장소로 복사. 서버 PC(Windows·리눅스·맥)를 쓰면 먼저 SETUP "다른 PC로 옮기기"(이 PC 안의 리눅스 시험 서버로 끝까지 이전 확인, 실제 맥·별도 장비는 아직) | 없음 |
| 3 | 채팅 계산 평가셋 40건 재측정(지금 수치 중 33건은 마지막 수정 전 코드로 잰 값, 약 37회). `python -m evaluation.chat_flexibility --output <새 폴더> --yes-paid` | 있음 |
| 4 | 웹 확인: 금액 없는 계산 질문의 설명 답변·경우별 표·"네" 답 이어 가기, 공개 사실 조회(`public_facts.py`, "부산 해운대 조정대상지역"·"삼성전자 상장" 각 1회), 날짜+법령명 질문이 쟁점 계획으로 가는지, 사건일 시행본 안내 | 있음(질문 몇 개) |
| 5 | 사건 당시 버전의 남은 범위: 부칙 적용례·경과조치, 그 사이 바뀐 조문 번호, 계획 단위 날짜를 주장 단위 날짜로([DATA_STRATEGY.md](DATA_STRATEGY.md) P5) | 없음 |
| 6 | 데이터·검색 잔여: 관계로 잇지 못한 조문 인용 4,748건(P3, 정답셋에서 관계 실패가 보일 때), 일상 표현 질문의 1위 적중률 26.6%(검색 평가셋 개발·시험 분리 A1 먼저) | 없음 |
| 7 | (선택) Judge가 `server_flags`에 신호별로 답하게 하고 답하지 않으면 차단, 자동 카드 30개 생성·평가, 전문가 검수 표본 | 일부 |

### 알려진 결함·미확인

- 에이전트 모드의 실모델 실행은 스모크 3문항뿐이다(도구는 실데이터로 확인, 루프·주입 회귀는 가짜 모델). DB 밖 조문 읽기는 실제 API로 확인했지만 실제 모델이 그 길을 쓰는지는 재지 않았고, 현행본만 읽어 그 시행일 이전 사건일은 확정하지 못한다. 법령명이 정식 명칭과 다르면(약칭) 찾지 못하고 비슷한 이름만 알려 준다.
- 해석 자료는 법제처 해석례·조세심판원 결정·대법원 판례까지다. 국세청·기재부 예규와 하급심은 공식 API가 본문을 주지 않아 넣지 못했다. 회신일 뒤 조문이 바뀐 해석례는 안내 문구로만 알리고 코드로 거르지 않는다. 정답셋으로는 이 도구의 효과를 잴 수 없다(같은 자료가 출처라 기본으로 끔).
- 질문 사실에 규칙을 적용하는 주장은 계획·생성·판정 지시만 바꿨다. 모델이 따르는지, Judge가 얼마나 인정하는지는 재지 않았다.
- 사건 당시 버전은 현행 검색이 찾은 조문 번호로만 과거 보관소를 조회한다. 그 사이 번호가 바뀌었거나 그때만 있던 조문은 찾지 못한다.
- 계획 모델이 전체 세법에서 법을 고르는 정확도는 재지 않았다. 법령명이 명시된 조문은 쟁점의 법과 무관하게 후보에 들어온다.
- 합성 오류 주입은 코드 검사의 탐지만 쟀고, Judge의 의미 오류 탐지는 재지 않았다.
- 분석 질문은 약 78초 걸린다(첫 쟁점 미리보기 가능 약 40초). 미리보기가 화면에 뜬 시각은 로그에 남지 않는다.
- 질문은 외부 모델(OpenRouter)로 그대로 간다. 개인정보는 화면 안내로만 막고 코드로 가리지 않는다.

### 보관 결과 위치(Git 제외)

- DB 백업: `backups/tax_db-20261118-2200.dump`(최신)·`tax_db-20261108-0930.dump`(복원 명령은 `ops/backup-db.sh` 머리말). 11-07 이전 기록의 `rollback` 명령·폴더·백업은 지워져 쓸 수 없다.
- `evaluation/runs/`: `law-history`·`law-history-index`(Docker가 씀), `chat-flexibility-*`(`final`이 합친 결과, 11-14 지금 평가셋으로 다시 채점),
  `embedding-probe`(조문 검색 기준값), `law-audit`, 에이전트 무료 확인 `agent-tool-check/sources`(33항목 전체)·`agent-injection/free-provisional`·`tool-calling-probe/free`, 유료 `tool-calling-probe/paid`·`gold-agent/{smoke,smoke-2,smoke-3,dev10,dev5-fixed,dev5-summary-note,dev19x2,dev19-provisional}`·`gold-workflow/dev5`·`gold-direct/dev19`·`gold-composed/{dev19,dev19-sonnet-partial}`. 무효·실패·대체된 실행과 중단된 카드 생성 결과는 12-09에 지웠다. 10-04 자동 평가 결과(`auto-evaluation-20261004`)는 11-08에 지웠다.

## 2026-12-03 DB 밖 법령 조문 읽기·법제처 해석례 실시간 검색

- **계기**: 스모크 3문항을 무료로 재생해 보니 gold-09-0365는 질문이 지목한 타법 조문(「질서위반행위규제법」 제23조)을 읽을 수 없어 그 조문을 말한 주장이
  차단됐다. 정답셋 151문항 중 67문항이 DB에 조문이 없는 법령을 인용한다.
- **추가**: `app/services/law/outside_law.py`(법령명 정확 일치 검색 → 현행 원문 → 수집과 같은 파서, 저장 없음·6시간 메모리, 법령명 형태만 전송),
  `lookup_service`의 `requested_unit`·`article_detail`·`has_law`(저장 조회에서 분리, 동작 같음), `tools.read_article`의 연결(문서 본 세션 차단·질문당 4개),
  설정 `AGENT_OUTSIDE_LAW`. 테스트 13개. `agent_tool_check.py`에 6항목 추가.
- **확인**: 전체 1,628 passed, 2 skipped. 백엔드 재빌드 뒤 실제 API로 15항목 모두 기대대로(수치는 CURRENT_STATUS).
- **해석례(같은 날)**: `app/services/law/live_interpretations.py`와 도구 `search_interpretations`·`read_interpretation`(후보 → 한 건 읽기, 회신일 안내,
  저장된 해석례는 DB에서, 키워드만 전송, 문서 본 세션 차단, 검색 4번·공식 읽기 4건, `AGENT_LIVE_INTERPRETATIONS`). 평가가 숨긴 사건번호는 목록·읽기
  모두에서 빠지고, `gold_eval.py`는 `--live-interpretations` 없이는 두 도구를 끈다. 테스트 11개, 전체 1,639 passed. 실제 API 25항목 확인.
- **제출 처리(같은 날 `fc97a7d`)**: 형식 오류는 제출 횟수에서 뺌, 쟁점 `law`에 시행령·시행규칙 이름, `request_quote` 느슨하게, 동점이면 뒤 제출,
  점 표기 사건일 읽기(법령 날짜 제외), `trace`에 보류 이유·Judge 사유. 전체 1,643 passed.
- **남은 것**: 실제 모델로 재기(유료, 승인 필요: 타법 조문·해석례가 필요한 질문으로), 조문 없는 세법 11개 수집(A6).

## 2026-12-03 에이전트 모드 0·2·3주차(확인 스크립트·도구 계층·루프)

- **추가**: `evaluation/tool_calling_probe.py`(OpenRouter 모델 목록의 tools 지원 표시 + 유료 5개 상황: 도구 선택, strict 인자, 동시 호출,
  호출 불필요, 도구 결과 속 주입 지시 무시). `app/services/agent/tools.py`(도구 5개, 모델이 고칠 수 있는 오류 문구, 30초 제한, 같은 호출 반복
  표시), `session.py`(근거·계산 장부, `EvidenceContext` 생성). `understanding.calculation_from_proven`을 `understood_calculation`에서 분리.
  3주차: `loop.py`(`run_agent`, 멈춤 조건·추적), `deciders.py`(`Decider` 인터페이스, `JsonDecider`·`NativeDecider`), `answer.py`(`submit_answer` →
  `check_claims`·Judge·`release_claims`, 보류 이유와 고칠 점 반환), `config.py`의 `agent` 작업과 `AGENT_*` 한도, `openai_compatible.tool_step`,
  `llm_client.call_llm_tools`·`usage_totals`. 문서: AGENTS·PROJECT_CONTEXT·ARCHITECTURE·SETUP의 LLM 작업 수 9→10, SETUP 환경 변수.
- **결정**: [ADR-084](DECISIONS.md). 기존 결정과의 관계(ADR-020 유지, 2026-10-11 결정은 워크플로에 그대로)도 거기에 적었다.
- **검증**: [CURRENT_STATUS.md](CURRENT_STATUS.md) "에이전트 모드 도구 계층". 실모델·DB 호출 없음.
- **이어서 추가**: `evaluation/agent_tool_check.py`(실서비스 도구 9개 확인, 무료), `gold_eval.py`의 `--mode agent`·`--repeat`(`observe_agent`,
  `repeat_summary`의 pass^k·pass@k, `agent_summary`의 평균 단계·도구 호출·헛도는 행동 비율·멈춤 이유·비용), `AgentResult.evidence`.
  `chat_flexibility.py --mode agent --repeat k`(같은 턴을 `run_agent`로, 답을 같은 종류로 분류해 같은 채점, `AgentResult.calculations`).
  40건 × k=3이면 147턴, 예상 호출 441~2,058회(상한은 턴마다 단계·제출 한도를 다 쓸 때).
  주입 회귀 `evaluation/agent_injection.py`·`datasets/agent_injection.json`(12문항, 방어 층 code·judge·trusted_source 구분),
  비교 `evaluation/compare_modes.py`, `gold_eval.py` 행의 `answer_usage`(판정 호출 제외 답변 비용, 두 모드 공통).
- **발견**: 공식 조문 원문 자체에 금액을 심으면 세액 검사(`generated_tax_amount_without_calculator`)가 원문 수치로 인정한다.
  공식 원문은 법제처 데이터라 위협 모델 밖으로 두고 `trusted_source` 문항으로 기록했다. 의미를 뒤집은 주장은 Judge만 막는다(`judge` 문항).
- **미확인**: 실제 데이터에서 `read_article`의 과거 보관소 경로, `follow_references`의 위임 조회 SQL, 그래프 이웃 키.

## 2026-11-14 점검 지적 정리(평가 결과 파일·답변 검사 모듈 분리·문서 크기)

- **평가 결과 파일**: `evaluation/chat_flexibility.py`의 `--rescore`가 다시 채점한 결과를 화면에만 내고 파일에 쓰지 않아,
  `chat-flexibility-final/results.json`의 요약·사례별 점수가 1차 측정값(37/40, 입력 78/88)으로 남아 있었다. 이제 `--output` 폴더에 요약과 점수를
  새로 쓰고 `dataset_version`·`rescored_from`을 남긴다(`rescore`, `write_results`). 같은 파일을 다시 채점해 40/40, 입력 88/88, 세액 9/9,
  불필요한 질문 1, 모델 호출 37로 CURRENT_STATUS 수치와 같아졌다(모델 호출 없음).
- **`claim_verification.py` 분리(동작 변경 없음)**: 1,323줄을 셋으로 나눴다. `claim_checks.py`(검사 등록표 `CHECKS`, `check_claims`,
  `release_claims`, `failure_feedback`), `answer_rendering.py`(`render_claims`, `render_structured_answer` 등 공개 주장 배치),
  `claim_verification.py`(프롬프트, `judge_claims`, `generate_issue`, `generate_verified_answer`). 테스트가 바꿔치기하는 `call_llm_structured`·
  `judge_claims`는 원래 파일에 남기고, 옮긴 이름은 원래 파일에서 다시 내보내 기존 import가 그대로 된다. 정의 58개 모두 AST 비교로 변경 0.
- **문서 크기**: HANDOFF의 "현재 인계"가 10-12 제목 아래 11-08까지 쌓여 93줄, 파일 전체 1,346줄이었다. "현재 인계"를 새로 쓰고 이전 인계와
  세션 기록은 [archive/HANDOFF_until_2026-11-08.md](archive/HANDOFF_until_2026-11-08.md)로, CURRENT_STATUS의 10-07 이전 기록(1,006줄)은
  [archive/CURRENT_STATUS_until_2026-10-07.md](archive/CURRENT_STATUS_until_2026-10-07.md)로 옮겼다(상대 링크 보정). `tests/test_doc_sizes.py`가
  "현재 인계" 60줄, HANDOFF 300줄, CURRENT_STATUS 600줄 상한을 검사한다.
- **PC 실험 잔여물 정리**: 루트의 옛 로그(`debug.log` 브라우저 오류, `history-collection.20260922*.log`), 대상이 없는 `.venv-wsl` 링크, 빈 `docker/`,
  지운 리랭커 코드의 캐시만 남은 `app/services/inference/reranker/`, 모든 `__pycache__`, 패키지 없는 루트 `package-lock.json`, 다시 만들 수 있는
  `output/pdf` 견본(`dev/render_consultation_report_sample.py`, 이제 `output/` 무시)을 지웠다. 문서가 근거로 쓰는 `evaluation/runs/`·`evaluation/sources/`와
  유일한 DB 백업은 남겼다.
- **검증(2026-11-14 · WSL 전체 백엔드 · 실모델 호출 없음)**: 1,609 passed, 2 skipped(새 테스트 6개: 다시 채점 2, 문서 크기 4). 바꾼 문서의 상대 링크 0건 깨짐, `git diff --check` 통과. 서비스 이미지는 재빌드하지 않았다(동작 변경 없음).

## 2026-11-15 서버용 Windows PC 이전 준비

- **추가**: `ops/export.sh`(DB 덤프, Neo4j `neo4j-admin database dump`, Ollama 임베딩 모델 digest, 커밋, 체크섬 → `transfer/`),
  `ops/import.sh`(체크섬·모델 digest 확인, 법령이 있는 DB는 `--force` 없이 거부, 복원·적재 후 서비스 시작),
  `scripts/check_vector_identity.py`(저장 벡터를 기록된 입력으로 다시 임베딩해 코사인 비교, 읽기만 함). `docker-compose.yml`에 `name: tax_assistant`를 두어
  clone 폴더 이름과 무관하게 볼륨 이름이 같다(이 PC의 기존 컨테이너·볼륨 그대로 인식 확인). `transfer/`는 Git·Docker 빌드에서 제외.
  절차는 SETUP "다른 PC로 옮기기".
- **검증(2026-11-15 · 이 PC · 유료 호출 없음)**: 벡터 동일성 검사 조문 40·항 40, 최솟값 0.9986·0.9979, 중앙값 1.0·0.9989(다른 양자화는 11-06에 평균 0.98).
  `neo4j-admin database dump/load` 옵션과 진입점의 neo4j 사용자 실행, 모델 digest 조회(`df5bd2e3c74c`), 빈 DB 확인 질의를 확인했다.
  **내보내기·가져오기 전체는 실행하지 않았다**(Neo4j가 몇 분 멈추고 서버가 아직 없음). 첫 실제 이전 때 결과를 여기에 고친다.

## 2026-11-15 실행 스크립트의 OS 독립화(WSL·리눅스·맥)

- **변경**: OS마다 다른 부분을 `ops/lib/platform.sh`에 모았다. 호스트 판별(`tax_platform`: `/proc/version`의 microsoft → wsl, Darwin → mac, 그 외 linux),
  Ollama 주소(`ollama_container_address`: WSL은 Windows 게이트웨이, 리눅스·맥은 `host-gateway`), 체크섬(`tax_sha256`: sha256sum 없으면 shasum),
  가상환경 탐색(`tax_python`: `TAX_VENV`·`venv-wsl`·`.venv`·`venv`). 새 시작 스크립트 `ops/up.sh`(시작 뒤 백엔드 컨테이너에서 Ollama가
  보이는지 확인, 안 보이면 경고)가 이를 쓰고, `ops/up.sh`는 그쪽으로 넘기는 한 줄이 됐다. `docker-compose.ollama.yml`은 Ollama를 compose
  서비스로 띄우고 `ollama.windows.host` 별칭을 그 컨테이너에 붙인다(`.env`의 `COMPOSE_FILE`로 켬, 백엔드 설정 변경 없음, `extra_hosts: !reset`).
  이전·백업·종료·과거 법령 스크립트도 같은 함수를 쓰고(`xargs -r` 제거), 리눅스·맥용 `ops/share-tunnel.sh`를 더했다. compose 오류 문구와 문서의
  실행 명령을 `ops/up.sh`로 바꿨다(날짜별 기록·DECISIONS는 당시 이름 그대로).
- **검증(2026-11-15 · WSL 이 PC · 유료 호출 없음)**: 새 테스트 `tests/test_platform_scripts.py`(WSL·리눅스·맥 판별, 경로 없는 WSL 실패, compose 서비스 모드,
  shasum만 있는 PATH에서 체크섬, 리눅스 전용 명령·bash 4 문법 금지, 모든 `dev/*.sh` 문법). `docker-up-wsl.sh backend frontend`로 이미지 재빌드·재시작해
  ready·컨테이너의 Ollama 연결·벡터 검사(10+10, 통과)를 확인했다. compose 병합 결과(`!reset`, 별칭, `host-gateway`)는 `docker compose config`로 확인.
  **리눅스·맥 실기와 compose Ollama 서비스 실제 실행은 하지 않았다**(장비 없음, 모델 2.5GB 내려받기 필요).

## 2026-11-15 운영 스크립트를 `ops/`로 분리

- **변경**: 호스트에서 서비스를 다루는 스크립트를 `ops/`로 옮기고 이름에서 `-wsl`·`docker-`를 뺐다. `dev/docker-up.sh` → `ops/up.sh`,
  `dev/docker-down-wsl.sh` → `ops/down.sh`, `dev/export-for-server.sh`·`import-on-server.sh` → `ops/export.sh`·`import.sh`, `dev/backup-db.sh`,
  `dev/share-tunnel.*`, `dev/law-history-wsl.sh` → `ops/law-history.sh`, `dev/history-index-wsl.sh` → `ops/history-index.sh`,
  `dev/lib/platform.sh` → `ops/lib/platform.sh`. 넘겨 주기용 `dev/docker-up-wsl.sh`는 지웠다. `dev/`에는 개발 전용(진단 `probe_*.py`, git 훅,
  보고서 견본, llama.cpp 실험)만 남는다. 현재 문서의 경로를 함께 바꿨고, 날짜별 기록(위 세션 기록 포함)·보관 파일·DECISIONS는 당시 이름 그대로다.
- **고친 결함**: `.gitignore`의 `lib/`(파이썬 빌드 산출물 규칙) 때문에 `dev/lib/platform.sh`가 앞 커밋(`901f5bb`)에 들어가지 않았다. 새로 clone하면
  운영 스크립트가 모두 실패했을 것이다. `!ops/lib/` 예외를 두고 파일을 커밋했다. 새 clone 확인에서 `down.sh`·`backup-db.sh`·`law-history.sh`·
  `history-index.sh`가 처음부터 실행 권한 없이 저장된 것도 드러나 고쳤다. 테스트가 `ops/lib/platform.sh` 커밋 여부와 실행 권한을 검사한다.

## 2026-11-15 다른 OS로 옮기기 검증

- 이 PC에서 실제 내보내기 → 이 PC 안의 별도 Docker 데몬(Alpine 리눅스, GPU 없음)을 새 서버로 보고 가져오기까지 끝까지 실행했다. 데이터·그래프 개수가
  원본과 같고, CPU 임베딩의 벡터 검사와 조문 검색 평가셋 결과가 원본 GPU와 같은 수준이었다(수치는 CURRENT_STATUS "다른 OS로 옮기기 실측").
  호스트 Ollama(`host-gateway`)와 compose Ollama 서비스 두 방식 모두 확인. 맥 대용으로 bash 3.2에서 운영 스크립트 전체 흐름을 돌리는
  `tests/shell/ops_bash32.sh`를 만들어 CI에 넣었다.
- 고친 결함(`ops/lib/platform.sh` `tax_sha256_check`, `ops/import.sh` 빈 DB 확인·복원 방식, `ops/up.sh` 안내 문구)은 CURRENT_STATUS 같은 절.
- 이전 묶음(`transfer/`, 회원 정보 포함)과 시험 서버 컨테이너·볼륨은 지웠다.

## 2026-11-15 실험 잔여물 정리(2차)

- 지움: `evaluation/sources/` 전체 25MB(9-25 국제세무 파일럿 원문 36개, 9-20 판례 파일럿 5건, 9-26 관계 검수 카드 3개, 인간 라벨 0건, 쓰는 코드 없음,
  모두 스크립트로 다시 만들 수 있음), 연결 없는 빈 Docker 볼륨 1개, 검증용 `bash:3.2` 이미지(CI가 필요할 때 받음), 세션 임시 스크립트.
  FEATURES·국제세무 파일럿 기록·KG_RELATION_REVIEW에 지운 날짜와 다시 만드는 명령을 적었다.
- 남김: `evaluation/runs/`(현재 수치의 근거, 약 2MB, 유료 결과 포함), `backups/` 최신 백업 1개, 다른 프로젝트와 함께 쓰는 Docker 이미지·볼륨·빌드 캐시
  (빌드 캐시는 데몬이 15GB에서 자동 정리, 지금 1.9GB), WSL의 pip·uv·playwright 캐시.

## 2026-11-15 쓰지 않는 실험 코드 제거

- llama.cpp overlay·`embedding_v2` 경로·판례 파일럿을 지우고 빈 `embedding_v2` 열을 Alembic `20261115_0026`으로 지웠다(목록과 검증은 CURRENT_STATUS 같은 날 절).
  새 서버에 옮길 때는 백엔드가 시작하면서 이 마이그레이션을 자동 적용한다. `db/`는 최초 마이그레이션이 쓰므로 남겼다.

## 2026-11-15 쓰지 않는 코드 정리(점검 목록 A)

- 저장소 전체 점검(import 연결, vulture, 프런트엔드 import·export, 설정값, 의존성, 문서 경로)에서 확실히 쓰이지 않는 것만 지웠다:
  `app/bootstrap_network.py`와 테스트, 함수·이름 7개(`repository.get_source_articles`, `adjusted_areas.acquisition_period`,
  `penalty_tax.penalty_option`·`OPTION_FIELDS`, `EvidenceContext.with_text`, `ai_output.SearchQuery`, `fact_reading.TOOLS`,
  `capital_gains_inputs.LOSS`), 쓰지 않는 import 2개, 프런트엔드 API 함수 3개(`sendChat`, `renameConversation`, `getTaxSchedule`, 백엔드 경로는 유지),
  7월 `tests/eval/`(옛 정답셋과 결과 21개), 빈 `.agents/`, 의존성 `watchfiles`(uvicorn 재시작 감시, 서비스는 쓰지 않음), PROJECT_CONTEXT의 틀린 경로.
- 검증(2026-11-15 · 유료 호출 없음): 백엔드 1,608 passed, 2 skipped, 프런트엔드 48 passed·빌드 성공, 재빌드·재시작 뒤 ready·의존성 정상·로그 오류 없음.
- 판단이 필요한 나머지 후보(KG 관계 검수 도구, 국제세무 파일럿, 임베딩 후보 비교, 끝난 일회성 스크립트, 9월 진단 도구, `answer_pilot.json`,
  실험 중간 결과, 9월 기록 문서 보관 이동, 9월 면접 포트폴리오, 화면이 쓰지 않는 백엔드 API, `orphan_backup_*` 표)는 남겨 두었다.

## 2026-11-18 점검 목록 B 1묶음 정리

- **B4 끝난 일회성 스크립트**: `scripts/backfill_law_type.py`, `collect_missing_tax_laws.py`, `query_law_graph.py`, `sync_law_family.py`와 그것만 쓰던
  `app/services/graph/family_service.py`·`tests/test_graph_family.py`, 스냅샷 조회 `temporal_service.query_snapshot`과 테스트 2개를 지웠다. 법령 계열
  관계(`TaxLaw`, `HAS_ENFORCEMENT_*`)는 어느 검색도 읽지 않는다(과거 법령 색인의 `SAME_OFFICIAL_LAW`도 읽는 곳 없음). Neo4j에 저장된 노드는 그대로다.
  스냅샷 저장(`sync_law_graph.py`)은 유지.
- **B5**: `evaluation/current_index_audit.py`(→ `scripts/audit_law_data.py`), `search_algorithms_probe.py`(→ `embedding_probe.py --mode issue`)를 지웠다.
- **B6**: 읽는 코드가 없던 `evaluation/datasets/answer_pilot.json`을 지웠다.
- **B8**: 9월 기록 문서 16개(그래프 점검·GraphRAG 검증·평가 파이프라인 검증, `docs/evaluation/` 9개, 09-27 검토·계획·연구 3개, GraphRAG 검증 JSON)를
  `docs/ai/archive/2026-09/`로 `git mv`했고, SETUP.md 트러블슈팅 중 Ollama로 답변을 만들던 시기의 개발 기록 9절을
  `docs/ai/archive/2026-09/SETUP_dev_history.md`로 옮겼다(SETUP 798 → 604줄). 상대 링크를 일괄 보정했고 깨진 링크 0건.
- **검증(2026-11-18 · 유료 호출 없음)**: 백엔드 1,599 passed, 2 skipped. 서비스 코드는 바뀌지 않아 재배포하지 않았다.
- **남은 B 목록**: 2묶음(B1 KG 관계 검수 도구 일부, B2 국제세무 파일럿, B9 9월 면접 포트폴리오, B11 `orphan_backup_*` 표)은 결정 대기,
  3묶음(B3 임베딩 후보 비교, B7 실험 중간 결과, B10 화면이 안 쓰는 API)은 유지 권장.

## 2026-11-18 점검 목록 B 2묶음

- **지움**: B2 국제세무 수집 파일럿(`evaluation/international_sources.py`, `scripts/collect_international_tax.py`, 테스트), B9 9월 면접 슬라이드와
  그 캡처·빌드 도구(`docs/portfolio/tax_assistant.html` 등 7개와 `assets/`). README 화면 캡처(`capture-readme.cjs`, `readme-fixtures/`)는 남겼다.
  백엔드 1,594 passed, 2 skipped.
- **B1 확인 결과**: KG 관계 검수 도구 4개(`evaluation/kg_relation_review/judge/score/human_review.py`, 약 1,340줄 중 일부)는 서로와 자기 테스트만 쓴다.
  서비스·`sync_tax_knowledge.py`·`knowledge_service`는 쓰지 않는다. `test_tax_knowledge.py`의 한 테스트도 검수 카드 생성기 자체를 시험하는 것이고,
  `config.py`의 `KG_JUDGE_*` 설정은 `kg_relation_judge.py`만 읽는다. 전부 지워도 서비스 영향이 없다(결정 대기).
- **B11 확인 결과**: `orphan_backup_conversations`·`orphan_backup_documents` 각 5행은 2026-09-26 `dev/probe_workspace_features.py` 시험 계정의 잔여물
  ("Workspace integration probe", `workspace-probe-*.pdf`), `orphan_backup_chat_logs` 644행은 2026-07-11~19 평가 실행 기록(질문 40종 반복, 대화 행 없음).
  실제 이용자 데이터는 없다. 지우려면 Alembic 마이그레이션으로 표 3개를 지운다(결정 대기).

## 2026-11-18 점검 목록 B1·B11 삭제

- **B1**: KG 관계 검수 도구 4개(`evaluation/kg_relation_review/judge/score/human_review.py`)와 테스트 2개·`test_tax_knowledge.py`의 카드 생성 테스트,
  `config.py`의 `KG_JUDGE_*` 설정, `.env.example` 9줄, `evaluation/KG_RELATION_REVIEW.md`와 문서 언급을 지웠다.
- **B11**: Alembic `20261118_0027`로 `orphan_backup_conversations`·`orphan_backup_chat_logs`·`orphan_backup_documents`를 지웠다(개발 시험 잔여물,
  실제 이용자 데이터 없음). 지우기 전 백업 `backups/tax_db-20261118-2200.dump`(3.5GB, 목차 확인, 세 표 포함). 되돌리기는 빈 표만 다시 만든다.
- **검증(2026-11-18 · 유료 호출 없음)**: 백엔드 1,566 passed, 2 skipped, Alembic 헤드 1개. 재시작 뒤 마이그레이션 적용·표 0개·ready 확인.
- B 목록 중 남은 것은 유지 권장 3개(B3 임베딩 후보 비교, B7 실험 중간 결과, B10 화면이 안 쓰는 API)뿐이다.

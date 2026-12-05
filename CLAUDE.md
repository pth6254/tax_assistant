# Claude Code 프로젝트 지침

이 파일은 Claude Code의 **얇은 진입점**이다. 공통 작업 규칙·문서 역할·작성 형식은 [AGENTS.md](AGENTS.md)가
단일 원본이며, 상태·검증 수치·다음 작업은 이 파일에 적지 않는다. Claude 전용 규칙을 여기에 중복 작성하지 않고,
공통 규칙을 바꿀 때는 `AGENTS.md` 또는 `docs/ai/`의 원본 문서를 수정해 Codex와 Claude Code가 같은 맥락을 쓴다.

## 작업 전에 읽을 것

1. [AGENTS.md](AGENTS.md) — 규칙, 품질 목표, 서비스 기준, 문서 역할과 작성 형식
2. [PROJECT_CONTEXT.md](docs/ai/PROJECT_CONTEXT.md) — 목적, 코드 책임, 도메인 불변 규칙
3. [CURRENT_STATUS.md](docs/ai/CURRENT_STATUS.md) — 현재 상태와 검증 수치
4. [DECISIONS.md](docs/ai/DECISIONS.md) — 설계 결정과 이유
5. 현재 작업과 관련된 사람용 문서(README, `docs/FEATURES.md`·`ARCHITECTURE.md`·`SETUP.md`·`API.md`)의 절·실제 코드·테스트
6. 이어 작업할 때 [HANDOFF.md](docs/ai/HANDOFF.md) 맨 위의 "현재 인계"

세션을 마칠 때는 AGENTS.md의 "작업 종료 규칙"에 따라 해당 문서를 갱신한다. 인수인계에 적힌 후속 작업을 문서
갱신만으로 완료 처리하지 않는다. 새 작업에서는 기존 변경을 보존하고 필요한 코드부터 읽는다.

## 작업별 코드 진입점

| 작업 | 먼저 확인할 코드 |
|---|---|
| 주체·쟁점 계획·세법 선택 | [question_planning.py](app/services/question_planning.py), [tax_laws.py](app/services/tax_laws.py) |
| 재검색·교차 법령 조회 | [reliable_workflow.py](app/services/reliable_workflow.py), [question_planning.py](app/services/question_planning.py) (`retrieve_issues`: 빠진 요건 재검색·국세기본법 보조 검색), [hybrid_search_service.py](app/services/search/hybrid_search_service.py) |
| 쟁점별 근거 충족 판정 | [issue_coverage.py](app/services/issue_coverage.py) |
| 질문 경로(과거 법령·도구) | [history_context.py](app/services/law/history_context.py), [policy.py](app/services/tools/policy.py), [planner.py](app/services/tools/planner.py) |
| 검색 후보·Graph 확장 | [hybrid_search_service.py](app/services/search/hybrid_search_service.py), [graph_search_service.py](app/services/search/graph_search_service.py) |
| 근거·주장 공개 검사 | [evidence.py](app/services/evidence.py), [claim_checks.py](app/services/claim_checks.py) (검사 등록표 `CHECKS`·공개 결정), [claim_verification.py](app/services/claim_verification.py) (생성·Judge 호출), [answer_rendering.py](app/services/answer_rendering.py) (공개 주장 배치), [legal_figures.py](app/services/legal_figures.py) (세율·금액·기간 대조) |
| 답변 위험 점수·보류 정책 | [answer_risk.py](app/services/answer_risk.py), 보정 [abstention_calibration.py](evaluation/abstention_calibration.py) |
| 위임 조문 결합·평가 중 해석례 숨김 | [hybrid_search_service.py](app/services/search/hybrid_search_service.py) (`delegation_targets`, `EXCLUDED_INTERPRETATIONS`) |
| 현행 표와 보관소 대조·교체·문구 시행일 | [archive_sync.py](app/services/law/archive_sync.py) (`rebuild_plan`, `wording_since`), [index_repair.py](app/services/law/index_repair.py), [vector_provenance.py](app/services/law/vector_provenance.py), `scripts/audit_law_data.py`, `scripts/rebuild_current_laws.py`, `scripts/reindex_vectors.py`, `scripts/repair_law_indexes.py --source archive` |
| 사건일과 시행본 비교·사건 당시 조문 | [temporal_scope.py](app/services/temporal_scope.py) (현행 행은 `in_force_since`부터), [historical_evidence.py](app/services/historical_evidence.py) |
| 참고 계산 | [formula_workflow.py](app/services/calculator/formula_workflow.py) |
| 답변 대기 시간(쟁점 동시 처리·끝난 쟁점부터 미리보기·그래프 연결 재사용·임베딩 상주) | [claim_verification.py](app/services/claim_verification.py) (`generate_verified_answer`, `first_round_answer`), [issue_coverage.py](app/services/issue_coverage.py), [graph/store.py](app/services/graph/store.py) (`neighbors`), [embedding/ollama.py](app/services/inference/embedding/ollama.py), `config.py`의 `ANSWER_ISSUE_CONCURRENCY`·`EMBEDDING_KEEP_ALIVE` |
| 채팅 한 턴(과거 법령·도구·근거 답변·저장, 일반·SSE 공통) | [chat_service.py](app/services/chat_service.py) (`_answer_turn`, `_fetch_rag_and_web_context`), [chat_history.py](app/services/chat_history.py) |
| 채팅 계산 경로(해석기 순서·금액 후속 질문·되묻기 답·6개 세목 모델 선택 생략·과세 사건 날짜) | [planner.py](app/services/tools/planner.py) (`run_tools_for_query`, `answered_calculation`, `followup_question`, `calculator_in_scope`), [tax_date.py](app/services/calculator/tax_date.py) |
| 채팅 계산의 대화 이해(모델 사실 읽기·인용 증명·경우별 계산·공개 사실 조회) | [fact_reading.py](app/services/calculator/fact_reading.py), [understanding.py](app/services/calculator/understanding.py), [adjusted_areas.py](app/services/calculator/adjusted_areas.py), [public_facts.py](app/services/calculator/public_facts.py), [planner.py](app/services/tools/planner.py) (`_understood`, `unused_amounts`, `_asking`), 평가 [chat_flexibility.py](evaluation/chat_flexibility.py) |
| 종합소득세(금융소득 포함) 계산기·채팅 입력 해석 | [income_tax.py](app/services/calculator/income_tax.py), [financial_income_tax.py](app/services/calculator/financial_income_tax.py), [income_tax_inputs.py](app/services/calculator/income_tax_inputs.py) |
| 양도소득세 계산기·채팅 입력 해석 | [capital_gains.py](app/services/calculator/capital_gains.py), [capital_gains_inputs.py](app/services/calculator/capital_gains_inputs.py) |
| 증여세 계산기·채팅 입력 해석 | [gift_tax.py](app/services/calculator/gift_tax.py), [gift_inputs.py](app/services/calculator/gift_inputs.py) |
| 상속세 계산기·채팅 입력 해석 | [inheritance.py](app/services/calculator/inheritance.py), [inheritance_inputs.py](app/services/calculator/inheritance_inputs.py) |
| 부가가치세 계산기·채팅 입력 해석 | [vat.py](app/services/calculator/vat.py), [vat_inputs.py](app/services/calculator/vat_inputs.py) |
| 가산세 옵션(6개 계산기 공통)·본세만 아는 가산세 | [penalty_tax.py](app/services/calculator/penalty_tax.py) (`attach`), [penalty_inputs.py](app/services/calculator/penalty_inputs.py) (`stated_penalty_option`), [planner.py](app/services/tools/planner.py) (`tax_calculation`) |
| 퇴직소득세 계산기·채팅 입력 해석 | [retirement.py](app/services/calculator/retirement.py), [retirement_inputs.py](app/services/calculator/retirement_inputs.py) |
| 가상자산(종합소득세의 분리과세 항목)·채팅 입력 해석 | [virtual_asset.py](app/services/calculator/virtual_asset.py), [virtual_asset_inputs.py](app/services/calculator/virtual_asset_inputs.py), [income_tax.py](app/services/calculator/income_tax.py) (`calculate`) |
| 에이전트 모드(실험: 루프·행동 선택 어댑터·답변 제출 검사·도구·세션 장부, tool calling 확인) | [agent/loop.py](app/services/agent/loop.py) (`run_agent`), [agent/deciders.py](app/services/agent/deciders.py) (`JsonDecider`·`NativeDecider`), [agent/answer.py](app/services/agent/answer.py) (`review`), [agent/tools.py](app/services/agent/tools.py), [agent/session.py](app/services/agent/session.py), [understanding.py](app/services/calculator/understanding.py) (`calculation_from_proven`), [outside_law.py](app/services/law/outside_law.py) (DB 밖 법령의 지목된 조문을 공식 API에서 읽기), [live_interpretations.py](app/services/law/live_interpretations.py) (법제처 해석례 실시간 검색·읽기), `evaluation/tool_calling_probe.py` |
| MCP 서버(다른 AI 도구에 공식 근거 도구 제공, stdio·HTTP) | [mcp_server.py](app/mcp_server.py), [log_redaction.py](app/core/log_redaction.py), 연결 방법 [SETUP.md](docs/SETUP.md) "다른 AI 도구에 MCP로 붙이기" |
| 로그인·회원(해시·토큰·시도 제한·탈퇴) | [security.py](app/core/security.py), [auth_service.py](app/services/auth_service.py), [schemas/auth.py](app/schemas/auth.py) |
| 답변·근거 표시 | [answerSections.js](frontend/src/components/Chat/answerSections.js), [VerificationPanel.jsx](frontend/src/components/Chat/VerificationPanel.jsx) |
| DB 백업·복원 | `ops/backup-db.sh` (최신 3개, 복원 명령은 파일 머리말) |
| 다른 PC(서버, Windows·리눅스·맥)로 이전·OS 판별 | `ops/lib/platform.sh`, `ops/up.sh`, `docker-compose.ollama.yml`, `ops/export.sh`, `ops/import.sh`, `scripts/check_vector_identity.py`, 절차는 [SETUP.md](docs/SETUP.md) "다른 PC로 옮기기" |
| 자동 카드·실제 관측·Judge | [auto_cards.py](evaluation/auto_cards.py), [auto_pipeline.py](evaluation/auto_pipeline.py), [auto_cli.py](evaluation/auto_cli.py) |
| 공식 회답 정답셋·평가 | [build_interpretation_gold.py](evaluation/build_interpretation_gold.py) (유효성·자매 해석례), [gold_eval.py](evaluation/gold_eval.py), [draft_accuracy.py](evaluation/draft_accuracy.py) (공개 전 첫 결론의 정확도) |
| 차단 집계·검사 가치 측정 | [block_report.py](evaluation/block_report.py), [filter_value.py](evaluation/filter_value.py) |

## 실행 환경 주의

- 이 환경의 셸은 Windows(PowerShell/Git Bash)다. 프로젝트 가상환경과 Docker는 **WSL**에서 쓴다. 테스트·서비스 재빌드는 `wsl -e bash -lc "cd '/mnt/c/Users/Laptop PC/Desktop/tax_assistant' && source venv-wsl/bin/activate && ..."` 형태로 실행한다. Windows 쪽 Python에는 프로젝트 의존성이 없다.
- 셸 heredoc으로 파이썬 코드를 쓸 때 `\n`·`\\` 같은 이스케이프가 변형될 수 있다. 이스케이프가 필요한 코드는 파일로 작성해 실행한다.
- Windows 쪽 `python3`는 Microsoft Store 연결이라 입력을 기다리며 멈춘다. 파이썬은 WSL(`wsl -e bash -lc "python3 …"`)에서 실행한다.
- 서비스 로그는 `docker logs tax_backend`(모델 호출별 시간은 `LLM call`, 한 턴 전체는 `[STREAM]`). 백엔드 컨테이너 안에서 진단 스크립트를 돌릴 때는
  `docker cp`로 넣고 `docker exec -w /app -e PYTHONPATH=/app tax_backend python …`.
- WSL Docker 설정은 `/etc/docker/daemon.json`(빌드 캐시가 20GB를 넘으면 자동 정리)이며, 고칠 때는 `wsl -u root`로 쓰고 `systemctl restart docker`한다.
- 실제 모델(OpenRouter)을 호출하는 평가는 유료다. 호출 수와 서로 다른 질문 수를 밝히고 코드·테스트·저장 결과로 먼저 확인한다.

## 문서 찾기

- 규칙·문서 작성 형식: [AGENTS.md](AGENTS.md). 첫 화면·완성도 요약: [README.md](README.md). 기능 상세: [FEATURES.md](docs/FEATURES.md),
  구조: [ARCHITECTURE.md](docs/ARCHITECTURE.md), 설치·실행·테스트·문제 해결: [SETUP.md](docs/SETUP.md), API: [API.md](docs/API.md),
  문서 전체 목록: [docs/README.md](docs/README.md).
- 상태·검증 수치: [CURRENT_STATUS.md](docs/ai/CURRENT_STATUS.md). 다음 작업·결과 위치: [HANDOFF.md](docs/ai/HANDOFF.md).
- 평가 지표·성능 개선·배포의 단계별 계획: [ROADMAP.md](docs/ai/ROADMAP.md), 법령 데이터 구조: [DATA_STRATEGY.md](docs/ai/DATA_STRATEGY.md)(둘 다 계획이며 완료 기록이 아니다).
- 검증 흐름: [RELIABILITY_WORKFLOW.md](docs/ai/RELIABILITY_WORKFLOW.md). Reranker 등 미구현 제안: [RAG_IMPROVEMENT_PLAN.md](docs/ai/RAG_IMPROVEMENT_PLAN.md)(제안을 구현 완료로 표시하지 않는다).
- 자동 질문·평가·LangSmith 게시, 차단 집계·오류 주입 측정: [AUTO_EVALUATION.md](evaluation/AUTO_EVALUATION.md). 합성 카드의 자동 진단과 인간 세무 승인을 구분한다.

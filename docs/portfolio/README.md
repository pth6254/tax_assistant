# README 화면 캡처

저장소 첫 화면([README](../../README.md))의 화면 이미지 3장(`docs/images/chat-analysis.png`, `chat-evidence.png`, `chat-calculation.png`)을
다시 찍는 도구입니다. 서비스가 실제로 만든 답변을 지금의 화면에 띄워 찍습니다.

- `capture-readme.cjs`: 브라우저(Playwright)로 프런트엔드를 열고, `/api/**` 요청에는 아래 저장 답변을 돌려줘 화면을 찍습니다.
  계정이나 대화를 만들지 않고 모델도 부르지 않습니다.
- `readme-fixtures/analysis.json`: 저장된 실제 분석 답변(2026-11-07 다시 생성).
- `readme-fixtures/calculation.json`: 실제 채팅 계산 한 턴의 결과(모델 호출 없이 계산기가 답한 질문).

Docker 프런트엔드를 `localhost:3001`에 띄운 상태에서 저장소 루트에서 실행합니다.

```bash
PLAYWRIGHT_MODULE=./frontend/node_modules/playwright node docs/portfolio/capture-readme.cjs
```

화면 디자인이 바뀌면 다시 찍고, 답변 내용을 바꾸려면 fixture를 새 실제 답변으로 교체합니다. 2026-09 면접용 HTML 슬라이드와
그 캡처·빌드 도구는 내용이 옛 구조 기준이라 2026-11-18에 지웠습니다(Git 기록에 남아 있음).

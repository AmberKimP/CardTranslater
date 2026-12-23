# Gemini 엔진 조사 (2026-12-23)

Claude 말고 Gemini로도 AI 요청을 보낼 수 있게 하려면 무엇이 필요한지 조사한 기록이다.

**진행 (1.64.0, 이슈 #29):** A 방식으로 ③ 용어 후보·④ 번역을 구현했다 (`app/llm_gemini.py`, 3장 1~4·6·7).
**진행 (1.65.0, 이슈 #30):** 카드 읽기(3장 5)를 구현했다. 로그인 방식(`EXTRACT_ENGINES`)에 gemini를 넣어 글자 추출·두 번째 확인·
칸 다시 읽기·아이콘 이름 제안·글꼴 추천이 Gemini로 간다 (`app.service._settings.ai_client`). 부르는 쪽은 Claude 모델 ID를
그대로 넘기고 `GeminiClient.model_for`가 바꾼다: Opus 자리 → `STRONG_MODEL`(gemini-3.1-pro-preview, 1.66.0부터 설정의 고급 모델), 나머지 → 설정의 모델.
**진행 (1.66.0, 이슈 #31):** 다른 모델로 넘기기(4장 표 셋째·넷째 줄)를 구현했다. 한 모델의 429(하루 한도, 또는 다시
보내도 안 풀린 분당 한도)·5xx가 다시 보내도 안 풀리면 `GeminiClient.fallback_for`로 Pro → 설정의 모델로 한 번 넘기고,
막힌 모델은 다시 채워질 때까지(`_resting`) 곧바로 대체 모델로 보낸다. 네트워크·시간 초과·예산은 넘기지 않는다.
두 번째 확인·칸 다시 읽기(`app.extract._prepare_read`)는 `fallback=False`라 넘기지 않는다 (같은 모델끼리 ‘같음’이
확인처럼 남는 것을 막는다). Flash가 막혔을 때 넘길 모델(예: Flash-Lite)은 품질이 달라 정하지 않았다.
일괄 처리, 시작 전 예상 사용료는 아직 하지 않았다.
**진행 (1.66.0, 이슈 #32):** 설정 > AI 모델에서 Claude·Gemini의 저렴 모델·고급 모델을 고른다. 기본값은 지금까지 쓰던
모델이다 (Claude `claude-sonnet-5-5`·`claude-opus-5-5`, Gemini `gemini-3.8-flash`·`gemini-3.1-pro-preview`).
코드는 계속 자리 ID(`app.settings.CHEAP_SLOT`·`STRONG_SLOT`)를 넘기고, 보내는 곳 한 군데에서 설정 모델로 바꾼다
(API: `extract.build_params`·`llm.complete_json`, 로그인: `extract_cc`, Gemini: `GeminiClient.model_for`와 설정의
`gemini_strong_model`). 화면의 ‘보통 읽기·정밀 읽기’는 `settings.model_slot`으로 설정을 따라 정한다. 단가표에 없는 모델은
Opus 단가로 센다. 바뀐 점: Gemini 용어 후보·Opus로 고른 번역이 이제 Gemini 고급 모델로 간다 (전에는 늘 Flash).
사용료를 예전처럼 하려면 Gemini 고급 모델을 Flash로 둔다. 번역 예상 사용료 기록은 API 엔진만 남긴다.
**진행 (1.67.0, 이슈 #33):** 시작 전 예상 사용료를 Gemini에도 보인다. 추출은 `service.extract_estimate`의
`engines["gemini"]`(설정의 Gemini 모델 단가 × `llm_gemini.CARD_TOKENS_EST`, 같은 모델로 읽은 카드가 3장 이상이면 그 평균),
번역은 `translate.estimate_usd(…, engine="gemini")`. 번역 실제 비용(`spend.json`)도 Gemini 모델 이름으로 남긴다
(`translate.spend_model`: 엔진마다 이름이 달라 Claude 기록과 섞이지 않는다). 자리 ID -> Gemini 모델은 `settings.gemini_model`.
`CARD_TOKENS_EST`는 실제 기록 없이 짐작한 값이다 (`scripts/events.py ai --by step,model`로 Gemini 기록이 쌓이면 고친다).
남은 것: 일괄 처리(Batch API). 계획은 6장.
**진행 (1.68.0, 이슈 #34):** 카드 읽기 일괄 처리를 구현했다 (6장 2~7, `extract --engine gemini --batch`). 6장 1(실제 키로
작은 시험)은 하지 않았다: 상태·결과 필드는 두 모양을 다 받게 했고, `responseJsonSchema`·그림 입력을 거절하면 그 쪽은
‘요청 오류(일괄)’로 실패 표시되어 일괄 처리 없이 다시 읽으면 된다. 바로 넣기 18MB를 넘는 카드는 앞 작업이 끝난 뒤 보낸다
(여러 작업 동시·파일 방식은 하지 않음). 화면에는 일괄 처리 선택이 없다 (Anthropic도 명령줄만).

**공식 문서로 확인한 것 (2026-12-23, ai.google.dev → aistudio.google.com/docs):**
- 한도는 키가 아니라 **프로젝트** 단위다 (“Rate limits are applied per project, not per API key”). RPM·TPM·RPD로 세고,
  RPD는 태평양 시간 자정에 다시 채워진다. 같은 프로젝트에서 키를 새로 만들어도 풀리지 않는다.
- 무료 등급(결제 계정이 없는 프로젝트)은 사람 검토자가 입력·출력을 읽을 수 있고 구글 제품 개선에 쓴다.
  유료 등급은 개선에 쓰지 않는다 (악용 감시용으로 잠깐 기록).
- 오류: 400 INVALID_ARGUMENT(키가 틀리면 reason API_KEY_INVALID), 402 선불 잔액 없음(다시 보내지 말 것), 403 권한,
  429 한도, 500·503·504 서버. 다시 보내도 되는 것은 429와 5xx뿐이다.
- 모델 이름(안정): gemini-3.8-flash, gemini-3.6-flash, gemini-3.5-flash-lite, gemini-3.1-flash-lite. Pro는 미리 보기
  (gemini-3.1-pro-preview)만 있다. 단가는 `app/llm_gemini.py`의 `PRICE_PER_MTOK`.
- 공식 문서는 이제 Interactions API를 기본으로 권하고 generateContent를 ‘예전 방식(계속 지원)’이라 부른다. 구현은
  generateContent + `responseJsonSchema`이고, 거절되면 지시문에 스키마를 넣어 다시 묻는다.
- 확인하지 못한 것: 429 답에 RetryInfo(retryDelay)·QuotaFailure(quotaId)가 오는지 (구현은 있으면 쓰고, 없으면 30초 쉬고
  다시), 다른 프로젝트 키로 한도를 피하는 것을 막는 약관 조항 (기본 API 약관은 읽지 않았다), 지출 한도(spend cap)에
  닿았을 때의 429 모양 (1.69.0부터 문구로 가려 그 키를 빼고, 다른 키가 없으면 멈춘다).
- 구현하며 정한 것: 생각 수준(thinkingConfig)은 그림 없는 요청에만 낮게(`low`) 보낸다 (1.70.0, 사용자 결정). 모델마다
  받는 값이 달라 400이 날 수 있어, 거절하면 빼고 다시 보내고 그 모델을 기억한다. 1·2세대 이름에는 보내지 않는다 (1.70.1).
  실제 모델이 거절하는 문구는 확인하지 못했다. 생각 토큰은 출력 단가로 센다. 시간 초과는 다시 보내지 않고 멈춘다. 모르는 모델은 가장 비싼 단가로 센다. 저장한 키를 지우는 단추는 없다.

## 1. 지금 AI를 부르는 방식

| 엔진 | 파일 | 그림을 보나 | 쓰는 단계 |
|---|---|---|---|
| `claude-code` (구독, `claude -p` 실행) | `app/extract_cc.py` | 예 | 전부 |
| `api` (Anthropic API 키) | `app/extract.py`, `app/llm.py` | 예 | 전부 |
| `local` (내 PC의 OpenAI 호환 서버) | `app/llm_local.py` | 아니요 | ③ 용어 후보, ④ 번역 |

- 글자만 오가는 요청(용어 후보, 번역)은 모두 `app/llm.py`의 `complete_json()`을 지난다. 이 함수가 `client.engine` 값을 보고
  엔진을 고르므로, 엔진을 하나 더 넣기 쉽다.
- 카드 글자 읽기(그림 요청)는 Anthropic 요청 모양(`app/extract.py`의 `build_params`)과 일괄 처리(`messages.batches`)에 묶여 있어
  손이 더 간다.
- 엔진 목록: `app/settings.py`의 `EXTRACT_ENGINES`(그림을 볼 수 있는 엔진)와 `ENGINES`.
- 클라이언트 만들기: `app/service/_settings.py`의 `text_client()`, 그리고 `_extract.py`·`_cells_icons.py`·`_fonts.py`에서
  `ClaudeCodeClient() if engine == "claude-code" else make_client()`를 직접 부르는 곳들.

## 2. 고를 방식

**A. Gemini API 키 방식 (추천)** — 지금 `api` 엔진과 같은 자리

- 표준 라이브러리 `urllib`로 REST를 직접 부르면 새 라이브러리가 필요 없다 (`llm_local.py`와 같은 방식).
- 공식 `google-genai` SDK(Apache-2.0)를 쓴다면 CLAUDE.md 규칙대로 `packaging/license_check.py`의 `APPROVED`,
  `THIRD_PARTY_NOTICES.md`, `packaging/build.py`의 `RUNTIME_ROOTS`에 적는다.
- 그림 입력과 JSON 스키마 출력을 지원하므로 카드 읽기까지 할 수 있다.
- 사용한 만큼 요금이 나온다. Gemini 단가표와 모델 이름을 새로 넣어야 한다.

**B. Gemini CLI 방식** — 지금 `claude-code` 엔진과 같은 자리 (구글 계정 로그인)

- Claude Code처럼 Node로 설치하는 과정이 필요하다.
- `--json-schema` 같은 옵션이 없을 가능성이 커서, 지시문에 스키마를 넣고 `schema_error()`로 답을 검사해야 한다.
- 한도 메시지, 로그인 오류, 비용 기록 모양이 모두 달라 손이 가장 많이 간다.

**추천 순서:** A로, ③ 용어 후보와 ④ 번역부터. 카드 읽기는 그다음.

## 3. 바꿀 곳 (A 기준)

1. 새 파일 `app/llm_gemini.py`: `GeminiClient`, `engine = "gemini"`. 오류는 지금처럼 나눈다.
   - 키 문제 → `NotAvailable`
   - 한도·과부하(429·503)·네트워크 → `Paused` (4장)
   - 깨진 답·스키마 불일치 → `CardError`
   - 토큰 수는 `eventlog`에 남긴다 (원문·키는 넣지 않는다).
2. `app/llm.py`: `complete_json()`에 gemini 분기와 비용 계산.
3. 설정: `app/settings.py`의 `ENGINES`, `app/service/_settings.py`의 `text_client()`·`engine_status()`, 키 저장
   (지금 Anthropic 키를 다루는 방식과 같게).
4. 화면: `app/qt/dialogs.py`의 번역 엔진 목록에 Gemini, 키 입력, 모델 고르기.
5. 카드 읽기까지 하려면: `build_params`, 다시 읽기, 아이콘 이름 제안을 Gemini 요청 모양으로 바꾸는 부분과
   `EXTRACT_ENGINES`. 일괄 처리는 처음에는 뺀다.
6. CLI: `app/cli.py`의 `--engine` 선택지.
7. 테스트: 실제 호출 없이 가짜 응답으로. 새 테스트 파일은 `scripts/run_tests.py`의 `GROUPS`, 새 모듈은 `RULES`에 넣는다.

## 4. 한도(429)·과부하(503) 처리

### 키 여러 개를 저절로 돌리는 방식은 넣지 않는다

**바뀜 (1.69.0, 사용자 결정):** 약관 위험을 알리고 넣었다. 돌리는 규칙은 `app/llm_gemini.py` 머리글에 있다. 아래는 처음 판단.

- Gemini 한도는 키가 아니라 구글 클라우드 **프로젝트** 단위로 세는 것으로 안다 (확인 필요). 같은 프로젝트의 키를 바꿔도 같은 한도를 쓴다.
- 다른 프로젝트·계정의 키로 돌리면 한도는 늘지만, 한도를 피해 가는 일이라 Google API 약관에 어긋나고 계정이 막힐 위험이 있다.
- 503은 구글 서버가 바쁘다는 뜻이라 키와 상관이 없다. 다른 키로 보내도 같이 503이 날 가능성이 크다.

### 대신 이렇게 한다

| 상황 | 할 일 |
|---|---|
| 429 분당 한도 (요청 수, 토큰 수) | 응답에 적힌 기다릴 시간(retryDelay)만큼 쉬었다가 같은 키로 다시. 동시에 보내는 수도 줄인다. |
| 429 하루 한도 | 한도가 다시 채워질 때까지 `Paused`로 멈춘다. 다시 실행하면 이어서 한다. |
| 한 모델만 한도·과부하 | 다른 모델(예: Pro → Flash)로 넘긴다. 모델마다 한도가 따로라 약관 문제가 없다. 어느 모델이 읽었는지 결과에 남긴다. |
| 503 과부하 | 같은 키로 몇 초~수십 초씩 늘려 가며 몇 번 다시. 그래도 안 되면 다른 모델, 그다음 `Paused`. |

- 지금 앱의 틀을 그대로 쓴다: Claude 한도에서 `Paused`로 멈추고 다시 풀리는 시각(`_reset_seconds`)을 알려 주는 흐름,
  대체 모델(`SERVER_FALLBACK_MODELS`).
- 근본 해결은 결제를 켜는 것이다. 무료 등급은 한도가 아주 낮고, 결제를 연결하면 같은 키로 한도가 크게 오른다.

### 키를 여러 개 넣어도 되는 경우

정당한 이유로 키가 여러 개일 때(예: 개인 결제 계정과 회사 결제 계정). 키에 이름을 붙여 저장하고 쓸 키를 고르게 한다.
앞의 키가 예산·결제 문제로 막히면 다음 키로 이어 갈지 사용자에게 묻는다. 한도를 피하려고 저절로 돌리지만 않으면 된다.

## 5. 미리 알아 둘 것

- 지시문(`SYSTEM_PROMPT` 등)은 Claude에 맞춰 다듬어져 있다. Gemini로 바꾸면 읽기·번역 품질이 달라질 수 있으니 몇 장을 두 엔진으로
  견주어 본다. 바꾼 뒤에는 `scripts/events.py edits`로 사람이 고친 비율을 본다.
- 무료 등급으로 보낸 내용은 구글이 서비스 개선에 쓸 수 있는 것으로 안다 (확인 필요). 카드 원문이 들어가므로 쓰기 전에 Gemini API 약관을 확인한다.
- 한도 단위·약관 내용은 구현 전에 공식 문서로 다시 확인한다 (이 문서는 기억에 기댄 부분이 있다).
- 구현할 때는 새 기능이므로 다음 minor 마일스톤과 이슈를 만든다.

## 6. 일괄 처리(Batch API) 계획 (1.68.0에서 1을 빼고 구현)

**공식 문서로 확인한 것 (2026-12-23, ai.google.dev/gemini-api/docs/batch-mode → aistudio.google.com/docs/batch-api,
쪽의 고친 날짜는 없음. 긴 쪽이라 뒤쪽은 요약으로 읽었다: (요약)으로 표시):**
- 만들기: `POST /v1beta/models/{model}:batchGenerateContent`. 몸통 `{"batch": {"display_name", "input_config": …}}`.
  - 바로 넣기: `input_config.requests.requests = [{"request": {generateContent 요청}, "metadata": {"key": …}}]`,
    요청을 모두 합쳐 20MB 아래일 때 권한다.
  - 파일: `input_config.file_name = "files/…"` (JSONL, 2GB까지). 줄마다 `{"key": …, "request": {…}}`.
  - 답은 작업 이름 `batches/…`. 만들기는 멱등이 아니다 (요약): 같은 것을 두 번 보내면 두 번 청구된다.
- 파일 올리기 (File API, 이어 올리기): `POST /upload/v1beta/files`에 `X-Goog-Upload-Protocol: resumable`,
  `X-Goog-Upload-Command: start`, `X-Goog-Upload-Header-Content-Length`·`-Content-Type`을 붙이고, 답 머리글
  `x-goog-upload-url`로 `X-Goog-Upload-Offset: 0`, `X-Goog-Upload-Command: upload, finalize`를 보낸다. 파일 이름은 `file.uri`.
- 상태: `GET /v1beta/batches/…`. `JOB_STATE_PENDING`·`RUNNING`(요약)·`SUCCEEDED`·`FAILED`·`CANCELLED`·`EXPIRED`.
  목표 24시간 안, 48시간 넘게 끝나지 않으면 만료(요약). 상태 필드가 `state`인지 `metadata.state`인지 쪽 안에서도 다르다.
- 결과: 바로 넣기면 `dest.inlinedResponses`(REST 예시 하나는 `response.inlinedResponses`), 파일이면
  `dest.fileName`/`response.responsesFile` → `GET /download/v1beta/{파일}:download?alt=media` (요약). 줄마다 답 또는 오류.
- 값: 보통 요청의 50%. 한도는 보통보다 높다고만 적혀 있고 숫자는 없다 (요약).
- 요청 안에 `systemInstruction`·`response_mime_type`·`response_schema`를 넣는 예시가 있다.
  **확인하지 못한 것:** `responseJsonSchema`(지금 쓰는 필드)를 받는지, 그림 입력(`inlineData`)을 받는지 — 쪽에 적혀 있지 않다.
- 취소 `POST batches/…:cancel`, 지우기 `DELETE /v1beta/batches/…`, 목록 `GET /v1beta/batches` (요약).

**지금 코드:** `service.extract`는 `engine != "api"`이면 `batch=True`를 막는다 (`app/service/_extract.py`, 테스트
`test_extract_with_gemini_refuses_batch_and_needs_key`). Anthropic 일괄은 `app/extract.py`의 `_run_batch`
(`ExtractState.batch = {"id", "pages", "submitted_at"}`, 상태 `waiting_batch`, 다시 실행하면 결과를 받는다).

**구현 순서 (제안):**
1. 먼저 실제 키로 작은 시험: 카드 2장을 바로 넣기 방식으로 보내 `responseJsonSchema`와 그림 입력을 받는지, 상태 필드 이름,
   결과 필드 이름, `usageMetadata`가 결과에 붙는지 본다. 안 되면 `response_schema`·지시문 방식으로 바꾼다.
2. `llm_gemini.GeminiClient`에 `batch_create(requests) -> 이름`, `batch_get(이름) -> (상태, 답 목록 | None)`,
   `batch_cancel(이름)`. 요청 하나는 `prepare_card`와 같은 몸통(`_generate`의 `body`)을 쓰고 `metadata.key = "page-<쪽>"`.
3. `app/extract.py`의 `_run_batch`를 엔진으로 나눈다: Gemini면 위 함수를 쓰고 같은 `st.batch`·`waiting_batch` 흐름을 탄다.
   20MB를 넘으면 여러 작업으로 나누거나 파일 방식 (처음에는 나누기만 하고 파일 방식은 뒤로).
4. 비용: `usage_cost(…) × 0.5`, 쪽 기록 `"batch": True` (예상액 기록에서 빠지는 지금 규칙 그대로).
   만들기가 멱등이 아니므로 만든 뒤 바로 `st.batch`를 저장하고, 만들기 응답을 못 받았으면 목록으로 찾아본 뒤 다시 보낸다.
5. 결과에 없는 쪽·오류인 쪽은 `failed`로, `EXPIRED`·`FAILED`면 그 쪽들을 다시 보낼 수 있게 `st.batch`를 비운다.
6. 두 번째 확인(Pro)은 일괄로 하지 않고 지금처럼 하나씩 (확인할 칸이 적고, 두 번 기다리게 하지 않으려고).
7. 화면·CLI: 추출 창의 일괄 처리 선택과 `--batch`를 Gemini에도 열고, 막는 조건·테스트를 고친다. 가짜 서버 테스트로
   만들기·기다림·결과·만료·부분 실패를 본다 (실제 호출 없이).
8. 새 기능이므로 다음 minor 마일스톤에 이슈를 만든다.

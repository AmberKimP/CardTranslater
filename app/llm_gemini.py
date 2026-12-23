"""Google Gemini API(키 방식)로 보내는 글자 요청 (③ 용어 후보·④ 번역). 그림 요청은 아직 하지 않는다.

    client = GeminiClient(api_key)
    client.models() -> ["gemini-3.8-flash", ...]      # 연결 시험 (키가 있는지만 본다)
    client.ask_json(prompt, schema, model, system) -> (dict, 비용 USD)

- 표준 라이브러리만 쓴다 (google-genai를 넣지 않는다: CLAUDE.md 라이선스 규칙). generateContent REST.
- JSON은 generationConfig.responseJsonSchema로 요청하고, 거절되면 responseMimeType과 지시문의 스키마 설명으로 다시 묻는다.
  답은 늘 schema_error로 검사한다.
- 오류: 키·권한·결제·모델 이름 -> NotAvailable, 한도(429)·과부하(5xx)·네트워크 -> 잠깐 쉬고 같은 키로 다시, 그래도
  안 되면 Paused, 깨진 답·스키마 불일치·안전 차단 -> CardError.
- 한도는 키가 아니라 구글 클라우드 프로젝트 단위로 센다 (공식 문서, 2026-12-23). 키를 바꿔 한도를 피하지 않는다:
  분당 한도는 알려 준 시간만 쉬고, 하루 한도는 태평양 시간 자정(다시 채워지는 때)까지 멈춘다.
- 비용은 app.costs로 프로젝트에 적고 예산을 본다 (Anthropic API와 같은 자리). 무료 등급이면 실제로는 청구되지 않는다.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from app import costs, eventlog
from app.extract import Paused
from app.extract_cc import CardError, NotAvailable
from app.llm_local import _FENCE, schema_error
from app.progress import active_cancel

ENGINE = "gemini"
BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.8-flash"  # 안정 버전 Flash (2026-12-23 공식 모델 목록)
# (입력, 출력) $/100만 토큰, 유료 등급 표준 (2026-12-23 공식 가격표). 생각(thinking) 토큰은 출력으로 센다.
# gemini-3.8-flash는 2026-12-31까지 0.75/3.75이고 2027-01-01부터 아래 값이다: 높은 쪽으로 어림한다.
PRICE_PER_MTOK = {
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-3.6-flash": (1.50, 7.50),  # 가격표에서 확인하지 못함: 3.8 Flash와 같다고 본다
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-3.1-pro-preview": (2.00, 12.00),
    "gemini-helium": (1.50, 7.50),
}
UNKNOWN_PRICE = (2.00, 12.00)  # 표에 없는 모델: 아는 것 중 가장 비싼 값으로 어림한다 (적게 세지 않게)
TIMEOUT_S = 300
MODELS_TIMEOUT_S = 15
MINUTE_WAIT_MAX_S = 65  # 분당 한도: 이보다 오래 기다리라면 멈춘다 (다시 실행하면 이어서 한다)
RETRIES = 3  # 한도·과부하에서 같은 요청을 다시 보내는 횟수
BUSY_WAITS = (5, 15, 30)  # 과부하(5xx)·네트워크에서 다시 보내기 전에 쉬는 초
_DAILY = re.compile(r"per\s*day|perday|daily", re.I)
_SCHEMA_WORDS = re.compile(r"schema|response_?json|responseMimeType|response_?mime", re.I)


def price_of(model: str) -> tuple[float, float]:
    """모델의 (입력, 출력) 단가. 버전이 붙은 이름(gemini-3.8-flash-001)도 안다."""
    known = [m for m in PRICE_PER_MTOK if (model or "").startswith(m)]
    return PRICE_PER_MTOK[max(known, key=len)] if known else UNKNOWN_PRICE


def usage_cost(usage: dict | None, model: str) -> float:
    if not isinstance(usage, dict):
        return 0.0
    pin, pout = price_of(model)
    n_in = int(usage.get("promptTokenCount") or 0)
    n_out = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
    return (n_in * pin + n_out * pout) / 1_000_000


def seconds_to_pacific_midnight(now: datetime | None = None) -> float:
    """하루 한도(RPD)가 다시 채워지는 태평양 시간 자정까지 남은 초 (공식 문서)."""
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo("America/Los_Angeles")
    except Exception:  # noqa: BLE001  (tzdata가 없는 Windows): 겨울 시각으로 어림
        tz = timezone(timedelta(hours=-8))
    local = now.astimezone(tz)
    nxt = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60.0, (nxt - local).total_seconds() + 60)  # 1분 여유


def _duration_s(text) -> float | None:
    """"37s"·"1.5s" -> 초."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)s\s*", str(text or ""))
    return float(m.group(1)) if m else None


class _Rejected(Exception):
    """요청 모양(responseJsonSchema 등)을 받지 않음 (400)."""


class _Retry(Exception):
    """잠깐 쉬고 다시 보낼 오류. wait_s: 쉴 초 (None이면 BUSY_WAITS), final: 다 쓰면 낼 Paused."""

    def __init__(self, final: Paused, wait_s: float | None = None):
        super().__init__(final.reason)
        self.final, self.wait_s = final, wait_s


class GeminiClient:
    engine = ENGINE

    def __init__(self, api_key: str, timeout_s: float = TIMEOUT_S, base_url: str | None = None,
                 sleep=time.sleep):
        if not (api_key or "").strip():
            raise NotAvailable("Gemini API 키가 없습니다 — 설정의 ‘번역 엔진’에서 키를 넣으세요")
        self._key = api_key.strip()
        self.timeout_s = timeout_s
        self.base_url = (base_url or BASE_URL).rstrip("/")  # 부를 때 읽는다 (테스트가 가짜 서버로 바꾼다)
        self._sleep = sleep
        self._schema_ok = True  # responseJsonSchema를 받는가 (한 번 거절되면 다시 보내지 않는다)

    def models(self) -> list[str]:
        """키로 쓸 수 있는 생성 모델 이름들 (연결 시험: 키가 있는지만 확인된다)."""
        names, token = [], ""
        for _ in range(20):  # 쪽 수 상한
            q = "?pageSize=1000" + (f"&pageToken={urllib.parse.quote(token)}" if token else "")
            d = self._call("GET", "/models" + q, None, MODELS_TIMEOUT_S)
            for m in d.get("models") or [] if isinstance(d, dict) else []:
                if isinstance(m, dict) and "generateContent" in (m.get("supportedGenerationMethods") or []):
                    names.append(str(m.get("name", "")).removeprefix("models/"))
            token = d.get("nextPageToken") if isinstance(d, dict) else None
            if not token:
                break
        return sorted(n for n in names if n)

    @eventlog.traced("ai", lambda self, prompt, schema, model, system: {
        "engine": ENGINE, "model": model, "in_chars": len(prompt) + len(system)})
    def ask_json(self, prompt: str, schema: dict, model: str, system: str) -> tuple[dict, float]:
        """(답, 이 요청에 쓴 비용 USD). 답이 깨져 CardError여도 쓴 비용은 spent_usd에 있다."""
        costs.check(self)  # 프로젝트 예산에 닿았으면 Paused
        use_schema = self._schema_ok
        while True:
            try:
                d = self._generate(prompt, schema, model, system, use_schema)
                break
            except _Rejected as e:
                if not use_schema:
                    raise CardError(f"Gemini가 요청을 거절했습니다: {e}") from None
                use_schema = False
        self._schema_ok = use_schema
        usage = d.get("usageMetadata") if isinstance(d, dict) else None
        spent = usage_cost(usage, model)
        if spent:
            costs.add(self, spent)
        if isinstance(usage, dict):
            think = int(usage.get("thoughtsTokenCount") or 0)  # Claude처럼 tokens_out에 생각 토큰을 넣어 센다
            eventlog.add(tokens_in=usage.get("promptTokenCount"),
                         tokens_out=int(usage.get("candidatesTokenCount") or 0) + think,
                         tokens_think=think, cost_usd=round(spent, 6))
        text = _answer_text(d, spent)
        fenced = _FENCE.match(text)
        try:
            data = json.loads(fenced.group(1) if fenced else text)
        except json.JSONDecodeError as e:
            raise CardError(f"Gemini의 답이 JSON이 아닙니다: {e}", spent_usd=spent) from None
        wrong = schema_error(data, schema)
        if wrong:
            raise CardError(f"Gemini의 답이 정한 모양이 아닙니다 ({wrong})", spent_usd=spent)
        return data, spent

    def _generate(self, prompt: str, schema: dict, model: str, system: str, use_schema: bool) -> dict:
        cfg = {"responseMimeType": "application/json"}
        if use_schema:
            cfg["responseJsonSchema"] = schema
        else:
            system += ("\n\nAnswer with one JSON object only, matching this JSON schema exactly:\n"
                       + json.dumps(schema, ensure_ascii=False))
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": cfg}
        path = f"/models/{urllib.parse.quote(model, safe='-._')}:generateContent"
        waited = 0.0
        for attempt in range(RETRIES + 1):
            try:
                return self._call("POST", path, body, self.timeout_s)
            except _Retry as r:
                if attempt == RETRIES or (r.wait_s or 0) > MINUTE_WAIT_MAX_S:
                    raise r.final from None
                wait = r.wait_s if r.wait_s is not None else BUSY_WAITS[min(attempt, len(BUSY_WAITS) - 1)]
                waited += wait
                eventlog.add(retry_wait_s=round(waited, 1), retries=attempt + 1)  # 쉰 시간의 합
                self._wait(wait)
        raise AssertionError("닿지 않음")

    def _wait(self, seconds: float) -> None:
        cancel = active_cancel()
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if cancel:
                cancel.check()
            self._sleep(min(1.0, left))

    def _call(self, method: str, path: str, body: dict | None, timeout: float) -> dict:
        req = urllib.request.Request(
            self.base_url + path, None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
            {"Content-Type": "application/json", "x-goog-api-key": self._key}, method=method)
        # 시간 초과는 다시 보내지 않고 멈춘다: 긴 답·긴 생각 탓이면 다시 보내도 또 넘기고, 그동안 취소도 못 한다
        slow = Paused(f"Gemini가 {timeout:g}초 안에 답하지 않았습니다. 잠시 뒤 다시 하세요", 120)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise _http_error(e, body is not None) from None
        except TimeoutError:
            raise slow from None
        except (OSError, http.client.HTTPException) as e:  # URLError 포함
            if isinstance(getattr(e, "reason", None), TimeoutError):
                raise slow from None
            raise _Retry(Paused("Gemini 서버에 연결할 수 없습니다 (인터넷 연결을 확인하세요)", 120)) from None
        try:
            d = json.loads(raw)
        except ValueError:
            raise CardError("Gemini의 답을 읽을 수 없습니다") from None
        if not isinstance(d, dict):
            raise CardError("Gemini의 답을 읽을 수 없습니다")
        return d


def _answer_text(d: dict, spent: float) -> str:
    block = (d.get("promptFeedback") or {}).get("blockReason")
    if block:
        raise CardError(f"Gemini가 이 요청을 막았습니다 ({block})", spent_usd=spent)
    try:
        cand = d["candidates"][0]
    except (KeyError, IndexError, TypeError):
        raise CardError("Gemini의 답에 글이 없습니다", spent_usd=spent) from None
    reason = cand.get("finishReason") or "STOP"
    if reason == "MAX_TOKENS":
        raise CardError("Gemini의 답이 중간에 잘렸습니다", spent_usd=spent)
    if reason not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
        raise CardError(f"Gemini의 답이 끝나지 않았습니다 ({reason})", spent_usd=spent)
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    if not text.strip():
        raise CardError("Gemini가 빈 답을 보냈습니다", spent_usd=spent)
    return text.strip()


def _http_error(e: urllib.error.HTTPError, is_post: bool) -> Exception:
    err = _error_body(e)
    msg = eventlog.outside_text(str(err.get("message") or e.reason)[:300])
    status = str(err.get("status") or "")
    details = err.get("details") if isinstance(err.get("details"), list) else []
    reasons = {str(x.get("reason")) for x in details if isinstance(x, dict) and x.get("reason")}
    if "API_KEY_INVALID" in reasons or e.code in (401, 403):
        return NotAvailable(f"Gemini API 키를 쓸 수 없습니다 ({e.code}): {msg}. 설정의 ‘번역 엔진’에서 키를 확인하세요")
    if e.code == 402:
        return NotAvailable(f"Gemini 선불 잔액이 없습니다 (402): {msg}. Google AI Studio에서 결제를 확인하세요")
    if e.code == 404:
        return NotAvailable(f"Gemini 모델을 찾을 수 없습니다 (404): {msg}. 설정에서 ‘연결 시험’으로 모델을 고르세요")
    if e.code == 400 and status == "FAILED_PRECONDITION":
        return NotAvailable(f"Gemini를 쓸 수 없습니다: {msg}")
    if e.code == 429:
        return _quota(details, msg)
    if e.code >= 500:
        return _Retry(Paused(f"Gemini 서버가 바쁩니다 ({e.code}). 잠시 뒤 다시 하세요: {msg}", 300))
    if e.code == 400 and is_post and _SCHEMA_WORDS.search(msg):  # 스키마를 못 받는 모델·버전: 지시문 방식으로 다시
        return _Rejected(msg)
    return CardError(f"Gemini 오류 ({e.code}): {msg}")


def _quota(details: list, msg: str) -> Exception:
    """429: 하루 한도면 바로 멈추고(태평양 시간 자정까지), 아니면 알려 준 시간만큼 쉬고 다시."""
    retry, quota_ids = None, []
    for x in details:
        if not isinstance(x, dict):
            continue
        if x.get("retryDelay"):
            retry = _duration_s(x["retryDelay"])
        for v in x.get("violations") or []:
            if isinstance(v, dict):
                quota_ids.append(f"{v.get('quotaId', '')} {v.get('quotaMetric', '')}")
    eventlog.add(quota=" | ".join(q.strip() for q in quota_ids)[:200] or None)
    if any(_DAILY.search(q) for q in quota_ids) or (not quota_ids and _DAILY.search(msg)):
        wait = seconds_to_pacific_midnight()
        return Paused(f"Gemini 하루 한도에 닿았습니다. 태평양 시간 자정(약 {wait / 3600:.0f}시간 뒤)에 다시 채워집니다. "
                      f"결제를 연결하면 한도가 크게 오릅니다: {msg}", wait)
    return _Retry(Paused(f"Gemini 분당 한도에 닿았습니다. 잠시 뒤 다시 하세요: {msg}", max(60.0, retry or 60)),
                  wait_s=retry if retry is not None else 30)


def _error_body(e: urllib.error.HTTPError) -> dict:
    try:
        err = json.loads(e.read().decode("utf-8", "replace")).get("error")
    except (OSError, ValueError, AttributeError):
        return {}
    return err if isinstance(err, dict) else {"message": str(err)}

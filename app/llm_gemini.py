"""Google Gemini API(키 방식)로 보내는 요청: 글자 요청(③ 용어 후보·④ 번역)과 그림 요청(① 카드 읽기·다시 읽기·
아이콘 이름 제안·글꼴 추천)과 카드 읽기 일괄 처리(Batch API, 50% 할인: batch_create·batch_find·batch_get).

    client = GeminiClient(api_key, model="gemini-3.8-flash")
    client.models() -> ["gemini-3.8-flash", ...]      # 연결 시험 (키가 있는지만 본다)
    client.ask_json(prompt, schema, model, system, images=None) -> (dict, 비용 USD)
    client.run_card(client.prepare_card(project, page_no, src_doc, model, work_dir, schema, regions)) -> GeminiReply

- 모델: 부르는 쪽은 Claude 모델 ID(보통 읽기 Sonnet·정밀 읽기 Opus)를 그대로 넘기고 model_for가 바꾼다:
  Opus 자리(다시 확인·정밀 읽기) -> strong_model(Pro 미리 보기), 나머지 -> 설정의 모델. gemini로 시작하면 그대로.

- 표준 라이브러리만 쓴다 (google-genai를 넣지 않는다: CLAUDE.md 라이선스 규칙). generateContent REST.
- JSON은 generationConfig.responseJsonSchema로 요청하고, 거절되면 responseMimeType과 지시문의 스키마 설명으로 다시 묻는다.
  답은 늘 schema_error로 검사한다.
- 오류: 키·권한·결제·모델 이름 -> NotAvailable, 한도(429)·과부하(5xx)·네트워크 -> 잠깐 쉬고 같은 키로 다시, 그래도
  안 되면 Paused, 깨진 답·스키마 불일치·안전 차단 -> CardError. 429라도 선불 크레딧 소진·지출 한도는 NotAvailable,
  ‘limit: 0’(그 모델 한도가 아예 없음)은 기다리지 않고 다른 모델로 넘긴다. 일괄 작업 상태 보기(GET)는 일시 오류면
  그 자리에서 몇 번 다시 본다. (Downloader-Translator의 오류 판정에서 가져옴, 2026-12-23)
- 다른 모델로 넘기기 (조사 문서 4장): 한 모델의 한도·과부하가 다시 보내도 안 풀리면 Pro -> 설정의 모델로 한 번 넘긴다
  (모델마다 한도가 따로라 키를 바꾸는 것과 다르다). 막힌 모델은 다시 채워질 때까지 곧바로 대체 모델로 보낸다.
  네트워크·예산은 모델 탓이 아니라 넘기지 않는다. 답이 늦을 때도 넘긴다 (아래 시간 한도). 두 번째 확인·칸 다시 읽기(fallback=False)는 넘기지 않는다:
  1차와 같은 모델로 다시 읽어 ‘같음’이 되면 확인이 아닌데 확인한 것처럼 남는다. 실제로 읽은 모델은 GeminiReply.model.
- 한도는 키가 아니라 구글 클라우드 프로젝트 단위로 센다 (공식 문서, 2026-12-23). 분당 한도는 알려 준 시간만 쉬고,
  하루 한도는 태평양 시간 자정(다시 채워지는 때)까지 멈춘다.
- 키 여러 개 (사용자 결정, 2026-12-23): 쉼표·줄바꿈으로 여러 키를 넣으면 한도·과부하가 난 키는 (키, 모델)마다
  다시 채워질 때까지 쉬게 하고 다음 키로 같은 모델을 다시 보낸다 (분당 한도는 쉬지 않고 바로 넘긴다). 쓸 수 없는 키
  (무효·권한·잔액·지출 한도)는 이 작업에서 뺀다. 한 요청은 키마다 한 번씩만 돌고, 모두 막히면 분당 한도로 곧 풀리는
  키 하나만 기다렸다가 다시 보낸다. 그래도 안 되면 다른 모델로 넘기거나 가장 먼저 풀리는 때를 알리고 멈춘다 (끝없이
  돌지 않게). 같은 프로젝트의 키는 한도를 함께 쓰므로 효과가 없고, 한도를 피하려고 무료 프로젝트를 여러 개 쓰는 것은
  약관 위반이 될 수 있다 (화면에 알린다). 연결 시험은 첫 키만, 일괄 처리는 첫 키로 만들고 만든 키로 결과를 받는다.
- 그림 없는 요청과 두 번째 확인·칸 다시 읽기는 생각 수준을 낮춰 보낸다 (LOW_THINKING). 받지 않는 모델이면 빼고 다시 보낸다.
- 두 번째 확인·칸 다시 읽기는 키 바꾸기·쉬기·다시 보내기를 모두 합쳐 REREAD_LIMIT_S까지만 기다리고 TooSlow로 멈춘다
  (과부하 때 503이 몇 분 뒤에 와서 한 칸에 20분 걸린 적이 있다, 2026-12-23).
- 나머지 요청도 모두 합친 시간에 한도가 있다. 넘길 모델이 있으면 SWITCH_LIMIT_S(그림이 있으면 SWITCH_IMAGE_LIMIT_S)까지만
  기다리고 넘긴 뒤 (넘길 모델도 막혀 있으면 넘기지 않고 끝까지 기다린다), 그 모델은 SLOW_REST_S 동안 건너뛴다 (용어 확인 하나에 197초 걸렸다, 2026-12-24). 넘길 모델이
  없으면 timeout_s까지 기다리고 TooSlow로 멈춘다.
- 늦은 모델과 하루 한도에 닿은 (키, 모델)은 작업(클라이언트)이 바뀌어도 앱을 켠 동안 기억한다 (_SLOW, _DAILY_OUT):
  두 번째 확인이 90초를 기다리다 만 모델을 바로 다음 용어집이 또 90초 기다렸다 (2026-12-24). 하루 한도는
  DAILY_SKIP_S 동안만 믿고 다시 보내 본다 (그 사이 결제를 연결했을 수 있다). 키 관리 창에도 보인다 (daily_out).
- 취소하거나 시간이 다 되어 버린 요청도 뒤늦게 답이 오면 그 비용을 적는다 (구글은 이미 만든 답을 청구할 수 있다).
- 일괄 처리 (조사 문서 6장): 바로 넣기 방식(요청을 몸통에 싣기)만 쓴다. 만들기는 멱등이 아니라 display_name에
  표시(token)를 붙여, 답을 못 받았으면 batch_find로 찾아본다. 결과의 비용은 BATCH_DISCOUNT를 곱한다. 상태·결과 필드는
  공식 문서 안에서도 이름이 달라(state·metadata.state, dest·response) 두 곳을 다 본다 (실제 키로 시험하지 못함).
- 비용은 app.costs로 프로젝트에 적고 예산을 본다 (Anthropic API와 같은 자리). 무료 등급이면 실제로는 청구되지 않는다.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import costs, eventlog
from app.credentials import masked
from app.extract import DailyLimit, Paused, TooSlow
from app.extract_cc import CardError, NotAvailable
from app.llm_local import _FENCE, schema_error
from app.progress import Cancelled, active_cancel

log = logging.getLogger("cardtranslater.gemini")

ENGINE = "gemini"
BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.5-flash-lite"  # 저렴 모델 기본값: Flash의 입력 1/5·출력 1/3 값 (2026-12-23 공식 가격표)
LOW_THINKING = "low"  # 그림 없는 요청·다시 읽기의 생각 수준 (Gemini 3 thinkingLevel)
_NO_THINKING_LEVEL = ("gemini-1", "gemini-2")  # thinkingLevel이 없던 세대: 보내지 않는다
# Claude의 Opus 자리(다시 확인·정밀 읽기·처음부터 정밀 읽기)에 쓰는 모델. Pro는 미리 보기만 있다 (2026-12-23).
# 한도·과부하로 막히면 설정의 모델로 넘긴다 (두 번째 확인·칸 다시 읽기는 넘기지 않고 그 단계만 멈춘다)
STRONG_MODEL = "gemini-3.1-pro-preview"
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
# 글·그림을 읽고 JSON으로 답하는 Gemini 모델만 고를 수 있게 한다 (음성·그림 만들기·실시간·임베딩·Gemma 등은 뺀다)
_NOT_TEXT = re.compile(r"tts|audio|image|live|embed|aqa|veo|imagen|lyria|robotics|computer-use|nano-banana|gemma",
                       re.I)


def gemini_text_model(name: str) -> bool:
    """이 앱이 쓸 수 있는 Gemini 모델 이름이면 True (gemini-로 시작하고 음성·그림 생성 등 특수 모델이 아님)."""
    return name.startswith("gemini-") and not _NOT_TEXT.search(name)


UNKNOWN_PRICE = (2.00, 12.00)  # 표에 없는 모델: 아는 것 중 가장 비싼 값으로 어림한다 (적게 세지 않게)
# 카드 한 장 읽기의 어림 토큰 (입력, 출력+생각). Gemini로 읽은 기록이 아직 없어 짐작한 값이다: 영역 그림마다 입력이
# 들고 생각 토큰이 출력으로 청구된다. 같은 모델로 읽은 카드가 프로젝트에 쌓이면 그 평균을 쓴다 (app.service._costs)
CARD_TOKENS_EST = (3000, 1800)
TIMEOUT_S = 300
REREAD_LIMIT_S = 90  # 두 번째 확인·칸 다시 읽기 요청 하나의 전체 시간 (정상일 때 20~30초)
SWITCH_LIMIT_S = 90  # 넘길 모델이 있는 글 요청(용어 후보·확인, 고급 번역)의 전체 시간: 넘으면 다른 모델로
SWITCH_IMAGE_LIMIT_S = 180  # 넘길 모델이 있는 카드 읽기: 생각 수준을 낮추지 않아 정상일 때도 더 걸린다
SLOW_REST_S = 300  # 늦어서 넘긴 모델을 이만큼 건너뛴다 (요청마다 한도를 다 쓰며 기다리지 않게)
REREAD_MIN_S = 10  # 남은 시간이 이보다 짧으면 새로 보내지 않는다 (답을 못 받고 비용만 들 수 있다)
BATCH_DISCOUNT = 0.5  # 일괄 처리는 보통 요청의 50% (공식 문서)
BATCH_MAX_BYTES = 18_000_000  # 바로 넣기 방식은 요청을 모두 합쳐 20MB 아래 (공식 문서). 여유를 둔다
BATCH_DONE = ("SUCCEEDED", "FAILED", "CANCELLED", "EXPIRED")
MODELS_TIMEOUT_S = 15
KEY_WHERE = "파일 > 로그인 방식이나 설정의 ‘번역 엔진’에서"  # 키를 넣는 곳 (로그인 방식 Gemini, 번역 엔진 Gemini)
MINUTE_WAIT_MAX_S = 65  # 분당 한도: 이보다 오래 기다리라면 멈춘다 (다시 실행하면 이어서 한다)
RETRIES = 3  # 한도·과부하에서 같은 요청을 다시 보내는 횟수
BUSY_WAITS = (5, 15, 30)  # 과부하(5xx)·네트워크에서 다시 보내기 전에 쉬는 초
_DAILY = re.compile(r"per\s*day|perday|daily", re.I)
# 선불 크레딧 소진·지출 한도 (429로 온다). 보통 429 문구에도 'billing details'가 있어 'billing'으로는 가리지 않는다
_BILLING = re.compile(r"prepayment credits|credits are depleted|spending cap", re.I)
# 이 키(프로젝트)에는 이 모델 한도가 아예 없음 (무료 등급에서 못 쓰는 모델 등): 기다려도 풀리지 않는다
_NO_QUOTA = re.compile(r"\blimit:\s*0\b", re.I)
_LOCATION = re.compile(r"location is not supported|user location", re.I)  # 이 PC의 지역 문제: 키를 바꿔도 같다
_NEEDS_BILLING = re.compile(r"not available in your country", re.I)  # 무료 등급만 막힘: 결제한 프로젝트의 키는 된다
# 일괄 결과의 오류 번호는 gRPC 번호로 올 수 있다 (14=UNAVAILABLE 등): HTTP 번호로 바꿔 같은 판정을 쓴다
_GRPC_TO_HTTP = {"3": 400, "4": 504, "5": 404, "7": 403, "8": 429, "9": 400, "13": 500, "14": 503, "16": 401}
BATCH_GET_WAITS = (5, 15, 30)  # 일괄 작업 상태·결과를 볼 때 일시 오류면 그 자리에서 쉬고 다시 보는 초
_SCHEMA_WORDS = re.compile(r"schema|response_?json|responseMimeType|response_?mime", re.I)
# 생각 수준을 받지 않는 모델의 400. 까닭 없이 'invalid argument'라고만 올 때도 한 번은 빼고 보내 본다
_THINKING_WORDS = re.compile(r"thinking|contains an invalid argument", re.I)
_KEY_SHAPE = re.compile(r"AIza[\w-]{20,}")  # 구글 API 키 모양


def price_of(model: str) -> tuple[float, float]:
    """모델의 (입력, 출력) 단가. 버전이 붙은 이름(gemini-3.8-flash-001)도 안다."""
    known = [m for m in PRICE_PER_MTOK if (model or "").startswith(m)]
    return PRICE_PER_MTOK[max(known, key=len)] if known else UNKNOWN_PRICE


def card_cost_estimate(model: str) -> float:
    """카드 한 장을 model로 읽을 때의 어림 비용 (그 모델로 읽은 기록이 없을 때)."""
    pin, pout = price_of(model)
    return (CARD_TOKENS_EST[0] * pin + CARD_TOKENS_EST[1] * pout) / 1_000_000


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


def split_keys(text: str | None) -> list[str]:
    """저장한 키 글 -> 키 목록 (쉼표·줄바꿈·빈칸으로 나눈다, 같은 키는 한 번만, 적은 순서대로)."""
    return list(dict.fromkeys(k for k in re.split(r"[\s,;]+", text or "") if k))


def _key_id(key: str) -> str:
    return hashlib.sha256(b"cardtranslater:" + key.encode("utf-8")).hexdigest()[:16]


# 앱을 켠 동안 모든 클라이언트가 함께 쓴다 (작업마다 새 클라이언트를 만든다)
_DAILY_OUT: dict[tuple[str, str], tuple[float, float, Paused]] = {}  # (키 표시, 모델) -> (풀리는 때, 겪은 때, 까닭)
_SLOW: dict[str, float] = {}  # 늦었던 모델 -> 다시 써 볼 때(time.monotonic)
DAILY_SKIP_S = 1800  # 하루 한도에 닿은 키를 새 작업이 건너뛰는 시간


def daily_out(key: str) -> list[str]:
    """이 키로 보냈다가 하루 한도에 닿은 모델들 (앱을 켠 뒤 겪은 것만: 남은 한도는 구글이 알려 주지 않는다)."""
    now = time.time()
    return sorted(m for (k, m), (until, _at, _why) in list(_DAILY_OUT.items()) if k == _key_id(key) and until > now)


def forget_limits() -> None:
    """기억한 하루 한도와 늦은 모델을 지운다 (테스트)."""
    _DAILY_OUT.clear()
    _SLOW.clear()


class BatchGone(Exception):
    """일괄 작업이 이 키(프로젝트)에 없음 (404): 다른 키로 보냈거나 지워짐."""


class _Rejected(Exception):
    """요청 모양(responseJsonSchema·thinkingConfig)을 받지 않음 (400). thinking: 생각 수준 탓일 수 있음,
    schema: 스키마 필드 탓일 수 있음."""

    def __init__(self, msg: str, thinking: bool = False, schema: bool = True):
        super().__init__(msg)
        self.thinking, self.schema = thinking, schema


class _Retry(Exception):
    """잠깐 쉬고 다시 보낼 오류. wait_s: 쉴 초 (None이면 BUSY_WAITS), final: 다 쓰면 낼 Paused,
    model: 그 모델의 한도·과부하 (다 쓰면 다른 모델로 넘길 수 있다. 네트워크는 False)."""

    def __init__(self, final: Paused, wait_s: float | None = None, model: bool = False, quota: bool = False):
        super().__init__(final.reason)
        self.final, self.wait_s, self.model, self.quota = final, wait_s, model, quota  # quota: 분당 한도(429)


class _KeyBad(NotAvailable):
    """이 키를 쓸 수 없음 (무효·권한 없음·잔액 없음·지출 한도). 키가 여러 개면 이 키를 빼고 다음 키로 넘긴다.
    NotAvailable이라 키가 하나뿐인 곳(연결 시험·일괄 처리)에서는 예전처럼 그대로 멈춘다."""


class _ModelOut(Exception):
    """이 모델이 한도·과부하로 막힘 (다시 보내도 안 풀림). final: 넘길 모델이 없으면 낼 Paused.
    soon_s: 기다리지 않고 바로 다른 키로 넘긴 분당 한도가 풀리기까지의 초 (None이면 이미 기다려 봤거나 오래 막힘).
    busy: 과부하(5xx)라 키와 상관없을 수 있음."""

    def __init__(self, final: Paused, soon_s: float | None = None, busy: bool = False):
        super().__init__(final.reason)
        self.final, self.soon_s, self.busy = final, soon_s, busy


class _SwitchModel(Exception):
    """이 모델은 모든 키가 막혔고 넘길 모델이 있다."""


@dataclass(frozen=True)
class _Limit:
    """요청 하나(키 바꾸기·쉬기·다시 보내기 포함)의 시간 한도. until: 이 시각(time.monotonic)까지."""

    until: float
    total_s: float
    can_switch: bool = False  # 넘길 모델이 있다
    reread: bool = False  # 두 번째 확인·칸 다시 읽기


@dataclass
class _Rest:
    """(키, 모델)이 쉬는 상태. until: 다시 써 볼 때(time.monotonic), final: 막힌 까닭, soon: 아직 기다려 보지 않은
    분당 한도 (이 키는 잠깐 기다리면 풀린다)."""

    until: float
    final: Paused
    soon: bool = False
    inherited: bool = False  # 앞 작업이 겪은 하루 한도: 이 클라이언트는 아직 보내 보지 않았다


@dataclass
class GeminiReply:
    """카드 한 장 읽기의 답. app.extract_cc.CCReply와 같은 이름에 실제로 쓴 비용(spent_usd)을 더했다."""

    regions_json: dict
    model: str
    spent_usd: float = 0.0
    usage: dict = field(default_factory=dict)
    cost_equiv_usd: float = 0.0  # 요금제 환산은 없다


def _png_part(png: bytes) -> dict:
    return {"inlineData": {"mimeType": "image/png", "data": base64.standard_b64encode(png).decode("ascii")}}


class GeminiClient:
    engine = ENGINE

    def __init__(self, api_key: str, timeout_s: float = TIMEOUT_S, base_url: str | None = None,
                 sleep=time.sleep, model: str | None = None, strong_model: str | None = None):
        self._keys = split_keys(api_key)
        if not self._keys:
            raise NotAvailable(f"Gemini API 키가 없습니다 — {KEY_WHERE} 키를 넣으세요")
        self._key = self._keys[0]  # 연결 시험·일괄 처리가 쓰는 키 (일괄 작업은 만든 키에서만 보인다: use_batch_key)
        # 키 여러 개: 쓸 수 없는 키(번호)와 그 이유, (키 번호, 모델) -> 한도·과부하로 쉬는 상태. 여러 작업 스레드가
        # 함께 쓰므로 _lock을 잡고 읽고 쓴다
        self._lock = threading.Lock()
        self._dead: dict[int, NotAvailable] = {}
        self._rests: dict[tuple[int, str], _Rest] = {}
        now = time.time()
        for i, k in enumerate(self._keys):  # 앞 작업이 겪은 하루 한도
            for (kid, m), (until, at, why) in list(_DAILY_OUT.items()):
                if kid == _key_id(k) and until > now and now - at < DAILY_SKIP_S:
                    self._rests[(i, m)] = _Rest(time.monotonic() + until - now, why, inherited=True)
        self._last = threading.local()  # 스레드마다 마지막 요청에 답한 모델 (last_model)
        self.timeout_s = timeout_s
        self.base_url = (base_url or BASE_URL).rstrip("/")  # 부를 때 읽는다 (테스트가 가짜 서버로 바꾼다)
        self._sleep = sleep
        # responseJsonSchema를 거절한 모델 (그 모델은 다시 보내지 않는다). 모델마다 따로이고, 여러 작업 스레드가
        # 함께 쓰므로 더하기만 한다 (한 스레드의 성공이 다른 스레드가 본 거절을 지우지 않게)
        self._schema_rejected: set[str] = set()
        self._thinking_rejected: set[str] = set()  # 생각 수준을 빼니 답한 모델
        self.model = (model or "").strip() or DEFAULT_MODEL
        self.strong_model = (strong_model or "").strip() or STRONG_MODEL

    def model_for(self, model: str | None) -> str:
        """부르는 쪽이 넘긴 모델(Claude ID 또는 Gemini 이름) -> 실제로 보낼 Gemini 모델."""
        m = (model or "").strip()
        if m.startswith("gemini"):
            return m
        return self.strong_model if "opus" in m else self.model

    def fallback_for(self, model: str) -> str | None:
        """model이 한도·과부하로 막혔을 때 넘길 모델 (없으면 None). 지금은 Pro 자리 -> 설정의 모델만."""
        return self.model if model == self.strong_model and self.model != model else None

    def is_resting(self, model: str) -> bool:
        """model이 한도·과부하로 막혀 있나 (그동안 넘길 수 있는 요청은 대체 모델이 답한다)."""
        return self._fresh_key(model) is None or _SLOW.get(model, 0.0) > time.monotonic()

    @property
    def last_model(self) -> str | None:
        """이 스레드의 마지막 요청에 실제로 답한 모델 (다른 모델로 넘겼으면 그 모델)."""
        return getattr(self._last, "model", None)

    def _alive(self) -> list[int]:
        with self._lock:
            return [i for i in range(len(self._keys)) if i not in self._dead]

    def _fresh_key(self, model: str, tried: set[int] = frozenset()) -> int | None:
        """model을 지금 보낼 수 있는 키 번호 (막히지 않은 첫 키, tried는 빼고). 없으면 None."""
        now = time.monotonic()
        for i in self._alive():
            rest = self._rests.get((i, model))
            if i not in tried and (rest is None or rest.until <= now):
                return i
        return None

    def _first_rest(self, model: str, soon: bool = False) -> tuple[int, _Rest] | None:
        """model이 가장 먼저 풀리는 쓸 수 있는 키와 그 상태. soon: 기다려 보지 않은 분당 한도만."""
        rests = [(i, r) for i in self._alive() if (r := self._rests.get((i, model))) and (r.soon or not soon)]
        return min(rests, key=lambda x: x[1].until) if rests else None

    def _forget_inherited(self, model: str) -> bool:
        """앞 작업에서 물려받은 쉼을 지운다 (지운 것이 있으면 True. 다시 생기지 않는다)."""
        with self._lock:
            old = [k for k, r in self._rests.items() if k[1] == model and r.inherited]
            for k in old:
                del self._rests[k]
        return bool(old)

    def _rest(self, key_no: int, model: str, out: _ModelOut) -> None:
        soon = out.soon_s is not None
        until = time.monotonic() + (out.soon_s if soon else out.final.retry_after_s or 60.0)
        with self._lock:
            old = self._rests.get((key_no, model))
            if old is None or until > old.until:  # 다른 스레드가 본 더 긴 한도(하루)를 줄이지 않는다
                self._rests[(key_no, model)] = _Rest(until, out.final, soon)

    def models(self) -> list[str]:
        """키로 쓸 수 있는 생성 모델 이름들 (연결 시험: 키가 있는지만 확인된다)."""
        names, token = [], ""
        for _ in range(20):  # 쪽 수 상한
            q = "?pageSize=1000" + (f"&pageToken={urllib.parse.quote(token)}" if token else "")
            try:
                d = self._call("GET", "/models" + q, None, MODELS_TIMEOUT_S)
            except (_Retry, _ModelOut) as r:  # 연결 시험은 다시 보내지 않는다
                raise r.final from None
            for m in d.get("models") or [] if isinstance(d, dict) else []:
                if isinstance(m, dict) and "generateContent" in (m.get("supportedGenerationMethods") or []):
                    names.append(str(m.get("name", "")).removeprefix("models/"))
            token = d.get("nextPageToken") if isinstance(d, dict) else None
            if not token:
                break
        return sorted(n for n in names if n and gemini_text_model(n))

    def ask_json(self, prompt: str, schema: dict, model: str, system: str,
                 images: list | None = None) -> tuple[dict, float]:
        """(답, 이 요청에 쓴 비용 USD). 답이 깨져 CardError여도 쓴 비용은 spent_usd에 있다.
        images: 함께 볼 PNG 파일 (지시문에서는 파일 이름으로 가리킨다. 예: 아이콘 이름 제안)."""
        parts: list[dict] = []
        for p in images or []:
            parts += [{"text": f"Image file: {Path(p).name}"}, _png_part(Path(p).read_bytes())]
        data, spent, _usage, _used = self._ask([*parts, {"text": prompt}], schema, self.model_for(model), system)
        return data, spent

    def prepare_card(self, project, page_no: int, src_doc, model: str, work_dir, schema: dict,
                     regions=None, fallback: bool = True) -> tuple:
        """카드 한 장의 요청을 만든다 (PDF를 다루므로 주 스레드에서). run_card로 보낸다.
        app.extract.build_params(Anthropic 요청)와 같은 지시문·같은 순서다. work_dir은 쓰지 않는다 (그림을 요청에 싣는다).
        fallback=False: 이 모델이 막혀도 다른 모델로 넘기지 않는다 (두 번째 확인·칸 다시 읽기)."""
        from app.extract import SYSTEM_PROMPT, ocr_excludes, region_crop_png, region_hint

        page = src_doc[page_no - 1]
        regions = project.template.regions_for(page_no) if regions is None else regions
        lang = {"ja": "Japanese", "en": "English"}.get(project.template.source_language,
                                                       project.template.source_language)
        parts: list[dict] = [{"text": f"Source language: {lang}. Card page {page_no}. Regions follow."}]
        for reg in regions:
            parts.append({"text": f"Region name: {reg.name} (kind: {reg.kind}). {region_hint(reg)}"})
            parts.append(_png_part(region_crop_png(page, reg, exclude=ocr_excludes(project.template, page_no))))
        parts.append({"text": "Return one entry per region, in the order given."})
        return parts, schema, self.model_for(model), SYSTEM_PROMPT, fallback

    def run_card(self, prepared: tuple) -> GeminiReply:
        """prepare_card로 만든 요청을 보낸다 (PDF를 다루지 않아 여러 스레드에서 동시에 불러도 된다).
        답의 model은 실제로 읽은 모델이다 (다른 모델로 넘겼으면 그 모델)."""
        parts, schema, model, system, fallback = prepared
        data, spent, usage, used = self._ask(parts, schema, model, system, fallback)
        return GeminiReply(data, used, spent, usage)

    def read_card(self, project, page_no: int, src_doc, model: str, work_dir, schema: dict,
                  regions=None, fallback: bool = True) -> GeminiReply:
        return self.run_card(self.prepare_card(project, page_no, src_doc, model, work_dir, schema, regions,
                                               fallback))

    @eventlog.traced("ai", lambda self, parts, schema, model, system, fallback=True: {
        "engine": ENGINE, "model": model, "images": sum(1 for p in parts if "inlineData" in p) or None,
        "in_chars": sum(len(p.get("text", "")) for p in parts) + len(system)})
    def _ask(self, parts: list[dict], schema: dict, model: str, system: str,
             fallback: bool = True) -> tuple[dict, float, dict, str]:
        """(답, 쓴 비용 USD, 토큰 수, 실제로 쓴 모델). 모든 생성 요청이 여기를 지난다 (이벤트 로그의 ai 동작 하나)."""
        costs.check(self)  # 프로젝트 예산에 닿았으면 Paused
        self._last.errors = {}
        self._last.waited, self._last.retries, self._last.held = 0.0, 0, False
        asked = model
        other = self.fallback_for(model) if fallback else None
        # 넘길 모델도 막혀 있으면 늦다고 끊지 않는다: 답할 수 있는 모델을 버리고 막힌 모델로 가게 된다
        ready = other is not None and self._fresh_key(other) is not None
        if ready and _SLOW.get(model, 0.0) > time.monotonic():  # 조금 전에 늦었던 모델
            model, other, ready = other, None, False
        try:
            d = self._ask_keys(parts, schema, model, system, self._limit(parts, fallback, other is not None, ready))
        except (_SwitchModel, TooSlow) as e:  # 한 번만 넘긴다
            if isinstance(e, TooSlow) and e.model_slow and not self._last.held:  # 넘기지 않는 다시 읽기도 적는다: 다음 작업이 또 기다리지 않게
                _SLOW[model] = time.monotonic() + SLOW_REST_S
            if other is None or (isinstance(e, TooSlow) and not ready):
                raise
            if isinstance(e, TooSlow):
                log.warning("Gemini 응답이 늦어 다른 모델로 넘김: %s -> %s", model, other)
            eventlog.add(fallback_why="slow" if isinstance(e, TooSlow) else "blocked")
            model = other
            d = self._ask_keys(parts, schema, model, system, self._limit(parts, fallback, False, False))
        self._last.model = model
        if model != asked:
            eventlog.add(model_used=model, fallback_from=asked)
        data, spent, usage = self._parse(d, schema, model)
        return data, spent, usage, model

    def _limit(self, parts: list[dict], fallback: bool, can_switch: bool, ready: bool) -> _Limit:
        """can_switch: 넘길 모델이 있다, ready: 그 모델을 지금 보낼 수 있다 (이때만 일찍 넘긴다)."""
        if not fallback:
            total = REREAD_LIMIT_S
        elif ready:
            total = SWITCH_IMAGE_LIMIT_S if any("inlineData" in p for p in parts) else SWITCH_LIMIT_S
        else:
            total = self.timeout_s
        return _Limit(time.monotonic() + total, total, can_switch, reread=not fallback)

    def _ask_keys(self, parts: list[dict], schema: dict, model: str, system: str, limit: _Limit) -> dict:
        """한 모델로 키를 돌아가며 보낸다. 모든 키가 막혔고 넘길 모델이 있으면 _SwitchModel."""
        # 이 요청이 model로 보내 본 키(번호)와 그 까닭. 한 키는 한 번씩, 마지막에 곧 풀리는 키 하나만 한 번 더(last):
        # 보낼 때마다 tried가 늘거나 last가 켜지므로 끝없이 돌지 않는다
        tried: dict[int, Paused] = {}
        last = busy = False
        prev, switched = None, 0
        while True:
            alive = self._alive()
            if not alive:  # 모든 키를 쓸 수 없음: 마지막 이유로 멈춘다
                with self._lock:
                    raise list(self._dead.values())[-1]
            k = self._fresh_key(model, set(tried))
            if k is None:
                soon = None if last else self._first_rest(model, soon=True)
                if soon:  # 분당 한도로 바로 넘겼던 키: 풀릴 때까지 기다렸다가 한 번 더
                    k, last = soon[0], True
                    if (left := soon[1].until - time.monotonic()) > 0:
                        self._check_time(limit, left, _SwitchModel(model) if limit.can_switch else soon[1].final)
                        eventlog.add(key_wait_s=round(left, 1))
                        self._rest_for(left, "key")
                elif limit.can_switch:
                    raise _SwitchModel(model)
                elif self._forget_inherited(model):  # 넘길 모델이 없다: 그 사이 결제를 연결한 키가 있을 수 있어 모두 보내 본다
                    continue
                else:
                    first = self._first_rest(model)
                    if not tried and not last and first:  # 넘길 모델이 없으면 막혔어도 한 번 보내 본다 (예전과 같다)
                        k, last = first[0], True
                    elif first and first[0] not in tried:  # 이 요청이 보내 보지 않은 키가 먼저 풀린다
                        left = first[1].until - time.monotonic()
                        if last or left > MINUTE_WAIT_MAX_S:
                            raise type(first[1].final)(first[1].final.reason, max(1.0, left))
                        k, last = first[0], True  # 곧 풀린다: 멈추지 않고 기다렸다가 한 번
                        if left > 0:
                            self._check_time(limit, left, first[1].final)
                            self._rest_for(left, "key")
                    elif first:
                        raise tried[first[0]]
                    else:
                        back = [i for i in self._alive() if i in tried]
                        if not back:  # 그 사이 다른 스레드가 남은 키를 모두 뺐다: 위에서 그 이유로 멈춘다
                            continue
                        if last:
                            raise tried[back[0]]
                        k, last = back[0], True  # 다른 스레드가 그 키로 성공해 쉼을 지웠다: 살아난 키로 한 번 더
            if prev is not None and k != prev:
                switched += 1
                eventlog.add(key_switches=switched)
            prev = k
            try:
                d = self._send(parts, schema, model, system, k, patient=last or len(alive) == 1, busy_seen=busy,
                               limit=limit)
                _DAILY_OUT.pop((_key_id(self._keys[k]), model), None)
                with self._lock:
                    self._rests.pop((k, model), None)
                return d
            except _KeyBad as e:
                with self._lock:
                    self._dead[k] = e
            except _ModelOut as e:
                self._rest(k, model, e)
                if isinstance(e.final, DailyLimit) and not e.final.never:
                    _DAILY_OUT[(_key_id(self._keys[k]), model)] = (
                        time.time() + (e.final.retry_after_s or 0), time.time(), e.final)
                tried[k] = e.final
                busy = busy or e.busy

    def _parse(self, d: dict, schema: dict, model: str, discount: float = 1.0,
               add_cost: bool = True) -> tuple[dict, float, dict]:
        """generateContent 답 -> (검사한 JSON, 쓴 비용 USD, 토큰 수). 깨졌으면 CardError(쓴 비용과 함께).
        add_cost=False(일괄 결과): app.costs·이벤트 로그에는 부르는 쪽이 한 번에 적는다."""
        usage = d.get("usageMetadata") if isinstance(d, dict) else None
        spent = usage_cost(usage, model) * discount
        if spent and add_cost:
            costs.add(self, spent)
        if isinstance(usage, dict) and add_cost:
            think = int(usage.get("thoughtsTokenCount") or 0)  # Claude처럼 tokens_out에 생각 토큰을 넣어 센다
            eventlog.add(tokens_in=usage.get("promptTokenCount"),
                         tokens_out=int(usage.get("candidatesTokenCount") or 0) + think,
                         tokens_think=think, cost_usd=round(spent, 6))
        if add_cost:
            _note_answer(d)
        text = _answer_text(d, spent)
        fenced = _FENCE.match(text)
        try:
            data = json.loads(fenced.group(1) if fenced else text)
        except json.JSONDecodeError as e:
            raise CardError(f"Gemini의 답이 JSON이 아닙니다: {e}", spent_usd=spent) from None
        wrong = schema_error(data, schema)
        if wrong:
            raise CardError(f"Gemini의 답이 정한 모양이 아닙니다 ({wrong})", spent_usd=spent)
        return data, spent, usage if isinstance(usage, dict) else {}

    # ------------------------------------------------------------ 일괄 처리 (Batch API)
    @property
    def batch_key_id(self) -> str:
        """지금 일괄 처리에 쓰는 키의 표시 (키를 되살릴 수 없는 지문). 작업 기록에 남겨 만든 키를 다시 찾는다."""
        return _key_id(self._key)

    def batch_get_any(self, name: str) -> tuple:
        """batch_get을 키마다: 만든 키를 적어 두지 않은 예전 작업(1.70.0까지)을 찾는다. 모든 키에 없으면 BatchGone."""
        for i, k in enumerate(self._keys, 1):
            self._key = k
            try:
                return self.batch_get(name)
            except BatchGone:
                if i == len(self._keys):
                    raise
        raise AssertionError("닿지 않음")

    def use_batch_key(self, key_id: str | None) -> bool:
        """일괄 처리에 쓸 키를 고른다 (None이면 첫 키). 그 키가 이제 없으면 False (그대로 둔다)."""
        k = self._keys[0] if key_id is None else next((x for x in self._keys if _key_id(x) == key_id), None)
        if k is None:
            return False
        self._key = k
        return True

    def batch_body(self, prepared: tuple) -> dict:
        """prepare_card로 만든 요청 -> 일괄 작업에 넣을 generateContent 몸통 (스키마 방식)."""
        parts, schema, _model, system, _fallback = prepared
        return self._body(parts, schema, system, True)

    def batch_create(self, model: str, items: list[tuple[str, dict]], token: str) -> str:
        """items: (key, batch_body) -> 작업 이름 (batches/…). token은 display_name에 붙여 batch_find로 찾는다.
        만들기는 그 자리에서 다시 보내지 않는다 (멱등이 아니라 두 번 청구될 수 있다): 한도·과부하·네트워크면 Paused."""
        body = {"batch": {"display_name": f"cardtranslater-{token}", "input_config": {"requests": {"requests": [
            {"request": b, "metadata": {"key": k}} for k, b in items]}}}}
        path = f"/models/{urllib.parse.quote(model, safe='-._')}:batchGenerateContent"
        name = _batch_name(self._batch_call("POST", path, body))
        if not name:
            raise CardError("Gemini가 일괄 작업 이름을 보내지 않았습니다")
        return name

    def batch_find(self, token: str) -> str | None:
        """display_name이 token으로 끝나는 작업 이름 (만들기 답을 못 받았을 때 이미 만들어졌나 본다)."""
        page = ""
        for _ in range(20):  # 쪽 수 상한
            q = "?pageSize=100" + (f"&pageToken={urllib.parse.quote(page)}" if page else "")
            d = self._batch_call("GET", "/batches" + q, None)
            for b in d.get("batches") or d.get("operations") or []:
                if isinstance(b, dict) and str(_batch_field(b, "displayName", "display_name") or "").endswith(token):
                    return _batch_name(b)
            page = d.get("nextPageToken")
            if not page:
                break
        return None

    def batch_get(self, name: str) -> tuple[str, list[tuple[str | None, dict | None, str]] | None]:
        """(상태, 결과). 상태는 PENDING·RUNNING·SUCCEEDED·FAILED·CANCELLED·EXPIRED (앞의 JOB_STATE_·BATCH_STATE_를 뗀다).
        결과는 SUCCEEDED일 때만: [(key 또는 None, generateContent 답 또는 None, 오류 글)], 보낸 순서."""
        try:
            d = self._batch_call("GET", "/" + name.lstrip("/"), None)
        except NotAvailable as e:
            if "(404)" in str(e):
                raise BatchGone(name) from None
            raise
        state = str(_batch_field(d, "state") or "").removeprefix("JOB_STATE_").removeprefix("BATCH_STATE_")
        if d.get("done") and state not in BATCH_DONE:  # 작업(operation) 모양으로만 답할 때
            state = "FAILED" if d.get("error") else "SUCCEEDED"
        if state != "SUCCEEDED":
            return state or "PENDING", None
        out = _batch_field(d, "output", "dest") or d.get("response") or {}
        if not isinstance(out, dict):
            return state, []
        inl = out.get("inlinedResponses")
        if isinstance(inl, dict):
            inl = inl.get("inlinedResponses")
        if isinstance(inl, list):
            return state, [_batch_item(x) for x in inl if isinstance(x, dict)]
        f = out.get("responsesFile") or out.get("fileName")
        return state, [_batch_item(x) for x in self._download_jsonl(str(f))] if f else []

    def batch_reply(self, d: dict, schema: dict, model: str) -> GeminiReply:
        """일괄 결과 하나 -> GeminiReply (할인 가격. app.costs에는 부르는 쪽이 한 번에 적는다)."""
        data, spent, usage = self._parse(d, schema, model, BATCH_DISCOUNT, add_cost=False)
        return GeminiReply(data, model, spent, usage)

    def _batch_call(self, method: str, path: str, body: dict | None) -> dict:
        # 만들기(POST)는 그 자리에서 다시 보내지 않는다 (멱등이 아니다. 다시 실행하면 batch_find로 찾아 이어 간다).
        # 상태 보기(GET)는 몇 번 쉬고 다시 본다: 한 번의 일시 오류로 일괄 작업 받아 오기 전체를 멈추지 않게
        waits = BATCH_GET_WAITS if method == "GET" else ()
        for attempt in range(len(waits) + 1):
            try:
                return self._call(method, path, body, self.timeout_s)
            except (_Retry, _ModelOut) as r:
                if attempt == len(waits) or isinstance(r, _ModelOut):
                    raise r.final from None
                eventlog.add(retries=attempt + 1)
                self._wait(waits[attempt])
            except _Rejected as e:
                raise CardError(f"Gemini가 일괄 요청을 거절했습니다: {e}") from None
        raise AssertionError("닿지 않음")

    def _download_jsonl(self, file_name: str) -> list[dict]:
        root = self.base_url.rsplit("/", 1)[0]  # …/v1beta -> …
        req = urllib.request.Request(f"{root}/download/v1beta/{file_name}:download?alt=media",
                                     headers={"x-goog-api-key": self._key})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            ex = _http_error(e, False, self._keys)
            raise (ex.final if isinstance(ex, (_Retry, _ModelOut)) else ex) from None
        except (OSError, http.client.HTTPException):
            raise Paused("Gemini 서버에 연결할 수 없습니다 (인터넷 연결을 확인하세요)", 120) from None
        rows = []
        for line in raw.splitlines():
            try:
                x = json.loads(line)
            except ValueError:
                continue
            if isinstance(x, dict):
                rows.append(x)
        return rows

    def _send(self, parts: list[dict], schema: dict, model: str, system: str, key_no: int = 0,
              patient: bool = True, busy_seen: bool = False, limit: _Limit | None = None) -> dict:
        """스키마 방식·낮은 생각 수준으로 보내고, 모델이 거절한 것은 하나씩 빼고 다시 보낸다 (생각 수준 -> 스키마).
        limit: 이 시각까지만 기다린다. 다시 읽기면 그림이 있어도 생각을 줄인다."""
        use_schema = model not in self._schema_rejected
        think = (((limit is not None and limit.reread) or not any("inlineData" in p for p in parts))
                 and not model.startswith(_NO_THINKING_LEVEL)
                 and model not in self._thinking_rejected)
        dropped = False
        while True:
            try:
                d = self._generate(parts, schema, model, system, use_schema, key_no, think=think, patient=patient,
                                   busy_seen=busy_seen, limit=limit)
            except _Rejected as e:
                if e.thinking and think:
                    think, dropped = False, True
                elif e.schema and use_schema:
                    use_schema = False
                    self._schema_rejected.add(model)
                elif e.schema:
                    raise CardError(f"Gemini가 요청을 거절했습니다: {e}") from None
                else:
                    raise CardError(f"Gemini 오류 (400): {e}") from None
                continue
            if dropped:  # 빼니 답했다: 다음부터 빼고 보낸다
                self._thinking_rejected.add(model)
            return d

    def _body(self, parts: list[dict], schema: dict, system: str, use_schema: bool, think: bool = False) -> dict:
        cfg = {"responseMimeType": "application/json"}
        if use_schema:
            cfg["responseJsonSchema"] = schema
        else:
            system += ("\n\nAnswer with one JSON object only, matching this JSON schema exactly:\n"
                       + json.dumps(schema, ensure_ascii=False))
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": cfg}
        if think:  # 글만 보내는 요청(번역·용어집)과 다시 읽기: 생각을 줄여 대기를 줄인다. 처음 읽기는 모델 기본 그대로
            cfg["thinkingConfig"] = {"thinkingLevel": LOW_THINKING}
        return body

    def _generate(self, parts: list[dict], schema: dict, model: str, system: str, use_schema: bool,
                  key_no: int = 0, think: bool = False, patient: bool = True, busy_seen: bool = False,
                  limit: _Limit | None = None) -> dict:
        """patient=False: 분당 한도면 쉬지 않고 바로 _ModelOut (_ask가 다른 키로 넘기고, 모두 막히면 돌아온다).
        busy_seen: 다른 키에서 이미 과부하를 기다려 봤다 (키마다 또 기다리지 않는다)."""
        body = self._body(parts, schema, system, use_schema, think)
        eventlog.add(thinking=LOW_THINKING if think else "default", schema_mode="json_schema" if use_schema else "prompt")
        path = f"/models/{urllib.parse.quote(model, safe='-._')}:generateContent"
        for attempt in range(RETRIES + 1):
            self._check_time(limit)
            timeout = self.timeout_s if limit is None else min(self.timeout_s, limit.until - time.monotonic())
            try:
                return self._call("POST", path, body, timeout, self._keys[key_no],
                                  late=eventlog.bind(lambda raw: self._late_cost(raw, model)))
            except _Retry as r:
                busy = r.model and not r.quota
                long = (r.wait_s or 0) > MINUTE_WAIT_MAX_S
                if r.quota and not patient and not long:
                    raise _ModelOut(r.final, soon_s=r.wait_s) from None
                if attempt == RETRIES or long or (busy and busy_seen):
                    raise (_ModelOut(r.final, busy=busy) if r.model else r.final) from None
                wait = r.wait_s if r.wait_s is not None else BUSY_WAITS[min(attempt, len(BUSY_WAITS) - 1)]
                stop = None  # 과부하(503)가 오래 이어짐: 늦은 것으로 본다
                if not r.model:
                    stop = r.final  # 네트워크: 모델을 바꿔도 같다
                elif r.quota:
                    stop = _SwitchModel(model) if limit is not None and limit.can_switch else r.final
                self._check_time(limit, wait, stop)
                # 키·모델을 바꿔도 이어서 더한다 (이 요청에서 쉰 시간과 다시 보낸 횟수의 합)
                self._last.waited = getattr(self._last, "waited", 0.0) + wait
                self._last.retries = getattr(self._last, "retries", 0) + 1
                eventlog.add(retry_wait_s=round(self._last.waited, 1), retries=self._last.retries)
                self._rest_for(wait, "quota" if r.quota else "busy" if r.model else "network")
        raise AssertionError("닿지 않음")

    @staticmethod
    def _check_time(limit: _Limit | None, wait: float = 0.0, stop: Exception | None = None) -> None:
        """wait초 쉬고 나서 답을 받을 시간이 남지 않으면 쉬지 않고 바로 TooSlow.
        stop: 늦어서가 아니라 한도·네트워크 때문에 쉬려던 것이면 대신 낼 예외 (다시 읽기는 늘 TooSlow)."""
        if limit is not None and limit.until - time.monotonic() - wait < min(REREAD_MIN_S, limit.total_s / 2):
            if stop is not None and not limit.reread:
                raise stop
            what = "다시 읽지" if limit.reread else "답을 받지"
            slow = TooSlow(f"Gemini 서버가 바쁘거나 한도에 닿아 {limit.total_s:.3g}초 안에 {what} 못했습니다. "
                           "잠시 뒤 다시 하세요", 120)
            slow.model_slow = stop is None
            raise slow

    def _rest_for(self, seconds: float, why: str) -> None:
        """다시 보내기 전에 쉰다. 쉬기 시작할 때 까닭을 이벤트 로그에 남긴다 (key: 막힌 키가 풀리기를 기다림):
        도는 중인 요청이 답을 기다리는지 쉬는지 로그로 가릴 수 있게."""
        eventlog.emit("ai.wait", engine=ENGINE, why=why, wait_ms=round(seconds * 1000))
        if why != "busy":  # 한도·네트워크로 시간을 썼다: 시간이 다 돼도 모델이 늦은 것으로 적지 않는다
            self._last.held = True
        self._wait(seconds)

    def _wait(self, seconds: float) -> None:
        cancel = active_cancel()
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if cancel:
                cancel.check()
            self._sleep(min(1.0, left))

    def _note_error(self, path: str, kind: str) -> None:
        """생성 요청이 한 번 실패할 때마다: 오류 번호별 횟수를 이벤트 로그(http_errors)에, 한 줄을 동작 로그에 남긴다.
        다시 보내서 끝내 성공해도 왜 오래 걸렸는지 남는다. 서버가 보낸 글과 키는 넣지 않는다."""
        if not path.endswith(":generateContent"):
            return
        errors = getattr(self._last, "errors", None) or {}
        self._last.errors = errors = {**errors, kind: errors.get(kind, 0) + 1}
        self._last.kind = kind
        eventlog.add(http_errors=errors)
        log.info("Gemini 요청 실패: %s (%s, 이 요청에서 %d번째)", kind,
                 path.removeprefix("/models/").removesuffix(":generateContent"), sum(errors.values()))

    def _late_cost(self, raw: bytes, model: str) -> None:
        """취소하거나 시간이 다 되어 버린 요청에 뒤늦게 온 답: 내용은 쓰지 않고 비용만 프로젝트에 적는다."""
        try:
            d = json.loads(raw)
        except ValueError:
            return
        usage = d.get("usageMetadata") if isinstance(d, dict) else None
        spent = usage_cost(usage, model)
        costs.add(self, spent)
        if isinstance(usage, dict):
            think = int(usage.get("thoughtsTokenCount") or 0)
            eventlog.ai_late(engine=ENGINE, model=model, tokens_in=usage.get("promptTokenCount"),
                             tokens_out=int(usage.get("candidatesTokenCount") or 0) + think, tokens_think=think,
                             cost_usd=round(spent, 6))

    def _open(self, req, timeout: float, late=None) -> bytes:
        """요청을 보내고 답을 받는다. 작업에 취소가 걸려 있으면 답을 기다리는 동안에도 1초마다 취소를 본다
        (서버가 요청을 받아 놓고 답하지 않으면 시간 초과까지 몇 분 동안 취소가 먹지 않았다). 취소하거나 timeout이 지나면
        그 요청은 버리고(late가 있으면 끊지 않고 뒤에서 self.timeout_s까지 받는다), 뒤늦게 답이 오면 late(답)을 부른다 (비용 적기. 그 전에 프로그램을 끄면 적지 못한다)."""
        def fetch() -> bytes:
            with urllib.request.urlopen(req, timeout=max(timeout, self.timeout_s) if late else timeout) as r:
                return r.read()

        cancel = active_cancel()
        if cancel is None and late is None:
            return fetch()
        # late가 없는 일괄 처리(큰 파일)는 전체 시간을 재지 않는다: 데이터가 오가는 중에 끊지 않게 (urlopen의 제한만)
        end = time.monotonic() + timeout if late else float("inf")
        box: dict = {}
        lock = threading.Lock()  # 답이 온 순간과 취소한 순간이 겹쳐도 비용을 꼭 한 번 적게

        def run():
            try:
                raw = fetch()
            except BaseException as e:  # 기다리는 쪽에서 다시 낸다
                box["err"] = e
                return
            with lock:
                box["raw"] = raw
                left = box.get("left")
            if left and late:
                late(raw)

        t = threading.Thread(target=run, name="gemini-request", daemon=True)
        t.start()
        while t.is_alive():
            try:
                if cancel:
                    cancel.check()
                if (left_s := end - time.monotonic()) <= 0:
                    raise TimeoutError
            except BaseException:
                with lock:
                    box["left"] = True
                    raw = box.get("raw")
                if raw is not None and late:
                    late(raw)
                raise
            t.join(min(1.0, left_s))
        if "err" in box:
            raise box["err"]
        return box["raw"]

    def _call(self, method: str, path: str, body: dict | None, timeout: float, key: str | None = None,
              late=None) -> dict:
        """요청 한 번. 생성 요청은 시도마다 이벤트 로그에 ai.try 한 줄(결과·걸린 시간·키 번호)을 남긴다."""
        if not path.endswith(":generateContent"):
            return self._http(method, path, body, timeout, key, late)
        t0, self._last.kind, out = time.monotonic(), None, "ok"
        try:
            return self._http(method, path, body, timeout, key, late)
        except Cancelled:
            out = "cancelled"
            raise
        except BaseException:
            out = self._last.kind or "bad_answer"
            raise
        finally:
            eventlog.emit("ai.try", engine=ENGINE, model=path.removeprefix("/models/").removesuffix(":generateContent"),
                          outcome=out, dur_ms=round((time.monotonic() - t0) * 1000), timeout_s=round(timeout),
                          key_no=self._keys.index(key) + 1 if key in self._keys else 1, keys=len(self._keys))

    def _http(self, method: str, path: str, body: dict | None, timeout: float, key: str | None = None,
              late=None) -> dict:
        req = urllib.request.Request(
            self.base_url + path, None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
            {"Content-Type": "application/json", "x-goog-api-key": key or self._key}, method=method)
        # 시간 초과는 다시 보내지 않고 멈춘다: 긴 답·긴 생각 탓이면 다시 보내도 또 넘기고, 그동안 취소도 못 한다
        slow = TooSlow(f"Gemini가 {timeout:.3g}초 안에 답하지 않았습니다. 잠시 뒤 다시 하세요", 120)
        try:
            raw = self._open(req, timeout, late)
        except urllib.error.HTTPError as e:
            self._note_error(path, str(e.code))
            raise _http_error(e, body is not None, self._keys) from None
        except TimeoutError:
            self._note_error(path, "timeout")
            raise slow from None
        except (OSError, http.client.HTTPException) as e:  # URLError 포함
            if isinstance(getattr(e, "reason", None), TimeoutError):
                slow.model_slow = False  # 연결하는 중의 시간 초과: 네트워크 문제일 수 있다
                self._note_error(path, "timeout")
                raise slow from None
            self._note_error(path, "network")
            raise _Retry(Paused("Gemini 서버에 연결할 수 없습니다 (인터넷 연결을 확인하세요)", 120)) from None
        try:
            d = json.loads(raw)
        except ValueError:
            raise CardError("Gemini의 답을 읽을 수 없습니다") from None
        if not isinstance(d, dict):
            raise CardError("Gemini의 답을 읽을 수 없습니다")
        return d


def _batch_field(d: dict, *names):
    """작업 필드: 맨 위 또는 metadata 안 (공식 문서 안에서도 자리가 다르다)."""
    meta = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
    for src in (d, meta):
        for n in names:
            if src.get(n):
                return src[n]
    return None


def _batch_name(d: dict) -> str | None:
    meta = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
    for n in (d.get("name"), meta.get("name")):
        if isinstance(n, str) and n.startswith("batches/"):
            return n
    return None


def _batch_item(x: dict) -> tuple[str | None, dict | None, str]:
    """일괄 결과 한 줄 -> (key, 답 또는 None, 오류 글). 오류 글은 상태 번호로 시작한다 (예: "400 …")."""
    meta = x.get("metadata") if isinstance(x.get("metadata"), dict) else {}
    key = x.get("key") or meta.get("key")
    resp = x.get("response") if isinstance(x.get("response"), dict) else None
    msg = ""
    if x.get("error") or resp is None:
        e = x["error"] if isinstance(x.get("error"), dict) else {"message": str(x.get("error") or "답 없음")}
        code = str(e.get("code", ""))
        code = str(_GRPC_TO_HTTP.get(code, code))
        msg = eventlog.outside_text(_hide_keys(f"{code} {e.get('message', '')}".strip())[:300])
    return (str(key) if key else None), resp, msg


def finish_reason(d) -> str | None:
    """답이 끝난 까닭 (없거나 모양이 다르면 None)."""
    try:
        return d["candidates"][0].get("finishReason")
    except (KeyError, IndexError, TypeError, AttributeError):
        return None


def _note_answer(d: dict) -> None:
    """답의 끝난 까닭과 글자 수 (글은 남기지 않는다). 깨진 답도 남게 검사하기 전에 부른다."""
    try:
        cand = d["candidates"][0]
        parts = (cand.get("content") or {}).get("parts") or []
        eventlog.add(stop_reason=finish_reason(d),
                     out_chars=sum(len(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")))
    except (KeyError, IndexError, TypeError, AttributeError):
        pass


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


def _hide_keys(text: str, keys: list[str] = ()) -> str:
    """서버의 글에 낀 API 키를 가린다 (정지된 키의 오류 글에 키가 그대로 들어 있을 수 있다)."""
    for k in keys:
        text = text.replace(k, masked(k)) if len(k) >= 8 else text  # 짧은 글은 키가 아니라 보통 낱말일 수 있다
    return _KEY_SHAPE.sub(lambda m: masked(m.group()), text)


def _http_error(e: urllib.error.HTTPError, is_post: bool, keys: list[str] = ()) -> Exception:
    err = _error_body(e)
    full = _hide_keys(str(err.get("message") or e.reason), keys)  # 판정은 전체 글로: 까닭이 300자 뒤에 있을 수 있다
    msg = eventlog.outside_text(full[:300])
    status = str(err.get("status") or "")
    details = err.get("details") if isinstance(err.get("details"), list) else []
    reasons = {str(x.get("reason")) for x in details if isinstance(x, dict) and x.get("reason")}
    if "API_KEY_INVALID" in reasons or e.code in (401, 403):
        return _KeyBad(f"Gemini API 키를 쓸 수 없습니다 ({e.code}): {msg}. {KEY_WHERE} 키를 확인하세요")
    if e.code == 402 or _BILLING.search(full):
        return _KeyBad(f"Gemini 선불 잔액이 없거나 지출 한도에 닿았습니다 ({e.code}): {msg}. "
                            "Google AI Studio에서 결제를 확인하세요")
    if e.code == 404:
        return NotAvailable(f"Gemini 모델을 찾을 수 없습니다 (404): {msg}. 설정에서 ‘연결 시험’으로 모델을 고르세요")
    if e.code == 400 and _LOCATION.search(full):
        return NotAvailable(f"Gemini를 쓸 수 없습니다: {msg}")
    if e.code == 400 and (status == "FAILED_PRECONDITION" or _NEEDS_BILLING.search(full)):  # 프로젝트마다 다르다
        return _KeyBad(f"Gemini를 쓸 수 없습니다: {msg}")
    if e.code == 429:
        return _quota(details, msg, full)
    if e.code >= 500:
        return _Retry(Paused(f"Gemini 서버가 바쁩니다 ({e.code}). 잠시 뒤 다시 하세요: {msg}", 300), model=True)
    if e.code == 400 and is_post:  # 스키마·생각 수준을 못 받는 모델·버전: 빼고 다시
        schema, thinking = bool(_SCHEMA_WORDS.search(full)), bool(_THINKING_WORDS.search(full))
        if schema or thinking:
            return _Rejected(msg, thinking, schema)
    return CardError(f"Gemini 오류 ({e.code}): {msg}")


def _quota(details: list, msg: str, full: str) -> Exception:
    """429: 하루 한도면 바로 멈추고(태평양 시간 자정까지), 아니면 알려 준 시간만큼 쉬고 다시.
    msg: 화면에 보일 글(줄임), full: 판정할 전체 글."""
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
    if _NO_QUOTA.search(full):
        none = DailyLimit(f"이 Gemini 키(프로젝트)에는 이 모델의 한도가 없습니다 (무료 등급에서 못 쓰는 모델일 수 "
                          f"있습니다). 설정에서 다른 모델을 고르거나 결제를 연결하세요: {msg}",
                          seconds_to_pacific_midnight())
        none.never = True
        return _ModelOut(none)
    if any(_DAILY.search(q) for q in quota_ids) or (not quota_ids and _DAILY.search(full)):
        wait = seconds_to_pacific_midnight()
        return _ModelOut(DailyLimit(f"Gemini 하루 한도에 닿았습니다. 태평양 시간 자정(약 {wait / 3600:.0f}시간 뒤)에 다시 "
                                    f"채워집니다. 결제를 연결하면 한도가 크게 오릅니다: {msg}", wait))
    return _Retry(Paused(f"Gemini 분당 한도에 닿았습니다. 잠시 뒤 다시 하세요: {msg}", max(60.0, retry or 60)),
                  wait_s=retry if retry is not None else 30, model=True, quota=True)


def _error_body(e: urllib.error.HTTPError) -> dict:
    try:
        err = json.loads(e.read().decode("utf-8", "replace")).get("error")
    except (OSError, ValueError, AttributeError):
        return {}
    return err if isinstance(err, dict) else {"message": str(err)}

"""Gemini 번역 엔진 (app.llm_gemini): 테스트 안에서 띄운 가짜 Gemini REST 서버로 확인한다 (실제 구글 호출 없음)."""

from __future__ import annotations

import base64
import json
import re
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import costs, llm_gemini, service, settings
from app.extract import Paused
from app.extract_cc import CardError, NotAvailable
from app.llm import complete_json
from app.llm_gemini import GeminiClient, seconds_to_pacific_midnight, usage_cost
from app.translate import load_cache
from tests.test_translate import _project

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"], "additionalProperties": False}
USAGE = {"promptTokenCount": 1000, "candidatesTokenCount": 100, "thoughtsTokenCount": 100}


def _ok(text, usage=USAGE, finish="STOP"):
    return 200, {"candidates": [{"finishReason": finish, "content": {"parts": [{"text": text}]}}],
                 "usageMetadata": usage}


def _err(code, status, message="m", details=()):
    return code, {"error": {"code": code, "status": status, "message": message, "details": list(details)}}


class FakeGemini:
    """answer(path, body) -> (HTTP 번호, dict). 받은 요청은 calls에 (경로, 머리, 본문)으로 모은다."""

    def __init__(self, answer):
        self.calls, outer = [], self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def _send(self, code, data):
                raw = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                outer.calls.append((self.path, {k.lower(): v for k, v in self.headers.items()}, None))
                self._send(*answer(self.path, None))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                self._send(*answer(self.path, body))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/v1beta"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def bodies(self):
        return [b for _p, _h, b in self.calls if b is not None]


@pytest.fixture
def serve(monkeypatch):
    made, waits = [], []
    monkeypatch.setattr(GeminiClient, "_wait", lambda self, s: waits.append(s))  # 실제로 쉬지 않는다
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("app.settings.env_files", lambda: [])  # 개발 PC의 .env 키를 보지 않게

    def make(answer):
        made.append(FakeGemini(answer))
        monkeypatch.setattr(llm_gemini, "BASE_URL", made[-1].url)
        return made[-1]
    make.waits = waits
    yield make
    for s in made:
        s.httpd.shutdown()
        s.httpd.server_close()


def _client(srv):
    return GeminiClient("test-key-123", base_url=srv.url)


# ---------------------------------------------------------------- 요청 하나
def test_json_schema_request_cost_and_key_header(serve):
    srv = serve(lambda p, b: _ok('{"a": "가"}'))
    data, spent = _client(srv).ask_json("원문", SCHEMA, "gemini-3.8-flash", "지시")
    assert data == {"a": "가"}
    assert spent == pytest.approx((1000 * 1.50 + 200 * 7.50) / 1e6)  # 생각 토큰도 출력 단가
    [(path, headers, body)] = srv.calls
    assert path == "/v1beta/models/gemini-3.8-flash:generateContent"
    assert headers["x-goog-api-key"] == "test-key-123" and "key=" not in path  # 키는 주소에 넣지 않는다
    assert body["generationConfig"] == {"responseMimeType": "application/json", "responseJsonSchema": SCHEMA,
                                        "thinkingConfig": {"thinkingLevel": "low"}}  # 글만 보내면 생각을 줄인다
    assert body["systemInstruction"]["parts"][0]["text"] == "지시"
    assert body["contents"][0]["parts"][0]["text"] == "원문"


def test_schema_field_rejected_falls_back_to_prompt(serve):
    srv = serve(lambda p, b: _err(400, "INVALID_ARGUMENT", "Unknown name responseJsonSchema")
                if "responseJsonSchema" in b["generationConfig"] else _ok('```json\n{"a": "x"}\n```'))
    c = _client(srv)
    assert c.ask_json("p", SCHEMA, "gemini-3.8-flash", "s")[0] == {"a": "x"}
    assert c.ask_json("p", SCHEMA, "gemini-3.8-flash", "s")[0] == {"a": "x"}
    assert len(srv.bodies) == 3  # 두 번째 요청은 처음부터 지시문 방식
    assert "JSON schema" in srv.bodies[-1]["systemInstruction"]["parts"][0]["text"]


@pytest.mark.parametrize("answer, exc, text", [
    (_err(400, "INVALID_ARGUMENT", "API key not valid.",
          [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}]), NotAvailable, "키"),
    (_err(403, "PERMISSION_DENIED"), NotAvailable, "키"),
    (_err(402, "RESOURCE_EXHAUSTED"), NotAvailable, "잔액"),
    (_err(404, "NOT_FOUND"), NotAvailable, "모델"),
    (_err(400, "FAILED_PRECONDITION", "not available in your country"), NotAvailable, "country"),
    (_ok('{"a": 1}'), CardError, "모양"),
    (_ok("not json"), CardError, "JSON"),
    (_ok('{"a": "x"', finish="MAX_TOKENS"), CardError, "잘렸"),
    (_ok("", finish="SAFETY"), CardError, "SAFETY"),
    ((200, {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}), CardError, "막았"),
])
def test_errors_are_mapped(serve, answer, exc, text):
    srv = serve(lambda p, b: answer)
    with pytest.raises(exc, match=text):
        _client(srv).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")


def test_broken_answer_still_reports_spent(serve):
    srv = serve(lambda p, b: _ok("not json"))
    with pytest.raises(CardError) as e:
        _client(srv).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")
    assert e.value.spent_usd > 0


def test_minute_quota_waits_given_delay_then_same_key(serve):
    n = {"i": 0}

    def answer(p, b):
        n["i"] += 1
        if n["i"] == 1:
            return _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
                {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                 "violations": [{"quotaMetric": "generate_content_free_tier_requests",
                                 "quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "17s"}])
        return _ok('{"a": "b"}')
    srv = serve(answer)
    assert _client(srv).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")[0] == {"a": "b"}
    assert serve.waits == [17.0]
    assert {h["x-goog-api-key"] for _p, h, _b in srv.calls} == {"test-key-123"}  # 키를 바꾸지 않는다


def test_daily_quota_pauses_until_pacific_midnight(serve):
    srv = serve(lambda p, b: _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "40s"}]))
    with pytest.raises(Paused, match="하루 한도") as e:
        _client(srv).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")
    assert len(srv.calls) == 1 and serve.waits == []  # 다시 보내지 않는다
    assert e.value.retry_after_s > 60


def test_long_minute_delay_pauses_instead_of_waiting(serve):
    srv = serve(lambda p, b: _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "300s"}]))
    with pytest.raises(Paused, match="분당") as e:
        _client(srv).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")
    assert len(srv.calls) == 1 and e.value.retry_after_s == 300


def test_overload_retries_then_pauses(serve):
    srv = serve(lambda p, b: _err(503, "UNAVAILABLE", "The model is overloaded"))
    with pytest.raises(Paused, match="바쁩니다"):
        _client(srv).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")
    assert len(srv.calls) == 1 + llm_gemini.RETRIES and serve.waits == list(llm_gemini.BUSY_WAITS)


# ---------------------------------------------------------------- 다른 모델로 넘기기 (조사 문서 4장)
PRO, FLASH = "gemini-3.1-pro-preview", "gemini-3.8-flash"
DAILY = _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}])


def _models_sent(srv):
    return [re.search(r"models/([^:]+):", p).group(1) for p, _h, b in srv.calls if b is not None]


def test_pro_daily_quota_falls_back_to_flash_and_stays_there(serve):
    srv = serve(lambda p, b: DAILY if PRO in p else _ok('{"a": "f"}'))
    c = GeminiClient("k", model=FLASH)
    assert c.ask_json("p", SCHEMA, "claude-opus-5-5", "s")[0] == {"a": "f"}
    assert c.ask_json("p", SCHEMA, "claude-opus-5-5", "s")[0] == {"a": "f"}
    assert _models_sent(srv) == [PRO, FLASH, FLASH]  # 막힌 Pro는 다시 두드리지 않는다
    assert {h["x-goog-api-key"] for _p, h, _b in srv.calls} == {"k"}  # 키는 그대로
    assert serve.waits == []


def test_pro_overload_falls_back_after_retries(serve):
    srv = serve(lambda p, b: _err(503, "UNAVAILABLE", "overloaded") if PRO in p else _ok('{"a": "f"}'))
    reply = GeminiClient("k", model=FLASH).run_card(([{"text": "x"}], SCHEMA, PRO, "s", True))
    assert reply.model == FLASH and reply.spent_usd == pytest.approx(usage_cost(USAGE, FLASH))  # 실제로 읽은 모델
    assert _models_sent(srv) == [PRO] * (1 + llm_gemini.RETRIES) + [FLASH]


def test_no_fallback_when_not_allowed_or_nothing_to_fall_to(serve):
    srv = serve(lambda p, b: DAILY)
    c = GeminiClient("k", model=FLASH)
    with pytest.raises(Paused, match="하루 한도"):
        c.run_card(([{"text": "x"}], SCHEMA, PRO, "s", False))  # 두 번째 확인·다시 읽기
    with pytest.raises(Paused, match="하루 한도"):
        c.ask_json("p", SCHEMA, "claude-sonnet-5-5", "s")  # Flash 자리: 넘길 모델이 없다
    with pytest.raises(Paused, match="하루 한도"):
        c.ask_json("p", SCHEMA, "claude-opus-5-5", "s")  # 둘 다 막힘: 한 번만 넘기고 멈춘다
    assert _models_sent(srv) == [PRO, FLASH, FLASH]
    assert GeminiClient("k", model=PRO).fallback_for(PRO) is None  # 설정의 모델이 Pro면 넘길 곳이 없다


def test_network_failure_does_not_fall_back(serve, monkeypatch):
    c = GeminiClient("k", model=FLASH)
    sent = []
    monkeypatch.setattr(c, "_generate", lambda parts, schema, model, *_a, **_kw: (
        sent.append(model), (_ for _ in ()).throw(Paused("Gemini 서버에 연결할 수 없습니다", 120)))[1])
    with pytest.raises(Paused, match="연결"):
        c.ask_json("p", SCHEMA, "claude-opus-5-5", "s")
    assert sent == [PRO] and not c._rests


def test_other_bad_request_is_card_error_and_keeps_schema(serve):
    srv = serve(lambda p, b: _err(400, "INVALID_ARGUMENT", "Request contains an invalid argument."))
    c = _client(srv)
    with pytest.raises(CardError, match="400"):
        c.ask_json("p", SCHEMA, "gemini-3.8-flash", "s")
    assert len(srv.calls) == 2 and not c._schema_rejected and not c._thinking_rejected  # 생각 수준만 빼고 한 번 더. 스키마 탓이 아니면 지시문 방식으로 바꾸지 않는다


def test_timeout_pauses_without_resending(serve):
    import time as _time

    srv = serve(lambda p, b: (_time.sleep(1.5), _ok('{"a": "x"}'))[1])
    with pytest.raises(Paused, match="초 안에"):
        GeminiClient("k", timeout_s=0.3, base_url=srv.url).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")
    assert len(srv.calls) == 1 and serve.waits == []


def test_google_key_is_masked_in_human_log():
    from app import applog

    assert applog.mask("key AIzaSyD-abcdefghijklmnopqrstuvw end") == "key AIzaSyD…(가림) end"


def test_network_failure_is_paused(serve):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{s.getsockname()[1]}/v1beta"
    with pytest.raises(Paused, match="연결"):
        GeminiClient("k", base_url=dead).ask_json("p", SCHEMA, "gemini-3.8-flash", "s")


def test_models_list_keeps_generate_models(serve):
    srv = serve(lambda p, b: (200, {"models": [
        {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent", "countTokens"]},
        {"name": "models/text-embedding-9", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-3.8-flash-lite-tts", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.8-flash-image", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemma-4-27b-it", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]}]}))
    assert _client(srv).models() == ["gemini-3.5-flash-lite", "gemini-3.8-flash"]


def test_no_key_is_not_available():
    with pytest.raises(NotAvailable, match="키"):
        GeminiClient("  ")


def test_prices_and_pacific_midnight():
    assert usage_cost({"promptTokenCount": 1_000_000}, "gemini-3.5-flash-lite-001") == pytest.approx(0.30)
    assert usage_cost({"candidatesTokenCount": 1_000_000}, "gemini-99-mystery") == pytest.approx(12.0)  # 모르면 비싸게
    assert usage_cost(None, "gemini-3.8-flash") == 0
    # 2026-12-23 07:00 UTC = 태평양 12-22 23:00 (PST) -> 자정까지 1시간 (+1분 여유)
    assert seconds_to_pacific_midnight(datetime(2026, 12, 23, 7, 0, tzinfo=timezone.utc)) == pytest.approx(3660, abs=1)


# ---------------------------------------------------------------- 앱 흐름
def _use_gemini(model="gemini-3.8-flash"):
    s = settings.load()
    s.translate_engine, s.gemini_model = "gemini", model
    settings.save(s)
    service.save_gemini_key("saved-gemini-key")


def test_complete_json_routes_and_sends_images(serve, tmp_path):
    srv = serve(lambda p, b: _ok('{"a": "z"}'))
    data, api, eq = complete_json(_client(srv), "gemini-3.8-flash", "s", "p", SCHEMA, tmp_path)
    assert data == {"a": "z"} and api > 0 and eq == 0
    (tmp_path / "x.png").write_bytes(b"\x89PNG fake")
    complete_json(_client(srv), "claude-sonnet-5-5", "s", "p", SCHEMA, tmp_path, images=[tmp_path / "x.png"])
    path, _h, body = srv.calls[-1]
    parts = body["contents"][0]["parts"]
    assert parts[0] == {"text": "Image file: x.png"}  # 지시문은 파일 이름으로 그림을 가리킨다
    assert parts[1]["inlineData"]["mimeType"] == "image/png"
    assert base64.b64decode(parts[1]["inlineData"]["data"]) == b"\x89PNG fake"
    assert parts[-1] == {"text": "p"}
    assert "thinkingConfig" not in body["generationConfig"]  # 그림 읽기는 모델 기본 생각 수준
    assert path.endswith("/models/gemini-3.5-flash-lite:generateContent")  # Claude 보통 읽기 자리 -> 설정의 모델


def test_model_for_maps_claude_slots():
    c = GeminiClient("k", model="gemini-3.5-flash-lite")
    assert c.model_for("claude-sonnet-5-5") == "gemini-3.5-flash-lite"
    assert c.model_for("claude-haiku-5-5") == "gemini-3.5-flash-lite"
    assert c.model_for("claude-opus-5-5") == llm_gemini.STRONG_MODEL  # 정밀 읽기 자리 -> Pro 미리 보기
    assert c.model_for("gemini-3.6-flash") == "gemini-3.6-flash"  # Gemini 이름은 그대로
    assert GeminiClient("k").model == llm_gemini.DEFAULT_MODEL


# ---------------------------------------------------------------- 카드 읽기
def _card_answer(text="HELLO", uncertain_on=("flash",), bad_on=()):
    """영역 요청이면 지시문의 영역 이름으로 답을 만든다. uncertain_on: 이 글이 모델 이름에 있으면 확인 필요로."""
    def answer(path, body):
        if any(k in path for k in bad_on):
            return _ok("not json")
        names = re.findall(r"Region name: (\S+) \(kind", json.dumps(body["contents"], ensure_ascii=False))
        unc = any(k in path for k in uncertain_on)
        return _ok(json.dumps({"regions": [{"name": n, "text": text, "uncertain": unc, "note": ""} for n in names]},
                              ensure_ascii=False))
    return answer


def test_extract_with_gemini_reads_then_rechecks_with_pro(tmp_path, serve):
    from app.extract import extract_dir, load_extracted, page_file
    from app.formats import read_page
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=2)
    srv = serve(_card_answer())
    r = service.extract(proj, engine="gemini", client=GeminiClient("k", model="gemini-3.8-flash"))
    assert r.state == "done" and r.engine == "gemini" and r.done_pages == [1, 2]
    assert r.recheck_cells == 2 and r.recheck_agreed == 2  # Flash가 불확실 -> Pro가 같게 읽어 확인 필요 해제
    paths = [p for p, _h, _b in srv.calls]
    assert sum("gemini-3.8-flash:" in p for p in paths) == 2 and sum("gemini-3.1-pro-preview:" in p for p in paths) == 2
    first = srv.bodies[0]
    assert first["systemInstruction"]["parts"][0]["text"].startswith("You transcribe printed text")
    parts = first["contents"][0]["parts"]
    assert parts[1]["text"].startswith("Region name: 이름 (kind: text)") and "inlineData" in parts[2]
    assert base64.b64decode(parts[2]["inlineData"]["data"])[:4] == b"\x89PNG"
    rec = read_page(page_file(extract_dir(proj), 1))
    assert rec["engine"] == "gemini" and rec["model"] == "gemini-3.8-flash" and rec["cost_usd"] > 0
    assert rec["recheck"]["model"] == "gemini-3.1-pro-preview"
    cell = load_extracted(proj)[1]["이름"]
    assert cell["source"] == "HELLO" and not cell["uncertain"]
    assert [x["model"] for x in cell["readings"]] == ["gemini-3.8-flash", "gemini-3.1-pro-preview"]
    flash = usage_cost(USAGE, "gemini-3.8-flash")
    assert r.spent_usd == pytest.approx(2 * flash + 2 * usage_cost(USAGE, "gemini-3.1-pro-preview"))


def test_extract_with_gemini_keeps_cost_of_broken_card(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    serve(_card_answer(bad_on=("flash",)))
    r = service.extract(proj, engine="gemini", mode="opus", model="sonnet",
                        client=GeminiClient("k", model="gemini-3.8-flash"))
    assert r.state == "done" and list(r.failed) == [1] and "JSON" in r.failed[1]
    assert r.spent_usd == pytest.approx(usage_cost(USAGE, "gemini-3.8-flash"))  # 답이 깨져도 청구된다


def test_extract_with_gemini_needs_key_and_batch_needs_key_engine(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    r = service.extract(proj, engine="claude-code", batch=True)  # 요금제 방식에는 일괄 처리가 없다
    assert r.state == "blocked" and "일괄" in r.reason
    r = service.extract(proj, engine="gemini", batch=True)  # 키 없음: 보내지 않고 막힌다
    assert r.state == "blocked" and "키" in r.reason


# ---------------------------------------------------------------- 일괄 처리 (Batch API)
class FakeBatch:
    """가짜 Batch API. state: 다음 조회에 줄 상태, items: SUCCEEDED일 때 쪽 -> 결과 줄을 바꾸는 함수."""

    def __init__(self, card=None, create_status=200):
        self.card = card or _card_answer(uncertain_on=())
        self.state, self.created, self.create_status, self.listed = "JOB_STATE_PENDING", [], create_status, []
        self.item = {}  # key -> 결과 줄 (기본: 카드 답)

    def __call__(self, path, body):
        if path.endswith(":batchGenerateContent"):
            self.created.append(body)
            self.path = path
            if self.create_status != 200:
                return _err(self.create_status, "UNAVAILABLE")
            return 200, {"name": f"batches/b{len(self.created)}", "metadata": {"state": "JOB_STATE_PENDING"}}
        if path.startswith("/v1beta/batches?"):
            return 200, {"batches": self.listed}
        if path.startswith("/v1beta/batches/"):
            if self.state != "JOB_STATE_SUCCEEDED":
                return 200, {"name": path[8:], "metadata": {"state": self.state}}
            reqs = self.created[-1]["batch"]["input_config"]["requests"]["requests"]
            rows = []
            for r in reqs:
                key = r["metadata"]["key"]
                code, d = self.card(self.path, r["request"])
                rows.append(self.item.get(key, {"response": d, "metadata": {"key": key}}))
            return 200, {"name": path[8:], "done": True, "metadata": {"state": self.state},
                         "response": {"inlinedResponses": {"inlinedResponses": rows}}}
        return self.card(path, body)  # 두 번째 확인 등 한 장씩 보내는 요청


def _bstate(proj):
    from app.extract import ExtractState, extract_dir

    return ExtractState.load(extract_dir(proj) / "state.json")


def test_gemini_batch_sends_waits_then_reads_at_half_price(tmp_path, serve):
    from app.extract import extract_dir, page_file
    from app.formats import read_page
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=2)
    fake = FakeBatch(card=_card_answer())  # Flash가 불확실 -> 결과를 받은 뒤 Pro가 한 장씩 두 번째 확인
    srv = serve(fake)
    mk = lambda: GeminiClient("k", model=FLASH)  # noqa: E731
    r = service.extract(proj, engine="gemini", batch=True, client=mk())
    assert r.state == "waiting_batch" and r.batch_id == "batches/b1" and r.done_pages == []
    reqs = fake.created[0]["batch"]["input_config"]["requests"]["requests"]
    assert [x["metadata"]["key"] for x in reqs] == ["page-1", "page-2"]
    assert "responseJsonSchema" in reqs[0]["request"]["generationConfig"]
    assert FLASH + ":batchGenerateContent" in srv.calls[0][0]
    assert fake.created[0]["batch"]["display_name"].endswith(_bstate(proj).batch["token"])

    r = service.extract(proj, engine="gemini", batch=True, client=mk())  # 아직 처리 중: 다시 보내지 않는다
    assert r.state == "waiting_batch" and len(fake.created) == 1

    fake.state = "JOB_STATE_SUCCEEDED"
    r = service.extract(proj, engine="gemini", batch=True, client=mk())
    assert r.state == "done" and r.done_pages == [1, 2] and len(fake.created) == 1
    rec = read_page(page_file(extract_dir(proj), 1))
    assert rec["batch"] is True and rec["model"] == FLASH and rec["engine"] == "gemini"
    assert rec["cost_usd"] == pytest.approx(usage_cost(USAGE, FLASH) * 0.5)
    assert r.recheck_cells == 2  # 두 번째 확인은 한 장씩 (Pro generateContent)
    assert sum(PRO + ":generateContent" in p for p, _h, _b in srv.calls) == 2
    assert r.spent_usd == pytest.approx(2 * usage_cost(USAGE, FLASH) * 0.5 + 2 * usage_cost(USAGE, PRO))
    assert _bstate(proj).batch is None


def test_gemini_batch_lost_create_answer_is_found_not_resent(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    fake = FakeBatch(create_status=503)  # 만들어졌는지 모르는 채 답을 못 받음
    serve(fake)
    r = service.extract(proj, engine="gemini", batch=True, mode="opus", model="sonnet", client=GeminiClient("k"))
    assert r.state == "paused" and _bstate(proj).batch["id"] is None and len(fake.created) == 1
    token = _bstate(proj).batch["token"]
    fake.listed = [{"name": "batches/old", "displayName": "cardtranslater-other"},
                   {"name": "batches/b1", "metadata": {"displayName": f"cardtranslater-{token}"}}]
    r = service.extract(proj, engine="gemini", batch=True, mode="opus", model="sonnet", client=GeminiClient("k"))
    assert r.state == "waiting_batch" and r.batch_id == "batches/b1" and len(fake.created) == 1  # 다시 보내지 않음

    # 목록에 없으면 만들어지지 않은 것: 새로 보낸다
    proj2 = make_project(tmp_path / "b", pages=1)
    fake2 = FakeBatch(create_status=503)
    serve(fake2)
    service.extract(proj2, engine="gemini", batch=True, mode="opus", model="sonnet", client=GeminiClient("k"))
    fake2.create_status = 200
    r = service.extract(proj2, engine="gemini", batch=True, mode="opus", model="sonnet", client=GeminiClient("k"))
    assert r.state == "paused" and len(fake2.created) == 1  # 막 보냈으면 목록에 늦게 보일 수 있어 기다린다
    from app.extract import extract_dir

    st = _bstate(proj2)
    st.batch["submitted_ts"] = 0  # 기다려 준 시간이 지남
    st.save(extract_dir(proj2) / "state.json")
    r = service.extract(proj2, engine="gemini", batch=True, mode="opus", model="sonnet", client=GeminiClient("k"))
    assert r.state == "waiting_batch" and len(fake2.created) == 2


def test_gemini_batch_unreadable_create_answer_keeps_token(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    fake = FakeBatch()
    serve(lambda p, b: (200, {"odd": 1}) if p.endswith(":batchGenerateContent") else fake(p, b))
    r = service.extract(proj, engine="gemini", batch=True, mode="opus", model="sonnet", client=GeminiClient("k"))
    assert r.state == "paused" and _bstate(proj).batch["token"]  # 만들어졌을 수 있다: 다음에 먼저 찾아본다


def test_gemini_batch_expired_pauses_then_resends(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    fake = FakeBatch()
    serve(fake)
    kw = dict(engine="gemini", batch=True, mode="opus", model="sonnet")
    service.extract(proj, client=GeminiClient("k"), **kw)
    fake.state = "JOB_STATE_EXPIRED"
    r = service.extract(proj, client=GeminiClient("k"), **kw)
    assert r.state == "paused" and "만료" in r.reason and _bstate(proj).batch is None and r.remaining_pages == [1]
    fake.state = "JOB_STATE_PENDING"
    r = service.extract(proj, client=GeminiClient("k"), **kw)
    assert r.state == "waiting_batch" and len(fake.created) == 2


def test_gemini_batch_partial_failures(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=3)
    fake = FakeBatch()
    serve(fake)
    kw = dict(engine="gemini", batch=True, mode="opus", model="sonnet")
    service.extract(proj, client=GeminiClient("k"), **kw)
    fake.state = "JOB_STATE_SUCCEEDED"
    fake.item = {"page-2": {"error": {"code": 400, "message": "bad"}, "metadata": {"key": "page-2"}},
                 "page-3": {"error": {"code": 500, "message": "internal"}, "metadata": {"key": "page-3"}}}
    r = service.extract(proj, client=GeminiClient("k"), **kw)
    # 1쪽은 읽음, 2쪽(요청 오류)은 실패, 3쪽(서버 오류)은 남은 카드로 새 작업에 다시 보낸다
    assert r.done_pages == [1] and "요청 오류" in r.failed[2] and r.state == "waiting_batch"
    keys = [x["metadata"]["key"] for x in fake.created[-1]["batch"]["input_config"]["requests"]["requests"]]
    assert keys == ["page-3"]


def test_gemini_batch_gone_pauses_and_forgets(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    fake = FakeBatch()
    serve(lambda p, b: _err(404, "NOT_FOUND") if p.startswith("/v1beta/batches/") else fake(p, b))
    kw = dict(engine="gemini", batch=True, mode="opus", model="sonnet")
    service.extract(proj, client=GeminiClient("k"), **kw)
    r = service.extract(proj, client=GeminiClient("k"), **kw)
    assert r.state == "paused" and "없음" in r.reason and _bstate(proj).batch is None


def test_gemini_batch_get_reads_other_field_shapes(serve):
    rows = [{"key": "page-1", "response": _ok("{}")[1]}, {"key": "page-2", "error": {"code": 500, "message": "x"}}]
    serve(lambda p, b: (200, {"state": "BATCH_STATE_SUCCEEDED", "dest": {"inlinedResponses": rows}}))
    state, items = GeminiClient("k").batch_get("batches/x")
    assert state == "SUCCEEDED" and [k for k, _r, _e in items] == ["page-1", "page-2"]
    assert items[0][1] is not None and items[1][1] is None and items[1][2].startswith("500")


def test_precise_reading_falls_back_but_recheck_does_not(tmp_path, serve):
    from app.extract import extract_dir, load_extracted, page_file
    from app.formats import read_page
    from tests.test_service import make_project

    # 정밀 읽기(Pro 자리)가 하루 한도: Flash로 읽고 기록에는 Flash가 남는다
    proj = make_project(tmp_path / "a", pages=2)
    srv = serve(lambda p, b: DAILY if PRO in p else _card_answer(uncertain_on=())(p, b))
    r = service.extract(proj, engine="gemini", mode="opus", client=GeminiClient("k", model=FLASH))
    assert r.state == "done" and r.done_pages == [1, 2]
    sent = _models_sent(srv)  # 두 쪽을 동시에 보내면 둘 다 Pro를 한 번씩 두드릴 수 있다
    assert sent[0] == PRO and sent.count(FLASH) == 2 and set(sent) == {PRO, FLASH}
    assert read_page(page_file(extract_dir(proj), 1))["model"] == FLASH

    # 꼼꼼히: Flash가 불확실 -> Pro로 두 번째 확인이 하루 한도면 Flash로 다시 읽지 않고 멈춘다 (확인 필요는 그대로)
    proj2 = make_project(tmp_path / "b", pages=1)
    srv2 = serve(lambda p, b: DAILY if PRO in p else _card_answer()(p, b))
    r2 = service.extract(proj2, engine="gemini", client=GeminiClient("k", model=FLASH))
    assert r2.done_pages == [1] and r2.recheck_agreed == 0
    assert _models_sent(srv2) == [FLASH, PRO]
    assert load_extracted(proj2)[1]["이름"]["uncertain"]


def test_reread_cell_with_gemini_records_actual_model(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    serve(_card_answer(uncertain_on=()))
    service.extract(proj, engine="gemini", mode="opus", model="sonnet", client=GeminiClient("k"))
    r = service.reread_region(proj, 1, "이름", model="opus", client=GeminiClient("k"))
    assert r.state == "done"
    from app.extract import load_extracted

    [entry] = load_extracted(proj)[1]["이름"]["rereads"]
    assert entry["model"] == "gemini-3.1-pro-preview" and entry["cost_usd"] > 0


def test_gemini_is_a_login_engine(serve):
    s = settings.load()
    s.engine = "gemini"
    settings.save(s)  # 로그인 방식으로 저장할 수 있다
    assert not service.engine_status()["gemini"] and "Gemini" in service.engine_status()["message"]
    service.save_gemini_key("saved-gemini-key")
    assert service.engine_status()["gemini"]
    c = service.ai_client()
    assert c.engine == "gemini" and c.model == s.gemini_model and c.model_for("claude-opus-5-5") == llm_gemini.STRONG_MODEL
    assert service.translate_engine() == "gemini"  # 번역 엔진을 비워 두면 로그인 방식과 같다
    assert service.uses_api()


def test_set_gemini_key_checks_before_saving(serve):
    srv = serve(lambda p, b: (200, {"models": [{"name": "models/gemini-3.8-flash",
                                                "supportedGenerationMethods": ["generateContent"]}]}))
    ok, msg = service.set_gemini_key("  good-key  ")
    assert ok and service.gemini_key_status()["present"]
    assert srv.calls[0][1]["x-goog-api-key"] == "good-key"
    serve(lambda p, b: _err(400, "INVALID_ARGUMENT", "API key not valid.", [{"reason": "API_KEY_INVALID"}]))
    service.delete_gemini_key()
    ok, msg = service.set_gemini_key("bad-key")
    assert not ok and "키" in msg and not service.gemini_key_status()["present"]


def test_reader_names_for_gemini_models():
    from app.qt.step_common import plain_note, reader_name

    assert reader_name("gemini-3.1-pro-preview") == "정밀 읽기"
    assert reader_name("gemini-3.8-flash") == "보통 읽기"
    assert plain_note("gemini-3.1-pro-preview로 다시 읽어 같음") == "정밀 읽기로 다시 읽어 같음"


def test_translate_project_with_gemini_records_cost(tmp_path, serve):
    def answer(p, b):
        cells = [json.loads(x) for x in b["contents"][0]["parts"][0]["text"].splitlines() if x.startswith('{"id"')]
        return _ok(json.dumps({"items": [{"id": c["id"], "ko": "[불꽃]의 판정"} for c in cells]}, ensure_ascii=False))
    info, _ = _project(tmp_path, ["[炎]の判定"])
    srv = serve(answer)
    _use_gemini()
    st = service.translate_engine_status()
    assert st["ok"] and st["engine"] == "gemini" and "gemini-3.8-flash" in st["label"]
    r = service.translate_project(info.dir, engine="gemini")
    e = load_cache(info.dir)["[炎]の判定"]
    assert r.state == "done" and r.translated == 1 and r.spent_usd > 0
    assert e["ko"] == "[불꽃]의 판정" and e["by"] == "gemini:gemini-3.8-flash"
    assert srv.calls[0][1]["x-goog-api-key"] == "saved-gemini-key"
    assert costs.read(info.dir)["spent_usd"] == pytest.approx(r.spent_usd)
    assert service.uses_api()
    # 1.67: 실제 비용을 Gemini 모델 이름으로 적어 다음 예상액을 맞춘다 (Claude 기록과 섞지 않는다)
    from app.translate import SPEND_FILE, cache_path

    spend = json.loads(cache_path(info.dir).with_name(SPEND_FILE).read_text(encoding="utf-8"))
    assert list(spend) == ["gemini-3.8-flash"] and spend["gemini-3.8-flash"]["spent_usd"] == pytest.approx(r.spent_usd)


def test_default_models_match_settings_defaults():
    d = settings.Settings()
    assert (d.gemini_model, d.gemini_strong_model) == (llm_gemini.DEFAULT_MODEL, llm_gemini.STRONG_MODEL)
    assert settings.gemini_model("claude-opus-5-5") == llm_gemini.STRONG_MODEL
    assert settings.gemini_model("claude-sonnet-5-5") == llm_gemini.DEFAULT_MODEL
    assert settings.gemini_model("gemini-3.1-flash-lite") == "gemini-3.1-flash-lite"


def test_translate_spend_is_not_recorded_while_pro_rests(tmp_path, serve):
    import time

    from app.translate import SPEND_FILE, cache_path

    def answer(p, b):
        cells = [json.loads(x) for x in b["contents"][0]["parts"][0]["text"].splitlines() if x.startswith('{"id"')]
        return _ok(json.dumps({"items": [{"id": c["id"], "ko": "[불꽃]의 판정"} for c in cells]}, ensure_ascii=False))
    info, _ = _project(tmp_path, ["[炎]の判定"])
    serve(answer)
    _use_gemini()
    c = GeminiClient("k", model="gemini-3.8-flash")
    c._rests[(0, c.strong_model)] = llm_gemini._Rest(time.monotonic() + 600, Paused("한도"))  # Pro가 막혀 Flash가 대신 답한다
    r = service.translate_project(info.dir, engine="gemini", model="opus", client=c)
    assert r.state == "done" and r.spent_usd > 0
    assert not cache_path(info.dir).with_name(SPEND_FILE).exists()


def test_translate_estimate_uses_gemini_prices_and_records(tmp_path):
    from app import translate
    from app.llm_gemini import price_of

    (tmp_path / "translate").mkdir()
    texts = ["勇者の剣を得る" * 3] * 12
    claude = translate.estimate_usd(tmp_path, "claude-sonnet-5-5", texts)
    flash = translate.estimate_usd(tmp_path, "claude-sonnet-5-5", texts, "gemini")  # 저렴 자리 -> 설정의 Flash
    pro = translate.estimate_usd(tmp_path, "claude-opus-5-5", texts, "gemini")  # 고급 자리 -> Pro 미리 보기
    assert 0 < flash < pro and flash != claude
    assert flash / translate.estimate_usd(tmp_path, "gemini-3.1-flash-lite", texts, "gemini") == pytest.approx(
        price_of("gemini-3.5-flash-lite")[1] / price_of("gemini-3.1-flash-lite")[1], rel=0.3)
    translate._add_spend(tmp_path, "gemini-3.5-flash-lite", [(t, "본문", "text") for t in texts], flash * 2)
    assert translate.estimate_usd(tmp_path, "claude-sonnet-5-5", texts, "gemini") == pytest.approx(flash * 2, rel=1e-3)
    assert translate.estimate_usd(tmp_path, "claude-sonnet-5-5", texts) == claude  # Claude 예상은 그대로


def test_extract_estimate_for_gemini_uses_its_models_and_history(tmp_path, serve, monkeypatch):
    from app.llm_gemini import card_cost_estimate
    from app.service import _costs
    from tests.test_api_cost import _project as _cards_project

    info, _fd = _cards_project(tmp_path)  # 카드 2장
    e = service.extract_estimate(info.dir)
    g = e["engines"]["gemini"]
    assert e["per_card"] == e["engines"]["api"] and g != e["per_card"]
    assert g["opus"] == pytest.approx(card_cost_estimate("gemini-3.1-pro-preview"))
    assert g["double-check"] > card_cost_estimate("gemini-3.5-flash-lite")  # 두 번째 확인 몫
    serve(_card_answer(uncertain_on=()))  # 확인할 칸 없이 Flash로 다 읽기
    r = service.extract_project(info.dir, engine="gemini", client=GeminiClient("k", model="gemini-3.5-flash-lite"))
    assert r.state == "done"
    monkeypatch.setattr(_costs, "MIN_HISTORY", 2)
    after = service.extract_estimate(info.dir)
    assert after["engines"]["gemini"]["double-check"] == pytest.approx(usage_cost(USAGE, "gemini-3.5-flash-lite"))
    assert after["engines"]["api"] == e["engines"]["api"]  # Gemini 기록은 Claude 예상에 섞이지 않는다


def test_budget_stops_before_sending(tmp_path, serve):
    info, _ = _project(tmp_path, ["[炎]の判定"])
    srv = serve(lambda p, b: _ok('{"items": []}'))
    _use_gemini()
    costs.set_budget(info.dir, 0.01)
    costs.add(costs.attach(type("C", (), {})(), info.dir), 0.02)
    r = service.translate_project(info.dir, engine="gemini")
    assert r.state == "paused" and srv.calls == []


def test_missing_key_is_blocked(tmp_path, serve):
    info, _ = _project(tmp_path, ["[炎]の判定"])
    s = settings.load()
    s.translate_engine = "gemini"
    settings.save(s)
    st = service.translate_engine_status()
    assert not st["ok"] and "키" in st["message"]
    r = service.translate_project(info.dir, engine="gemini")
    assert r.state == "blocked" and "키" in r.reason


def test_key_is_stored_encrypted_apart_from_anthropic_key(serve):
    from app import credentials

    service.save_gemini_key("  my-gemini-key-abcdef  ")
    assert credentials.load_api_key("gemini") == "my-gemini-key-abcdef"
    assert credentials.load_api_key() is None  # Anthropic 키와 따로
    if sys.platform == "win32":  # DPAPI로 암호화해 파일에 키가 그대로 보이지 않는다
        assert b"my-gemini-key" not in credentials.key_path("gemini").read_bytes()
    st = service.gemini_key_status()
    assert st == {"present": True, "where": "저장한 키", "masked": "my-gemi…cdef", "count": 1}
    service.delete_gemini_key()
    assert not service.gemini_key_status()["present"]


def test_env_key_wins(serve, monkeypatch):
    service.save_gemini_key("saved")
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    from app.service._settings import gemini_key_source

    assert gemini_key_source() == ("from-env", "환경 변수")


def test_settings_keep_gemini_model_and_engine():
    service.save_translate_engine("gemini", "", "", "gemini-3.5-flash-lite")
    s = settings.load()
    assert s.translate_engine == "gemini" and s.gemini_model == "gemini-3.5-flash-lite"
    service.save_translate_engine("", "", "")  # gemini_model을 주지 않으면 그대로
    assert settings.load().gemini_model == "gemini-3.5-flash-lite"
    service.save_translate_engine("gemini", "", "", "  ")  # 비우면 기본 모델
    assert settings.load().gemini_model == llm_gemini.DEFAULT_MODEL


def test_cli_accepts_gemini(monkeypatch, tmp_path):
    from app import cli
    from app.translate import TranslateResult

    seen = {}
    monkeypatch.setattr(service, "translate_project", lambda p, **k: seen.update(k) or TranslateResult("done"))
    assert cli.main(["translate", "--project", str(tmp_path), "--engine", "gemini"]) == 0 and seen["engine"] == "gemini"


def test_schema_rejection_is_per_model(serve):
    srv = serve(lambda p, b: _err(400, "INVALID_ARGUMENT", "Unknown name responseJsonSchema")
                if "pro" in p and "responseJsonSchema" in b["generationConfig"] else _ok('{"a": "x"}'))
    c = _client(srv)
    c.ask_json("p", SCHEMA, "claude-opus-5-5", "s")  # Pro가 거절 -> Pro만 지시문 방식
    c.ask_json("p", SCHEMA, "claude-sonnet-5-5", "s")
    assert c._schema_rejected == {llm_gemini.STRONG_MODEL}
    assert "responseJsonSchema" in srv.bodies[-1]["generationConfig"]  # Flash는 그대로 스키마로


def test_cell_table_knows_gemini_reading_kinds():
    from app.service._cells_icons import _reader_kind

    assert _reader_kind("gemini-3.1-pro-preview") == "opus"
    assert _reader_kind("gemini-3.8-flash") == "sonnet" and _reader_kind("gemini-3.5-flash-lite") == "sonnet"
    assert _reader_kind("claude-opus-5-5") == "opus" and _reader_kind("지금 원문") == ""


def test_cancel_works_while_waiting_for_answer(monkeypatch):
    """서버가 답하지 않고 붙잡고 있어도 취소하면 1초 안팎에 멈춘다 (예전에는 시간 초과 300초까지 기다렸다)."""
    import time

    from app.progress import CancelToken, Cancelled, cancelling

    release = threading.Event()

    def hang(req, timeout):
        release.wait(10)
        raise TimeoutError

    monkeypatch.setattr(llm_gemini.urllib.request, "urlopen", hang)
    c = GeminiClient("k")
    tok = CancelToken()
    threading.Timer(0.2, tok.cancel).start()
    t0 = time.monotonic()
    with cancelling(tok), pytest.raises(Cancelled):
        c._call("POST", "/models/m:generateContent", {}, 300)
    release.set()
    assert time.monotonic() - t0 < 3


# ---------------------------------------------------------------- Downloader-Translator에서 가져온 판정
def test_spending_cap_429_is_not_retried(serve):
    srv = serve(lambda p, b: _err(429, "RESOURCE_EXHAUSTED", "Your project has exceeded its monthly spending cap."))
    with pytest.raises(NotAvailable, match="지출 한도"):
        _client(srv).ask_json("p", SCHEMA, FLASH, "s")
    assert len(srv.calls) == 1 and serve.waits == []


def test_limit_zero_falls_back_without_waiting(serve):
    srv = serve(lambda p, b: _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded for metric x, limit: 0, model: pro")
                if PRO in p else _ok('{"a": "f"}'))
    data, _spent = GeminiClient("k", model=FLASH, base_url=srv.url).ask_json("p", SCHEMA, PRO, "s")
    assert data == {"a": "f"} and serve.waits == [] and _models_sent(srv) == [PRO, FLASH]


def test_location_not_supported_is_not_available(serve):
    srv = serve(lambda p, b: _err(400, "INVALID_ARGUMENT", "User location is not supported for the API use."))
    with pytest.raises(NotAvailable):
        _client(srv).ask_json("p", SCHEMA, FLASH, "s")


def test_batch_item_grpc_code_becomes_http():
    assert llm_gemini._batch_item({"key": "page-1", "error": {"code": 3, "message": "bad"}})[2].startswith("400")
    assert llm_gemini._batch_item({"key": "page-1", "error": {"code": 14, "message": "x"}})[2].startswith("503")


def test_batch_get_retries_transient_error(serve):
    n = {"i": 0}

    def answer(p, b):
        n["i"] += 1
        return _err(503, "UNAVAILABLE", "busy") if n["i"] == 1 else (200, {"state": "JOB_STATE_RUNNING"})
    srv = serve(answer)
    assert GeminiClient("k", base_url=srv.url).batch_get("batches/x") == ("RUNNING", None)
    assert serve.waits == [llm_gemini.BATCH_GET_WAITS[0]]


# ---------------------------------------------------------------- 키 여러 개 (막히면 다음 키로)
QUOTA_MIN = _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "20s"}])


def _keys_sent(srv):
    return [h["x-goog-api-key"] for _p, h, b in srv.calls if b is not None]


def test_split_keys():
    assert llm_gemini.split_keys(" a, b\nc ;a ") == ["a", "b", "c"] and llm_gemini.split_keys("") == []


def test_minute_quota_switches_key_without_waiting_and_remembers(serve):
    srv = serve(lambda p, b: QUOTA_MIN if b is not None and srv.calls[-1][1]["x-goog-api-key"] == "k1"
                else _ok('{"a": "b"}'))
    c = GeminiClient("k1, k2", base_url=srv.url)
    assert c.ask_json("p", SCHEMA, FLASH, "s")[0] == {"a": "b"}
    assert c.ask_json("p", SCHEMA, FLASH, "s")[0] == {"a": "b"}
    assert _keys_sent(srv) == ["k1", "k2", "k2"] and serve.waits == []  # 막힌 k1은 다시 두드리지 않는다


def test_bad_key_is_dropped_and_next_key_used(serve):
    srv = serve(lambda p, b: _err(403, "PERMISSION_DENIED") if srv.calls[-1][1]["x-goog-api-key"] == "k1"
                else _ok('{"a": "b"}'))
    c = GeminiClient("k1\nk2", base_url=srv.url)
    c.ask_json("p", SCHEMA, FLASH, "s")
    c.ask_json("p", SCHEMA, FLASH, "s")
    assert _keys_sent(srv) == ["k1", "k2", "k2"]


def test_all_keys_bad_stops(serve):
    srv = serve(lambda p, b: _err(403, "PERMISSION_DENIED"))
    with pytest.raises(NotAvailable, match="키"):
        GeminiClient("k1,k2", base_url=srv.url).ask_json("p", SCHEMA, FLASH, "s")
    assert _keys_sent(srv) == ["k1", "k2"]


def test_daily_quota_on_all_keys_then_falls_back_to_flash(serve):
    srv = serve(lambda p, b: DAILY if PRO in p else _ok('{"a": "f"}'))
    c = GeminiClient("k1,k2", model=FLASH, base_url=srv.url)
    assert c.ask_json("p", SCHEMA, PRO, "s")[0] == {"a": "f"}
    assert list(zip(_models_sent(srv), _keys_sent(srv))) == [(PRO, "k1"), (PRO, "k2"), (FLASH, "k1")]
    assert c.is_resting(PRO)


# ---------------------------------------------------------------- 키 관리 (더하기·빼기·상태)
def test_key_list_add_remove_and_check(serve, monkeypatch):
    srv = serve(lambda p, b: _err(403, "PERMISSION_DENIED") if "bad" in srv.calls[-1][1]["x-goog-api-key"]
                else (200, {"models": [{"name": "models/gemini-3.8-flash",
                                        "supportedGenerationMethods": ["generateContent"]}]}))
    service.save_gemini_key("good-key-aaaaaaaa")
    assert service.add_gemini_key("good-key-bbbbbbbb")[0]
    assert service.add_gemini_key("good-key-bbbbbbbb") == (False, "이미 등록된 키입니다")
    assert not service.add_gemini_key("bad-key-cccccccc")[0]  # 확인이 안 되면 더하지 않는다
    info = service.gemini_key_list()
    assert info["editable"] and len(info["keys"]) == 2 and all("…" in k for k in info["keys"])
    service.save_gemini_key("good-key-aaaaaaaa, bad-key-cccccccc")
    st = service.check_gemini_keys()
    assert [s["ok"] for s in st] == [True, False] and "good-key" not in str(st)  # 키 값은 내보내지 않는다
    service.remove_gemini_key(1)
    assert len(service.gemini_key_list()["keys"]) == 1
    service.remove_gemini_key(0)
    assert not service.gemini_key_status()["present"]


def test_env_keys_are_not_editable_in_key_list(serve, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-key-11111111,env-key-22222222")
    info = service.gemini_key_list()
    assert info == {"keys": info["keys"], "where": "환경 변수", "editable": False,
                    "removable": False} and len(info["keys"]) == 2


# ---------------------------------------------------------------- 1.70.1: 키 돌리기·판정 (가짜 시계로 쉬는 시간까지 본다)
MINUTE30 = _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
    {"retryDelay": "30s", "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}]}])
BUSY = _err(503, "UNAVAILABLE", "overloaded")


class _Clock:
    """app.llm_gemini의 time: sleep하면 시각이 그만큼 간다 (쉬는 시간이 끝나는 것까지 시험한다)."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    time = monotonic

    def sleep(self, s):
        self.t += s


def _rotate(monkeypatch, keys, answer, fallback=True, call_s=0.0, cap=60):
    """answer(model, key, 시각) -> 답. (답한 모델 또는 예외, 보낸 [(모델, 키)], 걸린 초)."""
    import io
    import urllib.error

    ck, sent = _Clock(), []
    monkeypatch.setattr(llm_gemini, "time", ck)
    c = GeminiClient(keys, model=FLASH, sleep=ck.sleep)

    def call(method, path, body, timeout, key=None, late=None):
        model = re.search(r"models/([^:]+):", path).group(1)
        sent.append((model, key))
        assert len(sent) <= cap, "끝없이 다시 보낸다"
        ck.t += call_s
        code, d = answer(model, key, ck.t - 1000)
        if code == 200:
            return d
        raise llm_gemini._http_error(urllib.error.HTTPError("u", code, "r", {}, io.BytesIO(json.dumps(d).encode())), True)

    monkeypatch.setattr(c, "_call", call)
    try:
        out = c._ask([{"text": "p"}], SCHEMA, PRO, "s", fallback)[3]
    except (Paused, NotAvailable) as e:
        out = e
    return out, sent, ck.t - 1000


@pytest.mark.parametrize("err", [MINUTE30, BUSY])
@pytest.mark.parametrize("n, call_s", [(1, 0), (2, 0), (3, 0), (8, 0), (4, 25)])
def test_rotation_ends_and_falls_back_when_every_key_stays_blocked(monkeypatch, err, n, call_s):
    keys = ",".join(f"key{i}" for i in range(n))
    out, sent, took = _rotate(monkeypatch, keys, lambda m, k, t: err if m == PRO else _ok('{"a": "f"}'), call_s=call_s)
    assert out == FLASH and len(sent) <= n + llm_gemini.RETRIES + 2 and took < 600
    if not (call_s and err is BUSY):  # 503이 늦게 오면 시간 한도가 먼저 차서 다른 키를 두드리지 않고 넘긴다
        assert {k for m, k in sent if m == PRO} == set(keys.split(","))  # 모든 키로 보내 봤다


@pytest.mark.parametrize("err", [MINUTE30, BUSY])
def test_rotation_ends_with_paused_when_no_fallback(monkeypatch, err):
    out, sent, _t = _rotate(monkeypatch, "k1,k2,k3", lambda m, k, t: err, fallback=False)
    assert isinstance(out, Paused) and len(sent) <= 8


def test_short_minute_limit_is_waited_when_other_key_is_out_for_the_day(monkeypatch):
    """키 1은 분당 한도(30초), 키 2는 하루 한도: 18시간 멈추지 않고 키 1을 기다렸다가 다시 보낸다."""
    out, sent, took = _rotate(monkeypatch, "k1,k2", lambda m, k, t: DAILY if k == "k2" else (
        MINUTE30 if t < 30 else _ok('{"a": "x"}')), fallback=False)
    assert out == PRO and sent == [(PRO, "k1"), (PRO, "k2"), (PRO, "k1")] and took == pytest.approx(30)


def test_pause_tells_the_earliest_reset(monkeypatch):
    long = _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [{"retryDelay": "300s"}])
    # 실제 시계를 쓰면 태평양 자정 직전 5분(한국 16:55~17:00) 동안은 하루 한도가 먼저 풀려 실패한다
    monkeypatch.setattr(llm_gemini, "seconds_to_pacific_midnight", lambda *_a: 3600.0)
    out, sent, _t = _rotate(monkeypatch, "k1,k2", lambda m, k, t: long if k == "k1" else DAILY, fallback=False)
    assert isinstance(out, Paused) and "분당" in out.reason and out.retry_after_s == 300 and len(sent) == 2


def test_parallel_workers_share_keys_and_all_finish(serve):
    from concurrent.futures import ThreadPoolExecutor

    def answer(p, b):
        k = srv.calls[-1][1]["x-goog-api-key"]
        return {"k1": QUOTA_MIN, "k2": _err(403, "PERMISSION_DENIED")}.get(k) or _ok('{"a": "b"}')
    srv = serve(answer)
    c = GeminiClient("k1,k2,k3", base_url=srv.url)
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda _i: c.ask_json("p", SCHEMA, FLASH, "s")[0], range(24)))
    assert got == [{"a": "b"}] * 24


def test_last_key_dying_in_another_worker_stops_with_its_reason(serve):
    srv = serve(lambda p, b: DAILY)
    c = GeminiClient("k", base_url=srv.url)
    real = c._send

    def send(*a, **kw):
        try:
            return real(*a, **kw)
        finally:
            c._dead[0] = llm_gemini._KeyBad("다른 스레드의 403")
    c._send = send
    with pytest.raises(NotAvailable, match="403"):
        c.ask_json("p", SCHEMA, FLASH, "s")


@pytest.mark.parametrize("msg", ["Thinking level is not supported for this model.",
                                 'Invalid JSON payload received. Unknown name "thinkingLevel"',
                                 "Request contains an invalid argument."])
def test_thinking_rejected_is_dropped_and_remembered(serve, msg):
    srv = serve(lambda p, b: _err(400, "INVALID_ARGUMENT", msg) if "thinkingConfig" in b["generationConfig"]
                else _ok('{"a": "b"}'))
    c = _client(srv)
    assert c.ask_json("p", SCHEMA, "gemini-next", "s")[0] == {"a": "b"}
    assert c.ask_json("p", SCHEMA, "gemini-next", "s")[0] == {"a": "b"}
    assert ["thinkingConfig" in b["generationConfig"] for b in srv.bodies] == [True, False, False]
    assert all("responseJsonSchema" in b["generationConfig"] for b in srv.bodies)  # 스키마는 그대로 쓴다


def test_old_generation_gets_no_thinking_level(serve):
    srv = serve(lambda p, b: _ok('{"a": "b"}'))
    _client(srv).ask_json("p", SCHEMA, "gemini-2.5-flash", "s")
    assert "thinkingConfig" not in srv.bodies[0]["generationConfig"]


def test_limit_zero_is_found_after_300_chars(serve):
    msg = "You exceeded your current quota. " + "x" * 320 + " limit: 0, model: gemini-3.1-pro\nPlease retry in 20s."
    srv = serve(lambda p, b: _err(429, "RESOURCE_EXHAUSTED", msg, [{"retryDelay": "20s"}]))
    with pytest.raises(Paused, match="이 모델의 한도가 없습니다") as e:
        _client(srv).ask_json("p", SCHEMA, FLASH, "s")
    assert serve.waits == [] and len(str(e.value)) < 500  # 화면 글은 줄인다


@pytest.mark.parametrize("key", ["AIza" + "x" * 35, "AQ.other-shape-key-123456"])
def test_key_in_server_message_is_masked(serve, key):
    serve(lambda p, b: _err(403, "PERMISSION_DENIED", f"Consumer 'api_key:{key}' has been suspended."))
    service.save_gemini_key(key)
    [st] = service.check_gemini_keys()
    assert not st["ok"] and "suspended" in st["note"] and key not in str(st)


def test_billing_precondition_uses_next_key(serve):
    srv = serve(lambda p, b: _err(400, "FAILED_PRECONDITION", "Free tier is not available in your country.")
                if srv.calls[-1][1]["x-goog-api-key"] == "k1" else _ok('{"a": "b"}'))
    assert GeminiClient("k1,k2", base_url=srv.url).ask_json("p", SCHEMA, FLASH, "s")[0] == {"a": "b"}


def test_cancelled_request_cost_is_recorded_when_answer_arrives(serve, monkeypatch):
    import time

    from app.progress import CancelToken, Cancelled, cancelling

    go, added = threading.Event(), []
    srv = serve(lambda p, b: (go.wait(10), _ok('{"a": "b"}'))[1])
    monkeypatch.setattr(costs, "add", lambda _c, usd: added.append(usd))
    tok = CancelToken()
    threading.Timer(0.2, tok.cancel).start()
    with cancelling(tok), pytest.raises(Cancelled):
        _client(srv).ask_json("p", SCHEMA, FLASH, "s")
    assert added == []
    go.set()
    end = time.monotonic() + 5
    while not added and time.monotonic() < end:
        time.sleep(0.02)
    assert added == [pytest.approx(usage_cost(USAGE, FLASH))]


def test_gemini_batch_uses_the_key_that_made_it(tmp_path, serve):
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    srv = serve(FakeBatch())
    kw = dict(engine="gemini", batch=True, mode="opus", model="sonnet")
    service.extract(proj, client=GeminiClient("k1"), **kw)
    batch = _bstate(proj).batch
    assert batch["key_id"] and "k1" not in str(batch["key_id"])
    n = len(srv.calls)
    r = service.extract(proj, client=GeminiClient("k2"), **kw)  # 만든 키를 뺌: 다시 보내지 않고 기록도 지우지 않는다
    assert r.state == "paused" and "다시 넣으면" in r.reason and len(srv.calls) == n and _bstate(proj).batch == batch
    service.extract(proj, client=GeminiClient("k2,k1"), **kw)  # 순서가 바뀌어도 만든 키로 묻는다
    assert srv.calls[n][1]["x-goog-api-key"] == "k1"


def test_gemini_batch_of_removed_key_is_resent_after_it_expired(tmp_path, serve, monkeypatch):
    from app import extract
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    srv = serve(FakeBatch())
    kw = dict(engine="gemini", batch=True, mode="opus", model="sonnet")
    service.extract(proj, client=GeminiClient("k1"), **kw)
    monkeypatch.setattr(extract, "GEMINI_BATCH_LIFE_S", 0)
    r = service.extract(proj, client=GeminiClient("k2"), **kw)
    assert r.state == "waiting_batch" and srv.calls[-1][1]["x-goog-api-key"] == "k2"


def test_dotenv_key_can_be_replaced_in_key_list(serve, monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=env-key-000000001\n", encoding="utf-8")
    monkeypatch.setattr("app.settings.env_files", lambda: [env])
    info = service.gemini_key_list()
    assert (info["where"], info["editable"], info["removable"]) == (".env", True, False)
    service.save_gemini_key("saved-key-0000000002")
    info = service.gemini_key_list()
    assert info["where"] == "저장한 키" and info["removable"] and len(info["keys"]) == 1


def test_untried_key_that_frees_up_soon_is_waited(serve):
    """다른 요청이 이미 기다려 본 키 1이 5초 뒤 풀리고 키 2는 하루 한도: 멈추지 않고 키 1을 기다린다."""
    import time

    srv = serve(lambda p, b: DAILY if srv.calls[-1][1]["x-goog-api-key"] == "k2" else _ok('{"a": "b"}'))
    c = GeminiClient("k1,k2", base_url=srv.url)
    c._rests[(0, FLASH)] = llm_gemini._Rest(time.monotonic() + 5, Paused("분당"))
    assert c.ask_json("p", SCHEMA, FLASH, "s")[0] == {"a": "b"}
    assert _keys_sent(srv) == ["k2", "k1"] and serve.waits == [pytest.approx(5, abs=1)]


def test_old_batch_without_key_id_is_looked_up_with_every_key(tmp_path, serve):
    from app.extract import ExtractState, extract_dir
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    fake = FakeBatch()
    srv = serve(lambda p, b: _err(404, "NOT_FOUND") if p.startswith("/v1beta/batches/")
                and srv.calls[-1][1]["x-goog-api-key"] != "k1" else fake(p, b))
    kw = dict(engine="gemini", batch=True, mode="opus", model="sonnet")
    service.extract(proj, client=GeminiClient("k1"), **kw)
    path = extract_dir(proj) / "state.json"
    st = ExtractState.load(path)
    del st.batch["key_id"]  # 1.70.0까지의 기록
    st.save(path)
    r = service.extract(proj, client=GeminiClient("k2,k1"), **kw)
    assert r.state == "waiting_batch" and _bstate(proj).batch["id"] == "batches/b1" and len(fake.created) == 1


def test_fallback_cost_is_not_recorded_even_after_pro_is_free_again(tmp_path, serve):
    from app.translate import SPEND_FILE, cache_path

    def answer(p, b):
        if PRO in p:
            return DAILY
        c._rests.clear()  # 대신 답하는 사이 Pro의 쉬는 시간이 끝났다
        cells = [json.loads(x) for x in b["contents"][0]["parts"][0]["text"].splitlines() if x.startswith('{"id"')]
        return _ok(json.dumps({"items": [{"id": x["id"], "ko": "[불꽃]의 판정"} for x in cells]}, ensure_ascii=False))
    info, _ = _project(tmp_path, ["[炎]の判定"])
    serve(answer)
    _use_gemini()
    c = GeminiClient("k", model=FLASH)
    r = service.translate_project(info.dir, engine="gemini", model="opus", client=c)
    assert r.state == "done" and r.spent_usd > 0
    assert not cache_path(info.dir).with_name(SPEND_FILE).exists()


def test_retried_errors_are_counted_in_the_event_log_and_reset_per_request(serve, monkeypatch, caplog):
    """다시 보내서 성공해도 어떤 오류였는지 남는다 (1.70.0에서 20분 걸린 요청의 까닭을 로그로 알 수 없었다)."""
    n, added = {"i": 0}, []

    def answer(p, b):
        n["i"] += 1
        return {1: _err(503, "UNAVAILABLE", "secret text"), 2: _err(500, "INTERNAL", "x"), 3: BUSY,
                5: BUSY}.get(n["i"]) or _ok('{"a": "x"}')
    srv = serve(answer)
    monkeypatch.setattr(llm_gemini.eventlog, "add", lambda **f: added.append(f.get("http_errors")))
    c = _client(srv)
    with caplog.at_level("INFO", logger="cardtranslater.gemini"):
        c.ask_json("p", SCHEMA, FLASH, "s")
        assert [e for e in added if e][-1] == {"503": 2, "500": 1}
        c.ask_json("p", SCHEMA, FLASH, "s")
    assert [e for e in added if e][-1] == {"503": 1}
    lines = [r.getMessage() for r in caplog.records if r.name == "cardtranslater.gemini"]
    assert len(lines) == 4 and "503" in lines[0] and FLASH in lines[0]
    assert not any("secret" in x or "test-key" in x for x in lines)


# ---------------------------------------------------------------- 다시 읽기의 시간 한도
def test_reread_stops_within_limit_when_503_comes_late(monkeypatch):
    """503이 40초씩 걸려서 온다: 다시 보내기까지 합쳐 REREAD_LIMIT_S 안에 멈춘다."""
    from app.extract import TooSlow

    out, sent, took = _rotate(monkeypatch, "k1,k2", lambda m, k, t: BUSY, fallback=False, call_s=40)
    assert isinstance(out, TooSlow) and len(sent) == 2 and took <= llm_gemini.REREAD_LIMIT_S


def test_first_reading_has_no_reread_limit(monkeypatch):
    out, _sent, took = _rotate(monkeypatch, "k1", lambda m, k, t: BUSY if m == PRO else _ok('{"a": "x"}'), call_s=40)
    assert out == FLASH and took > llm_gemini.REREAD_LIMIT_S


def test_reread_timeout_is_the_time_left(monkeypatch):
    ck, seen = _Clock(), []
    monkeypatch.setattr(llm_gemini, "time", ck)
    c = GeminiClient("k", model=FLASH, sleep=ck.sleep)

    def call(method, path, body, timeout, key=None, late=None):
        seen.append(timeout)
        ck.t += 30
        if len(seen) == 1:
            raise llm_gemini._Retry(Paused("바쁨"), model=True)
        return _ok('{"a": "x"}')[1]

    monkeypatch.setattr(c, "_call", call)
    c._ask([{"text": "p"}], SCHEMA, PRO, "s", False)
    assert seen == [90, 55]  # 30초 걸려 실패, 5초 쉼


def test_only_reread_lowers_thinking_for_images(serve):
    srv = serve(lambda p, b: _ok('{"a": "x"}'))
    parts = [{"inlineData": {"mimeType": "image/png", "data": "AA=="}}]
    for fallback in (True, False):
        _client(srv).run_card((parts, SCHEMA, FLASH, "s", fallback))
    first, reread = (b["generationConfig"] for b in srv.bodies)
    assert "thinkingConfig" not in first and reread["thinkingConfig"] == {"thinkingLevel": "low"}


@pytest.mark.parametrize("slow_pages, state, checked, slow", [({1}, "done", 2, 1), ({1, 2, 3}, "paused", 0, 2)])
def test_recheck_skips_slow_card_and_stops_when_repeated(tmp_path, monkeypatch, slow_pages, state, checked, slow):
    from types import SimpleNamespace

    from app import extract
    from app.formats import read_page, write_page
    from app.project import load_project
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=3)
    base = proj / "extract"
    cell = {"source": "A", "uncertain": True, "note": ""}
    for n in (1, 2, 3):
        write_page(extract.page_file(base, n), {"page": n, "model": "m", "regions": {"이름": cell}})

    def prepare(client, project, pno, *_a):
        def job():
            if pno in slow_pages:
                raise extract.TooSlow("늦음", 120)
            return {"이름": {"source": "A", "uncertain": False, "note": ""}}, 0.0, 0.0
        return job

    monkeypatch.setattr(extract, "_prepare_read", prepare)
    monkeypatch.setattr(extract, "extract_workers", lambda e: 1)
    rc = extract.run_recheck(load_project(proj), [1, 2, 3], SimpleNamespace(engine="api"), base=base, check_model="m2")
    assert (rc.state, rc.checked_cells, rc.slow_cells) == (state, checked, slow)
    rec = read_page(extract.page_file(base, 1))
    assert rec["regions"]["이름"]["uncertain"] and not rec.get("recheck")  # 다음 실행이 다시 읽는다


# ---------------------------------------------------------------- 1.70.3: 다시 읽기가 아닌 요청의 시간 한도·하루 한도
def _timed(monkeypatch, secs, model=FLASH):
    """secs(모델) 초 뒤에 답하는 가짜 서버 (제한 시간을 넘으면 TooSlow). (클라이언트, 시계, 보낸 [(모델, 제한 시간)])."""
    from app.extract import TooSlow

    ck, sent = _Clock(), []
    monkeypatch.setattr(llm_gemini, "time", ck)
    c = GeminiClient("k", model=model, sleep=ck.sleep)

    def call(method, path, body, timeout, key=None, late=None):
        m = re.search(r"models/([^:]+):", path).group(1)
        sent.append((m, timeout))
        ck.t += min(secs(m), timeout)
        if secs(m) > timeout:
            raise TooSlow("늦음", 120)
        return _ok('{"a": "x"}')[1]

    monkeypatch.setattr(c, "_call", call)
    return c, ck, sent


def test_slow_text_request_moves_to_other_model_and_skips_it_for_a_while(monkeypatch):
    """용어 확인 하나에 197초 걸렸다 (2026-12-24)."""
    c, ck, sent = _timed(monkeypatch, lambda m: 200 if m == PRO else 2)
    assert c.ask_json("p", SCHEMA, PRO, "s")[0] == {"a": "x"}
    assert sent == [(PRO, 90), (FLASH, 300)] and c.last_model == FLASH and ck.t - 1000 == 92
    c.ask_json("p", SCHEMA, PRO, "s")
    assert [m for m, _t in sent] == [PRO, FLASH, FLASH] and c.is_resting(PRO)  # 요청마다 90초씩 기다리지 않는다
    c._ask([{"text": "p"}], SCHEMA, FLASH, "s")
    ck.t += llm_gemini.SLOW_REST_S
    c.ask_json("p", SCHEMA, PRO, "s")
    assert [m for m, _t in sent][-2:] == [PRO, FLASH]  # 쉰 뒤에는 다시 써 본다


def test_slow_model_is_still_used_for_reread(monkeypatch):
    c, _ck, sent = _timed(monkeypatch, lambda m: 200 if m == PRO and len(sent) == 1 else 2)
    c.ask_json("p", SCHEMA, PRO, "s")
    assert c._ask([{"text": "p"}], SCHEMA, PRO, "s", False)[3] == PRO  # 확인은 다른 모델로 넘기지 않는다


def test_card_reading_waits_longer_before_switching(monkeypatch):
    c, _ck, sent = _timed(monkeypatch, lambda m: 120)
    parts = [{"inlineData": {"mimeType": "image/png", "data": "AA=="}}]
    assert c._ask(parts, SCHEMA, PRO, "s")[3] == PRO and sent == [(PRO, llm_gemini.SWITCH_IMAGE_LIMIT_S)]


def test_request_without_other_model_stops_within_total_time(monkeypatch):
    """503이 100초씩 걸려서 와도 다시 보내기까지 합쳐 300초 안에 멈춘다."""
    from app.extract import TooSlow

    c, ck, sent = _timed(monkeypatch, lambda m: 100)

    def call(method, path, body, timeout, key=None, late=None):
        sent.append(timeout)
        ck.t += min(100, timeout)
        raise llm_gemini._Retry(Paused("바쁨"), model=True)

    monkeypatch.setattr(c, "_call", call)
    with pytest.raises(TooSlow, match="300초 안에 답을 받지"):
        c.ask_json("p", SCHEMA, FLASH, "s")
    assert len(sent) == 3 and ck.t - 1000 <= 300


def test_both_models_slow_stops_after_one_switch(monkeypatch):
    from app.extract import TooSlow

    c, _ck, sent = _timed(monkeypatch, lambda m: 999)
    with pytest.raises(TooSlow):
        c.ask_json("p", SCHEMA, PRO, "s")
    assert [m for m, _t in sent] == [PRO, FLASH]


def test_daily_limit_is_shown_in_key_check_until_it_answers(serve):
    left = {"daily": True}

    def answer(p, b):
        if b is None:
            return 200, {"models": [{"name": f"models/{FLASH}", "supportedGenerationMethods": ["generateContent"]}]}
        return DAILY if left["daily"] else _ok('{"a": "x"}')
    serve(answer)
    service.save_gemini_key("daily-key-aaaaaaaa")
    assert "한도" not in service.check_gemini_keys()[0]["note"]
    with pytest.raises(Paused, match="하루 한도"):
        GeminiClient("daily-key-aaaaaaaa").ask_json("p", SCHEMA, FLASH, "s")
    [st] = service.check_gemini_keys()
    assert st["ok"] and f"오늘 한도에 닿음: {FLASH}" in st["note"]
    left["daily"] = False
    GeminiClient("daily-key-aaaaaaaa").ask_json("p", SCHEMA, FLASH, "s")
    assert "한도" not in service.check_gemini_keys()[0]["note"]


def test_daily_limit_in_recheck_still_reads_the_other_files(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app import workspace
    from app.service import _extract

    info = SimpleNamespace(dir=tmp_path)
    fds = [tmp_path / "files" / "g" / n for n in ("a", "b", "c")]
    for fd in fds:
        fd.mkdir(parents=True)
        (fd / "regions.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(workspace, "load_project_info", lambda d: info)
    monkeypatch.setattr(workspace, "file_key", lambda fd: fd.name)
    monkeypatch.setattr(_extract, "scoped_file_dirs", lambda *a: fds)
    calls = []

    def extract(fd, recheck=True, **k):
        calls.append((fd.name, recheck))
        if fd.name == "a":
            return _extract.ExtractResult("paused", reason="하루 한도", retry_after="2026-12-25 17:00:00",
                                          recheck_daily_limit=True)
        return _extract.ExtractResult("done")
    monkeypatch.setattr(_extract, "extract", extract)
    r = _extract.extract_project(tmp_path)
    assert calls == [("a", True), ("b", False), ("c", False)]
    assert r.state == "paused" and r.retry_after and "첫 읽기는 끝났습니다" in r.reason and len(r.files) == 3


@pytest.mark.parametrize("exc, state, daily", [("daily", "paused", True), ("busy", "paused", False),
                                               ("cancel", "cancelled", False)])
def test_recheck_tells_daily_limit_and_cancel(tmp_path, monkeypatch, caplog, exc, state, daily):
    from types import SimpleNamespace

    from app import extract
    from app.formats import write_page
    from app.progress import Cancelled
    from app.project import load_project
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    base = proj / "extract"
    write_page(extract.page_file(base, 1), {"page": 1, "model": "m",
                                            "regions": {"이름": {"source": "A", "uncertain": True, "note": ""}}})
    err = {"daily": extract.DailyLimit("하루", 60), "busy": Paused("바쁨", 60), "cancel": Cancelled()}[exc]

    def prepare(*_a):
        def job():
            raise err
        return job
    monkeypatch.setattr(extract, "_prepare_read", prepare)

    def run():
        return extract.run_recheck(load_project(proj), [1], SimpleNamespace(engine="gemini"), base=base, check_model="m2")
    with caplog.at_level("INFO", logger="cardtranslater.time"):
        if exc == "cancel":
            with pytest.raises(Cancelled):
                run()
        else:
            assert (run().state, run().daily_limit) == (state, daily)
    assert f"상태 {state}" in caplog.text  # 취소했는데 ‘done’으로 남았다


def test_glossary_goes_on_when_only_the_term_check_is_slow(tmp_path, monkeypatch):
    from app import glossary, workspace
    from app.extract import TooSlow

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    src = [glossary.Source(key="1쪽/본문", region="본문", kind="text", text="[炎]の判定", card_name="", verdict="")]

    def part(client, model, system, prompt, schema, work_dir, purpose):
        if purpose == "glossary_check":
            raise TooSlow("늦음", 120)
        return {"terms": [{"term": "炎", "category": "분류어·태그", "suggested_ko": "불꽃", "reason": ""}]}, 0.1, 0.0
    monkeypatch.setattr(glossary, "_ask_part", part)
    terms, api, _eq = glossary.find_candidates(info, src, GeminiClient("k"), "m", tmp_path / "w")
    t = {t.source: t for t in terms}["炎"]
    assert t.suggested == "불꽃" and not t.check and t.check_reason == glossary.NOT_CHECKED and api == 0.1
    back = {t.source: t for t in glossary.terms_from_review(glossary.export_review(info, terms, tmp_path / "x.xlsx"))}
    assert back["炎"].check_reason == glossary.NOT_CHECKED and back["炎"].alternatives == []


def test_translate_log_names_the_gemini_model():
    from app.translate import _sent_model

    assert _sent_model(GeminiClient("k", model=FLASH), "claude-sonnet-5-5") == FLASH


def test_slow_model_is_kept_when_the_other_model_is_blocked(monkeypatch):
    """Flash가 하루 한도인데 100초 걸리는 Pro를 90초에 끊으면 되던 일이 실패한다."""
    c, ck, sent = _timed(monkeypatch, lambda m: 100)
    c._rests[(0, FLASH)] = llm_gemini._Rest(ck.t + 9999, Paused("하루 한도"))
    for _ in range(2):
        assert c._ask([{"text": "p"}], SCHEMA, PRO, "s")[3] == PRO
    assert sent == [(PRO, 300)] * 2


def test_minute_limit_that_does_not_fit_switches_without_marking_slow(monkeypatch):
    minute60 = _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
        {"retryDelay": "60s", "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}]}])
    seen = []
    real = GeminiClient._ask_keys
    monkeypatch.setattr(GeminiClient, "_ask_keys", lambda self, *a: seen.append(self) or real(self, *a))
    out, sent, _t = _rotate(monkeypatch, "k", lambda m, k, t: minute60 if m == PRO else _ok('{"a": "f"}'))
    assert out == FLASH and [m for m, _k in sent] == [PRO, PRO, FLASH] and seen and not llm_gemini._SLOW


def test_slow_network_failure_is_reported_as_network(monkeypatch):
    c, ck, sent = _timed(monkeypatch, lambda m: 0)

    def call(method, path, body, timeout, key=None, late=None):
        sent.append(path)
        ck.t += 21
        raise llm_gemini._Retry(Paused("Gemini 서버에 연결할 수 없습니다", 120))
    monkeypatch.setattr(c, "_call", call)
    with pytest.raises(Paused, match="연결할 수 없습니다"):
        c.ask_json("p", SCHEMA, PRO, "s")
    assert ck.t - 1000 <= 90 and all(PRO in p for p in sent) and not llm_gemini._SLOW


def test_cost_of_a_request_given_up_for_time_is_added_later(serve, monkeypatch):
    import time as _time

    def answer(p, b):
        if PRO in p:
            _time.sleep(1.5)
        return _ok('{"a": "x"}')
    serve(answer)
    monkeypatch.setattr(llm_gemini, "SWITCH_LIMIT_S", 0.5)
    late = []
    monkeypatch.setattr(GeminiClient, "_late_cost", lambda self, raw, model: late.append(model))
    c = GeminiClient("k", model=FLASH, timeout_s=10)
    assert c._ask([{"text": "p"}], SCHEMA, PRO, "s")[3] == FLASH and late == []
    end = _time.monotonic() + 10
    while not late and _time.monotonic() < end:
        _time.sleep(0.05)
    assert late == [PRO]


def test_model_without_any_quota_is_not_shown_as_used_up_today(serve):
    serve(lambda p, b: _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded. limit: 0, model: x"))
    with pytest.raises(Paused, match="한도가 없습니다"):
        GeminiClient("never-key-aaaaaaaa").ask_json("p", SCHEMA, FLASH, "s")
    assert llm_gemini.daily_out("never-key-aaaaaaaa") == []


def test_translation_by_the_other_model_is_recorded_under_its_name(tmp_path, serve):
    info, _ = _project(tmp_path, ["[炎]の判定"])

    def answer(p, b):
        if PRO in p:
            return DAILY
        cells = [json.loads(x) for x in b["contents"][0]["parts"][0]["text"].splitlines() if x.startswith('{"id"')]
        return _ok(json.dumps({"items": [{"id": x["id"], "ko": "[불꽃]의 판정"} for x in cells]}, ensure_ascii=False))
    serve(answer)
    _use_gemini()
    service.translate_project(info.dir, engine="gemini", model="opus", client=GeminiClient("k", model=FLASH))
    assert {e["by"] for e in load_cache(info.dir).values() if e["by"] != "glossary"} == {f"gemini:{FLASH}"}


@pytest.mark.parametrize("late_first", [True, False])
def test_late_cost_is_counted_before_or_after_the_request_ends(late_first):
    """다른 모델로 넘긴 요청은 버린 모델의 답이 끝나기 전에 올 수도 있다: 어느 쪽이든 비용을 한 번 센다."""
    import scripts.events as ev

    r = ev.Run("r")
    late, end = {"ev": "ai.late", "in_op": 3, "cost_usd": 0.5}, {"ev": "ai.end", "op": 3, "cost_usd": 0.1}
    for e in ([late, end] if late_first else [end, late]):
        r.feed(e)
    assert r.ops[3]["end"]["cost_usd"] == pytest.approx(0.6) and not r.late


# ---------------------------------------------------------------- 1.70.4: 작업이 바뀌어도 기억하기
def test_model_given_up_in_reread_is_skipped_by_the_next_job(monkeypatch):
    """두 번째 확인이 90초를 기다리다 만 모델을 63초 뒤 용어집이 또 90초 기다렸다 (2026-12-24)."""
    from app.extract import TooSlow

    c, ck, sent = _timed(monkeypatch, lambda m: 200 if m == PRO else 2)
    with pytest.raises(TooSlow):
        c._ask([{"text": "p"}], SCHEMA, PRO, "s", False)
    nxt = GeminiClient("k", model=FLASH, sleep=ck.sleep)
    monkeypatch.setattr(nxt, "_call", c._call)
    nxt.ask_json("p", SCHEMA, PRO, "s")
    assert [m for m, _t in sent] == [PRO, FLASH]


def test_reread_stopped_by_minute_limit_does_not_mark_the_model_slow(monkeypatch):
    from app.extract import TooSlow

    long60 = _err(429, "RESOURCE_EXHAUSTED", "Quota exceeded", [
        {"retryDelay": "60s", "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}]}])
    out, _sent, _t = _rotate(monkeypatch, "k", lambda m, k, t: long60, fallback=False)
    assert isinstance(out, TooSlow) and not llm_gemini._SLOW


def test_next_job_skips_keys_out_for_the_day_and_tries_again_later(serve, monkeypatch):
    srv = serve(lambda p, b: DAILY if srv.calls[-1][1]["x-goog-api-key"] == "k1" else _ok('{"a": "x"}'))
    for _ in range(2):
        GeminiClient("k1,k2", base_url=srv.url).ask_json("p", SCHEMA, FLASH, "s")
    assert _keys_sent(srv) == ["k1", "k2", "k2"]
    monkeypatch.setattr(llm_gemini, "DAILY_SKIP_S", 0)  # 시간이 지나면 다시 보내 본다 (결제를 연결했을 수 있다)
    GeminiClient("k1,k2", base_url=srv.url).ask_json("p", SCHEMA, FLASH, "s")
    assert _keys_sent(srv)[3:] == ["k1", "k2"]


def test_job_after_all_keys_are_out_still_reports_the_daily_limit(serve):
    from app.extract import DailyLimit

    srv = serve(lambda p, b: DAILY)
    for n in (2, 4):  # 넘길 모델이 없으면 둘째 작업도 키마다 한 번씩 보내 본다
        with pytest.raises(DailyLimit) as e:
            GeminiClient("k1,k2", base_url=srv.url).run_card(([{"text": "x"}], SCHEMA, FLASH, "s", False))
        assert len(srv.calls) == n and e.value.retry_after_s > 0


def test_wait_time_is_summed_over_keys(serve, monkeypatch):
    srv = serve(lambda p, b: BUSY if len(srv.calls) in (1, 2, 4) else DAILY if len(srv.calls) == 3
                else _ok('{"a": "x"}'))
    added = {}
    monkeypatch.setattr(llm_gemini.eventlog, "add", lambda **f: added.update(f))
    GeminiClient("k1,k2", base_url=srv.url).ask_json("p", SCHEMA, FLASH, "s")
    assert added["retry_wait_s"] == sum(serve.waits) == 25 and added["retries"] == 3


def test_cells_not_rechecked_are_told_after_extraction(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app import workspace
    from app.service import _extract

    fd = tmp_path / "files" / "g" / "a"
    fd.mkdir(parents=True)
    (fd / "regions.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(workspace, "load_project_info", lambda d: SimpleNamespace(dir=tmp_path))
    monkeypatch.setattr(workspace, "file_key", lambda f: f.name)
    monkeypatch.setattr(_extract, "scoped_file_dirs", lambda *a: [fd])
    monkeypatch.setattr(_extract, "extract", lambda *a, **k: _extract.ExtractResult("done", recheck_slow=2))
    r = _extract.extract_project(tmp_path)
    assert r.state == "done" and r.recheck_slow == 2 and r.files[0]["recheck_slow"] == 2


@pytest.mark.parametrize("paid", ["k1", "k2"])
def test_key_that_got_billing_works_in_the_next_job(serve, paid):
    """모든 키가 하루 한도에 닿은 뒤 한 키에만 결제를 연결했다: 어느 키든 다음 작업에서 바로 쓰인다."""
    now = {"paid": None}
    srv = serve(lambda p, b: _ok('{"a": "x"}') if srv.calls[-1][1]["x-goog-api-key"] == now["paid"] else DAILY)
    with pytest.raises(Paused):
        GeminiClient("k1,k2", base_url=srv.url).ask_json("p", SCHEMA, FLASH, "s")
    now["paid"] = paid
    c = GeminiClient("k1,k2", base_url=srv.url)
    assert c.ask_json("p", SCHEMA, FLASH, "s")[0] == {"a": "x"} and not c.is_resting(FLASH)


def test_time_spent_waiting_for_the_minute_limit_is_not_a_slow_model(monkeypatch):
    from app.extract import TooSlow

    c, ck, sent = _timed(monkeypatch, lambda m: 0)

    def call(method, path, body, timeout, key=None, late=None):
        sent.append(timeout)
        if len(sent) == 1:
            raise llm_gemini._Retry(Paused("분당"), wait_s=60, model=True, quota=True)
        ck.t += timeout
        raise TooSlow("늦음", 120)
    monkeypatch.setattr(c, "_call", call)
    with pytest.raises(TooSlow):
        c._ask([{"text": "p"}], SCHEMA, PRO, "s", False)
    assert sent == [90, 30] and not llm_gemini._SLOW


def test_connect_timeout_is_not_a_slow_model(monkeypatch):
    import urllib.error

    from app.extract import TooSlow

    def refuse(self, *a, **k):
        raise urllib.error.URLError(TimeoutError("10060"))
    monkeypatch.setattr(GeminiClient, "_open", refuse)
    with pytest.raises(TooSlow):
        GeminiClient("k", model=FLASH)._ask([{"text": "p"}], SCHEMA, PRO, "s", False)
    assert not llm_gemini._SLOW


@pytest.mark.parametrize("revived", [True, False])
def test_rest_cleared_by_another_thread_does_not_loop_forever(monkeypatch, revived):
    """k1이 분당 한도라 k2로 보내는 사이 다른 스레드가 k1로 성공해 쉼을 지웠고, k2는 무효 키였다."""
    c, sent = GeminiClient("k1,k2", model=FLASH), []

    def call(method, path, body, timeout, key=None, late=None):
        sent.append(key)
        assert len(sent) <= 10, "끝없이 다시 보낸다"
        if key == "k2":
            c._rests.clear()
            raise llm_gemini._KeyBad("무효")
        if len(sent) > 1 and revived:
            return _ok('{"a": "x"}')[1]
        raise llm_gemini._ModelOut(Paused("분당 한도"), soon_s=30)
    monkeypatch.setattr(c, "_call", call)
    real, turns = c._alive, []

    def alive():  # 보내지 않고 도는 것도 잡는다
        turns.append(1)
        assert len(turns) < 200, "끝없이 돈다"
        return real()
    monkeypatch.setattr(c, "_alive", alive)
    monkeypatch.setattr(c, "_wait", lambda s: c._rests.clear())
    if revived:
        assert c.ask_json("p", SCHEMA, FLASH, "s")[0] == {"a": "x"}
    else:
        with pytest.raises(Paused, match="분당"):
            c.ask_json("p", SCHEMA, FLASH, "s")
    assert sent == ["k1", "k2", "k1"]

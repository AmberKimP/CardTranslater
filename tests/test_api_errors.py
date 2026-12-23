"""API 엔진의 오류·취소·비용: 진짜 SDK에 가짜 전송을 끼워 서버가 보내는 그대로 흉내 낸다 (네트워크·비용 없음)."""

from __future__ import annotations

import json
import time

import anthropic
import httpx2
import pytest

from app import eventlog, service, workspace
from app.extract import ExtractState, Paused, classify_error, extract_dir, message_cost, page_file, price_of, send_message
from app.extract_cc import CardError, NotAvailable
from app.glossary import Source
from app.llm import complete_json
from app.progress import Cancelled, CancelToken, cancelling
from app.translate import run_translate
from tests.test_glossary import _extracted, _pdf_and_regions
from tests.test_service import make_project

MODEL = "claude-opus-5-5"
COST = (1000 * 4 + 100 * 20) / 1e6  # 아래 answer()의 사용량


def sse(*events) -> list[bytes]:
    return [f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n".encode() for e in events]


def start():
    return {"type": "message_start", "message": {
        "id": "m", "type": "message", "role": "assistant", "model": MODEL, "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1}}}


def delta(text):
    return {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}


BLOCK = {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}


def answer(text, stop="end_turn"):
    return sse(start(), BLOCK, delta(text), {"type": "content_block_stop", "index": 0},
               {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                "usage": {"output_tokens": 100}}, {"type": "message_stop"})


class Body(httpx2.SyncByteStream):
    """응답 조각을 차례로 준다. 조각이 예외면 던지고, 함수면 부른다."""

    def __init__(self, parts):
        self.parts, self.sent, self.closed = parts, 0, False

    def __iter__(self):
        for p in self.parts:
            if isinstance(p, Exception):
                raise p
            if callable(p):
                p()
                continue
            self.sent += 1
            yield p

    def close(self):
        self.closed = True


def client(*replies):
    """요청마다 다음 답을 준다: 조각 목록(200) 또는 (상태 번호, error.type, 글). c.prompts에 보낸 요청."""
    left, seen = list(replies), []

    def handle(req):
        seen.append(json.loads(req.content or b"{}"))
        r = left.pop(0)
        if isinstance(r, tuple):
            return httpx2.Response(r[0], json={"type": "error", "error": {"type": r[1], "message": r[2]}})
        return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                               stream=r if isinstance(r, Body) else Body(r))
    c = anthropic.Anthropic(api_key="test", max_retries=0,
                            http_client=httpx2.Client(transport=httpx2.MockTransport(handle)))
    c.prompts = seen
    return c


def error_of(reply) -> Exception:
    with pytest.raises(Exception) as got:
        send_message(client(reply), {"model": MODEL, "max_tokens": 10, "messages": []})
    return got.value


def stream_error(kind):
    return sse(start(), {"type": "error", "error": {"type": kind, "message": "x"}})


@pytest.mark.parametrize("reply, word", [
    ((402, "billing_error", "Payment required"), "크레딧"),
    ((400, "invalid_request_error", "You have reached your specified API usage limits."), "크레딧"),
    (stream_error("billing_error"), "크레딧"),
    (stream_error("overloaded_error"), "529"),
    (stream_error("api_error"), "500"),
    (stream_error("something_new"), "500"),
    (stream_error("rate_limit_error"), "429"),
    ((504, "timeout_error", "x"), "504"),
    ([*sse(start()), httpx2.ReadTimeout("x")], "네트워크"),
    ([*sse(start()), httpx2.RemoteProtocolError("x")], "네트워크"),
])
def test_waiting_helps(reply, word):
    p = classify_error(error_of(reply))
    assert isinstance(p, Paused) and word in p.reason


def test_only_this_card_or_not_at_all():
    assert classify_error(error_of((413, "request_too_large", "x"))) is None
    assert classify_error(error_of(stream_error("invalid_request_error"))) is None
    with pytest.raises(NotAvailable, match="404"):
        classify_error(error_of((404, "not_found_error", "x")))
    with pytest.raises(anthropic.APIStatusError):
        classify_error(error_of(stream_error("authentication_error")))
    with pytest.raises(ValueError):
        classify_error(ValueError("x"))


def test_extraction_pauses_and_resumes_after_a_broken_stream(tmp_path):
    proj = make_project(tmp_path, pages=1)
    r = service.extract(proj, client=client(stream_error("overloaded_error")), model="opus", engine="api")
    assert r.state == "paused" and r.remaining_pages == [1] and "예상하지" not in r.reason
    ok = answer(json.dumps({"regions": [{"name": "이름", "text": "A", "uncertain": False, "note": ""}]}))
    assert service.extract(proj, client=client(ok), model="opus", engine="api").state == "done"


# ---------------------------------------------------------------- 취소
def _events(tmp_path):
    return [json.loads(x) for f in (tmp_path / "logs" / "events").glob("*.jsonl")
            for x in f.read_text(encoding="utf-8").splitlines()]


def test_cancel_closes_the_stream_and_logs_what_was_used(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    eventlog.start("cli")
    tok = CancelToken()
    body = Body([*sse(start(), BLOCK, delta("가")), tok.cancel, *sse(*[delta("나")] * 50)])
    try:
        with cancelling(tok), pytest.raises(Cancelled):
            send_message(client(body), {"model": MODEL, "max_tokens": 10, "messages": []})
    finally:
        eventlog.stop()
    assert body.closed and body.sent < 10
    end = next(e for e in _events(tmp_path) if e["ev"] == "ai.end")
    assert end["outcome"] == "cancelled" and end["tokens_in"] == 1000 and end["cost_usd"] > 0


def test_cancel_before_sending_sends_nothing():
    tok = CancelToken()
    tok.cancel()
    c = client()
    with cancelling(tok), pytest.raises(Cancelled):
        send_message(c, {"model": MODEL, "max_tokens": 10, "messages": []})
    assert c.prompts == []


def test_answer_that_already_arrived_is_kept():
    tok = CancelToken()
    parts = answer("{}")
    with cancelling(tok):
        msg = send_message(client([*parts[:-1], tok.cancel, parts[-1]]),
                           {"model": MODEL, "max_tokens": 10, "messages": []})
    assert msg.content[0].text == "{}"


def test_cancel_reaches_extraction(tmp_path):
    proj = make_project(tmp_path, pages=1)
    tok = CancelToken()
    body = Body([*sse(start(), BLOCK), tok.cancel, lambda: time.sleep(0.3), *sse(*[delta("나")] * 50)])
    with pytest.raises(Cancelled):
        service.extract(proj, client=client(body), model="opus", engine="api", cancel=tok)
    end = time.monotonic() + 5
    while not body.closed and time.monotonic() < end:
        time.sleep(0.02)
    assert body.closed and body.sent < 10
    assert ExtractState.load(extract_dir(proj) / "state.json").reason == "취소함"


# ---------------------------------------------------------------- 실패한 요청의 비용
@pytest.mark.parametrize("reply", [answer("{", "max_tokens"), answer("", "refusal"), answer("깨짐")])
def test_unusable_answer_still_reports_its_cost(reply, tmp_path):
    with pytest.raises(CardError) as got:
        complete_json(client(reply), MODEL, "s", "p", {}, tmp_path)
    assert got.value.spent_usd == pytest.approx(COST)


def test_recheck_counts_a_broken_answer(tmp_path):
    proj = make_project(tmp_path, pages=1)
    first = answer(json.dumps({"regions": [{"name": "이름", "text": "A", "uncertain": True, "note": ""}]}))
    r = service.extract(proj, client=client(first, answer("깨짐")), engine="api")
    assert r.state == "done" and r.spent_usd == pytest.approx(2 * COST, abs=1e-4)
    rec = json.loads(page_file(extract_dir(proj), 1).read_text(encoding="utf-8"))
    assert rec["recheck"]["error"] and rec["recheck"]["cost_usd"] == pytest.approx(COST)


def test_reread_counts_a_broken_answer(tmp_path):
    r = service.reread_region(make_project(tmp_path, pages=1), 1, "이름", client=client(answer("깨짐")))
    assert r.state == "blocked" and r.spent_usd == pytest.approx(COST)


@pytest.mark.parametrize("replies, state", [
    ([answer("깨짐")], "blocked"),
    # 첫 답에 일본어가 남아 다시 묻는데 그 답이 깨짐: 첫 번역은 남고 비용은 둘 다
    ([answer('{"items": [{"id": "0", "ko": "勇者の"}]}'), answer("깨짐")], "done"),
])
def test_translation_counts_a_broken_answer(tmp_path, replies, state):
    r = run_translate(tmp_path, [Source("k", "이름", "text", "勇者の剣")], [], client(*replies), MODEL,
                      game="G", work_dir=tmp_path)
    assert r.state == state and r.spent_usd == pytest.approx(len(replies) * COST)


def test_reasons_lead_to_the_right_advice():
    from app.qt.dialogs import explain_error

    with pytest.raises(NotAvailable) as got:
        classify_error(error_of((404, "not_found_error", "x")))
    assert "모델" in explain_error(str(got.value))[0]
    assert "한도" in explain_error(classify_error(error_of((429, "rate_limit_error", "x"))).reason)[0]


def test_missing_batch_is_dropped(tmp_path):
    """다른 키로 보낸 일괄 작업: 늘 같은 자리에서 멈추지 않고, 다음 실행이 그 카드를 새로 보낸다."""
    proj = make_project(tmp_path, pages=1)
    path = extract_dir(proj) / "state.json"
    ExtractState(batch={"id": "b1", "pages": [1]}).save(path)
    r = service.extract(proj, client=client((404, "not_found_error", "x")), engine="api", batch=True)
    assert r.state == "paused" and "b1" in r.reason and r.remaining_pages == [1]
    assert ExtractState.load(path).batch is None


@pytest.mark.parametrize("failure, state, cost", [
    (answer("깨짐"), "blocked", 2 * COST), (answer('{"items": [{"term": "勇者"}]}'), "blocked", 2 * COST), ((529, "overloaded_error", "x"), "paused", COST)])
def test_failed_check_keeps_the_candidates(tmp_path, failure, state, cost):
    """용어 후보를 받은 뒤 번역 확인이 실패: 다시 하면 확인만 다시 묻는다."""
    pdf, regions = _pdf_and_regions(tmp_path)
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    workspace.add_files(info, [pdf], "g", new_group=True, regions_from=regions)
    for page in (1, 2):
        _extracted(workspace.file_dirs(info)[0], page, "勇者の剣")
    terms = answer(json.dumps({"terms": [{"term": "勇者", "category": "기타", "suggested_ko": "용사", "reason": ""}]}))
    r = service.finish_extraction(info.dir, engine="api", client=client(terms, failure))
    assert r.state == state and r.spent_usd == pytest.approx(cost)
    again = client(answer('{"items": []}'))
    r = service.finish_extraction(info.dir, engine="api", client=again)
    assert (r.state, r.new_terms) == ("review_ready", 1) and r.spent_usd == pytest.approx(COST)
    assert len(again.prompts) == 1 and not list(info.game_dir.rglob("local_part_*"))


# ---------------------------------------------------------------- 용어집 취소
def _glossary_project(tmp_path):
    pdf, regions = _pdf_and_regions(tmp_path)
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    workspace.add_files(info, [pdf], "g", new_group=True, regions_from=regions)
    for page in (1, 2):
        _extracted(workspace.file_dirs(info)[0], page, "勇者の剣")
    return info


def test_glossary_can_be_cancelled_and_goes_on_later(tmp_path):
    """번역 확인을 받는 중에 취소: 후보는 남고, 다시 하면 확인만 묻는다."""
    info = _glossary_project(tmp_path)
    terms = answer(json.dumps({"terms": [{"term": "勇者", "category": "기타", "suggested_ko": "용사", "reason": ""}]}))
    tok = CancelToken()
    body = Body([*sse(start(), BLOCK, delta("가")), tok.cancel, *sse(*[delta("나")] * 50)])
    with pytest.raises(Cancelled):
        service.finish_extraction(info.dir, engine="api", client=client(terms, body), cancel=tok)
    again = client(answer('{"items": []}'))
    assert service.finish_extraction(info.dir, engine="api", client=again).state == "review_ready"
    assert len(again.prompts) == 1


def test_cancelled_icon_names_stop_the_step(tmp_path, monkeypatch):
    """아이콘 이름 제안을 받는 중의 취소를 ‘제안 없음’으로 삼키지 않는다."""
    from types import SimpleNamespace as NS

    from app import icons
    from app.service import _extract

    def cancelled(*_a):
        raise Cancelled()
    monkeypatch.setattr(icons, "suggest_names", cancelled)
    monkeypatch.setattr(icons, "needs_suggest", lambda _g: True)
    with pytest.raises(Cancelled):
        _extract.suggest_missing_names(NS(dir=tmp_path), tmp_path, NS(groups={"g": {}}), client=NS())


# ---------------------------------------------------------------- 대체 모델이 답한 요청의 비용
def _fallback_answer(category, declined_out=0, served="claude-opus-4-8"):
    it = {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    first = start()
    first["message"]["model"] = served
    return sse(first,
               {"type": "content_block_start", "index": 0, "content_block": {
                   "type": "fallback", "from": {"model": MODEL}, "to": {"model": served},
                   "trigger": {"type": "refusal", "category": category}}},
               {"type": "content_block_stop", "index": 0},
               {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"input_tokens": 1000, "output_tokens": 100, "iterations": [
                    {"type": "message", "model": MODEL, "input_tokens": 2000, "output_tokens": declined_out, **it},
                    {"type": "fallback_message", "model": served, "input_tokens": 1000, "output_tokens": 100, **it}]}},
               {"type": "message_stop"})


@pytest.mark.parametrize("category, out, declined", [
    ("cyber", 0, 0), (None, 0, 0), ("bio", 0, 2000 * 4 / 1e6), ("cyber", 50, (2000 * 4 + 50 * 20) / 1e6)])
def test_each_attempt_is_priced_at_its_own_model(category, out, declined):
    msg = send_message(client(_fallback_answer(category, out)),
                       {"model": MODEL, "max_tokens": 10, "messages": []}, fallback=True)
    assert message_cost(msg, MODEL) == pytest.approx((1000 * 5 + 100 * 25) / 1e6 + declined)


def test_refusal_without_output_is_billed_only_for_some_categories():
    from types import SimpleNamespace as NS

    def refusal(category):
        return NS(model=MODEL, stop_reason="refusal", stop_details=NS(category=category), content=[],
                  usage=NS(input_tokens=1000, output_tokens=0))
    assert message_cost(refusal("cyber"), MODEL) == 0
    assert message_cost(refusal("bio"), MODEL) == pytest.approx(0.004)


def test_price_of_dated_and_unknown_models():
    assert price_of("claude-opus-5-20990101") == (5.0, 25.0) and price_of(MODEL) == (4.0, 20.0)
    assert price_of("claude-new", "claude-sonnet-5-5") == (2.0, 10.0)


# ---------------------------------------------------------------- Downloader-Translator와 비교해 고친 것
def test_403_permission_stops_instead_of_failing_each_card():
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx2.Response(403, request=req, json={"type": "error", "error": {
        "type": "permission_error", "message": "Your API key does not have permission to use the specified resource."}})
    err = anthropic.PermissionDeniedError("denied", response=resp, body=resp.json())
    with pytest.raises(NotAvailable, match="403"):
        classify_error(err)


def test_batch_errored_invalid_request_is_read_from_inner_error():
    from anthropic.types.messages import MessageBatchErroredResult

    from app.extract import _batch_error_type

    r = MessageBatchErroredResult.model_validate({"type": "errored", "error": {
        "type": "error", "error": {"type": "invalid_request_error", "message": "bad"}}})
    assert _batch_error_type(r) == "invalid_request_error"


@pytest.mark.parametrize("text, why", [
    ("Gemini 하루 한도에 닿았습니다. 태평양 시간 자정(약 20시간 뒤)에 다시 채워집니다.", "Gemini 하루 한도"),
    ("Gemini 분당 한도에 닿았습니다. 잠시 뒤 다시 하세요: x", "Gemini 분당 한도"),
    ("Gemini API 키를 쓸 수 없습니다 (403): x", "Gemini API 키"),
    ("Gemini 선불 잔액이 없거나 지출 한도에 닿았습니다 (429): x", "Gemini 선불 잔액"),
    ("이 Gemini 키(프로젝트)에는 이 모델의 한도가 없습니다", "이 모델을 쓸 수 없습니다"),
    ("Gemini가 300초 안에 답하지 않았습니다. 잠시 뒤 다시 하세요", "Gemini가 너무 오래"),
    ("Traceback\napp.extract_cc.NotAvailable: Gemini를 쓸 수 없습니다: User location is not supported", "지역"),
    ("Gemini 오류 (400): API key x", "Gemini가 요청을"),
    ("로컬 서버가 300초 안에 답하지 않았습니다: http://localhost. 더 작은 모델을 쓰거나", "로컬 서버가"),
    ("NotAvailable: 로컬 서버에 연결할 수 없습니다: http://localhost", "로컬 서버에 연결"),
])
def test_gemini_errors_are_not_explained_as_claude(text, why):
    """Gemini 하루 한도가 ‘Claude 사용 한도’ 창으로 보였다 (2026-12-23)."""
    from app.qt.dialogs import explain_error

    got = explain_error(text)
    assert got and why in got[0] and "Claude" not in got[0] + got[1]

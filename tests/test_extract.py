"""글자 추출(app.extract): 가짜 client로 이어 하기·일시 정지·일괄 처리를 확인한다 (API 호출·비용 없음)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

from app import service
from app.extract import ExtractState, evaluate, extract_dir, load_extracted, verification_label
from tests.test_service import make_project


def _resp(status: int, headers=None):
    return httpx2.Response(status, headers=headers or {},
                           request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))


def _msg(page: int, text: str = "HELLO", uncertain=False):
    body = json.dumps({"regions": [{"name": "이름", "text": text, "uncertain": uncertain, "note": ""}]})
    return NS(content=[NS(type="text", text=body)], stop_reason="end_turn", model="claude-opus-5-5",
              usage=NS(input_tokens=2000, output_tokens=600, cache_creation_input_tokens=0, cache_read_input_tokens=0))


class FakeClient:
    """messages 요청을 순서대로 처리한다. fail_at: {호출 번호: 던질 예외}."""

    def __init__(self, fail_at=None):
        self.calls = []
        self.fail_at = fail_at or {}
        self.batch_store = {}
        outer = self

        class _Beta:
            class messages:  # noqa: N801
                @staticmethod
                def create(**kw):
                    n = len(outer.calls)
                    outer.calls.append(kw)
                    if n in outer.fail_at:
                        raise outer.fail_at[n]
                    page = int(kw["messages"][0]["content"][0]["text"].split("page ")[1].split(".")[0])
                    return _msg(page)

        class _Batches:
            @staticmethod
            def create(requests):
                bid = f"msgbatch_{len(outer.batch_store) + 1}"
                outer.batch_store[bid] = {"requests": requests, "status": "in_progress"}
                return NS(id=bid, processing_status="in_progress")

            @staticmethod
            def retrieve(bid):
                return NS(id=bid, processing_status=outer.batch_store[bid]["status"])

            @staticmethod
            def results(bid):
                for r in outer.batch_store[bid]["requests"]:
                    pno = int(r["custom_id"].split("-")[1])
                    if pno == 2 and outer.batch_store[bid].get("expire_page_2"):
                        yield NS(custom_id=r["custom_id"], result=NS(type="expired"))
                    else:
                        yield NS(custom_id=r["custom_id"], result=NS(type="succeeded", message=_msg(pno)))

        self.beta = _Beta()
        self.messages = NS(batches=_Batches(), create=_Beta.messages.create)


def test_rate_limit_pauses_and_rerun_resumes_without_rereading(tmp_path):
    proj = make_project(tmp_path, pages=3)
    rl = anthropic.RateLimitError("rate limited", response=_resp(429, {"retry-after": "30"}), body=None)
    c1 = FakeClient(fail_at={1: rl})
    r = service.extract(proj, client=c1, model="opus", engine="api")
    assert r.state == "paused" and "429" in r.reason and r.retry_after
    assert r.done_pages == [1] and r.remaining_pages == [2, 3]
    assert ExtractState.load(extract_dir(proj) / "state.json").status == "paused"

    c2 = FakeClient()
    r = service.extract(proj, client=c2, model="opus", engine="api")
    assert r.state == "done" and r.done_pages == [1, 2, 3]
    assert len(c2.calls) == 2  # 1쪽은 다시 읽지 않는다
    # 요청 모양: Opus 5.5 + 구조화 출력 + 거절 시 대체 모델
    kw = c2.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert any(b["type"] == "image" for b in kw["messages"][0]["content"])
    assert load_extracted(proj)[2]["이름"]["source"] == "HELLO"
    assert r.spent_usd == pytest.approx(3 * (2000 * 4 + 600 * 20) / 1e6)


def test_credit_exhausted_pauses(tmp_path):
    proj = make_project(tmp_path, pages=2)
    err = anthropic.BadRequestError("Your credit balance is too low to access the Anthropic API.",
                                    response=_resp(400), body=None)
    r = service.extract(proj, client=FakeClient(fail_at={0: err}))
    assert r.state == "paused" and "크레딧" in r.reason and r.done_pages == []


def test_bad_request_for_one_card_marks_it_failed_and_continues(tmp_path):
    proj = make_project(tmp_path, pages=2)
    err = anthropic.BadRequestError("image too large", response=_resp(400), body=None)
    r = service.extract(proj, client=FakeClient(fail_at={0: err}))
    assert r.state == "done" and r.done_pages == [2] and 1 in r.failed
    r = service.extract(proj, client=FakeClient(), retry_failed=True)
    assert r.done_pages == [1, 2] and not r.failed


def test_budget_pauses_and_can_continue_with_bigger_budget(tmp_path):
    proj = make_project(tmp_path, pages=3)
    r = service.extract(proj, client=FakeClient(), budget_usd=0.03)  # 1장 ≈ $0.02
    assert r.state == "paused" and "예산" in r.reason and r.done_pages == [1, 2]
    r = service.extract(proj, client=FakeClient(), budget_usd=1.0)
    assert r.state == "done" and r.done_pages == [1, 2, 3]


def test_batch_mode_survives_restart_and_resubmits_expired(tmp_path):
    proj = make_project(tmp_path, pages=3)
    client = FakeClient()
    r = service.extract(proj, client=client, batch=True, engine="api")
    assert r.state == "waiting_batch" and r.batch_id == "msgbatch_1" and r.done_pages == []
    # 앱을 껐다 켬 = 새 호출. 아직 처리 중이면 다시 보내지 않는다
    r = service.extract(proj, client=client, batch=True, engine="api")
    assert r.state == "waiting_batch" and len(client.batch_store) == 1
    # 끝남. 2쪽은 만료 -> 받아 온 뒤 2쪽만 새 작업으로
    client.batch_store["msgbatch_1"].update(status="ended", expire_page_2=True)
    r = service.extract(proj, client=client, batch=True, engine="api")
    assert r.done_pages == [1, 3] and r.state == "waiting_batch" and r.batch_id == "msgbatch_2"
    assert [q["custom_id"] for q in client.batch_store["msgbatch_2"]["requests"]] == ["page-2"]
    assert "fallbacks" not in client.batch_store["msgbatch_2"]["requests"][0]["params"]  # 일괄 처리는 지원 안 함
    client.batch_store["msgbatch_2"]["status"] = "ended"
    r = service.extract(proj, client=client, batch=True, engine="api")
    assert r.state == "done" and r.done_pages == [1, 2, 3]
    # 일괄 처리 가격은 절반
    rec = json.loads((extract_dir(proj) / "pages" / "page-001.json").read_text(encoding="utf-8"))
    assert rec["batch"] and rec["cost_usd"] == pytest.approx((2000 * 4 + 600 * 20) / 1e6 / 2)


def test_missing_credentials_is_blocked_not_a_crash(tmp_path, monkeypatch):
    proj = make_project(tmp_path, pages=1)

    def boom():
        raise anthropic.AnthropicError("no API key")

    monkeypatch.setattr("app.extract.make_client", boom)
    r = service.extract(proj, engine="api")
    assert r.state == "blocked" and "API" in r.reason


def test_excel_uses_extracted_source_and_flags_uncertain(tmp_path):
    from openpyxl import load_workbook

    proj = make_project(tmp_path, pages=1)
    client = FakeClient()
    client.beta.messages.create = lambda **kw: _msg(1, "HELL0", uncertain=True)
    service.extract(proj, client=client)
    x = service.export_excel(proj)
    ws = load_workbook(x)["번역"]
    head = [c.value for c in ws[1]]
    row = [c.value for c in ws[2]]
    assert row[head.index("원문")] == "HELL0" and "확인 필요" in row[head.index("상태")]


def test_evaluate_ignores_width_and_spaces():
    ev = evaluate({1: {"본문": {"source": "ＡＢ　ｃ！\n", "uncertain": False}}},
                  {1: {"본문": {"source": "AB c!"}}})
    assert ev["exact_rate"] == 1.0


@pytest.mark.parametrize("name,model_id,fallback,price", [
    ("opus", "claude-opus-5-5", True, (4.0, 20.0)),
    ("sonnet", "claude-sonnet-5-5", True, (2.0, 10.0)),
    ("haiku", "claude-haiku-5-5", False, (0.10, 0.50)),
])
def test_model_option_sets_model_fallback_and_price(tmp_path, name, model_id, fallback, price):
    proj = make_project(tmp_path, pages=1)
    client = FakeClient()

    def create(**kw):  # 응답 모델도 요청 모델로
        client.calls.append(kw)
        m = _msg(1)
        m.model = kw["model"]
        return m

    client.beta.messages.create = create
    client.messages.create = create
    r = service.extract(proj, client=client, model=name)
    assert r.state == "done" and r.model == model_id
    kw = client.calls[0]
    assert kw["model"] == model_id
    assert ("fallbacks" in kw) == fallback  # Haiku는 서버 대체 모델이 없다
    assert r.spent_usd == pytest.approx((2000 * price[0] + 600 * price[1]) / 1e6, abs=1e-4)


def test_test_mode_keeps_models_apart_and_eval_reads_each(tmp_path):
    proj = make_project(tmp_path, pages=2)
    out = tmp_path / "runs"
    r1 = service.extract(proj, client=FakeClient(), model="haiku", test=True, out_root=out)
    r2 = service.extract(proj, client=FakeClient(), model="opus", test=True, out_root=out)
    assert r1.output_dir != r2.output_dir and r1.output_dir.name == "extract-proj-haiku"
    assert not (proj / "extract").exists()  # 프로젝트 결과는 건드리지 않는다
    ev = service.evaluate_extract(proj, r1.output_dir)
    assert ev["cells"] == 2 and ev["exact_rate"] == 1.0  # 샘플 원문 HELLO와 같다
    # 다시 부르면 이어 간다 (이미 읽은 쪽은 건너뜀)
    c = FakeClient()
    service.extract(proj, client=c, model="haiku", test=True, out_root=out)
    assert c.calls == []


def test_unknown_model_is_blocked(tmp_path):
    proj = make_project(tmp_path, pages=1)
    assert service.extract(proj, client=FakeClient(), model="gpt").state == "blocked"



# ---------------------------------------------------------------- Claude Code 엔진 (가짜 실행기)
from app.extract_cc import ClaudeCodeClient  # noqa: E402


def _cc_ok(text="HELLO"):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.0123,
                       "modelUsage": {"claude-opus-5-5": {}}, "usage": {"input_tokens": 5},
                       "structured_output": {"regions": [{"name": "이름", "text": text, "uncertain": False,
                                                          "note": ""}]}})


class FakeRunner:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, args, cwd, timeout, input_text=None):
        self.calls.append((args, Path(cwd)))
        self.inputs = getattr(self, "inputs", []) + [input_text]
        return self.outputs.pop(0)


def test_claude_code_engine_reads_with_crops_and_schema(tmp_path):
    proj = make_project(tmp_path, pages=2)
    run = FakeRunner([(0, _cc_ok(), ""), (0, _cc_ok(), "")])
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and r.engine == "claude-code" and r.done_pages == [1, 2]
    assert r.model == "claude-sonnet-5-5"  # 기본 모델
    assert r.spent_usd == 0 and r.equiv_usd == pytest.approx(0.0246)
    args, cwd = run.calls[0]
    assert args[:2] == ["claude", "-p"] and "--bare" not in args
    assert args[args.index("--model") + 1] == "sonnet"
    assert all(json.loads(a[a.index("--settings") + 1]) == {"disableAllHooks": True} for a, _ in run.calls)
    assert all("--strict-mcp-config" in a for a, _ in run.calls)  # 사용자의 MCP 커넥터를 싣지 않는다 (입력의 94%였다)
    assert args[args.index("--tools") + 1] == "Read"
    assert json.loads(args[args.index("--json-schema") + 1])["required"] == ["regions"]
    assert (cwd / "region01.png").exists()  # 영역 이미지를 파일로 만들어 읽게 한다
    rec = json.loads((extract_dir(proj) / "pages" / "page-001.json").read_text(encoding="utf-8"))
    assert rec["engine"] == "claude-code" and rec["cost_usd"] == 0


def test_claude_code_usage_limit_pauses_then_resumes(tmp_path):
    proj = make_project(tmp_path, pages=3)
    limit = json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                        "result": "Claude AI usage limit reached|4102444800"})
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([(0, _cc_ok(), ""),
                                                                                      (1, limit, "")])))
    assert r.state == "paused" and "한도" in r.reason and r.retry_after and r.done_pages == [1]
    run = FakeRunner([(0, _cc_ok(), ""), (0, _cc_ok(), "")])
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and r.done_pages == [1, 2, 3] and len(run.calls) == 2


def test_claude_code_not_logged_in_is_blocked(tmp_path):
    proj = make_project(tmp_path, pages=1)
    run = FakeRunner([(1, "", "Not logged in · Please run /login")])
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "blocked" and "로그인" in r.reason


def test_claude_code_bad_output_fails_only_that_card(tmp_path):
    proj = make_project(tmp_path, pages=2)
    run = FakeRunner([(0, "not json", ""), (0, _cc_ok(), "")])
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and r.done_pages == [2] and 1 in r.failed


def test_batch_needs_api_engine(tmp_path):
    proj = make_project(tmp_path, pages=1)
    r = service.extract(proj, batch=True)
    assert r.state == "blocked" and "api" in r.reason


def test_reset_time_parsing():
    import time as _t

    from app.extract_cc import _reset_seconds

    now = _t.mktime((2026, 11, 4, 12, 3, 0, 0, 0, -1))
    s = _reset_seconds("You've hit your 5-hour limit · resets 1:10pm (Asia/Seoul)", now)
    assert s == pytest.approx(67 * 60 + 60)
    assert _reset_seconds("limit · resets 11am", now) == pytest.approx((23 * 60 - 3) * 60 + 60)  # 다음 날
    assert _reset_seconds("Claude AI usage limit reached|4102444800", now) > 0
    assert _reset_seconds("no time here", now) is None


# ---------------------------------------------------------------- 두 번 확인 (기본 모드)
def _cc_reply(model, text, uncertain):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.01,
                       "modelUsage": {model: {}}, "usage": {},
                       "structured_output": {"regions": [{"name": "이름", "text": text, "uncertain": uncertain,
                                                          "note": "흐림" if uncertain else ""}]}})


def test_double_check_rereads_only_uncertain_cells_with_opus(tmp_path):
    proj = make_project(tmp_path, pages=3)
    run = FakeRunner([
        (0, _cc_reply("claude-sonnet-5-5", "HELLO", False), ""),   # 1쪽: 확실 -> 다시 안 읽음
        (0, _cc_reply("claude-sonnet-5-5", "HELL0", True), ""),    # 2쪽: 불확실
        (0, _cc_reply("claude-sonnet-5-5", "HELIO", True), ""),    # 3쪽: 불확실
        (0, _cc_reply("claude-opus-5-5", "ＨＥＬＬ0", False), ""),  # 2쪽 Opus: 같게 읽음 (전각 무시)
        (0, _cc_reply("claude-opus-5-5", "HELLO", False), ""),     # 3쪽 Opus: 다르게 읽음
    ])
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and r.mode == "double-check" and r.model == "claude-sonnet-5-5"
    models = [a[a.index("--model") + 1] for a, _ in run.calls]
    assert models == ["sonnet", "sonnet", "sonnet", "opus", "opus"]
    assert (r.recheck_cells, r.recheck_agreed, r.recheck_disagreed) == (2, 1, 1)
    got = load_extracted(proj)
    assert got[2]["이름"]["uncertain"] is False and got[2]["이름"]["source"] == "HELL0"
    assert got[3]["이름"]["uncertain"] is True and got[3]["이름"]["source"] == "HELLO"  # Opus 쪽을 원문으로
    assert "HELIO" in got[3]["이름"]["note"] and len(got[3]["이름"]["readings"]) == 2
    # 다시 불러도 이미 확인한 칸은 다시 읽지 않는다
    run2 = FakeRunner([])
    assert service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run2)).state == "done"
    assert run2.calls == []


def test_double_check_pause_during_recheck_resumes(tmp_path):
    proj = make_project(tmp_path, pages=2)
    limit = json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                        "result": "You've hit your 5-hour limit · resets 1:10pm (Asia/Seoul)"})
    run = FakeRunner([(0, _cc_reply("claude-sonnet-5-5", "X", True), ""),
                      (0, _cc_reply("claude-sonnet-5-5", "Y", True), ""),
                      (0, _cc_reply("claude-opus-5-5", "X", False), ""),
                      (1, limit, "")])
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "paused" and "두 번째 확인" in r.reason and r.retry_after
    run2 = FakeRunner([(0, _cc_reply("claude-opus-5-5", "Y", False), "")])  # 2쪽만 남음
    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=run2))
    assert r.state == "done" and len(run2.calls) == 1
    assert all(not v["이름"]["uncertain"] for v in load_extracted(proj).values())


def test_opus_mode_reads_once_with_opus(tmp_path):
    proj = make_project(tmp_path, pages=1)
    run = FakeRunner([(0, _cc_reply("claude-opus-5-5", "HELLO", True), "")])
    r = service.extract(proj, mode="opus", client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.state == "done" and r.model == "claude-opus-5-5" and len(run.calls) == 1 and r.recheck_cells == 0


def test_unknown_mode_is_blocked(tmp_path):
    proj = make_project(tmp_path, pages=1)
    assert service.extract(proj, mode="haiku", client=ClaudeCodeClient(exe="claude", runner=FakeRunner([]))).state == "blocked"


def test_excel_shows_how_each_source_was_verified(tmp_path):
    from openpyxl import load_workbook

    proj = make_project(tmp_path, pages=4)
    run = FakeRunner([
        (0, _cc_reply("claude-sonnet-5-5", "HELLO", False), ""),   # 1쪽: Sonnet 1회
        (0, _cc_reply("claude-sonnet-5-5", "HELL0", True), ""),    # 2쪽: 두 번 확인 (같음)
        (0, _cc_reply("claude-sonnet-5-5", "HELIO", True), ""),    # 3쪽: 결론 못 냄 (다름)
        (0, _cc_reply("claude-opus-5-5", "HELL0", False), ""),
        (0, _cc_reply("claude-opus-5-5", "HELLO", False), ""),
    ])
    service.extract(proj, pages="1-3", client=ClaudeCodeClient(exe="claude", runner=run))
    x = service.export_excel(proj)  # 4쪽은 추출 안 함 -> 손 입력
    ws = load_workbook(x)["번역"]
    head = [c.value for c in ws[1]]
    col = head.index("원문 확인")
    assert head[col - 1] == "원문"
    got = [ws.cell(r, col + 1).value for r in range(2, 6)]
    assert got == ["Sonnet 1회", "두 번 확인", "결론 못 냄", "손 입력"]
    note = ws.cell(4, head.index("원문") + 1).comment.text
    assert "Sonnet: HELIO" in note and "Opus: HELLO" in note
    # 새 열이 있어도 가져오기는 그대로 된다
    from app.excel_io import import_translation
    from app.project import load_project

    res = import_translation(load_project(proj), x)
    assert not res.blocking and res.rows == 4


# ---------------------------------------------------------------- ① 동시 요청
class SlowClient(FakeClient):
    """요청마다 delay초 걸리고, 동시에 몇 개가 진행 중이었는지 센다."""

    def __init__(self, delay=0.15, fail_pages=None):
        super().__init__()
        import threading

        self.lock, self.now, self.peak, self.delay = threading.Lock(), 0, 0, delay
        self.fail_pages = fail_pages or {}
        outer, base_create = self, self.beta.messages.create

        def create(**kw):
            import time as _t

            page = int(kw["messages"][0]["content"][0]["text"].split("page ")[1].split(".")[0])
            with outer.lock:
                outer.now += 1
                outer.peak = max(outer.peak, outer.now)
            try:
                if page in outer.fail_pages:  # 실패는 바로 (함께 보낸 다른 카드는 아직 진행 중)
                    outer.calls.append(kw)
                    raise outer.fail_pages[page]
                _t.sleep(outer.delay)
                return base_create(**kw)
            finally:
                with outer.lock:
                    outer.now -= 1

        self.beta = NS(messages=NS(create=create))
        self.messages = NS(batches=self.messages.batches, create=create)


def test_api_extract_sends_requests_concurrently(tmp_path, monkeypatch):
    import time as _t

    monkeypatch.setenv("CARDTRANSLATER_EXTRACT_WORKERS", "4")
    proj = make_project(tmp_path, pages=8)
    c = SlowClient(delay=0.3)
    t0 = _t.perf_counter()
    r = service.extract(proj, client=c, model="opus", engine="api", mode="opus")
    took = _t.perf_counter() - t0
    assert r.state == "done" and r.done_pages == list(range(1, 9)) and not r.failed
    assert c.peak == 4 and len(c.calls) == 8
    assert took < 8 * 0.3 * 0.6  # 차례로 하면 2.4초 이상
    assert r.spent_usd == pytest.approx(8 * (2000 * 4 + 600 * 20) / 1e6)
    ex = load_extracted(proj)
    assert sorted(ex) == list(range(1, 9)) and all(ex[p]["이름"]["source"] == "HELLO" for p in ex)


def test_concurrent_rate_limit_keeps_finished_cards_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_EXTRACT_WORKERS", "3")
    proj = make_project(tmp_path, pages=8)
    rl = anthropic.RateLimitError("rate limited", response=_resp(429, {"retry-after": "30"}), body=None)
    c = SlowClient(delay=0.5, fail_pages={2: rl})
    r = service.extract(proj, client=c, model="opus", engine="api", mode="opus")
    assert r.state == "paused" and "429" in r.reason
    # 함께 보낸 1·3쪽은 받아 저장하고, 멈춘 뒤로는 새로 보내지 않는다
    assert r.done_pages == [1, 3] and r.remaining_pages == [2, 4, 5, 6, 7, 8] and len(c.calls) == 3
    r = service.extract(proj, client=SlowClient(delay=0.01), model="opus", engine="api", mode="opus")
    assert r.state == "done" and r.done_pages == list(range(1, 9))


def test_concurrent_cancel_stops_without_waiting(tmp_path, monkeypatch):
    import time as _t

    monkeypatch.setenv("CARDTRANSLATER_EXTRACT_WORKERS", "4")
    proj = make_project(tmp_path, pages=8)
    tok = service.CancelToken()

    def progress(ev):
        if ev.done >= 2:
            tok.cancel()

    t0 = _t.perf_counter()
    with pytest.raises(service.Cancelled):
        service.extract(proj, client=SlowClient(delay=1.0), model="opus", engine="api", mode="opus",
                        progress=progress, cancel=tok)
    assert _t.perf_counter() - t0 < 0.9  # 보낸 요청(1초)을 기다리지 않는다
    st = json.loads((extract_dir(proj) / "state.json").read_text(encoding="utf-8"))
    assert st["status"] == "paused" and st["reason"] == "취소함"  # 고장(‘예상하지 못한 오류’)이 아니다


def test_claude_code_engine_reads_two_cards_at_once(tmp_path, monkeypatch):
    import threading
    import time as _t

    monkeypatch.setenv("CARDTRANSLATER_EXTRACT_WORKERS", "")  # 기본값 (Claude Code는 2)
    proj = make_project(tmp_path, pages=5)
    lock, state = threading.Lock(), {"now": 0, "peak": 0, "main": 0}
    main = threading.get_ident()

    def runner(args, cwd, timeout, input_text=None):
        assert (Path(cwd) / "region01.png").exists()  # 영역 이미지는 보내기 전에(주 스레드에서) 만든다
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
            state["main"] += threading.get_ident() == main
        _t.sleep(0.15)
        with lock:
            state["now"] -= 1
        return 0, _cc_ok(), ""

    r = service.extract(proj, client=ClaudeCodeClient(exe="claude", runner=runner), mode="opus")
    assert r.state == "done" and r.done_pages == [1, 2, 3, 4, 5]
    assert state["peak"] == 2 and state["main"] == 0


# ---------------------------------------------------------------- 닮은 한자로 잘못 읽은 것
def test_suspicious_readings_finds_lookalike_kanji_only():
    from app.extract import look_alike, suspicious_readings

    assert look_alike("復", "後") and look_alike("未", "末")
    assert not look_alike("始", "拓") and not look_alike("札", "番")
    cells = {(1, "본문"): "森が20回復する。", (2, "본문"): "森が10回復。", (3, "본문"): "回復する",
             (4, "본문"): "森が20回後、", (5, "본문"): "山札を引く", (6, "본문"): "手札", (7, "본문"): "手札",
             (8, "본문"): "手札"}
    got = suspicious_readings(cells)
    assert got == {(4, "본문"): [("回後", "回復", 3)]}  # 山札/手札는 札이 같고 山·手는 닮지 않았다


def test_flag_lookalikes_marks_uncertain_once_and_reopens_recheck(tmp_path):
    from app.extract import flag_lookalikes

    d = tmp_path / "pages"
    d.mkdir()
    texts = {1: "回復する", 2: "回復", 3: "回復した", 4: "20回後"}
    for p, t in texts.items():
        rec = {"page": p, "model": "m", "regions": {"본문": {"source": t, "uncertain": False, "note": ""}}}
        if p == 4:
            rec["recheck"] = {"model": "opus", "regions": []}
        (d / f"page-{p:03d}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    assert flag_lookalikes(tmp_path) == 1
    rec = json.loads((d / "page-004.json").read_text(encoding="utf-8"))
    r = rec["regions"]["본문"]
    assert r["uncertain"] and "回復" in r["note"] and r["lookalike"][0]["likely"] == "回復"
    assert rec["recheck"] and rec["recheck_pending"] == ["본문"]  # 다시 읽은 기록은 두고 이 칸만 다시 읽게
    assert flag_lookalikes(tmp_path) == 0  # 한 칸은 한 번만


def test_double_check_rereads_lookalike_cell(tmp_path, monkeypatch):
    """1차가 닮은 한자로 잘못 읽어도(확실하다고 해도) 두 번째 모델이 다시 읽는다."""
    proj = make_project(tmp_path, pages=4)
    texts = {1: "回復する", 2: "回復", 3: "回復した", 4: "20回後"}

    class C(FakeClient):
        pass

    c = C()
    calls = []

    def create(**kw):
        calls.append(kw["model"])
        page = int(kw["messages"][0]["content"][0]["text"].split("page ")[1].split(".")[0])
        text = "20回復" if kw["model"] == "claude-opus-5-5" else texts[page]
        return _msg(page, text)

    c.beta = NS(messages=NS(create=create))
    c.messages = NS(batches=c.messages.batches, create=create)
    r = service.extract(proj, client=c, engine="api")  # 기본: double-check (Sonnet 다음 Opus)
    assert r.state == "done" and r.lookalike_cells == 1 and r.recheck_cells == 1
    assert calls.count("claude-opus-5-5") == 1  # 의심 칸이 있는 4쪽만
    reg = load_extracted(proj)[4]["이름"]
    assert reg["source"] == "20回復" and reg["uncertain"]  # 두 모델이 다르게 읽음: 확인 필요로 남고 Opus 결과


# ---------------------------------------------------------------- 다른 카드에 모두 있는 라벨 줄이 빠진 칸
def test_missing_labels_needs_a_short_first_line_shared_by_almost_all_cards():
    from app.extract import missing_labels

    label = "プレイ時効果"
    cells = {(p, "본문"): f"{label}\n[[?]]を{p}枚得る" for p in range(1, 10)}
    cells[(2, "본문")] = f"<c1>{label}</c1>\n[[?]]"  # 서식 태그만 다르면 라벨이 있는 것
    cells[(10, "본문")] = "[[?]]\nコインを得る"
    cells[(11, "본문")] = ""  # 글이 없는 칸은 보지 않는다
    cells.update({(p, "제목"): f"名前{p}" for p in range(1, 11)})
    assert missing_labels(cells) == {(10, "본문"): (label, 9)}
    few = {k: v for k, v in cells.items() if k[0] in (1, 2, 3, 4, 10)}
    assert missing_labels(few) == {}  # 카드가 적으면 우연일 수 있다
    half = {(p, "본문"): (f"{label}\n글" if p <= 6 else "글만") for p in range(1, 11)}
    assert missing_labels(half) == {}  # 라벨이 원래 없는 카드가 많은 영역
    icons = {(p, "본문"): ("[[?]]\n글" if p < 10 else "글만") for p in range(1, 11)}
    assert missing_labels(icons) == {}
    kinds = {(p, "종류"): ("unit" if p < 10 else "event") for p in range(1, 11)}
    assert missing_labels(kinds) == {}  # 한 줄짜리 영역은 첫 줄이 값 자체
    inside = {(p, "본문"): ("効果\n글" if p < 10 else "この効果は続く\n글") for p in range(1, 11)}
    assert missing_labels(inside) == {(10, "본문"): ("効果", 9)}  # 본문 속 같은 낱말은 라벨이 아니다


def test_flag_missing_labels_leaves_cells_a_person_checked(tmp_path):
    from app.extract import flag_missing_labels

    d = tmp_path / "pages"
    d.mkdir()

    def put(p, source, **extra):
        rec = {"page": p, "model": "m", "regions": {"본문": {"source": source, "uncertain": False, "note": "", **extra}}}
        (d / f"page-{p:03d}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    for p in [*range(1, 13), *range(20, 40)]:
        put(p, "効果\n本文")
    put(13, "本文だけ")
    put(14, "本文だけ", checked_by="user")
    put(15, "本文だけ", edited_by="user")
    put(16, "[[coin]]\n本文だけ", icon_removed=0)  # 아이콘 확정
    put(17, "本文だけ", keep_paragraphs={"lines": [0], "n": 1})
    put(18, "本文だけ", readings=[{"model": "a", "source": "本文だけ"}, {"model": "b", "source": "本文だけ"}])
    put(19, "[[coin]]\n本文だけ")  # 다른 흔적 없이 아이콘 이름만 정해진 칸
    assert flag_missing_labels(tmp_path) == 1
    r = json.loads((d / "page-013.json").read_text(encoding="utf-8"))["regions"]["본문"]
    assert r["uncertain"] and "効果" in r["note"]
    for p in range(14, 20):
        assert not json.loads((d / f"page-{p:03d}.json").read_text(encoding="utf-8"))["regions"]["본문"]["uncertain"]
    assert flag_missing_labels(tmp_path) == 0  # 한 칸은 한 번만


def test_double_check_rereads_cell_that_lost_its_label(tmp_path):
    """1차가 라벨 줄을 빠뜨리고 확실하다고 해도 두 번째 모델이 그 칸만 다시 읽어 라벨이 원문에 들어간다."""
    proj = make_project(tmp_path, pages=6)
    calls = []
    c = FakeClient()

    def create(**kw):
        calls.append(kw["model"])
        page = int(kw["messages"][0]["content"][0]["text"].split("page ")[1].split(".")[0])
        full = f"効果\n本文{page}"
        return _msg(page, full if page != 6 or kw["model"] == "claude-opus-5-5" else f"本文{page}")

    c.beta = NS(messages=NS(create=create))
    c.messages = NS(batches=c.messages.batches, create=create)
    r = service.extract(proj, client=c, engine="api")
    assert r.state == "done" and r.missing_label_cells == 1 and r.recheck_cells == 1
    assert calls.count("claude-opus-5-5") == 1
    reg = load_extracted(proj)[6]["이름"]
    assert reg["source"] == "効果\n本文6" and reg["uncertain"]


def test_extract_again_keeps_icons_a_person_confirmed(tmp_path):
    """아이콘을 확정한 뒤 추출을 다시 눌러도 라벨·닮은 한자 검사가 그 칸을 다시 읽게 하지 않는다 (확정한 이름이 사라진다)."""
    from app.extract import page_file

    proj = make_project(tmp_path, pages=8)
    texts = {1: "効果\n回復する", 2: "効果\n回復", 3: "効果\n回復した", 7: "[[?]]\nを得る", 8: "効果\n[[?]] 20回後"}
    calls = []
    c = FakeClient()

    def create(**kw):
        calls.append(kw["model"])
        page = int(kw["messages"][0]["content"][0]["text"].split("page ")[1].split(".")[0])
        return _msg(page, texts.get(page, f"効果\n本文{page}"))

    c.beta = NS(messages=NS(create=create))
    c.messages = NS(batches=c.messages.batches, create=create)
    assert service.extract(proj, client=c, engine="api", mode="opus").state == "done"
    base = Path(proj) / "extract"
    for p in (7, 8):  # 예전 버전에서 추출하고 확정한 상태
        f = page_file(base, p)
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec["regions"]["이름"] = {"source": texts[p].replace("[[?]]", "[[coin]]"), "uncertain": False, "note": "",
                                "icon_removed": 0}
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    calls.clear()
    r = service.extract(proj, client=c, engine="api")
    assert r.state == "done" and not calls and r.missing_label_cells == r.lookalike_cells == 0
    assert load_extracted(proj)[7]["이름"]["source"] == "[[coin]]\nを得る"


def test_recheck_rereads_only_pending_cell_on_already_rechecked_page(tmp_path):
    """이미 두 모델이 읽은 카드에 ‘닮은 한자’ 칸이 생기면 그 칸만 다시 읽는다 (다른 칸의 두 모델 기록·비용은 그대로)."""
    from app.extract import run_recheck

    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    (base / "pages").mkdir(parents=True)
    rec = {"page": 1, "model": "claude-sonnet-5-5", "recheck": {"model": "claude-opus-5-5", "regions": ["이름"]},
           "recheck_pending": ["이름"],
           "regions": {"이름": {"source": "回後", "uncertain": True, "note": ""},
                       "다른": {"source": "X", "uncertain": True, "note": "두 모델이 다르게 읽음",
                              "readings": [{"model": "a", "source": "X"}, {"model": "b", "source": "Y"}]}}}
    (base / "pages" / "page-001.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    from app.project import load_project

    c = FakeClient()
    rc = run_recheck(load_project(proj), [1], c, base=base, check_model="claude-opus-5-5")
    assert rc.checked_cells == 1 and len(c.calls) == 1
    out = json.loads((base / "pages" / "page-001.json").read_text(encoding="utf-8"))
    assert "recheck_pending" not in out and out["regions"]["다른"]["readings"][1]["source"] == "Y"
    assert run_recheck(load_project(proj), [1], FakeClient(), base=base, check_model="claude-opus-5-5").checked_cells == 0


def test_extract_logs_failed_card_with_api_detail_and_times(tmp_path, caplog):
    import logging as _logging

    caplog.set_level(_logging.INFO, logger="cardtranslater")
    proj = make_project(tmp_path, pages=2)
    err = anthropic.BadRequestError("image too large", response=_resp(400), body=None)
    r = service.extract(proj, client=FakeClient(fail_at={0: err}), engine="api", mode="opus")
    assert r.state == "done" and 1 in r.failed
    msgs = caplog.messages
    assert any("1쪽 요청 오류" in m and "BadRequestError" in m and "status=400" in m for m in msgs)
    assert any("1쪽 읽기 실패: 요청 오류" in m for m in msgs)
    t = next(m for m in msgs if m.startswith("[시간] ① 글자 추출"))
    assert "Claude 요청" in t and "카드 1장 읽음" in t and "실패 1" in t and "엔진 api" in t


def test_reread_region_appends_reading_and_keeps_source(tmp_path):
    """원문 확인 ‘이 칸 다시 읽기’: 그 칸만 다시 읽어 readings에 덧붙이고 원문은 그대로 둔다 (두 파일 모두)."""
    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    (base / "pages").mkdir(parents=True)
    rec = {"page": 1, "model": "claude-sonnet-5-5", "regions": {"이름": {"source": "HELL0", "uncertain": True, "note": ""}}}
    for f in (base / "pages" / "page-001.json", base / "page-001.json"):
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    c = FakeClient()
    r = service.reread_region(proj, 1, "이름", model="opus", client=c)
    assert r.state == "done" and r.source == "HELLO" and r.spent_usd > 0 and len(c.calls) == 1
    assert c.calls[0]["model"] == "claude-opus-5-5"
    for f in (base / "pages" / "page-001.json", base / "page-001.json"):
        cell = json.loads(f.read_text(encoding="utf-8"))["regions"]["이름"]
        assert cell["source"] == "HELL0" and cell["uncertain"]  # 원문은 사람이 저장할 때 바뀐다
        assert not cell.get("readings")  # 확인 상태(두 번 확인·결론 못 냄)를 바꾸지 않게 따로 둔다
        (again,) = cell["rereads"]
        assert again["model"] == "claude-opus-5-5" and again["source"] == "HELLO" and again["at"]
    label = verification_label(load_extracted(proj)[1]["이름"])
    assert "1회" in label and "두 번" not in label and "결론" not in label
    # 한 번 더 읽으면 덧붙기만 한다
    assert service.reread_region(proj, 1, "이름", model="sonnet", client=FakeClient()).state == "done"
    cell = load_extracted(proj)[1]["이름"]
    assert [x["model"] for x in cell["rereads"]] == ["claude-opus-5-5", "claude-sonnet-5-5"]


def test_reread_region_paused_and_blocked_states(tmp_path):
    proj = make_project(tmp_path, pages=1)
    service.extract(proj, client=FakeClient(), model="sonnet", engine="api")
    before = (extract_dir(proj) / "pages" / "page-001.json").read_text(encoding="utf-8")
    rl = anthropic.RateLimitError("rate limited", response=_resp(429, {"retry-after": "30"}), body=None)
    r = service.reread_region(proj, 1, "이름", client=FakeClient(fail_at={0: rl}))
    assert r.state == "paused" and "429" in r.reason and r.retry_after
    assert (extract_dir(proj) / "pages" / "page-001.json").read_text(encoding="utf-8") == before
    assert service.reread_region(proj, 1, "없는칸", client=FakeClient()).state == "blocked"
    assert service.reread_region(proj, 1, "이름", model="gpt", client=FakeClient()).state == "blocked"
    bad = anthropic.BadRequestError("bad", response=_resp(400), body=None)
    r = service.reread_region(proj, 1, "이름", client=FakeClient(fail_at={0: bad}))
    assert r.state == "blocked" and "다시 읽지 못했습니다" in r.reason


def test_reread_region_unread_page_returns_text_without_writing(tmp_path):
    proj = make_project(tmp_path, pages=1)
    r = service.reread_region(proj, 1, "이름", client=FakeClient())
    assert r.state == "done" and r.source == "HELLO" and not (extract_dir(proj) / "pages").exists()


def test_reread_both_kinds_shows_one_normal_and_one_precise_row(tmp_path):
    """보통·정밀을 모두 다시 읽으면 읽은 결과 표는 보통 1줄·정밀 1줄 (처음 결과를 ‘처음 읽은 결과’로 또 넣지 않는다: 10쪽)."""
    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    (base / "pages").mkdir(parents=True)
    cell = {"source": "A", "read_by": "Sonnet", "readings": [{"model": "claude-sonnet-5-5", "source": "A"},
                                                             {"model": "claude-opus-5-5", "source": "A"}],
            "rereads": [{"model": "claude-opus-5-5", "source": "B"}, {"model": "claude-sonnet-5-5", "source": "C"}]}
    rec = {"page": 1, "model": "claude-sonnet-5-5", "regions": {"이름": cell}}
    for f in (base / "pages" / "page-001.json", base / "page-001.json"):
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    (c,) = [x for x in service.extracted_cells(proj) if x["region"] == "이름"]
    assert [(x["model"], x["source"], x["reread"], x["original"]) for x in c["readings"]] == [
        ("Opus", "B", True, False), ("Sonnet", "C", True, False)]


def test_reread_only_cell_same_kind_original_row_has_neutral_name(tmp_path):
    """한 번 읽은 칸(read_by Sonnet)을 보통 읽기로 다시 읽으면 비교 줄은 ‘처음 읽은 결과’ (보통 읽기 둘이 되지 않게)."""
    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    (base / "pages").mkdir(parents=True)
    cell = {"source": "A", "read_by": "Sonnet", "rereads": [{"model": "claude-sonnet-5-5", "source": "C"}]}
    rec = {"page": 1, "model": "claude-sonnet-5-5", "regions": {"이름": cell}}
    for f in (base / "pages" / "page-001.json", base / "page-001.json"):
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    (c,) = [x for x in service.extracted_cells(proj) if x["region"] == "이름"]
    assert [(x["model"], x["original"]) for x in c["readings"]] == [("처음 읽은 결과", True), ("Sonnet", False)]

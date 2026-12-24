"""API 비용: 프로젝트마다 세기·예산에서 멈추기·예상액과 화면 표시 (네트워크·비용 없음)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app import costs, service, settings, workspace
from app.progress import Cancelled, CancelToken
from tests.test_api_errors import BLOCK, COST, Body, answer, client, delta, sse, start
from tests.test_glossary import _extracted, _pdf_and_regions

READ = json.dumps({"regions": [{"name": "이름", "text": "A", "uncertain": False, "note": ""}]})


def _project(tmp_path):
    pdf, regions = _pdf_and_regions(tmp_path)
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    workspace.add_files(info, [pdf], "g", new_group=True, regions_from=regions)
    return info, workspace.file_dirs(info)[0]


def _spent(info) -> float:
    return service.api_cost(info.dir)["spent_usd"]


# ---------------------------------------------------------------- 세기
def test_every_kind_of_request_is_counted_once(tmp_path):
    info, fd = _project(tmp_path)
    r = service.extract_project(info.dir, engine="api", client=client(answer(READ), answer("깨짐")))
    assert r.state == "done" and _spent(info) == pytest.approx(2 * COST)  # 못 쓴 답도 낸 돈이다
    service.reread_region(fd, 1, "이름", client=client(answer(READ)))
    assert _spent(info) == pytest.approx(3 * COST)
    for page in (1, 2):
        _extracted(fd, page, "勇者の剣")
    terms = answer('{"terms": [{"term": "勇者", "category": "기타", "suggested_ko": "용사", "reason": ""}]}')
    service.finish_extraction(info.dir, engine="api", accept_issues=True,  # 위에서 깨진 카드가 남아 있다
                              client=client(terms, answer('{"items": []}')))
    assert _spent(info) == pytest.approx(5 * COST)
    workspace.set_status(info, "glossary_confirmed")
    r = service.translate_project(info.dir, engine="api",
                                  client=client(answer('{"items": [{"id": "0", "ko": "용사의 검"}]}')))
    assert r.state == "done" and _spent(info) == pytest.approx(6 * COST)


def test_cancelled_request_counts_what_is_known(tmp_path):
    info, _fd = _project(tmp_path)
    tok = CancelToken()
    c = costs.attach(client(Body([*sse(start(), BLOCK, delta("가")), tok.cancel, *sse(*[delta("나")] * 9)])), info.dir)
    from app.extract import send_message
    from app.progress import cancelling

    with cancelling(tok), pytest.raises(Cancelled):
        send_message(c, {"model": "claude-opus-5-5", "max_tokens": 10, "messages": []})
    assert _spent(info) == pytest.approx((1000 * 4 + 20) / 1e6, abs=1e-6)


def test_threads_do_not_lose_each_others_cost(tmp_path):
    info, _fd = _project(tmp_path)
    c = costs.attach(NS(), info.dir)
    ts = [threading.Thread(target=lambda: [costs.add(c, 0.01) for _ in range(10)]) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert _spent(info) == pytest.approx(0.4)


def test_unwritable_or_unknown_place_never_breaks_a_request(tmp_path, monkeypatch):
    info, _fd = _project(tmp_path)
    c = costs.attach(NS(), info.dir)

    def deny(*_a, **_k):
        raise PermissionError("x")
    monkeypatch.setattr(costs, "write_json", deny)
    costs.add(c, 1.0)
    costs.add(costs.attach(NS(), tmp_path / "nowhere"), 1.0)
    costs.add(object(), 1.0)
    monkeypatch.undo()
    assert _spent(info) == 1.0  # 못 적은 몫도 센다
    costs.add(c, 0.5)
    assert json.loads((info.dir / costs.FILE).read_text(encoding="utf-8"))["spent_usd"] == 1.5


@pytest.mark.parametrize("broken", [False, True])
def test_a_bad_read_never_erases_total_or_budget(tmp_path, monkeypatch, broken):
    info, _fd = _project(tmp_path)
    c = costs.attach(NS(), info.dir)
    service.set_api_budget(info.dir, 1)
    costs.add(c, 3.0)
    if broken:
        (info.dir / costs.FILE).write_text("깨짐", encoding="utf-8")
        costs.add(c, 0.5)
    else:
        with monkeypatch.context() as m:
            m.setattr(costs, "_load", lambda _r: (_ for _ in ()).throw(PermissionError("x")))
            costs.add(c, 0.5)
            assert service.api_cost(info.dir) == {"spent_usd": 3.5, "budget_usd": 1.0}
    assert service.set_api_budget(info.dir, 2) == {"spent_usd": 3.5, "budget_usd": 2.0}


def test_dropped_answer_counts_what_is_known(tmp_path):
    import httpx2

    info, _fd = _project(tmp_path)
    r = service.extract_project(info.dir, engine="api", client=client([*sse(start()), httpx2.ReadTimeout("x")],
                                                                     [*sse(start()), httpx2.ReadTimeout("x")]))
    assert r.state == "paused" and _spent(info) >= 0.002


def test_estimate_counts_only_what_will_be_sent(tmp_path):
    from app.extract import ExtractState

    info, fd = _project(tmp_path)
    service.extract_project(info.dir, mode="opus", engine="api", client=client(
        answer(READ.replace("false", "true")), answer("깨짐")))
    assert ExtractState.load(fd / "extract" / "state.json").failed
    assert sorted(service.extract_estimate(info.dir)["files"][0]) == [False, True]  # 두 번째 확인 남음 · 실패한 쪽


# ---------------------------------------------------------------- 예산
def test_budget_stops_before_sending_and_resumes_when_raised(tmp_path):
    info, _fd = _project(tmp_path)
    service.set_api_budget(info.dir, COST)
    costs.add(costs.attach(NS(), info.dir), COST)
    c = client()
    r = service.extract_project(info.dir, engine="api", client=c)
    assert r.state == "paused" and service.is_budget_stop(r.reason) and c.prompts == []
    service.set_api_budget(info.dir, 0)
    assert service.api_cost(info.dir)["budget_usd"] is None
    assert service.extract_project(info.dir, engine="api", client=client(answer(READ), answer(READ))).state == "done"


def test_budget_also_stops_a_batch(tmp_path):
    info, fd = _project(tmp_path)
    service.set_api_budget(info.dir, COST)
    costs.add(costs.attach(NS(), info.dir), COST)
    c = client()
    r = service.extract(fd, engine="api", batch=True, client=c)
    assert r.state == "paused" and service.is_budget_stop(r.reason) and c.prompts == []


# ---------------------------------------------------------------- 예상액
def test_estimates_shrink_as_work_is_done(tmp_path):
    info, fd = _project(tmp_path)
    e = service.extract_estimate(info.dir)
    assert e["files"] == [[False, False]] and 0 < e["per_card"]["double-check"] < e["per_card"]["opus"]
    _extracted(fd, 1, "勇者の剣")
    assert service.extract_estimate(info.dir, [fd])["files"] == [[True, False]]
    t = service.translate_estimate(info.dir)
    assert 0 < t["sonnet"] < t["opus"]
    from app.translate import save_cache

    save_cache(info.dir, {"勇者の剣": {"ko": "용사의 검", "status": [], "terms_used": {}}})
    assert service.translate_estimate(info.dir, [fd]) == {"sonnet": 0, "opus": 0}


# ---------------------------------------------------------------- 화면
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _engine(name):
    s = settings.load()
    s.engine = name
    settings.save(s)


def _page(tmp_path):
    from app.qt.main import MainWindow

    info, _fd = _project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    return win, win.project, info


def test_cost_row_only_with_an_api_key(qapp, tmp_path):
    win, page, info = _page(tmp_path)
    assert page.cost_row.isHidden()
    page.steps.extract_engine = "api"  # 설정은 구독, 추출 창에서 이번만 API 키
    page.refresh()
    assert not page.cost_row.isHidden()
    page.steps.extract_engine = None
    _engine("api")
    service.set_api_budget(info.dir, 5)
    costs.add(costs.attach(NS(), info.dir), 1.234)
    page.refresh()
    assert not page.cost_row.isHidden() and "$1.23" in page.cost_label.text() and "$5.00" in page.cost_label.text()
    win.close()


def test_extract_dialog_shows_the_estimate_for_the_chosen_options(qapp):
    from app.qt.extract_dialog import ExtractDialog

    d = ExtractDialog([], None, None, "", {"files": [[True, False, False], [False]],
                                           "per_card": {"double-check": 0.1, "opus": 0.2}})
    d.engine.setCurrentIndex(d.engine.findData("claude-code"))
    assert d.cost.isHidden()
    d.engine.setCurrentIndex(d.engine.findData("api"))
    assert not d.cost.isHidden() and "$0.30" in d.cost.text() and "3장" in d.cost.text()
    d.limit_n.setValue(2)
    d.limit_on.setChecked(True)
    assert "$0.20" in d.cost.text()
    next(b for b in d.modes.buttons() if b.property("key") == "opus").setChecked(True)
    assert "$0.40" in d.cost.text()


def test_extract_dialog_shows_the_gemini_estimate(qapp):
    from app.qt.extract_dialog import ExtractDialog

    per = {"double-check": 0.1, "opus": 0.2}
    d = ExtractDialog([], None, None, "", {"files": [[False, False]], "per_card": per,
                                           "engines": {"api": per, "gemini": {"double-check": 0.01, "opus": 0.03}}})
    d.engine.setCurrentIndex(d.engine.findData("gemini"))
    assert not d.cost.isHidden() and "$0.02" in d.cost.text()
    d.engine.setCurrentIndex(d.engine.findData("api"))
    assert "$0.20" in d.cost.text()
    d.engine.setCurrentIndex(d.engine.findData("claude-code"))
    assert d.cost.isHidden()


def test_translate_dialog_follows_scope_and_mode(qapp):
    from app.qt.translate_options import TranslateOptionsDialog

    d = TranslateOptionsDialog(None, "g", ({"sonnet": 1.0, "opus": 2.0}, {"sonnet": 0.001, "opus": 0.5}))
    assert "$1.00" in d.cost.text()
    d.scope_sel.setChecked(True)
    assert "$0.01 미만" in d.cost.text()
    d.mode.setCurrentIndex(d.mode.findData("opus"))
    assert "$0.50" in d.cost.text()
    assert TranslateOptionsDialog().cost.isHidden()


def test_finished_work_tells_what_it_cost(qapp, tmp_path, monkeypatch):
    win, page, info = _page(tmp_path)
    act = page.steps
    monkeypatch.setattr(act, "_auto_open", lambda *a: False)
    act._cost_start()
    costs.add(costs.attach(NS(), info.dir), 0.25)
    act._extract_done(NS(state="done", files=[{"file": "f", "state": "done", "done": 2, "remaining": 0, "failed": 0}]),
                      (None, "opus", "api"), Path(info.dir))
    assert "이번 API 사용료 약 $0.25" in page.notice_label.text()
    act._cost_start()
    assert act._cost_note() == ""  # 쓴 것이 없으면 말하지 않는다
    win.close()


@pytest.mark.parametrize("click, new, again", [(0, 9.0, 1), (0, 0.5, 0), (0, None, 0), (1, 9.0, 0)])
def test_budget_stop_asks_and_resumes_only_with_room(qapp, tmp_path, monkeypatch, click, new, again):
    from app.qt import steps
    from app.qt.main import QInputDialog

    win, page, info = _page(tmp_path)
    service.set_api_budget(info.dir, 1)
    costs.add(costs.attach(NS(), info.dir), 1.02)
    monkeypatch.setattr(steps, "ask_choice", lambda *a, **k: click)
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: (new or 0.0, new is not None))
    ran = []
    monkeypatch.setattr(page.steps, "_run_extract", lambda *a: ran.append(a))
    r = NS(state="paused", reason="f: 프로젝트 예산 $1.00에 닿음", retry_after=None, files=[])
    page.steps._extract_done(r, ("f", "m", "api"), Path(info.dir))
    assert len(ran) == again
    win.close()


def test_glossary_step_can_be_cancelled_from_the_window(qapp, tmp_path, monkeypatch):
    """용어 후보 만들기 창에 취소가 있고, 취소하면 이어서 할 수 있다는 것과 쓴 금액을 알린다."""
    from app.qt import steps

    win, page, info = _page(tmp_path)
    seen = {}
    monkeypatch.setattr(page.steps, "_text_engine", lambda: "api")
    monkeypatch.setattr(steps.worker, "run_with_dialog", lambda _p, _t, job, *_a, **kw: seen.update(job=job, **kw))
    page.steps.finish(accept=True)
    assert seen["job"].with_progress and seen.get("cancellable", True)  # 취소가 service까지 간다
    costs.add(costs.attach(NS(), info.dir), 0.25)
    seen["on_cancelled"]()
    assert "이어서" in page.notice_label.text() and "$0.25" in page.notice_label.text()
    win.close()


# ---------------------------------------------------------------- 1.58: 예상액 보정·용어집 창·캐시 단가·추론 토큰
def test_translate_estimate_follows_what_was_really_spent(tmp_path):
    from app import translate

    (tmp_path / "translate").mkdir()
    m = "claude-sonnet-5-5"
    texts = ["勇者の剣を得る" * 3] * 12
    first = translate.estimate_usd(tmp_path, m, texts)
    assert first > 0 and translate.estimate_usd(tmp_path, m, []) == 0
    translate._add_spend(tmp_path, m, [(t, "본문", "text") for t in texts[:5]], 0.5)
    assert translate.estimate_usd(tmp_path, m, texts) == first  # 기록이 모자람
    (translate.cache_path(tmp_path).with_name(translate.SPEND_FILE)).unlink()
    translate._add_spend(tmp_path, m, [(t, "본문", "text") for t in texts], first * 3)
    assert translate.estimate_usd(tmp_path, m, texts) == pytest.approx(first * 3, rel=1e-3)
    assert translate.estimate_usd(tmp_path, "claude-opus-5-5", texts) == pytest.approx(
        translate._raw_estimate("claude-opus-5-5", 12, sum(map(len, texts)), 1))  # 다른 모델의 기록은 쓰지 않는다
    translate.cache_path(tmp_path).with_name(translate.SPEND_FILE).write_text("깨짐", encoding="utf-8")
    assert translate.estimate_usd(tmp_path, m, texts) == first


@pytest.mark.parametrize("model, rate", [("claude-opus-5-5", 0.05), ("claude-sonnet-5-5", 0.05), ("claude-opus-5", 0.1),
                                         ("claude-haiku-5-5", 0.1)])
def test_cache_read_rate(model, rate):
    from app.extract import cost_usd, price_of

    u = NS(input_tokens=0, output_tokens=0, cache_read_input_tokens=1_000_000)
    assert cost_usd(u, model) == pytest.approx(price_of(model)[0] * rate)


def test_thinking_tokens_are_logged():
    from app.eventlog import token_counts

    assert token_counts(NS(output_tokens=9, output_tokens_details=NS(thinking_tokens=4)))["tokens_think"] == 4
    assert token_counts({"output_tokens": 9})["tokens_think"] is None


@pytest.mark.parametrize("engine, shown", [("api", True), ("gemini", True), ("claude-code", False)])
def test_glossary_window_shows_translate_estimate(qapp, monkeypatch, tmp_path, engine, shown):
    from app.qt.glossary_review import GlossaryReviewDialog

    info, _fd = _project(tmp_path)
    monkeypatch.setattr(service, "translate_engine", lambda: engine)
    monkeypatch.setattr(service, "translate_estimate", lambda *_a: {"sonnet": 0.06, "opus": 0.25})
    d = GlossaryReviewDialog(info.dir, [])
    assert d.cost_label.isVisibleTo(d) is shown
    if shown:
        assert "$0.06" in d.cost_label.text()
        d.mode_combo.setCurrentIndex(1)
        assert "$0.25" in d.cost_label.text()


def test_locked_spend_file_is_not_overwritten(tmp_path, monkeypatch):
    from app import translate

    (tmp_path / "translate").mkdir()
    m, batch = "claude-sonnet-5-5", [("勇者", "본문", "text")] * 20
    translate._add_spend(tmp_path, m, batch, 1.0)
    path = translate.cache_path(tmp_path).with_name(translate.SPEND_FILE)
    before = path.read_bytes()

    def locked(*_a, **_k):
        raise PermissionError("locked")

    with monkeypatch.context() as mp:
        mp.setattr(type(path), "read_text", locked)
        translate._add_spend(tmp_path, m, batch[:1], 0.1)
        assert translate.estimate_usd(tmp_path, m, ["勇者"]) > 0
    assert path.read_bytes() == before


def test_extraction_end_tells_cells_that_were_not_rechecked(qapp, tmp_path, monkeypatch):
    """늦어서 두 번째 확인을 못 했는데 아무 말 없이 ② 원문 확인이 열렸다 (2026-12-24)."""
    from PySide6.QtWidgets import QMessageBox

    win, page, info = _page(tmp_path)
    act, shown, opened = page.steps, [], []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()))
    monkeypatch.setattr(act, "_auto_open", lambda *a: opened.append(a) or True)
    f = {"file": "f", "state": "done", "done": 3, "remaining": 0, "failed": 0, "recheck": (0, 0), "recheck_slow": 1}
    act._extract_done(NS(state="done", files=[f]), (None, "double-check", "gemini"), Path(info.dir))
    assert not opened and "하지 못한 칸이 1개" in shown[0] and "실패한 카드나" not in shown[0]
    win.close()

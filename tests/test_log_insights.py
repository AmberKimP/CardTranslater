"""로그로 최적화하기: AI 요청의 용도·빠진 사용량, 사람이 고친 기록, 창·클릭·멈춤, 단계별·버전별 질의 (1.59)."""

from __future__ import annotations

import json
import os
import time
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton, QVBoxLayout  # noqa: E402

from app import eventlog, service  # noqa: E402
from app.extract_cc import CardError, ClaudeCodeClient  # noqa: E402
from tests.test_eventlog import _write, ask, events  # noqa: E402, F401
from tests.test_extract import FakeClient, FakeRunner, make_project  # noqa: E402
from tests.test_translate import _project, _reply, _write_extract  # noqa: E402

REAL_EXEC, REAL_QUESTION = QMessageBox.exec, QMessageBox.question  # conftest가 시험마다 가짜로 바꾸기 전의 것


# ---------------------------------------------------------------- AI 요청
def test_translate_and_its_retry_are_told_apart(events, tmp_path):  # noqa: F811
    info, _fd = _project(tmp_path, ["[炎]の判定", "生命の雫"])
    run = FakeRunner([_reply(["[화염]의 판정"]), _reply(["[불꽃]의 판정"])])
    service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run))
    assert [(e["purpose"], e["cells"]) for e in events("ai.end")] == [("translate", 1), ("translate_retry", 1)]


def test_extract_requests_carry_page_and_cells(events, tmp_path):  # noqa: F811
    service.extract(make_project(tmp_path, pages=2), client=FakeClient(), engine="api", mode="opus")
    got = [(e["purpose"], e["page"], e["cells"]) for e in events("ai.end")]
    assert [g[:2] for g in got] == [("extract", 1), ("extract", 2)] and all(g[2] >= 1 for g in got)


def test_labels_do_not_leak_to_later_requests_or_other_ops(events):  # noqa: F811
    def ask_once():
        with eventlog.op("icons"), eventlog.op("ai"):
            pass
    eventlog.labelled(ask_once, purpose="fonts", cells=3)()
    ask_once()
    first, second = events("ai.start")
    assert first["purpose"] == "fonts" and "purpose" not in second
    assert all("purpose" not in e for e in events("icons.start"))


def test_failed_claude_code_request_keeps_its_usage(events, tmp_path):  # noqa: F811
    out = {"is_error": True, "subtype": "error_max_turns", "result": "x", "total_cost_usd": 0.2,
           "usage": {"input_tokens": 7, "output_tokens": 9}}
    c = ClaudeCodeClient(exe="claude", runner=lambda *a, **k: (1, json.dumps(out), ""))
    with pytest.raises(CardError):
        c.ask_json("p", {}, "claude-sonnet-5-5", "s", tmp_path)
    e = events("ai.end")[0]
    assert (e["outcome"], e["tokens_in"], e["tokens_out"], e["cost_equiv_usd"]) == ("error", 7, 9, 0.2)


def test_batch_results_record_tokens_and_cost(events, tmp_path):  # noqa: F811
    proj, client = make_project(tmp_path, pages=3), FakeClient()
    service.extract(proj, client=client, batch=True, engine="api")
    client.batch_store["msgbatch_1"]["status"] = "ended"
    r = service.extract(proj, client=client, batch=True, engine="api")
    got = [e for e in events("ai.end") if e["call"] == "batch.results"]
    assert len(got) == 1 and r.state == "done"
    assert (got[0]["cards"], got[0]["tokens_in"], got[0]["tokens_out"]) == (3, 6000, 1800)
    assert got[0]["cost_usd"] == pytest.approx(r.spent_usd, abs=1e-4)


# ---------------------------------------------------------------- 사람이 고쳤나
def test_source_edit_is_counted_without_its_text(events, tmp_path):  # noqa: F811
    _info, fd = _project(tmp_path, ["비밀가나", "둘째"])
    reads = [{"model": "claude-sonnet-5-5", "source": "비밀가나"}, {"model": "claude-opus-5-5", "source": "비밀가다"}]
    _write_extract(fd, 1, "비밀가나", uncertain=True, readings=reads)
    service.save_source(fd, 1, "이름", "비밀가다")
    service.save_source(fd, 2, "이름", "둘째")
    a, b = events("edit.saved")
    assert (a["what"], a["changed"], a["chars"], a["chars_changed"], a["flagged"], a["first"]) == ("source", True, 4, 1, True, True)
    assert a["same_as"] == ["claude-opus-5-5"] and a["made_by"] == "claude-sonnet-5-5" and a["page"] == 1
    assert (b["changed"], b["flagged"], b["chars_changed"]) == (False, False, 0)
    service.save_source(fd, 2, "이름", "둘째")
    assert events("edit.saved")[-1]["first"] is False
    assert "비밀" not in json.dumps(events(), ensure_ascii=False)


def test_source_edit_names_the_model_whose_reading_became_the_source(events, tmp_path):  # noqa: F811
    """두 번째 확인이 다르게 읽은 칸의 원문은 정밀 읽기의 것이다 (쪽의 model은 1차). 예전 칸(read_by 없음)도 메모로 안다."""
    from app.extract import page_file, run_recheck
    from app.project import load_project

    proj = make_project(tmp_path, pages=1)
    f = page_file(proj / "extract", 1)
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"page": 1, "model": "claude-sonnet-5-5", "regions": {
        "이름": {"source": "다른 글", "uncertain": True, "note": ""}}}, ensure_ascii=False), encoding="utf-8")
    assert run_recheck(load_project(proj), [1], FakeClient(), base=proj / "extract",
                       check_model="claude-opus-5-5").disagreed == 1
    rec = json.loads(f.read_text(encoding="utf-8"))
    cell = rec["regions"]["이름"]
    assert cell["read_by"] == "claude-opus-5-5"
    cell.pop("read_by")  # 1.60.1까지의 칸
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    service.save_source(proj, 1, "이름", cell["source"])
    e = events("edit.saved")[-1]
    assert (e["made_by"], e["same_as"], e["changed"]) == ("claude-opus-5-5", ["claude-opus-5-5"], False)


def test_same_as_restores_the_number_kept_in_the_icon_picture(events, tmp_path):  # noqa: F811
    """아이콘 그림에 넣어 원문에서 뺀 숫자가 있으면, 숫자까지 읽은 모델이 ‘같게 읽은 모델’이다."""
    _info, fd = _project(tmp_path, ["[[coin]]を得る"])
    reads = [{"model": "claude-sonnet-5-5", "source": "[[?]]を得る"}, {"model": "claude-opus-5-5", "source": "3[[?]]を得る"}]
    _write_extract(fd, 1, "[[coin]]を得る", uncertain=True, readings=reads)
    f = fd / "extract" / "pages" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["regions"]["이름"]["icon_numbers"] = [{"index": 0, "text": "3", "side": "before"}]
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    service.save_source(fd, 1, "이름", "[[coin]]を得る")
    assert events("edit.saved")[-1]["same_as"] == ["claude-opus-5-5"]


def test_translation_edits_from_review_and_result(events, tmp_path, capsys):  # noqa: F811
    info, fd = _project(tmp_path, ["[炎]の判定", "水の判定"])
    run = FakeRunner([_reply(["[불꽃]의 판정", "물의 판정"])])
    assert service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=run)).state == "done"
    service.save_review(fd, 1, "이름", None)  # 보고 그대로 확인
    service.save_review(fd, 2, "이름", "물 판정")
    service.save_card_edit(fd, 2, "이름", text="물판정")
    same, review, result = events("edit.saved")
    assert (same["via"], same["changed"], same["chars_changed"], same["draft_changed"]) == ("review", False, 0, 0)
    assert (review["changed"], review["chars_changed"], review["draft_changed"], review["first"]) == (True, 1, 1, True)
    assert (result["via"], result["chars_changed"], result["draft_changed"]) == ("result", 1, 2)
    assert same["made_by"] == review["made_by"] == result["made_by"] == "claude-sonnet-5-5"
    assert "판정" not in json.dumps(events(), ensure_ascii=False)
    assert (result["flagged"], result["first"]) == (False, False)
    got = ask(capsys, "edits")["items"]
    assert sum(x["cells"] for x in got) == 2 and sum(x["changed"] for x in got) == 1
    service.save_review(fd, 2, "이름", "물의 판정", checked=False)  # 초벌 번역으로 되돌리기
    assert sum(x["changed"] for x in ask(capsys, "edits")["items"]) == 0


# ---------------------------------------------------------------- 창·클릭·멈춤
@pytest.fixture
def qapp():
    from app.qt import ui_codes

    app = QApplication.instance() or QApplication([])
    ui_codes.install(app)
    return app


def _ask_secret():
    return REAL_QUESTION(None, "비밀 제목", "비밀 파일 이름")


def test_alert_names_the_function_that_opened_it(events, qapp, capsys):  # noqa: F811
    def press():
        box = QApplication.activeModalWidget()
        QTest.mouseClick(box.button(QMessageBox.StandardButton.Yes), Qt.MouseButton.LeftButton)
    QTimer.singleShot(50, press)
    assert _ask_secret() == QMessageBox.StandardButton.Yes
    opened, click, closed = (events(f"ui.{k}")[0] for k in ("open", "click", "close"))
    assert opened["win"] == "0Z" and opened["by"] == "tests/test_log_insights.py:_ask_secret"
    assert click["by"] == closed["by"] == opened["by"] and click["name"].startswith("msgbox.") and click["via"] == "click"
    assert closed["n"] == opened["n"] and closed["dur_ms"] >= 0
    assert "비밀" not in json.dumps(events(), ensure_ascii=False)
    got = ask(capsys, "ui")["items"][0]
    assert (got["win"], got["by"], got["opens"], got["clicks"]) == ("0Z", opened["by"], 1, 1)


def test_shared_alert_helper_is_seen_through(events, qapp, monkeypatch):  # noqa: F811
    from app.qt.dialogs import ask_choice

    monkeypatch.setattr(QMessageBox, "exec", REAL_EXEC)
    QTimer.singleShot(50, lambda: QApplication.activeModalWidget().reject())
    ask_choice(None, "t", "x", [("가", "accept"), ("나", "reject")])
    e = events("ui.open")[0]
    assert e["helper"] == "ask_choice" and e["by"].endswith(":test_shared_alert_helper_is_seen_through")


def test_window_open_close_once_and_not_for_plain_widgets(events, qapp):  # noqa: F811
    d = QDialog()
    b = QPushButton("비밀", d)
    QVBoxLayout(d).addWidget(b)
    d.show()
    d.showMinimized()
    d.showNormal()
    qapp.processEvents()
    d.close()
    qapp.processEvents()
    assert len(events("ui.open")) == len(events("ui.close")) == 1
    assert events("ui.open")[0]["cls"] == "QDialog"


def test_debug_mode_clicks_are_not_recorded(events, qapp):  # noqa: F811
    d = QDialog()
    b = QPushButton("x", d)
    d.show()
    qapp._ui_codes.toggle()
    try:
        QTest.mouseClick(b, Qt.MouseButton.LeftButton)
    finally:
        qapp._ui_codes.toggle()
    d.close()
    assert events("ui.click") == []


def _slow_slot():
    time.sleep(0.9)


def test_stall_is_recorded_with_what_it_was_doing(events, qapp, capsys):  # noqa: F811
    from app.qt.stall import StallWatch

    w = StallWatch()
    try:
        QTest.qWait(300)
        assert events("ui.stall") == []  # 잘 돌 때는 남기지 않는다
        _slow_slot()
        QTest.qWait(250)
    finally:
        w.stop()
    got = events("ui.stall")
    assert len(got) == 1 and 700 <= got[0]["dur_ms"] < 5000
    assert got[0]["at"][0] == "tests/test_log_insights.py:_slow_slot"
    item = ask(capsys, "stalls")["items"][0]
    assert item["n"] == 1 and item["worst"]["at"] == got[0]["at"]


def test_stall_names_the_window_that_froze_not_the_one_opened_after(events, qapp, monkeypatch):  # noqa: F811
    from app.qt import ui_log
    from app.qt.stall import StallWatch

    now = ["2B"]
    monkeypatch.setattr(ui_log, "_win_of", lambda _w: (now[0], None))
    w = StallWatch()
    try:
        QTest.qWait(250)
        _slow_slot()
        now[0] = "0Y"  # 멈춤이 끝나자마자 진행 창이 떴다
        QTest.qWait(250)
        _slow_slot()
        QTest.qWait(250)
    finally:
        w.stop()
    assert [e["win"] for e in events("ui.stall")] == ["2B", "0Y"]


def test_sleep_is_not_a_stall(events, qapp):  # noqa: F811
    from app.qt.stall import StallWatch

    w = StallWatch()
    w.stop()
    time.sleep(0.25)  # 감시 스레드가 끝난다
    w._beat = w._tick = time.perf_counter() - 3600
    w._on_beat()
    assert events("ui.stall") == []


def test_stall_watch_is_off_without_the_log(qapp):
    from app.qt import stall

    assert stall.watch(types.SimpleNamespace()) is None


# ---------------------------------------------------------------- 질의
def _file(op, step, ms, **kw):
    return {"ev": "file.end", "op": op, "step": step, "project": "P", "file": "G/F", "dur_ms": ms, "ok": True, "outcome": "ok", **kw}


def _ai(op, parent, **kw):
    return {"ev": "ai.end", "op": op, "parent": parent, "engine": "api", "model": "m", "dur_ms": 5, "ok": True, "outcome": "ok", **kw}


def test_version_filter_and_compare(tmp_path, capsys):
    for i, (run, v, ms) in enumerate((("a", "1.5.0", 9000), ("b", "1.57.0", 4000), ("c", "1.57.1", 2000), ("d", "1.57.1", 3000))):
        _write(tmp_path, run * 12, [
            {"ev": "run.start", "version": v}, _file(1, "erase", ms, pages=2, workers=4),
            _file(2, "extract", 600, pages=18, engine="api", model="m"), _ai(3, 2, tokens_in=10, cost_usd=0.2),
            _ai(4, 2, tokens_in=30, cost_usd=0.4, purpose="extract"), _file(5, "erase", 1, pages=1, outcome="error")],
            stamp=f"2026010{i + 1}-000000")
    d = ("--dir", str(tmp_path))
    assert ask(capsys, "runs", *d, "--version", "1.57")["total"] == 3
    assert ask(capsys, "runs", *d, "--version", "1.5")["total"] == 1
    assert ask(capsys, "runs", *d, "--version", "1.57", "--runs", "1")["items"][0]["run"] == "d" * 12
    by_step = {x["step"]: x for x in ask(capsys, "compare", *d)["items"]}
    assert [(v["version"], v["runs"], v["ms_per_unit"]) for v in by_step["erase"]["versions"]] == [
        ("1.5.0", 1, 4500), ("1.57.0", 1, 2000), ("1.57.1", 2, 1000)]
    got = by_step["extract"]["versions"][0]  # 건너뛴 쪽이 아니라 읽은 2쪽으로 나눈다
    assert (got["units"], got["ms_per_unit"], got["cost_per_unit"], got["tokens_in_per_unit"]) == (2, 300, 0.3, 20)


def test_compare_skips_partly_reused_compose_and_splits_page_counts(tmp_path, capsys):
    _write(tmp_path, "a" * 12, [
        {"ev": "run.start", "version": "1.59.0"}, _file(1, "compose", 12600, pages=18, n_composed_pages=18),
        _file(2, "compose", 5500, pages=18, n_composed_pages=1, n_reused_pages=17), _file(3, "compose", 5000, pages=1)])
    got = ask(capsys, "compare", "--dir", str(tmp_path))["items"]
    assert sorted((x["pages"], x["versions"][0]["runs"], x["versions"][0]["ms_per_unit"]) for x in got) == [
        (1, 1, 5000), (18, 1, 700)]


def test_ai_by_step_reads_old_and_new_logs(tmp_path, capsys):
    _write(tmp_path, "a" * 12, [
        {"ev": "run.start", "version": "1.58.0"}, {"ev": "job.end", "op": 1, "job": 1, "name": "font_plans", "dur_ms": 9, "outcome": "ok"},
        _file(2, "extract", 5, parent=1, job=1), _ai(3, 2, job=1), _ai(4, 1, job=1), _ai(5, 2, job=1, purpose="reread", cells=1)])
    got = ask(capsys, "ai", "--dir", str(tmp_path), "--by", "step,version,file")["items"]
    assert {(x["step"], x["version"], x["file"], x["n"]) for x in got} == {
        ("extract", "1.58.0", "G/F", 1), ("font_plans", "1.58.0", None, 1), ("reread", "1.58.0", "G/F", 1)}
    with pytest.raises(SystemExit):
        ask(capsys, "ai", "--by", "없음")


def test_looping_parents_do_not_hang_the_query(tmp_path, capsys):
    _write(tmp_path, "a" * 12, [_ai(1, 2), _ai(2, 1)])
    assert ask(capsys, "ai", "--dir", str(tmp_path), "--by", "step")["items"][0]["step"] is None


def test_logs_are_kept_for_a_year(tmp_path):
    f = tmp_path / f"events_20250101-000000_{'a' * 12}_001.jsonl"
    f.write_text("{}\n", encoding="utf-8")
    for days, kept in ((300, True), (400, False)):
        os.utime(f, (time.time() - days * 86400,) * 2)
        eventlog._prune(tmp_path, "b" * 12)
        assert f.exists() is kept

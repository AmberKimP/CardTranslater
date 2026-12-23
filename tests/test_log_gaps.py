"""1.71에서 채운 로그: AI 시도·답 정보·[AI] 줄, 단추가 아닌 누름, 앱을 떠난 시간, 메모리, 설정 변경."""
from __future__ import annotations

import json
import logging
import os
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QListWidget, QVBoxLayout  # noqa: E402

from app import eventlog, llm_gemini, settings  # noqa: E402
from app.extract import Paused, send_message  # noqa: E402
from app.llm_gemini import GeminiClient  # noqa: E402
from tests.test_eventlog import ask, events  # noqa: E402,F401
from tests.test_llm_gemini import BUSY, FLASH, SCHEMA, _ok, serve  # noqa: E402,F401
from tests.test_ui_log import TranslationReviewDialog, _dlg, ui  # noqa: E402,F401


def test_every_gemini_try_and_wait_is_recorded(events, serve, capsys, caplog):  # noqa: F811
    answers = [BUSY, _ok('{"a": "비밀 답"}')]
    serve(lambda p, b: answers.pop(0))
    with caplog.at_level("INFO", logger="cardtranslater.ai"):
        eventlog.labelled(GeminiClient("k1").ask_json, purpose="translate", cells=2)("비밀 원문", SCHEMA, FLASH, "s")
    a, b = events("ai.try")
    assert (a["outcome"], b["outcome"], a["key_no"], a["keys"]) == ("503", "ok", 1, 1) and a["dur_ms"] >= 0
    [w] = events("ai.wait")
    [end] = events("ai.end")
    assert w["why"] == "busy" and w["wait_ms"] == 5000 and w["in_op"] == end["op"] == a["in_op"]
    assert end["stop_reason"] == "STOP" and end["out_chars"] == len('{"a": "비밀 답"}') and end["thinking"] == "low"
    sent, got = [r.getMessage() for r in caplog.records if r.name == "cardtranslater.ai"]
    assert sent.startswith("[AI] #") and "요청: translate gemini/" in sent and "2칸" in sent
    assert "성공" in got and "503×1" in got and "토큰 입력 1000" in got
    assert "비밀" not in sent + got + json.dumps(events(), ensure_ascii=False)
    [x] = ask(capsys, "tries", "--dir", str(events.dir))["items"]
    assert x["results"] == {"503": 1, "ok": 1} and x["why_waited"] == {"busy": 1} and x["step"] == "translate"
    assert [s.split()[0] for s in x["steps"]] == [FLASH, "wait", FLASH]


def test_timeout_try_and_failed_answer_line(events, serve, caplog):  # noqa: F811
    import time

    serve(lambda p, b: (time.sleep(1), _ok('{"a": "x"}'))[1])
    with caplog.at_level("INFO", logger="cardtranslater.ai"), pytest.raises(Paused):
        GeminiClient("k", timeout_s=0.2).ask_json("p", SCHEMA, FLASH, "s")
    assert [e["outcome"] for e in events("ai.try")] == ["timeout"]
    assert "멈춤" in caplog.records[-1].getMessage() and "TooSlow" in caplog.records[-1].getMessage()


def test_api_request_records_size_first_reply_and_sdk_retries(events):  # noqa: F811
    msg = types.SimpleNamespace(usage=types.SimpleNamespace(input_tokens=1, output_tokens=1), stop_reason="end_turn",
                                model="claude-sonnet-5-5", content=[types.SimpleNamespace(text="비밀답")])

    class Stream:
        response = types.SimpleNamespace(request=types.SimpleNamespace(headers={"x-stainless-retry-count": "2"}))
        __enter__ = lambda self: self  # noqa: E731
        __exit__ = lambda self, *a: False  # noqa: E731
        __iter__ = lambda self: iter([types.SimpleNamespace(type="message_start")])  # noqa: E731
        get_final_message = lambda self: msg  # noqa: E731

    client = types.SimpleNamespace(messages=types.SimpleNamespace(stream=lambda **k: Stream()))
    send_message(client, {"model": "claude-sonnet-5-5", "system": "비밀", "messages": [
        {"role": "user", "content": [{"type": "text", "text": "원문글"}, {"type": "image", "source": {}}]}]})
    [e] = events("ai.end")
    assert (e["in_chars"], e["images"], e["out_chars"], e["retries"]) == (5, 1, 3, 2) and e["first_reply_ms"] >= 0
    assert "비밀" not in json.dumps(e, ensure_ascii=False)


def test_clicks_outside_buttons(ui, events, capsys):  # noqa: F811
    _u, lines = ui
    d = _dlg(QApplication.instance())
    d.names = QListWidget()
    d.names.addItems(["비밀 이름", "b"])
    d.layout().addWidget(d.names)
    QApplication.processEvents()
    at = d.names.visualItemRect(d.names.item(1)).center()
    QTest.mouseClick(d.names.viewport(), Qt.MouseButton.LeftButton, pos=at)
    QTest.mouseClick(d.save_btn, Qt.MouseButton.RightButton)
    QTest.mouseClick(d, Qt.MouseButton.LeftButton)
    QTest.mouseClick(d.save_btn, Qt.MouseButton.LeftButton)
    got = [(e["name"], e["via"], e.get("row")) for e in events("ui.click")]
    assert got == [("names", "press", 1), ("save_btn", "rclick", None), ("(TranslationReviewDialog)", "press", None),
                   ("save_btn", "click", None)], got
    assert len(lines) == 4 and "비밀" not in "".join(lines)
    [w] = [x for x in ask(capsys, "ui", "--dir", str(events.dir))["items"] if x["win"] == "5A"]
    assert w["clicks"] == 1 and w["other"]["names press"] == 1  # 예전 지표(단추 클릭)는 그대로
    d.close()


def test_press_that_nobody_accepts_is_logged_once(ui, events):  # noqa: F811
    """받지 않은 누름은 Qt가 바깥 위젯으로 다시 보낸다: 처음(가장 안쪽) 한 번만."""
    from PySide6.QtWidgets import QLabel

    d = TranslationReviewDialog()
    d.note = QLabel("글")
    d.layout().addWidget(d.note)
    d.show()
    QApplication.processEvents()
    QTest.mouseClick(d.windowHandle(), Qt.MouseButton.LeftButton, pos=d.note.mapTo(d, d.note.rect().center()))
    assert [e["name"] for e in events("ui.click")] == ["note"]
    d.close()


def test_time_away_from_the_app(events, capsys):  # noqa: F811
    from app.qt.ui_log import FocusWatch

    QApplication.instance() or QApplication([])
    w = FocusWatch(QApplication.instance())
    with eventlog.job("j", "gui"):
        w._changed(Qt.ApplicationState.ApplicationInactive)
        w._changed(Qt.ApplicationState.ApplicationHidden)  # 이미 떠났다: 한 번만
        w._changed(Qt.ApplicationState.ApplicationActive)
    QApplication.instance().applicationStateChanged.disconnect(w._changed)
    off, on = events("ui.focus")
    assert off["active"] is False and on["active"] is True and on["away_ms"] >= 0
    [end] = events("job.end")
    assert end["rss_mb"] > 0 and end["ram_free_mb"] > 0 and events("run.start")[0]["ram_mb"] > 0
    assert "away_ms" in ask(capsys, "slow", "--dir", str(events.dir))["items"][0]


def test_settings_change_is_recorded_without_paths(events, tmp_path, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(tmp_path / "s.json"))
    s = settings.load()
    s.gemini_model, s.data_dir, s.last_project = "gemini-3.8-flash", str(tmp_path / "비밀폴더"), "비밀"
    with caplog.at_level("INFO", logger="cardtranslater.settings"):
        settings.save(s)
        settings.save(s)  # 바뀐 것 없음
    [e] = events("settings.changed")
    assert e["changed"] == {"data_dir": None, "gemini_model": [llm_gemini.DEFAULT_MODEL, "gemini-3.8-flash"]}
    assert "비밀" not in json.dumps(e, ensure_ascii=False) + caplog.text and len(caplog.records) == 1


def test_ai_line_is_silent_when_the_log_is_off(caplog):
    with caplog.at_level(logging.INFO, logger="cardtranslater.ai"), eventlog.op("ai", engine="x", model="y"):
        pass
    assert not caplog.records


# ---------------------------------------------------------------- 검토에서 나온 빈틈
def test_late_answer_of_cancelled_request_is_logged_with_its_cost(events, serve, monkeypatch, caplog, capsys):  # noqa: F811
    import threading
    import time

    from app.progress import Cancelled, CancelToken, cancelling

    go = threading.Event()
    serve(lambda p, b: (go.wait(10), _ok('{"a": "비밀"}'))[1])
    tok = CancelToken()
    threading.Timer(0.2, tok.cancel).start()
    with caplog.at_level("INFO", logger="cardtranslater.ai"):
        with cancelling(tok), pytest.raises(Cancelled):
            GeminiClient("k").ask_json("p", SCHEMA, FLASH, "s")
        go.set()
        end = time.monotonic() + 5
        while "뒤에 온 답" not in caplog.text and time.monotonic() < end:
            time.sleep(0.02)
    [late], [ai] = events("ai.late"), events("ai.end")
    assert ai["outcome"] == "cancelled" and late["in_op"] == ai["op"] and late["cost_usd"] > 0
    assert "뒤에 온 답" in caplog.text and "비밀" not in caplog.text + json.dumps(events(), ensure_ascii=False)
    [x] = ask(capsys, "ai", "--dir", str(events.dir))["items"]
    assert x["cost_usd"] == pytest.approx(late["cost_usd"]) and x["cancelled"] == 1


def test_batch_steps_are_told_apart_and_count_answers(events, serve, tmp_path, caplog):  # noqa: F811
    from app import service
    from tests.test_llm_gemini import FakeBatch
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=3)
    fake = FakeBatch()
    serve(fake)
    kw = dict(engine="gemini", batch=True, mode="opus", model="sonnet")
    with caplog.at_level("INFO", logger="cardtranslater.ai"):
        service.extract(proj, client=GeminiClient("k"), **kw)
        fake.state = "JOB_STATE_SUCCEEDED"
        fake.item = {"page-2": {"error": {"code": 400, "message": "bad"}, "metadata": {"key": "page-2"}}}
        service.extract(proj, client=GeminiClient("k"), **kw)
    [e] = [x for x in events("ai.end") if x.get("call") == "batch.results"]
    assert (e["cards"], e["answered"], e["failed"], e["stop_reasons"]) == (3, 2, 1, {"STOP": 2, "errored": 1})
    text = caplog.text
    assert "extract batch.create" in text and "extract batch.get" in text and "extract batch.results" in text
    assert "카드 3장" in text and "못 읽은 카드 1장" in text


def test_claude_code_answer_length_is_the_answer_not_the_envelope(events, tmp_path):  # noqa: F811
    from app.extract_cc import ClaudeCodeClient

    out = json.dumps({"subtype": "success", "structured_output": {"a": "b"}, "usage": {}, "total_cost_usd": 0.1})
    ClaudeCodeClient(exe="claude", runner=lambda *a, **k: (0, out, "")).ask_json("p", SCHEMA, "sonnet", "s", tmp_path)
    [e] = events("ai.end")
    assert e["out_chars"] == len('{"a": "b"}') and e["stdout_chars"] == len(out)


def test_model_file_path_is_logged_by_its_last_name(events, tmp_path, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(tmp_path / "s.json"))
    path = "C:\\비밀폴더\\q.gguf"
    s = settings.load()
    s.local_model = path
    with caplog.at_level("INFO"):
        settings.save(s)
        with eventlog.op("ai", engine="local", model=path):
            pass
    assert "q.gguf" in caplog.text and events("ai.end")[0]["model"] == "q.gguf"
    assert "비밀" not in caplog.text + json.dumps(events(), ensure_ascii=False)
    assert settings.load().local_model == path  # 설정 값은 그대로
    assert eventlog.model_label("org/model:7b") == "org/model:7b" and eventlog.model_label("/a/비밀/m.gguf") == "m.gguf"


def test_broken_settings_file_can_still_be_saved_over(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(tmp_path / "s.json"))
    (tmp_path / "s.json").write_text("[]", encoding="utf-8")
    settings.save(settings.Settings())
    assert settings.load() == settings.Settings()


def _via(events) -> list[tuple]:  # noqa: F811
    return [(e["win"], e["name"], e["via"]) for e in events("ui.click")]


def test_menu_presses_that_choose_nothing(ui, events):  # noqa: F811
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QMenu, QToolButton

    d = _dlg(QApplication.instance())
    d.folders = QToolButton(d)
    d.folders.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    m = QMenu(d.folders)
    off, on = m.addAction("꺼진 항목"), m.addAction("켜진 항목")
    off.setEnabled(False)
    d.folders.setMenu(m)
    m.popup(d.mapToGlobal(QPoint(5, 5)))
    QApplication.processEvents()
    QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=m.actionGeometry(off).center())
    QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=m.actionGeometry(on).center())
    m.popup(d.mapToGlobal(QPoint(5, 5)))
    QApplication.processEvents()
    QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=QPoint(m.width() + 40, m.height() + 40))
    assert _via(events) == [("5A", 'menu:"꺼진 항목"', "off"), ("5A", 'menu:"켜진 항목"', "menu"),
                            ("5A", "menu.outside", "press")]
    d.close()


def test_menu_button_press_and_release_outside_a_button(ui, events):  # noqa: F811
    from PySide6.QtCore import QPoint, QTimer
    from PySide6.QtWidgets import QMenu, QToolButton

    d = _dlg(QApplication.instance())
    d.folders = QToolButton()
    d.folders.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    d.folders.setMenu(QMenu(d.folders))
    d.folders.menu().addAction("a")
    d.layout().addWidget(d.folders)
    QApplication.processEvents()
    QTimer.singleShot(100, d.folders.menu().close)
    QTest.mouseClick(d.folders, Qt.MouseButton.LeftButton)
    QTest.mousePress(d.save_btn, Qt.MouseButton.LeftButton)
    QTest.mouseRelease(d.save_btn, Qt.MouseButton.LeftButton, pos=QPoint(-30, -30))
    assert _via(events) == [("5A", "folders", "press"), ("5A", "save_btn", "cancel")] and d.hits == []
    d.close()


def test_combo_popup_press_is_named_after_the_combo(ui, events):  # noqa: F811
    from PySide6.QtWidgets import QComboBox

    d = _dlg(QApplication.instance())
    d.lang = QComboBox()
    d.lang.addItems(["비밀 하나", "둘"])
    d.layout().addWidget(d.lang)
    d.lang.showPopup()
    QApplication.processEvents()
    view = d.lang.view()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(view.model().index(1, 0)).center())
    assert _via(events) == [("5A", "lang.part", "press")] and events("ui.click")[0]["row"] == 1
    d.close()


def test_away_time_is_missing_not_zero_when_it_was_never_recorded(events, capsys):  # noqa: F811
    with eventlog.job("j", "gui"):
        pass
    assert "away_ms" not in ask(capsys, "slow", "--dir", str(events.dir))["items"][0]

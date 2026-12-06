"""닫기·뒤쪽 작업 보호 화면 동작 (autopilot A·B·C): Esc로 0F·9A 닫을 때 묻기, 자동 이어 하기 예약, 삭제, 앱 닫기, 단계 단추 대상."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from app import service  # noqa: E402

from tests.test_qt import _no_modal_boxes, _project, _project_with_extract  # noqa: E402,F401
from tests.test_region_editor_qt import _draw, _editor  # noqa: E402,F401
from tests.test_result_viewer_qt import _dirty_edit, _r9a_project  # noqa: E402,F401


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})


def _answers(monkeypatch, module, *answers):
    seq, asked = list(answers), []

    def fake(*a, **k):
        asked.append(a[1] if len(a) > 1 else "")
        return seq.pop(0)
    monkeypatch.setattr(module, "ask_choice", fake)
    return asked


# ---------------------------------------------------------------- A1 0F
def test_region_editor_esc_asks_before_dropping_unsaved_regions(qapp, tmp_path, monkeypatch):
    from app.qt import step_common

    ed = _editor(tmp_path / "esc")
    ed.show()
    qapp.processEvents()
    _draw(ed, 0.1)
    assert ed.dirty
    asked = _answers(monkeypatch, step_common, 2, 1)  # 취소 → 저장 안 함
    QTest.keyClick(ed, Qt.Key.Key_Escape)
    assert ed.isVisible() and ed.dirty and len(asked) == 1  # 취소: 그대로
    QTest.keyClick(ed, Qt.Key.Key_Escape)
    assert not ed.isVisible() and len(asked) == 2  # 저장 안 함: 닫힘, 물음은 한 번씩만


def test_region_editor_x_button_asks_once_and_save_closes(qapp, tmp_path, monkeypatch):
    from app.qt import step_common

    ed = _editor(tmp_path / "x")
    ed.show()
    qapp.processEvents()
    _draw(ed, 0.1)
    asked = _answers(monkeypatch, step_common, 0)  # 저장
    ed.close()  # closeEvent → reject → done: 한 번만 묻는다
    assert len(asked) == 1 and not ed.isVisible() and not ed.dirty


def test_region_editor_clean_close_does_not_ask(qapp, tmp_path, monkeypatch):
    from app.qt import step_common

    ed = _editor(tmp_path / "clean")
    ed.show()
    qapp.processEvents()
    asked = _answers(monkeypatch, step_common)
    QTest.keyClick(ed, Qt.Key.Key_Escape)
    assert not asked and not ed.isVisible()


# ---------------------------------------------------------------- A2 9A
def test_result_viewer_close_asks_when_dirty(qapp, tmp_path, monkeypatch):
    from app.qt import step_common
    from app.qt.results import ResultViewer

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    v = ResultViewer([("이미지", fd / "translated")])
    v.show()
    qapp.processEvents()
    _dirty_edit(v)
    asked = _answers(monkeypatch, step_common, 2, 1)  # 취소 → 버리기
    from PySide6.QtWidgets import QPushButton
    v.findChild(QPushButton, "close_btn").click()
    assert v.isVisible() and len(asked) == 1  # 취소: 열려 있다
    QTest.keyClick(v, Qt.Key.Key_Escape)
    assert not v.isVisible() and len(asked) == 2  # 버리기: 닫힘
    assert not v._offset_timer.isActive() and not v._para_timer.isActive()


def test_result_viewer_default_button_is_save_and_cell_change_uses_same_choices(qapp, tmp_path, monkeypatch):
    from app.qt import results, step_common
    from app.qt.results import ResultViewer

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    v = ResultViewer([("이미지", fd / "translated")])
    v.show()
    qapp.processEvents()
    seen = {}

    def fake(parent, title, text, buttons, default=None, informative=""):
        seen.update(buttons=[b[0] for b in buttons], default=default)
        return 2
    monkeypatch.setattr(step_common, "ask_choice", fake)
    _dirty_edit(v)
    v.pages.setCurrentRow(1)  # 칸을 옮기려 하면 묻는다: 취소하면 그 칸에 머문다
    assert seen == {"buttons": ["저장", "버리기", "취소"], "default": 0}
    assert v.pages.currentRow() == 0 and v._dirty()
    # 저장을 고르면 저장하고(다시 넣기는 뒤에서), 닫을 때면 다시 넣기가 끝나면 닫힌다
    jobs = []
    monkeypatch.setattr(results.bg_erase, "run_exclusive", lambda *a, **k: jobs.append(a))
    monkeypatch.setattr(step_common, "ask_choice", lambda *a, **k: 0)
    v.close()
    assert len(jobs) == 1 and v.isVisible()
    from types import SimpleNamespace
    jobs[0][3](SimpleNamespace(state="done", error="", blocking=[]))
    assert not v.isVisible()
    v.close()


# ---------------------------------------------------------------- B1
def _paused(act, minutes=5):
    import datetime as dt

    soon = (dt.datetime.now() + dt.timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    r = service.ProjectExtractResult("paused", files=[{"file": "카드/cards", "state": "paused", "done": 1,
                                                       "remaining": 2, "failed": 0, "recheck": (0, 0)}],
                                     reason="사용 한도", retry_after=soon)
    return r


def test_resume_timer_is_bound_to_project_and_stopped_on_home(qapp, tmp_path, monkeypatch):
    from app.qt import steps
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    monkeypatch.setattr(steps, "_ask_list", lambda *a, **k: True)
    ran = []
    monkeypatch.setattr(act, "_run_extract", lambda *a: ran.append(a))
    act._extract_done(_paused(act), (None, "double-check", "claude-code"))
    assert act.resume_timer.isActive() and act.resume_pdir == Path(info.dir)
    note = win.project.notice_label.text()
    assert "자동으로 이어 합니다" in note and win.project.notice_btn.text() == "예약 취소"
    # 예약 취소 단추
    win.project.notice_btn.click()
    assert act.resume_timer is None and act.resume_pdir is None
    # 다시 예약하고 홈으로 나가면 멈추고 알린다 (홈에서 Path(None) 오류 없음)
    act._extract_done(_paused(act), (None, "double-check", "claude-code"))
    timer = act.resume_timer
    win.show_home()
    assert not timer.isActive() and act.resume_pdir is None and "예약" in win.statusBar().currentMessage()
    act._resume_extract((None, "double-check", "claude-code"))  # 늦게 불려도 홈에서는 아무것도 안 한다
    assert ran == []
    win.close()


def test_resume_timer_fire_runs_only_for_the_scheduled_project(qapp, tmp_path, monkeypatch):
    from app.qt import steps
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    monkeypatch.setattr(steps, "_ask_list", lambda *a, **k: True)
    ran = []
    monkeypatch.setattr(act, "_run_extract", lambda *a: ran.append(a))
    args = (None, "double-check", "claude-code")
    act._extract_done(_paused(act), args)
    act.resume_pdir = Path(tmp_path / "다른 프로젝트")  # 예약한 곳이 지금 열린 곳이 아니다
    act._resume_extract(args)
    assert ran == [] and act.resume_timer is None
    act._extract_done(_paused(act), args)
    act._resume_extract(args)  # 같은 프로젝트: 이어 한다
    assert ran == [args]
    win.close()


# ---------------------------------------------------------------- B2
def test_group_and_file_delete_wait_for_background_eraser(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    page.select_group(page.ov["groups"][0])
    seen = {}

    def fake_q(parent, title, text, buttons, default):
        seen["default"] = default
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", staticmethod(fake_q))
    waits, deleted = [], []
    monkeypatch.setattr(page.bg, "stop_then", lambda parent, title, fn: waits.append((title, fn)))
    monkeypatch.setattr(service, "delete_group", lambda *a: deleted.append(a) or Path(tmp_path / "x"))
    page.delete_selected()
    assert seen["default"] == QMessageBox.StandardButton.No  # 기본은 ‘아니요’
    assert [t for t, _f in waits] == ["삭제"] and deleted == []  # 지우기 스레드가 끝나기 전에는 옮기지 않는다
    waits[0][1]()
    assert len(deleted) == 1
    win.close()


# ---------------------------------------------------------------- B3
def test_app_close_asks_when_background_work_runs(qapp, tmp_path, monkeypatch):
    from app.qt import main as qmain
    from app.qt.main import MainWindow

    win = MainWindow(root=tmp_path)
    win.show()
    qapp.processEvents()
    monkeypatch.setattr(win, "_busy_work", lambda: ["뒤에서 글자 지우기"])
    shut = []
    monkeypatch.setattr(win.project.bg, "shutdown", lambda *a, **k: shut.append(1))
    asked = _answers(monkeypatch, qmain, 2)  # 취소
    win.close()
    assert win.isVisible() and len(asked) == 1 and not shut
    _answers(monkeypatch, qmain, 1)  # 멈추고 닫기
    win.close()
    assert not win.isVisible() and shut == [1]


def test_app_close_wait_closes_when_work_ends(qapp, tmp_path, monkeypatch):
    from app.qt import main as qmain
    from app.qt.main import MainWindow

    win = MainWindow(root=tmp_path)
    win.show()
    qapp.processEvents()
    busy = [["뒤에서 글자 지우기"]]
    monkeypatch.setattr(win, "_busy_work", lambda: busy[0])
    monkeypatch.setattr(win.project.bg, "shutdown", lambda *a, **k: None)
    _answers(monkeypatch, qmain, 0)  # 기다리기
    win.close()
    assert win.isVisible() and win._close_wait is not None and "저절로 닫습니다" in win.statusBar().currentMessage()
    # 새 작업이 시작돼 도는 동안, 또는 다른 창이 열려 있는 동안에는 닫지 않는다
    from PySide6.QtWidgets import QDialog
    modal = QDialog()
    modal.setWindowModality(Qt.WindowModality.ApplicationModal)
    modal.show()
    busy[0] = []
    QTest.qWait(1200)
    assert win.isVisible()  # 열린 창이 있다
    modal.close()
    busy[0] = ["진행 중인 작업"]
    QTest.qWait(700)
    assert win.isVisible()
    busy[0] = []
    QTest.qWait(1200)
    assert not win.isVisible()


def test_app_close_wait_with_schedule_does_not_ask_again(qapp, tmp_path, monkeypatch):
    """‘기다리기’를 고를 때 예약도 함께 보였다: 작업이 끝나면 예약을 다시 묻지 않고 닫는다 (자리를 비워도 닫힌다)."""
    from app.qt import main as qmain
    from app.qt.main import MainWindow

    win = MainWindow(root=tmp_path)
    win.show()
    qapp.processEvents()
    busy = [["뒤에서 글자 지우기"]]
    monkeypatch.setattr(win, "_busy_work", lambda: busy[0])
    monkeypatch.setattr(win, "_scheduled_work", lambda: "자동 이어 하기 예약 09:30")
    monkeypatch.setattr(win.project.bg, "shutdown", lambda *a, **k: None)
    asked = _answers(monkeypatch, qmain, 0)  # 기다리기
    win.close()
    assert len(asked) == 1 and win.isVisible()
    busy[0] = []
    QTest.qWait(1200)
    assert not win.isVisible() and len(asked) == 1


def test_app_close_stop_holds_background_eraser(qapp, tmp_path, monkeypatch):
    """멈추고 닫기: 고리 안에서 멈춘 작업의 끝 신호가 다음 파일 지우기를 새로 시작하지 않게 먼저 붙잡는다."""
    from app.qt import main as qmain
    from app.qt.main import MainWindow

    win = MainWindow(root=tmp_path)
    win.show()
    qapp.processEvents()
    monkeypatch.setattr(win, "_busy_work", lambda: ["뒤에서 글자 지우기"])
    calls = []
    monkeypatch.setattr(win.project.bg, "hold", lambda: calls.append("hold"))
    monkeypatch.setattr(win.project.bg, "stop", lambda: calls.append("stop"))
    monkeypatch.setattr(win.project.bg, "shutdown", lambda *a, **k: calls.append("shutdown"))
    _answers(monkeypatch, qmain, 1)  # 멈추고 닫기
    win.close()
    assert not win.isVisible()
    assert calls.index("hold") < calls.index("stop") < calls.index("shutdown")


def test_app_close_with_only_schedule_skips_stop_progress(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QProgressDialog

    from app.qt import main as qmain
    from app.qt.main import MainWindow

    win = MainWindow(root=tmp_path)
    win.show()
    qapp.processEvents()
    monkeypatch.setattr(win, "_busy_work", lambda: [])
    monkeypatch.setattr(win, "_scheduled_work", lambda: "자동 이어 하기 예약 09:30")
    monkeypatch.setattr(win, "_stop_and_shutdown", lambda: (_ for _ in ()).throw(AssertionError("진행 창을 띄우면 안 됨")))
    _answers(monkeypatch, qmain, 0)  # 닫기
    win.close()
    assert not win.isVisible() and not [b for b in win.findChildren(QProgressDialog) if b.isVisible()]


def test_app_close_wait_cancel_keeps_window_and_clears_message(qapp, tmp_path, monkeypatch):
    from app.qt import main as qmain
    from app.qt.main import MainWindow

    win = MainWindow(root=tmp_path)
    win.show()
    qapp.processEvents()
    monkeypatch.setattr(win, "_busy_work", lambda: ["뒤에서 글자 지우기"])
    _answers(monkeypatch, qmain, 0)
    win.close()
    assert win._close_wait is not None
    from PySide6.QtWidgets import QProgressDialog
    box = next(b for b in win.findChildren(QProgressDialog) if b.windowTitle() == "닫기를 기다리는 중")
    box.close()  # 취소 단추·Esc와 같음: 기다림만 접는다
    assert win._close_wait is None and win.isVisible() and not win.statusBar().currentMessage()
    asked = _answers(monkeypatch, qmain, 2)  # 취소: 상태 줄 글도 지운다
    win.statusBar().showMessage("작업이 끝나면 저절로 닫습니다")
    win.close()
    assert len(asked) == 1 and win.isVisible() and not win.statusBar().currentMessage()
    monkeypatch.setattr(win, "_busy_work", lambda: [])
    win.close()


def test_app_close_lists_resume_schedule_and_indicator_is_persistent(qapp, tmp_path, monkeypatch):
    from app.qt import main as qmain, steps
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.show()
    win.open_project(info.dir)
    act = win.project.steps
    monkeypatch.setattr(steps, "_ask_list", lambda *a, **k: True)
    r = _paused(act)
    act._extract_done(r, (None, "double-check", "claude-code"), Path(info.dir))
    assert win._resume_box.isVisible() and f"예약 {r.retry_after[11:16]}" in win._resume_label.text()
    win.project.notify("다른 알림")  # 알림 줄이 바뀌어도 표시는 남는다
    assert win._resume_box.isVisible()
    seen = []

    def fake(parent, title, text, buttons, default=None, informative=""):
        seen.append((text, [b[0] for b in buttons]))
        return 1  # 예약만 있을 때: 취소
    monkeypatch.setattr(qmain, "ask_choice", fake)
    win.close()
    assert win.isVisible() and "자동 이어 하기 예약" in seen[0][0] and seen[0][1] == ["닫기", "취소"]
    win._resume_btn.click()  # 상태 줄의 예약 취소
    assert act.resume_pdir is None and not win._resume_box.isVisible()
    win.close()


def test_project_switch_says_schedule_cancelled_and_delete_ignores_other_project(qapp, tmp_path, monkeypatch):
    from app.qt import steps
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path / "a")
    info2 = _project(tmp_path / "b")
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    monkeypatch.setattr(steps, "_ask_list", lambda *a, **k: True)
    act._extract_done(_paused(act), (None, "double-check", "claude-code"), Path(info.dir))
    win.open_project(info2.dir)
    assert act.resume_pdir is None and "예약을 취소했습니다" in win.statusBar().currentMessage()
    deleted = []
    monkeypatch.setattr(service, "delete_group", lambda *a: deleted.append(a))
    win.project._delete_now("group", {"name": "카드", "dir": "x"}, Path(info.dir))  # 다른 프로젝트 때 시작한 삭제
    assert deleted == []
    win.close()


# ---------------------------------------------------------------- B4
def test_card_viewer_close_while_rereading_tells_why(qapp):
    from app.qt.card_viewer import CardViewer

    v = CardViewer.__new__(CardViewer)
    flashed = []
    v._rereading = True
    v._flash = lambda text, kind="info": flashed.append(text)
    CardViewer.done(v, 0)
    assert flashed and "다시 읽는 중" in flashed[0]


# ---------------------------------------------------------------- C3 · C4
def test_step_buttons_show_stale_composed_and_scope_captions(qapp, tmp_path, monkeypatch):
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    caps = {k: c.text() for k, c in page.step_scope.items()}
    assert caps["review"] == caps["glossary"] == "대상: 게임 전체"
    assert caps["extract"] == caps["translate"] == "대상: 전체"
    assert caps["compose"].startswith("대상: 그룹")  # 그룹이 하나뿐이면 그 그룹
    g = page.ov["groups"][0]
    page.select_group(g)
    assert page.step_scope["extract"].text() == "대상: 누를 때 고르기"
    assert page.step_scope["compose"].text() == f"대상: 그룹 {g['name']}"
    assert page.step_scope["results"].text() == f"대상: 그룹 {g['name']}"
    f = g["files"][0]
    page.tree.setCurrentItem(page.tree.currentItem().child(0))  # 파일을 고르면 ⑥·결과 보기는 그 파일만
    assert page.step_scope["compose"].text() == f"대상: 파일 ‘{f['key']}’"
    assert page.step_scope["extract"].text() == "대상: 누를 때 고르기"
    page.select_group(g)
    # 낡은 한글 넣기: ✓ 대신 ‘다시 넣기 N장’, 다음 할 일
    real = service.project_overview

    def stale(d):
        ov = real(d)
        for gg in ov["groups"]:
            for f in gg["files"]:
                f["composed"], f["stale_composed"] = True, 3
        return ov
    monkeypatch.setattr(service, "project_overview", stale)
    page.refresh()
    b = page.step_buttons["compose"]
    assert "다시 넣기" in b.text() and "✓" not in b.text() and page.step_states()["compose"] != "done"
    assert "다시 넣기 3장" in b.text()  # 고른 범위(그룹의 파일 1개)의 수
    win.close()

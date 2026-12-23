"""버튼 클릭 기록 ([UI] 줄, app/qt/ui_log.py)."""
from __future__ import annotations

import logging
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QPushButton, QVBoxLayout  # noqa: E402


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record):
        msg = record.getMessage()
        if msg.startswith("[UI] "):
            self.lines.append(msg)


@pytest.fixture
def ui():
    from app.qt import ui_codes

    app = QApplication.instance() or QApplication([])
    u = ui_codes.install(app)
    u.clicks._shortcut_at = u.clicks._key_at = 0.0  # 앞 테스트의 단축키·키 시각이 남지 않게
    u.clicks._menu_skip = (None, 0.0)
    lg = logging.getLogger("cardtranslater.ui")
    h = _Lines()
    old = lg.level
    lg.setLevel(logging.INFO)
    lg.addHandler(h)
    yield u, h.lines
    lg.removeHandler(h)
    lg.setLevel(old)
    if u.debug:
        u.toggle()


class TranslationReviewDialog(QDialog):  # 이름으로 창 번호(5A)를 찾는다
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        self.save_btn = QPushButton("저장")
        self.nav = {"next": QPushButton("다음")}
        named = QPushButton("이름 있음")
        named.setObjectName("rv.named")
        self.close_like = QPushButton("닫기")  # 속성 이름 있음
        local = QPushButton("모르는 버튼")
        for b in (self.save_btn, self.nav["next"], named, self.close_like, local):
            b.setAutoDefault(False)
            lay.addWidget(b)
        self.named = named
        self._local_btn_ref = [local]  # 목록 속성으로 잡힌다
        self.hits = []
        self.save_btn.clicked.connect(lambda: self.hits.append("save"))


def _dlg(qapp_):
    d = TranslationReviewDialog()
    d.show()
    QApplication.processEvents()
    return d


def test_mouse_click_logs_window_attr_pos_and_size_once(ui):
    _u, lines = ui
    d = _dlg(QApplication.instance())
    QTest.mouseClick(d.save_btn, Qt.MouseButton.LeftButton)
    assert d.hits == ["save"]
    assert len(lines) == 1, lines
    ln = lines[0]
    assert ln.startswith("[UI] 5A save_btn via=click pos=")
    assert f"win={d.width()}x{d.height()}" in ln
    d.close()


def test_key_names_dict_objectname_and_list(ui):
    from app.qt import ui_log

    d = _dlg(QApplication.instance())
    assert ui_log.button_key(d.nav["next"]) == "nav.next"
    assert ui_log.button_key(d.named) == "rv.named"
    assert ui_log.button_key(d._local_btn_ref[0]) == "_local_btn_ref[0]"
    d.close()


def test_fallback_is_code_without_button_text(ui):
    """버튼 글자에는 원문·파일 이름이 들어갈 수 있다: 글자는 적지 않고 버튼 코드만."""
    from app.qt import ui_codes, ui_log

    d = _dlg(QApplication.instance())
    loose = QPushButton("secret_card.pdf", d)
    d.layout().addWidget(loose)
    assert ui_log.button_key(loose) == ui_codes.button_code(loose)
    d.close()


def test_message_box_buttons_log_role_not_text(ui):
    """ask_choice처럼 단추 글자에 파일·그룹 이름이 든 질문 창: 역할과 순번만 적는다."""
    from PySide6.QtWidgets import QMessageBox

    _u, lines = ui
    mb = QMessageBox(QMessageBox.Icon.Question, "범위", "어디까지?")
    only = mb.addButton("고른 항목만 (파일 ‘secret_card’)", QMessageBox.ButtonRole.AcceptRole)
    mb.addButton("전체", QMessageBox.ButtonRole.AcceptRole)
    cancel = mb.addButton("취소", QMessageBox.ButtonRole.RejectRole)
    mb.setEscapeButton(cancel)
    mb.show()
    QApplication.processEvents()
    QTest.mouseClick(only, Qt.MouseButton.LeftButton)
    assert lines and lines[-1].startswith("[UI] 0Z msgbox.AcceptRole[0] via=click")
    assert not any("secret" in line for line in lines)
    mb.show()
    QApplication.processEvents()
    seen = []
    cancel.clicked.connect(lambda: seen.append(list(lines)))
    QTest.keyClick(mb, Qt.Key.Key_Escape)  # Esc: 처리 전에 via=key로
    assert seen and seen[0][-1].startswith("[UI] 0Z msgbox.RejectRole[0] via=key")
    assert len([line for line in lines if "RejectRole" in line]) == 1
    mb.close()


def test_enter_in_line_edit_logs_default_button_before_handler(ui):
    from PySide6.QtWidgets import QLineEdit

    _u, lines = ui
    d = _dlg(QApplication.instance())
    edit = QLineEdit(d)
    d.layout().addWidget(edit)
    d.save_btn.setDefault(True)
    seen = []
    d.save_btn.clicked.connect(lambda: seen.append(list(lines)))
    d.activateWindow()
    edit.setFocus()
    QApplication.processEvents()
    QTest.keyClick(edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)  # Qt는 누르지 않는다: 기록도 없음
    assert d.hits == [] and lines == []
    QTest.keyClick(edit, Qt.Key.Key_Return)
    assert d.hits == ["save"]
    assert seen and seen[0] and seen[0][-1].startswith("[UI] 5A save_btn via=key")
    assert len(lines) == 1, lines
    d.close()


def test_dict_keys_that_are_not_names_become_indexes(ui):
    from app.qt import ui_log

    d = _dlg(QApplication.instance())
    d.by_file = {"카드 원문.pdf": QPushButton("x", d)}
    assert ui_log.button_key(d.by_file["카드 원문.pdf"]) == "by_file[0]"
    d.close()


def test_box_log_skipped_in_debug_mode(ui):
    from app.qt import ui_log

    u, lines = ui
    d = _dlg(QApplication.instance())
    u.toggle()
    ui_log.write(d, "cv.box", "drag")
    u.toggle()
    assert lines == []
    d.close()


def test_programmatic_click_logs_via_code(ui):
    _u, lines = ui
    d = _dlg(QApplication.instance())
    d.save_btn.click()
    assert lines == [line for line in lines if " via=code" in line] and len(lines) == 1
    assert lines[0].startswith("[UI] 5A save_btn via=code")
    d.close()


def test_logged_before_handler_runs(ui):
    """처리 함수가 모달 창을 띄워도 기록은 그 전에 남는다 (순서·시각이 맞게)."""
    _u, lines = ui
    d = _dlg(QApplication.instance())
    seen = []
    d.close_like.clicked.connect(lambda: seen.append(list(lines)))
    QTest.mouseClick(d.close_like, Qt.MouseButton.LeftButton)
    assert seen and seen[0] and "close_like via=click" in seen[0][-1]
    d.close()


def test_debug_mode_logs_nothing(ui):
    u, lines = ui
    d = _dlg(QApplication.instance())
    u.toggle()
    QTest.mouseClick(d.save_btn, Qt.MouseButton.LeftButton)
    assert d.hits == [] and lines == []
    u.toggle()
    d.close()


def test_disabled_button_is_logged_as_off_not_click(ui):
    _u, lines = ui
    d = _dlg(QApplication.instance())
    d.save_btn.setEnabled(False)
    QTest.mouseClick(d.save_btn, Qt.MouseButton.LeftButton)
    assert len(lines) == 1 and lines[0].startswith("[UI] 5A save_btn via=off") and d.hits == [], lines
    d.close()


def test_space_key_logs_via_key_once(ui):
    _u, lines = ui
    d = _dlg(QApplication.instance())
    d.save_btn.setFocus()
    QTest.keyClick(d.save_btn, Qt.Key.Key_Space)
    assert d.hits == ["save"]
    assert len(lines) == 1 and lines[0].startswith("[UI] 5A save_btn via=key"), lines
    d.close()


def test_shortcut_logs_key_sequence(ui):
    from PySide6.QtGui import QKeySequence, QShortcut, QShortcutEvent

    _u, lines = ui
    d = _dlg(QApplication.instance())
    hit = []
    sc = QShortcut(QKeySequence("Ctrl+S"), d, activated=lambda: hit.append(1))
    QApplication.sendEvent(sc, QShortcutEvent(QKeySequence("Ctrl+S"), 0, False))
    assert hit == [1]
    assert lines and lines[-1].startswith("[UI] 5A key:Ctrl+S via=shortcut")
    d.close()


def test_shortcut_that_clicks_a_button_is_one_line(ui):
    from PySide6.QtGui import QKeySequence, QShortcut, QShortcutEvent

    _u, lines = ui
    d = _dlg(QApplication.instance())
    sc = QShortcut(QKeySequence("Ctrl+S"), d, activated=d.save_btn.click)
    QApplication.sendEvent(sc, QShortcutEvent(QKeySequence("Ctrl+S"), 0, False))
    assert d.hits == ["save"]
    assert len(lines) == 1 and "via=shortcut" in lines[0], lines
    d.close()


def test_menu_item_logs_text(ui):
    _u, lines = ui
    d = _dlg(QApplication.instance())
    m = QMenu(d)
    hit = []
    act = m.addAction("글자 지우기…", lambda: hit.append(1))
    m.ensurePolished()
    act.trigger()
    assert hit == [1]
    assert lines and lines[-1].startswith('[UI] 5A menu:"글자 지우기…" via=menu')
    d.close()


def test_card_viewer_fixed_buttons_have_position_free_names(qapp_viewer):
    """세 창의 고정 버튼은 위치 번호가 아닌 이름으로 적힌다 (재배치해도 같은 이름)."""
    from PySide6.QtWidgets import QAbstractButton

    from app.qt import ui_codes, ui_log

    v = qapp_viewer
    fixed = [b for b in v.findChildren(QAbstractButton) if not b.property(ui_codes.LATE)]
    keys = {ui_log.button_key(b) for b in fixed}
    assert {"save_btn", "confirm_btn", "nav_btns.next", "close_btn"} <= keys
    assert not [k for k in keys if k[:2] == "2B" and "-" in k[:5]], keys


@pytest.fixture
def qapp_viewer(tmp_path, monkeypatch):
    from app import service
    from tests.test_card_viewer_qt import _viewer

    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})
    app = QApplication.instance() or QApplication([])
    _info, _fd, _files, v = _viewer(app, tmp_path, name="uilog")
    yield v
    v.close()


def test_box_drawn_in_card_viewer_logs_cv_box(ui, tmp_path, monkeypatch):
    from app import service
    from tests.test_card_viewer_qt import _viewer

    _u, lines = ui
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})
    app = QApplication.instance()
    _info, _fd, _files, v = _viewer(app, tmp_path, name="uibox")
    v.resize(1400, 880)
    v.show()
    QTest.qWait(30)
    view = v.view
    r = view.rect()
    a = r.center()
    b = a + type(a)(40, 30)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
    QTest.mouseMove(view, b)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)
    assert view.new is not None  # 그림 가운데에 상자를 그렸다
    assert [line for line in lines if "cv.box" in line][-1].startswith("[UI] 2B cv.box via=drag pos=")
    n = len(lines)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, r.topLeft() + type(a)(2, 2))
    assert not [line for line in lines[n:] if "cv.box" in line]  # 누르기만 함: 상자 기록 없음
    v.close()


def _positional(w):
    from PySide6.QtWidgets import QAbstractButton

    from app.qt import ui_codes, ui_log

    keys = {ui_log.button_key(b) for b in w.findChildren(QAbstractButton) if not b.property(ui_codes.LATE)}
    return keys, [k for k in keys if k[:1].isdigit() and "-" in k[:5]]


def test_source_check_review_and_project_buttons_have_position_free_names(tmp_path, monkeypatch):
    """②·⑤·프로젝트 화면도 위치 번호(2A-03 등)가 아닌 이름으로 적힌다."""
    from app.qt.main import MainWindow
    from tests.test_qt import _project, _review
    from tests.test_source_check_window_qt import _open

    QApplication.instance() or QApplication([])
    _i, _f, sc = _open(tmp_path / "a", "sc")
    keys, bad = _positional(sc)
    assert not bad and {"confirm_btn", "close_btn"} <= keys
    sc.close()
    _i, _f, rv = _review(tmp_path / "b", monkeypatch)
    keys, bad = _positional(rv)
    assert not bad and {"save_btn", "nav.next", "nav.prev_bad"} <= keys
    rv.close()
    info = _project(tmp_path / "c")
    win = MainWindow(root=tmp_path / "c")
    win.open_project(info.dir)
    keys, bad = _positional(win.project)
    assert not bad and {"next_btn", "step_buttons.review", "project.back"} <= keys
    win.close()


def test_result_viewer_and_region_editor_primary_buttons_have_fixed_names(tmp_path, monkeypatch):
    """9A 머리·닫기 단추와 0F 저장·닫기는 위치 번호(9A-16)·목록 번호(_top_order[9])가 아닌 고정 이름으로 적힌다."""
    from pathlib import Path

    from PySide6.QtWidgets import QAbstractButton

    from app import service
    from app.qt import ui_codes, ui_log
    from app.qt.region_editor import RegionEditor
    from app.qt.results import ResultViewer
    from tests.test_qt import _project, _translated_project

    QApplication.instance() or QApplication([])
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})
    info, fd = _translated_project(tmp_path / "r")
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    rv = ResultViewer([("카드/cards", fd / "translated")])
    keys, bad = _positional(rv)
    assert not bad, bad
    assert {"pdf_btn", "sheet_btn", "import_btn", "edited_btn", "folder_btn", "close_btn", "redo_btn"} <= keys
    rv.close()
    info = _project(tmp_path / "e")
    g = service.project_overview(info.dir)["groups"][0]
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    keys = {ui_log.button_key(b) for b in ed.findChildren(QAbstractButton) if not b.property(ui_codes.LATE)}
    assert {"save_btn", "close_btn"} <= keys
    assert ui_log.button_key(ed.save_btn) == "save_btn" and ui_log.button_key(ed.close_btn) == "close_btn"
    ed.dirty = False
    ed.close()

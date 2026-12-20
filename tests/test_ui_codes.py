"""창 번호 [2B]·Ctrl+D 버튼 코드 디버깅 모드."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def ui():
    from PySide6.QtWidgets import QApplication

    from app.qt import ui_codes

    app = QApplication.instance() or QApplication([])
    u = ui_codes.install(app)
    yield u
    if u.debug:
        u.toggle()


def _key_ctrl_d(w):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    QApplication.sendEvent(w, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier))


def test_every_window_code_is_digit_plus_letter_and_unique():
    from app.qt.ui_codes import WINDOW_CODES

    codes = [c for c, _n in WINDOW_CODES.values()]
    assert all(len(c) == 2 and c[0].isdigit() and c[1].isalpha() and c[1].isupper() for c in codes)
    assert len(codes) == len(set(codes))


def test_window_classes_in_table_exist():
    """표의 이름이 실제 창 클래스와 맞는지 (이름을 바꾸면 번호가 사라지므로)."""
    import importlib
    import inspect
    import pkgutil

    import app.qt as pkg
    from app.qt.ui_codes import WINDOW_CODES

    names = set()
    for m in pkgutil.iter_modules(pkg.__path__):
        mod = importlib.import_module(f"app.qt.{m.name}")
        names |= {n for n, o in inspect.getmembers(mod, inspect.isclass) if o.__module__ == mod.__name__}
    missing = set(WINDOW_CODES) - names - {"QMessageBox", "QProgressDialog"}  # Qt 것
    assert not missing


def test_progress_window_cancel_button_has_a_code(ui):
    """진행 창의 취소 단추가 클릭 기록에 ‘??-00’으로 남지 않는다."""
    from PySide6.QtWidgets import QProgressDialog, QPushButton

    from app.qt.ui_codes import button_code

    d = QProgressDialog("하는 중", "취소", 0, 0)
    assert button_code(d.findChild(QPushButton)) == "0Y-01"
    d.close()


def test_title_gets_code_and_keeps_it_after_retitle(ui):
    from PySide6.QtWidgets import QDialog

    class TermChangesDialog(QDialog):  # 이름으로 번호를 찾는다
        pass

    d = TermChangesDialog()
    d.setWindowTitle("바뀐 용어 반영")
    d.show()
    assert d.windowTitle() == "[3B] 바뀐 용어 반영"
    d.setWindowTitle("바뀐 용어 반영 *")  # 화면이 제목을 다시 써도 번호가 남는다
    assert d.windowTitle() == "[3B] 바뀐 용어 반영 *"
    d.close()


def test_ctrl_d_shows_codes_copies_and_blocks_clicks(ui):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QPushButton, QVBoxLayout

    class SourceCheckDialog(QDialog):
        pass

    d = SourceCheckDialog()
    lay = QVBoxLayout(d)
    a, b = QPushButton("저장"), QPushButton("다음 칸")
    clicks = []
    b.clicked.connect(lambda: clicks.append(1))
    lay.addWidget(a)
    lay.addWidget(b)
    d.show()
    _key_ctrl_d(d)
    assert ui.debug and a.text() == "2A-01" and b.text() == "2A-02"
    QTest.mouseClick(b, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    assert clicks == [] and QGuiApplication.clipboard().text() == "2A-02"
    _key_ctrl_d(d)
    assert not ui.debug and a.text() == "저장" and b.text() == "다음 칸"
    QTest.mouseClick(b, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    assert clicks == [1]
    d.close()


def test_buttons_shown_later_in_debug_mode_get_codes(ui):
    from PySide6.QtWidgets import QDialog, QPushButton, QVBoxLayout

    class ResultViewer(QDialog):
        pass

    d = ResultViewer()
    lay = QVBoxLayout(d)
    lay.addWidget(QPushButton("하나"))
    d.show()
    ui.toggle()
    late = QPushButton("나중")
    lay.addWidget(late)
    late.show()
    assert late.text() == "9A-02"
    ui.toggle()
    assert late.text() == "나중"
    d.close()


def test_debug_mode_blocks_shortcuts(ui):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeySequence, QShortcut
    from PySide6.QtWidgets import QApplication, QDialog

    class RegionEditor(QDialog):
        pass

    d = RegionEditor()
    fired = []
    sc = QShortcut(QKeySequence("Ctrl+S"), d)
    sc.activated.connect(lambda: fired.append(1))
    d.show()
    ui.toggle()
    ev = QEvent(QEvent.Type.Shortcut)
    assert ui.eventFilter(sc, ev) is True  # 디버깅 중에는 단축키 객체로 가는 이벤트를 막는다
    ui.toggle()
    assert ui.eventFilter(sc, ev) is False
    d.close()


def test_late_buttons_are_numbered_after_fixed_buttons():
    """그때그때 생기는 버튼(ui_codes.LATE)이 앞에 끼어도 고정 버튼 번호는 밀리지 않는다
    (카드 보기의 ‘보통·정밀 읽기 결과’ 버튼 때문에 2B-21이 영역마다 다른 버튼이었다)."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout, QWidget

    from app.qt import ui_codes

    QApplication.instance() or QApplication([])

    class CardViewer(QDialog):  # 이름으로 창 번호 2B를 받는다
        pass

    dlg = CardViewer()
    lay = QVBoxLayout(dlg)
    inner = QWidget()
    il = QVBoxLayout(inner)
    a = QPushButton("고정 1")
    il.addWidget(a)
    late = QPushButton("읽은 결과")
    late.setProperty(ui_codes.LATE, True)
    il.addWidget(late)
    lay.addWidget(inner)
    b = QPushButton("고정 2")
    lay.addWidget(b)
    assert [ui_codes.button_code(x) for x in (a, b, late)] == ["2B-01", "2B-02", "2B-03"]
    dlg.deleteLater()


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 디버그 모드: 버튼 크기 유지
def test_debug_mode_keeps_button_width(qapp):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

    from app.qt.ui_codes import UiCodes

    w = QWidget()
    lay = QHBoxLayout(w)
    b = QPushButton("아주 긴 버튼 글자입니다 정말로")
    lay.addWidget(b)
    lay.addStretch(1)
    w.show()
    qapp.processEvents()
    width = b.width()
    ui = UiCodes.__new__(UiCodes)
    ui.debug = True
    ui._label(b)
    qapp.processEvents()
    assert b.text() != "아주 긴 버튼 글자입니다 정말로" and b.width() >= width
    ui._unlabel(b)
    assert b.text() == "아주 긴 버튼 글자입니다 정말로"
    w.close()


# ---------------------------------------------------------------- 디버그 모드: 입력칸·목록 딱지
def test_debug_mode_badges_fields_lists_and_combos(ui):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QComboBox, QDialog, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QSpinBox,
                                   QTableWidget, QVBoxLayout)

    from app.qt import ui_codes

    class ResultViewer(QDialog):  # 9A
        pass

    d = ResultViewer()
    lay = QVBoxLayout(d)
    line, text, spin = QLineEdit(), QPlainTextEdit(), QSpinBox()
    combo, lst, table = QComboBox(), QListWidget(), QTableWidget(2, 2)
    combo.setEditable(True)  # 콤보 안 글자 칸은 따로 세지 않는다
    for w in (line, text, spin, combo, lst, table):
        lay.addWidget(w)
    d.show()
    ui.toggle()

    def badge(w):
        lab = w.findChild(QLabel, ui_codes.BADGE)
        return lab.text() if lab is not None and lab.isVisible() else None

    assert [badge(w) for w in (line, text, spin, combo, lst, table)] == \
        ["9A-E01", "9A-E02", "9A-E03", "9A-C01", "9A-L01", "9A-L02"]
    assert badge(spin.findChild(QLineEdit)) is None and badge(combo.lineEdit()) is None
    lab = lst.findChild(QLabel, ui_codes.BADGE)
    QTest.mouseClick(lab, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert QGuiApplication.clipboard().text() == "9A-L01"
    late = QLineEdit()  # 디버깅 중에 새로 뜬 칸에도 붙는다
    lay.addWidget(late)
    late.show()
    assert badge(late) == "9A-E04"
    ui.toggle()
    QGuiApplication.processEvents()
    assert all(w.findChild(QLabel, ui_codes.BADGE) is None for w in (line, text, spin, combo, lst, table, late))
    d.close()


def test_field_code_outside_coded_window_is_none(qapp):
    from PySide6.QtWidgets import QLineEdit, QVBoxLayout, QWidget

    from app.qt import ui_codes

    w = QWidget()
    e = QLineEdit()
    QVBoxLayout(w).addWidget(e)
    assert ui_codes.field_code(e) is None and ui_codes.field_kind(e) == "E"
    w.deleteLater()


# ---------------------------------------------------------------- 디버그 모드: 그림(I)·칸(P) 딱지
def test_debug_mode_badges_images_and_panels_without_overlap(ui):
    from PySide6.QtCore import QPoint, QRect, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QFrame, QGraphicsView, QGroupBox, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

    from app.qt import ui_codes
    from app.qt.work_layout import panel

    class CardViewer(QDialog):  # 2B
        pass

    d = CardViewer()
    d.resize(400, 600)
    lay = QVBoxLayout(d)
    edit, pic, view = QLineEdit(), QLabel(), QGraphicsView()
    pic.setProperty(ui_codes.IMAGE, True)  # 그림이 아직 없어도 번호를 갖는다
    box, plain, text = QGroupBox("묶음"), QFrame(), QLabel("글")
    QVBoxLayout(box).addWidget(view)
    scroll = QScrollArea()
    scroll.setObjectName("cardview")
    scroll.setWidgetResizable(True)
    scroll.setWidget(pic)
    pan = panel("원문", edit)
    side, body, head = QScrollArea(), QWidget(), QLabel("고치기")  # 제목이 스크롤 칸 안에 있는 칸
    side.setObjectName("panel")
    QVBoxLayout(body).addWidget(head)
    side.setWidget(body)
    for w in (pan, box, scroll, side, plain, text):
        lay.addWidget(w)
    d.show()
    QTest.qWait(20)
    ui.toggle()

    def badge(w):
        return w.findChild(QLabel, ui_codes.BADGE, Qt.FindChildOption.FindDirectChildrenOnly)

    assert [badge(w).text() for w in (pan, box, scroll, view, pic, edit)] == \
        ["2B-P01", "2B-P02", "2B-P03", "2B-I01", "2B-I02", "2B-E01"]
    assert badge(plain) is None and badge(text) is None  # 이름 없는 틀·글자는 칸·그림이 아니다
    rects = [QRect(badge(w).mapTo(d, QPoint(0, 0)), badge(w).size()) for w in (pan, box, scroll, view, pic, edit)]
    assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
    title = pan.findChildren(QLabel)[0]
    assert not QRect(title.mapTo(d, QPoint(0, 0)), title.sizeHint()).intersects(rects[0])  # 제목을 가리지 않는다
    assert badge(side).text() == "2B-P04"
    assert not QRect(head.mapTo(d, QPoint(0, 0)), head.sizeHint()).intersects(
        QRect(badge(side).mapTo(d, QPoint(0, 0)), badge(side).size()))
    QTest.mouseClick(badge(pan), Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert QGuiApplication.clipboard().text() == "2B-P01"
    ui.toggle()
    QGuiApplication.processEvents()
    assert all(badge(w) is None for w in (pan, box, scroll, view, pic, edit))
    d.close()


def test_badges_of_widgets_shown_later_are_placed_after_layout(ui):
    """숨은 폼·다른 쪽(QStackedWidget)의 딱지가 보이는 딱지를 밀지 않고, 나중에 뜨면 그때 제자리를 잡는다."""
    from PySide6.QtCore import QPoint, QRect, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QComboBox, QDialog, QGroupBox, QLabel, QLineEdit, QStackedWidget, QVBoxLayout,
                                   QWidget)

    from app.qt import ui_codes

    class RegionEditor(QDialog):  # 0F
        pass

    def badge(w):
        return w.findChild(QLabel, ui_codes.BADGE, Qt.FindChildOption.FindDirectChildrenOnly)

    d = RegionEditor()
    d.resize(400, 500)
    lay, form, stack = QVBoxLayout(d), QWidget(), QStackedWidget()
    boxes, fields = [QGroupBox("가나다라"), QGroupBox("마바")], [QLineEdit(), QComboBox()]
    fl = QVBoxLayout(form)
    for b, f in zip(boxes, fields):
        QVBoxLayout(b).addWidget(f)
        fl.addWidget(b)
    pics = [QLabel(), QLabel()]
    for p in pics:
        p.setProperty(ui_codes.IMAGE, True)
        stack.addWidget(p)
    lay.addWidget(form)
    lay.addWidget(stack)
    form.hide()
    d.show()
    QTest.qWait(20)
    ui.toggle()
    assert badge(pics[0]).pos() == QPoint(1, 1)  # 숨은 쪽의 딱지에 밀리지 않는다
    form.show()
    QTest.qWait(50)
    assert all(badge(f).pos() == QPoint(1, 1) for f in fields)
    assert all(badge(b).x() > b.fontMetrics().horizontalAdvance(b.title()) for b in boxes)  # 제목 오른쪽
    rects = [QRect(badge(w).mapTo(d, QPoint(0, 0)), badge(w).size()) for w in boxes + fields]
    assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
    ui.toggle()
    d.close()

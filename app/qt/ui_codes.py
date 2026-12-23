"""창 번호와 버튼 코드 (기능을 물을 때 창·버튼을 짧게 가리키려고).

- 창 번호: 숫자 1개 + 알파벳 1개. 숫자는 작업 단계(① 글자 추출 = 1 … ⑥ 한글 넣기 = 6, 결과 보기 = 9),
  0은 단계에 속하지 않는 창(홈·프로젝트 화면·설정 등). 창 제목 앞에 ``[2B] 카드 보기``처럼 붙는다.
- 버튼 코드: ``창 번호-순번`` (예: ``2B-03``). 순번은 그 창(또는 홈·프로젝트 화면) 안 버튼의 만든 순서.
- Ctrl+D: 디버깅 모드. 버튼 글자 대신 버튼 코드를 보이고, 버튼을 누르면 코드만 복사하고 동작은 하지 않는다.
  다시 Ctrl+D를 누르면 원래대로.
- 입력칸·목록 코드: 디버깅 모드에서는 글자 칸·목록·고르기 상자 왼쪽 위에도 노란 딱지로 ``창 번호-종류순번``을 붙인다
  (예: ``9A-E01``). 종류는 E = 글자·숫자 입력칸, C = 고르기 상자(콤보), L = 목록·표·나무. 순번은 종류마다 따로 센다
  (버튼 번호와 섞이지 않게). 딱지를 누르면 코드를 복사한다.
- 그림·칸 코드: 같은 딱지를 그림(I = 카드·영역 그림, 미리 보기)과 칸(P = 테두리로 묶은 칸, 제목 오른쪽에)에도 붙인다
  (예: ``2B-I01``, ``2B-P01``). 그림은 위젯에 속성 IMAGE를 켠 것과 QGraphicsView이다.

- 버튼 클릭 기록: 같은 필터가 누른 버튼을 로그에 ``[UI]`` 한 줄로, 창을 열고 닫은 것과 함께 이벤트 로그에 남긴다 (ui_log).

각 창은 고치지 않는다: 앱 전체 이벤트 필터 하나가 창이 뜰 때 제목을 붙이고 버튼을 바꾼다.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QFrame, QGraphicsView, QGroupBox,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QTextEdit, QToolTip, QWidget,
)

# 클래스 이름 -> (번호, 이름). 문서 표(DESIGN.md ‘창 번호’)와 같게 유지한다.
WINDOW_CODES: dict[str, tuple[str, str]] = {
    "HomePage": ("0A", "홈"),
    "ProjectPage": ("0B", "프로젝트 화면"),
    "NewProjectDialog": ("0C", "새 프로젝트"),
    "AddFilesDialog": ("0D", "파일 넣기"),
    "CardBoxesDialog": ("0E", "카드 자리 직접 그리기"),
    "RegionEditor": ("0F", "영역 지정"),
    "ExcludePagesDialog": ("0G", "뺄 쪽"),
    "SettingsDialog": ("0H", "설정"),
    "LoginDialog": ("0I", "로그인"),
    "ReleaseNotesDialog": ("0J", "릴리스 노트"),
    "LicenseDialog": ("0K", "라이선스"),
    "CutPreviewDialog": ("0L", "자를 자리 미리 보기"),
    "TrashDialog": ("0M", "휴지통"),
    "CardSizeDialog": ("0N", "실제 카드 크기"),
    "GeminiKeysDialog": ("0O", "Gemini 키 관리"),
    "QProgressDialog": ("0Y", "진행 중"),
    "QMessageBox": ("0Z", "알림·질문"),
    "ExtractDialog": ("1A", "글자 추출"),
    "SourceCheckDialog": ("2A", "원문 확인"),
    "CardViewer": ("2B", "카드 보기"),
    "GlossaryReviewDialog": ("3A", "용어집"),
    "TermChangesDialog": ("3B", "바뀐 용어 반영"),
    "TranslateOptionsDialog": ("4A", "번역 시작 (범위·방식)"),
    "TranslationReviewDialog": ("5A", "번역 검수"),
    "FontPlanDialog": ("6A", "한글 글꼴 고르기"),
    "AddFontDialog": ("6B", "글꼴 추가"),
    "ResultViewer": ("9A", "결과 보기"),
    "GroupPickDialog": ("9B", "그룹 고르기"),
    "TestHistoryDialog": ("9C", "시험 기록"),
    "TestCompareDialog": ("9D", "두 시험 비교"),
}
PAGE_CLASSES = ("HomePage", "ProjectPage")  # 메인 창 안의 화면: 메인 창 제목이 지금 화면의 번호를 따른다
ORIG = "_ui_code_orig_text"
ORIG_MIN = "_ui_code_orig_min"  # 디버깅 모드 전 버튼 최소 크기 (끌 때 되돌린다)


def code_of(w: QWidget | None) -> str | None:
    """위젯 클래스(부모 클래스 포함)의 창 번호."""
    if w is None:
        return None
    for cls in type(w).__mro__:
        if cls.__name__ in WINDOW_CODES:
            return WINDOW_CODES[cls.__name__][0]
    return None


def owner_of(w: QWidget) -> QWidget | None:
    """버튼이 속한 번호 있는 화면: 가장 가까운 번호 있는 조상 (메인 창 안이면 홈·프로젝트 화면)."""
    p = w.parentWidget()
    while p is not None:
        if code_of(p):
            return p
        if p.isWindow():  # 번호 없는 창(입력 상자): 바깥 화면 번호를 쓰지 않는다
            return None
        p = p.parentWidget()
    return None


LATE = "ui_code_late"  # 이 속성이 참인 버튼(창이 그때그때 만드는 버튼)은 고정 버튼 뒤에 센다
LAST = "ui_code_last"  # 이 속성이 참인 버튼(떠 있는 단추 등)은 LATE 버튼까지 다 센 맨 뒤에 센다 (다른 번호를 밀지 않게)


def button_code(b: QAbstractButton) -> str:
    """창 번호-순번. 그때그때 생기고 없어지는 버튼(속성 LATE, 예: 카드 보기의 ‘보통 읽기 결과’)은 고정 버튼을 다 센 뒤에
    센다: 그런 버튼이 앞에 끼면 뒤 버튼 번호가 영역마다 2씩 밀려(2B-21이 ‘확정 → 다음 문제’였다가 ‘다음 영역 ▶’이 됨)
    같은 번호가 다른 버튼을 가리켰다."""
    own = owner_of(b)
    if own is None:
        return "??-00"
    buttons = [x for x in own.findChildren(QAbstractButton) if owner_of(x) is own]
    buttons = ([x for x in buttons if not x.property(LATE) and not x.property(LAST)]
               + [x for x in buttons if x.property(LATE) and not x.property(LAST)]
               + [x for x in buttons if x.property(LAST)])
    n = buttons.index(b) + 1 if b in buttons else 0
    return f"{code_of(own)}-{n:02d}"


# 디버깅 모드에서 코드 딱지를 붙일 입력칸·목록: (종류 글자, 클래스들). 위에서부터 먼저 맞는 것.
FIELD_KINDS: tuple[tuple[str, tuple[type, ...]], ...] = (
    ("C", (QComboBox,)),
    ("E", (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox)),
    ("L", (QAbstractItemView,)),
)
IMAGE = "ui_code_image"  # 이 속성이 참인 위젯은 그림(I): 그림이 아직 없어도 번호가 바뀌지 않게 화면이 정해 둔다
BADGE = "_ui_code_badge"  # 딱지 QLabel의 objectName


def _part_kind(w: QWidget) -> str | None:
    """그림이면 I, 테두리로 묶은 칸이면 P. 칸은 묶음 상자와 이름(objectName)을 붙인 틀·스크롤 칸 (모양을 정하려고 붙인 이름)."""
    if w.property(IMAGE) or isinstance(w, QGraphicsView):
        return "I"
    if isinstance(w, QGroupBox):
        return "P"
    named = bool(w.objectName()) and not w.objectName().startswith("qt_")
    return "P" if named and (type(w) is QFrame or isinstance(w, QScrollArea)) else None


def field_kind(w: QWidget) -> str | None:
    """입력칸·목록·그림·칸이면 종류 글자 (E·C·L·I·P). 다른 입력칸 속 부품(숫자 칸·콤보 안의 글자 칸 등)은 None."""
    kind = next((k for k, classes in FIELD_KINDS if isinstance(w, classes)), None) or _part_kind(w)
    if kind is None or w.objectName() == BADGE:
        return None
    p = w.parentWidget()
    while p is not None and not p.isWindow():
        if any(isinstance(p, classes) for _k, classes in FIELD_KINDS):
            return None  # 큰 입력칸의 부품: 큰 칸 하나에만 딱지
        p = p.parentWidget()
    return kind


def field_code(w: QWidget, memo: dict | None = None) -> str | None:
    """입력칸·목록·그림·칸 코드 ``창 번호-종류순번`` (예 9A-E01). 번호 있는 화면 밖이거나 그런 위젯이 아니면 None.
    순번은 버튼처럼 위젯 나무 순서 (LATE·LAST 속성이면 뒤에).
    memo: 창 하나의 위젯에 딱지를 한꺼번에 붙일 때 넘기는 빈 dict. 화면·종류마다 순서 목록을 한 번만 만든다
    (위젯마다 다시 만들면 위젯 수의 제곱: 큰 창을 열 때 0.5초 넘게 멈췄다)."""
    kind = field_kind(w)
    own = owner_of(w) if kind else None
    if own is None:
        return None
    hit = memo.get((id(own), kind)) if memo is not None else None
    if hit is not None and hit[0] is own:
        same = hit[1]
    else:
        same = [x for x in own.findChildren(QWidget) if field_kind(x) == kind and owner_of(x) is own]
        same = ([x for x in same if not x.property(LATE) and not x.property(LAST)]
                + [x for x in same if x.property(LATE) and not x.property(LAST)]
                + [x for x in same if x.property(LAST)])
        if memo is not None:
            memo[(id(own), kind)] = (own, same)
    n = same.index(w) + 1 if w in same else 0
    return f"{code_of(own)}-{kind}{n:02d}"


def _badge_x(w: QWidget) -> int:
    """딱지의 왼쪽 자리: 제목이 있는 칸은 제목 바로 오른쪽 (제목을 가리지 않게), 나머지는 왼쪽 끝."""
    x = 1
    if isinstance(w, QGroupBox):
        x = 16 + w.fontMetrics().horizontalAdvance(w.title())
    elif type(w) is QFrame or isinstance(w, QScrollArea):
        body = w.widget() if isinstance(w, QScrollArea) else w
        lay = body.layout() if body is not None else None
        left = lay.contentsMargins().left() if lay is not None else 0
        while lay is not None and lay.count() and lay.itemAt(0).layout() is not None:  # 제목 줄이 안쪽 배치에 있는 칸
            lay = lay.itemAt(0).layout()
        first = lay.itemAt(0).widget() if lay is not None and lay.count() else None
        if isinstance(first, QLabel) and not first.wordWrap() and not first.property(IMAGE):
            x = left + first.sizeHint().width() + 6
    return x


def titled(code: str, title: str) -> str:
    return title if title.startswith(f"[{code}]") else f"[{code}] {title}"


class UiCodes(QObject):
    """앱 전체 이벤트 필터: 창 제목에 번호, Ctrl+D 디버깅 모드."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self.debug = False
        self._busy = False
        self._later = QTimer(self)  # 디버깅 중 새로 뜬 것: 배치가 끝난 뒤 딱지 자리를 다시 잡는다
        self._later.setSingleShot(True)
        self._later.timeout.connect(self._place_all)
        from app.qt.ui_log import UiLog

        self.clicks = UiLog(self)  # 버튼 클릭 기록 ([UI] 줄)
        app.installEventFilter(self)

    # ---- 창 번호
    def _title(self, w: QWidget):
        if self._busy:
            return
        if type(w).__name__ in PAGE_CLASSES or any(c.__name__ in PAGE_CLASSES for c in type(w).__mro__):
            win, code = w.window(), code_of(w)
            if win is w or not w.isVisible():
                return
        elif w.isWindow():
            win, code = w, code_of(w)
            if code is None and type(w).__name__ == "MainWindow":
                page = self._current_page(w)
                code = code_of(page) if page else None
        else:
            return
        if not code:
            return
        t = win.windowTitle()
        if isinstance(win, QMessageBox) and not t:
            t = WINDOW_CODES["QMessageBox"][1]
        base = t.split("] ", 1)[1] if t.startswith("[") and "] " in t[:6] else t
        new = f"[{code}] {base}"
        if new != t:
            self._busy = True
            try:
                win.setWindowTitle(new)
            finally:
                self._busy = False

    @staticmethod
    def _current_page(win: QWidget) -> QWidget | None:
        for cls in PAGE_CLASSES:
            for p in win.findChildren(QWidget):
                if type(p).__name__ == cls and p.isVisible():
                    return p
        return None

    # ---- 디버깅 모드
    def toggle(self):
        self.debug = not self.debug
        for top in QApplication.topLevelWidgets():
            for b in top.findChildren(QAbstractButton):
                self._label(b) if self.debug else self._unlabel(b)
            memo: dict = {}
            for w in [top] + top.findChildren(QWidget):
                self._badge(w, memo) if self.debug else self._unbadge(w)
        self._place_all()
        QToolTip.showText(QCursor.pos(), "디버깅 모드: 버튼·노란 딱지를 누르면 코드를 복사합니다 (Ctrl+D로 끄기)"
                          if self.debug else "디버깅 모드 끔")

    # ---- 입력칸·목록 딱지 (글자를 바꿀 수 없으니 왼쪽 위에 작은 노란 딱지를 얹는다)
    @staticmethod
    def _badge_of(w: QWidget) -> QLabel | None:
        return w.findChild(QLabel, BADGE, Qt.FindChildOption.FindDirectChildrenOnly)

    def _badge(self, w: QWidget, memo: dict | None = None):
        if not isinstance(w, QWidget) or self._badge_of(w) is not None:
            return
        code = field_code(w, memo)
        if not code:
            return
        lab = QLabel(code, w)
        lab.setObjectName(BADGE)
        lab.setProperty("_ui_code", code)
        lab.setStyleSheet("QLabel#_ui_code_badge { background: #FFE066; color: #1D1D1F; border: 1px solid #B8860B;"
                          " border-radius: 3px; padding: 0px 3px; font-size: 8pt; font-weight: bold; }")
        lab.setToolTip(f"{code} (누르면 복사)")
        lab.setCursor(Qt.CursorShape.PointingHandCursor)
        lab.adjustSize()
        lab.move(1, 1)  # 칸·그림의 자리는 배치가 끝난 뒤 _place_badges가 정한다
        lab.raise_()
        lab.show()

    def _place_badges(self, win: QWidget) -> None:
        """보이는 딱지의 자리를 정한다. 입력칸·목록은 늘 왼쪽 위. 칸·그림은 제목이나 다른 딱지를 피해 오른쪽으로 비킨다
        (바깥 것부터). 숨은 칸은 배치 전이라 자리를 알 수 없다: 뜰 때 다시 부른다 (_later)."""
        taken, movable = [], []
        for lab in win.findChildren(QLabel, BADGE):
            w = lab.parentWidget()
            if w is None or w.window() is not win or not lab.isVisible():
                continue
            if _part_kind(w) and not any(isinstance(w, classes) for _k, classes in FIELD_KINDS):
                depth, up = 0, w.parentWidget()
                while up is not None:
                    depth, up = depth + 1, up.parentWidget()
                movable.append((depth, lab, w))
            else:
                taken.append(QRect(lab.mapTo(win, QPoint(0, 0)), lab.size()))
        for _depth, lab, w in sorted(movable, key=lambda m: m[0]):
            x = _badge_x(w)
            spot = QRect(w.mapTo(win, QPoint(x, 1)), lab.size())
            for r in sorted(taken, key=QRect.left):  # 왼쪽부터 보므로 한 번만 훑으면 된다
                if r.intersects(spot):
                    spot.moveLeft(r.right() + 3)
            at = w.mapFrom(win, spot.topLeft())
            lab.move(at if at.x() + lab.width() <= w.width() else QPoint(1, 1))
            taken.append(QRect(lab.mapTo(win, QPoint(0, 0)), lab.size()))

    def _place_all(self) -> None:
        if self.debug:
            for top in QApplication.topLevelWidgets():
                if top.isVisible():
                    self._place_badges(top)

    def _unbadge(self, w: QWidget):
        lab = self._badge_of(w) if isinstance(w, QWidget) else None
        if lab is not None:
            lab.hide()
            lab.setParent(None)
            lab.deleteLater()

    def _label(self, b: QAbstractButton):
        if b.property(ORIG) is not None:
            return
        code = button_code(b)
        b.setProperty(ORIG, b.text())
        b.setProperty("_ui_code", code)
        # 글자가 짧은 코드로 바뀌어도 버튼 크기는 그대로 (배치가 바뀌어 버튼을 찾기 어렵지 않게)
        b.setProperty(ORIG_MIN, [b.minimumWidth(), b.minimumHeight()])
        hint = b.sizeHint()
        b.setMinimumSize(max(b.minimumWidth(), b.width() if b.isVisible() else 0, hint.width()),
                         max(b.minimumHeight(), hint.height()))
        b.setText(code)

    def _unlabel(self, b: QAbstractButton):
        orig = b.property(ORIG)
        if orig is None:
            return
        if b.text() == b.property("_ui_code"):  # 그 사이 화면이 글자를 바꿨으면 그것을 둔다
            b.setText(orig)
        old = b.property(ORIG_MIN)
        if old:
            b.setMinimumSize(int(old[0]), int(old[1]))
        b.setProperty(ORIG_MIN, None)
        b.setProperty(ORIG, None)
        b.setProperty("_ui_code", None)

    def relabel(self, b: QAbstractButton):
        """디버깅 중 화면이 버튼 글자를 바꿨으면: 바뀐 글자를 원래 글자로 기억하고 다시 코드를 보인다."""
        if self.debug and b.property(ORIG) is not None and b.text() != b.property("_ui_code"):
            b.setProperty(ORIG, b.text())
            b.setText(b.property("_ui_code"))

    def _copy(self, b: QWidget):
        code = b.property("_ui_code") or (button_code(b) if isinstance(b, QAbstractButton) else field_code(b) or "")
        QGuiApplication.clipboard().setText(code)
        QToolTip.showText(QCursor.pos(), f"복사함: {code}")

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt 이름
        t = ev.type()
        if t == QEvent.Type.KeyPress and ev.key() == Qt.Key.Key_D and ev.modifiers() == Qt.KeyboardModifier.ControlModifier:
            if not ev.isAutoRepeat():
                self.toggle()
            return True
        if self.debug and t == QEvent.Type.Shortcut:
            return True  # 단축키(QShortcut·QAction·Alt+글자)로 동작이 실행되지 않게 (단축키 객체는 위젯이 아니다)
        if not self.debug and t in _LOG_TYPES and getattr(self, "clicks", None) is not None:
            self.clicks.on_event(obj, ev, t)  # 디버깅 모드에서는 눌러도 동작하지 않으므로 적지 않는다
        if not isinstance(obj, QWidget):
            return False
        if t in (QEvent.Type.Show, QEvent.Type.Hide) and not ev.spontaneous():  # spontaneous: 최소화·되돌리기
            self.clicks.on_window(obj, t == QEvent.Type.Show)
        if t in (QEvent.Type.Show, QEvent.Type.WindowTitleChange):
            if t == QEvent.Type.Show or obj.isVisible():  # 아직 안 뜬 창은 뜰 때 붙인다 (만들며 제목을 읽는 코드에 영향 없게)
                self._title(obj)
            if t == QEvent.Type.Show and self.debug and obj.objectName() != BADGE:
                for b in ([obj] if isinstance(obj, QAbstractButton) else []) + obj.findChildren(QAbstractButton):
                    self._label(b)
                memo: dict = {}
                for w in [obj] + obj.findChildren(QWidget):
                    self._badge(w, memo)
                self._later.start(0)
            return False
        if self.debug and obj.objectName() == BADGE:  # 딱지: 누르면 코드만 복사
            if t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                if ev.button() == Qt.MouseButton.LeftButton:
                    self._copy(obj)
                return True
            if t == QEvent.Type.MouseButtonRelease:
                return True
        if self.debug and isinstance(obj, QAbstractButton):
            if t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                if ev.button() == Qt.MouseButton.LeftButton:
                    self._copy(obj)
                return True
            if t == QEvent.Type.MouseButtonRelease:
                return True
        if self.debug and t in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) and ev.key() in (
                Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            fw = QApplication.focusWidget()
            if isinstance(fw, QAbstractButton) or ev.key() != Qt.Key.Key_Space:
                return True  # 디버깅 중에는 Enter·Space로도 버튼이 눌리지 않게
        return False


_LOG_TYPES = frozenset((QEvent.Type.Polish, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                        QEvent.Type.MouseButtonDblClick,
                        QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.Shortcut))


def install(app: QApplication) -> UiCodes:
    ui = getattr(app, "_ui_codes", None)
    if ui is None:
        import atexit

        ui = UiCodes(app)
        app._ui_codes = ui

        def _remove():  # 앱이 끝날 때 파이썬 필터를 먼저 뗀다 (끝나는 중에 불리면 Qt가 죽을 수 있다)
            try:
                app.removeEventFilter(ui)
            except RuntimeError:  # 이미 지워진 Qt 객체
                pass

        app.aboutToQuit.connect(_remove)
        atexit.register(_remove)
    return ui

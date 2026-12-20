"""버튼 클릭 기록: 어떤 창에서 무엇을 어떻게(마우스·단축키·키·메뉴) 눌렀는지 로그에 한 줄씩 남긴다.

한 줄 모양 (로거 ``cardtranslater.ui``)::

    [UI] 2B save_btn via=click pos=1234,567 win=1400x880
    [UI] 2B key:Ctrl+S via=shortcut win=1400x880
    [UI] 0B menu:"글자 지우기…" via=menu pos=300,400 win=1100x720
    [UI] 2B cv.box via=drag pos=900,500 win=1400x880

- 창: 창 번호(ui_codes, 예 2B). 번호 없는 창은 ``--``.
- 버튼 이름(위치가 바뀌어도 같게): objectName → 창 객체의 속성 이름(``save_btn``, 사전이면 ``nav_btns.next``) →
  알림·질문 창 단추는 역할과 순번(``msgbox.AcceptRole[0]``) → 마지막으로 버튼 코드(``2B-07``).
  버튼 글자는 적지 않는다 (카드 원문·파일·그룹 이름이 버튼 글자에 들어갈 수 있다). 메뉴 항목은 글자를 적는다
  (메뉴 글자는 모두 고정 문구).
- via: click(마우스) · key(Enter·Space) · shortcut(단축키) · menu(메뉴 항목) · drag(그림에서 상자를 그림) ·
  code(코드가 누름: 다른 동작이 부른 click()).
- pos: 누른 순간의 화면 전체 좌표 (단축키·키는 없음). 클릭 사이 손 이동 거리를 재려고 남긴다.
- 원문·파일 이름은 남기지 않는다.

이벤트 로그(app.eventlog)에도 같은 것을 남긴다 (작업·비용과 시각으로 잇는다. 질의: scripts/events.py ui):
- ui.click: 위의 한 줄과 같은 내용. 알림 창 단추에는 그 창을 띄운 함수(by)도.
- ui.open·ui.close: 창(대화상자)과 홈·프로젝트 화면을 열고 닫은 시각. by = 띄운 함수, helper = 거쳐 간 공통 함수.
  창 제목·문구는 파일 이름이 들어갈 수 있어 남기지 않는다.

각 창은 고치지 않는다: ui_codes의 앱 전체 이벤트 필터가 이 모듈을 부른다.
"""
from __future__ import annotations

import logging
import sys
import time

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QAction, QCursor, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QLineEdit,
                               QMenu, QMessageBox, QPushButton, QWidget)

from app.qt import ui_codes
from app.service import eventlog

log = logging.getLogger("cardtranslater.ui")

LOGGED = "_ui_log_logged"  # 마우스·키로 이미 적은 클릭 (clicked 신호에서 두 번 적지 않게)
HOOKED = "_ui_log_hooked"
RECENT_S = 0.5  # 단축키·키를 누른 뒤 이 안에 생긴 click()은 그 단축키·키가 부른 것으로 본다
OPENED = "_ui_log_opened"  # 열린 창: [번호, 연 시각, 띄운 함수]
BOX_HELPERS = ("show_error", "show_failure", "show_problem", "ask_choice", "_ask_list", "_fail")  # 알림 창을 띄우는 공통 함수
TEXT_MAX = 20


def _win_of(w: QWidget | None) -> tuple[str, QWidget | None]:
    if w is None:
        return "--", None
    own = ui_codes.owner_of(w) if not ui_codes.code_of(w) else w
    code = ui_codes.code_of(own) if own is not None else None
    if code is None:
        code = ui_codes.code_of(w.window())
    if code is None and type(w.window()).__name__ == "MainWindow":  # 메인 창 메뉴: 지금 화면(홈·프로젝트)의 번호
        page = ui_codes.UiCodes._current_page(w.window())
        code = ui_codes.code_of(page) if page is not None else None
    return code or "--", w.window()


def _clean(text: str) -> str:
    t = " ".join(text.replace("&&", "\0").replace("&", "").replace("\0", "&").split())
    t = t.replace('"', "'")
    return t[:TEXT_MAX] + ("…" if len(t) > TEXT_MAX else "")


def _holders(w: QWidget):
    """버튼을 속성으로 들고 있을 만한 객체: 버튼 위 조상들 (창까지)."""
    p = w.parentWidget()
    while p is not None:
        yield p
        if p.isWindow():
            return
        p = p.parentWidget()


def _attr_name(obj: QObject, holders) -> str | None:
    for h in holders:
        try:
            items = vars(h).items()
        except TypeError:
            continue
        for name, v in items:
            if name.startswith("__"):
                continue
            if v is obj:
                return name
            if isinstance(v, dict):
                for i, (k, x) in enumerate(v.items()):
                    if x is obj:  # 사전 열쇠가 이름(nav_btns.next)일 때만 적는다: 원문·파일 이름이 열쇠일 수 있다
                        return f"{name}.{k}" if isinstance(k, str) and k.isidentifier() else f"{name}[{i}]"
            elif isinstance(v, (list, tuple)):
                for i, x in enumerate(v):
                    if x is obj:
                        return f"{name}[{i}]"
    return None


def button_key(b: QAbstractButton) -> str:
    """위치가 바뀌어도 같은 버튼 이름 (모듈 설명 참고)."""
    name = b.objectName()
    if name and not name.startswith("qt_"):
        return name
    attr = _attr_name(b, list(_holders(b)))
    if attr:
        return attr
    parent = b.parentWidget()
    if isinstance(parent, QLineEdit):  # 입력칸의 지우기(×) 단추
        return f"{_attr_name(parent, list(_holders(parent))) or 'edit'}.clear"
    if isinstance(parent, QAbstractItemView) and type(b) is QAbstractButton:  # 표 왼쪽 위 모두 고르기 단추
        return f"{_attr_name(parent, list(_holders(parent))) or 'table'}.corner"
    box = _button_box(b)
    if box is not None:  # 알림·질문 창의 단추: 글자(파일·그룹 이름이 들어갈 수 있음) 대신 역할과 순번
        role = box.buttonRole(b)
        same = [x for x in box.buttons() if box.buttonRole(x) == role]
        kind = "msgbox" if isinstance(box, QMessageBox) or isinstance(b.window(), QMessageBox) else "buttons"
        return f"{kind}.{getattr(role, 'name', str(role))}[{same.index(b) if b in same else 0}]"
    return ui_codes.button_code(b)  # 글자는 적지 않는다 (원문·파일 이름이 버튼 글자에 들어갈 수 있다)


def _button_box(b: QAbstractButton):
    p = b.parentWidget()
    while p is not None:
        if isinstance(p, (QMessageBox, QDialogButtonBox)):
            return p
        if p.isWindow():
            return None
        p = p.parentWidget()
    return None


def write(w: QWidget | None, key: str, via: str, pos: QPoint | None = None) -> None:
    """[UI] 한 줄. 화면이 직접 부르는 기록(그림에서 상자를 그림 등)도 이것을 쓴다."""
    try:
        codes = getattr(QApplication.instance(), "_ui_codes", None)
        if codes is not None and codes.debug:  # Ctrl+D 디버깅 모드: 적지 않는다
            return
        code, win = _win_of(w)
        parts = [f"[UI] {code} {key} via={via}"]
        if pos is not None:
            parts.append(f"pos={pos.x()},{pos.y()}")
        if win is not None:
            parts.append(f"win={win.width()}x{win.height()}")
        log.info(" ".join(parts))
        opened = win.property(OPENED) if isinstance(win, QMessageBox) else None
        eventlog.emit("ui.click", win=code, name=key, via=via, **({"x": pos.x(), "y": pos.y()} if pos is not None else {}),
                      **({"by": opened[2]} if opened else {}))
    except Exception:  # noqa: BLE001 - 기록 때문에 화면 동작이 멈추면 안 된다
        pass


def write_here(w: QWidget, key: str, via: str = "drag") -> None:
    write(w, key, via, QCursor.pos())


def _opener() -> dict:
    """지금 창을 띄우는 함수: {"by", "line", "helper"(공통 함수를 거쳤으면)}. 이벤트 루프가 띄웠으면 빈 사전."""
    helper = None
    for name, line, code in eventlog.app_frames(sys._getframe(1), skip=("app/qt/ui_log.py", "app/qt/ui_codes.py"), limit=12):
        if code.co_name in BOX_HELPERS:
            helper = code.co_name
            continue
        return {"by": name, "line": line, **({"helper": helper} if helper else {})}
    return {"helper": helper} if helper else {}


class UiLog(QObject):
    """ui_codes.UiCodes.eventFilter가 부른다 (디버깅 모드가 아닐 때)."""

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self._shortcut_at = 0.0
        self._key_at = 0.0
        self._menu_skip: tuple[QAction | None, float] = (None, 0.0)  # 단축키로 적은 메뉴 동작 (triggered에서 다시 적지 않게)
        self._menu_last: tuple[QAction | None, float] = (None, 0.0)  # 하위 메뉴 동작은 위 메뉴들도 triggered를 낸다

        self._n_opened = 0

    def on_window(self, w: QWidget, shown: bool) -> None:
        """창·화면이 뜨거나 사라짐 (최소화는 부르지 않는다)."""
        if not eventlog.enabled():
            return
        try:
            if not (isinstance(w, QDialog) and w.isWindow()) and type(w).__name__ not in ui_codes.PAGE_CLASSES:
                return
            now = time.perf_counter()
            win = {"win": ui_codes.code_of(w) or "--", "cls": type(w).__name__}
            opened = w.property(OPENED)
            if shown and not opened:
                self._n_opened += 1
                who = _opener()
                w.setProperty(OPENED, [self._n_opened, now, who.get("by")])
                eventlog.emit("ui.open", n=self._n_opened, **win, **who)
            elif not shown and opened:
                w.setProperty(OPENED, None)
                eventlog.emit("ui.close", n=opened[0], **win, by=opened[2], dur_ms=round((now - opened[1]) * 1000))
        except Exception:  # noqa: BLE001 - 기록 때문에 화면 동작이 멈추면 안 된다
            log.debug("창 기록 실패", exc_info=True)

    # ---- 이벤트 필터에서
    def on_event(self, obj, ev, t) -> None:
        try:
            self._on_event(obj, ev, t)
        except Exception:  # noqa: BLE001 - 기록 때문에 화면 동작이 멈추면 안 된다
            log.debug("클릭 기록 실패", exc_info=True)

    def _on_event(self, obj, ev, t) -> None:
        if t == QEvent.Type.Polish:
            if isinstance(obj, QAbstractButton) and not obj.property(HOOKED):
                obj.setProperty(HOOKED, True)
                obj.clicked.connect(self._on_clicked)
            elif isinstance(obj, QMenu) and not obj.property(HOOKED):
                obj.setProperty(HOOKED, True)
                obj.triggered.connect(self._on_menu)
            return
        if t == QEvent.Type.MouseButtonPress and isinstance(obj, QAbstractButton):
            obj.setProperty(LOGGED, False)
            return
        if t == QEvent.Type.MouseButtonRelease and isinstance(obj, QAbstractButton):
            # 버튼이 처리하기 전에 적는다 (처리 함수가 모달 창을 띄우면 clicked 뒤 기록은 창이 닫힌 뒤가 된다)
            if (ev.button() == Qt.MouseButton.LeftButton and obj.isEnabled() and obj.isDown()
                    and obj.hitButton(ev.position().toPoint())):
                obj.setProperty(LOGGED, True)
                write(obj, button_key(obj), "click", ev.globalPosition().toPoint())
            return
        if t == QEvent.Type.KeyPress and isinstance(obj, QDialog) and not ev.isAutoRepeat():
            # 입력칸 등이 넘긴 Enter·Esc가 창까지 옴: Qt가 기본 단추·Esc 단추를 누르기 전에 적는다
            b = None
            m = ev.modifiers()
            plain = m == Qt.KeyboardModifier.NoModifier or (
                m == Qt.KeyboardModifier.KeypadModifier and ev.key() == Qt.Key.Key_Enter)  # Qt가 기본 단추를 누르는 조건
            if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and plain:
                fw = QApplication.focusWidget()
                if not (isinstance(fw, QPushButton) and (fw.autoDefault() or fw.isDefault())):
                    b = next((x for x in obj.findChildren(QPushButton) if x.isDefault() and x.isVisible()), None)
            elif ev.key() == Qt.Key.Key_Escape and isinstance(obj, QMessageBox):
                b = obj.escapeButton()
            if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
                self._key_at = time.monotonic()
            if isinstance(b, QAbstractButton) and b.isEnabled():
                b.setProperty(LOGGED, True)
                write(b, button_key(b), "key")
            return
        if t == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) \
                and not ev.isAutoRepeat():
            self._key_at = time.monotonic()
            if ev.key() == Qt.Key.Key_Space:
                return
            fw = QApplication.focusWidget()
            if (isinstance(fw, QPushButton) and fw is obj and fw.isEnabled()
                    and (fw.autoDefault() or fw.isDefault())):  # QPushButton이 Enter로 스스로 눌리는 경우만
                fw.setProperty(LOGGED, True)  # Enter로 누른 버튼: 처리하기 전에 적는다
                write(fw, button_key(fw), "key")
            return
        if t == QEvent.Type.KeyRelease and ev.key() == Qt.Key.Key_Space and not ev.isAutoRepeat() \
                and isinstance(obj, QAbstractButton) and obj.isDown() and obj.isEnabled():
            obj.setProperty(LOGGED, True)
            write(obj, button_key(obj), "key")
            return
        if t == QEvent.Type.Shortcut:
            if ev.isAmbiguous():
                return
            self._shortcut_at = time.monotonic()
            if isinstance(obj, QAbstractButton):  # Alt+글자: clicked가 곧 온다
                if obj.isEnabled():
                    obj.setProperty(LOGGED, True)
                    write(obj, button_key(obj), "shortcut")
                return
            if isinstance(obj, (QShortcut, QAction)):
                if not obj.isEnabled():
                    return
                seq = ev.key().toString() if hasattr(ev, "key") else ""
                name = obj.objectName()
                key = name if name and not name.startswith("qt_") else f"key:{seq}"
                parent = obj.parent()
                w = parent if isinstance(parent, QWidget) else QApplication.activeWindow()
                if isinstance(obj, QAction):
                    self._menu_skip = (obj, self._shortcut_at)
                write(w, key, "shortcut")

    # ---- 신호에서 (위에서 못 적은 클릭: 기본 버튼 Enter·코드가 부른 click())
    def _on_clicked(self, *_a) -> None:
        try:
            b = self.sender()
            if not isinstance(b, QAbstractButton):
                return
            if b.property(LOGGED):
                b.setProperty(LOGGED, False)
                return
            if b.autoRepeat() and b.isDown():
                return  # 누르고 있는 동안 반복: 처음 한 번(놓을 때 기록)만
            now = time.monotonic()
            if now - self._shortcut_at < RECENT_S:
                return  # 단축키가 부른 click(): 단축키 줄로 이미 적었다
            via = "key" if now - self._key_at < RECENT_S else "code"
            write(b, button_key(b), via)
        except Exception:  # noqa: BLE001
            log.debug("클릭 기록 실패", exc_info=True)

    def _on_menu(self, action: QAction) -> None:
        try:
            now = time.monotonic()
            if action is self._menu_skip[0] and now - self._menu_skip[1] < RECENT_S:
                self._menu_skip = (None, 0.0)
                return
            if self._menu_last[0] is action and now - self._menu_last[1] < RECENT_S:
                return
            self._menu_last = (action, now)
            menu = self.sender()
            name = action.objectName()
            key = name if name and not name.startswith("qt_") else f'menu:"{_clean(action.text())}"'
            w = menu.parentWidget() if isinstance(menu, QMenu) else None
            while isinstance(w, QMenu):  # 하위 메뉴: 메뉴가 아닌 위젯까지 올라간다
                w = w.parentWidget()
            w = w or QApplication.activeWindow()
            write(w, key, "menu", QCursor.pos())
        except Exception:  # noqa: BLE001
            log.debug("클릭 기록 실패", exc_info=True)

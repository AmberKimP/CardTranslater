"""화면 멈춤 기록: 화면 스레드가 STALL_S 넘게 이벤트를 처리하지 못하면 이벤트 로그에 ui.stall 한 줄.

화면 스레드의 타이머가 BEAT_S마다 시각을 적고, 늦게 온 만큼을 멈춘 시간으로 본다. 멈춘 동안 무엇을 하고 있었는지는
따로 도는 스레드가 화면 스레드의 스택에서 앱 함수 이름만 읽어 둔다 (at: 안쪽부터). win은 멈추기 직전의 창이다. 창이 떠 있어도 이벤트 루프가 돌면
멈춤이 아니다. Windows의 파일 고르기 창은 멈춤으로 잡힐 수 있어 native로 표시한다.
"""
from __future__ import annotations

import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from app.service import eventlog

BEAT_S = 0.1
STALL_S = 0.4
ASLEEP_S = 30.0  # 감시 스레드까지 이만큼 못 돌았으면 멈춤이 아니라 PC 절전
_FILE_DIALOGS = {"getOpenFileName", "getOpenFileNames", "getSaveFileName", "getExistingDirectory"}


class StallWatch(QObject):
    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._gui = threading.get_ident()
        self._beat = self._tick = time.perf_counter()  # _tick: 감시 스레드가 마지막으로 돈 시각
        self._seen: tuple[float, dict] | None = None  # (멈추기 전 마지막 시각, 하던 일)
        self._win = self._active_code()  # 마지막 박자 때의 창: 멈춤이 끝난 뒤에 보면 그 사이 뜬 창(진행 창 0Y)이 적힌다
        self._stop = threading.Event()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_beat)
        self._timer.start(round(BEAT_S * 1000))
        threading.Thread(target=self._sample, name="stall-watch", daemon=True).start()

    def stop(self) -> None:
        self._timer.stop()
        self._stop.set()

    @staticmethod
    def _active_code() -> str:
        from app.qt.ui_log import _win_of

        try:
            return _win_of(QApplication.activeWindow())[0]
        except Exception:  # noqa: BLE001 - 지워지는 중인 창: 기록 때문에 프로그램이 달라지지 않게
            return "--"

    def _on_beat(self) -> None:
        win, self._win = self._win, self._active_code()
        last, self._beat = self._beat, time.perf_counter()
        late = self._beat - last - BEAT_S
        if late < STALL_S or self._beat - self._tick > ASLEEP_S:
            return
        seen, self._seen = self._seen, None
        doing = seen[1] if seen and seen[0] == last else {}  # 없음: 파이썬이 아예 돌지 못함 (긴 C 호출·절전)
        eventlog.emit("ui.stall", dur_ms=round(late * 1000), win=win, **doing)

    def _sample(self) -> None:
        """감시 스레드: 멈춤마다 한 번, 화면 스레드가 하던 일을 읽는다."""
        done = None
        while not self._stop.wait(BEAT_S):
            now, tick = time.perf_counter(), self._tick
            if now - tick > ASLEEP_S:  # 깨어난 뒤 이 스레드가 먼저 돌았다
                self._beat = now
            self._tick = now
            last = self._beat
            if last == done or now - last < STALL_S:
                continue
            done = last
            try:
                frames = eventlog.app_frames(sys._current_frames().get(self._gui))
                self._seen = (last, {"at": [name for name, _line, _code in frames],
                                     **({"native": True} if frames and _FILE_DIALOGS & set(frames[0][2].co_names) else {})})
            except Exception:  # noqa: BLE001 - 기록 때문에 프로그램이 달라지지 않게
                pass


def watch(app: QApplication) -> StallWatch | None:
    """이벤트 로그가 켜져 있으면 지켜보기 시작한다 (앱마다 하나)."""
    if not eventlog.enabled():
        return None
    w = getattr(app, "_stall_watch", None)
    if w is None:
        w = app._stall_watch = StallWatch(app)
        app.aboutToQuit.connect(w.stop)
    return w

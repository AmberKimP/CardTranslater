"""뒤에서 파일 넣기: 파일 넣기(0D)가 첫 시트(이미지 한 장·PDF 첫 쪽)의 카드만 먼저 넣고 영역 지정(0F)을 연 뒤,
나머지 시트를 자르고 붙이는 일을 작업 스레드에서 한다.

- 0D는 start()로 시작하고 창을 닫는다 (쪽 그림 임시 폴더는 이 작업이 맡아 끝나면 지운다).
- 0F는 running(파일 폴더)로 아직 붙이는 중인지 보고, 미리보기(0F-43)를 누르면 진행 창을 띄워 끝나기를 기다린다.
- 프로젝트 화면(0B)은 끝나면 목록을 새로 고치고 알림 한 줄을 보인다. 앱을 닫을 때 ‘작업이 돌고 있음’으로 센다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from app.qt import worker


class ImportRun(QObject):
    """한 번의 뒤에서 넣기. file_dir: 첫 시트를 넣은 파일 (나머지 카드가 붙을 파일)."""

    progress = Signal(object)  # service.ProgressEvent
    finished = Signal(bool, str)  # (잘 끝났나, 알림 한 줄)

    def __init__(self, file_dir: Path, fn: Callable, tmp=None):
        super().__init__()
        self.file_dir = Path(file_dir)
        self.last = None  # 마지막 진행 (진행 창을 늦게 열어도 지금 어디인지 보이게)
        self.done = False
        self.ok = False
        self.message = ""
        self._tmp = tmp  # 0D의 쪽 그림 임시 폴더 (끝나면 지운다)
        self.job = worker.Job(fn)
        self.job.signals.progress.connect(self._on_progress)
        self.job.signals.done.connect(lambda r: self._end(True, str(r or "")))
        self.job.signals.failed.connect(lambda m: self._end(False, m.split("\n\n", 1)[0]))
        self.job.signals.cancelled.connect(lambda: self._end(False, "취소함"))

    def _on_progress(self, ev):
        self.last = ev
        self.progress.emit(ev)

    def _end(self, ok: bool, message: str):
        self.done, self.ok, self.message = True, ok, message
        if self._tmp is not None:
            try:
                self._tmp.cleanup()
            except OSError:  # 쪽 그림을 아직 누가 열고 있으면 그냥 둔다 (임시 폴더)
                pass
            self._tmp = None
        _RUNS.pop(str(self.file_dir), None)
        self.finished.emit(ok, message)

    def cancel(self):
        self.job.cancel()


_RUNS: dict[str, ImportRun] = {}


def start(file_dir: Path, fn: Callable, tmp=None) -> ImportRun:
    """fn(progress=, cancel=)을 작업 스레드에서 돌린다. fn은 알림 한 줄(글)을 돌려준다."""
    run = ImportRun(file_dir, fn, tmp)
    _RUNS[str(run.file_dir)] = run
    worker.start(run.job)
    return run


def running(file_dir: Path | str | None = None) -> ImportRun | None:
    """그 파일에 아직 카드를 붙이는 중인 넣기 (file_dir 없으면 아무거나)."""
    if file_dir is None:
        return next(iter(_RUNS.values()), None)
    return _RUNS.get(str(Path(file_dir)))


def running_count() -> int:
    return len(_RUNS)


def cancel_all() -> None:
    """앱을 닫음(멈추고 닫기): 모든 넣기를 멈춘다. 이벤트 고리가 끝나 _end가 안 불릴 수 있어 임시 폴더도 여기서 지운다
    (작업 스레드가 아직 그 쪽 그림을 열고 있으면 지우지 못한 것은 남는다)."""
    for run in list(_RUNS.values()):
        run.cancel()
        tmp, run._tmp = run._tmp, None
        if tmp is not None:
            try:
                tmp.cleanup()
            except OSError:
                pass


def wait(run: ImportRun | None, timeout_s: float = 60.0) -> bool:
    """끝날 때까지 화면 이벤트를 돌리며 기다린다 (시험·닫기 전에). 끝났으면 True."""
    import time

    from PySide6.QtCore import QThreadPool
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + timeout_s
    while run is not None and not run.done and time.monotonic() < end:
        QThreadPool.globalInstance().waitForDone(20)
        QApplication.processEvents()
    return run is None or run.done

"""긴 작업을 작업 스레드에서 돌리고 진행률·결과를 Signal로 화면 스레드에 넘긴다.

service 함수의 progress 콜백(ProgressEvent)과 CancelToken을 그대로 쓴다.
"""

from __future__ import annotations

import gc
import logging
import time
import traceback
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import QProgressDialog, QWidget

from app import service
from app.service import eventlog

WAIT_NOTE_AFTER_S = 15  # 진행 창: 진행 소식 없이 이만큼 지나면 기다린 시간을 붙인다

log = logging.getLogger("cardtranslater.job")


class JobSignals(QObject):
    progress = Signal(object)  # service.ProgressEvent
    done = Signal(object)  # 결과
    failed = Signal(str)  # 오류 메시지
    cancelled = Signal()


class Job(QRunnable):
    """fn(*args, progress=..., cancel=..., **kwargs)를 작업 스레드에서 부른다.
    with_progress=False면 progress·cancel 인자를 넘기지 않는다 (진행률이 없는 함수).
    chime=False면 오래 걸려도 끝 소리를 내지 않는다 (다음 작업이 바로 이어지는 중간 작업, 여러 작업으로 나눠 하는 일의 한 조각).
    secret_args=True면 인자를 로그에 남기지 않는다 (API 키처럼 가려야 하는 값: 형식이 틀린 키도 그대로 새지 않게)."""

    source = "gui"  # 이벤트 로그: 어디서 시작한 작업인가

    def __init__(self, fn: Callable, *args, with_progress: bool = True, secret_args: bool = False, chime: bool = True,
                 quiet: bool = False, **kwargs):
        super().__init__()
        if quiet and with_progress:  # 조용한 길은 progress·cancel을 넘기지 않는다: 섞으면 TypeError가 숨는다
            raise ValueError("quiet=True는 with_progress=False인 작업에만 씁니다")
        self.quiet = quiet  # True면 이벤트 로그 작업 기록·INFO 줄·오류 스택을 남기지 않는다 (글을 고칠 때마다 저절로 그리는 짧은 일)
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.with_progress = with_progress
        self.secret_args = secret_args
        self.chime = chime
        self.since: float | None = None  # 끝 소리를 정할 때 걸린 시간을 재는 시작 (앞 작업에 이어지는 일이면 앞 작업의 시작)
        self.queued_at: float | None = None  # start()가 줄에 세운 시각 (스레드를 기다린 시간을 잰다)
        self.signals = JobSignals()
        self.token = service.CancelToken()
        self.setAutoDelete(False)

    def run(self) -> None:
        name = getattr(self.fn, "__name__", str(self.fn))
        t0 = time.monotonic()
        if self.quiet:
            self._run_quiet(name)
            return
        log.info("작업 시작: %s %s", name, self._describe())
        last = [""]

        def progress(ev):
            msg = getattr(ev, "message", "") or getattr(ev, "stage", "")
            if msg and msg != last[0]:  # 같은 문구가 계속 오면 한 번만
                last[0] = msg
                log.debug("  %s: [%s %s/%s] %s", name, ev.stage, ev.done, ev.total, msg)
            eventlog.progress(ev)
            self.signals.progress.emit(ev)

        try:
            kw = dict(self.kwargs)
            if self.with_progress:
                kw.update(progress=progress, cancel=self.token)
            with eventlog.job(name, self.source, hide=self.secret_args, **self._event_fields()) as op:
                result = self.fn(*self.args, **kw)
                op.result(result)
        except service.Cancelled:
            log.info("작업 취소: %s (%.1f초)", name, time.monotonic() - t0)
            service.log_job_time(name, time.monotonic() - t0, "취소")
            self.signals.cancelled.emit()
            return
        except Exception as e:  # noqa: BLE001 - 화면에 보여 준다
            log.error("작업 실패: %s (%.1f초) %s", name, time.monotonic() - t0, self._describe(),
                      exc_info=True)
            service.log_job_time(name, time.monotonic() - t0, f"실패: {type(e).__name__}")
            self.signals.failed.emit(f"{e}\n\n{traceback.format_exc(limit=3)}")
            return
        log.info("작업 끝: %s (%.1f초) → %s", name, time.monotonic() - t0, _brief(result, hide=self.secret_args))
        service.log_job_time(name, time.monotonic() - t0, _state_of(result))
        self.signals.done.emit(result)

    def _run_quiet(self, name: str) -> None:
        """조용한 실행: 인자(카드 글이 들어 있을 수 있음)와 스택은 남기지 않고 DEBUG에 이름·시간만."""
        t0 = time.monotonic()
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as e:  # noqa: BLE001 - 화면이 알린다
            log.debug("조용한 작업 실패: %s (%.1f초) %s", name, time.monotonic() - t0, type(e).__name__)
            self.signals.failed.emit(f"{e}")
            return
        log.debug("조용한 작업 끝: %s (%.1f초)", name, time.monotonic() - t0)
        self.signals.done.emit(result)

    def cancel(self) -> None:
        self.token.cancel()

    def _event_fields(self) -> dict:
        """이벤트 로그의 시작 줄: 줄 서서 기다린 시간, 대상, 작업을 가르는 선택 (내용은 넣지 않는다)."""
        out = {"queue_ms": round((time.perf_counter() - self.queued_at) * 1000) if self.queued_at else 0}
        if not self.secret_args:
            if self.args and isinstance(self.args[0], Path):
                out.update(eventlog.where(self.args[0]))
            out.update((k, v) for k, v in self.kwargs.items()
                       if k in ("engine", "mode", "redo", "stale", "workers", "accept_issues"))
            if slot := self.kwargs.get("model"):  # 고른 자리일 뿐 실제 모델이 아니다 (Gemini도 ‘sonnet’으로 넘긴다)
                out["model_slot"] = {"sonnet": "cheap", "opus": "strong"}.get(slot, slot)
            files = self.kwargs.get("files")
            if isinstance(files, (list, tuple)):
                out["files"] = len(files)
        return out

    def _describe(self) -> str:
        if self.secret_args:
            return f"(인자 {len(self.args) + len(self.kwargs)}개 가림)"
        return _describe(self.args, self.kwargs)


def _state_of(result) -> str:
    """결과의 상태 (done·paused·blocked 등). 없으면 ‘끝’."""
    st = getattr(result, "state", None)
    if st is None and isinstance(result, dict):
        st = result.get("state")
    if st is None and getattr(result, "ok", None) is False:  # EraseResult 등
        return f"실패: {getattr(result, 'error', '') or 'ok=False'}"
    return str(st) if st else "끝"


def _cut(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit] + "…"


def _brief(x, limit: int = 300, hide: bool = False) -> str:
    """로그에 적을 값 한 토막. 글은 카드 원문·번역문일 수 있어 길이만, 묶음은 개수만, 결과 객체는 상태·숫자만 적는다
    (이 로그는 ‘로그 묶어서 저장’으로 밖에 나간다. PRD: 원문은 넣지 않는다)."""
    if x is None or isinstance(x, (bool, int, float)):
        return repr(x)
    if isinstance(x, Path):
        return _cut(str(x), limit)
    if isinstance(x, str):
        return f"글 {len(x)}자"
    if isinstance(x, (list, tuple, set, frozenset)):
        if x and all(isinstance(v, Path) for v in x):
            return _cut("[" + ", ".join(v.name for v in x) + "]", limit)
        return f"{len(x)}개"
    info = {k: v for k, v in eventlog.summary(x, hide).items() if v is not None}
    if isinstance(x, dict) and not info:
        return f"{len(x)}개"
    text = eventlog.hide_outside(", ".join(f"{k}={v}" for k, v in info.items()), log_line=True)  # 자르기 전에 가린다
    return _cut(f"{type(x).__name__}({text})", limit)


CHOICES = ("engine", "model", "mode")  # 코드가 정한 이름이라 글 그대로 적어도 되는 인자


def _describe(args, kwargs) -> str:
    parts = [_brief(a, 120) for a in args]
    parts += [f"{k}={v if k in CHOICES and isinstance(v, str) else _brief(v, 120)}" for k, v in kwargs.items()]
    return "(" + ", ".join(parts) + ")"


GC_EVERY_MS = 500


def collect_due() -> None:
    """쓰레기 수집을 할 때가 된 세대만 한다 (파이썬이 저절로 할 때와 같은 문턱값). 화면 스레드에서만 부른다."""
    for gen, limit in reversed(list(enumerate(gc.get_threshold()))):
        if limit and gc.get_count()[gen] > limit:
            gc.collect(gen)
            return


def collect_on_gui_thread(app: QObject) -> QTimer:
    """쓰레기 수집을 화면 스레드에서만 하게 한다. 파이썬의 자동 수집은 그때 돌던 스레드에서 일어나, 작업 스레드가
    버려진 창(Qt 객체)을 지우다 프로그램이 통째로 죽을 수 있다 (0xC0000005: 검증 엑셀을 만들던 스레드에서 재현)."""
    gc.disable()
    timer = QTimer(app)
    timer.timeout.connect(collect_due)
    timer.start(GC_EVERY_MS)
    return timer


_running: set[Job] = set()  # 끝나기 전에 가비지 컬렉션되지 않게


def running_count(quiet: bool = True) -> int:
    """지금 작업 스레드에서 도는(또는 줄 선) 작업 수. quiet=False면 조용한 작업(화면용 짧은 읽기: 홈 목록의 다음 할 일,
    미리 보기)은 세지 않는다 (창을 닫을 때 ‘진행 중인 작업’으로 묻지 않게)."""
    return len(_running) if quiet else sum(1 for j in _running if not j.quiet)


def start(job: Job) -> Job:
    _running.add(job)
    for sig in (job.signals.done, job.signals.failed, job.signals.cancelled):
        sig.connect(lambda *_a, j=job: _running.discard(j))
    t0 = time.monotonic() if job.since is None else job.since
    if job.chime:
        job.signals.done.connect(lambda r=None, t=t0: is_complete(r) and _done_sound(time.monotonic() - t))
    job.queued_at = time.perf_counter()
    QThreadPool.globalInstance().start(job)
    return job


INCOMPLETE_STATES = frozenset(("paused", "blocked", "failed", "cancelled", "waiting_batch", "needs_confirmation",
                               "icons_review"))  # icons_review: ③을 눌렀지만 아이콘부터 정해야 해 용어 후보를 만들지 않음


def is_complete(result) -> bool:
    """작업이 정말 다 끝났나. 한도로 멈춤·막힘·취소·확인 필요도 예외 없이 done 신호로 오므로 결과의 상태를 본다.
    추출은 실패하거나 남은 카드가 있어도 상태가 done이라 파일마다의 수도 본다."""
    st = result.get("state") if isinstance(result, dict) else getattr(result, "state", None)
    if st in INCOMPLETE_STATES or getattr(result, "ok", None) is False:
        return False
    files = getattr(result, "files", None)
    return not (isinstance(files, list)
                and any(isinstance(f, dict) and (f.get("failed") or f.get("remaining")) for f in files))


def chime_all_done(started: float, last: Job | None = None) -> None:
    """뒤에서 여러 작업으로 나눠 한 일(chime=False인 작업들)이 모두 끝남: started(time.monotonic())부터 오래 걸렸으면 소리 한 번.
    다른 작업(예: 화면의 번역)이 아직 돌고 있으면 내지 않는다: 그 작업이 끝난 것처럼 들린다.
    last: 방금 끝난 마지막 작업 (아직 _running에 남아 있을 수 있어 세지 않는다)."""
    if any(j is not last and not j.quiet for j in _running):  # 조용한 작업(화면용 짧은 읽기)은 세지 않는다
        return
    _done_sound(time.monotonic() - started)


def _done_sound(elapsed: float) -> None:
    """오래(5초 넘게) 걸린 작업이 잘 끝나면 소리 (실패·취소는 소리 없음)."""
    if elapsed >= service.DONE_SOUND_MIN_S:
        from app.qt import sound

        sound.play_done()


def run_with_dialog(parent: QWidget | None, title: str, job: Job,
                    on_done: Callable[[object], None], on_failed: Callable[[str], None] | None = None,
                    cancellable: bool = True, on_cancelled: Callable[[], None] | None = None) -> Job:
    """진행률 창(취소 버튼 포함)을 띄우고 job을 돌린다. 진행률이 없는 작업은 막대가 계속 움직인다."""
    dlg = QProgressDialog(title, "취소", 0, 0, parent)
    dlg.setMinimumWidth(440)
    if not cancellable:
        dlg.setCancelButton(None)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)

    # 오래 소식이 없으면 기다린 시간을 붙인다: AI가 답을 붙잡고 있는 몇 분 동안 창이 멈춘 것처럼 보였다
    # (Gemini 번역 한 묶음이 시간 초과 300초까지 아무 표시 없이 기다림, 2026-12-23)
    from PySide6.QtCore import QElapsedTimer

    label = {"text": title}
    since = QElapsedTimer()
    since.start()
    tick = QTimer(dlg)

    def show_wait():
        s = since.elapsed() // 1000
        if s >= WAIT_NOTE_AFTER_S:
            more = " · 취소할 수 있습니다" if cancellable else ""
            dlg.setLabelText(f"{label['text']}\n({s // 60}분 {s % 60:02d}초째 기다리는 중{more})"
                             if s >= 60 else f"{label['text']}\n({s}초째 기다리는 중{more})")

    tick.timeout.connect(show_wait)
    tick.start(1000)

    def on_progress(ev):
        dlg.setMaximum(max(ev.total, 1))
        dlg.setValue(min(ev.done, ev.total))
        label["text"] = ev.message or ev.stage
        since.restart()
        dlg.setLabelText(label["text"])

    def finish():
        tick.stop()
        dlg.reset()
        dlg.close()

    job.signals.progress.connect(on_progress)
    job.signals.done.connect(lambda r: (finish(), on_done(r)))
    job.signals.failed.connect(lambda m: (finish(), (on_failed or (lambda _m: None))(m)))
    job.signals.cancelled.connect(lambda: (finish(), on_cancelled and on_cancelled()))
    dlg.canceled.connect(job.cancel)
    dlg.show()
    return start(job)


def call_waiting(parent: QWidget | None, title: str, fn: Callable, *args, **kwargs):
    """fn(*args, **kwargs)를 작업 스레드에서 부르고, 끝날 때까지 진행 창(취소 없음)을 띄운 채 기다려 그 값을 돌려준다.
    fn이 낸 예외는 그대로 다시 낸다. 화면 흐름이 값을 바로 써야 하는 짧은 일(사진 여러 장 재기 등)에서
    화면이 멈추지 않게 할 때 쓴다. 기다리는 동안 진행 창은 Esc·닫기로 닫히지 않고 다른 창은 눌리지 않는다: 닫혀 버리면 부른 창의 확인·취소를 다시 눌러 같은 일을 두 번 하거나 취소가 확인으로 바뀐다."""
    from PySide6.QtCore import QEventLoop

    def caught():
        try:
            return True, fn(*args, **kwargs)
        except (ValueError, OSError) as e:  # 부른 쪽이 알리는 예상한 실패
            return False, e
        except BaseException as e:  # noqa: BLE001 - 화면 스레드에서 다시 낸다 (예상 못 한 것은 로그에 남긴다)
            log.error("작업 실패: %s", getattr(fn, "__name__", fn), exc_info=True)
            return False, e

    loop = QEventLoop(parent)
    out: list = []
    dlg = _StayingProgress(title, parent)  # 앱 전체 모달: 기다리는 동안 다른 창은 눌리지 않는다

    def finished(r) -> None:
        out.append(r)
        loop.quit()

    caught.__name__ = getattr(fn, "__name__", "call")
    job = Job(caught, with_progress=False, chime=False)
    job.signals.done.connect(finished)
    job.signals.failed.connect(lambda m: finished((False, RuntimeError(m))))
    dlg.show()
    try:
        start(job)
        if not out:
            loop.exec()
    finally:
        dlg.done_waiting()
    ok, value = out[0]
    if not ok:
        raise value
    return value


class _StayingProgress(QProgressDialog):
    """call_waiting의 진행 창: 일이 끝날 때까지 Esc·닫기 단추로 닫히지 않는다 (취소 단추 없음)."""

    def __init__(self, title: str, parent: QWidget | None):
        super().__init__(title, None, 0, 0, parent)
        self._waiting = True
        self.setCancelButton(None)
        self.setMinimumWidth(440)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumDuration(0)
        self.setAutoClose(False)
        self.setAutoReset(False)

    def reject(self) -> None:  # Esc
        if not self._waiting:
            super().reject()

    def closeEvent(self, ev) -> None:  # noqa: N802 - Qt 이름 (창 닫기 단추)
        if self._waiting:
            ev.ignore()
        else:
            super().closeEvent(ev)

    def done_waiting(self) -> None:
        self._waiting = False
        self.reset()
        self.close()
        self.deleteLater()

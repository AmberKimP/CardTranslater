"""app/qt/worker.py: 작업 스레드 Job의 신호(done·failed·cancelled·progress), 취소 토큰, 결과 요약 도우미,
start()의 보관·정리, run_with_dialog의 진행률 창. 실제 Claude·API 호출 없음 (가짜 함수만)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool  # noqa: E402
from PySide6.QtWidgets import QProgressDialog, QPushButton  # noqa: E402

from app import service  # noqa: E402
from app.qt import worker  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture()
def times(monkeypatch):
    """service.log_job_time에 남는 (작업 이름, 상태)를 모은다 (실제 시간 기록 파일은 건드리지 않는다)."""
    got: list[tuple[str, str]] = []
    monkeypatch.setattr(service, "log_job_time", lambda name, secs, state: got.append((name, state)))
    return got


def _listen(job: worker.Job) -> dict:
    ev = {"progress": [], "done": [], "failed": [], "cancelled": 0}
    job.signals.progress.connect(ev["progress"].append)
    job.signals.done.connect(ev["done"].append)
    job.signals.failed.connect(ev["failed"].append)
    job.signals.cancelled.connect(lambda: ev.__setitem__("cancelled", ev["cancelled"] + 1))
    return ev


def test_job_done_signal_carries_result_and_forwards_progress(times):
    """잘 끝나면 done에 결과가, 진행 알림은 progress로 그대로 넘어가고, 작업 시간 기록의 상태는 ‘끝’이다."""
    def fn(n, progress=None, cancel=None):
        assert isinstance(cancel, service.CancelToken)
        progress(service.ProgressEvent("erase", 1, 2, "1쪽 지우는 중"))
        return n + 1

    job = worker.Job(fn, 41)
    ev = _listen(job)
    job.run()
    assert ev["done"] == [42] and ev["failed"] == [] and ev["cancelled"] == 0
    assert [e.message for e in ev["progress"]] == ["1쪽 지우는 중"]
    assert times == [("fn", "끝")]


def test_job_without_progress_does_not_pass_progress_or_cancel_kwargs(times):
    """with_progress=False면 progress·cancel 인자를 넘기지 않고 kwargs는 그대로 넘긴다."""
    seen = {}

    def plain(a, b=0):
        seen.update(a=a, b=b)
        return "ok"

    job = worker.Job(plain, 1, with_progress=False, b=2)
    ev = _listen(job)
    job.run()
    assert seen == {"a": 1, "b": 2} and ev["done"] == ["ok"]


def test_job_failure_emits_failed_with_message_and_traceback(times):
    """예외는 밖으로 새지 않고 failed로 ‘메시지 + 추적’ 문자열이 간다. done은 오지 않는다."""
    def boom():
        raise ValueError("일부러 낸 오류")

    job = worker.Job(boom, with_progress=False)
    ev = _listen(job)
    job.run()
    assert ev["done"] == [] and ev["cancelled"] == 0 and len(ev["failed"]) == 1
    assert ev["failed"][0].startswith("일부러 낸 오류") and "ValueError" in ev["failed"][0]
    assert times == [("boom", "실패: ValueError")]


def test_job_cancelled_exception_emits_cancelled_only(times):
    """작업이 Cancelled를 내면 cancelled 신호만 오고 failed·done은 없다."""
    def stopper():
        raise service.Cancelled()

    job = worker.Job(stopper, with_progress=False)
    ev = _listen(job)
    job.run()
    assert ev["cancelled"] == 1 and ev["done"] == [] and ev["failed"] == []
    assert times == [("stopper", "취소")]


def test_job_cancel_sets_token_seen_by_the_function(times):
    """job.cancel()은 fn이 받은 cancel 토큰을 켠다: 다음 확인 지점(check)에서 멈추면 cancelled."""
    def long_job(progress=None, cancel=None):
        cancel.check()
        return "끝까지 감"

    job = worker.Job(long_job)
    assert not job.token.cancelled
    job.cancel()
    assert job.token.cancelled
    ev = _listen(job)
    job.run()
    assert ev["cancelled"] == 1 and ev["done"] == []


def test_job_state_of_result_goes_to_time_log(times):
    """결과의 state(dict·객체)가 작업 시간 기록에 남는다."""
    worker.Job(lambda: {"state": "paused"}, with_progress=False).run()
    assert times[-1][1] == "paused"


def test_state_of_variants():
    """_state_of: state 속성·dict 키, ok=False(error 문구), 아무것도 없으면 ‘끝’."""
    class R:
        state = "blocked"

    class Bad:
        ok = False
        error = "PDF 오류"

    class BadNoText:
        ok = False

    assert worker._state_of(R()) == "blocked"
    assert worker._state_of({"state": "done"}) == "done"
    assert worker._state_of(Bad()) == "실패: PDF 오류"
    assert worker._state_of(BadNoText()) == "실패: ok=False"
    assert worker._state_of(None) == "끝" and worker._state_of({"x": 1}) == "끝"


def test_brief_and_describe_keep_numbers_and_paths_only():
    """글은 길이만, 묶음은 개수만. 숫자·경로와 코드가 정한 선택(engine 등)은 그대로, 긴 경로는 …으로 자른다."""
    cut = worker._brief(Path("x" * 500), 20)
    assert len(cut) == 21 and cut.endswith("…")
    text = worker._describe((1, None, "가나", Path("p")), {"k": [1, 2], "engine": "api", "files": [Path("a/b"), Path("c")]})
    assert text == "(1, None, 글 2자, p, k=2개, engine=api, files=[b, c])"
    assert worker._brief({"원문": "번역"}) == "1개" and worker._brief({"state": "done", "글": "가"}) == "dict(state=done)"


def test_card_text_never_reaches_the_log(caplog):
    """작업의 인자·결과에 든 카드 원문·번역문은 사람이 읽는 로그에 남지 않는다 (‘로그 묶어서 저장’으로 밖에 나간다)."""
    res = service.RereadResult("done", source="비밀원문", note="비밀메모", spent_usd=0.25)
    for out in (res, "비밀글", ["비밀칸"], {"비밀키": "비밀값"}, {"state": "done", "source": "비밀원문"}):
        job = worker.Job(lambda *_a, _out=out, **_k: _out, "비밀인자", ["비밀목록"], text="비밀번역", with_progress=False)
        with caplog.at_level("DEBUG", logger="cardtranslater"):
            job.run()
    assert caplog.text.count("작업 끝") == 5 and "비밀" not in caplog.text
    assert "RereadResult(spent_usd=0.25, state=done)" in caplog.text


def test_secret_args_are_hidden_in_description():
    """secret_args=True면 인자 값이 설명에 없고 개수만 남는다."""
    job = worker.Job(lambda *a, **k: None, "AIzaSECRET", token="TOPSECRET", with_progress=False, secret_args=True)
    assert job._describe() == "(인자 2개 가림)"
    assert "SECRET" not in job._describe()
    open_job = worker.Job(lambda *a, **k: None, Path("보임"), with_progress=False)
    assert "보임" in open_job._describe()


def test_start_keeps_job_until_finished_then_releases(qapp, times, monkeypatch):
    """start()는 끝나기 전까지 job을 붙잡아 두고(_running), 끝나면(성공·실패 모두) 놓는다."""
    monkeypatch.setattr(worker, "_done_sound", lambda elapsed: None)
    ok = worker.start(worker.Job(lambda: 1, with_progress=False))
    bad = worker.start(worker.Job(lambda: 1 / 0, with_progress=False))
    QThreadPool.globalInstance().waitForDone(5000)
    qapp.processEvents()
    assert ok not in worker._running and bad not in worker._running


def test_garbage_is_collected_only_on_the_gui_thread(qapp):
    """작업 스레드의 자동 쓰레기 수집이 버려진 창을 지우면 프로그램이 통째로 죽는다 (0xC0000005)."""
    import gc
    import threading
    import time

    from PySide6.QtTest import QTest

    where = []

    class Loop:
        def __init__(self):
            self.me = self

        def __del__(self):
            where.append(threading.get_ident())

    was = gc.isenabled()
    gc.enable()
    timer = worker.collect_on_gui_thread(qapp)
    try:
        worker.start(worker.Job(lambda: len([Loop() for _ in range(5000)]), with_progress=False))
        QThreadPool.globalInstance().waitForDone(5000)
        assert where == []
        end = time.monotonic() + 10
        while not where and time.monotonic() < end:
            QTest.qWait(50)
        assert set(where) == {threading.get_ident()}
    finally:
        timer.stop()
        timer.deleteLater()
        if was:
            gc.enable()


def test_start_registers_job_before_it_runs(qapp, monkeypatch):
    """스레드 풀에 넘기기 전에 _running에 넣는다 (가비지 컬렉션 방지)."""
    started = []

    class FakePool:
        @staticmethod
        def globalInstance():
            return type("P", (), {"start": staticmethod(started.append)})()

    monkeypatch.setattr(worker, "QThreadPool", FakePool)
    job = worker.Job(lambda: 1, with_progress=False)
    assert worker.start(job) is job
    assert started == [job] and job in worker._running
    worker._running.discard(job)


def test_run_with_dialog_done_updates_progress_and_calls_on_done(qapp, times, monkeypatch):
    """진행 알림은 창의 최댓값·값·글에 나타나고, 끝나면 창이 닫히고 on_done이 결과를 받는다."""
    monkeypatch.setattr(worker, "start", lambda job: job)  # 스레드 없이 직접 돌린다
    made = []

    class Dlg(QProgressDialog):
        def __init__(self, *a):
            super().__init__(*a)
            made.append(self)

    monkeypatch.setattr(worker, "QProgressDialog", Dlg)

    def fn(progress=None, cancel=None):
        progress(service.ProgressEvent("erase", 1, 4, "1쪽"))
        seen.append((made[0].maximum(), made[0].value(), made[0].labelText()))
        return "결과"

    seen: list = []
    got = []
    job = worker.Job(fn)
    assert worker.run_with_dialog(None, "지우는 중", job, got.append) is job
    dlg = made[0]
    assert dlg.windowTitle().removeprefix("[0Y] ") == "지우는 중" and dlg.isVisible()
    job.run()
    assert seen == [(4, 1, "1쪽")] and got == ["결과"] and not dlg.isVisible()


def test_run_with_dialog_failed_and_cancelled_callbacks(qapp, times, monkeypatch):
    """실패는 on_failed(메시지), 취소는 on_cancelled(): 둘 다 창을 닫는다. on_failed가 없어도 죽지 않는다."""
    monkeypatch.setattr(worker, "start", lambda job: job)
    made = []

    class Dlg(QProgressDialog):
        def __init__(self, *a):
            super().__init__(*a)
            made.append(self)

    monkeypatch.setattr(worker, "QProgressDialog", Dlg)
    msgs, cancelled = [], []

    def boom():
        raise RuntimeError("실패했다")

    job = worker.Job(boom, with_progress=False)
    worker.run_with_dialog(None, "작업", job, lambda r: pytest.fail("done이 오면 안 된다"),
                           on_failed=msgs.append, on_cancelled=lambda: cancelled.append(1))
    job.run()
    assert len(msgs) == 1 and msgs[0].startswith("실패했다") and cancelled == [] and not made[0].isVisible()

    def stop():
        raise service.Cancelled()

    job2 = worker.Job(stop, with_progress=False)
    worker.run_with_dialog(None, "작업", job2, lambda r: pytest.fail("done이 오면 안 된다"),
                           on_failed=msgs.append, on_cancelled=lambda: cancelled.append(1))
    job2.run()
    assert cancelled == [1] and len(msgs) == 1 and not made[1].isVisible()

    job3 = worker.Job(boom, with_progress=False)  # on_failed 없음
    worker.run_with_dialog(None, "작업", job3, lambda r: None)
    job3.run()
    assert not made[2].isVisible()


def test_run_with_dialog_cancel_button_cancels_job_and_can_be_removed(qapp, monkeypatch):
    """창의 취소는 job.cancel()로 이어지고, cancellable=False면 취소 버튼이 없다."""
    monkeypatch.setattr(worker, "start", lambda job: job)
    made = []

    class Dlg(QProgressDialog):
        def __init__(self, *a):
            super().__init__(*a)
            made.append(self)

    monkeypatch.setattr(worker, "QProgressDialog", Dlg)
    job = worker.Job(lambda: 1, with_progress=False)
    worker.run_with_dialog(None, "작업", job, lambda r: None)
    assert not job.token.cancelled
    made[0].canceled.emit()
    assert job.token.cancelled
    made[0].close()

    fixed = worker.Job(lambda: 1, with_progress=False)
    worker.run_with_dialog(None, "작업", fixed, lambda r: None, cancellable=False)
    assert made[0].findChildren(QPushButton) and not made[1].findChildren(QPushButton)
    made[1].close()

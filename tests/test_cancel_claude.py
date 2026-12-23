"""취소하면 앱이 띄운 claude 프로세스도 끝난다 (app.extract_cc._run_subprocess, app.progress.cancelling).
claude 대신 파이썬 프로세스를 진짜로 띄운다: 실제 Claude 호출 없음."""

from __future__ import annotations

import subprocess
import sys
import threading
import time

import psutil
import pytest

from app import eventlog, service
from app.extract import _pipelined
from app.extract_cc import ClaudeCodeClient
from app.extract_cc import _run_subprocess as real_run  # conftest가 막기 전의 진짜 함수 (claude는 부르지 않는다)
from app.progress import Cancelled, CancelToken, cancelling

# 자식을 하나 띄우고(claude.cmd → node처럼) 둘의 번호를 파일에 적은 뒤 오래 잔다
SLEEPER = ("import subprocess, sys, time, os, pathlib\n"
           "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
           "t = pathlib.Path('pids.tmp'); t.write_text(f'{os.getpid()} {c.pid}'); t.rename('pids.txt')\n"
           "time.sleep(60)\n")


def _pids(tmp_path) -> list[int]:
    end = time.monotonic() + 20
    while not (tmp_path / "pids.txt").exists():
        assert time.monotonic() < end, "프로세스가 뜨지 않음"
        time.sleep(0.05)
    return [int(x) for x in (tmp_path / "pids.txt").read_text().split()]


def _gone(pids) -> bool:
    end = time.monotonic() + 5
    while any(psutil.pid_exists(p) for p in pids) and time.monotonic() < end:
        time.sleep(0.05)
    return not any(psutil.pid_exists(p) for p in pids)


def test_cancel_kills_the_process_and_its_children(tmp_path):
    tok, got = CancelToken(), []

    def work():
        try:
            with cancelling(tok):
                real_run([sys.executable, "-c", SLEEPER], tmp_path, 60)
        except BaseException as e:  # noqa: BLE001
            got.append(e)
    th = threading.Thread(target=work)
    th.start()
    pids = _pids(tmp_path)
    t0 = time.monotonic()
    tok.cancel()
    th.join(10)
    assert time.monotonic() - t0 < 5 and isinstance(got[0], Cancelled)
    assert _gone(pids)


def test_timeout_kills_the_process_tree_too(tmp_path):
    with pytest.raises(subprocess.TimeoutExpired):
        real_run([sys.executable, "-c", SLEEPER], tmp_path, 4)
    assert _gone(_pids(tmp_path))


def test_output_and_long_input_survive_polling(tmp_path):
    """취소를 살피며 여러 번 나눠 기다려도 입력·출력이 온전하다. 취소할 수 없는 작업도 같다."""
    code = ("import sys, time; s = sys.stdin.buffer.read().decode('utf-8'); time.sleep(0.7); "
            "sys.stdout.buffer.write((s + '끝').encode('utf-8')); sys.stderr.write('e'); sys.exit(3)")
    text = "가나다" * 50_000
    for tok in (CancelToken(), None):
        with cancelling(tok):
            assert real_run([sys.executable, "-c", code], tmp_path, 60, input_text=text) == (3, text + "끝", "e")


def test_unread_input_does_not_block_cancel(tmp_path):
    """상대가 긴 입력을 읽지 않고 멈춰 있어도 취소가 듣는다."""
    tok = CancelToken()
    threading.Thread(target=lambda: (_pids(tmp_path), tok.cancel())).start()
    t0 = time.monotonic()
    with cancelling(tok), pytest.raises(Cancelled):
        real_run([sys.executable, "-c", SLEEPER], tmp_path, 40, input_text="가" * 500_000)
    assert time.monotonic() - t0 < 30 and _gone(_pids(tmp_path))


def test_nothing_starts_after_cancel(tmp_path):
    tok = CancelToken()
    tok.cancel()
    with cancelling(tok), pytest.raises(Cancelled):
        real_run([sys.executable, "-c", "open('ran.txt', 'w')"], tmp_path, 60)
    assert not (tmp_path / "ran.txt").exists()


def test_pipelined_cancel_reaches_the_request_and_is_logged_as_cancelled(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    eventlog.start("cli")
    tok, saved = CancelToken(), []
    client = ClaudeCodeClient(exe="claude", runner=lambda args, cwd, timeout, **k: real_run(
        [sys.executable, "-c", SLEEPER], cwd, 60))
    try:
        def prepare(_item):
            return lambda: client.ask_json("p", {}, "m", "s", tmp_path)
        threading.Thread(target=lambda: (_pids(tmp_path), tok.cancel())).start()
        with pytest.raises(Cancelled):
            _pipelined([1], prepare, lambda *a: saved.append(a), 1, tok)
        assert saved == [] and _gone(_pids(tmp_path))
        end = time.monotonic() + 5
        text = ""
        while "ai.end" not in text and time.monotonic() < end:
            text = "".join(f.read_text(encoding="utf-8") for f in (tmp_path / "logs" / "events").glob("*.jsonl"))
            time.sleep(0.05)
    finally:
        eventlog.stop(0)
    assert '"outcome":"cancelled"' in text.replace(" ", "")


def test_reread_cells_passes_cancel_to_the_request(monkeypatch, tmp_path):
    """② 원문 확인의 뒤에서 다시 읽기: 읽던 칸의 요청도 취소를 본다."""
    from app.progress import active_cancel
    from app.service import _cells_icons

    tok, seen = CancelToken(), []
    monkeypatch.setattr(_cells_icons, "reread_region", lambda *a, **k: (
        seen.append(active_cancel()), service.RereadResult("done"))[1])
    service.reread_cells([{"file_dir": tmp_path, "page": 1, "region": "r"}], cancel=tok)
    assert seen == [tok] and active_cancel() is None


@pytest.mark.parametrize("how", ["sees_cancel", "never_answers", "answer_just_arrived"])
def test_reread_region_cancel_leaves_the_cell(monkeypatch, tmp_path, how):
    """카드 보기의 ‘이 칸 다시 읽기’를 취소하면 곧 끝나고 칸은 그대로다: 요청이 취소를 보든, 취소를 못 보고 붙잡고 있든
    (Claude API의 첫 조각), 취소한 순간 답이 왔든."""
    from app import extract, progress
    from app.progress import active_cancel
    from tests.test_service import make_project

    monkeypatch.setattr(progress, "CANCEL_GRACE_S", 0.2)
    fd, tok, release = make_project(tmp_path, pages=1), CancelToken(), threading.Event()
    (fd / "extract").mkdir(exist_ok=True)
    (fd / "extract" / "page-001.json").write_text(
        '{"page": 1, "regions": {"이름": {"source": "처음", "uncertain": false}}}', encoding="utf-8")
    region = service.load_project(fd).template.regions_for(1)[0].name
    seen = []

    def read(*_a, **_k):
        seen.append(active_cancel())
        tok.cancel()
        if how == "sees_cancel":
            active_cancel().check()
        if how == "never_answers":
            release.wait(30)
        return {region: {"source": "새로"}}, 0.0, 0.0
    monkeypatch.setattr(extract, "_read_regions_once", read)
    before = {p: p.read_bytes() for p in fd.rglob("*.json")}
    t0 = time.monotonic()
    try:
        with pytest.raises(Cancelled):
            service.reread_region(fd, 1, region, client=object(), double=True, cancel=tok)
        assert time.monotonic() - t0 < 10 and seen == [tok] and active_cancel() is None
    finally:
        release.set()
    assert {p: p.read_bytes() for p in fd.rglob("*.json")} == before

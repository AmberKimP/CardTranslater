"""동작 로그 (applog): 파일에 남는지, API 키를 가리는지, 묶어서 저장되는지."""

from __future__ import annotations

import json
import logging
import os
import time
import zipfile

import pytest

from app import applog


@pytest.fixture
def logdir(tmp_path, monkeypatch):
    """임시 폴더에 로그를 열고, 끝나면 원래대로 (다른 테스트에 남지 않게)."""
    import faulthandler
    import sys
    import threading

    old_hooks = (sys.excepthook, threading.excepthook)
    applog._state.clear()
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    path = applog.setup()
    yield path
    h = applog._state.get("handler")
    if h:
        applog.log.removeHandler(h)
        h.close()
    faulthandler.disable()
    if applog._state.get("crash"):
        applog._state["crash"].close()
    applog._state.clear()
    sys.excepthook, threading.excepthook = old_hooks


def _read(path):
    applog._state["handler"].flush()
    return path.read_text(encoding="utf-8")


def test_setup_writes_and_masks_key(logdir):
    assert logdir.parent.name == "logs" and logdir.name == applog.LOG_NAME
    assert applog.setup() == logdir  # 두 번 불러도 같은 파일
    logging.getLogger("cardtranslater.test").info("키 sk-ant-api03-SECRETSECRET 사용")
    try:
        raise ValueError("sk-ant-api03-INTRACEBACK")
    except ValueError:
        logging.getLogger("cardtranslater.test").exception("실패")
    text = _read(logdir)
    assert "SECRETSECRET" not in text and "INTRACEBACK" not in text
    assert "sk-ant-…(가림)" in text and "ValueError" in text


def test_startup_and_export(logdir, tmp_path):
    applog.log_startup({"engine": "claude-code"})
    out = applog.export(tmp_path / "out" / "logs.zip", {"note": "sk-ant-api03-ZZZZZZZZ"})
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert applog.LOG_NAME in names and "system.json" in names
        info = json.loads(z.read("system.json"))
        assert "ZZZZZZZZ" not in z.read("system.json").decode("utf-8")
        assert "CardTranslater 시작" in z.read(applog.LOG_NAME).decode("utf-8")
    assert info["build"]["version"]  # 개발 중에는 "dev"


def test_job_logs_start_end_and_failure(logdir):
    from app import service
    from app.qt import worker

    def ok_fn(n, progress=None, cancel=None):
        progress(service.ProgressEvent("erase", 1, 2, "1쪽 지우는 중"))
        return n * 2

    def bad_fn(progress=None, cancel=None):
        raise RuntimeError("일부러 낸 오류")

    worker.Job(ok_fn, 21).run()
    worker.Job(bad_fn).run()
    text = _read(logdir)
    assert "작업 시작: ok_fn (21)" in text and "1쪽 지우는 중" in text and "작업 끝: ok_fn" in text and "→ 42" in text
    assert "작업 실패: bad_fn" in text and "일부러 낸 오류" in text


def test_job_secret_args_not_logged(logdir):
    """API 키처럼 가릴 인자는 형식이 틀린 키(applog.mask가 못 알아보는 모양)도 로그에 남지 않는다."""
    from app.qt import worker

    def save(key):
        return False, "형식이 아닙니다"

    def boom(key):
        raise RuntimeError("실패")

    worker.Job(save, "AQ.Ab8SECRETVALUE1234", with_progress=False, secret_args=True).run()
    worker.Job(boom, "AIzaSECRETVALUE5678", with_progress=False, secret_args=True).run()
    text = _read(logdir)
    assert "작업 시작: save (인자 1개 가림)" in text and "작업 실패: boom" in text
    assert "SECRETVALUE" not in text


def test_service_export_logs(logdir, tmp_path, monkeypatch):
    from app import service

    monkeypatch.setattr("app.service.find_claude", lambda: r"C:\x\claude.exe")
    assert service.log_folder() == logdir.parent
    out = service.export_logs(tmp_path / "r.zip")
    with zipfile.ZipFile(out) as z:
        info = json.loads(z.read("system.json"))
    assert info["claude"] == r"C:\x\claude.exe" and "engine" in info


# ---------------------------------------------------------------- 문제 위치·단계별 시간
def test_context_adds_location_to_warnings_only(logdir):
    lg = logging.getLogger("cardtranslater.test")
    with applog.context(프로젝트="엘프", 쪽=10):
        with applog.context(영역="본문"):
            lg.warning("지우기 경고")
        lg.info("보통 줄")
    lg.warning("밖의 경고")
    text = _read(logdir)
    assert "지우기 경고 | 위치: 프로젝트=엘프, 쪽=10, 영역=본문" in text
    assert "보통 줄 | 위치" not in text and "밖의 경고 | 위치" not in text


def test_timings_summary_and_report(logdir):
    import threading

    tm = applog.Timings("① 글자 추출 [엘프]")
    with tm.part("원본 자르기"):
        pass
    ths = [threading.Thread(target=tm.add, args=("Claude 요청", 2.0)) for _ in range(4)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    line = tm.log(카드="4장 읽음", 실패=None)
    assert line.startswith("[시간] ① 글자 추출 [엘프]") and "Claude 요청 8.0초 (4회, 평균 2.00초, 최대 2.00초)" in line
    assert "카드 4장 읽음" in line and "실패" not in line
    applog.log_job_time("extract_project", 19.2, "done")
    rep = applog.timing_report()
    assert "작업 ① 글자 추출 (extract_project) 19.2초 done" in rep and "    ① 글자 추출 [엘프]" in rep
    out = applog.export(logdir.parent / "x.zip")
    with zipfile.ZipFile(out) as z:
        assert "Claude 요청" in z.read("timings.txt").decode("utf-8")


def test_job_runner_writes_cycle_line_with_state(logdir):
    from types import SimpleNamespace as NS

    from app.qt import worker

    def extract_project(progress=None, cancel=None):
        return NS(state="paused")

    worker.Job(extract_project).run()
    assert "[시간] 작업 ① 글자 추출 (extract_project)" in _read(logdir) and "paused" in _read(logdir)


def test_cli_log_times_reads_a_sent_log(tmp_path, capsys):
    from app import cli

    f = tmp_path / "sent.log"
    f.write_text("2026-11-11 10:00:00,000 INFO    [Dummy-1] cardtranslater.time: [시간] ⑥ 글자 지우기 [엘프] 16.0초 | 쪽 20\n"
                 "2026-11-11 10:00:01,000 INFO    [Dummy-1] cardtranslater.job: 작업 끝: erase_project\n"
                 "2026-11-11 10:00:01,000 INFO    [Dummy-1] cardtranslater.time: [시간] 작업 ⑥ 글자 지우기 (erase_project) 16.2초 끝\n",
                 encoding="utf-8")
    assert cli.main(["log-times", "--file", str(f)]) == 0
    out = capsys.readouterr().out
    assert "2026-11-11 10:00:00      ⑥ 글자 지우기 [엘프] 16.0초 | 쪽 20" in out
    assert "2026-11-11 10:00:01  작업 ⑥ 글자 지우기 (erase_project) 16.2초 끝" in out and "작업 끝: erase" not in out


def test_log_summary_errors_never_fail_the_job(logdir):
    from app import runlog

    applog.safe(runlog.log_compose, "p", [{"page": 1, "regions": {"이름": {"status": ["넘침"], "errors": ("x",),
                                                                          "warnings": ["y"]}}}], 1.0, 1)
    applog.safe(runlog.log_erase, "p", [{"source_page": 1, "regions": [{"erase": "이상한 값"}]}], 1.0, 1)  # 오류는 로그로만
    assert "로그 요약을 적지 못함" in _read(logdir) or "[시간] ⑥ 글자 지우기" in _read(logdir)
    two = "2026-11-11 10:00:00,000 I t: [시간] 첫줄\n2026-11-11 10:00:01,000 I t: [시간] 둘째줄"
    assert "첫줄" in applog.timing_report(two, last=0) and "둘째줄" in applog.timing_report(two, last=0)  # 0 = 전부
    one = applog.timing_report(two, last=1)
    assert "둘째줄" in one and "첫줄" not in one


# ---- 5000줄이 넘으면 시각 이름으로 옮기고 새 로그 (LineRollingHandler)
def _handler(tmp_path, **kw):
    lg = logging.getLogger(f"cardtranslater.roll.{tmp_path.name}.{len(kw)}")
    lg.propagate = False
    h = applog.LineRollingHandler(tmp_path / applog.LOG_NAME, **kw)
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    return lg, h


def _close(lg, h):
    lg.removeHandler(h)
    h.close()


def _archives(d):
    return sorted(d.glob(applog.LOG_STEM + "_*.log"), key=applog.archive_order)


def test_rolls_over_at_line_limit_with_start_and_end_names(tmp_path):
    import re

    lg, h = _handler(tmp_path, max_lines=10)
    for i in range(25):
        lg.info("줄 %d", i)
    _close(lg, h)
    arch = _archives(tmp_path)
    assert len(arch) == 2
    for a in arch:
        assert re.fullmatch(r"cardtranslater_\d{8}-\d{6}_\d{8}-\d{6}(-\d+)?\.log", a.name)
        assert len(a.read_text(encoding="utf-8").splitlines()) == 10  # 한도를 넘지 않는다
    cur = (tmp_path / applog.LOG_NAME).read_text(encoding="utf-8").splitlines()
    assert len(cur) == 5 and cur[0].endswith("줄 20")
    first = (tmp_path / arch[0].name).read_text(encoding="utf-8").splitlines()
    assert first[0].endswith("줄 0") and first[-1].endswith("줄 9")


def test_name_uses_first_and_last_line_time(tmp_path):
    import time as _t

    lg, h = _handler(tmp_path, max_lines=2)
    t0 = _t.mktime((2026, 12, 9, 8, 5, 1, 0, 0, -1))
    for k, secs in enumerate((0, 3661)):  # 08:05:01, 09:06:02
        rec = lg.makeRecord(lg.name, logging.INFO, __file__, 1, "x%d", (k,), None)
        rec.created = t0 + secs
        lg.handle(rec)
    lg.info("셋째 줄")  # 넘으려 함 -> 옮김
    _close(lg, h)
    assert [a.name for a in _archives(tmp_path)] == ["cardtranslater_20261209-080501_20261209-090602.log"]


def test_multiline_record_counts_every_line(tmp_path):
    lg, h = _handler(tmp_path, max_lines=5)
    lg.info("a")
    lg.info("b\nc\nd\ne")  # 1 + 4 = 5줄: 아직 한도 안
    assert not _archives(tmp_path)
    lg.info("f")
    _close(lg, h)
    assert len(_archives(tmp_path)) == 1


def test_count_continues_after_restart(tmp_path):
    lg, h = _handler(tmp_path, max_lines=10)
    for i in range(8):
        lg.info("앞 %d", i)
    _close(lg, h)
    lg, h = _handler(tmp_path, max_lines=10)  # 앱을 다시 켬
    assert h.lines == 8 and h.first is not None
    for i in range(3):
        lg.info("뒤 %d", i)
    _close(lg, h)
    arch = _archives(tmp_path)
    assert len(arch) == 1 and len(arch[0].read_text(encoding="utf-8").splitlines()) == 10


def test_same_second_names_get_suffix_and_old_ones_are_pruned(tmp_path):
    lg, h = _handler(tmp_path, max_lines=1, keep=3)
    for i in range(8):
        lg.info("줄 %d", i)
    _close(lg, h)
    arch = _archives(tmp_path)
    assert len(arch) == 3  # 새것 3개만 (같은 초라 -2, -3 … 번호가 붙는다)
    assert [a.read_text(encoding="utf-8").strip().split(" ", 2)[-1] for a in arch] == ["줄 4", "줄 5", "줄 6"]
    assert (tmp_path / applog.LOG_NAME).read_text(encoding="utf-8").strip().endswith("줄 7")


def test_archive_order_handles_suffixes():
    from pathlib import Path

    names = ["cardtranslater_20261209-080000_20261209-080000-10.log", "cardtranslater_20261209-080000_20261209-080000.log",
             "cardtranslater_20261209-080000_20261209-080000-9.log", "cardtranslater_20261209-070000_20261209-075959.log"]
    got = [p.name for p in sorted(map(Path, names), key=applog.archive_order)]
    assert got == [names[3], names[1], names[2], names[0]]


def test_byte_cap_still_rolls(tmp_path):
    lg, h = _handler(tmp_path, max_lines=5000, max_bytes=200)
    for _ in range(5):
        lg.info("x" * 80)
    _close(lg, h)
    assert _archives(tmp_path)


def test_rename_failure_keeps_logging(tmp_path, monkeypatch):
    import os

    calls = []

    def locked(*a):
        calls.append(a)
        raise PermissionError("다른 프로세스가 사용 중")
    monkeypatch.setattr(os, "rename", locked)
    lg, h = _handler(tmp_path, max_lines=3)
    for i in range(10):
        lg.info("줄 %d", i)
    _close(lg, h)
    lines = (tmp_path / applog.LOG_NAME).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 10 and not _archives(tmp_path)  # 한 줄도 잃지 않는다
    assert len(calls) == 1  # 실패 뒤 100줄 동안은 다시 해 보지 않는다


def test_retry_after_failure_eventually_succeeds(tmp_path, monkeypatch):
    import os

    real, state = os.rename, {"locked": True}

    def maybe(a, b):
        if state["locked"]:
            raise PermissionError("사용 중")
        return real(a, b)
    monkeypatch.setattr(os, "rename", maybe)
    monkeypatch.setattr(applog, "RETRY_LINES", 5)
    lg, h = _handler(tmp_path, max_lines=3)
    for i in range(4):
        lg.info("줄 %d", i)  # 4번째에서 옮기려다 실패
    state["locked"] = False  # 다른 창이 닫힘
    for i in range(4, 12):
        lg.info("줄 %d", i)
    _close(lg, h)
    arch = _archives(tmp_path)
    assert arch and "줄 0" in arch[0].read_text(encoding="utf-8")


def test_log_files_order_legacy_archives_current(tmp_path):
    import os
    import time as _t

    d = tmp_path
    legacy = d / (applog.LOG_NAME + ".1")
    a1 = d / "cardtranslater_20261209-080000_20261209-090000.log"
    a2 = d / "cardtranslater_20261209-090000_20261209-100000.log"
    cur = d / applog.LOG_NAME
    for k, f in enumerate((legacy, a1, a2, cur)):
        f.write_text("x\n", encoding="utf-8")
        os.utime(f, (_t.time() - 100 + k, _t.time() - 100 + k))
    (d / "crash.log").write_text("x", encoding="utf-8")
    assert applog.log_files(d) == [legacy, a1, a2, cur]


def test_future_named_archives_never_delete_the_new_one(tmp_path):
    """PC 시계가 한때 미래였을 때 남은 ‘2030년 이름’ 로그 때문에 방금 옮긴 로그가 지워지면 안 된다."""
    import os
    import time as _t

    for k in range(3):
        f = tmp_path / f"cardtranslater_2030010{k + 1}-000000_2030010{k + 1}-010000.log"
        f.write_text("미래\n", encoding="utf-8")
        os.utime(f, (_t.time() - 1000 + k, _t.time() - 1000 + k))
    lg, h = _handler(tmp_path, max_lines=2, keep=3)
    for i in range(3):
        lg.info("지금 %d", i)
    _close(lg, h)
    arch = list(tmp_path.glob(applog.LOG_STEM + "_*.log"))
    assert len(arch) == 3
    assert any("지금 0" in a.read_text(encoding="utf-8") for a in arch)  # 방금 옮긴 것이 남았다


def test_restart_reads_first_line_time(tmp_path):
    import time as _t

    lg, h = _handler(tmp_path, max_lines=100)
    rec = lg.makeRecord(lg.name, logging.INFO, __file__, 1, "처음", (), None)
    rec.created = _t.mktime((2026, 12, 9, 7, 30, 15, 0, 0, -1))
    lg.handle(rec)
    lg.info("다음")
    _close(lg, h)
    lg, h = _handler(tmp_path, max_lines=100)
    assert _t.strftime("%Y%m%d-%H%M%S", _t.localtime(h.first)) == "20261209-073015" and h.lines == 2
    _close(lg, h)


def test_other_process_lines_are_counted(tmp_path, monkeypatch):
    """앱을 두 개 띄워 다른 프로세스도 같은 파일에 쓰면, 파일에서 다시 세어 한도를 크게 넘기지 않는다."""
    monkeypatch.setattr(applog, "RETRY_LINES", 2)
    lg, h = _handler(tmp_path, max_lines=20)
    for i in range(3):
        lg.info("나 %d", i)
    with open(tmp_path / applog.LOG_NAME, "a", encoding="utf-8") as other:  # 다른 프로세스가 15줄
        for i in range(15):
            other.write(f"2026-12-09 10:00:00,000 남 {i}\n")
    for i in range(5):
        lg.info("나 %d", i + 3)
    _close(lg, h)
    arch = _archives(tmp_path)
    assert arch and all(len(a.read_text(encoding="utf-8").splitlines()) <= 20 for a in arch)


def test_export_and_timing_report_read_archives(logdir):
    h = applog._state["handler"]
    applog.log_job_time("extract_project", 1.5, "done")
    h.max_lines = h.lines  # 다음 줄에서 옮긴다
    applog.log_job_time("translate_project", 2.5, "done")
    assert _archives(logdir.parent)
    rep = applog.timing_report()
    assert "extract_project" in rep and "translate_project" in rep
    out = applog.export(logdir.parent.parent / "x.zip")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert any(n.startswith(applog.LOG_STEM + "_") for n in names)
        t = z.read("timings.txt").decode("utf-8")
        assert "extract_project" in t and "translate_project" in t


# ---------------------------------------------------------------- 묶어서 저장: 최근 이틀치·이벤트 로그
def _ago(hours: float) -> str:
    return applog._clock(time.time() - hours * 3600)


def _zip(tmp_path) -> dict:
    with zipfile.ZipFile(applog.export(tmp_path / "x.zip")) as z:
        return {n: z.read(n).decode("utf-8").replace("\r\n", "\n") for n in z.namelist()}


def test_export_keeps_only_last_two_days(logdir, tmp_path):
    d = logdir.parent
    (d / "cardtranslater_20200101-000000_20200102-000000.log").write_text(
        "2020-01-01 00:00:00,000 INFO 아주 옛날 [시간] 작업 옛일\n", encoding="utf-8")
    (d / "cardtranslater_20200103-000000_20200104-000000.log").write_text(
        f"{_ago(49)},000 ERROR 옛 오류\nTraceback 옛 스택\n{_ago(47)},000 ERROR 새 오류\nTraceback 새 스택\n",
        encoding="utf-8")
    applog.log.info("지금")
    got = _zip(tmp_path)
    assert "cardtranslater_20200101-000000_20200102-000000.log" not in got
    mixed = got["cardtranslater_20200103-000000_20200104-000000.log"]
    assert "새 오류" in mixed and "새 스택" in mixed and "옛" not in mixed
    assert "지금" in got[applog.LOG_NAME]
    assert "옛일" not in "".join(got.values())


def test_export_keeps_recent_crash_of_app_started_long_ago(logdir, tmp_path):
    """스택에는 시각이 없다: 사흘 전에 켠 앱이 오늘 죽었으면 남고, 그 전에 끝난 구간은 빠진다."""
    crash = applog._state["crash"]
    crash.seek(0)
    crash.truncate()
    crash.write(f"\n=== 시작 {_ago(100)} ===\n옛 죽음\n\n=== 시작 {_ago(72)} ===\n오늘 죽음\n\n=== 시작 {_ago(1)} ===\n")
    crash.flush()
    got = _zip(tmp_path)["crash.log"]
    assert "오늘 죽음" in got and "옛 죽음" not in got


def test_export_event_log_stays_readable_after_trimming(logdir, tmp_path, capsys):
    """오래된 줄은 빠지되, 실행 정보·끝나지 않은 동작·최근 오류의 스택이 남아 질의 도구로 읽힌다."""
    from datetime import datetime, timedelta

    from scripts import events

    d = logdir.parent / "events"
    d.mkdir()

    def write(run, rows):
        lines = [json.dumps({"ts": (datetime.now().astimezone() - timedelta(hours=h)).isoformat(timespec="milliseconds"),
                             "mono": 1000.0 - h, "run": run, "ev": ev, **f}, ensure_ascii=False) for h, ev, f in rows]
        f = d / f"events_20260101-000000_{run}_001.jsonl"
        f.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return f

    err = {"id": 9, "fp": "abc", "type": "E", "cause": "E", "at": "a:1 f", "msg": "m"}
    end = {"ok": True, "outcome": "ok", "dur_ms": 5}
    old = write("a" * 12, [(90, "run.start", {"pid": 1}), (80, "run.end", {"exit_code": 0})])
    t = time.time() - 80 * 3600
    os.utime(old, (t, t))
    write("b" * 12, [
        (90, "run.start", {"pid": 1, "kind": "gui"}),
        (80, "job.start", {"op": 1, "job": 1, "name": "옛작업"}), (79, "job.end", {"op": 1, "job": 1, "name": "옛작업", **end}),
        (78, "error.stack", {**err, "stack": ["app/x.py:1 f"]}), (77, "error.stack", {**err, "fp": "zzz", "stack": []}),
        (70, "job.start", {"op": 2, "job": 2, "name": "멈춘작업"}),
        (3, "job.start", {"op": 3, "job": 3, "name": "새작업"}),
        (2, "job.end", {"op": 3, "job": 3, "name": "새작업", **end, "ok": False, "outcome": "error", "err": err})])
    got = _zip(tmp_path)
    names = [n for n in got if n.startswith("events/")]
    assert names == [f"events/events_20260101-000000_{'b' * 12}_001.jsonl"]
    assert "옛작업" not in got[names[0]] and "zzz" not in got[names[0]]

    out = tmp_path / "unpacked"
    with zipfile.ZipFile(tmp_path / "x.zip") as z:
        z.extractall(out)

    def ask(*a):
        assert events.main([*a, "--dir", str(out / "events")]) == 0
        return json.loads(capsys.readouterr().out)["items"]

    assert ask("runs")[0]["kind"] == "gui"
    assert [x["what"] for x in ask("open")] == ["job:멈춘작업"]
    assert ask("errors", "--fp", "abc")[0]["stack"] == ["app/x.py:1 f"]


def test_export_includes_the_running_event_log(logdir, tmp_path):
    from app import eventlog

    eventlog.start("gui", directory=logdir.parent / "events")
    try:
        with eventlog.job("지금작업", "gui"):
            got = _zip(tmp_path)
    finally:
        eventlog.stop()
    (name,) = [n for n in got if n.startswith("events/")]
    assert "run.start" in got[name] and "지금작업" in got[name]

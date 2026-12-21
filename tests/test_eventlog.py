"""기계 분석용 이벤트 로그 (app/eventlog.py)와 질의 도구 (scripts/events.py). 외부 시스템은 모두 가짜."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from app import eventlog, parallel, workspace
from app.extract import Paused, _pipelined, send_message
from app.extract_cc import CardError, ClaudeCodeClient
from app.progress import Cancelled, CancelToken, ProgressEvent

ROOT = Path(__file__).resolve().parents[1]


def _tool():
    spec = importlib.util.spec_from_file_location("events_tool", ROOT / "scripts" / "events.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tool = _tool()


@pytest.fixture
def events(tmp_path, monkeypatch):
    """이벤트 로그를 임시 폴더에 켠다. events() -> 지금까지 쓴 이벤트들. (끄기는 conftest의 _event_log_off)"""
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    path = eventlog.start("cli")
    assert path.parent == tmp_path / "logs" / "events"

    def read(ev: str | None = None) -> list[dict]:
        out = [json.loads(ln) for f in sorted(path.parent.glob("*.jsonl")) for ln in f.read_bytes().splitlines()]
        return [e for e in out if ev is None or e["ev"] == ev]
    read.dir = path.parent
    return read


def ask(capsys, *argv) -> dict:
    assert tool.main(list(argv)) == 0
    return json.loads(capsys.readouterr().out)


def _boom():
    raise ValueError("깨짐")


# ---------------------------------------------------------------- 꺼져 있을 때
def test_off_writes_nothing_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    traced = eventlog.traced("file", lambda: 1 / 0)(lambda: 7)
    with eventlog.job("j", "cli") as j, eventlog.op("ai") as o:
        assert traced() == 7
        j.result({"state": "done"})
        o.add(n=1)
        eventlog.add(n=2)
        eventlog.mark("first_ms")
        eventlog.emit("x.y", err=ValueError())
        eventlog.progress(ProgressEvent("erase", 0, 1))
        assert eventlog.bind(_boom) is _boom  # 이어 줄 것이 없으면 함수 그대로
    with pytest.raises(ValueError) as e, eventlog.op("ai"):
        _boom()
    assert not hasattr(e.value, "_ct_seen") and not hasattr(e.value, "_ct_origin")
    eventlog.stop(0)
    assert not (tmp_path / "logs").exists()


def test_cli_main_does_not_turn_the_log_on_by_itself(tmp_path, monkeypatch):
    """시험·다른 스크립트가 cli.main()을 불러도 실제 로그가 생기지 않는다 (명령줄 시작점 run()만 켠다)."""
    from app import cli

    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    assert cli.main(["erase-project", "--project", str(tmp_path / "없음")]) == 1
    assert not (tmp_path / "logs").exists()


# ---------------------------------------------------------------- 시작·끝
def test_start_end_pairs_for_ok_error_cancel(events):
    err = ValueError("깨짐")
    with eventlog.op("file", step="a") as o:
        o.add(n=3)
    with pytest.raises(ValueError) as got, eventlog.op("file", step="b"):
        raise err
    assert got.value is err  # 원래 예외 그대로
    for cancel in (Cancelled, KeyboardInterrupt):
        with pytest.raises(cancel), eventlog.op("file", step="c"):
            raise cancel()
    starts, ends = events("file.start"), events("file.end")
    assert [s["op"] for s in starts] == [e["op"] for e in ends]
    assert [(e["step"], e["ok"], e["outcome"]) for e in ends] == [
        ("a", True, "ok"), ("b", False, "error"), ("c", False, "cancelled"), ("c", False, "cancelled")]
    assert ends[0]["n"] == 3 and ends[0]["dur_ms"] >= 0
    assert ends[1]["err"]["type"] == "ValueError" and "err" not in ends[2]
    for e in events():
        assert {"ts", "mono", "run", "ev"} <= set(e)
        assert len(e["ts"].split(".")[1]) >= 3  # ms까지


def test_result_states_decide_outcome(events):
    from app.service import EraseResult, ProjectStepResult

    for res in (ProjectStepResult("done", files=[{"state": "done"}, {"state": "skipped"}]),
                ProjectStepResult("paused", reason="사용 한도"), EraseResult(False, Path("x"), [1], error="해시"),
                {"state": "absorbed"}, None):  # 작업 결과가 아닌 state는 무시
        with eventlog.op("file") as o:
            o.result(res)
    ends = events("file.end")
    assert [e["outcome"] for e in ends] == ["ok", "stopped", "error", "ok", "ok"]
    assert ends[0]["file_states"] == {"done": 1, "skipped": 1}
    assert ends[1]["reason"] == "사용 한도" and ends[2]["reason"] == "해시"


def test_credit_shortage_is_a_stop_not_an_error(events):
    """크레딧 부족은 작업과 AI 요청이 같은 결과(stopped)로 남는다. 요청이 잘못된 400은 그대로 오류."""
    class Api(Exception):
        status_code = 400

    for msg in ("Your credit balance is too low to access the Anthropic API", "max_tokens: too large"):
        with pytest.raises(Api), eventlog.op("ai"):
            raise Api(msg)
    assert [e["outcome"] for e in events("ai.end")] == ["stopped", "error"]


def test_confirmation_reasons_are_counted_by_kind(events, capsys):
    """확인이 필요해 멈춘 까닭: 종류별 개수만 (파일 이름이 든 issues 글은 남기지 않는다)."""
    from app.service import GlossaryReviewResult

    with eventlog.job("finish_extraction", "gui") as o:
        o.result(GlossaryReviewResult("needs_confirmation", issues=["일부만 읽음: 비밀 파일"],
                                      issue_kinds={"files_partly_read": 1}))
    got = ask(capsys, "stops")["items"][0]
    assert got["n_issues"] == 1 and got["issue_kinds"] == {"files_partly_read": 1}
    assert "비밀 파일" not in json.dumps(events(), ensure_ascii=False)


def test_erase_stage_times_reach_the_file_event(events, caplog):
    """쪽 안의 단계별 시간을 모아 파일 단계에 남기고, ‘글자를 거의 못 찾음’은 한 번만 적는다."""
    import logging

    from app import runlog

    flag = "글자를 거의 못 찾음: 영역 위치 확인"
    metas = [{"source_page": p, "timing": {"erase_s": 2.0, "verify_s": 0.5, "stages_s": {"render": 0.5, "text": 1.5}},
              "regions": [{"name": "본문", "erase": {"flags": [flag], "text_mask": {"few_text": True}}}]} for p in (1, 2)]
    with caplog.at_level(logging.INFO, logger="cardtranslater.run"), eventlog.op("file", step="erase"):
        runlog.log_erase("p", metas, 3.0, 1)
    assert events("file.end")[0]["stages_ms"] == {"render": 1000, "text": 3000, "verify": 1000}
    assert sum("거의 못 찾음" in r.getMessage() for r in caplog.records) == 1


def test_png_wait_is_a_stage_not_page_time(events):
    """비교 그림을 마저 쓴 시간(묶음마다 마지막 쪽의 png_wait_s)은 단계 합에 더하고, 느린 쪽·쪽 일 시간에는 넣지 않는다."""
    from app import runlog

    def meta(p, wait=None):
        t = {"erase_s": 1.0, "verify_s": 0.5, "stages_s": {"text": 1.0}}
        if wait is not None:
            t["png_wait_s"] = wait
        return {"source_page": p, "timing": t}

    metas = [meta(1), meta(2, 4.0), meta(3), meta(4, 2.5)]  # 묶음 둘 (2쪽·4쪽이 각 묶음의 끝)
    with eventlog.op("file", step="erase"):
        runlog.log_erase("p", metas, 5.0, 2)
    end = events("file.end")[0]
    assert end["stages_ms"] == {"text": 4000, "verify": 2000, "png_wait": 6500}
    assert end["page_work_ms"] == 6000 and {s["ms"] for s in end["slowest"]} == {1500}


def test_progress_keeps_every_page_but_not_every_tick(events):
    with eventlog.job("j", "cli"):
        for page in (1, 1, 2, None, None, None):
            eventlog.progress(ProgressEvent("erase", 0, 9, "", page))
    assert [e.get("page") for e in events("job.progress")] == [1, 2, None]


def test_run_start_and_end(events):
    start = events("run.start")[0]
    assert start["kind"] == "cli" and start["version"] and start["pid"] == os.getpid()
    eventlog.stop(3)
    end = events("run.end")[0]
    assert end["exit_code"] == 3 and end["run"] == start["run"] and end["dropped"] == 0
    eventlog.emit("late")  # 끈 뒤에는 쓰지 않는다
    assert events()[-1]["ev"] == "run.end"


# ---------------------------------------------------------------- 오류 지문
def test_same_error_keeps_fingerprint_and_stack_is_written_once(events):
    for _ in range(2):
        with pytest.raises(CardError), eventlog.job("j", "cli"), eventlog.op("file"):
            try:
                with eventlog.op("ai"):
                    _boom()
            except ValueError as e:
                raise CardError("감쌈") from e
    errs = [e["err"] for e in events() if e["ev"].endswith(".end") and "err" in e]
    assert len(errs) == 6 and len({x["fp"] for x in errs}) == 1
    assert len({x["id"] for x in errs}) == 2  # 두 번 났고, 위로 전파된 것은 같은 오류
    assert {x["cause"] for x in errs} == {"ValueError"} and {x["type"] for x in errs} == {"ValueError", "CardError"}
    stacks = events("error.stack")
    assert len(stacks) == 1 and any(" _boom" in s for s in stacks[0]["stack"])


def test_different_places_and_codes_get_different_fingerprints(events):
    def coded(code):
        e = OSError(code, "x")
        raise e
    for fn in (_boom, lambda: coded(2), lambda: coded(13)):
        with pytest.raises(Exception), eventlog.op("ai"):  # noqa: B017
            fn()
    assert len({e["err"]["fp"] for e in events("ai.end")}) == 3


def test_new_error_inside_except_is_its_own_error(events):
    with pytest.raises(KeyError), eventlog.op("ai"):
        try:
            _boom()
        except ValueError:
            {}["없음"]
    assert events("ai.end")[0]["err"]["cause"] == "KeyError"


def _part_fails(part, _k):
    parallel.tick_progress()(ProgressEvent("erase", 0, 1))
    _boom()


def test_worker_process_error_keeps_where_it_happened(events):
    with pytest.raises(ValueError, match="깨짐"), eventlog.op("file"):
        parallel.run_parts(_part_fails, [[1], [2]], [(), ()], 2)
    pool, file = events("pool.end")[0], events("file.end")[0]
    assert pool["err"]["fp"] == file["err"]["fp"] and pool["first_ms"] > 0
    assert pool["err"]["at"].endswith(" _boom")
    assert len(list(events.dir.glob("*.jsonl"))) == 1  # 작업 프로세스는 로그를 만들지 않는다


def test_unhandled_error_hook(events):
    try:
        _boom()
    except ValueError as e:
        eventlog.unhandled(e, "T1")
    eventlog.unhandled(KeyboardInterrupt())
    got = events("error.unhandled")
    assert len(got) == 1 and got[0]["thread"] == "T1" and got[0]["err"]["type"] == "ValueError"


# ---------------------------------------------------------------- 동시성
def test_job_ids_do_not_mix_across_threads(events):
    """작업 둘이 동시에 스레드 풀로 요청을 보내도 이벤트마다 자기 작업 id가 붙는다."""
    gate = threading.Barrier(4, timeout=20)

    def work(name):
        def prepare(item):
            def call():
                gate.wait()
                with eventlog.op("ai", owner=name):
                    return item
            return call
        with eventlog.job(name, "gui"):
            _pipelined(list(range(6)), prepare, lambda *_a: None, 2)
    ts = [threading.Thread(target=work, args=(n,)) for n in ("A", "B")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    jobs = {e["name"]: e["op"] for e in events("job.start")}
    ai = events("ai.start") + events("ai.end")
    assert len(ai) == 24 and all(e["job"] == e["parent"] == jobs[e["owner"]] for e in ai)


def test_many_threads_write_whole_lines_with_unique_ids(events):
    def work():
        for _ in range(200):
            with eventlog.op("ai", text="가나다" * 20):
                pass
    ts = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    ids = [e["op"] for e in events("ai.start")]  # 줄이 깨졌으면 events()가 실패한다
    assert len(ids) == len(set(ids)) == 1600
    monos = [e["mono"] for e in events()]
    assert monos == sorted(monos)


def test_lock_wait_is_recorded_only_when_long(events):
    lock = eventlog.TimedRLock("t")
    with lock, lock:  # 같은 스레드는 다시 잡아도 된다
        assert not _in_thread(lambda: lock.acquire(blocking=False))
        assert not _in_thread(lambda: lock.acquire(timeout=0.15))
    assert _in_thread(lambda: lock.acquire() and (lock.release() or True))
    got = events("lock.wait")
    assert len(got) == 1 and got[0]["lock"] == "t" and got[0]["got"] is False and got[0]["wait_ms"] >= 100
    assert isinstance(workspace.EXTRACT_LOCK, eventlog.TimedRLock)


def _in_thread(fn):
    out = []
    t = threading.Thread(target=lambda: out.append(fn()))
    t.start()
    t.join()
    return out[0]


# ---------------------------------------------------------------- 가리기
def test_secrets_and_personal_info_are_masked(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("MY_API_KEY", "plainvalue-12345")
    home = str(Path.home())
    path = eventlog.start("cli", {"data_dir": home + "\\Documents"})
    key = "sk-ant-api03-ABCDEFGH12345"
    with pytest.raises(RuntimeError), eventlog.op("ai", api_key="아무거나", tokens_in=5,
                                                  deep=[{"a": {"password": "pw", "b": f"x {key} y"}}]):
        raise RuntimeError(f"{key} Bearer abcdefgh12345678 me@example.com {home!r} C:\\Users\\other\\x "
                           f"http://u:pw1@host/v1 token=zzz999 plainvalue-12345")
    text = path.read_text(encoding="utf-8")
    for bad in ("ABCDEFGH", "abcdefgh12345678", "me@example.com", "other", "u:pw1", "zzz999", "plainvalue", "아무거나",
                '"pw"', Path.home().name):
        assert bad not in text, bad
    assert '"tokens_in":5' in text and "~" in text and eventlog.HIDDEN in text


@pytest.mark.parametrize("text", [
    "Authorization: token KKSECRET", 'api_key="a KKSECRET"', r'{\"api_key\": \"KKSECRET\"}', "('x-api-key', 'KKSECRET')",
    "{'x-api-key': b'KKSECRET'}", "Cookie: a=1; session=KKSECRET", "pwd=KKSECRET", "passphrase=KKSECRET",
    "credential=KKSECRET", "http://h/?key=KKSECRET", "http://h/?a=1&X-Amz-Signature=KKSECRET", "http://u:a@KKSECRET@h/x",
    "http://u:a/KKSECRET@h", "hf_KKSECRETKKSECRET", "glpat-KKSECRETKKSECRET", "sk_live_KKSECRETKKSECRET",
    "C--Users-KKSECRET-proj", r"C:\Documents and Settings\KKSECRET\x", "kksecret.KKSECRET%40example.com",
    r"C:\Users\O'KKSECRET Bob\x", "x" * 1590 + "sk-ant-api03-KKSECRETKKSECRET"])
def test_secret_shapes(events, text):
    eventlog.emit("x.y", text=text, deep={"pwd": "KKSECRET", "auth": "KKSECRET", "key": "KKSECRET"})
    raw = json.dumps(events(), ensure_ascii=False)
    assert "KKSECRET" not in raw and "KKSEC" not in raw


def test_ordinary_names_are_not_masked(events):
    names = ["task-cards-2024", "disk-cleanup01", "Basic information", "author: kim", "https://example.com/a"]
    eventlog.emit("x.y", names=names)
    assert events("x.y")[0]["names"] == names


def test_api_error_keeps_one_fingerprint_through_the_wrapper(events, tmp_path):
    """같은 자리에서 난 400과 413은 다른 지문, 감싸여 작업까지 올라간 것은 같은 오류 하나."""
    import anthropic
    import httpx2 as httpx

    from app.llm import complete_json

    def fail(code):
        def create(**_k):
            raise anthropic.BadRequestError("나쁨", response=httpx.Response(
                code, request=httpx.Request("POST", "http://x")), body=None)
        return types.SimpleNamespace(messages=types.SimpleNamespace(create=create))
    for code in (400, 413):
        with pytest.raises(CardError), eventlog.job("j", "cli"):
            complete_json(fail(code), "m", "s", "p", {}, tmp_path)
    ai, jobs = [e["err"] for e in events("ai.end")], [e["err"] for e in events("job.end")]
    assert [(x["fp"], x["id"]) for x in ai] == [(x["fp"], x["id"]) for x in jobs] and ai[0]["fp"] != ai[1]["fp"]


def test_claude_code_errors_differ_by_status(events, tmp_path):
    for status in (400, 413):
        out = json.dumps({"is_error": True, "result": "x", "api_error_status": status})
        with pytest.raises(CardError):
            ClaudeCodeClient(exe="c", runner=lambda *a, **k: (1, out, "")).ask_json("p", {}, "m", "s", tmp_path)
    assert len({e["err"]["fp"] for e in events("ai.end")}) == 2


def test_exception_without_text_still_ends_the_op(events):
    class Odd(Exception):
        def __str__(self):
            raise RuntimeError
    with pytest.raises(Odd), eventlog.op("file"):
        raise Odd
    assert events("file.end")[0]["err"]["msg"] == "?"


def test_masking_is_fast_on_hostile_text(events):
    t0 = time.perf_counter()
    for s in ("a" * 1600, "token" * 320, "://" * 530, "/Users/" * 228, "x.y-" * 400, "\\" * 1600, "cookie" + " " * 1590):
        eventlog.emit("x.y", text=s)
    assert time.perf_counter() - t0 < 2


def test_text_from_outside_is_reduced_to_its_length(events, tmp_path):
    """모델의 답·서버 오류에 섞인 카드 글이 오류 글과 멈춘 까닭에 남지 않는다 (예외의 글 자체는 그대로)."""
    c = ClaudeCodeClient(exe="claude", runner=lambda *a, **k: (1, "原文カード の本文", ""))
    with pytest.raises(CardError, match="原文カード") as got, eventlog.op("file") as o:
        try:
            c.ask_json("p", {}, "claude-sonnet-5-5", "s", tmp_path)
        except CardError as e:
            o.add(failed_why=[str(e)], reason=f"멈춤: {e}")
            raise
    raw = json.dumps(events(), ensure_ascii=False)
    assert "原文" in str(got.value) and "原文" not in raw and "바깥 글" in raw and "claude 실행 오류" in raw


def test_hidden_error_stays_hidden_outside_its_job(events):
    with pytest.raises(ValueError) as got, eventlog.job("set_api_key", "gui", hide=True):
        raise ValueError("MYODDKEY")
    eventlog.unhandled(got.value)
    assert "MYODDKEY" not in json.dumps(events())


def test_secret_job_hides_error_text_everywhere(events):
    with pytest.raises(ValueError), eventlog.job("set_api_key", "gui", hide=True), eventlog.op("ai"):
        raise ValueError("형식이 틀린 키 MYODDKEY")
    assert "MYODDKEY" not in json.dumps(events(), ensure_ascii=False)


def test_prompt_in_timeout_error_is_not_written(events):
    with pytest.raises(subprocess.TimeoutExpired), eventlog.op("ai"):
        raise subprocess.TimeoutExpired(["claude", "-p", "카드 원문"], 600)
    text = json.dumps(events(), ensure_ascii=False)
    assert "카드 원문" not in text and "600 seconds" in text


def test_unknown_objects_are_named_not_dumped(events):
    with eventlog.op("ai", obj=object(), nan=float("nan"), long="가" * 5000, many=list(range(500))):
        pass
    e = events("ai.start")[0]
    assert e["obj"] == "<object>" and e["nan"] is None and len(e["long"]) < 500 and e["many"][-1] == "…(+440)"


# ---------------------------------------------------------------- 파일: 나누기·지우기·실패
def test_each_part_can_be_read_alone(events, monkeypatch, capsys):
    monkeypatch.setattr(eventlog, "PART_BYTES", 2000)
    with eventlog.job("translate_project", "gui", project="P"):
        for _ in range(30):
            with eventlog.op("ai", engine="api", model="m"):
                pass
        files = sorted(events.dir.glob("*.jsonl"))
        assert len(files) > 2
        one = ask(capsys, "open", "--file", str(files[-1]))  # 시작 줄은 첫 조각에만 있다
        assert [x["what"] for x in one["items"]] == ["job:translate_project"]
    last = sorted(events.dir.glob("*.jsonl"))[-1]
    head = json.loads(last.read_bytes().splitlines()[0])
    assert head["ev"] == "run.part" and head["version"] and head["part"] == len(list(events.dir.glob("*.jsonl")))
    assert ask(capsys, "slow", "--file", str(last))["items"][0]["what"] == "job:translate_project"
    n = ask(capsys, "stats")["items"]
    assert {x["what"]: x["n"] for x in n} == {"ai:api/m": 30, "job:translate_project": 1}


def test_old_files_are_pruned_but_not_other_files(tmp_path):
    d = tmp_path / "events"
    d.mkdir()
    old, new = d / f"events_20200101-000000_{'a' * 12}_001.jsonl", d / f"events_20990101-000000_{'b' * 12}_001.jsonl"
    for f in (old, new, d / "메모.jsonl"):
        f.write_text("{}\n", encoding="utf-8")
    os.utime(old, (1, 1))
    os.utime(d / "메모.jsonl", (1, 1))
    eventlog.start("cli", directory=d)
    assert not old.exists() and new.exists() and (d / "메모.jsonl").exists()


def test_logging_failures_never_reach_the_program(events, tmp_path):
    class Broken:
        def write(self, _b):
            raise OSError("디스크 참")

        def close(self):
            pass
    real, eventlog._rec.file = eventlog._rec.file, Broken()
    with pytest.raises(ValueError, match="깨짐"), eventlog.op("ai"):
        _boom()
    eventlog._rec.file = real
    with eventlog.op("file"):
        pass
    eventlog.stop()
    raw = next(events.dir.glob("*.jsonl")).read_bytes().splitlines()
    good = [json.loads(x) for x in raw if x.strip()]
    assert good[-1]["ev"] == "run.end" and good[-1]["dropped"] >= 2
    blocked = tmp_path / "파일"
    blocked.write_text("", encoding="utf-8")
    assert eventlog.start("cli", directory=blocked / "events") is None  # 폴더를 못 만들어도 예외 없음


def test_events_survive_sudden_death(tmp_path, capsys, monkeypatch):
    """끝 기록 없이 죽어도 직전 이벤트까지 남고, 실행 목록에 crashed로 나온다."""
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    script = tmp_path / "die.py"
    script.write_text("import os, sys\nsys.path.insert(0, sys.argv[1])\nfrom app import eventlog\n"
                      "from app.progress import ProgressEvent\neventlog.start('gui')\n"
                      "with eventlog.job('erase_project', 'gui', project='P'):\n"
                      "    eventlog.progress(ProgressEvent('erase', 4, 9, '', 5))\n    os._exit(9)\n", encoding="utf-8")
    assert subprocess.run([sys.executable, str(script), str(ROOT)], timeout=60).returncode == 9
    run = ask(capsys, "runs")["items"][0]
    assert run["state"] == "crashed" and run["open_ops"] == 1
    op = ask(capsys, "open")["items"][0]
    assert op["what"] == "job:erase_project" and op["last_progress"]["page"] == 5
    assert ask(capsys, "runs", "--dir", str(tmp_path / "logs" / "events"))["items"][0]["state"] == "no_end"


# ---------------------------------------------------------------- 기록하는 곳
def test_gui_job_records_queue_result_and_cancel(events):
    pytest.importorskip("PySide6")
    from app.qt import worker

    def translate_project(pdir, progress, cancel, engine="local"):
        progress(ProgressEvent("translate", 1, 2, "번역 중"))
        return {"state": "paused", "reason": "사용 한도"}

    def erase_project(pdir, progress, cancel):
        cancel.check()

    job = worker.Job(translate_project, Path("projects/P"), engine="local")
    job.queued_at = time.perf_counter() - 0.5
    job.run()
    job = worker.Job(erase_project, Path("projects/P"))
    job.cancel()
    job.run()
    worker.Job(lambda k: int(k), "ODDKEY", with_progress=False, secret_args=True).run()
    a, b, c = events("job.end")
    assert (a["name"], a["project"], a["engine"], a["outcome"], a["reason"]) == (
        "translate_project", "P", "local", "stopped", "사용 한도")
    assert a["queue_ms"] >= 500 and events("job.progress")[0]["job"] == a["op"]
    assert b["outcome"] == "cancelled" and c["outcome"] == "error"
    assert "ODDKEY" not in json.dumps(events())


def test_cli_run_records_command_and_exit_code(tmp_path, monkeypatch, capsys):
    from app import cli

    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    assert cli.run(["log-times"]) == 0
    assert not list((tmp_path / "logs").glob("events/*"))  # 로그를 보는 명령은 남기지 않는다
    assert cli.run(["erase-project", "--project", str(tmp_path / "없음")]) == 1
    assert not eventlog.enabled()
    capsys.readouterr()
    run = ask(capsys, "runs")["items"][0]
    assert run["state"] == "ended" and run["exit_code"] == 1 and run["kind"] == "cli"
    stop = ask(capsys, "stops")["items"][0]
    assert stop["what"] == "job:erase_project" and stop["err"]["type"] == "FileNotFoundError"


def test_ai_query_counts_cached_input(tmp_path, capsys):
    """input_tokens는 캐시에 들지 않은 몫뿐: 캐시 쓰기·읽기까지 더한 입력을 보여 준다. 예전 로그(캐시 값 없음)도 읽는다."""
    end = {"ev": "ai.end", "engine": "claude-code", "model": "m", "ok": True, "outcome": "ok", "dur_ms": 5}
    _write(tmp_path / "e", "a" * 12, [{**end, "op": 1, "tokens_in": 7, "tokens_cache_write": 300, "tokens_cache_read": 4000},
                                      {**end, "op": 2, "tokens_in": 3}])
    got = ask(capsys, "ai", "--dir", str(tmp_path / "e"))["items"][0]
    assert (got["tokens_in"], got["tokens_cache_write"], got["tokens_cache_read"], got["tokens_in_all"]) == (
        10, 300, 4000, 4310)


def test_claude_code_requests(events, tmp_path):
    out = {"structured_output": {"ok": True}, "modelUsage": {"claude-x": {}}, "total_cost_usd": 0.5,
           "usage": {"input_tokens": 7, "output_tokens": 2, "cache_creation_input_tokens": 300,
                     "cache_read_input_tokens": 4000}}
    replies = [(0, json.dumps(out), ""), (1, "", "You've hit your limit · resets 3pm")]
    c = ClaudeCodeClient(exe="claude", runner=lambda *a, **k: replies.pop(0))
    assert c.ask_json("비밀 원문", {}, "claude-sonnet-5-5", "s", tmp_path).cost_equiv_usd == 0.5
    with pytest.raises(Paused):
        c.ask_json("비밀 원문", {}, "claude-sonnet-5-5", "s", tmp_path)
    ok, bad = events("ai.end")
    assert (ok["engine"], ok["tokens_in"], ok["tokens_out"], ok["cost_equiv_usd"]) == ("claude-code", 7, 2, 0.5)
    assert (ok["tokens_cache_write"], ok["tokens_cache_read"]) == (300, 4000)
    assert bad["outcome"] == "stopped" and bad["err"]["type"] == "Paused" and bad["err"]["retry_after_s"] >= 60
    assert bad["exit_code"] == 1 and "비밀 원문" not in json.dumps(events(), ensure_ascii=False)


def test_api_and_local_requests(events, monkeypatch):
    from app.llm_local import LocalClient

    msg = types.SimpleNamespace(usage=types.SimpleNamespace(input_tokens=10, output_tokens=3,
                                                            cache_read_input_tokens=50), stop_reason="end_turn",
                                model="claude-sonnet-5-5")
    client = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **k: msg))
    assert send_message(client, {"model": "claude-sonnet-5-5"}) is msg
    lc = LocalClient("http://localhost:1/v1")
    body = {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 4, "completion_tokens": 1}}
    monkeypatch.setattr(lc, "_call", lambda *a: body)
    assert lc.ask_json("p", {"type": "object"}, "m", "s") == {}
    body["choices"][0]["message"]["content"] = "깨진 답"
    with pytest.raises(CardError):
        lc.ask_json("p", {"type": "object"}, "m", "s")
    api, loc, bad = events("ai.end")
    assert api["engine"] == "api" and api["tokens_in"] == 10 and api["cost_usd"] > 0 and api["stop_reason"] == "end_turn"
    assert api["tokens_cache_read"] == 50 and "tokens_cache_write" not in api
    assert loc["engine"] == "local" and loc["tokens_out"] == 1 and bad["err"]["cause"] == "JSONDecodeError"


def test_parallel_fallback_is_recorded(events, tmp_path):
    def broken():
        raise parallel.WorkersFailed("못 띄움")
    assert parallel.run_or_fallback(broken, lambda: "혼자", tmp_path) == "혼자"
    assert events("pool.fallback")[0]["err"]["type"] == "WorkersFailed"
    tok = CancelToken()
    tok.cancel()
    with pytest.raises(Cancelled):
        parallel.run_parts(parallel._selftest_part, [[1], [2]], [(), ()], 2, None, tok)
    assert events("pool.end")[0]["outcome"] == "cancelled"


# ---------------------------------------------------------------- 질의 도구
def _write(d: Path, run: str, rows: list[dict], stamp="20260101-000000", tail: bytes = b"") -> Path:
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"events_{stamp}_{run}_001.jsonl"
    base = {"ts": "2026-01-01T00:00:00.000+09:00", "mono": 0.0, "run": run}
    f.write_bytes(b"".join(json.dumps({**base, **r}, ensure_ascii=False).encode() + b"\n" for r in rows) + tail)
    return f


def _job(op, start, end, **kw):
    return [{"ev": "job.start", "op": op, "job": op, "mono": start, "name": "n"},
            {"ev": "job.end", "op": op, "job": op, "mono": end, "name": "n", "dur_ms": round((end - start) * 1000),
             "ok": True, "outcome": "ok", **kw}]


def test_query_keeps_runs_apart_and_skips_torn_lines(tmp_path, capsys):
    """두 실행의 같은 op id를 섞어 짝짓지 않고, 쓰다 잘린 줄은 건너뛴다."""
    d = tmp_path / "e"
    _write(d, "a" * 12, [{"ev": "run.start", "pid": 1}, _job(1, 0, 1)[0]], tail=b'{"ev":"job.end","op":1,"ru')
    _write(d, "b" * 12, [{"ev": "run.start", "pid": 1}, _job(1, 5, 9)[1], {"ev": "run.end", "exit_code": 0}],
           stamp="20260102-000000")
    got = ask(capsys, "open", "--dir", str(d))
    assert got["source"] == {"files": 2, "runs": 2, "skipped_lines": 1}
    assert [x["run"] for x in got["items"]] == ["a" * 12]
    assert [x["state"] for x in ask(capsys, "runs", "--dir", str(d))["items"]] == ["ended", "no_end"]
    assert ask(capsys, "runs", "--dir", str(d), "--run", "aaa")["source"]["runs"] == 1
    assert ask(capsys, "runs", "--dir", str(d), "--run", "last")["items"][0]["run"] == "b" * 12
    assert ask(capsys, "runs", "--dir", str(d), "--runs", "1")["source"]["runs"] == 1


def test_slow_splits_waiting_from_working(tmp_path, capsys):
    s, e = _job(1, 0, 10, queue_ms=700)
    ai = [{"ev": "ai.end", "op": n, "job": 1, "mono": m, "dur_ms": ms, "outcome": "ok", "engine": "api"}
          for n, m, ms in ((2, 4, 3000), (3, 5, 3000), (4, 60, 3000))]  # 1~4초와 2~5초가 겹침, 끝난 뒤의 것은 뺌
    pool = {"ev": "pool.end", "op": 5, "job": 1, "mono": 8, "dur_ms": 2000, "outcome": "ok", "first_ms": 500}
    lock = {"ev": "lock.wait", "job": 1, "mono": 9, "wait_ms": 1000, "lock": "extract"}
    _write(tmp_path, "a" * 12, [s, *ai, pool, lock, e])
    j = ask(capsys, "slow", "--dir", str(tmp_path))["items"][0]
    assert (j["dur_ms"], j["queue_ms"], j["ai_wait_ms"], j["pool_start_ms"], j["lock_wait_ms"], j["work_ms"]) == (
        10000, 700, 4000, 500, 1000, 4500)


def test_other_commands(events, capsys):
    with eventlog.job("erase_project", "gui", project="P"):
        for ok in (True, False):
            with eventlog.op("file", step="erase", project="P", file="G/F") as o:
                o.result({"state": "done"} if ok else {"state": "failed", "reason": "해시"})
                o.add(problems=[{"page": 3, "region": "본문", "status": "넘침"}])
        for _ in range(2):
            with pytest.raises(ValueError), eventlog.op("ai", engine="api", model="m"):
                _boom()
        with eventlog.op("ai", engine="api", model="m") as o:
            o.add(tokens_in=5, cost_usd=0.25)
    err = ask(capsys, "errors")["items"]
    assert len(err) == 1 and err[0]["count"] == 2 and "stack" not in err[0]
    assert ask(capsys, "errors", "--fp", err[0]["fp"][:5])["items"][0]["stack"]
    ai = ask(capsys, "ai")["items"][0]
    assert (ai["n"], ai["ok_rate"], ai["tokens_in"], ai["cost_usd"]) == (3, 0.333, 5, 0.25)
    f = ask(capsys, "files")["items"][0]
    assert f["outcome"] == "error" and f["times"] == 2 and f["problems"][0]["page"] == 3
    assert [x["what"] for x in ask(capsys, "stops")["items"]] == ["file:erase"]
    stats = {x["what"]: x for x in ask(capsys, "stats")["items"]}
    assert stats["file:erase"]["ok_rate"] == 0.5 and stats["job:erase_project"]["p50_ms"] >= 0
    assert [e["ev"] for e in ask(capsys, "recent", "--limit", "2")["items"]] == ["job.end", "ai.end"]
    assert len(ask(capsys, "recent", "--ev", "file.")["items"]) == 4
    assert ask(capsys, "runs")["items"][0]["state"] == "running"  # 이 프로세스가 아직 돌고 있다


def test_compose_counts_doubled_icon_numbers_only_on_new_pages():
    """한글 넣기 끝 줄의 doubled_numbers: 아이콘 숫자와 겹쳐 뺀 글자 숫자의 수 (예전 결과를 그대로 쓴 쪽은 빼고)."""
    from app.service._erase_compose import _doubled_numbers

    rep = {"pages_detail": [
        {"page": 1, "regions": {"본문": {"doubled_numbers": 2}, "이름": {}}},
        {"page": 2, "regions": {"본문": {"doubled_numbers": 1}}},
        {"page": 3, "reused": True, "regions": {"본문": {"doubled_numbers": 5}}},
    ]}
    assert _doubled_numbers(rep) == 3
    assert _doubled_numbers({"pages_detail": [{"page": 1, "regions": {"본문": {}}}]}) is None
    assert _doubled_numbers({}) is None

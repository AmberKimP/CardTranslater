"""이벤트 로그(app/eventlog.py, JSONL)에 묻는 도구. 결과는 JSON 하나 (항목마다 한 줄).

    .venv/Scripts/python scripts/events.py runs        실행 목록: 정상 종료했나 (ended·running·crashed·no_end)
    .venv/Scripts/python scripts/events.py open        끝나지 않은 동작과 마지막 진행 (멈춤·강제 종료 때 하던 일)
    .venv/Scripts/python scripts/events.py stops       멈추거나 실패했거나 일부가 빠진 작업과 그 까닭
    .venv/Scripts/python scripts/events.py errors      지문별 오류 횟수 (--fp 지문: 전체 스택까지)
    .venv/Scripts/python scripts/events.py slow        느린 작업: 기다린 시간(줄·AI·프로세스 시작·잠금)과 일한 시간
    .venv/Scripts/python scripts/events.py stats       동작별 횟수·성공률·소요 시간
    .venv/Scripts/python scripts/events.py ai          AI 엔진·모델별 성공률·시간·토큰·비용 (--by step: 단계별)
    .venv/Scripts/python scripts/events.py tries       오래 걸린 AI 요청 안의 시도와 쉰 까닭 (Gemini, 1.71부터. 도는 중인 요청도)
    .venv/Scripts/python scripts/events.py compare     같은 파일·단계의 쪽(칸)당 시간·비용·토큰을 버전끼리
    .venv/Scripts/python scripts/events.py edits       사람이 AI 결과를 고친 비율 (만든 모델·확인 필요였는지로 묶음)
    .venv/Scripts/python scripts/events.py ui          창별 연 횟수·머문 시간·클릭 (알림 창은 띄운 함수별)
    .venv/Scripts/python scripts/events.py stalls      화면이 멈춘 시간 (하던 화면 함수별)
    .venv/Scripts/python scripts/events.py files       파일·단계별 마지막 결과와 문제 칸
    .venv/Scripts/python scripts/events.py recent      최근 이벤트 원본, 새것부터 (--ev job. --job 3)

기본 조회 대상: 이 PC의 이벤트 로그 폴더(%LOCALAPPDATA%/CardTranslater/logs/events, 환경변수 CARDTRANSLATER_LOG_DIR가
있으면 그 아래 events)의 최근 실행 20개. --runs 0이면 전부, --run으로 하나, --dir·--file로 다른 곳의 로그.
--version 1.57이면 1.57.x의 실행만 (그 가운데 최근 --runs개).
ai --by: engine·model·step·version·project·file·page·outcome 가운데 쉼표로. step은 요청의 용도(purpose), 용도를 적지 않던
1.58 이하의 로그는 그 요청을 한 단계나 작업의 이름. compare의 쪽(칸)당 값은 실행마다 낸 값의 중앙값이라 runs가 3보다
작으면 버전 차이라고 말할 수 없다.
ai의 tokens_in은 캐시에 들지 않은 입력만, tokens_in_all은 캐시 쓰기·읽기까지 더한 입력 (1.55 이하의 로그에는 캐시 값이 없다).
outcome: ok | error(오류) | stopped(한도·확인 필요 등으로 멈춤) | cancelled(사람이 취소). 시간은 ms.
ok_rate = ok / (전체 - cancelled).
slow의 away_ms: 그 작업이 도는 동안 앱이 뒤로 가 있던 시간, ram_free_min_mb: 동시 처리 중 가장 적었던 빈 메모리 (1.71부터).
ui의 other: 단추가 아닌 누름 (press·dbl·rclick·cancel, off = 꺼진 단추). clicks·top은 예전과 같이 단추·메뉴·단축키만 (1.71부터).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.eventlog import NAME_RE, event_dir  # noqa: E402


# ---------------------------------------------------------------- 읽기
class Run:
    """실행 하나의 이벤트 (조각 파일을 이은 것)."""

    def __init__(self, run_id: str):
        self.id = run_id
        self.events: list[dict] = []
        self.files: list[str] = []
        self.late: dict[int, list[dict]] = {}  # 동작이 끝나기를 기다리는 ai.late
        self.ops: dict[int, dict] = {}  # op id -> {"start", "end"}: 실행마다 따로라 다른 실행과 섞이지 않는다

    def feed(self, e: dict) -> None:
        self.events.append(e)
        if e["ev"] == "run.part":  # 앞 조각 없이 이 파일만 있어도 끝나지 않은 동작을 안다
            for s in e.get("open") or []:
                self.ops.setdefault(s["op"], {}).setdefault("start", s)
        kind = e["ev"].rsplit(".", 1)[-1]
        if "op" in e and kind in ("start", "end"):
            self.ops.setdefault(e["op"], {})[kind] = e
        if e["ev"] == "ai.late":  # 버린 뒤에 온 답의 토큰·비용. 다른 모델로 넘긴 요청이면 끝나기 전에 올 수도 있다
            self.late.setdefault(e.get("in_op"), []).append(e)
        op = e.get("in_op") if e["ev"] == "ai.late" else e.get("op") if kind == "end" else None
        if op in self.late and (end := self.ops.get(op, {}).get("end")):
            for x in self.late.pop(op):
                for k in AI_SUMS:
                    if x.get(k):
                        end[k] = (end.get(k) or 0) + x[k]

    @property
    def info(self) -> dict:
        return next((e for e in self.events if e["ev"] in ("run.start", "run.part")), {})

    @property
    def end(self) -> dict | None:
        return next((e for e in reversed(self.events) if e["ev"] == "run.end"), None)

    def state(self, live: bool) -> str:
        """ended | running | crashed(끝 기록 없이 프로세스가 없음) | no_end(다른 곳의 로그라 알 수 없음)."""
        if self.end:
            return "ended"
        return ("running" if _alive(self.info) else "crashed") if live else "no_end"


def _alive(info: dict) -> bool:
    try:
        import psutil

        p = psutil.Process(info["pid"])
        # 같은 번호를 다시 받은 다른 프로세스는 이 실행보다 늦게 시작했다
        return p.create_time() <= datetime.fromisoformat(info["ts"]).timestamp() + 1
    except Exception:  # noqa: BLE001 - 없는 프로세스
        return False


def _order(p: Path) -> tuple:
    m = NAME_RE.fullmatch(p.name)
    return (m.group(1), m.group(2), int(m.group(3))) if m else ("", p.name, 0)


def load(paths: list[Path]) -> tuple[list[Run], int]:
    """(오래된 실행부터, 건너뛴 줄 수). 쓰다 잘린 줄과 이벤트가 아닌 줄은 건너뛴다."""
    runs: dict[str, Run] = {}
    bad = 0
    for p in sorted(paths, key=_order):
        for raw in p.read_bytes().split(b"\n"):
            if not raw.strip():
                continue
            try:
                e = json.loads(raw.decode("utf-8"))
                run = runs.setdefault(e["run"], Run(e["run"]))
                e["ts"], e["mono"], e["ev"]
                run.feed(e)
            except (ValueError, KeyError, TypeError, AttributeError):
                bad += 1
                continue
            if p.name not in run.files:
                run.files.append(p.name)
    return [r for r in runs.values() if r.events], bad


def _has_version(run_info: dict, want: str) -> bool:
    """want가 1.57이면 1.57·1.57.1은 맞고 1.5·1.570은 아니다."""
    return (str(run_info.get("version") or "") + ".").startswith(want.rstrip(".") + ".")


def _first_event(p: Path) -> dict:
    try:
        with open(p, "rb") as f:
            e = json.loads(f.readline().decode("utf-8"))
        return e if isinstance(e, dict) else {}
    except (OSError, ValueError):
        return {}


def pick(args) -> tuple[list[Run], dict, bool]:
    live = not args.file and not args.dir
    if args.file:
        paths = [Path(f) for f in args.file]
    else:
        d = Path(args.dir) if args.dir else event_dir()
        paths = sorted((f for f in d.glob("events_*.jsonl") if NAME_RE.fullmatch(f.name)), key=_order)
        if args.version:  # 조각마다 첫 줄에 버전이 있다
            paths = [f for f in paths if _has_version(_first_event(f), args.version)]
        ids = list(dict.fromkeys(_order(f)[1] for f in paths))
        if args.run and args.run != "last":
            ids = [i for i in ids if i.startswith(args.run)]
        elif args.run == "last":
            ids = ids[-1:]
        elif args.runs > 0:
            ids = ids[-args.runs:]
        paths = [f for f in paths if _order(f)[1] in set(ids)]
    runs, bad = load(paths)
    if args.file and args.run:
        runs = runs[-1:] if args.run == "last" else [r for r in runs if r.id.startswith(args.run)]
    if args.version:
        runs = [r for r in runs if _has_version(r.info, args.version)]
    return runs, {"files": len(paths), "runs": len(runs), "skipped_lines": bad}, live


# ---------------------------------------------------------------- 도움 함수
def _finished(runs: list[Run], ev: str | None = None) -> list[tuple[Run, dict]]:
    return [(r, o["end"]) for r in runs for o in r.ops.values()
            if "end" in o and (ev is None or o["end"]["ev"] == ev + ".end")]


def _label(e: dict) -> str:
    base = e["ev"].rsplit(".", 1)[0]
    detail = e.get("name") or e.get("step") or "/".join(x for x in (e.get("engine"), e.get("model")) if x)
    return f"{base}:{detail}" if detail else base


def _times(ms: list[int]) -> dict:
    s = sorted(ms)
    return {"p50_ms": s[(len(s) - 1) // 2], "p95_ms": s[round((len(s) - 1) * 0.95)], "max_ms": s[-1],
            "total_ms": sum(s)} if s else {}


def _outcomes(ends: list[dict]) -> dict:
    c = Counter(e["outcome"] for e in ends)
    tried = len(ends) - c["cancelled"]  # 사람이 취소한 것은 성공률에서 뺀다
    return {"n": len(ends), **c, "ok_rate": round(c["ok"] / tried, 3) if tried else None}


def _union(spans: list[tuple[float, float]], lo: float, hi: float) -> int:
    """겹친 구간을 한 번만 센 길이 (ms), lo~hi 안에서."""
    total, at = 0.0, lo
    for a, b in sorted(spans):
        a, b = max(a, at), min(b, hi)
        if b > a:
            total += b - a
            at = b
    return round(total * 1000)


def _span(o: dict, last: float) -> tuple[float, float]:
    """동작의 (시작, 끝) 단조 시각. 끝나지 않았으면 그 실행의 마지막 이벤트까지."""
    if "end" in o:
        return o["end"]["mono"] - o["end"]["dur_ms"] / 1000, o["end"]["mono"]
    return o["start"]["mono"], last


def _keep(e: dict, *names: str) -> dict:
    return {n: e[n] for n in names if e.get(n) is not None}


def _step(run: Run, e: dict) -> str | None:
    """AI 요청이 한 일: 용도(purpose), 없으면 바깥 동작의 단계, 그것도 없으면 작업 이름."""
    if e.get("purpose"):
        return e["purpose"]
    seen, been = e, set()  # been: 깨진 로그에서 바깥 동작이 돌고 돌아도 멈추게
    while (p := seen.get("parent")) not in been and (up := run.ops.get(p)) is not None:
        been.add(p)
        seen = up.get("end") or up["start"]
        if seen.get("step") or seen["ev"].startswith("job."):
            return seen.get("step") or seen.get("name")
    return None


AI_SUMS = ("tokens_in", "tokens_cache_write", "tokens_cache_read", "tokens_out", "tokens_think", "cost_usd", "cost_equiv_usd")


def _ai_sums(es: list[dict]) -> dict:
    sums = {k: round(sum(e.get(k) or 0 for e in es), 4) for k in AI_SUMS}
    sums["tokens_in_all"] = sums["tokens_in"] + sums["tokens_cache_write"] + sums["tokens_cache_read"]
    return sums


def _median(xs: list):
    return sorted(xs)[(len(xs) - 1) // 2] if xs else None


def _version_key(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else -1 for x in v.split("."))


# ---------------------------------------------------------------- 명령
def cmd_runs(runs, args, live):
    out = []
    for r in reversed(runs):
        ends = [o["end"] for o in r.ops.values() if o.get("end", {}).get("ev") == "job.end"]
        out.append({"run": r.id, "state": r.state(live), "start": r.info.get("ts"), "last": r.events[-1]["ts"],
                    **_keep(r.info, "kind", "version", "commit", "tree", "pid"), **_keep(r.end or {}, "exit_code", "dropped"),
                    "jobs": dict(Counter(e["outcome"] for e in ends)),
                    "open_ops": sum("end" not in o for o in r.ops.values()), "files": r.files})
    return out


def cmd_open(runs, args, live):
    out = []
    for r in reversed(runs):
        last = r.events[-1]["mono"]
        prog = {e.get("job"): e for e in r.events if e["ev"] == "job.progress"}  # 마지막 것이 남는다
        for oid, o in sorted(r.ops.items()):
            if "end" in o or "start" not in o:
                continue
            s = o["start"]
            p = prog.get(oid) if s["ev"] == "job.start" else None
            out.append({"run": r.id, "run_state": r.state(live), "what": _label(s), "since": s["ts"],
                        "elapsed_ms": round((last - s["mono"]) * 1000),  # 그 실행의 마지막 이벤트까지
                        **_keep(s, "op", "job", "parent", "project", "file"),
                        **({"last_progress": _keep(p, "ts", "stage", "done", "total", "page")} if p else {})})
    return out


def cmd_stops(runs, args, live):
    out = []
    for r, e in _finished(runs):
        if e["ev"] not in ("job.end", "file.end") or e["outcome"] == "cancelled" and not args.cancelled:
            continue
        failed = e.get("failed") or e.get("n_failed")
        slow = e.get("slow_cells") or e.get("recheck_slow")  # 늦어서 두 번째 확인을 하지 못한 칸
        if e["outcome"] == "ok" and not failed and not slow:
            continue
        out.append({"ts": e["ts"], "run": r.id, "what": _label(e), "outcome": e["outcome"],
                    **_keep(e, "job", "op", "project", "file", "state", "reason", "retry_after", "exit_code", "err",
                            "n_issues", "issue_kinds", "n_blocking"),
                    **({"failed": failed} if failed else {}), **({"slow_cells": slow} if slow else {}),
                    **_keep(e, "failed_pages", "failed_why")})
    return sorted(out, key=lambda x: x["ts"], reverse=True)


def cmd_errors(runs, args, live):
    groups: dict[str, dict] = {}
    for r in runs:
        for e in r.events:
            err = e.get("err")
            if not isinstance(err, dict):
                continue
            g = groups.setdefault(err["fp"], {"seen": set(), "runs": set(), "in": Counter(), "first": e["ts"]})
            g["seen"].add((r.id, err["id"]))  # 위로 전파된 같은 오류는 한 번
            g["runs"].add(r.id)
            g["in"][_label(e)] += 1
            g.update(last=e["ts"], err=err)
    stacks = {e["fp"]: e["stack"] for r in runs for e in r.events if e["ev"] == "error.stack"}
    out = [{"fp": fp, "count": len(g["seen"]), "runs": len(g["runs"]),
            **_keep(g["err"], "type", "cause", "at", "msg"), "in": dict(g["in"]), "first": g["first"], "last": g["last"],
            **({"stack": stacks.get(fp)} if args.fp else {})}
           for fp, g in groups.items() if not args.fp or fp.startswith(args.fp)]
    return sorted(out, key=lambda x: (-x["count"], x["fp"]))


def cmd_slow(runs, args, live):
    out = []
    for r in runs:
        last = r.events[-1]["mono"]
        for oid, o in r.ops.items():
            e = o.get("end") or o["start"]
            if not e["ev"].startswith("job."):
                continue
            lo, hi = _span(o, last)
            inside = [x for x in r.ops.values() if (x.get("end") or x["start"]).get("job") == oid]
            ai = [_span(x, last) for x in inside if (x.get("end") or x["start"])["ev"].startswith("ai.")]
            spawn = []
            for x in inside:
                if x.get("end", {}).get("first_ms") is not None:
                    a, _b = _span(x, last)
                    spawn.append((a, a + x["end"]["first_ms"] / 1000))
            lock = [(x["mono"] - x["wait_ms"] / 1000, x["mono"]) for x in r.events
                    if x["ev"] == "lock.wait" and x.get("job") == oid]
            steps = sorted((x["end"] for x in inside if x.get("end", {}).get("ev") in ("file.end", "icons.end")),
                           key=lambda s: -s["dur_ms"])[:5]
            waited = _union(ai + spawn + lock, lo, hi)
            focus = any(x["ev"] in ("ui.screen", "ui.focus") for x in r.events)  # 예전 기록에는 없다: 0이 아니라 모름
            low = [x["end"]["ram_free_min_mb"] for x in inside if x.get("end", {}).get("ram_free_min_mb") is not None]
            dur = round((hi - lo) * 1000)
            out.append({"run": r.id, "job": oid, "what": _label(e), "start": (o.get("start") or {}).get("ts"),
                        **_keep(e, "project"), "outcome": e.get("outcome", "open"), "dur_ms": dur,
                        "queue_ms": e.get("queue_ms", 0),  # 시작하기 전에 줄 서서 기다림 (dur_ms 밖)
                        "ai_wait_ms": _union(ai, lo, hi), "ai_requests": len(ai),
                        "pool_start_ms": _union(spawn, lo, hi), "lock_wait_ms": _union(lock, lo, hi),
                        "work_ms": dur - waited, **({"away_ms": _union(_away(r), lo, hi)} if focus else {}),  # 그동안 다른 프로그램을 보고 있었다
                        **_keep(e, "rss_mb", "ram_free_mb"), **({"ram_free_min_mb": min(low)} if low else {}),
                        "slowest_steps": [{"what": _label(s), "file": s.get("file") or "", "dur_ms": s["dur_ms"],
                                           **_keep(s, "stages_ms")} for s in steps]})  # 쪽마다의 단계 시간을 더한 값
    return sorted(out, key=lambda x: -(x["dur_ms"] + x["queue_ms"]))


def cmd_stats(runs, args, live):
    ends, opened = defaultdict(list), Counter()
    for r in runs:
        for o in r.ops.values():
            if "end" in o:
                ends[_label(o["end"])].append(o["end"])
            else:
                opened[_label(o["start"])] += 1
    return [{"what": k, **_outcomes(ends[k]), "open": opened[k], **_times([e["dur_ms"] for e in ends[k]])}
            for k in sorted(set(ends) | set(opened))]


def cmd_ai(runs, args, live):
    by = defaultdict(list)
    for r, e in _finished(runs, "ai"):
        outer = [(o.get("end") or o["start"]) for o in (r.ops.get(e.get("parent")), r.ops.get(e.get("job"))) if o]
        val = {"step": lambda: _step(r, e), "version": lambda: r.info.get("version"),
               "model": lambda: e.get("model_used") or e.get("model"),  # Gemini가 다른 모델로 넘겼으면 실제 모델
               **{k: lambda k=k: next((x[k] for x in outer if x.get(k)), None) for k in ("project", "file")}}
        by[tuple(val[k]() if k in val else e.get(k) for k in args.by)].append(e)
    out = []
    for key, es in sorted(by.items(), key=lambda kv: -len(kv[1])):
        out.append({**dict(zip(args.by, key)), **_outcomes(es), **_times([e["dur_ms"] for e in es]), **_ai_sums(es),
                    **({"cells": n} if (n := sum(e.get("cells") or 0 for e in es)) else {}),
                    "errors": dict(Counter(f"{e['err']['type']} {e['err']['fp']}" for e in es if "err" in e))})
    return out


def cmd_tries(runs, args, live):
    """AI 요청 안의 시도(ai.try)와 쉰 시간(ai.wait): 오래 걸린 요청이 무엇을 기다렸나. 끝나지 않은 요청도 나온다."""
    out = []
    for r in runs:
        last = r.events[-1]["mono"]
        steps = defaultdict(list)
        for e in r.events:
            if e["ev"] in ("ai.try", "ai.wait"):
                steps[e.get("in_op")].append(e)
        for oid, es in steps.items():
            o = r.ops.get(oid)
            if not o:
                continue
            a = o.get("end") or o["start"]
            lo, hi = _span(o, last)
            tries, waits = [e for e in es if e["ev"] == "ai.try"], [e for e in es if e["ev"] == "ai.wait"]
            out.append({"run": r.id, "op": oid, "ts": (o.get("start") or a)["ts"], "step": _step(r, a), **_keep(a, "engine", "model", "page"),
                        "outcome": a.get("outcome", "open"), "dur_ms": round((hi - lo) * 1000),
                        "server_ms": sum(e["dur_ms"] for e in tries), "wait_ms": sum(e["wait_ms"] for e in waits),
                        "results": dict(Counter(e["outcome"] for e in tries)), "why_waited": dict(Counter(e["why"] for e in waits)),
                        "steps": [f"{e['model']} key{e['key_no']} {e['outcome']} {e['dur_ms']}ms" if e["ev"] == "ai.try"
                                  else f"wait {e['why']} {e['wait_ms']}ms" for e in es][:30]})
    return sorted(out, key=lambda x: -x["dur_ms"])


def _away(run: Run) -> list[tuple[float, float]]:
    """앱이 뒤로 가 있던 구간 (단조 시각)."""
    out, left = [], None
    for e in run.events:
        if e["ev"] == "ui.focus":
            if not e["active"]:
                left = e["mono"]
            elif left is not None:
                out.append((left, e["mono"]))
                left = None
    return out + ([(left, run.events[-1]["mono"])] if left is not None else [])


def cmd_compare(runs, args, live):
    groups: dict[tuple, dict] = defaultdict(lambda: defaultdict(list))
    for r, e in _finished(runs, "file"):
        step = e.get("step")
        if e["outcome"] != "ok":
            continue
        ai = [o["end"] for o in r.ops.values() if o.get("end", {}).get("ev") == "ai.end" and o["end"].get("parent") == e["op"]]
        if step in ("extract", "recheck"):  # 이미 읽은 쪽은 건너뛰므로 실제로 읽은 쪽만 센다
            if any(x.get("call") for x in ai):
                continue  # 일괄 처리: 기다린 시간이 이 동작 밖이라 쪽당 시간을 말할 수 없다
            n, unit = sum(x["outcome"] == "ok" for x in ai), "page"
        elif step == "translate":
            n, unit = e.get("translated"), "cell"
        else:
            n, unit = e.get("pages"), "page"
            if e.get("n_reused_pages"):
                continue  # 한글 넣기: 안 바뀐 쪽은 예전 결과를 다시 써서 pages가 실제로 한 쪽 수가 아니다
        if not n:
            continue
        s = _ai_sums(ai)
        key = (e.get("project"), e.get("file"), step, e.get("engine"), e.get("model"), bool(e.get("test")), unit,
               n if step in ("erase", "compose") else None)  # 시작하는 시간이 있어 쪽 수가 다르면 견줄 수 없다
        groups[key][str(r.info.get("version"))].append(
            {"n": n, "ms": round(e["dur_ms"] / n), "workers": e.get("workers"),
             **({"cost": (s["cost_usd"] or s["cost_equiv_usd"]) / n, "in": s["tokens_in_all"] / n,
                 "out": s["tokens_out"] / n} if ai else {})})
    out = []
    for (project, file, step, engine, model, test, unit, pages), vers in groups.items():
        rows = []
        for v, xs in sorted(vers.items(), key=lambda kv: _version_key(kv[0])):
            ai = [x for x in xs if "cost" in x]
            rows.append({"version": v, "runs": len(xs), "units": sum(x["n"] for x in xs), "ms_per_unit": _median([x["ms"] for x in xs]),
                         **({"workers": sorted({x["workers"] for x in xs if x["workers"]})} if any(x["workers"] for x in xs) else {}),
                         **({"cost_per_unit": round(_median([x["cost"] for x in ai]), 6),
                             "tokens_in_per_unit": round(_median([x["in"] for x in ai])),
                             "tokens_out_per_unit": round(_median([x["out"] for x in ai]))} if ai else {})})
        out.append({**_keep({"project": project, "file": file, "step": step, "engine": engine, "model": model}, "project", "file",
                            "step", "engine", "model"), **({"test": True} if test else {}), "unit": unit, **({"pages": pages} if pages else {}), "versions": rows})
    return sorted(out, key=lambda x: (-len(x["versions"]), x["step"] or "", x.get("file") or ""))


def cmd_edits(runs, args, live):
    cells: dict[tuple, list[dict]] = defaultdict(list)
    for r in runs:
        for e in r.events:
            if e["ev"] == "edit.saved":
                cells[(e["what"], e.get("project"), e.get("file"), e.get("page"), e.get("region"))].append(e)
    groups = defaultdict(list)
    for es in cells.values():  # 한 칸을 여러 번 저장해도 한 번으로
        es.sort(key=lambda e: e["ts"])
        groups[(es[0]["what"], es[0].get("made_by"), es[0].get("flagged"))].append(es)
    out = []
    for (what, made_by, flagged), g in groups.items():
        # 번역은 마지막에 저장한 글이 초벌과 다른가로 본다 (고쳤다가 되돌린 칸은 고친 것이 아니다)
        chars = [es[-1]["draft_changed"] if es[-1].get("draft_changed") is not None else sum(e["chars_changed"] for e in es)
                 for es in g]
        twice = [es for es in g if len(es[0].get("readings") or []) > 1]
        out.append({"what": what, "made_by": made_by, "flagged": flagged, "cells": len(g), "changed": sum(map(bool, chars)),
                    "changed_rate": round(sum(map(bool, chars)) / len(g), 3), "chars_changed": sum(chars),
                    # 여러 번 읽은 칸: 마지막에 저장한 글과 같게 읽은 모델
                    **({"read_twice": len(twice), "same_as": dict(Counter(
                        m for es in twice for m in set(es[-1].get("same_as") or ["(없음)"])))} if twice else {})})
    return sorted(out, key=lambda x: (x["what"], -x["cells"]))


def cmd_ui(runs, args, live):
    win: dict[tuple, dict] = defaultdict(lambda: {"opens": 0, "dwell": [], "clicks": Counter(), "other": Counter(), "in_job": 0})
    for r in runs:
        last = r.events[-1]["mono"]
        jobs = [_span(o, last) for o in r.ops.values() if (o.get("end") or o["start"])["ev"].startswith("job.")]
        for e in r.events:
            if e["ev"] not in ("ui.open", "ui.close", "ui.click"):  # 창 표가 아님 (stalls·recent로 본다)
                continue
            w = win[(e["win"], e.get("by") if e["win"] == "0Z" else None)]
            if e["ev"] == "ui.open":
                w["opens"] += 1
            elif e["ev"] == "ui.close":
                w["dwell"].append(e["dur_ms"])
            elif e["via"] in ("press", "dbl", "rclick", "off", "cancel"):  # 단추가 아닌 누름 (1.71부터): clicks는 예전과 같은 뜻으로 둔다
                w["other"][f"{e['name']} {e['via']}"] += 1
            elif e["via"] != "code":
                w["clicks"][f"{e['name']} {e['via']}"] += 1
                w["in_job"] += any(a <= e["mono"] <= b for a, b in jobs)  # 작업이 도는 동안 누름
    return sorted(({"win": k[0], **({"by": k[1]} if k[0] == "0Z" else {}), "opens": w["opens"], **_times(w["dwell"]),
                    "clicks": sum(w["clicks"].values()), "clicks_in_job": w["in_job"], "top": dict(w["clicks"].most_common(8)),
                    **({"other": dict(w["other"].most_common(8))} if w["other"] else {})}
                   for k, w in win.items()), key=lambda x: (-x.get("total_ms", 0), -x["clicks"]))


def cmd_stalls(runs, args, live):
    by = defaultdict(list)
    for r in runs:
        for e in r.events:
            if e["ev"] == "ui.stall":
                at = e.get("at") or []
                by[next((f for f in at if f.startswith("app/qt/")), at[0] if at else None)].append(e)
    out = []
    for where, es in by.items():
        worst = max(es, key=lambda e: e["dur_ms"])
        out.append({"screen": where, "n": len(es), **_times([e["dur_ms"] for e in es]), "wins": dict(Counter(e["win"] for e in es)),
                    "worst": _keep(worst, "ts", "run", "at"),
                    **({"native": n} if (n := sum(bool(e.get("native")) for e in es)) else {})})  # 파일 고르기 창이었을 수 있음
    return sorted(out, key=lambda x: -x["total_ms"])


def cmd_files(runs, args, live):
    last: dict[tuple, dict] = {}
    n = Counter()
    for r, e in sorted(_finished(runs, "file"), key=lambda x: x[1]["ts"]):
        key = (e.get("project"), e.get("file"), e.get("step"))
        n[key] += 1
        last[key] = {"ts": e["ts"], "run": r.id, **_keep(e, "project", "file", "step", "outcome", "state", "reason"),
                     "times": n[key], **_keep(e, "dur_ms", "pages", "workers", "slowest", "stages_ms", "failed_pages", "failed_why",
                                              "warnings", "status", "problems", "err")}
    return sorted(last.values(), key=lambda x: (x["outcome"] == "ok" and not x.get("problems"), x["ts"]))


def cmd_recent(runs, args, live):
    ev = [e for r in runs for e in r.events if (not args.ev or e["ev"].startswith(args.ev))
          and (args.job is None or args.job in (e.get("job"), e.get("op")))]
    return sorted(ev, key=lambda e: datetime.fromisoformat(e["ts"]))[::-1]


COMMANDS = {"runs": cmd_runs, "open": cmd_open, "stops": cmd_stops, "errors": cmd_errors, "slow": cmd_slow,
            "stats": cmd_stats, "ai": cmd_ai, "tries": cmd_tries, "compare": cmd_compare, "edits": cmd_edits, "ui": cmd_ui, "stalls": cmd_stalls,
            "files": cmd_files, "recent": cmd_recent}
BY = ("engine", "model", "step", "version", "project", "file", "page", "outcome")


def _by(text: str) -> list[str]:
    keys = [k for k in text.split(",") if k]
    if not keys or set(keys) - set(BY):
        raise argparse.ArgumentTypeError(f"쓸 수 있는 것: {', '.join(BY)}")
    return keys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scripts/events.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=COMMANDS)
    ap.add_argument("--run", help="실행 id(앞부분만도 됨) 또는 last")
    ap.add_argument("--runs", type=int, default=20, help="최근 실행 몇 개를 볼지 (기본 20, 0 = 전부)")
    ap.add_argument("--version", help="이 버전의 실행만 (앞부분만도 됨: 1.57)")
    ap.add_argument("--by", type=_by, default=["engine", "model"], help="ai: 묶을 것, 쉼표로 (예: step,version)")
    ap.add_argument("--dir", help="이벤트 로그 폴더 (기본: 이 PC의 폴더)")
    ap.add_argument("--file", action="append", help="이벤트 로그 파일 (여러 번 쓸 수 있음)")
    ap.add_argument("--limit", type=int, default=20, help="몇 항목까지 (기본 20)")
    ap.add_argument("--fp", help="errors: 이 지문만, 전체 스택까지")
    ap.add_argument("--ev", help="recent: 이름이 이렇게 시작하는 이벤트만 (예: job. 또는 error)")
    ap.add_argument("--job", type=int, help="recent: 이 작업의 이벤트만 (--run과 함께)")
    ap.add_argument("--cancelled", action="store_true", help="stops: 사람이 취소한 것도")
    args = ap.parse_args(argv)
    args.limit = max(1, args.limit)
    try:
        runs, source, live = pick(args)
    except OSError as e:
        print(json.dumps({"error": f"로그를 읽지 못함: {e}"}, ensure_ascii=False))
        return 1
    items = COMMANDS[args.command](runs, args, live)
    shown = items[:args.limit]
    head = json.dumps({"command": args.command, "source": source, "total": len(items)}, ensure_ascii=False)
    body = ",\n".join(json.dumps(x, ensure_ascii=False) for x in shown)
    print(f'{head[:-1]}, "items": [\n{body}\n]}}' if shown else f'{head[:-1]}, "items": []}}')
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

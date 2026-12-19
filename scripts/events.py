"""이벤트 로그(app/eventlog.py, JSONL)에 묻는 도구. 결과는 JSON 하나 (항목마다 한 줄).

    .venv/Scripts/python scripts/events.py runs        실행 목록: 정상 종료했나 (ended·running·crashed·no_end)
    .venv/Scripts/python scripts/events.py open        끝나지 않은 동작과 마지막 진행 (멈춤·강제 종료 때 하던 일)
    .venv/Scripts/python scripts/events.py stops       멈추거나 실패했거나 일부가 빠진 작업과 그 까닭
    .venv/Scripts/python scripts/events.py errors      지문별 오류 횟수 (--fp 지문: 전체 스택까지)
    .venv/Scripts/python scripts/events.py slow        느린 작업: 기다린 시간(줄·AI·프로세스 시작·잠금)과 일한 시간
    .venv/Scripts/python scripts/events.py stats       동작별 횟수·성공률·소요 시간
    .venv/Scripts/python scripts/events.py ai          AI 엔진·모델별 성공률·시간·토큰·비용
    .venv/Scripts/python scripts/events.py files       파일·단계별 마지막 결과와 문제 칸
    .venv/Scripts/python scripts/events.py recent      최근 이벤트 원본, 새것부터 (--ev job. --job 3)

기본 조회 대상: 이 PC의 이벤트 로그 폴더(%LOCALAPPDATA%/CardTranslater/logs/events, 환경변수 CARDTRANSLATER_LOG_DIR가
있으면 그 아래 events)의 최근 실행 20개. --runs 0이면 전부, --run으로 하나, --dir·--file로 다른 곳의 로그.
ai의 tokens_in은 캐시에 들지 않은 입력만, tokens_in_all은 캐시 쓰기·읽기까지 더한 입력 (1.55 이하의 로그에는 캐시 값이 없다).
outcome: ok | error(오류) | stopped(한도·확인 필요 등으로 멈춤) | cancelled(사람이 취소). 시간은 ms.
ok_rate = ok / (전체 - cancelled).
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
        self.ops: dict[int, dict] = {}  # op id -> {"start", "end"}: 실행마다 따로라 다른 실행과 섞이지 않는다

    def feed(self, e: dict) -> None:
        self.events.append(e)
        if e["ev"] == "run.part":  # 앞 조각 없이 이 파일만 있어도 끝나지 않은 동작을 안다
            for s in e.get("open") or []:
                self.ops.setdefault(s["op"], {}).setdefault("start", s)
        kind = e["ev"].rsplit(".", 1)[-1]
        if "op" in e and kind in ("start", "end"):
            self.ops.setdefault(e["op"], {})[kind] = e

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


def pick(args) -> tuple[list[Run], dict, bool]:
    live = not args.file and not args.dir
    if args.file:
        paths = [Path(f) for f in args.file]
    else:
        d = Path(args.dir) if args.dir else event_dir()
        paths = sorted((f for f in d.glob("events_*.jsonl") if NAME_RE.fullmatch(f.name)), key=_order)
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


# ---------------------------------------------------------------- 명령
def cmd_runs(runs, args, live):
    out = []
    for r in reversed(runs):
        ends = [o["end"] for o in r.ops.values() if o.get("end", {}).get("ev") == "job.end"]
        out.append({"run": r.id, "state": r.state(live), "start": r.info.get("ts"), "last": r.events[-1]["ts"],
                    **_keep(r.info, "kind", "version", "commit", "pid"), **_keep(r.end or {}, "exit_code", "dropped"),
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
        if e["outcome"] == "ok" and not failed:
            continue
        out.append({"ts": e["ts"], "run": r.id, "what": _label(e), "outcome": e["outcome"],
                    **_keep(e, "job", "op", "project", "file", "state", "reason", "retry_after", "exit_code", "err",
                            "n_issues", "issue_kinds", "n_blocking"),
                    **({"failed": failed} if failed else {}), **_keep(e, "failed_pages", "failed_why")})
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
            dur = round((hi - lo) * 1000)
            out.append({"run": r.id, "job": oid, "what": _label(e), "start": (o.get("start") or {}).get("ts"),
                        **_keep(e, "project"), "outcome": e.get("outcome", "open"), "dur_ms": dur,
                        "queue_ms": e.get("queue_ms", 0),  # 시작하기 전에 줄 서서 기다림 (dur_ms 밖)
                        "ai_wait_ms": _union(ai, lo, hi), "ai_requests": len(ai),
                        "pool_start_ms": _union(spawn, lo, hi), "lock_wait_ms": _union(lock, lo, hi),
                        "work_ms": dur - waited,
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
    for _r, e in _finished(runs, "ai"):
        by[(e.get("engine"), e.get("model"))].append(e)
    out = []
    for (engine, model), es in sorted(by.items(), key=lambda kv: -len(kv[1])):
        sums = {k: round(sum(e.get(k) or 0 for e in es), 4)
                for k in ("tokens_in", "tokens_cache_write", "tokens_cache_read", "tokens_out", "tokens_think", "cost_usd",
                          "cost_equiv_usd")}
        sums["tokens_in_all"] = sums["tokens_in"] + sums["tokens_cache_write"] + sums["tokens_cache_read"]
        out.append({"engine": engine, "model": model, **_outcomes(es), **_times([e["dur_ms"] for e in es]), **sums,
                    "errors": dict(Counter(f"{e['err']['type']} {e['err']['fp']}" for e in es if "err" in e))})
    return out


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
            "stats": cmd_stats, "ai": cmd_ai, "files": cmd_files, "recent": cmd_recent}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scripts/events.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=COMMANDS)
    ap.add_argument("--run", help="실행 id(앞부분만도 됨) 또는 last")
    ap.add_argument("--runs", type=int, default=20, help="최근 실행 몇 개를 볼지 (기본 20, 0 = 전부)")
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

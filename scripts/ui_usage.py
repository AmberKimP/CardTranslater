"""클릭 기록([UI] 줄, app/qt/ui_log.py)으로 창·버튼별 사용 통계를 낸다.

    .venv/Scripts/python scripts/ui_usage.py                 # 로그 폴더의 cardtranslater.log*
    .venv/Scripts/python scripts/ui_usage.py 로그1 로그2 ...

- 창·버튼별 누른 수 (via별: click·shortcut·key·menu·drag·code)
- 창 사이 이동 (같은 세션 안 연속 기록의 창이 바뀐 수)
- 창 안 포인터 이동 거리 (같은 창의 연속 마우스 기록 사이 거리, 60초 넘게 쉬면 끊음)
- 카드 보기 아이콘 고리: 상자 그림(cv.box) → 저장(save_btn·Ctrl+S)의 시간·거리, 저장 사이 시간
"""
from __future__ import annotations

import collections
import math
import re
import statistics
import sys
from datetime import datetime
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:,(\d{1,6}))? .*? cardtranslater\.ui: \[UI\] "
                  r"(\S+) (.+?) via=(\w+)(?: pos=(-?\d+),(-?\d+))?")
START = "=== CardTranslater 시작 ==="
GAP_S = 60
SAVE_KEYS = {"save_btn", "key:Ctrl+S"}


def _logs(args: list[str]) -> list[Path]:
    if args:
        return [Path(a) for a in args]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app import applog

    d = applog.log_dir()
    return sorted(d.glob("cardtranslater.log*"), key=lambda p: p.stat().st_mtime)


def read(paths: list[Path]) -> list[tuple]:
    """(세션, 시각, 창, 이름, via, x, y)."""
    out, session = [], 0
    for p in paths:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                if START in line:
                    session += 1
                    continue
                m = LINE.match(line)
                if not m:
                    continue
                t = datetime.strptime(f"{m.group(1)},{m.group(2) or '0'}", "%Y-%m-%d %H:%M:%S,%f")
                x = int(m.group(6)) if m.group(6) else None
                y = int(m.group(7)) if m.group(7) else None
                out.append((session, t, m.group(3), m.group(4), m.group(5), x, y))
    return out


def report(ev: list[tuple]) -> str:
    if not ev:
        return "[UI] 기록이 없습니다 (클릭 기록이 들어간 버전으로 작업한 로그가 필요합니다)."
    lines = [f"기록 {len(ev)}개, 세션 {len({e[0] for e in ev})}개 ({ev[0][1]} ~ {ev[-1][1]})", ""]
    by_win = collections.Counter(e[2] for e in ev)
    lines.append("## 창별 기록 수")
    lines += [f"{n:6d}  {w}" for w, n in by_win.most_common()]
    lines += ["", "## 버튼 순위 (전체 · via별)"]
    by_key = collections.Counter((e[2], e[3]) for e in ev)
    via = collections.defaultdict(collections.Counter)
    for e in ev:
        via[(e[2], e[3])][e[4]] += 1
    for (w, k), n in by_key.most_common():
        vs = " ".join(f"{v}={c}" for v, c in via[(w, k)].most_common())
        lines.append(f"{n:6d}  {w} {k}  ({vs})")

    trans = collections.Counter()
    dist = collections.defaultdict(list)
    for a, b in zip(ev, ev[1:]):
        if a[0] != b[0]:
            continue
        if a[2] != b[2]:
            trans[(a[2], b[2])] += 1
        elif a[5] is not None and b[5] is not None and (b[1] - a[1]).total_seconds() <= GAP_S:
            dist[a[2]].append(math.hypot(b[5] - a[5], b[6] - a[6]))
    lines += ["", "## 창 사이 이동"]
    lines += [f"{n:6d}  {a} → {b}" for (a, b), n in trans.most_common(20)]
    lines += ["", "## 창 안 포인터 이동 (연속 마우스 기록 사이, px)"]
    for w, ds in sorted(dist.items(), key=lambda x: -sum(x[1])):
        lines.append(f"{w}  합 {sum(ds):9.0f}  중앙 {statistics.median(ds):6.0f}  ({len(ds)}구간)")

    loop_t, loop_d, saves = [], [], []
    box = None
    last_save = None
    for e in ev:
        if e[2] != "2B":
            continue
        if e[3] == "cv.box":
            box = e
        elif e[3] in SAVE_KEYS:
            if box is not None and box[0] == e[0]:
                loop_t.append((e[1] - box[1]).total_seconds())
                if e[5] is not None:
                    loop_d.append(math.hypot(e[5] - box[5], e[6] - box[6]))
            if last_save is not None and last_save[0] == e[0]:
                gap = (e[1] - last_save[1]).total_seconds()
                if gap <= 10 * GAP_S:
                    saves.append(gap)
            box, last_save = None, e
    lines += ["", "## 카드 보기 아이콘 고리"]
    if loop_t:
        lines.append(f"상자 그림 → 저장: 중앙 {statistics.median(loop_t):.1f}초 ({len(loop_t)}번)")
    if loop_d:
        lines.append(f"상자 그림 → 저장 버튼 거리: 중앙 {statistics.median(loop_d):.0f}px ({len(loop_d)}번, 단축키 저장 제외)")
    if saves:
        lines.append(f"저장 사이: 중앙 {statistics.median(saves):.1f}초 ({len(saves)}번, 10분 넘는 간격 제외)")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    print(report(read(_logs(argv))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

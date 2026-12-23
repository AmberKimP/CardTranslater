"""클릭 기록([UI] 줄, app/qt/ui_log.py)으로 창·버튼별 사용 통계를 낸다.

    .venv/Scripts/python scripts/ui_usage.py                 # 로그 폴더의 모든 동작 로그 (applog.log_files)
    .venv/Scripts/python scripts/ui_usage.py 로그1 로그2 ...
    .venv/Scripts/python scripts/ui_usage.py --since-version 1.44.4 [로그 ...]   # 그 버전부터의 세션만

- 창·버튼별 누른 수 (via별: click·shortcut·key·menu·drag·code)
- 버전별 기록 수 (세션 시작 줄의 build.version)
- 창 사이 이동 (같은 세션 안 연속 기록의 창이 바뀐 수. 코드가 누른 via=code 기록은 뺀다)
- 흐름 이음 클릭: 알림·질문 창(0Z) 단추를 누르고 3초 안에 프로젝트 화면(0B) 단계 단추를 누른 수
- 같은 자리 다른 단추: 직전 클릭과 ±5px, 1초 안인데 다른 단추가 눌린 수 (단추가 움직여 생기는 실수)
- 창 안 포인터 이동 거리 (같은 창의 연속 마우스 기록 사이 거리, 60초 넘게 쉬면 끊음)
- 단추가 아닌 누름 (press·dbl·rclick·off·cancel, 1.71부터): 따로 센다. 위의 지표에는 넣지 않는다 (예전 버전과 견줄 수 있게)
- 카드 보기 아이콘 고리: 상자 그림(cv.box) → 저장(save_btn·Ctrl+S)의 시간·거리, 저장 사이 시간
"""
from __future__ import annotations

import collections
import json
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
JOIN_S = 3.0  # 0Z 단추 뒤 이 안에 0B 단계 단추를 누르면 ‘흐름 이음’
RENAMED = {  # (창, 옛 기록 이름) → 지금 이름: 버전이 달라도 같은 단추로 센다
    ("9A", "9A-16"): "folder_btn",  # 결과 보기 ‘폴더 열기’ (위치 번호로 남던 때)
    ("0F", "_top_order[9]"): "close_btn",  # 영역 지정 ‘닫기’ (목록 번호로 남던 때; 저장은 처음부터 save_btn)
}
SPOT_PX = 5
OTHER_VIAS = {"press", "dbl", "rclick", "off", "cancel"}  # 단추를 누른 것이 아닌 마우스 누름
SPOT_S = 1.0


def _logs(args: list[str]) -> list[Path]:
    if args:
        return [Path(a) for a in args]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app import applog

    return applog.log_files(applog.log_dir())  # 지금 로그 + 시각 이름으로 옮긴 로그 + 예전 .1~.5


def _version_of(line: str) -> str:
    """세션 시작 줄의 {"build": {"version": ...}} (옛 줄은 {"version": ...}). 없으면 빈 글."""
    try:
        info = json.loads(line.split(START, 1)[1].strip())
    except (ValueError, IndexError):
        return ""
    if not isinstance(info, dict):
        return ""
    build = info.get("build")
    return str((build if isinstance(build, dict) else info).get("version", ""))


def _vkey(v: str) -> tuple:
    """‘1.44.4’ → (1, 44, 4). 숫자가 아닌 버전(dev·빈 글)은 None 대신 빈 튜플."""
    parts = re.findall(r"\d+", v) if re.fullmatch(r"\d+(\.\d+)*", v or "") else []
    return tuple(int(x) for x in parts)


def read(paths: list[Path], since_version: str | None = None) -> list[tuple]:
    """(세션, 시각, 창, 이름, via, x, y, 버전). since_version이 있으면 그 버전 이상 세션만 (dev·버전 모름은 뺀다)."""
    out, session, version = [], 0, ""
    floor = _vkey(since_version) if since_version else None
    for p in paths:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                if START in line:
                    session += 1
                    version = _version_of(line)
                    continue
                if floor is not None and not (_vkey(version) and _vkey(version) >= floor):
                    continue
                m = LINE.match(line)
                if not m:
                    continue
                t = datetime.strptime(f"{m.group(1)},{m.group(2) or '0'}", "%Y-%m-%d %H:%M:%S,%f")
                x = int(m.group(6)) if m.group(6) else None
                y = int(m.group(7)) if m.group(7) else None
                win, name = m.group(3), m.group(4)
                name = RENAMED.get((win, name), name)
                out.append((session, t, win, name, m.group(5), x, y, version))
    return out


def flow_joins(human: list[tuple]) -> list[tuple]:
    """흐름 이음: 0Z 단추를 누르고 3초 안에 바로 다음 기록이 0B 단계 단추(step_buttons.*)인 (0Z 기록, 0B 기록) 쌍."""
    return [(a, b) for a, b in zip(human, human[1:])
            if a[0] == b[0] and a[2] == "0Z" and b[2] == "0B" and b[3].startswith("step_buttons.")
            and 0 <= (b[1] - a[1]).total_seconds() <= JOIN_S]


def same_spot_other_button(human: list[tuple]) -> list[tuple]:
    """같은 자리 다른 단추: 마우스 기록 둘이 ±5px, 1초 안인데 단추 이름이 다른 쌍 (단추가 움직여 다른 단추를 누른 실수)."""
    out = []
    for a, b in zip(human, human[1:]):
        if a[0] != b[0] or a[5] is None or b[5] is None:
            continue
        if (b[1] - a[1]).total_seconds() <= SPOT_S and abs(a[5] - b[5]) <= SPOT_PX and abs(a[6] - b[6]) <= SPOT_PX \
                and (a[2], a[3]) != (b[2], b[3]):
            out.append((a, b))
    return out


def report(ev: list[tuple]) -> str:
    if not ev:
        return "[UI] 기록이 없습니다 (클릭 기록이 들어간 버전으로 작업한 로그가 필요합니다)."
    other, ev = [e for e in ev if e[4] in OTHER_VIAS], [e for e in ev if e[4] not in OTHER_VIAS]
    if not ev:
        return f"단추 기록이 없습니다 (단추가 아닌 누름만 {len(other)}개)."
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

    by_ver = collections.Counter((e[7] or "(버전 모름)") for e in ev)
    sessions_by_ver = collections.defaultdict(set)
    for e in ev:
        sessions_by_ver[e[7] or "(버전 모름)"].add(e[0])
    lines += ["", "## 버전별 기록 수"]
    lines += [f"{n:6d}  {v}  (세션 {len(sessions_by_ver[v])}개)" for v, n in sorted(by_ver.items())]

    human = [e for e in ev if e[4] != "code"]  # 코드가 부른 click()은 사람이 한 일이 아니다
    trans = collections.Counter()
    dist = collections.defaultdict(list)
    for a, b in zip(human, human[1:]):
        if a[0] != b[0]:
            continue
        if a[2] != b[2]:
            trans[(a[2], b[2])] += 1
        elif a[5] is not None and b[5] is not None and (b[1] - a[1]).total_seconds() <= GAP_S:
            dist[a[2]].append(math.hypot(b[5] - a[5], b[6] - a[6]))
    lines += ["", f"## 창 사이 이동 (via=code {len(ev) - len(human)}개 제외)"]
    lines += [f"{n:6d}  {a} → {b}" for (a, b), n in trans.most_common(20)]
    lines += ["", "## 창 안 포인터 이동 (연속 마우스 기록 사이, px)"]
    for w, ds in sorted(dist.items(), key=lambda x: -sum(x[1])):
        lines.append(f"{w}  합 {sum(ds):9.0f}  중앙 {statistics.median(ds):6.0f}  ({len(ds)}구간)")

    joins = flow_joins(human)
    spots = same_spot_other_button(human)
    lines += ["", "## 흐름 이음 클릭 (0Z 단추 → 3초 안에 0B 단계 단추)", f"{len(joins)}번"]
    lines += [f"  {a[2]} {a[3]} → {b[3]} ({(b[1] - a[1]).total_seconds():.1f}초)" for a, b in joins]
    lines += ["", "## 같은 자리 다른 단추 (±5px, 1초 안)", f"{len(spots)}번"]
    lines += [f"  {a[2]} {a[3]} → {b[2]} {b[3]} ({(b[1] - a[1]).total_seconds():.1f}초, {a[5]},{a[6]})" for a, b in spots]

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
    if other:
        lines += ["", "## 단추가 아닌 누름 (off = 꺼진 단추: 눌러도 아무 일이 없었다)"]
        lines += [f"{n:6d}  {w} {k}  ({v})" for (w, k, v), n in
                  collections.Counter((e[2], e[3], e[4]) for e in other).most_common(30)]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    since = None
    if "--since-version" in argv:
        i = argv.index("--since-version")
        if i + 1 >= len(argv):
            print("--since-version 뒤에 버전을 적으세요 (예: --since-version 1.44.4)")
            return 2
        since = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    print(report(read(_logs(argv), since)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

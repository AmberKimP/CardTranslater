"""같은 파일·같은 영역의 카드끼리 견줘 서식을 하나로 맞춘다 (한글 넣기 전에 지우기 메타의 사본을 고친다).

카드 한 장만 보면 흔들리는 것을 다룬다.
- 글자 높이: 영역 위 끝에 잘린 첫 줄이 낮게, 상자 테두리가 붙은 라벨이 높게 재져 그 줄만 작거나 크게 들어갔다.
- 정렬: 길이가 비슷한 가운데 맞춤 두 줄은 왼쪽 맞춤과 가를 수 없어 줄이 좌우로 어긋났다.
- 굵기: 획 두께로 잰 값이 줄마다 0.10~0.14로 흔들려, 같은 글씨인데 몇 카드·몇 줄만 굵게 나왔다.
- 칸의 왼쪽 끝: 한 카드에 세로로 나란한 칸들의 글이 같은 자리에서 시작하는데, 칸마다 따로 옮겨 어긋났다.
- 기울임: 글자 읽기가 어떤 카드에는 <i>를 붙이고 어떤 카드에는 안 붙여, 같은 글씨가 카드마다 달랐다.
카드마다 정말 다른 줄은 그대로 둔다: 획이 뚜렷이 다른 굵기, 원본에서 잰 기울기가 다른 글.
"""

from __future__ import annotations

import re

import numpy as np

from app.erase_text import split_bold_lines

EVEN_MIN_PAGES = 3  # 이만큼의 쪽에 있어야 견준다
EVEN_LABEL_PAGES = 5  # 라벨 글자 크기는 폭이 같은 라벨이 이만큼의 쪽에 있어야 견준다
EVEN_STROKE = 1.35  # 획 두께(굵기 × 글자 높이)가 다수 줄과 이 배 안이면 같은 굵기 (같은 글씨의 흔들림 1.3까지, 정말 굵은 글씨 1.45부터)
EVEN_MARKED = 1.1  # 원문에 굵다고 표시된 줄과 획 두께가 이 배 안이면 같은 굵기 (같은 부제목끼리 1.04까지)
EVEN_MIN_SIZE = 0.6 # 다수 줄 글자 높이의 이 배보다 작은 줄은 다른 글씨로 본다 (높은 획이 없는 짧은 줄은 0.65까지 낮게 재진다)
EVEN_NEAR_SIZE = 0.2  # 글자 높이가 이만큼 안이면 비슷한 크기
EVEN_BAND_SIZE = 0.1  # 띠 위 라벨끼리는 이만큼 안이어야 같은 라벨
EVEN_BAND_SHARE = 1 / 3  # 색 띠 위 밝은 글씨는 띠 색이 번져 실제보다 가늘게 재진다: 이만큼만 굵게 재져도 굵은 글씨
ITALIC_MIN_SLANT = 6.0  # 원본 글자가 오른쪽으로 이 각도(도) 넘게 기울어야 기울임 (똑바른 글은 ±3도, 기울임은 9~13도)
ITALIC_NEAR = 4.0  # 기울임으로 읽은 카드들의 기울기와 이 각도 안
ITALIC_ALL_LINES = 8  # 어느 카드에서도 기울임을 못 읽었을 때: 잰 줄이 이만큼은 있고
ITALIC_ALL_SLANT = 8.0  # 모든 줄이 이 각도 넘게 기울어야 한다

_ITALIC = re.compile(r"<i>.*?</i>", re.S)
_TOKENS = re.compile(r"\[\[[^\[\]]*\]\]|</?(?:b|i|c\d+)>")


def italic_of(source) -> str:
    """원문의 <i>: "all"(글 전체) | "some"(일부) | "none"(없음) | ""(글이 없음)."""
    if not isinstance(source, str) or not _TOKENS.sub("", source).strip():
        return ""
    if "<i>" not in source:
        return "none"
    return "some" if re.search(r"\w", _TOKENS.sub("", _ITALIC.sub("", source))) else "all"


def even_across_cards(metas: dict) -> dict:
    """{쪽: 메타}의 잘못 잰 높이·정렬·굵기·기울임을 맞춘 사본. 고칠 것이 없으면 metas 그대로."""
    # 높이를 먼저 고친다: 굵기(획 두께 ÷ 글자 높이)를 고친 높이로 견준다
    for fix in (_cut_top_lines, _label_sizes, _centered_lines):
        metas = _with_lines(metas, fix)
    return _even_bold_italic(_left_columns(metas))


def _by_region(metas: dict) -> dict[str, dict[int, dict]]:
    by: dict[str, dict[int, dict]] = {}
    for p, m in metas.items():
        for reg in m.get("regions") or []:
            by.setdefault(reg["name"], {})[p] = reg
    return by


def _with_lines(metas: dict, fix) -> dict:
    """fix({쪽: 영역 메타}) -> {(쪽, 줄 번호): 바꿀 값}을 영역마다 불러 줄을 고친 사본. 고칠 것이 없으면 metas 그대로."""
    new = {(p, name): {} for name, regs in _by_region(metas).items() for p in regs}
    for name, regs in _by_region(metas).items():
        for (p, i), v in fix(regs).items():
            new[p, name][i] = v
    if not any(new.values()):
        return metas

    def fixed(p: int, r: dict) -> dict:
        ch = new[p, r["name"]]
        if not ch:
            return r
        lay = r["text_layout"]
        return {**r, "text_layout": {**lay, "lines": [{**ln, **ch.get(i, {})} for i, ln in enumerate(lay["lines"])]}}

    return {p: {**m, "regions": [fixed(p, r) for r in m.get("regions") or []]}
            if any(v for (q, _), v in new.items() if q == p) else m for p, m in metas.items()}


def _lines(reg: dict) -> list[tuple[int, dict]]:
    """(줄 번호, 글 줄): 남긴 줄과 잡음 줄은 뺀다."""
    return [(i, ln) for i, ln in enumerate((reg.get("text_layout") or {}).get("lines") or [])
            if not ln.get("keep") and (ln.get("glyph_h_pt") or 0) >= 2.5 and ln.get("bbox_pt")]


# ---------------------------------------------------------------- 영역 위 끝에 잘린 첫 줄
CUT_TOP = 0.5  # 첫 줄 상자가 영역 위 끝에서 이만큼(pt) 안에서 시작하고
CUT_LOW = 0.8  # 글자 높이가 나머지 줄의 이 배보다 낮으면 윗부분이 잘린 줄
CUT_STROKE = 0.85  # 획 두께(굵기 × 글자 높이)는 나머지 줄의 이 배 이상이어야 한다 (글자가 잘려도 획은 그대로다)
CUT_SAME = 0.1  # 나머지 줄끼리는 글자 높이가 이만큼 안에서 같아야 한다


def _cut_top_lines(regs: dict[int, dict]) -> dict[tuple, dict]:
    """영역의 위 변이 첫 줄을 가로지르면 글자 높이가 낮게 재져 그 줄만 작게 들어간다: 나머지 줄의 높이로, 밑에 맞춰 놓는다.
    나머지 줄이 셋 이상이고 높이가 서로 같을 때만 (작은 머리 줄은 잘리지 않았으므로 위 끝과 떨어져 있다)."""
    out: dict[tuple, dict] = {}
    for p, reg in regs.items():
        rows, rect = _lines(reg), reg.get("rect_pt")
        if len(rows) < 4 or not rect:
            continue
        rows.sort(key=lambda t: t[1]["bbox_pt"][1])
        (i, ln), rest = rows[0], [o for _, o in rows[1:]]
        gh = float(np.median([o["glyph_h_pt"] for o in rest]))
        if (ln["bbox_pt"][1] > rect[1] + CUT_TOP or ln["glyph_h_pt"] >= CUT_LOW * gh or ln.get("stroke_color")
                or any(abs(o["glyph_h_pt"] - gh) > CUT_SAME * gh for o in rest)):
            continue
        if not ln.get("weight") or not all(o.get("weight") for o in rest) or (
                ln["weight"] * ln["glyph_h_pt"] < CUT_STROKE * float(np.median([o["weight"] * o["glyph_h_pt"] for o in rest]))):
            continue  # 획도 가늘다: 잘린 것이 아니라 정말 작은 글씨
        low = ln["bbox_pt"][3]
        up = float(np.median([o["bbox_pt"][3] - o["bbox_pt"][1] for o in rest]))
        cy = float(np.median([o["bbox_pt"][3] - (o["cy_pt"] if o.get("cy_pt") is not None else sum(o["bbox_pt"][1::2]) / 2)
                              for o in rest]))
        out[p, i] = {"glyph_h_pt": round(gh, 3), "cy_pt": round(low - cy, 3),
                     "bbox_pt": [ln["bbox_pt"][0], round(low - up, 3), *ln["bbox_pt"][2:]],
                     "weight": round(ln["weight"] * ln["glyph_h_pt"] / gh, 4)}
    return out


# ---------------------------------------------------------------- 라벨 글자 크기
LABEL_SHORT = 4  # 글 폭이 글자 높이의 이 배를 넘지 않는 짧은 라벨만: 긴 이름은 폭이 같아도 글자 수·크기가 다를 수 있다
LABEL_NEAR_W = 0.12  # 글 폭이 이만큼 안에서 같은 라벨끼리 견준다 (글자 수가 같은 라벨)
LABEL_OFF = 1.12  # 글자 높이가 그 라벨들의 가운데 값과 이 배 넘게 다르고
LABEL_MAX_OFF = 1.35  # 이 배는 넘지 않으면 (넘으면 다른 글씨거나 even_label_heights가 다룬다)


def _label_sizes(regs: dict[int, dict]) -> dict[tuple, dict]:
    """라벨(테두리 두른 글자)의 높이는 상자 테두리나 그늘이 붙어 카드마다 5.0~6.7pt로 흔들린다. 글 폭이 같은 라벨은 글자
    크기도 같다: 높이만 혼자 다르고 획 두께는 그만큼 다르지 않은 쪽을 그 라벨들의 가운데 높이로 맞춘다."""
    rows = [(p, i, ln, ln["bbox_pt"][2] - ln["bbox_pt"][0], float(ln["glyph_h_pt"]), float(ln["weight"]) * float(ln["glyph_h_pt"]))
            for p, reg in regs.items() for i, ln in _lines(reg) if ln.get("stroke_color") and ln.get("weight")
            and ln["bbox_pt"][2] - ln["bbox_pt"][0] <= LABEL_SHORT * ln["glyph_h_pt"]]
    out: dict[tuple, dict] = {}
    for p, i, ln, w, gh, t in rows:
        like = [r for r in rows if abs(r[3] - w) <= LABEL_NEAR_W * w]
        if len({r[0] for r in like}) < EVEN_LABEL_PAGES:
            continue
        mid, mid_t = float(np.median([r[4] for r in like])), float(np.median([r[5] for r in like]))
        off, off_t = gh / mid, t / mid_t
        if off < 1:
            off, off_t = 1 / off, 1 / off_t
        if LABEL_OFF < off <= LABEL_MAX_OFF and off_t < 1 + (off - 1) * 0.75:
            out[p, i] = {"glyph_h_pt": round(mid, 3), "weight": round(t / mid, 4)}
    return out


# ---------------------------------------------------------------- 가운데 맞춤
CENTER_NEAR = 0.35  # 줄의 가운데(또는 왼쪽 끝)가 글자 높이의 이 배 안이면 같은 자리
CENTER_VARY = 1.0  # 한 카드 안에서 줄의 왼쪽 끝이 글자 높이의 이 배 넘게 달라야 가운데 맞춤인 줄 안다
CENTER_SHARE = 0.75  # 파일 전체에서 이만큼의 줄이 같은 가운데에 있고
CENTER_POOL_VARY = 1.5  # 왼쪽 끝은 글자 높이의 이 배 넘게 다르면 (10~90%)
CENTER_POOL_MIN = 6  # (줄이 이만큼은 있어야)
CENTER_FULL = 0.88  # 폭이 영역에서 가장 넓은 줄들의 이 배를 넘으면 칸을 채운 줄: 왼쪽 끝과 가운데가 함께 맞아 정렬을 말해 주지 않는다
CENTER_HEAD = 0.75  # 첫 줄이 그 카드에서 가장 긴 줄의 이 배 이상이면 제목이 아니라 본문의 첫 줄로 본다
CENTER_PAGES = 2  # 짧은 줄이 가운데에 놓인 카드가 이만큼은 있어야 (왼쪽 맞춤인 카드는 한 장도 없이)


def _cluster(vals: list[float], near: float) -> list[int]:
    """near 안에 모인 값이 가장 많은 묶음 (번호들)."""
    best: list[int] = []
    for v in vals:
        g = [k for k, u in enumerate(vals) if abs(u - v) <= near]
        if len(g) > len(best):
            best = g
    return best


def _centered_lines(regs: dict[int, dict]) -> dict[tuple, dict]:
    """영역이 가운데 맞춤인데 카드 한 장만 보면 알 수 없는 줄(길이가 비슷한 두 줄, 짧은 제목과 부제목, 옆 그림 조각이 붙어 한쪽으로
    넓게 재진 줄)에 가운데 맞춤 표시("center_sure")를 단다. 한 장이라도 왼쪽 맞춤으로 뚜렷한 쪽이 있으면 하지 않는다."""
    rows = {p: _lines(reg) for p, reg in regs.items() if reg.get("rect_pt")}
    body = {}  # 쪽 -> 견줄 줄 [(줄 번호, 왼쪽 끝, 가운데, 글자 높이)] (영역 가운데 기준)
    for p, v in rows.items():
        x0, _, x1, _ = regs[p]["rect_pt"]
        mid = (x0 + x1) / 2
        plain = [t for t in v if not t[1].get("stroke_color")] or v  # 본문 위 이름표는 늘 가운데라 본문의 정렬을 말해 주지 않는다
        body[p] = [(i, ln["bbox_pt"][0] - mid, (ln["bbox_pt"][0] + ln["bbox_pt"][2]) / 2 - mid, float(ln["glyph_h_pt"]))
                   for i, ln in plain]
    body = {p: v for p, v in body.items() if v}
    if len(body) < EVEN_MIN_PAGES:
        return {}
    flat = [r for v in body.values() for r in v]
    wide = CENTER_FULL * float(np.percentile([2 * (r[2] - r[1]) for r in flat], 90))

    def full(r) -> bool:
        return 2 * (r[2] - r[1]) >= wide

    axis: dict[int, float] = {}  # 쪽 -> 그 카드 줄들이 모인 가운데
    edge: dict[int, list[float]] = {}  # 쪽 -> 그 가운데에 놓인, 칸을 채운 줄들의 왼쪽 끝 (본문의 왼쪽 여백)
    yes: set[int] = set()  # 짧은 줄이 가운데에 놓인 쪽
    long_head: set[int] = set()  # 그런 줄이 첫 줄뿐이지만 본문만큼 긴 쪽 (제목이라기보다 본문의 첫 줄)
    pool = []  # 파일 전체에서 견줄 줄: 칸을 채운 본문 위의 첫 줄(제목일 수 있다)과 칸을 채운 줄은 뺀다. 한 줄뿐인 카드는 모두
    for p, v in body.items():
        gh = float(np.median([r[3] for r in v]))
        near = CENTER_NEAR * gh
        lefts, mids = [r[1] for r in v], [r[2] for r in v]
        cl, cm = _cluster(lefts, near), _cluster(mids, near)
        if len(cl) > len(cm) and max(mids) - min(mids) > CENTER_VARY * gh:
            return {}  # 왼쪽 맞춤인 카드
        at = float(np.median([mids[k] for k in cm]))
        edge[p] = [r[1] for r in v if full(r) and abs(r[2] - at) <= near]
        if any(not full(r) and abs(r[2] - at) > near and any(abs(r[1] - e) <= near for e in edge[p]) for r in v):
            return {}  # 짧은 줄이 본문의 왼쪽 여백에서 시작한다
        head = min(v, key=lambda r: regs[p]["text_layout"]["lines"][r[0]]["bbox_pt"][1])
        proof = [r for r in v if not full(r) and not (r is head and any(full(o) for o in v))]
        pool += v if len(v) == 1 else proof
        if len(cm) >= 2 and 2 * len(cm) >= len(v):
            axis[p] = at
            seen = [r for r in v if len(cm) > len(cl) and not full(r) and abs(r[2] - at) <= near
                    and any(abs(r[1] - lefts[k]) > CENTER_VARY * gh for k in cm)]
            if any(r in proof for r in seen):
                yes.add(p)
            elif any(r[2] - r[1] >= CENTER_HEAD * max(o[2] - o[1] for o in v) for r in seen):
                long_head.add(p)
    if yes:  # 본문 줄로 드러난 카드가 있을 때만 긴 첫 줄도 센다
        yes |= long_head
    gh = float(np.median([r[3] for r in flat]))
    near = CENTER_NEAR * gh
    mid = float(np.median([r[2] for r in pool or flat]))
    lo, hi = np.percentile([r[1] for r in flat], [10, 90])
    margin = float(np.median([r[1] for r in flat if full(r)] or [lo]))
    pooled = (len(pool) >= CENTER_POOL_MIN and hi - lo > CENTER_POOL_VARY * gh
              and sum(abs(r[2] - mid) <= near for r in pool) >= CENTER_SHARE * len(pool)
              and not any(abs(r[1] - margin) <= near < abs(r[2] - mid) for r in pool))
    sure = len(yes) >= CENTER_PAGES
    if not sure and not pooled:
        return {}
    usual = float(np.median(list(axis.values()))) if axis else mid
    out: dict[tuple, dict] = {}
    for p, v in body.items():
        at = axis.get(p, mid if pooled else None)
        if at is not None and p not in yes and abs(at - usual) > CENTER_VARY * gh:
            continue  # 혼자 다른 자리에 모인 카드 (왼쪽에 붙은 비슷한 길이의 두 줄 등)
        if at is None or (len(v) == 1 and regs[p]["text_layout"]["lines"][v[0][0]].get("align") == "center"):
            continue  # (이미 가운데인 한 줄은 바뀔 것이 없다: 표시만 달아 ‘바뀐 카드’로 보이지 않게)
        x = at + (regs[p]["rect_pt"][0] + regs[p]["rect_pt"][2]) / 2
        lay = regs[p]["text_layout"]
        for i, left, m, h in v:
            ln = lay["lines"][i]
            b = ln["bbox_pt"]
            if not sure and len(v) > 1 and full((i, left, m, h)):
                continue  # 칸을 채운 본문이 가운데 맞춤이라는 증거는 아니다 (가운데인 것은 제목뿐일 수 있다)
            if abs(m - at) <= CENTER_NEAR * h:
                out[p, i] = {"align": "center", "center_sure": True}
                continue
            # 가운데가 어긋난 줄: 한쪽에 그림 조각이 붙어 넓게 재졌다. 좁은 쪽 폭으로 다시 잡는다. 아이콘·낱말 테두리가 있는
            # 줄은 상자가 그것을 빼고 재져 어긋날 수 있고, 줄이 하나뿐인 카드는 견줄 줄이 없다
            beside = [o["bbox_pt"] for o in lay.get("icons") or [] if o.get("bbox_pt")] + list(lay.get("frames_pt") or [])
            half = min(x - b[0], b[2] - x)
            if (p in axis and half > max(h, 0.25 * (b[2] - b[0]))
                    and not any(abs(left - e) <= CENTER_NEAR * h for e in edge[p])  # 왼쪽 여백에서 시작하는 줄은 그대로
                    and not any(o[1] < b[3] and b[1] < o[3] for o in beside)):
                out[p, i] = {"align": "center", "center_sure": True,
                             "bbox_pt": [round(x - half, 3), b[1], round(x + half, 3), b[3]]}
    return {k: v for k, v in out.items() if any(regs[k[0]]["text_layout"]["lines"][k[1]].get(a) != u for a, u in v.items())}


# ---------------------------------------------------------------- 세로로 나란한 칸의 왼쪽 끝
COLUMN_MIN = 3  # 한 카드에 이만큼의 칸이 세로로 나란하고 글이 같은 자리에서 시작해야 한다 (제목과 본문 두 칸은 보지 않는다)
COLUMN_SIZE = 0.2  # 칸끼리 글자 높이가 이만큼 안이어야 같은 종류의 칸


def _left_columns(metas: dict) -> dict:
    """세로로 나란한 칸들의 원문이 모두 같은 왼쪽 끝에서 시작하는 카드: 그 칸들에 "left_column"을 달고(한글 넣기가 짧은 글을 칸
    가운데로 옮기지 않는다), 그 자리에서 시작하는데 가운데 맞춤으로 짐작한 줄을 왼쪽 맞춤으로 바꾼 사본. 칸마다 따로 보면 긴 글이
    든 칸은 그대로, 짧은 글이 든 칸만 옮겨져 어긋났다. 카드 한 장만 보므로 쪽 수와 상관없다."""
    out = {}
    for p, m in metas.items():
        new = _column_layouts(m.get("regions") or [])
        out[p] = {**m, "regions": [{**r, "text_layout": new[k]} if k in new else r
                                   for k, r in enumerate(m["regions"])]} if new else m
    return out if any(out[p] is not m for p, m in metas.items()) else metas


def _column_layouts(regions: list[dict]) -> dict[int, dict]:
    """한 카드의 {영역 번호: 고친 text_layout} (나란한 칸이 아니면 {})."""
    cells = []  # (영역 번호, 왼쪽 끝, 글자 높이, 위, 아래, 줄 가운데들)
    for k, reg in enumerate(regions):
        rows = [ln for _, ln in _lines(reg)]
        if (reg.get("style_defaults") or {}).get("rotate"):
            continue  # 거꾸로 인쇄된 칸: 왼쪽 끝이 글이 시작하는 자리가 아니다
        if not rows or any(ln.get("center_sure") for ln in rows):
            continue
        gh = float(np.median([ln["glyph_h_pt"] for ln in rows]))
        near = CENTER_NEAR * gh
        lefts = [ln["bbox_pt"][0] for ln in rows]
        mids = [(ln["bbox_pt"][0] + ln["bbox_pt"][2]) / 2 for ln in rows]
        if max(lefts) - min(lefts) > near >= max(mids) - min(mids):
            continue  # 가운데 맞춤인 칸
        cells.append((k, min(lefts), gh, min(ln["bbox_pt"][1] for ln in rows), max(ln["bbox_pt"][3] for ln in rows), mids))
    best: list[tuple] = []
    for c in cells:
        g = sorted((o for o in cells if abs(o[1] - c[1]) <= CENTER_NEAR * c[2] and abs(o[2] - c[2]) <= COLUMN_SIZE * c[2]),
                   key=lambda o: o[3])
        if len(g) > len(best) and all(a[4] <= b[3] for a, b in zip(g, g[1:])):
            best = g
    # 칸을 꽉 채운 가운데 맞춤 한 줄(긴 제목)은 본문과 우연히 같은 자리에서 시작할 수 있어 나란한 칸의 증거로 세지 않는다
    rows_of = {k: [ln for _, ln in _lines(regions[k])] for k, *_ in best}
    wide = CENTER_FULL * max((ln["bbox_pt"][2] - ln["bbox_pt"][0] for v in rows_of.values() for ln in v), default=0)
    if sum(not (len(v) == 1 and v[0].get("align") == "center" and v[0]["bbox_pt"][2] - v[0]["bbox_pt"][0] >= wide)
           for v in rows_of.values()) < COLUMN_MIN:
        return {}
    gh = float(np.median([c[2] for c in best]))
    mids = [x for c in best for x in c[5]]
    if max(mids) - min(mids) <= CENTER_VARY * gh:
        return {}  # 줄 길이가 모두 비슷하면 왼쪽 맞춤인지 가운데 맞춤인지 알 수 없다
    x = float(np.median([c[1] for c in best]))
    out = {}
    for k, *_ in best:
        lay = regions[k]["text_layout"]
        out[k] = {**lay, "left_column": True, "lines": [
            {**ln, "align": "left"} if ln.get("align") == "center" and abs(ln["bbox_pt"][0] - x) <= CENTER_NEAR * gh else ln
            for ln in lay["lines"]]}
    return out


def _even_bold_italic(metas: dict) -> dict:
    by = _by_region(metas)
    new: dict[tuple, dict] = {}  # (쪽, 영역) -> 고친 text_layout
    for name, regs in by.items():
        if len(regs) < EVEN_MIN_PAGES:
            continue
        for p, flips in _even_bold(regs).items():
            lay = regs[p]["text_layout"]
            new[p, name] = {**lay, "lines": [{**ln, "bold": flips[i], "even_bold": flips[i]} if i in flips else ln
                                             for i, ln in enumerate(lay["lines"])]}
        for p in _missing_italic(regs):
            new[p, name] = {**new.get((p, name), regs[p]["text_layout"]), "even_italic": True}
    if not new:
        return metas
    return {p: {**m, "regions": [{**r, "text_layout": new[p, r["name"]]} if (p, r["name"]) in new else r
                                 for r in m.get("regions") or []]} if any(q == p for q, _ in new) else m
            for p, m in metas.items()}


def settle_bold(lines: list[dict]) -> None:
    """한글 넣기가 쓸 줄 굵기: 카드 안에서 다시 고른 뒤(split_bold_lines), 카드끼리 맞춘 줄은 맞춘 값으로."""
    split_bold_lines(lines)
    for ln in lines:
        if "even_bold" in ln:
            ln["bold"] = ln["even_bold"]


# ---------------------------------------------------------------- 굵기
def _even_bold(regs: dict[int, dict]) -> dict[int, dict[int, bool]]:
    """{쪽: 영역 메타} -> {쪽: {줄 번호: 맞춘 굵기}} (바꿀 줄만)."""
    groups: dict[str, list[dict]] = {}
    for p, reg in regs.items():
        rows = [(i, dict(ln)) for i, ln in enumerate((reg.get("text_layout") or {}).get("lines") or [])
                if not ln.get("keep") and (ln.get("glyph_h_pt") or 0) >= 2.5 and (ln.get("weight") or 0) > 0]
        split_bold_lines([ln for _, ln in rows])  # 한글 넣기가 실제로 쓸 굵기로 견준다
        head = True
        for i, ln in rows:
            # 테두리·띠 글자, 첫 줄(제목 줄일 수 있다), 나머지 줄은 서로 다른 글씨일 수 있어 따로 견준다
            kind = "band" if ln.get("stroke_color") else ("head" if head else "body")
            head = head and kind == "band"
            groups.setdefault(kind, []).append(
                {"page": p, "i": i, "band": kind == "band", "bold": bool(ln.get("bold")),
                 "src": bool(ln.get("bold_src")), "slant": ln.get("slant"), "gh": float(ln["glyph_h_pt"]),
                 "cy": float(ln.get("cy_pt") or 0), "t": float(ln["weight"]) * float(ln["glyph_h_pt"])})
    out: dict[int, dict[int, bool]] = {}
    for kind, rows in groups.items():
        share = EVEN_BAND_SHARE if kind == "band" else 0.5  # 반반이면 보통 글씨
        n_bold = sum(r["bold"] for r in rows)
        if len({r["page"] for r in rows}) < EVEN_MIN_PAGES or n_bold in (0, len(rows)):
            continue
        # 띠 글자는 딱 1/3이어도 굵은 쪽 (세 장 중 한 장만 굵게 재진 이름표를 보통으로 바꾸지 않게)
        to = n_bold > share * len(rows) or (kind == "band" and n_bold == share * len(rows))
        ref = [r for r in rows if r["bold"] == to]
        for r in rows:
            # 원문의 <b> 표시로 정한 줄은 다른 카드를 따라 뒤집지 않는다
            if r["bold"] != to and not r["src"] and (_same_as_bold(r, rows, share) if to else _same_as_regular(r, ref, rows, share)):
                out.setdefault(r["page"], {})[r["i"]] = to
    for rows in groups.values():
        for r in rows:
            if not r["src"] and _marked_bold(r, rows):
                out.setdefault(r["page"], {}).pop(r["i"], None)
                if not r["bold"]:
                    out[r["page"]][r["i"]] = True
    return {p: flips for p, flips in out.items() if flips}


def _marked_bold(r: dict, rows: list[dict]) -> bool:
    """원문 읽기가 굵다고 표시한 다른 카드의 같은 자리 줄과 획 두께가 같은가. 굵은 기울임 부제목은 카드마다 <b>가 빠지기도 하고,
    아래로 내려온 획(g·p)이 있으면 글자 높이가 크게 재져 가늘게 나온다. 획 두께는 고르다.
    표시 하나는 잘못 읽은 것일 수 있어, 그 자리에서 굵게 잡힌 쪽이 여럿이고 보통 굵기라는 표시가 없을 때만.
    곧은 글씨에는 쓰지 않는다: 본문은 표시 하나와 잘못 잰 두 쪽만으로 모든 카드가 굵어질 수 있다."""
    if not r["bold"] and (r["slant"] or 0) < ITALIC_MIN_SLANT:
        return False
    like = [o for o in rows if abs(o["cy"] - r["cy"]) <= 0.5 * r["gh"] and max(o["t"], r["t"]) <= EVEN_MARKED * min(o["t"], r["t"])
            and (o["slant"] is None or r["slant"] is None or (o["slant"] >= ITALIC_MIN_SLANT) == (r["slant"] >= ITALIC_MIN_SLANT))]
    return (any(o["src"] and o["bold"] and (o["slant"] or 0) >= ITALIC_MIN_SLANT for o in like) and not any(o["src"] and not o["bold"] for o in like)
            and len({o["page"] for o in like if o["bold"]}) >= EVEN_MIN_PAGES)


def _mostly_bold(rows: list[dict], share: float) -> bool:
    bold = [o for o in rows if o["bold"]]
    return len({o["page"] for o in bold}) >= EVEN_MIN_PAGES and len(bold) > share * len(rows)


def _near_size(r: dict, rows: list[dict], within: float) -> list[dict]:
    return [o for o in rows if abs(o["gh"] - r["gh"]) <= within * r["gh"]]


def _same_as_regular(r: dict, ref: list[dict], rows: list[dict], share: float) -> bool:
    """굵게 잡힌 줄의 획이 보통 줄들보다 두껍지 않다 (낮게 잰 글자 높이 때문에 굵게 잡힌 줄도 획 두께는 같다).
    여러 쪽의 같은 자리·같은 크기에서 늘 굵은 줄은 다른 글씨다 (한 영역에 다른 종류의 카드가 섞인 파일의 제목)."""
    if _mostly_bold([o for o in _near_size(r, rows, EVEN_NEAR_SIZE) if abs(o["cy"] - r["cy"]) <= 0.5 * r["gh"]], share):
        return False
    return (r["gh"] >= EVEN_MIN_SIZE * float(np.median([o["gh"] for o in ref]))
            and r["t"] <= EVEN_STROKE * float(np.median([o["t"] for o in ref])))


def _same_as_bold(r: dict, rows: list[dict], share: float) -> bool:
    """비슷한 크기의 줄이 여러 쪽에서 굵고, 이 줄의 획도 그만큼 두껍다. 띠 글자(라벨)는 크기가 거의 같은 것만 견준다
    (같은 라벨은 크기가 고르고, 자리는 카드 배치에 따라 달라진다)."""
    near = _near_size(r, rows, EVEN_BAND_SIZE if r["band"] else EVEN_NEAR_SIZE)
    return (_mostly_bold(near, share)
            and r["t"] * EVEN_STROKE >= float(np.median([o["t"] for o in near if o["bold"]])))


# ---------------------------------------------------------------- 기울임
def _slant(reg: dict) -> float | None:
    """지우기가 잰 그 칸 글 줄들의 기울기 가운데 값 (도). 띠 글자와 짧은 줄은 뺀다."""
    v = [ln["slant"] for ln in (reg.get("text_layout") or {}).get("lines") or []
         if ln.get("slant") is not None and not ln.get("keep") and not ln.get("stroke_color")]
    return float(np.median(v)) if v else None


def _missing_italic(regs: dict[int, dict]) -> list[int]:
    """원문에 <i>가 없거나 몇 줄에만 있지만, 글 전체를 기울임으로 읽은 같은 영역의 다른 카드들과 똑같이 기울어 있는 쪽.
    어느 카드에서도 기울임을 읽지 못했으면, 모든 카드의 모든 줄이 뚜렷이 기울었을 때만 모든 쪽."""
    read = {p: (reg.get("text_layout") or {}).get("italic_src") for p, reg in regs.items()}
    slants = {p: _slant(reg) for p, reg in regs.items()}
    every = {p: [ln["slant"] for _, ln in _lines(reg) if ln.get("slant") is not None and not ln.get("stroke_color")]
             for p, reg in regs.items()}
    if all(read[p] in ("none", "", None) for p in regs):
        flat = [s for v in every.values() for s in v]
        pages = [p for p in regs if read[p] == "none"]
        sure = (len(pages) >= EVEN_MIN_PAGES and all(every[p] for p in pages) and len(flat) >= ITALIC_ALL_LINES
                and min(flat) >= ITALIC_ALL_SLANT)
        return pages if sure else []
    known = [slants[p] for p in regs if read[p] == "all" and slants[p] is not None]
    if len(known) < 2:
        return []
    mid = float(np.median(known))
    if mid < ITALIC_MIN_SLANT:
        return []
    # (몇 줄에만 <i>가 있는 쪽은 줄이 둘 이상이고 모두 기울었을 때만: 정말 한 줄만 기울임일 수 있다)
    return [p for p in regs if slants[p] is not None
            and (read[p] == "none" or (read[p] == "some" and len(every[p]) >= 2 and min(every[p]) >= ITALIC_MIN_SLANT))
            and slants[p] >= ITALIC_MIN_SLANT and abs(slants[p] - mid) <= ITALIC_NEAR]

"""한글 넣기(8단계) 영문 원문 카드: 원문 줄의 글자 높이를 원본 그림에서 다시 잰다 (with_source_sizes).

지우기가 줄마다 남기는 글자 높이(text_layout의 glyph_h_pt)는 글자 조각 높이의 큰 쪽(75%)이다. 한글·한자·가나는 글자
높이가 고르지만 로마자는 대문자·올림 획(d, l…)과 소문자 몸통(a, e…)의 높이가 달라, 같은 크기 글인데도 줄에 어떤 글자가
많으냐에 따라 다르게 재졌다 (같은 본문이 4.3~7.4pt). 낮게 잰 줄은 한글이 작아졌다. 여기서는 줄의 잉크를 가로로 훑어
소문자 몸통 높이(x-height)와 대문자 높이를 따로 재고, 몸통 높이가 같은 줄은 같은 크기의 글로 보아 같은 높이를 준다.
이미 지운 카드도 한글 넣기만 다시 하면 되도록 지우기 결과(메타)는 고치지 않고 넣을 때마다 잰다.
원문에 한글·한자·가나가 있는 칸은 글자 높이를 그대로 두고 글 속 아이콘만 원본 크기로 맞춘다.
거꾸로 인쇄된 칸(180도)은 그림을 뒤집어 바로 선 글로 잰다.
"""

from __future__ import annotations

import re

import numpy as np
import pymupdf

from app.typeset_accents import _source_lines_for
from app.typeset_layout import strip_tags

MEASURE_DPI = 432
INK_DIFF = 40  # 원본과 지운 쪽의 밝기 차이가 이보다 크면 지운 글자 잉크
SAME_BODY = 0.12  # 소문자 몸통 높이의 차이가 이 안이면 같은 크기의 글
FLAT = 1.3  # 줄 잉크 높이가 몸통 높이의 이 배도 안 되면 높은 글자를 못 잰 줄 (t·i처럼 조금만 높은 글자뿐이거나 높은 글자가 적다)
MIN_RATIO, MAX_RATIO = 1.3, 2.0  # 대문자·올림 획 높이 ÷ 몸통 높이로 믿을 범위
# (가운뎃점 ・ U+30FB·길게 늘이는 ー U+30FC는 영문 카드에도 쓰는 부호라 글자로 치지 않는다)
_CJK = re.compile(r"[\u1100-\u11ff\u3040-\u30fa\u30fd-\u30ff\u3130-\u318f\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]")
INK_TRIM = (0.6, 0.93)  # 아이콘의 실제 잉크 높이 ÷ 상자 높이가 이 사이면 상자에 빈 곳이 붙은 것
UPPER_MAX =0.35  # 대문자가 글자의 이 몫보다 적으면 소문자 줄
SHORT_LETTERS = 6  # 글자가 이보다 적은 줄은 몸통 높이를 믿지 않는다
SHORT_TALL = 0.15  # 그런 줄은 높은 글자까지의 높이가 이 안에서 같은 묶음을 따른다
_LATIN = re.compile(r"[A-Za-z]")


def _plain(text: str | None) -> str:
    return strip_tags(re.sub(r"\[\[[^\]]*\]\]", " ", text or ""))


def is_latin_source(text: str | None) -> bool:
    """원문이 로마자 글인가 (한글·한자·가나가 한 글자도 없고 로마자가 셋 이상)."""
    t = _plain(text)
    return not _CJK.search(t) and len(_LATIN.findall(t)) >= 3


def line_profile(ink: np.ndarray) -> tuple[float, float, float] | None:
    """줄 잉크(참·거짓 배열)의 (몸통 높이, 높은 글자까지의 높이, 기준선 y) px. 못 재면 None.
    몸통 높이의 행은 거의 모든 글자가 지나므로 잉크가 많고, 올림 획·내림 획의 행은 적다."""
    if ink.size == 0 or not ink.any():
        return None
    r = ink.sum(1).astype(float)
    core = float(np.median(r[r >= 0.5 * r.max()]))
    on = np.flatnonzero(r >= 0.5 * core)
    runs = np.split(on, np.flatnonzero(np.diff(on) > 1) + 1)
    run = max(runs, key=lambda a: r[a].sum())
    top, base = int(run[0]), int(run[-1]) + 1
    tall = top
    while tall > 0 and r[tall - 1] >= max(2.0, 0.06 * core):
        tall -= 1
    return float(base - top), float(base - tall), float(base)


def same_size_heights(rows: list[dict]) -> list[float | None]:
    """줄마다 글자 높이(대문자·올림 획 높이)를 고른다. rows: {"body": 몸통 높이, "tall": 높은 글자까지, "src": 그 줄 원문}.
    몸통 높이가 비슷한 줄끼리 묶어 높은 글자가 있는 줄들의 가운데 값을 함께 쓴다. 높은 글자를 못 잰 줄은 소문자가 많은 줄일
    때만 묶고(모두 대문자인 작은 글을 본문 크기로 키우지 않게), 글자가 몇 개뿐인 줄(몸통 높이가 흔들린다)은 높은 글자까지의
    높이가 비슷한 묶음을 따른다. 정할 수 없으면 None (지우기가 잰 값 그대로)."""
    flat = [r["tall"] < FLAT * r["body"] for r in rows]
    letters = [_LATIN.findall(_plain(r.get("src"))) for r in rows]
    low = [bool(v) and sum(c.isupper() for c in v) < UPPER_MAX * len(v) for v in letters]
    short = [0 < len(v) < SHORT_LETTERS for v in letters]
    groups: list[list[int]] = []
    for i in sorted(range(len(rows)), key=lambda k: rows[k]["body"]):
        if short[i] or (letters[i] and not low[i]) or (flat[i] and not low[i]):
            continue  # 모두 대문자인 줄은 글자 높이가 고르다: 지우기가 잰 값이 맞다
        if groups and rows[i]["body"] <= (1 + SAME_BODY) * float(np.median([rows[k]["body"] for k in groups[-1]])):
            groups[-1].append(i)
        else:
            groups.append([i])
    out: list[float | None] = [None] * len(rows)
    for g in groups:
        tall = [rows[k]["tall"] for k in g if not flat[k] and MIN_RATIO <= rows[k]["tall"] / rows[k]["body"] <= MAX_RATIO]
        if tall:
            for k in g:
                out[k] = float(np.median(tall))
    sizes = sorted({h for h in out if h})
    for i, r in enumerate(rows):
        if short[i]:
            near = min(sizes, key=lambda h: abs(h - r["tall"]), default=None)
            if near and abs(near - r["tall"]) <= SHORT_TALL * near:
                out[i] = near
            elif not flat[i] and r["tall"] <= MAX_RATIO * r["body"]:
                out[i] = r["tall"]
    return out


def _gray(page: pymupdf.Page, clip) -> np.ndarray:
    pm = page.get_pixmap(dpi=MEASURE_DPI, clip=clip, alpha=False, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width).astype(np.int16)


def _turn(b, pivot) -> list[float]:
    """상자를 pivot 둘레로 180도 돌린 것 (두 번 돌리면 제자리). pivot이 없으면 그대로."""
    if pivot is None:
        return list(b)
    sx, sy = 2 * pivot[0], 2 * pivot[1]
    return [sx - b[2], sy - b[3], sx - b[0], sy - b[1]]


def _gray_turned(page: pymupdf.Page, clip: pymupdf.Rect, pivot) -> np.ndarray:
    """돌린 틀의 자리 clip을 바로 세워 그린 밝기."""
    g = _gray(page, pymupdf.Rect(_turn(clip, pivot)))
    return g if pivot is None else g[::-1, ::-1]


def _measure(page, src_page, lines: list[dict], icons: list[dict], pivot=None) -> list[dict | None]:
    """줄마다 {"body", "tall", "base"} (pt, 쪽 좌표. pivot을 주면 줄·아이콘도 결과도 그 둘레로 돌린 틀 좌표). 못 잰 줄은 None."""
    boxes = [pymupdf.Rect(ln["bbox_pt"]) for ln in lines]
    clip = pymupdf.Rect(boxes[0])
    for b in boxes:
        clip |= b
    clip = (clip + (-2, -4, 2, 4)) & pymupdf.Rect(_turn(src_page.rect, pivot))
    a, b = _gray_turned(src_page, clip, pivot), _gray_turned(page, clip, pivot)
    if a.shape != b.shape:
        return [None] * len(lines)
    ink = np.abs(a - b) > INK_DIFF
    k = MEASURE_DPI / 72

    def px(v: float, o: float) -> int:
        return max(0, int(round((v - o) * k)))

    for ic in icons:  # 글 속 아이콘은 글자가 아니다
        if ic.get("bbox_pt"):
            x0, y0, x1, y1 = ic["bbox_pt"]
            rows = np.flatnonzero(ink[px(y0, clip.y0):px(y1, clip.y0), px(x0, clip.x0):px(x1, clip.x0)].any(1))
            if len(rows):
                ic["_ink_h"] = float(rows[-1] - rows[0] + 1) / k
    for ic in icons:  # (상자가 겹치는 아이콘이 있어 다 잰 뒤에 지운다)
        if ic.get("bbox_pt"):
            x0, y0, x1, y1 = ic["bbox_pt"]
            ink[px(y0 - 0.4, clip.y0):px(y1 + 0.4, clip.y0), px(x0 - 0.4, clip.x0):px(x1 + 0.4, clip.x0)] = False
    out: list[dict | None] = []
    for i, (ln, bx) in enumerate(zip(lines, boxes)):
        pad = 0.35 * float(ln["glyph_h_pt"])
        y0, y1 = bx.y0 - pad, bx.y1 + pad
        for j, o in enumerate(boxes):  # 위아래 줄의 글자는 빼고
            if j != i and o.x0 < bx.x1 and bx.x0 < o.x1:
                if o.y1 <= bx.y0 + pad:
                    y0 = max(y0, o.y1)
                elif o.y0 >= bx.y1 - pad:
                    y1 = min(y1, o.y0)
        top = px(y0, clip.y0)
        p = line_profile(ink[top:px(y1, clip.y0), px(bx.x0, clip.x0):px(bx.x1, clip.x0)])
        out.append({"body": p[0] / k, "tall": p[1] / k, "base": clip.y0 + (top + p[2]) / k} if p else None)
    return out


NOISE_PT = 2.5  # 글자 높이가 이보다 낮은 줄은 잡음 (테두리 조각 등)
NOISE_SHARE = 0.3  # 가장 큰 줄 글자 높이의 이 몫보다 낮은 줄도


def good_line_indices(lines: list[dict]) -> list[int]:
    """잡음 줄을 뺀 줄 번호 (넣을 때 원문 줄과 맞추는 줄들). 다시 잰 칸(with_source_sizes)은 재기 전에 고른 대로
    ("noise" 표시): 줄 높이가 바뀌어 가장 큰 줄의 몫으로 거르는 결과가 달라지면 원문 줄과 맞춘 차례가 어긋난다."""
    if lines and all("noise" in ln for ln in lines):
        return [i for i, ln in enumerate(lines) if not ln["noise"]]
    good = [i for i, ln in enumerate(lines) if ln["glyph_h_pt"] >= NOISE_PT]
    gmax = max((lines[i]["glyph_h_pt"] for i in good), default=0)
    return [i for i in good if lines[i]["glyph_h_pt"] >= NOISE_SHARE * gmax]


def with_source_sizes(page: pymupdf.Page, src_page: pymupdf.Page | None, layout: dict, source: str | None,
                      pivot: tuple[float, float] | None = None) -> dict:
    """원본 그림에서 다시 잰 크기로 바꾼 layout 사본. 잴 것이 없으면 layout 그대로.
    - 영문 원문 칸: 줄 글자 높이와 그에 맞춘 굵기(획 두께 ÷ 글자 높이)·글 속 아이콘 배율 ("source_sized": True)
    - 다른 원문 칸: 줄은 그대로 두고, 글 속 아이콘을 지우기가 잰 상자 높이로 그리게 표시만 한다 ("icon_sized": True).
      어두운 배경에서는 아이콘의 어두운 가장자리가 잉크로 잡히지 않아 상자를 다시 재지 않는다
    page: 글자를 지운 쪽 (아직 넣기 전). pivot: 거꾸로 인쇄된 칸이면 돌릴 중심 (layout은 늘 쪽 좌표)."""
    if src_page is None:
        return layout
    if not is_latin_source(source):
        sized = any(ic.get("scale") for ic in layout.get("icons") or [])
        return {**layout, "icon_sized": True} if sized else layout
    lines = list(layout.get("lines") or [])
    use = [i for i, ln in enumerate(lines) if not ln.get("keep") and (ln.get("glyph_h_pt") or 0) >= 2.5]
    if not use:
        return layout

    def turned(o: dict) -> dict:
        return {**o, "bbox_pt": _turn(o["bbox_pt"], pivot)} if o.get("bbox_pt") else dict(o)

    icons = [turned(ic) for ic in layout.get("icons") or []]
    got = _measure(page, src_page, [turned(lines[i]) for i in use], icons, pivot)
    for ic in icons:  # 아이콘 상자의 위아래에 빈 곳이 있으면(옆 글자의 꼬리까지 잡힌 상자) 실제 잉크 높이로 좁힌다
        h, bx = ic.pop("_ink_h", None), ic.get("bbox_pt")
        # (사전 그림 틀로 잡은 상자는 그림의 여백까지 든 크기라 그대로 둔다)
        if h and bx and ic.get("ink_box") is True and INK_TRIM[0] <= h / (bx[3] - bx[1]) < INK_TRIM[1]:
            mid = (bx[1] + bx[3]) / 2
            ic["bbox_pt"] = [bx[0], mid - h / 2, bx[2], mid + h / 2]
    icons = [turned(ic) for ic in icons]
    # 원문 줄은 잡음 줄을 뺀 줄에 맞춘다 (넣을 때 _layout_good_lines와 같게: 줄 수가 달라 맞추지 못하면 줄마다 원문을 잃는다)
    good = good_line_indices(lines)
    order = sorted(good, key=lambda i: -lines[i]["bbox_pt"][3]) if pivot else good
    src_lines = _source_lines_for([lines[i] for i in order], source)
    src_of = dict(zip(order, src_lines)) if src_lines else {}  # 원문 줄은 읽는 차례다
    ok = [(i, {**g, "src": src_of.get(i, "")}) for i, g in zip(use, got) if g]
    for (i, g), h in zip(ok, same_size_heights([g for _, g in ok])):
        if h is None:
            continue
        ln, old = lines[i], float(lines[i]["glyph_h_pt"])
        cy = g["base"] - h / 2
        lines[i] = {**ln, "glyph_h_pt": round(h, 3), "cy_pt": round(2 * pivot[1] - cy if pivot else cy, 3)}
        if ln.get("weight"):
            lines[i]["weight"] = round(float(ln["weight"]) * old / h, 4)
    kept = set(good)
    lines = [{**ln, "noise": i not in kept} for i, ln in enumerate(lines)]  # 넣을 때도 재기 전에 고른 잡음 줄을 뺀다
    return {**layout, "lines": lines, "icons": _rescaled_icons(icons, lines), "source_sized": True}


def _rescaled_icons(icons: list[dict], lines: list[dict]) -> list[dict]:
    """지우기가 잰 아이콘 배율(scale)을 새 줄 높이에 맞춘 사본 (크기를 남기지 않은 아이콘은 그대로)."""
    sized = [ln for ln in lines if ln.get("glyph_h_pt")]
    out = []
    for ic in icons:
        bx = ic.get("bbox_pt")
        if ic.get("scale") and bx and sized:
            cy = (bx[1] + bx[3]) / 2
            ln = min(sized, key=lambda o: abs((o["bbox_pt"][1] + o["bbox_pt"][3]) / 2 - cy))
            ic = {**ic, "scale": round((bx[3] - bx[1]) / ln["glyph_h_pt"], 3)}
        out.append(ic)
    return out


def source_icon_heights(layout: dict, size_scale: float = 1.0) -> dict:
    """글 속 아이콘을 그릴 원본 높이 {이름: pt} (다시 잰 칸에서만. 같은 이름이 여럿이면 가운데 값). 잉크 상자로 잡은
    아이콘만: 사전 그림 틀로 잡은 상자는 여백이 섞여 있다. size_scale: 사람이 글꼴 창에서 정한 크기 배율은 아이콘에도 쓴다."""
    if not (layout.get("source_sized") or layout.get("icon_sized")):
        return {}
    by: dict[str, list[dict]] = {}
    for ic in layout.get("icons") or []:
        if ic.get("scale") and ic.get("bbox_pt"):
            by.setdefault(ic["name"], []).append(ic)
    return {n: float(np.median([ic["bbox_pt"][3] - ic["bbox_pt"][1] for ic in v])) * float(size_scale or 1.0)
            for n, v in by.items() if all(ic.get("ink_box") is True for ic in v)}


ROOM_DIFF = 24  # 바탕 밝기와 이보다 다른 화소가
ROOM_MAX_PT = 1.0  # 한 행에 이 길이(pt)보다 많으면 빈 자리가 아니다


def free_bottom(page: pymupdf.Page, x0: float, x1: float, y0: float, y1: float, others: list | None = None,
                pivot=None) -> float:
    """y0 아래로 (x0~x1 폭에서) 비어 있는 자리의 끝 y (y1까지). 지운 쪽에서 바탕과 다른 것(남은 글·아이콘·구분선·그림)이
    나오거나 다른 영역(others)에 닿으면 그 위까지. pivot: 거꾸로 인쇄된 칸이면 좌표는 모두 그 둘레로 돌린 틀의 것."""
    for o in others or []:
        if o[0] < x1 and x0 < o[2] and o[3] > y0:
            y1 = min(y1, max(y0, o[1]))
    clip = pymupdf.Rect(x0, y0, x1, y1) & pymupdf.Rect(_turn(page.rect, pivot))
    if clip.is_empty or clip.height < 0.5 or clip.width < 1:
        return y0
    g = _gray_turned(page, clip, pivot)
    k = MEASURE_DPI / 72
    busy = np.flatnonzero((np.abs(g - np.median(g)) > ROOM_DIFF).sum(1) > ROOM_MAX_PT * k)
    return float(y1 if not len(busy) else max(y0, clip.y0 + busy[0] / k - 0.5))

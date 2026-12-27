"""한글 넣기(8단계) 줄 자리 배치: 줄 앞·끝 아이콘, 왼쪽 시작점, 지운 잉크 덩어리(‘ / ’로 나뉜 줄), 문장 묶음.

    app/typeset_compose.py에서 옮겨 온 코드다. 바깥에서는 지금처럼 app.typeset_compose에서 불러도 되지만,
    테스트에서 값을 바꿔 시험할 때(monkeypatch)는 이 모듈(app.typeset_segments)을 바꿔야 여기 코드에 닿는다.
"""

from __future__ import annotations

import re

import numpy as np
import pymupdf

from app.typeset_layout import parse_markup, strip_tags


_OPENING = re.compile(r"\s*(?:</?(?:b|i|c\d+)>)*\s*(?:[「『（(［【〔〈《“‘｢]|\[(?!\[))")  # 여는 괄호·따옴표로 시작하는 원문 줄 ([[아이콘]] 빼고)
# 문장 끝: 마침표·닫는 괄호·‘다’, 그리고 쌍점(‘…일 때:’ 같은 머리 줄은 다음 줄과 한 문장으로 정렬하지 않는다)
_SENTENCE_END = re.compile(r"(?:[.!?。．！？」』”’)）\]］:：]|다)\s*$")
JUSTIFIED_FULL = 0.85  # 문장의 모든 줄이 문장 폭의 이 비율 이상이면 ‘칸을 꽉 채운’(양쪽 맞춤) 글: 왼쪽 정렬로 본다
PIN_INDENT = 0.6  # 왼쪽 정렬 문장에서 원문 줄이 문장 시작점보다 글자 높이의 이 배 넘게 들어가 있으면 그 자리에서 시작
PIN_GAP = 0.15  # 그 자리에서 시작하는 줄은 앞에 남은 그림과 글자 높이의 이 배만큼 띄운다
LEAD_ICON = re.compile(r"^\s*(?:</?(?:b|i|c\d+)>)*\s*\[\[[^\]]+\]\]\s*")  # 줄 앞 아이콘 (앞에 붙은 서식 태그 포함)
BLOCK_SHIFT_MIN = 0.25  # 글 덩어리를 옮길 거리가 글자 높이의 이 배보다 작으면 옮기지 않는다


def with_edge_icons(lines: list[dict], icons: list[dict]) -> list[dict]:
    """지운 글 속 아이콘 중 줄 상자 바로 앞(또는 뒤)에 있는 것은 그 줄의 일부로 보고 줄 상자를 아이콘까지 넓힌 사본.
    지우기가 잰 줄 상자는 글자 획으로만 잡혀 줄 앞 아이콘을 빼는 일이 많다: 그대로 두면 한글 줄 앞 아이콘이 원래
    아이콘 자리가 아니라 첫 글자 자리부터 그려져, 원래 아이콘 자리는 비고 글 전체가 오른쪽으로 밀린다."""
    if not icons:
        return lines
    out = [dict(ln) for ln in lines]
    for ic in icons:
        bx = ic.get("bbox_pt")
        if not bx:
            continue
        cy = (bx[1] + bx[3]) / 2
        near = [ln for ln in out if ln["bbox_pt"][1] - 0.5 * ln["glyph_h_pt"] <= cy <= ln["bbox_pt"][3] + 0.5 * ln["glyph_h_pt"]]
        if not near:
            continue
        ln = min(near, key=lambda l_: abs((l_["bbox_pt"][1] + l_["bbox_pt"][3]) / 2 - cy))
        b = list(ln["bbox_pt"])
        gh = ln["glyph_h_pt"]
        if bx[0] < b[0] and bx[2] <= b[0] + 0.5 * gh and b[0] - bx[2] <= 1.5 * gh:
            b[0] = float(bx[0])
            ln["_lead_icon"] = True
        elif bx[2] > b[2] and bx[0] >= b[2] - 0.5 * gh and bx[0] - b[2] <= 1.5 * gh:
            b[2] = float(bx[2])
        ln["bbox_pt"] = b
    return out


def text_left_edge(lines: list[dict]) -> float:
    """글 칸의 왼쪽 시작점: 왼쪽 정렬 줄(여는 괄호로 시작하는 줄 빼고) 시작점들의 가운데 값 둘레(글자 높이 안)에 모인
    줄 중 가장 왼쪽. 줄 상자에 카드 왼쪽 그림 조각이 붙어 혼자 한참 왼쪽에서 시작하는 줄은 따르지 않는다."""
    cand = [ln for ln in lines if ln.get("align", "left") == "left" and not _OPENING.match(ln.get("_src") or "")] or lines
    xs = [ln["bbox_pt"][0] for ln in cand]
    gh = float(np.median([ln["glyph_h_pt"] for ln in cand]))
    med = float(np.median(xs))
    near = [x for x in xs if abs(x - med) <= gh]
    return float(min(near)) if near else med


def block_center_shift(orig_right: float, ends: list[float], room: float, gh: float) -> float:
    """왼쪽 정렬 글 덩어리를 오른쪽으로 옮길 거리: 한글 줄 중 가장 긴 줄의 끝(max(ends))과 원문 글 칸 오른쪽 끝
    (orig_right) 사이 빈 곳의 절반 (글 덩어리 가운데가 원문 글 칸 가운데에 오게). room(줄 자리 오른쪽 끝까지 남은 폭)을
    넘지 않고, 글자 높이의 BLOCK_SHIFT_MIN배보다 작으면 0."""
    if not ends:
        return 0.0
    dx = min((orig_right - max(ends)) / 2, room)
    return float(dx) if dx > BLOCK_SHIFT_MIN * gh else 0.0


def kept_lead_icon(page: pymupdf.Page, src_page: pymupdf.Page, ln: dict, ko: str, icons: list[dict],
                   margin: float | None = None) -> bool:
    """원문 줄과 한글 줄이 둘 다 아이콘으로 시작하는데, 그 원문 아이콘을 지우지 못해 원본 그대로 남았나.
    - 지우기가 그 줄 앞에서 지운 아이콘(with_edge_icons가 붙인 것)이 있으면 아니다
    - 원문 줄이 글 칸 왼쪽 여백보다 들어가 있을 때만 본다 (줄 앞 자리가 비어 있지 않음): 호출하는 쪽이 원문 첫 글자 자리
      왼쪽(글자 높이 0.7~2배 떨어진 곳)을 원본·지운 쪽에서 그려 견준다 (margin: 글 칸 왼쪽 시작점). 거의 같고(지우지 않음) 그림이 있으면(밝기 폭이 큼) 남았다."""
    if ln.get("_lead_icon") or not LEAD_ICON.match(ko or "") or not LEAD_ICON.match(ln.get("_src") or ""):
        return False
    b = ln["bbox_pt"]
    gh = ln["glyph_h_pt"]
    if margin is not None and b[0] - margin <= 0.5 * gh:
        return False
    lead = re.search(r"\[\[([^\]]+)\]\]", LEAD_ICON.match(ko).group(0))
    for ic in icons:  # 같은 아이콘을 이 줄 안 다른 곳에서 지웠다 (원문 줄 앞이 아닌 자리): 다시 그려야 한다
        r = ic.get("bbox_pt") or (0, 0, 0, 0)
        if lead and ic.get("name") == lead.group(1) and b[1] <= (r[1] + r[3]) / 2 <= b[3]:
            return False
    # 첫 글자 바로 옆(글자 높이의 0.7배 안)은 지우기가 글자 둘레로 넓혀 지운 곳이라 빼고 본다
    zone = pymupdf.Rect(b[0] - 2.0 * gh, b[1] - 0.2 * gh, b[0] - 0.7 * gh, b[3] + 0.2 * gh) & src_page.rect
    if zone.is_empty or zone.width < 0.5 * gh:
        return False
    for ic in icons:  # 지운 아이콘이 그 자리에 걸치면(줄 앞 아이콘을 지웠다) 남은 것이 아니다
        r = pymupdf.Rect(ic.get("bbox_pt") or (0, 0, 0, 0))
        if not (r & zone).is_empty and (r & zone).get_area() > 0.2 * zone.get_area():
            return False
    a = _gray(src_page, zone)
    e = _gray(page, zone)
    if a.shape != e.shape or a.size == 0:
        return False
    unchanged = float((np.abs(a - e) > 40).mean()) < KEPT_CHANGED
    content = float(np.percentile(a, 95) - np.percentile(a, 5)) > KEPT_CONTRAST
    return unchanged and content


KEPT_CHANGED = 0.15  # 원본·지운 쪽 밝기가 크게(40/255 넘게) 다른 픽셀이 이 비율보다 적으면 지우지 않은 자리
KEPT_CONTRAST = 60.0  # 그 자리 밝기 폭(5~95%)이 이보다 크면 그림(아이콘)이 있다

# ---- 그림 아래 짧은 이름 줄 (‘工房 / 馬車 / 商館’: 그림마다 아래에 이름, 사이 ‘/’는 그림이거나 크게 띄운 글자)
SEG_SPLIT = re.compile(r"\s+/\s+|\s*／\s*")  # 줄을 나누는 ‘ / ’(앞뒤 빈칸)·‘／’ (1/2·HP/MP·</b>는 나누지 않음)
SEG_GAP = 1.5  # 지운 잉크 덩어리 사이가 글자 높이의 이 배 넘게 비어야 따로 떨어진 덩어리 (낱말 사이 띄어쓰기는 이어 본다)
SEG_NOISE = 0.15  # 글자 높이의 이 배보다 좁은 덩어리는 잡티로 버린다
SEG_MIN_W = 0.5  # 이름 덩어리는 글자 높이의 이 배 이상 넓어야 한다
SEG_SLASH_W = 1.2  # 지운 ‘/’ 글자 덩어리는 글자 높이의 이 배보다 좁다
SEG_MARGIN = 0.25  # 이름 양옆으로 이웃 덩어리와 사이 빈 곳의 이 비율까지 글자가 나가도 된다 (사이 ‘/’ 그림을 덮지 않게)
SEG_DIFF = 40  # 원본·지운 쪽 밝기 차이(0~255)가 이보다 크면 지운 잉크
SEG_DARK = 110  # 원본에서 이보다 어두운 픽셀이 획 (끝이 잘려 지워진 그림을 찾을 때)
SEG_GRAPHIC_KEEP = 0.2  # 획 덩어리의 이 비율 이상이 줄 밖에 지우지 않고 남았으면 줄에 걸친 그림 (글자 아님)
SEG_CORE = 0.25  # 바뀐 픽셀 수가 가장 많은 세로줄의 이 배 이상인 세로줄만 덩어리로 본다


def split_segments(line: str | None) -> list[str] | None:
    """‘ / ’(또는 ‘／’)로 나뉜 줄의 조각들. 나뉘지 않거나 빈 조각이 있으면 None."""
    parts = [p.strip() for p in SEG_SPLIT.split((line or "").strip())]
    if len(parts) < 2 or any(not strip_tags(p).strip() for p in parts):
        return None
    return parts


def erased_clusters(page: pymupdf.Page, src_page: pymupdf.Page, box, gh: float) -> list[tuple[float, float]]:
    """원문 줄 상자(box) 둘레에서 지운 잉크(원본과 지운 쪽이 크게 다른 픽셀)가 가로로 모인 덩어리 [(x0, x1)] (pt).
    덩어리 사이가 글자 높이의 SEG_GAP배보다 좁으면 이어 본다. 지우지 않은 그림(사이 ‘/’ 그림)은 나오지 않는다.

    - 줄 높이에서 끝이 잘려 지워진 그림(위아래로 길게 이어진 ‘/’ 그림의 아래 끝 등)은 뺀다: 원본의 어두운 획 덩어리 중
      줄 밖(위·아래)에 지우지 않고 남은 부분이 있는 것 (SEG_GRAPHIC_KEEP)
    - 글자 둘레 흰 테두리·그림자 끝처럼 옅게만 바뀐 세로줄은 뺀다: 바뀐 픽셀 수가 가장 많은 세로줄의 SEG_CORE배 이상인
      세로줄만 덩어리로 본다 (테두리·그림자 끝이 이름과 사이 ‘/’ 끝을 이어 한 덩어리로 만들지 않게)"""
    import cv2

    band = pymupdf.Rect(box[0] - gh, box[1] - 0.15 * gh, box[2] + gh, box[3] + 0.15 * gh) & src_page.rect & page.rect
    if band.is_empty or band.width < gh:
        return []
    win = pymupdf.Rect(band.x0, band.y0 - 1.5 * gh, band.x1, band.y1 + 1.5 * gh) & src_page.rect & page.rect
    a = _gray(src_page, win)
    e = _gray(page, win)
    if a.shape != e.shape or a.size == 0:
        return []
    k = win.width / a.shape[1]  # 픽셀 -> pt
    r0 = max(0, int(round((band.y0 - win.y0) / k)))
    r1 = min(a.shape[0], int(round((band.y1 - win.y0) / k)))
    changed = np.abs(a - e) > SEG_DIFF
    inband = np.zeros(changed.shape, bool)
    inband[r0:r1] = True
    n, lab = cv2.connectedComponents((a < SEG_DARK).astype(np.uint8), connectivity=8)
    graphic = np.zeros(n, bool)
    for c in np.unique(lab[inband & changed & (lab > 0)]):
        m = lab == c
        kept_out = int((m & ~inband & ~changed).sum())
        graphic[c] = kept_out >= max(10, SEG_GRAPHIC_KEEP * int(m.sum()))
    counts = (changed & inband & ~graphic[lab]).sum(axis=0)
    if counts.max(initial=0) < 2:
        return []
    cols = counts >= max(2, SEG_CORE * counts.max())
    runs: list[list[float]] = []
    x = 0
    while x < cols.size:
        if not cols[x]:
            x += 1
            continue
        s = x
        while x < cols.size and cols[x]:
            x += 1
        x0, x1 = win.x0 + s * k, win.x0 + x * k
        if runs and x0 - runs[-1][1] < SEG_GAP * gh:
            runs[-1][1] = x1
        else:
            runs.append([x0, x1])
    return [(u, v) for u, v in runs if v - u >= SEG_NOISE * gh]


def segment_layout(src_line: str | None, ko_line: str | None, clusters: list[tuple[float, float]], gh: float,
                   x_lo: float, x_hi: float) -> list[tuple[str, float, float]] | None:
    """그림 아래 짧은 이름 줄: 번역 조각마다 [(글, 왼쪽, 오른쪽)] — 조각을 원문 잉크 덩어리 가운데에 맞춰 넣을 자리.
    원문·번역이 같은 수(N≥2)의 ‘/’ 조각이고, 지운 잉크 덩어리가
    - N개면: ‘/’는 그림(지우지 않음)이다. 조각만 덩어리마다 넣고 ‘/’는 그리지 않는다
    - 2N-1개이고 사이 덩어리가 좁으면: ‘/’도 지운 글자다. ‘/’도 그 덩어리 가운데에 넣는다
    그 밖(수가 다름·이름 덩어리가 너무 좁음·조각 안 서식 태그 짝이 깨짐)은 None (보통 줄로 넣는다).
    x_lo·x_hi: 넣을 수 있는 가로 끝 (영역)."""
    ss, ks = split_segments(src_line), split_segments(ko_line)
    if not ss or not ks or len(ss) != len(ks) or gh <= 0:
        return None
    if any(parse_markup(t)[1] for t in ks):
        return None
    n = len(ks)
    cl = sorted(clusters)
    if len(cl) == n:
        names, items = cl, list(zip(ks, cl))
    elif len(cl) == 2 * n - 1:
        names, slashes = cl[0::2], cl[1::2]
        if any(v - u >= SEG_SLASH_W * gh for u, v in slashes):
            return None
        items = []
        for i, t in enumerate(ks):
            items.append((t, names[i]))
            if i < n - 1:
                items.append(("/", slashes[i]))
    else:
        return None
    if any(v - u < SEG_MIN_W * gh for u, v in names):
        return None
    out = []
    for i, (t, (c0, c1)) in enumerate(items):
        gl = c0 - items[i - 1][1][1] if i > 0 else float("inf")
        gr = items[i + 1][1][0] - c1 if i < len(items) - 1 else float("inf")
        m = SEG_MARGIN * min(gl, gr)
        lb, rb = max(x_lo, c0 - m), min(x_hi, c1 + m)
        cx = (c0 + c1) / 2
        hw = min(cx - lb, rb - cx)
        if hw <= 0:
            return None
        out.append((t, cx - hw, cx + hw))
    return out


def _gray(page: pymupdf.Page, clip) -> np.ndarray:
    """clip 자리를 300dpi 회색 배열로 (내용만: 한글 넣기가 그린 것은 아직 없다)."""
    pm = page.get_pixmap(dpi=300, clip=clip, alpha=False, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width).astype(np.float32)


def sentence_blocks(src: list[dict], kos: list[str], all_lines: list[dict] | None = None,
                    starts: set | None = None) -> dict[int, dict]:
    """줄을 문장으로 묶는다 (번역 줄이 ‘다’·마침표·닫는 괄호로 끝나면 문장 끝, 아이콘만 남긴 줄도 끝).
    starts: 사람이 ②에서 정한 문단 나눔이 있는 칸 — 새 묶음이 시작하는 줄(id(줄)). 주면 문장 끝으로 나누지 않고 그 줄에서만
    나눈다 (서식이 다른 줄·아이콘만 남긴 줄에서는 그대로 나눈다).
    두 줄 이상인 문장마다 {"x0", "x1", "align"}: 왼쪽 시작점(왼쪽 정렬이면 줄 시작점의 가운데 값, 아니면 가장 왼쪽)·
    가장 오른쪽, 그리고 원문 줄들이 맞춰진 쪽 (왼쪽 끝·오른쪽 끝·가운데 중 가장 고르게 맞는 것. 줄에 지우기가 본
    정렬(align)이 있으면 left와 그 정렬들 가운데서만). 줄의 "_src"(원문 줄)가 있으면 여는 괄호로 시작하는 줄은
    왼쪽 시작점을 잴 때 뺀다. 반환: id(줄) -> 그 문장."""
    out: dict[int, dict] = {}
    cur: list[dict] = []

    def plain_start(ln) -> bool:
        return not _OPENING.match(ln.get("_src") or "")

    # 글 칸의 왼쪽 여백: 왼쪽 정렬 줄들 시작점의 가운데 값 (여는 괄호로 시작하는 줄은 빼고).
    # 한 문장 안 줄만 보면 두 줄 중 하나가 괄호 줄, 하나가 잉크로 못 잡은 아이콘(☆) 뒤에서 시작하는 줄일 때 맞출 데가 없다
    # (all_lines: 영역의 모든 원문 줄. 구분선·문단 사이로 나눈 묶음 하나만 보면 줄이 둘뿐이라 여백을 못 정한다)
    lefts = [ln["bbox_pt"][0] for ln in (all_lines or src)
             if ln.get("align", "left") == "left" and not ln.get("keep") and plain_start(ln)]
    margin = float(np.median(lefts)) if len(lefts) >= 2 else None

    def close():
        if len(cur) >= 2:
            x0s = [ln["bbox_pt"][0] for ln in cur]
            x1s = [ln["bbox_pt"][2] for ln in cur]
            cxs = [(a + b) / 2 for a, b in zip(x0s, x1s)]
            spread = {"left": max(x0s) - min(x0s), "right": max(x1s) - min(x1s), "center": max(cxs) - min(cxs)}
            if all("align" in ln for ln in cur):
                # 지우기가 줄마다 본 정렬(크게 들여 쓴 줄만 right, 가운데 줄만 center)에 없는 정렬은 고르지 않는다.
                # 양쪽 맞춤 원문은 줄 오른쪽 끝이 고르게 맞아 ‘오른쪽 정렬’로 보였다: 줄 앞 아이콘(☆)을 잉크로 못 잡은
                # 줄이 들어가 보이면 왼쪽 시작점이 오른쪽으로 밀렸다 (8쪽 ‘［에피소드 카드」의…’)
                allowed = {"left"} | {ln["align"] for ln in cur}
                spread = {k: v for k, v in spread.items() if k in allowed}
            align = min(spread, key=spread.get)
            wmax = max(x1s) - min(x0s)
            gh0 = float(np.median([ln["glyph_h_pt"] for ln in cur]))
            if (all(b - a >= JUSTIFIED_FULL * wmax for a, b in zip(x0s, x1s))
                    and min(max(x0s) - min(x0s), max(x1s) - min(x1s)) <= gh0):
                # (한쪽 끝은 맞아야 양쪽 맞춤: 길이가 비슷한 가운데 정렬 줄은 양쪽 끝이 모두 어긋나 있다. 왼쪽 끝만 보면
                # 줄 앞 아이콘을 잉크로 못 잡아 들여 쓴 것처럼 보인 양쪽 맞춤 줄(6쪽)을 놓친다)
                # 모든 줄이 문장 폭을 꽉 채운다(양쪽 맞춤): 줄 가운데도 끝도 저절로 맞으므로 정렬을 알 수 없다. 왼쪽으로
                # (한 픽셀 차이로 ‘가운데’가 골라져 한글 줄이 가운데로 가면, 줄 앞에 남은 아이콘과 글이 떨어진다: 6쪽)
                align = "left"
            if all(ln.get("center_sure") for ln in cur):
                align = "center"  # 같은 파일의 다른 카드들과 견줘 가운데 맞춤인 것을 안다 (typeset_even)
            x0 = min(x0s)
            if align == "left":
                # 왼쪽 시작점: 여는 괄호(［「 등)로 시작하는 원문 줄은 괄호 잉크가 글자보다 왼쪽으로 나와 있어 빼고 본
                # 줄 시작점의 가운데 값 (가장 왼쪽 줄에 맞추면 글 전체가 왼쪽으로 쏠렸다: 11쪽).
                # 문장이 글 칸 왼쪽 여백에 닿아 있으면 여백에 맞춘다
                gh = float(np.median([ln["glyph_h_pt"] for ln in cur]))
                if margin is not None and abs(min(x0s) - margin) <= gh:
                    x0 = margin  # (여백보다 한참 왼쪽에서 시작한 문장을 여백까지 밀지 않는다)
                elif margin is not None and min(x0s) < margin - gh and any(abs(x - margin) <= gh for x in x0s):
                    # 한 줄만 여백보다 한참 왼쪽: 그 줄 상자에 카드 왼쪽 그림 조각이 붙었다 (8쪽 마지막 줄). 여백에 맞춘다
                    x0 = margin
                else:
                    # 아니면 가장 왼쪽 줄 둘레(글자 높이 안)에 모인 줄 시작점의 가운데 값: 줄 앞에 지우지 않은 그림이 있어
                    # 들어가 시작한 줄(6쪽 둘째 줄)까지 섞어 가운데 값을 내면 다른 줄이 원래보다 오른쪽에서 시작한다
                    xs = [ln["bbox_pt"][0] for ln in cur if plain_start(ln)] or x0s
                    x0 = float(np.median([x for x in xs if x - min(xs) <= gh]))
            blk = {"x0": x0, "x1": max(x1s), "align": align}
            for ln in cur:
                out[id(ln)] = blk
        cur.clear()

    for ln, ko in zip(src, kos):
        if ln.get("keep"):
            close()
            continue
        if cur and (ln.get("_g") != cur[-1].get("_g")
                    or abs(ln["glyph_h_pt"] - cur[-1]["glyph_h_pt"]) > 0.25 * max(ln["glyph_h_pt"], cur[-1]["glyph_h_pt"])):
            close()  # 서식(색·글자 크기)이 다른 줄은 다른 문장 (카드 번호·제목 등)
        if starts is not None and id(ln) in starts:
            close()  # 사람이 정한 문단 시작
        cur.append(ln)
        if starts is None and _SENTENCE_END.search(re.sub(r"<[^>]+>", "", ko)):
            close()
    close()
    return out

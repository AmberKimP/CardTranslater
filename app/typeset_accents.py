"""한글 넣기(8단계) 줄 자리 배치의 바탕: 색·묶음 나누기·번역 줄 나누기·외곽선·강조색·아이콘 크기.

    app/typeset_compose.py에서 옮겨 온 코드다. 바깥에서는 지금처럼 app.typeset_compose에서 불러도 되지만,
    테스트에서 값을 바꿔 시험할 때(monkeypatch)는 이 모듈(app.typeset_accents)을 바꿔야 여기 코드에 닿는다.
"""

from __future__ import annotations

import re

import numpy as np
import pymupdf

from app.erase_text import is_icon_line
from app.typeset_layout import parse_markup, strip_tags
from app.typeset import TextStyle


SLOT_MIN_RATIO = 0.7  # 줄 자리에 넣을 때 원문 글자 높이의 70%까지 줄인다
LAYOUT_ICON_SCALE = 1.3  # 줄 자리 배치에서 사전 기본 크기(1.1) 아이콘의 크기 (한글 글자 높이 대비)
_WORDY = re.compile(r"[가-힣A-Za-z]")  # 글자가 있는 줄 (기호·숫자·아이콘만 있는 줄은 크기를 정하지 않는다)


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb_to_hex(c) -> str:
    c = [int(round(float(v))) for v in c]
    return "#%02x%02x%02x" % tuple(max(0, min(255, v)) for v in c)


def _merge_cuts(dividers: list) -> list[float]:
    """구분선(좌우 두 토막일 수 있음)의 세로 가운데 목록."""
    cuts: list[float] = []
    for y in sorted((d[1] + d[3]) / 2 for d in dividers):
        if not cuts or y - cuts[-1] > 2.0:
            cuts.append(y)
    return cuts


GAP_CUT = 1.35  # 원문 줄 사이가 보통 줄 간격의 이 배보다 넓으면 그 사이를 묶음 경계로 볼 수 있다 (gap_cuts)


def gap_cuts(lines: list[dict]) -> list[float]:
    """원문 줄 사이가 유난히 넓은 곳(문단 사이·못 찾은 구분선 자리)의 세로 가운데 목록. 줄이 셋 이상일 때만."""
    ls = sorted(lines, key=lambda ln: ln["bbox_pt"][1])
    if len(ls) < 3:
        return []
    tops = [ln["bbox_pt"][1] for ln in ls]
    pitch = float(np.median(np.diff(tops)))
    if pitch <= 0:
        return []
    return [(ls[i]["bbox_pt"][3] + ls[i + 1]["bbox_pt"][1]) / 2
            for i in range(len(ls) - 1) if tops[i + 1] - tops[i] > GAP_CUT * pitch]


def layout_sections(layout: dict, rect, extra_cuts: list[float] | None = None) -> list[dict]:
    """원문 줄을 구분선으로 나눈 묶음: [{"lines": [...], "y0": 위, "y1": 아래}].
    extra_cuts: 구분선 말고 더 나눌 세로 자리 (gap_cuts)."""
    rect = pymupdf.Rect(rect)
    cuts = sorted(_merge_cuts(layout.get("dividers_pt") or []) + list(extra_cuts or []))
    bounds = [rect.y0] + cuts + [rect.y1]
    out = []
    for k in range(len(bounds) - 1):
        lines = [ln for ln in layout["lines"] if bounds[k] <= (ln["bbox_pt"][1] + ln["bbox_pt"][3]) / 2 < bounds[k + 1]]
        if lines:
            out.append({"lines": lines, "y0": bounds[k], "y1": bounds[k + 1]})
    return out


def assign_lines(ko_lines: list[str], counts: list[int]) -> list[list[str]]:
    """번역 줄을 묶음에 나눈다. 수가 같으면 그대로, 다르면 아래 묶음부터 원문 줄 수만큼 주고 남는 것은 맨 위 묶음에."""
    if sum(counts) == len(ko_lines):
        out, i = [], 0
        for c in counts:
            out.append(ko_lines[i:i + c])
            i += c
        return out
    out = [[] for _ in counts]
    end = len(ko_lines)
    for k in range(len(counts) - 1, 0, -1):
        take = max(0, min(counts[k], end - k))  # 위 묶음마다 적어도 한 줄은 남긴다
        out[k] = ko_lines[end - take:end]
        end -= take
    out[0] = ko_lines[:end]
    return out


STROKE_MAX_OF_GLYPH = 0.12  # 원문에서 잰 외곽선(한쪽 두께)의 상한: 원문 글자 높이 대비


def stroke_width_ratio(stroke_pt: float, glyph_h_pt: float | None, size_pt: float) -> float:
    """원문 외곽선 두께(pt, 글자 바깥쪽 한쪽)를 글자 크기 대비 값으로. 원문 글자 높이의 12%를 넘지 않게 한다.

    지우기 때 외곽선 두께는 글자 둘레에서 외곽선 색에 가까운 픽셀까지의 거리로 잰다. 외곽선 색이 배경과 비슷한
    옅은 테두리(그림 배경 위 밝은 빛 테두리)면 배경까지 외곽선으로 재어 글자 높이의 40%쯤으로 크게 나온다.
    그 두께로 그리면 작은 본문(4~5pt)에서 외곽선이 이웃 글자를 덮는다."""
    w = float(stroke_pt)
    if glyph_h_pt:
        w = min(w, STROKE_MAX_OF_GLYPH * float(glyph_h_pt))
    return w / max(size_pt, 1e-3)


def text_accents(ln: dict, icons: list[dict]) -> list[dict]:
    """줄의 ‘다른 색 낱말’ 중 글 속 아이콘 자리에서 잰 색(파란 구슬 아이콘의 파랑 등)을 뺀다.
    아이콘 색이 <c1>로 잡히면 빨간 강조 글자가 아이콘 색으로 그려진다. 색 구간 폭의 절반 넘게 같은 줄 아이콘
    상자 안에 있으면 아이콘 색으로 본다."""
    acc = ln.get("accents") or []
    if not acc or not icons:
        return list(acc)
    b = ln["bbox_pt"]
    boxes = [ic["bbox_pt"] for ic in icons
             if ic.get("bbox_pt") and min(b[3], ic["bbox_pt"][3]) - max(b[1], ic["bbox_pt"][1]) > 0]
    if not boxes:
        return list(acc)
    out = []
    for a in acc:
        xs = a.get("x_pt") or []
        total = sum(max(0.0, v - u) for u, v in xs)
        inside = sum(max(0.0, min(v, ib[2]) - max(u, ib[0])) for u, v in xs for ib in boxes)
        if total > 0 and inside >= 0.5 * total:
            continue
        out.append(a)
    return out


def _tagged_fractions(src_line: str) -> tuple[list[tuple[float, float]], list[tuple[float, float]]] | None:
    """원문 한 줄에서 색 태그(<cN>) 안·밖 글자가 줄 폭의 어디쯤인지 (0~1 구간 목록 두 개: 밖, 안).
    글자 폭은 어림한다 (전각 1, 반각 0.55, 공백 0.3, 아이콘 1.2). 색 태그가 없거나 짝이 깨졌으면 None."""
    from app.typeset_layout import to_atoms

    spans, errs = parse_markup(src_line or "")
    if errs or not any(sp.fmt.color_tag for sp in spans):
        return None
    if len({sp.fmt.color_tag for sp in spans if sp.fmt.color_tag}) > 1:
        return None  # 색 태그가 여러 가지면 어느 색이 어느 태그인지 위치만으로 가릴 수 없다 (그대로 둔다)
    atoms = to_atoms(spans)
    w = []
    for a in atoms:
        if a.kind == "icon":
            w.append(1.2)
        elif a.kind == "space":
            w.append(0.3)
        elif a.kind == "char":
            w.append(1.0 if ord(a.text) >= 0x2E80 else 0.55)
        else:
            w.append(0.0)
    total = sum(w) or 1.0
    plain: list[tuple[float, float]] = []
    tagged: list[tuple[float, float]] = []
    x = 0.0
    for a, wi in zip(atoms, w):
        if wi and a.kind in ("char", "icon"):
            (tagged if a.fmt.color_tag else plain).append((x / total, (x + wi) / total))
        x += wi
    return (plain, tagged) if plain and tagged else None


def swap_line_accents(lines: list[dict], src_lines: list[str] | None) -> list[dict]:
    """줄 기본색(가장 넓은 색)이 사실은 색 태그(<cN>) 쪽인 줄을 바로잡는다.

    지우기는 줄에서 가장 넓은 색을 줄 색, 나머지를 강조색(c1…)으로 잰다. 원문 ‘加える.<c1>(以降…)</c1>’처럼
    빨간 괄호 글이 태그 밖 글보다 길면 빨강이 줄 색이 되고 회색이 c1이 되어, 번역에서 태그 밖 ‘추가한다.’가 빨갛고
    <c1> 안이 회색으로 그려졌다 (5·12쪽). 원문 줄의 태그 위치와 강조색 위치를 견주어, 강조색이 태그 밖 글자 자리에
    더 많이 있으면 줄 색과 그 강조색을 맞바꾼다. src_lines: 줄마다 원문 (줄 수가 다르면 None → 그대로)."""
    if not src_lines or len(src_lines) != len(lines):
        return lines
    out = []
    for ln, src in zip(lines, src_lines):
        acc = ln.get("accents") or []
        fr = _tagged_fractions(src) if acc else None
        b = ln.get("bbox_pt")
        if not fr or not b or b[2] - b[0] <= 0:
            out.append(ln)
            continue
        plain, tagged = fr
        x0, w = b[0], b[2] - b[0]

        def cover(a, parts):
            return sum(max(0.0, min(v, x0 + q * w) - max(u, x0 + p * w)) for u, v in a.get("x_pt") or [] for p, q in parts)

        best = max(acc, key=lambda a: cover(a, plain) - cover(a, tagged))
        plain_w = sum((q - p) * w for p, q in plain)
        # 확실할 때만 바꾼다: 강조색이 태그 밖 글자 자리의 절반 이상을 덮고, 태그 안보다 두 배 넘게 덮을 때
        # (태그 없는 색 숫자·낱말이나 원문에 없는 ☆ 때문에 위치가 조금 어긋난 줄을 뒤집지 않게)
        if not (cover(best, plain) >= 0.5 * plain_w and cover(best, plain) > 2 * cover(best, tagged)):
            out.append(ln)
            continue
        others = [a for a in acc if a is not best]
        out.append({**ln, "color": best["color"],
                    "accents": [{"color": ln["color"], "x_pt": []}] + others})
    return out


def _chroma(color: str) -> int:
    r, g, b = _rgb(color)
    return max(r, g, b) - min(r, g, b)


def order_tag_accents(lines: list[dict], src_lines: list[str] | None) -> list[dict]:
    """색 태그(<cN>)가 한 가지인 원문 줄에서, 태그 안 글자 자리를 가장 많이 덮는 강조색을 맨 앞(c1)으로 옮긴다.

    지우기는 강조색을 줄 왼쪽부터 늘어놓는다. 지우기가 찾지 못한 글 속 아이콘(파란 원형 토큰 등)의 색이 태그 글보다
    왼쪽에 있으면 그 색이 c1이 되어 빨간 ‘(최대 14개)’가 파랗게 그려졌다 (text_accents는 찾은 아이콘 자리만 뺀다).
    태그 안을 비슷하게 덮는 색이 여럿이면(글자 가장자리의 섞인 색) 가장 짙은(채도 높은) 색을 고른다.
    태그 안보다 태그 밖을 더 덮는 색만 있으면 그대로 둔다. src_lines: 줄마다 원문 (줄 수가 다르면 None → 그대로)."""
    if not src_lines or len(src_lines) != len(lines):
        return lines
    out = []
    for ln, src in zip(lines, src_lines):
        acc = ln.get("accents") or []
        # swap_line_accents가 줄 색과 맞바꾼 줄(맨 앞 강조색에 자리가 없음)은 이미 태그 색을 맨 앞에 두었다
        fr = _tagged_fractions(src) if len(acc) > 1 and acc[0].get("x_pt") else None
        b = ln.get("bbox_pt")
        if not fr or not b or b[2] - b[0] <= 0:
            out.append(ln)
            continue
        plain, tagged = fr
        x0, w = b[0], b[2] - b[0]

        def cover(a, parts):
            return sum(max(0.0, min(v, x0 + q * w) - max(u, x0 + p * w)) for u, v in a.get("x_pt") or [] for p, q in parts)

        cand = [a for a in acc if cover(a, tagged) > cover(a, plain)]
        if not cand:
            out.append(ln)
            continue
        top = max(cover(a, tagged) for a in cand)
        best = max((a for a in cand if cover(a, tagged) >= 0.5 * top), key=lambda a: _chroma(a["color"]))
        if best is acc[0]:
            out.append(ln)
            continue
        out.append({**ln, "accents": [best] + [a for a in acc if a is not best]})
    return out


def _source_lines_for(lines: list[dict], source_text: str | None) -> list[str] | None:
    """원문 줄을 지우기가 잰 줄에 하나씩 맞춘 목록. 줄 수가 같으면 그대로, 아이콘만 있는 원문 줄을 빼야 같으면 뺀 것
    (원본 그대로 남긴 아이콘 줄 자리가 없을 때). 맞출 수 없으면 None."""
    src = [t for t in (source_text or "").split("\n") if t.strip()]
    if not src:
        return None
    if len(src) == len(lines):
        return src
    text_only = [t for t in src if not is_icon_line(strip_tags(t))]
    if len(text_only) == len(lines):
        return text_only
    return None


def _line_style(style_d: dict, base_dir, ln: dict, region_accents: list[str], pivot=None,
                icon_fit: dict | None = None, ink_names: frozenset = frozenset(), **kw) -> TextStyle:
    """원문 줄 모양(색·테두리·굵기·정렬·다른 색 낱말)을 따른 서식. 영역 서식에 직접 적은 값이 먼저다."""
    st = TextStyle.from_region_style(style_d, base_dir, ink_height_pt=ln["glyph_h_pt"], **kw)
    if pivot is not None:
        st.rotate, st.pivot = 180, pivot
    st.lead_icon_at = ln.get("_lead_icon_at") if pivot is None else None  # 뒤집은 칸은 좌표를 다시 맞추지 않으므로 안 씀
    if "color" not in style_d:
        st.color = ln["color"]
    mode = style_d.get("align") or ""  # 영역 설정: ''(자동) | left | center | right | original(원래 위치 그대로)
    if mode in ("", "original"):
        st.align = ln.get("align", "left") if mode == "" else "left"
    st.bold = bool(style_d.get("bold", ln.get("bold", False)))
    if ln.get("stroke_color") and not style_d.get("stroke_color") and ln.get("stroke_pt"):
        st.stroke_color = ln["stroke_color"]
        st.stroke_width = stroke_width_ratio(ln["stroke_pt"], ln.get("glyph_h_pt"), st.start_size())
    accents = [a["color"] for a in ln.get("accents") or []]
    accents += [c for c in region_accents if c not in accents]
    tags = {f"c{i + 1}": c for i, c in enumerate(accents)}
    st.tag_colors = {**tags, **(style_d.get("tag_colors") or {})}
    st.min_ratio = min(st.min_ratio, SLOT_MIN_RATIO)
    # 그림 카드의 글 속 아이콘은 보통 글자보다 크다: 사전의 기본 크기(1.1)를 그대로 둔 아이콘은 1.3으로
    st.icon_scale = max(st.icon_scale, LAYOUT_ICON_SCALE)
    st.icon_scales = {k: (LAYOUT_ICON_SCALE if abs(v - 1.1) < 1e-6 else v) for k, v in (st.icon_scales or {}).items()}
    if icon_fit:  # 지울 때 잰 원본 아이콘 크기(그 줄 글자 높이 대비)가 있으면 그 크기로
        st.icon_scales = {**st.icon_scales, **icon_fit}
        # 원본 잉크 상자로 잰 크기(ink_icon_names): 사전 그림도 둘레 여백을 잘라 잉크만 그 크기로 그린다
        st.ink_icons = frozenset(n for n in icon_fit if n in ink_names)
    return st


def measured_icon_scales(layout: dict) -> dict:
    """지우기 때 잰 글 속 아이콘 크기 {이름: 글자 높이 대비 배율} (같은 이름이 여럿이면 가운데 값)."""
    by: dict[str, list[float]] = {}
    for ic in layout.get("icons") or []:
        if ic.get("scale"):
            by.setdefault(ic["name"], []).append(float(ic["scale"]))
    return {k: float(np.median(v)) for k, v in by.items()}


BOX_ICON_SCALE_RANGE = (0.8, 4.5)  # 지우기가 크기를 남기지 않은 아이콘을 상자로 잴 때 믿을 범위 (글자 높이 대비).
# 지우기는 글자 높이의 3배까지만 크기로 남기지만(INLINE_ICON_SCALE_RANGE) 4.5배(그 1.5배)까지는 글 속 아이콘으로 지운다.


def box_icon_scales(layout: dict) -> dict:
    """지우기가 크기(scale)를 남기지 않은 글 속 아이콘의 크기를 그 상자 높이 ÷ 가장 가까운 줄 글자 높이로 잰 것
    {이름: 배율} (같은 이름이 여럿이면 가운데 값). 두 줄에 걸친 줄 앞 아이콘(SEV_07 2쪽 모자 쓴 사람, 글자 높이의
    3.5배)은 지우기가 크기를 남기지 않아 사전 기본 크기(1.3)로, 원본의 3분의 1 남짓으로 그려졌다."""
    lines = [ln for ln in layout.get("lines") or [] if ln.get("glyph_h_pt")]
    by: dict[str, list[float]] = {}
    for ic in layout.get("icons") or []:
        bx = ic.get("bbox_pt")
        if ic.get("scale") or not bx or not lines:
            continue
        cy = (bx[1] + bx[3]) / 2
        near = [ln for ln in lines
                if ln["bbox_pt"][1] - ln["glyph_h_pt"] <= cy <= ln["bbox_pt"][3] + ln["glyph_h_pt"]]
        if not near:
            continue
        ln = min(near, key=lambda l_: abs((l_["bbox_pt"][1] + l_["bbox_pt"][3]) / 2 - cy))
        v = (bx[3] - bx[1]) / ln["glyph_h_pt"]
        if BOX_ICON_SCALE_RANGE[0] <= v <= BOX_ICON_SCALE_RANGE[1]:
            by.setdefault(ic["name"], []).append(float(v))
    return {k: round(float(np.median(v)), 3) for k, v in by.items()}


def layout_icon_scales(layout: dict, text: str | None, dict_scales: dict | None = None) -> dict:
    """줄 자리 배치에 쓸 글 속 아이콘 크기: 지우기가 잰 크기, 못 잰 아이콘은 같은 칸의 잰 크기(가운데 값), 그리고
    지우기가 크기를 남기지 않았지만 상자가 있는 아이콘은 그 상자로 잰 크기 (box_icon_scales, 다른 아이콘 짐작보다 먼저).
    상자로 잰 큰 아이콘은 다른 아이콘의 짐작에 섞지 않는다 (줄 앞 큰 아이콘 하나가 글 속 작은 아이콘까지 키우지 않게)."""
    measured = measured_icon_scales(layout)
    fit = with_guessed_icon_scales(measured, text, dict_scales)
    fit.update({k: v for k, v in box_icon_scales(layout).items() if k not in measured})
    return fit


def ink_icon_names(layout: dict) -> frozenset:
    """크기를 원본 아이콘의 잉크 상자로 잰 아이콘 이름: 지우기가 잰 크기(또는 상자로 잰 크기)가 있고 그 이름의 상자가
    모두 잉크로 잡은 것(ink_box: 줄 배치·사람이 확정한 상자)일 때. 사전 그림 틀로 잡은 상자(둘레 여백 포함), ink_box를 적기 전
    지운 결과, 다른 아이콘 크기로 짐작한 아이콘은 넣지 않는다 (그런 아이콘의 잉크를 잰 크기로 키우면 원본보다 커진다)."""
    sized = set(measured_icon_scales(layout)) | set(box_icon_scales(layout))
    by: dict[str, list[dict]] = {}
    for ic in layout.get("icons") or []:
        by.setdefault(ic.get("name"), []).append(ic)
    return frozenset(n for n, ics in by.items() if n in sized and all(ic.get("ink_box") is True for ic in ics))


def with_guessed_icon_scales(icon_fit: dict, text: str | None, dict_scales: dict | None = None) -> dict:
    """지우기 때 크기를 재지 못한 글 속 아이콘은 같은 칸에서 잰 다른 아이콘 크기(가운데 값)를 쓴 사본.
    한 카드의 글 속 아이콘은 보통 크기가 같다: 재지 못한 아이콘(가로로 긴 세트 그림 등)만 사전 기본 크기(1.1→1.3)로
    그리면 원본보다 훨씬 작게 나온다. 사전에서 크기를 따로 정한 아이콘(기본 1.1이 아닌 것)은 그 크기를 따른다.
    잰 아이콘이 하나도 없으면 그대로."""
    if not icon_fit or not text or "[[" not in text:
        return dict(icon_fit or {})
    med = float(np.median(list(icon_fit.values())))
    out = dict(icon_fit)
    for nm in re.findall(r"\[\[([^\]]+)\]\]", text):
        if nm in out:
            continue
        ds = (dict_scales or {}).get(nm)
        if ds is not None and abs(float(ds) - 1.1) > 1e-6:
            continue
        out[nm] = med
    return out

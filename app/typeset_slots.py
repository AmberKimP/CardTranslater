"""한글 넣기(8단계) 그림 카드: 원문 줄 자리에 한 줄씩 넣기 (compose_layout_region)와 영역 전체에 줄여 넣기.

    app/typeset_compose.py에서 옮겨 온 코드다. 바깥에서는 지금처럼 app.typeset_compose에서 불러도 되지만,
    테스트에서 값을 바꿔 시험할 때(monkeypatch)는 이 모듈(app.typeset_slots)을 바꿔야 여기 코드에 닿는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pymupdf

from app.erase_text import _CJK, is_icon_line
from app.typeset_even import settle_bold
from app.typeset_layout import (STATUS_OVERFLOW, STATUS_TAG_MISMATCH, check_tags, close_tags_per_line, join_lines_at,
                                 min_size_rule, parse_markup, strip_tags, two_line_sentences)
from app.typeset import ROOT, TypesetResult, typeset_region
from app.typeset_accents import (_WORDY, _line_style, _rgb, _rgb_to_hex, _source_lines_for, assign_lines, gap_cuts,
                                 ink_icon_names, layout_icon_scales, layout_sections, order_tag_accents,
                                 swap_line_accents, text_accents)
from app.typeset_frames import frames_on_line, split_at_frames
from app.typeset_segments import (JUSTIFIED_FULL, LEAD_ICON, PIN_GAP, PIN_INDENT, _SENTENCE_END, block_center_shift,
                                  erased_clusters, kept_lead_icon, segment_layout, sentence_blocks, split_segments,
                                  text_left_edge, with_edge_icons)
from app.typeset_source import free_bottom, good_line_indices, source_icon_heights


STATUS_MISSING_LINE = "읽지 못한 줄 있음 (지운 줄이 원문보다 많음)"
STATUS_WHOLE_REGION = "줄 자리 대신 영역 전체"  # 원문 줄 자리에 다 들어가지 않아 영역 전체에 줄여 넣음
WHOLE_REGION_RATIOS = (0.7, 0.55, 0.45, 0.35, 0.25)  # 원문 글자 높이 대비: 다 들어갈 때까지 차례로 줄인다


def fit_whole_region(page: pymupdf.Page, rect, text: str, style_d: dict, layout: dict, base_dir: Path = ROOT,
                     source_text: str | None = None) -> dict | None:
    """원문 줄 자리(compose_layout_region)에 다 들어가지 않는 글: 원문 첫 줄 위부터 영역 아래까지 한 칸으로 보고,
    다 들어갈 때까지 글자를 줄여 넣는다 (넘친 글자를 버리지 않는다). 그래도 안 들어가면 None (줄 자리 배치를 쓴다).
    상태에 STATUS_WHOLE_REGION과(줄였으면) ‘글자 축소’를 남긴다."""
    rect = pymupdf.Rect(rect)
    lines = [ln for ln in layout.get("lines") or [] if ln["glyph_h_pt"] >= 2.5] or list(layout.get("lines") or [])
    if not lines or not (text or "").strip() or layout.get("dividers_pt"):
        return None  # 구분선 위아래가 다른 칸: 한 덩어리로 넣으면 선을 넘고 서식이 섞인다 (넘친 글자는 결과 보기에 알린다)
    lines = [{**ln, "accents": text_accents(ln, layout.get("icons") or [])} for ln in lines]
    src_of = _source_lines_for(lines, source_text)
    lines = order_tag_accents(swap_line_accents(lines, src_of), src_of)
    gh = float(np.median([ln["glyph_h_pt"] for ln in lines]))
    # 가장 많은 줄의 서식(색·굵기·테두리)으로: 맨 위 이름 줄(빨간 굵은 글자 등) 서식으로 본문까지 그리지 않게
    style_of = lambda ln: (ln.get("color"), bool(ln.get("bold")), ln.get("stroke_color"))  # noqa: E731
    counts: dict = {}
    for ln in lines:
        counts[style_of(ln)] = counts.get(style_of(ln), 0) + 1
    common = max(counts, key=counts.get)
    ln0 = {**next(ln for ln in lines if style_of(ln) == common), "glyph_h_pt": gh}
    aligns = [ln.get("align", "left") for ln in lines]
    ln0["align"] = max(set(aligns), key=aligns.count)
    pitch = None
    tops = sorted(ln["bbox_pt"][1] for ln in lines)
    if len(tops) > 1:
        pitch = float(np.median(np.diff(tops))) or None
    top = max(rect.y0, min(min(tops), rect.y1 - gh))
    boxes = [pymupdf.Rect(rect.x0, top, rect.x1, rect.y1), rect]  # 원문 첫 줄 위부터, 안 되면 영역 전체
    icon_fit = layout_icon_scales(layout, text, style_d.get("icon_scales"))
    st = _line_style(style_d, base_dir, ln0, [], None, icon_fit, ink_icon_names(layout), line_pitch_pt=pitch)
    mode = style_d.get("align") or ""
    if mode in ("left", "center", "right"):
        st.align = mode
    for box in boxes:
        last_min = None
        for ratio in WHOLE_REGION_RATIOS:
            st.min_ratio = ratio
            mn = min_size_rule(st.start_size(), ratio, st.floor_for_fit())
            if last_min is not None and abs(mn - last_min) < 1e-6:
                continue  # pt 하한에 막혀 같은 크기: 다시 해 볼 필요 없다
            last_min = mn
            anchor = top if box is boxes[0] else None
            trial = typeset_region(page, box, text, st, top_anchor=anchor, source_text=source_text, draw=False)
            if trial.overflow_text or STATUS_OVERFLOW in trial.status:
                continue
            start = st.start_size()
            res = typeset_region(page, box, text, st, top_anchor=anchor, source_text=source_text)
            d = res.to_dict()
            status = list(d["status"])
            if res.size and res.size < start - 1e-6 and "글자 축소" not in status:
                status.insert(0, "글자 축소")
            d["status"] = sorted(set(status) | {STATUS_WHOLE_REGION})
            d.update(layout="whole_region", sections=1, line_modes=["whole_region"], rotate=0,
                     warnings=[f"원문 줄 자리에 다 들어가지 않아 영역 전체에 넣음 (원문 글자 높이의 {res.size / start:.0%})"
                               if res.size and start else "원문 줄 자리에 다 들어가지 않아 영역 전체에 넣음"])
            return d
    return None


@dataclass
class _LayoutCtx:
    """compose_layout_region의 한 영역 배치에 함께 쓰는 값 (단계 함수들이 나눠 쓴다)."""
    page: pymupdf.Page
    rect: pymupdf.Rect
    style_d: dict
    base_dir: Path
    src_page: pymupdf.Page | None
    draw: bool
    pivot: tuple[float, float] | None
    icons: list
    icon_fit: dict
    ink_names: frozenset
    region_accents: list[str]
    slot_k: float
    left: float
    right: float
    text_left: float
    auto_mode: bool
    icon_lines_out: bool
    seg_cache: dict = field(default_factory=dict)
    frames: list = field(default_factory=list)  # 낱말을 감싼 네모 테두리 (카드에 남아 있다)
    frame_terms: list = field(default_factory=list)  # [[원문 낱말, 번역]]
    frame_shift: tuple[float, float] = (0.0, 0.0)  # 결과 보기에서 옮긴 글 위치: 테두리는 옮겨지지 않는다


def _layout_good_lines(layout: dict, source_text: str | None, turned: bool = False) -> list[dict] | None:
    """잡음 줄을 뺀 원문 줄 (색 강조·원문 줄·앞뒤 아이콘을 붙여서). 남는 줄이 없으면 None.
    turned: 거꾸로 인쇄된 영역. 쪽 맨 아래 줄이 원문의 첫 줄이라 그 차례로 원문과 맞춘다."""
    # 잡음 줄(테두리 조각 등 아주 낮은 줄)은 빼고, 남는 줄이 없으면 None (영역 전체 배치로)
    good = [layout["lines"][i] for i in good_line_indices(layout["lines"])]
    if not good:
        return None
    # 아이콘 자리에서 잰 색은 <cN> 색이 아니다 (돌리기 전 페이지 좌표에서 아이콘 상자와 견준다)
    good = [{**ln, "accents": text_accents(ln, layout.get("icons") or [])} for ln in good]
    # 굵기를 다시 고른다: 지운 뒤에 고친 판단(획 두께로 굵은 줄 가리기)을 다시 지우지 않은 카드에도 쓴다
    settle_bold(good)
    if turned:
        good.sort(key=lambda ln: -ln["bbox_pt"][3])
    src_of = _source_lines_for(good, source_text)
    good = order_tag_accents(swap_line_accents(good, src_of), src_of)
    if src_of:  # 줄마다 원문 (문장 묶음의 왼쪽 시작점을 잴 때 괄호로 시작하는 줄을 가린다)
        good = [{**ln, "_src": s} for ln, s in zip(good, src_of)]
    # 지운 줄 앞·뒤 아이콘은 그 줄의 일부: 줄 상자를 아이콘까지 넓힌다 (한글 줄 앞 아이콘을 원래 아이콘 자리에 그린다)
    return with_tall_lead_icons(with_edge_icons(good, layout.get("icons") or []), layout.get("icons") or [], good)


TALL_ICON_LINES = 1.5  # 줄 앞 아이콘 상자가 그 줄 글자 높이의 이 배보다 크면 두 줄에 걸친 아이콘으로 본다


def with_tall_lead_icons(lines: list[dict], icons: list[dict], orig: list[dict] | None = None) -> list[dict]:
    """두 줄에 걸친 큰 줄 앞 아이콘(영문 카드의 모자 쓴 사람: 첫 줄 위에서 둘째 줄 아래까지)의 원래 높이(가운데 y)를
    그 아이콘으로 시작하는 원문 줄에 ‘_lead_icon_at’(이름, 왼쪽 x, 가운데 y)로 붙인 사본. 한글 줄 앞 아이콘은 줄 가운데에 그리므로
    그대로 두면 원본보다 위로 올라간다. 원문 줄(_src)이 없으면 아이콘과 겹치는 가장 위 줄.
    orig: with_edge_icons 전 줄. 주면 이 아이콘 가운데에 가까워 다른 줄(보통 둘째 줄)을 아이콘까지 넓혔던 것을 되돌리고
    아이콘으로 시작하는 줄을 넓힌다 (둘째 줄이 아이콘 자리에서 시작하면 내린 아이콘이 둘째 줄 첫 글자를 덮는다)."""
    if not icons:
        return lines
    out = list(lines)
    for ic in icons:
        bx = ic.get("bbox_pt")
        if not bx:
            continue
        over = [k for k, ln in enumerate(out)
                if ln["bbox_pt"][1] < bx[3] and bx[1] < ln["bbox_pt"][3]
                and bx[0] <= ln["bbox_pt"][0] + 1.5 * ln["glyph_h_pt"]]
        if not over:
            continue
        tok = f"[[{ic.get('name')}]]"
        lead = [k for k in over if (m_ := LEAD_ICON.match(out[k].get("_src") or "")) and tok in m_.group(0)]
        k = (lead or ([] if any(out[j].get("_src") for j in over) else over[:1]) or [None])[0]
        if k is None or bx[3] - bx[1] <= TALL_ICON_LINES * out[k]["glyph_h_pt"]:
            continue
        if orig is not None and len(orig) == len(out):
            for j in over:
                if j != k and out[j].get("_lead_icon") and out[j]["bbox_pt"][0] == float(bx[0]) != orig[j]["bbox_pt"][0]:
                    out[j] = {**out[j], "bbox_pt": [orig[j]["bbox_pt"][0], *out[j]["bbox_pt"][1:]]}
                    out[j].pop("_lead_icon", None)
                    if out[k]["bbox_pt"][0] > bx[0]:
                        out[k] = {**out[k], "bbox_pt": [float(bx[0]), *out[k]["bbox_pt"][1:]], "_lead_icon": True}
        out[k] = {**out[k], "_lead_icon_at": (ic.get("name"), float(bx[0]), (bx[1] + bx[3]) / 2)}
    return out


def _flip_layout(layout: dict, rect: pymupdf.Rect) -> tuple[dict, tuple[float, float]]:
    """거꾸로 인쇄된 영역: 줄 모양을 ‘돌린 틀’ 좌표로 옮긴 layout과 돌릴 중심 (typeset의 rotate·pivot)."""
    pivot = ((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
    sx, sy = rect.x0 + rect.x1, rect.y0 + rect.y1

    def flip(b):
        return [sx - b[2], sy - b[3], sx - b[0], sy - b[1]]

    flipped = []
    for ln in layout["lines"]:
        f = {**ln, "bbox_pt": flip(ln["bbox_pt"]),
             **({"cy_pt": sy - ln["cy_pt"]} if ln.get("cy_pt") is not None else {}),
             "align": {"left": "right", "right": "left"}.get(ln.get("align", "left"), ln.get("align", "left")),
             "accents": [{**a, "x_pt": sorted([[sx - v, sx - u] for u, v in a.get("x_pt", [])])}
                         for a in ln.get("accents") or []]}
        flipped.append(f)
    flipped.sort(key=lambda ln: ln["bbox_pt"][1])
    return {**layout, "lines": flipped, "dividers_pt": [flip(d) for d in layout.get("dividers_pt") or []],
            "others_pt": [flip(o) for o in layout.get("others_pt") or []]}, pivot


def _prepare_text(text: str, source_text: str | None) -> tuple[list, str]:
    """(서식 태그 오류, 넣을 글). 짝이 깨진 칸은 태그를 빼고, 줄을 걸친 태그는 줄마다 닫고 다시 연다."""
    # 서식 태그는 칸 전체로 검사한다 (줄마다 나눠 넣으므로 줄 단위로는 원문과 비교할 수 없다, PRD 5.7)
    tag_errors = check_tags(text or "", source_text)
    if parse_markup(text or "")[1]:
        text = strip_tags(text or "")  # 짝이 깨진 칸: 태그를 무시하고 기본 서식으로
    else:
        text = close_tags_per_line(text or "")  # 줄바꿈을 걸친 <b>…</b>: 줄마다 닫고 다시 열어 짝을 맞춘다
    return tag_errors, text


def _icon_only_kept(ko_lines: list[str], lines_all: list[dict], source_text: str | None) -> bool:
    """번역의 아이콘만 있는 줄이 원문의 아이콘만 있는 줄(지우기가 지우지 않고 원본 그대로 둔다)과 같은 아이콘들이고,
    원문에서 그 줄을 뺀 글 줄 수가 지우기가 잰 줄 자리 수와 같다 (그 줄은 줄 자리가 없다). 번역이 줄 수를 바꿨어도
    그 아이콘 줄은 이미 쪽에 그대로 있으니 다시 그리지 않는다 (영문 카드 1쪽: 큰 인물·주먹 그림 아래에 작게 한 번 더 그렸다)."""
    from collections import Counter

    src = [t for t in (source_text or "").split("\n") if t.strip()]
    src_icon = [t for t in src if is_icon_line(strip_tags(t))]
    ko_icon = [t for t in ko_lines if is_icon_line(strip_tags(t))]
    if not src_icon or not ko_icon or len(src) - len(src_icon) != sum(1 for ln in lines_all if not ln.get("keep")):
        return False

    def names(lines):
        return Counter(n for t in lines for n in re.findall(r"\[\[([^\]]+)\]\]", t))

    return bool(names(ko_icon)) and names(ko_icon) == names(src_icon)


def _drop_icon_lines(ko_lines: list[str], lines_all: list[dict], para_starts: set[int] | None,
                     source_text: str | None = None):
    """아이콘만 있는 줄(큰 칼 두 개 등)은 원본 그대로 남겼다: 글 줄 수가 남은 줄 자리와 맞거나, 원문의 아이콘만 있는
    줄과 같은 아이콘이고 그 줄에 줄 자리가 없으면(_icon_only_kept) 그 줄들은 빼고 넣는다.
    빼면 (번역 줄, 원문 줄, 문단 시작) 새 값, 아니면 None."""
    ko_text = [t for t in ko_lines if not is_icon_line(strip_tags(t))]
    if len(ko_text) < len(ko_lines) and (len(ko_text) == sum(1 for ln in lines_all if not ln.get("keep"))
                                         or _icon_only_kept(ko_lines, lines_all, source_text)):
        if para_starts is not None:  # 뺀 아이콘 줄에서 시작하던 문단은 다음 글 줄에서
            kept_idx = [i for i, t in enumerate(ko_lines) if not is_icon_line(strip_tags(t))]
            para_starts = {j for j, i in enumerate(kept_idx)
                           if i in para_starts or (j and any(p in para_starts for p in range(kept_idx[j - 1] + 1, i)))}
        return ko_text, [ln for ln in lines_all if not ln.get("keep")], para_starts
    return None


def _region_accents(lines_all: list[dict]) -> list[str]:
    """영역 줄들에서 잰 강조색 (처음 나온 차례대로)."""
    region_accents: list[str] = []
    for ln in lines_all:
        for a in ln.get("accents") or []:
            if a["color"] not in region_accents:
                region_accents.append(a["color"])
    return region_accents


def _group_style_lines(lines_all: list[dict], secs: list[dict]) -> list[dict]:
    """같은 서식 줄(색이 가깝고 글자 높이가 비슷)은 한 묶음: 색은 하나로, 크기는 가장 작게 맞은 줄에 맞춘다.
    줄마다 묶음 색·글자 높이와 묶음 번호(_g)를 넣은 새 줄 목록."""
    sec_of = {id(ln): k for k, sec in enumerate(secs) for ln in sec["lines"]}
    groups: list[list[dict]] = []
    for ln in lines_all:
        c = np.array(_rgb(ln["color"]))
        for g in groups:
            g0 = g[0]
            gh_med = float(np.median([x["glyph_h_pt"] for x in g]))
            if (sec_of.get(id(g0)) == sec_of.get(id(ln))
                    and np.abs(np.array(_rgb(g0["color"])) - c).max() < 70
                    and bool(g0.get("stroke_color")) == bool(ln.get("stroke_color"))
                    and abs(ln["glyph_h_pt"] - gh_med) <= 0.25 * max(ln["glyph_h_pt"], gh_med)):
                g.append(ln)
                break
        else:
            groups.append([ln])
    gid = {}
    for k, g in enumerate(groups):
        col = _rgb_to_hex(np.median([_rgb(x["color"]) for x in g], axis=0))
        gh = float(np.median([x["glyph_h_pt"] for x in g]))
        for x in g:
            gid[id(x)] = (k, col, gh)
    return [{**ln, "color": gid[id(ln)][1], "glyph_h_pt": gid[id(ln)][2], "_g": gid[id(ln)][0]} for ln in lines_all]


def whole_line_tags(line: str) -> frozenset:
    """줄의 보이는 글자 전체를 감싼 서식 태그 (예: ‘<b>…<i>…</i>…</b>’ → {"b"}). 태그가 깨졌거나 없으면 빈 집합.
    아이콘·공백은 보지 않는다. 글꼴 태그(fN)는 서식이 아니라 빼고 본다."""
    spans, errs = parse_markup(line or "")
    if errs:
        return frozenset()
    vis = [sp.fmt for sp in spans if re.sub(r"\[\[[^\]]*\]\]|\s", "", sp.text)]
    if not vis:
        return frozenset()
    tags = set()
    if all(f.bold for f in vis):
        tags.add("b")
    if all(f.italic for f in vis):
        tags.add("i")
    if vis[0].color_tag and all(f.color_tag == vis[0].color_tag for f in vis):
        tags.add(vis[0].color_tag)
    return frozenset(tags)


SPLIT_MAX_CELLS = 200_000  # 번역 줄 나누기 DP의 칸 수(묶음 × 줄 × 줄) 상한 (넘으면 예전 규칙 assign_lines)


def _tag_want(sec: dict):
    """묶음 원문 줄(_src) 중 줄 전체 서식이 있는 줄의 수 {서식: 줄 수}."""
    from collections import Counter

    return Counter(t for ln in sec["lines"] for t in [whole_line_tags(ln.get("_src") or "")] if t)


def _ends_sentence(line: str) -> bool:
    return bool(_SENTENCE_END.search(re.sub(r"<[^>]+>", "", line)))


def _src_ends_sentence(sec: dict) -> bool:
    """묶음 마지막 원문 줄(_src)이 문장 끝인가. 제목처럼 문장 부호 없이 끝나는 묶음(‘Night Phase’)은 번역 줄도
    문장 끝일 필요가 없다 (그렇지 않으면 아래 본문 문장을 제목 묶음으로 끌어올린다)."""
    lines = sec.get("lines") or []
    return bool(lines) and _ends_sentence(lines[-1].get("_src") or "")


def _split_score(parts: list[list[str]], secs: list[dict]) -> tuple[int, int, int]:
    """번역 줄 나눔 하나의 어긋남 (작을수록 좋다, 튜플 차례로 견준다): (줄 전체 서식 수 어긋남, 문장 끝이 아닌 묶음
    경계 수, 줄 수 차이). 줄 전체 서식: 묶음 안 원문 줄(_src) 중 줄 전체가 <b> 등으로 감싸인 줄의 수와 번역 줄의 그 수
    (머리 줄 ‘<b>The Master Plan does not advance if...</b>’가 구분선 위 묶음에 있으면 번역의 굵은 머리 줄도 그 묶음으로).
    문장 끝 경계는 원문 묶음이 문장 끝으로 끝날 때만 센다 (_src_ends_sentence)."""
    from collections import Counter

    sig = 0
    for p_, sec in zip(parts, secs):
        want = _tag_want(sec)
        got = Counter(t for k in p_ for t in [whole_line_tags(k)] if t)
        sig += sum(((want - got) + (got - want)).values())
    ends = sum(1 for p_, sec in zip(parts[:-1], secs) if p_ and _src_ends_sentence(sec) and not _ends_sentence(p_[-1]))
    dev = sum(abs(len(p_) - len(sec["lines"])) for p_, sec in zip(parts, secs))
    return sig, ends, dev


def split_by_source(ko_lines: list[str], secs: list[dict], prefer=None) -> tuple[list[list[str]], tuple] | None:
    """번역 줄을 묶음마다 이어진 덩어리로 나누는 가장 잘 맞는 방법과 그 어긋남 (_split_score). 묶음마다 적어도 한 줄.
    어긋남(튜플 차례)이 같으면 예전 규칙(assign_lines: 아래 묶음부터 원문 줄 수만큼)에 가까운 것. 나눌 수 없으면 None.
    prefer: 어긋남이 같을 때 예전 규칙 대신 쓸 값 (묶음 번호, 시작, 끝) -> 튜플 (작을수록 좋다).
    어긋남은 묶음마다 더한 값이라 나눌 자리를 앞에서부터 고르는 DP로 찾는다 (줄 전체 서식은 줄마다 한 번만 읽고
    서식별 누적 수로 센다): 모든 나눔을 견주면 22줄·5묶음에 2초 남짓 걸렸다."""
    n, k = len(ko_lines), len(secs)
    if k == 0 or n < k or k * n * n > SPLIT_MAX_CELLS:
        return None
    base_len = [len(p_) for p_ in assign_lines(ko_lines, [len(s_["lines"]) for s_ in secs])]
    tags = [whole_line_tags(t) for t in ko_lines]
    wants = [_tag_want(sec) for sec in secs]
    kinds = sorted({t for t in tags if t} | {t for w in wants for t in w}, key=sorted)
    pre = {t: [0] * (n + 1) for t in kinds}  # pre[t][i]: ko_lines[:i] 중 줄 전체 서식이 t인 줄 수
    for t in kinds:
        for i, x in enumerate(tags):
            pre[t][i + 1] = pre[t][i] + (x == t)
    ends_ok = [_ends_sentence(t) for t in ko_lines]
    src_end = [_src_ends_sentence(s_) for s_ in secs]

    def cost(j: int, a: int, b: int) -> tuple:
        sig = sum(abs(wants[j].get(t, 0) - (pre[t][b] - pre[t][a])) for t in kinds)
        end = 0 if j == k - 1 or not src_end[j] or ends_ok[b - 1] else 1
        tie = prefer(j, a, b) if prefer is not None else (abs((b - a) - base_len[j]),)
        return (sig, end, abs((b - a) - len(secs[j]["lines"])), *tie)

    # best[j][b]: 묶음 0..j에 ko_lines[:b]를 나눈 가장 작은 (어긋남 합, 앞 묶음 끝 b0)
    inf = None
    best: list[list] = [[inf] * (n + 1) for _ in range(k)]
    for b in range(1, n - k + 2):
        best[0][b] = (cost(0, 0, b), 0)
    for j in range(1, k):
        for b in range(j + 1, n - (k - 1 - j) + 1):
            cand = None
            for a in range(j, b):
                if best[j - 1][a] is None:
                    continue
                c = tuple(x + y for x, y in zip(best[j - 1][a][0], cost(j, a, b)))
                if cand is None or c < cand[0]:
                    cand = (c, a)
            best[j][b] = cand
    if best[k - 1][n] is None:
        return None
    bounds = [n]
    for j in range(k - 1, 0, -1):
        bounds.append(best[j][bounds[-1]][1])
    bounds.append(0)
    bounds.reverse()
    parts = [ko_lines[bounds[j]:bounds[j + 1]] for j in range(k)]
    return parts, best[k - 1][n][0][:3]


def _sections_and_parts(layout: dict, rect, ko_lines: list[str], lines_all: list[dict]):
    """(묶음, 묶음마다 번역 줄)."""
    secs = layout_sections(layout, rect)
    parts = assign_lines(ko_lines, [len(s["lines"]) for s in secs])
    if len(ko_lines) == sum(len(s_["lines"]) for s_ in secs):
        # 줄 수가 같으면 차례대로. 다만 줄 전체 서식(굵은 머리 줄 등)이 다른 묶음으로 갔으면 원문에 맞춰 다시 나눈다
        # (다른 나눔이 서식을 모두 맞추고, 문장 중간에서 나누는 자리가 더 늘지 않을 때만: 번역이 줄 전체 서식을 원문과
        #  다르게 달았을 때 서식 수만 보고 줄을 옮기면 구분선 위 줄이 아래로 내려가고 두 묶음이 문단 배치로 바뀐다)
        cur = _split_score(parts, secs)
        if len(secs) > 1 and cur[0]:
            alt = split_by_source(ko_lines, secs)
            if alt is not None and alt[1][0] == 0 and alt[1][1] <= cur[1]:
                parts = alt[0]
        return secs, parts
    # 번역 줄 수가 원문과 다르면 묶음 안에서 줄바꿈해 넣는다. 원문 줄 사이가 유난히 넓은 곳(못 찾은 구분선·문단
    # 사이)도 묶음 경계로 나눠 본다 (결과 보기에서 줄 수를 바꿔 고친 8쪽이 구분선 위아래를 한 문단으로 이어 넣어 아래
    # 줄들이 원래 자리를 벗어났다). 번역 줄은 아래 묶음부터 원문 줄 수만큼 주지 않고, 원문 줄 전체 서식(굵은 머리
    # 줄)·묶음 앞 문장 끝·줄 수가 가장 잘 맞게 나눈다: 영문 카드 1쪽은 번역이 한 줄 짧아 구분선 위 굵은 머리 줄이
    # 구분선 아래 묶음 첫 줄 자리로 내려가고 아래 문단이 위 문단과 섞여 보였다
    cands = [secs]
    secs2 = layout_sections(layout, rect, gap_cuts(lines_all))
    if len(secs2) > len(secs):
        cands.insert(0, secs2)  # 어긋남이 같으면 더 잘게 나눈 쪽 (예전에도 문장 끝이 맞으면 그쪽을 썼다)
    def all_end(ps):
        return all(ps) and all(_ends_sentence(p_[-1]) for p_ in ps[:-1])

    best = None
    for c in cands:
        alt = split_by_source(ko_lines, c)
        if alt is None or (c is secs2 and not all_end(alt[0])):
            continue  # 줄 사이로 더 나눈 묶음은 나눈 자리 앞 번역 줄이 모두 문장 끝일 때만 (예전 규칙 그대로)
        if best is None or tuple(alt[1]) < best[0]:  # (서식 어긋남, 문장 중간 경계, 줄 수 차이) 차례로
            best = (tuple(alt[1]), c, alt[0])
    if best is not None:
        secs, parts = best[1], best[2]
    elif len(cands) > 1:  # 줄이 너무 많아 나눔을 못 찾았으면 예전 규칙: 더 나눈 묶음은 모두 문장 끝일 때만
        parts2 = assign_lines(ko_lines, [len(s_["lines"]) for s_ in secs2])
        if all_end(parts2):
            secs, parts = secs2, parts2
    return secs, parts


def _same_look(a: dict, b: dict) -> bool:
    """두 원문 줄의 글씨가 같아 보이나 (색이 가깝고 테두리 유무가 같다. 색 기준은 _group_style_lines와 같다).
    굵기는 보지 않는다: 줄마다 잰 굵기는 아이콘이 섞인 본문에서 흔들려, 굵기로 나누면 본문 가운데 줄만 굵어졌다."""
    return (bool(a.get("stroke_color")) == bool(b.get("stroke_color"))
            and max(abs(u - v) for u, v in zip(_rgb(a["color"]), _rgb(b["color"]))) < 70)


def _look_runs(sec: dict) -> list[dict]:
    """묶음을 글씨가 바뀌는 자리(색 띠 위 머리 줄과 본문 등)에서 나눈 묶음들. 나눌 것이 없거나 위아래로 또렷이
    나뉘지 않으면 [sec]."""
    lines = sec["lines"]
    if any(ln.get("keep") for ln in lines):
        return [sec]
    runs: list[list[dict]] = []
    for ln in lines:
        if runs and _same_look(runs[-1][0], ln):
            runs[-1].append(ln)
        else:
            runs.append([ln])
    cuts = []
    for up, down in zip(runs, runs[1:]):
        y_up, y_down = max(ln["bbox_pt"][3] for ln in up), min(ln["bbox_pt"][1] for ln in down)
        if y_down <= max((ln["bbox_pt"][1] + ln["bbox_pt"][3]) / 2 for ln in up):
            return [sec]  # 옆에 나란한 줄
        cuts.append((y_up + y_down) / 2)
    ys = [sec["y0"], *cuts, sec["y1"]]
    return [{"lines": r, "y0": ys[k], "y1": ys[k + 1]} for k, r in enumerate(runs)]


CUT_OFF_MAX = 0.8  # 나눈 자리까지의 글 길이 몫이 원문과 이만큼(이웃 묶음 중 짧은 쪽 대비) 어긋나면 줄을 잘못 맞춘 것
CUT_OFF_CHARS = 3  # 다만 이 글자 수보다 적게 어긋난 것은 괜찮다 (두세 글자 머리 줄은 번역 길이가 조금만 달라도 몫이 크게 바뀐다)


def _cuts_match(runs: list[dict], kos: list[list[str]], want: list[float], size: list[int],
                marks: set[int]) -> bool:
    """번역 줄이 원문 글씨 묶음에 제대로 맞았나. 글씨가 다른 두 줄을 사람이 한 줄로 이으면 뒤 줄들이 한 칸씩 밀려 본문이
    강조 줄의 서식을 받는다: 나눈 자리마다 앞쪽 글 길이의 몫을 원문과 견준다. marks: 사람이 [====]로 정한 줄 (두 배까지
    봐준다. 문단 나눔이 글씨가 바뀌는 자리와 다를 수 있어 그대로 믿지는 않는다)."""
    w_all, n_all = max(sum(want), 1e-6), max(sum(size), 1)
    at = 0
    for j in range(len(runs) - 1):
        at += len(kos[j])
        off = abs(sum(size[:at]) / n_all - sum(want[:j + 1]) / w_all)
        ratio = CUT_OFF_MAX * (2 if at in marks else 1)
        if off >= max(ratio * min(want[j], want[j + 1]) / w_all, CUT_OFF_CHARS / n_all):
            return False
    return True


def _run_fits(ctx: _LayoutCtx, run: dict, kos: list[str], lines_all: list[dict], starts: set[int] | None) -> bool:
    """묶음 자리에 번역 줄이 넘치지 않고 들어가나 (그리지 않고 본다)."""
    if len(kos) != len(run["lines"]):
        r, st, top = _paragraph(ctx, run["lines"], run)
        return not typeset_region(ctx.page, r, "\n".join(kos), st, top_anchor=top, draw=False).overflow_text
    slots: list[dict] = []
    _section_line_slots(ctx, run["lines"], kos, lines_all, starts, slots, [])
    return not any(typeset_region(ctx.page, s["r"], s["ko"], s["st"], top_anchor=s["top"], draw=False).overflow_text
                   for s in slots)


def _split_by_look(ctx: _LayoutCtx, secs: list[dict], parts: list[list[str]], para_starts: set[int] | None,
                   lines_all: list[dict]):
    """번역 줄 수가 원문과 다른 묶음을 원문 글씨가 바뀌는 자리에서 더 나눈 (묶음, 묶음마다 번역 줄).
    한 칸으로 넣으면 서식이 하나뿐이라, 결과 보기에서 본문 두 줄을 이으면 본문까지 붉은 띠 위 머리 줄의 서식으로 바뀌었다.
    번역 줄은 줄 수 차이가 가장 작게, 같으면 사람이 정한 문단 시작(para_starts)·원문 줄 길이의 몫에 맞게 나눈다.
    나눈 자리에 글이 다 들어가지 않거나 줄이 밀려 맞은 것 같으면(_cuts_match) 나누지 않는다."""
    out_s, out_p, off = [], [], 0
    for sec, kos in zip(secs, parts):
        base, off = off, off + len(kos)
        runs = _look_runs(sec) if kos and len(kos) != len(sec["lines"]) else [sec]
        alt = None
        if len(runs) > 1:
            want = [sum((ln["bbox_pt"][2] - ln["bbox_pt"][0]) / ln["glyph_h_pt"] for ln in r["lines"]) for r in runs]
            size = [len(re.sub(r"\s", "", strip_tags(re.sub(r"\[\[[^\]]*\]\]", "□", t)))) for t in kos]
            w_all, n_all = max(sum(want), 1e-6), max(sum(size), 1)

            def prefer(j, a, b):
                mark = int(bool(j) and para_starts is not None and base + a not in para_starts)
                return mark, abs(sum(size[a:b]) / n_all - want[j] / w_all)

            alt = split_by_source(kos, runs, prefer)
        if alt is not None and not _cuts_match(runs, alt[0], want, size, {i - base for i in para_starts or ()}):
            alt = None
        if alt is not None:
            at = base
            for r_, k_ in zip(runs, alt[0]):
                starts = (None if para_starts is None
                          else {id(ln) for j, ln in enumerate(r_["lines"]) if at + j in para_starts})
                if not _run_fits(ctx, r_, k_, lines_all, starts):
                    alt = None
                    break
                at += len(k_)
        out_s += runs if alt is not None else [sec]
        out_p += alt[0] if alt is not None else [kos]
    return out_s, out_p


def _seg_plan(ctx: _LayoutCtx, ln: dict, ko: str):
    """그림 아래 짧은 이름 줄이면 조각마다 넣을 자리 (segment_layout), 아니면 None.
    자동 정렬·돌리지 않은 영역에서 원본 쪽(src_page)이 있고 원문 줄이 맞춰졌을 때만 본다."""
    if ((ctx.style_d.get("align") or "") or ctx.pivot is not None or ctx.src_page is None or ln.get("keep")
            or not split_segments(ln.get("_src")) or not split_segments(ko)):
        return None
    key = (id(ln), ko)
    if key not in ctx.seg_cache:
        cl = erased_clusters(ctx.page, ctx.src_page, ln["bbox_pt"], ln["glyph_h_pt"])
        ctx.seg_cache[key] = segment_layout(ln["_src"], ko, cl, ln["glyph_h_pt"], ctx.rect.x0, ctx.rect.x1)
    return ctx.seg_cache[key]


def paragraph_align(src: list[dict]) -> str:
    """묶음 전체를 한 글 칸으로 넣을 때의 정렬. 줄이 둘 이상이면 원문 줄의 왼쪽 끝·오른쪽 끝·가운데 중 가장 고르게
    맞은 쪽 (지우기가 줄마다 본 정렬과 left 가운데서만, sentence_blocks와 같은 규칙). 줄마다 본 정렬의 다수결은
    가운데 정렬 문단에서 짧은 줄만 center, 긴 줄은 left로 보여 표가 갈리고, 같은 표면 set 순서(실행마다 다름)로
    정해졌다 (영문 카드 1쪽 구분선 아래 문단: center 2·left 2). 고르게 맞은 쪽이 같으면 다수결, 그래도 같으면 left."""
    aligns = [ln.get("align", "left") for ln in src]
    if src and all(ln.get("center_sure") for ln in src):
        return "center"  # 같은 파일의 다른 카드들과 견줘 안 가운데 맞춤 (typeset_even)
    order = ("left", "center", "right")
    vote = sorted(set(aligns), key=lambda a: (-aligns.count(a), order.index(a) if a in order else 9))[0]
    if len(src) < 2:
        return vote
    x0s = [ln["bbox_pt"][0] for ln in src]
    x1s = [ln["bbox_pt"][2] for ln in src]
    cxs = [(a + b) / 2 for a, b in zip(x0s, x1s)]
    spread = {"left": max(x0s) - min(x0s), "right": max(x1s) - min(x1s), "center": max(cxs) - min(cxs)}
    allowed = {"left"} | set(aligns)
    spread = {k: v for k, v in spread.items() if k in allowed}
    gh = float(np.median([ln["glyph_h_pt"] for ln in src]))
    wmax = max(x1s) - min(x0s)
    if (all(b - a >= JUSTIFIED_FULL * wmax for a, b in zip(x0s, x1s))
            and min(max(x0s) - min(x0s), max(x1s) - min(x1s)) <= gh):
        return "left"  # 모든 줄이 칸을 꽉 채운 양쪽 맞춤: 정렬을 알 수 없어 왼쪽 (sentence_blocks와 같다)
    best = min(spread.values())
    ties = [k for k, v in spread.items() if v - best <= 0.1 * gh]
    if len(ties) == 1:
        return ties[0]
    return vote if vote in ties else sorted(ties, key=order.index)[0]


def _paragraph(ctx: _LayoutCtx, src: list[dict], sec: dict):
    """묶음 전체를 한 글 칸으로: (사각형, 서식, 첫 줄 위)."""
    rect = ctx.rect
    # 서식은 가장 많은 줄의 것 (같으면 위쪽 줄): 맨 위 머리 줄 서식으로 본문까지 그리지 않게
    ln0 = dict(max(src, key=lambda a: sum(_same_look(a, b) and bool(a.get("bold")) == bool(b.get("bold"))
                                          for b in src if not b.get("keep"))))
    ln0.pop("_lead_icon_at", None)
    if src[0].get("_lead_icon_at"):  # 줄 앞 큰 아이콘은 첫 줄의 것
        ln0["_lead_icon_at"] = src[0]["_lead_icon_at"]
    ln0["glyph_h_pt"] = float(np.median([ln["glyph_h_pt"] for ln in src]))
    ln0["align"] = paragraph_align(src)
    pitch = (float(np.median([src[i + 1]["bbox_pt"][1] - src[i]["bbox_pt"][1] for i in range(len(src) - 1)]))
             if len(src) > 1 else None)
    st = _line_style(ctx.style_d, ctx.base_dir, ln0, ctx.region_accents, ctx.pivot, ctx.icon_fit, ctx.ink_names,
                     line_pitch_pt=pitch)
    gh = ln0["glyph_h_pt"]
    top = (src[0]["bbox_pt"][1] + src[0]["bbox_pt"][3]) / 2 - gh / 2
    bottom = sec["y1"] - (0.3 * gh if sec["y1"] < rect.y1 else 0)
    if (ctx.style_d.get("align") or "") == "center":
        st.align = "center"
        r = pymupdf.Rect(rect.x0, top, rect.x1, max(bottom, top + ctx.slot_k * gh))
    else:
        # 왼쪽 시작점: 가장 왼쪽 줄이 아니라 줄 시작점들이 모인 자리 (줄 상자에 왼쪽 그림 조각이 붙은 줄 하나가
        # 글 전체를 왼쪽으로 끌지 않게: 결과 보기에서 줄 수를 바꿔 고친 8쪽이 카드 왼쪽 아이콘 위로 밀렸다)
        x0 = text_left_edge(src) if st.align == "left" else max(rect.x0, ctx.left - 0.5 * gh)
        r = pymupdf.Rect(x0, top, min(rect.x1, ctx.right + 0.5 * gh), max(bottom, top + ctx.slot_k * gh))
    return r, st, top


def _join_two(ctx: _LayoutCtx, src: list[dict], sec: dict, kos: list[str]):
    """딱 두 줄로 된 문장이 원래 크기로 한 줄에 들어가면 한 줄로 이은 (줄 목록, 칸, 서식, 위). 못 하면 None.
    한 묶음의 줄이 모두 같은 모양(색·크기·굵기)이고 아이콘만 남긴 줄이 없을 때만 한다.
    영역 서식에 "join_two": true일 때만 (기본은 번역 칸의 줄바꿈 그대로: TextStyle.join_two)."""
    if (not ctx.style_d.get("join_two") or ctx.icon_lines_out or len(src) < 2 or (ctx.style_d.get("align") or "") == "original"
            or any(ln.get("keep") for ln in src)
            or len({ln["_g"] for ln in src}) > 1 or len({bool(ln.get("bold")) for ln in src}) > 1):
        return None
    # 그림 아래 이름 줄은 앞뒤 줄과 잇지 않는다 (조각마다 그림 아래에 넣는다)
    firsts = [i for i in two_line_sentences(kos)
              if not _seg_plan(ctx, src[i], kos[i]) and not _seg_plan(ctx, src[i + 1], kos[i + 1])]
    if not firsts:
        return None
    r, st, top = _paragraph(ctx, src, sec)
    start = st.start_size()
    ok: list[int] = []

    def n_lines(kos_now: list[str]):
        st.fixed_size_pt = start
        t = typeset_region(ctx.page, r, "\n".join(kos_now), st, top_anchor=top, draw=False)
        st.fixed_size_pt = None
        return t

    for i in firsts:  # 하나씩: 이은 줄이 원래 크기로 칸 폭에 ‘한 줄로’ 들어가는 것만
        trial = n_lines(join_lines_at(kos, ok + [i]))
        # 넘치지 않아도 이은 줄이 다시 두 줄로 갈리면 번역의 줄바꿈을 버리고 멋대로 끊은 셈이다: 잇지 않는다
        # (다른 줄이 원래 두 줄로 갈리는 것은 상관없다: 이은 그 줄만 따로 놓아 한 줄인지 본다)
        alone = n_lines(join_lines_at(kos[i:i + 2], [0]))
        if (not trial.overflow_text and STATUS_OVERFLOW not in trial.status
                and not alone.overflow_text and len(alone.lines) == 1):
            ok.append(i)
    if not ok:
        return None
    return join_lines_at(kos, ok), r, st, top


def _grow_for_big_icons(ctx: _LayoutCtx, ko: str, r: pymupdf.Rect, top: float, gh: float):
    """원본 크기로 넣을 큰 아이콘이 있는 줄: 아이콘은 글자 위아래로 나온다. 자리를 그만큼 위·아래로 넓혀
    글자가 줄지 않고 원래 높이에 오게 한다. (자리, 위)."""
    s_ = max([ctx.icon_fit.get(n_, 0.0) for n_ in re.findall(r"\[\[([A-Za-z0-9_]+)\]\]", ko)] + [0.0])
    if s_ > 1.0:
        extra = (s_ - 1.0) / 2 * gh
        top -= extra
        r = pymupdf.Rect(r.x0, r.y0 - extra, r.x1, max(r.y1, r.y0 - extra + s_ * gh * 1.2))
    return r, top


def _segment_slots(ctx: _LayoutCtx, ln: dict, seg) -> list[dict]:
    """그림 아래 짧은 이름 줄: 조각마다 원문 잉크 덩어리 가운데에 따로 넣는다 (같은 높이·서식)."""
    b = ln["bbox_pt"]
    gh = ln["glyph_h_pt"]
    out = []
    cy = ln.get("cy_pt") if ln.get("cy_pt") is not None else (b[1] + b[3]) / 2
    for t, x0s, x1s in seg:
        st = _line_style(ctx.style_d, ctx.base_dir, ln, ctx.region_accents, ctx.pivot, ctx.icon_fit, ctx.ink_names)
        st.align = "center"
        top = cy - gh / 2
        r = pymupdf.Rect(x0s, top, x1s, top + ctx.slot_k * gh)
        r, top = _grow_for_big_icons(ctx, t, r, top, gh)  # 큰 아이콘: 보통 줄과 같이 자리를 위·아래로 넓힌다
        out.append({"ln": ln, "ko": t, "r": r, "st": st, "top": top, "pinned": False, "mode": "segment"})
    return out


def _line_slot(ctx: _LayoutCtx, ln: dict, ko: str, blk: dict | None) -> dict:
    """원문 줄 자리 하나에 번역 한 줄을 넣을 자리·서식."""
    rect, left, right, text_left, slot_k = ctx.rect, ctx.left, ctx.right, ctx.text_left, ctx.slot_k
    b = ln["bbox_pt"]
    gh = ln["glyph_h_pt"]
    st = _line_style(ctx.style_d, ctx.base_dir, ln, ctx.region_accents, ctx.pivot, ctx.icon_fit, ctx.ink_names)
    pinned = False  # 줄 앞에 지우지 않은 그림이 붙어 있어 그 자리에서 시작하는 줄 (옮기지 않는다)
    kept_lead = (ctx.auto_mode and ctx.pivot is None and ctx.src_page is not None
                 and kept_lead_icon(ctx.page, ctx.src_page, ln, ko, ctx.icons, text_left))
    if kept_lead:
        # 원문 줄 앞 아이콘을 지우지 못해 원본 그대로 남았다: 한글 줄 앞 아이콘은 다시 그리지 않고
        # (같은 아이콘이 둘 생긴다) 원문 글자가 시작하던 자리에서 시작한다 (5쪽 백합 문양)
        ko = LEAD_ICON.sub("", ko, count=1)
        pinned = True
        b = (b[0] + PIN_GAP * gh, b[1], b[2], b[3])
        st.align = "left"
    elif blk and ctx.auto_mode:
        # 여러 줄 문장: 문장 전체의 왼쪽 시작점·가장 오른쪽을 기준으로 같은 정렬 (줄마다 시작점이 달라지지 않게).
        # 왼쪽 정렬인데 원문에서 들여 쓴 줄(글자 높이의 PIN_INDENT배 넘게)은 그 자리에서 시작한다: 줄 앞에
        # 지우지 않은 아이콘(원문에 적히지 않은 ☆ 등)이 남아 있으면 한글이 그 위에 겹친다 (8쪽 마지막 줄, 6쪽 둘째 줄)
        pinned = blk["align"] == "left" and b[0] - blk["x0"] > PIN_INDENT * gh
        # 들여 쓴 줄은 원문 첫 글자 자리에서, 앞 그림에 닿지 않게 조금 띄어 시작한다
        x0b = b[0] + PIN_GAP * gh if pinned else blk["x0"]
        b = (x0b, b[1], blk["x1"], b[3])
        st.align = blk["align"]
    elif ctx.auto_mode and st.align == "left" and b[0] < text_left - gh:
        # 한 줄 문장인데 혼자 글 칸 여백보다 한참 왼쪽에서 시작: 줄 상자에 왼쪽 그림 조각이 붙었다. 여백에서
        b = (text_left, b[1], b[2], b[3])
    pad = 0.5 * gh
    cy = ln.get("cy_pt") if ln.get("cy_pt") is not None else (b[1] + b[3]) / 2
    top = cy - gh / 2
    mode = ctx.style_d.get("align") or ""
    if mode == "center":  # 영역 가운데
        st.align = "center"
        r = pymupdf.Rect(rect.x0, top, rect.x1, top + slot_k * gh)
    elif mode == "left":  # 글 칸의 왼쪽 끝 (원문 줄 시작점들이 모인 자리)
        r = pymupdf.Rect(text_left, top, min(rect.x1, right + pad), top + slot_k * gh)
    elif mode == "right":  # 글 칸의 오른쪽 끝(가장 오른쪽 원문 줄)
        r = pymupdf.Rect(max(rect.x0, left - pad), top, right, top + slot_k * gh)
    elif mode == "original":  # 원래 위치 그대로: 그 줄의 원문 시작점에서
        r = pymupdf.Rect(b[0], top, min(rect.x1, right + pad), top + slot_k * gh)
    elif st.align == "center":  # 자동: 원문 줄의 정렬을 따른다
        cx = (b[0] + b[2]) / 2
        hw = max(min(cx - rect.x0, rect.x1 - cx), (b[2] - b[0]) / 2)
        hw = min(hw, max(cx - left, right - cx) + pad)
        r = pymupdf.Rect(cx - hw, top, cx + hw, top + slot_k * gh)
    elif st.align == "right":
        r = pymupdf.Rect(max(rect.x0, left - pad), top, b[2], top + slot_k * gh)
    else:
        r = pymupdf.Rect(b[0], top, min(rect.x1, right + pad), top + slot_k * gh)
    r, top = _grow_for_big_icons(ctx, ko, r, top, gh)
    return {"ln": ln, "ko": ko, "r": r, "st": st, "top": top, "pinned": pinned}


FRAME_MIN_SIZE = 0.85  # 테두리에 맞추느라 글자가 원래 크기의 이 배보다 작아지면 맞추지 않는다


def _frame_slots(ctx: _LayoutCtx, ln: dict, ko: str, whole: dict) -> list[dict] | None:
    """네모 테두리가 감싼 낱말이 있는 줄: 그 낱말은 테두리 가운데에, 앞뒤 글은 테두리 옆에 붙여 넣을 자리들.
    whole: 그 줄을 나누지 않고 넣을 자리. 낱말을 못 찾거나 글이 들어가지 않으면 None (보통 줄로 넣고 ‘네모 테두리 확인’으로 알린다)."""
    if not ctx.frames or ctx.pivot is not None:
        return None
    here = frames_on_line(ln, ctx.frames)
    parts = split_at_frames(ln, here, ko, ctx.frame_terms)
    if not parts:
        return None
    gh = ln["glyph_h_pt"]
    dx, dy = ctx.frame_shift  # 다 그린 뒤 영역 전체를 이만큼 옮기므로 미리 되돌려 둔다
    cy = ln.get("cy_pt") if ln.get("cy_pt") is not None else (ln["bbox_pt"][1] + ln["bbox_pt"][3]) / 2
    lo, hi = max(ctx.rect.x0, ctx.left - 0.5 * gh), min(ctx.rect.x1, ctx.right + 0.5 * gh)
    if whole["st"].align == "left":  # 원문 줄 시작점: 들여 쓴 줄 앞에 지우지 않은 그림이 있을 수 있어 더 왼쪽에서 시작하지 않는다
        lo = whole["r"].x0
    out = []
    for i, part in enumerate(parts):
        left = parts[i - 1]["frame"] if i and "frame" in parts[i - 1] else None
        right = parts[i + 1]["frame"] if i + 1 < len(parts) and "frame" in parts[i + 1] else None
        st = _line_style(ctx.style_d, ctx.base_dir, ln, ctx.region_accents, ctx.pivot, ctx.icon_fit, ctx.ink_names)
        st.baseline_text = ko
        at = st.lead_icon_at
        st.lead_icon_at = (at[0], at[1] - dx, at[2] - dy) if at and i == 0 else None
        if "frame" in part:
            x0, x1 = part["frame"][0], part["frame"][2]
            pad = min(0.1 * gh, 0.1 * (x1 - x0))  # 테두리 선에 닿지 않게
            x0, x1, st.align = x0 + pad, x1 - pad, "center"
        else:
            x0 = left[2] + part["gap_l"] * gh if left else lo
            x1 = right[0] - part["gap_r"] * gh if right else hi
            st.align = "center" if left and right else "right" if right else "left"
        if x1 - x0 < 0.5 * gh:
            return None
        top = cy - gh / 2 - dy
        r = pymupdf.Rect(x0 - dx, top, x1 - dx, top + ctx.slot_k * gh)
        r, top = _grow_for_big_icons(ctx, ko, r, top, gh)
        dry = typeset_region(ctx.page, r, part["text"], st, top_anchor=top, draw=False)
        if not dry.size or dry.overflow_text or len(dry.lines) != 1 or dry.size < FRAME_MIN_SIZE * dry.start_size:
            return None
        out.append({"ln": ln, "ko": part["text"], "r": r, "st": st, "top": top, "pinned": True, "mode": "frame"})
    return out


def _section_line_slots(ctx: _LayoutCtx, src: list[dict], kos: list[str], lines_all: list[dict],
                        starts: set[int] | None, slots: list[dict], seg_note: list[str]) -> None:
    """줄 수가 같은 묶음: 원문 줄 자리마다 번역 한 줄씩 넣을 자리를 slots에 더한다."""
    block_of = sentence_blocks(src, kos, lines_all, starts)
    for ln, ko in zip(src, kos):
        if ln.get("keep"):  # 아이콘·숫자만 있는 줄: 원문 그대로 남겼다 (지우지도 그리지도 않음)
            continue
        seg = _seg_plan(ctx, ln, ko)
        if seg:
            slots.extend(_segment_slots(ctx, ln, seg))
            seg_note.append(f"그림 아래 이름 {len(split_segments(ko))}개를 원문 자리마다 가운데에")
            continue
        slot = _line_slot(ctx, ln, ko, block_of.get(id(ln)))
        # (줄 앞에 지우지 않은 그림이 남은 줄은 그 그림에 맞춘 자리 그대로)
        slots.extend((_frame_slots(ctx, ln, ko, slot) if slot["ko"] == ko else None) or [slot])


def _slot_size_key(s: dict):
    """크기를 함께 맞출 묶음. 그림 아래 이름 조각과 네모 테두리에 맞춘 조각은 그 줄의 조각끼리만 (좁은 이름 칸이 같은
    묶음의 다른 줄까지 작게 만들지 않게)."""
    return (s["mode"], id(s["ln"])) if s.get("mode") in ("segment", "frame") else s["ln"]["_g"]


WIDEN_STEP = 0.1  # 가운데 정렬 줄이 가장 작은 크기로도 넘치면 자리를 이만큼씩 좌우로 넓혀 본다


def _widen_centered(ctx: _LayoutCtx, s: dict):
    """가장 작은 크기로도 글자가 빠지는 가운데 정렬 줄: 가운데는 그대로 두고 들어갈 만큼만 좌우로 넓힌다 (영역 안에서).
    들어가면 s의 자리를 바꾸고 그 결과를, 안 되면 None. 원문 줄 폭에 묶으면 번역의 끝 낱말이 카드에서 사라졌다."""
    if s["st"].align != "center" or s.get("pinned") or s.get("mode") in ("segment", "frame"):
        return None
    r = s["r"]
    cx, hw = (r.x0 + r.x1) / 2, r.width / 2
    room = min(cx - ctx.rect.x0, ctx.rect.x1 - cx)
    while hw < room - 1e-6:
        hw = min(room, hw + WIDEN_STEP * r.width)
        wide = pymupdf.Rect(cx - hw, r.y0, cx + hw, r.y1)
        d = typeset_region(ctx.page, wide, s["ko"], s["st"], top_anchor=s["top"], draw=False)
        if not d.overflow_text:
            s["r"] = wide
            return d
    return None


def _fit_slot_sizes(ctx: _LayoutCtx, slots: list[dict]) -> None:
    """1차: 그리지 않고 줄마다 맞는 크기 -> 같은 묶음은 가장 작은 크기로. 줄마다 size·dry(그리지 않은 결과)를 넣는다."""
    page = ctx.page
    fit_size: dict[int, float] = {}
    own: dict[int, float] = {}
    for i, s in enumerate(slots):
        d = typeset_region(page, s["r"], s["ko"], s["st"], top_anchor=s["top"], draw=False)
        if d.overflow_text:
            d = _widen_centered(ctx, s) or d
        if d.size:
            own[i] = d.size
            if _WORDY.search(re.sub(r"\[\[[^\]]*\]\]|</?(?:b|i|c\d+)>", "", s["ko"])):
                fit_size[_slot_size_key(s)] = min(fit_size.get(_slot_size_key(s), d.size), d.size)
    for i, s in enumerate(slots):
        ln, ko, r, st, top = s["ln"], s["ko"], s["r"], s["st"], s["top"]
        size = fit_size.get(_slot_size_key(s))
        if s.get("mode") == "frame" and size:  # 같은 묶음의 다른 줄보다 크지 않게
            size = min(size, fit_size.get(ln["_g"], size))
        if size and i in own and size > own[i] + 1e-6:
            # 기호·아이콘 줄처럼 원문 높이가 낮게 재진 줄: 묶음 크기로 넣어 보고, 안 들어가면 이 줄만 작게
            st.fixed_size_pt = size
            trial = typeset_region(page, r, ko, st, top_anchor=top, draw=False)
            st.fixed_size_pt = None
            if trial.overflow_text:
                size = own[i]
        elif i in own and not size:
            size = own[i]
        s["size"] = size
        if size:
            st.fixed_size_pt = size
        s["dry"] = typeset_region(page, r, ko, st, top_anchor=top, draw=False)
        st.fixed_size_pt = None


FLOW_STEP = 0.03  # 아래 빈 자리에도 원래 크기로 안 들어가면 이만큼씩 줄여 본다 (줄 자리에 맞춘 크기보다 클 때까지)


def _flow_section(ctx: _LayoutCtx, slots: list[dict], breaks: set[int], size: float, pitch: float,
                  bottom: float) -> list[dict] | None:
    """한 묶음의 줄들을 글자 크기 size로: 폭을 넘는 줄은 이어지는 다음 줄과 이어 다시 나누고, 줄이 늘면 아래 줄을 그만큼
    내린다. 마지막 줄이 bottom을 넘거나 옮길 수 없는 줄(pinned)을 옮겨야 하면 None.
    breaks: 앞줄과 잇지 않는 줄 번호 (문장·문단이 새로 시작하는 줄)."""

    def lay(k: int, n: int):
        """k번째부터 n줄을 이은 글: (줄 자리, 그 크기로 나눈 결과)."""
        group = slots[k:k + n]
        s = dict(group[0])
        bold = sum(bool(g["st"].bold) for g in group) * 2 > n
        s["st"] = replace(s["st"], bold=bold, fixed_size_pt=size, line_pitch_pt=pitch, baseline_text="한")
        s["ko"] = " ".join(g["ko"] for g in group)
        ln = s["ln"]
        cy = ln.get("cy_pt") if ln.get("cy_pt") is not None else sum(ln["bbox_pt"][1::2]) / 2
        s["top"] = cy - size / s["start"] * ln["glyph_h_pt"] / 2
        x0, x1 = min(g["r"].x0 for g in group), max(g["r"].x1 for g in group)
        s["r"] = pymupdf.Rect(x0 if s["st"].align != "left" else s["r"].x0, s["top"], x1, s["top"] + (2 * n + 4) * pitch)
        d = typeset_region(ctx.page, s["r"], s["ko"], s["st"], top_anchor=s["top"], draw=False)
        s.update(size=size, dry=d, n=len(d.lines))
        return s

    out: list[dict] = []
    i, cursor = 0, None
    while i < len(slots):
        best, used = None, 1
        n = 1
        while i + n <= len(slots) and (n == 1 or (i + n - 1 not in breaks and not slots[i + n - 1]["pinned"])):
            s = lay(i, n)
            if s["dry"].overflow_text or not s["dry"].size:
                return None
            if best is None or s["n"] - n < best["n"] - used:
                best, used = s, n
            if s["n"] <= n:
                break
            n += 1
        if best is None:
            return None
        if cursor is not None and best["top"] < cursor - 0.02 * pitch:
            if best["pinned"]:
                return None
            best["r"] = best["r"] + (0, cursor - best["top"], 0, cursor - best["top"])
            best["top"] = cursor
            best["dry"] = typeset_region(ctx.page, best["r"], best["ko"], best["st"], top_anchor=cursor, draw=False)
        cursor = best["top"] + best["n"] * pitch
        out.append(best)
        i += used
    for s in out:  # 크기는 "size"로 그린다 (_draw_slots가 원래 시작 크기와 견줘 ‘글자 축소’를 적게 고정 크기는 푼다)
        s["st"].fixed_size_pt = None
    last = out[-1]
    return out if last["dry"].line_boxes[-1][3] <= bottom + 1e-6 else None


def _wrap_to_keep_size(ctx: _LayoutCtx, sec: dict, ko: str, r: pymupdf.Rect, st, top: float, others: list,
                       notes: list[str]):
    """영문 원문 칸의 묶음 전체 배치(_paragraph): 번역 줄바꿈을 지키려고 글자를 줄여야 하면, 긴 줄을 칸 폭에서 한 번 더 나눠
    원래 크기에 가깝게 넣을 (자리, 서식). 나눠도 커지지 않으면 받은 그대로."""
    d = typeset_region(ctx.page, r, ko, st, top_anchor=top, draw=False)
    start = st.start_size()
    if d.size and d.size >= start - 1e-6 and not d.overflow_text:
        return r, st
    low = max(ln["bbox_pt"][3] for ln in sec["lines"])
    # (원문 줄이 칸 아래 끝에 닿으면 free_bottom이 칸 밖(low + 0.5)을 돌려준다: 칸 밖으로 늘리지 않는다)
    bottom = min(r.y1, max(low, free_bottom(ctx.page, r.x0, r.x1, low + 0.5, r.y1, others, ctx.pivot)))
    r2 = pymupdf.Rect(r.x0, r.y0, r.x1, bottom)
    st2 = replace(st, respect_manual=False)
    d2 = typeset_region(ctx.page, r2, ko, st2, top_anchor=top, draw=False)
    if d2.overflow_text or not d2.size or (d.size and not d.overflow_text and d2.size <= d.size * 1.02):
        return r, st
    notes.append("글자를 줄이지 않게 긴 줄을 나눠 아래 빈 자리까지 넣음")
    return r2, st2


def source_continues(prev: dict, nxt: dict, right: float) -> bool:
    """원문 줄 prev가 문장 중간에서 nxt로 넘어간 줄인가 (자리가 모자라 바뀐 줄). 마침표 없는 목록의 항목들처럼 일부러 바꾼
    줄이면 아니다. 문장 끝이 아니고, 다음 줄 첫 낱말이 글 칸 오른쪽 끝(right)까지 남은 자리에 들어가지 않았어야 한다."""
    # 아이콘은 글자 두 칸으로 친다 (‘]]’를 닫는 괄호로 보아 문장 끝으로 잘못 알지 않게도)
    a, b = (re.sub(r"\[\[[^\]]*\]\]", "□□", strip_tags(ln.get("_src") or "")).strip() for ln in (prev, nxt))
    if not a or not b or _ends_sentence(a) or a.endswith(":"):
        return False
    n, word = len(a), b.split()[0]
    x0, x1 = prev["bbox_pt"][0], prev["bbox_pt"][2]
    if word[:1].isupper() and x1 >= right - 1e-6:
        return False  # 대문자로 시작하는 줄 앞의 가장 긴 줄: 글 칸 폭을 알려 줄 더 긴 줄이 없어 목록 항목과 가를 수 없다
    return x1 + (x1 - x0) / n * (len(word) + 1) >= right - 0.5 * prev["glyph_h_pt"]


def _flow_starts(text: str, ko_lines: list[str]) -> set[int]:
    """다시 나눌 때 앞줄과 잇지 않을 번역 줄 (ko_lines 번호): 빈 줄 다음 줄, 아이콘만 있는 줄과 그 다음 줄."""
    out, i, blank = set(), 0, False
    for t in text.split("\n"):
        if not t.strip():
            blank = True
            continue
        if blank:
            out.add(i)
        blank = False
        i += 1
    for j, t in enumerate(ko_lines):
        if is_icon_line(strip_tags(t)):
            out |= {j, j + 1}
    return out


def _flow_down(ctx: _LayoutCtx, secs: list[dict], slots: list[dict], order: list[dict], para_lines: set,
               others: list) -> list[str]:
    """영문 원문 칸: 한 줄 자리에 넣으려고 글자를 줄여야 하는 묶음은, 원문 글 아래의 빈 자리까지 써서 원래 크기로 줄을 다시
    나눠 본다. 들어가면 slots·order의 그 묶음 줄을 바꾸고 알림 글을 돌려준다. 안 들어가면 줄 자리에 맞춘 그대로.
    para_lines: 사람이 정한 문단이 시작하는 원문 줄 id."""
    notes = []
    for sec in secs:
        ids = {id(ln) for ln in sec["lines"]}
        mine = [s for s in slots if id(s["ln"]) in ids]
        if (not mine or len(mine) != len(sec["lines"]) or any(s.get("mode") for s in mine)
                or len({s["ln"]["_g"] for s in mine}) > 1 or not all(s["size"] for s in mine)):
            continue
        for s in mine:
            s["start"] = s["st"].start_size()
        start, now = min(s["start"] for s in mine), min(s["size"] for s in mine)
        if now >= start - 1e-6:
            continue
        cys = [s["ln"].get("cy_pt") or sum(s["ln"]["bbox_pt"][1::2]) / 2 for s in mine]
        gh = float(np.median([s["ln"]["glyph_h_pt"] for s in mine]))
        steps = [b - a for a, b in zip(cys, cys[1:]) if 0 < b - a <= 2.5 * gh]
        pitch = float(np.median(steps)) if steps else 1.5 * gh
        low = max(ln["bbox_pt"][3] for ln in sec["lines"])
        y_max = sec["y1"] - (0.3 * gh if sec["y1"] < ctx.rect.y1 else 0.1 * gh)
        # (줄 자리의 실제 폭으로 본다: 가운데 정렬 줄은 원문 글보다 넓은 자리를 쓴다)
        bottom = free_bottom(ctx.page, min(s["r"].x0 for s in mine), max(s["r"].x1 for s in mine), low + 0.5, y_max,
                             others, ctx.pivot)
        breaks = {k for k in range(1, len(mine))
                  if id(mine[k]["ln"]) in para_lines or _ends_sentence(mine[k - 1]["ko"])
                  or not source_continues(mine[k - 1]["ln"], mine[k]["ln"], ctx.right)}
        k = 0
        while start * (1 - k * FLOW_STEP) > now * 1.02:
            got = _flow_section(ctx, mine, breaks, start * (1 - k * FLOW_STEP), pitch, bottom)
            if got:
                at = [j for j, s in enumerate(slots) if any(s is m for m in mine)][0]
                at_o = [j for j, s in enumerate(order) if any(s is m for m in mine)][0]
                slots[:] = [s for s in slots if not any(s is m for m in mine)]
                order[:] = [s for s in order if not any(s is m for m in mine)]
                slots[at:at] = got
                order[at_o:at_o] = got
                notes.append("글자를 줄이지 않게 줄을 다시 나눠 아래 빈 자리까지 넣음")
                break
            k += 1
    return notes


def _center_left_block(ctx: _LayoutCtx, slots: list[dict], paras: list[dict], has_keep: bool, source: str | None) -> None:
    """2차: 왼쪽 정렬 줄이 원문보다 짧으면 글 덩어리(영역의 왼쪽 정렬 줄 전부)를 원문 글 칸 가운데 쪽으로 같은 만큼 옮긴다.
    원문(일본어 등)은 글자가 넓어 줄이 칸을 꽉 채우는데 한글은 짧아져, 원문 줄 시작점에 맞추면 글이 왼쪽으로 쏠려 보인다.
    옮기지 않는 경우: 줄 앞에 지우지 않은 그림이 붙은 줄이 있을 때(그림과 글 사이가 벌어진다), 줄 수가 달라 묶음 안에서
    줄바꿈한 왼쪽 정렬 묶음이 있을 때(그 묶음과 시작점이 어긋난다), 넘친 줄이 있을 때.
    paras: 묶음 전체를 한 칸으로 넣을 것들 ({"st": 서식, ...}). 가운데 정렬 문단은 맞출 시작점이 없어 옮김을 막지 않는다
    (영문 카드 1쪽: 가운데 정렬 문단 사이 굵은 머리 줄 하나만 원문 왼쪽 끝에 붙어 2쪽과 달리 왼쪽으로 쏠렸다)."""
    if source and not _CJK.search(strip_tags(source)):
        return  # 영문은 글자가 넓어 칸을 채운 것이 아니다: 옮기면 원문의 왼쪽 줄과 어긋난다
    group = [s for s in slots if s["st"].align == "left"]
    para_left = any(p_["st"].align == "left" for p_ in paras)
    framed = any(s.get("mode") == "frame" for s in slots)  # 테두리에 맞춘 줄은 옮길 수 없어 그 줄만 어긋난다
    if (ctx.auto_mode and ctx.pivot is None and ctx.style_d.get("block_center", True) and group and not para_left and not framed
            and not has_keep and not any(s["pinned"] or s["dry"].overflow_text for s in group)):
        ends = [b[2] for s in group for b in s["dry"].line_boxes]
        if ends:
            gh = float(np.median([s["ln"]["glyph_h_pt"] for s in group]))
            orig_r = max(s["ln"]["bbox_pt"][2] for s in group)
            # 옮길 수 있는 한도: 줄마다 그 줄 자리의 오른쪽 끝까지 남은 폭 중 가장 작은 것
            room = min(s["r"].x1 - max([b[2] for b in s["dry"].line_boxes] or [s["r"].x1]) for s in group)
            dx = block_center_shift(orig_r, ends, room, gh)
            for s in group if dx else []:
                s["r"] = pymupdf.Rect(s["r"].x0 + dx, s["r"].y0, s["r"].x1 + dx, s["r"].y1)


def _draw_slots(ctx: _LayoutCtx, slots: list[dict], results: list) -> None:
    """정한 크기로 줄마다 그려(draw) 결과를 results에 더한다."""
    for s in slots:
        ln, ko, r, st, top, size = s["ln"], s["ko"], s["r"], s["st"], s["top"], s["size"]
        if size:
            start = st.start_size()
            st.fixed_size_pt = size
            res = typeset_region(ctx.page, r, ko, st, top_anchor=top, draw=ctx.draw)
            res.start_size = start
            if size < start - 1e-6 and "글자 축소" not in res.status:
                res.status = ["글자 축소"] + res.status
        else:
            res = typeset_region(ctx.page, r, ko, st, top_anchor=top, draw=ctx.draw)
        results.append((res, s.get("mode", "slot")))


def _layout_region_result(results: list, tag_errors: list, source_text: str | None, ko_lines: list[str],
                          lines_all: list[dict], secs: list[dict], joined_note: list[str], seg_note: list[str],
                          pivot) -> dict:
    """줄마다 넣은 결과를 칸 하나의 결과 dict로 모은다."""
    status = sorted({s for r, _ in results for s in r.status} | ({STATUS_TAG_MISMATCH} if tag_errors else set()))
    # 지운 줄보다 읽은(원문) 줄이 적다: 추출이 줄을 빠뜨렸으면 그 줄은 지워지기만 하고 다시 넣지 못한다
    n_src = len([t for t in (source_text or "").split("\n") if t.strip()]) if source_text else None
    if n_src is not None and n_src < len(lines_all):
        status = sorted(set(status) | {STATUS_MISSING_LINE})
    sizes = [r.size for r, _ in results if r.size]
    errors = list(tag_errors) + [e for r, _ in results for e in r.errors if e not in tag_errors]
    if ko_lines and len(ko_lines) != len(lines_all):
        errors_note = f"번역 {len(ko_lines)}줄, 원문 {len(lines_all)}줄: 묶음 안에서 줄바꿈"
    else:
        errors_note = ""
    if joined_note:
        errors_note = "; ".join(filter(None, [errors_note, "두 줄 문장을 한 줄로 (" + ", ".join(joined_note) + ")"]))
    if seg_note:
        errors_note = "; ".join(filter(None, [errors_note] + seg_note))
    return {
        "layout": "lines", "sections": len(secs), "line_modes": [m for _, m in results],
        "status": status, "size_pt": round(float(np.median(sizes)), 3) if sizes else None,
        "start_size_pt": round(float(np.median([r.start_size for r, _ in results if r.start_size])), 3) if sizes else None,
        "min_size_pt": round(min(r.min_size for r, _ in results if r.min_size), 3) if sizes else None,
        "tracking": round(min((r.tracking for r, _ in results), default=0.0), 3),
        "lines": [t for r, _ in results for t in r.lines],
        "line_boxes_pt": [[round(v, 2) for v in b] for r, _ in results for b in r.line_boxes],
        "overflow_text": "\n".join(r.overflow_text for r, _ in results if r.overflow_text),
        "errors": errors, "label_rect_pt": None, "drawn": True, "rotate": 180 if pivot else 0,
        "warnings": [errors_note] if errors_note else [],
    }


def compose_layout_region(page: pymupdf.Page, rect, text: str, style_d: dict, layout: dict,
                          base_dir: Path = ROOT, source_text: str | None = None, draw: bool = True,
                          src_page: pymupdf.Page | None = None, para_breaks: list[int] | None = None) -> dict:
    """원문 줄 모양(지우기 때 잰 text_layout)대로 한글을 넣는다.

    - 원문 줄 자리마다 번역 한 줄: 같은 높이·색·테두리·굵기·정렬 (줄 수가 같을 때)
    - 구분선(-◆-) 위아래는 따로: 번역 줄을 묶음별로 나눠 선을 넘지 않는다
    - 묶음 안 줄 수가 원문과 다르면 그 묶음 안에서 줄바꿈해 맞춘다
    - 왼쪽 정렬 글이 원문보다 짧으면 글 덩어리를 원문 글 칸 가운데 쪽으로 옮긴다 (block_center_shift,
      영역 서식 "block_center": false거나 세로로 나란한 칸(layout의 "left_column")이면 안 옮김)
    src_page: 원본 쪽. 주면 줄 앞 아이콘이 지워지지 않고 남았는지 지운 쪽과 견줘 본다 (남았으면 다시 그리지 않음).
    para_breaks: ②에서 정한 문단 나눔 (번역문의 빈 줄 뺀 줄 번호). 주면 줄 정렬 묶음(sentence_blocks)을 그 문단으로 나눈다.
    """
    rect = pymupdf.Rect(rect)
    good = _layout_good_lines(layout, source_text, int(style_d.get("rotate", 0)) % 360 == 180)
    if good is None:
        return None
    layout = {**layout, "lines": good}
    pivot = None
    if int(style_d.get("rotate", 0)) % 360 == 180:
        layout, pivot = _flip_layout(layout, rect)
    lines_all = layout["lines"]
    if layout.get("left_column"):  # 세로로 나란한 다른 칸들과 왼쪽 끝을 맞춘다 (typeset_even._left_columns)
        style_d = {**style_d, "block_center": False}
    # 원본 그대로 남긴 줄(아이콘·숫자만 있는 줄, 원본 그대로 둔 문단)이 있는 칸: 글 덩어리를 옆으로 옮기지 않는다
    # (남긴 줄은 제자리에 있어 옮긴 줄과 시작점이 어긋난다)
    has_keep = bool(layout.get("keep_paragraphs")) or any(ln.get("keep") or ln.get("keep_para") for ln in lines_all)
    tag_errors, text = _prepare_text(text, source_text)
    ko_lines = [t.strip() for t in (text or "").split("\n") if t.strip()]
    # 문단이 시작하는 번역 줄 (ko_lines 번호): 사람이 정한 문단 나눔이 있을 때만
    para_starts: set[int] | None = None if para_breaks is None else {int(i) for i in para_breaks}
    icon_lines_out = False  # 아이콘 줄을 뺐으면 그 앞뒤 줄은 이어진 문장이 아니다 (두 줄 합치기 안 함)
    # 줄을 다시 나눌 때 앞줄과 잇지 않을 줄: 빈 줄·정해진 문단 나눔 (문단마다 다른 글꼴을 쓰지 않는 칸도)
    flow_starts = _flow_starts(text or "", ko_lines) | (para_starts or set()) | set(layout.get("ko_breaks") or [])
    dropped = _drop_icon_lines(ko_lines, lines_all, para_starts, source_text)
    if dropped is not None:
        flow_starts = _drop_icon_lines(ko_lines, lines_all, flow_starts, source_text)[2]
        icon_lines_out = True
        ko_lines, lines_all, para_starts = dropped
        if not lines_all:
            return None
        layout = {**layout, "lines": lines_all}
    icon_fit = layout_icon_scales(layout, text, style_d.get("icon_scales"))
    heights = source_icon_heights(layout, float(style_d.get("size_scale") or 1.0))
    if heights:  # 글자를 줄여도 아이콘은 원본에서 잰 크기로
        style_d = {**style_d, "icon_heights": heights}
    region_accents = _region_accents(lines_all)
    lines_all = _group_style_lines(lines_all, layout_sections(layout, rect))
    layout = {**layout, "lines": lines_all}
    secs, parts = _sections_and_parts(layout, rect, ko_lines, lines_all)
    ctx = _LayoutCtx(
        page=page, rect=rect, style_d=style_d, base_dir=base_dir, src_page=src_page, draw=draw, pivot=pivot,
        icons=layout.get("icons") or [], icon_fit=icon_fit, ink_names=ink_icon_names(layout),
        region_accents=region_accents,
        slot_k=1.6 * max(1.0, float(style_d.get("size_scale") or 1.0)),  # 크기를 키우면 줄 자리도 높게
        left=min(ln["bbox_pt"][0] for ln in lines_all), right=max(ln["bbox_pt"][2] for ln in lines_all),
        text_left=text_left_edge(lines_all), auto_mode=not (style_d.get("align") or ""),
        icon_lines_out=icon_lines_out, frames=(layout.get("frames_pt") or []) if style_d.get("fit_frames", True) else [],
        frame_terms=layout.get("frame_terms") or [], frame_shift=tuple(layout.get("frame_shift") or (0.0, 0.0)))
    secs, parts = _split_by_look(ctx, secs, parts, para_starts, lines_all)
    results: list[tuple[TypesetResult, str]] = []
    slots: list[dict] = []  # 줄 자리마다 {ln: 줄 모양, ko: 번역, r: 사각형, st: 서식, top: 위, pinned, mode}
    # 묶음마다 번역 줄이 ko_lines의 몇 번째부터인가 (나눈 줄 수가 모두 맞을 때만: 문단 나눔을 줄에 맞춘다)
    part_off: dict[int, int] = {}
    if para_starts is not None and sum(len(p) for p in parts) == len(ko_lines):
        acc = 0
        for p in parts:
            part_off[id(p)] = acc
            acc += len(p)
    joined_note: list[str] = []
    seg_note: list[str] = []
    # 그릴 차례 = 묶음 차례 (위에서 아래로: 결과 PDF의 글 추출 순서도 읽는 순서가 된다). 줄 자리(slot)는 크기를 함께
    # 맞춘 뒤 그리므로, 묶음 전체를 한 칸으로 넣는 것(paragraph·joined)도 그 자리에서 그리지 않고 차례만 남긴다
    order: list[dict] = []
    paras: list[dict] = []
    for sec, kos in zip(secs, parts):
        if not kos:
            continue
        src = sec["lines"]
        jt = _join_two(ctx, src, sec, kos) if len(kos) == len(src) else None
        if jt is not None:
            new_kos, r, st, top = jt
            paras.append({"mode": "joined", "r": r, "ko": "\n".join(new_kos), "st": st, "top": top})
            order.append(paras[-1])
            joined_note.append(f"{len(kos)}줄 → {len(new_kos)}줄")
            continue
        if len(kos) == len(src):
            starts = None
            if para_starts is not None and id(kos) in part_off:  # 사람이 정한 문단 나눔: 그 줄에서 새 묶음
                off = part_off[id(kos)]
                starts = {id(ln) for j, ln in enumerate(src) if off + j in para_starts}
            n0 = len(slots)
            _section_line_slots(ctx, src, kos, lines_all, starts, slots, seg_note)
            order.extend(slots[n0:])
        else:  # 줄 수가 다르면 묶음 안에서 줄바꿈
            r, st, top = _paragraph(ctx, src, sec)
            if layout.get("source_sized") and not has_keep:
                r, st = _wrap_to_keep_size(ctx, sec, "\n".join(kos), r, st, top, layout.get("others_pt") or [], seg_note)
            paras.append({"mode": "paragraph", "r": r, "ko": "\n".join(kos), "st": st, "top": top})
            order.append(paras[-1])
    _fit_slot_sizes(ctx, slots)
    if layout.get("source_sized") and not has_keep:
        marks, at = set(), 0
        for sec, kos in zip(secs, parts):  # 번역 줄 수가 원문과 다른 묶음은 줄 자리가 없어 _flow_down이 다루지 않는다
            if len(kos) == len(sec["lines"]):  # (다른 묶음은 원문 j번째 줄이 번역 at+j번째 줄이 아니다)
                marks |= {id(ln) for j, ln in enumerate(sec["lines"]) if at + j in flow_starts}
            at += len(kos)
        seg_note += _flow_down(ctx, secs, slots, order, marks, layout.get("others_pt") or [])
    _center_left_block(ctx, slots, paras, has_keep, source_text)
    for it in order:
        if it.get("mode") in ("paragraph", "joined"):
            results.append((typeset_region(page, it["r"], it["ko"], it["st"], top_anchor=it["top"], draw=draw),
                            it["mode"]))
        else:
            _draw_slots(ctx, [it], results)
    return _layout_region_result(results, tag_errors, source_text, ko_lines, lines_all, secs, joined_note, seg_note,
                                 pivot)

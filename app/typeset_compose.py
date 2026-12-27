"""한글 넣기 단계(8단계): 지운 PDF(cleared/) + 지우기 메타 + 번역 -> 한글 카드 PDF(translated/).

    python -m app.cli compose --project projects/sample [--excel 번역_검수.xlsx] [--pages 1-3]

지우기는 다시 하지 않는다. 번역은 엑셀 ‘번역’ 열(--excel) 또는 samples.json에서 온다.

- 지운 PDF는 메모리로 읽어 사본에 그린다 (지운 PDF·원본 PDF 모두 수정하지 않음).
- 원문 잉크 높이(F28)·세로 위치·왼쪽 시작점은 **원본 PDF**의 같은 쪽·같은 영역을 렌더링해 잰다.
- 태그: 메타의 tag_labels(지우기 단계가 빈 라벨로 그려 둠) 위에 글자만 넣는다.
  한글이 길어 라벨을 늘려야 할 때만, 예전 라벨 그림(content stream)을 지우고 그 영역 라벨 전체를 다시 그린다.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import numpy as np
import pymupdf

from app.jsonio import write_json
from app import report
from app.icons import add_lost_minus, drop_doubled_numbers
from app.icons import style_for_compose as icon_style_for
from app.project import ensure_not_source, load_project, open_upright, parse_page_spec, sha256_file
from app.typeset_layout import wrap_sentence_fonts
from app.font_files import resolve as resolve_font
from app.typeset import ROOT, TextStyle, _bold_variant, finalize, typeset_region, typeset_tags
from app.typeset_even import even_across_cards
from app.typeset_frames import relevant_terms
from app.typeset_ink import measure_source_ink
from app.typeset_accents import (  # noqa: F401 - 옮긴 모듈의 이름도 예전처럼 app.typeset_compose.이름으로 쓴다
    BOX_ICON_SCALE_RANGE, GAP_CUT, LAYOUT_ICON_SCALE, SLOT_MIN_RATIO, STROKE_MAX_OF_GLYPH, assign_lines,
    box_icon_scales, gap_cuts, ink_icon_names, layout_icon_scales, layout_sections, measured_icon_scales,
    order_tag_accents, stroke_width_ratio, swap_line_accents, text_accents, with_guessed_icon_scales,
)
from app.typeset_segments import (  # noqa: F401 - 옮긴 모듈의 이름도 예전처럼 app.typeset_compose.이름으로 쓴다
    BLOCK_SHIFT_MIN, JUSTIFIED_FULL, KEPT_CHANGED, KEPT_CONTRAST, LEAD_ICON, PIN_GAP, PIN_INDENT, SEG_CORE, SEG_DARK,
    SEG_DIFF, SEG_GAP, SEG_GRAPHIC_KEEP, SEG_MARGIN, SEG_MIN_W, SEG_NOISE, SEG_SLASH_W, SEG_SPLIT, _gray,
    block_center_shift, erased_clusters, kept_lead_icon, segment_layout, sentence_blocks, split_segments,
    text_left_edge, with_edge_icons,
)
from app.typeset_slots import (  # noqa: F401 - 옮긴 모듈의 이름도 예전처럼 app.typeset_compose.이름으로 쓴다
    SPLIT_MAX_CELLS, STATUS_MISSING_LINE, STATUS_WHOLE_REGION, TALL_ICON_LINES, WHOLE_REGION_RATIOS,
    _sections_and_parts, _split_score, compose_layout_region, fit_whole_region, paragraph_align, split_by_source,
    whole_line_tags, with_tall_lead_icons,
)
from app.typeset_source import with_source_sizes

log = logging.getLogger("cardtranslater.compose")
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)"
_TOKEN = re.compile(rf"{_NUM}|[A-Za-z*'\"]+")


# ---------------------------------------------------------------- 라벨 그림 찾기
def _path_bbox_pdf(stream: bytes) -> tuple[float, float, float, float] | None:
    """채우기 경로만 있는 content stream의 경로 bbox (PDF 좌표). 그 밖의 것이 있으면 None."""
    s = stream.decode("latin1")
    if any(op in s for op in (" Do", "BT", " cm", " Tf")):
        return None
    toks = _TOKEN.findall(s)
    nums: list[float] = []
    xs: list[float] = []
    ys: list[float] = []
    filled = False
    for t in toks:
        if re.fullmatch(_NUM, t):
            nums.append(float(t))
            continue
        if t in ("m", "l") and len(nums) >= 2:
            xs.append(nums[-2]); ys.append(nums[-1])
        elif t == "c" and len(nums) >= 6:
            xs += nums[-6::2]; ys += nums[-5::2]
        elif t == "re" and len(nums) >= 4:
            x, y, w, h = nums[-4:]
            xs += [x, x + w]; ys += [y, y + h]
        elif t in ("f", "F", "f*", "B", "b"):
            filled = True
        nums = []
    if not xs or not filled:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def find_label_streams(page: pymupdf.Page, label_bboxes: list, min_iou: float = 0.8) -> dict[int, int]:
    """라벨 bbox(page 좌표)마다 그 라벨만 그린 content stream xref를 찾는다. {라벨 index: xref}"""
    doc = page.parent
    found: dict[int, int] = {}
    for xref in page.get_contents():
        bb = _path_bbox_pdf(doc.xref_stream(xref) or b"")
        if bb is None:
            continue
        r = pymupdf.Rect(bb) * page.transformation_matrix
        for i, lb in enumerate(label_bboxes):
            L = pymupdf.Rect(lb)
            inter = (r & L)
            if inter.is_empty:
                continue
            iou = inter.get_area() / (r.get_area() + L.get_area() - inter.get_area())
            if iou >= min_iou and i not in found:
                found[i] = xref
    return found


# ---------------------------------------------------------------- 쪽 합성
def _clip_x1(rect: pymupdf.Rect, work: pymupdf.Rect | None) -> pymupdf.Rect:
    r = pymupdf.Rect(rect)
    if work is not None:
        r.x1 = min(r.x1, work.x1)
    return r


def _rot_rect(r, pivot) -> pymupdf.Rect:
    px, py = pivot
    r = pymupdf.Rect(r)
    return pymupdf.Rect(2 * px - r.x1, 2 * py - r.y1, 2 * px - r.x0, 2 * py - r.y0)


STATUS_FONT_MISSING = "글꼴 없음"  # 고른 글꼴 파일이 없어 영역 글꼴로 넣음


def safe_name(name: str, idx: int) -> str:
    """파일 이름용 영역 이름 (ASCII)."""
    return SAFE.get(name) or f"r{idx}"


STATUS_NO_TRANSLATION = "번역 없음 (원문만 지워짐)"
STATUS_ICON_ONLY = "모두 아이콘이라 건너뜀"  # 아이콘만 있는 칸(또는 ‘번역 안 함’ 칸): 지우지도 넣지도 않고 원본 그대로
# 아이콘 문단만 원본 그대로 두기로 한 칸인데 그 문단의 줄을 찾지 못하거나 줄을 골라 지울 수 없어 칸 전체를 원본 그대로 둠
STATUS_KEEP_FALLBACK = "원본 그대로 둘 문단을 못 찾아 칸 전체를 원본 그대로"
STATUS_KEEP_NO_SLOT = "원본 그대로 둔 문단 밖에 넣을 줄 자리를 못 찾음"  # 남은 문단을 넣지 못함 (영역 전체에 넣으면 남긴 문단을 덮는다)


def _region_style(name: str, reg: dict, base_dir: Path, styles: dict | None, fonts: dict | None,
                  sizes: dict | None, aligns: dict | None):
    """영역 서식에 고른 글꼴·크기 배율·정렬을 얹는다. (서식, 고른 글꼴, 파일이 없어 못 쓴 글꼴)."""
    style_d = (styles or {}).get(name) or reg.get("style_defaults") or {}
    chosen = (fonts or {}).get(name)
    missing = None
    if chosen and not resolve_font(chosen, base_dir).is_file():
        missing, chosen = chosen, None  # 글꼴을 지웠거나 다른 PC의 경로: 영역 글꼴로 넣고 알린다
    if chosen:  # 고른 글꼴: 굵게용 파일은 그 글꼴의 이웃 굵기에서 다시 찾는다
        style_d = {**style_d, "font": {**(style_d.get("font") or {}), "file": chosen, "bold_file": None}}
    scale = (sizes or {}).get(name)
    if scale and abs(scale - 1.0) > 1e-6:
        style_d = {**style_d, "size_scale": float(scale)}
    al = (aligns or {}).get(name)
    if al in ("left", "center", "right"):
        style_d = {**style_d, "align": al}
    if (reg.get("text_layout") or {}).get("even_italic") and "italic" not in style_d and not style_d.get("rotate"):
        style_d = {**style_d, "italic": True}  # 읽기가 이 카드에만 <i>를 빠뜨렸다 (typeset_even)
    return style_d, chosen, missing


def _has_text(ko) -> bool:
    """넣을 번역이 있나 (태그 칸은 라벨마다 한 줄 목록)."""
    return any(str(t).strip() for t in ko) if isinstance(ko, list) else bool(str(ko or "").strip())


def _tag_as_text(reg: dict, entry: dict | None = None) -> bool:
    """지우기가 단색 라벨을 못 찾아 글자 영역처럼 지운 태그 영역인가 (erase: tag_plain, 줄 모양 기록이 있음).
    넣을 번역이 없으면(태그가 없는 카드) 예전처럼 태그 방식(‘라벨 없음’): 글자 방식이면 ‘번역 없음’으로 알린다."""
    if entry is not None:
        if not _has_text(entry.get("ko")):
            return False
    return bool(reg.get("tag_plain")) and not reg.get("tag_labels") and bool(reg.get("text_layout"))


def _tag_entry_as_text(entry: dict, reg: dict) -> dict:
    """태그 칸(라벨마다 한 줄 목록)을 글 하나로: 원문 줄이 라벨 수만큼 있으면 줄마다, 아니면 한 줄에 띄어 쓴다."""
    def join(v, sep):
        return sep.join(str(t) for t in v if str(t).strip()) if isinstance(v, list) else v
    n_lines = len((reg.get("text_layout") or {}).get("lines") or [])
    ko = entry.get("ko")
    n_ko = len([t for t in ko if str(t).strip()]) if isinstance(ko, list) else 1
    sep = "\n" if isinstance(ko, list) and n_lines >= n_ko else " "
    return {**entry, "ko": join(ko, sep), "source": join(entry.get("source"), sep)}


def _compose_tag_region(page: pymupdf.Page, src_page: pymupdf.Page, reg: dict, entry: dict, style_d: dict,
                        tl: dict, base_dir: Path, rec: dict) -> None:
    """태그 라벨 영역: 라벨마다 흰 글자를 넣는다 (한글이 길면 라벨을 늘려 다시 그린다). 기록은 rec에."""
    labels = [{"bbox_pt": l["bbox_pt"], "color": l["color"], "radius_pt": l.get("radius_pt")}
              for l in (reg.get("tag_labels") or [])]
    texts = entry.get("ko") or []
    if isinstance(texts, str):
        texts = [texts]
    # 원문 라벨 안 흰 글자 잉크 높이 (원본 PDF)
    hs = []
    for lab in labels:
        lr = pymupdf.Rect(lab["bbox_pt"])
        inset = lab.get("radius_pt") or lr.height / 2
        ink = measure_source_ink(src_page, (lr.x0 + inset, lr.y0 + 0.5, lr.x1 - inset, lr.y1 - 0.5),
                                 polarity="light")
        lab["source_ink"] = ink.to_dict()
        if ink.glyph_height:
            hs.append(ink.glyph_height)
    ink_h = float(np.median(hs)) if hs else None
    st = TextStyle.from_region_style(style_d, base_dir, size_pt=tl.get("size_pt") or 8.35,
                                     ink_height_pt=ink_h, valign="middle",
                                     fixed_size_pt=entry.get("fixed_size_pt"))
    if ink_h is None:
        rec["warnings"].append("라벨 안 원문 잉크를 못 잼 -> 텍스트 레이어 크기(pt) 사용")
    if not labels:
        rec.update(status=["라벨 없음"], results=[])
        return
    # 1차: 그리지 않고 계산 -> 라벨이 늘어나는지 본다
    dry = typeset_tags(page, labels, texts, st, draw=False)
    grown = any(abs(r.label_rect[2] - l["bbox_pt"][2]) > 0.01 or abs(r.label_rect[0] - l["bbox_pt"][0]) > 0.01
                for r, l in zip(dry, labels) if r.label_rect)
    redraw = False
    if grown:
        streams = find_label_streams(page, [l["bbox_pt"] for l in labels])
        if len(streams) == len(labels):
            for xref in streams.values():
                page.parent.update_stream(xref, b" ")
            redraw = True
        else:
            rec["warnings"].append(f"라벨 그림을 {len(streams)}/{len(labels)}개만 찾음 -> 새 라벨을 덮어 그림")
            redraw = True
    res = typeset_tags(page, labels, texts, st, draw_label=redraw)
    rec.update(
        source_glyph_height_pt=ink_h, labels=labels, label_redrawn=redraw,
        status=sorted({s for r in res for s in r.status}), results=[r.to_dict() for r in res],
    )


def _apply_sentence_fonts(text, style_d: dict, sent: dict | None, para_breaks, base_dir: Path, rec: dict):
    """‘문장마다 글꼴’ 영역: 문장마다 고른 글꼴을 태그로 감싼다. (글, 서식)."""
    if sent and text and style_d.get("font_mode") == "sentence":
        ok = {}
        for k, f in sent.items():
            if resolve_font(f, base_dir).is_file():
                ok[int(k)] = f
            else:
                rec["warnings"].append(f"고른 글꼴 파일이 없어 영역 글꼴로 넣음 ({int(k) + 1}번째 문장): {f}")
                rec["font_missing"] = f
        if ok:
            text, tag_fonts = wrap_sentence_fonts(text, ok, para_breaks)
            style_d = {**style_d, "tag_fonts": {**(style_d.get("tag_fonts") or {}), **tag_fonts}}
            rec["sentence_fonts"] = {str(k): v for k, v in sorted(ok.items())}
    return text, style_d


def _compose_by_layout(page: pymupdf.Page, src_page: pymupdf.Page, rect: pymupdf.Rect, text: str, style_d: dict,
                       layout: dict, entry: dict, base_dir: Path, para_breaks, partial_keep: bool, rec: dict):
    """그림 카드: 지우기 때 잰 원문 줄 자리·색·테두리·굵기·정렬·구분선을 따른다.
    (넣었으면 True, 영역 사각형). 사각형은 글자 상자로 좁혔을 수 있다 (False일 때 이어서 그 사각형을 쓴다)."""
    if layout.get("panel_pt"):  # 지우기가 영역을 글자 상자로 좁혔다: 그 상자 안에 넣는다 (위쪽 그림 위로 나가지 않게)
        pr = pymupdf.Rect(layout["panel_pt"]) & rect
        if not pr.is_empty:
            rect = pr
    if layout.get("bottom_pt"):  # 지우기가 영역 아래 끝에 잘린 줄까지 넓혔다: 그 줄 자리에도 넣는다
        rect = pymupdf.Rect(rect.x0, rect.y0, rect.x1, max(rect.y1, layout["bottom_pt"]))
    rec.update(source_ink={"layout_lines": len(layout["lines"])}, draw_rect_pt=[round(v, 3) for v in rect])
    # 먼저 그리지 않고 해 본다: 원문 줄 자리에 다 들어가면 그대로 그리고, 넘치면 영역 전체에 줄여 넣는다
    # (넘친 글자를 버리면 카드에서 내용이 사라진다)
    dry = compose_layout_region(page, rect, text, style_d, layout, base_dir, entry.get("source"), draw=False,
                                src_page=src_page, para_breaks=para_breaks)
    # (아이콘 문단만 원본 그대로인 칸은 영역 전체에 줄여 넣지 않는다: 남긴 문단 위에 겹친다)
    whole_ok = int(style_d.get("rotate", 0)) % 360 == 0 and not partial_keep
    if dry is not None and dry.get("overflow_text") and layout.get("unsized"):
        old = compose_layout_region(page, rect, text, style_d, layout["unsized"], base_dir, entry.get("source"),
                                    draw=False, src_page=src_page, para_breaks=para_breaks)
        # 지우기가 잰 크기로 들어가면 그것으로. 그래도 넘치면 영역 전체에 넣을 수 있는 칸은 다시 잰 크기로 맞춘다
        if old is not None and (not old.get("overflow_text") or not whole_ok):
            layout, dry = layout["unsized"], old
    fb = None
    if dry is not None and dry.get("overflow_text") and whole_ok:
        fb = fit_whole_region(page, rect, text, style_d, layout, base_dir, entry.get("source"))
    if fb is not None:
        rec["warnings"] += fb.pop("warnings")
        rec.update(fb)
        return True, rect
    r_ = (compose_layout_region(page, rect, text, style_d, layout, base_dir, entry.get("source"),
                                src_page=src_page, para_breaks=para_breaks)
          if dry is not None else None)
    if r_ is not None:
        rec["warnings"] += r_.pop("warnings")
        rec.update(r_)
        return True, rect
    if partial_keep:
        rec.update(status=[STATUS_KEEP_NO_SLOT], lines=[], line_boxes_pt=[], overflow_text=text or "",
                   errors=[], drawn=False, draw_rect_pt=[round(v, 3) for v in rect])
        rec["warnings"].append("원본 그대로 둔 문단을 덮지 않게 영역 전체에 넣지 않음 (결과 보기에서 고치세요)")
        return True, rect
    rec["warnings"].append("줄 모양이 믿을 만하지 않아 영역 전체에 넣음")
    return False, rect


BLANK_SIZE_PT = 7.0  # 원문이 없는 칸에 적은 번역의 크기 (다른 카드에서도 잰 글자가 없을 때)


def _compose_region_box(page: pymupdf.Page, src_page: pymupdf.Page, meta: dict, name: str, rect: pymupdf.Rect,
                        work: pymupdf.Rect | None, text, style_d: dict, tl: dict, entry: dict, base_dir: Path,
                        region_erase: dict | None, rec: dict, source_blank: bool = False) -> None:
    """영역 전체를 한 칸으로: 원본에서 잰 원문 잉크 높이·위치로 넣는다. 기록은 rec에.
    source_blank: 원문이 없는 칸에 사람이 적은 번역. 잴 글자가 없어 다른 카드의 글자 높이(없으면 BLANK_SIZE_PT)로 넣는다."""
    rot = int(style_d.get("rotate", 0)) % 360
    mrect = _clip_x1(rect | work if work else rect, work) & src_page.rect
    keep_pt = (region_erase or {}).get(name, {}).get("keep_ink_taller_than_pt")
    ink = measure_source_ink(src_page, mrect, polarity="dark", rotate=rot, drop_taller_than_pt=keep_pt)
    draw_rect = _clip_x1(rect, work)
    pivot = None
    if rot:
        # 돌린 틀 좌표: 잴 때 쓴 사각형(mrect)의 중심 둘레로 180도. 그릴 사각형도 틀로 옮긴다.
        pivot = ((mrect.x0 + mrect.x1) / 2, (mrect.y0 + mrect.y1) / 2)
        draw_rect = _rot_rect(draw_rect, pivot)
    if ink.bbox and not source_blank and style_d.get("align", "left") == "left":
        draw_rect.x0 = max(draw_rect.x0, ink.bbox[0])
    top = ink.lines[0][0] if ink.lines and not source_blank else None
    if top is not None and top < draw_rect.y0:
        draw_rect.y0 = top
    ink_h, pitch_ = ink.glyph_height, ink.line_pitch
    typ = (meta.get(TYPICAL_KEY) or {}).get(name)
    if source_blank:
        ink_h, pitch_ = typ, None
        if not (typ or tl.get("size_pt")):
            tl = {**tl, "size_pt": BLANK_SIZE_PT}
    if typ and ink_h and ink_h > TYPICAL_MAX * typ and not tl.get("size_pt"):
        # 잰 ‘글자 높이’가 같은 영역 다른 카드들의 글자 높이보다 훨씬 크다: 글자 대신 큰 그림(아이콘·건물 그림)을 쟀다.
        # 그 크기로 넣으면 글이 그림만큼 커진다 (1쪽): 다른 카드의 원문 글자 높이로 넣는다
        rec["warnings"].append(f"원문 잉크 높이({ink_h:.1f}pt)가 다른 카드({typ:.1f}pt)보다 너무 커 그림으로 봄 -> 다른 카드의 글자 높이 사용")
        ink_h, pitch_ = typ, None
    st = TextStyle.from_region_style(
        style_d, base_dir, size_pt=tl.get("size_pt"), ink_height_pt=ink_h,
        line_pitch_pt=pitch_, fixed_size_pt=entry.get("fixed_size_pt"),
        pivot=pivot,
    )
    if ink.glyph_height is None:
        rec["warnings"].append("원문 잉크를 못 잼 -> 텍스트 레이어 크기(pt) 사용")
    res = typeset_region(page, draw_rect, text, st, source_text=entry.get("source"), top_anchor=top)
    rd = res.to_dict()
    if rot:  # 보고서에는 페이지 좌표로 적는다 (틀 좌표는 frame_ 접두사)
        rec["rotate"] = rot
        rec["frame_draw_rect_pt"] = [round(v, 3) for v in draw_rect]
        rec["frame_line_boxes_pt"] = rd["line_boxes_pt"]
        rd["line_boxes_pt"] = [[round(v, 2) for v in _rot_rect(b, pivot)] for b in rd["line_boxes_pt"]]
        draw_rect = _rot_rect(draw_rect, pivot)
    rec.update(source_ink=ink.to_dict(), draw_rect_pt=[round(v, 3) for v in draw_rect], **rd)


def _drop_kept_labels(text: str, entry: dict, para_breaks: list | None, labels: list[int]) -> tuple:
    """지우기가 그림의 일부로 보고 남긴 줄(‘FREE [[?]]’, layout의 kept_labels: 원문 줄 번호)을 번역문·원문·문단 나눔에서 뺀다.
    번역문에서는 글과 아이콘이 그 줄과 같은 줄(가장 가까운 번호)만 뺀다. 줄 수가 원문과 같으면 같은 번호의 줄이 글만 옮긴 것
    (아이콘이 같고 낱말이 더 많지 않음)일 때도 뺀다. 그런 줄이 없으면(본문과 한 줄로 이음 등) 번역문은 그대로 둔다."""
    from app.erase import CARD_NO
    from app.erase_text import without_lines
    from app.icons import TOKEN_RE

    def parts(t: str) -> tuple:
        return sorted(TOKEN_RE.findall(t)), re.sub(r"<[^<>]*>", "", TOKEN_RE.sub(" ", t)).casefold().split()

    source = str(entry.get("source") or "")
    src, ko = ([t for t in x.split("\n") if t.strip()] for x in (source, text))
    drop: list[int] = []
    for i in labels:
        if i >= len(src):
            continue
        want = parts(src[i])
        same = [j for j, t in enumerate(ko) if j not in drop and parts(t) == want]
        if same:
            drop.append(min(same, key=lambda j: abs(j - i)))
        elif len(src) == len(ko) and i not in drop and (want[0] or not CARD_NO.match("".join(want[1]))):
            # 카드 번호는 번역해도 그대로다: 같은 번호가 없으면 번역에서 이미 뺀 것이라, 같은 자리의 줄은 본문이다
            icons, words = parts(ko[i])
            # 아이콘 없는 영문 줄(‘START’)은 번역하면 한 낱말쯤 늘기도 한다(‘게임 시작’). 더 길면 본문과 이은 줄일 수 있다
            same_rows = not want[0] and all(parts(a)[0] == parts(b)[0] for a, b in zip(src, ko))
            if icons == want[0] and len(words) <= len(want[1]) + same_rows:
                drop.append(i)

    def moved(breaks, gone, n):
        """줄을 뺀 뒤의 문단 시작 줄 번호 (뺀 줄에서 시작하던 문단은 다음 줄에서)."""
        left = [i for i in range(n) if i not in gone]
        return sorted({sum(i < b for i in left) for b in breaks} - {0, len(left)}) if isinstance(breaks, list) else breaks

    out = {**entry, "source": without_lines(source, labels)}
    for key, gone, n in (("paragraph_breaks", drop, len(ko)), ("source_paragraph_breaks", labels, len(src))):
        if key in entry:
            out[key] = moved(entry[key], gone, n)
    return without_lines(text, drop), out, moved(para_breaks, drop, len(ko))


def _compose_text_region(page: pymupdf.Page, src_page: pymupdf.Page, meta: dict, reg: dict, name: str,
                         entry: dict, style_d: dict, rect: pymupdf.Rect, work: pymupdf.Rect | None, tl: dict,
                         base_dir: Path, region_erase: dict | None, sentence_fonts: dict | None, rec: dict) -> None:
    """이름·본문 영역: 원문 줄 자리대로, 안 되면 영역 전체에 넣는다. 기록은 rec에."""
    text = entry.get("ko")
    text, doubled = drop_doubled_numbers(text, style_d.get("icon_numbers"))
    if doubled:
        rec["doubled_numbers"] = doubled  # 이벤트 로그에는 개수만 (service._doubled_numbers)
        rec["warnings"].append(f"아이콘 그림에 든 숫자가 옆 글자로도 있어 글자 쪽을 뺌 ({doubled}곳)")
    text, minus = add_lost_minus(text, style_d.get("icon_numbers"), style_d.get("icons_dir"))
    if minus:
        rec["warnings"].append(f"아이콘 그림에 빠진 빼기(-)를 글자로 넣음 ({minus}곳): 카드 보기에서 빼기까지 상자를 다시 잡으세요")
    # ②에서 정한 문단 나눔 (문단마다 다른 글꼴 영역만, 번역문 줄 번호. extract.with_paragraph_breaks가 붙임)
    para_breaks = entry.get("paragraph_breaks") if style_d.get("font_mode") == "sentence" else None
    if not isinstance(para_breaks, list):
        para_breaks = None
    text, style_d = _apply_sentence_fonts(text, style_d, (sentence_fonts or {}).get(name), para_breaks, base_dir, rec)
    layout = reg.get("text_layout") or {}
    if layout.get("keep_failed"):
        # 아이콘 문단만 원본 그대로 둘 칸인데 지우기가 그 줄을 찾지 못해 영역을 지우지 않았다: 넣지 않는다 (원본 그대로)
        rec.update(status=[STATUS_KEEP_FALLBACK], lines=[], line_boxes_pt=[], overflow_text="", errors=[],
                   drawn=False, draw_rect_pt=[round(v, 3) for v in rect])
        rec["warnings"].append("원본 그대로 둘 문단의 줄을 찾지 못해 칸 전체를 원본 그대로 둠")
        return
    if layout.get("kept_labels") and text:
        text, entry, para_breaks = _drop_kept_labels(text, entry, para_breaks, layout["kept_labels"])
    partial_keep = bool(layout.get("keep_paragraphs"))
    if partial_keep:
        # 아이콘 문단만 원본 그대로: 남긴 줄(keep)은 지우지도 그리지도 않았다. 번역(남은 문단)은 남은 줄 자리에만 넣는다
        # (번역문·원문에는 남긴 문단이 빠져 있어 줄 수가 남은 줄과 맞는다. 남은 문단이 남긴 문단 자리로 밀려 올라가지 않는다)
        layout = {**layout, "lines": [ln for ln in layout.get("lines") or [] if not ln.get("keep_para")]}
    if layout.get("lines") and text and int(style_d.get("rotate", 0)) % 360 in (0, 180):
        # 영문 원문: 줄마다 다르게 재진 글자 높이를 원본에서 다시 잰다 (같은 크기 본문은 같은 크기로). 아이콘은 모든 원문에서
        turned = int(style_d.get("rotate", 0)) % 360 == 180
        before = layout
        try:
            layout = with_source_sizes(page, src_page, layout, entry.get("source"),
                                       ((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2) if turned else None)
        except Exception:  # 다시 재지 못하면 지우기가 잰 크기로 (글꼴 창 미리 보기와 같게)
            log.debug("원문 크기 다시 재기 실패: %s", reg.get("name"), exc_info=True)
        if layout is not before:
            # 다시 잰 크기로 넘치면 지우기가 잰 크기로 한 번 더 해 본다 (영역 전체에 줄여 넣거나 넘친 채 두기 전에.
            # 돌린 칸·원본 그대로 둔 문단이 있는 칸은 영역 전체에 넣을 수 없어 넘친 글이 사라진다)
            layout["unsized"] = before
        if layout.get("source_sized"):
            if isinstance(entry.get("paragraph_breaks"), list):  # 줄을 다시 나눌 때 문단끼리 잇지 않게
                layout["ko_breaks"] = [int(i) for i in entry["paragraph_breaks"]]
            layout["others_pt"] = [r_["rect_pt"] for r_ in meta["regions"] if r_ is not reg and r_["name"] != name]
        done, rect = _compose_by_layout(page, src_page, rect, text, style_d, layout, entry, base_dir, para_breaks,
                                        partial_keep, rec)
        if done:
            return
    if partial_keep and text:  # 남은 줄이 없거나 돌린 영역: 영역 전체에 넣으면 남긴 문단을 덮는다
        rec.update(status=[STATUS_KEEP_NO_SLOT], lines=[], line_boxes_pt=[], overflow_text=text, errors=[],
                   drawn=False, draw_rect_pt=[round(v, 3) for v in rect])
        rec["warnings"].append("원본 그대로 둔 문단을 덮지 않게 영역 전체에 넣지 않음 (결과 보기에서 고치세요)")
        return
    if not text and (reg.get("erase") or {}).get("text_mask"):
        # 원문은 지웠는데 번역이 없다: 빈 카드가 되므로 크게 알린다
        rec.update(status=[STATUS_NO_TRANSLATION], lines=[], line_boxes_pt=[], overflow_text="", errors=[],
                   drawn=False, draw_rect_pt=[round(v, 3) for v in rect])
        return
    _compose_region_box(page, src_page, meta, name, rect, work, text, style_d, tl, entry, base_dir, region_erase, rec,
                        source_blank=bool(reg.get("source_blank")))


def compose_page(page: pymupdf.Page, src_page: pymupdf.Page, meta: dict, card: dict | None,
                 base_dir: Path = ROOT, styles: dict | None = None,
                 region_erase: dict | None = None, fonts: dict | None = None,
                 sentence_fonts: dict | None = None, sizes: dict | None = None,
                 aligns: dict | None = None, offsets: dict | None = None) -> dict:
    """지운 페이지 사본(page)에 한 장의 카드 번역을 그린다. 칸별 기록 dict를 돌려준다.

    styles: {영역 이름: style}. 지금 regions.json의 서식(글꼴·자간 등). 지우기를 다시 돌리지 않고
    서식만 바꿔 합성할 수 있게, 있으면 지우기 때 저장한 style_defaults보다 우선한다.
    fonts: {영역 이름: 글꼴 파일} — 한글 넣기 전에 고른 글꼴(fonts.json). 영역 서식의 글꼴보다 우선한다.
    sentence_fonts: {영역 이름: {문장 번호: 글꼴 파일}} — ‘문장마다 글꼴’ 영역(style.font_mode="sentence")에서만 쓴다.
    sizes: {영역 이름: 글자 크기 배율} — 글꼴 창에서 정한 크기 (원문 크기 기준).
    aligns: {영역 이름: left | center | right} — 글꼴 창에서 정한 정렬. 영역 서식의 정렬보다 우선한다.
    offsets: {영역 이름: (dx, dy)} — 결과 보기에서 옮긴 글 위치 (pt, 오른쪽·아래가 +). 배치는 원래대로 하고
    그 영역이 그린 것 전체를 그만큼 옮긴다 (기록의 줄 상자도 옮긴 자리로).
    """
    card = card or {}
    out: dict = {}
    pending = None  # 옮길 영역: (이름, 그리기 전 내용 스트림, (dx, dy))
    for reg in meta["regions"]:
        pending = _finish_offset(page, pending, out)
        name = reg["name"]
        off = _offset_of(offsets, name)
        if off:
            pending = (name, _content_xrefs(page), off)
        style_d, chosen, missing = _region_style(name, reg, base_dir, styles, fonts, sizes, aligns)
        entry = card.get(name) or {}
        rect = pymupdf.Rect(reg["rect_pt"])
        work = pymupdf.Rect(reg["work_rect_pt"]) if reg.get("work_rect_pt") else None
        tl = reg.get("text_layer") or {}
        rec: dict = {"rect_pt": [round(v, 3) for v in rect], "warnings": []}
        if chosen:
            rec["font_file"] = chosen
        if missing:
            rec["warnings"].append(f"고른 글꼴 파일이 없어 영역 글꼴로 넣음: {missing}" + _pack_hint(missing))
            rec["font_missing"] = missing
        if off and (reg.get("text_layout") or {}).get("frames_pt"):  # 테두리는 옮겨지지 않는다: 그 낱말은 제자리에
            reg = {**reg, "text_layout": {**reg["text_layout"], "frame_shift": off}}
        if reg.get("source_blank") and not _has_text(entry.get("ko")):  # 원문이 없는 칸은 번역도 없는 것이 정상이다
            rec.update(status=[], lines=[], line_boxes_pt=[], overflow_text="", errors=[], drawn=False,
                       draw_rect_pt=[round(v, 3) for v in rect])
        elif reg.get("kind") == "tag_pills" and not reg.get("source_blank") and not _tag_as_text(reg, entry):
            _compose_tag_region(page, src_page, reg, entry, style_d, tl, base_dir, rec)
        elif reg.get("kind") == "tag_pills":  # 단색 라벨이 없는 태그 영역(글자처럼 지웠거나 원문이 빈 칸): 글자 영역처럼 줄 자리에
            rec["tag_as_text"] = True
            _compose_text_region(page, src_page, meta, reg, name, _tag_entry_as_text(entry, reg), style_d, rect,
                                 work, tl, base_dir, region_erase, sentence_fonts, rec)
        else:  # ---- 이름·본문
            _compose_text_region(page, src_page, meta, reg, name, entry, style_d, rect, work, tl, base_dir,
                                 region_erase, sentence_fonts, rec)
        out[name] = rec
    _finish_offset(page, pending, out)
    return out


TYPICAL_KEY = "typical_glyph_pt"  # 쪽 메타에 한글 넣기가 덧붙이는 값: {영역: 같은 파일 다른 카드들의 원문 글자 높이(pt)}
TYPICAL_MAX = 1.8  # 영역 전체 배치에서 잰 잉크 높이가 이 배를 넘으면 그림을 잰 것으로 본다


def typical_glyph_heights(metas) -> dict:
    """여러 쪽 메타(지우기 결과)에서 영역마다 원문 줄 글자 높이의 가운데 값 {영역: pt}. 두 쪽 이상에서 잰 영역만."""
    by: dict[str, list[float]] = {}
    for m in metas:
        for reg in (m or {}).get("regions") or []:
            lines = [ln for ln in ((reg.get("text_layout") or {}).get("lines") or []) if ln.get("glyph_h_pt", 0) >= 2.5]
            if not lines:
                continue
            gmax = max(ln["glyph_h_pt"] for ln in lines)
            hs = [ln["glyph_h_pt"] for ln in lines if ln["glyph_h_pt"] >= 0.3 * gmax]
            by.setdefault(reg["name"], []).append(float(np.median(hs)))
    return {k: round(float(np.median(v)), 3) for k, v in by.items() if len(v) >= 2}


_TYPICAL_CACHE: dict = {}


def typical_for_dir(meta_dir) -> dict:
    """지우기 결과 meta/ 폴더의 typical_glyph_heights (파일들이 그대로면 다시 읽지 않는다: 미리 보기용)."""
    files = sorted(Path(meta_dir).glob("page-*.json"))
    stamp = tuple((f.name, f.stat().st_mtime_ns) for f in files)
    hit = _TYPICAL_CACHE.get(str(meta_dir))
    if hit and hit[0] == stamp:
        return hit[1]
    metas = {int(f.stem.split("-")[1]): json.loads(f.read_text(encoding="utf-8")) for f in files}
    even = even_across_cards(even_label_heights(metas))
    val = typical_glyph_heights(list(even.values()))
    _TYPICAL_CACHE[str(meta_dir)] = (stamp, val, {p: m for p, m in even.items() if m["regions"] != metas[p]["regions"]})
    return val


def evened_regions(meta_dir, page: int) -> list | None:
    """한글 넣기처럼 라벨 높이·굵기·기울임을 고친 그 쪽의 영역 메타 (고칠 것이 없으면 None). 글꼴 창 미리 보기용."""
    typical_for_dir(meta_dir)
    m = _TYPICAL_CACHE[str(meta_dir)][2].get(int(page))
    return m["regions"] if m else None


LABEL_TALL = 1.35  # 라벨 글자 높이가 다른 쪽 가운데 값의 이 배를 넘고
LABEL_THIN = 0.65  # 획이 가운데 값의 이 배보다 가늘면: 글자가 아니라 라벨 띠의 테두리를 함께 잰 것이다
LABEL_MIN_PAGES = 3


def even_label_heights(metas: dict) -> dict:
    """라벨(테두리 색이 띠 색인 줄)의 글자 높이를 잘못 잰 쪽만, 같은 영역 다른 쪽들의 가운데 값으로 바꾼 사본.
    1.57.2까지 지운 카드에 남아 있는 잘못 잰 값 때문에 라벨 글자가 1.5~2배로 커지지 않게 (새로 지우면 바르게 잰다)."""
    by: dict[str, list[tuple]] = {}
    for p, m in metas.items():
        for reg in m.get("regions") or []:
            by.setdefault(reg["name"], []).extend(
                (p, ln) for ln in (reg.get("text_layout") or {}).get("lines") or []
                if ln.get("stroke_color") and ln.get("glyph_h_pt") and ln.get("weight"))
    bad: dict[int, tuple] = {}
    for v in by.values():
        if len({p for p, _ in v}) < LABEL_MIN_PAGES:
            continue
        low = float(np.median([ln["glyph_h_pt"] for _, ln in v]))
        for p, ln in v:
            if ln["glyph_h_pt"] <= LABEL_TALL * low:
                continue
            # 다른 쪽의 같은 높이에 있는 라벨하고만 견준다 (한 칸에 테두리 두른 큰 제목과 작은 라벨이 함께 있을 수 있다)
            near = [(q, o) for q, o in v if q != p
                    and abs(sum(o["bbox_pt"][1::2]) - sum(ln["bbox_pt"][1::2])) / 2 <= ln["glyph_h_pt"]]
            if len({q for q, _ in near}) < LABEL_MIN_PAGES - 1:
                continue
            mid = tuple(float(np.median([o[k] for _, o in near])) for k in ("glyph_h_pt", "weight"))
            if ln["glyph_h_pt"] > LABEL_TALL * mid[0] and ln["weight"] < LABEL_THIN * mid[1]:
                bad[id(ln)] = mid
    if not bad:
        return metas

    def fix(ln: dict) -> dict:
        if id(ln) not in bad:
            return ln
        h = bad[id(ln)][0]
        x0, y0, x1, y1 = ln["bbox_pt"]
        cy = (y0 + y1) / 2
        return {**ln, "glyph_h_pt": round(h, 3), "cy_pt": round(cy, 3), "align": "center",
                "bbox_pt": [x0, round(cy - h / 2, 3), x1, round(cy + h / 2, 3)]}

    def fix_reg(reg: dict) -> dict:
        lay = reg.get("text_layout") or {}
        if not any(id(ln) in bad for ln in lay.get("lines") or []):
            return reg
        return {**reg, "text_layout": {**lay, "lines": [fix(ln) for ln in lay["lines"]]}}

    return {p: {**m, "regions": [fix_reg(r) for r in m.get("regions") or []]} for p, m in metas.items()}


def with_typical(metas: dict) -> dict:
    """{쪽: 메타}에 TYPICAL_KEY를 덧붙이고 잘못 잰 라벨 높이와 카드마다 다른 굵기·기울임을 고친 사본 (파일 전체에서 잰 값)."""
    metas = even_across_cards(even_label_heights(metas))
    typ = typical_glyph_heights(list(metas.values()))
    return {p: {**m, TYPICAL_KEY: typ} if typ else m for p, m in metas.items()}


# ---------------------------------------------------------------- 결과 보기에서 옮긴 글 위치
TEXT_OFFSETS_KEY = "text_offsets"  # file.json: {"쪽": {"영역": [dx, dy]}} (pt, 오른쪽·아래가 +)


def text_offsets_for_page(file_dir, page: int) -> dict:
    """file.json에 적은 이 쪽의 영역별 글 위치 옮김 {영역: (dx, dy)} (없으면 {})."""
    from app.workspace import file_settings

    try:
        raw = (file_settings(Path(file_dir)).get(TEXT_OFFSETS_KEY) or {}).get(str(int(page))) or {}
    except (OSError, ValueError):
        return {}
    out = {}
    for name, v in raw.items():
        try:
            dx, dy = float(v[0]), float(v[1])
        except (TypeError, ValueError, IndexError):
            continue
        if abs(dx) > 1e-6 or abs(dy) > 1e-6:
            out[name] = (dx, dy)
    return out


def _offset_of(offsets: dict | None, name: str) -> tuple[float, float] | None:
    """영역의 (dx, dy) pt. 없거나 0이면 None."""
    v = (offsets or {}).get(name)
    if not v:
        return None
    dx, dy = float(v[0]), float(v[1])
    return (dx, dy) if abs(dx) > 1e-6 or abs(dy) > 1e-6 else None


def _content_xrefs(page: pymupdf.Page) -> list[int]:
    """페이지 내용 스트림 xref 목록. 처음이면 예전 내용을 q…Q로 감싸 둔다 (이후 그리는 것은 새 스트림으로만 붙는다)."""
    if not page.is_wrapped:
        page.wrap_contents()
    return list(page.get_contents())


def _shift_box(b, dx: float, dy: float) -> list[float]:
    return [round(b[0] + dx, 3), round(b[1] + dy, 3), round(b[2] + dx, 3), round(b[3] + dy, 3)]


def _finish_offset(page: pymupdf.Page, pending, out: dict) -> None:
    """pending 영역이 그린 새 내용 스트림을 (dx, dy)만큼 옮긴다 (스트림마다 q, 옮기기 cm, …, Q).
    글·아이콘·외곽선·다시 그린 라벨이 함께 움직인다. 기록(out[이름])의 줄 상자·그린 칸도 옮기고 offset_pt를 남긴다."""
    if not pending:
        return None
    name, before, (dx, dy) = pending
    doc = page.parent
    # 페이지 좌표(아래가 +)의 이동을 PDF 좌표(위가 +)로
    inv = ~(page.transformation_matrix)
    p0 = pymupdf.Point(0, 0) * page.derotation_matrix * inv
    p1 = pymupdf.Point(dx, dy) * page.derotation_matrix * inv
    tx, ty = p1.x - p0.x, p1.y - p0.y
    old = set(before)
    head = f"q 1 0 0 1 {tx:.4f} {ty:.4f} cm\n".encode("ascii")
    for xref in page.get_contents():
        if xref in old:
            continue
        body = doc.xref_stream(xref) or b""
        if body.strip() in (b"q", b"Q", b""):
            # PyMuPDF가 그릴 때 예전 내용을 다시 감싼 q·Q(앞뒤 따로 붙은 스트림)는 그대로 둔다: 감싸면 짝이 깨진다
            # (외곽선 줄은 ActualText로 끝나 ‘감싼 페이지’로 안 보여, 다음 글자를 그릴 때마다 다시 감싼다)
            continue
        doc.update_stream(xref, head + body + b"\nQ\n")
    rec = out.get(name)
    if rec is not None:
        rec["offset_pt"] = [round(dx, 3), round(dy, 3)]
        if rec.get("line_boxes_pt"):
            rec["line_boxes_pt"] = [_shift_box(b, dx, dy) for b in rec["line_boxes_pt"]]
        if rec.get("draw_rect_pt"):
            rec["draw_rect_pt"] = _shift_box(rec["draw_rect_pt"], dx, dy)
        for r in rec.get("results") or []:  # 태그 라벨마다
            if r.get("line_boxes_pt"):
                r["line_boxes_pt"] = [_shift_box(b, dx, dy) for b in r["line_boxes_pt"]]
    return None


# 그림 카드의 줄 자리 배치(원문 줄 자리에 한 줄씩)는 app/typeset_accents.py · typeset_segments.py · typeset_slots.py에 있다.


# ---------------------------------------------------------------- 실행
def _render(page: pymupdf.Page, dpi: int, clip=None) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, clip=clip, alpha=False, colorspace=pymupdf.csRGB)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3).copy()


COMPARE_DPI = 600  # 영역 비교 그림 (원본 | 결과)


def compare_clip(reg: dict, rec: dict | None, page_rect: pymupdf.Rect) -> pymupdf.Rect:
    """영역 비교 그림에 담을 자리: 영역·라벨·넣은 글을 모두 담고 둘레에 3pt 여백. rec: compose_page가 준 그 칸의 기록.
    저장하는 그림과 결과 보기의 미리 보기가 함께 쓴다 (자리가 다르면 미리 보기를 누를 때 그림 비율이 바뀐다)."""
    r = pymupdf.Rect(reg["rect_pt"])
    for lab in reg.get("tag_labels") or []:
        r |= pymupdf.Rect(lab["bbox_pt"])
    for box in (rec or {}).get("line_boxes_pt") or []:
        r |= pymupdf.Rect(box)
    for t in (rec or {}).get("results") or []:
        if t.get("label_rect_pt"):
            r |= pymupdf.Rect(t["label_rect_pt"])
    return pymupdf.Rect(r.x0 - 3, r.y0 - 3, r.x1 + 3, r.y1 + 3) & page_rect


SAFE = {"태그": "tag", "이름": "name", "본문": "body",
        "위_이름": "top_name", "위_설명": "top_flavor", "위_효과": "top_effect",
        "아래_이름": "bot_name", "아래_설명": "bot_flavor", "아래_효과": "bot_effect"}


def erased_pdf_path(erase_run: Path) -> Path:
    """지우기 결과 폴더의 PDF (프로젝트 cleared/는 cleared.pdf, 테스트 실행은 erased.pdf)."""
    for name in ("cleared.pdf", "erased.pdf"):
        if (Path(erase_run) / name).exists():
            return Path(erase_run) / name
    raise FileNotFoundError(f"지운 PDF가 없습니다: {erase_run} (먼저 erase를 실행하세요)")


def run_compose(project_dir: Path, erase_run: Path, pages_spec: str | None, run_dir: Path,
                cards: dict | None = None, translation_source: str = "samples.json",
                out_name: str = "composed.pdf", progress=None, cancel=None,
                workers: int | None = None, reuse_dir: Path | None = None) -> tuple[Path, int]:
    """run_dir(새로 만들 빈 폴더)에 결과를 쓴다. cards가 없으면 samples.json을 쓴다.

    progress: app.progress.ProgressEvent를 받는 콜백, cancel: app.progress.CancelToken (둘 다 선택).
    workers: 동시에 돌릴 프로세스 수 (None이면 쪽 수·CPU에 맞춰, 1이면 나누지 않음: app.parallel).
    reuse_dir: 예전 결과 폴더. 쪽마다 넣을 재료(compose_sig)가 예전과 같으면 그 쪽은 다시 넣지 않고 예전 쪽을 옮겨 쓴다.
    """
    from app.progress import ProgressEvent

    def _p(stage, done, total, msg, page=None):
        if progress:
            progress(ProgressEvent(stage, done, total, msg, page))

    project = load_project(Path(project_dir))
    src_path = project.source_pdf
    erase_run = Path(erase_run).resolve()
    erased_path = erased_pdf_path(erase_run)
    sha_src_before = sha256_file(src_path)
    sha_erased_before = sha256_file(erased_path)
    cards, edit_notes = _prepare_cards(project, cards)

    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    ensure_not_source(run_dir / "x", src_path)

    if pages_spec:
        with pymupdf.open(src_path) as d:
            pages = parse_page_spec(pages_spec, d.page_count)
    else:
        pages = _run_pages(erase_run)
    metas = with_frame_terms(project.root, _load_metas(erase_run, pages), cards)

    from app import parallel

    out_pdf = run_dir / out_name
    ensure_not_source(out_pdf, src_path)
    from app import upscale

    up_cfg = upscale.current_config()  # 한글 넣기 전 해상도 키우기 (끔이면 None): 쪽마다 낮은 해상도일 때만 쓴다
    sig_pairs = _compose_sig_pairs(project_dir, project, pages, metas, cards, sha_src_before, sha_erased_before,
                                   up_cfg)
    sigs = {p: full for p, (full, _) in sig_pairs.items()}
    reuse = _reusable(Path(reuse_dir), out_name, pages, sigs) if reuse_dir else {}
    todo = [p for p in pages if p not in reuse]  # 바뀐 쪽만 새로 넣는다 (F19)
    new_pdf = run_dir / ".new.pdf" if reuse else out_pdf
    if reuse:
        _p("compose", 0, len(pages), f"바뀐 카드 {len(todo)}장만 다시 넣습니다 (그대로인 카드 {len(reuse)}장)")
    w = parallel.worker_count(len(todo), workers)
    t_start = time.monotonic()

    def serial():
        src_doc = open_upright(src_path)
        er_doc = open_upright(erased_path)
        try:
            return _compose_chunk(project_dir, project, src_doc, er_doc, todo, metas, cards, run_dir, new_pdf,
                                  _p, cancel, up_cfg)
        finally:  # 취소·오류 때도 닫는다
            src_doc.close()
            er_doc.close()
    if not todo:
        new_recs = []
    elif w <= 1:
        new_recs = serial()
    else:  # 작업 프로세스를 못 띄웠거나 합친 결과가 다르면 한 프로세스로 (결과는 같다)
        new_recs = parallel.run_or_fallback(
            lambda: _compose_parallel(project_dir, erase_run, todo, metas, cards, run_dir, new_pdf, w, _p, cancel,
                                      up_cfg),
            serial, run_dir)
    by_page = {r["page"]: r for r in new_recs}
    if reuse:
        _assemble_reused(pages, reuse, todo, new_pdf, out_pdf, Path(reuse_dir), run_dir)
        by_page.update({p: v["rec"] for p, v in reuse.items()})
    page_recs = [by_page[p] for p in pages]
    for r in page_recs:
        r["compose_sig"] = sigs[r["page"]]  # 예전 쪽을 다시 쓸지 (F19): 앱 버전 포함
        r["content_sig"] = sig_pairs[r["page"]][1]  # 재료가 바뀌었나 (stale_composed_pages): 앱 버전 뺌
    out = _compose_report(project, src_path, erase_run, erased_path, pages, page_recs, run_dir, out_pdf,
                          translation_source, edit_notes, sha_src_before, sha_erased_before,
                          reused=[p for p in pages if p in reuse], composed=todo)
    from app import runlog

    from app.applog import safe

    safe(runlog.log_compose, project.root.name, page_recs, time.monotonic() - t_start, w)
    return out


def _prepare_cards(project, cards: dict | None) -> tuple[dict, list]:
    """한글 넣기에 쓸 카드: cards(없으면 samples.json)에 결과 보기에서 고친 번역과 ②의 문단 나눔을 붙인다.
    (cards, 고친 번역 기록). run_compose와 compose_signatures가 같은 재료를 쓰도록 함께 쓴다."""
    cards = project.samples if cards is None else cards
    # 결과 보기에서 고친 번역 (검수 엑셀이 그 뒤에 바뀐 칸은 엑셀이 우선)
    from app import card_edits
    from app.excel_io import source_of
    from app.extract import load_extracted

    _ext: dict = {}

    def _src(pno, rname):
        if "x" not in _ext:
            _ext["x"] = load_extracted(project.root)
        return source_of(project, _ext["x"], pno, rname)[0]

    cards, edit_notes = card_edits.apply(project.root, cards, _src)
    # ②에서 정한 문단 나눔 (문단마다 다른 글꼴 영역): 칸의 번역문 줄 번호로 붙인다 (없으면 기본 규칙)
    from app.extract import with_paragraph_breaks

    try:
        if "x" not in _ext:
            _ext["x"] = load_extracted(project.root)
        cards = with_paragraph_breaks(cards, _ext["x"])
    except Exception:  # noqa: BLE001 - 추출 결과를 못 읽으면 기본 규칙
        pass
    return with_picked_josa(project.root, cards), edit_notes


def with_picked_josa(project_dir, cards: dict) -> dict:
    """번역문에 남은 ‘을/를’·‘을(를)’을 앞말(아이콘은 사전의 한국어 이름)의 받침으로 하나만 고른 사본. 모르는 것은 그대로 둔다."""
    from app import josa

    def terms_icons():
        from app.glossary import load_glossary
        from app.icons import load_dictionary
        from app.workspace import project_of

        info = project_of(project_dir)
        return ([], {}) if info is None else (load_glossary(info)["terms"], load_dictionary(info)["icons"])

    try:
        return josa.picked_cards(cards, terms_icons)
    except Exception as e:  # noqa: BLE001 - 용어집·아이콘 사전을 못 읽어도 한글은 넣는다 (‘을/를’은 그대로)
        log.warning("‘을/를’을 고르지 못해 번역 그대로 넣음: %s", e, exc_info=True)
        return cards


def _run_pages(erase_run: Path) -> list[int]:
    """지우기 결과(run.json)에 든 쪽."""
    return list(json.loads((Path(erase_run) / "run.json").read_text(encoding="utf-8"))["pages"])


def _load_metas(erase_run: Path, pages: list[int]) -> dict:
    """pages의 지우기 메타 {쪽: meta} (같은 파일 다른 카드의 글자 높이를 함께 담는다). 메타가 없으면 FileNotFoundError."""
    erase_run = Path(erase_run)
    metas = {}
    for pno in pages:
        f = erase_run / "meta" / f"page-{pno:03d}.json"
        if not f.exists():
            raise FileNotFoundError(f"지우기 메타가 없습니다: {f}")
        metas[pno] = json.loads(f.read_text(encoding="utf-8"))
    # 영역 전체 배치(줄 모양을 못 쓴 카드)에서 그림을 글자로 재지 않게, 같은 파일 다른 카드의 글자 높이를 함께 넘긴다
    metas = with_typical({**{int(f.stem.split("-")[1]): json.loads(f.read_text(encoding="utf-8"))
                             for f in (erase_run / "meta").glob("page-*.json")}, **metas})
    metas = {p: metas[p] for p in pages}
    return metas


def with_frame_terms(project_dir, metas: dict, cards: dict) -> dict:
    """네모 테두리가 있는 영역의 메타에 그 칸 원문에 나오는 용어(frame_terms)를 붙인 사본: 테두리 속 낱말의 번역을 찾는다.
    테두리가 없는 쪽은 그대로다 (용어집이 바뀌어도 다시 넣을 쪽으로 보이지 않게)."""
    def framed(reg):
        return bool((reg.get("text_layout") or {}).get("frames_pt"))

    if not any(framed(r) for m in metas.values() for r in m.get("regions") or []):
        return metas
    from app.glossary import load_glossary
    from app.workspace import project_of

    info = project_of(project_dir)
    terms = load_glossary(info).get("terms", []) if info is not None else []

    def fix(pno, reg):
        found = relevant_terms(((cards.get(pno) or {}).get(reg["name"]) or {}).get("source"), terms) if framed(reg) else []
        return {**reg, "text_layout": {**reg["text_layout"], "frame_terms": found}} if found else reg

    return {p: {**m, "regions": [fix(p, r) for r in m.get("regions") or []]} for p, m in metas.items()}


def compose_signatures(project_dir: Path | str, erase_run: Path | str, cards: dict | None = None,
                       pages: list[int] | None = None) -> dict[int, str]:
    """한글을 넣지 않고 쪽마다 넣을 재료의 지문(앱 버전을 뺀 content_sig)만 구한다 {쪽: sha1}. run_compose가 같은
    재료로 report의 pages_detail[].content_sig에 적는 값과 같다. pages가 없으면 지우기 결과(run.json)의 쪽 전부."""
    project = load_project(Path(project_dir))
    erase_run = Path(erase_run).resolve()
    erased_path = erased_pdf_path(erase_run)
    cards, _ = _prepare_cards(project, cards)
    pages = _run_pages(erase_run) if pages is None else list(pages)
    metas = with_frame_terms(project.root, _load_metas(erase_run, pages), cards)
    from app import upscale

    pairs = _compose_sig_pairs(project.root, project, pages, metas, cards, sha256_file(project.source_pdf),
                               sha256_file(erased_path), upscale.current_config())
    return {p: content for p, (_, content) in pairs.items()}


def _compose_sigs(project_dir, project, pages, metas, cards, sha_src, sha_erased, up_cfg=None) -> dict[int, str]:
    """쪽마다 결과를 정하는 재료 전부(앱 버전 포함)의 지문 {쪽: sha1} (_compose_sig_pairs의 앞 값)."""
    return {p: full for p, (full, _) in
            _compose_sig_pairs(project_dir, project, pages, metas, cards, sha_src, sha_erased, up_cfg).items()}


def _compose_sig_pairs(project_dir, project, pages, metas, cards, sha_src, sha_erased,
                       up_cfg: dict | None = None) -> dict[int, tuple[str, str]]:
    """{쪽: (compose_sig, content_sig)}. compose_sig는 앱 버전까지 넣은 지문으로, 같으면 예전에 넣은 쪽을 그대로 쓴다
    (F19: 새 버전은 그리는 방식이 바뀌었을 수 있다). content_sig는 앱 버전만 뺀 같은 지문으로, 사람이 바꾼 재료가 있어
    다시 넣어야 하는지 볼 때 쓴다 (앱을 올렸다고 ‘바뀐 카드’로 보이지 않게).
    재료: 번역(고친 번역 반영), 지운 쪽 메타, 영역 서식·지우기 설정, 아이콘 설정·아이콘 그림 파일, 고른 글꼴·크기·정렬,
    쓰는 글꼴 파일(주·굵게·대체·이웃 굵기의 경로·크기·수정 시각),
    원본·지운 PDF 해시, 해상도 키우기 설정(그 쪽을 키울 때만: 높은 해상도 쪽은 설정을 바꿔도 그대로), 앱 버전."""
    import hashlib

    from app import font_plan, upscale
    from app.version import VERSION

    icon_style = icon_style_for(project_dir)
    icons = []
    if icon_style.get("icons_dir") and Path(icon_style["icons_dir"]).is_dir():
        root = Path(icon_style["icons_dir"])  # 아래 폴더의 아이콘도 쓴다
        icons = sorted((f.relative_to(root).as_posix(), f.stat().st_size, f.stat().st_mtime_ns)
                       for f in root.rglob("*") if f.is_file())
    font_data = font_plan.load(project_dir)

    def style_fonts(style: dict) -> list[str]:
        """영역 서식이 쓰는 글꼴 이름: 주 글꼴·굵게·대체(기본값 포함)·문장 글꼴."""
        font = (style or {}).get("font") or {}
        names = [font.get("file") or "fonts/notosanskr/NotoSansKR-Regular.ttf",
                 font.get("fallback_file", "fonts/notosanskr/NotoSansKR-Bold.ttf"), font.get("bold_file")]
        return [n for n in names + list(((style or {}).get("tag_fonts") or {}).values()) if n]

    def font_files(names) -> list:
        """글꼴 파일을 바꾸면 다시 넣도록: (이름, 실제 경로, 크기, 수정 시각), 이웃 굵기 파일도 함께."""
        rows = set()
        for n in names:
            p = resolve_font(n)
            for q in filter(None, (p, _bold_variant.__wrapped__(str(p)))):  # 캐시 없이 지금 있는 파일로
                q = Path(q)
                st = q.stat() if q.is_file() else None
                rows.add((str(n), str(q), st.st_size if st else None, st.st_mtime_ns if st else None))
        return sorted(rows, key=str)

    region_fonts = [n for r in project.template.regions for n in style_fonts(r.style)]
    common = {"version": VERSION, "source_sha256": sha_src, "erased_sha256": sha_erased,
              "styles": {r.name: r.style for r in project.template.regions},
              "region_erase": {r.name: r.erase for r in project.template.regions},
              "icon_style": icon_style, "icons": icons}
    out = {}
    for pno in pages:
        card = cards.get(pno)
        chosen = font_plan.overrides_for_page(font_data, pno)
        sentences = font_plan.sentences_for_page(font_data, pno, card)
        names = (region_fonts + list(chosen.values())
                 + [f for v in sentences.values() for f in v.values()]
                 + [n for reg in metas[pno].get("regions") or [] for n in style_fonts(reg.get("style_defaults"))])
        blob = {**common, "page": pno, "card": card, "meta": metas[pno],
                "fonts": chosen, "sentences": sentences, "font_files": font_files(names),
                "sizes": font_plan.size_scales_for_page(font_data, pno),
                "aligns": font_plan.aligns_for_page(font_data, pno),
                "offsets": text_offsets_for_page(project_dir, pno)}
        page_up = upscale.config_for_page(up_cfg, metas[pno])
        if page_up:  # 끈 쪽은 열쇠를 넣지 않는다 (키우기를 넣기 전에 넣은 결과의 지문이 그대로 맞게)
            blob["upscale"] = page_up
        text = json.dumps(blob, ensure_ascii=False, sort_keys=True, default=str)
        blob.pop("version")
        content = json.dumps(blob, ensure_ascii=False, sort_keys=True, default=str)
        out[pno] = (hashlib.sha1(text.encode("utf-8")).hexdigest(), hashlib.sha1(content.encode("utf-8")).hexdigest())
    return out


def _reusable(reuse_dir: Path, out_name: str, pages: list[int], sigs: dict) -> dict:
    """예전 결과(reuse_dir)에서 그대로 쓸 쪽 {쪽: {"index": 예전 PDF에서의 쪽 위치, "rec": 예전 쪽 기록}}.
    예전 report.json·PDF를 읽지 못하면 {} (전부 새로 넣는다)."""
    try:
        old = json.loads((reuse_dir / "report.json").read_text(encoding="utf-8"))
        old_pages = [int(p) for p in old["pages"]]
        recs = {int(r["page"]): r for r in old["pages_detail"]}
        with pymupdf.open(reuse_dir / out_name) as d:
            if d.page_count != len(old_pages):
                return {}
    except Exception:  # noqa: BLE001 - 없음·깨짐: 예전 것을 쓰지 않는다
        return {}
    out = {}
    for pno in pages:
        rec = recs.get(pno)
        if not rec or pno not in old_pages or rec.get("compose_sig") != sigs[pno]:
            continue
        if not (reuse_dir / f"p{pno:03d}.png").exists():
            continue
        if any((r or {}).get("font_missing") for r in (rec.get("regions") or {}).values()):
            continue  # 글꼴이 없어 영역 글꼴로 넣은 쪽: 그 사이 글꼴을 깔았을 수 있으니 다시 넣는다
        out[pno] = {"index": old_pages.index(pno), "rec": {**rec, "reused": True, "timing": {}}}
    return out


def _assemble_reused(pages, reuse, todo, new_pdf, out_pdf, reuse_dir, run_dir) -> None:
    """새로 넣은 쪽(new_pdf, todo 순서)과 예전 쪽(reuse_dir)을 pages 순서대로 out_pdf 하나로 합친다.
    예전 쪽의 PNG·비교 이미지도 run_dir로 옮겨 담는다."""
    import shutil

    new_index = {p: i for i, p in enumerate(todo)}
    old = pymupdf.open(stream=(reuse_dir / out_pdf.name).read_bytes(), filetype="pdf")
    new = pymupdf.open(stream=new_pdf.read_bytes(), filetype="pdf") if todo else None
    out = pymupdf.open()
    try:
        for pno in pages:  # 두 문서의 같은 글꼴 서브셋이 따로 들어갈 수 있다 (그려지는 모양은 같다)
            if pno in reuse:
                i = reuse[pno]["index"]
                out.insert_pdf(old, from_page=i, to_page=i)
            else:
                i = new_index[pno]
                out.insert_pdf(new, from_page=i, to_page=i)
        out.save(out_pdf, garbage=3, deflate=True)
    finally:
        out.close()
        old.close()
        if new is not None:
            new.close()
    new_pdf.unlink(missing_ok=True)
    cdir = run_dir / "compare"
    cdir.mkdir(exist_ok=True)
    for pno in reuse:
        shutil.copy2(reuse_dir / f"p{pno:03d}.png", run_dir / f"p{pno:03d}.png")
        for f in (reuse_dir / "compare").glob(f"p{pno:03d}_*.png"):
            shutil.copy2(f, cdir / f.name)


def _compose_chunk(project_dir, project, src_doc, er_doc, pages, metas, cards, run_dir, out_pdf, _p, cancel,
                   up_cfg: dict | None = None) -> list:
    """pages에 한글을 넣어 out_pdf에 저장하고 쪽 PNG·비교 이미지(run_dir/compare)를 만든다. 쪽별 기록.
    up_cfg: 해상도 키우기 설정 (app.upscale, None이면 키우지 않음). 낮은 해상도 쪽만 글자를 넣기 전에 배경을 키운다."""
    styles = {r.name: r.style for r in project.template.regions}
    icon_style = icon_style_for(project_dir)  # 게임 아이콘 사전 (영역 서식에 따로 적은 값이 우선)
    if icon_style:
        styles = {n: {**icon_style, **(s or {})} for n, s in styles.items()}
    region_erase = {r.name: r.erase for r in project.template.regions}
    from app import compose_check, font_plan, upscale

    font_data = font_plan.load(project_dir)  # 한글 넣기 전에 고른 글꼴 (영역 기본 + 카드별)

    out_doc = pymupdf.open()
    for pno in pages:
        idx = metas[pno]["output_page_index"]
        out_doc.insert_pdf(er_doc, from_page=idx, to_page=idx)

    page_recs = []
    for i, pno in enumerate(pages):
        if cancel:
            cancel.check()
        _p("compose", i, len(pages), f"{pno}쪽 한글 넣는 중", pno)
        t_page = time.monotonic()
        from app.applog import context

        up_rec = None
        page_up = upscale.config_for_page(up_cfg, metas[pno])
        if page_up:  # 지운 쪽 사본의 배경 그림을 키운 뒤 글자를 넣는다 (쪽 크기·자리는 그대로)
            _p("compose", i, len(pages), f"{pno}쪽 해상도 키우는 중", pno)
            with context(쪽=pno):
                up_rec = upscale.upscale_page(out_doc[i], metas[pno], page_up, cancel=cancel)
        with context(쪽=pno):
            rec = compose_page(out_doc[i], src_doc[pno - 1], metas[pno], cards.get(pno), ROOT, styles, region_erase,
                               font_plan.overrides_for_page(font_data, pno),
                               font_plan.sentences_for_page(font_data, pno, cards.get(pno)),
                               font_plan.size_scales_for_page(font_data, pno), font_plan.aligns_for_page(font_data, pno),
                               text_offsets_for_page(project_dir, pno))
        fallback = set(metas[pno].get("keep_fallback_regions") or [])
        for name in metas[pno].get("icon_only_regions") or []:  # 건너뛴 칸도 결과 보기에 보이게 (원본 그대로)
            rec.setdefault(name, {"name": name, "status": [STATUS_KEEP_FALLBACK if name in fallback else STATUS_ICON_ONLY],
                                  "drawn": False, "lines": [], "errors": [], "overflow_text": "",
                                  "warnings": ["이 칸은 줄을 골라 지울 수 없는 방식이라 칸 전체를 원본 그대로 둠"]
                                  if name in fallback else []})
        for r_ in rec.values():  # 고른 글꼴이 없어 영역 글꼴로 넣은 칸: 결과 보기에서 보이게 상태로도 남긴다
            if r_.get("font_missing") and STATUS_FONT_MISSING not in (r_.get("status") or []):
                r_["status"] = list(r_.get("status") or []) + [STATUS_FONT_MISSING]
        for reg_ in metas[pno]["regions"]:  # 눈에 보이는 결함: 결과 보기가 ‘문제 쪽’으로 보인다
            r_ = rec.get(reg_["name"])
            found = compose_check.issues(reg_, r_) if r_ else []
            if found:
                r_["status"] = list(r_.get("status") or []) + [s for s in found if s not in (r_.get("status") or [])]
        page_recs.append({"page": pno, "regions": rec, "timing": {"compose_s": round(time.monotonic() - t_page, 3)}})
        if up_rec is not None:
            page_recs[-1]["upscale"] = up_rec

    finalize(out_doc)
    out_doc.save(out_pdf, garbage=3, deflate=True)
    out_doc.close()

    # ---- PNG·비교
    chk = pymupdf.open(out_pdf)
    cdir = run_dir / "compare"
    for i, pno in enumerate(pages):
        if cancel:
            cancel.check()
        _p("render", i, len(pages), f"{pno}쪽 미리보기·비교 이미지", pno)
        t_page = time.monotonic()
        cp, sp = chk[i], src_doc[pno - 1]
        cp.get_pixmap(dpi=300, alpha=False).save(str(run_dir / f"p{pno:03d}.png"))
        report.save(report.side_by_side(_render(sp, 300), _render(cp, 300)), cdir / f"p{pno:03d}_card.png")
        for ri, reg in enumerate(metas[pno]["regions"]):
            sn = safe_name(reg["name"], ri)
            clip = compare_clip(reg, page_recs[i]["regions"].get(reg["name"]), sp.rect)
            img = report.side_by_side(_render(sp, COMPARE_DPI, clip), _render(cp, COMPARE_DPI, clip),
                                      (f"ORIGINAL p{pno} {sn} 600dpi", "COMPOSED"))  # 카드 전체와 같이 좌우로
            report.save(img, cdir / f"p{pno:03d}_{sn}.png")
        page_recs[i]["extracted_text"] = cp.get_text()
        page_recs[i].setdefault("timing", {})["render_s"] = round(time.monotonic() - t_page, 3)
    chk.close()
    return page_recs


def _compose_part(pages: list[int], k: int, project_dir: str, erase_run: str, metas: dict, cards: dict,
                  run_dir: str, up_cfg: dict | None = None) -> list:
    """(작업 프로세스) 이어진 쪽 묶음 하나에 한글을 넣어 run_dir/.part-k.pdf에 쓴다 (PNG·비교 이미지는 run_dir에 바로).
    metas·cards는 이 묶음의 쪽 것만. 화면에서 취소하면 다음 쪽에서 멈춘다."""
    from app.parallel import tick_progress, worker_cancel
    from app.progress import ProgressEvent

    project = load_project(Path(project_dir))
    tick = tick_progress()
    src_doc = open_upright(project.source_pdf)
    er_doc = open_upright(erased_pdf_path(Path(erase_run)))
    try:
        out = _compose_chunk(project_dir, project, src_doc, er_doc, pages, metas, cards, Path(run_dir),
                             Path(run_dir) / f".part-{k:03d}.pdf",
                             lambda stage, d, t, msg, page=None: tick(ProgressEvent(stage, d, t, msg, page)),
                             worker_cancel(), up_cfg)
    finally:
        src_doc.close()
        er_doc.close()
    from app.parallel import write_part_digests

    write_part_digests(Path(run_dir) / f".part-{k:03d}.pdf")  # 합칠 때 이 쪽들을 다시 그리지 않게
    return out


def _compose_parallel(project_dir, erase_run, pages, metas, cards, run_dir, out_pdf, workers, _p, cancel,
                      up_cfg: dict | None = None) -> list:
    """쪽을 묶음으로 나눠 여러 프로세스로 한글을 넣고 한 PDF로 합친다 (쪽 순서 그대로)."""
    from app import parallel

    n = len(pages)
    parts = parallel.split(pages, workers * parallel.PARTS_PER_WORKER)
    _p("compose", 0, 2 * n, f"{n}쪽 한글 넣는 중 (동시에 {workers}개)")

    def on_tick(c: dict):  # 쪽마다 한글 넣기 + 미리보기 그림 두 단계
        a, b = min(c.get("compose", 0), n), min(c.get("render", 0), n)
        _p("compose", a + b, 2 * n, f"한글 넣기 {a}/{n}쪽 · 미리보기 {b}/{n}쪽 (동시에 {workers}개)")
    part_args = [(str(project_dir), str(erase_run), {p: metas[p] for p in part},
                  {p: cards[p] for p in part if p in cards}, str(run_dir), up_cfg)
                 for part in parts]  # 묶음마다 그 쪽 것만
    res = parallel.run_parts(_compose_part, parts, part_args, workers, on_tick, cancel)
    _p("compose", 2 * n, 2 * n, "한글 넣은 쪽을 한 파일로 합치는 중")
    # 묶음마다 글꼴을 서브셋하므로 합친 PDF에 같은 글꼴의 서브셋이 묶음 수만큼 들어갈 수 있다
    # (123 7쪽: 한 프로세스와 파일 크기가 같았다)
    parallel.merge_parts(run_dir, len(parts), out_pdf)  # 합친 쪽이 묶음 쪽과 똑같이 그려지는지도 확인
    return [rec for recs in res for rec in recs]


def _compose_report(project, src_path, erase_run, erased_path, pages, page_recs, run_dir, out_pdf,
                    translation_source, edit_notes, sha_src_before, sha_erased_before,
                    reused: list | None = None, composed: list | None = None) -> tuple[Path, int]:
    """칸별 상태 요약·report.json·원본 해시를 쓴다. reused: 예전 결과를 그대로 쓴 쪽, composed: 새로 넣은 쪽."""
    # ---- 칸별 상태 요약
    summary: dict[str, list[str]] = {}
    for pr in page_recs:
        for rname, rec in pr["regions"].items():
            key = f"{src_path.name}#p{pr['page']}#{rname}"
            for s in rec.get("status") or []:
                summary.setdefault(s, []).append(key)

    sha_src_after = sha256_file(src_path)
    sha_erased_after = sha256_file(erased_path)
    rep = {
        "command": "compose",
        "project": str(project.root),
        "erase_run": str(erase_run),
        "translation_source": translation_source,
        "pages": pages,
        "source_pdf": str(src_path),
        "source_sha256_before": sha_src_before,
        "source_sha256_after": sha_src_after,
        "source_unchanged": sha_src_before == sha_src_after,
        "erased_sha256_before": sha_erased_before,
        "erased_sha256_after": sha_erased_after,
        "erased_unchanged": sha_erased_before == sha_erased_after,
        "output_pdf": str(out_pdf),
        "size_rule": "원문 글자 높이 기준: 시작크기 = 원문 잉크 높이 / 글꼴 보정 배율, min = 시작크기 x 0.8 (한글 글자 높이가 원문의 80% 아래로 가지 않음). 잉크 높이를 모르면 min = max(원문pt x 0.8, min(6pt, 원문pt))",
        "status_summary": summary,
        "card_edit_notes": edit_notes,
        "reused_pages": list(reused or []),
        "composed_pages": list(pages if composed is None else composed),
        "pages_detail": page_recs,
    }
    write_json(run_dir / "report.json", rep)
    (run_dir / "source.sha256").write_text(
        f"before {sha_src_before}  {src_path.name}\nafter  {sha_src_after}  {src_path.name}\n", encoding="utf-8")
    ok = rep["source_unchanged"] and rep["erased_unchanged"]
    return run_dir, (0 if ok else 2)


def _pack_hint(file: str) -> str:
    """앱 글꼴(fonts/…)이 없으면 글꼴 설치 파일을 안내한다."""
    if not str(file).replace("\\", "/").startswith("fonts/"):
        return ""
    from app.font_files import pack_file_name

    return f" (글꼴 설치 파일 {pack_file_name()}을 설치하세요)"

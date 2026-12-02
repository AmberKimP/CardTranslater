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
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pymupdf

from app.jsonio import write_json
from app import report
from app.icons import style_for_compose as icon_style_for
from app.project import ensure_not_source, load_project, parse_page_spec, sha256_file
from app.erase_text import is_icon_line, split_bold_lines
from app.typeset_layout import (STATUS_OVERFLOW, STATUS_TAG_MISMATCH, check_tags, close_tags_per_line, join_lines_at,
                                 min_size_rule, parse_markup, strip_tags, two_line_sentences, wrap_sentence_fonts)
from app.font_files import resolve as resolve_font
from app.typeset import ROOT, TextStyle, TypesetResult, _bold_variant, finalize, typeset_region, typeset_tags
from app.typeset_ink import measure_source_ink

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
STATUS_MISSING_LINE = "읽지 못한 줄 있음 (지운 줄이 원문보다 많음)"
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
    return style_d, chosen, missing


def _tag_as_text(reg: dict, entry: dict | None = None) -> bool:
    """지우기가 단색 라벨을 못 찾아 글자 영역처럼 지운 태그 영역인가 (erase: tag_plain, 줄 모양 기록이 있음).
    넣을 번역이 없으면(태그가 없는 카드) 예전처럼 태그 방식(‘라벨 없음’): 글자 방식이면 ‘번역 없음’으로 알린다."""
    if entry is not None:
        ko = entry.get("ko")
        if not (any(str(t).strip() for t in ko) if isinstance(ko, list) else str(ko or "").strip()):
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
    rec.update(source_ink={"layout_lines": len(layout["lines"])}, draw_rect_pt=[round(v, 3) for v in rect])
    # 먼저 그리지 않고 해 본다: 원문 줄 자리에 다 들어가면 그대로 그리고, 넘치면 영역 전체에 줄여 넣는다
    # (넘친 글자를 버리면 카드에서 내용이 사라진다)
    dry = compose_layout_region(page, rect, text, style_d, layout, base_dir, entry.get("source"), draw=False,
                                src_page=src_page, para_breaks=para_breaks)
    fb = None
    # (아이콘 문단만 원본 그대로인 칸은 영역 전체에 줄여 넣지 않는다: 남긴 문단 위에 겹친다)
    if (dry is not None and dry.get("overflow_text") and int(style_d.get("rotate", 0)) % 360 == 0
            and not partial_keep):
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


def _compose_region_box(page: pymupdf.Page, src_page: pymupdf.Page, meta: dict, name: str, rect: pymupdf.Rect,
                        work: pymupdf.Rect | None, text, style_d: dict, tl: dict, entry: dict, base_dir: Path,
                        region_erase: dict | None, rec: dict) -> None:
    """영역 전체를 한 칸으로: 원본에서 잰 원문 잉크 높이·위치로 넣는다. 기록은 rec에."""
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
    if ink.bbox and style_d.get("align", "left") == "left":
        draw_rect.x0 = max(draw_rect.x0, ink.bbox[0])
    top = ink.lines[0][0] if ink.lines else None
    if top is not None and top < draw_rect.y0:
        draw_rect.y0 = top
    ink_h, pitch_ = ink.glyph_height, ink.line_pitch
    typ = (meta.get(TYPICAL_KEY) or {}).get(name)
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


def _compose_text_region(page: pymupdf.Page, src_page: pymupdf.Page, meta: dict, reg: dict, name: str,
                         entry: dict, style_d: dict, rect: pymupdf.Rect, work: pymupdf.Rect | None, tl: dict,
                         base_dir: Path, region_erase: dict | None, sentence_fonts: dict | None, rec: dict) -> None:
    """이름·본문 영역: 원문 줄 자리대로, 안 되면 영역 전체에 넣는다. 기록은 rec에."""
    text = entry.get("ko")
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
    partial_keep = bool(layout.get("keep_paragraphs"))
    if partial_keep:
        # 아이콘 문단만 원본 그대로: 남긴 줄(keep)은 지우지도 그리지도 않았다. 번역(남은 문단)은 남은 줄 자리에만 넣는다
        # (번역문·원문에는 남긴 문단이 빠져 있어 줄 수가 남은 줄과 맞는다. 남은 문단이 남긴 문단 자리로 밀려 올라가지 않는다)
        layout = {**layout, "lines": [ln for ln in layout.get("lines") or [] if not ln.get("keep_para")]}
    if layout.get("lines") and text and int(style_d.get("rotate", 0)) % 360 in (0, 180):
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
    _compose_region_box(page, src_page, meta, name, rect, work, text, style_d, tl, entry, base_dir, region_erase, rec)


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
        if reg.get("kind") == "tag_pills" and not _tag_as_text(reg, entry):
            _compose_tag_region(page, src_page, reg, entry, style_d, tl, base_dir, rec)
        elif reg.get("kind") == "tag_pills":  # 단색 라벨이 없어 글자처럼 지운 태그 영역: 글자 영역처럼 줄 자리에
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
    val = typical_glyph_heights([json.loads(f.read_text(encoding="utf-8")) for f in files])
    _TYPICAL_CACHE[str(meta_dir)] = (stamp, val)
    return val


def with_typical(metas: dict) -> dict:
    """{쪽: 메타}에 TYPICAL_KEY를 덧붙인 사본 (파일 전체에서 잰 값)."""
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


# ---------------------------------------------------------------- 그림 카드: 원문 줄 자리에 한 줄씩
SLOT_MIN_RATIO = 0.7
LAYOUT_ICON_SCALE = 1.3  # 줄 자리 배치에서 사전 기본 크기(1.1) 아이콘의 크기 (한글 글자 높이 대비)
_WORDY = re.compile(r"[가-힣A-Za-z]")  # 글자가 있는 줄 (기호·숫자·아이콘만 있는 줄은 크기를 정하지 않는다)  # 줄 자리에 넣을 때 원문 글자 높이의 70%까지 줄인다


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


def _layout_good_lines(layout: dict, source_text: str | None) -> list[dict] | None:
    """잡음 줄을 뺀 원문 줄 (색 강조·원문 줄·앞뒤 아이콘을 붙여서). 남는 줄이 없으면 None."""
    # 잡음 줄(테두리 조각 등 아주 낮은 줄)은 빼고, 남는 줄이 없으면 None (영역 전체 배치로)
    good = [ln for ln in layout["lines"] if ln["glyph_h_pt"] >= 2.5]
    if good:
        gmax = max(ln["glyph_h_pt"] for ln in good)
        good = [ln for ln in good if ln["glyph_h_pt"] >= 0.3 * gmax]
    if not good:
        return None
    # 아이콘 자리에서 잰 색은 <cN> 색이 아니다 (돌리기 전 페이지 좌표에서 아이콘 상자와 견준다)
    good = [{**ln, "accents": text_accents(ln, layout.get("icons") or [])} for ln in good]
    # 굵기를 다시 고른다: 지운 뒤에 고친 판단(획 두께로 굵은 줄 가리기)을 다시 지우지 않은 카드에도 쓴다
    split_bold_lines(good)
    src_of = _source_lines_for(good, source_text)
    good = order_tag_accents(swap_line_accents(good, src_of), src_of)
    if src_of:  # 줄마다 원문 (문장 묶음의 왼쪽 시작점을 잴 때 괄호로 시작하는 줄을 가린다)
        good = [{**ln, "_src": s} for ln, s in zip(good, src_of)]
    # 지운 줄 앞·뒤 아이콘은 그 줄의 일부: 줄 상자를 아이콘까지 넓힌다 (한글 줄 앞 아이콘을 원래 아이콘 자리에 그린다)
    return with_tall_lead_icons(with_edge_icons(good, layout.get("icons") or []), layout.get("icons") or [], good)


TALL_ICON_LINES = 1.5  # 줄 앞 아이콘 상자가 그 줄 글자 높이의 이 배보다 크면 두 줄에 걸친 아이콘으로 본다


def with_tall_lead_icons(lines: list[dict], icons: list[dict], orig: list[dict] | None = None) -> list[dict]:
    """두 줄에 걸친 큰 줄 앞 아이콘(SEV_07 모자 쓴 사람: 첫 줄 위에서 둘째 줄 아래까지)의 원래 높이(가운데 y)를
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
    return {**layout, "lines": flipped, "dividers_pt": [flip(d) for d in layout.get("dividers_pt") or []]}, pivot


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
    그 아이콘 줄은 이미 쪽에 그대로 있으니 다시 그리지 않는다 (SEV_07 1쪽: 큰 인물·주먹 그림 아래에 작게 한 번 더 그렸다)."""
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


def split_by_source(ko_lines: list[str], secs: list[dict]) -> tuple[list[list[str]], tuple] | None:
    """번역 줄을 묶음마다 이어진 덩어리로 나누는 가장 잘 맞는 방법과 그 어긋남 (_split_score). 묶음마다 적어도 한 줄.
    어긋남(튜플 차례)이 같으면 예전 규칙(assign_lines: 아래 묶음부터 원문 줄 수만큼)에 가까운 것. 나눌 수 없으면 None.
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

    def cost(j: int, a: int, b: int) -> tuple[int, int, int, int]:
        sig = sum(abs(wants[j].get(t, 0) - (pre[t][b] - pre[t][a])) for t in kinds)
        end = 0 if j == k - 1 or not src_end[j] or ends_ok[b - 1] else 1
        return sig, end, abs((b - a) - len(secs[j]["lines"])), abs((b - a) - base_len[j])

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
    # 줄)·묶음 앞 문장 끝·줄 수가 가장 잘 맞게 나눈다: SEV_07 1쪽은 번역이 한 줄 짧아 구분선 위 굵은 머리 줄이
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
    정해졌다 (SEV_07 1쪽 구분선 아래 문단: center 2·left 2). 고르게 맞은 쪽이 같으면 다수결, 그래도 같으면 left."""
    aligns = [ln.get("align", "left") for ln in src]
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
    ln0 = dict(src[0])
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
        slots.append(_line_slot(ctx, ln, ko, block_of.get(id(ln))))


def _slot_size_key(s: dict):
    """크기를 함께 맞출 묶음. 그림 아래 이름 조각은 그 줄의 조각끼리만 (좁은 이름 칸이 같은 묶음의 다른 줄까지
    작게 만들지 않게)."""
    return ("segment", id(s["ln"])) if s.get("mode") == "segment" else s["ln"]["_g"]


def _fit_slot_sizes(ctx: _LayoutCtx, slots: list[dict]) -> None:
    """1차: 그리지 않고 줄마다 맞는 크기 -> 같은 묶음은 가장 작은 크기로. 줄마다 size·dry(그리지 않은 결과)를 넣는다."""
    page = ctx.page
    fit_size: dict[int, float] = {}
    own: dict[int, float] = {}
    for i, s in enumerate(slots):
        d = typeset_region(page, s["r"], s["ko"], s["st"], top_anchor=s["top"], draw=False)
        if d.size:
            own[i] = d.size
            if _WORDY.search(re.sub(r"\[\[[^\]]*\]\]|</?(?:b|i|c\d+)>", "", s["ko"])):
                fit_size[_slot_size_key(s)] = min(fit_size.get(_slot_size_key(s), d.size), d.size)
    for i, s in enumerate(slots):
        ln, ko, r, st, top = s["ln"], s["ko"], s["r"], s["st"], s["top"]
        size = fit_size.get(_slot_size_key(s))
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


def _center_left_block(ctx: _LayoutCtx, slots: list[dict], paras: list[dict], has_keep: bool) -> None:
    """2차: 왼쪽 정렬 줄이 원문보다 짧으면 글 덩어리(영역의 왼쪽 정렬 줄 전부)를 원문 글 칸 가운데 쪽으로 같은 만큼 옮긴다.
    원문(일본어 등)은 글자가 넓어 줄이 칸을 꽉 채우는데 한글은 짧아져, 원문 줄 시작점에 맞추면 글이 왼쪽으로 쏠려 보인다.
    옮기지 않는 경우: 줄 앞에 지우지 않은 그림이 붙은 줄이 있을 때(그림과 글 사이가 벌어진다), 줄 수가 달라 묶음 안에서
    줄바꿈한 왼쪽 정렬 묶음이 있을 때(그 묶음과 시작점이 어긋난다), 넘친 줄이 있을 때.
    paras: 묶음 전체를 한 칸으로 넣을 것들 ({"st": 서식, ...}). 가운데 정렬 문단은 맞출 시작점이 없어 옮김을 막지 않는다
    (SEV_07 1쪽: 가운데 정렬 문단 사이 굵은 머리 줄 하나만 원문 왼쪽 끝에 붙어 2쪽과 달리 왼쪽으로 쏠렸다)."""
    group = [s for s in slots if s["st"].align == "left"]
    para_left = any(p_["st"].align == "left" for p_ in paras)
    if (ctx.auto_mode and ctx.pivot is None and ctx.style_d.get("block_center", True) and group and not para_left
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
      영역 서식 "block_center": false면 안 옮김)
    src_page: 원본 쪽. 주면 줄 앞 아이콘이 지워지지 않고 남았는지 지운 쪽과 견줘 본다 (남았으면 다시 그리지 않음).
    para_breaks: ②에서 정한 문단 나눔 (번역문의 빈 줄 뺀 줄 번호). 주면 줄 정렬 묶음(sentence_blocks)을 그 문단으로 나눈다.
    """
    rect = pymupdf.Rect(rect)
    good = _layout_good_lines(layout, source_text)
    if good is None:
        return None
    layout = {**layout, "lines": good}
    pivot = None
    if int(style_d.get("rotate", 0)) % 360 == 180:
        layout, pivot = _flip_layout(layout, rect)
    lines_all = layout["lines"]
    # 원본 그대로 남긴 줄(아이콘·숫자만 있는 줄, 원본 그대로 둔 문단)이 있는 칸: 글 덩어리를 옆으로 옮기지 않는다
    # (남긴 줄은 제자리에 있어 옮긴 줄과 시작점이 어긋난다)
    has_keep = bool(layout.get("keep_paragraphs")) or any(ln.get("keep") or ln.get("keep_para") for ln in lines_all)
    tag_errors, text = _prepare_text(text, source_text)
    ko_lines = [t.strip() for t in (text or "").split("\n") if t.strip()]
    # 문단이 시작하는 번역 줄 (ko_lines 번호): 사람이 정한 문단 나눔이 있을 때만
    para_starts: set[int] | None = None if para_breaks is None else {int(i) for i in para_breaks}
    icon_lines_out = False  # 아이콘 줄을 뺐으면 그 앞뒤 줄은 이어진 문장이 아니다 (두 줄 합치기 안 함)
    dropped = _drop_icon_lines(ko_lines, lines_all, para_starts, source_text)
    if dropped is not None:
        icon_lines_out = True
        ko_lines, lines_all, para_starts = dropped
        if not lines_all:
            return None
        layout = {**layout, "lines": lines_all}
    icon_fit = layout_icon_scales(layout, text, style_d.get("icon_scales"))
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
        icon_lines_out=icon_lines_out)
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
            paras.append({"mode": "paragraph", "r": r, "ko": "\n".join(kos), "st": st, "top": top})
            order.append(paras[-1])
    _fit_slot_sizes(ctx, slots)
    _center_left_block(ctx, slots, paras, has_keep)
    for it in order:
        if it.get("mode") in ("paragraph", "joined"):
            results.append((typeset_region(page, it["r"], it["ko"], it["st"], top_anchor=it["top"], draw=draw),
                            it["mode"]))
        else:
            _draw_slots(ctx, [it], results)
    return _layout_region_result(results, tag_errors, source_text, ko_lines, lines_all, secs, joined_note, seg_note,
                                 pivot)


# ---------------------------------------------------------------- 실행
def _render(page: pymupdf.Page, dpi: int, clip=None) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, clip=clip, alpha=False, colorspace=pymupdf.csRGB)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3).copy()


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

    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    ensure_not_source(run_dir / "x", src_path)

    if pages_spec:
        with pymupdf.open(src_path) as d:
            pages = parse_page_spec(pages_spec, d.page_count)
    else:
        run_info = json.loads((erase_run / "run.json").read_text(encoding="utf-8"))
        pages = list(run_info["pages"])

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

    from app import parallel

    out_pdf = run_dir / out_name
    ensure_not_source(out_pdf, src_path)
    sigs = _compose_sigs(project_dir, project, pages, metas, cards, sha_src_before, sha_erased_before)
    reuse = _reusable(Path(reuse_dir), out_name, pages, sigs) if reuse_dir else {}
    todo = [p for p in pages if p not in reuse]  # 바뀐 쪽만 새로 넣는다 (F19)
    new_pdf = run_dir / ".new.pdf" if reuse else out_pdf
    if reuse:
        _p("compose", 0, len(pages), f"바뀐 카드 {len(todo)}장만 다시 넣습니다 (그대로인 카드 {len(reuse)}장)")
    w = parallel.worker_count(len(todo), workers)
    t_start = time.monotonic()

    def serial():
        src_doc = pymupdf.open(stream=src_path.read_bytes(), filetype="pdf")
        er_doc = pymupdf.open(stream=erased_path.read_bytes(), filetype="pdf")
        try:
            return _compose_chunk(project_dir, project, src_doc, er_doc, todo, metas, cards, run_dir, new_pdf,
                                  _p, cancel)
        finally:  # 취소·오류 때도 닫는다
            src_doc.close()
            er_doc.close()
    if not todo:
        new_recs = []
    elif w <= 1:
        new_recs = serial()
    else:  # 작업 프로세스를 못 띄웠거나 합친 결과가 다르면 한 프로세스로 (결과는 같다)
        new_recs = parallel.run_or_fallback(
            lambda: _compose_parallel(project_dir, erase_run, todo, metas, cards, run_dir, new_pdf, w, _p, cancel),
            serial, run_dir)
    by_page = {r["page"]: r for r in new_recs}
    if reuse:
        _assemble_reused(pages, reuse, todo, new_pdf, out_pdf, Path(reuse_dir), run_dir)
        by_page.update({p: v["rec"] for p, v in reuse.items()})
    page_recs = [by_page[p] for p in pages]
    for r in page_recs:
        r["compose_sig"] = sigs[r["page"]]
    out = _compose_report(project, src_path, erase_run, erased_path, pages, page_recs, run_dir, out_pdf,
                          translation_source, edit_notes, sha_src_before, sha_erased_before,
                          reused=[p for p in pages if p in reuse], composed=todo)
    from app import runlog

    from app.applog import safe

    safe(runlog.log_compose, project.root.name, page_recs, time.monotonic() - t_start, w)
    return out


def _compose_sigs(project_dir, project, pages, metas, cards, sha_src, sha_erased) -> dict[int, str]:
    """쪽마다 결과를 정하는 재료 전부의 지문 {쪽: sha1}. 같으면 예전에 넣은 쪽을 그대로 쓴다 (F19).
    재료: 번역(고친 번역 반영), 지운 쪽 메타, 영역 서식·지우기 설정, 아이콘 설정·아이콘 그림 파일, 고른 글꼴·크기·정렬,
    쓰는 글꼴 파일(주·굵게·대체·이웃 굵기의 경로·크기·수정 시각),
    원본·지운 PDF 해시, 앱 버전."""
    import hashlib

    from app import font_plan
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
        text = json.dumps(blob, ensure_ascii=False, sort_keys=True, default=str)
        out[pno] = hashlib.sha1(text.encode("utf-8")).hexdigest()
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


def _compose_chunk(project_dir, project, src_doc, er_doc, pages, metas, cards, run_dir, out_pdf, _p, cancel) -> list:
    """pages에 한글을 넣어 out_pdf에 저장하고 쪽 PNG·비교 이미지(run_dir/compare)를 만든다. 쪽별 기록."""
    styles = {r.name: r.style for r in project.template.regions}
    icon_style = icon_style_for(project_dir)  # 게임 아이콘 사전 (영역 서식에 따로 적은 값이 우선)
    if icon_style:
        styles = {n: {**icon_style, **(s or {})} for n, s in styles.items()}
    region_erase = {r.name: r.erase for r in project.template.regions}
    from app import font_plan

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
        page_recs.append({"page": pno, "regions": rec, "timing": {"compose_s": round(time.monotonic() - t_page, 3)}})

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
            r = pymupdf.Rect(reg["rect_pt"])
            for lab in reg.get("tag_labels") or []:
                r |= pymupdf.Rect(lab["bbox_pt"])
            res_rect = page_recs[i]["regions"].get(reg["name"], {})
            for rr in res_rect.get("line_boxes_pt") or []:
                r |= pymupdf.Rect(rr)
            for t in res_rect.get("results") or []:
                if t.get("label_rect_pt"):
                    r |= pymupdf.Rect(t["label_rect_pt"])
            clip = pymupdf.Rect(r.x0 - 3, r.y0 - 3, r.x1 + 3, r.y1 + 3) & sp.rect
            img = report.side_by_side(_render(sp, 600, clip), _render(cp, 600, clip),
                                      (f"ORIGINAL p{pno} {sn} 600dpi", "COMPOSED"))  # 카드 전체와 같이 좌우로
            report.save(img, cdir / f"p{pno:03d}_{sn}.png")
        page_recs[i]["extracted_text"] = cp.get_text()
        page_recs[i].setdefault("timing", {})["render_s"] = round(time.monotonic() - t_page, 3)
    chk.close()
    return page_recs


def _compose_part(pages: list[int], k: int, project_dir: str, erase_run: str, metas: dict, cards: dict,
                  run_dir: str) -> list:
    """(작업 프로세스) 이어진 쪽 묶음 하나에 한글을 넣어 run_dir/.part-k.pdf에 쓴다 (PNG·비교 이미지는 run_dir에 바로).
    metas·cards는 이 묶음의 쪽 것만. 화면에서 취소하면 다음 쪽에서 멈춘다."""
    from app.parallel import tick_progress, worker_cancel
    from app.progress import ProgressEvent

    project = load_project(Path(project_dir))
    tick = tick_progress()
    src_doc = pymupdf.open(stream=project.source_pdf.read_bytes(), filetype="pdf")
    er_doc = pymupdf.open(stream=erased_pdf_path(Path(erase_run)).read_bytes(), filetype="pdf")
    try:
        return _compose_chunk(project_dir, project, src_doc, er_doc, pages, metas, cards, Path(run_dir),
                              Path(run_dir) / f".part-{k:03d}.pdf",
                              lambda stage, d, t, msg, page=None: tick(ProgressEvent(stage, d, t, msg, page)),
                              worker_cancel())
    finally:
        src_doc.close()
        er_doc.close()


def _compose_parallel(project_dir, erase_run, pages, metas, cards, run_dir, out_pdf, workers, _p, cancel) -> list:
    """쪽을 묶음으로 나눠 여러 프로세스로 한글을 넣고 한 PDF로 합친다 (쪽 순서 그대로)."""
    from app import parallel

    n = len(pages)
    parts = parallel.split(pages, workers * parallel.PARTS_PER_WORKER)
    _p("compose", 0, 2 * n, f"{n}쪽 한글 넣는 중 (동시에 {workers}개)")

    def on_tick(c: dict):  # 쪽마다 한글 넣기 + 미리보기 그림 두 단계
        a, b = min(c.get("compose", 0), n), min(c.get("render", 0), n)
        _p("compose", a + b, 2 * n, f"한글 넣기 {a}/{n}쪽 · 미리보기 {b}/{n}쪽 (동시에 {workers}개)")
    part_args = [(str(project_dir), str(erase_run), {p: metas[p] for p in part},
                  {p: cards[p] for p in part if p in cards}, str(run_dir)) for part in parts]  # 묶음마다 그 쪽 것만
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

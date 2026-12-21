"""영문 원문 카드의 글자·아이콘 크기를 원본에 맞추기 (app/typeset_source.py, 줄 다시 나누기)."""

from __future__ import annotations

import numpy as np
import pymupdf
import pytest
from PIL import Image

from app.typeset import ROOT, TextStyle, typeset_region
from app.typeset_slots import compose_layout_region, source_continues
from app.typeset_source import (free_bottom, is_latin_source, line_profile, same_size_heights, source_icon_heights,
                                with_source_sizes)

FONT = "fonts/notosanskr/NotoSansKR-Regular.ttf"
W, H = 200, 130
BODY = 10.0  # 원문 글자 크기 (pt)


@pytest.fixture
def icons(tmp_path):
    Image.new("RGBA", (40, 40), (20, 60, 200, 255)).save(tmp_path / "gem.png")
    return tmp_path


def _pages(lines, size=BODY, sizes=None, icon=None, extra=None):
    """(원본 쪽, 지운 쪽, 줄 모양). 줄 높이는 일부러 들쭉날쭉하게 적는다."""
    src, cl = pymupdf.open(), pymupdf.open()
    s, c = src.new_page(width=W, height=H), cl.new_page(width=W, height=H)
    out = []
    for k, t in enumerate(lines):
        fs = (sizes or [size] * len(lines))[k]
        y = 25 + 14 * k
        s.insert_text((10, y), t, fontsize=fs, fontname="tiro")
        x1 = 10 + pymupdf.get_text_length(t, "tiro", fs)
        out.append({"bbox_pt": [10, y - 0.7 * fs, x1, y + 0.22 * fs], "glyph_h_pt": fs * (0.46 if k % 2 else 0.68),
                    "cy_pt": y - 0.3 * fs, "color": "#000000", "stroke_color": None, "bold": False, "align": "left",
                    "accents": [], "weight": 0.1})
    lay = {"lines": out, "dividers_pt": [], "icons": []}
    if icon:
        s.draw_rect(pymupdf.Rect(icon), color=(0, 0, 1), fill=(0, 0, 1))
        lay["icons"] = [{"name": "gem", "bbox_pt": list(icon), "scale": 1.5, "ink_box": True}]
    for pg in (s, c):
        if extra:
            pg.draw_rect(pymupdf.Rect(extra), color=(0, 0, 0), fill=(0, 0, 0))
    s._keep, c._keep = src, cl  # 문서가 먼저 사라지지 않게
    return s, c, lay


def test_is_latin_source():
    assert is_latin_source("Draw [[gem]] <b>two</b> cards")
    assert not is_latin_source("カードを2枚引く draw")
    assert not is_latin_source("카드 draw two")
    assert not is_latin_source("[[gem]] +2")
    assert not is_latin_source(None)
    assert is_latin_source("Draw 2 cards・Gain 1")  # 가운뎃점·장음 부호는 일본어 글자가 아니다
    assert is_latin_source("Score ー 3 points")
    assert not is_latin_source("カード・draw two")


def test_line_profile_body_and_tall():
    ink = np.zeros((20, 60), bool)
    ink[8:14, :] = True  # 몸통
    ink[4:8, 10:16] = True  # 올림 획
    ink[14:17, 30:33] = True  # 내림 획
    assert line_profile(ink) == (6.0, 10.0, 14.0)
    assert line_profile(np.zeros((5, 5), bool)) is None


def test_same_size_heights():
    rows = [{"body": 4.3, "tall": 7.2, "src": "Blue birds fly"}, {"body": 4.4, "tall": 4.4, "src": "as we run over snow"},
            {"body": 3.2, "tall": 5.3, "src": "Little flavour text"}, {"body": 4.4, "tall": 4.4, "src": "NOTICE BOARD"},
            {"body": 6.6, "tall": 7.3, "src": "has -2"}]
    assert same_size_heights(rows) == [7.2, 7.2, 5.3, None, 7.2]


def test_same_body_lines_get_one_height_and_small_line_stays_small():
    lines = ["Blue birds fly high and dry", "we can see seven oceans now", "The small flavour text is here"]
    s, c, lay = _pages(lines, sizes=[10, 10, 7])
    got = with_source_sizes(c, s, lay, "\n".join(lines))
    a, b, d = [ln["glyph_h_pt"] for ln in got["lines"]]
    assert a == b and 6.0 <= a <= 7.5
    assert d == pytest.approx(0.7 * a, rel=0.1)
    assert lay["lines"][1]["glyph_h_pt"] == pytest.approx(4.6)  # 받은 메타는 그대로


def test_other_sources_are_untouched():
    s, c, lay = _pages(["Blue birds fly"])
    assert with_source_sizes(c, s, lay, "푸른 새가 난다") is lay
    assert with_source_sizes(c, s, lay, "青い鳥が飛ぶ") is lay
    assert with_source_sizes(c, None, lay, "Blue birds fly") is lay


def test_icon_keeps_source_height_when_text_shrinks(icons):
    s, c, lay = _pages(["Blue birds fly high"], icon=(120, 15, 132, 27))
    got = with_source_sizes(c, s, lay, "Blue birds fly high [[gem]]")
    h = source_icon_heights(got)["gem"]
    assert h == pytest.approx(12, abs=0.6)
    st = TextStyle(str(ROOT / FONT), size_pt=10, icons_dir=str(icons), icon_heights={"gem": h}, min_ratio=0.5, floor_pt=1)
    r = typeset_region(c, (10, 10, 100, 30), "파란 새가 높이 날아간다 [[gem]]", st)
    assert r.size < 10 and not r.overflow_text
    img = c.get_image_info()[0]["bbox"]
    assert img[3] - img[1] == pytest.approx(h, abs=0.05)


def test_icon_shrinks_only_when_it_would_overflow(icons):
    _s, c, _lay = _pages(["Blue"])
    st = TextStyle(str(ROOT / FONT), size_pt=10, icons_dir=str(icons), icon_heights={"gem": 40}, fixed_size_pt=10)
    r = typeset_region(c, (10, 10, 60, 30), "새 [[gem]]", st)
    assert not r.overflow_text
    img = c.get_image_info()[0]["bbox"]
    assert img[3] - img[1] < 20


def test_free_bottom_stops_at_art_and_other_regions():
    _s, c, _lay = _pages(["Blue"], extra=(0, 80, W, 81))
    assert free_bottom(c, 10, 150, 40, 120) == pytest.approx(79.5, abs=0.6)
    assert free_bottom(c, 10, 150, 40, 75) == 75
    assert free_bottom(c, 10, 150, 40, 120, [[0, 60, 100, 70]]) == 60


LONG = "푸른 새가 높이 날면 카드를 두 장 뽑고 나서\n한 장을 버린다. 그리고 한 번 더."
SRC = ["Blue birds fly high and dry", "then discard one of them."]


def _compose(extra=None, region_bottom=H - 2.0):
    s, c, lay = _pages(SRC, extra=extra)
    lay = with_source_sizes(c, s, lay, "\n".join(SRC))
    return compose_layout_region(c, (8, 12, 140, region_bottom), LONG, {"font": {"file": FONT}}, lay, ROOT, "\n".join(SRC),
                                 src_page=s)


def test_long_line_flows_into_free_room_at_source_size():
    r = _compose()
    assert r["size_pt"] == pytest.approx(r["start_size_pt"]) and "글자 축소" not in r["status"]
    assert "".join("".join(r["lines"]).split()) == "".join(LONG.split())
    assert len(r["lines"]) == 3 and r["line_boxes_pt"][-1][3] < H - 2


LIST_SRC = ["Draw two cards from the deck", "Discard one", "Shuffle again"]


def _compose_list(src, ko, style=None, **kw):
    s, c, lay = _pages(src)
    lay = {**with_source_sizes(c, s, lay, "\n".join(src)), **kw}
    return compose_layout_region(c, (8, 12, 140, H - 2.0), ko, {"font": {"file": FONT}, **(style or {})}, lay, ROOT,
                                 "\n".join(src), src_page=s)


@pytest.mark.parametrize("gap", ["\n\n", "\n"])
def test_items_without_periods_are_not_joined(gap):
    r = _compose_list(LIST_SRC, gap.join(["푸른 새가 높이 날면 카드를 두 장 뽑고 나서 하나", "한 장 버리기", "다시 섞기"]))
    assert r["size_pt"] == pytest.approx(r["start_size_pt"])  # 줄을 다시 나눴다
    assert r["lines"][-2:] == ["한 장 버리기", "다시 섞기"]


@pytest.mark.parametrize("gap,kw", [("\n\n", {}), ("\n", {"ko_breaks": [0, 1]})])
def test_blank_line_or_set_paragraph_is_not_joined_even_if_source_runs_on(gap, kw):
    r = _compose_list(SRC, gap.join(["푸른 새가 높이 날면 카드를 두 장 뽑고 나서 하나", "한 장 버리기"]), **kw)
    assert r["lines"][-1] == "한 장 버리기" and len(r["lines"]) == 3


def test_source_line_that_wrapped_is_joined():
    r = _compose_list(SRC, "푸른 새가 높이 날면 카드를 두 장 뽑고 나서 하나\n버린다")
    assert len(r["lines"]) == 2 and r["lines"][-1].endswith("버린다")


def test_source_continues():
    def ln(src, x1):
        return {"_src": src, "bbox_pt": [10, 0, x1, 8], "glyph_h_pt": 7}

    assert source_continues(ln("spend up to two, gaining 1 [[gem]]", 160), ln("and 1 [[gem]] for each", 120), 160)
    assert source_continues(ln("enemies in your row, where", 152), ln("X is the amount", 160), 160)
    assert not source_continues(ln("Draw two cards from the deck", 160), ln("Discard one", 70), 160)
    assert not source_continues(ln("Discard one", 70), ln("shuffle again", 80), 160)
    assert not source_continues(ln("enemies in your row.", 158), ln("then draw", 80), 160)


def test_paragraph_wrap_keeps_translation_lines_apart():
    r = _compose_list(LIST_SRC, "푸른 새가 높이 날면 카드를 두 장 뽑고 나서 하나\n\n한 장 버리기")  # 줄 수가 다르다
    assert r["line_modes"] == ["paragraph"] and r["lines"][-1] == "한 장 버리기"


def test_room_is_checked_over_the_width_a_centered_line_uses():
    src = ["Blue birds fly high", "and dry over the sea"]
    s, c, lay = _pages(src)
    lay = with_source_sizes(c, s, lay, "\n".join(src))
    dx = 50 - 8  # 가운데 정렬: 줄 자리는 원문 글보다 넓다
    for ln in lay["lines"]:
        x0, y0, x1, y1 = ln["bbox_pt"]
        ln.update(align="center", bbox_pt=[x0 + dx, y0, x1 + dx, y1])
    right = max(ln["bbox_pt"][2] for ln in lay["lines"])
    art = pymupdf.Rect(right + 5, 42, 190, 120)
    c.draw_rect(art, color=(0, 0, 0), fill=(0, 0, 0))
    ko = ("푸른 새가 높이 날면 한 장을 더 뽑고 나서 모두 섞고 나서 하나를 고르고 다시 한 장을 더 뽑고 나서 모두 섞고 나서 맨 위 카드를 앞면으로 놓고 끝낸다"
          "\n한 장을 버린다")
    r = compose_layout_region(c, (8, 12, 192, H - 2.0), ko, {"font": {"file": FONT}, "align": "center"}, lay, ROOT,
                              "\n".join(src), src_page=s)
    assert not any(pymupdf.Rect(b).intersects(art) for b in r["line_boxes_pt"])


def test_shrunk_text_with_fixed_icon_stays_in_box(icons):
    _s, c, _lay = _pages(["Blue"])
    st = TextStyle(str(ROOT / FONT), size_pt=12, icons_dir=str(icons), icon_heights={"gem": 16}, min_ratio=0.3, floor_pt=1)
    box = pymupdf.Rect(10, 10, 60, 30)
    r = typeset_region(c, box, "푸른 새가\n높이 [[gem]]", st)
    assert r.overflow_text or r.line_boxes[-1][3] <= box.y1 + 0.01
    assert not r.overflow_text  # 아이콘도 함께 줄이면 들어간다


def _upside_down(s, c, lay):
    """같은 카드를 180도 돌려 인쇄한 것. (원본 쪽, 지운 쪽, 쪽 좌표의 줄 모양)"""
    pages = []
    for pg in (s, c):
        doc = pymupdf.open()
        q = doc.new_page(width=W, height=H)
        q.show_pdf_page(q.rect, pg.parent, 0, rotate=180)
        q._keep = doc
        pages.append(q)

    def turn(b):
        return [W - b[2], H - b[3], W - b[0], H - b[1]]

    lines = [{**ln, "bbox_pt": turn(ln["bbox_pt"]), "cy_pt": H - ln["cy_pt"], "align": "right"} for ln in lay["lines"]]
    icons = [{**ic, "bbox_pt": turn(ic["bbox_pt"])} for ic in lay["icons"]]
    return *pages, {**lay, "lines": lines[::-1], "icons": icons}


def test_upside_down_region_is_measured_like_the_upright_one():
    s, c, lay = _pages(SRC, icon=(150, 15, 162, 27))
    up = with_source_sizes(c, s, lay, "\n".join(SRC))
    s2, c2, lay2 = _upside_down(s, c, lay)
    down = with_source_sizes(c2, s2, lay2, "\n".join(SRC), (W / 2, H / 2))
    for a, b in zip(up["lines"], down["lines"][::-1]):
        assert b["glyph_h_pt"] == pytest.approx(a["glyph_h_pt"], abs=0.2)
        assert H - b["cy_pt"] == pytest.approx(a["cy_pt"], abs=0.3)
    assert source_icon_heights(down)["gem"] == pytest.approx(source_icon_heights(up)["gem"], abs=0.2)


@pytest.mark.parametrize("ko", [LONG, LONG + " 푸른 새가 높이 날면 카드를 두 장 뽑는다." * 3])
def test_upside_down_region_keeps_size_and_loses_no_text(ko):
    from app import typeset_compose as tc

    s, c, lay = _upside_down(*_pages(SRC))
    reg = {"name": "본문", "rect_pt": [W - 140, 2, W - 8, H - 12], "text_layout": lay}
    rec = {"warnings": []}
    tc._compose_text_region(c, s, {"regions": [reg]}, reg, "본문", {"ko": ko, "source": "\n".join(SRC)},
                            {"font": {"file": FONT}, "rotate": 180}, pymupdf.Rect(reg["rect_pt"]), None, {}, ROOT,
                            None, None, rec)
    if ko == LONG:
        assert rec["size_pt"] == pytest.approx(rec["start_size_pt"]) and not rec["overflow_text"]
        assert "".join("".join(rec["lines"]).split()) == "".join(ko.split())
        assert all(b[1] >= 2 for b in rec["line_boxes_pt"])
    else:  # 원래 크기로 넘치면 지우기가 잰 크기로 돌아간다
        s1, c1, lay1 = _upside_down(*_pages(SRC))
        old = compose_layout_region(c1, reg["rect_pt"], ko, {"font": {"file": FONT}, "rotate": 180}, lay1, ROOT,
                                    "\n".join(SRC), src_page=s1)
        assert len(rec["overflow_text"]) <= len(old["overflow_text"])


@pytest.mark.parametrize("keep", [False, True])
def test_upright_region_retries_erase_sizes_before_giving_up(monkeypatch, keep):
    """바로 선 칸도 다시 잰 크기로 넘치면 지우기가 잰 크기로 한 번 더 해 본다 (영역 전체에 넣거나 넘친 채 그리기 전에)."""
    from app import typeset_compose as tc

    ko = LONG + " 푸른 새가 높이 날면 카드를 두 장 뽑는다." * 8
    s, c, lay = _pages(SRC)
    if keep:
        lay["keep_paragraphs"] = [1]  # 원본 그대로 둔 문단이 있는 칸: 영역 전체에 넣을 수 없다
    seen = []
    real = tc.compose_layout_region
    monkeypatch.setattr(tc, "compose_layout_region",
                        lambda *a, **k: seen.append(bool(a[4].get("source_sized"))) or real(*a, **k))
    reg = {"name": "본문", "rect_pt": [8, 12, 140, H - 12], "text_layout": lay}
    rec = {"warnings": []}
    tc._compose_text_region(c, s, {"regions": [reg]}, reg, "본문", {"ko": ko, "source": "\n".join(SRC)},
                            {"font": {"file": FONT}}, pymupdf.Rect(reg["rect_pt"]), None, {}, ROOT, None, None, rec)
    assert seen[0] and False in seen[1:]


def test_whole_region_fit_keeps_the_source_sizes_when_both_overflow(monkeypatch):
    """두 크기로 다 넘치면 영역 전체에 넣을 때 다시 잰 크기(원본 글자·아이콘 크기)를 쓴다 (지우기가 잰 크기로 돌아가지 않는다)."""
    from app import typeset_compose as tc

    ko = LONG + " 푸른 새가 높이 날면 카드를 두 장 뽑는다." * 8
    s, c, lay = _pages(SRC)
    got = []
    real = tc.compose_layout_region

    def overflowing(*a, **k):  # 미리 해 보면 두 크기 다 넘친다
        r = real(*a, **k)
        return {**r, "overflow_text": "넘친 글"} if r is not None and k.get("draw") is False else r

    monkeypatch.setattr(tc, "compose_layout_region", overflowing)
    monkeypatch.setattr(tc, "fit_whole_region", lambda *a, **k: got.append(bool(a[4].get("source_sized"))))
    reg = {"name": "본문", "rect_pt": [8, 12, 140, H - 12], "text_layout": lay}
    tc._compose_text_region(c, s, {"regions": [reg]}, reg, "본문", {"ko": ko, "source": "\n".join(SRC)},
                            {"font": {"file": FONT}}, pymupdf.Rect(reg["rect_pt"]), None, {}, ROOT, None, None,
                            {"warnings": []})
    assert got == [True]


def test_icons_of_other_sources_keep_their_source_height():
    s, c, lay = _pages(["Blue birds fly"], icon=(120, 15, 132, 27))
    got = with_source_sizes(c, s, lay, "青い鳥が飛ぶ [[gem]]")
    assert got["lines"] == lay["lines"] and not got.get("source_sized")
    assert source_icon_heights(got)["gem"] == pytest.approx(12)
    lay["icons"][0]["ink_box"] = False  # 사전 그림 틀로 잡은 상자에는 여백이 섞여 있다
    assert source_icon_heights(with_source_sizes(c, s, lay, "青い鳥が飛ぶ [[gem]]")) == {}


def test_icon_gives_way_when_text_would_shrink_much_more(icons):
    _s, c, _lay = _pages(["Blue"])
    kw = dict(size_pt=10, icons_dir=str(icons), icon_scale=1.1, min_ratio=0.3, floor_pt=1)
    box = (10, 10, 70, 30)
    r = typeset_region(c, box, "새가 난다 [[gem]]", TextStyle(str(ROOT / FONT), icon_heights={"gem": 30}, **kw))
    small = typeset_region(c, box, "새가 난다 [[gem]]", TextStyle(str(ROOT / FONT), **kw))
    assert r.size == pytest.approx(small.size)


def test_font_preview_uses_the_height_compose_uses(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS

    from app import font_plan, project

    s, c, lay = _pages(SRC, icon=(150, 12, 170, 45))  # 두 줄 높이의 아이콘: 글자로 재면 안 된다
    for ln in lay["lines"]:
        ln["bbox_pt"][2] = 172  # 줄 상자가 아이콘까지 닿는다
    s.parent.save(tmp_path / "src.pdf")
    (tmp_path / "cleared").mkdir()
    c.parent.save(tmp_path / "cleared" / "cleared.pdf")
    reg = {"name": "본문", "rect_pt": [8, 12, 190, 60], "text_layout": lay, "_out_idx": 0}
    monkeypatch.setattr(font_plan, "_region_meta", lambda *a: reg)
    monkeypatch.setattr(font_plan, "_raw_cards", lambda fd: {1: {"본문": {"source": "\n".join(SRC), "ko": LONG}}})
    monkeypatch.setattr(project, "load_project", lambda fd: NS(source_pdf=tmp_path / "src.pdf", template=NS(regions=[])))
    got = font_plan.preview_source(tmp_path, 1, "본문")
    want = with_source_sizes(c, s, lay, "\n".join(SRC))["lines"]
    assert got["glyph_h_pt"] == pytest.approx(np.median([ln["glyph_h_pt"] for ln in want]), abs=0.05)


def test_font_preview_survives_a_failed_remeasure(tmp_path, monkeypatch):
    """원본에서 다시 재다 실패해도 미리 보기는 지우기가 잰 글자 높이로 나온다."""
    from types import SimpleNamespace as NS

    from app import font_plan, project, typeset_source

    s, c, lay = _pages(SRC)
    s.parent.save(tmp_path / "src.pdf")
    (tmp_path / "cleared").mkdir()
    c.parent.save(tmp_path / "cleared" / "cleared.pdf")
    reg = {"name": "본문", "rect_pt": [8, 12, 190, 60], "text_layout": lay, "_out_idx": 0}
    monkeypatch.setattr(font_plan, "_region_meta", lambda *a: reg)
    monkeypatch.setattr(font_plan, "_raw_cards", lambda fd: {1: {"본문": {"source": "\n".join(SRC), "ko": LONG}}})
    monkeypatch.setattr(project, "load_project", lambda fd: NS(source_pdf=tmp_path / "src.pdf", template=NS(regions=[])))

    def boom(*a, **k):
        raise ValueError("재기 실패")

    monkeypatch.setattr(typeset_source, "with_source_sizes", boom)
    got = font_plan.preview_source(tmp_path, 1, "본문")
    assert got is not None
    assert got["glyph_h_pt"] == pytest.approx(np.median([ln["glyph_h_pt"] for ln in lay["lines"]]))


def test_no_free_room_shrinks_and_says_so():
    r = _compose(extra=(0, 45, W, 46))  # 원문 글 바로 아래에 구분선
    assert r["size_pt"] < r["start_size_pt"]
    assert "글자 축소" in r["status"] and len(r["lines"]) == 2
    assert r["line_boxes_pt"][-1][3] < 45


def test_turned_region_matches_source_lines_in_reading_order():
    from app.typeset_slots import _layout_good_lines

    _s, _c, lay = _upside_down(*_pages(SRC))
    got = sorted(_layout_good_lines(lay, "\n".join(SRC), turned=True), key=lambda ln: -ln["bbox_pt"][3])
    assert [ln["_src"] for ln in got] == SRC


def test_wrap_to_keep_size_never_grows_below_the_region(monkeypatch):
    """원문 줄이 칸 아래 끝까지 닿아도 줄을 나눠 넣을 자리가 칸 밖으로 늘어나지 않는다."""
    from types import SimpleNamespace as NS

    from app import typeset_slots as ts

    _s, c, _lay = _pages(["Blue"])
    rects = []

    def fake(page, r, ko, st, **kw):
        rects.append(pymupdf.Rect(r))
        return NS(size=5.0 if len(rects) == 1 else 9.0, overflow_text="")

    monkeypatch.setattr(ts, "typeset_region", fake)
    r = pymupdf.Rect(10, 10, 100, 40)
    st = TextStyle(str(ROOT / FONT), size_pt=10)
    sec = {"lines": [{"bbox_pt": [10, 30, 90, 40.2]}]}  # 원문 줄 아래 끝이 칸보다 조금 아래
    r2, _st2 = ts._wrap_to_keep_size(NS(page=c, pivot=None), sec, "푸른 새", r, st, 10, [], [])
    assert r2.y1 <= r.y1 and rects[-1].y1 <= r.y1


@pytest.mark.parametrize("turned", [False, True])
def test_noise_line_does_not_unpair_source_lines(monkeypatch, turned):
    """잡음 줄(테두리 조각 등 아주 낮은 줄)이 섞여도 원문 줄을 넣을 때처럼 맞춘다."""
    from app import typeset_source as tsrc

    s, c, lay = _pages(SRC)
    lay["lines"].insert(1, {**lay["lines"][0], "bbox_pt": [10, 30, 150, 31], "glyph_h_pt": 1.0})
    pivot = None
    if turned:
        s, c, lay = _upside_down(s, c, lay)
        pivot = (W / 2, H / 2)
    seen = []
    real = tsrc.same_size_heights
    monkeypatch.setattr(tsrc, "same_size_heights", lambda rows: seen.append([r["src"] for r in rows]) or real(rows))
    with_source_sizes(c, s, lay, "\n".join(SRC), pivot)
    assert sorted(seen[0]) == sorted(SRC) and (turned or seen[0] == SRC)


def test_noise_lines_chosen_before_measuring_stay_the_same_after():
    """다시 재 줄 높이가 바뀌어도 넣을 때 거르는 잡음 줄은 재기 전에 고른 것과 같다 (원문 줄과 맞춘 차례가 어긋나지 않게)."""
    from app.typeset_source import good_line_indices

    s, c, lay = _pages(SRC)
    before = good_line_indices(lay["lines"])
    sized = with_source_sizes(c, s, lay, "\n".join(SRC))
    assert sized.get("source_sized") and good_line_indices(sized["lines"]) == before
    low = [dict(ln) for ln in sized["lines"]]
    low[0]["glyph_h_pt"] = 0.1  # 다시 잰 높이가 무엇이든 재기 전에 고른 대로
    assert good_line_indices(low) == before
    assert good_line_indices([{k: v for k, v in ln.items() if k != "noise"} for ln in low]) != before

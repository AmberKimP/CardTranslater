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


def test_upside_down_region_is_not_remeasured(monkeypatch):
    from app import typeset_compose as tc

    s, c, lay = _pages(["Blue birds fly high"])
    called = []
    monkeypatch.setattr(tc, "with_source_sizes", lambda *a: called.append(1) or a[2])
    reg = {"name": "본문", "rect_pt": [8, 12, 190, 40], "text_layout": lay}
    for rot in (180, 0):
        rec = {"warnings": []}
        tc._compose_text_region(c, s, {"regions": [reg]}, reg, "본문", {"ko": "푸른 새", "source": "Blue birds fly high"},
                                {"font": {"file": FONT}, "rotate": rot}, pymupdf.Rect(reg["rect_pt"]), None, {}, ROOT,
                                None, None, rec)
        assert rec["lines"] == ["푸른 새"] and len(called) == (0 if rot else 1)


def test_no_free_room_shrinks_and_says_so():
    r = _compose(extra=(0, 45, W, 46))  # 원문 글 바로 아래에 구분선
    assert r["size_pt"] < r["start_size_pt"]
    assert "글자 축소" in r["status"] and len(r["lines"]) == 2
    assert r["line_boxes_pt"][-1][3] < 45

"""잉크 상자로 잰 아이콘: 사전 그림의 둘레 여백을 잘라 잉크만 잰 크기로, 두 줄에 걸친 줄 앞 아이콘은 원래 높이에.

SEV_07(T2) 2쪽: 지우기는 모자 쓴 사람을 잉크 상자(높이 11.76pt)로 쟀지만 사전 그림(110×133px)은 둘레에 투명 여백과
흐린 가장자리가 있어, 그림 전체를 그 높이로 그리면 잉크가 8pt쯤으로 작게 보였다. 또 줄 가운데에 그려 원본보다 3pt 위였다.
"""

from __future__ import annotations

import io

import pymupdf
from PIL import Image

from app.typeset import TextStyle, icon_ink_png, typeset_region
from app.typeset_compose import with_tall_lead_icons


def _icon(tmp_path, name="hat", size=(110, 133), ink=(20, 18, 100, 118)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(ink[0], ink[2]):
        for y in range(ink[1], ink[3]):
            im.putpixel((x, y), (20, 20, 20, 255))
    im.putpixel((5, 5), (200, 200, 150, 60))  # 흐린 가장자리 조각은 잉크가 아니다
    p = tmp_path / f"{name}.png"
    im.save(p)
    return p


def test_icon_ink_png_crops_transparent_margin(tmp_path):
    png, aspect = icon_ink_png(str(_icon(tmp_path)))
    assert png is not None and abs(aspect - 82 / 102) < 1e-6  # 잉크 80×100 + 둘레 1px
    assert Image.open(io.BytesIO(png)).size == (82, 102)


def test_icon_ink_png_keeps_full_frame_icon(tmp_path):
    png, aspect = icon_ink_png(str(_icon(tmp_path, ink=(0, 0, 110, 133))))
    assert png is None and abs(aspect - 110 / 133) < 1e-6


def _drawn_icon_box(tmp_path, ink_icons):
    _icon(tmp_path)
    doc = pymupdf.open()
    page = doc.new_page(width=120, height=60)
    st = TextStyle(font_file="fonts/notosanskr/NotoSansKR-Regular.ttf", icons_dir=str(tmp_path),
                   icon_scales={"hat": 2.5}, ink_icons=frozenset(ink_icons), fixed_size_pt=6)
    typeset_region(page, (5, 5, 115, 55), "[[hat]] 글", st)
    info = [i for i in page.get_image_info()]
    assert len(info) == 1
    return pymupdf.Rect(info[0]["bbox"])


def test_ink_icon_draws_only_ink_at_measured_height(tmp_path):
    plain = _drawn_icon_box(tmp_path, ())
    ink = _drawn_icon_box(tmp_path, ("hat",))
    assert abs(ink.height - plain.height) < 1e-3  # 높이(잰 크기)는 같다
    # 그림 전체(여백 포함)의 비 110:133이 아니라 잉크의 비 80:100으로: 잉크가 잰 높이를 다 채운다
    assert abs(ink.width / ink.height - 82 / 102) < 0.02 and abs(plain.width / plain.height - 110 / 133) < 0.02


def test_icon_size_reads_the_picture_once_until_it_changes(tmp_path, monkeypatch):
    """줄을 나눌 때 글자마다 폭을 잰다: 아이콘 그림을 매번 열면 한 칸에 1~2초가 걸렸다 (1.62.0 stalls)."""
    import os

    from app import typeset

    p = _icon(tmp_path)
    opened = []
    class Counting(typeset.pymupdf.Pixmap):  # 다른 곳의 isinstance(…, Pixmap)도 그대로 되게 갈래로
        def __init__(self, *a):
            opened.append(a)
            super().__init__(*a)

    monkeypatch.setattr(typeset.pymupdf, "Pixmap", Counting)
    m = typeset.FontMeasurer(TextStyle(font_file="fonts/notosanskr/NotoSansKR-Regular.ttf", icons_dir=str(tmp_path),
                                       fixed_size_pt=6))
    w, h = m.icon_size("hat", 6)
    for _ in range(50):
        assert m.icon_size("hat", 6) == (w, h)
    assert len(opened) == 1 and abs(w / h - 110 / 133) < 1e-6
    Image.new("RGBA", (40, 20), (0, 0, 0, 255)).save(p)  # 그림을 바꾸면 다시 잰다
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    w, h = m.icon_size("hat", 6)
    assert len(opened) == 2 and abs(w / h - 2) < 1e-6
    assert m.icon_size("nothing", 6)[0] == m.icon_size("nothing", 6)[1]  # 없는 그림은 정사각형


def _line(box, src, gh=4.08):
    return {"bbox_pt": list(box), "glyph_h_pt": gh, "_src": src}


def test_tall_lead_icon_center_goes_to_line_starting_with_it():
    lines = [_line((12.48, 82.56, 97.68, 87.12), "[[hat]] No Hero was detained"),
             _line((12.48, 88.08, 95.52, 93.84), "1 Guard in a random District.")]
    icons = [{"name": "hat", "bbox_pt": [12.48, 82.32, 21.84, 94.08], "scale": 2.882}]
    out = with_tall_lead_icons(lines, icons)
    # 아이콘 가운데(88.2)는 둘째 줄에 더 가깝지만 그 아이콘으로 시작하는 첫 줄에 붙인다
    assert out[0]["_lead_icon_at"] == ("hat", 12.48, (82.32 + 94.08) / 2) and "_lead_icon_at" not in out[1]


def test_small_lead_icon_is_not_marked():
    lines = [_line((12.0, 82.0, 90.0, 87.0), "[[coin]] Gain 2")]
    icons = [{"name": "coin", "bbox_pt": [12.0, 81.5, 17.0, 87.5], "scale": 1.4}]
    assert "_lead_icon_at" not in with_tall_lead_icons(lines, icons)[0]


def test_lead_icon_drawn_at_source_height_only_when_in_place(tmp_path):
    _icon(tmp_path)

    def icon_cy(at, align="left"):
        doc = pymupdf.open()
        page = doc.new_page(width=120, height=60)
        st = TextStyle(font_file="fonts/notosanskr/NotoSansKR-Regular.ttf", icons_dir=str(tmp_path),
                       icon_scales={"hat": 2.5}, fixed_size_pt=6, align=align, lead_icon_at=at)
        typeset_region(page, (5, 5, 115, 55), "[[hat]] 글", st, top_anchor=10)
        return pymupdf.Rect(page.get_image_info()[0]["bbox"])

    base = icon_cy(None)
    down = icon_cy(("hat", base.x0, (base.y0 + base.y1) / 2 + 3))
    assert abs((down.y0 + down.y1) / 2 - ((base.y0 + base.y1) / 2 + 3)) < 1e-3 and abs(down.x0 - base.x0) < 1e-3
    away = icon_cy(("hat", base.x0 - 10, (base.y0 + base.y1) / 2 + 3))  # 옆으로 멀리 간 줄(가운데 정렬 짧은 줄 등): 그대로
    assert abs(away.y0 - base.y0) < 1e-3
    other = icon_cy(("coin", base.x0, (base.y0 + base.y1) / 2 + 3))  # 다른 아이콘으로 시작하는 줄: 그대로
    assert abs(other.y0 - base.y0) < 1e-3


def test_tall_icon_taken_back_from_second_line_widened_by_edge_icons():
    """with_edge_icons가 아이콘 가운데에 가까운 둘째 줄을 아이콘까지 넓혔으면 되돌리고 아이콘으로 시작하는 첫 줄을 넓힌다."""
    from app.typeset_compose import with_edge_icons

    good = [_line((23.0, 82.56, 97.68, 87.12), "[[hat]] No Hero was detained"),
            _line((23.0, 88.08, 95.52, 93.84), "1 Guard in a random District.")]
    icons = [{"name": "hat", "bbox_pt": [12.48, 82.32, 21.84, 94.08], "scale": 2.882}]
    edged = with_edge_icons(good, icons)
    assert edged[1]["bbox_pt"][0] == 12.48 and edged[1].get("_lead_icon")  # 예전: 둘째 줄이 아이콘 자리에서 시작
    out = with_tall_lead_icons(edged, icons, good)
    assert out[1]["bbox_pt"][0] == 23.0 and not out[1].get("_lead_icon")
    assert out[0]["bbox_pt"][0] == 12.48 and out[0].get("_lead_icon") and out[0]["_lead_icon_at"][0] == "hat"


def test_ink_icon_names_only_ink_boxes_with_measured_size():
    from app.typeset_compose import ink_icon_names

    lines = [{"bbox_pt": [12, 80, 90, 85], "glyph_h_pt": 4.0}]
    lay = {"lines": lines, "icons": [
        {"name": "ink", "bbox_pt": [12, 79, 18, 86], "scale": 1.6, "ink_box": True},
        {"name": "tpl", "bbox_pt": [30, 79, 36, 86], "scale": 1.6, "ink_box": False},  # 사전 그림 틀로 잡은 상자
        {"name": "old", "bbox_pt": [40, 79, 46, 86], "scale": 1.6},  # ink_box를 적기 전에 지운 결과
        {"name": "mix", "bbox_pt": [50, 79, 56, 86], "scale": 1.6, "ink_box": True},
        {"name": "mix", "bbox_pt": [60, 79, 66, 86], "scale": 1.6, "ink_box": False},
        {"name": "far", "bbox_pt": [70, 20, 76, 27], "scale": None, "ink_box": True},  # 크기를 못 잼 (줄에서 멂)
    ]}
    assert ink_icon_names(lay) == frozenset({"ink"})


def test_refine_icon_boxes_reports_template_matched_boxes():
    """사전 그림으로 다시 잡은 상자는 사전 그림 틀 크기(여백 포함)라 matched에 넣는다 (잉크 상자가 아님)."""
    import numpy as np

    from app import icons

    tpl = np.zeros((20, 20, 4), np.uint8)
    tpl[4:16, 4:16] = (30, 30, 30, 255)
    tpl[8:12, 8:12] = (230, 60, 60, 255)
    img = np.full((60, 200, 3), 235, np.uint8)
    img[22:34, 52:64] = (30, 30, 30)
    img[26:30, 56:60] = (230, 60, 60)
    found = [("a", (52, 22, 64, 34), False)]
    matched: set = set()
    out, _ = icons.refine_icon_boxes(img, "x [[a]] y", found, [(22, 34, 12)], {"a": tpl}, matched=matched)
    assert matched and all(tuple(b) in matched for _n, b, _o in out)

"""영역 아래 끝에 잘린 글 줄까지 넓혀 지우고 넣기, 원문에 없는 카드 번호 줄 빼기, 읽지 않은 글 알림."""

from __future__ import annotations

from types import SimpleNamespace as NS

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw, ImageFont

from app import compose_check, erase, erase_text
from app.regions import RatioRect, Region, RegionTemplate

PAPER, INK, RED = (240, 232, 212), (40, 42, 40), (190, 80, 90)
W, H, SIZE, PITCH, TOP = 700, 640, 40, 62, 100
TEXTS = ["DRAW FIVE CARDS NOW", "KEEP ALL HOUSE CARDS", "ADD THEM TO HAND", "DISCARD THE REST"]


def _erase(lines, bottom, sources, more=(), label=None, protect=()):
    """글 줄들을 그린 카드 한 쪽을 지운다. bottom: 영역 아래 끝 (px). (결과, 원래 그림, 줄 상자들)."""
    im = Image.new("RGB", (W, H), PAPER)
    d, font, boxes = ImageDraw.Draw(im), ImageFont.load_default(SIZE), []
    for i, t in enumerate(lines):
        y = TOP + i * PITCH
        d.text((60, y), t, font=font, fill=INK, anchor="lt")
        boxes.append((60, y, 60 + int(font.getlength(t)), y + 30))
    if label:
        d.rectangle((200, 30, 500, 80), fill=RED)
        d.text((350, 55), label, font=ImageFont.load_default(32), fill=(255, 255, 255), anchor="mm")
    img = np.array(im)
    page = pymupdf.open().new_page(width=W * 0.24, height=H * 0.24)
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, W, H, img.tobytes(), 0))
    y0 = 20
    regs = [Region("본문", RatioRect(0.04, y0 / H, 0.92, (bottom - y0) / H)), *more]
    return erase.erase_page(page, RegionTemplate(regs, list(protect)), sources=sources), img, boxes


def _ink(img, box):
    x0, y0, x1, y1 = box
    return int((img[y0:y1, x0:x1].max(axis=2) < 110).sum())


def _mask_meta(r):
    return r.meta["regions"][0]["erase"]["text_mask"]


MID_THIRD = TOP + 2 * PITCH + 15  # 셋째 줄 가운데


def test_line_cut_by_the_region_bottom_is_erased_whole():
    r, _img, boxes = _erase(TEXTS, MID_THIRD, {"본문": "\n".join(TEXTS[:3])})
    assert all(_ink(r.cleaned, b) == 0 for b in boxes[:3])
    assert _ink(r.cleaned, boxes[3]) == _ink(_img, boxes[3])  # 원문에 없는 다음 줄은 그대로
    lay, tmm = r.meta["regions"][0]["text_layout"], _mask_meta(r)
    assert len(lay["lines"]) == 3 and lay["bottom_pt"] > lay["lines"][-1]["bbox_pt"][3]
    assert tmm["unread"] and tmm["missing_lines"] == 0  # 영역이 글보다 작다고 알린다


def test_region_that_covers_its_text_is_not_widened():
    r, _img, boxes = _erase(TEXTS[:3], TOP + 3 * PITCH, {"본문": "\n".join(TEXTS[:3])})
    assert all(_ink(r.cleaned, b) == 0 for b in boxes)
    assert "bottom_pt" not in r.meta["regions"][0]["text_layout"] and not _mask_meta(r)["unread"]


def test_widening_stops_at_another_region():
    below = Region("본문2", RatioRect(0.04, (MID_THIRD + 2) / H, 0.92, 0.2))
    r, _img, _b = _erase(TEXTS, MID_THIRD, {"본문": "\n".join(TEXTS[:3]), "본문2": TEXTS[3]}, more=[below])
    assert "bottom_pt" not in r.meta["regions"][0]["text_layout"]


def test_label_missing_from_the_source_is_reported():
    src = "\n".join(TEXTS[:2])
    r, img, _b = _erase(TEXTS[:2], TOP + 2 * PITCH, {"본문": src}, label="ON PLAY EFFECT")
    assert np.array_equal(r.cleaned[30:80, 200:500], img[30:80, 200:500])  # 원문에 없으니 지우지 않는다
    assert _mask_meta(r)["unread"]
    r, _img, _b = _erase(TEXTS[:2], TOP + 2 * PITCH, {"본문": "ON PLAY EFFECT\n" + src}, label="ON PLAY EFFECT")
    assert not _mask_meta(r)["unread"]


def test_unread_text_becomes_a_status_even_when_nothing_is_drawn():
    reg = {"erase": {"text_mask": {"unread": True}}}
    for drawn in (True, False):
        assert compose_check.issues(reg, {"drawn": drawn}) == [compose_check.STATUS_UNREAD]
    from app.qt.results import STATUS_TEXT
    from app.runlog import COMPOSE_PROBLEMS

    assert compose_check.STATUS_UNREAD in STATUS_TEXT and compose_check.STATUS_UNREAD in COMPOSE_PROBLEMS


def _line(x0, y, x1, gh, **kw):
    return {"bbox": [x0, y, x1, y + gh], "glyph_h": gh, "cy": y + gh / 2, **kw}


def test_card_number_missing_from_the_source_is_left_out():
    number = _line(1094, 58, 1176, 28, protected=True)
    label, icon, a, b = _line(477, 206, 772, 47), _line(327, 377, 593, 112), _line(101, 613, 1140, 51), _line(101, 688, 1136, 52)
    src = "プレイ時効果\n10[[coin]] [[book]]\nイベントカードを山札から５枚公開する\nその中にある生活か商売タグを\n持つカードをすべて手札に加える"
    assert erase._without_card_no([number, label, icon, a, b], src) == [label, icon, a, b]
    with_no = [number, label]
    assert erase._without_card_no(with_no, "A-065\nプレイ時効果") is with_no  # 카드 번호까지 읽은 원문
    body = [_line(100, 10, 600, 40, protected=True), _line(100, 80, 600, 40)]
    assert erase._without_card_no(body, "あいうえおかき\nさしすせそたち") is body  # 보호 영역에 걸친 본문 줄
    assert erase._without_card_no([number], "プレイ時効果") == [number]


def test_missing_line_in_the_middle_does_not_widen():
    cs = NS(new_img=np.zeros((2000, 1, 3)), crop=(0, 0, 2000, 2000), work_px={"본문": (0, 0, 1200, 500)})
    tr = NS(src="プレイ時効果\nイベントカードを引く\n持つカードを加える", picture_bg=False, flipped=False, lb=(0, 0, 1, 1),
            lb_region=(0, 0, 1, 1), name="본문", b=(0, 0, 1200, 500), oy0=0,
            lay={"lines": [_line(50, 100, 600, 50), _line(50, 190, 600, 50)]})
    assert erase._cut_line_box(tr, cs) is None  # 다음 줄 자리(280 언저리)가 아래 변에서 멀다
    tr.b = cs.work_px["본문"] = (0, 0, 1200, 300)
    assert erase._cut_line_box(tr, cs)[3] > 330
    cs.crop = (0, 0, 2000, 310)
    assert erase._cut_line_box(tr, cs) is None


def test_extra_lines_are_kept_for_the_unread_check():
    core = np.zeros((200, 400), bool)
    lines = [_line(20, 20, 200, 20), _line(20, 120, 380, 20)]
    tm = erase_text.TextMask(core.copy(), core, False, 0.0, 20.0)
    out = erase_text.match_source_lines(tm, {"lines": lines}, "あいうえおかきくけこさしすせそたち")
    assert [ln["bbox"] for ln in out["extra"]] == [[20, 20, 200, 40]]


@pytest.mark.parametrize("bottom", [None, 120.0])
def test_lines_below_the_region_are_placed_when_erase_widened(bottom):
    """지우기가 넓힌 줄(영역 아래 끝 밖)에도 번역이 제자리에 들어간다."""
    from app import typeset_compose

    seen = []
    layout = {"lines": [{}], **({"bottom_pt": bottom} if bottom else {})}

    def fake(_page, rect, *_a, **_k):
        seen.append(rect.y1)
        return {"warnings": []}

    old = typeset_compose.compose_layout_region
    typeset_compose.compose_layout_region = fake
    try:
        typeset_compose._compose_by_layout(None, None, pymupdf.Rect(0, 0, 100, 100), "글", {}, layout, {}, None, None, False,
                                           {"warnings": []})
    finally:
        typeset_compose.compose_layout_region = old
    assert set(seen) == {bottom or 100}


def test_no_unread_notice_when_nothing_is_left_below_the_widened_line():
    r, _img, boxes = _erase(TEXTS[:3], MID_THIRD, {"본문": "\n".join(TEXTS[:3])})
    assert all(_ink(r.cleaned, b) == 0 for b in boxes)
    assert "bottom_pt" in r.meta["regions"][0]["text_layout"] and not _mask_meta(r)["unread"]

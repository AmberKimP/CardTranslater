"""글자 곁의 그림 테두리·장식 줄·이름표 장식은 남기고 글자만 지우는지 (합성 그림)."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from app import erase, erase_text
from app.typeset_slots import _center_left_block

PAPER, INK = (250, 238, 205), (60, 45, 20)


def _glyphs(img, y, xs, h=24, color=INK):
    for x in xs:  # 획 두 개와 가로획으로 된 글자
        img[y:y + h, x:x + 4] = color
        img[y:y + h, x + 12:x + 16] = color
        img[y + h // 2:y + h // 2 + 4, x:x + 16] = color


def _paper(h=160, w=400):
    return np.full((h, w, 3), PAPER, np.uint8)


def test_picture_edge_right_above_title_is_not_erased():
    img = _paper()
    img[:44] = (90, 60, 40)
    img[44:50] = (225, 165, 50)  # 그림 아래 금색 테두리, 글자와 4px
    _glyphs(img, 54, range(100, 300, 24))
    tm = erase_text.text_mask(img, (10, 48, 390, 150))
    out, _used, _m = erase_text.fill_text(img, tm)
    assert tm.core.any() and np.array_equal(out[:50], img[:50])
    assert np.abs(out[54:80, 90:310].astype(int) - PAPER).max() < 20


def test_title_touching_ornate_rule_is_still_text():
    img = _paper(160, 600)
    xs = list(range(60, 540, 24))
    _glyphs(img, 60, xs, h=20)
    img[90:92, 40:560] = INK  # 제목 바로 밑 가는 줄
    plain = erase_text.text_mask(img, (5, 5, 595, 155)).core[58:82].sum()
    for x in (xs[2], xs[3], xs[9]):  # y·p·g의 꼬리가 줄에 닿는다
        img[78:91, x:x + 4] = INK
    tm = erase_text.text_mask(img, (5, 5, 595, 155))
    assert tm.core[58:78].sum() > 0.7 * plain * 20 / 24
    # 가운데 ▽와 양 끝 ◇가 있는 장식 줄은 남긴다
    img = _paper(160, 600)
    _glyphs(img, 40, xs, h=20)
    img[90:92, 40:560] = INK
    for i in range(10):
        img[92 + i, 285 + i:289 + i] = img[92 + i, 311 - i:315 - i] = INK
        img[86 + i, 24:34] = INK
        img[86 + i, 566:576] = INK
    assert not erase_text.text_mask(img, (5, 5, 595, 155)).core[80:].any()


def test_rule_touched_by_letter_is_bridged():
    img = _paper()
    img[80:82] = (110, 110, 140)
    mask = np.zeros(img.shape[:2], bool)
    mask[70:95, 190:205] = True
    filled = img.copy()
    filled[mask] = PAPER
    out = erase_text.bridge_rules(img, filled, mask, 20)
    assert np.array_equal(out, img)
    img[80:82, 200:] = PAPER  # 한쪽에만 있는 선은 잇지 않는다
    filled = img.copy()
    filled[mask] = PAPER
    assert np.array_equal(erase_text.bridge_rules(img, filled, mask, 20), filled)


def test_only_symmetric_band_ends_are_ornaments():
    keep = np.zeros((60, 300), bool)
    for x in (100, 130, 160, 180):
        keep[15:45, x:x + 20] = True
    keep[25:35, 20:30] = keep[25:35, 270:280] = True
    one = keep.copy()
    assert len(erase_text._drop_band_ornaments(keep, (0, 0, 300, 60))) == 2
    assert not keep[:, :90].any() and not keep[:, 210:].any() and keep[:, 100:200].any()
    one[:, 270:280] = False  # 한쪽에만 있으면 글자(문장 부호)일 수 있다
    before = one.copy()
    assert erase_text._drop_band_ornaments(one, (0, 0, 300, 60)) == [] and np.array_equal(one, before)


def test_partly_bold_source_makes_the_rest_regular():
    lines = [{"bold": True, "weight": 0.16, "glyph_h": 13.0}, {"bold": True, "weight": 0.19, "glyph_h": 13.0}]
    erase._bold_from_source("plain text\n<b>Phase:</b> more", lines)
    erase_text._even_bold(lines)
    assert [ln["bold"] for ln in lines] == [False, False]
    lines = [{"bold": True}, {"bold": False}]
    erase._bold_from_source("Title\n<b>sub</b>", lines)  # 줄 전체 표시만 있으면 표시 없는 줄은 잰 굵기 그대로
    assert [ln["bold"] for ln in lines] == [True, True] and "bold_src" not in lines[0]
    lines = [{"keep": True}, {"bold": False}, {"bold": True}]  # 아이콘만 있는 줄은 빼고 맞춘다
    erase._bold_from_source("[[coin]]\n<b>Head</b>\n<b>Phase:</b> more", lines)
    assert [ln.get("bold") for ln in lines] == [None, True, False]
    same = [{"bold": True}]
    erase._bold_from_source("plain", same)  # 표시가 없으면 잰 굵기 그대로
    assert same == [{"bold": True}]


def test_latin_source_block_is_not_moved():
    # 영문이면 배치 값을 보지 않고 바로 돌아온다 (ctx=None이면 옮기려 할 때 오류)
    _center_left_block(None, [{"st": type("S", (), {"align": "left"})()}], [], False, "Draw 1 card.\n[[coin]] gain")


def test_lines_outside_region_are_reported():
    from app import compose_check

    src = "[[coin]]\nあいうえお\nかきくけこ\nさしすせそ\n2"
    assert erase._missing_lines(src, [{}, {}, {"protected": True}, {"keep": True}]) == 1
    assert erase._missing_lines(src, [{}, {}, {}]) == 0 and erase._missing_lines(src, [{}, {}], kept=1) == 0
    assert erase._missing_lines(None, []) == 0
    assert erase._missing_lines("あいう\nA-065", [{}, {"protected": True}]) == 0  # 카드 번호까지 읽은 원문
    assert erase._missing_lines("あいう\nかきく", [{}, {"keep": True, "keep_para": True}]) == 0  # 일부러 남긴 문단
    reg = {"erase": {"text_mask": {"missing_lines": 1}}}
    assert compose_check.STATUS_NOT_ERASED in compose_check.issues(reg, {"drawn": True})
    assert compose_check.issues(reg, {"drawn": False}) == []


def test_band_label_keeps_its_own_colour_when_filled():
    img = _paper(200, 400)
    img[20:60, 60:340] = (185, 75, 90)  # 색 띠 이름표와 종이 위 본문이 한 영역에
    _glyphs(img, 28, range(120, 280, 24), color=(255, 255, 255))
    _glyphs(img, 110, range(60, 340, 24))
    mask = np.zeros(img.shape[:2], bool)
    mask[27:53, 119:281] = mask[109:135, 59:341] = True
    tm = erase_text.TextMask(mask, mask, False, 0.0, 24.0)
    for mode in ("solid", "pattern"):
        out, _u, _m = erase_text.fill_text(img, tm, mode)
        assert np.abs(out[30:50, 120:280].astype(int) - (185, 75, 90)).max() < 12
        assert np.abs(out[112:132, 62:338].astype(int) - PAPER).max() < 12


def test_line_ending_on_another_ground_keeps_that_ground():
    img = _paper(120, 420)
    img[:, 340:] = (120, 180, 230)  # 줄 끝이 걸친 다른 색 칸 (둘레의 30% 이하)
    clean = img.copy()
    _glyphs(img, 50, range(30, 400, 24))
    mask = np.zeros(img.shape[:2], bool)
    for x in range(30, 400, 24):
        mask[49:75, x - 1:x + 17] = True
    tm = erase_text.TextMask(mask, mask, False, 0.0, 24.0)
    for mode in ("solid", "pattern"):
        out, _u, _m = erase_text.fill_text(img, tm, mode)
        off = np.abs(out.astype(int) - clean).max(axis=2) > 40
        assert off[:, 360:].sum() < 40, mode


def test_line_ending_in_small_colour_box_keeps_the_box():
    for height in (36, 44, 60):  # 글자를 조금 넘는 색 칸에 줄 끝이 걸친다 (글자 찾기부터 이어서)
        img = _paper(200, 480)
        top = 52 - height // 2
        img[top:top + height, 330:440] = (120, 180, 230)
        clean = img.copy()
        for y in (40, 90, 130):
            _glyphs(img, y, range(30, 430 if y == 40 else 320, 24))
        tm = erase_text.text_mask(img, (5, 5, 475, 195))
        out, _u, _m = erase_text.fill_text(img, tm)
        off = (np.abs(out.astype(int) - clean).max(axis=2) > 40) & tm.mask  # 채운 자리만 본다 (글자 찾기는 다른 일)
        assert tm.mask[40:64, 345:430].any() and off[:, 345:430].sum() < 60, height


def test_keeping_band_ornaments_does_not_bring_back_other_pixels(monkeypatch):
    img = _paper(60, 300)
    core = np.zeros((60, 300), bool)
    for x in (100, 130, 160, 180):
        core[15:45, x:x + 20] = True
    core[25:35, 20:30] = core[25:35, 270:280] = True
    core[2:8, 280:298] = True  # 보호해서 지울 자리에서 뺀 카드 번호
    mask = core.copy()
    mask[2:8, 280:298] = False
    tm = erase_text.TextMask(mask, core, False, 0.0, 30.0)
    monkeypatch.setattr(erase_text, "band_around", lambda _img, _ln: [0, 10, 300, 60])
    assert erase_text.keep_band_ornaments(img, tm, [{}]) and len(tm.ornaments) == 2
    assert not tm.mask[:10].any() and not tm.mask[:, :90].any() and tm.mask[20:40, 100:120].all()


def test_line_tails_without_lines_is_empty():
    core = np.ones((20, 20), bool)
    assert not erase_text._line_tails(core, [], np.zeros((20, 20), bool)).any()


def test_dashes_around_band_text_and_close_letters_are_erased():
    keep = np.zeros((60, 300), bool)
    for x in (100, 130, 160, 180):
        keep[15:45, x:x + 20] = True
    keep[28:32, 20:40] = keep[28:32, 260:280] = True  # ‘- 글 -’
    assert erase_text._drop_band_ornaments(keep, (0, 0, 300, 60)) == []


def test_bold_marks_across_lines_and_outer_punctuation():
    lines = [{"bold": True}, {"bold": True}, {"bold": True}]
    erase._bold_from_source("<b>first line\nsecond line</b>。\nplain <b>word</b>", lines)
    assert [ln["bold"] for ln in lines] == [True, True, False]


def test_merged_bold_word_is_text_but_big_picture_is_not():
    def piece(x, w, h, color=INK, fill=0.5):
        mask = np.zeros((h, w), bool)
        mask[:, :max(1, int(w * fill))] = True
        return erase_text._Piece(mask, x, 50, np.array(color, np.float32), int(mask.sum()))

    letters = [piece(x, 12, 14) for x in range(4, 116, 8)]
    word = piece(120, 60, 14)  # 저해상도에서 한 덩어리로 붙은 굵은 낱말
    other = [piece(200, 60, 40), piece(200, 60, 14, color=(200, 60, 60)), piece(200, 60, 14, fill=1.0)]
    kept, _glyph, _lines = erase_text._drop_divider_parts(letters + [word] + other, [], (0, 0, 400, 120))
    assert len(kept) == len(letters) + 1 and any(c is word for c in kept)


def test_big_title_close_under_a_picture_is_filled_with_paper():
    """큰 제목이 그림 테두리에 4px로 붙으면 둘레의 35%가 그림이라 테두리 색이 제목 자리로 번졌다."""
    from PIL import Image, ImageDraw, ImageFont

    for size, thick in ((60, 8), (90, 8)):
        font = ImageFont.load_default(size)
        w, h, y = size * 12, size * 4, int(1.2 * size)
        im = Image.new("RGB", (w, h), PAPER)
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, w, y - thick - 1), fill=(90, 60, 40))
        d.rectangle((0, y - thick, w, y - 1), fill=(225, 165, 50))
        clean = np.array(im).astype(int)
        bold = size // 20  # 테두리 굵기만큼 내려 간격을 4px로 맞춘다
        x = size  # 테두리를 두른 글자끼리 붙지 않게 한 글자씩
        for ch in "HEAVY TITLE":
            d.text((x, y + 4 + bold), ch, font=font, fill=INK, anchor="lt", stroke_width=bold)
            x += int(font.getlength(ch)) + 3 * bold
        img = np.array(im)
        core = np.abs(img.astype(int) - clean).max(axis=2) > 30
        mask = cv2.dilate(core.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
        mask[:y] = False
        tm = erase_text.TextMask(mask, core, False, 0.0, 0.75 * size)
        out = erase_text.fill_text(img, tm)[0].astype(int)
        assert int(((np.abs(out - clean).max(axis=2) > 40) & mask).sum()) <= 40


def test_thin_line_on_the_region_edge_is_not_text():
    keep = np.zeros((120, 600), bool)
    keep[10:12, 20:580] = True  # 영역 위 끝이 그림 테두리를 2px 물었다
    keep[14:60, 100:112] = keep[10:12, 300:320] = True
    inbox = np.zeros_like(keep)
    inbox[10:110, 10:590] = True
    line = erase_text._edge_lines(keep, inbox, 60.0)
    assert line[10:12, 20:580].all() and not line[12:].any()
    keep[10:12] = False
    keep[10:12, 300:360] = True  # 글자 윗변만큼 짧은 줄은 글자다
    assert not erase_text._edge_lines(keep, inbox, 60.0).any()


def test_ornate_rule_in_a_low_title_region_is_kept():
    """제목만 두른 낮은 영역: 겹줄의 윗줄은 구분선, 아랫줄은 ▽·◇가 달려 영역 높이의 15%를 넘는다."""
    img = _paper(150, 640)
    _glyphs(img, 30, range(60, 560, 30), h=50)
    img[104:106, 60:580] = img[110:112, 40:600] = INK
    for i in range(14):  # 바깥 V는 아랫줄에 붙고, 안쪽 ▽는 떨어져 있다
        img[111 + i, 290 + i:292 + i] = img[111 + i, 350 - i:352 - i] = INK
    img[114, 306:336] = INK
    for i in range(8):
        img[114 + i, 306 + i:309 + i] = img[114 + i, 333 - i:336 - i] = INK
    tm = erase_text.text_mask(img, (5, 5, 635, 135))
    assert tm.core[30:80].any() and not tm.mask[100:].any()


def test_end_of_a_tall_band_is_not_a_letter():
    ground = np.zeros((200, 400, 3), np.float32) + PAPER
    ground[60:140, 40:360] = (185, 75, 90)
    med = np.zeros_like(ground) + PAPER
    med[60:140, 70:360] = (185, 75, 90)  # 배경 창이 띠보다 낮아 가운데만 띠 색이 됐다
    d = np.abs(ground - med).max(axis=2)
    end = erase_text._Piece(np.ones((80, 30), bool), 40, 60, np.array((185, 75, 90), np.float32), 2400)
    assert erase_text._ground_edge(ground, d, end, 40.0)
    assert not erase_text._ground_edge(ground, d, end, 80.0)  # 글자 크기인 조각은 건드리지 않는다
    letter = np.zeros_like(ground) + PAPER
    letter[60:140, 40:70] = INK
    d = np.abs(letter - PAPER).max(axis=2)
    assert not erase_text._ground_edge(letter, d, end._replace(color=np.array(INK, np.float32)), 40.0)


def test_one_noisy_pixel_does_not_become_a_spot():
    img = np.full((80, 200, 3), (50, 50, 55), np.uint8)
    mask = np.zeros((80, 200), bool)
    mask[25:55, 40:160] = True
    img[mask] = (240, 240, 240)
    img[24, 100] = (40, 40, 80)  # 지울 자리 바로 곁의 파란 잡음 한 점 (종이와 25 차이)
    out = erase_text.fill_text(img, erase_text.TextMask(mask, mask, False, 0.0, 30.0), "pattern")[0]
    assert np.abs(out[mask].astype(int) - (50, 50, 55)).max() <= 4
    assert np.array_equal(out[~mask], img[~mask])


def test_very_heavy_title_right_under_a_picture_is_found():
    from PIL import Image, ImageDraw, ImageFont

    size, bold = 60, 4
    font, w, y = ImageFont.load_default(size), size * 12, 72
    im = Image.new("RGB", (w, 240), PAPER)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, y - 1), fill=(90, 60, 40))
    clean = np.array(im).astype(int)
    x = size
    for ch in "HEAVY TITLE":
        d.text((x, y + 4 + bold), ch, font=font, fill=INK, anchor="lt", stroke_width=bold)
        x += int(font.getlength(ch)) + 3 * bold
    img = np.array(im)
    tm = erase_text.text_mask(img, (6, y, w - 6, 234))
    out = erase_text.fill_text(img, tm)[0].astype(int)
    assert int((np.abs(out - clean).max(axis=2) > 40).sum()) <= 40


def test_kept_card_number_is_not_drawn_again():
    lines = [{"protected": True}, {}]
    assert erase._kept_numbers("A-065\n\nプレイ時効果\n2[[coin]]", lines) == [0]
    assert erase._kept_numbers("プレイ時効果\n<b>A-065</b>", lines) == [1]
    assert erase._kept_numbers("20\nプレイ時効果", lines) == []  # 숫자만 있는 줄은 본문 수치일 수 있다
    assert erase._kept_numbers("A-065\nプレイ時効果", [{}, {}]) == []  # 보호하지 않은 번호는 지우고 다시 그린다
    assert erase._kept_numbers("プレイ時効果", lines) == []


def test_card_number_already_left_out_of_the_translation_keeps_the_body():
    from app.typeset_compose import _drop_kept_labels

    entry = {"source": "A-065\nプレイ時効果\n本文は"}
    body = "등장 효과\n카드를 한 장 뽑는다\n그리고 버린다"
    assert _drop_kept_labels(body, entry, None, [0])[0] == body
    assert _drop_kept_labels("A-065\n등장 효과\n카드를 뽑는다", entry, None, [0])[0] == "등장 효과\n카드를 뽑는다"


def test_dots_in_a_picture_are_not_found_as_a_title():
    img = _paper(200, 500)
    img[:80] = (90, 60, 40)
    for x in range(60, 440, 40):
        img[90:102, x:x + 12] = INK
    box = (5, 80, 495, 195)
    assert erase_text._text_mask(erase_text.paint_outside(img, box), box).core.any()  # 다시 찾으면 점이 잡히는 그림
    assert not erase_text.text_mask(img, box).core.any()


def test_region_without_source_is_still_matched():
    img = _paper(160, 500)
    _glyphs(img, 60, range(60, 440, 30), h=40)
    box, zone = (5, 5, 495, 155), np.zeros((160, 500), bool)
    for sources in (None, {}, {"b": None}, {"b": ""}):  # 원문을 읽기 전에 지울 때
        tm = erase_text.text_mask(img, box)
        tr = erase._TextRegion("b", "auto", box, 0, 0, 500, 160, img, box, box, box, zone, img, tm)
        tr.lay = {**erase_text.text_layout(img, tm, box), "edge_y": [5, 155]}
        erase._text_region_match(tr, {}, sources, None, {})
        assert len(tr.lay["lines"]) == 1


def test_label_that_looks_like_a_number_but_has_an_icon_is_dropped():
    from app.typeset_compose import _drop_kept_labels

    entry = {"source": "HP100 [[?]]\n本文はここ"}
    assert _drop_kept_labels("체력100 [[?]]\n본문은 이렇다", entry, None, [0])[0] == "본문은 이렇다"


@pytest.mark.parametrize("size,gap,bold", [(90, 3, 0), (90, 8, 4)])
def test_border_inside_the_region_edge_is_not_painted_over(size, gap, bold):
    """영역이 큰 제목 위 두꺼운 테두리를 12px 물면 종이색이 테두리를 덮었다. 글자가 든 색 띠는 테두리로 보지 않는다."""
    from PIL import Image, ImageDraw, ImageFont

    font, w, y = ImageFont.load_default(size), size * 12, 130
    im = Image.new("RGB", (w, 400), PAPER)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, y - 21), fill=(90, 60, 40))
    d.rectangle((0, y - 20, w, y - 1), fill=(225, 165, 50))
    clean = np.array(im).astype(int)
    x = size
    for ch in "HEAVY TITLE":
        d.text((x, y + gap + bold), ch, font=font, fill=INK, anchor="lt", stroke_width=bold)
        x += int(font.getlength(ch)) + 3 * bold
    img = np.array(im)
    tm = erase_text.text_mask(img, (21, y - 12, w - 21, y + 144))
    assert not tm.mask[:y].any()
    out = erase_text.fill_text(img, tm)[0].astype(int)
    assert int((np.abs(out - clean).max(axis=2) > 40).sum()) <= 40


def test_edge_frame_skips_a_band_that_holds_the_text():
    img = np.full((40, 80, 3), 240.0, np.float32)
    keep, inbox = np.zeros((40, 80), bool), np.zeros((40, 80), bool)
    inbox[2:38] = True
    img[2:8] = 50
    img[30:38] = 60  # 글자가 든 띠
    keep[33:36, 10:20] = True
    keep[14:20, 10:20] = True
    out = erase_text._edge_frame(img, np.array([240.0] * 3), keep, inbox)
    assert out[2:8].all() and not out[8:].any()

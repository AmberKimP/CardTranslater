"""한 줄 제목에서 놓친 글자를 되살리고, 지우지 못한 글자를 문제로 알린다 (app.erase_missed, compose_check)."""

from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from app import compose_check as cc
from app import erase_missed as em

INK, PLATE = (225, 222, 205), (30, 24, 24)
ALL = np.ones((90, 400), bool)
REGION = (20, 20, 380, 66)  # 그림에는 영역 둘레의 여유가 있다
BARS = [(100, 30, 104, 60), (112, 30, 130, 34), (112, 56, 130, 60), (138, 30, 142, 62), (150, 30, 168, 34), (150, 56, 168, 60)]


def _title(extra=()):
    """어두운 명판 위 밝은 획들. (그림, 획마다의 픽셀)"""
    img = np.full((90, 400, 3), PLATE, np.uint8)
    parts = []
    for x0, y0, x1, y1 in [*BARS, *extra]:
        m = np.zeros((90, 400), bool)
        m[y0:y1, x0:x1] = True
        img[m] = INK
        parts.append(m)
    return img, parts


def _tm(parts):
    core = np.any(parts, axis=0)
    return NS(core=core.copy(), mask=cv2.dilate(core.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool))


def test_title_units_only_for_one_line_of_words():
    assert em.title_units("가나 다") == pytest.approx(3.4) and em.title_units("<b>AB</b>") == 1.0
    assert not any(em.title_units(s) for s in (None, "", "가\n나", "[[coin]] 가", ["가"]))


def test_tall_stroke_dropped_at_the_region_edge_is_recovered():
    img, parts = _title()
    tm = _tm(parts[:3] + parts[4:])  # 키 큰 세로획 하나가 빠짐
    assert em.recover(img, tm, "가나다", ALL, REGION) > 0
    assert tm.core[parts[3]].all() and tm.mask[parts[3]].all()
    blocked = _tm(parts[:3] + parts[4:])
    assert em.recover(img, blocked, "가나다", ~parts[3], REGION) == 0  # 보호한 자리는 지우지 않는다
    assert em.recover(img, _tm(parts[:3]), "가\n나", ALL, REGION) == 0  # 한 줄 제목이 아니면 손대지 않는다


def test_last_pixels_of_a_stroke_already_being_erased():
    img, parts = _title()
    tm = _tm(parts)
    tm.mask[60:] = False  # 영역 끝에서 잘린 획 끝 2px
    assert em.recover(img, tm, "가나다", ALL, REGION) > 0 and tm.mask[parts[3]].all()


@pytest.mark.parametrize("box, color", [
    ((176, 10, 180, 80), INK),  # 줄 밖으로 길게 나간 선
    ((176, 32, 200, 58), INK),  # 글자보다 두꺼운 덩어리
    ((112, 63, 150, 66), INK),  # 줄 아래 끝의 명판 테두리
    ((176, 30, 180, 60), (170, 225, 150)),  # 색이 다른 테두리
    ((260, 30, 264, 60), INK),  # 글자에서 멀리 떨어진 것
])
def test_art_and_plate_rims_are_left_alone(box, color):
    img, parts = _title()
    x0, y0, x1, y1 = box
    img[y0:y1, x0:x1] = color
    tm = _tm(parts)
    em.recover(img, tm, "가나다", ALL, REGION)
    assert not tm.core[y0:y1, x0:x1].any()


def test_remaining_letters_are_noticed_even_if_never_selected():
    img, parts = _title()
    found = np.any(parts[:3] + parts[4:], axis=0)
    after = img.copy()
    after[found] = PLATE
    assert em.remains(img, after, found, "가나다", ALL, REGION)
    assert not em.remains(img, after, found, "가나다", ~parts[3], REGION)  # 일부러 남긴 자리
    after[parts[3]] = PLATE
    assert not em.remains(img, after, found, "가나다", ALL, REGION)


def test_light_background_like_the_letters_is_not_judged():
    img, parts = _title()
    img[~np.any(parts, axis=0)] = (190, 190, 180)
    found = np.any(parts[:3], axis=0)
    assert em.recover(img, _tm(parts[:3]), "가나다", ALL, REGION) == 0 and not em.remains(img, img, found, "가나다", ALL, REGION)


def test_within_drops_lines_that_are_not_in_the_source():
    core = np.zeros((90, 400), bool)
    core[30:60, 100:170] = core[70:74, 20:380] = True
    got = em.within(core, [{"bbox": [100, 30, 170, 60]}])
    assert got.sum() == 30 * 70


def test_title_found_again_must_fit_the_source():
    row = {"box": (100, 30, 170, 60)}
    assert em.fits_title([row], "가나다")
    assert not em.fits_title([row], "가나다라마바사") and not em.fits_title([row], "가")
    assert not em.fits_title([row, row], "가나다") and not em.fits_title([], "가나다")


def test_title_over_art_with_no_letters_found_is_erased():
    """명판 뒤로 밝은 그림 조각이 지나가 글자를 하나도 못 찾던 제목도 지운다."""
    from app import erase
    from app.erase_text import TextMask

    img, outline = np.full((90, 400, 3), PLATE, np.uint8), np.zeros((90, 400), np.uint8)
    for x in (100, 122, 144, 166):
        cv2.rectangle(outline, (x, 34), (x + 15, 54), 1, 2)
    letters = outline.astype(bool)
    img[letters] = INK
    empty = TextMask(np.zeros((90, 400), bool), np.zeros((90, 400), bool), False, 3.0)
    box = (20, 20, 380, 66)
    tr = NS(mode="auto", picture_tried=False, tm=empty, sub=img, lb_region=box, prot=~ALL, lb=box, core=box, look=img)
    erase._rescue_title(tr, "가나다")
    assert (tr.tm.core & letters).sum() >= 0.95 * letters.sum() and not (tr.tm.core & ~letters).any()
    tr.tm = TextMask(np.zeros((90, 400), bool), np.zeros((90, 400), bool), False, 3.0)
    erase._rescue_title(tr, "가나다라마바사아자차")  # 폭이 원문과 맞지 않으면 쓰지 않는다
    assert not tr.tm.core.any()


def test_title_region_misplaced_over_art_does_not_erase_the_art():
    """영역이 그림 위에 잘못 놓여 글자를 못 찾았을 때, 폭이 맞는 여러 색 그림 조각을 제목으로 보고 지우지 않는다."""
    from app import erase
    from app.erase_text import TextMask

    img, outline = np.full((90, 400, 3), PLATE, np.uint8), np.zeros((90, 400), np.uint8)
    colours = [(225, 222, 205), (40, 160, 220), (220, 60, 40), (90, 210, 80)]
    for x, c in zip((100, 122, 144, 166), colours):
        one = np.zeros((90, 400), np.uint8)
        cv2.rectangle(one, (x, 34), (x + 15, 54), 1, 2)
        img[one.astype(bool)] = c
        outline |= one
    empty = TextMask(np.zeros((90, 400), bool), np.zeros((90, 400), bool), False, 3.0)
    box = (20, 20, 380, 66)
    tr = NS(mode="auto", picture_tried=False, tm=empty, sub=img, lb_region=box, prot=~ALL, lb=box, core=box, look=img)
    erase._rescue_title(tr, "가나다")
    assert not tr.tm.core.any() and not tr.tm.mask.any()


def test_title_that_was_not_found_is_a_problem():
    reg = {"name": "제목", "text_layout": {"lines": []}, "erase": {"text_mask": {"few_text": True}}}
    assert cc.issues(reg, {"drawn": True, "lines": []}) == [cc.STATUS_NOT_ERASED]
    assert cc.issues(reg, {"drawn": False}) == []  # 한글을 넣지 않은 칸은 겹치지 않는다


def test_neighbour_outside_the_region_is_neither_erased_nor_reported():
    """영역 바로 밖의 같은 색 숫자는 옆 칸의 것이다: 지우지도, 남은 글자로 알리지도 않는다."""
    img, parts = _title([(176, 30, 180, 60)])
    region = (20, 20, 172, 66)
    title, beside = parts[:-1], parts[-1]
    tm = _tm(title[:3] + title[4:])
    assert em.recover(img, tm, "가나다라", ALL, region) > 0  # 안에서 빠진 획은 되살린다
    assert tm.core[parts[3]].all() and not tm.mask[beside].any()
    found = np.any(title, axis=0)
    after = img.copy()
    after[found] = PLATE
    assert not em.remains(img, after, found, "가나다라", ALL, region)
    assert em.remains(img, after, found, "가나다라", ALL, REGION)  # 영역 안이면 알린다


def test_bottom_stroke_mostly_below_the_region_is_recovered():
    """받침의 가로획이 영역 아래 끝에 걸쳐 절반 넘게 밖에 있어도 그 줄의 글자다."""
    img, parts = _title()
    tm = _tm(parts[:2] + parts[3:])
    assert em.recover(img, tm, "가나다", ALL, (20, 20, 380, 57)) > 0 and tm.mask[parts[2]].all()  # 56~60줄의 획
    tm = _tm(parts[:2] + parts[3:])
    assert em.recover(img, tm, "가나다", ALL, (20, 20, 380, 55)) == 0  # 통째로 밖


# ---------------------------------------------------------------- erase_page까지 이어서 (영역 상자가 전해지는지)

def _erase_title_card():
    """어두운 그림 카드의 한 줄 제목을 지운다. 영역 바로 밖에 같은 색 숫자가 있다."""
    import pymupdf

    from app import erase
    from app.regions import RatioRect, Region, RegionTemplate

    src = pymupdf.open()
    page = src.new_page(width=400, height=160)
    page.draw_rect(page.rect, color=None, fill=[c / 255 for c in PLATE])
    page.insert_text((60, 90), "攻撃強化", fontname="japan", fontsize=34, color=[c / 255 for c in INK])
    img = np.frombuffer(page.get_pixmap(alpha=False).samples, np.uint8).reshape(160, 400, 3).copy()
    ys, xs = np.nonzero(img[..., 0] > 120)
    x0, y0, x1, y1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    edge = int(x1) + 12
    cv2.putText(img, "3", (edge + 6, int(y1) - 2), cv2.FONT_HERSHEY_SIMPLEX, 1.0, INK, 3)
    doc = pymupdf.open()
    card = doc.new_page(width=400 * .48, height=160 * .48)
    card.insert_image(card.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, 400, 160, img.tobytes(), 0))
    box = (int(x0) - 12, int(y0) - 12, edge, int(y1) + 12)
    reg = Region(name="제목", kind="text", rect=RatioRect(box[0] / 400, box[1] / 160, (box[2] - box[0]) / 400, (box[3] - box[1]) / 160))
    r = erase.erase_page(card, RegionTemplate(regions=[reg], protect=[]), seed=1, sources={"제목": "攻撃強化"})
    return img, r.cleaned, edge, r.meta["regions"][0]["erase"]["text_mask"]


def test_erase_page_keeps_the_digit_next_to_the_title_region():
    img, out, edge, mask = _erase_title_card()
    assert out.shape == img.shape and np.array_equal(out[:, edge:], img[:, edge:])
    assert (out[:, :edge, 0] > 150).sum() == 0 and mask["leftover"] is False




def test_art_stuck_to_a_letter_and_rules_beside_a_full_title_are_kept():
    img, parts = _title([(130, 36, 136, 54), (60, 44, 80, 47), (190, 44, 210, 47)])  # 글자에 붙은 덩어리, 양옆 장식 줄
    img[30:60, 112:136] = INK
    tm = _tm(parts[:6])
    em.recover(img, tm, "가나", ALL, REGION)
    assert not tm.mask[parts[7]].any() and not tm.mask[parts[8]].any()
    blob = np.zeros((90, 400), bool)
    blob[38:52, 118:128] = True
    assert not tm.core[blob].any()


@pytest.mark.parametrize("draw", [
    lambda img: cv2.circle(img, (186, 46), 4, INK, -1),  # 오른쪽 •
    lambda img: cv2.circle(img, (86, 46), 4, INK, -1),  # 왼쪽 •
    lambda img: cv2.polylines(img, [np.array([[188, 36], [196, 46], [188, 56], [180, 46]])], True, INK, 2),  # ◇
    lambda img: (cv2.line(img, (180, 46), (196, 46), INK, 2), cv2.line(img, (188, 38), (188, 54), INK, 2)),  # +
])
def test_spaced_ornaments_beside_a_full_title_are_kept(draw):
    img, parts = _title()
    draw(img)
    tm = _tm(parts)
    assert em.recover(img, tm, "가나", ALL, REGION) == 0
    after = img.copy()
    after[np.any(parts, axis=0)] = PLATE
    assert not em.remains(img, after, np.any(parts, axis=0), "가나", ALL, REGION)


def test_stroke_right_next_to_a_full_title_is_still_a_letter():
    img, parts = _title([(172, 30, 176, 62)])  # 줄 끝에 붙은 세로획 (틈 4px)
    tm = _tm(parts[:6])
    assert em.recover(img, tm, "가나", ALL, REGION) > 0 and tm.core[parts[6]].all()


def test_frame_around_the_title_is_not_a_letter():
    """글자를 감싼 같은 색 테두리는 지우지도, 남은 글자로 알리지도 않는다."""
    img, parts = _title()
    cv2.rectangle(img, (96, 26), (171, 65), INK, 1)
    frame = img[..., 0] > 100
    letters = np.any(parts, axis=0)
    frame &= ~letters
    tm = _tm(parts[:3] + parts[4:])
    em.recover(img, tm, "가나", ALL, REGION)
    assert tm.core[parts[3]].all() and not (tm.core & frame).any()
    after = img.copy()
    after[letters] = PLATE
    assert not em.remains(img, after, letters, "가나", ALL, REGION)


def test_missed_boxy_letter_taller_than_the_line_is_still_a_letter():
    """国·口처럼 네 변이 이어진 글자가 줄보다 조금 높아도 테두리가 아니다."""
    img, parts = _title()
    cv2.rectangle(img, (178, 28), (211, 62), INK, 3)
    boxy = img[..., 0] > 100
    boxy &= ~np.any(parts, axis=0)
    tm = _tm(parts)
    em.recover(img, tm, "가나国", ALL, REGION)
    assert tm.mask[boxy].all()
    after = img.copy()
    after[np.any(parts, axis=0)] = PLATE
    assert em.remains(img, after, np.any(parts, axis=0), "가나国", ALL, REGION)


# ---------------------------------------------------------------- 명판 테두리 조각·납작한 장식 줄·내림 획
def _rimmed(rims):
    img, parts = _title()
    for x0, y0, x1, y1 in rims:
        m = np.zeros((90, 400), bool)
        m[y0:y1, x0:x1] = True
        img[m] = (111, 27, 23)
        parts.append(m)
    return img, np.any(parts, axis=0), np.any(parts[:len(BARS)], axis=0)


@pytest.mark.parametrize("rims", [[(21, 34, 24, 56)], [(300, 31, 334, 32)], [(21, 34, 24, 56), (300, 31, 334, 32)]])
def test_plate_rim_beside_a_title_does_not_widen_its_line(rims):
    img, core, letters = _rimmed(rims)
    assert np.array_equal(em.without_rims(img, core, "가나"), letters)
    assert em.without_rims(img, core, "가나\n다") is core  # 한 줄 제목만
    assert em.without_rims(img, core, "가나다라마바") is core  # 폭이 모자라면 글자일 수 있다


def test_coloured_word_beside_a_title_stays_in_its_line():
    img, core, _letters = _rimmed([(180, 32, 200, 60)])
    assert np.array_equal(em.without_rims(img, core, "가나"), core)


def test_flat_rules_beside_a_title_measured_too_narrow_are_kept():
    rules = [(60, 44, 80, 47), (190, 44, 210, 47)]
    for src, erased in (("가나다라", False), ("ー나다ー", True)):  # 원문 끝이 납작한 글자면 그것은 글자다
        img, parts = _title(rules)
        tm = _tm(parts[:6])
        em.recover(img, tm, src, ALL, REGION)
        assert [bool(tm.mask[p].any()) for p in parts[6:]] == [erased, erased]


@pytest.mark.parametrize("flipped", [False, True])
def test_flat_end_of_a_title_turned_upside_down_is_on_the_other_side(flipped):
    # 원문 첫 글자만 ‘ー’: 바로 선 칸이면 왼쪽 조각이, 180도 돌린 칸(그림은 돌리기 전)이면 오른쪽 조각이 그 글자다
    rules = [(60, 44, 80, 47), (190, 44, 210, 47)]
    img, parts = _title(rules)
    tm = _tm(parts[:6])
    em.recover(img, tm, "ー나다라", ALL, REGION, flipped)
    assert [bool(tm.mask[p].any()) for p in parts[6:]] == ([False, True] if flipped else [True, False])


def test_flat_stroke_of_a_missed_letter_is_still_recovered():
    img, parts = _title([(180, 30, 184, 50), (176, 56, 200, 59)])  # 세로획과 그 아래 납작한 획
    tm = _tm(parts[:6])
    em.recover(img, tm, "가나다", ALL, REGION)
    assert tm.core[parts[6]].all() and tm.core[parts[7]].all()


def test_tail_of_a_lone_descender_is_erased():
    from app import erase_text

    core = np.zeros((80, 300), bool)
    core[30:44, 20:260:8] = True
    core[30:56, 100:103] = True  # y의 꼬리: 줄 상자보다 12px 아래까지
    core[68:72, 200:204] = True  # 줄 밖의 다른 조각
    tm = erase_text.TextMask(core.copy(), core.copy(), False, 0.0, 14.0)
    lay = {"lines": [{"bbox": [20, 30, 254, 44], "glyph_h": 14.0, "align": "left"}], "dividers": []}
    erase_text.match_source_lines(tm, lay, "some words here")
    assert tm.mask[30:56, 100:103].all() and not tm.mask[68:72, 200:204].any()


def test_punctuation_and_colour_tags_at_the_ends_of_a_title():
    assert em._end_chars("<b>ー가나ー…</b>") == ("ー", "ー") and em._end_chars("…") == ("", "")
    img, core, _letters = _rimmed([(21, 34, 24, 56)])
    assert em.without_rims(img, core, "<c1>l</c1>가나") is core  # 다른 색 글자일 수 있다

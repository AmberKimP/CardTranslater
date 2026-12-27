"""테두리를 두른 띠·라벨 위 한 줄 글: 지운 뒤 테두리가 이어지고 얼룩이 남지 않는다 (합성 그림).
붙은 획 덩어리를 색 띠로 보지 않는지, 영역 끝을 넘은 글자 테두리까지 지우는지도 본다."""

from __future__ import annotations

import cv2
import numpy as np
import pymupdf
import pytest

from app import erase, erase_text
from app.erase_plate import fill_plate
from app.regions import RatioRect, Region, RegionTemplate

GROUND, RULE_COL, INK = (30, 34, 40), (120, 150, 140), (245, 245, 238)


def _letters(img, x0, y0, n=6, h=27, color=INK, step=24):
    for x in range(x0, x0 + n * step, step):  # 획 셋으로 된 글자
        img[y0:y0 + h, x:x + 4] = color
        img[y0:y0 + h, x + 13:x + 17] = color
        img[y0 + h // 2:y0 + h // 2 + 4, x:x + 17] = color


def _plate(busy: bool, notch: bool = False):
    """그림(또는 고른 어두운 바탕) 위의 띠: 위 테두리는 글자 윗부분을 지나고, 아래에는 두꺼운 색 막대가 있다."""
    rng = np.random.default_rng(3)
    img = np.full((110, 400, 3), 12, np.uint8)
    if busy:
        img[:] = cv2.resize(rng.integers(20, 160, (12, 40, 1), np.uint8), (400, 110), interpolation=cv2.INTER_CUBIC)[..., None]
    img[34:84, 20:380] = GROUND
    img[34:36, 20:380] = RULE_COL
    img[78:84, 20:380] = (200, 60, 50)
    if notch:  # 가운데가 비어 있는 막대
        img[78:84, 130:270] = (8, 8, 8)
    grain = cv2.GaussianBlur(rng.normal(0, 8, (110, 400)).astype(np.float32), (0, 0), 1.0)[..., None]
    img = np.clip(img + grain, 0, 255).astype(np.uint8)
    clean = img.copy()
    text = np.zeros_like(img)
    _letters(text, 128, 32)
    shadow = cv2.dilate(text.max(axis=2), np.ones((9, 9), np.uint8)) > 0
    img[shadow] = (14, 16, 19)  # 글의 그림자가 테두리를 덮는다
    img[text.max(axis=2) > 0] = INK
    return img, clean


def _erase(img, box, source="ABCDEF"):
    """그림 한 장짜리 PDF에서 box(px)를 영역으로 지운 (그림, 영역 메타)."""
    h, w = img.shape[:2]
    doc = pymupdf.open()
    page = doc.new_page(width=w * 0.24, height=h * 0.24)
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, w, h, np.ascontiguousarray(img).tobytes(), 0))
    x0, y0, x1, y1 = box
    reg = Region("이름", RatioRect(x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h))
    res = erase.erase_page(page, RegionTemplate(regions=[reg], protect=[]), sources={"이름": source})
    return res.cleaned, res.meta["regions"][0]


def _off(a, b, part):
    return np.abs(a[part].astype(int) - b[part]).max(axis=2)


def test_rules_behind_the_title_go_on_after_erasing():
    img, clean = _plate(False)
    out, _meta = _erase(img, (15, 22, 385, 90))
    assert (_off(out, clean, np.s_[37:78, 100:300]) > 45).mean() < 0.01, "글자나 얼룩이 남았다"
    assert (_off(out, clean, np.s_[34:36, 100:300]) < 45).all(), "위 테두리가 끊겼다"


def test_plate_over_a_picture_is_filled_with_its_own_ground():
    """그림 위의 라벨: 바깥 그림과 밝은 테두리의 색이 라벨 안으로 번진 채움을 띠 색으로 바꾼다."""
    img, clean = _plate(True)
    core = (img == INK).all(axis=2)
    mask = cv2.dilate(core.astype(np.uint8), np.ones((11, 11), np.uint8)).astype(bool)
    smeared = erase.stroke_fill(img, mask, seed=1)
    line = {"bbox": [128, 32, 265, 59], "glyph_h": 27.0, "color": "#f5f5ee"}
    out, _changed = fill_plate(img, smeared, mask, core, line, False)
    inner, rule = np.s_[37:70, 100:300], np.s_[34:36, 100:300]
    assert _off(smeared, clean, inner).max() > 45 and _off(smeared, clean, rule).max() > 45
    assert _off(out, clean, inner).max() < 30 and _off(out, clean, rule).max() < 45


def test_thick_bar_with_a_gap_is_not_drawn_across_the_gap():
    img, clean = _plate(False, notch=True)
    mask = np.zeros(img.shape[:2], bool)
    mask[30:82, 122:275] = True  # 지울 자리가 막대 높이까지 번졌다
    core = (img == INK).all(axis=2)
    filled = img.copy()
    filled[mask] = GROUND
    line = {"bbox": [128, 32, 265, 59], "glyph_h": 27.0, "color": "#f5f5ee"}
    out, _changed = fill_plate(img, filled, mask, core, line, False)
    assert (_off(out, clean, np.s_[78:84, 140:260]) < 60).all()
    assert (_off(out, clean, np.s_[34:36, 100:300]) < 45).all()


def test_text_on_a_picture_is_left_as_filled():
    rng = np.random.default_rng(5)
    img = cv2.resize(rng.integers(0, 255, (20, 60, 3), np.uint8), (400, 110), interpolation=cv2.INTER_CUBIC)
    mask = np.zeros(img.shape[:2], bool)
    mask[30:65, 120:280] = True
    line = {"bbox": [124, 34, 276, 61], "glyph_h": 27.0, "color": "#f5f5ee"}
    assert fill_plate(img, img.copy(), mask, mask, line, False) is None


def test_different_grounds_on_both_sides_are_not_blended():
    img = np.full((110, 400, 3), 30, np.uint8)
    img[:, 200:] = 200
    mask = np.zeros(img.shape[:2], bool)
    mask[30:65, 120:280] = True
    line = {"bbox": [124, 34, 276, 61], "glyph_h": 27.0, "color": "#ff0000"}
    assert fill_plate(img, img.copy(), mask, mask, line, False) is None


def test_joined_strokes_are_not_a_colour_band():
    """옆 글자와 붙은 납작한 획 덩어리를 색 띠로 보면 글자색이 배경이 되어 그 둘레 글자가 지워지지 않는다."""
    img = np.full((250, 360, 3), 8, np.uint8)
    for y in (60, 95, 130, 165):
        _letters(img, 40, y, n=11)
    x, y = 160, 165  # 폭 60, 높이 16: 두 글자의 아랫부분이 가로획으로 붙었다
    img[y - 1:y + 28, x - 6:x + 64] = 8
    img[y:y + 3, x + 2:x + 56:2] = 8
    img[y + 9:y + 25, x:x + 5] = INK
    img[y + 9:y + 25, x + 18:x + 23] = INK
    img[y + 9:y + 25, x + 36:x + 41] = INK
    img[y + 9:y + 25, x + 55:x + 60] = INK
    img[y + 21:y + 25, x:x + 60] = INK
    ink = (img == INK).all(axis=2)
    tm = erase_text.text_mask(img, (24, 40, 340, 230))
    assert (tm.mask & ink).sum() >= 0.98 * ink.sum()


def _band():
    img = np.full((110, 400, 3), 12, np.uint8)
    img[34:84, 20:380] = GROUND
    img[34:36, 20:380] = img[82:84, 20:380] = RULE_COL
    return img


def _refill(img, clean, core, line, flat, grow):
    """글이 있던 자리를 바르게 채운 그림에 fill_plate를 부른 결과 (띠로 보지 않으면 None)."""
    ink = np.abs(img.astype(int) - clean).max(axis=2) > 0
    mask = cv2.dilate(ink.astype(np.uint8), np.ones((grow, grow), np.uint8)).astype(bool)
    filled = np.where(mask[..., None], clean, img)
    return fill_plate(img, filled, mask, core, line, flat)


@pytest.mark.parametrize("flat", [True, False])
@pytest.mark.parametrize("width", [13, 17])
def test_thick_outline_does_not_come_back(width, flat):
    clean = _band()
    text = np.zeros_like(clean)
    _letters(text, 128, 45)
    core = text.max(axis=2) > 0
    img = clean.copy()
    img[cv2.dilate(core.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (width, width))) > 0] = (200, 40, 30)
    img[core] = INK
    out, _changed = _refill(img, clean, core, {"bbox": [128, 45, 265, 72], "glyph_h": 27.0, "color": "#f5f5ee"}, flat, 3)
    assert _off(out, clean, np.s_[:, :]).max() < 45


@pytest.mark.parametrize("flat", [True, False])
def test_ruby_in_another_colour_does_not_come_back(flat):
    clean = _band()
    img = clean.copy()
    _letters(img, 128, 50)
    core = (img == INK).all(axis=2)
    _letters(img, 150, 38, 8, 8, (230, 190, 60), 20)
    out, _changed = _refill(img, clean, core, {"bbox": [128, 50, 265, 77], "glyph_h": 27.0, "color": "#f5f5ee"}, flat, 5)
    assert _off(out, clean, np.s_[:, :]).max() < 45


@pytest.mark.parametrize("flat", [True, False])
def test_edge_between_two_close_grounds_is_not_blurred(flat):
    clean = _band()
    clean[36:82, 200:380] = (60, 60, 66)
    img = clean.copy()
    _letters(img, 128, 45)
    core = (img == INK).all(axis=2)
    line = {"bbox": [128, 45, 265, 72], "glyph_h": 27.0, "color": "#f5f5ee"}
    assert _refill(img, clean, core, line, flat, 5) is None


def test_ground_that_changes_slowly_is_still_a_plate():
    clean = _band()
    ramp = np.linspace(0, 1, 360)[None, :, None]
    clean[36:82, 20:380] = np.rint(np.array(GROUND) * (1 - ramp) + np.array((80, 80, 86)) * ramp)
    img = clean.copy()
    _letters(img, 128, 45)
    core = (img == INK).all(axis=2)
    line = {"bbox": [128, 45, 265, 72], "glyph_h": 27.0, "color": "#f5f5ee"}
    out, _changed = _refill(img, clean, core, line, False, 5)
    assert _off(out, clean, np.s_[36:82, 100:300]).max() < 15


def _outlined_title(ground_dark: bool):
    """테두리를 두른 흰 제목. 영역의 위 끝이 글자에 닿아 테두리가 영역 밖으로 나간다."""
    rng = np.random.default_rng(7)
    img = cv2.resize(rng.integers(90, 255, (9, 26, 3), np.uint8), (420, 140), interpolation=cv2.INTER_CUBIC)
    if ground_dark:
        img[20:110] = (28, 26, 30)
    shape = np.zeros(img.shape[:2], np.uint8)
    for x in range(90, 330, 40):
        cv2.line(shape, (x, 46), (x, 84), 1, 6)
        cv2.line(shape, (x, 64), (x + 24, 64), 1, 6)
        cv2.line(shape, (x + 24, 46), (x + 24, 84), 1, 6)
    if not ground_dark:
        img[cv2.dilate(shape, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))) > 0] = (28, 26, 30)
    img[shape > 0] = (240, 238, 235)
    return img, shape > 0


def test_outline_past_the_region_edge_is_erased():
    img, letters = _outlined_title(False)
    inbox = np.zeros(letters.shape, bool)
    inbox[42:110, 40:380] = True
    dark = (img.max(axis=2) < 60) & ~letters
    past = dark & ~inbox
    assert past.sum() > 200
    more = erase_text._outline_outside(img.astype(np.float32), letters & inbox, (letters | dark) & inbox, inbox)
    assert (more & past).sum() >= 0.95 * past.sum()
    assert not more[:30].any()  # 테두리 두께를 넘지 않는다
    tm = erase_text.text_mask(img, (40, 42, 380, 110))
    assert tm.busy and (tm.mask & past).sum() >= 0.95 * past.sum()


def test_dark_ground_is_not_an_outline():
    img, letters = _outlined_title(True)
    inbox = np.zeros(letters.shape, bool)
    inbox[42:110, 40:380] = True
    grown = cv2.dilate((letters & inbox).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & inbox
    assert not erase_text._outline_outside(img.astype(np.float32), letters & inbox, grown, inbox).any()

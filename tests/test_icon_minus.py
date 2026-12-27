"""아이콘 옆 ‘-1’의 빼기: 납작해서 숫자로 세지 않아 그림에도 글에도 남지 않던 것 (영문 카드 9쪽). 윗줄 글자 꼬리가 그림에 딸려 오던 것."""
from __future__ import annotations

import cv2
import numpy as np
import pytest

from app import icons
from app.icons_cells import cut_out, save_png

ICON = (150, 20, 201, 71)


def _card(minus: bool = True) -> np.ndarray:
    img = np.full((100, 260, 3), 235, np.uint8)
    cv2.rectangle(img, (150, 20), (200, 70), (90, 60, 40), -1)
    cv2.rectangle(img, (132, 28), (137, 64), (60, 40, 30), -1)  # 1
    if minus:
        cv2.rectangle(img, (110, 46), (124, 49), (60, 40, 30), -1)
    cv2.putText(img, "s", (50, 64), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (60, 40, 30), 3, cv2.LINE_AA)  # 앞 낱말
    return img


def test_minus_is_taken_with_the_digit():
    box = icons.absorb_number(_card(), ICON, "before", 2, sign="-")
    assert box is not None and 108 <= box[0] <= 111 and box[2] == 201


def test_number_stays_in_the_text_when_the_minus_is_not_seen():
    assert icons.absorb_number(_card(minus=False), ICON, "before", 2, sign="-") is None


def test_flat_piece_is_not_taken_without_a_minus():
    box = icons.absorb_number(_card(), ICON, "before", 1)
    assert box is not None and box[0] >= 130


def _saved(tmp_path, name: str, left: int) -> None:
    save_png(cut_out(_card(), (left, 20, 201, 71)), tmp_path / f"{name}.png")


def test_lost_minus_is_written_before_the_icon(tmp_path):
    _saved(tmp_path, "axe", 130)
    _saved(tmp_path, "axe_ok", 108)
    nums = {"axe": "-1", "axe_ok": "-1", "gone": "-1", "plus": "+1"}
    fix = lambda t: icons.add_lost_minus(t, nums, tmp_path)  # noqa: E731
    assert fix("이 적은 [[axe]]을 가진다") == ("이 적은 -[[axe]]을 가진다", 1)
    for text in ("[[axe_ok]]", "[[gone]]", "[[plus]]", "- [[axe]]", "−[[axe]]", "[[other]]", None):
        assert fix(text) == (text, 0), text
    assert icons.add_lost_minus("[[axe]]", None, tmp_path) == ("[[axe]]", 0)
    assert icons.add_lost_minus("[[axe]]", nums, None) == ("[[axe]]", 0)


@pytest.mark.parametrize("digit", list("0123456789"))
def test_digit_alone_is_not_read_as_a_minus(tmp_path, digit):
    img = np.full((100, 260, 3), 235, np.uint8)
    cv2.rectangle(img, (150, 20), (200, 70), (90, 60, 40), -1)
    cv2.putText(img, digit, (108, 64), cv2.FONT_HERSHEY_DUPLEX, 1.4, (60, 40, 30), 3, cv2.LINE_AA)
    save_png(cut_out(img, (104, 20, 201, 71)), tmp_path / "a.png")
    assert icons.add_lost_minus("[[a]]", {"a": f"-{digit}"}, tmp_path)[1] == 1


@pytest.mark.parametrize("inner", [True, False])
def test_minus_inside_a_badge_or_after_the_icon_is_not_doubled(tmp_path, inner):
    img = np.full((100, 260, 3), 235, np.uint8)
    if inner:  # 배지 안의 -1
        cv2.circle(img, (120, 50), 36, (60, 40, 30), 3)
        cv2.rectangle(img, (100, 48), (112, 51), (60, 40, 30), -1)
        cv2.rectangle(img, (122, 34), (127, 66), (60, 40, 30), -1)
        box = (82, 12, 159, 89)
    else:  # [아이콘]-1
        cv2.rectangle(img, (60, 20), (110, 70), (90, 60, 40), -1)
        cv2.rectangle(img, (120, 46), (134, 49), (60, 40, 30), -1)
        cv2.rectangle(img, (142, 28), (147, 64), (60, 40, 30), -1)
        box = (60, 20, 148, 71)
    save_png(cut_out(img, box), tmp_path / "a.png")
    assert icons.add_lost_minus("x [[a]]", {"a": "-1"}, tmp_path) == ("x [[a]]", 0)


@pytest.mark.parametrize("text", ["<b>-</b>[[axe]]", "-<b>[[axe]]</b>", "– [[axe]]", "<b>-1</b> [[axe]]"])
def test_minus_already_written_is_not_doubled(tmp_path, text):
    _saved(tmp_path, "axe", 130)
    assert icons.add_lost_minus(text, {"axe": "-1"}, tmp_path) == (text, 0)


def test_box_a_little_too_tight_keeps_the_rays():
    img = np.full((140, 140, 3), 235, np.uint8)
    cv2.circle(img, (70, 70), 24, (60, 40, 30), -1)
    for x, y in ((67, 28), (67, 102)):  # 위아래 햇살: 상자가 2px 좁다
        cv2.rectangle(img, (x, y), (x + 5, y + 9), (60, 40, 30), -1)
    alpha = cut_out(img, (44, 30, 97, 110))[:, :, 3]
    assert alpha[6:10, 24:30].max() == 255 and alpha[77:81, 24:30].max() == 255


def test_tail_of_the_line_above_is_not_cut_with_the_icon():
    img = _card()
    cv2.line(img, (158, 4), (163, 13), (60, 40, 30), 2)  # 윗줄 y의 꼬리: 아이콘과 떨어져 있고 상자 위로 이어진다
    alpha = cut_out(img, (150, 9, 201, 71))[:, :, 3]
    assert alpha[:11].max() < 128 and alpha[20:60, 10:50].min() > 128


def test_separate_part_inside_the_box_stays():
    img = _card()
    cv2.circle(img, (175, 13), 2, (60, 40, 30), -1)  # 아이콘 위의 점: 상자 안에 온전히 있다
    a = cut_out(img, (150, 9, 201, 71))[:, :, 3]
    assert a[4:12, 20:35].max() > 128

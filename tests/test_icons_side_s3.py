"""S3 (SEV_07 1쪽 본문): 글 두 줄 옆에 걸친 큰 아이콘, 영어 낱말 사이 아이콘, 큰 그림 줄, 카드 보기 ‘아이콘 추가’ 자리."""

from __future__ import annotations

import cv2
import numpy as np

from app import icons
from app.extract import SYSTEM_PROMPT
from app.icons_cells import _word_icon_cell
from app.icons_place import spaced_placeholder

LINE1 = "The Heroes collectively discard"
LINE2_L, LINE2_R = "2 more Trust", "Identify a Famous"
TAIL = ["Citizen in a random District.", "During this round, at least"]


def _card(picture_row: bool = True):
    """SEV_07 1쪽 본문을 흉내 낸 그림: (큰 그림 줄) / 왼쪽에 두 줄 높이 아이콘 + 글 두 줄(둘째 줄 가운데 ▸) / 글 두 줄."""
    img = np.full((520, 820, 3), (205, 235, 240), np.uint8)  # 누런 종이
    ink = (60, 60, 60)
    if picture_row:  # 글자보다 훨씬 큰 그림 둘 (초상 + 토큰)
        cv2.ellipse(img, (290, 80), (50, 68), 0, 0, 360, (40, 40, 40), -1)
        cv2.rectangle(img, (380, 14), (600, 150), (40, 70, 120), -1)
    y1, y2 = 215, 275  # 글 줄의 기준선
    cv2.putText(img, LINE1, (130, y1), cv2.FONT_HERSHEY_SIMPLEX, 1.25, ink, 3, cv2.LINE_AA)
    cv2.putText(img, LINE2_L, (130, y2), cv2.FONT_HERSHEY_SIMPLEX, 1.25, ink, 3, cv2.LINE_AA)
    (w_l, _), _b = cv2.getTextSize(LINE2_L, cv2.FONT_HERSHEY_SIMPLEX, 1.25, 3)
    ax = 130 + w_l + 18  # ▸ (글자만 한 검정 세모)
    tri = np.array([[ax, y2 - 30], [ax + 26, y2 - 15], [ax, y2]], np.int32)
    cv2.fillPoly(img, [tri], ink)
    cv2.putText(img, LINE2_R, (ax + 26 + 18, y2), cv2.FONT_HERSHEY_SIMPLEX, 1.25, ink, 3, cv2.LINE_AA)
    # 두 줄 높이의 아이콘 (모자 쓴 사람): 첫 줄 위에서 둘째 줄 아래까지, 모든 글자의 왼쪽
    cv2.rectangle(img, (40, 178), (100, 282), (50, 50, 50), -1)
    for i, t in enumerate(TAIL):
        cv2.putText(img, t, (130, 360 + 60 * i), cv2.FONT_HERSHEY_SIMPLEX, 1.25, ink, 3, cv2.LINE_AA)
    return img, (ax, y2 - 30, ax + 26, y2)


def _text(picture_row: bool) -> str:
    head = "[[?]][[?]]\n" if picture_row else ""
    return head + "\n".join([f"[[?]] {LINE1}", f"{LINE2_L} [[?]] {LINE2_R}"] + TAIL)


def _inside(box, want, tol=6) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(box, want))


def test_side_icon_does_not_merge_two_text_lines():
    img, _arrow = _card(picture_row=False)
    lines = [ln for ln in _text(False).split("\n") if ln.strip()]
    ink = icons._ink(img, img.shape[0] / len(lines) * 0.6)
    comps, rules = icons._text_components(ink)
    bands = icons._bands_text_first(comps, rules)
    assert len(bands) == len(lines)  # 아이콘이 두 줄을 한 띠로 붙이지 않는다 (예전: 3줄)
    side = icons._side_icons(comps, bands)
    assert len(side) == 1 and side[0][1] == 0  # 걸친 줄 중 맨 윗줄의 칸


def test_speck_bands_dropped_but_thin_single_glyph_line_kept():
    """잡티(글자보다 낮고 잉크가 적은 덩어리)만 있는 띠는 줄이 아니지만, 글자 높이의 가는 글자 하나(‘1’)만 있는 줄은 줄이다."""
    def letters(y, n, x0=20):  # 높이 30, 폭 18, 잉크 넓이 400인 글자 n개
        return [(x0 + 22 * i, y, 18, 30, 400) for i in range(n)]
    comps = letters(10, 12) + [(30, 70, 5, 30, 130)] + letters(130, 12) + [(300, 95, 6, 14, 50)]
    bands = icons._bands_text_first(comps)
    assert any(b0 <= 85 <= b1 for b0, b1 in bands)  # ‘1’ 줄 (가늘어 잉크는 보통 글자의 1/3)
    assert not any(b0 <= 102 <= b1 for b0, b1 in bands)  # 낮은 잡티 띠
    assert len(bands) == 3


def test_side_icon_and_arrow_between_words_are_found():
    for picture_row in (False, True):
        img, arrow = _card(picture_row)
        text = _text(picture_row)
        toks = [i for i, t in enumerate(icons.TOKEN_RE.finditer(text))]
        side_ti, arrow_ti = toks[-2], toks[-1]
        box, why = icons.locate(img, text, side_ti)
        assert box is not None, why
        assert _inside(box, (40, 178, 101, 283)), box  # 두 줄 높이 그대로 (줄 높이로 자르지 않음)
        box, why = icons.locate(img, text, arrow_ti)
        assert box is not None, why
        assert _inside(box, (arrow[0], arrow[1], arrow[2] + 1, arrow[3] + 1)), box  # 옆 낱말(Id…)이 아니라 ▸


def test_icon_only_line_missing_from_picture_is_not_put_on_a_text_line():
    """원문 첫 줄이 아이콘만 있는 줄인데 그림(지우기가 좁힌 상자)에는 그 줄이 없으면: 그 아이콘들을 글 줄의 글자에서 잡지
    않는다 (잡으면 지우기가 그 글 줄을 아이콘 줄로 보고 지우지 않았다: SEV_07 1쪽 mask_ratio 0.19 → 0.14).
    옆 아이콘·낱말 사이 아이콘은 그대로 찾는다."""
    img, arrow = _card(picture_row=False)
    text = _text(picture_row=True)
    assert icons.locate(img, text, 0)[0] is None and icons.locate(img, text, 1)[0] is None
    found = icons.icon_boxes(img, text)
    assert not any(only for _n, _b, only in found)  # 아이콘 줄 자리(지우기의 icon_rows)가 생기지 않는다
    assert [b for _n, b, _o in found][0][0] < 110  # 옆 아이콘


def test_word_icon_cell_groups_cells_by_word_gaps():
    # ‘2 more Trust ■ Identify’: 글자 칸 사이 3px, 낱말 사이 12px. 글자가 붙어 칸 수는 원문보다 적다
    cells = [(0, 0, 20, 30), (32, 0, 60, 30), (63, 0, 90, 30), (102, 0, 125, 30), (128, 0, 160, 30),
             (172, 0, 200, 30), (212, 0, 240, 30), (243, 0, 300, 30)]
    line = "2 more Trust [[?]] Identify"
    assert _word_icon_cell(cells, line, 0, 30.0) == (172, 0, 200, 30)
    assert _word_icon_cell(cells, "迷宮[[?]]を得る", 0, 30.0) is None  # 띄어 쓰지 않는 줄
    assert _word_icon_cell(cells, "2 more Trust[[?]] Identify", 0, 30.0) is None  # 아이콘이 낱말에 붙음
    even = [(i * 25, 0, i * 25 + 20, 30) for i in range(8)]  # 틈이 고르면 낱말을 못 가른다
    assert _word_icon_cell(even, line, 0, 30.0) is None


def test_insert_at_keeps_new_icon_between_words():
    # 같은 줄에 자리를 아는 토큰이 줄 맨 왼쪽(그림 x 13~115)에 있는데 원문에서는 ‘Trust’ 뒤: 예전에는 ‘Identi|fy’에 넣었다
    text = "x\n2 more Trust [[a]] Identify a Famous"
    at = icons.insert_at(text, (379, 252, 420, 303), {0: [13, 182, 115, 307]}, (834, 797), span=(13.0, 794.0))
    assert text[at - 1].isspace() or text[at].isspace() or at == len(text)
    assert not (text[at - 1].isalpha() and text[at].isalpha())
    # 일본어 줄은 그대로 글자 사이에 (띄어 쓰지 않음)
    jp = "AB[[?]]CD\nあいうえお"
    at = icons.insert_at(jp, (60, 52, 70, 68), {0: [100, 10, 120, 30]}, (300, 80), bands=[(10, 30), (50, 70)],
                         span=(20, 140))
    assert jp[:at].endswith(("あ", "い"))


def test_spaced_placeholder():
    assert spaced_placeholder("2 more Trust Identify", len("2 more Trust ")) == "[[?]] "
    assert spaced_placeholder("2 more Trust Identify", len("2 more Trust")) == " [[?]]"
    assert spaced_placeholder("あい", 1) == "[[?]]"
    assert spaced_placeholder("Gain more [[x]]", len("Gain more ")) == "[[?]]"  # 아이콘 토큰과는 붙여 둔다
    assert spaced_placeholder("Gain more\nC D", len("Gain more")) == " [[?]]"  # 줄 끝
    # 숫자·문장 부호 옆은 붙인 그대로 (‘2[[crate]]’ 꼴의 토큰이 많다)
    assert spaced_placeholder("Gain 3 more.", len("Gain 3")) == "[[?]]"
    assert spaced_placeholder("Gain more 2.", len("Gain more 2")) == "[[?]]"
    assert spaced_placeholder("Pay the 2 cost", len("Pay the ")) == "[[?]]"
    # 빈칸이 하나 섞인 일본어 줄은 띄어 쓰는 줄이 아니다
    assert spaced_placeholder("それをした場合 +2", len("それをした場合 ")) == "[[?]]"


def test_insert_at_allows_digit_and_punctuation_edges():
    """띄어 쓰는 영어 줄에서도 숫자 뒤·문장 부호 앞에는 넣을 수 있다 (‘Gain 2[[coin]].’). 막는 것은 라틴 글자 사이뿐."""
    text = "Gain 2."
    # 줄 폭 0~70에서 ‘2’와 ‘.’ 사이쯤(x 60)을 감쌈
    at = icons.insert_at(text, (58, 0, 64, 20), {}, (80, 20), span=(0.0, 70.0))
    assert text[:at] == "Gain 2"
    jp = "それをした場合 +2"  # 빈칸이 있어도 일본어 줄: 글자 사이에도 넣는다
    at = icons.insert_at(jp, (20, 0, 26, 20), {}, (200, 20), span=(0.0, 190.0))
    assert 0 < at < len("それをした場合")


def test_prompt_keeps_big_icon_rows_separate_and_keeps_arrow_glyphs():
    """아이콘만 있는 줄은 커도 읽는다. 위아래 줄의 아이콘은 하나로 합치지 않는다 (사용자 규칙)."""
    assert "card art, not text" not in SYSTEM_PROMPT and "Size does not matter" in SYSTEM_PROMPT
    assert "Never join an icon with the one above or below it" in SYSTEM_PROMPT
    assert "never as the ASCII >" in SYSTEM_PROMPT
    assert "IS text: keep it as its own line" in SYSTEM_PROMPT  # 아이콘 크기의 아이콘 줄([[?]] +2)은 그대로 글

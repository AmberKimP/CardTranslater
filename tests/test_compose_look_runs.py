"""번역 줄 수가 원문과 다른 칸: 색 띠 위 머리 줄과 본문의 서식이 섞이지 않는다.

결과 보기에서 본문의 마지막 두 줄을 한 줄로 이었더니 칸 전체가 첫 줄(붉은 띠 위 흰 굵은 글씨)의 서식으로 그려졌다.
"""

from __future__ import annotations

import pymupdf
import pytest

from app.typeset_compose import compose_layout_region

RECT = (18, 76, 161, 186)
HEAD = "효과 이름"
BODY = ["카드를 한 장 뽑는다", "이때 비용을 하나 줄인다", "(카드의 효과로 뽑았고", "그 카드가 함정이었다면", "차례를 더 하지 않는다)"]


def _ln(x0, y0, x1, y1, head=False):
    return {"bbox_pt": [x0, y0, x1, y1], "glyph_h_pt": 5.3, "color": "#fcfbf9" if head else "#242a23",
            "stroke_color": "#b95c63" if head else None, "stroke_pt": 0.5 if head else 0.0,
            "weight": 0.2 if head else 0.1, "bold": head, "align": "center", "accents": []}


def _layout(head_at=0):
    rows = [(58, 110, 123, 116), (29, 121, 148, 128), (51, 136, 125, 142), (52, 145, 124, 151), (57, 154, 119, 160)]
    lines = [_ln(*b) for b in rows]
    if head_at == 0:
        lines.insert(0, _ln(62, 93, 115, 99, True))
    else:  # 본문 가운데의 머리 줄
        lines[head_at] = _ln(*rows[head_at], True)
    return {"lines": lines, "dividers_pt": [], "icons": []}


def _compose(ko, layout, breaks=None):
    """(기록, {그린 글: 색들})."""
    doc = pymupdf.open()
    page = doc.new_page(width=180, height=200)
    rec = compose_layout_region(page, RECT, "\n".join(ko), {}, layout, para_breaks=breaks)
    colors: dict[str, set] = {}
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            text = "".join(sp["text"] for sp in ln["spans"])
            colors.setdefault(text, set()).update("#%06x" % sp["color"] for sp in ln["spans"])
    return rec, colors


def _color_of(colors, word):
    got = set().union(*(c for t, c in colors.items() if word in t))
    assert got, (word, colors)
    return got


@pytest.mark.parametrize("breaks", [None, [], [1]])
def test_joining_body_lines_keeps_head_and_body_styles(breaks):
    ko = [HEAD] + BODY[:3] + [BODY[3] + " " + BODY[4]]
    rec, colors = _compose(ko, _layout(), breaks)
    assert rec["line_modes"] == ["slot", "paragraph"] and not rec["overflow_text"]
    assert "#fcfbf9" in _color_of(colors, "이름")
    for w in ("뽑는다", "비용을", "함정이었다면"):
        assert _color_of(colors, w) == {"#242a23"}
    assert rec["line_boxes_pt"][1][1] > 104  # 본문은 띠 바로 아래가 아니라 원문 본문 첫 줄 자리에서


def test_splitting_a_body_line_does_not_give_it_the_head_style():
    rec, colors = _compose([HEAD, "카드를 한 장", "뽑는다"] + BODY[1:], _layout())
    assert rec["line_modes"] == ["slot", "paragraph"]
    assert _color_of(colors, "카드를") == {"#242a23"}


def test_head_in_the_middle_keeps_its_own_line():
    ko = [BODY[0] + " " + BODY[1], HEAD, BODY[3], BODY[4]]
    rec, colors = _compose(ko, _layout(head_at=2))
    assert rec["line_modes"] == ["paragraph", "slot", "slot", "slot"]
    assert "#fcfbf9" in _color_of(colors, "이름") and _color_of(colors, "함정이었다면") == {"#242a23"}


def test_long_head_is_not_cut_off():
    """나눈 머리 줄 자리에 글이 다 들어가지 않으면 나누지 않는다 (넘친 글자를 버리지 않는다)."""
    rows = [(30, 93, 75, 99)] + [(30, 110 + 10 * k, 145, 116 + 10 * k) for k in range(4)]
    lay = {"lines": [_ln(*b, k == 0) for k, b in enumerate(rows)], "dividers_pt": [], "icons": []}
    for breaks in (None, [1]):
        rec, _colors = _compose(["효과 이름이 조금 길어진 머리 줄입니다 그리고 더"] + BODY[:3], lay, breaks)
        assert not rec["overflow_text"]


@pytest.mark.parametrize("breaks", [None, []])
def test_joining_across_a_style_change_does_not_shift_the_accent_style(breaks):
    """본문 줄과 강조 줄을 이으면 그다음 본문 줄이 강조 줄 자리로 밀려 강조 서식을 받지 않는다."""
    lay = {"lines": [_ln(40, 100 + 10 * k, 140, 106 + 10 * k, k == 1) for k in range(4)], "dividers_pt": [],
           "icons": []}
    rec, colors = _compose(["첫째 줄과 둘째 줄을 이은 글 하나", "셋째 줄의 글", "넷째 줄의 글"], lay, breaks)
    assert _color_of(colors, "셋째") == {"#242a23"}


@pytest.mark.parametrize("breaks", [None, [], [1], [2], [1, 2]])
def test_short_accent_line_does_not_shift_even_with_paragraph_marks(breaks):
    boxes = [(40, 140), (40, 70), (40, 140), (40, 140)]
    lay = {"lines": [_ln(a, 100 + 10 * k, b, 106 + 10 * k, k == 1) for k, (a, b) in enumerate(boxes)],
           "dividers_pt": [], "icons": []}
    rec, colors = _compose(["첫째 둘째 이음", "셋째 줄의 글은 길다", "넷째 줄의 글은 길다"], lay, breaks)
    assert _color_of(colors, "셋째") == {"#242a23"}


@pytest.mark.parametrize("head,width", [("플래시", 15), ("전투 시작", 20)])
def test_very_short_head_keeps_its_style(head, width):
    lay = {"lines": [_ln(88 - width / 2, 93, 88 + width / 2, 99, True)]
           + [_ln(33, 110 + 10 * k, 143, 116 + 10 * k) for k in range(4)], "dividers_pt": [], "icons": []}
    rec, colors = _compose([head] + BODY[:3], lay)
    assert "#fcfbf9" in _color_of(colors, head.split()[0]) and _color_of(colors, "뽑는다") == {"#242a23"}


def test_bold_jitter_in_the_body_does_not_split_it():
    """아이콘이 섞인 본문은 줄마다 잰 굵기가 흔들린다: 색·테두리가 같으면 한 칸으로 두고 가장 많은 줄의 굵기로."""
    lay = {"lines": [_ln(40, 100 + 10 * k, 140, 106 + 10 * k) for k in range(5)], "dividers_pt": [], "icons": []}
    lay["lines"][2]["bold"] = True  # (줄 간격은 고르게: 넓은 줄 사이에서 나누는 gap_cuts가 끼어들지 않게)
    rec, _colors = _compose(BODY[:3] + [BODY[3] + " " + BODY[4]], lay)
    assert rec["line_modes"] == ["paragraph"]


def test_fewer_lines_than_styles_uses_the_body_style():
    rec, colors = _compose(["이름과 본문을 모두 이은 한 줄"], _layout())
    assert rec["line_modes"] == ["paragraph"]
    assert _color_of(colors, "본문을") == {"#242a23"}

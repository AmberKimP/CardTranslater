"""카드끼리 견줘 잘못 잰 줄을 고치기 (app/typeset_even.py: 잘린 첫 줄·라벨 크기·가운데 맞춤·기울임)와 그 줄로 넣기."""

import pytest

from app import josa
from app.typeset import ICON_GAP, FontMeasurer, TextStyle
from app.typeset_even import even_across_cards
from app.typeset_layout import parse_markup, to_atoms
from app.typeset_segments import sentence_blocks
from app.typeset_slots import paragraph_align

RECT = [0.0, 0.0, 80.0, 60.0]


def _ln(x0, x1, y=20.0, gh=6.0, **kw):
    return {"bbox_pt": [x0, y, x1, y + gh], "cy_pt": y + gh / 2, "color": "#222222", "glyph_h_pt": gh, "weight": 0.12,
            "bold": False, "align": "left", **kw}


def _metas(*cards, **layout):
    return {p: {"regions": [{"name": "본문", "rect_pt": RECT, "text_layout": {"lines": list(lines), **layout}}]}
            for p, lines in enumerate(cards, 1)}


def _lines(metas, p):
    return metas[p]["regions"][0]["text_layout"]["lines"]


# ---------------------------------------------------------------- 영역 위 끝에 잘린 첫 줄
def _cut_card(first_y, first_gh):
    return [_ln(5, 75, first_y, first_gh, weight=0.16), *[_ln(5, 70 - k, 7.0 + 8 * k) for k in range(3)]]


def test_first_line_cut_by_the_region_top_gets_the_size_of_the_others():
    metas = _metas(_cut_card(0.0, 4.0))
    first = _lines(even_across_cards(metas), 1)[0]
    assert first["glyph_h_pt"] == 6.0
    assert first["bbox_pt"] == [5, -2.0, 75, 4.0] and first["cy_pt"] == 1.0  # 글자 밑은 그대로
    assert first["weight"] == pytest.approx(0.16 * 4 / 6, abs=1e-3)  # 획 두께는 그대로
    assert _lines(metas, 1)[0]["glyph_h_pt"] == 4.0  # 원본은 그대로


@pytest.mark.parametrize("card", [
    _cut_card(2.0, 4.0),  # 위 끝과 떨어져 있다: 정말 작은 머리 줄
    _cut_card(0.0, 5.6),  # 조금 낮을 뿐이다
    _cut_card(0.0, 4.0)[:3],  # 견줄 줄이 모자란다
    [*_cut_card(0.0, 4.0)[:3], _ln(5, 60, 30, 9.0)],  # 나머지 줄의 크기가 서로 다르다
])
def test_first_line_that_is_not_cut_stays(card):
    metas = _metas(card)
    assert even_across_cards(metas) is metas


# ---------------------------------------------------------------- 라벨 글자 크기
def _label(gh, w=11.0, t=0.7):
    return [_ln(40 - w / 2, 40 + w / 2, gh=gh, weight=t / gh, stroke_color="#201810", align="center")]


def test_label_measured_too_tall_or_low_follows_labels_of_the_same_width():
    out = even_across_cards(_metas(*map(_label, (5.6, 5.7, 6.6, 5.6, 4.9, 5.6))))
    assert [_lines(out, p)[0]["glyph_h_pt"] for p in range(1, 7)] == pytest.approx([5.6, 5.7, 5.6, 5.6, 5.6, 5.6])


@pytest.mark.parametrize("odd", [
    _label(6.6, t=0.85),  # 획도 그만큼 굵다: 정말 큰 라벨
    _label(6.6, w=17.0),  # 글 폭이 다르다: 견줄 라벨이 없다
    _label(8.0),  # 너무 다르다: 다른 글씨
])
def test_really_different_label_stays(odd):
    metas = _metas(*[_label(5.6)] * 5, odd)
    assert _lines(even_across_cards(metas), 6)[0]["glyph_h_pt"] == odd[0]["glyph_h_pt"]


def test_long_names_and_few_pages_are_not_evened():
    for metas in (_metas(*[_label(5.6, w=40)] * 5, _label(6.6, w=40)), _metas(*[_label(5.6)] * 3, _label(6.6))):
        assert _lines(even_across_cards(metas), len(metas))[0]["glyph_h_pt"] == 6.6


# ---------------------------------------------------------------- 가운데 맞춤
def _centered(*widths, cx=40.0):
    return [_ln(cx - w / 2, cx + w / 2, 10 + 9 * k) for k, w in enumerate(widths)]


def test_two_lines_of_similar_length_follow_the_centered_cards():
    """두 줄 길이가 비슷하면 왼쪽 맞춤과 가를 수 없어, 한글 두 줄이 좌우로 어긋났다."""
    metas = _metas(_centered(60, 30), _centered(50, 20, 36), _centered(64, 40), _centered(60, 59))
    out = even_across_cards(metas)
    lines = _lines(out, 4)
    assert all(ln["align"] == "center" and ln["center_sure"] for ln in lines)
    kos = ["첫 줄은 길고", "둘째"]
    assert sentence_blocks(_lines(metas, 4), kos)[id(_lines(metas, 4)[0])]["align"] == "left"
    assert sentence_blocks(lines, kos)[id(lines[0])]["align"] == "center"
    assert paragraph_align(_lines(metas, 4)) == "left" and paragraph_align(lines) == "center"


def test_one_line_titles_are_centered_when_only_their_middles_agree():
    out = even_across_cards(_metas(*[_centered(w) for w in (60, 20, 44, 30, 52, 26)]))
    assert all(_lines(out, p)[0]["align"] == "center" for p in out)


def test_line_box_widened_by_art_on_one_side_goes_back_to_the_middle():
    dirty = _centered(60, 58, 40)
    dirty[2]["bbox_pt"][2] = 76.0  # 오른쪽 그림 조각까지 잡혔다
    metas = _metas(_centered(60, 30), _centered(50, 20, 36), _centered(64, 40), dirty)
    line = _lines(even_across_cards(metas), 4)[2]
    assert line["bbox_pt"][0] == 20.0 and line["bbox_pt"][2] == 60.0
    icon = {"name": "coin", "bbox_pt": [62, 28, 76, 34]}  # 글 속 아이콘이 있는 줄은 그대로
    metas[4]["regions"][0]["text_layout"]["icons"] = [icon]
    assert _lines(even_across_cards(metas), 4)[2]["bbox_pt"][2] == 76.0


def test_left_aligned_region_is_never_centered():
    left = [[_ln(5, x, 10 + 9 * k) for k, x in enumerate(xs)] for xs in ((75, 40, 20), (75, 74), (70, 30), (72, 71, 25))]
    metas = _metas(*left)
    assert even_across_cards(metas) is metas
    mixed = _metas(_centered(60, 30), _centered(50, 20), _centered(64, 40), left[0])  # 왼쪽 맞춤인 카드가 섞인 파일
    assert even_across_cards(mixed) is mixed


def _titled(title, *rights):
    """가운데 제목 + 왼쪽 여백(5)에서 시작하는 본문 줄."""
    return [_ln(40 - title / 2, 40 + title / 2, 2.0), *[_ln(5, x, 12 + 8 * k) for k, x in enumerate(rights)]]


@pytest.mark.parametrize("cards", [
    [_titled(20, 75, 75, 75), _titled(30, 75, 75, 75), _titled(40, 75, 75, 75), _titled(25, 75, 75, 55)],
    [_titled(20, 75, 30), _titled(30, 75, 45), _titled(40, 75, 60), _titled(25, 75, 75)],
    [_titled(20, 75, 75), _titled(30, 75, 75), _titled(40, 75, 75), _titled(25, 75, 45)],
    [_titled(w, 75, 75) for w in (20, 30, 40, 25, 36, 28, 22)],  # 본문이 모두 칸을 채우면 정렬을 알 수 없다
    [_titled(20, 75), _titled(30, 75), _titled(40, 75), _titled(25, 75, 60)],
])
def test_centered_title_over_left_aligned_body_does_not_center_the_body(cards):
    out = even_across_cards(_metas(*cards))
    for p, card in enumerate(cards, 1):
        for old, ln in list(zip(card, _lines(out, p)))[1:]:
            assert ln["align"] == "left" and "center_sure" not in ln and ln["bbox_pt"] == old["bbox_pt"]


def test_small_first_line_in_a_tight_region_keeps_its_size():
    """영역이 글에 딱 맞으면 정말 작은 머리 줄도 위 끝에 닿는다: 획도 그만큼 가늘다 (잘린 줄은 획이 본문과 같다)."""
    metas = _metas([_ln(5, 40, 0.2, 4.5), *[_ln(5, 75, 8.0 + 8 * k) for k in range(3)]])
    assert _lines(even_across_cards(metas), 1)[0]["glyph_h_pt"] == 4.5


# ---------------------------------------------------------------- 기울임
def _slanted(*cards):
    return {p: {"regions": [{"name": "본문", "rect_pt": RECT, "text_layout": {
        "italic_src": src, "lines": [_ln(5, 70 - 9 * k, 8 + 8 * k, slant=s) for k, s in enumerate(slants)]}}]}
            for p, (src, slants) in enumerate(cards, 1)}


def _italics(metas):
    return [p for p, m in metas.items() if m["regions"][0]["text_layout"].get("even_italic")]


def test_italic_nobody_read_is_drawn_when_every_line_leans():
    assert _italics(even_across_cards(_slanted(*[("none", [10, 11, 9])] * 3))) == [1, 2, 3]
    for cards in ([("none", [10, 11, 9])] * 2, [*[("none", [10, 11, 9])] * 3, ("none", [0, 1])],
                  [("none", [10, 11, 5])] * 3, [("none", [10, 11])] * 3, [*[("none", [10, 11, 9])] * 3, ("none", [None])]):
        assert _italics(even_across_cards(_slanted(*cards))) == []


def test_italic_read_on_some_lines_only_covers_the_leaning_card():
    out = even_across_cards(_slanted(("all", [11, 10]), ("all", [11]), ("some", [11, 11, 10]), ("some", [0, 11])))
    assert _italics(out) == [3]


# ---------------------------------------------------------------- 앞 낱말에 붙은 아이콘
def test_icon_glued_to_a_korean_word_gets_a_small_gap():
    def gaps(text):
        return [a.gap for a in to_atoms(parse_markup(text)[0]) if a.kind == "icon"]

    assert gaps("생활[[house]] 또는 [[bag]]을") == [True, False]
    assert gaps("<b>생활</b>[[house]]") == [True]
    assert gaps("1[[house]]([[bag]])[[bag]]") == [False, False, False]
    m = FontMeasurer(TextStyle(font_file="fonts/notosanskr/NotoSansKR-Regular.ttf"))
    glued, free = (to_atoms(parse_markup(t)[0])[-1] for t in ("집[[house]]", "[[house]]"))
    assert m.advance(glued, 10) - m.advance(free, 10) == pytest.approx(10 * ICON_GAP)


# ---------------------------------------------------------------- 넣기 직전의 ‘을/를’
def test_doubled_particles_left_in_the_cards_are_picked_before_composing():
    icons = {"feet": {"ko": "발자국", "meaning": "footprints"}, "what": {"meaning": ""}}
    calls = []

    def known():
        calls.append(1)
        return [], icons

    cards = {1: {"본문": {"ko": "[[feet]]을(를) 놓는다", "source": "s"}, "태그": {"ko": ["검을/를", "성"]}, "x": 3},
             2: {"본문": {"ko": "[[what]]을/를"}}, 3: {"본문": {"ko": None}}}
    out = josa.picked_cards(cards, known)
    assert out[1] == {"본문": {"ko": "[[feet]]을 놓는다", "source": "s"}, "태그": {"ko": ["검을", "성"]}, "x": 3}
    assert out[2]["본문"]["ko"] == "[[what]]를"  # 모르는 아이콘은 받침 없는 쪽
    assert out[3] is cards[3] and calls == [1]
    assert cards[1]["본문"]["ko"] == "[[feet]]을(를) 놓는다"
    plain = {1: {"본문": {"ko": "[[feet]]을 놓는다"}}}
    assert josa.picked_cards(plain, known) is plain and calls == [1]  # 볼 것이 없으면 사전을 읽지 않는다


def test_broken_icon_dictionary_does_not_stop_composing(monkeypatch, caplog):
    from app import workspace
    from app.typeset_compose import with_picked_josa

    def broken(_dir):
        raise ValueError("bad json")

    monkeypatch.setattr(workspace, "project_of", broken)
    cards = {1: {"본문": {"ko": "금화을/를 얻는다"}}}
    with caplog.at_level("WARNING", logger="cardtranslater.compose"):
        assert with_picked_josa("x", cards) is cards
    assert "bad json" in caplog.text


def test_long_first_line_of_centered_body_counts_when_another_card_proves_it():
    """첫 줄이 본문만큼 길면 제목이 아니라 본문이다. 다만 본문 줄로 가운데 맞춤이 드러난 카드가 따로 있어야 한다."""
    body = [[56, 72],[74, 70, 58], [72, 71]]
    cards = [[_ln(40 - w / 2, 40 + w / 2, 2 + 8 * k) for k, w in enumerate(ws)] for ws in body]
    out = even_across_cards(_metas(*cards))
    assert all(ln["align"] == "center" for p in (1, 2, 3) for ln in _lines(out, p))
    titled = [_titled(60, 75, 75), _titled(58, 75, 75), _titled(56, 75, 75)]
    out = even_across_cards(_metas(*titled))
    assert all(ln["align"] == "left" for p in (1, 2, 3) for ln in _lines(out, p)[1:])

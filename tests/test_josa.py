"""조사 검사·보정 (app.josa). 모델을 부르지 않는 순수 규칙."""

from __future__ import annotations

import pytest

from app.josa import check_particles, describe, fit_josa, fix_particles, icon_words, pick_doubled, refit_picked


def _t(ko, source="X", **kw):
    return {"source": source, "ko": ko, "variants": [], **kw}


@pytest.mark.parametrize("word, ko, want", [
    ("금화", "금화을 얻는다", "금화를 얻는다"),
    ("체력", "체력를 잃는다", "체력을 잃는다"),
    ("길", "길으로 간다", "길로 간다"),
    ("마나", "<b>마나</b>을 얻는다", "<b>마나</b>를 얻는다"),
    ("체력", "체력가 0이면", "체력이 0이면"),
    ("체력", "체력와 마나", "체력과 마나"),
    ("체력", "체력로 낸다", "체력으로 낸다"),
    ("체력", "체력다.", "체력이다."),
    ("체력", "체력나 마나", "체력이나 마나"),
])
def test_wrong_particle_is_found_and_only_it_is_fixed(word, ko, want):
    [e] = check_particles(ko, [_t(word)], {})
    assert e["word"] == word and ko[e["pos"]:].startswith(e["found"])
    assert fix_particles(ko, [_t(word)], {}) == want
    assert check_particles(want, [_t(word)], {}) == []


def test_many_places_are_fixed_without_moving_each_other():
    terms = [_t("금화", "a"), _t("체력", "b"), _t("길", "c")]
    ko = "금화을 내고 <i>체력</i>를 얻는다.\n길으로 가면 금화이 는다"
    assert [(e["found"], e["expected"]) for e in check_particles(ko, terms, {})] == [
        ("을", "를"), ("를", "을"), ("으로", "로"), ("이", "가")]
    assert fix_particles(ko, terms, {}) == "금화를 내고 <i>체력</i>을 얻는다.\n길로 가면 금화가 는다"
    assert describe(check_particles("금화을", terms, {})) == ["금화을 → 금화를"]


def test_icon_particle_follows_its_korean_name():
    icons = {"coin": {"meaning": "금화"}, "heart": {"meaning": "HP"}, "star": {"meaning": "星(별)"},
             "potion": {"meaning": "ポーション(薬)"}}
    terms = [_t("체력", "HP"), _t("물약", "薬瓶", variants=["ポーション"])]
    assert icon_words(icons, terms) == {"coin": "금화", "heart": "체력", "potion": "물약"}
    assert check_particles("[[coin]]를 얻는다", terms, icons) == []
    assert check_particles("[[heart]]를 잃는다", terms, icons) == [
        {"word": "[[heart]]", "found": "를", "expected": "을", "pos": 9}]
    assert fix_particles("<b>[[heart]]</b>를 잃는다", terms, icons) == "<b>[[heart]]</b>을 잃는다"
    assert fix_particles("[[potion]]를", terms, icons) == "[[potion]]을"  # 괄호 설명을 떼고 이형태로 찾음


def test_korean_name_in_the_icon_dictionary_comes_first():
    """뜻이 외국어 설명뿐인 아이콘은 사전에 적은 한국어 이름(ko)의 받침으로 고른다."""
    icons = {"star": {"meaning": "eight-pointed star", "ko": "별"}, "two": {"meaning": "2 stars", "ko": "별 2"},
             "three": {"meaning": "カード", "ko": "별 3"}, "p": {"meaning": "letter P", "ko": "P"},
             "box": {"meaning": "", "ko": "BOX"}, "hurt": {"meaning": "体力", "ko": "피해(붉은 하트)"}}
    terms = [_t("카드", "カード"), _t("체력", "体力")]
    assert icon_words(icons, terms) == {"star": "별", "hurt": "피해"}
    for name, want in (("star", "을"), ("two", "를"), ("three", "을"), ("p", "를"), ("hurt", "를")):
        assert pick_doubled(f"[[{name}]]을(를) 얻는다", terms, icons)[0] == f"[[{name}]]{want} 얻는다"
    assert pick_doubled("[[box]]을(를)", terms, icons)[0] == "[[box]]를"  # 읽는 법을 모르면 받침 없는 쪽


def test_doubled_particle_after_a_single_letter():
    assert pick_doubled("<i>X</i>을(를) 무시한다", [], {})[0] == "<i>X</i>를 무시한다"
    assert pick_doubled("적의 L을/를", [], {})[0] == "적의 L을"
    assert pick_doubled("BOX을/를", [], {})[0] == "BOX을/를"


def test_unknown_icons_are_skipped():
    for icons in ({}, None, {"star": {"meaning": ""}}, {"star": {"meaning": "星"}}, {"star": {}}):
        assert check_particles("[[star]]을 얻고 [[star]]를 낸다", [], icons) == []


def test_icon_right_after_a_korean_word_is_not_judged():
    icons = {"heart": {"meaning": "체력"}}
    assert check_particles("하트[[heart]]를 얻는다", [], icons) == []
    assert check_particles("<b>하트</b>[[heart]]를 얻는다", [], icons) == []


def test_places_that_are_not_the_term_are_left_alone():
    assert check_particles("장검를 든다", [_t("검")], {}) == []  # 장검 안의 검
    assert check_particles("금화 2개을 얻고 금화 3를 낸다", [_t("금화")], {}) == []  # 숫자 뒤
    assert check_particles("체력조차 체력가방", [_t("체력")], {}) == []  # 조사가 아닌 한글
    assert check_particles("미궁 타일을 놓는다", [_t("미궁"), _t("미궁 타일", "Y")], {}) == []


def test_single_syllable_terms_do_not_break_ordinary_words():
    terms = [_t("불", "a"), _t("말", "b")]
    ko = "이 카드는 사용 불가. 하지 말고 버린다."
    assert fix_particles(ko, terms, {}) == ko
    assert fix_particles("말를 옮긴다", terms, {}) == "말을 옮긴다"


def test_both_spellings_of_ida_after_a_vowel_are_fine():
    for ko in ("금화이다", "금화다", "금화이며", "금화이고", "금화이라"):
        assert check_particles(ko, [_t("금화")], {}) == []


def test_only_looked_terms_and_no_phrases():
    terms = [_t("금화", "a"), _t("체력", "b"), _t("한 번 더", "c", category="문구")]
    assert [e["word"] for e in check_particles("금화을 체력를", terms, {}, look=terms[:1])] == ["금화"]
    assert check_particles("한 번 더을", terms, {}) == []
    assert check_particles("", terms, {}) == []


def test_fit_josa_keeps_particles_without_pairs():
    assert fit_josa("금화", "에서") == "에서" and fit_josa("HP", "를") == "를"


@pytest.mark.parametrize("src, word, ko", [("冒険", "모험", "모험가 1명을 고른다"), ("魔", "마", "마을 1곳을 고른다")])
def test_words_that_only_look_like_particles_are_flagged_not_changed(src, word, ko):
    """모험가·마을은 낱말일 수 있다: 알리기만 하고 저절로 바꾸지 않는다."""
    from app.josa import check_particles, fix_particles

    terms = [{"source": src, "ko": word}]
    assert check_particles(ko, terms, None)
    assert fix_particles(ko, terms, None, sure_only=True) == ko


DOUBLE_ICONS = {"potion": {"meaning": "ポーション（赤い薬瓶）"}, "card_2": {"meaning": "カード２枚（灰色）"},
                "sword_4": {"meaning": "剣3（数字の3）"}, "card_3": {"meaning": "数字3のカード"}, "coin": {"meaning": ""},
                "coin_5": {"meaning": "5のコイン (5 coin)"}}


@pytest.mark.parametrize("ko, want", [
    ("금화을/를 얻는다", "금화를 얻는다"), ("체력를/을 잃는다", "체력을 잃는다"), ("체력은(는) 0", "체력은 0"),
    ("금화이(가) 있으면", "금화가 있으면"), ("검과/와 방패", "검과 방패"), ("길(으)로 간다", "길로 간다"),
    ("성(으)로부터", "성으로부터"), ("마나(이)나 체력", "마나나 체력"),
    ("<b>금화</b> 을/를 얻는다", "<b>금화</b>를 얻는다"), ("「검」을/를", "「검」을"), ("금화(2개)을/를", "금화(2개)를"),
    ("금화 3을/를 낸다", "금화 3을 낸다"), ("금화 10(으)로", "금화 10으로"), ("체력 ~을/를 얻을 때", "체력을 얻을 때"),
    ("[[potion]]을/를", "[[potion]]을"), ("[[card_2]]을/를", "[[card_2]]을"), ("[[sword_4]]이/가", "[[sword_4]]이"),
    ("[[card_3]]을/를", "[[card_3]]를"), ("[[potion]]\n을/를 얻는다", "[[potion]]\n을 얻는다"),
])
def test_doubled_particle_becomes_the_one_that_fits(ko, want):
    terms = [_t("포션", "ポーション"), _t("카드", "カード")]
    assert fix_particles(ko, terms, DOUBLE_ICONS, sure_only=True) == want
    assert pick_doubled(ko, terms, DOUBLE_ICONS)[0] == want
    assert check_particles(want, [], DOUBLE_ICONS) == []


@pytest.mark.parametrize("ko", ["[[?]]을/를 얻는다", "HP을/를 잃는다", "을/를 얻는다",
 "플레이 시 효과\n을/를 얻는다"])
def test_doubled_particle_without_a_known_word_is_only_flagged(ko):
    [e] = check_particles(ko, [], DOUBLE_ICONS)
    assert e["expected"] == "" and "하나로 고르기" in describe([e])[0]
    assert fix_particles(ko, [], DOUBLE_ICONS) == ko == pick_doubled(ko, [], DOUBLE_ICONS)[0]


@pytest.mark.parametrize("icons", [None, {}, {"icon_1": {"meaning": ""}}, {"icon_1": {"meaning": "5のコイン"}}])
def test_doubled_particle_after_an_unknown_icon_takes_the_vowel_form(icons):
    """번호 이름뿐이고 뜻이 빈 아이콘: ‘을(를)’을 카드에 그대로 찍지 않는다."""
    ko, want = "조건: [[icon_1]]을(를) 포함하고 5 이상", "조건: [[icon_1]]를 포함하고 5 이상"
    assert pick_doubled(ko, [], icons)[0] == want == fix_particles(ko, [], icons, sure_only=True)
    assert check_particles(want, [], icons) == []
    for found, one in (("은(는)", "는"), ("이/가", "가"), ("과/와", "와"), ("(으)로", "로"), ("(이)나", "나")):
        assert pick_doubled(f"[[icon_1]]{found} 5", [], icons)[0] == f"[[icon_1]]{one} 5"


def test_only_the_particle_the_app_picked_is_refitted_when_the_icon_gets_a_name():
    icons = {"icon_1": {"meaning": "칼"}}
    ko, fixed = "[[icon_1]]를 낸다", ["[[icon_1]]을(를) → [[icon_1]]를"]
    new, wrong = refit_picked(ko, fixed, [], icons)
    assert new == "[[icon_1]]을 낸다" and describe(wrong) == ["[[icon_1]]를 → [[icon_1]]을"]
    assert refit_picked("<b>[[icon_1]]</b>\n를 낸다", fixed, [], icons)[0] == "<b>[[icon_1]]</b>\n을 낸다"
    for meaning in ("剣3", "カード2枚"):  # 고를 때와 같은 읽기로 다시 맞춘다
        assert refit_picked(ko, fixed, [], {"icon_1": {"meaning": meaning}})[0] == "[[icon_1]]을 낸다"
    assert refit_picked(ko, [], [], icons) == (ko, [])  # 앱이 고른 것이 아니면 그대로
    assert refit_picked(ko, fixed, [], {"icon_1": {"meaning": "빼기"}}) == (ko, [])


def test_slashes_and_parentheses_that_are_not_particles_stay():
    for ko in ("고양이/가족", "1/2", "공격/방어", "검(은)", "가을/를루"):
        assert check_particles(ko, [], {}) == []


def test_doubled_particle_after_a_term_is_not_halved():
    """용어 뒤의 ‘을/를’을 ‘을’로 읽어 ‘를/를’로 만들지 않는다 (용어 번역을 바꿀 때도)."""
    from app.josa import josa_after

    assert josa_after("금화을/를", 2) == ("", "")
    assert fix_particles("금화을/를 얻고 금화을 낸다", [_t("금화")], {}) == "금화를 얻고 금화를 낸다"


@pytest.mark.parametrize("ko", ["카드 추가/이 카드를 버림", "비용 증가/이 턴", "차이/가 큰"])
def test_slash_list_that_looks_like_a_doubled_subject_particle_is_not_rewritten(ko):
    """‘추가/이 카드’의 ‘가/이’는 조사가 아니다: 앞말이 확정 용어일 때만 고르고, 아니면 알리기만 한다."""
    assert pick_doubled(ko, [], {})[0] == ko
    assert pick_doubled("금화이/가 있다", [_t("금화")], {})[0] == "금화가 있다"

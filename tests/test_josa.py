"""조사 검사·보정 (app.josa). 모델을 부르지 않는 순수 규칙."""

from __future__ import annotations

import pytest

from app.josa import check_particles, describe, fit_josa, fix_particles, icon_words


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

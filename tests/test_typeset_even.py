"""같은 영역의 카드끼리 굵기·기울임 맞추기 (app/typeset_even.py), 기울기 재기, 낱말을 감싼 테두리 남기기."""

from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from app import erase
from app import erase_text as et
from app.typeset_compose import _region_style, evened_regions, with_typical
from app.typeset_even import even_across_cards, italic_of, settle_bold
from app.jsonio import write_json


def _ln(weight, gh=6.2, bold=None, **kw):
    return {"bbox_pt": [0, 0, 80, gh], "cy_pt": gh / 2, "color": "#222222", "glyph_h_pt": gh, "weight": weight,
            "bold": weight >= et.BOLD_WEIGHT if bold is None else bold, **kw}


def _metas(*cards):
    return {p: {"regions": [{"name": "본문", "text_layout": {"lines": list(lines)}}]}
            for p, lines in enumerate(cards, 1)}


def _bolds(metas):
    return {p: [ln["bold"] for ln in m["regions"][0]["text_layout"]["lines"]] for p, m in metas.items()}


def test_one_line_measured_bold_follows_the_other_cards():
    metas = _metas([_ln(0.115)], [_ln(0.133)], [_ln(0.117)], [_ln(0.119)])
    out = even_across_cards(metas)
    assert _bolds(out) == {1: [False], 2: [False], 3: [False], 4: [False]}
    assert metas[2]["regions"][0]["text_layout"]["lines"][0]["bold"]  # 원본은 그대로
    lines = [dict(ln) for ln in out[2]["regions"][0]["text_layout"]["lines"]]
    settle_bold(lines)  # 한글 넣기가 카드 안에서 다시 골라도 맞춘 값이 남는다
    assert lines[0]["bold"] is False


def test_line_marked_bold_in_source_is_not_flipped():
    metas = _metas([_ln(0.135, bold=False, bold_src=True)], [_ln(0.14)], [_ln(0.141)], [_ln(0.14)], [_ln(0.139)])
    assert _bolds(even_across_cards(metas))[1] == [False]


def test_band_labels_share_one_weight():
    band = {"stroke_color": "#b3555e"}
    light = even_across_cards(_metas([_ln(0.136, 5.3, **band)], [_ln(0.101, 5.6, **band)], [_ln(0.102, 5.6, **band)],
                                     [_ln(0.1, 5.6, **band)]))
    assert _bolds(light) == {1: [False], 2: [False], 3: [False], 4: [False]}
    third = even_across_cards(_metas([_ln(0.103, 5.5, **band)], [_ln(0.13, 5.4, **band)], [_ln(0.097, 5.5, **band)]))
    assert _bolds(third)[2] == [True]  # 세 장 중 한 장: 굵게 잰 이름표를 보통으로 바꾸지 않는다
    # 밝은 글씨는 가늘게 재진다: 절반이 안 되어도 여러 쪽에서 굵으면 굵은 라벨
    some = even_across_cards(_metas(*[[_ln(w, 5.5, **band)] for w in (0.136, 0.101, 0.133, 0.102, 0.135, 0.1, 0.103)]))
    assert all(b == [True] for b in _bolds(some).values())
    heavy = even_across_cards(_metas([_ln(0.14, 10.4, **band)], [_ln(0.113, 11.0, **band)], [_ln(0.15, 10.4, **band)],
                                     [_ln(0.145, 10.4, **band)]))
    assert _bolds(heavy) == {1: [True], 2: [True], 3: [True], 4: [True]}


def test_really_different_lines_stay():
    thick = _metas([_ln(0.12)], [_ln(0.18)], [_ln(0.12)], [_ln(0.12)])  # 획이 1.5배: 정말 굵은 줄
    assert even_across_cards(thick) is thick
    two = _metas([_ln(0.115)], [_ln(0.133)])  # 견줄 쪽이 모자람
    assert even_across_cards(two) is two
    # 보통 글씨인 작은 줄은 굵은 큰 줄들을 따라가지 않는다
    small = _metas(*[[_ln(0.2, 8.0), _ln(0.2, 8.0), _ln(0.12, 5.7, False)] for _ in range(4)])
    assert even_across_cards(small) is small


def test_titles_of_another_kind_of_card_stay_bold():
    """한 영역에 다른 종류의 카드가 섞였다: 작은 굵은 제목이 큰 보통 이름들을 따라 가늘어지지 않는다."""
    title = {"cy_pt": 40.0}
    mixed = _metas(*[[_ln(0.12, 10.4)] for _ in range(6)], *[[_ln(0.137, 8.0, **title)] for _ in range(4)])
    assert even_across_cards(mixed) is mixed


def test_other_sized_labels_do_not_make_names_bold():
    band = {"stroke_color": "#323232"}
    mixed = _metas(*[[_ln(0.1, 9.6, **band)] for _ in range(6)],
                   *[[_ln(0.137, 8.0, cy_pt=40.0, **band)] for _ in range(4)])
    assert even_across_cards(mixed) is mixed


def test_kept_lines_are_not_touched():
    metas = _metas([_ln(0.133, keep=True)], [_ln(0.115)], [_ln(0.115)], [_ln(0.115)])
    assert even_across_cards(metas) is metas


# ---------------------------------------------------------------- 기울임
def test_italic_of():
    assert italic_of("<i>一行\n二行</i>") == "all" == italic_of("<i>一</i>\n<i>二</i> [[coin]]")
    assert italic_of("一<i>二</i>") == "some" and italic_of("一<b>二</b>") == "none"
    assert italic_of("") == "" == italic_of(None) == italic_of("[[coin]]")


def _slanted(*cards):
    return {p: {"regions": [{"name": "본문", "text_layout": {
        "italic_src": src, "lines": [_ln(0.12, slant=s) for s in slants]}}]} for p, (src, slants) in enumerate(cards, 1)}


def _italics(metas):
    return [p for p, m in metas.items() if m["regions"][0]["text_layout"].get("even_italic")]


def test_missing_italic_is_restored_only_when_the_card_is_slanted():
    out = even_across_cards(_slanted(("all", [11, 10]), ("all", [12]), ("none", [10, 11]), ("none", [0, -1]),
                                     ("some", [11]), ("none", [None])))
    assert _italics(out) == [3]
    style, _, _ = _region_style("본문", out[3]["regions"][0], None, {"본문": {}}, None, None, None)
    assert style["italic"] is True
    style, _, _ = _region_style("본문", out[3]["regions"][0], None, {"본문": {"italic": False}}, None, None, None)
    assert style["italic"] is False  # 영역 설정이 먼저
    style, _, _ = _region_style("본문", out[3]["regions"][0], None, {"본문": {"rotate": 180}}, None, None, None)
    assert "italic" not in style  # 거꾸로 인쇄된 칸은 기울임을 그리지 못한다
    for metas in (_slanted(("all", [11]), ("none", [11]), ("none", [11])),  # <i>로 읽은 카드가 하나뿐
                  _slanted(("all", [0]), ("all", [1]), ("none", [0])),  # 읽기가 틀림: 기울지 않았다
                  _slanted(("none", [11]), ("none", [11]), ("none", [11]))):  # 모두 같으면 그대로
        assert even_across_cards(metas) is metas


def test_preview_and_compose_use_the_same_evened_regions(tmp_path):
    metas = _metas([_ln(0.115)], [_ln(0.133)], [_ln(0.117)])
    for p, m in metas.items():
        write_json(tmp_path / f"page-{p:03d}.json", m)
    assert evened_regions(tmp_path, 2) == with_typical(metas)[2]["regions"]
    assert evened_regions(tmp_path, 1) is None


@pytest.mark.parametrize("degrees", [0, 11])
def test_slant_of_measures_the_lean(degrees):
    ink = np.zeros((40, 400), np.uint8)
    for x in range(20, 360, 24):
        top = x + int(round(np.tan(np.radians(degrees)) * 36))
        cv2.line(ink, (x, 38), (top, 2), 1, 3)
        cv2.line(ink, (x, 20), (x + 14, 20), 1, 3)
    assert abs(et.slant_of(ink.astype(bool), 36) - degrees) <= 2
    assert et.slant_of(ink[:, :100].astype(bool), 36) is None  # 짧은 줄은 재지 않는다


# ---------------------------------------------------------------- 낱말을 감싼 테두리
def _framed(in_core: bool):
    img = np.full((120, 400, 3), 235, np.uint8)
    cv2.rectangle(img, (40, 30), (140, 90), (40, 40, 40), 2)
    frame = (img < 100).all(axis=2)
    core = np.zeros((120, 400), bool)
    core[42:78, 55:62] = core[42:78, 100:125] = core[42:78, 170:300] = True
    img[core] = (40, 40, 40)
    if in_core:
        core |= frame
    line = {"bbox": [40 if in_core else 55, 42, 300, 78], "glyph_h": 36}
    tr = NS(sub=img, picture_bg=False, lay={"lines": [line]}, tm=NS(core=core, mask=core.copy()), found=[],
            icons_found=[], frame_px=None, prot=np.zeros(core.shape, bool), lb=(0, 0, 400, 120), lb_region=(0, 0, 400, 120),
            inside=None, frames=[])
    return tr, frame


@pytest.mark.parametrize("in_core", [False, True])
def test_word_frame_stays_whether_or_not_it_was_taken_as_text(in_core):
    tr, frame = _framed(in_core)
    letters = tr.tm.core & ~frame
    erase._text_region_frames(tr)
    (box,) = tr.frames
    assert abs(box[0] - 39) <= 2 and abs(box[2] - 142) <= 2
    assert tr.frame_px[frame].all() and not tr.tm.core[frame].any() and not (tr.frame_px & letters).any()
    assert tr.tm.mask[letters].all()  # 글자는 그대로 지운다


def test_boxed_icon_and_box_shaped_letter_are_not_frames():
    tr, frame = _framed(True)
    tr.icons_found = [("boxed_p", [38, 28, 142, 92], 1.0)]
    erase._text_region_frames(tr)
    assert tr.frames == [] and tr.tm.mask[frame].all()
    tr, _ = _framed(True)
    cv2.rectangle(tr.sub, (40, 30), (140, 90), (40, 40, 40), 7)  # 획이 글자만큼 굵다: ‘国’ 같은 글자
    tr.tm.core |= (tr.sub < 100).all(axis=2)
    tr.tm.mask |= tr.tm.core
    erase._text_region_frames(tr)
    assert tr.frames == []


def test_kept_frame_pixels_survive_the_fill():
    tr, frame = _framed(True)
    letters = tr.tm.core & ~frame
    h, w = frame.shape
    tr.tm = et.TextMask(tr.tm.mask, tr.tm.core, False, 0.0, 36.0)
    tr.__dict__.update(name="본문", mode="auto", b=(0, 0, w, h), ox0=0, oy0=0, ox1=w, oy1=h, core=(0, 0, w, h), pic=None,
                       picture_strokes=False, picture_tried=False, src="가 나다", look=tr.sub, flipped=False, widened=False)
    before = tr.sub.copy()
    erase._text_region_frames(tr)
    cs = NS(crop=(0, 0, w, h), new_img=tr.sub.copy(), work_px={}, res=NS(mask=np.zeros((h, w), bool), image=before.copy()))
    meta = {}
    erase._text_region_fill(NS(size=(w, h)), cs, tr, 0, meta)
    assert np.array_equal(cs.new_img[frame], before[frame]) and not cs.res.mask[frame].any()  # 테두리는 원본 그대로
    assert (cs.new_img[letters] > 200).all() and cs.res.mask[letters].all()  # 글자는 지워졌다
    assert meta["본문"]["leftover"] is False  # 남긴 테두리를 남은 글자로 알리지 않는다


# ---------------------------------------------------------------- 여러 칸 띄어쓰기
class _Fixed:
    def advance(self, atom, size):
        return 1.0


def _wrap(text, width):
    from app.typeset_layout import parse_markup, to_atoms, wrap_text

    return [ln.text for ln in wrap_text(to_atoms(parse_markup(text)[0]), width, 1.0, 0.0, _Fixed())]


def test_several_spaces_are_kept_as_typed():
    assert _wrap("탐색     을 해도 된다", 99) == ["탐색     을 해도 된다"]
    assert _wrap("탐색   (을   해도)", 99) == ["탐색   (을   해도)"]
    assert _wrap("탐색     을 해도", 6) == ["탐색", "을 해도"]  # 그 자리에서 줄이 바뀌면 줄 앞뒤에 남기지 않는다
    assert _wrap("  탐색 을  ", 99) == ["탐색 을"]


def test_subtitle_marked_bold_on_one_card_is_bold_on_all():
    """굵은 기울임 부제목: 한 카드에만 <b>가 있고, 아래로 내려온 획(g)이 있는 카드는 굵기가 0.10으로 재진다."""
    head = _ln(0.13, 8.4)
    sub = [_ln(0.162, 5.5, cy_pt=20, slant=12, bold=True, bold_src=True), _ln(0.162, 5.5, cy_pt=20, slant=12),
           _ln(0.18, 4.95, cy_pt=20, slant=None), *[_ln(0.1, 8.7, cy_pt=21, slant=18) for _ in range(5)]]
    metas = _metas(*[[head, s] for s in sub])
    assert all(b[1] for b in _bolds(even_across_cards(metas)).values())
    # 보통 굵기라는 표시가 있거나, 굵게 잡힌 쪽이 모자라거나, 획이 더 가늘면 따라가지 않는다
    plain = _ln(0.162, 5.5, cy_pt=20, slant=12, bold=False, bold_src=True)
    assert not _bolds(even_across_cards(_metas(*[[head, s] for s in [*sub, plain]])))[5][1]
    assert not _bolds(even_across_cards(_metas(*[[head, s] for s in [sub[0], *sub[3:]]])))[3][1]
    thin = _ln(0.08, 8.7, cy_pt=21, slant=18)
    assert not _bolds(even_across_cards(_metas(*[[head, s] for s in [*sub[:3], thin, thin, thin]])))[5][1]


def test_one_bold_mark_does_not_make_upright_body_bold():
    def body(gh, **kw):
        return _ln(0.8 / gh, gh, cy_pt=20, slant=1, **kw)
    head = _ln(0.13, 8.4)
    rows = [body(5.0, bold=True, bold_src=True), body(5.0, bold=True), body(5.0, bold=True), *[body(6.6, bold=False)] * 9]
    out = _bolds(even_across_cards(_metas(*[[head, r] for r in rows])))
    assert not any(out[p][1] for p in range(4, 13))

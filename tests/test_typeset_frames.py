"""네모 테두리가 감싼 낱말: 한글 낱말을 테두리 안에, 앞뒤 글은 테두리 옆에 넣는다."""

from __future__ import annotations

import pymupdf
import pytest

from app import compose_check as cc
from app import typeset_compose as tc
from app.typeset_frames import relevant_terms, split_at_frames

RECT = (18, 76, 162, 186)
TERMS = [["探索", "탐색"]]
MID = [66, 108, 84, 118]  # ‘その後 探索 を行ってもよい’의 探索
HEAD = [30, 108, 47, 118]  # ‘探索を行ってもよい’의 探索


def _line(x0, x1, y=110.0, src=None):
    ln = {"bbox_pt": [x0, y, x1, y + 6], "glyph_h_pt": 6.0, "cy_pt": y + 3, "color": "#242a23", "stroke_color": None,
          "weight": 0.11, "bold": False, "align": "center", "accents": []}
    return {**ln, "_src": src} if src else ln


def _texts(parts):
    return [p["text"] for p in parts] if parts else None


# ---------------------------------------------------------------- 낱말 찾기와 나누기
@pytest.mark.parametrize("ko, want", [
    ("그 후 탐색을 해도 된다", ["그 후", "탐색", "을 해도 된다"]),
    ("그 후 [탐색]을 해도 된다", ["그 후", "[탐색]", "을 해도 된다"]),
    ("탐색 을 해도 된다", ["탐색", "을 해도 된다"]),
    ("<b>그 후 탐색</b>을 한다", ["<b>그 후 </b>", "<b>탐색</b>", "을 한다"]),
    ("그 후  탐색을 해도 된다", None),  # 두 칸: 사람이 맞춘 줄
    ("그 후 조사를 해도 된다", None),  # 용어집과 다른 번역
    ("탐색 뒤 탐색을 해도 된다", None),  # 어느 낱말인지 모른다
    ("그 후 재탐색을 해도 된다", None),  # 다른 낱말의 일부
])
def test_line_is_split_at_the_framed_word(ko, want):
    assert _texts(split_at_frames(_line(39, 133, src="その後 探索 を行ってもよい"), [MID], ko, TERMS)) == want


def test_word_must_be_where_the_frame_is():
    ln = _line(39, 133, src="その後 探索 を行ってもよい")
    assert split_at_frames(ln, [[112, 108, 130, 118]], "그 후 탐색을 해도 된다", TERMS) is None
    assert split_at_frames(ln, [[40, 108, 130, 118]], "그 후 탐색을 해도 된다", TERMS) is None  # 줄을 다 감싼 상자
    assert split_at_frames(ln, [MID], "그 후 탐색을 해도 된다", []) is None


@pytest.mark.parametrize("ko, want", [
    ("공격력을 1 얻는다", None),  # 더 긴 낱말의 앞부분: 테두리에 ‘공격’만 넣으면 안 된다
    ("공격하여 1 얻는다", None),
    ("공격을 1 얻는다", ["공격", "을 1 얻는다"]),  # 조사만 붙었다
    ("1 공격. 얻는다", ["1", "공격", ". 얻는다"]),
])
def test_framed_word_is_not_the_front_of_a_longer_word(ko, want):
    ln = _line(39, 133, src="Gain 1 Attack now")
    assert _texts(split_at_frames(ln, [[77, 108, 111, 118]], ko, [["Attack", "공격"]])) == want


@pytest.mark.parametrize("ko", ["공격들을 1 얻는다", "공격에는 1 얻는다", "공격으로는 1 얻는다", "공격만을 1 얻는다",
                                "공격을/를 1 얻는다", "공격</b>을 1 얻는다", "공격 1 얻는다"])
def test_particles_after_a_framed_word_still_end_it(ko):
    from app.typeset_frames import _ends_word

    assert _ends_word(ko, 2)


@pytest.mark.parametrize("ko", ["공격력을 1", "공격하여 1", "공격<b>력</b> 1", "공격1"])
def test_longer_word_does_not_end_at_the_framed_word(ko):
    from app.typeset_frames import _ends_word

    assert not _ends_word(ko, 2)


def test_icon_name_is_not_a_word():
    ln = _line(39, 133, src="その後 HP探 を行ってもよい")
    assert split_at_frames(ln, [MID], "그 후 [[HP]]을 한다", [["HP探", "HP"]]) is None


def test_second_of_two_same_words():
    ln = _line(30, 90, src="探索か後の探索を")
    parts = split_at_frames(ln, [[66, 108, 82, 118]], "탐색이나 뒤의 탐색을", TERMS)
    assert _texts(parts) == ["탐색이나 뒤의", "탐색", "을"]


def test_only_terms_in_the_source_are_used():
    terms = [{"source": "探索", "ko": "탐색", "variants": ["探查"]}, {"source": "手番", "ko": "차례"}, {"source": "後", "ko": ""}]
    assert relevant_terms("<b>その後</b> 探索 を", terms) == [["探索", "탐색"]]
    assert relevant_terms("探查", terms) == [["探查", "탐색"]]
    assert relevant_terms(None, terms) == []


# ---------------------------------------------------------------- 넣기
def _compose(src, ko, frames, offsets=None, style=None, lines=None, terms=TERMS):
    doc, sdoc = pymupdf.open(), pymupdf.open()
    page, sp = doc.new_page(width=180, height=200), sdoc.new_page(width=180, height=200)
    layout = {"lines": lines or [_line(39, 133)], "dividers_pt": [], "icons": [], "frames_pt": frames, "frame_terms": terms}
    reg = {"name": "본문", "kind": "text", "rect_pt": list(RECT), "style_defaults": style or {}, "text_layout": layout}
    rec = tc.compose_page(page, sp, {"regions": [reg]}, {"본문": {"ko": ko, "source": src}}, offsets=offsets)["본문"]
    return rec, cc.issues(reg, rec), dict(zip(rec["lines"], rec["line_boxes_pt"]))


def _inside(box, frame):
    return frame[0] < box[0] and box[2] < frame[2] and frame[1] < box[1] and box[3] < frame[3]


SRC, KO = "その後 探索 を行ってもよい", "그 후 탐색을 해도 된다"


def test_word_is_centred_in_the_frame_and_the_rest_stays_outside():
    rec, found, box = _compose(SRC, KO, [MID])
    assert rec["lines"] == ["그 후", "탐색", "을 해도 된다"] and found == []
    assert _inside(box["탐색"], MID)
    assert abs(sum(box["탐색"][::2]) / 2 - 75) < 0.3
    assert box["그 후"][2] < MID[0] and box["을 해도 된다"][0] > MID[2]


def test_unknown_word_is_set_as_before_and_reported():
    rec, found, _ = _compose(SRC, KO, [MID], terms=[])
    assert rec["lines"] == [KO] and found == [cc.STATUS_FRAME]
    rec, _, _ = _compose(SRC, KO, [MID], style={"fit_frames": False})
    assert rec["lines"] == [KO]


def test_moved_text_leaves_the_word_in_the_frame():
    """결과 보기에서 글 위치를 옮겨도 테두리는 제자리다: 테두리가 있는 줄은 그대로, 다른 줄만 옮겨진다."""
    lines = [_line(39, 133), _line(39, 133, 124)]
    src, ko = SRC + "\n次の行を読む", KO + "\n다음 줄을 읽는다"
    _, _, a = _compose(src, ko, [MID], lines=lines)
    rec, found, b = _compose(src, ko, [MID], offsets={"본문": (-6, 2)}, lines=lines)
    assert found == [] and rec["offset_pt"] == [-6, 2]
    assert b["탐색"] == pytest.approx(a["탐색"], abs=0.05) and _inside(b["탐색"], MID)
    assert b["다음 줄을 읽는다"][0] == pytest.approx(a["다음 줄을 읽는다"][0] - 6, abs=0.05)


def test_long_text_that_does_not_fit_beside_the_frame_is_set_as_before():
    ko = "그 후 탐색을 해도 되고 카드를 한 장 더 뽑은 다음 차례를 마친다"
    rec, found, _ = _compose(SRC, ko, [MID])
    assert "탐색" not in rec["lines"] and found == [cc.STATUS_FRAME]


def test_pieces_of_a_framed_line_have_one_size():
    """좁은 테두리 때문에 낱말이 줄면 그 줄의 다른 조각도 같은 크기로, 다른 줄은 그대로."""
    lines = [_line(39, 133), _line(39, 133, 124)]
    narrow = [68.7, 108, 81.3, 118]
    doc = pymupdf.open()
    page = doc.new_page(width=180, height=200)
    layout = {"lines": lines, "dividers_pt": [], "icons": [], "frames_pt": [narrow], "frame_terms": TERMS}
    rec = tc.compose_layout_region(page, RECT, KO + "\n다음 줄을 읽는다", {}, layout, source_text=SRC + "\n次の行を読む")
    sizes = {}  # 글자 -> 크기
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            for sp in ln["spans"]:
                sizes.update({ch: round(sp["size"], 2) for ch in sp["text"]})
    assert "탐색" in rec["lines"]
    assert sizes["탐"] == sizes["후"] == sizes["해"] < sizes["읽"]


@pytest.mark.parametrize("ko, src, frame", [("그 후 탐색.", "その後 探索。", MID),
                                            ("2. 탐색을 한다", "２回 探索する", [57, 108, 75, 118])])
def test_pieces_share_one_baseline(ko, src, frame):
    """마침표·숫자만 있는 조각이 떠오르지 않는다: 기준선은 하나다."""
    def baselines(frames):
        page = pymupdf.open().new_page(width=180, height=200)
        layout = {"lines": [_line(39, 90)], "dividers_pt": [], "icons": [], "frames_pt": frames, "frame_terms": TERMS}
        rec = tc.compose_layout_region(page, RECT, ko, {}, layout, source_text=src)
        return rec, {round(sp["origin"][1], 1) for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])
                     for sp in ln["spans"] if sp["text"].strip()}
    rec, ys = baselines([frame])
    assert "탐색" in rec["lines"] and len(rec["lines"]) >= 2
    assert len(ys) == 1
    plain, ys0 = baselines([])
    assert ys == ys0 or rec["size_pt"] < plain["size_pt"]  # 글자가 줄면 기준선도 조금 올라간다


def test_indented_line_does_not_start_further_left():
    """들여 쓴 줄 앞에는 지우지 않은 그림이 남아 있을 수 있다."""
    lines = [{**_line(60, 133), "align": "left"}, {**_line(39, 133, 120), "align": "left"}]
    src, ko = "その後探索を行う\n次の行を読む", "그 후 탐색을 한다\n다음 줄을 읽는다"
    frame = [87, 108, 107, 118]
    rec, _, box = _compose(src, ko, [frame], lines=lines)
    assert "탐색" in rec["lines"] and box["그 후"][0] >= 60
    rec, _, box = _compose(src, ko.replace("그 후", "그다음에 곧바로"), [frame], lines=lines)
    assert min(b[0] for t, b in box.items() if t != "다음 줄을 읽는다") >= 60


def test_lead_icon_stays_with_the_framed_line(monkeypatch):
    from app import typeset_slots as ts

    seen = []
    real = ts.typeset_region
    monkeypatch.setattr(ts, "typeset_region", lambda *a, **k: seen.append(a[3].lead_icon_at) or real(*a, **k))
    monkeypatch.setattr(ts, "with_tall_lead_icons",
                        lambda lines, icons, orig=None: [{**ln, "_lead_icon_at": ("hp", 39.0, 118.0)} for ln in lines])
    _compose(SRC, KO, [MID], offsets={"본문": (-6, 2)})
    assert ("hp", 45.0, 116.0) in seen


def test_terms_are_attached_only_to_framed_regions(monkeypatch):
    from app import glossary, workspace

    monkeypatch.setattr(workspace, "project_of", lambda d: object())
    monkeypatch.setattr(glossary, "load_glossary", lambda i: {"terms": [{"source": "探索", "ko": "탐색"}]})
    metas = {1: {"regions": [{"name": "본문", "text_layout": {"frames_pt": [MID]}}]},
             2: {"regions": [{"name": "본문", "text_layout": {}}]}}
    cards = {p: {"본문": {"source": SRC}} for p in metas}
    out = tc.with_frame_terms("x", metas, cards)
    assert out[1]["regions"][0]["text_layout"]["frame_terms"] == TERMS and out[2] == metas[2]
    assert "frame_terms" not in metas[1]["regions"][0]["text_layout"]
    assert tc.with_frame_terms("x", {2: metas[2]}, cards) == {2: metas[2]}

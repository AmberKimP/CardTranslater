"""문양·큰 아이콘까지 든 큰 영역: 지울 글 줄 고르기, 감싼 아이콘의 줄 자리, 감싼 아이콘을 가리고 다시 읽기."""

import json
import types

import numpy as np

from app import icons, service
from app.erase_text import _clear_lines, _extra_lines, match_source_lines
from app.icons_place import own_line_gap
from tests.test_icon_review import _changed_project

SRC = ["あ" * 15, "あ" * 10, "あ" * 8]


def _ln(x0, y0, x1, y1, gh=None):
    return {"bbox": [x0, y0, x1, y1], "glyph_h": gh or y1 - y0}


def _card():
    """문양 두 조각, 숫자 두 조각, 본문 세 줄, 쪽 번호."""
    return [_ln(259, 24, 386, 63), _ln(290, 64, 341, 79), _ln(402, 197, 437, 243), _ln(399, 250, 438, 262),
            _ln(60, 635, 546, 668, 30), _ln(145, 687, 464, 717, 29), _ln(179, 735, 438, 766, 30), _ln(283, 884, 333, 896)]


def test_body_lines_win_over_art_when_many_lines_are_extra():
    lines = _card()
    extra = _extra_lines(lines, SRC, None, 31.0, (24, 906))
    assert [ln for ln in lines if ln not in extra] == lines[4:7]


def test_footnote_with_smaller_letters_is_a_body_line():
    lines = [_ln(259, 24, 386, 63), _ln(355, 181, 464, 240, 53), _ln(180, 635, 430, 667, 30), _ln(160, 686, 446, 716, 29),
             _ln(143, 752, 460, 771, 18)]
    assert _clear_lines(lines, ["あ" * 8, "あ" * 9, "あ" * 17]) == lines[2:]


def test_similar_lines_are_told_apart_by_letter_height_or_left_alone():
    label, body1, body2 = _ln(391, 233, 829, 279, 45), _ln(308, 635, 915, 693, 58), _ln(140, 743, 1130, 804, 58)
    src = ["あ" * 10, "あ" * 16]
    assert _clear_lines([label, body1, body2], src) == [body1, body2]
    label["glyph_h"] = 57
    label["bbox"][2] = 391 + 600
    assert _clear_lines([label, body1, body2], src) is None  # 폭도 높이도 같으면 정하지 않는다


def test_line_with_icon_is_not_measured():
    lines = [_ln(227, 24, 332, 112), _ln(130, 172, 276, 254), _ln(132, 635, 468, 664, 28), _ln(176, 684, 409, 716, 31)]
    assert _clear_lines(lines, ["FREE [[?]]", "あ" * 11, "あ" * 7]) == lines[1:]


def _tm():
    return types.SimpleNamespace(mask=np.ones((920, 620), bool), core=np.zeros((920, 620), bool), glyph_px=31.0, notes=[])


def test_number_line_not_found_does_not_shift_the_text_lines():
    """쪽 번호 줄 ‘- 45 -’가 글자로 잡히지 않고 그림이 줄 수를 채우면 마지막 글 줄이 쪽 번호로 남았다."""
    lines = [_card()[0]] + _card()[4:7]
    tm = _tm()
    out = match_source_lines(tm, {"lines": lines}, "\n".join(SRC + ["- 45 -"]))
    assert out["lines"] == lines[1:] and not any(ln.get("keep") for ln in out["lines"])
    assert tm.mask[750, 300] and not tm.mask[40, 300]


def test_icon_place_on_a_body_line_does_not_keep_that_line():
    lines = _card()
    tm = _tm()
    out = match_source_lines(tm, {"lines": lines}, "\n".join(["[[?]] 2 [[?]]"] + SRC), icon_rows=[(735, 766)])
    assert out["lines"] == lines[4:7] and tm.mask[750, 300]


# ---------------------------------------------------------------- 카드 보기
def _picture():
    img = np.full((920, 620, 3), 255, np.uint8)
    for x, y in ((260, 24), (300, 40), (340, 24)):  # 위쪽 문양 조각
        img[y:y + 34, x:x + 30] = 0
    img[180:360, 120:470] = 60  # 큰 아이콘
    for y, n in ((635, 15), (687, 10), (735, 8)):
        x = 310 - n * 16
        for i in range(n):
            img[y:y + 30, x + i * 32:x + i * 32 + 27] = 0
    return img


def test_added_icon_above_the_text_goes_before_the_first_line():
    assert own_line_gap(_picture(), "\n".join(SRC), (115, 175, 475, 365), {}) == 0


def _boxed_cell(tmp_path, name, source):
    """1쪽 칸의 아이콘을 사람이 감쌌고, 원문에서는 그 아이콘이 혼자 한 줄."""
    info, fd = _changed_project(tmp_path, name)
    f = fd / "extract" / "pages" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    tok = icons.TOKEN_RE.search(rec["regions"]["본문"]["source"]).group(0)
    rec["regions"]["본문"]["source"] = source.replace("@", tok)
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return fd, f, tok


def _read(monkeypatch, text, seen):
    def fake(client, proj, page, src_doc, model_id, out_dir, regs):
        from app.extract import ocr_excludes

        seen.append(ocr_excludes(proj.template, page))
        return {regs[0].name: {"source": text, "uncertain": False}}, 0.0, 0.0
    monkeypatch.setattr("app.extract._read_regions_once", fake)


def test_reread_hides_the_boxed_icon_and_puts_it_back(tmp_path, monkeypatch):
    fd, f, tok = _boxed_cell(tmp_path, "mask", "2\n見出し\n@\n得る")
    seen = []
    _read(monkeypatch, "見出し\n得る", seen)
    monkeypatch.setattr("app.icons_place.own_line_gap", lambda *a: 0)
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    assert len(seen[0]) == 1 and r.settled
    cell = json.loads(f.read_text(encoding="utf-8"))["regions"]["본문"]
    assert cell["source"] == f"{tok}\n見出し\n得る"  # 그림 속 2는 없고, 아이콘은 글 위로
    r = service.reread_region(fd, 1, "본문", client=object())  # ‘이 영역 다시 읽기’도 같다
    assert r.source == "[[?]]\n見出し\n得る"


def test_mask_covers_the_box_in_the_page(tmp_path):
    from app.project import load_project
    from app.service import _cells_icons as ci

    fd, _f, _tok = _boxed_cell(tmp_path, "rect", "見出し\n@\n得る")
    proj = load_project(fd)
    reg = next(r for r in proj.template.regions_for(1) if r.name == "본문")
    boxed = ci._boxed_icon_lines(fd, 1, reg)
    H, W = boxed.img.shape[:2]
    m = ci._with_icon_masks(proj, reg, boxed).template.icon_masks[0].rect
    x0, y0, x1, y1 = boxed.lines[0][0]
    assert np.allclose([(m.x - reg.rect.x) / reg.rect.w * W, (m.y - reg.rect.y) / reg.rect.h * H,
                        m.w / reg.rect.w * W, m.h / reg.rect.h * H], [x0, y0, x1 - x0, y1 - y0])
    assert not hasattr(proj.template, "icon_masks")  # 원래 것은 그대로


def test_icon_inside_a_sentence_is_not_hidden(tmp_path, monkeypatch):
    fd, _f, _tok = _boxed_cell(tmp_path, "inline", "見出し@得る")
    seen = []
    _read(monkeypatch, "見出し[[?]]得る", seen)
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    assert seen == [[]] and r.settled


def test_failed_reinsertion_keeps_the_paid_reading(tmp_path, monkeypatch):
    fd, _f, _tok = _boxed_cell(tmp_path, "fail", "見出し\n@\n得る")
    _read(monkeypatch, "見出し\n得る", [])

    def broken(*_a):
        raise RuntimeError("no lines")
    monkeypatch.setattr("app.icons_place.own_line_gap", broken)
    r = service.reread_region(fd, 1, "본문", client=object())
    assert r.state == "done" and r.source == "見出し\n得る"


def test_new_icon_is_ordered_against_known_icon_lines():
    img, src = _picture(), "\n".join(["[[a]]"] + SRC)
    known = {0: (115, 175, 475, 365)}
    assert own_line_gap(img, src, (255, 20, 375, 80), known) == 0  # 아는 아이콘보다 위
    assert own_line_gap(img, src, (115, 400, 475, 560), known) == 1  # 아는 아이콘과 첫 글 줄 사이


def test_icon_only_cell_is_not_hidden(tmp_path, monkeypatch):
    fd, _f, _tok = _boxed_cell(tmp_path, "only", "@")
    seen = []
    _read(monkeypatch, "[[?]]", seen)
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    assert seen == [[]] and r.settled


def _boxed(source_before, all_icons=False):
    from app.service._cells_icons import _BoxedIcons

    return _BoxedIcons(_picture(), "", [[(0, 0, 9, 9)] for _ in source_before], all_icons, source_before)


def test_hidden_icon_lines_are_never_lost():
    from app.service._cells_icons import _put_boxed_icons

    e = {"source": "A[[?]]\nB\nC"}  # 글 줄 속 아이콘도 있는 칸
    _put_boxed_icons(e, _boxed([0]))
    assert e["source"] == "[[?]]\nA[[?]]\nB\nC" and e["read"] == "A[[?]]\nB\nC"
    e = {"source": "A\nB"}
    _put_boxed_icons(e, _boxed([1, 5]))
    assert e["source"] == "A\n[[?]]\nB\n[[?]]"


def test_saved_boxes_are_used_only_when_every_same_named_icon_has_one(tmp_path):
    from app.project import load_project
    from app.service import _cells_icons as ci

    fd, f, tok = _boxed_cell(tmp_path, "names", "見出し\n@\n得る@")
    rec = json.loads(f.read_text(encoding="utf-8"))
    cell = rec["regions"]["본문"]
    reg = next(r for r in load_project(fd).template.regions_for(1) if r.name == "본문")
    name = tok.strip("[]")
    cell["icon_boxes"] = [{"name": name, "k": 0, "box": [1, 1, 9, 9]}]
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    assert ci._boxed_icon_lines(fd, 1, reg) is None
    cell["icon_boxes"].append({"name": name, "k": 1, "box": [20, 20, 30, 30]})
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    assert ci._boxed_icon_lines(fd, 1, reg).lines == [[(1.0, 1.0, 9.0, 9.0)]]


def test_mask_of_a_turned_region_past_the_page_edge(tmp_path):
    import dataclasses

    from app.project import load_project
    from app.regions import RatioRect
    from app.service import _cells_icons as ci

    fd, _f, _tok = _boxed_cell(tmp_path, "turn", "見出し\n@\n得る")
    proj = load_project(fd)
    reg = dataclasses.replace(proj.template.regions_for(1)[0], rect=RatioRect(0.5, 0.0, 0.7, 1.0), style={"rotate": 180})
    boxed = ci._BoxedIcons(np.zeros((100, 100, 3), np.uint8), "", [[(0, 0, 20, 10)]], True, [0])
    m = ci._with_icon_masks(proj, reg, boxed).template.icon_masks[0].rect
    assert np.allclose([m.x, m.y, m.w, m.h], [0.9, 0.9, 0.1, 0.1])


def test_empty_reading_does_not_replace_the_source(tmp_path, monkeypatch):
    fd, f, tok = _boxed_cell(tmp_path, "empty", "見出し\n@\n得る")
    _read(monkeypatch, "", [])
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    cell = json.loads(f.read_text(encoding="utf-8"))["regions"]["본문"]
    assert not r.settled and cell["source"] == f"見出し\n{tok}\n得る" and cell["uncertain"]

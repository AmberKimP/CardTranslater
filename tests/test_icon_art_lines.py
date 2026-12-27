"""문양·큰 아이콘까지 든 큰 영역: 지울 글 줄 고르기, 감싼 아이콘의 줄 자리, 감싼 아이콘을 가리고 다시 읽기."""

import json
import types

import numpy as np
import pytest

from app import icons, icons_place, project, service
from app.erase_text import _clear_lines, _extra_lines, match_source_lines
from app.icons_place import own_line_gap
from tests.test_icon_review import _changed_project
from tests.test_icons import _project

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


def test_icon_above_the_text_of_a_card_with_a_thin_footnote(monkeypatch):
    """큰 그림에 견줘 얇은 각주는 text_layout이 따로 준다(small): 그 줄을 빼고 세면 줄을 찾지 못해 아이콘이 첫 줄 아래로 갔다."""
    art, body, note = [_ln(427, 470, 850, 620, 116)], [_ln(309, 1222, 811, 1284, 60), _ln(271, 1323, 843, 1383, 58)], \
        _ln(236, 1455, 871, 1492, 36)
    lay = {"lines": art + body, "small": [note, _ln(504, 1713, 605, 1741, 28)]}
    monkeypatch.setattr("app.erase_text.text_mask", lambda *_a: None)
    monkeypatch.setattr("app.erase_text.text_layout", lambda *_a: lay)
    img, src = np.full((1800, 1150, 3), 255, np.uint8), ["あ" * 8, "あ" * 10, "あ" * 17]
    assert icons_place.sure_text_rows(img, src) == {i: ln["bbox"] for i, ln in enumerate(body + [note])}
    assert own_line_gap(img, "\n".join(src), (119, 253, 1040, 822), {}) == 0
    # 얇은 줄의 카드 번호를 ‘FREE’의 자리로 보지 않는다
    assert icons_place.sure_text_rows(img, src + ["FREE"]) == {i: ln["bbox"] for i, ln in enumerate(body + [note])}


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


def _drop_second(info, page=1):
    """원문의 둘째 [[?]]를 ‘아이콘 아님’으로 (확정 전)."""
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    o = [x for x in res.occurrences if x.page == page][1]
    return o


@pytest.mark.parametrize("line, first", [("[[?]] + [[?]]", ""), ("[[?]] [[?]]", "FREE FREE\n")])
def test_text_inside_one_box_over_the_whole_row_is_not_read(tmp_path, monkeypatch, line, first):
    """‘[그림] + [그림]’·‘FREE FREE / [그림] [그림]’을 상자 하나로 감싸고 나머지 아이콘을 지운 칸: 상자를 가리고 읽는다.
    지운 [[?]]가 확정 전이라 원문에 남아 있어 가리지 않고 읽었고, 상자 속 ‘+’·‘FREE’가 원문에 들어갔다."""
    from app.service import _cells_icons as ci

    info, fd = _project(tmp_path, "row", pages=1)
    f = fd / "extract" / "pages" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["regions"]["본문"]["source"] = f"{first}{line}\n見出し\n得る"
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    a, b = res.occurrences
    a.manual, a.box = True, [115, 100, 475, 365]
    res.groups[b.group]["staged"] = {"not_icon": True}
    icons.save_scan(work, res)
    img = _picture()
    monkeypatch.setattr(icons, "source_region", lambda *_a, **_k: (img, None))
    seen = []
    _read(monkeypatch, "見出し\n得る", seen)
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    assert len(seen[-1]) == 1 and r.settled and "FREE" not in r.source and "+" not in r.source
    assert r.source.count("[[?]]") == 2  # 지운 것은 확정할 때 빠진다 (수가 맞아야 이 글을 원문으로 쓴다)
    # 같은 높이에 상자 밖 인쇄가 있으면 그 글을 잃지 않게 가리지 않는다
    img[250:290, 530:560] = 0
    reg = next(x for x in project.load_project(fd).template.regions_for(1) if x.name == "본문")
    assert ci._boxed_icon_lines(fd, 1, reg) is None


def _two_rows(tmp_path, monkeypatch, source, *, dropped, box=(115, 175, 475, 365), host=0, img=None):
    """상자 하나로 그림을 감싸고 나머지 아이콘은 지우거나(“not_icon”) 합친(“absorbed”) 칸. dropped: {자리 순번: (상태, 상자)}."""
    info, fd = _project(tmp_path, "rows", pages=1)
    f = fd / "extract" / "pages" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["regions"]["본문"]["source"] = source
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    occ = {o.index: o for o in res.occurrences}
    occ[host].manual, occ[host].box = True, list(box)
    for k, (state, own) in dropped.items():
        occ[k].box, occ[k].manual = list(own), False
        res.groups[occ[k].group].update(not_icon=True, **({"absorbed": occ[host].id} if state == "absorbed" else {}))
    icons.save_scan(work, res)
    img = _picture() if img is None else img
    monkeypatch.setattr(icons, "source_region", lambda *_a, **_k: (img, None))
    return fd, f


@pytest.mark.parametrize("state, own", [("not_icon", ()), ("absorbed", ()), ("not_icon", (300, 280, 440, 350))])
@pytest.mark.parametrize("line", ["[[?]]", "1 [[?]] ➤ [[?]]"])
def test_one_box_over_two_icon_rows_is_used_as_the_source(tmp_path, monkeypatch, line, state, own):
    """그림 하나를 두 줄로 읽은 칸: 상자 하나로 감싸고 둘째 줄 아이콘을 모두 지우면 그 줄을 세지 않아 늘 ‘확인 필요’로 끝났다."""
    n = line.count("[[?]]")
    fd, f = _two_rows(tmp_path, monkeypatch, f"[[?]]\n{line}\n" + "\n".join(SRC),
                      dropped={k + 1: (state, own) for k in range(n)})
    seen = []
    _read(monkeypatch, "\n".join(SRC), seen)
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    assert r.settled and len(seen[-1]) == 1  # 같은 상자를 두 번 가리지 않는다
    want = "\n".join(["[[?]]", " ".join(["[[?]]"] * n)] + SRC)
    assert json.loads(f.read_text(encoding="utf-8"))["regions"]["본문"]["source"] == want


def test_deleted_row_above_the_boxed_row_keeps_its_place(tmp_path, monkeypatch):
    img = _picture()
    img[:120] = 255  # 위쪽 문양이 없으면 상자 위에는 아무것도 없다
    fd, _f = _two_rows(tmp_path, monkeypatch, "[[?]] [[?]]\n[[?]]\n" + "\n".join(SRC), host=2,
                       dropped={0: ("not_icon", ()), 1: ("not_icon", ())}, img=img)
    _read(monkeypatch, "\n".join(SRC), [])
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    assert r.settled and r.source == "\n".join(["[[?]] [[?]]", "[[?]]"] + SRC)


@pytest.mark.parametrize("why", ["own box outside", "print below the box", "print above the box", "beside"])
def test_deleted_row_not_surely_inside_the_box_is_left_for_a_person(tmp_path, monkeypatch, why):
    img, own, source, host = _picture(), (), "[[?]]\n[[?]]\n" + "\n".join(SRC), 0
    if why == "own box outside":
        own = (200, 400, 300, 480)
    elif why == "print below the box":
        img[420:500, 250:330] = 0
    elif why == "print above the box":
        host = 1  # 위쪽 문양이 상자 밖에 있다
    else:
        img[250:290, 530:560] = 0
    fd, f = _two_rows(tmp_path, monkeypatch, source, dropped={1 - host: ("not_icon", own)}, img=img, host=host)
    _read(monkeypatch, "\n".join(SRC), [])
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    cell = json.loads(f.read_text(encoding="utf-8"))["regions"]["본문"]
    assert not r.settled and cell["uncertain"] and cell["source"] == source


@pytest.mark.parametrize("state, own", [("absorbed", ()), ("not_icon", (300, 280, 440, 350))])
@pytest.mark.parametrize("read", ["", "3\n"])
def test_digit_printed_outside_the_box_is_not_lost(tmp_path, monkeypatch, state, own, read):
    """둘째 줄이 상자 안이라고 알아도 그 줄의 ‘3’이 상자 밖이면 세지 않는다: 3이 사라지거나 아이콘 위로 옮겨졌다."""
    img = _picture()
    img[290:340, 60:90] = 0
    fd, f = _two_rows(tmp_path, monkeypatch, "[[?]]\n3 [[?]]\n" + "\n".join(SRC), dropped={1: (state, own)}, img=img)
    _read(monkeypatch, read + "\n".join(SRC), [])
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    cell = json.loads(f.read_text(encoding="utf-8"))["regions"]["본문"]
    assert not r.settled and "3 [[?]]" in cell["source"]


def test_masked_words_do_not_move_the_icon_line():
    """상자 속 ‘FREE FREE’는 읽은 글에 없다: 원문의 글 줄 수로 세면 아이콘 줄이 한 줄 아래로 가 이름이 서로 바뀌었다."""
    from app.service._cells_icons import _BoxedIcons, _put_boxed_icons

    def put(source, read, before):
        e = {"source": read}
        _put_boxed_icons(e, _BoxedIcons(_picture(), source, [[(0, 0, 9, 9)]], False, [before], [2]))
        return e["source"]
    assert put("FREE FREE\n[[?]] [[?]]\n見出し[[?]]\n得る", "見出し[[?]]\n得る", 1) == "[[?]] [[?]]\n見出し[[?]]\n得る"
    assert put("見出し[[?]]\n[[?]] [[?]]\nFREE\n得る", "見出し[[?]]\n得る", 1) == "見出し[[?]]\n[[?]] [[?]]\n得る"


def test_printed_digit_taller_than_the_box_is_outside_text():
    from app.service._cells_icons import _alone_in_row

    img = np.full((400, 600, 3), 255, np.uint8)
    img[200:240, 300:340] = 60
    assert _alone_in_row(img, [(298, 198, 342, 242)])
    img[195:245, 250:275] = 0
    assert not _alone_in_row(img, [(298, 198, 342, 242)])


@pytest.mark.parametrize("sliver", [(slice(205, 235), slice(0, 2)), (slice(205, 235), slice(598, 600))])
def test_card_border_sliver_at_the_region_edge_is_not_text(sliver):
    from app.service._cells_icons import _alone_in_row

    img = np.full((400, 600, 3), 255, np.uint8)
    img[200:240, 300:340] = 60
    img[sliver] = 0
    assert _alone_in_row(img, [(298, 198, 342, 242)])
    img[sliver] = 255
    img[205:235, 40:42] = 0  # 가장자리에서 떨어진 가는 획(‘1’)은 글자다
    assert not _alone_in_row(img, [(298, 198, 342, 242)])


@pytest.mark.parametrize("row, line, masked", [
    ((150, 200, 400, 230), "FREE", True), ((150, 200, 400, 230), "あ" * 15, False), ((150, 200, 490, 230), "FREE", False)])
def test_only_short_words_wholly_inside_the_box_are_masked(tmp_path, monkeypatch, row, line, masked):
    from app.project import load_project
    from app.service import _cells_icons as ci

    fd, f, tok = _boxed_cell(tmp_path, "inside", f"{line}\n@\n得る")
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["regions"]["본문"]["icon_boxes"] = [{"name": tok.strip("[]"), "k": 0, "box": [115, 175, 475, 365]}]
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(icons, "load_scan", lambda *_a: icons.ScanResult())
    monkeypatch.setattr(icons, "source_region", lambda *_a, **_k: (_picture(), None))
    monkeypatch.setattr("app.icons_place.sure_text_rows", lambda *_a: {0: list(row), 2: [200, 700, 300, 730]})
    reg = next(r for r in load_project(fd).template.regions_for(1) if r.name == "본문")
    assert bool(ci._boxed_icon_lines(fd, 1, reg)) is masked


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


# ---------------------------------------------------------------- 그림의 일부인 줄 · 얇은 줄 · 숫자 폭 (1.71.1)
def _match(lines, src, small=(), **kw):
    tm = _tm()
    out = match_source_lines(tm, {"lines": lines, **({"small": list(small)} if small else {})}, "\n".join(src), **kw)
    return tm, out


BODY = [_ln(132, 635, 468, 664, 28), _ln(176, 684, 409, 716, 31), _ln(114, 735, 494, 764, 27)]
BODY_SRC = ["あ" * 11, "あ" * 7, "あ" * 13]


def test_label_with_unknown_icon_stays_in_the_picture():
    """‘FREE [[?]]’를 맨 위 문양에 맞춰 문양을 지우던 것. 이름 없는 아이콘은 지우면 다시 그릴 수 없다."""
    emblem, art = _ln(227, 24, 332, 112), _ln(130, 172, 276, 254)
    tm, out = _match([emblem, art] + BODY, ["FREE [[?]]"] + BODY_SRC)
    assert out["lines"] == BODY and out["kept_labels"] == [0]
    assert not tm.mask[60, 280] and not tm.mask[210, 200] and tm.mask[650, 300]


def test_emblem_is_not_erased_as_a_label_taken_for_the_icon_row():
    """‘FREE FREE’ 줄을 그 아래 아이콘의 자리로 보고 빼면, 맨 위 문양이 ‘FREE FREE’ 줄이 되어 지워졌다."""
    emblem, free = _ln(228, 24, 379, 108, 84), _ln(146, 207, 469, 243, 35)
    src = ["FREE FREE", "[[coin]]"] + BODY_SRC
    tm, out = _match([emblem, free] + BODY, src, icon_rows=[(205, 245)])
    assert out["lines"] == BODY and out["kept_labels"] == [0]
    assert not tm.mask[24:108, 228:379].any() and not tm.mask[207:243, 146:469].any() and tm.mask[650, 300]
    # 아이콘 줄이 앞에 있어도 원문 줄 번호는 그대로다
    _tm_, out = _match([emblem, free] + BODY, [src[1], src[0]] + BODY_SRC, icon_rows=[(205, 245)])
    assert out["lines"] == BODY and out["kept_labels"] == [1]


@pytest.mark.parametrize("emblem", [_ln(228, 24, 379, 108, 84), _ln(250, 24, 355, 112, 88), _ln(260, 24, 340, 112, 88)])
def test_emblem_is_not_erased_as_one_short_label(emblem):
    """‘FREE’ 하나는 문양 폭으로도 절반이 찬다: 뺀 줄에 그 글이 들어가는지까지 본다."""
    free = _ln(146, 207, 316, 243, 35)
    tm, out = _match([emblem, free] + BODY, ["FREE", "[[coin]]"] + BODY_SRC, icon_rows=[(205, 245)])
    assert out["lines"] == BODY and out["kept_labels"] == [0] and not tm.mask[24:108, 260:340].any()


def test_large_title_in_a_narrow_font_is_not_an_emblem():
    """좁은 글꼴의 ‘TITLE’은 폭이 문양과 같지만 글자마다 떨어져 있다."""
    title, icons_row = _ln(200, 100, 385, 185, 85), _ln(150, 590, 400, 625, 35)
    tm = _tm()
    for x in range(200, 385, 38):
        tm.core[100:185, x:x + 33] = True
    out = match_source_lines(tm, {"lines": [title, icons_row] + BODY}, "\n".join(["TITLE", "[[coin]]"] + BODY_SRC),
                             icon_rows=[(590, 625)])
    assert "kept_labels" not in out and out["lines"] == [title] + BODY


def test_emblem_is_kept_when_the_card_number_was_read_too():
    emblem, free, number = _ln(228, 24, 379, 108, 84), _ln(146, 207, 469, 243, 35), _ln(270, 820, 330, 840, 20)
    _tm_, out = _match([emblem, free] + BODY + [number], ["FREE FREE", "[[coin]]"] + BODY_SRC + ["A-001"],
                       icon_rows=[(205, 245)])
    assert out["lines"] == BODY + [number] and out["kept_labels"] == [0]


@pytest.mark.parametrize("title", [_ln(200, 540, 380, 580, 40), _ln(150, 100, 480, 170, 70)])
def test_latin_title_that_fits_its_line_is_still_erased(title):
    icons_row = _ln(150, 590, 400, 625, 35)  # 아이콘 여러 개로 된 줄에도 제목이 들어갈 폭은 된다
    _tm_, out = _match([title, icons_row] + BODY, ["BATTLE", "[[coin]]"] + BODY_SRC, icon_rows=[(590, 625)])
    assert "kept_labels" not in out and out["lines"] == [title] + BODY


def test_named_label_stays_only_when_much_taller_than_the_body():
    art = _ln(130, 172, 330, 254, 82)
    _tm_, out = _match([art] + BODY, ["FREE [[coin]]"] + BODY_SRC)
    assert out["kept_labels"] == [0]
    row = _ln(130, 572, 270, 602, 30)  # 본문 크기의 줄은 예전처럼 지우고 다시 그린다
    _tm_, out = _match([row] + BODY, ["FREE [[coin]]"] + BODY_SRC)
    assert "kept_labels" not in out and out["lines"] == [row] + BODY


def test_line_with_japanese_words_is_not_a_label():
    row = _ln(130, 572, 270, 602, 30)
    _tm_, out = _match([row] + BODY, ["得る [[?]]"] + BODY_SRC)
    assert "kept_labels" not in out and row in out["lines"]


def test_thin_line_beside_big_art_is_used_only_when_the_body_needs_it():
    art, note = _ln(103, 302, 473, 418, 95), _ln(200, 800, 370, 818, 18)
    _tm_, out = _match([art] + BODY, BODY_SRC + ["あ" * 9], small=[note])
    assert out["lines"] == BODY + [note] and "small" not in out
    _tm_, out = _match([art] + BODY, BODY_SRC, small=[note])
    assert out["lines"] == BODY


def test_wide_digits_and_format_tags_still_match_the_body():
    lines = [_ln(153, 320, 452, 412), _ln(163, 657, 447, 686, 27.8), _ln(208, 707, 398, 735, 27.8)]
    assert _clear_lines(lines, ["6を9、9を6として", "扱ってもよい"]) == lines[1:]
    assert _clear_lines(BODY, [f"<b>{t}</b>" for t in BODY_SRC]) == BODY


def test_piece_of_a_letter_is_erased_with_its_line():
    top, row = _ln(379, 287, 407, 301, 14), _ln(203, 302, 406, 343, 36)
    tm, out = _match([top, row], ["FREE ×3"])
    assert out["lines"] == [row] and tm.mask[294, 390]


def test_compose_leaves_out_the_kept_label():
    from app.typeset_compose import _drop_kept_labels

    entry = {"source": "FREE [[?]]\nあ\nい", "paragraph_breaks": [1, 2]}
    text, out, _b = _drop_kept_labels("FREE [[?]]\n가\n나", entry, None, [0])
    assert text == "가\n나" and out["source"] == "あ\nい" and out["paragraph_breaks"] == [1]
    text, _out, _b = _drop_kept_labels("가 나\nFREE [[?]]", entry, None, [0])  # 번역이 줄 수를 바꿨다
    assert text == "가 나"


def test_centered_line_widens_instead_of_losing_its_end(monkeypatch):
    import pymupdf

    from app import typeset_slots as ts

    def fake(_page, r, _ko, _st, **_k):
        return types.SimpleNamespace(overflow_text="" if r.width >= 60 else "둔다", size=6.0)
    monkeypatch.setattr(ts, "typeset_region", fake)
    ctx = types.SimpleNamespace(page=None, rect=pymupdf.Rect(0, 0, 100, 50))
    s = {"r": pymupdf.Rect(30, 0, 70, 10), "ko": "가", "st": types.SimpleNamespace(align="center"), "top": 0}
    assert ts._widen_centered(ctx, s).overflow_text == ""
    assert 60 <= s["r"].width < 70 and abs((s["r"].x0 + s["r"].x1) / 2 - 50) < 1e-6
    s = {**s, "r": pymupdf.Rect(30, 0, 70, 10), "st": types.SimpleNamespace(align="left")}
    assert ts._widen_centered(ctx, s) is None


def test_only_the_label_itself_leaves_the_translation():
    """같은 아이콘이 든 본문 줄이나 본문과 이은 줄을 라벨 대신 빼지 않는다."""
    from app.typeset_compose import _drop_kept_labels

    def ko(src, text, labels):
        return _drop_kept_labels(text, {"source": src}, None, labels)[0]
    assert ko("コイン[[coin]]を得て捨てる\nFREE [[coin]]", "동전 [[coin]]을 얻고\n버린다\nFREE [[coin]]", [1]) == "동전 [[coin]]을 얻고\n버린다"
    assert ko("FREE [[?]]\nカードを引く", "FREE [[?]] 카드를 뽑는다", [0]) == "FREE [[?]] 카드를 뽑는다"
    text = "손에서\nVP [[?]] 얻고 버린다\n끝"
    assert ko("手札から\nVP [[?]]\nを得て捨てる", text, [1]) == text
    assert ko("FREE [[?]]\nあ", "<b>무료</b> [[?]]\n가", [0]) == "가"
    # 아이콘 없는 영문 줄은 번역의 낱말이 늘어도 뺀다. 아이콘 줄이 밀렸으면 어느 줄인지 몰라 그대로 둔다
    assert ko("START\n[[coin]]\nあ", "게임 시작\n[[coin]]\n가", [0]) == "[[coin]]\n가"
    assert ko("START\n[[coin]]\nあ", "[[coin]]\n게임 시작\n가", [0]) == "[[coin]]\n게임 시작\n가"
    text = "[[coin]]\n게임 시작 시 카드를\n두 장 뽑고 한 장을\n버린다"  # 라벨을 본문에 이었다
    assert ko("[[coin]]\nSTART\nあ\nい", text, [1]) == text


def test_padding_of_a_kept_label_does_not_uncover_the_body():
    label = _ln(130, 597, 270, 627, 30)  # 본문 첫 줄(635) 바로 위
    tm, out = _match([label] + BODY, ["FREE [[?]]"] + BODY_SRC)
    assert out["kept_labels"] == [0] and out["kept_boxes"] == [label["bbox"]]
    assert tm.mask[635:664, 140:260].all() and not tm.mask[600:625, 140:260].any()


def test_underline_is_not_a_piece_of_a_letter():
    from app.erase_text import _piece_of

    row = _ln(203, 302, 406, 343, 36)
    assert _piece_of(_ln(379, 287, 407, 301, 14), row)
    assert not _piece_of(_ln(210, 344, 400, 348, 4), row)

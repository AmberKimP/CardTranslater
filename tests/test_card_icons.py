"""카드 보기(2B)의 아이콘·확정 규칙 (app.qt.card_icons): Qt 없이."""

from __future__ import annotations

import ast
from pathlib import Path

from app.qt import card_icons as ci


def _e(occ, state="ok", ti=0, line=1, image=True, **kw):
    return {"occ": occ, "state": state, "ti": ti, "line": line, "image": "x.png" if image else None, **kw}


def test_module_has_no_qt():
    src = (Path(__file__).resolve().parents[1] / "app" / "qt" / "card_icons.py").read_text(encoding="utf-8")
    names = [n.module or "" for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)]
    names += [a.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names]
    assert not [m for m in names if "PySide" in m or m.startswith("app.")]


def test_strip_boxed_removes_number_next_to_icon():
    cell = {"icons": [{"name": "coin", "strip": {"text": "3", "side": "before"}},
                      {"name": "heart", "strip": {"text": "2", "side": "after"}}]}
    assert ci.strip_boxed("3 [[coin]]を得る [[heart]] 2", cell) == "[[coin]]を得る [[heart]]"
    assert ci.strip_boxed("3[[coin]]", {"icons": [{"name": "coin"}]}) == "3[[coin]]"  # strip 없으면 그대로


def test_merge_plan_keeps_current_boxed_icon():
    sel = [_e("a"), _e("b"), _e("c", state="lost")]
    assert ci.merge_plan(sel, "b") == ("b", ["a", "c"])
    assert ci.merge_plan(sel, "c") == ("a", ["b", "c"])  # 위치 못 찾은 것은 남길 것이 될 수 없다
    assert ci.merge_plan([_e("a")], "a") == (None, [])
    assert ci.merge_plan([_e("a", image=False), _e("b", state="lost")], "a") == (None, [])


def test_sentence_tis_uses_selection_or_current():
    assert ci.sentence_tis([_e("a", ti=1), _e("b", ti=None)], None) == [1]
    assert ci.sentence_tis([], _e("c", ti=4)) == [4]
    assert ci.sentence_tis([], None) == []


def test_where_parts_marks_this_icon():
    src = "[[coin]]を得る\n[[?]]と[[heart]]を失う"
    assert ci.where_parts(src, _e("x", ti=2, line=2)) == ("2번 줄", "□と■を失う")
    assert ci.where_parts(src, _e("x", ti=0, line=1)) == ("1번 줄", "■を得る")
    assert ci.where_parts(src, _e("x", line=5)) == ("", "")
    assert ci.where_parts(["태그"], _e("x")) == ("", "") and ci.where_parts(src, None) == ("", "")
    assert ci.where_parts("[[a]]" + "가" * 30, _e("x"))[1].endswith("…")


def test_box_owner_redirects_to_unplaced_icon_whose_guess_holds_the_box():
    entries = [_e("me", state="lost"), _e("other", state="unnamed"), _e("done", state="ok")]
    place = {"guess": (0, 100, 10, 110),
             "marks": [{"occ": "other", "guess": True, "box": (0, 0, 20, 20)},
                       {"occ": "done", "guess": True, "box": (0, 0, 20, 20)}]}
    assert ci.box_owner(place, entries, entries[0], (2, 2, 8, 8))["occ"] == "other"
    assert ci.box_owner(place, entries, entries[0], (1, 101, 9, 109)) is None  # 제 예상 자리 안
    assert ci.box_owner(place, entries, entries[0], (50, 50, 60, 60)) is None  # 아무 예상 자리도 아님
    assert ci.box_owner({}, entries, entries[0], (2, 2, 8, 8)) is None


def test_confirm_state():
    reg = {"icons": [{"blocking": False}]}
    s = ci.confirm_state(reg, reading=False, rereading=False, has_prev=True, has_next=True)
    assert s.ok and s.enabled and not s.blocking and s.show_prev
    assert (s.prev_text, s.next_text) == (ci.PREV_CONFIRM_TEXT, ci.NEXT_CONFIRM_TEXT)
    s = ci.confirm_state({"icons": [{"blocking": True}]}, False, False, False, False)
    assert s.ok and not s.enabled and s.blocking
    assert s.prev_text == s.next_text == ci.CONFIRM_ONLY_TEXT and not s.show_prev
    assert not ci.confirm_state(reg, reading=True, rereading=False, has_prev=False, has_next=True).ok
    assert not ci.confirm_state(reg, False, True, False, True).enabled
    assert not ci.confirm_state(None, False, False, False, False).ok


def test_icon_tools():
    a, b, gone = _e("a"), _e("b"), _e("g", state="not_icon")
    t = ci.icon_tools([a, b], [a, b], a, "a", has_new_box=True, reg={"kind": "text", "source": "x"})
    assert t.save and t.add and t.delete and t.merge and t.merge_text == "합치기 (2개)" and not t.restore
    t = ci.icon_tools([gone], [gone], gone, "g", has_new_box=False, reg=None)
    assert not t.save and not t.add and not t.delete and t.restore and t.merge_text == "합치기"
    # 아이콘이 없어도 글 영역이면 새 아이콘을 넣을 수 있다 (태그 영역은 안 됨)
    assert ci.icon_tools([], [], None, None, True, {"kind": "text", "source": "글"}).add
    assert not ci.icon_tools([], [], None, None, True, {"kind": "tag_pills", "source": ["a"]}).add

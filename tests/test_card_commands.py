"""카드 보기(2B) 저장 명령 CardCommands: Qt 없이, 가짜 service로 어떤 service 함수를 어떤 값으로 부르는지 본다."""

from __future__ import annotations

import pytest

from app.qt.card_commands import CardCommands


class FakeService:
    def __init__(self):
        self.calls = []
        self.results = {}

    def __getattr__(self, name):
        def f(*a, **k):
            self.calls.append((name, a[1:], k))  # 첫 인자(프로젝트 폴더)는 뺀다
            return self.results.get(name)
        return f


def _cmd(**results):
    svc = FakeService()
    svc.results = results
    return CardCommands("P", svc), svc


def _e(occ, state="unnamed", ti=None, **kw):
    return {"occ": occ, "state": state, "ti": ti, "group": f"g-{occ}", "name": kw.pop("name", ""), **kw}


def test_open_entries_reopens_only_confirmed_icons():
    cmd, svc = _cmd(reopen_icon={"occ": "new"})
    entries = [_e("a"), _e("b", "ok", ti=2)]
    assert cmd.open_entries(entries, entries) == {"a": "a", "b": "new"}
    assert svc.calls == [("reopen_icon", ("a", 2), {})]  # 영역 첫 아이콘을 기준으로 연다


def test_not_icon_merge_restore_absorb():
    cmd, svc = _cmd()
    entries = [_e("a"), _e("b"), _e("c", "not_icon")]
    cmd.set_not_icon(entries[:2], entries)
    cmd.merge("a", ["b"], entries)
    cmd.restore([entries[2]])
    cmd.absorb("a", ("x", "y"))
    assert [c[0] for c in svc.calls] == ["set_icon_not_icon", "set_icon_not_icon", "absorb_icon_run", "restore_icon",
                                         "absorb_icon_run"]
    assert svc.calls[2][1] == ("a", ["b"]) and svc.calls[4][1] == ("a", ["x", "y"])


def test_box_problem_is_empty_when_check_fails():
    class Boom(FakeService):
        def icon_box_problem(self, *a):
            raise RuntimeError("x")
    cmd = CardCommands("P", Boom())
    assert cmd.box_problem("a", (0, 0, 1, 1)) == ""
    cmd2, _ = _cmd(icon_box_problem=None)
    assert cmd2.box_problem("a", (0, 0, 1, 1)) == ""


def test_add_box_uses_region_when_no_icons():
    cmd, svc = _cmd(add_icon_box={"occ": "n", "line": 1}, add_icon_box_region={"occ": "m", "line": 2})
    reg = {"file_dir": "F", "page": 3, "region": "본문"}
    assert cmd.add_box(reg, [], None, "B")["occ"] == "m"
    assert svc.calls[-1] == ("add_icon_box_region", ("F", 3, "본문", "B"), {})
    assert cmd.add_box(reg, [_e("a"), _e("b")], "b", "B")["occ"] == "n"
    assert svc.calls[-1] == ("add_icon_box", ("b", "B"), {})


def test_toggle_sentence_flips_kept_state():
    cmd, svc = _cmd(sentence_kept=True)
    assert cmd.toggle_sentence("a", [1]) is False
    assert svc.calls[-1] == ("keep_sentence_original", ("a", [1], False), {})


def test_name_targets_same_shape():
    e = _e("a", shape="s1")
    flat = [e, _e("b", shape="s1"), _e("c", "named", shape="s1", name="other"), _e("d", "named", shape="s1"),
            _e("f", shape="s2"), _e("g", "ok", shape="s1")]
    assert [x["occ"] for x in CardCommands.name_targets(e, flat, False)] == ["a"]
    assert [x["occ"] for x in CardCommands.name_targets(e, flat, True)] == ["a", "b", "d"]


def test_resolve_name_notes_and_fallback():
    cmd, _ = _cmd(resolve_icon_name={"name": "lily2", "renamed": True, "same_as": ""})
    name, notes = cmd.resolve_name(_e("a"), "lily", [_e("a")])
    assert name == "lily2" and "다른 아이콘의 이름" in notes[0]
    cmd, _ = _cmd(resolve_icon_name={"name": "Lily", "renamed": False, "same_as": "Lily"})
    assert cmd.resolve_name(_e("a"), "lily", [])[1] == ["같은 아이콘의 이름 ‘Lily’(으)로 적음"]

    class Boom(FakeService):
        def resolve_icon_name(self, *a, **k):
            raise RuntimeError("x")
    assert CardCommands("P", Boom()).resolve_name(_e("a"), "lily", []) == ("lily", [])


@pytest.mark.parametrize("name,ko,known,want", [
    ("", "", set(), [{"group": "g-a", "clear": True}]),
    ("lily", "백합", set(), [{"group": "g-a", "name": "lily", "ko": "백합"}]),
    ("lily", "", set(), [{"group": "g-a", "name": "lily", "ko": ""}]),  # 새 이름: 한국어 이름 비움
    ("lily", "", {"lily"}, [{"group": "g-a", "name": "lily"}]),  # 아는 이름: 한국어 이름 그대로
])
def test_name_rows(name, ko, known, want):
    assert CardCommands.name_rows([_e("a")], name, ko, known) == want


def test_confirm_marks_reread_and_still(tmp_path):
    fd = tmp_path / "f"
    r = {"state": "confirmed", "reread": [{"file_dir": str(fd), "page": 1, "region": "본문"}], "still": []}
    cmd, svc = _cmd(confirm_regions=r)
    out = cmd.confirm((fd, 1, "본문"), {})
    assert out["in_reread"] and not out["in_still"]
    assert svc.calls[-1][0] == "confirm_regions" and svc.calls[-1][1][0] == [(fd, 1, "본문")]
    cmd, _ = _cmd(confirm_regions={"state": "blocked", "blocking": ["x"]})
    assert "in_reread" not in cmd.confirm((fd, 1, "본문"), {})

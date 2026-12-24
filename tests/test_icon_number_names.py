"""설정 ‘아이콘 이름 자동 생성하지 않음’(번호 이름 icon_1 …)과, 아이콘만 있는 줄에서 ‘글자 두 줄 높이’를 묻지 않기.
실제 Claude는 부르지 않는다."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import icons, service  # noqa: E402

from tests.test_card_viewer_qt import _no_claude, _region, _viewer  # noqa: E402,F401
from tests.test_icons import _project  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def no_ai(monkeypatch):
    """AI 이름을 끄고, 그래도 물으면 실패하게."""
    service.save_icon_ai_names(False)

    def asked(*_a, **_k):
        raise AssertionError("AI에게 이름을 물었다")
    monkeypatch.setattr(icons, "suggest_names", asked)
    monkeypatch.setattr(service._settings, "ai_client", asked)


def _scan_of(info):
    return icons.load_scan(info.game_dir / "work" / "icons")


# ---------------------------------------------------------------- 번호 이름
def _pic(path, kind):
    """서로 다른 두 그림: 꽉 찬 네모 / 가는 십자."""
    a = np.zeros((60, 60, 4), np.uint8)
    if kind == "box":
        a[8:52, 8:52] = (200, 30, 30, 255)
    else:
        a[28:32, 5:55] = a[5:55, 28:32] = (10, 120, 200, 255)
    icons.save_png(a, path)
    return str(path)


def _res(tmp_path, rows, named=()):
    """rows: {묶음: (그림 종류, 줄 값, 자리 값)}."""
    occ, groups = [SimpleNamespace(id=f"n{i}", named=n, png="", unique=False, num="") for i, n in enumerate(named)], {}
    for g, (kind, gi, o) in rows.items():
        occ.append(SimpleNamespace(**{"id": g, "named": "", "unique": False, "num": "", **o,
                                      "png": _pic(tmp_path / f"{g}.png", kind) if kind else ""}))
        groups[g] = {"rep": g if kind else "", **gi}
    return SimpleNamespace(occurrences=occ, groups=groups)


@pytest.fixture
def dic(monkeypatch):
    d = {"icons": {}}
    monkeypatch.setattr(icons, "load_dictionary", lambda _i: d)
    return d["icons"]


def test_number_names_skip_used_numbers_and_share_by_shape(tmp_path, dic):
    dic.update({"Icon_1": {}, "coin": {}})
    res = _res(tmp_path, {
        "a": ("box", {"shape": "s1"}, {}),
        "b": ("cross", {"shape": "s2"}, {}),
        "a2": ("box", {"shape": "s1"}, {}),  # a와 같은 그림
        "c": ("box", {"shape": "s3"}, {}),
        "c0": ("box", {"shape": "s3", "staged": {"name": "rose", "meaning": "バラ"}}, {}),  # 사람이 적은 이름·뜻을 옮긴다
        "d": ("box", {"shape": "s4", "dict": "coin", "dict_how": "same"}, {}),
        "lost": ("", {}, {}),
        "no": ("box", {"shape": "s5", "not_icon": True}, {}),
        "no2": ("box", {"shape": "s6", "staged": {"not_icon": True}}, {}),
    }, named=["icon_3"])
    assert icons.number_names(None, res) == 4
    got = {g: gi.get("suggest") for g, gi in res.groups.items()}
    assert got == {"a": "icon_2", "a2": "icon_2", "b": "icon_4", "c": "rose", "c0": None, "d": None, "lost": None,
                   "no": None, "no2": None}
    assert res.groups["c"]["meaning"] == "バラ"
    assert icons.number_names(None, res) == 0  # 다시 해도 이름이 바뀌지 않는다


def test_different_pictures_never_share_a_number(tmp_path, dic):
    """모양 값이 같아도(상자를 옮기거나 두 자리를 바꾼 예전 결과) 그림이 다르면, 그림 배경 아이콘·숫자가 다르면 다른 번호."""
    res = _res(tmp_path, {"a": ("box", {"shape": "s1", "suggest": "icon_1"}, {}), "b": ("cross", {"shape": "s1"}, {}),
                          "u": ("box", {"shape": "s1"}, {"unique": True}), "n": ("box", {"shape": "s1"}, {"num": "2"})})
    icons.number_names(None, res)
    assert [gi["suggest"] for gi in res.groups.values()] == ["icon_1", "icon_2", "icon_3", "icon_4"]


def test_number_hidden_behind_a_typed_name_is_not_reused(tmp_path, dic):
    res = _res(tmp_path, {"a": ("box", {"shape": "s1", "suggest": "icon_1", "staged": {"name": "rose"}}, {}),
                          "b": ("cross", {"shape": "s2"}, {})})
    icons.number_names(None, res)
    assert res.groups["b"]["suggest"] == "icon_2"


def test_shape_value_still_used_by_another_row_is_not_taken_again(tmp_path):
    """상자를 다른 그림으로 옮긴 자리가 예전 모양 값(다른 줄이 함께 쓰는)을 그대로 받지 않는다."""
    res = _res(tmp_path, {"o1": ("cross", {"shape": "s-o1"}, {}), "o2": ("box", {"shape": "s-o1"}, {})})
    o1 = res.occurrences[0]
    o1.group = "o1"
    got = icons.shape_of_row(res, o1, icons.shape_pair(icons.load_png(tmp_path / "o1.png")))
    assert got == "s-o1-2"
    res.groups["o2"]["shape"] = "s9"
    assert icons.shape_of_row(res, o1, icons.shape_pair(icons.load_png(tmp_path / "o1.png"))) == "s-o1"


def test_suggest_icon_name_does_not_ask_when_off(tmp_path, no_ai):
    info, _fd = _project(tmp_path, "직접")
    service.find_icons(info.dir, suggest=False)
    assert service.suggest_icon_name(info.dir, next(iter(_scan_of(info).groups)))["suggest"] == "icon_1"


def test_scan_names_icons_by_number_without_ai(tmp_path, no_ai):
    info, _fd = _project(tmp_path, "번호")
    r = service.ensure_icon_scan(info.dir, engine="api")
    assert r["state"] == "scanned" and not r["note"]
    assert [gi["suggest"] for gi in _scan_of(info).groups.values()] == ["icon_1", "icon_1"]  # 두 쪽의 같은 그림


def test_turning_it_off_names_only_icons_without_a_name(tmp_path, no_ai):
    """찾기 결과가 이미 있어도 창을 열 때 이름 없는 줄(예전에 AI가 이름을 주지 못한 줄도)에 번호 이름을 넣는다."""
    info, _fd = _project(tmp_path, "번호2")
    service.find_icons(info.dir, suggest=False)
    res = _scan_of(info)
    for gi in res.groups.values():
        gi["suggest_tried"] = True
    icons.save_scan(info.game_dir / "work" / "icons", res)
    assert service.ensure_icon_scan(info.dir)["note"] == ""
    assert {gi["suggest"] for gi in _scan_of(info).groups.values()} == {"icon_1"}


def test_number_variant_name_is_not_made_when_off():
    known = {"coin": (None, "2")}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(icons, "same_icon", lambda *_a: 1.0)
        assert icons.number_variant(None, known, "5") == "5_coin"
        service.save_icon_ai_names(False)
        assert icons.number_variant(None, known, "5") == ""


def test_saving_a_box_gives_a_number_name(qapp, tmp_path, monkeypatch, no_ai):
    info, _fd, files, v = _viewer(qapp, tmp_path, pages=1, name="numbox")
    monkeypatch.setattr(service, "engine_status", lambda: {"api": True, "claude-code": True, "message": ""})
    v._cur_occ = v._entries[0]["occ"]
    v.view.new = (1, 1, 60, 60)
    v._save_box()
    assert _region(info, files, 1)["icons"][0]["name"] == "icon_1" and v._entries[0]["name"] == "icon_1"
    assert "icon_1" in v.flash_label.text()
    v.close()


def test_settings_dialog_saves_the_choice(qapp):
    from app.qt.dialogs import SettingsDialog

    d = SettingsDialog()
    assert not d.no_icon_names.isChecked() and service.get_settings().icon_ai_names is True
    d.no_icon_names.setChecked(True)
    d.accept()
    assert service.get_settings().icon_ai_names is False and SettingsDialog().no_icon_names.isChecked()


# ---------------------------------------------------------------- 글자 두 줄 높이: 같은 줄에 글이 있을 때만
@pytest.mark.parametrize("source, asks", [
    ("AB[[?]]CD", True), ("AB\n[[?]]CD", True), ("AB[[?]]\nCD", True), ("[[coin]] AB\nCD [[?]] EF", True),
    ("AB\n[[?]]\nCD", False), ("[[?]]", False), ("AB\n2 <b>[[?]]</b>\nCD", False), ("AB [[coin]]\n[[?]] [[coin]]", False),
    ("[[?]] : [[?]]", False), ("([[?]]) → 3、", False), ("３×[[?]]=x2", False), ("a [[?]]", True), ("을 [[?]]", True),
])
def test_tall_box_is_asked_only_when_its_line_has_text(tmp_path, monkeypatch, source, asks):
    info, fd = _project(tmp_path, "두줄", pages=1)
    service.find_icons(info.dir, suggest=False)
    f = fd / "extract" / "pages" / "page-001.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["regions"]["본문"]["source"] = source
    f.write_text(json.dumps(d), encoding="utf-8")
    monkeypatch.setattr(icons, "tall_box_problem", lambda *_a: "두 줄 높이")
    occ = _scan_of(info).occurrences[0].id
    assert service.icon_box_problem(info.dir, occ, (0, 0, 50, 90)) == ("두 줄 높이" if asks else "")

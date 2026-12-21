"""그림에 숫자를 넣은 아이콘 옆의 같은 숫자 글자는 한글 넣기에서 뺀다 ("3 3✦"처럼 두 번 찍히지 않게)."""
from __future__ import annotations

from types import SimpleNamespace

from app import icons

NUMS = {"star_3": "3", "card_1": "1"}


def test_number_before_or_after_the_icon_is_dropped():
    assert icons.drop_doubled_numbers("이번 라운드에 3 [[star_3]]을 얻습니다.", NUMS) == ("이번 라운드에 [[star_3]]을 얻습니다.", 1)
    assert icons.drop_doubled_numbers("얻습니다 [[star_3]] 3.", NUMS) == ("얻습니다 [[star_3]].", 1)
    assert icons.drop_doubled_numbers("3[[star_3]] 와 1 [[card_1]]", NUMS) == ("[[star_3]] 와 [[card_1]]", 2)


def test_other_numbers_and_icons_stay():
    for text in ("13 [[star_3]]", "2 [[star_3]]", "3.5 [[star_3]]", "[[star_3]] 3장", "3 [[star]]", "[[star_3]] 31",
                 "3 카드 [[star_3]]"):
        assert icons.drop_doubled_numbers(text, NUMS) == (text, 0), text
    assert icons.drop_doubled_numbers("3 [[star_3]]", None) == ("3 [[star_3]]", 0)
    assert icons.drop_doubled_numbers(None, NUMS) == (None, 0)


def test_compose_style_carries_numbers_only_when_some_icon_has_one(monkeypatch, tmp_path):
    info = SimpleNamespace(dir=tmp_path)
    monkeypatch.setattr("app.workspace.project_of", lambda _d: info)
    monkeypatch.setattr(icons, "icons_dir", lambda _i: tmp_path / "icons")
    dic = {"icons": {"star_3": {"number": "3"}, "star": {"number": ""}, "old": {}}}
    monkeypatch.setattr(icons, "load_dictionary", lambda _i: dic)
    assert icons.style_for_compose(tmp_path)["icon_numbers"] == {"star_3": "3"}
    dic["icons"].pop("star_3")
    assert "icon_numbers" not in icons.style_for_compose(tmp_path)  # 지문이 바뀌지 않게 키를 넣지 않는다

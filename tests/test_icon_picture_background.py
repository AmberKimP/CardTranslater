"""그림 배경 칸의 아이콘은 묶지 않고, 사전 자동 맞춤도 하지 않는다.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_batch_1210.py: 1.21.0: 2B 카드 보기 (확정 아이콘 다시 열기·두 줄 높이 상자·원본 그대로·닫지 않기·이름 이어받기), 3A 가로 스크롤, 디버그 모드 버튼 크기.
"""

from __future__ import annotations

from app import icons, service

from tests.test_icon_review import _confirm_all, _set_src, _src
from tests.test_icons import _project


# ---------------------------------------------------------------- 그림 배경 칸: 비슷한 아이콘도 모두 따로
def _picture(fd, pages=(1, 2)):
    for p in pages:
        service.set_card_erase_mode(fd, p, "본문", "picture")


def test_picture_background_icons_are_not_grouped(tmp_path):
    info, fd = _project(tmp_path, "pic", pages=2)
    service.find_icons(info.dir, suggest=False)
    groups = [g for g in service.icon_review(info.dir)["groups"] if g["image"]]
    assert len(groups) == 2 and len({g["shape"] for g in groups}) == 1  # 보통 칸: 같은 아이콘 두 쪽이 같은 모양
    _picture(fd)
    service.find_icons(info.dir, suggest=False)
    groups = [g for g in service.icon_review(info.dir)["groups"] if g["image"]]
    assert len(groups) == 2 and len({g["shape"] for g in groups}) == 2 and all(g["shape_count"] == 1 for g in groups)
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    assert all(o.unique for o in scan.occurrences if o.png)


def test_picture_background_skips_dictionary_auto_match(tmp_path):
    info, fd = _project(tmp_path, "picdict", pages=2)
    service.find_icons(info.dir, suggest=False)
    assert _confirm_all(info, "lily").state == "confirmed"
    _set_src(fd, "AB[[?]]CD", page=1)
    service.find_icons(info.dir, suggest=False)
    assert _src(fd, 1) == "AB[[?]]CD"  # 원문은 확정할 때 바뀐다
    rev = {g["where"][0]["page"]: g for g in service.icon_review(info.dir)["groups"]}
    assert rev[1]["dict_how"] == "same" and rev[1]["suggest"] == "lily"  # 보통 칸: 사전과 같아 이름을 미리 채움
    _picture(fd, pages=(1,))
    service.find_icons(info.dir, suggest=False)
    assert _src(fd, 1) == "AB[[?]]CD"
    rev = {g["where"][0]["page"]: g for g in service.icon_review(info.dir)["groups"]}
    assert not rev[1].get("dict")  # 그림 배경 칸: 사전과 같다고 보지 않는다
    assert rev[2]["named"] == "lily"  # 2쪽의 확정된 [[lily]]는 확정됨 줄


def test_picture_background_same_suggestion_gets_new_name(tmp_path):
    info, fd = _project(tmp_path, "picname", pages=2)
    _picture(fd)
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    g1, g2 = [g for g, gi in res.groups.items() if gi.get("rep")]
    res.groups[g1]["suggest"] = res.groups[g2]["suggest"] = "lily"
    assert icons.resolve_suggested_name(info, res, g2) == "renamed"
    assert res.groups[g2]["suggest"] == "lily_2"


def test_picture_background_rebox_does_not_join_group(tmp_path):
    info, fd = _project(tmp_path, "picbox", pages=2)
    _picture(fd, pages=(1,))
    service.find_icons(info.dir, suggest=False)
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    o1 = next(o for o in scan.occurrences if o.page == 1)
    o2 = next(o for o in scan.occurrences if o.page == 2)
    assert o1.unique and not o2.unique and o1.group != o2.group
    r = service.set_icon_box(info.dir, o2.id, o2.box)  # 보통 칸의 자리를 다시 잡아도 그림 배경 묶음에 들어가지 않는다
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    assert {o.id: o.group for o in scan.occurrences}[o1.id] != r["group"]

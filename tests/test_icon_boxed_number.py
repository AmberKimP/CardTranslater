"""② 원문 확인: 사람이 잡은 아이콘 상자가 옆 숫자까지 감쌌으면 그 숫자는 아이콘 그림이다 (확정할 때 원문에서 뺀다)."""

from __future__ import annotations

import cv2
import numpy as np

from app import icons
from app.icons import Occurrence


def _card():
    """종이 위에 숫자 ‘2’와 그 오른쪽의 네모 아이콘 (P7 ‘2 [[prod2coins]]’ 모양)."""
    img = np.full((200, 400, 3), 235, np.uint8)
    cv2.putText(img, "2", (95, 140), cv2.FONT_HERSHEY_SIMPLEX, 3.0, (90, 60, 30), 9)
    cv2.rectangle(img, (190, 50), (300, 160), (70, 40, 20), -1)
    cv2.circle(img, (245, 105), 35, (60, 170, 200), -1)
    return img


def test_box_around_digit_and_icon_counts_the_digit():
    img = _card()
    assert icons.number_in_box(img, (90, 45, 305, 165), "before", 1)


def test_box_around_icon_only_leaves_the_digit():
    img = _card()
    assert not icons.number_in_box(img, (185, 45, 305, 165), "before", 1)


def test_manual_occurrence_number_rules():
    o = Occurrence("o1", "f", "k", 1, "본문", 0, "")
    o.manual, o.number = True, {"text": "2", "side": "before"}
    assert not o.num_in_image and o.num == ""  # 손으로 잡았고 숫자를 감싸지 않음: 숫자는 원문에 남는다
    o.number["boxed"] = True
    assert o.num_in_image and o.num == "2"
    o.manual, o.number = False, {"text": "3", "side": "after"}
    assert o.num_in_image and o.num == "3"


def test_boxed_number_finds_the_token_digit():
    from app.icons_place import _boxed_number

    img = _card()
    o = Occurrence("o1", "f", "k", 1, "본문", 0, "", ti=1)
    text = "プレイ時効果[[heart]]\n2 [[?]]"
    assert _boxed_number(img, text, o, (90, 45, 305, 165)) == {"text": "2", "side": "before", "boxed": True}
    assert _boxed_number(img, text, o, (185, 45, 305, 165)) is None
    assert _boxed_number(img, "[[?]]만", o, (90, 45, 305, 165)) is None  # 옆 숫자가 없음


def test_boxed_flag_survives_scan_save_and_load(tmp_path):
    o = Occurrence("o1", "f", "k", 1, "본문", 0, "", manual=True, number={"text": "2", "side": "before", "boxed": True})
    icons.save_scan(tmp_path, icons.ScanResult(occurrences=[o]))
    back = icons.load_scan(tmp_path).occurrences[0]
    assert back.number == {"text": "2", "side": "before", "boxed": True} and back.num_in_image


def test_box_over_the_gap_only_does_not_count_the_digit():
    img = _card()  # 숫자 x≈95..160, 아이콘 190..300: 숫자 끝만 조금 감쌈
    assert not icons.number_in_box(img, (150, 45, 305, 165), "before", 1)


def test_order_conflicts_between_stacked_icons():
    from app.icons import ScanResult
    from app.icons_place import order_conflicts

    a = Occurrence("o1", "f", "k", 5, "본문2", 0, "", line=2, order=1, group="g1", box=[10, 60, 40, 90])  # 아래
    b = Occurrence("o2", "f", "k", 5, "본문2", 1, "", line=3, order=1, group="g2", box=[10, 10, 40, 40])  # 위
    res = ScanResult(occurrences=[a, b], groups={"g1": {}, "g2": {}})
    assert order_conflicts(res, a) == ["o2"] and order_conflicts(res, b) == ["o1"]
    b.box, a.box = [10, 60, 40, 90], [10, 10, 40, 40]
    assert order_conflicts(res, a) == []


def test_erase_icon_boxes_skips_cells_out_of_text_order():
    import pymupdf

    from app.regions import RatioRect
    from app.service._translate_erase import erase_icon_boxes

    class R:
        name, style = "본문2", {}
        rect = RatioRect(0.0, 0.0, 1.0, 1.0)
    src = "常時効果\nA[[gear]]B\n[[coin]]C"
    good = {"본문2": {"source": src, "icon_boxes": [{"name": "gear", "k": 0, "box": [10, 10, 40, 40]},
                                                   {"name": "coin", "k": 0, "box": [10, 60, 40, 90]}]}}
    out = erase_icon_boxes(good, pymupdf.Rect(0, 0, 200, 300), [R])
    assert [(n, k) for n, k, _b in out["본문2"]] == [("gear", 0), ("coin", 0)]
    bad = {"본문2": {"source": src, "icon_boxes": [{"name": "gear", "k": 0, "box": [10, 60, 40, 90]},
                                                  {"name": "coin", "k": 0, "box": [10, 10, 40, 40]}]}}
    assert erase_icon_boxes(bad, pymupdf.Rect(0, 0, 200, 300), [R]) == {}
    bad["본문2"]["source"] = "生活[[house]]\n" + src  # 엇갈리지 않은 house는 쓴다 (8쪽)
    bad["본문2"]["icon_boxes"].insert(0, {"name": "house", "k": 0, "box": [10, 0, 30, 5]})
    assert [n for n, _k, _b in erase_icon_boxes(bad, pymupdf.Rect(0, 0, 200, 300), [R])["본문2"]] == ["house"]


def test_moving_a_box_far_away_drops_the_old_name_suggestion(tmp_path):
    from app import icons, service
    from tests.test_icons import _project

    info, fd = _project(tmp_path, "mv", pages=1)
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    o = res.occurrences[0]
    res.groups[o.group].update(suggest="coin_3", meaning="코인", ko="코인")
    icons.save_scan(work, res)
    service.set_icon_box(info.dir, o.id, o.box)  # 같은 자리: 제안은 그대로
    gi = icons.load_scan(work).groups[icons.load_scan(work).occurrences[0].group]
    assert gi.get("suggest") == "coin_3"
    x0, y0, x1, y1 = o.box
    w = x1 - x0
    service.set_icon_box(info.dir, o.id, [x0 + 2 * w, y0, x1 + 2 * w, y1])  # 전혀 다른 곳
    res2 = icons.load_scan(work)
    gi = res2.groups[res2.occurrences[0].group]
    assert not gi.get("suggest") and not gi.get("meaning")


def test_recheck_boxed_numbers_version_migration(tmp_path, monkeypatch):
    """예전 판(True=1)으로 본 손 상자는 한 번 더 보고, 지금 판(2)으로 본 상자는 건너뛴다. 본 뒤에는 모두 지금 판."""
    import types

    from app import icons, icons_place
    from app.icons import Occurrence

    old = Occurrence(id="o1", file="f", file_key="f", page=1, region="본문", index=0, context="", box=[0, 0, 10, 10], manual=True)
    old.num_checked = True  # 예전 scan.json의 true
    cur = Occurrence(id="o2", file="f", file_key="f", page=1, region="본문", index=0, context="", box=[0, 0, 10, 10], manual=True)
    cur.num_checked = icons.NUM_CHECK_VERSION
    res = types.SimpleNamespace(occurrences=[old, cur])
    seen, saved = [], []
    monkeypatch.setattr(icons, "load_scan", lambda work: res)
    monkeypatch.setattr(icons, "save_scan", lambda work, r: saved.append(r))
    monkeypatch.setattr(icons_place, "_occ_region", lambda info, o: seen.append(o.id) or (tmp_path, np.zeros((5, 5, 3)), ""))
    monkeypatch.setattr(icons_place, "_boxed_number", lambda *a: None)
    assert icons_place.recheck_boxed_numbers(None, tmp_path) == 0
    assert seen == ["o1"] and saved
    assert old.num_checked == cur.num_checked == icons.NUM_CHECK_VERSION


# ---------------------------------------------------------------- 어두운 바탕 카드의 상자 속 숫자
def test_number_in_box_on_dark_card():
    from app import icons

    dark = (255 - _card()).astype(np.uint8)  # 어두운 바탕에 밝은 숫자·아이콘
    assert icons.number_in_box(dark, (90, 45, 305, 165), "before", 1)
    assert not icons.number_in_box(dark, (185, 45, 305, 165), "before", 1)


# ---------------------------------------------------------------- 상자 하나로 합친 아이콘 사이의 기호·숫자
def _m(index, inside="all", host=(False, 0)):
    return {"host": host, "index": index, "inside": inside}


def _apply(text, n, merged):
    return icons.apply_icons(text, {0: "set", **{i: "" for i in range(1, n)}}, merged=merged)[0]


def test_symbols_between_merged_icons_leave_the_source():
    all4 = [_m(i) for i in (1, 2, 3, 4)]
    assert _apply("[[?]] [[?]] [[?]]\n[[?]] ➡ [[?]]\n本文", 5, all4).split() == ["[[set]]", "本文"]
    assert _apply("[[?]] [[?]] [[?]]\n1 [[?]] ➤ [[?]]\n1枚", 5, all4).split() == ["[[set]]", "1枚"]
    assert "\n\n" not in _apply("[[?]]\n[[?]] ➡\n本文", 2, [_m(1)])


def test_digit_outside_the_box_and_words_stay():
    mid = [_m(i, "mid") for i in (1, 2)]
    assert _apply("[[?]]\n1 [[?]] ➤ [[?]]\n本文", 3, mid).split() == ["[[set]]", "1", "本文"]
    assert _apply("3 [[?]] → [[?]] 5 本文", 2, [_m(1)]).split() == ["3", "[[set]]", "5", "本文"]
    assert "または" in _apply("[[?]] または [[?]]", 2, [_m(1)])
    assert "→" in _apply("[[?]] → [[?]]", 2, [])  # ‘아이콘 아님’으로만 뺀 자리


def test_named_host_and_format_tags():
    out = icons.apply_icons("[[set]] <b>→</b> [[?]] 本文", {0: ""}, merged=[_m(0, host=(True, 0))])[0]
    assert out.split() == ["[[set]]", "本文"]


def test_box_reach_sees_a_digit_left_out(monkeypatch):
    from types import SimpleNamespace

    from app import icons_place

    monkeypatch.setattr(icons_place, "_occ_picture", lambda _i, _o: (_card(), b""))
    reach = lambda box, manual=True: icons_place._box_reach(None, SimpleNamespace(manual=manual, box=box))  # noqa: E731
    assert reach([85, 45, 305, 165]) == "all"
    assert reach([185, 45, 305, 165]) == "mid"
    assert reach([85, 45, 305, 165], manual=False) == ""
    for y0, y1 in ((45, 130), (45, 120), (90, 165)):  # 상자 위나 아래 끝에 걸친 숫자도 상자 밖이다
        assert reach([185, y0, 305, y1]) == "mid"
    light = np.full((200, 400, 3), (190, 170, 140), np.uint8)  # 밝은 바탕의 흰 숫자
    cv2.putText(light, "2", (95, 140), cv2.FONT_HERSHEY_SIMPLEX, 3.0, (255, 255, 255), 9)
    cv2.rectangle(light, (190, 50), (300, 160), (70, 40, 20), -1)
    monkeypatch.setattr(icons_place, "_occ_picture", lambda _i, _o: (light, b""))
    assert reach([185, 45, 305, 165]) == "mid"


def test_reading_drops_symbols_inside_a_merged_icon():
    from app.qt.step_common import fill_icon_names

    for row in ("[[?]] ➡ [[?]]", "1 [[?]] ➤ [[?]]"):
        got = fill_icon_names(f"[[?]] [[?]] [[?]]\n{row}\n+を×", "[[set]]\n+を×", removed=True)
        assert got.split() == ["[[set]]", "+を×"] and got.count("\n") == 1
    kept = fill_icon_names("[[?]] [[?]]\n[[?]] ➡ [[?]]\n本文", "[[set]]\n➡\n本文", removed=True)
    assert "➡" in kept  # 원문에 남아 있는 글자는 읽은 결과에서도 그대로


def _reach(monkeypatch, img, box):
    from types import SimpleNamespace

    from app import icons_place

    monkeypatch.setattr(icons_place, "_occ_picture", lambda _i, _o: (img, b""))
    return icons_place._box_reach(None, SimpleNamespace(manual=True, box=box))


def test_box_reach_sees_white_cut_and_small_digits(monkeypatch):
    def card(paper=(190, 170, 140)):
        img = np.full((420, 400, 3), paper, np.uint8)
        cv2.rectangle(img, (150, 40), (330, 380), (70, 40, 20), -1)  # 세 줄짜리 진한 상자
        return img

    box = [145, 35, 335, 385]
    white = card()
    cv2.putText(white, "2", (100, 230), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255), 7)  # 상자 바로 옆
    cut = card()
    cv2.putText(cut, "2", (-14, 230), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (40, 30, 20), 7)  # 영역 왼쪽 끝에서 잘림
    small = card()
    cv2.putText(small, "2", (110, 230), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (40, 30, 20), 2)
    for img in (white, cut, small):
        assert _reach(monkeypatch, img, box) == "mid"
    plain = card()
    plain[:, :3] = (60, 50, 40)  # 카드 테두리
    plain[200:216, 60:76] = (178, 158, 128)  # 종이 얼룩
    assert _reach(monkeypatch, plain, box) == "all"


# ---------------------------------------------------------------- 어두운 바탕 카드의 아이콘 자리
def test_locate_on_dark_card_finds_the_icon_not_a_gap():
    img = np.full((90, 420, 3), 12, np.uint8)
    for x in list(range(20, 180, 32)) + list(range(260, 400, 32)):
        cv2.rectangle(img, (x, 30), (x + 22, 60), (235, 235, 225), 4)  # 속이 빈 글자 (받침 ‘ㅇ’처럼)
    cv2.circle(img, (218, 45), 18, (190, 160, 100), -1)
    box, why = icons.locate(img, "가나다라마[[ore]]바사아자차", 0)
    assert box is not None, why
    assert abs((box[0] + box[2]) / 2 - 218) < 8 and box[2] - box[0] > 28


def test_locate_with_dark_art_above_bright_paper():
    img = np.full((400, 420, 3), (250, 240, 215), np.uint8)
    img[:240] = (30, 25, 35)  # 반이 넘는 어두운 그림. 글은 밝은 종이에 있다
    assert not icons._light_on_dark(img)
    for x in list(range(20, 180, 32)) + list(range(260, 400, 32)):
        cv2.rectangle(img, (x, 290), (x + 22, 320), (40, 30, 20), 4)
    cv2.circle(img, (218, 305), 18, (190, 40, 50), -1)
    box, why = icons.locate(img, "가나다라마[[ore]]바사아자차", 0)
    assert box is not None, why
    assert box[1] > 240 and abs((box[0] + box[2]) / 2 - 218) < 8


def test_box_reach_ignores_a_corner_ornament(monkeypatch):
    img = np.full((420, 400, 3), (190, 170, 140), np.uint8)
    cv2.rectangle(img, (150, 40), (330, 380), (70, 40, 20), -1)
    cv2.fillPoly(img, [np.array([(0, 419), (0, 340), (60, 419)])], (60, 50, 40))
    assert _reach(monkeypatch, img, [145, 35, 335, 385]) == "all"

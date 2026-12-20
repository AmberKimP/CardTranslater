"""원문 확인(source check)의 아이콘 계산: 그림 속 숫자, 변형 이름, 줄 맞춤, 아이콘 줄 합치기.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_card_viewer_1310.py: 1.31.0 카드 보기 묶음: 그림 속 숫자 보이기, 다시 찾은 줄 이름 제안, 확대 칸 고정 자리, 카드 단위 영역 고치기. 실제 Claude는 부르지 않는다.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from app import service  # noqa: E402
from app.service import _extract, _source_check as sc  # noqa: E402


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))


# ---------------------------------------------------------------- 그림 속 숫자 (3쪽 ‘5 [[?]] [[?]]’)
def _row(source, icons):
    return {"source": source, "icons": icons}


def _icon(state, ti, index=None, name="", num_image=None, strip=None, pending=False):
    return {"occ": f"o{ti}", "group": f"g{ti}", "state": state, "ti": ti, "index": ti if index is None else index,
            "name": name, "num_image": num_image, "strip": strip, "pending": pending, "text": ""}


def test_unnamed_icon_number_in_picture_is_not_shown_as_text():
    row = _row("効果\n5 [[?]] [[?]]", [_icon("unnamed", 0, num_image={"text": "5", "side": "before"}),
                                     _icon("named", 1, name="card_2", pending=True)])
    assert service.strip_icon_numbers("効果\n5 [[?]] [[?]]", row) == "効果\n[[?]] [[?]]"  # 읽은 결과 표 (보이기만)
    # 저장되는 글(편집 칸·‘사용’)에는 이름 없는 자리의 숫자를 남긴다: 고쳐서 확정해도 숫자가 사라지지 않게
    assert service.preview_source(row) == "効果\n5 [[?]] [[card_2]]"
    assert service.strip_icon_numbers("効果\n5 [[?]] [[?]]", row, named_only=True) == "効果\n5 [[?]] [[?]]"
    # 전각 숫자로 읽은 결과도
    assert service.strip_icon_numbers("効果\n５ [[?]] [[?]]", row) == "効果\n[[?]] [[?]]"


def test_named_icon_strips_its_number_in_readings_but_not_when_dictionary_number_differs():
    named = _row("5 [[?]]", [_icon("named", 0, name="coin_crate_5", strip={"text": "5", "side": "before"},
                                   num_image={"text": "5", "side": "before"}, pending=True)])
    assert service.strip_icon_numbers("5 [[coin_crate_5]]", named) == "[[coin_crate_5]]"
    # 이름 정한 자리는 ‘사용’에서도 뺀다 (확정 때 confirm_icons가 같은 숫자를 빼고 icon_numbers에 남긴다)
    assert service.strip_icon_numbers("5 [[coin_crate_5]]", named, named_only=True) == "[[coin_crate_5]]"
    assert service.preview_source(named) == "[[coin_crate_5]]"
    # 사전 그림의 숫자가 다른 이름(2coinup = 2+상자)을 골랐으면 strip이 없다: 원문의 5는 남는다 (확정과 같게)
    other = _row("5 [[?]]", [_icon("named", 0, name="2coinup", strip=None,
                                   num_image={"text": "5", "side": "before"}, pending=True)])
    assert service.strip_icon_numbers("5 [[2coinup]]", other) == "5 [[2coinup]]"


def test_number_strip_leaves_text_alone_when_it_does_not_line_up():
    row = _row("5 [[?]] [[?]]", [_icon("unnamed", 0, num_image={"text": "5", "side": "before"})])
    assert service.strip_icon_numbers("5 [[?]]", row) == "5 [[?]]"  # 아이콘 수가 원문과 다름
    assert service.strip_icon_numbers("3 [[?]] [[?]]", row) == "3 [[?]] [[?]]"  # 다른 숫자
    assert service.strip_icon_numbers("[[?]] 5 [[?]]", row) == "[[?]] 5 [[?]]"  # 숫자가 다른 아이콘 옆


def test_icon_entries_carry_number_in_picture_for_unnamed_rows(monkeypatch):
    from app import icons

    class O:
        id, group, named, manual, added, reason, line, index, ti, box = "o1", "g1", "", False, False, "", 1, 0, 0, []
        file, page, region, png = "g/files/f", 1, "본문", ""
        number = {"text": "5", "side": "before"}
        num_in_image = True
        num = "5"

    res = icons.ScanResult([O()], {"g1": {"rep": "o1", "count": 1, "shape": "s1"}})

    class Info:
        pass

    monkeypatch.setattr(icons, "occ_dir", lambda info, f: f)
    out = sc._icon_entries(Info(), res, {})
    (e,) = next(iter(out.values()))
    assert e["state"] == "unnamed" and e["num_image"] == {"text": "5", "side": "before"} and e["strip"] is None


# ---------------------------------------------------------------- 다시 찾은 줄의 이름 제안
def test_unasked_groups_are_unnamed_rows_never_asked():
    from app import icons

    class O:
        def __init__(self, i, png="x.png"):
            self.id, self.png = i, png

    occ = [O(f"o{i}") for i in range(1, 8)] + [O("o8", png="")]
    res = icons.ScanResult(occ, {
        "g1": {"rep": "o1"},  # 그림 있음·이름 없음·물은 적 없음 -> 묻는다
        "g2": {"rep": "o2", "suggest": "coin"},  # 이미 제안 받음
        "g3": {"rep": "o3", "suggest_tried": True},  # 물었지만 이름을 못 받음
        "g4": {"rep": "o4", "dict": "card_2", "dict_how": "same"},  # 사전과 같음
        "g5": {"rep": "o5", "staged": {"name": "crate"}},  # 사람이 적음
        "g6": {"rep": ""},  # 위치 못 찾음 (그림 없음)
        "g7": {"rep": "o7", "not_icon": True},
        "g8": {"rep": "o8"},  # 그림 파일이 없는 자리: 물으면 한 묶음 전체가 실패해 창을 열 때마다 다시 묻게 된다
    })
    assert sc._unasked_groups(res) == {"g1"}


def test_same_shape_row_with_a_name_is_copied_not_asked(monkeypatch, tmp_path):
    """다시 찾은 줄이 이미 이름이 있는 줄과 모양이 같으면 그 이름을 옮겨 적고 모델에게 묻지 않는다
    (같은 아이콘에 서로 다른 제안 이름이 붙지 않게)."""
    from app import icons

    class O:
        def __init__(self, i):
            self.id, self.png = i, "x.png"

    res = icons.ScanResult([O("o1"), O("o2"), O("o3")], {
        "g1": {"rep": "o1", "shape": "s1", "staged": {"name": "coin_crate_5", "meaning": "coin crate 5"}},
        "g2": {"rep": "o2", "shape": "s1"},  # 새 줄, 모양 같음 -> 옮겨 적기
        "g3": {"rep": "o3", "shape": "s9"},  # 새 줄, 모양 다름 -> 묻는다
    })
    monkeypatch.setattr(icons, "save_scan", lambda work, r: None)
    got = []
    monkeypatch.setattr(_extract, "suggest_missing_names",
                        lambda info, work, r, engine="", client=None, groups=None: got.append(groups) or "")
    sc._suggest_unasked(object(), tmp_path, res, "api")
    assert res.groups["g2"]["suggest"] == "coin_crate_5" and res.groups["g2"]["meaning"] == "coin crate 5"
    assert res.groups["g2"]["suggest_tried"] and got == [{"g3"}]


def test_suggest_missing_names_asks_only_given_groups_and_marks_them(monkeypatch, tmp_path):
    from app import icons

    class O:
        def __init__(self, i):
            self.id, self.png = i, ""

    res = icons.ScanResult([O("o1"), O("o2")], {"g1": {"rep": "o1", "shape": "s1"}, "g2": {"rep": "o2", "shape": "s2"}})
    asked = []

    def fake_suggest(target, client, model, work_dir):
        asked.append(sorted(target.groups))
        for g, gi in target.groups.items():
            gi.update(suggest="coin_crate", meaning="", ko="")
        return 0.0, 0.0

    monkeypatch.setattr(icons, "suggest_names", fake_suggest)
    monkeypatch.setattr(icons, "resolve_suggested_name", lambda info, r, g: "")
    monkeypatch.setattr(icons, "save_scan", lambda work, r: None)
    note = _extract.suggest_missing_names(object(), tmp_path, res, client=object(), groups={"g1"})
    assert note == "" and asked == [["g1"]]
    assert res.groups["g1"]["suggest"] == "coin_crate" and res.groups["g1"]["suggest_tried"]
    assert "suggest" not in res.groups["g2"] and "suggest_tried" not in res.groups["g2"]


def test_suggest_failure_returns_note_and_does_not_mark(monkeypatch, tmp_path):
    from app import icons

    class O:
        id, png = "o1", ""

    res = icons.ScanResult([O()], {"g1": {"rep": "o1"}})

    def boom(*a, **k):
        raise RuntimeError("한도")

    monkeypatch.setattr(icons, "suggest_names", boom)
    note = _extract.suggest_missing_names(object(), tmp_path, res, client=object(), groups={"g1"})
    assert "이름 제안을 받지 못함" in note and not res.groups["g1"].get("suggest_tried")  # 다음에 창을 열 때 다시 묻는다


def test_ensure_icon_scan_suggests_after_region_rescan(monkeypatch, tmp_path):
    """칸만 다시 찾은 뒤에도 새 줄의 이름 제안을 받는다 (3쪽을 다시 읽은 뒤 ‘5+상자’ 이름 칸이 비어 있던 문제)."""
    from app import icons, icons_stage

    class Info:
        game_dir = tmp_path

    class O:
        id, png = "o9", "x.png"

    res = icons.ScanResult([O()], {"g9": {"rep": "o9"}})
    monkeypatch.setattr(sc, "_scan", lambda pd: (Info(), tmp_path, res))
    monkeypatch.setattr(icons, "token_count", lambda info: 1)
    monkeypatch.setattr(icons_stage, "stale_regions", lambda info, r: {("f", 3, "본문2")})
    monkeypatch.setattr(icons_stage, "rescan_regions", lambda info, work, keys: res)
    monkeypatch.setattr(icons, "recheck_boxed_numbers", lambda info, work: 0)
    got = []
    monkeypatch.setattr(_extract, "suggest_missing_names",
                        lambda info, work, r, engine="", client=None, groups=None: got.append(groups) or "")
    out = sc.ensure_icon_scan(tmp_path, engine="api", suggest=True)
    assert out["state"] == "synced" and got == [{"g9"}]
    got.clear()
    sc.ensure_icon_scan(tmp_path, engine="api", suggest=False)  # 사전 저장 뒤 다시 찾기 (suggest=False)는 묻지 않는다
    assert got == []


def test_card_region_rects_and_rescan_card_icons(tmp_path):
    from tests.test_icons import _project

    info, fd = _project(tmp_path, "rr", pages=2)
    service.find_icons(info.dir, suggest=False)
    r = service.card_region_rects(fd, [1, 2])
    assert set(r) == {1, 2} and "본문" in r[1]
    assert service.rescan_card_icons(info.dir, [(fd, 2)]) == 1  # 그 카드의 아이콘 칸만
    assert service.rescan_card_icons(info.dir, []) == 0


# ---------------------------------------------------------------- 숫자만 다른 사전 아이콘: ‘숫자_이름’
def test_variant_name_puts_number_and_underscore_before_base():
    from app import icons

    assert icons.variant_name("2coinup", "2", "5") == "5_coinup"
    assert icons.variant_name("coin_crate_2", "2", "5") == "5_coin_crate"
    assert icons.variant_name("2_coin", "2", "10") == "10_coin"
    assert icons.variant_name("coin_up", "", "5") == "5_coin_up"  # 사전 그림에 숫자가 없는 아이콘
    assert icons.variant_name("coin", "2", "５") == "5_coin"  # 전각 숫자
    assert icons.variant_name("coin", "2", "") == ""


def test_number_variant_prefers_numbered_entry_and_needs_same_shape(monkeypatch):
    from app import icons

    known = {"2coinup": ("A", "2"), "coin_up": ("A", ""), "sword": ("B", ""), "old": ("A", None), "5_x": ("A", "5")}
    monkeypatch.setattr(icons, "same_icon", lambda a, b: 0.9 if b == "A" else 0.0)
    assert icons.number_variant("A", known, "5") == "5_coinup"  # 숫자 든 사전 아이콘 먼저 (숫자가 같은 5_x는 best_known 몫)
    del known["2coinup"]
    assert icons.number_variant("A", known, "5") == "5_coin_up"  # 없으면 숫자 없는 아이콘
    assert icons.number_variant("A", known, "") == ""  # 옆 숫자가 없는 자리는 아님
    monkeypatch.setattr(icons, "same_icon", lambda a, b: 0.5)
    assert icons.number_variant("A", known, "5") == ""  # 모양이 다르면 없음


def test_fill_variants_prefills_unnamed_numbered_rows(monkeypatch, tmp_path):
    from app import icons, icons_cells

    class O:
        def __init__(self, i, num, png="x.png", named=""):
            self.id, self.num, self.png, self.named, self.unique, self.variant = i, num, png, named, False, ""

    res = icons.ScanResult([O("o1", "5"), O("o2", ""), O("o3", "5")], {
        "g1": {"rep": "o1"},  # 숫자 있는 이름 없는 줄 -> 채움
        "g2": {"rep": "o2"},  # 옆 숫자 없음 -> 그대로
        "g3": {"rep": "o3", "staged": {"name": "mine"}},  # 사람이 적은 이름 -> 그대로
    })
    monkeypatch.setattr(icons, "_known_shapes", lambda info: {"2coinup": ("A", "2")})
    monkeypatch.setattr(icons_cells, "load_png", lambda p: None)
    monkeypatch.setattr(icons, "shape_pair", lambda a: "A")
    monkeypatch.setattr(icons, "same_icon", lambda a, b: 0.95)
    monkeypatch.setattr(icons, "save_scan", lambda work, r: None)
    assert sc._fill_variants(object(), tmp_path, res) == 1
    assert res.groups["g1"]["dict"] == "5_coinup" and res.groups["g1"]["dict_how"] == "variant"
    assert "dict" not in res.groups["g2"] and "dict" not in res.groups["g3"]
    assert icons.prefill_name(res.groups["g1"]) == "5_coinup"
    assert not icons.needs_suggest(res.groups["g1"])  # 이름이 채워진 줄은 모델에게 묻지 않는다
    assert sc._unasked_groups(res) == {"g2"}  # 이름이 채워진 g1은 묻지 않고, 숫자 없는 g2만 묻는다


# ---------------------------------------------------------------- 1쪽: 줄마다 하나씩 적힌 아래 아이콘 줄
def test_merge_icon_lines_joins_consecutive_icon_only_lines():
    from app import icons

    src = "常時効果\n迷宮タイルを得るたび\n[[?]]を得る\nプレイ時効果\n[[?]]\n[[?]]\n[[?]]\n[[?]]"
    assert icons.merge_icon_lines(src) == "常時効果\n迷宮タイルを得るたび\n[[?]]を得る\nプレイ時効果\n[[?]] [[?]] [[?]] [[?]]"
    assert icons.merge_icon_lines("A[[?]]\n[[?]]B") == "A[[?]]\n[[?]]B"  # 글이 있는 줄은 합치지 않는다
    assert icons.merge_icon_lines("[[a]]\nX\n[[b]]") == "[[a]]\nX\n[[b]]"  # 이어지지 않은 아이콘 줄


def test_locate_prefers_merged_icon_lines_only_when_line_count_mismatches(monkeypatch):
    from app import icons

    calls = []

    def once(img, text, index):
        calls.append(text.count("\n"))
        return ((1, 2, 3, 4), "") if "[[?]] [[?]]" in text else ((9, 9, 9, 9), "")

    monkeypatch.setattr(icons, "_locate_once", once)
    src = "X[[?]]\n[[?]]\n[[?]]"
    monkeypatch.setattr(icons, "_bands_from", lambda *a, **k: [(0, 1), (2, 3)])  # 그림 2줄, 원문 3줄 -> 합친 원문 먼저
    assert icons.locate(None if False else __import__("numpy").zeros((40, 40, 3), "uint8"), src, 1)[0] == (1, 2, 3, 4)
    monkeypatch.setattr(icons, "_bands_from", lambda *a, **k: [(0, 1), (2, 3), (4, 5)])  # 줄 수가 꼭 맞음 -> 원문 그대로
    assert icons.locate(__import__("numpy").zeros((40, 40, 3), "uint8"), src, 1)[0] == (9, 9, 9, 9)


def test_reread_with_icon_moved_off_a_text_line_is_not_hidden():
    from app.qt.source_text import same_but_icon_layout

    reading = "迷宮タイルを得るたび\n[[?]]を得る\nプレイ時効果\n[[?]] [[?]]"
    wrong = "迷宮タイルを得るたび\nを得る\nプレイ時効果\n[[coin]]\n[[potion]]"
    assert not same_but_icon_layout(reading, wrong, True)  # 글 줄의 아이콘이 다른 줄로: 다시 읽은 결과를 보인다
    # 아이콘만 있는 줄의 배치(한 줄 ↔ 여러 줄)만 다르면 예전처럼 카드 보기에서 정한 대로
    assert same_but_icon_layout("A[[?]]B\n[[?]] [[?]]", "A[[x]]B\n[[y]]\n[[z]]", True)


# ---------------------------------------------------------------- 5쪽: 이름표 줄 + 원문에 없는 아이콘 줄, 글 줄 아이콘 높이
def _synthetic_lines():
    """원문: 이름표(常時効果) · 글+아이콘 줄 · [[?]] 줄 · 이름표(プレイ時効果). 그림: 글 줄 두 개 + 아래 큰 아이콘 줄 (이름표는 안 잡힘)."""
    lines = ["常時効果", "ジャンク[[?]]タグを得るたび", "[[?]]を得る", "プレイ時効果"]
    bands = [(170, 264), (300, 350), (658, 849)]
    comps = []
    for x in range(230, 960, 60):  # 1째 글 줄: 글자 12개
        comps.append((x, 190, 50, 50, 900))
    comps += [(450, 270, 100, 100, 5000), (570, 300, 50, 50, 900), (624, 300, 50, 50, 900), (687, 300, 47, 49, 900)]
    comps.append((526, 658, 133, 191, 9000))  # 아래 포션 (원문에 없음)
    return lines, bands, comps


def test_line_pairing_drops_label_lines_and_unsourced_icon_band():
    from app import icons

    lines, bands, comps = _synthetic_lines()
    pairing, cost = icons.line_pairing(lines, bands, comps)
    assert pairing.get(1) == 0 and pairing.get(2) == 1 and cost < 0.35
    assert icons._match_line(lines, 1, bands, comps) == 0 and icons._match_line(lines, 2, bands, comps) == 1


def test_insert_at_uses_paired_line_band_for_new_icon():
    """아이콘 추가: 같은 줄에 자리를 아는 아이콘이 없으면 상자가 든 글자 높이 띠의 원문 줄에 넣는다
    (예전: 높이 비율로 위 톱니 줄 ‘ジャンク[[?]][[?]]タグ’에 들어갔다)."""
    from app import icons_place

    src = "常時効果\nジャンク[[?]]タグを得るたび\nを得る\nプレイ時効果"
    box = (448, 260, 565, 376)
    lb = {1: (169, 264, 230, 960), 2: (300, 350, 570, 734), 3: (658, 849)}
    at = icons_place.insert_at(src, box, {0: [459, 163, 557, 254]}, (1201, 900), None, (0.0, 1201.0), lb)
    assert src[:at] + "[[?]]" + src[at:] == "常時効果\nジャンク[[?]]タグを得るたび\n[[?]]を得る\nプレイ時効果"
    # 짝 정보가 없으면 예전처럼 높이 비율 (회귀 확인용)
    at0 = icons_place.insert_at(src, box, {0: [459, 163, 557, 254]}, (1201, 900), None, (0.0, 1201.0))
    assert "ジャンク" in (src[:at0] + "[[?]]" + src[at0:]).split("\n")[1]


def test_locate_does_not_prefer_merged_text_when_original_is_closer(monkeypatch):
    import numpy as np

    from app import icons

    monkeypatch.setattr(icons, "_locate_once", lambda img, text, i: ((9, 9, 9, 9), "") if "\n[[b]]" in text
                        else ((1, 1, 1, 1), ""))
    # 정말 줄마다 하나씩 쌓인 아이콘 + 그림에 띠가 하나 더 (원문 4줄·합치면 3줄·그림 5줄): 원문 그대로 먼저
    monkeypatch.setattr(icons, "_bands_from", lambda *a, **k: [(0, 1)] * 5)
    assert icons.locate(np.zeros((40, 40, 3), np.uint8), "A\nB\n[[a]]\n[[b]]", 1)[0] == (9, 9, 9, 9)


def test_variant_name_keeps_other_numbers_and_skips_existing_names(monkeypatch):
    from app import icons

    assert icons.variant_name("2", "2", "5") == ""  # 숫자뿐인 이름
    assert icons.variant_name("x12y", "2", "5") == "5_x12y"  # 12 속의 2는 건드리지 않는다
    monkeypatch.setattr(icons, "same_icon", lambda a, b: 0.9)
    assert icons.number_variant("A", {"2coinup": ("A", "2"), "5_coinup": ("B", "")}, "5") == ""  # 이미 있는 이름


def test_hand_merged_set_on_text_line_stays_hidden():
    from app.qt.source_text import same_but_icon_layout

    assert same_but_icon_layout("効果[[?]] [[?]] [[?]]を得る", "効果[[set]]を得る", True)


def test_reread_shows_when_added_icon_went_to_the_wrong_text_line():
    from app.qt.source_text import same_but_icon_layout

    reading = "常時効果\nジャンク[[?]]タグを得るたび\n[[?]]を得る\nプレイ時効果\n[[?]]"
    wrong = "常時効果\nジャンク[[gear_3]][[coin]]タグを得るたび\n[[potion]]を得る\nプレイ時効果"
    assert not same_but_icon_layout(reading, wrong, True)  # 5쪽: 동전이 위 줄에 들어감 -> 다시 읽은 결과를 보인다


def test_confirmed_icon_number_in_picture_is_stripped_from_rereads():
    """확정한 아이콘(strip 없음)도 그림에 든 숫자는 다시 읽은 글에서 뺀다: 원문 칸에 ‘1[[1_coin]]’이 들어가지 않게 (10쪽)."""
    num = {"text": "1", "side": "before", "boxed": True}
    done = _row("구조물당 [[1_coin]] 감소", [_icon("ok", 0, index=-1, name="1_coin", num_image=num)])
    assert service.strip_icon_numbers("구조물당 1[[1_coin]] 감소", done, named_only=True) == "구조물당 [[1_coin]] 감소"
    assert service.strip_icon_numbers("구조물당 1[[?]] 감소", done) == "구조물당 [[?]] 감소"
    # 원문에 그 숫자가 아직 있으면 글의 일부로 본다 (빼지 않는다)
    kept = _row("구조물당 1[[1_coin]] 감소", [_icon("ok", 0, index=-1, name="1_coin", num_image=num)])
    assert service.strip_icon_numbers("구조물당 1[[1_coin]] 감소", kept, named_only=True) == "구조물당 1[[1_coin]] 감소"


def test_reread_of_confirmed_icon_matches_source_after_strip():
    """다시 읽은 ‘1[[?]]’은 숫자를 뺀 뒤 지금 원문과 같다 → 원문 칸을 바꾸지 않는다 (10쪽, _reread_done 순서)."""
    from app.qt import source_text
    from app.qt.step_common import fill_icon_names

    num = {"text": "1", "side": "before", "boxed": True}
    reg = _row("구조물당 [[1_coin]] 감소", [_icon("ok", 0, index=-1, name="1_coin", num_image=num)])
    cur = service.preview_source(reg)
    text = service.strip_icon_numbers(fill_icon_names("구조물당 1[[?]] 감소", cur, {"1_coin"}, None), reg, named_only=True)
    assert text == cur and not source_text.same_but_icon_layout(text, cur, False)
    # 원문에 다른 숫자가 있으면 그림의 숫자와 달라 지키지 않는다
    other = _row("구조물당 3[[1_coin]] 감소", [_icon("ok", 0, index=-1, name="1_coin", num_image=num)])
    assert service.strip_icon_numbers("구조물당 3[[1_coin]] 감소", other) == "구조물당 3[[1_coin]] 감소"


# ---------------------------------------------------------------- 숫자에 서식 태그가 붙은 읽기 (18쪽 ‘<b>3</b>[[?]]’)
@pytest.mark.parametrize("text, want", [
    ("場合 <b>3</b>[[?]] を得る", "場合 [[?]] を得る"),
    ("場合 <c1><b>3</b></c1> [[?]]を得る", "場合 [[?]]を得る"),
    ("<b>場合 3</b>[[?]]を得る", "<b>場合</b>[[?]]を得る"),
    ("<b>3[[?]]</b>を得る", "<b>[[?]]</b>を得る"),
])
def test_number_in_picture_is_found_through_format_tags(text, want):
    row = _row("場合 3[[?]]を得る", [_icon("unnamed", 0, num_image={"text": "3", "side": "before"})])
    got = service.strip_icon_numbers(text, row)
    assert got.replace("場合 </b>", "場合</b>") == want


def test_number_after_icon_through_tags_still_skips_unit_words():
    from app.icons import TOKEN_RE, number_near

    def near(s):
        t = TOKEN_RE.search(s)
        hit = number_near(s, t.start(), t.end())
        return hit and (hit[0], s[hit[1]:hit[2]])
    assert near("[[?]] <b>+2</b>") == ("after", "+2")
    assert near("[[?]]<b>12</b>枚") is None and near("[[?]] <b>3</b> [[?]]") is None
    assert near("[[?]]<b>1</b>2") is None


def test_precise_reading_drops_tagged_number_already_in_icon():
    from app.service._cells_icons import _reading_with_icons

    cell = {"source": "場合 [[sword_3]]を得る", "icon_numbers": [{"index": 0, "text": "3", "side": "before", "sep": ""}]}
    assert _reading_with_icons(cell, "場合 <b>3</b>[[?]]を得る") == "場合 [[sword_3]]を得る"
    assert _reading_with_icons(cell, "<b>場合 3</b>[[?]]を得る") == "<b>場合 </b>[[sword_3]]を得る"
    cell["icon_numbers"][0]["side"] = "after"
    assert _reading_with_icons(cell, "場合 [[?]] <b>3</b>") == "場合 [[sword_3]]"


def test_strip_boxed_removes_tagged_number():
    from app.qt.card_icons import strip_boxed

    def cell(side):
        return {"icons": [{"name": "sword_3", "strip": {"text": "3", "side": side}}]}
    assert strip_boxed("場合 <b>3</b>[[sword_3]]を", cell("before")) == "場合 [[sword_3]]を"
    assert strip_boxed("場合 3 [[sword_3]]を", cell("before")) == "場合 [[sword_3]]を"
    assert strip_boxed("場合 [[sword_3]] <b>3</b>", cell("after")) == "場合 [[sword_3]]"


def test_confirm_strips_tagged_number_and_records_plain_separator():
    from app.icons import apply_icons

    out, nums, n = apply_icons("場合 <b>3</b> [[?]]を得る", {0: "sword_3"}, {0: {"text": "3", "side": "before"}})
    assert out == "場合 [[sword_3]]を得る" and n == 1
    assert nums == [{"index": 0, "name": "sword_3", "text": "3", "side": "before", "sep": " "}]

"""아이콘 자리 잡기 창(icon_place)의 쪽·칸별 자리 목록과 나누기·합치기.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_icon_place_1190.py: ② 카드 보기 · 아이콘 자리 잡기 (2B): 겹친 아이콘 흡수, 둘로 나누기, 세트로 합친 뒤 창을 닫지 않고 새로 보여 주기.
- test_icon_place_list_1194.py: 1.20.0: 2B 카드 보기 — 이 칸의 아이콘 목록, 목록에서 고쳐 수정·삭제·합치기·되돌리기.
"""

from __future__ import annotations

import json

import pytest

from app import icons, service

from tests.test_icons import _add_run_partner, _project, _source


def _located(info):
    rev = service.icon_review(info.dir)
    for g in rev["groups"]:
        for w in g["where"]:
            box = service.icon_place(info.dir, w["occ"])["box"]
            if box:
                return g, w["occ"], box
    raise AssertionError("찾은 자리가 없음")


def test_overlapping_occ_skips_named_self_and_not_icon():
    marks = [{"box": [0, 0, 10, 10], "occ": "o1"}, {"box": [2, 2, 12, 12], "occ": "o2"},
             {"box": [1, 1, 9, 9], "name": "crown"}, {"box": [0, 0, 10, 10], "occ": "o3", "not_icon": True},
             {"box": [50, 50, 60, 60], "occ": "o4"}]
    assert icons.overlapping_occ(marks, [0, 0, 10, 10], exclude="o1") == ["o2"]
    assert icons.overlapping_occ(marks, None) == []


def test_split_icon_adds_placeholder_and_cuts_two_boxes(tmp_path):
    info, fd = _project(tmp_path, "split", pages=1)
    service.find_icons(info.dir, suggest=False)
    _g, occ, (x0, y0, x1, y1) = _located(info)
    mid = (x0 + x1) // 2
    r = service.split_icon_box(info.dir, occ, [x0, y0, mid, y1])  # 왼쪽 반을 감쌈 -> 왼쪽이 앞 자리
    assert _source(fd, 1) == "AB[[?]][[?]]CD"
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    by_id = {o.id: o for o in scan.occurrences}
    a, b = by_id[r["first"]], by_id[r["second"]]
    assert a.index == 0 and b.index == 1 and a.manual and b.manual
    assert a.box[2] <= b.box[0] + 1 and a.png and b.png
    with pytest.raises(ValueError):  # 상자 밖을 감싸 한쪽이 없어지면 못 나눈다
        service.split_icon_box(info.dir, r["first"], [a.box[0], a.box[1], a.box[2] + 500, a.box[3]])


def test_split_shifts_icon_number_positions_and_skips_guesses(tmp_path):
    """나누면 뒤 아이콘에 넣어 둔 숫자의 순번(icon_numbers)도 하나 밀린다. 예상 위치(점선)는 흡수 후보가 아니다."""
    import json

    info, fd = _project(tmp_path, "num", pages=1)
    service.find_icons(info.dir, suggest=False)
    _g, occ, (x0, y0, x1, y1) = _located(info)
    for f in (fd / "extract" / "pages" / "page-001.json",):
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec["regions"]["본문"]["source"] = "AB[[?]]CD[[coin]]"
        rec["regions"]["본문"]["icon_numbers"] = [{"index": 1, "name": "coin", "number": "3", "side": "right"}]
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    service.split_icon_box(info.dir, occ, [x0, y0, (x0 + x1) // 2, y1])
    r = json.loads((fd / "extract" / "pages" / "page-001.json").read_text(encoding="utf-8"))["regions"]["본문"]
    assert r["source"] == "AB[[?]][[?]]CD[[coin]]" and r["icon_numbers"][0]["index"] == 2
    assert icons.overlapping_occ([{"box": [0, 0, 10, 10], "occ": "o9", "guess": True}], [0, 0, 10, 10]) == []


def test_placeholder_runs_same_line_splits_vertical_neighbours():
    text = "[[?]][[?]] A\n[[?]]\n[[?]] B"
    assert icons.placeholder_runs(text) == [[0, 1], [2, 3]]  # 사람이 묶을 때는 줄을 넘어 이어 본다
    assert icons.placeholder_runs(text, same_line=True) == [[0, 1], [2], [3]]  # 자동 세트는 좌우로 붙은 것만


def test_unfound_partner_on_next_line_is_not_offered_for_merge(tmp_path):
    """위아래로 이어진 [[?]]: 위치를 못 찾은 아랫줄 자리는 ‘한 세트로 합칠까’에 넣지 않는다 (사람이 감쌀 때만)."""
    import json

    info, fd = _project(tmp_path, "vert", pages=1)
    host, extra = _add_run_partner(info, fd)
    work = info.game_dir / "work" / "icons"
    assert icons.run_partners(info, work, host)["unfound"] == [extra]  # 같은 줄: 묻는다
    p = fd / "extract" / "pages" / "page-001.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["regions"]["본문"]["source"] = "AB[[?]]\n[[?]]CD"
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    sp = work / "scan.json"
    scan = json.loads(sp.read_text(encoding="utf-8"))
    for o in scan["occurrences"]:
        if o["id"] == extra:
            o["line"], o["order"] = 2, 1
    sp.write_text(json.dumps(scan, ensure_ascii=False), encoding="utf-8")
    assert icons.run_partners(info, work, host)["unfound"] == []  # 아랫줄: 묻지 않는다


def _states(info, occ):
    return [(it["occ"], it["state"]) for it in service.icon_place(info.dir, occ)["items"]]


# ---------------------------------------------------------------- 엔진: 칸의 자리 목록
def test_place_items_list_every_slot_in_cell(tmp_path):
    info, fd = _project(tmp_path, "items", pages=1)
    host, extra = _add_run_partner(info, fd)
    assert _states(info, host) == [(host, "found"), (extra, "lost")]
    service.absorb_icon_run(info.dir, host, [extra])
    items = service.icon_place(info.dir, host)["items"]
    assert [(it["occ"], it["state"], it["host"]) for it in items] == [(host, "found", ""), (extra, "absorbed", host)]


def test_place_items_include_named_icons(tmp_path):
    info, fd = _project(tmp_path, "named", pages=1)
    host, extra = _add_run_partner(info, fd)
    p = fd / "extract" / "pages" / "page-001.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["regions"]["본문"]["source"] = "AB[[?]][[?]]CD[[coin]]"
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    items = service.icon_place(info.dir, host)["items"]
    assert [it["state"] for it in items] == ["found", "lost", "named"] and items[2]["name"] == "coin"


def test_boxed_absorbed_slot_drawn_as_settled(tmp_path):
    info, fd = _project(tmp_path, "boxabs", pages=1)
    host, extra = _add_run_partner(info, fd)
    sp = info.game_dir / "work" / "icons" / "scan.json"
    scan = json.loads(sp.read_text(encoding="utf-8"))
    h = next(o for o in scan["occurrences"] if o["id"] == host)
    e = next(o for o in scan["occurrences"] if o["id"] == extra)
    e.update(box=[h["box"][2], h["box"][1], h["box"][2] + 10, h["box"][3]], png=h["png"])  # 상자가 있는 자리
    sp.write_text(json.dumps(scan, ensure_ascii=False), encoding="utf-8")
    service.absorb_icon_run(info.dir, host, [extra])
    m = next(m for m in service.icon_place(info.dir, host)["marks"] if m.get("occ") == extra)
    assert m["settled"] == "absorbed" and m["not_icon"]


# ---------------------------------------------------------------- 엔진: 되돌리기
def test_restore_icon_undoes_absorb_and_not_icon(tmp_path):
    info, fd = _project(tmp_path, "restore", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.absorb_icon_run(info.dir, host, [extra])
    service.restore_icon(info.dir, extra)
    assert _states(info, host) == [(host, "found"), (extra, "lost")]
    service.set_icon_not_icon(info.dir, extra)
    assert _states(info, host)[1] == (extra, "not_icon")
    service.restore_icon(info.dir, extra)
    assert _states(info, host)[1] == (extra, "lost")
    with pytest.raises(ValueError):
        service.restore_icon(info.dir, host)  # 되돌릴 것이 없음
    gi = icons.load_scan(info.game_dir / "work" / "icons").groups
    assert not any(g.get("not_icon") or g.get("absorbed") for g in gi.values())


# ---------------------------------------------------------------- 화면: 목록에서 고르고 합치기·되돌리기·삭제
def _select(dlg, occs):
    from PySide6.QtCore import Qt

    for k in range(dlg.items.count()):
        it = dlg.items.item(k)
        it.setSelected(it.data(Qt.ItemDataRole.UserRole) in occs)


def test_restore_one_slot_of_old_multi_slot_not_icon_group(tmp_path):
    """예전 scan.json(같은 모양 자리 여럿 = 한 묶음, 묶음째 아이콘 아님)도 읽으면 자리마다 한 줄로 나뉘고,
    한 자리를 되돌려도 다른 자리는 아이콘 아님 그대로다."""
    info, fd = _project(tmp_path, "multi", pages=2)
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    sp = work / "scan.json"
    d = json.loads(sp.read_text(encoding="utf-8"))
    g = d["occurrences"][0]["group"]
    for o in d["occurrences"]:  # 1.22 이전 형식으로: 두 자리가 한 묶음
        d["groups"].pop(o["group"], None) if o["group"] != g else None
        o["group"] = g
    d["groups"][g].update(count=2, not_icon=True, suggest="coin")  # 2A에서 묶음째 아이콘 아님
    sp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    members = [o["id"] for o in d["occurrences"]]
    scan = icons.load_scan(work)
    by = {o.id: o for o in scan.occurrences}
    assert len({o.group for o in scan.occurrences}) == 2 and all(scan.groups[o.group]["count"] == 1 for o in scan.occurrences)
    assert all(scan.groups[o.group]["not_icon"] and scan.groups[o.group]["suggest"] == "coin" for o in scan.occurrences)
    assert len({scan.groups[o.group]["shape"] for o in scan.occurrences}) == 1  # 예전 묶음 = 같은 모양
    service.restore_icon(info.dir, members[0])
    scan = icons.load_scan(work)
    by = {o.id: o for o in scan.occurrences}
    assert not scan.groups[by[members[0]].group].get("not_icon")
    assert scan.groups[by[members[1]].group]["not_icon"]  # 다른 자리는 그대로


# ---------------------------------------------------------------- ‘한 세트로’ 후보: 가운데 점이 아니라 겹친 넓이 40%
def _boxed_partner(info, fd):
    host, extra = _add_run_partner(info, fd)
    sp = info.game_dir / "work" / "icons" / "scan.json"
    scan = json.loads(sp.read_text(encoding="utf-8"))
    h = next(o for o in scan["occurrences"] if o["id"] == host)
    e = next(o for o in scan["occurrences"] if o["id"] == extra)
    x0, y0, x1, y1 = h["box"]
    e.update(box=[x1, y0, x1 + (x1 - x0), y1], png=h["png"])  # 바로 오른쪽, 같은 크기
    sp.write_text(json.dumps(scan, ensure_ascii=False), encoding="utf-8")
    return host, extra, (x0, y0, x1, y1)


def test_set_candidate_uses_overlap_not_center(tmp_path):
    info, fd = _project(tmp_path, "ov40", pages=1)
    host, extra, (x0, y0, x1, y1) = _boxed_partner(info, fd)
    w = x1 - x0
    # 옆 아이콘의 45%만 덮음 (가운데 점은 밖): 예전에는 빠졌다
    r = service.set_icon_box(info.dir, host, [x0, y0, x1 + int(w * 0.45), y1])
    assert extra in r["run_unfound"]


def test_set_candidate_ignores_slight_touch(tmp_path):
    info, fd = _project(tmp_path, "ov10", pages=1)
    host, extra, (x0, y0, x1, y1) = _boxed_partner(info, fd)
    w = x1 - x0
    r = service.set_icon_box(info.dir, host, [x0, y0, x1 + max(1, int(w * 0.1)), y1])
    assert extra not in r["run_unfound"]


# ---------------------------------------------------------------- 상자 안에 든 나머지 아이콘 (다른 줄·떨어진 것까지)
def _rows_cell(tmp_path, monkeypatch, source, own=None, img=None):
    """그림 하나를 여러 줄로 읽은 칸. 첫 아이콘의 자리만 잡을 참이고, own: {순번: 찾은 자리}."""
    from tests.test_icon_art_lines import _picture

    info, fd = _project(tmp_path, "rest", pages=1)
    p = fd / "extract" / "pages" / "page-001.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["regions"]["본문"]["source"] = source
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    ids = {}
    for o in res.occurrences:
        ids[o.index] = o.id
        o.box, o.png, o.manual, o.set_of = list((own or {}).get(o.index, ())), "", False, ""
        res.groups[o.group] = {"rep": "", "count": 1}
    icons.save_scan(work, res)
    pic = _picture() if img is None else img
    monkeypatch.setattr(icons, "source_region", lambda *_a, **_k: (pic, icons_png(pic)))
    return info, fd, ids


def icons_png(img) -> bytes:
    import cv2

    return cv2.imencode(".png", img)[1].tobytes()


BODY = "\n" + "\n".join(["あ" * 15, "あ" * 10, "あ" * 8])
PICTURE_BOX = [115, 175, 475, 365]


def _asked(r):
    return r["run_unfound"] + r["box_rest"]


def test_box_over_two_rows_finds_the_rest_of_the_icons(tmp_path, monkeypatch):
    info, _fd, ids = _rows_cell(tmp_path, monkeypatch, "[[?]] ➤ [[?]]\n[[?]] [[?]]" + BODY)
    r = service.set_icon_box(info.dir, ids[0], PICTURE_BOX)
    assert _asked(r) == [ids[1], ids[2], ids[3]] and r["run_vertical"]
    assert not any(g["not_icon"] for g in service.icon_review(info.dir)["groups"])  # 묻기 전에는 합치지 않는다


def test_located_icon_counts_only_when_the_box_covers_it(tmp_path, monkeypatch):
    info, _fd, ids = _rows_cell(tmp_path, monkeypatch, "[[?]]\n[[?]] + [[?]]" + BODY,
                                own={1: (150, 280, 250, 350), 2: (300, 400, 380, 480)})
    r = service.set_icon_box(info.dir, ids[0], PICTURE_BOX)
    assert _asked(r) == [ids[1]]


def test_box_over_one_row_does_not_offer_the_other_row(tmp_path, monkeypatch):
    """아랫줄 아이콘이 상자 밖에 인쇄되어 있으면 그 줄은 나머지 아이콘이 아니다."""
    from tests.test_icon_art_lines import _picture

    img = _picture()
    img[420:500, 200:400] = 0
    info, _fd, ids = _rows_cell(tmp_path, monkeypatch, "[[?]]\n[[?]]" + BODY, img=img)
    r = service.set_icon_box(info.dir, ids[0], PICTURE_BOX)
    assert _asked(r) == [] and not r["run_vertical"]


def test_icon_in_a_text_line_is_not_offered(tmp_path, monkeypatch):
    info, _fd, ids = _rows_cell(tmp_path, monkeypatch, "[[?]]\n" + "あ" * 15 + "[[?]]\n[[?]]\n" + "あ" * 10 + "\n" + "あ" * 8)
    assert _asked(service.set_icon_box(info.dir, ids[0], PICTURE_BOX)) == []


@pytest.mark.parametrize("look", ["white icon on a dark card", "tall icon"])
def test_separate_icon_in_the_same_row_is_not_offered(tmp_path, monkeypatch, look):
    from tests.test_icon_art_lines import _picture

    img, box = _picture(), [60, 220, 160, 300]
    img[180:360] = 255
    img[225:295, 65:155] = 60
    if look == "tall icon":
        img[150:400, 400:480] = 60
    else:
        img[225:295, 400:470] = 60
        img = 255 - img
    info, _fd, ids = _rows_cell(tmp_path, monkeypatch, "[[?]] + [[?]]" + BODY, img=img)
    assert _asked(service.set_icon_box(info.dir, ids[0], box)) == []


def test_text_rows_are_measured_once_per_picture(monkeypatch):
    from app import icons_place
    from tests.test_icon_art_lines import _picture

    calls = []
    monkeypatch.setattr("app.erase_text.text_mask", lambda *_a: calls.append(1))
    monkeypatch.setattr("app.erase_text.text_layout", lambda *_a: {"lines": [], "small": []})
    monkeypatch.setattr(icons_place, "_ROWS_CACHE", icons_place.OrderedDict())
    img = _picture()
    for lines in (["あ" * 3, "あ" * 4], ["あ" * 5, "あ" * 6]):
        icons_place.sure_text_rows(img, lines)
    assert len(calls) == 1
    changed = img.copy()
    changed[0, 0] = 0
    icons_place.sure_text_rows(changed, ["あ" * 3, "あ" * 4])
    assert len(calls) == 2

"""아이콘 검토 흐름: 확정 표시, 바뀐 칸 다시 읽기, 이름 제안·겹침, ‘원본 그대로’, 이름 칸 채우기, 이름 있는 아이콘 자리.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_batch_1170.py: 1.17.0 묶음: 초기화·삭제 뒤 진행 상태, 아이콘 정의 변경 → 원문 확인, 카드 보기의 모든 아이콘 표시.
- test_batch_1180.py: 1.18.0 묶음: 아이콘 정의 뒤 ‘나중에’ 고른 칸 다시 읽기, 용어집 만들기 멈춤, 이름 겹침, 사전 값 지키기, ‘아이콘만 있음 · 원본 그대로’, 아이콘 정의 창의 사전 탭.
- test_batch_1194.py: 1.20.0: 원문 확인에서 처음 정밀 읽기 숨기기, ‘아이콘 아님’ 자리가 다시 읽은 결과로 되살아나지 않기.
- test_batch_1210.py: 1.21.0: 2B 카드 보기 (확정 아이콘 다시 열기·두 줄 높이 상자·원본 그대로·닫지 않기·이름 이어받기), 3A 가로 스크롤, 디버그 모드 버튼 크기.
"""

from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import icons, service  # noqa: E402
from app.qt.step_common import fill_icon_names, precise_index  # noqa: E402

from tests.test_icons import _add_run_partner, _project  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- B. 아이콘 정의 변경 → 원문 확인
def _confirm_all(info, name="lily"):
    rev = service.icon_review(info.dir)
    rows = [{"group": g["group"], "name": "" if g["not_icon"] else name, "meaning": "", "ko": "백합",
             "not_icon": g["not_icon"], "text": "", "scale": 1.1} for g in rev["groups"]]
    return service.confirm_icons(info.dir, rows)


def test_confirm_marks_cells_with_changed_icon_spots(tmp_path):
    """손으로 다시 잡은 자리가 있는 칸은 ‘확인 필요’가 되고 다시 읽을 칸으로 돌려준다. 그대로인 칸은 그대로."""
    info, fd = _project(tmp_path, "chg", pages=2)
    service.find_icons(info.dir, suggest=False)
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    o1 = next(o for o in scan.occurrences if o.page == 1)
    service.set_icon_box(info.dir, o1.id, o1.box)  # 1쪽: 사람이 자리를 다시 잡음
    r = _confirm_all(info)
    assert r.state == "confirmed", r.blocking
    assert [(c["page"], c["region"]) for c in r.changed_cells] == [(1, "본문")]
    cells = {(c["page"], c["region"]): c for c in service.extracted_cells(fd)}
    assert cells[(1, "본문")]["uncertain"] and cells[(1, "본문")]["icon_changed"] == ["손으로 자리를 다시 잡음"]
    assert not cells[(2, "본문")]["uncertain"] and not cells[(2, "본문")]["icon_changed"]
    # 원문 확인에서 사람이 보고 저장하면 풀린다
    service.save_source(fd, 1, "본문", cells[(1, "본문")]["source"])
    c1 = next(c for c in service.extracted_cells(fd) if (c["page"], c["region"]) == (1, "본문"))
    assert not c1["uncertain"] and not c1["icon_changed"]


def test_confirm_marks_not_icon_and_absorbed_spots(tmp_path):
    """‘아이콘 아님’으로 정한 자리(그 자리에 글자가 있었을 수 있음)와 세트로 합친 자리의 칸도 다시 읽을 칸."""
    info, fd = _project(tmp_path, "nic", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.absorb_icon_run(info.dir, host, [extra])
    r = _confirm_all(info)
    assert r.state == "confirmed", r.blocking
    assert r.changed_cells and r.changed_cells[0]["page"] == 1
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1)
    assert "세트로 합침" in c["icon_changed"]


def test_reread_cells_runs_each_and_stops_on_pause(tmp_path, monkeypatch):
    calls = []

    def fake(fd, page, region, **kw):
        calls.append((page, region))
        st = "paused" if page == 2 else "done"
        return service.RereadResult(st, source="x", reason="한도" if st == "paused" else "")

    monkeypatch.setattr(service, "reread_region", fake)
    cells = [{"file_dir": tmp_path, "page": p, "region": "본문"} for p in (1, 2, 3)]
    r = service.reread_cells(cells, engine="api")
    assert calls == [(1, "본문"), (2, "본문")] and r["done"] == 1 and r["state"] == "paused"


# ---------------------------------------------------------------- E. 카드 보기: 아이콘을 빠뜨리지 않고 보여 준다
def test_place_info_shows_unfound_neighbours_as_guesses(tmp_path):
    """위치를 못 찾은 다른 자리도 예상 자리에 보여 준다 (guess=True)."""
    info, fd = _project(tmp_path, "pl", pages=1)
    host, extra = _add_run_partner(info, fd)
    p = service.icon_place(info.dir, host)
    guesses = [m for m in p["marks"] if m.get("guess")]
    assert len(guesses) == 1 and guesses[0]["occ"] == extra and len(guesses[0]["box"]) == 4


def test_match_known_finds_dictionary_icon(tmp_path):
    """줄 배치로 못 찾은 이름 있는 아이콘은 사전 그림으로 칸 안을 찾는다."""
    info, fd = _project(tmp_path, "mk", pages=1)
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    scan = icons.load_scan(work)
    o = scan.occurrences[0]
    _fd, img, text = icons._occ_region(info, o)
    assert _confirm_all(info).state == "confirmed"
    box = icons.match_known(info, img, "lily", "AB[[lily]]CD")
    assert box is not None
    x0, y0, x1, y1 = box
    ox0, oy0, ox1, oy1 = o.box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    assert ox0 - 4 <= cx <= ox1 + 4 and oy0 - 4 <= cy <= oy1 + 4  # 처음 찾은 아이콘 자리와 같은 곳
    assert icons.match_known(info, img, "no_such_icon", text) is None


def _changed_project(tmp_path, name="chg"):
    info, fd = _project(tmp_path, name, pages=2)
    service.find_icons(info.dir, suggest=False)
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    o1 = next(o for o in scan.occurrences if o.page == 1)
    service.set_icon_box(info.dir, o1.id, o1.box)  # 1쪽: 사람이 자리를 다시 잡음
    assert _confirm_all(info).state == "confirmed"
    return info, fd


# ---------------------------------------------------------------- 1. ‘나중에 (원문 확인에서)’ → 원문 확인에서 다시 읽기
def test_changed_cells_wait_for_reread_until_read(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path)
    pending = service.icon_reread_pending([fd])
    assert [(c["page"], c["region"]) for c in pending] == [(1, "본문")]

    def fake_read(client, proj, page, src_doc, model_id, out_dir, regs):
        return {regs[0].name: {"source": "AB[[lily]]CD", "uncertain": False}}, 0.0, 0.0

    monkeypatch.setattr("app.extract._read_regions_once", fake_read)
    r = service.reread_cells(pending, client=object())
    assert r["done"] == 1
    assert service.icon_reread_pending([fd]) == []  # 다시 읽었으니 원문 확인을 열 때 또 읽지 않는다
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1)
    # 보통·정밀 읽기가 같고 지금 원문과도 (아이콘 말고) 같으면 확인이 끝난다 (예전: 사람이 저장할 때까지 ‘확인 필요’)
    assert not c["icon_changed"] and r["settled"] == 1


# ---------------------------------------------------------------- 7. 용어집 만들기: 아이콘이 바뀐 칸이 남으면 원문 확인으로
def test_finish_lists_icon_changed_cells(tmp_path):
    info, fd = _changed_project(tmp_path, "fin")
    r = service.finish_extraction(info.dir, client=object())
    assert r.state == "needs_confirmation"
    assert any(i.startswith("아이콘이 바뀐 칸 (② 원문 확인 필요): ") and i.endswith(" 1칸") for i in r.issues)


# ---------------------------------------------------------------- 3. 제안 이름이 겹칠 때
def _scan_with_two(tmp_path):
    info, fd = _project(tmp_path, "nm", pages=1)
    host, extra = _add_run_partner(info, fd)
    work = info.game_dir / "work" / "icons"
    return info, work, host, extra


def test_suggested_name_same_dictionary_icon_is_registered_as_same(tmp_path):
    import shutil

    info, fd = _project(tmp_path, "same", pages=2)
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    shutil.copytree(work, tmp_path / "scan_copy")  # 확정하면 찾기 결과가 지워지므로 같은 그림의 결과를 남겨 둔다
    assert _confirm_all(info, "lily").state == "confirmed"  # 사전에 lily
    shutil.copytree(tmp_path / "scan_copy", work, dirs_exist_ok=True)
    res = icons.load_scan(work)
    g = next(iter(res.groups))
    res.groups[g]["suggest"] = "lily"
    res.groups[g].pop("dict", None)
    assert icons.resolve_suggested_name(info, res, g) == "same_dict"
    assert res.groups[g]["dict"] == "lily" and res.groups[g]["suggest"] == "lily"


def test_suggested_name_different_icon_gets_new_name(tmp_path, monkeypatch):
    info, fd = _project(tmp_path, "diff", pages=1)
    service.find_icons(info.dir, suggest=False)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    g = next(iter(res.groups))
    res.groups[g]["suggest"] = "coin"
    monkeypatch.setattr(icons, "load_dictionary", lambda _i: {"icons": {"coin": {}, "coin_2": {}}})
    monkeypatch.setattr(icons, "_known_shapes", lambda _i: {})  # 사전 coin은 그림이 다름 (모양 없음)
    assert icons.resolve_suggested_name(info, res, g) == "renamed"
    assert res.groups[g]["suggest"] == "coin_3"


# ---------------------------------------------------------------- 사전과 같다고 고른 줄은 사전 값을 덮어쓰지 않는다
def test_keep_dict_row_does_not_overwrite_dictionary(tmp_path):
    info, fd = _project(tmp_path, "kd", pages=2)
    service.find_icons(info.dir, suggest=False)
    assert _confirm_all(info, "lily").state == "confirmed"
    service.update_icon_dictionary(info.dir, [{"name": "lily", "ko": "백합꽃", "meaning": "百合", "scale": 1.6,
                                               "reset": False}])
    for p in (1, 2):
        f = fd / "extract" / "pages" / f"page-{p:03d}.json"
        f.write_text(f.read_text(encoding="utf-8").replace("[[lily]]", "[[?]]"), encoding="utf-8")
    service.find_icons(info.dir, suggest=False)
    rev = service.icon_review(info.dir)
    rows = [{"group": g["group"], "name": "lily", "meaning": "", "ko": "", "not_icon": False, "text": "",
             "scale": None, "keep_dict": True} for g in rev["groups"]]
    assert service.confirm_icons(info.dir, rows).state == "confirmed"
    e = icons.load_dictionary(info)["icons"]["lily"]
    assert e["ko"] == "백합꽃" and float(e["scale"]) == 1.6


# ---------------------------------------------------------------- 5. 아이콘만 있음 · 원본 그대로
def test_keep_original_in_result_view_info_and_review_rows(tmp_path):
    info, fd = _project(tmp_path, "keep", pages=1)
    assert service.card_edit_info(fd, 1, "본문")["keep_original"] is False
    service.set_keep_original(fd, 1, "본문", True)
    assert service.card_edit_info(fd, 1, "본문")["keep_original"] is True
    service.set_keep_original(fd, 1, "본문", False)
    assert service.card_edit_info(fd, 1, "본문")["keep_original"] is False


def test_review_dialog_keep_button_sets_keep_original(qapp, tmp_path, monkeypatch):
    from app.qt import review as review_mod

    info, fd = _project(tmp_path, "rk", pages=1)
    calls = []
    monkeypatch.setattr(review_mod.service, "set_keep_original", lambda *a: calls.append(a))
    dlg = review_mod.TranslationReviewDialog.__new__(review_mod.TranslationReviewDialog)
    row = {"id": "x#p1#본문", "file_dir": fd, "page": 1, "region": "본문"}
    loaded = []
    dlg.current_row = lambda: row
    dlg.view_ids = ["x#p1#본문", "y"]
    dlg.edit = type("E", (), {"toPlainText": lambda self: ""})()
    dlg.load = lambda keep_id=None: loaded.append(keep_id)
    review_mod.TranslationReviewDialog.keep_original(dlg)
    assert calls == [(fd, 1, "본문", True)] and loaded == ["y"]


# ---------------------------------------------------------------- 4. 아이콘 정의 창: 사전 전체 탭
def test_keep_original_clears_icon_changed_flags(tmp_path):
    """원본 그대로 둘 칸은 ‘아이콘이 바뀐 칸’ 확인·다시 읽기에서 빠진다 (용어집 만들기 경고가 풀리지 않던 문제)."""
    info, fd = _changed_project(tmp_path, "kc")
    service.set_keep_original(fd, 1, "본문", True)
    assert service.icon_reread_pending([fd]) == []
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1)
    assert not c["icon_changed"]


def _set_cell(fd, page, region, **kw) -> None:
    p = fd / "extract" / "pages" / f"page-{page:03d}.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["regions"][region].update(kw)
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def _cell(fd):
    return next(c for c in service.extracted_cells(fd) if c["page"] == 1 and c["region"] == "본문")


# ---------------------------------------------------------------- 정밀 읽기로 다시 읽었으면 처음 정밀 읽기는 숨긴다
def test_first_opus_hidden_when_opus_reread(tmp_path):
    info, fd = _project(tmp_path, "hide", pages=1)
    _set_cell(fd, 1, "본문", readings=[{"model": "claude-sonnet-5-5", "source": "S"},
                                      {"model": "claude-opus-5-5", "source": "O1"}],
              rereads=[{"model": "claude-opus-5-5", "source": "O2"}])
    c = _cell(fd)
    assert [(r["source"], r["reread"]) for r in c["readings"]] == [("S", False), ("O2", True)]
    assert c["readings"][precise_index(c["readings"])]["source"] == "O2"
    assert c["label"] in ("두 번 확인", "결론 못 냄")  # 칸 상태는 두 번 읽기 결과 그대로


def test_first_opus_kept_when_only_sonnet_reread(tmp_path):
    # 보통 읽기로 다시 읽으면 처음 보통 읽기는 숨긴다 (1.29.0: 표에 ‘보통 읽기’가 두 번 보였다). 처음 정밀 읽기는 남는다
    info, fd = _project(tmp_path, "keep", pages=1)
    _set_cell(fd, 1, "본문", readings=[{"model": "claude-sonnet-5-5", "source": "S"},
                                      {"model": "claude-opus-5-5", "source": "O1"}],
              rereads=[{"model": "claude-sonnet-5-5", "source": "S2"}])
    assert [r["source"] for r in _cell(fd)["readings"]] == ["O1", "S2"]


# ---------------------------------------------------------------- ‘아이콘 아님’으로 뺀 자리는 [[?]]로 되살아나지 않는다
def test_removed_icon_slots_are_not_revived():
    src = "いずれかを2つまで選択し実行\n[[workshop]] / / \n工房 馬車 商館"
    rd = "いずれかを2つまで選択し実行\n[[?]] / [[?]] / [[?]]\n工房 馬車 商館"
    assert fill_icon_names(rd, src) == "いずれかを2つまで選択し実行\n[[workshop]] /  / \n工房 馬車 商館"
    assert fill_icon_names("×[[?]]-1\n[[?]] [[?]] [[?]]", "×[[gray]]-1\n[[star]] [[star]] ") == \
        "×[[gray]]-1\n[[star]] [[star]] "
    assert fill_icon_names("実行\n[[?]] / [[?]][[?]]", "実行\n / [[w5]] [[w2]]") == "実行\n / [[w5]] [[w2]]"  # 원문 빈칸을 따른다


def test_not_icon_with_text_follows_source_text():
    # ‘아이콘 아님’에 글자를 적은 자리 (예: 最): 원문 글자를 따른다
    assert fill_icon_names("[[?]]大[[?]]を得る", "最大[[coin]]を得る") == "最大[[coin]]を得る"


def test_source_still_has_unknown_keeps_old_behavior():
    # 아직 ② 원문 확인 전(원문에 [[?]]가 있음): 읽은 [[?]]를 빼지 않는다
    assert fill_icon_names("A[[?]]B[[?]]", "A[[?]]B") == "A[[?]]B[[?]]"


def test_new_icon_found_by_reread_is_kept_when_no_icons_decided():
    # 아이콘을 정한 적 없는 칸: 다시 읽기가 새로 찾은 [[?]]는 그대로 (원문 확인에서 보이고 ② 원문 확인으로 간다)
    assert fill_icon_names("盗掘[[?]]フェレット", "盗賊フェレット") == "盗掘[[?]]フェレット"
    assert fill_icon_names("盗掘[[?]]フェレット", "盗賊フェレット", removed=True) == "盗賊フェレット"


def test_apply_region_records_removed_icons(tmp_path):
    from app import icons

    info, fd = _project(tmp_path, "rm", pages=1)
    _set_cell(fd, 1, "본문", source="A[[?]]B[[?]]C[[?]]")
    icons.apply_region(fd, 1, "본문", {0: "coin", 1: "", 2: "=最"})
    c = _cell(fd)
    assert c["source"] == "A[[coin]]BC最" and c["icon_removed"] == 2
    service.save_source(fd, 1, "본문", c["source"])  # 사람이 저장해도 남는다
    assert _cell(fd)["icon_removed"] == 2


def test_text_typed_for_removed_icon_is_kept():
    # ‘아이콘 아님’에 적은 글자(+1)가 다시 읽은 아이콘 자리와 짝지어져 사라지지 않는다 (리뷰)
    assert fill_icon_names("[[?]][[?]]", "+1[[coin]]", removed=True) == "+1[[coin]]"


def _set_src(fd, text, page=1):
    p = fd / "extract" / "pages" / f"page-{page:03d}.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["regions"]["본문"]["source"] = text
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def _src(fd, page=1):
    p = fd / "extract" / "pages" / f"page-{page:03d}.json"
    return json.loads(p.read_text(encoding="utf-8"))["regions"]["본문"]["source"]


def _named_project(tmp_path, name):
    """1쪽 원문 AB[[lily]]CD[[?]]: 확정 아이콘 하나 + 아직 정하지 않은 자리 하나."""
    info, fd = _project(tmp_path, name, pages=1)
    service.find_icons(info.dir, suggest=False)
    assert _confirm_all(info, "lily").state == "confirmed"
    _set_src(fd, "AB[[lily]]CD[[?]]")
    service.find_icons(info.dir, suggest=False)
    occ = next(o for o in icons.load_scan(info.game_dir / "work" / "icons").occurrences if o.page == 1 and not o.named)
    return info, fd, occ.id


# ---------------------------------------------------------------- 확정 아이콘 다시 열기
def test_place_items_named_has_token_index_and_picture(tmp_path):
    info, fd, occ = _named_project(tmp_path, "nm")
    items = service.icon_place(info.dir, occ)["items"]
    named = next(it for it in items if it["state"] == "named")
    # 확정 아이콘도 자리(줄)가 있다: 목록에서 고르고 고칠 수 있게 (표시 이름은 ② 표의 그 줄 이름)
    assert named["prev"] == "lily" and named["occ"] and named["ti"] == 0 and named["png"].endswith(".png")


def test_reopen_named_icon_makes_slot_with_dictionary_name(tmp_path):
    info, fd, occ = _named_project(tmp_path, "reopen")
    r = service.reopen_icon(info.dir, occ, 0)
    assert _src(fd) == "AB[[?]]CD[[?]]"
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    by = {o.id: o for o in scan.occurrences}
    assert by[r["occ"]].index == 0 and by[occ].index == 1  # 뒤 자리 순번이 밀린다
    gi = scan.groups[r["group"]]
    assert gi["dict"] == "lily" and gi["dict_how"] == "prev" and by[r["occ"]].prev == "lily"
    rev = service.icon_review(info.dir)
    g = next(x for x in rev["groups"] if x["group"] == r["group"])
    assert g["dict"] == "lily" and g["suggest"] == "lily"  # 2A에서 이름 칸에 lily가 미리 채워진다
    with pytest.raises(ValueError):
        service.reopen_icon(info.dir, occ, 0)  # 이미 [[?]]


# ---------------------------------------------------------------- 원본 그대로
def test_keep_cell_original_marks_slots_not_icon(tmp_path):
    info, fd = _project(tmp_path, "keep", pages=1)
    host, extra = _add_run_partner(info, fd)
    r = service.keep_cell_original(info.dir, host, True)
    assert r["keep"] and set(r["not_icon"]) == {host, extra}
    assert service.cell_kept(info.dir, host)
    states = {it["occ"]: it["state"] for it in service.icon_place(info.dir, host)["items"]}
    assert states == {host: "not_icon", extra: "not_icon"}
    service.keep_cell_original(info.dir, host, False)
    assert not service.cell_kept(info.dir, host)


# ---------------------------------------------------------------- 리뷰: 숫자를 넣었던 아이콘 다시 열기·색 바꾸기 조건
def test_reopen_restores_number_and_skips_dict_when_not_absorbed(tmp_path):
    info, fd, occ = _named_project(tmp_path, "renum")
    d = icons.load_dictionary(info)
    d["icons"]["lily"]["number"] = "2"
    icons.save_dictionary(info, d)
    p = fd / "extract" / "pages" / "page-001.json"
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec["regions"]["본문"]["icon_numbers"] = [{"index": 0, "name": "lily", "text": "2", "side": "before", "sep": ""},
                                            {"index": 9, "name": "x", "text": ""}]
    p.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    r = service.reopen_icon(info.dir, occ, 0)
    assert _src(fd).startswith("AB2[[?]]")
    rec = json.loads(p.read_text(encoding="utf-8"))
    assert all(e.get("index") != 0 for e in rec["regions"]["본문"].get("icon_numbers") or [])
    o = next(x for x in icons.load_scan(info.game_dir / "work" / "icons").occurrences if x.id == r["occ"])
    gi = icons.load_scan(info.game_dir / "work" / "icons").groups[r["group"]]
    if not o.number:  # 그림에 숫자를 넣지 못함: 사전 lily(숫자 2)를 미리 고르지 않는다 (확정이 막히지 않게)
        assert not gi.get("dict")


# ---------------------------------------------------------------- 1.21.2: 조작 중 잠금, 원본 그대로 확인·되돌리기
def test_keep_cell_original_off_restores_only_keep_slots(tmp_path):
    """원본 그대로를 끄면 그것 때문에 ‘아이콘 아님’이 된 자리만 되돌린다 (사람이 따로 지운 자리는 그대로)."""
    info, fd = _project(tmp_path, "keepoff", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.set_icon_not_icon(info.dir, extra)  # 사람이 먼저 지운 자리
    r = service.keep_cell_original(info.dir, host, True)
    assert r["not_icon"] == [host]
    r = service.keep_cell_original(info.dir, host, False)
    assert r["restored"] == [host]
    states = {it["occ"]: it["state"] for it in service.icon_place(info.dir, host)["items"]}
    assert states == {host: "found", extra: "not_icon"}
    gi = icons.load_scan(info.game_dir / "work" / "icons").groups
    assert not any(g.get("by_keep") for g in gi.values())


def test_keep_off_does_not_undo_deliberate_merge(tmp_path):
    """원본 그대로로 아이콘 아님이 된 자리를 사람이 다른 아이콘에 합쳤으면, 원본 그대로를 꺼도 합친 것을 풀지 않는다."""
    info, fd = _project(tmp_path, "keepmerge", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.keep_cell_original(info.dir, host, True)
    service.restore_icon(info.dir, host)
    service.absorb_icon_run(info.dir, host, [extra])
    r = service.keep_cell_original(info.dir, host, False)
    assert r["restored"] == [] and r["left"] == []
    states = {it["occ"]: it["state"] for it in service.icon_place(info.dir, host)["items"]}
    assert states == {host: "found", extra: "absorbed"}


def test_confirm_blocked_by_changed_source_writes_no_dictionary_files(tmp_path):
    """확정 아이콘을 바꾸는데 원문에서 그 토큰이 사라졌으면 멈춘다. 이때 새 아이콘 그림·샘플 파일도 쓰지 않는다
    (예전에는 사전 폴더에 PNG를 먼저 써 두고 멈춰, 사전에 없는 그림 파일이 남았다)."""
    info, fd, _occ = _named_project(tmp_path, "blk")
    rev = service.icon_review(info.dir)
    rows = [{"group": g["group"], "name": "renamed" if g.get("named") else "fresh", "meaning": "", "ko": "",
             "not_icon": False, "text": "", "scale": 1.1} for g in rev["groups"]]
    _set_src(fd, "ABCD[[?]]")  # 확정 아이콘 [[lily]]가 원문에서 사라짐 (찾기 뒤에 원문이 바뀜)
    dst = icons.icons_dir(info)
    before = {p.relative_to(dst) for p in dst.rglob("*")} if dst.exists() else set()
    r = service.confirm_icons(info.dir, rows)
    assert r.state != "confirmed" and any("찾지 못했습니다" in b for b in r.blocking), r.blocking
    after = {p.relative_to(dst) for p in dst.rglob("*")} if dst.exists() else set()
    assert after == before and not (dst / "fresh.png").exists()


def test_scan_survives_locator_error_in_one_spot(tmp_path, monkeypatch):
    """자리 찾기가 한 자리에서 예외를 내도 찾기 전체가 멈추지 않는다: 그 자리만 ‘위치 못 찾음’으로 남는다."""
    info, fd = _project(tmp_path, "boom", pages=2)
    real = icons._locate_once
    calls = {"n": 0}

    def flaky(img, text, index):
        calls["n"] += 1
        if calls["n"] == 1:
            raise IndexError("list index out of range")
        return real(img, text, index)

    monkeypatch.setattr(icons, "_locate_once", flaky)
    service.find_icons(info.dir, suggest=False)
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    assert {o.page for o in scan.occurrences} == {1, 2}  # 둘째 쪽까지 찾았다
    assert any("오류" in (o.reason or "") for o in scan.occurrences)

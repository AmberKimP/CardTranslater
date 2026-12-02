"""아이콘 때문에 다시 읽는 칸: 다시 읽기 결과 표시, 세로 겹침 상자, 자리 정보의 확정 표시.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_review_fixes_1192.py: 1.16.0~1.18.0·1.19.1 코드 리뷰에서 나온 문제 (1.19.2).
- test_review_fixes_1193.py: 1.16~1.19.2 코드 리뷰(2차)에서 나온 문제 (1.19.3).
"""

from __future__ import annotations

import json

import pytest

from app import icons, service
from app.service import _cells_icons

from tests.test_icon_review import _changed_project
from tests.test_icons import _add_run_partner, _project


def _cell(fd, page=1, region="본문") -> dict:
    p = fd / "extract" / "pages" / f"page-{page:03d}.json"
    return json.loads(p.read_text(encoding="utf-8"))["regions"][region]


def _set_cell(fd, page, region, **kw) -> None:
    p = fd / "extract" / "pages" / f"page-{page:03d}.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["regions"][region].update(kw)
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- 1. 다시 표시해도 앞 메모를 남긴다
def test_mark_icon_changed_again_keeps_earlier_note(tmp_path):
    info, fd = _changed_project(tmp_path, "note")
    icon_note = _cell(fd)["note"]
    assert icon_note.startswith(icons.ICON_CHANGED_NOTE)
    _set_cell(fd, 1, "본문", note=f'사람이 고침 (모델: "AB") / {icon_note}')
    icons.mark_icon_changed(fd, 1, "본문", ["세트로 합침"])
    note = _cell(fd)["note"]
    assert note.startswith('사람이 고침 (모델: "AB") / ')
    assert note.count(icons.ICON_CHANGED_NOTE) == 1 and "세트로 합침" in note


# ---------------------------------------------------------------- 2. 원문 확인 앞 다시 읽기: 실패·취소해도 막히지 않는다
def test_reread_failed_cell_is_not_reread_automatically_again(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "fail")
    pending = service.icon_reread_pending([fd])
    assert pending

    def fake(fd_, page, region, **kw):
        return service.RereadResult("blocked", reason=f"{_cells_icons.CELL_BLOCKED[0]}: 응답 없음")

    monkeypatch.setattr(_cells_icons, "reread_region", fake)
    r = service.reread_cells(pending, engine="api")
    assert r["failed"] and r["state"] == "done"
    assert service.icon_reread_pending([fd]) == []  # 다음에 원문 확인을 열 때 또 돈을 쓰지 않는다
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1)
    assert c["uncertain"] and c["icon_changed"]  # 원문 확인에는 여전히 ‘확인 필요’로 보인다


# ---------------------------------------------------------------- 3. 위아래로 붙은 [[?]]가 같은 자리: 첫 자리는 그대로
def test_vertical_placeholders_on_same_box_keep_first_box(tmp_path, monkeypatch):
    info, fd = _project(tmp_path, "vert", pages=1)
    _set_cell(fd, 1, "본문", source="AB[[?]]\n[[?]]CD")
    monkeypatch.setattr(icons, "locate", lambda img, text, ti: ((10, 10, 30, 30), ""))
    service.find_icons(info.dir, suggest=False)
    occ = sorted((o for o in icons.load_scan(info.game_dir / "work" / "icons").occurrences if o.page == 1),
                 key=lambda o: o.order)
    assert len(occ) == 2
    assert occ[0].box and occ[0].reason != icons.SHARED_BOX_REASON  # 예전(1.19.1): 둘 다 위치 못 찾음
    assert not occ[1].box and not occ[1].set_of  # 다른 줄은 자동으로 세트가 되지 않는다


# ---------------------------------------------------------------- 4. 아이콘 아님·합친 자리는 ‘위치 못 찾음’이 아니라 정한 자리로 보인다
def test_place_info_skips_not_icon_partner_guess(tmp_path):
    info, fd = _project(tmp_path, "skip", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.set_icon_not_icon(info.dir, extra)
    p = service.icon_place(info.dir, host)
    assert not [m for m in p["marks"] if m.get("guess") and not m.get("settled")]


def test_place_info_skips_absorbed_partner_guess(tmp_path):
    info, fd = _project(tmp_path, "abs", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.absorb_icon_run(info.dir, host, [extra])
    p = service.icon_place(info.dir, host)
    assert not [m for m in p["marks"] if m.get("guess") and not m.get("settled")]


# ---------------------------------------------------------------- 10. 숫자에 뜻이 있는 이름은 번호를 떼지 않는다
def test_suggested_name_keeps_meaningful_number(tmp_path, monkeypatch):
    info, fd = _project(tmp_path, "dice", pages=1)
    service.find_icons(info.dir, suggest=False)
    res = icons.load_scan(info.game_dir / "work" / "icons")
    g = next(iter(res.groups))
    res.groups[g]["suggest"] = "dice_6"
    monkeypatch.setattr(icons, "load_dictionary", lambda _i: {"icons": {"dice_6": {}}})
    monkeypatch.setattr(icons, "_known_shapes", lambda _i: {})
    assert icons.resolve_suggested_name(info, res, g) == "renamed"
    assert res.groups[g]["suggest"] == "dice_6_2"


def _page(fd, page=1):
    return fd / "extract" / "pages" / f"page-{page:03d}.json"


# ---------------------------------------------------------------- 1. 마지막이 보통 읽기여도 최근 정밀 읽기를 보여 준다
def test_extracted_cells_keeps_latest_opus_reread(tmp_path):
    info, fd = _project(tmp_path, "rr", pages=1)
    _set_cell(fd, 1, "본문", rereads=[
        {"model": "claude-opus-5-5", "source": "OLD-OPUS"},
        {"model": "claude-opus-5-5", "source": "NEW-OPUS"},
        {"model": "claude-sonnet-5-5", "source": "SONNET"},
    ])
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1 and c["region"] == "본문")
    re_src = [r["source"] for r in c["readings"] if r["reread"]]
    assert re_src == ["NEW-OPUS", "SONNET"]
    from app.qt.step_common import precise_index
    assert c["readings"][precise_index(c["readings"])]["source"] == "NEW-OPUS"


def test_extracted_cells_last_opus_shows_one(tmp_path):
    info, fd = _project(tmp_path, "rr1", pages=1)
    _set_cell(fd, 1, "본문", rereads=[{"model": "claude-sonnet-5-5", "source": "S"},
                                     {"model": "claude-opus-5-5", "source": "O"}])
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1 and c["region"] == "본문")
    assert [r["source"] for r in c["readings"] if r["reread"]] == ["O"]


# ---------------------------------------------------------------- 2. 위아래 [[?]]가 같은 자리: 첫 자리도 사전으로 자동으로 바꾸지 않는다
def test_vertical_shared_box_first_is_not_auto_matched(tmp_path, monkeypatch):
    info, fd = _project(tmp_path, "vauto", pages=1)
    _set_cell(fd, 1, "본문", source="AB[[?]]\n[[?]]CD")
    monkeypatch.setattr(icons, "locate", lambda img, text, ti: ((10, 10, 30, 30), ""))
    monkeypatch.setattr(icons, "best_known", lambda sh, known, num: ("coin", 0.99))
    r = service.find_icons(info.dir, suggest=False)
    assert "AB[[?]]\n[[?]]CD" == json.loads(_page(fd).read_text(encoding="utf-8"))["regions"]["본문"]["source"]
    occ = sorted((o for o in icons.load_scan(info.game_dir / "work" / "icons").occurrences if o.page == 1),
                 key=lambda o: o.order)
    assert len(occ) == 2
    assert occ[0].box and not occ[0].match and occ[0].hint == "coin"  # 첫 자리는 보이고, 이름은 제안만
    assert [o.index for o in occ] == [0, 1]
    assert not occ[1].box
    assert "coin" not in (getattr(r, "auto", None) or {})


# ---------------------------------------------------------------- 3. 이미 있는 이름: 숫자에 뜻이 있으면 떼지 않는다
@pytest.mark.parametrize("name,taken,want", [
    ("coin", {"coin", "coin_2"}, "coin_3"),
    ("coin_2", {"coin", "coin_2"}, "coin_3"),
    ("dice_6", {"dice", "dice_6"}, "dice_6_2"),
    ("dice_6", {"dice_6"}, "dice_6_2"),
    ("gold_2", {"gold_2"}, "gold_2_2"),
    ("coin_3", {"coin", "coin_2", "coin_3"}, "coin_4"),
])
def test_free_name(name, taken, want):
    assert icons.free_name(name, taken) == want


# ---------------------------------------------------------------- 6. 한도로 멈추면 남은 칸을 다음에 또 자동으로 읽지 않는다
def test_reread_paused_skips_remaining_cells(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "pause")
    pending = service.icon_reread_pending([fd])
    assert pending
    from app.service import _cells_icons
    monkeypatch.setattr(_cells_icons, "reread_region",
                        lambda *a, **k: service.RereadResult("paused", reason="한도", retry_after="2026-11-14 20:00:00"))
    r = service.reread_cells(pending, client=object())
    assert r["state"] == "paused" and r["done"] == 0
    assert service.icon_reread_pending([fd]) == []
    cell = json.loads(_page(fd).read_text(encoding="utf-8"))["regions"]["본문"]
    assert cell.get("icon_changed")  # 원문 확인에는 ‘아이콘 자리가 바뀜’으로 보인다


# ---------------------------------------------------------------- 7. 아이콘 아님·합친 자리는 회색 ‘정한 자리’로 보인다
def test_place_info_marks_settled_not_icon(tmp_path):
    info, fd = _project(tmp_path, "set", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.set_icon_not_icon(info.dir, extra)
    p = service.icon_place(info.dir, host)
    settled = [m for m in p["marks"] if m.get("settled")]
    assert [m["occ"] for m in settled] == [extra] and settled[0]["settled"] == "not_icon"
    assert icons.overlapping_occ(p["marks"], settled[0]["box"]) == []  # 흡수 후보는 아니다


def test_place_info_marks_settled_absorbed(tmp_path):
    info, fd = _project(tmp_path, "sab", pages=1)
    host, extra = _add_run_partner(info, fd)
    service.absorb_icon_run(info.dir, host, [extra])
    p = service.icon_place(info.dir, host)
    assert all(m.get("settled") == "absorbed" for m in p["marks"] if m.get("guess"))

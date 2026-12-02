"""1.41 화면 손질: 모두 확정하면 카드 보기·번역 검수가 스스로 닫힘, 영역 기본 이름(제목·본문·본문2),
닫기는 오른쪽 아래, 카드 보기 아이콘 2칸씩, 어두운 바탕 카드의 상자 속 숫자."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from app import service  # noqa: E402
from tests.test_qt import _answers, _no_modal_boxes, _project, _review, qapp  # noqa: E402,F401


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})


def _rect(w, top):
    return w.rect().translated(w.mapTo(top, w.rect().topLeft()))


# ---------------------------------------------------------------- 2B-21 → 2B-16
def _viewer(qapp, tmp_path, name, **kw):
    from tests.test_card_viewer_qt import _viewer as make

    return make(qapp, tmp_path, name=name, **kw)[3]


def test_card_viewer_closes_after_last_confirm_when_all_done(qapp, tmp_path, monkeypatch):
    v = _viewer(qapp, tmp_path, "done", all_done_fn=lambda: True)
    v.show()
    clicked = []
    v.close_btn.clicked.connect(lambda: clicked.append(1))
    monkeypatch.setattr(v, "_confirm", lambda: {"state": "confirmed"})
    v.confirm_btn.setEnabled(True)
    v._confirm_next()
    assert clicked == [1] and not v.isVisible()


def test_card_viewer_moves_on_when_something_is_left(qapp, tmp_path, monkeypatch):
    v = _viewer(qapp, tmp_path, "left", all_done_fn=lambda: False)
    v.show()
    clicked = []
    v.close_btn.clicked.connect(lambda: clicked.append(1))
    monkeypatch.setattr(v, "_confirm", lambda: {"state": "confirmed"})
    v.confirm_btn.setEnabled(True)
    v._confirm_next()
    assert clicked == [] and v.isVisible()
    v.close()


def test_source_check_all_done_needs_every_region_confirmed_without_problems(qapp, tmp_path):
    from tests.test_source_check_window_qt import _open

    _info, _fd, dlg = _open(tmp_path, "alldone")
    regions = list(dlg._regions())
    assert regions
    for r in regions:
        r["pending"], r["status"] = False, "ok"
    dlg.reading = set()
    assert dlg.all_done()
    regions[0]["pending"] = True  # 확정 전 영역이 남음
    assert not dlg.all_done()
    regions[0]["pending"], regions[0]["status"] = False, "check"  # 볼 것이 남음
    assert not dlg.all_done()
    regions[0]["status"] = "ok"
    dlg.reading = {regions[0]["key"]}  # 다시 읽는 중
    assert not dlg.all_done()
    dlg.close()


def test_card_viewer_auto_close_after_edited_confirm_does_not_ask_again(qapp, tmp_path, monkeypatch):
    """고친 원문을 확정하며 닫을 때 ‘고친 원문이 있습니다’를 다시 묻지 않고, 확정은 한 번만."""
    from app.qt import card_viewer

    v = _viewer(qapp, tmp_path, "edited", all_done_fn=lambda: True)
    v.show()
    calls, asked = [], []
    monkeypatch.setattr(service, "confirm_regions",
                        lambda *a, **k: calls.append(a) or {"state": "confirmed", "reread": [], "still": [], "blocking": []})
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: asked.append(a) or 0)
    v.edit.setPlainText(v.edit.toPlainText() + " 고침")
    assert v._dirty()
    v.confirm_btn.setEnabled(True)
    v._confirm_next()
    assert len(calls) == 1 and asked == [] and not v.isVisible()


# ---------------------------------------------------------------- 5A-06 → 5A-13
def test_review_closes_when_last_unchecked_row_is_confirmed(qapp, tmp_path, monkeypatch):
    _info, _fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    assert not dlg._saw_issues
    clicked = []
    dlg.close_btn.clicked.connect(lambda: clicked.append(1))
    dlg.confirm_next()  # 1쪽 확인 → 다음 칸 (2쪽이 남음)
    assert clicked == [] and dlg.current_row()["page"] == 2
    dlg.confirm_next()  # 마지막 남은 칸까지 확인: 닫기를 누른 것처럼 (닫기만: ⑥ 한글 넣기로 이어 가지 않음)
    assert clicked == [1] and dlg._closed and not dlg.resolved_all


def test_review_reopened_fully_checked_scope_does_not_close(qapp, tmp_path, monkeypatch):
    _info, _fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    for r in dlg.rows:
        r["checked"] = True
    dlg._fill_table()
    dlg._select_id(dlg.view_ids[0])
    dlg.confirm_next()
    assert not dlg._closed
    dlg.done(0)


# ---------------------------------------------------------------- 0F 기본 이름
def _editor(tmp_path):
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    return RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])


def _draw(ed, y):
    from app.qt.region_editor import RegionItem

    pr = ed.scene.page_rect
    it = RegionItem(QRectF(pr.width() * 0.1, pr.height() * y, pr.width() * 0.5, pr.height() * 0.1),
                    {"name": "", "kind": "text"})
    ed.scene.addItem(it)
    ed.scene.created_item.emit(it)
    return it


def test_region_default_names_title_then_body_numbers(qapp, tmp_path):
    ed = _editor(tmp_path)
    ed.per_card.setChecked(True)
    for it in list(ed.items()):
        ed.scene.removeItem(it)
        if it in ed._order:
            ed._order.remove(it)
    names = [_draw(ed, y).name for y in (0.1, 0.3, 0.5, 0.7)]
    assert names == ["제목", "본문", "본문2", "본문3"]
    ed.dirty = False
    ed.close()


def test_region_default_name_skips_title_when_taken_or_not_first_text(qapp, tmp_path):
    from app.qt.region_editor import RegionItem

    ed = _editor(tmp_path)
    ed.per_card.setChecked(True)
    for it in list(ed.items()):
        ed.scene.removeItem(it)
        if it in ed._order:
            ed._order.remove(it)
    pr = ed.scene.page_rect
    prot = RegionItem(QRectF(10, 10, pr.width() * 0.2, pr.height() * 0.1), {"name": "", "kind": "protect"})
    ed.scene.addItem(prot)
    ed.scene.created_item.emit(prot)
    assert prot.name == "보호"  # 글자 영역이 아니면 그 종류 이름
    prot.data["name"] = "제목"  # 다른 영역이 이미 ‘제목’
    assert _draw(ed, 0.5).name == "본문"
    ed.dirty = False
    ed.close()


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
    monkeypatch.setattr(icons, "_save_scan", lambda work, r: saved.append(r))
    monkeypatch.setattr(icons_place, "_occ_region", lambda info, o: seen.append(o.id) or (tmp_path, np.zeros((5, 5, 3)), ""))
    monkeypatch.setattr(icons_place, "_boxed_number", lambda *a: None)
    assert icons_place.recheck_boxed_numbers(None, tmp_path) == 0
    assert seen == ["o1"] and saved
    assert old.num_checked == cur.num_checked == icons.NUM_CHECK_VERSION


# ---------------------------------------------------------------- 닫기는 오른쪽 아래
def test_close_buttons_bottom_right_in_review_and_region_editor(qapp, tmp_path, monkeypatch):
    _info, _fd, dlg = _review(tmp_path / "r", monkeypatch)
    dlg.resize(1400, 900)
    dlg.show()
    qapp.processEvents()
    r = _rect(dlg.close_btn, dlg)
    assert r.bottom() > dlg.height() - 40 and r.right() > dlg.width() - 40
    dlg.done(0)
    ed = _editor(tmp_path / "e")
    ed.resize(1200, 800)
    ed.show()
    qapp.processEvents()
    r, s = _rect(ed.close_btn, ed), _rect(ed.save_btn, ed)
    assert r.bottom() > ed.height() - 60 and r.right() <= s.left()  # 저장(주 버튼) 바로 왼쪽
    from app.qt import ui_codes

    assert ui_codes.button_code(ed.close_btn) == "0F-05"  # 자리가 바뀌어도 코드는 그대로
    ed.dirty = False
    ed.close()


# ---------------------------------------------------------------- 2B 아이콘 2칸씩
def test_card_viewer_icon_buttons_one_column_and_two_icons_per_row(qapp, tmp_path):
    v = _viewer(qapp, tmp_path, "strip2")
    for size in ((1400, 880), (1300, 800)):
        v.resize(*size)
        v.show()
        QTest.qWait(30)
        v._fit_icon_strip()
        cw = v._icon_card_w()
        assert (v.icon_list.viewport().width() - 4) // (cw + 4) >= 2, size
        assert v.icon_list.item(0).sizeHint().width() == cw
    xs = {_rect(b, v).left() for b in (v.same_shape, v.save_btn, v.add_btn, v.del_btn)}
    ys = [_rect(b, v).top() for b in (v.same_shape, v.save_btn, v.add_btn, v.del_btn)]
    assert len(xs) == 1 and ys == sorted(ys)  # 한 열, 01~04 차례
    v.close()


# ---------------------------------------------------------------- 어두운 바탕 카드의 상자 속 숫자
def test_number_in_box_on_dark_card():
    from app import icons
    from tests.test_icon_boxed_number import _card

    dark = (255 - _card()).astype(np.uint8)  # 어두운 바탕에 밝은 숫자·아이콘
    assert icons.number_in_box(dark, (90, 45, 305, 165), "before", 1)
    assert not icons.number_in_box(dark, (185, 45, 305, 165), "before", 1)

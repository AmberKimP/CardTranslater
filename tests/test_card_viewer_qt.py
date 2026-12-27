"""② 원문 확인: 카드 보기 창 (CardViewer). 가짜 카드 PDF·가짜 읽기만 쓴다 (실제 Claude 호출 없음)."""

from __future__ import annotations

import json
import os

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QMessageBox

from app import service
from tests.test_icons import _project, _source

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch):
    """실제 Claude를 부르지 않는다: 아이콘을 모두 정한 뒤 자동 다시 읽기도 ‘연결 안 됨’으로 (필요한 테스트만 바꿔 끼운다)."""
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})


def _viewer(qapp, tmp_path, pages=2, name="cv", start_page=1, reading=None, **kw):
    from app.qt.card_viewer import CardViewer

    info, fd = _project(tmp_path, name, pages=pages)
    service.find_icons(info.dir, suggest=False)
    files = [{"dir": fd, "key": "카드/cards"}]
    v = CardViewer(info.dir, lambda: service.source_check_rows(info.dir, files), (str(fd), start_page),
                   reading_fn=(lambda: reading) if reading is not None else None, **kw)
    return info, fd, files, v


def _region(info, files, page, region="본문"):
    return next(r for c in service.source_check_rows(info.dir, files) if c["page"] == page
                for r in c["regions"] if r["region"] == region)


def _type_name(qapp, v, name):
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    row.name.setText(name)
    QTest.keyClick(row.name, Qt.Key.Key_Return)
    QTest.qWait(30)  # 줄 다시 그리기는 이벤트 루프에서


def test_opens_on_problem_region_with_source_and_icons(qapp, tmp_path):
    info, fd, _files, v = _viewer(qapp, tmp_path)
    assert v.key == (str(fd), 1, "본문")
    assert "본문" in v.region_title.text() and "고칠 것" in v.status_badge.text()
    assert v.edit.toPlainText() == "AB[[?]]CD"
    assert v.icon_list.count() == 1 and v.pending_badge.isHidden()
    assert "카드 보기" in v.windowTitle() and "1쪽" in v.windowTitle()
    assert not v.view._pm.isNull()  # 영역 그림이 보인다


def test_start_with_region_and_second_card(qapp, tmp_path):
    from app.qt.card_viewer import CardViewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    w = CardViewer(info.dir, lambda: service.source_check_rows(info.dir, files), (str(fd), 2, "본문"))
    assert w.key == (str(fd), 2, "본문") and "2쪽" in w.windowTitle()


def test_typing_name_stages_and_edit_box_shows_it(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    changed = []
    v.changed.connect(lambda: changed.append(1))
    _type_name(qapp, v, "lily")
    r = _region(info, files, 1)
    assert r["pending"] and r["icons"][0]["state"] == "named"
    assert _source(fd, 1) == "AB[[?]]CD"  # 확정 전: 원문은 그대로
    assert v.edit.toPlainText() == "AB[[lily]]CD"
    assert not v.pending_badge.isHidden() and changed
    assert "확정 전" in v.icon_list.itemWidget(v.icon_list.item(0)).tag.text()


def test_same_shape_applies_to_other_cards(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    _type_name(qapp, v, "lily")
    assert _region(info, files, 2)["icons"][0]["name"] == "lily"  # 같은 모양: 다른 카드에도 (확정 전)
    assert _source(fd, 2) == "AB[[?]]CD"


def test_same_shape_off_stages_only_this_icon(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    v.same_shape.setChecked(False)
    _type_name(qapp, v, "lily")
    assert _region(info, files, 1)["pending"] and not _region(info, files, 2)["pending"]


def test_confirm_writes_source_emits_and_moves_to_next_problem(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    v.same_shape.setChecked(False)
    got = []
    v.confirmed.connect(got.append)
    _type_name(qapp, v, "lily")  # 한국어 이름 칸은 없다
    v.confirm_btn.click()
    assert _source(fd, 1) == "AB[[lily]]CD"
    assert len(got) == 1 and got[0]["state"] == "confirmed"
    assert v.key == (str(fd), 2, "본문")  # 다음 문제 카드
    assert "확인됨" in v.flash_label.text()


def test_confirm_blocked_shows_problem_and_stays(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    # 이름 없는 아이콘이 남은 영역: 확정 버튼 둘이 꺼진다 (1.30.0)
    assert not v.confirm_btn.isEnabled() and not v.nav_btns["prev_bad"].isEnabled()
    assert "아이콘을 모두 정한 뒤" in v.confirm_btn.toolTip()
    _type_name(qapp, v, "lily")
    assert v.confirm_btn.isEnabled()
    monkeypatch.setattr(service, "confirm_regions", lambda *a, **k: {
        "state": "blocked", "blocking": ["g1: 이름이 비어 있음"], "result": None, "reread": [], "still": [], "saved": 0})
    shown = []
    monkeypatch.setattr(card_viewer, "show_problem", lambda *a, **k: shown.append(k.get("items")))
    got = []
    v.confirmed.connect(got.append)
    v.confirm_btn.click()
    assert shown == [["g1: 이름이 비어 있음"]] and not got and v.key[1] == 1


def test_edited_text_is_saved_on_confirm(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path, pages=1)
    v.edit.setPlainText("AB[[?]]CDE")
    v._confirm()
    assert _source(fd, 1) == "AB[[?]]CDE"  # 고친 원문 저장 (아이콘은 이름 없이 남음)


def test_navigation_between_regions_and_cards(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    # 1.31: 끝에서 돌아간다 (첫 영역의 ◀ 이전 영역도 켜져 있다: 마지막 영역으로)
    assert v.nav_btns["prev"].isEnabled() and v.nav_btns["next"].isEnabled()
    v.nav_btns["next"].click()
    assert v.key == (str(fd), 2, "본문") and "2쪽" in v.windowTitle()
    assert v.nav_btns["next"].isEnabled() and v.nav_btns["prev"].isEnabled()
    v.nav_btns["next"].click()  # 마지막 영역의 다음 = 첫 영역
    assert v.key[1] == 1
    v.nav_btns["prev"].click()  # 첫 영역의 이전 = 마지막 영역
    assert v.key[1] == 2
    v.nav_btns["prev"].click()
    assert v.key[1] == 1
    v.nav_btns["next_card"].click()
    assert v.key[1] == 2


def test_alt_arrow_shortcuts_move_region(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    v.show()
    v.activateWindow()
    QApplication.processEvents()
    QTest.keyClick(v, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    assert v.key[1] == 2
    QTest.keyClick(v, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
    assert v.key[1] == 1
    v.close()


def test_alt_left_right_regions_and_alt_shift_problem_cards(qapp, tmp_path):
    """Alt+←/→ = 이전·다음 영역, Alt+Shift+←/→ = 이전·다음 문제 카드. 갈 곳이 없으면 알린다."""
    info, fd, files, v = _viewer(qapp, tmp_path, pages=3)
    v.show()
    v.activateWindow()
    QApplication.processEvents()
    alt, shift = Qt.KeyboardModifier.AltModifier, Qt.KeyboardModifier.ShiftModifier
    QTest.keyClick(v, Qt.Key.Key_Right, alt)
    assert v.key[1] == 2
    QTest.keyClick(v, Qt.Key.Key_Left, alt)
    assert v.key[1] == 1
    QTest.keyClick(v, Qt.Key.Key_Left, alt | shift)  # 첫 카드: 앞쪽 문제 카드 없음 -> 머물고 알림
    assert v.key[1] == 1 and "앞쪽에 문제 카드가 없습니다" in v.flash_label.text()
    QTest.keyClick(v, Qt.Key.Key_Right, alt | shift)
    assert v.key == (str(fd), 2, "본문")
    v.nav_btns["next_card_bad"].click()
    assert v.key[1] == 3
    QTest.keyClick(v, Qt.Key.Key_Right, alt | shift)  # 마지막 카드
    assert v.key[1] == 3 and "뒤쪽에 문제 카드가 없습니다" in v.flash_label.text()
    v.nav_btns["prev_card_bad"].click()
    assert v.key[1] == 2
    v.close()


def test_problem_card_skips_cards_without_problems(qapp, tmp_path, monkeypatch):
    from app.qt.card_viewer import CardViewer

    info, fd, files, v = _viewer(qapp, tmp_path, pages=3)
    # 2쪽 카드에는 문제 영역이 없는 것으로: 다음 문제 카드는 3쪽
    monkeypatch.setattr("app.qt.card_nav.is_problem", lambda r: r["key"][1] != 2)
    v._fetch()
    assert v._target("next_card_bad")[1] == 3
    v._select(v._target("next_card_bad"))
    assert v._target("prev_card_bad")[1] == 1
    v.close()


def test_leaving_with_edits_asks_and_cancel_stays(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    v.edit.setPlainText("고침")
    answers = iter([2, 1])  # 취소 -> 초기화
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: next(answers))
    v.nav_btns["next"].click()
    assert v.key[1] == 1 and v.edit.toPlainText() == "고침"
    v.nav_btns["next"].click()
    assert v.key[1] == 2 and v.edit.toPlainText() == "AB[[?]]CD"


def test_leaving_with_edits_confirm_saves(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    v.edit.setPlainText("AB[[?]]CDX")
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 0)  # 확정
    v.nav_btns["next"].click()
    assert _source(fd, 1) == "AB[[?]]CDX" and v.key[1] == 2


def test_close_with_edits_cancel_keeps_window(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    v.show()
    v.edit.setPlainText("고침")
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 2)
    v.close()
    assert v.isVisible()
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)
    v.close()
    assert not v.isVisible()


def test_region_box_click_selects_region(qapp, tmp_path, monkeypatch):
    """카드 그림의 영역 상자를 누르면 그 영역으로 (service.card_regions가 없어도 되게 가짜로)."""
    from app.qt.card_viewer import CardViewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    # 영역 둘이 있는 카드: 가짜 목록
    cards = service.source_check_rows(info.dir, files)
    reg = cards[0]["regions"][0]
    second = {**reg, "region": "제목", "key": (reg["key"][0], 1, "제목"), "status": "ok", "icons": [], "pending": False,
              "reasons": []}
    cards[0] = {**cards[0], "regions": [reg, second]}
    pm = QPixmap(250, 180)
    pm.fill(Qt.GlobalColor.white)
    from PySide6.QtCore import QBuffer, QByteArray
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    pm.save(buf, "PNG")
    monkeypatch.setattr(service, "card_regions", lambda fd_, page: {
        "png": bytes(ba), "size": (250, 180), "regions": {"본문": (20, 100, 200, 140), "제목": (20, 10, 200, 50)}},
        raising=False)
    monkeypatch.setattr(service, "region_crop", lambda *a: bytes(ba))
    w = CardViewer(info.dir, lambda: cards, (str(fd), 1, "본문"))
    w.resize(1000, 700)
    w.show()
    QApplication.processEvents()
    m = w.card_map
    s, ox, oy = m._geom()
    pos = QPointF(ox + 100 * s, oy + 30 * s)  # 제목 상자 안
    assert m.hit(pos) == "제목"
    QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=pos.toPoint())
    assert w.key == (str(fd), 1, "제목")
    assert "제목" in w.region_title.text()
    # 영역 목록 줄을 눌러도 간다
    w.region_list.setCurrentRow(0)
    assert w.key[2] == "본문"
    w.close()


def test_reading_region_is_blue_and_cannot_be_confirmed(qapp, tmp_path):
    from app.qt.card_viewer import CardViewer

    info, fd, files, _v = _viewer(qapp, tmp_path)

    w = CardViewer(info.dir, lambda: service.source_check_rows(info.dir, files), (str(fd), 1),
                   reading_fn=lambda: {(str(fd), 1, "본문")})
    assert w.status_badge.text() == "읽는 중" and not w.confirm_btn.isEnabled()
    assert w.edit.isReadOnly()
    service.stage_icon_names(info.dir, [{"group": e["group"], "name": "rose"} for e in _region(info, files, 2)["icons"]])
    w2 = CardViewer(info.dir, lambda: service.source_check_rows(info.dir, files), (str(fd), 2),
                    reading_fn=lambda: {(str(fd), 1, "본문")})
    assert w2.confirm_btn.isEnabled()


def test_delete_icon_makes_it_not_icon_pending(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    v.icon_list.item(0).setSelected(True)
    assert v.del_btn.isEnabled()
    v.del_btn.click()
    r = _region(info, files, 1)
    assert r["icons"][0]["state"] == "not_icon" and r["pending"]
    assert v.edit.toPlainText() == "ABCD"  # 확정하면 원문에서 빠진다
    assert v.restore_btn.isEnabled()  # 고른 줄은 그대로 골라 둔다
    v.restore_btn.click()
    assert _region(info, files, 1)["icons"][0]["state"] == "unnamed"
    assert v.edit.toPlainText() == "AB[[?]]CD"


def test_dirty_text_guard_before_icon_op(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    v.edit.setPlainText("고침")
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)  # 취소
    v.icon_list.item(0).setSelected(True)
    v.del_btn.click()
    assert _region(info, files, 1)["icons"][0]["state"] == "unnamed" and v.edit.toPlainText() == "고침"


def test_keep_original_toggle(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    v.keep_btn.click()
    assert _region(info, files, 1)["status"] == "keep" or _region(info, files, 1)["keep_mode"] == "whole"
    assert v.keep_btn.isChecked()
    v.keep_btn.click()
    assert _region(info, files, 1)["keep_mode"] != "whole" and not v.keep_btn.isChecked()


def test_reread_puts_result_in_edit_box_without_saving(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    monkeypatch.setattr(service, "engine_status", lambda: {"claude-code": True, "api": True, "message": ""})
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(engine="claude-code"))
    seen = []

    def fake_run(parent, title, job, on_done, on_failed=None, cancellable=True, on_cancelled=None):
        seen.append(title)
        on_done(SimpleNamespace(state="done", source="AX[[?]]CD", uncertain=False, reason="", retry_after=None))

    monkeypatch.setattr(card_viewer.worker, "run_with_dialog", fake_run)
    v.reread_btn.click()
    assert seen and "다시 읽는 중" in seen[0]
    assert v.edit.toPlainText() == "AX[[?]]CD" and v._dirty()
    assert _source(fd, 1) == "AB[[?]]CD"  # 확정해야 바뀐다
    assert v.body.isEnabled()


def test_reread_failure_unlocks_window(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path)
    monkeypatch.setattr(service, "engine_status", lambda: {"claude-code": True, "api": True, "message": ""})
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(engine="claude-code"))
    monkeypatch.setattr(card_viewer.worker, "run_with_dialog", lambda parent, title, job, on_done, on_failed=None, **k:
                        on_done(SimpleNamespace(state="failed", source=None, uncertain=False, reason="안 됨",
                                                retry_after=None)))
    v.reread_btn.click()
    assert v.body.isEnabled() and v.edit.toPlainText() == "AB[[?]]CD"


@pytest.mark.parametrize("double", [False, True])
def test_reread_can_be_cancelled_and_unlocks_window(qapp, tmp_path, monkeypatch, double):
    """진짜 진행 창의 취소 버튼을 누른다: 서버가 답하지 않아도 창이 풀리고 원문은 그대로다."""
    import time
    from types import SimpleNamespace

    from PySide6.QtWidgets import QProgressDialog, QPushButton

    info, fd, files, v = _viewer(qapp, tmp_path)
    monkeypatch.setattr(service, "engine_status", lambda: {"claude-code": True, "api": True, "message": ""})
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(engine="claude-code"))

    def never_answers(*_a, cancel=None, **_k):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            cancel.check()
            time.sleep(0.01)
        raise AssertionError("취소가 전해지지 않음")
    monkeypatch.setattr(service, "reread_region", never_answers)
    from app.qt.card_viewer import _nk

    v._fresh_reread.add(_nk(v.key))
    v._reread(double)
    assert v._rereading and not v.body.isEnabled()
    [button] = [b for d in v.findChildren(QProgressDialog) for b in d.findChildren(QPushButton)]
    button.click()
    end = time.monotonic() + 10
    while v._rereading and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert not v._rereading and v.body.isEnabled()
    assert "취소했습니다" in v.flash_label.text()
    assert _nk(v.key) in v._fresh_reread  # 앞의 정밀 읽기는 그대로 유효: 확정할 때 돈을 들여 또 읽지 않는다
    assert v.edit.toPlainText() == "AB[[?]]CD" and _source(fd, 1) == "AB[[?]]CD"


def test_paragraph_mode_region_edits_keep_marks(qapp, tmp_path, monkeypatch):
    """문단 나눔 영역: 편집 칸은 [====] 줄을 보이고, 고쳐 확정하면 나눔을 함께 넘긴다."""
    info, fd, files, v = _viewer(qapp, tmp_path, pages=1)
    reg = v._region()
    seen = {}

    def fake_confirm(project_dir, keys, edits=None):
        seen["edits"] = edits
        return {"state": "confirmed", "blocking": [], "result": None, "reread": [], "still": [], "saved": 1}

    monkeypatch.setattr(service, "confirm_regions", fake_confirm)
    v._region()["paragraph_mode"] = True  # 목록 데이터를 직접 바꿔 문단 모드로 (읽기 쪽 규칙은 service가 테스트)
    v._show_region(v.key)
    assert service.PARAGRAPH_MARK in v.edit.toPlainText() or v.edit.toPlainText()
    v.edit.setPlainText(v.edit.toPlainText() + "Z")
    v._confirm()
    (key, e), = seen["edits"].items()
    assert key == tuple(reg["key"]) and "breaks" in e and e["source"].endswith("Z")


def test_repeated_open_close_has_no_deleted_object_errors(qapp, tmp_path, capfd):
    for i in range(3):
        info, fd, files, v = _viewer(qapp, tmp_path, name=f"cv{i}")
        v.show()
        QApplication.processEvents()
        _type_name(qapp, v, "lily")
        v.close()
        v.deleteLater()
        QApplication.processEvents()
    assert "already deleted" not in capfd.readouterr().err


# ---------------------------------------------------------------- 1.28.2: 카드 보기 고친 점
def test_same_but_icon_layout_keeps_card_view_icons():
    from app.qt.source_text import same_but_icon_layout

    # 위아래 두 아이콘을 모델이 한 줄에 붙여 읽음 (5쪽 본문2)
    assert same_but_icon_layout("ジャンク[[?]][[?]]タグを得るたび を得る", "ジャンク[[gear]]タグを得るたび\n[[coin]]を得る")
    # 합친 아이콘 넷을 [[?]] 넷으로 읽음 (1쪽 본문2)
    assert same_but_icon_layout("効果\n[[?]] [[?]] [[?]] [[?]]", "効果\n[[set]]")
    assert not same_but_icon_layout("効果を得る", "効果を得た")  # 글이 다르다
    assert not same_but_icon_layout("A[[?]]B[[?]]", "AB[[?]]")  # 떨어진 곳에 아이콘이 하나 더 있다
    assert not same_but_icon_layout("A[[x]]B", "A[[x]]B")  # 같으면 할 일 없음
    assert not same_but_icon_layout("Draw 2\ncards", "Draw 2 cards")  # 아이콘이 없는 글은 줄바꿈 차이도 보인다
    assert not same_but_icon_layout("効果\n[[?]] [[?]]", "効果\n[[set]]", human=False)  # 사람이 손대지 않은 영역


def test_icon_only_last_line_rule():
    from app import icons

    assert icons._icon_only_line("[[?]] [[?]]") and icons._icon_only_line("2 [[?]] ")
    assert not icons._icon_only_line("[[?]]を得る") and not icons._icon_only_line("プレイ時効果")


def test_reread_with_only_icon_layout_difference_keeps_source(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path, pages=1, name="lay")
    o = v._entries[0]
    occ = next(x for x in __import__("app.icons", fromlist=["x"]).load_scan(
        info.game_dir / "work" / "icons").occurrences if x.id == o["occ"])
    service.set_icon_box(info.dir, o["occ"], occ.box)  # 사람이 자리를 잡은 영역
    v._fetch()
    v._show_region(v.key)
    _type_name(qapp, v, "lily")
    before = v.edit.toPlainText()
    monkeypatch.setattr(service, "engine_status", lambda: {"api": True, "claude-code": True, "message": ""})

    def run_now(parent, title, job, on_done, on_failed=None, **_k):
        on_done(SimpleNamespace(state="done", source="AB[[?]] [[?]]CD", uncertain=False, reason="", retry_after=None))
    monkeypatch.setattr(card_viewer.worker, "run_with_dialog", run_now)
    v._reread()
    assert v.edit.toPlainText() == before and "아이콘" in v.flash_label.text()


def test_saving_box_suggests_a_name(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, files, v = _viewer(qapp, tmp_path, pages=1, name="sug")
    asked = []
    monkeypatch.setattr(service, "engine_status", lambda: {"api": True, "claude-code": True, "message": ""})

    def fake_suggest(project_dir, group, engine=None):  # 진짜처럼 찾기 결과 줄의 제안(suggest)만 적는다
        from app import icons

        asked.append(group)
        work = info.game_dir / "work" / "icons"
        res = icons.load_scan(work)
        res.groups[group].update(suggest="lily", ko="백합")
        icons.save_scan(work, res)
        return {"suggest": "lily", "meaning": "", "ko": "백합"}
    monkeypatch.setattr(service, "suggest_icon_name", fake_suggest)
    monkeypatch.setattr(card_viewer.worker, "run_with_dialog",
                        lambda parent, title, job, on_done, on_failed=None, **_k: on_done(job.fn(*job.args, **job.kwargs)))
    e = v._entries[0]
    v._cur_occ = e["occ"]
    v.view.new = (1, 1, 60, 60)
    v._save_box()
    assert asked and "lily" in v.flash_label.text()
    assert _region(info, files, 1)["icons"][0]["name"] == "lily"
    assert v._entries[0]["name"] == "lily"  # 제안 뒤에는 목록을 다시 읽는다
    # 이름이 이미 있으면 묻지 않고, 목록은 저장 한 번에 한 번만 다시 읽는다 (두 번 그려 화면이 멈췄다)
    asked.clear()
    fetched = []
    v.changed.connect(lambda: fetched.append(1))
    v.view.new = (2, 2, 58, 58)
    v._save_box()
    assert not asked and fetched == [1]
    assert _region(info, files, 1)["icons"][0]["occ"] == v._entries[0]["occ"] and v._place["box"] == [2, 2, 58, 58]


def test_paragraph_mark_button(qapp, tmp_path, monkeypatch):
    info, fd, files, v = _viewer(qapp, tmp_path, pages=1, name="para")
    assert not v.para_btn.isEnabled()  # 보통 영역은 문단 나눔을 쓰지 않는다
    reg = v._region()
    reg["paragraph_mode"] = True
    v._update_buttons()
    assert v.para_btn.isEnabled()
    v.edit.setPlainText("一行目\n二行目")
    cur = v.edit.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    v.edit.setTextCursor(cur)
    v._insert_paragraph_mark()
    assert v.edit.toPlainText() == "一行目\n" + service.PARAGRAPH_MARK + "\n二行目"


def test_background_reread_does_not_wipe_a_drawn_box(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path, pages=2, name="bg")
    v.show()
    calls = []
    v.refresh = lambda: calls.append(1)
    v.background_done([{"file_dir": fd, "page": 2, "region": "본문"}])  # 다른 카드
    assert calls == [] and not v._refresh_pending
    v.view.new = (1, 1, 30, 30)  # 사람이 상자를 그리는 중
    v.background_done([{"file_dir": fd, "page": 1, "region": "본문"}])
    assert calls == [] and v._refresh_pending and v.view.new is not None
    v.view.new = None
    v._refresh_when_idle()
    assert calls == [1]
    v.close()


def _view_with_marks(qapp):
    from PySide6.QtGui import QColor
    from app.qt.icon_place import IconPlaceView

    view = IconPlaceView()
    view.resize(400, 300)
    pm = QPixmap(200, 150)
    pm.fill(QColor("white"))
    marks = [([10, 10, 40, 40], "[[a]]", False, False, False, "o1"),
             ([120, 60, 160, 100], "[[b]]", False, False, False, "o2")]
    view.set_data(pm, [60, 60, 100, 100], None, marks)
    view.show()
    return view


def _at(view, x, y):
    """그림 좌표 -> 화면 점."""
    s, ox, oy = view._geom()
    return QPointF(ox + x * s, oy + y * s).toPoint()


def test_drawing_new_box_hides_other_boxes(qapp):
    view = _view_with_marks(qapp)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=_at(view, 5, 110))
    QTest.mouseMove(view, _at(view, 50, 140))
    assert view.drawing() and view.new is not None  # 끄는 동안: 새 상자만 그린다 (paintEvent가 drawing()으로 가린다)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=_at(view, 50, 140))
    assert not view.drawing() and view.new is not None
    view.close()


def test_drag_box_edge_resizes_into_new_box(qapp):
    view = _view_with_marks(qapp)
    got = []
    view.drawn.connect(lambda: got.append(1))
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=_at(view, 100, 80))  # 지금 자리의 오른쪽 변
    QTest.mouseMove(view, _at(view, 115, 80))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=_at(view, 115, 80))
    assert view.new is not None and abs(view.new[2] - 115) < 2 and abs(view.new[0] - 60) < 1
    assert got  # 화면이 ‘이 자리로 저장’을 켠다
    view.close()


def test_click_on_other_icon_box_picks_it(qapp):
    view = _view_with_marks(qapp)
    got = []
    view.picked.connect(got.append)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=_at(view, 140, 80))
    assert got == ["o2"] and view.new is None
    view.close()


def test_wheel_zoom_and_fit(qapp):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QWheelEvent

    view = _view_with_marks(qapp)
    p = _at(view, 80, 80)
    ev = QWheelEvent(QPointF(p), QPointF(view.mapToGlobal(p)), QPoint(0, 0), QPoint(0, 120),
                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(view, ev)
    assert view.zoom > 1.0
    assert abs(view._to_img_raw(QPointF(p))[0] - 80) < 1  # 마우스 자리의 그림 점은 그대로
    view.fit()
    assert view.zoom == 1.0 and view._pan == [0.0, 0.0]
    view.close()


def test_moving_to_another_region_fits_the_picture(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    v.view.zoom_by(2.0)
    assert v.view.zoom > 1.0 and v.zoom_label.text() == "200%"
    v._reload()  # 같은 영역을 다시 그리면 확대 그대로
    assert v.view.zoom > 1.0
    v._go("next_card")
    assert v.view.zoom == 1.0 and v.zoom_label.text() == "100%"
    v.close()


def test_icon_row_has_no_korean_name_field(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path)
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    assert not hasattr(row, "ko")
    v.close()


def test_cursor_left_in_name_field_does_not_block_background_refresh(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path, name="idle")
    v.show()
    QTest.qWaitForWindowExposed(v)
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    row.name.setFocus()
    QTest.qWait(20)
    assert v._idle()  # 커서만 있음: 다시 그려도 된다
    QTest.keyClicks(row.name, "x")
    assert not v._idle()  # 적는 중
    v.close()


def test_reread_rows_are_labelled_and_replace_the_same_reader(qapp, tmp_path):
    import json

    from app.extract import page_file

    info, fd, files, v = _viewer(qapp, tmp_path, name="lbl")
    f = page_file(fd / "extract", 1)
    f = f if f.exists() else fd / "extract" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    cell = rec["regions"]["본문"]
    cell["readings"] = [{"model": "claude-sonnet-5-5", "source": "AB[[?]]CD"},
                        {"model": "claude-opus-5-5", "source": "AB[[?]]CD"}]
    cell["rereads"] = [{"model": "claude-sonnet-5-5", "source": "AB[[?]]C"}]
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    reg = _region(info, files, 1)
    assert [(r["model"], r["reread"]) for r in reg["readings"]] == [("Opus", False), ("Sonnet", True)]
    v._reload()
    names = [h.text() for h, _v in v.readings._rows]
    assert names == ["정밀 읽기", "보통 읽기"]  # 같은 방식의 처음 결과는 숨김 → 이름에 ‘다시 읽음’ 붙이지 않음
    v.close()


def test_confirm_buttons_rename_when_no_other_problem(qapp, tmp_path):
    from app.qt.card_viewer import CONFIRM_ONLY_TEXT, NEXT_CONFIRM_TEXT, PREV_CONFIRM_TEXT

    info, fd, files, v = _viewer(qapp, tmp_path)
    # 1쪽만 이름을 정한다 (같은 모양에 적용하면 2쪽도 사람이 고른 이름이 되어 문제가 아니다): 2쪽은 아직 문제
    v.same_shape.setChecked(False)
    _type_name(qapp, v, "lily")
    assert v.confirm_btn.text() == NEXT_CONFIRM_TEXT and v.nav_btns["prev_bad"].text() == CONFIRM_ONLY_TEXT
    v.confirm_btn.click()  # 확정 → 다음 문제(2쪽)
    assert v.key[1] == 2
    assert v.confirm_btn.text() == CONFIRM_ONLY_TEXT  # 다른 문제 영역이 없다
    assert v.nav_btns["prev_bad"].text() in (PREV_CONFIRM_TEXT, CONFIRM_ONLY_TEXT)
    v.close()


@pytest.mark.parametrize("size", [(1400, 880), (1024, 720)])
def test_magnifier_sits_right_of_picture_and_source_starts_at_top(qapp, tmp_path, size):
    """2B: 고른 아이콘 확대 칸은 영역 그림 오른쪽, 원문 칸은 오른쪽 맨 위(영역 머리와 같은 높이)부터."""
    v = _viewer_of(qapp, tmp_path, f"magpos{size[0]}")
    v.resize(*size)
    v.show()
    QTest.qWait(30)
    assert (v.width(), v.height()) == size  # 작은 화면(1366×768, 125%)에도 들어간다
    view, mag, where, src = (_rect(w, v) for w in (v.view, v.mag, v.mag_where, v.source_panel))
    frame = _rect(v.view_frame, v)
    assert view.right() < mag.left() and frame.contains(mag) and where.top() > mag.bottom() and frame.contains(where)
    assert src.left() > frame.right() and src.top() < frame.top()
    assert "1번 줄" in v.mag_where.text()
    v.close()


def test_magnifier_shows_current_icon_and_follows_new_box(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path, name="mag")
    v.show()
    QTest.qWaitForWindowExposed(v)
    v._update_mag()
    first = v.mag.pixmap().toImage() if v.mag.pixmap() is not None else None
    assert first is not None and not first.isNull()  # 지금 자리(파랑)가 크게 보인다
    view = v.view
    s, ox, oy = view._geom()
    p0 = QPointF(ox + 2 * s, oy + 2 * s).toPoint()
    p1 = QPointF(ox + 12 * s, oy + 12 * s).toPoint()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=p0)
    QTest.mouseMove(view, p1)
    assert view.new is not None
    assert v.mag.pixmap().toImage() != first  # 끄는 동안 새 자리를 따라 그린다
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=p1)
    v.close()


def test_after_icon_op_moves_to_next_problem_icon_then_rereads(qapp, tmp_path):
    info, fd, files, v = _viewer(qapp, tmp_path, name="adv")
    picked, reread = [], []
    v._pick_icon = picked.append
    v._reread = lambda double=False: reread.append(double)
    v._entries = [{"occ": "a", "blocking": False}, {"occ": "b", "blocking": True}, {"occ": "c", "blocking": True}]
    v._advance_icons("b")
    assert picked == ["c"]  # 다음 문제 아이콘
    v._advance_icons("c")
    assert picked == ["c", "b"]  # 뒤에 없으면 첫 문제 아이콘
    v._entries = [{"occ": "a", "blocking": False}]
    v._advance_icons("a")
    assert reread == [True]  # 모두 해결: 보통·정밀 읽기로 다시 읽는다
    v.close()


def test_fresh_double_reread_region_confirms_without_another_reread(qapp, tmp_path, monkeypatch):
    info, fd, files, v = _viewer(qapp, tmp_path, name="fresh")
    _type_name(qapp, v, "lily")
    seen = {}

    def fake_confirm(project_dir, keys, edits=None, **k):
        seen["edits"] = edits
        return {"state": "confirmed", "blocking": [], "result": None, "reread": [], "still": [], "saved": 1}
    monkeypatch.setattr(service, "confirm_regions", fake_confirm)
    from app.qt.card_viewer import _nk

    v._fresh_reread.add(_nk(v.key))
    v.confirm_btn.click()
    assert seen["edits"] and list(seen["edits"].values())[0]["source"] == "AB[[lily]]CD"  # 원문 칸 글을 저장 (또 읽지 않음)
    v.close()


def test_button_codes_keep_order_after_layout_change(qapp, tmp_path):
    """버튼 코드(2B-NN)는 사용자가 버튼을 가리키는 번호다: 배치(시안 A)를 바꿔도 예전 번호 그대로."""
    from PySide6.QtWidgets import QAbstractButton

    from app.qt import ui_codes

    info, fd, files, v = _viewer(qapp, tmp_path, name="codes")
    fixed = [b for b in v.findChildren(QAbstractButton) if not b.property(ui_codes.LATE)]
    by_code = {ui_codes.button_code(b): b for b in fixed}
    want = [v.same_shape, v.save_btn, v.add_btn, v.del_btn, v.merge_btn, v.restore_btn, v.sentence_btn,
            v.absorb_btn, v.overlap_btn, v.reread_btn, v.para_btn, v.keep_btn, v.zoom_out_btn, v.zoom_in_btn,
            v.fit_btn, v.close_btn, v.nav_btns["prev_bad"], v.nav_btns["prev"], v.nav_btns["next"],
            v.nav_btns["next_card"], v.confirm_btn, v.card_regions_btn,
            v.nav_btns["prev_card_bad"], v.nav_btns["next_card_bad"]]  # 1.34.1: 새 단추는 맨 뒤 (2B-23·24)
    assert [by_code.get(f"2B-{i:02d}") for i in range(1, len(want) + 1)] == want
    assert len(fixed) == len(want)
    v.close()


def test_layout_navigation_left_text_and_confirm_right(qapp, tmp_path):
    """시안 A: 이동 단추는 왼쪽 칸(영역 목록 아래), 확정 단추는 원문 칸 바로 아래, 머리에 이 카드 진행·목록으로."""
    info, fd, files, v = _viewer(qapp, tmp_path, name="layout")
    v.resize(1400, 880)
    v.show()
    QTest.qWait(30)

    def rect(w):
        return w.rect().translated(w.mapTo(v, w.rect().topLeft()))
    lst, src, conf = rect(v.region_list), rect(v.source_panel), rect(v.confirm_btn)
    for k in ("prev", "next", "next_card", "prev_card_bad", "next_card_bad"):
        b = rect(v.nav_btns[k])
        assert b.top() >= lst.bottom() and b.right() <= lst.right() + 1
    assert conf.top() >= src.bottom() and conf.left() >= src.left() - 1 and conf.height() >= 40
    assert rect(v.view).height() > rect(v.icon_panel).height()  # 그림이 가장 크다
    assert rect(v.card_regions_btn).bottom() < rect(v.view).top()
    cb = rect(v.close_btn)  # 1.41: 닫기(목록으로)는 모든 창에서 오른쪽 아래
    assert cb.top() >= conf.bottom() and cb.right() > v.width() - 40 and cb.bottom() > v.height() - 40
    assert v.progress_label.text() == "이 카드 0 / 1 영역 확인"
    # (창 최소 폭은 글꼴에 따라 달라 offscreen에서는 재지 않는다: 실제 창 Malgun Gothic 10pt에서 1248px)
    v.close()


def test_second_confirm_button_hidden_when_same_text(qapp, tmp_path):
    """앞·뒤 문제 영역이 없어 두 확정 단추가 모두 ‘이 영역 확정’이면 아래 단추는 숨긴다."""
    from app.qt.card_viewer import CONFIRM_ONLY_TEXT

    info, fd, files, v = _viewer(qapp, tmp_path, name="dup")
    pb = v.nav_btns["prev_bad"]
    v.same_shape.setChecked(False)  # 2쪽은 이름 없는 채로 (문제 영역) 남긴다
    _type_name(qapp, v, "lily")
    assert pb.text() == CONFIRM_ONLY_TEXT and v.confirm_btn.text() != CONFIRM_ONLY_TEXT and not pb.isHidden()
    v.confirm_btn.click()  # 1쪽 확정 → 2쪽 (다른 문제 영역 없음)
    assert v.key[1] == 2 and v.confirm_btn.text() == CONFIRM_ONLY_TEXT
    assert pb.isHidden() == (pb.text() == v.confirm_btn.text())
    v.close()


@pytest.mark.parametrize("size", [(1400, 880), (1100, 720)])
def test_confirm_button_does_not_move_when_prev_button_hides(qapp, tmp_path, size):
    """2B: 아래 ‘이전 문제’ 단추가 숨어도 확정 단추의 자리·높이가 같다 (연타하다 다른 단추를 누르지 않게)."""
    from PySide6.QtCore import QPoint

    info, fd, files, v = _viewer(qapp, tmp_path, name=f"pos{size[0]}")
    v.resize(*size)
    v.show()
    QTest.qWaitForWindowExposed(v)
    pb = v.nav_btns["prev_bad"]
    v.same_shape.setChecked(False)
    _type_name(qapp, v, "lily")
    QTest.qWait(30)
    assert pb.isVisible()
    shown = (v.confirm_btn.mapTo(v, QPoint(0, 0)), v.confirm_btn.height())
    v.confirm_btn.click()  # 1쪽 확정 → 2쪽: 다른 문제 영역이 없어 아래 단추가 숨는다
    QTest.qWait(30)
    assert v.key[1] == 2 and pb.isHidden()
    hidden = (v.confirm_btn.mapTo(v, QPoint(0, 0)), v.confirm_btn.height())
    assert hidden == shown
    v.close()


def _rect(w, top):
    return w.rect().translated(w.mapTo(top, w.rect().topLeft()))


# ---------------------------------------------------------------- 2B-21 → 2B-16
def _viewer_of(qapp, tmp_path, name, **kw):
    return _viewer(qapp, tmp_path, name=name, **kw)[3]


def test_card_viewer_closes_after_last_confirm_when_all_done(qapp, tmp_path, monkeypatch):
    v = _viewer_of(qapp, tmp_path, "done", all_done_fn=lambda: True)
    v.show()
    clicked = []
    v.close_btn.clicked.connect(lambda: clicked.append(1))
    monkeypatch.setattr(v, "_confirm", lambda: {"state": "confirmed"})
    v.confirm_btn.setEnabled(True)
    v._confirm_next()
    assert clicked == [1] and not v.isVisible()


def test_card_viewer_moves_on_when_something_is_left(qapp, tmp_path, monkeypatch):
    v = _viewer_of(qapp, tmp_path, "left", all_done_fn=lambda: False)
    v.show()
    clicked = []
    v.close_btn.clicked.connect(lambda: clicked.append(1))
    monkeypatch.setattr(v, "_confirm", lambda: {"state": "confirmed"})
    v.confirm_btn.setEnabled(True)
    v._confirm_next()
    assert clicked == [] and v.isVisible()
    v.close()


def test_card_viewer_auto_close_after_edited_confirm_does_not_ask_again(qapp, tmp_path, monkeypatch):
    """고친 원문을 확정하며 닫을 때 ‘고친 원문이 있습니다’를 다시 묻지 않고, 확정은 한 번만."""
    from app.qt import card_viewer

    v = _viewer_of(qapp, tmp_path, "edited", all_done_fn=lambda: True)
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


# ---------------------------------------------------------------- Ctrl+Enter: 포커스가 어디에 있든
def _shown_active(qapp, tmp_path, monkeypatch, name):
    """보이는 활성 창과, 확정이 불린 기록."""
    from app.qt.card_viewer import CardViewer

    hits = []
    monkeypatch.setattr(CardViewer, "_confirm_next", lambda self: hits.append(1))
    v = _viewer_of(qapp, tmp_path, name)
    v.show()
    v.activateWindow()
    QTest.qWait(30)
    assert QApplication.activeWindow() is v
    return v, hits


def _ctrl_enter(v):
    """창(QWindow)에 보낸다: 위젯에 바로 보내면 창이 활성인지와 상관없이 단축키가 먹는 것처럼 보일 수 있다."""
    QTest.keyClick(v.windowHandle(), Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    QTest.qWait(30)


def test_ctrl_enter_works_right_after_deleting_an_icon(qapp, tmp_path, monkeypatch):
    """아이콘 줄을 새로 그릴 때 부모 없는 라벨이 잠깐 별도 창으로 떠서 카드 보기가 활성 상태를 잃었고, 빈 곳을 한 번 누를 때까지
    Ctrl+Enter가 먹지 않았다."""
    v, hits = _shown_active(qapp, tmp_path, monkeypatch, "ce_del")
    v.icon_list.itemWidget(v.icon_list.item(0)).name.setFocus()
    QTest.mouseClick(v.del_btn, Qt.MouseButton.LeftButton)
    QTest.qWait(50)
    assert v.confirm_btn.isEnabled() and QApplication.activeWindow() is v
    _ctrl_enter(v)
    assert hits == [1]
    v.close()


def test_ctrl_enter_while_typing_a_name_stages_it_first(qapp, tmp_path, monkeypatch):
    v, hits = _shown_active(qapp, tmp_path, monkeypatch, "ce_name")
    name = v.icon_list.itemWidget(v.icon_list.item(0)).name
    name.setFocus()
    QTest.keyClicks(name, "lily")
    assert not v.confirm_btn.isEnabled()
    _ctrl_enter(v)
    assert hits == [] and v.edit.toPlainText() == "AB[[lily]]CD" and v.confirm_btn.isEnabled()
    _ctrl_enter(v)  # 결과를 보고 한 번 더: 확정
    assert hits == [1]
    v.close()


def test_ctrl_enter_applies_a_name_picked_from_the_completer(qapp, tmp_path, monkeypatch):
    """자동 완성에서 고른 이름은 QLineEdit의 고침 표시가 꺼진다: 보이는 이름 대신 예전 이름이 확정되면 안 된다."""
    v, hits = _shown_active(qapp, tmp_path, monkeypatch, "ce_comp")
    _type_name(qapp, v, "icon_1")
    assert v.confirm_btn.isEnabled()
    name = v.icon_list.itemWidget(v.icon_list.item(0)).name
    name.setFocus()
    name.setText("lily")  # 자동 완성이 하는 일
    assert not name.isModified() and not v._idle()  # 뒤에서 다시 그려 지우지도 않는다
    _ctrl_enter(v)
    assert hits == [] and v.edit.toPlainText() == "AB[[lily]]CD"
    _ctrl_enter(v)
    assert hits == [1]
    v.close()


def test_ctrl_enter_says_why_when_it_cannot_confirm(qapp, tmp_path, monkeypatch):
    v, hits = _shown_active(qapp, tmp_path, monkeypatch, "ce_why")
    said = []
    monkeypatch.setattr(v, "_flash", lambda text, kind="info": said.append((text, kind)))
    v.edit.setFocus()
    _ctrl_enter(v)
    assert hits == [] and len(said) == 1 and "아이콘을 모두 정한 뒤" in said[0][0] and said[0][1] == "warn"
    v.close()


# ---------------------------------------------------------------- 2B 아이콘 2칸씩
def test_card_viewer_icon_buttons_one_column_and_two_icons_per_row(qapp, tmp_path):
    v = _viewer_of(qapp, tmp_path, "strip2")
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


# ---------------------------------------------------------------- 확대 칸: 보이는 자리는 고정
def test_magnifier_area_stays_fixed_while_resizing(qapp):
    from PySide6.QtCore import QSize

    from app.qt.icon_place import IconPlaceView

    view = IconPlaceView()
    pm = QPixmap(400, 400)
    pm.fill()
    view.set_data(pm, (100, 100, 140, 140), None, [])
    size = QSize(192, 192)
    base = view.focus_crop(size).size()
    for new in ((100, 100, 150, 120), (110, 105, 130, 145), (95, 98, 145, 142)):  # 지금 자리 둘레 안의 새 상자
        view.new = new
        assert view.focus_crop(size).size() == base  # 배율이 바뀌지 않는다 (예전: 새 상자 모양을 따라 바뀜)
    view.new = (20, 100, 160, 140)  # 둘레를 벗어나면 넓힌다
    wide = view.focus_crop(size).size()
    assert wide != base and wide.width() == 192
    view.new = None  # 새 상자를 지우면 지금 자리 기준으로 되돌린다
    assert view.focus_crop(size).size() == base
    view.set_data(pm, (200, 200, 220, 260), None, [])  # 다른 아이콘: 새로 정한다
    assert view.focus_crop(size).height() == 192
    # 지금 자리가 없는 아이콘(위치 못 찾음): 끌기 시작한 1~2px 상자 둘레가 아니라 넉넉한 자리로 시작해 배율이 그대로
    view.set_data(pm, None, None, [])
    view.new = (100, 100, 102, 102)
    first = view.focus_crop(size).size()
    view.new = (100, 100, 130, 125)
    assert view.focus_crop(size).size() == first
    view.close()


# ---------------------------------------------------------------- 카드 단위 영역 고치기
def test_edit_card_regions_opens_editor_on_card_and_rescans_changed_card(qapp, tmp_path, monkeypatch):
    from tests.test_card_viewer_qt import _viewer

    from app.qt import region_editor

    info, fd, files, v = _viewer(qapp, tmp_path, name="cr", pages=2, start_page=2)
    assert v.card_regions_btn.isEnabled()
    calls = {}

    def fake_exec(ed):
        calls["at"] = (str(ed.current_file()), ed.page_spin.value())
        return 0

    rects = iter([{(str(fd), 1): {"본문": (0, 0, 1, 1)}, (str(fd), 2): {"본문": (0, 0, 1, 1)}},
                  {(str(fd), 1): {"본문": (0, 0, 1, 1)}, (str(fd), 2): {"본문": (0, 0.1, 1, 0.9)}}])
    monkeypatch.setattr(region_editor.RegionEditor, "exec", fake_exec)
    monkeypatch.setattr(service, "card_region_rects",
                        lambda f, pages, _it=rects: (lambda d: {p: d[(str(f), p)] for p in pages})(next(_it)))
    monkeypatch.setattr(service, "rescan_card_icons", lambda pd, cards: calls.setdefault("rescan", cards) and 1)
    v._edit_card_regions()
    assert calls["at"] == (str(fd), 2)  # 영역 지정 창이 이 카드로 열린다
    assert calls["rescan"] == [(str(fd), 2)]  # 상자가 바뀐 카드만 아이콘을 다시 찾는다
    assert "다시 찾았습니다" in v.flash_label.text()
    assert v.key[1] == 2
    v.close()


def test_show_error_accepts_exception(qapp, monkeypatch):
    """show_error(…, ex): QMessageBox.setText는 str만 받아 예외를 넘기면 오류 창 대신 TypeError가 났다."""
    from app.qt import dialogs

    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    box = dialogs.show_error(None, "제목", RuntimeError("까닭"))
    assert box.text() == "까닭"


def test_save_box_asks_when_box_is_in_another_icons_guess(qapp, tmp_path, monkeypatch):
    from tests.test_card_viewer_qt import _viewer

    from app.qt import card_viewer as cvm

    info, fd, files, v = _viewer(qapp, tmp_path, name="own")
    e = v._entries[0]
    other = {**e, "occ": "oX", "state": "lost", "line": 2, "ti": 1}
    v._entries = [e, other]
    v._place = {"guess": (0, 0, 10, 10), "box": None,
                "marks": [{"box": [50, 50, 90, 90], "occ": "oX", "guess": True}]}
    assert v._box_owner(e, (55, 55, 80, 80))["occ"] == "oX"  # 다른 아이콘의 예상 자리 안
    assert v._box_owner(e, (1, 1, 9, 9)) is None  # 제 예상 자리 안
    v._place["marks"][0]["guess"] = False
    assert v._box_owner(e, (55, 55, 80, 80)) is None  # 자리가 있는 아이콘이면 묻지 않는다
    v.close()


def test_icon_rows_show_which_line_and_token(qapp, tmp_path):
    from tests.test_card_viewer_qt import _viewer

    info, fd, files, v = _viewer(qapp, tmp_path, name="where")
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    # 상태·줄 번호 한 줄, 그 줄의 모양은 다음 줄 (원문 ‘AB[[?]]CD’의 그 아이콘)
    assert row.tag.text().endswith("(1번 줄)") and row.where.text() == "AB■CD"
    assert v._where(v._entries[0]) == "1번 줄 · AB■CD"  # 확대 칸·묻는 창의 한 줄 표시
    v.close()


def test_zoomed_view_centers_on_selected_icon(qapp):
    """확대해 둔 채 다른 아이콘을 고르면 그 아이콘 자리(없으면 예상 위치)가 화면 가운데로 온다. 보이는 상자면 그대로."""
    from app.qt.icon_place import IconPlaceView

    view = IconPlaceView()
    view.resize(400, 300)
    pm = QPixmap(800, 600)
    pm.fill()
    view.set_data(pm, (10, 10, 50, 50), None, [])
    assert not view.center_on((700, 500, 760, 560))  # 확대하지 않았으면 옮기지 않는다
    view.zoom_by(4.0)
    assert view.center_on((700, 500, 760, 560))  # 화면 밖 상자 -> 가운데로
    r = view._rect((700, 500, 760, 560))
    assert abs(r.center().x() - 200) < 1 and abs(r.center().y() - 150) < 1
    pan = list(view._pan)
    assert not view.center_on((720, 520, 740, 540))  # 이미 다 보이는 상자: 그대로
    assert view._pan == pan
    view.close()


def test_failed_list_read_keeps_regions_instead_of_showing_nothing(qapp, tmp_path, monkeypatch):
    """뒤에서 다시 읽는 순간 목록 읽기가 잠깐 실패해도 ‘보여 줄 영역이 없습니다’가 되지 않는다 (8쪽): 예전 목록을 두고 다시 읽는다."""
    from PySide6.QtCore import QTimer

    from tests.test_card_viewer_qt import _viewer

    info, fd, files, v = _viewer(qapp, tmp_path, name="keep")
    key = v.key
    good = v.rows_fn
    retries = []
    monkeypatch.setattr(QTimer, "singleShot", staticmethod(lambda ms, *a: retries.append(ms)))

    def boom():
        raise OSError("파일을 쓰는 중")
    v.rows_fn = boom
    v._fetch()
    v._show_region(key)
    assert v.key == key and "보여 줄 영역이 없습니다" not in v.region_title.text()
    assert v.flat and retries  # 예전 목록 그대로 + 조금 뒤 다시 읽기
    v.rows_fn = good
    v.close()


def test_confirm_next_goes_to_next_problem_even_when_card_leaves_problem_only_list(qapp, tmp_path):
    """목록 창이 ‘문제만’일 때 카드의 마지막 문제를 확정하면 그 카드가 목록에서 빠진다: 예전에는 지금 영역을 못 찾아
    첫 카드의 첫 영역(3쪽 본문, 문제 없음)으로 갔다. 확정 전 순서로 다음 문제(3쪽 본문2)를 찾는다."""
    from tests.test_card_viewer_qt import _viewer

    from app.qt.card_viewer import _nk

    info, fd, files, v = _viewer(qapp, tmp_path, name="po")

    def card(page, regs):
        rows = [{"key": (str(fd), page, name), "region": name, "status": st, "pending": False} for name, st in regs]
        return {"key": (str(fd), page), "regions": rows}

    before = [card(2, [("본문", "fix")]), card(3, [("본문", "todo"), ("본문2", "fix")])]
    order = [r["key"] for c in before for r in c["regions"]]
    after = [before[1]]  # 2쪽은 문제를 다 고쳐 ‘문제만’ 목록에서 빠짐
    v.flat = [(c, r) for c in after for r in c["regions"]]
    v._by_key = {_nk(r["key"]): (c, r) for c, r in v.flat}
    assert v._after_confirm((str(fd), 2, "본문"), order, +1, wrap=True) == (str(fd), 3, "본문2")
    # 남은 문제가 없으면 순서상 가까운 영역 (첫 카드 첫 영역으로 튀지 않게)
    after[0]["regions"][1]["status"] = "ok"
    assert v._after_confirm((str(fd), 2, "본문"), order, +1, wrap=True) == (str(fd), 3, "본문")
    v.close()


# ---------------------------------------------------------------- Ctrl+S = ‘이 자리로 저장’
def test_ctrl_s_saves_box_only_when_save_button_is_enabled(qapp, tmp_path, monkeypatch):
    info, fd, files, v = _viewer(qapp, tmp_path)
    calls = []
    monkeypatch.setattr(v, "_save_box", lambda: calls.append(1))
    v.show()
    v.activateWindow()
    QApplication.processEvents()
    assert not v.save_btn.isEnabled()  # 새 자리를 그리지 않음
    QTest.keyClick(v, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert calls == []
    v.view.new = (2, 2, 20, 20)
    v._icon_tools()
    assert v.save_btn.isEnabled()
    QTest.keyClick(v, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert calls == [1]
    assert "Ctrl+S" in v.save_btn.toolTip()
    v.close()


# ---------------------------------------------------------------- 아이콘 아님 줄은 회색
def _entry(state, pending=False):
    return {"occ": "o1", "group": "g1", "state": state, "name": "", "pending": pending, "image": ""}


def test_not_icon_rows_get_gray_background(qapp):
    from app.qt.card_viewer import GRAY_BG, PINK_BG, STAGED_BG, IconRow

    assert IconRow(_entry("not_icon"), [])._bg == GRAY_BG
    assert IconRow(_entry("not_icon", pending=True), [])._bg == GRAY_BG  # 확정 전이어도 (글에 ‘· 확정 전’)
    assert IconRow(_entry("absorbed", pending=True), [])._bg == GRAY_BG  # 그림의 회색 상자(아이콘 아님·포함)와 같게
    assert IconRow(_entry("unnamed"), [])._bg == PINK_BG
    assert IconRow(_entry("named", pending=True), [])._bg == STAGED_BG
    assert IconRow(_entry("ok"), [])._bg == "white"


def test_deleting_icon_turns_its_row_gray(qapp, tmp_path):
    from app.qt.card_viewer import GRAY_BG

    info, fd, files, v = _viewer(qapp, tmp_path)
    v.icon_list.item(0).setSelected(True)
    v.del_btn.click()
    assert v.icon_list.itemWidget(v.icon_list.item(0))._bg == GRAY_BG
    v.close()


# ---------------------------------------------------------------- 확대 칸: 위치 못 찾음이면 예상 위치
def test_magnifier_shows_guess_for_icon_without_box(qapp):
    from app.qt.icon_place import IconPlaceView

    view = IconPlaceView()
    pm = QPixmap(400, 400)
    pm.fill()
    size = QSize(192, 192)
    view.set_data(pm, None, None, [])
    assert view.focus_crop(size).isNull()  # 자리도 예상 위치도 없음
    view.set_data(pm, None, (100, 100, 180, 160), [])
    first = view.focus_crop(size)
    assert not first.isNull()  # 예전: 새 자리를 그리기 전에는 빈 칸
    view.new = (120, 110, 150, 140)  # 예상 위치 안에 그리면 배율은 그대로
    assert view.focus_crop(size).size() == first.size()
    view.close()


def test_box_owner_tolerates_box_slightly_outside_narrow_guess(qapp, tmp_path):
    """예상 자리가 좁아져(1.33.0) 진짜 자리가 조금 벗어나도 옆 [[?]]의 것으로 묻지 않는다. 멀리(다른 줄) 잡으면 묻는다."""
    info, fd, files, v = _viewer(qapp, tmp_path)
    v._entries = [{"occ": "o1", "state": "lost"}, {"occ": "o2", "state": "lost"}]
    v._place = {"guess": (100, 100, 200, 200),
                "marks": [{"guess": True, "occ": "o2", "box": (150, 0, 600, 400)}]}
    e = v._entries[0]
    assert v._box_owner(e, (205, 140, 235, 160)) is None  # 가운데 220: 예상 자리(~200) 밖, 1.5배(~225) 안
    assert v._box_owner(e, (400, 300, 440, 340))["occ"] == "o2"
    v.close()


def test_magnifier_starts_from_new_box_when_drawn_away_from_guess(qapp):
    from app.qt.icon_place import IconPlaceView

    view = IconPlaceView()
    pm = QPixmap(1200, 400)
    pm.fill()
    size = QSize(192, 192)
    view.set_data(pm, None, (100, 100, 180, 160), [])
    view.new = (900, 100, 902, 102)  # 예상 위치 밖에서 끌기 시작
    near = view.focus_crop(size).size()
    view.set_data(pm, None, None, [])  # 예상 위치가 없을 때와 같은 배율 (둘을 다 담느라 줄지 않음)
    view.new = (900, 100, 902, 102)
    assert view.focus_crop(size).size() == near
    view.close()


# ---------------------------------------------------------------- 아이콘 칸: 상태·줄 번호 / 그 줄 모양 두 줄, 띠는 4칸 높이
def test_icon_strip_height_fits_four_cards_regardless_of_count(qapp, tmp_path):
    from app.qt.card_viewer import ICON_STRIP_CARDS

    info, fd, files, v = _viewer(qapp, tmp_path, name="strip")
    v.resize(1400, 900)
    v.show()
    qapp.processEvents()
    per = max(1, (v.icon_list.viewport().width() - 4) // (v._icon_card_w() + 4))
    rows = min(-(-ICON_STRIP_CARDS // per), 2)
    row_h = v.icon_list.item(0).sizeHint().height()
    assert v.icon_list.count() == 1
    assert v.icon_list.height() >= rows * row_h  # 아이콘이 하나여도 4칸 높이 (빈칸)
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    assert row.where.isVisible() and row.where.text() == "AB■CD"
    assert row.where.geometry().top() >= row.tag.geometry().bottom()  # 모양은 상태 아래 줄
    v.close()


# ---------------------------------------------------------------- 영역 지정 창을 띄운 동안 뒤 창 버튼 흐리기
def test_edit_card_regions_disables_background_buttons_while_open(qapp, tmp_path, monkeypatch):
    from app.qt import region_editor

    info, fd, files, v = _viewer(qapp, tmp_path, name="freeze")
    seen = {}

    class FakeEditor:
        def __init__(self, *a, **k):
            pass

        def go_to(self, *a):
            pass

        def windowState(self):
            from PySide6.QtCore import Qt
            return Qt.WindowState.WindowNoState

        def setWindowState(self, *_a):
            pass

        def exec(self):
            btns = [b for b in v.findChildren(QAbstractButton) if b.window() is v]
            seen["enabled"] = [b.text() for b in btns if b.isEnabled()]
            seen["n"] = len(btns)

        def deleteLater(self):
            pass

    monkeypatch.setattr(region_editor, "RegionEditor", FakeEditor)
    monkeypatch.setattr(service, "list_groups", lambda *_a, **_k: [])
    before = v.nav_btns["next"].isEnabled()
    v._edit_card_regions()
    assert seen["n"] > 10 and seen["enabled"] == []  # 띄운 동안 모두 흐림
    assert v.nav_btns["next"].isEnabled() == before and v.card_regions_btn.isEnabled()  # 닫으면 원래대로
    v.close()


# ---------------------------------------------------------------- 상자를 잡은 채 이름 적기: 자리도 함께 저장
def test_typing_name_with_unsaved_box_saves_box_too(qapp, tmp_path, monkeypatch):
    info, fd, files, v = _viewer(qapp, tmp_path, name="boxname")
    v.same_shape.setChecked(False)
    occ = v._entries[0]["occ"]
    v.view.new = (2, 2, 14, 14)
    calls = []
    real = service.set_icon_box
    monkeypatch.setattr(service, "set_icon_box", lambda pd, o, box: calls.append((o, tuple(box))) or real(pd, o, box))
    monkeypatch.setattr(service, "icon_box_problem", lambda *_a: "")
    _type_name(qapp, v, "lily")
    assert calls == [(occ, (2, 2, 14, 14))]  # 이름보다 먼저 자리를 저장
    qapp.processEvents()
    r = _region(info, files, 1)
    assert r["icons"][0]["name"] == "lily" and r["icons"][0]["pending"]
    assert "자리도 저장함" in v.flash_label.text()
    v.close()


# ---------------------------------------------------------------- P1-1: 상자를 그리면 상자 옆에 ‘저장 (Enter)’
def _draw_box(v, a=(20, 20), b=(120, 120)):
    view = v.view
    s, ox, oy = view._geom()
    p0 = QPointF(ox + a[0] * s, oy + a[1] * s).toPoint()
    p1 = QPointF(ox + b[0] * s, oy + b[1] * s).toPoint()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=p0)
    QTest.mouseMove(view, p1)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=p1)
    QApplication.processEvents()
    return p0, p1


def test_float_save_button_appears_beside_new_box_and_enter_saves(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QRect

    info, fd, files, v = _viewer(qapp, tmp_path, name="floatsave")
    calls = []
    monkeypatch.setattr(v, "_save_box", lambda: calls.append(1))
    v.resize(1300, 800)
    v.show()
    v.activateWindow()
    QTest.qWaitForWindowExposed(v)
    fb = v.float_btn
    assert fb.text() == "저장 (Enter)" and not fb.isVisible()  # 상자를 그리기 전에는 없다
    _draw_box(v)
    assert fb.isVisible() and v.view.new is not None
    box = v.view._rect(v.view.new).toRect()
    r = fb.geometry()
    assert not r.intersects(box)  # 상자를 가리지 않는다
    gap = max(box.left() - r.right(), r.left() - box.right(), box.top() - r.bottom(), r.top() - box.bottom())
    assert gap <= 40, gap  # 상자 경계에서 40px 안
    assert QRect(0, 0, v.view.width(), v.view.height()).contains(r)
    QTest.keyClick(v, Qt.Key.Key_Return)
    assert calls == [1]  # Enter로 _save_box
    v.close()


def test_float_save_button_click_saves_and_elsewhere_click_hides(qapp, tmp_path, monkeypatch):
    info, fd, files, v = _viewer(qapp, tmp_path, name="floatsave2")
    calls = []
    monkeypatch.setattr(v, "_save_box", lambda: calls.append(1))
    v.show()
    v.activateWindow()
    QTest.qWaitForWindowExposed(v)
    _draw_box(v)
    assert v.float_btn.isVisible()
    QTest.mouseClick(v.float_btn, Qt.MouseButton.LeftButton)
    assert calls == [1]
    assert v.save_btn.isEnabled()  # 저장 단추는 그대로 있다 (놓는 즉시 저장하지 않는다: 그린 것만으로는 저장 안 됨)
    _draw_box(v, (300, 30), (400, 130))
    assert v.float_btn.isVisible()
    QTest.mouseClick(v.fit_btn, Qt.MouseButton.LeftButton)  # 다른 곳을 누른다
    assert not v.float_btn.isVisible()
    assert v.view.new is not None  # 상자 자체는 그대로
    v.close()


def test_float_save_button_hides_when_box_cleared_and_keeps_button_codes(qapp, tmp_path):
    from app.qt import ui_codes

    info, fd, files, v = _viewer(qapp, tmp_path, name="floatsave3")
    v.show()
    QTest.qWaitForWindowExposed(v)
    before = {b.text(): ui_codes.button_code(b) for b in v.findChildren(QAbstractButton) if b is not v.float_btn}
    _draw_box(v)
    assert v.float_btn.isVisible()
    # 상자를 지우면(빈 곳을 짧게 누름) 단추도 사라진다
    view = v.view
    s, ox, oy = view._geom()
    p = QPointF(ox + 600 * s, oy + 100 * s).toPoint()
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=p)
    assert view.new is None and not v.float_btn.isVisible()
    after = {b.text(): ui_codes.button_code(b) for b in v.findChildren(QAbstractButton) if b is not v.float_btn}
    assert before == after  # 떠 있는 단추가 다른 버튼 코드를 밀지 않는다
    assert ui_codes.button_code(v.float_btn).startswith("2B-")
    v.close()


# ---------------------------------------------------------------- P2-5: 왼쪽 이동 단추 5개를 한 줄로
def test_left_nav_buttons_are_one_compact_row_with_stable_codes(qapp, tmp_path):
    from app.qt import ui_codes

    info, fd, files, v = _viewer(qapp, tmp_path, name="navrow")
    v.show()
    QTest.qWaitForWindowExposed(v)
    keys = ("prev", "next", "prev_card_bad", "next_card_bad", "next_card")
    ys = {v.nav_btns[k].mapTo(v, v.nav_btns[k].rect().center()).y() for k in keys}
    assert max(ys) - min(ys) <= 2, ys  # 한 줄
    xs = [v.nav_btns[k].mapTo(v, v.nav_btns[k].rect().topLeft()).x() for k in keys]
    assert xs == sorted(xs)  # ◀ ▶ ◀◀ ▶▶ 카드▶▶ 차례
    assert all(v.nav_btns[k].width() <= 60 for k in keys)
    assert all(v.nav_btns[k].toolTip() for k in keys)
    # 버튼 코드는 만든 순서 그대로 (이동 단추: 목록으로 다음 18~20, 맨 뒤 이 카드 영역 고치기·문제 카드 두 개)
    assert [ui_codes.button_code(v.nav_btns[k]) for k in ("prev_bad", "prev", "next", "next_card")] == \
           ["2B-17", "2B-18", "2B-19", "2B-20"]
    assert ui_codes.button_code(v.card_regions_btn) == "2B-22"
    assert ui_codes.button_code(v.nav_btns["prev_card_bad"]) == "2B-23"
    assert ui_codes.button_code(v.nav_btns["next_card_bad"]) == "2B-24"
    # 단축키(Alt+←/→, Alt+Shift+←/→)는 그대로 이동한다
    start = v.key
    QTest.keyClick(v, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    assert v.key != start or len(v.flat) == 1
    v.close()


# ---------------------------------------------------------------- 원문 칸: 편집 칸 높이 · [====] 설명 · ‘사용’ 단추
def test_edit_box_follows_longer_reading_and_explains_paragraph_mark_only_when_used(qapp, tmp_path):
    v = _viewer_of(qapp, tmp_path, "edith")
    v.show()
    QTest.qWaitForWindowExposed(v)
    line = v.edit.fontMetrics().lineSpacing()
    reg = dict(v._region())
    reg["readings"] = [{"model": "claude-sonnet-5-5", "source": "\n".join("ABCDEF")},
                       {"model": "claude-opus-5-5", "source": "A\nB"}]
    reg["source"] = "A\nB"
    v._fill_source(reg, None)
    QTest.qWait(30)
    assert 6 * line <= v.edit.height() <= 7.5 * line  # 두 읽기 중 긴 쪽(6줄)
    assert v.edit.verticalScrollBar().maximum() == 0
    assert v.para_note.isHidden()
    assert [b.text() for b in v.pick_buttons] == ["사용", "사용"]
    assert v.pick_buttons[0].accessibleName() != v.pick_buttons[1].accessibleName()
    v.edit.setPlainText("A\n" + service.PARAGRAPH_MARK + "\nB")
    QTest.qWait(30)
    assert not v.para_note.isHidden() and "문단 나눔" in v.para_note.text()
    v.edit.setPlainText("\n".join("ABCDEFGH"))  # 적어 넣어 길어지면 따라 커진다
    QTest.qWait(30)
    assert v.para_note.isHidden() and v.edit.height() >= 8 * line and v.edit.verticalScrollBar().maximum() == 0
    v.edit.setPlainText("[[long_icon_name]] " * 6 + "\nB")  # 한 줄이 접혀도 모두 보인다 (창 폭이 바뀌어도)
    for w in (1400, 1100):
        v.resize(w, 880)
        QTest.qWait(50)
        assert v.edit.verticalScrollBar().maximum() == 0, w
    v.resize(1400, 1130)
    v.edit.setPlainText("\n".join("ABCDEFGHIJKLMN"))  # 긴 원문(14줄)도 자리가 있으면 다 보인다 (192px에서 멈추지 않게)
    QTest.qWait(50)
    assert v.edit.verticalScrollBar().maximum() == 0
    reg["readings"] = []
    v._fill_source(reg, None)
    QTest.qWait(30)
    assert v.edit.height() <= 3.5 * line  # 짧은 원문은 짧게
    v.close()


def test_icon_review_excel_is_written_once_when_the_viewer_closes(qapp, tmp_path, monkeypatch):
    """아이콘을 고칠 때마다 검증 엑셀을 만들면 화면이 멈춘다: 닫을 때 뒤에서 한 번만, 고친 것이 없으면 만들지 않는다."""
    from PySide6.QtCore import QThreadPool

    from app import icons

    info, _fd, _files, v = _viewer(qapp, tmp_path, pages=1, name="xl")
    made, real = [], icons.export_review
    monkeypatch.setattr(icons, "export_review", lambda *a: made.append(a[2].name) or real(*a))
    occ = next(x for x in icons.load_scan(info.game_dir / "work" / "icons").occurrences if x.id == v._entries[0]["occ"])
    service.set_icon_box(info.dir, occ.id, occ.box)
    service.set_icon_box(info.dir, occ.id, occ.box)
    assert made == [] and service.icon_review_due(info.dir)
    v.done(0)
    QThreadPool.globalInstance().waitForDone(5000)
    qapp.processEvents()
    assert made == ["아이콘_검증.xlsx"] and not service.icon_review_due(info.dir)
    service.flush_icon_review(info.dir)
    assert len(made) == 1

    def locked(*_a):
        raise PermissionError("엑셀이 열려 있음")
    service.set_icon_box(info.dir, occ.id, occ.box)
    monkeypatch.setattr(icons, "export_review", locked)
    service.flush_icon_review(info.dir)
    assert service.icon_review_due(info.dir)  # 못 썼으면 다음에 닫을 때 다시
    monkeypatch.setattr(icons, "export_review", real)
    service.find_icons(info.dir, suggest=False)  # 다시 찾으면 새로 만드므로 미룬 것은 버린다
    assert not service.icon_review_due(info.dir)


def test_dictionary_shapes_are_measured_again_only_when_the_picture_changes(qapp, tmp_path, monkeypatch):
    import numpy as np

    from app import icons

    monkeypatch.setattr(service, "warm_regions", lambda *_a, **_k: 0)  # 뒤에서 미리 셈하는 것과 섞어 세지 않게
    info, _fd, _files, _v = _viewer(qapp, tmp_path, pages=1, name="shape")
    png = icons.icons_dir(info) / "dot.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    pic = np.full((40, 40, 4), 255, np.uint8)
    pic[10:30, 10:30, :3] = 0
    icons.save_png(pic, png)
    icons.save_dictionary(info, {"icons": {"dot": {"file": "dot.png", "number": ""}}})
    calls, real = [], icons.shape_pair
    monkeypatch.setattr(icons, "shape_pair", lambda a: calls.append(1) or real(a))
    first = icons._known_shapes(info)["dot"]
    assert icons._known_shapes(info)["dot"][0] is first[0] and len(calls) == 1
    pic[5:35, 18:22, :3] = 0  # 그림을 바꾸면 다시 셈한다
    icons.save_png(pic, png)
    assert icons._known_shapes(info)["dot"][0] is not first[0] and len(calls) == 2


@pytest.mark.parametrize("size", [(1400, 880), (1024, 720)])
def test_dragging_a_box_keeps_picture_size_and_zoom(qapp, tmp_path, size):
    """2B-I01: 끌어 새 자리를 잡으면 긴 알림(‘새 자리를 잡았습니다…’)이 뜬다. 알림이 줄을 바꿔 머리 줄이 높아지면
    그림 칸이 줄어 그림 배율이 바뀌었다: 알림은 한 줄(끝은 ‘…’, 전체는 풍선 도움말)."""
    info, fd, files, v = _viewer(qapp, tmp_path, name=f"dragzoom{size[0]}")
    v.resize(*size)
    v.show()
    QTest.qWaitForWindowExposed(v)
    QTest.qWait(30)
    view = v.view
    before = (view.size(), view._geom())
    s, ox, oy = before[1]
    p0, p1 = QPointF(ox + 2 * s, oy + 2 * s).toPoint(), QPointF(ox + 12 * s, oy + 12 * s).toPoint()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=p0)
    QTest.mouseMove(view, p1)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=p1)
    QTest.qWait(30)
    assert "새 자리를 잡았습니다" in v.flash_label.text() and "새 자리를 잡았습니다" in v.flash_label.toolTip()
    assert (view.size(), view._geom()) == before
    v.flash_label.setText("다른 글")  # flash() 밖에서 바꾸면 옛 알림을 그리지 않는다
    assert not v.flash_label._plain
    v.close()


def test_picture_shrinking_inside_same_window_is_logged(qapp, monkeypatch):
    """창 크기는 그대로인데 그림 칸만 줄어 보이는 배율이 바뀌면 ui.rescale을 남긴다 (0c818f4 같은 버그를 로그로 본다).
    창째 크기가 바뀌면 남기지 않고, 1초 안에 거듭 줄면 한 번만."""
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from app.qt import icon_place

    got = []
    monkeypatch.setattr(icon_place.eventlog, "emit", lambda ev, **f: got.append((ev, f)))
    win = QWidget()
    lay = QVBoxLayout(win)
    view = _view_with_marks(qapp)
    lay.addWidget(view)
    win.resize(500, 400)
    win.show()
    QTest.qWaitForWindowExposed(win)
    QTest.qWait(20)
    got.clear()
    win.resize(600, 500)  # 창째: 남기지 않음
    QTest.qWait(20)
    assert got == []
    view.setMaximumHeight(view.height() - 100)  # 창은 그대로, 그림 칸만 줄어듦
    QTest.qWait(20)
    assert [ev for ev, _ in got] == ["ui.rescale"]
    f = got[0][1]
    assert f["h_to"] < f["h_from"] and f["scale_to"] < f["scale_from"] and f["zoom"] == 100
    assert set(f) == {"win", "w_from", "h_from", "w_to", "h_to", "scale_from", "scale_to", "zoom"}  # 크기·배율만
    view.setMaximumHeight(view.height() - 50)  # 1초 안: 다시 남기지 않음
    QTest.qWait(20)
    assert len(got) == 1
    win.close()


# ---------------------------------------------------------------- 상자를 저장할 때 나머지 아이콘은 한 번만 묻는다
def _store(qapp, tmp_path, monkeypatch, source, answer):
    """그림 하나를 여러 [[?]]로 읽은 칸에서 첫 아이콘의 자리를 저장한다. (info, 물은 창 제목들, 남은 아이콘 상태들)."""
    from app import icons
    from app.qt import card_viewer
    from app.qt.card_viewer import CardViewer
    from tests.test_icon_place_qt import BODY, PICTURE_BOX, _rows_cell

    info, fd, ids = _rows_cell(tmp_path, monkeypatch, source + BODY)
    files = [{"dir": fd, "key": "카드/cards"}]
    v = CardViewer(info.dir, lambda: service.source_check_rows(info.dir, files), (str(fd), 1))
    asked = []
    monkeypatch.setattr(card_viewer, "ask_choice", lambda _p, title, text, *a, **k: asked.append((title, text)) or answer)
    monkeypatch.setattr(v, "_box_owner", lambda *_a: None)
    monkeypatch.setattr(v.cmd, "box_problem", lambda *_a: "")
    e = next(x for x in v._entries if x["occ"] == ids[0])
    assert v._store_box(PICTURE_BOX, e) is not None
    res = icons.load_scan(info.game_dir / "work" / "icons")
    left = [o.index for o in res.occurrences if not res.groups[o.group].get("absorbed")]
    v.close()
    return asked, sorted(left)


def test_rest_of_the_icons_in_the_box_are_merged_with_one_question(qapp, tmp_path, monkeypatch):
    asked, left = _store(qapp, tmp_path, monkeypatch, "[[?]] [[?]]\n[[?]] ➤ [[?]]", 0)
    assert len(asked) == 1 and "나머지 아이콘 3개" in asked[0][1] and left == [0]


def test_rest_of_the_icons_stay_when_answered_no(qapp, tmp_path, monkeypatch):
    asked, left = _store(qapp, tmp_path, monkeypatch, "[[?]] [[?]]\n[[?]] ➤ [[?]]", 1)
    assert len(asked) == 1 and left == [0, 1, 2, 3]


def test_box_around_the_only_icon_asks_nothing(qapp, tmp_path, monkeypatch):
    asked, left = _store(qapp, tmp_path, monkeypatch, "[[?]]", 0)
    assert asked == [] and left == [0]


# ---------------------------------------------------------------- 다음 카드의 자리를 미리 계산
def _until(cond, ms=5000):
    for _ in range(ms // 20):
        if cond():
            return True
        QTest.qWait(20)
    return cond()


def test_next_problem_region_is_measured_in_the_background(qapp, tmp_path, monkeypatch):
    import threading

    calls, me = [], threading.get_ident()
    monkeypatch.setattr(service, "warm_regions", lambda _p, places, rows, stale: calls.append(
        (threading.get_ident() != me, [r["page"] for r in places], [r["page"] for r in rows])))
    _info, _fd, _files, v = _viewer(qapp, tmp_path, pages=3)
    assert _until(lambda: calls and v._warm_job is None)
    assert calls[0] == (True, [2], [1, 2])
    v._select(v._target("next"))
    assert _until(lambda: len(calls) == 2 and v._warm_job is None)
    assert calls[1][1] == [3]
    v.close()


def test_moving_on_stops_the_old_measuring_and_starts_again(qapp, tmp_path, monkeypatch):
    import threading

    go, calls, stopped = threading.Event(), [], []

    def warm(_p, places, _rows, stale):
        calls.append([r["page"] for r in places])
        if len(calls) == 1:
            go.wait(5)
            stopped.append(stale())
    monkeypatch.setattr(service, "warm_regions", warm)
    _info, _fd, _files, v = _viewer(qapp, tmp_path, pages=3)
    assert _until(lambda: len(calls) == 1)
    v._select(v._target("next"))
    v._select(v._target("next"))  # 여러 번 옮겨도 마지막 자리에서 한 번만 더
    go.set()
    assert _until(lambda: len(calls) == 2 and v._warm_job is None)
    assert stopped == [True] and calls[1] == [1]
    v.reject()
    v._warm_soon()
    assert v._warm_job is None  # 닫은 뒤에는 시작하지 않는다


def test_warm_regions_fills_the_caches_and_survives_errors(tmp_path):
    from app import icons, icons_place

    info, fd = _project(tmp_path, "warm", pages=1)
    service.find_icons(info.dir, suggest=False)
    occ = icons.load_scan(info.game_dir / "work" / "icons").occurrences[0].id
    good = {"file_dir": fd, "page": 1, "region": "본문", "occ": occ}
    icons._source_region.cache_clear()
    assert service.warm_regions(info.dir, [good], []) == 1
    assert icons._source_region.cache_info().currsize == 1  # 화면이 열 때 쓸 영역 그림
    icons_place._ROWS_CACHE.clear()
    assert service.warm_regions(info.dir, [good, {**good, "occ": "없음"}], [good, {**good, "region": "없음"}]) == 2
    assert len(icons_place._ROWS_CACHE) == 1
    assert service.warm_regions(info.dir, [good], [good], stale=lambda: True) == 0


def test_warm_regions_measures_the_dictionary_pictures(tmp_path, monkeypatch):
    """프로그램을 켜고 처음 상자를 저장할 때 사전 전체를 셈하느라 멈추지 않게. 옮기면 그림 한 장 사이에서 그만둔다."""
    from app import icons

    info, fd = _project(tmp_path, "warm", pages=1)
    folder = icons.icons_dir(info)
    folder.mkdir(parents=True, exist_ok=True)
    rgba = np.zeros((20, 20, 4), np.uint8)
    rgba[4:16, 4:16] = 255
    for n in ("a", "b"):
        icons.save_png(rgba, folder / f"{n}.png")
    icons.save_dictionary(info, {"game": info.game, "icons": {n: {"file": f"{n}.png"} for n in ("a", "b", "gone")}})
    monkeypatch.setattr(icons, "_shape_cache", {})
    r = {"file_dir": fd, "page": 1, "region": "본문", "occ": None}
    service.warm_regions(info.dir, [], [r], stale=lambda: bool(icons._shape_cache))
    assert len(icons._shape_cache) == 1
    service.warm_regions(info.dir, [], [])  # 아이콘이 있는 영역이 없어도
    assert len(icons._shape_cache) == 2


def test_closing_while_measuring_does_not_start_again(qapp, tmp_path, monkeypatch):
    import threading

    go, calls = threading.Event(), []
    monkeypatch.setattr(service, "warm_regions", lambda _p, _places, _rows, stale: (calls.append(1), go.wait(5)))
    _info, _fd, _files, v = _viewer(qapp, tmp_path, pages=3)
    assert _until(lambda: calls)
    v.reject()
    go.set()
    assert _until(lambda: v._warm_job is None)
    QTest.qWait(100)
    assert calls == [1]


# ---------------------------------------------------------------- 확정하지 않고 떠나기 (확정 / 초기화 / 취소)
def _icon_state(info, fd):
    from app import icons

    res = icons.load_scan(info.game_dir / "work" / "icons")
    pages = {f.name: json.loads(f.read_text(encoding="utf-8"))["regions"] for f in (fd / "extract" / "pages").glob("*.json")}
    return [dict(o.__dict__) for o in res.occurrences], res.groups, pages


@pytest.mark.parametrize("leave", ["prev", "next", "next_card", "list", "close"])
def test_leaving_with_unconfirmed_icon_name_asks(qapp, tmp_path, monkeypatch, leave):
    from app.qt import card_viewer

    info, fd, _files, v = _viewer(qapp, tmp_path)
    before = _icon_state(info, fd)
    v.show()
    _type_name(qapp, v, "lily")
    assert _icon_state(info, fd) != before
    asked, answers = [], iter([2, 1])  # 취소 -> 초기화
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: asked.append(a[3]) or next(answers))

    def go():
        if leave == "close":
            v.close_btn.click()
        elif leave == "list":
            v._select((str(fd), 2, "본문"))
        else:
            v.nav_btns[leave].click()

    named = _icon_state(info, fd)
    go()
    assert [t for t, _r in asked[0]] == ["확정", "초기화", "취소"]
    assert v.key[1] == 1 and v.isVisible() and _icon_state(info, fd) == named  # 취소: 그대로 머문다
    go()
    assert len(asked) == 2 and _icon_state(info, fd) == before
    assert (not v.isVisible()) if leave == "close" else v.key[1] == 2
    if leave != "close":
        v.nav_btns["prev"].click()  # 고친 것이 없는 영역에서는 묻지 않는다
        assert len(asked) == 2 and v.key[1] == 1
        v.close()


def test_leaving_can_confirm_the_icon_name(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, _files, v = _viewer(qapp, tmp_path)
    _type_name(qapp, v, "lily")
    asked = []
    monkeypatch.setattr(v, "_reread", lambda **k: None)
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: asked.append(1) or 0)
    v.nav_btns["next"].click()
    assert asked == [1] and v.key[1] == 2 and _source(fd, 1) == "AB[[lily]]CD"
    v.close()
    assert asked == [1]


def test_reset_brings_back_a_deleted_icon_and_keeps_other_cards(qapp, tmp_path, monkeypatch):
    from app import icons
    from app.qt import card_viewer

    info, fd, _files, v = _viewer(qapp, tmp_path)
    before = _icon_state(info, fd)
    v.icon_list.item(0).setSelected(True)
    v.cmd.set_not_icon(v._entries, v._entries)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)  # 그 사이 뒤에서 다른 쪽의 자리가 바뀌었다
    other = next(o for o in res.occurrences if o.page == 2)
    other.reason = "뒤에서 바뀜"
    icons.save_scan(work, res)
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)
    v.nav_btns["next"].click()
    after = _icon_state(info, fd)
    assert [o for o in after[0] if o["page"] == 1] == [o for o in before[0] if o["page"] == 1]
    assert next(o for o in after[0] if o["page"] == 2)["reason"] == "뒤에서 바뀜"
    assert after[1] == before[1] and after[2] == before[2] and v.key[1] == 2
    v.close()


def test_unsaved_box_asks_before_leaving(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, _files, v = _viewer(qapp, tmp_path)
    before = _icon_state(info, fd)
    v.view.new = (5, 5, 30, 30)
    asked = []
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: asked.append(1) or 1)
    v.nav_btns["next"].click()
    assert asked == [1] and v.key[1] == 2 and v.view.new is None and _icon_state(info, fd) == before
    v.close()


def test_reset_keeps_what_was_confirmed_in_another_card(qapp, tmp_path, monkeypatch):
    from app import icons
    from app.qt import card_viewer

    info, fd, _files, v = _viewer(qapp, tmp_path)
    _type_name(qapp, v, "lily")
    assert service.confirm_regions(info.dir, [(str(fd), 2, "본문")])["state"] == "confirmed"  # 목록 창에서
    assert _source(fd, 2) == "AB[[lily]]CD"

    def second():
        res = icons.load_scan(info.game_dir / "work" / "icons")
        o = next(o for o in res.occurrences if o.page == 2)
        return dict(o.__dict__), res.groups[o.group]

    confirmed = second()
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)
    monkeypatch.setattr(card_viewer, "show_error", lambda *a, **k: None)
    v.nav_btns["next"].click()
    assert second() == confirmed and _source(fd, 2) == "AB[[lily]]CD"
    v._undo = None
    v.close()


def test_region_confirmed_in_the_list_is_not_asked_again(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    _info, fd, _files, v = _viewer(qapp, tmp_path)
    _type_name(qapp, v, "lily")
    v.confirmed_elsewhere([(str(fd), 2, "본문")])
    assert v._undo is not None
    v.confirmed_elsewhere([(str(fd), 1, "본문")])
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: pytest.fail("묻지 않아야 한다"))
    v.nav_btns["next"].click()
    assert v.key[1] == 2
    v.close()


def test_keep_original_asks_and_a_failed_box_does_not(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, fd, _files, v = _viewer(qapp, tmp_path)
    before = _icon_state(info, fd)
    with pytest.raises(ValueError):
        v.cmd.set_box(v._entries[0]["occ"], (5, 5, 6, 6))
    asked = []
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: asked.append(1) or 1)
    v.nav_btns["next"].click()
    assert asked == [] and v.key[1] == 2  # 바뀐 것이 없으면 묻지 않는다
    v.nav_btns["prev"].click()
    v.keep_btn.click()
    assert _icon_state(info, fd) != before
    v.nav_btns["next"].click()
    assert asked == [1] and v.key[1] == 2 and _icon_state(info, fd) == before
    v.close()


# ---------------------------------------------------------------- ‘초기화’가 남겨야 하는 것
def _staged(info, page):
    from app import icons

    res = icons.load_scan(info.game_dir / "work" / "icons")
    g = next(o.group for o in res.occurrences if o.page == page)
    return g, res.groups[g].get("staged")


def test_reset_keeps_names_typed_in_the_list_window(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    info, _fd, _files, v = _viewer(qapp, tmp_path)
    v.same_shape.setChecked(False)
    _type_name(qapp, v, "lily")
    service.stage_icon_names(info.dir, [{"group": _staged(info, 2)[0], "name": "rose"}])
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)
    v.nav_btns["next"].click()
    assert _staged(info, 1)[1] is None and _staged(info, 2)[1] == {"name": "rose"}
    v.close()


@pytest.mark.parametrize("when", ["before", "between", "after"])
def test_reset_of_a_shared_name_goes_back_to_the_list_windows_name(qapp, tmp_path, monkeypatch, when):
    """같은 모양에 함께 적은 이름은 되돌리되, 목록 창에서 적은 이름은 언제 적었든 남는다."""
    from app.qt import card_viewer

    info, _fd, _files, v = _viewer(qapp, tmp_path)
    g1, g2 = _staged(info, 1)[0], _staged(info, 2)[0]
    assert g1 != g2

    def in_list(now):
        if when == now:
            service.stage_icon_names(info.dir, [{"group": g2, "name": "rose"}])

    in_list("before")
    v.cmd.stage_names([{"group": g, "name": "lily"} for g in (g1, g2)])
    in_list("between")
    v.cmd.stage_names([{"group": g, "name": "lotus"} for g in (g1, g2)])
    in_list("after")
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)
    v.nav_btns["next"].click()
    assert _staged(info, 1)[1] is None and _staged(info, 2)[1] == {"name": "rose"}
    v.close()


@pytest.mark.parametrize("double", [False, True])
def test_reset_keeps_the_paid_reread(qapp, tmp_path, monkeypatch, double):
    from app.extract import page_file
    from app.qt import card_viewer
    from app.service import _cells_icons

    _info, fd, _files, v = _viewer(qapp, tmp_path)
    f = page_file(fd / "extract", 1)

    def cell():
        return json.loads(f.read_text(encoding="utf-8"))["regions"]["본문"]

    old = {"model": "claude-sonnet-5-5", "source": "처음", "at": "2026-01-01 00:00:00"}
    _cells_icons._update_cell(fd, 1, "본문", lambda c: c.update(rereads=[old]))
    before = cell()
    _type_name(qapp, v, "lily")
    new = {"model": "claude-opus-5-5", "source": "AX[[?]]CD", "uncertain": False, "note": "", "at": "2026-01-02 00:00:00"}
    _cells_icons._update_cell(fd, 1, "본문", (lambda c: _cells_icons._adopt_precise(c, new)) if double
                              else (lambda c: c["rereads"].append(new)))
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)
    v.nav_btns["next"].click()
    assert cell() == {**before, "rereads": [old, new]}  # 원문·상태는 되돌리고 읽은 결과만 남긴다 (겹치지 않게)
    v.close()


def _waiting_then_reread(fd, v):
    """아이콘을 확정하고 다시 읽기를 기다리던 칸을 ‘이 영역 다시 읽기’로 읽었다 (reread_region의 add와 같은 변경)."""
    from app.service import _cells_icons

    _cells_icons._update_cell(fd, 1, "본문", lambda c: c.update(icon_reread=True, icon_changed=["자리"]))
    assert len(service.icon_reread_pending([fd])) == 1
    v._remember()

    def add(c):
        c.setdefault("rereads", []).append({"model": "claude-opus-5-5", "source": "x"})
        c.pop("icon_reread", None)
    _cells_icons._update_cell(fd, 1, "본문", add)


def test_reread_alone_is_not_an_edit(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    _info, fd, _files, v = _viewer(qapp, tmp_path)
    _waiting_then_reread(fd, v)
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: pytest.fail("묻지 않아야 한다"))
    v.nav_btns["next"].click()
    assert v.key[1] == 2
    v.close()


def test_reset_does_not_ask_to_pay_for_the_same_reread_again(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    _info, fd, _files, v = _viewer(qapp, tmp_path)
    _waiting_then_reread(fd, v)
    _type_name(qapp, v, "lily")
    monkeypatch.setattr(card_viewer, "ask_choice", lambda *a, **k: 1)
    v.nav_btns["next"].click()
    assert v.key[1] == 2 and service.icon_reread_pending([fd]) == []
    v.close()


@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("leave", ["next", "close"])
def test_unreadable_files_still_leave_a_way_out(qapp, tmp_path, monkeypatch, leave, box):
    """고친 내용을 확인할 파일을 못 읽어도 묻고, 확정·초기화가 실패하면 그대로 나갈 수 있다."""
    from app.qt import card_viewer

    _info, _fd, _files, v = _viewer(qapp, tmp_path)
    v.show()
    _type_name(qapp, v, "lily")
    if box:
        v.view.new = (5, 5, 30, 30)

    def broken(*_a, **_k):
        raise PermissionError("scan.json")

    monkeypatch.setattr(service, "icon_edits_changed", broken)
    monkeypatch.setattr(service, "restore_icon_edits", broken)
    errors, asked, pick = [], [], ["초기화"]
    monkeypatch.setattr(card_viewer, "show_error", lambda *a, **k: errors.append(a[1]))

    def ask(_p, _t, _x, buttons, **k):
        asked.append(k["informative"])
        return [t for t, _r in buttons].index(pick[0])

    monkeypatch.setattr(card_viewer, "ask_choice", ask)
    btn = v.close_btn if leave == "close" else v.nav_btns["next"]
    btn.click()
    assert errors == ["초기화하지 못했습니다"] and v.isVisible() and v.key[1] == 1  # 초기화도 실패: 머문다
    pick[0] = "확정하지 않고 나가기"
    btn.click()
    assert len(asked) == 2 and "파일을 읽지 못해" in asked[0]
    assert (not v.isVisible()) if leave == "close" else v.key[1] == 2
    v.close()


def test_failed_save_offers_a_way_out_next_time(qapp, tmp_path, monkeypatch):
    """읽기는 되는데 확정·초기화가 쓰기 오류로 실패하면, 다시 닫을 때 그대로 나갈 수 있다."""
    from app.qt import card_viewer

    _info, _fd, _files, v = _viewer(qapp, tmp_path)
    v.show()
    _type_name(qapp, v, "lily")

    def broken(*_a, **_k):
        raise PermissionError("scan.json")

    monkeypatch.setattr(service, "restore_icon_edits", broken)
    monkeypatch.setattr(card_viewer, "show_error", lambda *a, **k: None)
    asked = []

    def ask(_p, _t, _x, buttons, **k):
        asked.append([t for t, _r in buttons])
        return 1 if len(asked) == 1 else len(buttons) - 1

    monkeypatch.setattr(card_viewer, "ask_choice", ask)
    v.close_btn.click()
    assert asked == [["확정", "초기화", "취소"]] and v.isVisible()
    v.close_btn.click()
    assert asked[1][-1] == "확정하지 않고 나가기" and not v.isVisible()

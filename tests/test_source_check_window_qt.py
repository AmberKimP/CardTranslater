"""② 원문 확인 목록 창: 카드·영역 트리, 거르기, 아이콘 종류 탭(확정 전), 모두 확정, 뒤에서 다시 읽기."""

from __future__ import annotations

import os
import sys
import types

import pytest

from app import icons, service
from tests.test_icons import _project, _source

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROLE = 256  # Qt.UserRole


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_modal(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.No)


def _files(fd):
    return [{"dir": fd, "key": "카드/cards"}]


def _open(tmp_path, name, pages=2, **kw):
    from app.qt.source_check import SourceCheckDialog

    info, fd = _project(tmp_path, name, pages=pages)
    service.find_icons(info.dir, suggest=False)
    dlg = SourceCheckDialog(info.dir, _files(fd), engine="claude", **kw)
    return info, fd, dlg


def _heads(dlg):
    return [dlg.tree.topLevelItem(i) for i in range(dlg.tree.topLevelItemCount())]


def _group(info, page):
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    return next(o.group for o in scan.occurrences if o.page == page)


def _name_kind(dlg, name="lily"):
    w = dlg.kind_widgets[0]
    w["name"].setText(name)
    w["name"].editingFinished.emit()


def test_tree_lists_cards_in_page_order_and_filters(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "tree", pages=3)
    heads = _heads(dlg)
    assert len(heads) == 3 and "1쪽" in heads[0].text(0)  # 모두 고칠 것: 쪽 순서
    assert heads[0].isExpanded() and heads[0].childCount() == 1
    assert "고칠 것" in heads[0].child(0).text(0) and "AB[[?]]CD" in heads[0].child(0).text(2)
    assert dlg.chips["fix"].text() == "고칠 것 3" and dlg.tabs.tabText(0) == "카드·영역 (3)"
    # 한 쪽만 이름을 정해 확정하면 문제 카드만 보기에서 빠진다
    service.stage_icon_names(info.dir, [{"group": _group(info, 1), "name": "lily"}])
    r = service.confirm_regions(info.dir, [(fd, 1, "본문")])
    assert r["state"] == "confirmed"
    dlg.refresh()
    assert len(_heads(dlg)) == 2 and "2쪽" in _heads(dlg)[0].text(0)
    dlg.mode_all.click()
    heads = _heads(dlg)
    assert len(heads) == 3 and "1쪽" in heads[0].text(0) and "3쪽" in heads[2].text(0)  # 쪽 순서만 (1.30.0)
    assert not heads[0].isExpanded() and "모두 확인됨" in heads[0].text(2)
    dlg.search.setText("lily")
    dlg._rebuild_tree()
    assert len(_heads(dlg)) == 1
    dlg.close()


def test_refresh_keeps_expansion_and_selection(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "keep", pages=2)
    dlg.mode_all.click()
    _heads(dlg)[1].setExpanded(False)
    dlg.tree.setCurrentItem(_heads(dlg)[0].child(0))
    dlg.refresh()
    heads = _heads(dlg)
    assert not heads[1].isExpanded() and heads[0].isExpanded()
    assert dlg.tree.currentItem().data(0, ROLE)[0] == "region"
    dlg.close()


def test_focus_arg_selects_card(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "focus", pages=2)
    assert dlg.focus_on((str(fd), 2))
    cur = dlg.tree.currentItem()
    assert cur.data(0, ROLE)[0] == "card" and "2쪽" in cur.text(0)
    assert dlg.focus_on((str(fd), 2, "본문")) and dlg.tree.currentItem().data(0, ROLE)[0] == "region"
    dlg.close()


def test_kinds_tab_stage_name_makes_regions_pending_and_confirm_all_writes(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "kinds", pages=2)
    assert dlg.tabs.tabText(1) == "아이콘 종류 (1)" and dlg.confirm_btn.text() == "모두 확정 (0)"
    assert not dlg.confirm_btn.isEnabled()  # 확정 전 0이지만 고칠 것이 있어 ③으로 보내지 않는다
    assert dlg.confirm_btn.toolTip() == "고칠 것 2개를 카드 보기에서 먼저 고치세요" and dlg.chips["fix"].text() == "고칠 것 2"
    assert "이름 없음" in dlg.kind_table.item(0, 4).text()
    _name_kind(dlg)
    assert dlg.confirm_btn.text() == "모두 확정 (2)" and dlg.confirm_btn.isEnabled()
    assert dlg.pending_label.text() == "확정 전 2개 영역"
    # 사람이 고른 이름의 확정 전은 문제가 아니다: 문제 있는 카드가 없어 ‘문제 없음’(꺼짐)이 되고 ‘전체’로 바뀐다
    assert not dlg.mode_problem.isEnabled() and dlg.mode_problem.text() == "문제 없음" and dlg.mode_all.isChecked()
    dlg.mode_all.click()
    row = _heads(dlg)[0].child(0)
    assert "확정 전" in row.text(0) and "AB[[lily]]CD" in row.text(2)
    assert _source(fd, 1) == "AB[[?]]CD"  # 확정 전: 원문은 그대로
    dlg.confirm_btn.click()
    assert _source(fd, 1) == "AB[[lily]]CD" and _source(fd, 2) == "AB[[lily]]CD"
    assert dlg.confirm_btn.text() == "닫고 ③ 용어집으로" and dlg.saved
    assert dlg.chips["fix"].text() == "고칠 것 0"
    dlg.close()


def test_show_groups_filters_tree_and_clear(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "grp", pages=2)
    dlg.tabs.setCurrentIndex(1)
    dlg.kind_table.cellWidget(0, 3).findChild(type(dlg.group_clear)).click()
    assert dlg.tabs.currentIndex() == 0 and not dlg.group_label.isHidden() and len(_heads(dlg)) == 2
    dlg.group_clear.click()
    assert dlg.group_label.isHidden()
    dlg.close()


def test_not_icon_checkbox_stages(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "noticon", pages=1)
    dlg.kind_widgets[0]["not_icon"].setChecked(True)
    assert service.icon_kinds(info.dir)[0]["not_icon"] and not dlg.kind_widgets[0]["name"].isEnabled()
    dlg.close()


def _force_reread(info):
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    o = scan.occurrences[0]
    service.set_icon_box(info.dir, o.id, o.box)


def test_confirm_queues_reread_in_background(qapp, tmp_path, monkeypatch):
    from app.qt import source_check

    info, fd, dlg = _open(tmp_path, "reread", pages=1)
    _force_reread(info)
    seen = []

    def fake_reread(cells, engine=None, progress=None, cancel=None, **k):
        seen.append(([(c["page"], c["region"]) for c in cells], engine, len(dlg.reading)))
        return {"state": "done", "done": len(cells), "failed": [], "reason": "", "retry_after": None, "settled": 0}

    monkeypatch.setattr(service, "reread_cells", fake_reread)
    started = []
    monkeypatch.setattr(source_check.worker, "start", lambda job: started.append(job))
    dlg.refresh()
    _name_kind(dlg)
    dlg.confirm_btn.click()
    assert len(started) == 1 and len(dlg.reading) == 1
    assert dlg.chips["reading"].text() == "읽는 중 1" and "읽는 중" in _heads(dlg)[0].child(0).text(0)
    assert dlg.reading_keys() == {(str(fd), 1, "본문")}
    started[0].run()  # 작업 스레드 대신 바로
    assert seen == [([(1, "본문")], "claude", 1)]
    assert not dlg.reading and not dlg._running and dlg.reading_keys() == set()
    dlg.close()


def test_reread_failure_shows_problem_once(qapp, tmp_path, monkeypatch):
    from app.qt import source_check

    info, fd, dlg = _open(tmp_path, "fail", pages=1)
    problems = []
    monkeypatch.setattr(source_check, "show_problem", lambda *a, **k: problems.append((a, k)))
    monkeypatch.setattr(service, "reread_cells", lambda cells, **k: {
        "state": "paused", "done": 0, "failed": [("1쪽 본문", "한도")], "reason": "한도", "retry_after": None})
    monkeypatch.setattr(source_check.worker, "start", lambda job: job.run())
    dlg.enqueue_reread([{"file_dir": fd, "page": 1, "region": "본문"}])
    assert len(problems) == 1 and not dlg.reading and not dlg._running
    dlg.close()


@pytest.mark.parametrize("first, n", [("done", 1), ("paused", 0)])
def test_reread_batches_sound_once_at_the_end(qapp, tmp_path, monkeypatch, first, n):
    """읽는 중에 줄을 더 세우면 묶음이 나뉜다: 소리는 묶음마다가 아니라 모두 잘 끝났을 때 한 번."""
    from app.qt import sound, source_check

    _info, fd, dlg = _open(tmp_path, "chime", pages=2)
    played, jobs, states = [], [], [first, "done"]
    monkeypatch.setattr(service, "DONE_SOUND_MIN_S", 0.0)
    monkeypatch.setattr(sound, "play_done", lambda: played.append(1) or True)
    monkeypatch.setattr(source_check, "show_problem", lambda *a, **k: None)
    monkeypatch.setattr(service, "reread_cells", lambda cells, **k: {
        "state": states.pop(0), "done": 1, "failed": [], "reason": "", "retry_after": None})
    monkeypatch.setattr(source_check.worker, "start", jobs.append)
    dlg.enqueue_reread([{"file_dir": fd, "page": 1, "region": "본문"}])
    dlg.enqueue_reread([{"file_dir": fd, "page": 2, "region": "본문"}])
    assert len(jobs) == 1 and not jobs[0].chime
    jobs[0].run()
    assert len(jobs) == 2 and played == []
    jobs[1].run()
    assert len(played) == n and not dlg._running
    dlg.close()


def test_viewer_stays_on_card_after_its_last_problem_is_solved(qapp, tmp_path, monkeypatch):
    """2B에서 마지막 문제를 풀면 그 카드가 2A 목록(문제만)에서 빠진다: 예전에는 확정을 누르지 않았는데 첫 카드로
    넘어갔다. 사람이 확인하고 ‘확정 → 다음 문제’를 누를 때까지 그대로 보인다."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})
    info, fd, dlg = _open(tmp_path, "stay", pages=3)
    dlg.mode_problem.setChecked(True)
    assert len(dlg.current_rows()) == 3
    v = dlg.open_viewer((str(fd), 2, "본문"))
    v.same_shape.setChecked(False)  # 2쪽 아이콘만 이름을 정한다
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    row.name.setText("lily")
    QTest.keyClick(row.name, Qt.Key.Key_Return)
    QTest.qWait(50)
    assert [c["page"] for c in dlg.current_rows()] == [1, 3]  # 2A 목록에서는 빠진다 (그대로)
    assert v.key == (str(fd), 2, "본문") and "2쪽" in v.windowTitle()
    assert v.edit.toPlainText() == "AB[[lily]]CD" and v.confirm_btn.isEnabled()
    assert [c["page"] for c in v.cards] == [1, 2, 3]  # 쪽 순서 자리에 남는다
    v.refresh()  # 뒤에서 다시 읽기가 끝나 새로 그려도
    assert v.key == (str(fd), 2, "본문")
    v.confirm_btn.click()
    assert v.key == (str(fd), 3, "본문")  # 눌렀을 때만 다음 문제로
    v.close()
    dlg.close()


def test_viewer_keeps_all_regions_of_the_solved_card(qapp, tmp_path):
    """‘문제만’ 목록에서 빠진 카드도 2B에는 모든 영역이 남는다 (찾기로 거른 때는 지금 영역만)."""
    info, fd, dlg = _open(tmp_path, "regs", pages=2)
    v = dlg.open_viewer((str(fd), 2, "본문"))
    card = next(c for c in dlg._cards if c["page"] == 2)
    card["regions"].append({**card["regions"][0], "key": (str(fd), 2, "이름"), "region": "이름"})
    dlg._visible = [c for c in dlg._visible if c["page"] == 1]
    assert [[r["region"] for r in c["regions"]] for c in dlg.viewer_rows()] == [["본문"], ["본문", "이름"]]
    dlg.search.blockSignals(True)
    dlg.search.setText("x")
    assert [[r["region"] for r in c["regions"]] for c in dlg.viewer_rows()] == [["본문"], ["본문"]]
    v.close()
    dlg.close()


def test_viewer_opens_requested_region_even_if_it_left_the_list(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "start", pages=3)
    dlg._visible = [c for c in dlg._visible if c["page"] != 2]  # 먼저 열린 카드 보기를 닫으며 확정해 빠진 카드
    v = dlg.open_viewer((str(fd), 2, "본문"))
    assert v.key == (str(fd), 2, "본문")
    v._select((str(fd), 3, "본문"))
    assert v.key == (str(fd), 3, "본문") and [c["page"] for c in v.cards] == [1, 2, 3]
    v.refresh()
    assert [c["page"] for c in v.cards] == [1, 3]  # 떠난 뒤에는 목록대로
    v.close()
    dlg.close()


def test_viewer_stays_when_search_hides_its_region(qapp, tmp_path):
    info, fd, dlg = _open(tmp_path, "hide", pages=3)
    v = dlg.open_viewer((str(fd), 2, "본문"))
    dlg.search.setText("없는 글")
    dlg._rebuild_tree()
    assert dlg.current_rows() == []
    v.refresh()
    assert v.key == (str(fd), 2, "본문") and [c["page"] for c in v.cards] == [2]
    v.close()
    dlg.close()


def test_viewer_opens_at_region_and_confirmed_signal_queues(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QDialog

    class FakeViewer(QDialog):
        changed = Signal()
        confirmed = Signal(dict)
        made = []

        def __init__(self, project_dir, rows_fn, start, parent=None, engine=None, reading_fn=None, **_kw):
            super().__init__(parent)
            self.args = (rows_fn, start, engine, reading_fn)
            FakeViewer.made.append(self)

    mod = types.ModuleType("app.qt.card_viewer")
    mod.CardViewer = FakeViewer
    monkeypatch.setitem(sys.modules, "app.qt.card_viewer", mod)
    info, fd, dlg = _open(tmp_path, "viewer", pages=2)
    dlg.show()
    queued = []
    monkeypatch.setattr(dlg, "enqueue_reread", lambda cells: queued.append(cells))
    dlg._on_double(_heads(dlg)[1].child(0), 0)
    v = FakeViewer.made[-1]
    assert v.args[1] == (str(fd), 2, "본문") and v.args[2] == "claude"
    assert [c["page"] for c in v.args[0]()] == [1, 2] and v.args[3]() == set()
    dlg._open_card(_heads(dlg)[0].data(0, ROLE)[1])  # 카드 보기 = 카드의 첫 문제 영역
    assert len(FakeViewer.made) == 2 and FakeViewer.made[-1].args[1] == (str(fd), 1, "본문")
    v2 = FakeViewer.made[-1]
    v2.confirmed.emit({"reread": [{"file_dir": fd, "page": 1, "region": "본문"}]})
    assert queued == [[{"file_dir": fd, "page": 1, "region": "본문"}]] and dlg.saved
    v2.changed.emit()
    dlg.close()
    assert not v2.isVisible()


def test_close_while_reading_keeps_going(qapp, tmp_path, monkeypatch):
    from app.qt import source_check

    info, fd, dlg = _open(tmp_path, "close", pages=1)
    started = []
    monkeypatch.setattr(source_check.worker, "start", lambda job: started.append(job))
    monkeypatch.setattr(service, "reread_cells", lambda cells, **k: {
        "state": "done", "done": 1, "failed": [], "reason": "", "retry_after": None})
    dlg.enqueue_reread([{"file_dir": fd, "page": 1, "region": "본문"}])
    dlg.reject()
    started[0].run()  # 닫은 뒤에도 끝까지, 오류 없이
    assert not dlg.reading and dlg._closed


def test_project_selection_is_initial_file_filter(qapp, tmp_path):
    import shutil

    from app import workspace
    from app.qt.source_check import SourceCheckDialog
    from tests.test_icons import _project

    info, fd = _project(tmp_path, "scope", pages=1)
    pdf2 = tmp_path / "src" / "scope" / "cards2.pdf"
    shutil.copy(next((tmp_path / "src" / "scope").glob("cards.pdf")), pdf2)
    workspace.add_files(info, [pdf2], "카드", new_group=False)
    fd2 = next(d for d in workspace.file_dirs(info) if d != fd)
    service.find_icons(info.dir, suggest=False)
    files = [{"dir": fd, "key": "카드/cards"}, {"dir": fd2, "key": "카드/cards2"}]
    one = SourceCheckDialog(info.dir, files, scope=("파일 ‘카드/cards’", [fd]))
    assert one.file_combo.currentData() == str(fd)
    grp = SourceCheckDialog(info.dir, files, scope=("그룹 ‘카드’", [fd, fd2]))
    assert isinstance(grp.file_combo.currentData(), list) and len(grp.file_combo.currentData()) == 2
    allf = SourceCheckDialog(info.dir, files, scope=("전체", None))
    assert allf.file_combo.currentData() is None
    for d in (one, grp, allf):
        d.close()


def test_dictionary_reset_reopens_icon_and_resyncs_scan(qapp, tmp_path, monkeypatch):
    from app import icons, icons_stage
    from app.qt import source_check
    from app.qt.source_check import SourceCheckDialog
    from tests.test_icons import _project, _source

    info, fd = _project(tmp_path, "reset", pages=1)
    service.find_icons(info.dir, suggest=False)
    g = icons.load_scan(info.game_dir / "work" / "icons").occurrences[0].group
    service.stage_icon_names(info.dir, [{"group": g, "name": "lily"}])
    assert service.confirm_regions(info.dir, [(fd, 1, "본문")])["state"] == "confirmed"
    assert _source(fd, 1) == "AB[[lily]]CD"
    dlg = SourceCheckDialog(info.dir, [{"dir": fd, "key": "카드/cards"}])
    monkeypatch.setattr(source_check, "ask_choice", lambda *a, **k: 0)

    def run_now(parent, title, job, on_done, on_failed=None, **_k):
        assert job.kwargs.get("full_if_missing") is False  # 사전 저장에서 게임 전체를 다시 찾지 않는다
        on_done(job.fn(*job.args, **job.kwargs))
    monkeypatch.setattr(source_check.worker, "run_with_dialog", run_now)
    monkeypatch.setattr(dlg.dict_panel, "rows", lambda: [{"name": "lily", "meaning": "", "scale": 1.1,
                                                          "reset": True}])
    assert dlg.save_dictionary()
    assert _source(fd, 1) == "AB[[?]]CD"
    scan = icons.load_scan(info.game_dir / "work" / "icons")
    assert icons_stage.stale_regions(info, scan) == set()
    r = next(r for c in dlg._cards for r in c["regions"] if r["page"] == 1)
    assert r["status"] == "fix"
    dlg.close()


def test_finished_reread_refreshes_open_card_viewer(qapp, tmp_path, monkeypatch):
    """뒤에서 다시 읽기가 끝나면 열린 카드 보기도 새로 그린다 (‘읽는 중’이 풀리고 보통·정밀 읽기 결과가 바뀐다)."""
    from app.qt import source_check

    info, fd, dlg = _open(tmp_path, "vref", pages=1)
    monkeypatch.setattr(service, "reread_cells", lambda cells, **k: {
        "state": "done", "done": len(cells), "failed": [], "reason": "", "retry_after": None, "settled": 0})
    monkeypatch.setattr(source_check.worker, "start", lambda job: job.run())

    class FakeViewer:
        refreshed = 0

        def isVisible(self):
            return True

        def background_done(self, cells):  # 카드 보기가 지금 카드인지·조작 중인지 보고 다시 그린다
            assert [(c["page"], c["region"]) for c in cells] == [(1, "본문")]
            FakeViewer.refreshed += 1

    dlg._viewer = FakeViewer()
    dlg.enqueue_reread([{"file_dir": fd, "page": 1, "region": "본문"}])
    assert FakeViewer.refreshed == 1 and not dlg.reading
    dlg._viewer = None
    dlg.close()


def test_opening_selects_first_problem_card(qapp, tmp_path):
    from app.qt.source_check import SourceCheckDialog

    info, fd, dlg = _open(tmp_path, "first", pages=3)
    service.stage_icon_names(info.dir, [{"group": _group(info, 1), "name": "lily"}])
    assert service.confirm_regions(info.dir, [(fd, 1, "본문")])["state"] == "confirmed"
    dlg.close()
    dlg2 = SourceCheckDialog(info.dir, [{"dir": fd, "key": "카드/cards"}])
    dlg2.mode_all.click()
    dlg2.select_first_problem()
    heads = _heads(dlg2)
    assert "1쪽" in heads[0].text(0)  # 쪽 순서
    assert dlg2.tree.currentItem() is heads[1] and "2쪽" in heads[1].text(0)  # 첫 문제 카드를 고름
    dlg2.close()


def test_opening_picks_problem_mode_only_when_problems_exist(qapp, tmp_path):
    """2A를 열 때: 문제 카드가 있으면 ‘문제 있는 카드만’, 없으면 ‘전체’ (빈 목록으로 열지 않는다)."""
    from app.qt.source_check import SourceCheckDialog

    info, fd, dlg = _open(tmp_path, "startmode", pages=2)
    assert dlg.mode_problem.isChecked() and len(_heads(dlg)) == 2
    dlg.close()
    service.stage_icon_names(info.dir, [{"group": _group(info, p), "name": "lily"} for p in (1, 2)])
    assert service.confirm_regions(info.dir, [(fd, 1, "본문"), (fd, 2, "본문")])["state"] == "confirmed"
    dlg2 = SourceCheckDialog(info.dir, _files(fd))
    assert dlg2.mode_all.isChecked() and len(_heads(dlg2)) == 2
    dlg2.close()


def test_preview_panel_follows_selection_and_opens_card_view(qapp, tmp_path, monkeypatch):
    """오른쪽 미리 보기 (카드 보기 배치의 일부): 고른 영역의 카드 그림·원문, ‘카드 보기 열기’(Enter)는 더블클릭과 같다."""
    info, fd, dlg = _open(tmp_path, "preview", pages=2)
    opened = []
    monkeypatch.setattr(dlg, "open_viewer", lambda key: opened.append(key))
    head = _heads(dlg)[0]
    dlg.tree.setCurrentItem(head.child(0))
    assert "1쪽" in dlg.preview_title.text() and "AB" in dlg.preview_src.toPlainText()
    assert not dlg.preview_map._pm.isNull() and dlg.preview_map._sel
    dlg.preview_open.click()
    assert opened and opened[0][1] == 1
    assert dlg.preview_open.property("ui_code_late")  # 버튼 코드는 맨 뒤에 센다 (예전 번호 그대로)
    dlg.done(0)


def test_no_problem_cards_disables_problem_mode_and_picks_all(qapp, tmp_path):
    """문제 있는 카드가 하나도 없으면 ‘문제 있는 카드만’이 ‘문제 없음’(꺼짐)이 되고 ‘전체’가 눌린다.
    문제가 다시 생기면 원래 글자로 켜진다."""
    info, fd, dlg = _open(tmp_path, "noprob", pages=2)
    assert dlg.mode_problem.isEnabled() and dlg.mode_problem.text() == "문제 있는 카드만" and dlg.mode_problem.isChecked()
    service.stage_icon_names(info.dir, [{"group": _group(info, 1), "name": "lily"},
                                        {"group": _group(info, 2), "name": "lily"}])
    dlg.refresh()
    assert not dlg.mode_problem.isEnabled() and dlg.mode_problem.text() == "문제 없음"
    assert dlg.mode_all.isChecked() and not dlg.mode_problem.isChecked() and len(_heads(dlg)) == 2
    dlg.refresh()  # 다시 불러도 그대로 (되풀이하지 않는다)
    assert dlg.mode_all.isChecked() and not dlg.mode_problem.isEnabled()
    # 문제가 다시 생김: 한 아이콘을 이름 없음으로 되돌린다
    service.stage_icon_names(info.dir, [{"group": _group(info, 1), "name": ""}])
    dlg.refresh()
    assert dlg.mode_problem.isEnabled() and dlg.mode_problem.text() == "문제 있는 카드만"
    assert dlg.mode_all.isChecked()  # 고른 보기는 그대로 둔다
    dlg.close()


def test_card_viewer_icon_panel_layout_keeps_button_codes(qapp, tmp_path):
    """저장·삭제(2B-02·04)가 같은 모양·추가(2B-01·03) 위에, 문장 단추(2B-07)는 조작 줄 오른쪽 끝. 코드 순서는 그대로."""
    from app.qt import ui_codes

    info, fd, dlg = _open(tmp_path, "viewer-layout", pages=1)
    v = dlg.open_viewer((str(fd), 1, "본문"))
    v.resize(1300, 800)
    v.show()
    qapp.processEvents()
    codes = {ui_codes.button_code(b): b for b in (v.same_shape, v.save_btn, v.add_btn, v.del_btn, v.merge_btn,
                                                 v.restore_btn, v.sentence_btn)}
    assert list(codes) == ["2B-01", "2B-02", "2B-03", "2B-04", "2B-05", "2B-06", "2B-07"]

    def y(w):
        return w.mapTo(v, w.rect().topLeft()).y()

    # 1.41: 2x2 대신 한 열 (01~04 차례, 위에서 아래로) — 띠에 아이콘을 2칸씩 보이려고
    assert y(v.same_shape) < y(v.save_btn) < y(v.add_btn) < y(v.del_btn)
    assert y(v.same_shape) < y(v.merge_btn)
    assert v.sentence_btn.mapTo(v, v.sentence_btn.rect().topRight()).x() > v.merge_btn.mapTo(v, v.merge_btn.rect().topRight()).x()
    assert v.sentence_btn.geometry().right() > v.icon_panel.width() * 0.6  # 오른쪽 끝에 붙어 있다
    v.close()
    dlg.close()


def test_source_check_all_done_needs_every_region_confirmed_without_problems(qapp, tmp_path):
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


def test_finish_rest_confirms_pending_only_when_no_problem_left(qapp, tmp_path, monkeypatch):
    """E-2: 카드 보기에서 마지막 문제를 확정한 뒤 고칠 것·볼 것이 없고 확정 전만 남으면 2A가 그것을 모두 확정한다."""
    _info, _fd, dlg = _open(tmp_path, "finish")
    calls = []
    monkeypatch.setattr(dlg, "confirm_all", lambda: calls.append(list(dlg.pending_keys())))
    regions = list(dlg._regions())
    for r in regions:
        r["pending"], r["status"] = False, "ok"
    dlg.reading = set()
    regions[0]["pending"] = True
    regions[1]["status"] = "fix"  # 고칠 것이 남음: 확정하지 않는다
    assert not dlg.finish_rest() and calls == []
    regions[1]["status"] = "ok"
    dlg.finish_rest()
    assert calls == [[regions[0]["key"]]]
    regions[0]["pending"] = False  # 확정 전도 없으면 확정을 부르지 않고 all_done만
    assert dlg.finish_rest() and len(calls) == 1
    dlg._closed = True  # 닫힌 창은 아무것도 하지 않는다
    assert not dlg.finish_rest()
    dlg.close()


def test_finish_rest_shows_problem_when_confirm_fails(qapp, tmp_path, monkeypatch):
    """E-2 자동 확정이 실패하면 (카드 보기가 오류를 삼키므로) 2A가 알리고 닫지 않게 False."""
    from app.qt import source_check

    _info, _fd, dlg = _open(tmp_path, "finishfail")
    for r in dlg._regions():
        r["pending"], r["status"] = True, "ok"
    dlg.reading = set()

    def boom():
        raise OSError("쪽 파일 잠김")
    monkeypatch.setattr(dlg, "confirm_all", boom)
    shown = []
    monkeypatch.setattr(source_check, "show_problem", lambda *a, **k: shown.append(a[1]))
    assert dlg.finish_rest() is False and shown == ["남은 영역을 확정하지 못했습니다"]
    dlg.close()


def test_finish_rest_real_confirm_closes_viewer_condition(qapp, tmp_path):
    """이름을 정한 뒤 finish_rest: 실제 confirm_regions로 확정 전이 0이 된다."""
    _info, _fd, dlg = _open(tmp_path, "finishreal", pages=2)
    _name_kind(dlg)
    assert dlg.pending_keys()
    for r in dlg._regions():  # 고칠 것 표시를 지운 것처럼 (이름을 정해 문제는 풀린 상태)
        r["status"] = "ok"
    dlg.finish_rest()
    assert not dlg.pending_keys()
    dlg.close()


def _fail_if_info(monkeypatch):
    """알림 창(QMessageBox.information)이 뜨면 실패: 알리기만 하는 것은 한 줄 알림으로 보인다."""
    from PySide6.QtWidgets import QMessageBox

    def boom(*a, **k):
        raise AssertionError("알림 창이 떴습니다: " + " | ".join(str(x) for x in a[1:3]))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(boom))


def test_confirm_all_result_is_header_flash_not_popup(qapp, tmp_path, monkeypatch):
    """모두 확정 결과(P0-1): 알림 창 대신 2A 머리의 한 줄 알림."""
    info, fd, dlg = _open(tmp_path, "flash", pages=2)
    _name_kind(dlg)
    _fail_if_info(monkeypatch)
    dlg.confirm_all()
    assert "확정한 영역 2개" in dlg.flash.text() and dlg.saved
    dlg.close()


def test_close_while_reading_notes_on_project_page_not_popup(qapp, tmp_path, monkeypatch):
    """닫을 때 ‘다시 읽는 중’(P0-1): 창 대신 0B 알림 한 줄. 프로젝트 화면 없이 열었으면 조용히 닫는다."""
    from PySide6.QtWidgets import QWidget

    from app.qt import source_check

    page = QWidget()
    page.notice_label = object()
    notes = []
    page.notify = lambda text, button=None, fn=None: notes.append(text)
    info, fd, dlg = _open(tmp_path, "readnote", pages=1, parent=page)
    monkeypatch.setattr(source_check.worker, "start", lambda job: None)
    dlg.enqueue_reread([{"file_dir": fd, "page": 1, "region": "본문"}])
    _fail_if_info(monkeypatch)
    dlg.reject()
    assert len(notes) == 1 and "다시 읽기 1개" in notes[0] and "뒤에서" in notes[0]
    _info2, fd2, dlg2 = _open(tmp_path, "readnote2", pages=1)  # 부모 없음: 알림 줄이 없어도 오류 없이
    dlg2.enqueue_reread([{"file_dir": fd2, "page": 1, "region": "본문"}])
    dlg2.reject()


# ---------------------------------------------------------------- P1-2: 주 단추에 개수 · 0이면 ‘닫고 ③ 용어집으로’
def test_primary_button_shows_count_then_goes_to_glossary(qapp, tmp_path, monkeypatch):
    from app.qt.source_check import GO_GLOSSARY_TEXT

    info, fd, dlg = _open(tmp_path, "primary", pages=2)
    _name_kind(dlg)  # 이름을 정하면 그 모양의 영역이 확정 전이 된다
    n = len(dlg.pending_keys())
    assert n > 0 and dlg.confirm_btn.text() == f"모두 확정 ({n})" and dlg.confirm_btn.isEnabled()
    assert dlg.go_next_requested is False
    monkeypatch.setattr(dlg, "pending_keys", lambda: [])  # 확정 전이 0이 됨
    monkeypatch.setattr(dlg, "_status", lambda r: "ok")  # 고칠 것도 0
    dlg.reading = set()
    dlg._update_chips()
    assert dlg.confirm_btn.text() == GO_GLOSSARY_TEXT == "닫고 ③ 용어집으로" and dlg.confirm_btn.isEnabled()
    dlg.show()
    dlg.confirm_btn.click()
    assert not dlg.isVisible() and dlg.go_next_requested  # 닫기만: ③은 부른 쪽(steps)이 뒷일 뒤에 연다


def _primary_ready(dlg, monkeypatch):
    monkeypatch.setattr(dlg, "pending_keys", lambda: [])
    monkeypatch.setattr(dlg, "_status", lambda r: "ok")
    dlg.reading = set()
    dlg._update_chips()
    assert dlg.confirm_btn.isEnabled()


def test_primary_go_glossary_asks_about_unsaved_dict_edits(qapp, tmp_path, monkeypatch):
    """‘닫고 ③으로’도 일반 닫기처럼 저장 안 한 사전 고침을 묻는다 (거절하면 창을 둔다)."""
    info, fd, dlg = _open(tmp_path, "primary_dict", pages=1)
    _primary_ready(dlg, monkeypatch)
    dlg.show()
    asked = []
    answers = [False, True]
    monkeypatch.setattr(dlg, "_dict_unsaved_ok", lambda: asked.append(1) or answers.pop(0))
    dlg.confirm_btn.click()
    assert asked == [1] and dlg.isVisible() and not dlg.go_next_requested  # 거절: 창·요청 그대로
    dlg.confirm_btn.click()
    assert asked == [1, 1] and not dlg.isVisible() and dlg.go_next_requested


def test_primary_go_glossary_refused_while_card_viewer_has_unsaved_edit(qapp, tmp_path, monkeypatch):
    """열린 카드 보기가 닫기를 거절하면(고친 원문) ‘닫고 ③으로’도 창을 닫지 않는다."""
    info, fd, dlg = _open(tmp_path, "primary_viewer", pages=1)
    _primary_ready(dlg, monkeypatch)
    dlg.show()
    v = dlg.open_viewer((str(fd), 1, "본문"))
    assert v is not None and v.isVisible()
    refuse = [True]
    monkeypatch.setattr(type(v), "closeEvent", lambda self, ev: ev.ignore() if refuse[0] else ev.accept())  # 고친 원문
    dlg.confirm_btn.click()
    assert dlg.isVisible() and v.isVisible() and not dlg.go_next_requested
    refuse[0] = False  # 저장하거나 버림
    dlg.confirm_btn.click()
    assert not dlg.isVisible() and dlg.go_next_requested


def test_primary_button_disabled_while_rereading_with_tooltip(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _open(tmp_path, "primary2", pages=1)
    monkeypatch.setattr(dlg, "pending_keys", lambda: [])
    monkeypatch.setattr(dlg, "_status", lambda r: "ok")
    dlg.reading = {("x", 1, "본문")}
    dlg._update_chips()
    assert dlg.confirm_btn.text() == "닫고 ③ 용어집으로" and not dlg.confirm_btn.isEnabled()
    assert dlg.confirm_btn.toolTip() == "다시 읽기가 끝나면 누를 수 있습니다"
    dlg.reading = set()  # 다시 읽기가 끝남
    dlg._update_chips()
    assert dlg.confirm_btn.isEnabled() and dlg.confirm_btn.toolTip() != "다시 읽기가 끝나면 누를 수 있습니다"
    dlg.close()


# ---------------------------------------------------------------- P2-4: 미리 보기 칸 ‘카드 보기 열기’는 줄의 ‘카드 보기’보다 크다
def test_preview_open_is_bigger_than_row_card_view_buttons_and_enter_opens(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    info, fd, dlg = _open(tmp_path, "bigopen", pages=2)
    dlg.resize(1400, 800)
    dlg.show()
    dlg.activateWindow()
    qapp.processEvents()
    opened = []
    monkeypatch.setattr(dlg, "open_viewer", lambda key: opened.append(key))
    head = _heads(dlg)[0]
    dlg.tree.expandItem(head)
    dlg.tree.setCurrentItem(head.child(0))
    qapp.processEvents()
    row_btns = [b for b in dlg.tree.viewport().findChildren(QPushButton) if b.text() == "카드 보기"]
    assert row_btns
    assert dlg.preview_open.height() > max(b.height() for b in row_btns)
    assert dlg.preview_open.height() >= 1.5 * max(b.height() for b in row_btns)
    dlg.tree.setFocus()
    QTest.keyClick(dlg.tree, Qt.Key.Key_Return)  # 나무에서 Enter: 고른 영역으로 카드 보기
    assert opened and opened[0][1] == 1
    dlg.close()


# ---------------------------------------------------------------- P2-1: 주 단추가 닫기 왼쪽 (Windows 표준)
def test_primary_left_of_close_in_2a(qapp, tmp_path):
    from app.qt import ui_codes

    info, fd, dlg = _open(tmp_path, "order2a", pages=1)
    dlg.resize(1400, 800)
    dlg.show()
    qapp.processEvents()
    p, c = dlg.confirm_btn, dlg.close_btn
    from app.qt.dialogs import PRIMARY_QSS

    assert p.styleSheet() == PRIMARY_QSS  # 주 단추 모양
    py, cy = p.mapTo(dlg, p.rect().center()).y(), c.mapTo(dlg, c.rect().center()).y()
    assert abs(py - cy) <= 3  # 같은 줄
    assert p.mapTo(dlg, p.rect().topRight()).x() <= c.mapTo(dlg, c.rect().topLeft()).x()
    cc, pc = ui_codes.button_code(c), ui_codes.button_code(p)
    assert int(cc[3:]) + 1 == int(pc[3:])  # 코드는 만든 순서 그대로: 닫기 다음이 주 단추 (줄 안 자리만 바뀜)
    dlg.close()


def test_primary_not_glossary_while_fix_needed_remains(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _open(tmp_path, "primary3", pages=2)
    monkeypatch.setattr(dlg, "pending_keys", lambda: [])
    dlg.reading = set()
    dlg._update_chips()
    n = int(dlg.chips["fix"].text().split()[-1])
    assert n > 0 and dlg.confirm_btn.text() == "모두 확정 (0)" and not dlg.confirm_btn.isEnabled()
    assert dlg.confirm_btn.toolTip() == f"고칠 것 {n}개를 카드 보기에서 먼저 고치세요"
    dlg.close()


def test_kind_rows_are_reused_and_follow_their_kind(qapp, tmp_path):
    """종류가 하나 빠지면 줄의 칸은 다시 쓰되 값·그림·단추가 새 종류를 따른다 (저장할 때마다 새로 만들면 화면이 멈춘다)."""
    _info, _fd, dlg = _open(tmp_path, "kinds")

    def kind(g, name, **kw):
        return {"groups": [g], "name": name, "scale": 1.0, "not_icon": False, "uses": 1, "state": "ok", "image": None, **kw}

    dlg._set_kinds([kind("a", "apple", names=["apple", "pear"]), kind("b", "bell", scale=2.0), kind("c", "", not_icon=True)])
    rows = list(dlg.kind_widgets)
    rows[0]["name"].setText("치던 글")  # 줄이 다른 종류가 되면 남지 않는다
    dlg._set_kinds([kind("b", "bell", scale=2.0), kind("c", "", not_icon=True)])
    assert dlg.kind_widgets == rows[:2] and dlg.kind_table.rowCount() == 2
    assert [w["name"].text() for w in rows[:2]] == ["bell", ""] and rows[0]["scale"].value() == 2.0
    assert rows[1]["not_icon"].isChecked() and not rows[1]["name"].isEnabled()
    assert rows[0]["name"].placeholderText() == "영문·숫자·_"
    seen = []
    dlg.show_groups = lambda groups, k: seen.append((groups, k["name"]))
    dlg.kind_table.cellWidget(0, 3).findChild(type(dlg.group_clear)).click()
    assert seen == [({"b"}, "bell")]
    dlg.close()


def test_typing_follows_its_kind_when_rows_shift(qapp, tmp_path):
    """치는 동안 앞 종류가 사라져 줄이 당겨지면 커서와 치던 글도 따라간다 (다른 아이콘의 이름으로 저장되지 않게)."""
    _info, _fd, dlg = _open(tmp_path, "kinds_focus")

    def kind(g):
        return {"groups": [g], "name": g, "scale": 1.0, "not_icon": False, "uses": 1, "state": "ok", "image": None}

    dlg.show()
    dlg.activateWindow()
    dlg.tabs.setCurrentIndex(1)
    dlg._set_kinds([kind("a"), kind("b"), kind("c")])
    qapp.processEvents()
    edited = []
    dlg._edited = lambda i, field: edited.append((i, field))
    dlg.kind_widgets[1]["name"].setFocus()
    assert dlg.kind_widgets[1]["name"].hasFocus()
    dlg.kind_widgets[1]["name"].setText("sw")
    dlg._set_kinds([kind("b"), kind("c")])
    assert dlg.kind_widgets[0]["name"].hasFocus() and dlg.kind_widgets[0]["name"].text() == "sw"
    assert dlg.kind_widgets[1]["name"].text() == "c" and not edited
    dlg.kind_widgets[0]["name"].setText("sword")
    dlg._set_kinds([kind("c")])  # 치던 종류가 없어졌다: 다른 줄로 넘기지 않는다
    assert dlg.kind_widgets[0]["name"].text() == "c" and not dlg.kind_widgets[0]["name"].hasFocus() and not edited
    dlg.close()


def test_enter_still_counts_after_a_refresh_while_typing(qapp, tmp_path):
    _info, _fd, dlg = _open(tmp_path, "kinds_enter")
    k = {"groups": ["a"], "name": "a", "scale": 1.0, "not_icon": False, "uses": 1, "state": "ok", "image": None}
    dlg.show()
    dlg.activateWindow()
    dlg.tabs.setCurrentIndex(1)
    dlg._set_kinds([k])
    qapp.processEvents()
    w = dlg.kind_widgets[0]
    w["name"].setFocus()
    w["name"].setText("sword")
    dlg._set_kinds([dict(k)])  # 뒤에서 다시 읽기가 끝나 표를 맞춘다
    assert w["name"].text() == "sword" and w["name"].property("last") == "a"
    w["name"].clearFocus()
    dlg.close()

"""휴지통 되살리기 (E-1): 지운 프로젝트·게임·그룹·파일·작업 결과를 원래 자리로 (service.list_trash·restore_trash, 0M 창)."""

from __future__ import annotations

import os

import pytest

from app import service, workspace
from tests.test_icons import _project

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _entry(root, kind):
    return next(e for e in service.list_trash(root) if e["kind"] == kind)


def test_deleted_file_is_listed_and_restored_to_its_group(tmp_path):
    info, fd = _project(tmp_path, "f", pages=1)
    workspace.set_status(info, "translated", glossary_version=2)
    service.delete_file(fd)
    assert not fd.exists()
    e = _entry(tmp_path, "file")
    assert e["restorable"] and e["kind_label"] == "파일" and e["original"] == str(fd.resolve()) and "f" in e["title"]
    r = service.restore_trash(e["path"])
    assert fd.exists() and (fd / "extract" / "pages" / "page-001.json").exists()
    assert service.list_trash(tmp_path) == []  # 되살린 항목과 기록이 휴지통에서 빠진다
    assert workspace.load_project_info(info.dir).status == "extracting"  # 카드가 다시 들어옴 (이미 추출 중이면 그대로)
    assert r["kind"] == "file"


def test_restored_file_into_advanced_project_goes_back_to_extracting(tmp_path):
    info, fd = _project(tmp_path, "adv", pages=1)
    pdf = next((fd / "source").glob("*.pdf"))
    service.add_files(info.dir, [pdf], "둘째", new_group=True)
    other = workspace.file_dirs(info)[-1]
    service.delete_file(other)
    workspace.set_status(info, "translated", glossary_version=4)
    r = service.restore_trash(_entry(tmp_path, "file")["path"])
    again = workspace.load_project_info(info.dir)
    assert other.exists() and again.status == "extracting" and "glossary_version" not in again.extra and r["note"]


def test_project_and_game_restore(tmp_path):
    info, _fd = _project(tmp_path, "pg", pages=1)
    gdir = info.game_dir.resolve()
    service.delete_game(info.game, root=tmp_path, with_projects=True)
    assert not info.dir.exists() and not gdir.exists()
    kinds = {e["kind"] for e in service.list_trash(tmp_path)}
    assert kinds == {"project", "game"}
    service.restore_trash(_entry(tmp_path, "game")["path"])
    service.restore_trash(_entry(tmp_path, "project")["path"])
    assert info.dir.exists() and gdir.exists()
    assert [p["name"] for p in service.list_projects(tmp_path)] == ["pg"]


def test_group_needs_its_project_and_name_clash_blocks(tmp_path):
    info, fd = _project(tmp_path, "g", pages=1)
    service.delete_group(info.dir, "카드")
    service.delete_project(info.dir)
    grp = _entry(tmp_path, "group")
    assert not grp["restorable"] and "프로젝트" in grp["why"]
    with pytest.raises(ValueError):
        service.restore_trash(grp["path"])
    service.restore_trash(_entry(tmp_path, "project")["path"])
    assert _entry(tmp_path, "group")["restorable"]
    service.restore_trash(_entry(tmp_path, "group")["path"])
    assert fd.exists()


def test_reset_outputs_restore_but_not_over_new_results(tmp_path):
    info, fd = _project(tmp_path, "rs", pages=1)
    (fd / "cleared").mkdir()
    (fd / "cleared" / "x.pdf").write_bytes(b"old")
    service.reset_files(info.dir, what="output")
    e = _entry(tmp_path, "output")
    assert e["restorable"] and "지운 카드" in e["title"]
    (fd / "cleared").mkdir()  # 그사이 새로 지움: 덮어쓰지 않는다
    e = _entry(tmp_path, "output")
    assert not e["restorable"] and "이미 있습니다" in e["why"]
    (fd / "cleared").rmdir()
    service.restore_trash(e["path"])
    assert (fd / "cleared" / "x.pdf").read_bytes() == b"old"


def test_old_trash_without_record_is_listed_but_not_restorable(tmp_path):
    (tmp_path / ".trash" / "20261101-000000-project-old").mkdir(parents=True)
    [e] = service.list_trash(tmp_path)
    assert not e["restorable"] and "원래 자리를 모릅니다" in e["why"] and e["kind_label"] == "기타"
    with pytest.raises(ValueError):
        service.restore_trash(e["path"])


def test_not_a_trash_entry_is_refused(tmp_path):
    info, fd = _project(tmp_path, "nt", pages=1)
    with pytest.raises(FileNotFoundError):
        service.restore_trash(fd)


# ---------------------------------------------------------------- 0M 창
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_trash_dialog_lists_and_restores(qapp, tmp_path):
    from app.qt.trash_dialog import TrashDialog
    from app.qt.ui_codes import code_of

    info, fd = _project(tmp_path, "dlg", pages=1)
    service.delete_file(fd)
    old = tmp_path / ".trash" / "20200101-000000-old"
    old.mkdir()
    os.utime(old, (1577836800, 1577836800))  # 기록이 없으면 폴더 시각을 지운 때로 본다
    dlg = TrashDialog(tmp_path)
    assert code_of(dlg) == "0M" and dlg.tree.topLevelItemCount() == 2
    first = dlg.tree.topLevelItem(0)  # 최근 것이 위
    assert first.text(1) == "파일" and dlg.restore_btn.isEnabled()
    dlg.tree.setCurrentItem(dlg.tree.topLevelItem(1))
    assert not dlg.restore_btn.isEnabled()  # 원래 자리를 모름
    dlg.tree.setCurrentItem(first)
    dlg.restore_btn.click()
    assert fd.exists() and len(dlg.restored) == 1 and dlg.tree.topLevelItemCount() == 1
    assert "되살렸습니다" in dlg.result_label.text()
    dlg.close()


# ---------------------------------------------------------------- 결과 폴더 바꿔 넣기 잠금 (cleared/ 동시 쓰기, 엔진 쪽)
def test_commit_waits_for_output_lock(tmp_path):
    """다른 스레드가 OUTPUT_LOCK을 잡고 있으면 결과 폴더 바꿔 넣기(_commit)는 놓을 때까지 기다린다."""
    import threading

    from app.service import _erase_compose

    final, tmp = tmp_path / "cleared", tmp_path / ".cleared-tmp"
    final.mkdir()
    (final / "old.pdf").write_bytes(b"old")
    tmp.mkdir()
    (tmp / "new.pdf").write_bytes(b"new")
    held, done = threading.Event(), threading.Event()
    release = threading.Event()

    def holder():
        with workspace.OUTPUT_LOCK:
            held.set()
            release.wait(5)
    t1 = threading.Thread(target=holder)
    t1.start()
    held.wait(5)
    t2 = threading.Thread(target=lambda: (_erase_compose._commit(tmp, final), done.set()))
    t2.start()
    assert not done.wait(0.3) and (final / "old.pdf").exists()  # 잠금을 놓기 전에는 바꾸지 않는다
    release.set()
    t1.join(5)
    t2.join(5)
    assert done.is_set() and (final / "new.pdf").exists() and not (final / "old.pdf").exists()


def test_original_place_is_stored_relative_to_data_folder(tmp_path):
    """데이터 폴더를 옮겨도 지금 데이터 폴더 안으로 되살린다 (원래 자리를 상대 경로로 남김)."""
    import json
    import shutil

    info, fd = _project(tmp_path / "a", "mv", pages=1)
    service.delete_file(fd)
    [rec] = list((tmp_path / "a" / ".trash" / ".info").glob("*.json"))
    assert not json.loads(rec.read_text(encoding="utf-8"))["original"].startswith(str(tmp_path))
    shutil.move(str(tmp_path / "a"), str(tmp_path / "b"))  # 데이터 폴더를 옮김
    e = _entry(tmp_path / "b", "file")
    assert e["restorable"] and e["original"].startswith(str(tmp_path / "b"))
    service.restore_trash(e["path"])
    assert (tmp_path / "b" / fd.relative_to(tmp_path / "a")).exists()


def test_restore_reports_success_even_if_status_fix_fails(tmp_path, monkeypatch):
    from app.service import _extract

    info, fd = _project(tmp_path, "pf", pages=1)
    service.delete_file(fd)

    def boom(_info):
        raise OSError("project.json 잠김")
    monkeypatch.setattr(_extract, "back_to_extracting", boom)
    r = service.restore_trash(_entry(tmp_path, "file")["path"])
    assert fd.exists() and "고치지 못했습니다" in r["note"]


def test_trash_dialog_calls_on_restored_and_blocks_double_restore(qapp, tmp_path):
    from app.qt.trash_dialog import TrashDialog

    info, fd = _project(tmp_path, "cb", pages=1)
    service.delete_file(fd)
    queued, got = [], []
    dlg = TrashDialog(tmp_path, run_idle=queued.append, on_restored=got.append)  # 뒤에서 지우기를 기다리는 중
    dlg.restore_selected()
    assert len(queued) == 1 and not dlg.restore_btn.isEnabled()
    dlg.restore_selected()  # 기다리는 동안 다시 눌러도 한 번만
    assert len(queued) == 1
    queued[0]()
    assert fd.exists() and len(got) == 1 and got[0]["kind"] == "file"
    dlg.close()

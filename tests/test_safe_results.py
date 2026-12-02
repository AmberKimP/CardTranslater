"""결과·추출 파일을 잃지 않게: 결과 폴더 바꿔 넣기, 남은 작업 폴더 정리, 두 번째 확인 중 사람이 고친 칸 지키기."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from app import service
from app.service import _erase_compose as ec


def _dir(p: Path, name: str) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    (p / "out.pdf").write_text(name, encoding="utf-8")
    return p


# ---------------------------------------------------------------- _commit
def test_commit_replaces_result_and_leaves_no_old_folder(tmp_path):
    final, tmp = _dir(tmp_path / "cleared", "옛"), _dir(tmp_path / ".cleared-1", "새")
    ec._commit(tmp, final)
    assert (final / "out.pdf").read_text(encoding="utf-8") == "새" and not tmp.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["cleared"]


def test_commit_keeps_old_result_when_it_is_locked(tmp_path, monkeypatch):
    """결과 PDF를 다른 프로그램이 열고 있어 예전 폴더를 옮길 수 없으면 예전 결과를 그대로 두고 알린다."""
    final, tmp = _dir(tmp_path / "cleared", "옛"), _dir(tmp_path / ".cleared-1", "새")
    real = Path.rename

    def rename(self, target):
        if self == final:
            raise PermissionError(32, "다른 프로세스가 사용 중")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(service.ResultLockedError) as e:
        ec._commit(tmp, final)
    assert "닫고 다시" in str(e.value)
    assert (final / "out.pdf").read_text(encoding="utf-8") == "옛" and not tmp.exists()


def test_commit_restores_old_result_when_new_one_cannot_move_in(tmp_path, monkeypatch):
    final, tmp = _dir(tmp_path / "cleared", "옛"), _dir(tmp_path / ".cleared-1", "새")
    real = Path.rename

    def rename(self, target):
        if self == tmp:
            raise OSError("옮기기 실패")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(OSError):
        ec._commit(tmp, final)
    assert (final / "out.pdf").read_text(encoding="utf-8") == "옛"
    assert not [p for p in tmp_path.iterdir() if "-old-" in p.name]


def test_commit_without_previous_result(tmp_path):
    final, tmp = tmp_path / "translated", _dir(tmp_path / ".translated-1", "새")
    ec._commit(tmp, final)
    assert (final / "out.pdf").exists()


# ---------------------------------------------------------------- 남은 작업 폴더 정리
def _old(p: Path) -> Path:
    t = time.time() - 3600
    for q in [p, *p.rglob("*")]:
        os.utime(q, (t, t))
    return p


def test_cleanup_removes_only_old_unused_work_dirs(tmp_path):
    from tests.test_qt import _project

    info = _project(tmp_path)
    fd = service.scoped_file_dirs(info)[0]
    stale = _old(_dir(fd / ".cleared-20260101-000000", "남음"))
    stale_old = _old(_dir(fd / ".translated-old-20260101-000000-1", "예전"))
    _old(_dir(fd / "translated", "지금 결과"))  # 지금 결과가 있으니 남은 예전 결과는 지워도 된다
    recent = _dir(fd / ".cleared-20991231-000000", "다른 창에서 쓰는 중")
    _final, active = ec._output_dirs(fd, "translated", "compose", False, tmp_path)
    _old(_dir(active, "이 앱에서 쓰는 중"))
    keep = _old(_dir(fd / "cleared", "결과"))
    removed = service.cleanup_work_dirs(info.dir)
    assert sorted(p.name for p in removed) == sorted([stale.name, stale_old.name])
    assert recent.exists() and active.exists() and keep.exists()
    ec._discard(active, fd / "translated")
    assert str(active.resolve()) not in ec._ACTIVE


# ---------------------------------------------------------------- 두 번째 확인 중 사람이 고친 칸
def _page(base: Path, regions: dict) -> Path:
    (base / "pages").mkdir(parents=True, exist_ok=True)
    f = base / "pages" / "page-001.json"
    f.write_text(json.dumps({"page": 1, "model": "claude-sonnet-5-5", "regions": regions}, ensure_ascii=False),
                 encoding="utf-8")
    return f


def _editing_client(f: Path, edit):
    """Claude에 요청하는 동안 사람이 같은 쪽을 고친 것처럼 쪽 파일을 바꾼다."""
    from tests.test_extract import FakeClient

    c = FakeClient()
    create = c.beta.messages.create

    def create_and_edit(**kw):
        rec = json.loads(f.read_text(encoding="utf-8"))
        edit(rec["regions"])
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        return create(**kw)

    c.beta.messages.create = create_and_edit
    c.messages.create = create_and_edit
    return c


def test_recheck_keeps_cell_edited_while_reading(tmp_path):
    from app.extract import extract_dir, run_recheck
    from app.project import load_project
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    f = _page(base, {"이름": {"source": "HELL0", "uncertain": True, "note": ""}})

    def human(regions):
        regions["이름"] = {"source": "사람이 고침", "uncertain": False, "note": "사람"}

    rc = run_recheck(load_project(proj), [1], _editing_client(f, human), base=base, check_model="claude-opus-5-5")
    out = json.loads(f.read_text(encoding="utf-8"))
    assert out["regions"]["이름"]["source"] == "사람이 고침"
    assert rc.skipped_edited == 1 and rc.checked_cells == 0 and out["recheck"]["regions"] == []


def test_recheck_updates_cell_and_keeps_other_cells_edited_while_reading(tmp_path):
    from app.extract import extract_dir, run_recheck
    from app.project import load_project
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    f = _page(base, {"이름": {"source": "HELL0", "uncertain": True, "note": ""},
                     "다른": {"source": "X", "uncertain": False, "note": ""}})

    def human(regions):
        regions["다른"] = {"source": "사람이 고친 다른 칸", "uncertain": False, "note": ""}

    rc = run_recheck(load_project(proj), [1], _editing_client(f, human), base=base, check_model="claude-opus-5-5")
    out = json.loads(f.read_text(encoding="utf-8"))
    assert out["regions"]["다른"]["source"] == "사람이 고친 다른 칸"  # 옛 내용으로 덮어쓰지 않았다
    assert rc.checked_cells == 1 and out["regions"]["이름"]["readings"][1]["source"] == "HELLO"
    assert out["format"] == 1


def test_cleanup_keeps_work_dirs_of_other_live_processes_and_lone_old_results(tmp_path):
    from tests.test_qt import _project

    info = _project(tmp_path)
    fd = service.scoped_file_dirs(info)[0]
    other_live = _old(_dir(fd / f".cleared-20260101-000000-p{os.getppid()}", "다른 창이 쓰는 중"))
    dead = _old(_dir(fd / ".cleared-20260101-000001-p999999999", "끝난 프로세스"))
    lone_old = _old(_dir(fd / ".translated-old-20260101-000000-p1", "되돌리지 못한 예전 결과"))
    removed = {p.name for p in service.cleanup_work_dirs(info.dir)}
    assert dead.name in removed
    assert other_live.exists() and lone_old.exists()  # translated/가 없으니 예전 결과는 이것뿐


def test_work_dir_name_carries_process_id(tmp_path):
    final, run = ec._output_dirs(tmp_path, "cleared", "erase", False, tmp_path)
    assert run.name.endswith(f"-p{os.getpid()}") and run.name.startswith(".cleared-")
    ec._discard(run, final)


def test_recheck_keeps_skipped_uncertain_cell_pending(tmp_path):
    """읽는 동안 고쳐 건너뛴 칸이 아직 확인 필요면 다음 두 번째 확인이 읽도록 recheck_pending에 남긴다."""
    from app.extract import extract_dir, run_recheck
    from app.project import load_project
    from tests.test_service import make_project

    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    f = _page(base, {"이름": {"source": "HELL0", "uncertain": True, "note": ""}})

    def other_tool(regions):  # 사람이 아닌 다른 고침이 칸을 바꿨지만 여전히 확인 필요
        regions["이름"] = {"source": "HELL0", "uncertain": True, "note": "닮은 한자"}

    run_recheck(load_project(proj), [1], _editing_client(f, other_tool), base=base, check_model="claude-opus-5-5")
    out = json.loads(f.read_text(encoding="utf-8"))
    assert out["recheck_pending"] == ["이름"] and out["regions"]["이름"]["note"] == "닮은 한자"

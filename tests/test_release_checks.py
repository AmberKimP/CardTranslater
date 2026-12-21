"""packaging/release.py checks(): 다른 세션이 남긴 끝난 autopilot 상태는 릴리스를 막지 않는다."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

RELEASE = Path(__file__).resolve().parents[1] / "packaging" / "release.py"
_spec = importlib.util.spec_from_file_location("release_script", RELEASE)
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)


def _root(tmp_path: Path, monkeypatch, states: dict[str, str]) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "version.py").write_text('VERSION = "9.9.9"\n', encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text("## 9.9.9 — 2026-12-21\n", encoding="utf-8")
    for name, text in states.items():
        p = tmp_path / ".omc" / "state" / "sessions" / name / "autopilot-state.json"
        p.parent.mkdir(parents=True)
        p.write_text(text, encoding="utf-8")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "git", lambda *a: "")


def test_finished_states_do_not_block(tmp_path, monkeypatch):
    _root(tmp_path, monkeypatch, {"a": json.dumps({"active": False}), "b": json.dumps({"active": False})})
    assert release.checks() == []


def test_active_unreadable_or_unmarked_states_block(tmp_path, monkeypatch):
    _root(tmp_path, monkeypatch, {"done": json.dumps({"active": False}), "live": json.dumps({"active": True}),
                                  "broken": "{", "old": json.dumps({"phase": "qa"})})
    bad = release.checks()
    assert len(bad) == 1 and "autopilot" in bad[0]
    for name in ("live", "broken", "old"):
        assert name in bad[0]
    assert "done" not in bad[0]


def _load_build():
    path = Path(__file__).resolve().parents[1] / "packaging" / "build.py"
    spec = importlib.util.spec_from_file_location("build_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_records_worktree_tree_matching_commit(tmp_path, monkeypatch):
    """build_info의 tree: 커밋하지 않은 수정이 있어도 작업 트리의 트리 해시를 남겨, 나중에 어느 커밋과 같은 코드인지
    `git rev-parse <커밋>^{tree}`로 견줄 수 있다. 진짜 인덱스(스테이징)는 건드리지 않는다."""
    import subprocess

    build = _load_build()

    import os

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # 훅 안에서 돌아도 진짜 저장소를 건드리지 않게
    monkeypatch.setattr(os, "environ", env)  # worktree_tree도 같은 env를 쓴다 (GIT_INDEX_FILE만 더함)

    def git(*a):
        return subprocess.run(["git", "-c", "commit.gpgsign=false", *a], cwd=repo, env=env, capture_output=True,
                              text=True, check=True).stdout.strip()

    repo = tmp_path / "repo"
    repo.mkdir()
    git("init", "-q")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "one")
    work = repo / "build"
    work.mkdir()
    monkeypatch.setattr(build, "ROOT", repo)
    assert build.worktree_tree(work) == git("rev-parse", "HEAD^{tree}")[:12]
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "new.py").write_text("y = 1\n", encoding="utf-8")
    dirty = build.worktree_tree(work)
    assert dirty and dirty != git("rev-parse", "HEAD^{tree}")[:12]
    assert git("diff", "--cached", "--name-only") == ""  # 진짜 인덱스는 그대로
    assert not (work / "build_tree.index").exists()
    git("add", "-A")
    git("commit", "-qm", "two")
    assert dirty == git("rev-parse", "HEAD^{tree}")[:12]  # 그 수정을 커밋하면 같은 트리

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

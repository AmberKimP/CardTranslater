"""scripts/run_tests.py: 바뀐 파일에 맞는 테스트 묶음 고르기."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("run_tests", ROOT / "scripts" / "run_tests.py")
rt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rt)


def test_every_test_file_is_in_a_group():
    """새 테스트 파일이 어느 묶음에도 없으면 일반 수정 때 한 번도 돌지 않는다."""
    grouped = {n for g in rt.GROUPS for n in rt.files_of(g)}
    assert not set(rt.test_files()) - grouped, "scripts/run_tests.py의 GROUPS에 넣으세요"


def test_patterns_and_rules_point_at_something():
    """이름을 바꾼 테스트·없는 묶음을 가리키는 줄이 남지 않게."""
    names = [n[5:-3] for n in rt.test_files()]
    dead = [(g, p) for g, pats in rt.GROUPS.items() for p in pats if not any(rt.fnmatch.fnmatchcase(n, p) for n in names)]
    assert not [d for d in dead if d[1] != "local_read_script"]  # 아직 저장소에 없는 테스트
    assert {g for _p, gs in rt.RULES for g in gs} <= {*rt.GROUPS, rt.ALL}


@pytest.mark.parametrize("path", ["app/workspace.py", "app/새_모듈.py", "app/service/_base.py", "tests/conftest.py", "pytest.ini"])
def test_shared_or_unknown_files_run_everything(path):
    assert rt.selected(["app/josa.py", path]) == ([rt.ALL], rt.test_files())


def test_change_picks_its_groups_and_the_changed_test():
    groups, names = rt.selected(["app/josa.py", "tests/test_align.py"])
    assert groups == ["base", "translate"]
    assert {"test_josa.py", "test_layers.py", "test_align.py"} <= set(names) and "test_qt.py" not in names
    assert names == sorted(names)  # 전체를 돌릴 때와 같은 순서


def test_documents_alone_run_nothing():
    assert rt.selected(["docs/PRD.md", "README.md"]) == ([], [])


def test_split_keeps_order_and_loses_nothing():
    names = rt.test_files()
    for n in (1, 4, 500):
        assert [x for p in rt.split(names, n) for x in p] == names


def test_failure_in_one_part_fails_the_run(monkeypatch, capfd):
    """한 묶음만 실패해도 1로 끝나고 그 묶음의 출력을 보여 준다."""
    class P:
        codes = [0, 3]

        def __init__(self, _cmd, stdout=None, **_k):
            stdout.write(b"last line")

        def wait(self):
            return self.codes.pop(0)

    monkeypatch.setattr(rt.subprocess, "Popen", P)
    monkeypatch.setattr(rt, "split", lambda names, _parts: [[n] for n in names])
    assert rt.run(["test_a.py", "test_b.py"], 2, []) == 1
    assert "[종료 코드 3] last line" in capfd.readouterr().out

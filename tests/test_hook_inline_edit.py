""".claude/hooks/block_inline_edit.py: 셸 속 파이썬으로 .py를 고치는 명령을 막는지 (problems.md 11번 넘게 되풀이)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "block_inline_edit.py"

BLOCK = [
    # 11-13·11-14·11-21 heredoc: 문자열 속 "\n"이 진짜 줄바꿈이 됨
    "cd /e/x && .venv/Scripts/python - <<'EOF'\nfrom pathlib import Path\np = Path('app/qt/main.py')\n"
    "s = p.read_text(encoding='utf-8')\np.write_text(s.replace('a', 'b\\n'), encoding='utf-8')\nEOF",
    "python3 <<EOF\nopen('tests/conftest.py', 'w').write('x = \"\\x00\"')\nEOF",
    # python -c
    "python -c \"import pathlib; pathlib.Path('app/images.py').write_text('x')\"",
    # PowerShell here-string 파이프
    "@'\nimport io\nwith open(r'app\\qt\\dialogs.py', 'a', encoding='utf-8') as f: f.write('\\n')\n'@ | .venv\\Scripts\\python.exe -",
]

ALLOW = [
    # 파일로 만든 스크립트 실행 (권장 방법)
    ".venv/Scripts/python C:/Users/x/scratchpad/patch_main.py",
    # 읽기만 하는 heredoc
    "python - <<'EOF'\nimport app.qt.main as m\nprint(m.__file__)\nEOF",
    # 파이썬 아닌 파일에 쓰기 (.py 이름 없음)
    "python -c \"open('out.txt', 'w').write('ok')\"",
    # 테스트 실행
    ".venv/Scripts/python -m pytest -q tests/test_qt.py",
    # 예외 표시
    "python - <<'EOF'  # inline-edit-ok\nopen('app/x.py', 'w').write('X = 1')\nEOF",
]


def _run(command: str) -> subprocess.CompletedProcess:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, str(HOOK)], input=payload.encode("utf-8"), capture_output=True, timeout=30)


@pytest.mark.parametrize("command", BLOCK)
def test_blocks_inline_python_edit_of_py_files(command):
    r = _run(command)
    assert r.returncode == 2
    assert "Write 도구" in r.stderr.decode("utf-8")


@pytest.mark.parametrize("command", ALLOW)
def test_allows_script_files_reads_and_opt_out(command):
    r = _run(command)
    assert r.returncode == 0, r.stderr.decode("utf-8")


def test_hook_is_registered_for_bash_and_powershell():
    settings = json.loads((HOOK.parents[1] / "settings.json").read_text(encoding="utf-8"))
    pre = settings["hooks"]["PreToolUse"]
    entry = next(e for e in pre if any("block_inline_edit.py" in h["command"] for h in e["hooks"]))
    assert {"Bash", "PowerShell"} <= set(entry["matcher"].split("|"))

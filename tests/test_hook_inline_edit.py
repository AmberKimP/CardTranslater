""".claude/hooks/block_inline_edit.py: 셸 속 파이썬으로 .py를 고치는 명령을 막는지 (problems.md 11번 넘게 되풀이).

경우 목록에는 /code-review(0f5ac88)와 critic 검토에서 찾은 놓침·잘못 막음이 모두 들어 있다."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "block_inline_edit.py"
_spec = importlib.util.spec_from_file_location("block_inline_edit", HOOK)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

BLOCK = {
    # 과거 사고 모양: 파이썬이 받는 heredoc 속 패치 (문자열 속 "\n"이 고칠 파일에 줄바꿈으로)
    "heredoc_patch": "cd /e/x && .venv/Scripts/python - <<'EOF'\nfrom pathlib import Path\np = Path('app/qt/main.py')\n"
                     "s = p.read_text(encoding='utf-8')\np.write_text(s.replace('a', 'b\\n'), encoding='utf-8')\nEOF",
    "heredoc_unquoted": "python3 <<EOF\nopen('tests/conftest.py', 'w').write('x = \"\\x00\"')\nEOF",
    "c_flag": "python -c \"import pathlib; pathlib.Path('app/images.py').write_text('x')\"",
    "py_launcher": "py -3 -c \"open('app/a.py', 'w').write('x')\"",
    "x_option": ".venv/Scripts/python -X utf8 -c \"open('app/a.py', mode='w').write('x')\"",
    "powershell_pipe": "@'\nimport io\nwith open(r'app\\qt\\dialogs.py', 'a', encoding='utf-8') as f: f.write('\\n')\n'@ | .venv\\Scripts\\python.exe -",
    "powershell_c": "python -c @'\nopen('app/a.py', 'w').write('x')\n'@",
    # /code-review 1: 여러 파일 한꺼번에 ('*.py')
    "rglob": "python - <<'EOF'\nfrom pathlib import Path\nfor p in Path('app').rglob('*.py'):\n p.write_text(p.read_text().replace('a','b\\n'))\nEOF",
    # /code-review 2: 파이프 모양
    "pipe_no_dash": "cat <<'EOF' | python\nopen('app/x.py','w').write('x')\nEOF",
    "pipe_u_dash": "cat <<'EOF' | python -u -\nopen('app/x.py','w').write('x')\nEOF",
    "pipe_echo": "echo \"open('app/x.py','w').write('x')\" | python",
    # /code-review 4: 다른 쓰기 방법
    "open_nested": "python - <<'EOF'\nimport pathlib\nwith open(pathlib.Path('app/x.py'), 'w') as f: print(src, file=f)\nEOF",
    "print_file": "python - <<'EOF'\nf = open(target)\nprint(src, file=f)  # app/x.py\nEOF",
    "shutil_copy": "python - <<'EOF'\nimport shutil\nshutil.copy('tmp.txt', 'app/x.py')\nEOF",
    "os_replace": "python - <<'EOF'\nimport os\nos.replace('tmp.txt', 'app/x.py')\nEOF",
    "fileinput": "python - <<'EOF'\nimport fileinput\nfor l in fileinput.input('app/x.py', inplace=True): print(l)\nEOF",
    # critic 4: 셸이 정말 바꾸는 경우
    "cat_unquoted_to_py": "cat > app/x.py <<EOF\nx = '\\\\n $HOME'\nEOF",
    "tee_unquoted_to_py": "tee app/x.py <<EOF\nx = 1\nEOF",
    "c_redirect_to_py": "python -c \"print('x = 1')\" > app/x.py",
    # 자체 점검: 흔한 명령 모양
    "env_prefix": "PYTHONIOENCODING=utf-8 python -c \"open('app/x.py','w').write('x')\"",
    "timeout_prefix": "timeout 60 python - <<'EOF'\nopen('app/x.py','w').write('x')\nEOF",
    "quoted_path_spaces": "\"C:/Program Files/Python312/python.exe\" -c \"open('app/x.py','w').write('x')\"",
    "ps_call_op": "& .venv\\Scripts\\python.exe -c \"open('app/x.py','w').write('x')\"",
    "subshell": "out=$(python -c \"open('app/x.py','w').write('x')\")",
    "dash_heredoc": "python - <<-EOF\n\topen('app/x.py','w').write('x')\n\tEOF",
    "crlf": "python - <<'EOF'\r\nopen('app/x.py','w').write('x')\r\nEOF\r\n",
    # 2차 리뷰: heredoc 뒤 리디렉션, PowerShell, "$(cat <<EOF)", argv 대상, 그 밖
    "heredoc_then_redirect": "cat <<EOF > app/x.py\nx = '\\\\n'\nEOF",
    "heredoc_then_append": "cat <<EOF >> app/x.py\nx = 1\nEOF",
    "ps_doubled_quote": "python -c 'open(''app/a.py'',''w'').write(''x'')'",
    "bash_joined_quote": "python -c 'x='\\''a'\\''; open(\"app/x.py\",\"w\").write(x)'",
    "ps_var_c": "$code = @'\nopen('app/x.py','w').write('x')\n'@\npython -c $code",
    "ps_var_pipe": "$code = @'\nopen('app/x.py','w').write('x')\n'@\n$code | python -",
    "c_cat_heredoc": "python -c \"$(cat <<'EOF'\nopen('app/x.py','w').write('x')\nEOF\n)\"",
    "dash_with_argv": "python - app/qt/main.py <<'EOF'\nimport sys\np=sys.argv[1]\nopen(p,'w').write('x')\nEOF",
    "if_then": "if true; then python -c \"open('app/x.py','w').write('x')\"; fi",
    "brace_group": "{ python -c \"open('app/x.py','w').write('x')\"; }",
    "python312": "python3.12 -c \"open('app/x.py','w').write('x')\"",
    "pythonw": "pythonw -c \"open('app/x.py','w').write('x')\"",
    "combined_flag": "python -Sc \"open('app/x.py','w').write('x')\"",
    "here_string": "python <<< \"open('app/x.py','w').write('x')\"",
    "backslash_delim": "python - <<\\EOF\nopen('app/x.py','w').write('x')\nEOF",
    "redirect_after_2to1": "python -c \"print(1)\" 2>&1 > app/x.py",
    "uv_run": "uv run python -c \"open('app/x.py','w').write('x')\"",
    "shift_not_heredoc": "python -c \"print(1 << n)\"\npython -c \"open('app/x.py','w').write('x')\"",
    # 3차 리뷰
    "heredoc_print_to_py": "python - <<'EOF' > app/x.py\nprint('x = 1')\nEOF",
    "heredoc_print_tee_py": "python - <<'EOF' | tee app/x.py\nprint('x = 1')\nEOF",
    "c_argv_target": "python -c \"import sys; open(sys.argv[1],'w').write('x')\" app/x.py",
    "c_print_tee_py": "python -c \"print('x = 1')\" | tee app/x.py",
    "crlf_pipe": "echo \"open('app/x.py','w').write('x')\" | python\r\n",
    # 4차 리뷰 (/code-review 1.52.1)
    "echo_multiline_pipe": "echo \"\np='app/x.py'\nopen(p,'w').write(s)\" | python",
    "writelines_path_open": "python - <<'EOF'\nfrom pathlib import Path\nPath('app/x.py').open('w').writelines(['x'])\nEOF",
    "json_dump_path_open": "python - <<'EOF'\nimport json\nfrom pathlib import Path\njson.dump(1, Path('app/x.py').open('w'))\nEOF",
    "open_r_plus": "python -c \"f=open('app/x.py','r+'); f.write('x')\"",
    "path_replace_nested": "python -c \"from pathlib import Path; Path('t.txt').replace(Path('app/x.py'))\"",
    "c_no_space": "python -c'open(\"app/x.py\",\"w\").write(1)'",
    "c_no_space_double": "python -c\"open('app/x.py','w').write(1)\"",
    "c_exec_stdin_heredoc": "python -c 'import sys; exec(sys.stdin.read())' <<'EOF'\nopen('app/x.py','w').write(1)\nEOF",
    "dev_stdin_heredoc": "python /dev/stdin <<'EOF'\nopen('app/x.py','w').write(1)\nEOF",
    "c_exec_stdin_pipe": "echo \"open('app/x.py','w').write(1)\" | python -c 'import sys; exec(sys.stdin.read())'",
    "uv_run_with": "uv run --with x python -c \"open('app/x.py','w').write(1)\"",
    "env_u_var": "env -u PYTHONPATH python -c \"open('app/x.py','w').write(1)\"",
}

ALLOW = {
    # 파일로 만든 스크립트 (명령 안에 코드가 없다)
    "script_file": ".venv/Scripts/python C:/Users/x/scratchpad/patch_main.py",
    "stdin_from_file": "python - < C:/Users/x/scratchpad/patch.txt",
    "script_with_stdin_heredoc": "python tools/fix.py <<'EOF'\nopen('app/x.py','w').write('x')\nEOF",
    "pytest": ".venv/Scripts/python -m pytest -q tests/test_qt.py",
    # 읽기만 함
    "read_heredoc": "python - <<'EOF'\nimport app.qt.main as m\nprint(m.__file__)\nEOF",
    "stdout_write": "python -c \"import sys; sys.stdout.write(open('app/x.py').read())\"",
    # .py 대상이 코드 밖에만 있음
    "py_name_outside_code": "python -c \"open('out.txt','w').write('ok')\" && pytest tests/test_x.py",
    "txt_target": "python -c \"open('out.txt', 'w').write('ok')\"",
    # /code-review 3: 파일 이름의 .py를 파이썬으로 잘못 봄
    "cat_quoted_to_py": "cat > app/new_mod.py <<'EOF'\ndef save(f):\n    f.write('x')\nEOF",
    "pytest_c_option": "pytest tests/test_a.py -c pytest.ini && echo done  # f.write(",
    # critic 4: 다른 명령의 메시지·heredoc
    "git_commit_m": "git commit -m \"python -c fix; write_text( in foo.py\"",
    "git_commit_heredoc": "git commit -q -F - <<'EOF'\nBlock python -c that calls write_text( on app/x.py\nEOF",
    "notepad_heredoc": "cat >> .omc/notepads/autopilot/problems.md <<'EOF'\n- python - <<'EOF2' with open('a.py','w') broke\nEOF",
    # str.replace는 쓰기가 아니다 (결과를 파일에 쓰지 않음)
    "str_replace_only": "python -c \"print(open('app/x.py').read().replace('a', 'b'))\"",
    "opt_out": "python - <<'EOF'  # inline-edit-ok\nopen('app/x.py', 'w').write('X = 1')\nEOF",
    "heredoc_to_md": "cat <<EOF > notes.md\nx\nEOF",
    "stdout_buffer": "python -c \"import sys; sys.stdout.buffer.write(open('app/a.py','rb').read())\"",
    # 4차 리뷰: 화면(stderr/stdout)으로 print는 쓰기가 아니다
    "print_to_stderr": "python -c \"import sys; print(open('app/x.py').read(), file=sys.stderr)\"",
    "print_to_stdout": "python - <<'EOF'\nimport sys\nprint(open('app/x.py').read(), file=sys.stdout)\nEOF",
    "stdout_writelines": "python -c \"import sys; sys.stdout.writelines(open('app/x.py'))\"",
    "path_open_read": "python -c \"from pathlib import Path; print(Path('app/x.py').open().read())\"",
    "dev_stdin_from_file": "python /dev/stdin < C:/Users/x/scratchpad/patch.txt",
    "echo_multiline_read": "echo \"\nimport app.x\nprint(app.x.__file__)\" | python",
    "pipe_after_other_cmd": "echo \"open('app/x.py','w')\" > notes.txt; echo hi | python -c 'import sys; print(sys.stdin.read())'",
}


@pytest.mark.parametrize("name", BLOCK)
def test_blocks(name):
    assert hook.blocked(BLOCK[name]), name


@pytest.mark.parametrize("name", ALLOW)
def test_allows(name):
    assert not hook.blocked(ALLOW[name]), name


@pytest.mark.parametrize("command", ["python -c", "python -c \"unterminated", "python - <<EOF", "@'\nno end",
                                     "\x00HS9\x00 | python", "python -c \x00HS0\x00", "| python", "<<", "python -c ''"])
def test_odd_input_never_crashes(command):
    """훅이 죽으면(종료 코드 1) Claude Code는 명령을 그냥 돌린다: 이상한 입력에도 답을 내야 한다."""
    assert hook.blocked(command) in (True, False)


@pytest.mark.parametrize("command", ["&" * 20000, "a=1;" * 10000, 'python -c "' + "open(a, " * 6000 + '"',
                                     "print(a " * 6000, "| " * 20000 + "python", "python - <<'EOF'\n" + "x\n" * 30000 + "EOF",
                                     "x <<A\n" * 30000, "echo a | python | " * 5000, "python" + " -X" * 40 + " z",
                                     'echo "' + "a\n" * 3000 + '" | python | ' * 50, "env" + " -u x" * 3000 + " python",
                                     "echo '" + "x" * 50000 + " | python", "python -c 'exec(sys.stdin)' | " * 3000])
def test_long_odd_commands_finish_fast(command):
    """훅 시간 한도(15초)를 넘기면 명령이 그냥 돈다: 길고 이상한 명령도 빨리 끝나야 한다 (& 2만 개가 47초 걸렸다).
    CPU 시간으로 잰다 (바쁜 기계에서 벽시계로 재면 맞는 훅도 가끔 실패한다)."""
    import time

    t = time.process_time()
    hook.blocked(command)
    assert time.process_time() - t < 2.0


def test_too_long_command_with_python_is_blocked(monkeypatch):
    import io

    long_msg = "git commit -m \"fix foo.py and app/bar.py " + "a" * hook.MAX_LEN + "\""  # .py 이름만 있고 파이썬 실행은 없음
    for command, code in (("python -c \"x\" " + "a" * hook.MAX_LEN, 2), ("echo " + "a" * hook.MAX_LEN, 0),
                          (long_msg, 0), (".venv/Scripts/python.exe x " + "a" * hook.MAX_LEN, 2)):
        payload = json.dumps({"tool_input": {"command": command}}).encode("utf-8")
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8"))
        assert hook.main() == code


def test_slow_check_fails_closed(monkeypatch):
    """다 읽지 못하고 시간 한도를 넘기면, 파이썬이 보일 때 막는다 (앞으로 생길 느린 경우도)."""
    import io
    import time

    monkeypatch.setattr(hook, "TIME_LIMIT", 0.2)
    monkeypatch.setattr(hook, "blocked", lambda _c: time.sleep(2) or False)
    for command, code in (("python -c \"x\"", 2), ("git status", 0)):
        payload = json.dumps({"tool_input": {"command": command}}).encode("utf-8")
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8"))
        assert hook.main() == code, command


def test_crash_fails_closed_when_python_is_in_the_command(monkeypatch, capsys):
    import io

    def boom(_c):
        raise ValueError("시험용 오류")
    monkeypatch.setattr(hook, "blocked", boom)
    for command, code in (("python -c \"x\"", 2), ("git status", 0)):
        payload = json.dumps({"tool_input": {"command": command}}).encode("utf-8")
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8"))
        assert hook.main() == code, command
    # 스레드 안 오류가 ‘시간 초과’가 아니라 그 오류 이름으로 알려진다 (스레드에서 처리 안 된 예외 경고도 없음)
    assert "ValueError: 시험용 오류" in capsys.readouterr().err


def _run(command: str) -> subprocess.CompletedProcess:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, str(HOOK)], input=payload.encode("utf-8"), capture_output=True, timeout=30)


def test_hook_process_exit_codes_and_message():
    r = _run(BLOCK["heredoc_patch"])
    assert r.returncode == 2
    msg = r.stderr.decode("utf-8")
    assert "Edit 도구" in msg and "raw 문자열" in msg  # 첫 대안은 Edit, 스크립트를 파일로 옮기기만은 해결이 아님
    assert _run(ALLOW["git_commit_heredoc"]).returncode == 0
    assert _run("").returncode == 0


def test_hooks_are_registered_with_python_fallback():
    settings = json.loads((HOOK.parents[1] / "settings.json").read_text(encoding="utf-8"))
    pre = settings["hooks"]["PreToolUse"]
    entry = next(e for e in pre if any("block_inline_edit.py" in h["command"] for h in e["hooks"]))
    assert {"Bash", "PowerShell"} <= set(entry["matcher"].split("|"))
    for e in pre + settings["hooks"]["PostToolUse"]:  # .venv가 없는 worktree에서도 꺼지지 않게 (python, py로 대신)
        for h in e["hooks"]:
            c = h["command"]
            assert '[ -x "$py" ] || { py=python; "$py" -c 1' in c and "|| py=py;" in c, c
            assert "exit 1" in c, c  # 돌아가는 python이 없으면 알리고 넘어간다 (조용히 꺼지지 않게)


def _git_bash() -> str | None:
    """Claude Code가 Windows에서 훅에 쓰는 Git Bash. PATH의 bash는 System32의 WSL bash일 수 있다 (PowerShell에서 돌릴 때)."""
    import os
    import shutil

    cands = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")]
    git = shutil.which("git")
    if git:  # git.exe는 Git\cmd, Git\mingw64\bin, Git\ucrt64\bin 등에 있다: 위로 올라가며 Git\bin\bash.exe를 찾는다
        for p in Path(git).resolve().parents:
            cands += [str(p / "bin" / "bash.exe"), str(p / "usr" / "bin" / "bash.exe")]
    if sys.platform != "win32":
        cands.append(shutil.which("bash"))
    for c in cands:
        if c and Path(c).is_file() and not any(x in c.lower() for x in ("system32", "windowsapps")):
            return c
    return None


@pytest.mark.parametrize("venv", [True, False])
def test_hook_command_runs_with_and_without_venv(tmp_path, venv):
    """settings.json의 명령을 셸로 그대로 돌려 본다: .venv가 없는 폴더(worktree)에서도 훅이 돌아 막는다."""
    import os
    import shutil

    bash = _git_bash()
    if not bash:
        pytest.skip("Git Bash 없음")
    settings = json.loads((HOOK.parents[1] / "settings.json").read_text(encoding="utf-8"))
    cmd = next(h["command"] for e in settings["hooks"]["PreToolUse"] for h in e["hooks"]
               if "block_inline_edit.py" in h["command"])
    if venv:  # 이 저장소 그대로 (.venv 있음)
        proj = HOOK.parents[2]
        if not (proj / ".venv" / "Scripts" / "python.exe").exists():
            pytest.skip(".venv 없음")
    else:  # .venv 없는 worktree 흉내
        proj = tmp_path / "wt"
        (proj / ".claude" / "hooks").mkdir(parents=True)
        shutil.copy(HOOK, proj / ".claude" / "hooks" / HOOK.name)
        if not shutil.which("python"):
            pytest.skip("PATH에 python 없음")
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": BLOCK["c_flag"]}})
    r = subprocess.run([bash, "-c", cmd], input=payload.encode("utf-8"), capture_output=True, timeout=60,
                       env={**os.environ, "CLAUDE_PROJECT_DIR": proj.as_posix()})
    assert r.returncode == 2, r.stderr.decode("utf-8", "replace")


def test_hook_command_warns_when_no_python_runs(tmp_path):
    """.venv가 없고 PATH의 python·py가 돌지 않으면(Windows 스토어 대리 python은 9009로 끝난다) 조용히 꺼지지 않고
    종료 코드 1(사용자에게 보이는 비차단 오류)과 이유를 낸다."""
    import os

    bash = _git_bash()
    if not bash:
        pytest.skip("Git Bash 없음")
    fake = tmp_path / "bin"
    fake.mkdir()
    for name in ("python", "py"):
        (fake / name).write_text("#!/bin/sh\nexit 9009\n", encoding="utf-8", newline="\n")
    proj = tmp_path / "wt"
    (proj / ".claude" / "hooks").mkdir(parents=True)
    settings = json.loads((HOOK.parents[1] / "settings.json").read_text(encoding="utf-8"))
    for e in settings["hooks"]["PreToolUse"] + settings["hooks"]["PostToolUse"]:
        for h in e["hooks"]:
            script = "PATH=\"$FAKE_BIN:/usr/bin:/bin\"; " + h["command"]
            r = subprocess.run([bash, "-c", script], input=b"{}", capture_output=True, timeout=60,
                               env={**os.environ, "CLAUDE_PROJECT_DIR": proj.as_posix(),
                                    "FAKE_BIN": subprocess.run([bash, "-c", "cygpath -u \"$0\"", str(fake)],
                                                               capture_output=True, text=True).stdout.strip()})
            err = r.stderr.decode("utf-8", "replace")
            assert r.returncode == 1 and "돌아가는 python 없음" in err, (r.returncode, err)

"""Claude Code PreToolUse 훅: 셸 명령 안에 직접 쓴 파이썬으로 .py 파일을 고치는 것을 실행 전에 막는다.

왜: Bash heredoc(<<)·python -c·PowerShell 파이프로 넘긴 파이썬 편집 스크립트는 셸이 문자열 속 "\\n"을 진짜 줄바꿈으로,
"\\x00"을 NUL로, "\\\\"를 "\\"로 바꾸고 한글·따옴표 맞추기에 실패했다 (problems.md: 11-13 ~ 12-08 사이 11번 이상).
check_python.py(PostToolUse)는 파일이 이미 깨진 뒤에 잡고, 세 따옴표 문자열 속 줄바꿈처럼 문법이 안 깨지는 변형은 못 잡는다.

막는 것: 명령에 '직접 쓴 파이썬'(heredoc, -c, 파이프로 python -)이 있고, 그 코드가 파일에 쓰며(write_text·write_bytes·
open(...,'w'/'a')·.write(), 그리고 .py 파일 이름이 보일 때.
대신 할 것: 고칠 곳이 적으면 Edit 도구, 스크립트가 필요하면 Write 도구로 스크립트 파일(스크래치패드)을 만든 뒤
`python 그파일.py`로 실행한다 (파일로 실행하면 셸이 내용을 건드리지 않는다).
정당한 예외(셸이 바꿀 이스케이프가 없음을 확인한 경우): 명령에 `# inline-edit-ok` 를 넣으면 통과한다.
되풀이되면 /oh-my-claudecode:correct 로 더 높은 단계의 막기를 찾는다.
"""
from __future__ import annotations

import json
import re
import sys

OPT_OUT = "inline-edit-ok"
PY = r"(?:python3?|py)(?:\.exe)?"
INLINE = [
    re.compile(PY + r"\b[^\n|;&]*<<", re.I),                  # python - <<'EOF'
    re.compile(PY + r"\b[^\n|;&]*\s-c\s", re.I),              # python -c "..."
    re.compile(r"\|\s*(?:&\s*)?[\"']?[^\s|]*" + PY + r"[\"']?\s+-(?:\s|$)", re.I | re.M),  # ... | python -
]
WRITES = re.compile(r"write_text\(|write_bytes\(|\.write\(|open\([^)]*[\"'][rwa+bt]*[wa][rwa+bt]*[\"']")
PY_FILE = re.compile(r"[\w./\\-]+\.py\b")


def blocked(command: str) -> bool:
    if OPT_OUT in command:
        return False
    return (any(p.search(command) for p in INLINE)
            and bool(WRITES.search(command)) and bool(PY_FILE.search(command)))


def main() -> int:
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    if not blocked(command):
        return 0
    print("막음: 셸 명령 안에 직접 쓴 파이썬으로 .py 파일을 고치려 합니다. 셸이 문자열 속 \\n·\\x00·\\\\ 를 바꿔 파일을 "
          "깨뜨린 일이 11번 넘게 있었습니다 (.omc/notepads/autopilot/problems.md).\n"
          "- 고칠 곳이 적으면 Edit 도구를 쓰세요.\n"
          "- 스크립트가 필요하면 Write 도구로 스크래치패드에 .py 파일을 만들고 `python 그파일.py`로 실행하세요.\n"
          f"- 셸이 바꿀 이스케이프가 없음을 확인했다면 명령에 `# {OPT_OUT}` 를 넣어 통과시킬 수 있습니다.",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

"""Claude Code PreToolUse 훅: 셸 명령 안에 직접 쓴 파이썬으로 .py 파일을 고치는 것을 실행 전에 막는다.

왜 (problems.md 11-13 ~ 12-08, 11번 넘게): "코드를 쓰는 코드"의 문자열 속 "\\n"·"\\x00"이 고칠 파일에 진짜 줄바꿈·NUL로
들어가 파일이 깨졌다. 원인은 두 가지다.
- 파이썬 자신: 패치 스크립트의 문자열 '\\n'은 파이썬이 줄바꿈으로 읽는다. 따옴표 heredoc(<<'EOF')이든 파일로 만든
  스크립트든 똑같이 깨진다. 그래서 "스크립트를 파일로 만들어 돌려라"는 해결이 아니다.
- 셸: 따옴표 없는 heredoc(<<EOF)과 큰따옴표 -c "..."에서는 셸이 \\\\·$·`를 먼저 바꾼다.
check_python.py(PostToolUse)는 파일이 깨진 뒤에, 그것도 문법이 깨질 때만 잡는다.

막는 것 (명령 안에 직접 쓴 코드만 본다: 파일로 만든 스크립트 실행 `python x.py`·`python - < x.txt`는 막지 않는다):
1. 파이썬에 직접 넘긴 코드(파이썬이 받는 heredoc·<<<, -c (따옴표, "$(cat <<EOF …)", PowerShell here-string·그 변수),
   `| python`)가 파일에 쓰고 그 코드(또는 `python - a.py` 인자) 안에 .py 대상(x.py, '*.py')이 보일 때.
2. 따옴표 없는 heredoc을 .py 파일로 바로 쓸 때 (`cat > a.py <<EOF`, `cat <<EOF > a.py`: 셸이 내용을 바꾼다).
3. 직접 쓴 파이썬의 출력을 .py 파일로 돌릴 때 (`python -c "..." > a.py`).
다른 명령의 heredoc·메시지(git commit 등)에 이 낱말이 있어도 막지 않는다.
훅이 이 명령을 읽다 오류가 나거나 명령이 지나치게 길거나 TIME_LIMIT 안에 못 끝내면, 파이썬이 보일 때 막는다 (훅이 죽거나
시간 초과면 명령이 그냥 돈다). 단 시간 한도 스레드는 정규식 한 번이 오래 걸리는 것은 끊지 못한다 (re는 매칭 중 GIL을 놓지
않는다): 정규식을 고칠 때는 겹치는 반복을 피하고 길이 상한({0,400})을 두며, test_long_odd_commands_finish_fast에 입력을 더한다.

대신 할 것: Edit 도구. 스크립트가 꼭 필요하면 바꿀 앞뒤 글을 따로 텍스트 파일에 두고 읽거나 raw 문자열(r'...')을 쓴다.
정당한 예외(이스케이프가 없음을 확인함): 명령에 `# inline-edit-ok` 를 넣으면 통과한다.
표준 입력을 코드로 돌리는 모양(python -c 'exec(sys.stdin.read())', python /dev/stdin)도 표준 입력 코드로 본다.
알려진 빈틈: sed -i·PowerShell Set-Content, bash -c "python -c …" 안쪽, 파일 스크립트에 넘긴 heredoc, bash 변수에 담은 코드
(code=$(cat <<EOF …) 뒤 python -c "$code"), 실행 파일을 변수로 부르기(& $py -c)는 보지 않는다.
되풀이되면 /oh-my-claudecode:correct 로 더 높은 단계의 막기를 찾는다.
"""
from __future__ import annotations

import bisect
import json
import re
import sys
import threading

OPT_OUT = "inline-edit-ok"
TIME_LIMIT = 10.0  # 훅 시간 한도(15초)보다 먼저: 넘기면 파이썬이 보일 때 막는다 (시간 초과면 명령이 그냥 돈다)
MAX_LEN = 200_000  # 이보다 긴 명령은 읽지 않고, 파이썬이 보이면 막는다 (훅 시간 15초 안에 끝나게)
_NAME = r"(?:python(?:3(?:\.\d+)?|w)?|py)(?:\.exe)?"
# 파이썬 실행 파일: 이름만, 경로 붙음, 띄어쓰기 있는 경로를 따옴표로 감쌈 ("C:/Program Files/…/python.exe")
_PROG = r"(?:\"[^\"\n]*[/\\]" + _NAME + r"\"|'[^'\n]*[/\\]" + _NAME + r"'|[\"']?(?:[\w.:~/\\-]*[/\\])?" + _NAME + r"[\"']?)"
# 앞에 붙는 것: PowerShell &, 셸 예약어(then do else { !), 실행 도구(timeout 60, env, nice, uv run, xargs …), VAR=값
# 실행 도구의 옵션은 값을 받을 수 있다 (uv run --with x, env -u VAR): 값은 -로 시작하지 않는 낱말 하나
_WRAP = (r"(?:&[ \t]*)?(?:(?:then|do|else|\{|!)[ \t]+|(?:timeout|nice|time|command|exec|env|xargs|uv[ \t]+run)"
         r"(?:[ \t]+-[^\s;&|]+(?:[ \t]+(?!-)[^\s;&|]+)?)*(?:[ \t]+\d[^\s;&|]*)?[ \t]+|\w+=[^\s;&|]*[ \t]+)*")
# 명령 자리(줄 처음, ; & | ( ` 뒤)의 파이썬 실행 (foo.py의 'py'나 메시지 속 낱말은 명령 자리가 아니다)
_PY_CMD = re.compile(r"(?m)(?:^|(?<=[;&|(`]))[ \t]*" + _WRAP + r"(" + _PROG + r")(?=[\s;&|)]|$)", re.I)
# 옵션: -u, -X utf8, -3 … (-c·-m으로 끝나는 묶음 -Sc·-um은 빼고)
_OPTS = r"(?:[ \t]+(?:-[XWQ][ \t]+[^\s;&|]+|-(?![XWQ](?:\s|$))(?![A-Za-z]*[cm](?:\s|$|[\"']))[\w-]+))*"  # 두 갈래가 겹치면 지수 시간
_C_FLAG = _OPTS + r"[ \t]+-[A-Za-z]*c(?=\s|[\"'])"  # -c 코드, -c'코드'(띄어쓰기 없이 따옴표)
_HEREDOC = re.compile(r"(?<!<)<<(?!<)-?[ \t]*(\\?)(['\"]?)([A-Za-z_][\w-]*)\2")
_PS_HERE = re.compile(r"@(['\"])\r?\n(.*?)\r?\n\1@", re.S)
_PH = re.compile(r"\x00HS(\d+)\x00")
_STD = r"(?<!stdout)(?<!stderr)(?<!stdout\.buffer)(?<!stderr\.buffer)"  # sys.stdout.write 등은 화면 출력
_WRITES = re.compile(
    r"write_text\(|write_bytes\(|" + _STD + r"\.write(?:lines)?\("
    r"|open\([^\n]{0,400}?,[ \t]*(?:mode[ \t]*=[ \t]*)?[\"'][rbt+]*[wax+]"  # 'r+'도 쓰기
    r"|\.open\([ \t]*(?:mode[ \t]*=[ \t]*)?[\"'][rbt]*[wax+][rbt+]*[\"']"  # Path(...).open('w')
    r"|print\([^\n]{0,400}?\bfile[ \t]*=(?![ \t]*sys\.std(?:out|err)\b)"
    r"|\bshutil\.(?:copy\w*|move)\(|\bos\.(?:replace|rename)\(|\bfileinput\b"
    r"|\.rename\(|\.replace\((?:[^,()\n]|\([^()\n]*\))*\)")  # str.replace(a, b)는 인자가 둘이라 빠진다
_PY_TARGET = re.compile(r"[\w./\\*?-]*\.py\b")
_TO_PY = re.compile(r"(?:>{1,2}|\btee(?:[ \t]+-a)?)[ \t]*[\"']?[^\s\"';&|]*\.py\b")
_SEG = re.compile(r"(?<![>&])[;&|\n]+(?![>&])")  # 명령 나누기 (2>&1·&>는 나누지 않는다)
_PIPELINE = re.compile(r"(?<![>&])(?:;|\n|&&|\|\||&(?![>&]))")  # 파이프(|)는 한 덩어리로 둔다


def _edits_py(code: str) -> bool:
    return bool(_WRITES.search(code)) and bool(_PY_TARGET.search(code))


def _split_heredocs(cmd: str) -> tuple[str, list[tuple[str, int, bool, str]]]:
    """heredoc 본문을 떼어 낸다: (본문 뺀 명령, [(heredoc을 연 줄, 그 줄에서 << 자리, 따옴표 여부, 본문)]).
    끝 표시 줄이 없으면 heredoc이 아니다 (python -c "1 << n" 뒤의 명령을 삼키지 않게)."""
    lines, out, docs, i = cmd.split("\n"), [], [], 0
    where: dict[str, list[int]] = {}  # 줄 글 -> 줄 번호들 (끝 표시 찾기를 매번 끝까지 훑지 않게)
    for j, ln in enumerate(lines):
        where.setdefault(ln.strip(), []).append(j)
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for m in _HEREDOC.finditer(line):
            delim = m.group(3)
            idx = where.get(delim, [])
            k = bisect.bisect_left(idx, i)
            if k == len(idx):
                continue
            end = idx[k]
            docs.append((line, m.start(), bool(m.group(1) or m.group(2)), "\n".join(lines[i:end])))
            i = end + 1
    return "\n".join(out), docs


def _arg(s: str, here: list[str], vars_: dict[str, str]) -> tuple[str, str]:
    """명령줄 인자 하나: (내용, 그 뒤). 따옴표(이어 붙인 'a'\\''b'·PowerShell ''), here-string 자리표, $변수."""
    s = s.lstrip()
    m = _PH.match(s)
    if m and int(m.group(1)) < len(here):  # 명령에 같은 글이 원래 들어 있었으면 자리표가 아니다
        return here[int(m.group(1))], s[m.end():]
    m = re.match(r"\$(\w+)", s)
    if m and m.group(1) in vars_:
        return vars_[m.group(1)], s[m.end():]
    out, i = [], 0
    while i < len(s) and s[i] in "\"'":
        q, i = s[i], i + 1
        while i < len(s):
            if q == '"' and s[i] == "\\":
                out.append(s[i:i + 2])
                i += 2
            elif s[i] == q and q == "'" and s[i + 1:i + 2] == "'":  # PowerShell '' = '
                out.append("'")
                i += 2
            elif s[i] == q:
                i += 1
                break
            else:
                out.append(s[i])
                i += 1
        if s[i:i + 3] == "\\''":  # bash 'a'\''b' 이어 붙이기
            out.append("'")
            i += 2
    if out or i:
        return "".join(out), s[i:]
    m = re.match(r"\S*", s)
    return m.group(0), s[m.end():]


def _inline_stdin(after: str) -> bool:
    """파이썬 실행 뒤 인자가 옵션과 '-'(뒤에 인자 가능)뿐이면 표준 입력의 코드를 돌린다 (스크립트 파일이면 아니다)."""
    m = re.match(_OPTS + r"(?:[ \t]+-(?:[ \t]+[^<;&|\s]+)*)?[ \t\r]*(?:$|[;&|)<\n])", after)
    return bool(m) and not re.match(_OPTS + r"(?:[ \t]+-)?[ \t]*<(?!<)", after)  # python - < file.txt: 파일에서 읽음


def _runs_stdin(after: str, here: list[str], vars_: dict[str, str]) -> bool:
    """표준 입력으로 받은 코드를 돌리는가: python [-], python /dev/stdin, python -c '…sys.stdin…'(exec(sys.stdin.read()))."""
    if _inline_stdin(after):
        return True
    if re.match(_OPTS + r"[ \t]+/dev/stdin(?=[\s;&|)]|$)", after):
        return not re.match(_OPTS + r"[ \t]+/dev/stdin[ \t]*<(?!<)", after)  # /dev/stdin < file.txt: 파일에서 읽음
    c = re.match(_C_FLAG, after)
    return bool(c) and bool(re.search(r"\bstdin\b", _arg(after[c.end():], here, vars_)[0]))


def _last_command(s: str) -> str:
    """s 끝에 있는 명령 하나 (따옴표 안의 줄바꿈·; | &는 나누지 않는다: echo "여러\\n줄" | python)."""
    start = 0
    for m in _CMD_TOKENS.finditer(s):
        if m.lastgroup == "open":  # 따옴표가 안 닫힘 (앞을 잘라 읽었을 때): 예전처럼 줄 단위로
            return _SEG.split(s)[-1]
        if m.lastgroup == "sep":
            start = m.end()
    return s[start:]


_UNSET = object()


def _sep_positions(text: str) -> list[int] | None:
    """따옴표 밖의 명령 구분(; | & 줄바꿈) 자리들. 따옴표가 안 닫히면 None. 명령 전체를 한 번만 훑는다."""
    out = []
    for m in _CMD_TOKENS.finditer(text):
        if m.lastgroup == "open":
            return None
        if m.lastgroup == "sep":
            out.append(m.start())
    return out


_CMD_TOKENS = re.compile(r"\"(?:\\.|[^\"\\])*\"|'[^']*'|(?P<sep>[;|\n]|(?<!>)&(?!>))|(?P<open>[\"'])", re.S)


def _seg_at(line: str, pos: int) -> str:
    """line에서 pos 자리가 들어 있는 파이프라인 (cat <<EOF | python 은 한 덩어리).
    따옴표 안의 ; 는 나누지 않는다 (python -c 'import sys; exec(sys.stdin.read())' <<EOF)."""
    start = 0
    for m in _PIPE_TOKENS.finditer(line):
        if m.lastgroup == "open":  # 따옴표가 안 닫힘: 따옴표를 보지 않고 나눈다
            return _seg_at_plain(line, pos)
        if m.lastgroup != "sep":
            continue
        if m.start() >= pos:
            return line[start:m.start()]
        start = m.end()
    return line[start:]


_PIPE_TOKENS = re.compile(r"\"(?:\\.|[^\"\\])*\"|'[^']*'|(?P<sep>(?<![>&])(?:;|\n|&&|\|\||&(?![>&])))|(?P<open>[\"'])", re.S)


def _seg_at_plain(line: str, pos: int) -> str:
    start = 0
    for m in _PIPELINE.finditer(line):
        if m.start() >= pos:
            return line[start:m.start()]
        start = m.end()
    return line[start:]


def blocked(command: str) -> bool:
    if OPT_OUT in command:
        return False
    here: list[str] = []

    def keep(m):
        here.append(m.group(2))
        return f"\x00HS{len(here) - 1}\x00"
    text, docs = _split_heredocs(_PS_HERE.sub(keep, command))
    vars_ = {m.group(1): here[int(m.group(2))] for m in re.finditer(r"\$(\w+)[ \t]*=[ \t]*\x00HS(\d+)\x00", text)
             if int(m.group(2)) < len(here)}  # PowerShell $code = @'…'@
    for owner, pos, quoted, body in docs:
        seg = _seg_at(owner, pos)
        py = [m for m in _PY_CMD.finditer(seg)
              if _runs_stdin(_HEREDOC.split(seg[m.end():], 1)[0] + " ", here, vars_)]
        if py and _edits_py(body + "\n" + seg):  # python - a.py <<EOF: 대상이 인자에 있을 수 있다
            return True
        if py and _TO_PY.search(_HEREDOC.sub(" ", seg)):
            return True  # python - <<'EOF' > a.py / | tee a.py: print로 만든 코드를 .py로
        if _PY_CMD.search(owner) and re.search(r"-[A-Za-z]*c[ \t]*[\"']?\$\([ \t]*cat[ \t]+<<", owner) and _edits_py(body):
            return True  # python -c "$(cat <<'EOF' … EOF)"
        if not py and not quoted and _TO_PY.search(_HEREDOC.sub(" ", seg)):
            return True  # 따옴표 없는 heredoc을 .py로 (리디렉션이 앞이든 뒤든): 셸이 \\·$·`를 바꾼다
    seps: object = _UNSET  # 따옴표 밖 구분 자리: | python 이 처음 나올 때 한 번만 구한다
    for m in _PY_CMD.finditer(text):
        after = text[m.end():]
        c = re.match(_C_FLAG, after)
        if c:
            code, rest = _arg(after[c.end():], here, vars_)
            rest = rest[:1000]  # 뒤쪽(인자·> a.py·| tee a.py)은 가까이 있다: 일정 길이만 (매번 끝까지 훑으면 n² 시간)
            chunk = _PIPELINE.split(rest, 1)[0]  # 인자·리디렉션·| tee 까지
            if (_WRITES.search(code) and _PY_TARGET.search(code + " " + _SEG.split(rest, 1)[0])) or _TO_PY.search(chunk):
                return True  # 대상이 argv로 올 수도 있다: python -c "open(sys.argv[1],'w')" a.py
            if not re.search(r"\bstdin\b", code):
                continue  # -c 'exec(sys.stdin.read())'는 아래 | python 검사로
        hs = re.match(_OPTS + r"[ \t]*<<<", after)  # python <<< "코드"
        if hs and _edits_py(_arg(after[hs.end():], here, vars_)[0]):
            return True
        lo = max(0, m.start() - 4000)
        before = text[lo:m.start()].rstrip()  # 앞쪽은 일정 길이만 (매번 전부 복사하면 느리다)
        if before.endswith("|") and _runs_stdin(after, here, vars_):  # ... | python
            if seps is _UNSET:
                seps = _sep_positions(text)
            pipe = lo + len(before) - 1
            k = bisect.bisect_left(seps, pipe) if seps is not None else 0
            if seps is not None and k < len(seps) and seps[k] == pipe:
                left = text[(seps[k - 1] + 1 if k else 0):pipe].strip()
            else:  # 따옴표가 안 닫힌 명령 등: 앞 4000자 안에서 찾는다
                left = _last_command(before[:-1]).strip()
            code = _arg(left, here, vars_)[0] if (_PH.fullmatch(left) or re.fullmatch(r"\$\w+", left)) else left
            if _edits_py(code):
                return True
    return False


# 못 읽었을 때 막을지: 파이썬 실행 파일 이름 (앞이 . 이면 foo.py의 확장자라 아니다). 짧고 겹침 없는 정규식이라 긴 명령도 빠르다
_HAS_PY = re.compile(r"(?<![\w.-])" + _NAME + r"(?![\w-])", re.I)


def main() -> int:
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
        command = str(((data if isinstance(data, dict) else {}).get("tool_input") or {}).get("command") or "")
    except (ValueError, UnicodeDecodeError, AttributeError):
        return 0
    try:
        if len(command) > MAX_LEN:
            raise ValueError(f"명령이 {len(command)}자로 너무 깁니다 (한도 {MAX_LEN})")
        box: list = []

        def run() -> None:
            # 스레드 안 예외는 main의 except에 닿지 않고 ‘시간 초과’로 보였다: 받아서 넘긴다
            try:
                box.append(blocked(command))
            except Exception as e:  # noqa: BLE001
                box.append(e)

        th = threading.Thread(target=run, daemon=True)
        th.start()
        th.join(TIME_LIMIT)
        if not box:
            raise TimeoutError(f"{TIME_LIMIT:.0f}초 안에 다 읽지 못함")
        if isinstance(box[0], Exception):
            raise box[0]
        hit = box[0]
    except Exception as e:  # noqa: BLE001 - 훅이 죽으면(종료 코드 1) 명령이 그냥 돈다: 파이썬이 보이면 막는 쪽으로
        if not _HAS_PY.search(command):
            return 0
        print(f"막음: block_inline_edit.py 훅이 이 명령을 읽지 못했습니다 ({type(e).__name__}: {e}). "
              f"Edit 도구를 쓰거나, 안전하다고 확인했으면 명령에 `# {OPT_OUT}` 를 넣으세요. 훅 고치기: "
              "tests/test_hook_inline_edit.py에 이 명령을 넣어 재현.", file=sys.stderr)
        return 2
    if not hit:
        return 0
    print("막음: 셸 명령 안에 직접 쓴 파이썬으로(또는 따옴표 없는 heredoc으로) .py 파일을 고치려 합니다. 패치 코드 문자열 속 "
          "\\n·\\x00을 파이썬이 진짜 줄바꿈·NUL로 바꾸거나 셸이 \\\\·$를 바꿔 파일이 깨진 일이 11번 넘게 있었습니다 "
          "(.omc/notepads/autopilot/problems.md).\n"
          "- Edit 도구를 쓰세요 (고칠 곳이 많아도 Edit를 여러 번).\n"
          "- 스크립트가 꼭 필요하면: 바꿀 앞뒤 글을 따로 텍스트 파일에 두고 읽거나 raw 문자열(r'...')을 쓰세요. 스크립트를 "
          "파일로 옮기기만 해서는 같은 문제가 남습니다.\n"
          f"- 이스케이프가 없음을 확인했다면 명령에 `# {OPT_OUT}` 를 넣어 통과시킬 수 있습니다.",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

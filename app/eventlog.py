"""기계 분석용 이벤트 로그 (JSONL): AI 에이전트·스크립트가 scripts/events.py로 바로 묻는 구조화된 기록.

사람이 읽는 동작 로그(app.applog)와 따로 둔다. 위치: <동작 로그 폴더>/events/
    events_<시작 YYYYMMDD-HHMMSS>_<실행 id>_<조각 번호>.jsonl

- 실행(프로세스)마다 파일이 따로라 앱을 여러 개 띄워도 줄이 섞이지 않는다. 동시 처리의 작업 프로세스는 쓰지 않는다
  (로그를 켜지 않으므로). 주 프로세스가 pool.* 로 남긴다.
- 파일 하나가 PART_BYTES를 넘으면 다음 조각으로 나눈다. 조각의 첫 줄(run.part)에 실행 정보와 아직 끝나지 않은 동작의
  시작 줄을 다시 적고, 끝 줄에는 시작 줄의 내용을 되풀이하므로 조각 하나만으로도 해석할 수 있다.
- 줄마다 바로 OS에 넘긴다 (버퍼 없음): 프로그램이 갑자기 죽어도 직전 이벤트까지 남는다.
- start()를 부르기 전에는 아무것도 쓰지 않는다 (화면은 service.start_logging, 명령줄은 app.cli.run이 켠다).
- 로그를 쓰다 난 오류는 삼킨다. 원래의 반환값·예외·실행 순서는 그대로다.
- 비밀·개인정보는 쓰기 직전에 clean() 한 곳에서 가린다. 지시문·원문·번역문은 넣지 않고 길이·개수만 넣는다.

공통 필드: ts(벽시계, ms), mono(단조 시계, 초: 시간 차이는 이것으로), run(실행 id), ev(이름 ‘무엇.일’)
동작: ‘<이름>.start’와 ‘<이름>.end’가 같은 op id. job = 그 동작이 속한 작업의 op id, parent = 바로 바깥 동작.
끝 줄: ok, outcome(ok | error | stopped(한도·확인 필요 등으로 멈춤) | cancelled(사람이 취소)), dur_ms, 있으면 err(지문 fp).
AI 요청(ai)은 사람용 로그에도 ‘[AI]’ 두 줄(요청·답)을 남긴다: 모든 엔진이 Op를 지나므로 여기 한 곳에서.
작업(job)의 끝 줄에는 메모리(이 프로세스 rss_mb, PC의 빈 메모리 ram_free_mb)가 붙는다.
"""

from __future__ import annotations

import collections
import contextvars
import dataclasses
import functools
import hashlib
import json
import logging
import math
import os
import platform
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from app.progress import Cancelled

PART_BYTES = 5_000_000  # 파일 하나의 크기 한도
KEEP_DAYS = 365  # 몇 달 간격의 버전 비교 (scripts/events.py compare)
KEEP_FILES = 2000
KEEP_BYTES = 100_000_000  # 모두 합쳐서
MAX_STR, MAX_ITEMS, MAX_DEPTH = 400, 60, 6
PROGRESS_EVERY_S = 1.0
LOCK_WAIT_MIN_S = 0.1
NAME_RE = re.compile(r"events_(\d{8}-\d{6})_([0-9a-f]{12})_(\d{3,})\.jsonl")

ai_log = logging.getLogger("cardtranslater.ai")  # 사람용 로그의 [AI] 줄
_rec: "_Recorder | None" = None
_cur: contextvars.ContextVar["Op | None"] = contextvars.ContextVar("cardtranslater_event_op", default=None)
_labels: contextvars.ContextVar[dict] = contextvars.ContextVar("cardtranslater_event_labels", default={})
_state_lock = threading.Lock()


def event_dir() -> Path:
    from app import applog

    return applog.log_dir() / "events"


# ---------------------------------------------------------------- 가리기 (쓰기 직전 한 곳)
HIDDEN = "(가림)"
_NAMES = (r"(?:api[_\-]?key|secret|passw(?:or)?d|passphrase|pwd|authorization|credentials?|cookie|signature|"
          r"auth|token(?!s))")
_SECRET_NAME = re.compile(r"api[_\-]?key|secret|passw|passphrase|pwd|authorization|credential|cookie|signature|token(?!s)"
                          r"|^(?:key|auth|sig)$", re.I)
_SECRETS = [
    (re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{8,}"), HIDDEN),
    (re.compile(r"\b(?:gh[pousr]_|github_pat_|AIza|AKIA|xox[abp]-|xapp-|hf_|glpat-|npm_|[sr]k_(?:live|test)_|ya29\.)"
                r"[A-Za-z0-9_\-.]{8,}"), HIDDEN),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-.]+"), HIDDEN),
    (re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9+/=._\-]{16,}", re.I), r"\1 " + HIDDEN),
    (re.compile(r"((?:authorization|cookie)\\*[\"']?\s*[:=]\s*)[^\r\n]+", re.I), r"\1" + HIDDEN),  # 줄 끝까지
    # 이름=값, "이름": "값", ('이름', b'값'), 한 번 더 감싼 \"이름\": \"값\"
    (re.compile("(" + _NAMES + r"(?:\\*[\"']?\s*[:=]\s*|\\*[\"']\s*,\s*))b?"
                r"(?:\\*\"[^\"]*\"?|\\*'[^']*'?|[^\s\"',;}&]+)", re.I), r"\1" + HIDDEN),
    (re.compile(r"([?&](?:key|sig|code|x-amz-[\w\-]+)=)[^&\s\"']+", re.I), r"\1" + HIDDEN),
    (re.compile(r"://[^\s\"']*@"), "://" + HIDDEN + "@"),  # 주소 속 사용자:암호
    (re.compile(r"[\w.+\-]+(?:@|%40)[\w\-]+(?:\.[\w\-]+)+"), "(이메일)"),
    # 다른 사람·다른 PC의 사용자 폴더 (이 사람의 폴더는 _home_re가 먼저 바꾼다)
    (re.compile(r"(?:[A-Za-z]:)?[\\/]+(?:Users|home|Documents and Settings)[\\/]+(?:[^\\/:*?\"'<>|\r\n]|'(?=\w))+", re.I), "~"),
    (re.compile(r"\b[A-Za-z]--Users-[^\s\-\\/]+", re.I), "~"),  # 경로를 ‘-’로 이은 폴더 이름
]
_FREE_TEXT = {"msg", "reason", "failed_why"}  # 예외·결과의 문구: 바깥에서 온 글이 섞일 수 있다
# 실패한 쪽은 작업 끝에 몰아서 적는다: 그때까지 앞쪽 글이 밀려나지 않게 넉넉히
_outside: collections.deque[str] = collections.deque(maxlen=4000)
OUTSIDE_LINE_MIN = 4  # 여러 줄인 바깥 글은 이 길이부터 줄도 하나씩 가린다 (오류 창은 첫 줄만 보이기도 한다)


def outside_text(text: str) -> str:
    """바깥(모델의 답·서버의 오류 응답)에서 온 글을 알려 둔다: 카드 글이 들어 있을 수 있어, 이 글이 이벤트 로그의
    오류·까닭 문구나 동작 로그의 줄에 끼어 있으면 길이만 남긴다 (화면의 문구는 그대로). 받은 글을 그대로 돌려준다."""
    for t in (text, *(x for x in map(str.strip, text.splitlines()) if len(x) >= OUTSIDE_LINE_MIN)):
        if len(t) >= 2 and t not in _outside:
            _outside.append(t)
    return text


def hide_outside(s: str, log_line: bool = False) -> str:
    """s에 낀 바깥 글을 길이로 바꾼다 (긴 글을 자르기 전에 부를 것: 잘린 글은 못 알아본다).
    log_line: 동작 로그의 줄 전체 — ‘번역’·쪽 번호 같은 우리 글까지 바뀌지 않게 아주 짧은 글은 둔다."""
    for t in sorted((t for t in list(_outside) if t in s), key=len, reverse=True):
        if not log_line or len(t) >= (8 if t.isascii() else OUTSIDE_LINE_MIN):
            s = s.replace(t, f"(바깥 글 {len(t)}자)")
    return s


def _home_re() -> re.Pattern | None:
    """이 사용자의 홈 폴더 (\\ · / · repr의 \\\\ 어느 모양이든)."""
    try:
        parts = [p for p in re.split(r"[\\/]+", str(Path.home())) if p]
    except (RuntimeError, OSError):
        return None
    if len(parts) < 2:  # ‘/’·‘C:\’ 같은 홈이면 모든 경로가 걸린다
        return None
    return re.compile(r"[\\/]*" + r"[\\/]+".join(map(re.escape, parts)) + r"(?![\w\-])", re.I)


class _Cleaner:
    """값을 JSON으로 쓸 수 있게 바꾸면서 비밀·개인정보를 가린다 (중첩된 값과 열쇠까지)."""

    def __init__(self):
        self.home = _home_re()
        self.values = sorted({v for k, v in os.environ.items() if _SECRET_NAME.search(k) and len(v) >= 8},
                             key=len, reverse=True)

    def text(self, s: str) -> str:
        cut = len(s) > MAX_STR * 4  # 아주 긴 글에 정규식을 돌리지 않게
        s = s[:MAX_STR * 4]
        for v in self.values:
            s = s.replace(v, HIDDEN)
        if self.home:
            s = self.home.sub("~", s)
        for rx, to in _SECRETS:
            s = rx.sub(to, s)
        if cut:  # 자른 자리에 걸친 비밀은 반쪽이라 못 알아본다: 끝부분을 버린다
            s = s[:-MAX_STR // 2]
        return s if len(s) <= MAX_STR else s[:MAX_STR] + "…"

    def free(self, v):
        """오류·까닭 문구: 바깥에서 온 글(outside_text)은 길이만."""
        if isinstance(v, (list, tuple)):
            return [self.free(x) for x in v[:MAX_ITEMS]]
        if isinstance(v, str):
            v = hide_outside(v)
        return self(v)

    def __call__(self, v, depth: int = 0):
        if v is None or isinstance(v, (bool, int)):
            return v
        if isinstance(v, float):
            return v if math.isfinite(v) else None
        if isinstance(v, (str, Path)):
            return self.text(str(v))
        if depth >= MAX_DEPTH:
            return "…"
        if isinstance(v, dict):
            out = {self.text(str(k)): HIDDEN if _SECRET_NAME.search(str(k))
                   else self.free(x) if k in _FREE_TEXT else self(x, depth + 1)
                   for k, x in list(v.items())[:MAX_ITEMS]}
            return out if len(v) <= MAX_ITEMS else {**out, "…": f"+{len(v) - MAX_ITEMS}"}
        if isinstance(v, (list, tuple, set, frozenset)):
            out = [self(x, depth + 1) for x in list(v)[:MAX_ITEMS]]
            return out if len(v) <= MAX_ITEMS else [*out, f"…(+{len(v) - MAX_ITEMS})"]  # 잘린 목록을 전부로 보지 않게
        if hasattr(v, "item") and getattr(v, "ndim", None) == 0:  # numpy 숫자
            return self(v.item(), depth)
        return f"<{type(v).__name__}>"  # 모르는 값은 내용 대신 종류만


# ---------------------------------------------------------------- 파일에 쓰기
class _Recorder:
    def __init__(self, directory: Path, kind: str, extra: dict | None):
        self.dir = Path(directory)
        self.run = uuid.uuid4().hex[:12]
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.lock = threading.Lock()
        self.clean = _Cleaner()
        self.t0 = time.perf_counter()
        self.part = 1
        self.size = 0
        self.n_ids = 0
        self.dropped = 0
        self.torn = False  # 앞 줄을 쓰다 말았다 (디스크가 참 등): 다음 줄은 새 줄에서
        self.open: dict[int, dict] = {}  # 끝나지 않은 동작의 시작 줄
        self.seen: set[str] = set()  # 전체 스택을 남긴 지문
        self.info = self.clean({**_environment(), **(extra or {}), "kind": kind})
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self._open_part()
        self.write("run.start", self.info)
        _prune(self.dir, self.run)

    @property
    def path(self) -> Path:
        return self.dir / f"events_{self.stamp}_{self.run}_{self.part:03d}.jsonl"

    def _open_part(self):
        self.size = 0
        return open(self.path, "ab", buffering=0)  # noqa: SIM115 - 줄마다 바로 OS에 넘긴다 (버퍼 없음)

    def new_id(self) -> int:
        with self.lock:
            self.n_ids += 1
            return self.n_ids

    def write(self, ev: str, fields: dict, *, opens: int | None = None, closes: int | None = None) -> None:
        """한 줄을 쓴다. 어떤 오류도 밖으로 내지 않는다."""
        try:
            fields = self.clean(fields)
            with self.lock:
                if self.file is None:
                    return
                if self.size >= PART_BYTES:
                    self._next_part()
                rec = self._line(ev, fields)
                if opens is not None:
                    self.open[opens] = rec
                if closes is not None:
                    self.open.pop(closes, None)
        except Exception:  # noqa: BLE001 - 로그 때문에 프로그램이 달라지지 않게
            self.dropped += 1

    def _line(self, ev: str, fields: dict) -> dict:
        rec = {"ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
               "mono": round(time.perf_counter(), 6), "run": self.run, "ev": ev}
        rec.update((k, v) for k, v in fields.items() if k not in rec)
        data = json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace") + b"\n"
        if self.torn:
            data = b"\n" + data
        try:
            n = self.file.write(data)
        except OSError:
            self.dropped += 1
            self.torn = True
            return rec
        self.torn = n != len(data)
        self.dropped += self.torn
        self.size += n or 0
        return rec

    def _next_part(self) -> None:
        old, self.part = self.file, self.part + 1
        try:
            self.file = self._open_part()
        except OSError:  # 새 조각을 못 열면 지금 파일에 이어 쓴다
            self.part -= 1
            self.size = 0
            return
        old.close()
        self._line("run.part", {**self.info, "part": self.part, "open": list(self.open.values())})
        _prune(self.dir, self.run)

    def close(self, exit_code: int) -> None:
        self.write("run.end", {"exit_code": exit_code, "dur_ms": _ms(time.perf_counter() - self.t0),
                               "dropped": self.dropped})
        with self.lock:
            f, self.file = self.file, None
            if f is not None:
                try:
                    f.close()
                except OSError:
                    pass


def _environment() -> dict:
    from app import applog
    from app.version import VERSION

    build = applog.build_info()
    return {"version": VERSION, "commit": build.get("commit"), "tree": build.get("tree"), "os": platform.platform(),
            "python": sys.version.split()[0], "frozen": bool(getattr(sys, "frozen", False)), "pid": os.getpid(),
            "cpus": os.cpu_count(), **_ram_total()}


def _ram_total() -> dict:
    try:
        import psutil

        return {"ram_mb": round(psutil.virtual_memory().total / 1e6)}
    except Exception:  # noqa: BLE001
        return {}


def ram_free_mb() -> int | None:
    """PC의 빈 메모리 (MB). 모르면 None."""
    try:
        import psutil

        return round(psutil.virtual_memory().available / 1e6)
    except Exception:  # noqa: BLE001
        return None


def memory() -> dict:
    """이 프로세스가 쓰는 메모리와 PC의 빈 메모리 (MB)."""
    try:
        import psutil

        return {"rss_mb": round(psutil.Process().memory_info().rss / 1e6), "ram_free_mb": ram_free_mb()}
    except Exception:  # noqa: BLE001
        return {}


def _prune(d: Path, run: str) -> None:
    """오래된 파일을 지운다 (KEEP_DAYS·KEEP_FILES·KEEP_BYTES). 지금 실행의 파일은 지우지 않는다.
    다른 앱이 쓰는 중인 파일은 Windows가 지우기를 막는다."""
    try:
        files = []
        for f in d.glob("events_*.jsonl"):
            m = NAME_RE.fullmatch(f.name)
            if m and m.group(2) != run:
                st = f.stat()
                files.append((st.st_mtime, st.st_size, f))
        files.sort(key=lambda x: x[0], reverse=True)
        total, oldest = 0, time.time() - KEEP_DAYS * 86400
        for i, (mtime, size, f) in enumerate(files):
            total += size
            if mtime < oldest or i >= KEEP_FILES - 1 or total > KEEP_BYTES:
                try:
                    f.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def recent(d: Path, cutoff: float):
    """cutoff(벽시계, 초)부터의 이벤트만 (파일 이름, 글)로 차례로 낸다 (로그 묶어서 저장).
    더 오래된 줄이라도 최근 줄을 읽는 데 필요한 것은 남긴다: 조각의 첫 줄(실행 정보), cutoff 때 끝나지 않았던 동작의
    시작 줄, 최근 오류의 스택(실행마다 처음 한 번만 적는다)."""
    runs: dict[str, list[Path]] = {}
    for f in sorted(d.glob("events_*.jsonl")):
        m = NAME_RE.fullmatch(f.name)
        if m:
            runs.setdefault(m.group(2), []).append(f)
    for files in runs.values():
        try:
            if max(f.stat().st_mtime for f in files) < cutoff:
                continue
            parts = [(f.name, _parse(f.read_bytes(), cutoff)) for f in files]
        except OSError:  # 다른 앱이 방금 지웠다
            continue
        new = [e for _n, lines in parts for _raw, e, is_new in lines if is_new]
        old_ends = {e.get("op") for _n, lines in parts for _raw, e, is_new in lines
                    if not is_new and e.get("ev", "").endswith(".end")}
        fps = {e["err"].get("fp") for e in new if isinstance(e.get("err"), dict)}
        for name, lines in parts:
            if not any(is_new for _raw, _e, is_new in lines) and not any(
                    _needed(e, old_ends, fps) for _raw, e, _new in lines):
                continue
            kept = [raw for i, (raw, e, is_new) in enumerate(lines) if i == 0 or is_new or _needed(e, old_ends, fps)]
            yield name, b"\n".join(kept).decode("utf-8", "replace") + "\n"


def _parse(data: bytes, cutoff: float) -> list[tuple[bytes, dict, bool]]:
    """(줄, 이벤트, 최근인가). 쓰다 잘린 줄은 바로 앞 줄을 따른다."""
    out, is_new = [], False
    for raw in data.split(b"\n"):
        if not raw.strip():
            continue
        try:
            e = json.loads(raw)
            is_new = datetime.fromisoformat(e["ts"]).timestamp() >= cutoff
        except (ValueError, KeyError, TypeError):
            e = {}
        out.append((raw, e, is_new))
    return out


def _needed(e: dict, old_ends: set, fps: set) -> bool:
    ev = e.get("ev", "")
    return (ev.endswith(".start") and "op" in e and e["op"] not in old_ends) or (
        ev == "error.stack" and (e.get("err") or e).get("fp") in fps)


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


# ---------------------------------------------------------------- 켜기·끄기
def start(kind: str, extra: dict | None = None, directory: Path | None = None) -> Path | None:
    """이벤트 로그를 켠다 (kind: gui | cli). 여러 번 불러도 한 번만. 못 켜면 None (프로그램은 그대로 돈다)."""
    global _rec
    with _state_lock:
        if _rec is None:
            try:
                _rec = _Recorder(directory or event_dir(), kind, extra)
            except Exception:  # noqa: BLE001
                return None
        return _rec.path


def stop(exit_code: int = 0) -> None:
    """정상 종료를 남기고 끈다 (꺼져 있으면 아무 일도 안 함)."""
    global _rec
    with _state_lock:
        rec, _rec = _rec, None
    if rec is not None:
        try:
            rec.close(int(exit_code))
        except Exception:  # noqa: BLE001
            pass


def enabled() -> bool:
    return _rec is not None


# ---------------------------------------------------------------- 오류: 지문과 스택
_CANCELS = (Cancelled, KeyboardInterrupt)


_OURS = ("app/", "tests/", "scripts/")  # 이 저장소의 코드


def _short(filename: str) -> str:
    """앱 파일은 ‘app/…’, 설치한 라이브러리는 ‘패키지/…’, 그 밖은 파일 이름만 (사용자 폴더가 남지 않게)."""
    p = "/" + filename.replace("\\", "/").lstrip("/")
    if "/site-packages/" in p:
        return p.rsplit("/site-packages/", 1)[1]
    for ours in _OURS:
        if "/" + ours in p:
            return ours + p.rsplit("/" + ours, 1)[1]
    return p.rsplit("/", 1)[1]


def _frames(exc: BaseException) -> list[tuple[str, str, int, int]]:
    """(파일, 함수, 줄, 함수 안에서 몇째 줄): 바깥부터. 이 모듈의 줄은 뺀다."""
    out, tb = [], exc.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        name = _short(code.co_filename)
        if name != "app/eventlog.py":
            line = tb.tb_lineno or code.co_firstlineno
            out.append((name, code.co_name, line, line - code.co_firstlineno))
        tb = tb.tb_next
    return out


def _chain(exc: BaseException) -> list[BaseException]:
    """[exc, 그 원인, …]. 일부러 바꿔 던진 것(raise … from e, from None)만 따라간다: except 안에서 난 새 오류는
    앞의 오류와 다른 문제다. 라이브러리가 던진 것에서 멈춘다 (그 안에서 바꿔 던진 것은 내부 사정이다).
    작업 프로세스에서 온 예외는 origin이 이미 붙어 있다."""
    out = [exc]
    while len(out) < 10 and not hasattr(out[-1], "_ct_origin"):
        e = out[-1]
        nxt = e.__cause__ or (e.__context__ if e.__suppress_context__ else None)
        if nxt is None or any(nxt is x for x in out) or type(nxt).__name__ == "_RemoteTraceback":
            break
        frames = _frames(e)
        if frames and not frames[-1][0].startswith(_OURS):
            break
        out.append(nxt)
    return out


def _origin(exc: BaseException) -> dict:
    """처음 난 곳: {"cause", "at", "fp", "stack"}. 같은 오류는 위로 전파되거나 감싸여도 같은 값이다."""
    chain = _chain(exc)
    root = chain[-1]
    known = getattr(root, "_ct_origin", None)
    if known:
        return known
    frames = _frames(root)
    at = next((f for f in reversed(frames) if f[0].startswith(_OURS)), frames[-1] if frames else ("?", "?", 0, 0))
    # 상태 번호가 다르면 다른 원인 (같은 줄에서 난 404와 503)
    code = next((c for c in (getattr(root, n, None) for n in ("status_code", "code", "errno")) if isinstance(c, int)), "")
    kind = type(root).__name__
    # 줄 번호 대신 함수 안의 자리를 쓴다: 앞쪽 코드가 바뀌어도 지문이 그대로
    fp = hashlib.sha256(f"{kind}|{code}|{at[0]}|{at[1]}|{at[3]}".encode()).hexdigest()[:10]
    stack = []
    for e in reversed(chain):  # 처음 난 오류부터
        stack.append(f"# {type(e).__name__}")
        stack += [f"{f}:{line} {fn}" for f, fn, line, _ in _frames(e)]
    return {"cause": kind, "at": f"{at[0]}:{at[2]} {at[1]}", "fp": fp, "stack": stack[-MAX_ITEMS:]}


def tag_origin(exc: BaseException) -> None:
    """작업 프로세스 안: 처음 난 곳을 예외에 붙여 보낸다 (프로세스를 건너면 스택이 사라진다)."""
    try:
        if not isinstance(exc, _CANCELS):
            exc._ct_origin = _origin(exc)
    except Exception:  # noqa: BLE001
        pass


def _message(exc: BaseException) -> str:
    if isinstance(exc, subprocess.TimeoutExpired):  # 글에 명령줄 전체(지시문)가 들어 있다
        return f"timed out after {exc.timeout} seconds"
    try:
        return str(exc)
    except Exception:  # noqa: BLE001 - 글을 만들지 못하는 예외
        return "?"


def out_of_credit(exc: BaseException) -> bool:
    """API 크레딧·지출 한도 부족. 402나 billing_error면 그것이고, 400·403은 번호만으로는 요청이 잘못된 것과 가를 수 없어
    글을 본다."""
    code = getattr(exc, "status_code", None)
    if code == 402 or getattr(exc, "type", None) == "billing_error":
        return True
    if code not in (400, 403):
        return False
    msg = str(getattr(exc, "message", None) or _message(exc)).lower()
    return any(w in msg for w in ("credit", "billing", "balance", "spend limit", "usage limit"))


def _is_stop(exc: BaseException) -> bool:
    """고장이 아니라 사용 한도·과부하·크레딧 부족으로 멈춘 것 (app.extract.Paused, API의 429·529)."""
    return (bool(getattr(exc, "expected_stop", False)) or getattr(exc, "status_code", None) in (429, 529)
            or out_of_credit(exc))


def _error(rec: _Recorder, exc: BaseException, op: "Op | None") -> dict:
    """끝 줄에 넣을 오류. 이 지문을 이 실행에서 처음 보면 전체 스택(error.stack)도 남긴다."""
    root = _chain(exc)[-1]
    known = getattr(root, "_ct_seen", None)
    if known and known[0] == rec.run:
        origin, eid = known[1], known[2]
    else:
        origin, eid = _origin(exc), rec.new_id()
        try:  # 전파되는 같은 오류를 한 번으로 센다
            root._ct_seen = (rec.run, origin, eid, op is not None and op.hide)
        except Exception:  # noqa: BLE001
            pass
    hide = (op is not None and op.hide) or bool(known and known[3])  # 숨긴 작업에서 난 오류는 밖에서 다시 봐도 숨긴다
    err = {"id": eid, "fp": origin["fp"], "type": type(exc).__name__, "cause": origin["cause"], "at": origin["at"],
           "msg": HIDDEN if hide else _message(exc)}
    retry = getattr(exc, "retry_after_s", None)
    if retry:
        err["retry_after_s"] = retry
    with rec.lock:
        first = origin["fp"] not in rec.seen
        rec.seen.add(origin["fp"])
    if first:
        rec.write("error.stack", {**_ids(op), **err, "stack": origin["stack"]})
    return err


# ---------------------------------------------------------------- 동작 (시작·끝)
OK_STATES = {"done", "confirmed", "review_ready", "icons_review", "skipped"}
STOP_STATES = {"paused", "blocked", "waiting_batch", "needs_confirmation"}


def _ids(op: "Op | None") -> dict:
    if op is None or op.id is None:
        return {}
    return {"job": op.job, "in_op": op.id} if op.job else {"in_op": op.id}


class Op:
    """with로 쓰는 동작 하나. 로그가 꺼져 있으면 아무 일도 하지 않는다. 예외는 그대로 지나간다."""

    def __init__(self, ev: str, fields: dict, *, is_job: bool = False, hide: bool = False):
        self.ev, self.fields, self.is_job, self.hide = ev, fields, is_job, hide
        self.id: int | None = None
        self.job: int | None = None
        self.extra: dict = {}
        self.outcome = "ok"
        self.last_progress = (None, 0.0)
        self._rec: _Recorder | None = None
        self._tok = None

    def __enter__(self) -> "Op":
        rec = _rec
        if rec is None:
            return self
        try:
            outer = _cur.get()
            if outer is not None and outer._rec is not rec:
                outer = None
            op_id = rec.new_id()
            ids = {"op": op_id}
            self.job = op_id if self.is_job else (outer.job if outer else None)
            if self.job:
                ids["job"] = self.job
            if outer:
                ids["parent"] = outer.id
                self.hide = self.hide or outer.hide
            self.fields = {**ids, **(_labels.get() if self.ev == "ai" else {}), **self.fields}
            if "model" in self.fields:
                self.fields["model"] = model_label(self.fields["model"])
            self.id, self._rec = op_id, rec
            self.t0 = time.perf_counter()
            rec.write(f"{self.ev}.start", self.fields, opens=op_id)
            self._tok = _cur.set(self)
        except Exception:  # noqa: BLE001
            self._rec = None
        if self._rec is not None and self.ev == "ai":
            _ai_line(self)
        return self

    def __exit__(self, et, exc, tb) -> bool:
        rec = self._rec
        if rec is None:
            return False
        try:
            dur = time.perf_counter() - self.t0
            if self._tok is not None:
                _cur.reset(self._tok)
            end = {**(memory() if self.is_job else {}), **self.extra}
            if isinstance(exc, _CANCELS):
                self.outcome = "cancelled"
            elif isinstance(exc, SystemExit) and not exc.code:
                self.outcome = "ok"
            elif exc is not None:
                self.outcome = "stopped" if _is_stop(exc) else "error"
                try:
                    end["err"] = _error(rec, exc, self)
                except Exception:  # noqa: BLE001 - 오류를 풀지 못해도 끝 줄은 남긴다
                    end["err"] = {"id": self.id, "fp": "?", "type": type(exc).__name__, "cause": "?", "at": "?", "msg": ""}
            rec.write(f"{self.ev}.end", {**self.fields, "ok": self.outcome == "ok", "outcome": self.outcome,
                                         "dur_ms": _ms(dur), **end}, closes=self.id)
            if self.ev == "ai":
                _ai_line(self, dur, end)
        except Exception:  # noqa: BLE001
            rec.dropped += 1
        return False

    def add(self, **fields) -> None:
        """끝 줄에 넣을 결과 요약."""
        self.extra.update((k, v) for k, v in fields.items() if v is not None)

    def result(self, res) -> None:
        """돌려준 값에서 성공 여부(state·ok)와 요약(숫자와 개수)을 뽑는다."""
        if self._rec is None:
            return
        try:
            self.add(**summary(res, self.hide))
            state = self.extra.get("state")
            if state in STOP_STATES:
                self.outcome = "stopped"
            elif state == "cancelled":
                self.outcome = "cancelled"
            elif state == "failed":
                self.outcome = "error"
        except Exception:  # noqa: BLE001
            pass


def model_label(name):
    """로그에 적을 모델 이름: 파일 경로를 이름으로 쓰는 로컬 서버면 마지막 이름만 (org/model은 그대로)."""
    if isinstance(name, str) and ("\\" in name or name.startswith(("/", "~")) or re.match(r"[A-Za-z]:|file:", name)):
        return re.split(r"[\\/]", name.rstrip("\\/"))[-1]
    return name


def ai_late(**fields) -> None:
    """취소하거나 시간이 다 되어 버린 뒤에 온 답: 쓰지 않지만 토큰·비용은 들었다 (ai.late, [AI] 한 줄).
    다른 스레드에서 부르므로 bind로 그 요청에 이어 둔다."""
    emit("ai.late", **fields)
    cur = _cur.get()
    if _rec is not None:
        ai_log.info("[AI] #%s 버린 뒤에 온 답: 토큰 입력 %s 출력 %s | $%.4f", cur.id if cur else "?",
                    fields.get("tokens_in") or 0, fields.get("tokens_out") or 0, fields.get("cost_usd") or 0)


_OUTCOME_KO = {"ok": "성공", "error": "오류", "stopped": "멈춤", "cancelled": "취소"}


def _ai_line(op: Op, dur: float | None = None, end: dict | None = None) -> None:
    """사람용 로그의 [AI] 한 줄: dur이 없으면 요청, 있으면 답. 길이·개수·시간만 적는다 (지시문·원문·답의 글은 넣지 않는다)."""
    try:
        f = op.fields
        if dur is None:
            bits = [" ".join(str(f[k]) for k in ("purpose", "call") if f.get(k)) or "(용도 모름)", f"{f.get('engine')}/{f.get('model')}"]
            bits += [s.format(f[k]) for k, s in (("page", "{}쪽"), ("cards", "카드 {}장"), ("cells", "{}칸"), ("images", "그림 {}장"),
                                                 ("in_chars", "입력 {}자")) if f.get(k)]
            ai_log.info("[AI] #%s 요청: %s", op.id, " ".join(bits))
            return
        e = end or {}
        bits = [f"{_OUTCOME_KO.get(op.outcome, op.outcome)} {dur:.1f}초"]
        if e.get("tokens_in") is not None or e.get("tokens_out") is not None:
            sent = sum(e.get(k) or 0 for k in ("tokens_in", "tokens_cache_write", "tokens_cache_read"))
            think = f" (생각 {e['tokens_think']})" if e.get("tokens_think") else ""
            bits.append(f"토큰 입력 {sent} 출력 {e.get('tokens_out') or 0}{think}")
        bits += [s.format(e[k]) for k, s in (("cards", "카드 {}장"), ("answered", "답 온 카드 {}장"), ("failed", "못 읽은 카드 {}장"),
                                             ("out_chars", "답 {}자"), ("stop_reason", "끝 {}"), ("cost_usd", "${:.4f}"),
                                             ("model_used", "대신 답한 모델 {}"), ("retries", "다시 보냄 {}번"),
                                             ("key_switches", "키 바꿈 {}번"), ("retry_wait_s", "쉼 {}초")) if e.get(k)]
        if e.get("http_errors"):
            bits.append("실패 " + " ".join(f"{k}×{n}" for k, n in e["http_errors"].items()))
        if e.get("err"):
            bits.append(f"{e['err'].get('type')} [{e['err'].get('fp')}]")  # 문구는 바깥 글이 섞일 수 있어 지문만
        ai_log.info("[AI] #%s 답: %s", op.id, " | ".join(bits))
    except Exception:  # noqa: BLE001 - 로그 때문에 요청이 달라지지 않게
        pass


def summary(res, hide: bool = False) -> dict:
    """결과에서 글(원문·번역문)을 빼고 상태·숫자·개수만. 사람용 로그의 ‘작업 끝’ 줄(app/qt/worker.py)도 이것을 쓴다."""
    get = res.get if isinstance(res, dict) else lambda k: getattr(res, k, None)
    out: dict = {}
    if isinstance(res, (list, tuple, set)):
        return {"n": len(res)}
    if dataclasses.is_dataclass(res) and not isinstance(res, type):  # 내용은 빼고 숫자와 개수만
        for f in dataclasses.fields(res):
            v = getattr(res, f.name)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v:
                out[f.name] = v
            elif isinstance(v, (list, dict, tuple, set)) and v:
                out[f"n_{f.name}"] = len(v)
        if isinstance(get("issue_kinds"), dict) and get("issue_kinds"):  # 확인 항목의 종류(코드가 정한 이름)별 개수
            out["issue_kinds"] = get("issue_kinds")
            out.pop("n_issue_kinds", None)
    files = get("files")
    if isinstance(files, list) and files and all(isinstance(x, dict) for x in files):
        counts: dict[str, int] = {}
        for x in files:
            counts[str(x.get("state"))] = counts.get(str(x.get("state")), 0) + 1
        out["file_states"] = counts
    state = get("state")
    if state is None and get("ok") is False:
        state = "failed"
    if isinstance(state, str) and (state in OK_STATES | STOP_STATES or state in ("failed", "cancelled")):
        out["state"] = state
        if state not in OK_STATES and not hide:
            why = get("reason") or get("error")  # blocking(엑셀·용어집 확인 항목)은 카드 글이 들어 있어 개수(n_blocking)만
            out["reason"] = why if isinstance(why, str) else None
            out["retry_after"] = get("retry_after")
    return out


def op(ev: str, **fields) -> Op:
    """동작 하나: with eventlog.op("ai", engine="api") as o: …"""
    return Op(ev, fields)


def job(name: str, source: str, *, hide: bool = False, **fields) -> Op:
    """작업 하나 (화면에서 누른 일, 명령줄의 명령). 이 안의 모든 이벤트에 같은 job id가 붙는다.
    hide: 이 작업의 오류 글을 남기지 않는다 (API 키를 다루는 작업)."""
    return Op("job", {"name": name, "source": source, **fields}, is_job=True, hide=hide)


_TOKENS = {"tokens_in": "input_tokens", "tokens_cache_write": "cache_creation_input_tokens",
           "tokens_cache_read": "cache_read_input_tokens", "tokens_out": "output_tokens"}


def token_counts(usage) -> dict:
    """AI 응답의 usage(사전 또는 SDK 객체)에서 토큰 수. input_tokens는 캐시에 들지 않은 몫뿐이라, 캐시 쓰기·읽기를 빼면
    보낸 입력의 대부분이 안 보인다. tokens_think: 출력(tokens_out) 가운데 추론에 쓴 몫 (알려 줄 때만)."""
    def get(obj, k):
        return obj.get(k) if isinstance(obj, dict) else getattr(obj, k, None)

    return {**{name: get(usage, k) for name, k in _TOKENS.items()},
            "tokens_think": get(get(usage, "output_tokens_details"), "thinking_tokens")}


def traced(ev: str, fields=None):
    """함수 한 번을 동작 하나로 남기는 장식자. fields(*args, **kwargs) -> 시작 줄에 넣을 dict (로그가 켜졌을 때만 부름)."""
    def deco(fn):
        @functools.wraps(fn)
        def run(*a, **k):
            if _rec is None:
                return fn(*a, **k)
            try:
                extra = fields(*a, **k) if fields else {}
            except Exception:  # noqa: BLE001
                extra = {}
            with Op(ev, extra) as o:
                res = fn(*a, **k)
                o.result(res)
            return res
        return run
    return deco


def add(**fields) -> None:
    """지금 동작의 끝 줄에 결과를 더한다 (동작 밖이면 아무 일도 안 함)."""
    o = _cur.get()
    if o is not None:
        o.add(**fields)


def labelled(fn, **labels):
    """fn이 보내는 AI 요청(ai 동작)에 무엇을 위한 것인지 붙인다: purpose(용도), page, cells(칸 수).
    요청은 공통 지점(send_message 등)에서 남으므로 부르는 쪽이 아는 것을 여기로 넘긴다. 다른 스레드에서 불러도 된다.
    겹치면 안쪽 것이 이긴다."""
    if _rec is None:
        return fn

    def run(*a, **k):
        tok = _labels.set({**_labels.get(), **labels})
        try:
            return fn(*a, **k)
        finally:
            _labels.reset(tok)
    return run


def mark(name: str) -> None:
    """지금 동작이 시작한 뒤 여기에 처음 온 시간(ms)을 끝 줄에 남긴다."""
    o = _cur.get()
    if o is not None and o._rec is not None and name not in o.extra:
        o.extra[name] = _ms(time.perf_counter() - o.t0)


def bind(fn):
    """지금 작업 id를 다른 스레드에서 부를 fn에 이어 준다 (스레드 풀에 넘길 때)."""
    cur = _cur.get()
    if cur is None:
        return fn

    def run(*a, **k):
        tok = _cur.set(cur)
        try:
            return fn(*a, **k)
        finally:
            _cur.reset(tok)
    return run


# ---------------------------------------------------------------- 한 줄짜리 이벤트
def emit(ev: str, *, err: BaseException | None = None, **fields) -> None:
    rec = _rec
    if rec is None:
        return
    try:
        cur = _cur.get()
        cur = cur if cur is not None and cur._rec is rec else None
        if err is not None:
            fields["err"] = _error(rec, err, cur)
        rec.write(ev, {**_ids(cur), **fields})
    except Exception:  # noqa: BLE001
        rec.dropped += 1


def emit_from(ev: str, fields) -> None:
    """fields()가 만든 사전을 한 줄로 남긴다. 로그가 켜졌을 때만 부르고, 만들다 난 오류는 삼킨다."""
    if _rec is None:
        return
    try:
        got = fields()
    except Exception:  # noqa: BLE001
        return
    emit(ev, **got)


def progress(ev) -> None:
    """작업의 진행 (ProgressEvent): 단계나 쪽이 바뀔 때, 그 밖에는 PROGRESS_EVERY_S마다 한 번만.
    갑자기 죽었을 때 어느 쪽이었는지 본다 (쪽마다 남겨야 바로 앞 쪽으로 잘못 보지 않는다)."""
    cur = _cur.get()
    if _rec is None or cur is None:
        return
    now = time.perf_counter()
    stage, page = getattr(ev, "stage", None), getattr(ev, "page", None)
    if (stage, page) == cur.last_progress[0] and now - cur.last_progress[1] < PROGRESS_EVERY_S:
        return
    cur.last_progress = ((stage, page), now)
    emit("job.progress", stage=stage, done=getattr(ev, "done", None), total=getattr(ev, "total", None), page=page)


def unhandled(exc: BaseException | None, thread: str | None = None) -> None:
    """아무도 처리하지 않은 예외 (applog의 예외 훅이 부른다)."""
    if exc is not None and not isinstance(exc, _CANCELS):
        emit("error.unhandled", err=exc, thread=thread)


class TimedRLock:
    """threading.RLock과 같고, LOCK_WAIT_MIN_S 넘게 기다렸으면 lock.wait를 남긴다."""

    def __init__(self, name: str):
        self.name = name
        self._lock = threading.RLock()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if not blocking:
            return self._lock.acquire(False)
        if self._lock.acquire(False):
            return True
        t0 = time.perf_counter()
        got = self._lock.acquire(True, timeout)
        waited = time.perf_counter() - t0
        if waited >= LOCK_WAIT_MIN_S:
            emit("lock.wait", lock=self.name, wait_ms=_ms(waited), got=got)
        return got

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_exc) -> None:
        self.release()


def chars_changed(old: str, new: str) -> int:
    """바뀐 글자 수 (바꿈은 긴 쪽, 넣음·뺌은 그만큼)."""
    from difflib import SequenceMatcher

    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2
               in SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if tag != "equal")


def app_frames(frame, skip: tuple[str, ...] = (), limit: int = 6) -> list[tuple[str, int, object]]:
    """스택에서 이 앱의 함수만 안쪽부터: [(‘app/qt/steps.py:함수’, 줄, 코드 객체)]. skip: 뺄 파일."""
    out = []
    while frame is not None and len(out) < limit:
        name = _short(frame.f_code.co_filename)
        if name.startswith(_OURS) and name != "app/eventlog.py" and name not in skip:
            out.append((f"{name}:{frame.f_code.co_name}", frame.f_lineno, frame.f_code))
        frame = frame.f_back
    return out


def where(path) -> dict:
    """작업 폴더가 가리키는 곳: …/<프로젝트>/groups/<그룹>/files/<파일> -> {"project", "file": "그룹/파일"}."""
    parts = Path(path).parts
    if len(parts) >= 5 and parts[-4] == "groups" and parts[-2] == "files":
        return {"project": parts[-5], "file": f"{parts[-3]}/{parts[-1]}"}
    return {"project": Path(path).name}

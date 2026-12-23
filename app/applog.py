"""동작 로그: 테스트하는 사람이 문제를 보내 줄 수 있게 파일로 남긴다.

위치: %LOCALAPPDATA%/CardTranslater/logs/ (환경변수 CARDTRANSLATER_LOG_DIR로 바꿀 수 있다)
- cardtranslater.log      작업 시작·끝·실패, 진행 메시지, Claude 호출, 보여 준 오류 창 (지금 쓰는 로그)
- cardtranslater_<시작>_<끝>.log  5000줄(또는 2MB)이 넘으려 하면 지금 로그를 그 첫 줄·마지막 줄 시각(YYYYMMDD-HHMMSS)
                          이름으로 옮기고 새 로그를 시작한다. 새것 20개만 남긴다 (예전 cardtranslater.log.1~5는 그대로)
- crash.log               파이썬이 통째로 죽을 때(faulthandler)의 스택
API 키(sk-ant-…)는 기록하기 전에 가린다. 화면 코드 없음: 화면은 service를 통해 부른다.

문제를 받았을 때 고칠 수 있게:
- context(파일=…, 쪽=…, 영역=…): 그 안에서 남긴 경고·오류 줄 끝에 ‘| 위치: …’를 붙인다 (어느 카드에서 났는지).
- Timings: 작업 하나 안의 단계별 시간 (Claude 요청·원본 자르기·저장 …). 끝에 ‘[시간]’ 줄 하나로 남긴다.
  작업마다 ‘[시간] 작업 …’ 줄도 남아, 한 사이클(①~⑥)의 단계별 시간을 timing_report()로 모아 볼 수 있다.
"""

from __future__ import annotations

import contextlib
import contextvars
import faulthandler
import json
import logging
import logging.handlers
import os
import platform
import re
import sys
import threading
import time
import zipfile
from pathlib import Path

from app import eventlog

LOG_NAME = "cardtranslater.log"
LOG_STEM = "cardtranslater"  # 옮긴 로그: cardtranslater_<시작>_<끝>.log
MAX_LINES = 5000  # 지금 로그가 이 줄 수를 넘으려 하면 시각 이름으로 옮기고 새로 시작
MAX_BYTES = 2_000_000  # 긴 줄(Claude 지시문 등)로 줄 수보다 먼저 커질 때를 막는 안전 한도
EXPORT_DAYS = 2  # 묶어서 저장할 때 넣는 기간 (지금부터 거꾸로 48시간)
KEEP_ARCHIVES = 20  # 옮긴 로그는 새것부터 이만큼만 남긴다
_STAMP_RE = re.compile(rb"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})", re.M)
_KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{4,}|AIza[0-9A-Za-z_\-]{20,}")  # Anthropic·Google(Gemini) 키
_state: dict = {}

log = logging.getLogger("cardtranslater")
tlog = logging.getLogger("cardtranslater.time")
TIME_TAG = "[시간]"
# 작업 함수 이름 -> 화면의 단계 이름 (사이클 시간표에 쓴다)
JOB_LABELS = {
    "extract_project": "① 글자 추출", "find_icons": "② 원문 확인", "finish_extraction": "③ 용어집 (후보 만들기)",
    "import_glossary": "③ 용어집 확정 (엑셀에서)", "confirm_glossary_rows": "③ 용어집 확정", "translate_project": "④ 전체 번역", "export_project_excel": "검수 엑셀 만들기",
    "erase_project": "글자 지우기", "compose_project": "⑥ 한글 넣기", "font_plans": "글꼴 추천",
    "redo_file": "카드 다시 만들기", "render_preview": "미리 보기", "test_run": "시험 실행",
}
_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar("cardtranslater_log_ctx", default={})


@contextlib.contextmanager
def context(**kv):
    """이 안에서 남긴 경고·오류 줄에 위치(파일·쪽·영역 등)를 붙인다. 겹쳐 쓰면 합친다 (None 값은 뺀다).
    작업 스레드(ThreadPoolExecutor)로는 넘어가지 않는다: 주 스레드에서 결과를 처리할 때 감싼다."""
    tok = _ctx.set({**_ctx.get(), **{k: v for k, v in kv.items() if v is not None}})
    try:
        yield
    finally:
        _ctx.reset(tok)


def current_context() -> dict:
    return dict(_ctx.get())


def _fmt_ctx(ctx: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in ctx.items())


class Laps:
    """한 줄로 이어지는 일의 단계별 시간(초): lap(이름)을 부르면 바로 앞 lap부터 지금까지를 그 이름에 더한다."""

    def __init__(self):
        self.s: dict[str, float] = {}
        self._t = time.monotonic()

    def lap(self, name: str) -> None:
        now = time.monotonic()
        self.s[name] = self.s.get(name, 0.0) + now - self._t
        self._t = now

    def ms(self) -> dict[str, int]:
        return {k: round(v * 1000) for k, v in self.s.items()}


class Timings:
    """작업 하나 안의 단계별 시간. part()/add()는 여러 스레드에서 불러도 된다.
    단계 시간을 더한 값은 동시에 한 일(동시 요청 등) 때문에 전체 시간보다 클 수 있다."""

    def __init__(self, job: str):
        self.job = job
        self.t0 = time.monotonic()
        self._lock = threading.Lock()
        self.parts: dict[str, list] = {}  # 이름 -> [합, 횟수, 최대]

    def add(self, name: str, secs: float, n: int = 1) -> None:
        with self._lock:
            p = self.parts.setdefault(name, [0.0, 0, 0.0])
            p[0] += secs
            p[1] += n
            p[2] = max(p[2], secs / max(n, 1))

    @contextlib.contextmanager
    def part(self, name: str):
        t = time.monotonic()
        try:
            yield
        finally:
            self.add(name, time.monotonic() - t)

    def timed(self, name: str, fn):
        """fn()을 부르고 걸린 시간을 name에 더하는 함수 (작업 스레드에 넘길 때)."""
        def run():
            with self.part(name):
                return fn()
        return run

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def summary(self, **extra) -> str:
        with self._lock:  # 취소 뒤에도 작업 스레드가 add()할 수 있다
            parts = {k: list(v) for k, v in self.parts.items()}
        bits = []
        for name, (tot, n, mx) in sorted(parts.items(), key=lambda kv: -kv[1][0]):
            bits.append(f"{name} {tot:.1f}초" + (f" ({n}회, 평균 {tot / n:.2f}초, 최대 {mx:.2f}초)" if n > 1 else ""))
        bits += [f"{k} {v}" for k, v in extra.items() if v not in (None, "")]
        return f"{TIME_TAG} {self.job} {self.elapsed():.1f}초" + (" | " + " | ".join(bits) if bits else "")

    def log(self, **extra) -> str:
        try:
            line = self.summary(**extra)
        except Exception:  # noqa: BLE001 - 로그 때문에 끝난 작업을 실패로 만들지 않는다
            log.exception("단계별 시간을 적지 못함: %s", self.job)
            return ""
        tlog.info("%s", line)
        return line


def safe(fn, *args, **kwargs) -> None:
    """로그 요약 함수를 부르되, 그 안의 오류가 이미 끝난 작업을 실패로 만들지 않게 (오류는 로그에만)."""
    try:
        fn(*args, **kwargs)
    except Exception:  # noqa: BLE001
        log.exception("로그 요약을 적지 못함: %s", getattr(fn, "__name__", fn))


def log_job_time(name: str, secs: float, state: str) -> None:
    """작업 하나가 끝날 때 (화면 작업 실행기가 부른다): 사이클 시간표의 한 줄."""
    tlog.info("%s 작업 %s (%s) %.1f초 %s", TIME_TAG, JOB_LABELS.get(name, name), name, secs, state)


def timing_report(text: str | None = None, last: int = 400) -> str:
    """로그에서 ‘[시간]’ 줄만 모아 읽기 쉬운 표로 (최근 last줄). text가 없으면 지금 로그 파일들."""
    if text is None:
        d = Path(_state["file"]).parent if _state.get("file") else log_dir()
        text = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in log_files(d))
    rows = [ln for ln in text.splitlines() if TIME_TAG in ln]
    rows = rows[-last:] if last and last > 0 else rows
    out = ["단계별 시간 (오래된 것부터). ‘작업’ 줄이 화면에서 누른 단계 하나, 그 위 줄들이 그 단계 안의 자세한 시간.", ""]
    for ln in rows:
        stamp = ln[:19]
        body = ln.split(TIME_TAG, 1)[1].strip()
        out.append(f"{stamp}  {'' if body.startswith('작업 ') else '    '}{body}")
    return "\n".join(out) + "\n"


def log_dir() -> Path:
    env = os.environ.get("CARDTRANSLATER_LOG_DIR")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "CardTranslater" / "logs"


def log_files(d: Path) -> list[Path]:
    """동작 로그 파일들 (오래된 것부터): 예전 cardtranslater.log.N, 옮긴 cardtranslater_<시작>_<끝>.log, 지금 로그."""
    if not d.exists():
        return []
    legacy = sorted((f for f in d.glob(LOG_NAME + ".*") if f.is_file()), key=lambda f: f.stat().st_mtime)
    archives = sorted((f for f in d.glob(LOG_STEM + "_*.log") if _ARCHIVE_RE.fullmatch(f.name)),
                      key=lambda f: (f.stat().st_mtime, archive_order(f)))  # 실제로 쓴 차례 (이름 시각은 시계 따라 틀릴 수 있다)
    cur = [d / LOG_NAME] if (d / LOG_NAME).is_file() else []
    return legacy + archives + cur  # 예전 돌려 쓴 파일은 이 버전 전에 쓴 것


_ARCHIVE_RE = re.compile(re.escape(LOG_STEM) + r"_(\d{8}-\d{6})_(\d{8}-\d{6})(?:-(\d+))?\.log")


def archive_order(f: Path) -> tuple:
    """옮긴 로그를 쓴 차례대로 놓는 열쇠: (시작, 끝, 같은 이름 번호). 이름순이면 x-2.log가 x.log보다,
    x-10이 x-9보다 앞에 와 틀린다."""
    m = _ARCHIVE_RE.fullmatch(f.name)
    return (m.group(1), m.group(2), int(m.group(3) or 1)) if m else ("", "", 0)


def _stamp(t: float) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(t))


def _clock(t: float) -> str:
    """로그 줄 앞에 적는 것과 같은 모양의 시각."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def _scan(path: Path) -> tuple[int, float | None, float | None]:
    """이미 있는 로그의 (줄 수, 첫 줄 시각, 마지막 줄 시각). 시각을 못 읽으면 None."""
    try:
        data = path.read_bytes()
    except OSError:
        return 0, None, None
    stamps = _STAMP_RE.findall(data)

    def when(m) -> float | None:
        try:
            return time.mktime(tuple(int(x) for x in m) + (0, 0, -1))
        except (OverflowError, ValueError):
            return None
    return data.count(b"\n"), when(stamps[0]) if stamps else None, when(stamps[-1]) if stamps else None


RETRY_LINES = 100  # 옮기지 못하면 이만큼 더 쓴 뒤(또는 RETRY_BYTES 더 커진 뒤) 다시 해 본다
RETRY_BYTES = 1_000_000
_EOL_EXTRA = 1 if os.linesep == "\r\n" else 0  # 글 모드는 \n을 \r\n으로 쓴다 (크기 계산에 더함)


class LineRollingHandler(logging.FileHandler):
    """MAX_LINES 줄(또는 MAX_BYTES)을 넘으려 하면 지금 파일을 cardtranslater_<첫 줄 시각>_<마지막 줄 시각>.log로
    옮기고 새 파일에 쓴다. 옮기지 못하면(앱을 두 개 띄워 다른 프로세스가 열고 있음 등) 그 파일에 계속 쓰고
    RETRY_LINES 줄 또는 RETRY_BYTES 뒤에 다시 해 본다. 다른 프로세스가 같은 파일에 쓴 것을 알아채면(파일 크기가
    내가 쓴 만큼과 다름) 줄 수를 파일에서 다시 센다 (그동안 자기 줄만 세어 한도를 크게 넘기던 것을 막으려고)."""

    def __init__(self, path: Path, max_lines: int = MAX_LINES, max_bytes: int = MAX_BYTES,
                 keep: int = KEEP_ARCHIVES):
        super().__init__(path, encoding="utf-8")
        self.max_lines, self.max_bytes, self.keep = max_lines, max_bytes, keep
        self._rescan()  # 다시 켜도 줄 수를 이어 센다
        self._retry_lines = self._retry_bytes = 0
        self._recent_scan = 0  # 다시 센 뒤 쓴 기록 수 (다른 프로세스와 함께 쓸 때 매번 세지 않게)

    def _rescan(self) -> None:
        self.lines, self.first, self.last = _scan(Path(self.baseFilename))
        try:
            self._size = os.path.getsize(self.baseFilename)
        except OSError:
            self._size = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record) + self.terminator
            n = msg.count("\n")
            if self.stream is None:
                self.stream = self._open()
            self.stream.seek(0, 2)
            size = self.stream.tell()
            if size != self._size and self._recent_scan >= RETRY_LINES:  # 다른 프로세스도 이 파일에 쓰고 있다
                self.flush()
                self._rescan()
                size, self._recent_scan = self._size, 0
            too_big = size + len(msg.encode("utf-8")) + n * _EOL_EXTRA > self.max_bytes
            retry_ok = self.lines >= self._retry_lines or size >= self._retry_bytes
            if self.lines and retry_ok and (self.lines + n > self.max_lines or too_big):
                self.doRollover()
            self.stream.write(msg)
            self.flush()
            self._size = self.stream.tell()
            self._recent_scan += 1
            self.lines += n
            self.first = self.first or record.created
            self.last = record.created
        except Exception:  # noqa: BLE001 - 로그를 쓰다 난 오류로 앱을 멈추지 않는다
            self.handleError(record)

    def archive_name(self) -> Path:
        d = Path(self.baseFilename).parent
        now = time.time()
        start, end = _stamp(self.first or self.last or now), _stamp(self.last or now)
        base = f"{LOG_STEM}_{start}_{end}"
        # 같은 이름이 있으면 가장 큰 번호 + 1 (빈 번호를 다시 쓰면 지운 옛것 자리에 들어가 새 로그가 ‘가장 오래된 것’으로
        # 잡혀 바로 지워진다)
        used = [archive_order(f)[2] for f in d.glob(base + "*.log") if archive_order(f)[:2] == (start, end)]
        return d / (f"{base}-{max(used) + 1}.log" if used else f"{base}.log")

    def doRollover(self) -> None:
        if self.stream:
            self.stream.close()
            self.stream = None
        dest = self.archive_name()
        try:
            os.rename(self.baseFilename, dest)
        except FileNotFoundError:  # 누가 지우거나 옮겼다: 새 파일부터 다시 센다
            self.lines, self.first, self.last = 0, None, None
        except OSError:  # 다른 프로세스가 열고 있음 등: 이어 쓰고 나중에 다시 (그동안 쓴 줄은 파일에서 다시 센다)
            self._rescan()
            self._retry_lines, self._retry_bytes = self.lines + RETRY_LINES, self._size + RETRY_BYTES
        else:
            self.lines, self.first, self.last = 0, None, None
            self._retry_lines = self._retry_bytes = 0
            self._prune(dest)
        self.stream = self._open()
        self._size = 0 if self.lines == 0 else self._size

    def _prune(self, keep_path: Path) -> None:
        """옮긴 로그를 새것 keep개만 남긴다. 실제로 쓴 차례(파일 수정 시각)로 고르고 방금 옮긴 것은 지우지 않는다
        (이름 시각으로 고르면 PC 시계가 한때 미래였을 때 남은 ‘미래 이름’ 때문에 방금 옮긴 로그가 지워졌다)."""
        if self.keep <= 0:
            return
        old = [f for f in Path(self.baseFilename).parent.glob(LOG_STEM + "_*.log")
               if _ARCHIVE_RE.fullmatch(f.name) and f != keep_path]
        old.sort(key=lambda f: (f.stat().st_mtime, archive_order(f)))
        for f in old[:max(0, len(old) - (self.keep - 1))]:
            with contextlib.suppress(OSError):
                f.unlink()


def mask(text: str) -> str:
    return _KEY_RE.sub(lambda m: m.group(0)[:7] + "…(가림)", text)


class _MaskFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        ctx = _ctx.get()
        if ctx and record.levelno >= logging.WARNING:  # 어느 파일·카드에서 났는지
            msg += f" | 위치: {_fmt_ctx(ctx)}"
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        # 키와, 모델의 답·서버 응답에서 온 글(카드 글이 섞일 수 있음)을 가린다. 오류 문구·오류 창·스택 모두 여기를 지난다
        record.msg, record.args = mask(eventlog.hide_outside(msg, log_line=True)), None
        if record.exc_text:
            record.exc_text = mask(eventlog.hide_outside(record.exc_text, log_line=True))
        return True


def build_info() -> dict:
    """빌드할 때 넣은 정보(build_info.json: 버전·커밋·시각). 개발 중에는 {"version": "dev"}."""
    from app.settings import resource_root

    p = resource_root() / "build_info.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": "dev"}


def setup(directory: Path | None = None) -> Path:
    """로그 파일을 연다 (여러 번 불러도 한 번만). 로그 파일 경로를 돌려준다."""
    if _state.get("file"):
        return _state["file"]
    d = Path(directory) if directory else log_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / LOG_NAME
    h = LineRollingHandler(path)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"))
    h.addFilter(_MaskFilter())
    log.setLevel(logging.DEBUG)
    log.addHandler(h)
    log.propagate = False
    _state.update(file=path, handler=h)

    try:  # 통째로 죽을 때(네이티브 오류)도 남게
        crash = open(d / "crash.log", "a", encoding="utf-8")  # noqa: SIM115 - 끝날 때까지 열어 둔다
        crash.write(f"\n=== 시작 {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        crash.flush()
        faulthandler.enable(crash)
        _state["crash"] = crash
    except (OSError, RuntimeError, ValueError):
        pass

    def excepthook(t, v, tb):
        log.critical("처리되지 않은 예외", exc_info=(t, v, tb))
        eventlog.unhandled(v)
        sys.__excepthook__(t, v, tb)

    def thread_hook(args):
        log.critical("작업 스레드에서 처리되지 않은 예외 (%s)", getattr(args.thread, "name", "?"),
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        eventlog.unhandled(args.exc_value, getattr(args.thread, "name", None))

    sys.excepthook = excepthook
    threading.excepthook = thread_hook
    return path


def log_startup(extra: dict | None = None) -> None:
    info = {"build": build_info(), "windows": platform.platform(), "python": sys.version.split()[0],
            "frozen": bool(getattr(sys, "frozen", False)), "exe": sys.executable}
    info.update(extra or {})
    log.info("=== CardTranslater 시작 === %s", json.dumps(info, ensure_ascii=False, default=str))


_LINE_STAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
_CRASH_START_RE = re.compile(r"^=== 시작 (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ===$", re.M)


def _recent_lines(text: str, since: str, mtime: str) -> str:
    """since(YYYY-MM-DD HH:MM:SS)부터의 줄만. 시각이 없는 줄(스택 등)은 바로 앞 줄을 따르고, 첫 시각보다 앞이면
    파일을 마지막으로 쓴 시각으로 정한다."""
    keep, out = mtime >= since and not _LINE_STAMP_RE.search(text), []
    for ln in text.splitlines(keepends=True):
        m = _LINE_STAMP_RE.match(ln)
        if m:
            keep = m.group(0) >= since
        if keep:
            out.append(ln)
    return "".join(out)


def _recent_crashes(text: str, since: str, mtime: str) -> str:
    """crash.log에서 since 뒤에 났을 수 있는 구간만. 스택에는 시각이 없어, 구간이 끝난 때(다음 시작 또는 파일을
    마지막으로 쓴 때)로 고른다: 사흘 전에 켠 앱이 오늘 죽었으면 남아야 한다."""
    starts = list(_CRASH_START_RE.finditer(text))
    ends = [m.group(1) for m in starts[1:]] + [mtime]
    stops = [m.start() for m in starts[1:]] + [len(text)]
    return "".join(text[m.start():stop] for m, end, stop in zip(starts, ends, stops) if end >= since)


def export(dest: Path, extra: dict | None = None) -> Path:
    """최근 EXPORT_DAYS일의 로그(동작 로그·crash.log·이벤트 로그)와 환경 정보(system.json)를 zip 하나로 묶는다.
    묶은 파일 경로를 돌려준다."""
    d = Path(_state["file"]).parent if _state.get("file") else log_dir()
    h = _state.get("handler")
    if h:
        h.flush()
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - EXPORT_DAYS * 86400
    since = _clock(cutoff)
    info = {"build": build_info(), "windows": platform.platform(), "python": sys.version.split()[0],
            "exported": _clock(time.time()), "logs_since": since}
    info.update(extra or {})
    texts = []
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        files = sorted(d.glob("*.log*")) if d.exists() else []
        logs = set(log_files(d))
        for f in files:
            pick = _recent_crashes if f.name == "crash.log" else _recent_lines
            t = mask(pick(f.read_text(encoding="utf-8", errors="replace"), since, _clock(f.stat().st_mtime)))
            if not t:
                continue
            z.writestr(f.name, t)
            if f in logs:
                texts.append((f.stat().st_mtime, t))
        for name, t in eventlog.recent(d / "events", cutoff):
            z.writestr(f"events/{name}", mask(t))
        z.writestr("system.json", mask(json.dumps(info, ensure_ascii=False, indent=2, default=str)))
        joined = "\n".join(t for _m, t in sorted(texts))
        if TIME_TAG in joined:  # 단계별 시간만 모은 표 (묶은 로그에서)
            z.writestr("timings.txt", timing_report(joined))
    log.info("로그를 묶었습니다: %s", dest)
    return dest


def shorten(args: list, limit: int = 160) -> str:
    """명령줄을 기록용으로 줄인다 (긴 지시문은 앞부분만)."""
    out = []
    for a in args:
        s = str(a)
        out.append(s if len(s) <= limit else s[:limit] + f"…(+{len(s) - limit}자)")
    return " ".join(out)

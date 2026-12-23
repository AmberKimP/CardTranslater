"""글자 추출 엔진: Claude Code 요금제 (`claude -p` 헤드리스 모드). API 키가 필요 없다.

카드 한 장마다 영역 이미지를 PNG 파일로 쓰고(180도 영역은 바로 세워서), `claude -p`를 한 번 띄워
Read 도구로 읽게 한 뒤 결과를 JSON 스키마(--json-schema)로 받는다.

- 로그인된 Claude Code 요금제 사용량을 쓴다 (따로 결제 없음). 사용 한도에 걸리면 Paused로 멈추고,
  재설정 시각을 알면 그 시각을 알려 준다. 다시 실행하면 남은 카드부터 이어 간다.
- --bare 모드는 쓰지 않는다 (그 모드는 API 키만 쓴다).
- 일괄 처리(Batch API)는 API 전용이라 이 엔진에서는 쓸 수 없다.
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from app import eventlog
from app.claude_setup import find_claude
from app.extract import SYSTEM_PROMPT, Paused, ocr_excludes, region_crop_png
from app.progress import Cancelled, active_cancel

CC_MODEL_ALIAS = {"claude-opus-5-5": "opus", "claude-sonnet-5-5": "sonnet", "claude-haiku-5-5": "haiku"}
CALL_TIMEOUT_S = 600
CANCEL_POLL_S = 0.2
# 사용자가 자기 Claude Code에 걸어 둔 훅(플러그인 포함)은 돌리지 않는다: ‘끝나면 소리’ 같은 Stop 훅이 카드 한 장마다 울렸다.
# 로그인 등 다른 설정은 그대로 쓴다 (--bare·--setting-sources로 설정을 통째로 빼지 않는다).
NO_HOOKS = ("--settings", json.dumps({"disableAllHooks": True}))
# 사용자가 이어 둔 MCP 서버(claude.ai 커넥터 포함)도 싣지 않는다: 쓰지 않는 도구 설명이 요청마다 입력으로 들어갔다
# (같은 그림 한 장 읽기: 입력 합계 99,422 → 5,775토큰. --disable-slash-commands는 줄지 않아 넣지 않았다)
NO_MCP = ("--strict-mcp-config",)
CC_SYSTEM_PROMPT = SYSTEM_PROMPT + """

The region images are PNG files in the current directory. Use the Read tool to open every listed file
before answering. Do not use any other tool. Answer only with the structured output."""


class CardError(Exception):
    """이 카드만 실패 (다른 카드는 계속). spent_usd·equiv_usd: 답은 못 쓰지만 이미 쓴 비용 (답이 잘림·깨짐)."""

    def __init__(self, *args, spent_usd: float = 0.0, equiv_usd: float = 0.0):
        super().__init__(*args)
        self.spent_usd, self.equiv_usd = spent_usd, equiv_usd


class NotAvailable(Exception):
    """claude 명령이 없거나 로그인되어 있지 않다 (기다려도 풀리지 않는다)."""

    spent_usd = equiv_usd = 0.0  # app.extract.Paused와 같다


@dataclass
class CCReply:
    regions_json: dict  # {"regions": [...]}
    model: str
    cost_equiv_usd: float  # API 정가로 환산한 값 (요금제에서는 따로 청구되지 않음)
    usage: dict


def _kill_tree(p: subprocess.Popen) -> None:
    """이 프로세스와 그것이 띄운 것만 끝낸다 (claude.cmd면 진짜 일은 자식 node가 한다: 부모만 끝내면 계속 돈다)."""
    import psutil

    try:
        kids = psutil.Process(p.pid).children(recursive=True)
    except psutil.Error:
        kids = []
    p.kill()
    for c in kids:
        try:
            c.kill()
        except psutil.Error:  # 이미 끝남
            pass


def _communicate(p: subprocess.Popen, args: list[str], timeout: float) -> tuple[str, str]:
    """끝날 때까지 기다려 (stdout, stderr). 화면에서 취소하면 Cancelled, 너무 오래 걸리면 TimeoutExpired —
    어느 쪽이든 프로세스를 끝내고 나서 던진다."""
    cancel = active_cancel()
    end = time.monotonic() + timeout
    try:
        while True:
            left = end - time.monotonic()
            try:
                return p.communicate(timeout=max(0.0, min(left, CANCEL_POLL_S) if cancel else left))
            except subprocess.TimeoutExpired:
                if cancel:
                    cancel.check()
                if time.monotonic() >= end:
                    raise subprocess.TimeoutExpired(args, timeout) from None
    except BaseException:
        _kill_tree(p)
        try:
            p.communicate(timeout=5)  # 파이프를 닫고 프로세스를 거둔다
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass  # 막 새로 생긴 자식이 파이프를 쥐고 있음: 더 기다리지 않는다
        raise


def _run_subprocess(args: list[str], cwd: Path, timeout: float, input_text: str | None = None) -> tuple[int, str, str]:
    """input_text: 긴 지시문은 명령줄 대신 표준 입력으로 (Windows 명령줄 길이 제한 ≈ 32K자).
    app.progress.cancelling 안에서 불렀으면 취소할 때 프로세스를 끝내고 Cancelled를 던진다."""
    import logging

    from app.applog import shorten

    lg = logging.getLogger("cardtranslater.claude")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # 창 프로그램(exe)에서 콘솔 창이 깜빡이지 않게
    t0 = time.monotonic()
    lg.info("claude 실행: %s (입력 %d자)", shorten(args), len(input_text or ""))
    cancel = active_cancel()
    if cancel:
        cancel.check()  # 취소한 뒤에는 새로 띄우지 않는다 (번역의 다시 묻기 등)
    try:
        # 입력은 파이프가 아니라 임시 파일로: 상대가 읽지 않으면 파이프에 쓰다 멈춰 취소도 제한 시간도 듣지 않는다
        with tempfile.TemporaryFile() if input_text is not None else contextlib.nullcontext() as stdin:
            if stdin is not None:
                stdin.write(input_text.encode("utf-8", "replace"))
                stdin.seek(0)
            p = subprocess.Popen(args, cwd=str(cwd), stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, encoding="utf-8", errors="replace", creationflags=flags)
            out, err = _communicate(p, args, timeout)
    except Cancelled:
        lg.info("claude 취소: 프로세스를 끝냄 (%.1f초)", time.monotonic() - t0)
        raise
    except Exception:
        lg.exception("claude 실행 실패 (%.1f초)", time.monotonic() - t0)
        raise
    ok = p.returncode == 0
    lg.log(logging.INFO if ok else logging.WARNING, "claude 끝: 코드 %s, %.1f초, 출력 %d자%s", p.returncode,
           time.monotonic() - t0, len(out or ""),
           "" if ok else f" | {_failure_kind(out, err)}")
    return p.returncode, out, err


def _failure_kind(out: str, err: str) -> str:
    """실패한 claude 호출을 로그에 적을 글: 오류 종류·상태 번호·글자 수만. 출력에는 모델의 답(카드 글)이 섞일 수 있어
    그대로 적지 않는다 (로그는 ‘로그 묶어서 저장’으로 밖에 나간다)."""
    data = _cc_data(out) or {}
    said = "\n".join((str(data.get("result") or ""), err or "", "" if data else out or ""))
    cause = next((name for rx, name in ((_GIT_RE, "Git 필요"), (_LOGIN_RE, "로그인"), (_LIMIT_RE, "사용 한도·과부하"))
                  if rx.search(said)), "알 수 없음")
    kind, status = data.get("subtype"), data.get("api_error_status")
    return ", ".join([f"원인 {cause}",
                      f"종류 {kind if isinstance(kind, str) and re.fullmatch(r'[a-z_]{1,40}', kind) else '없음'}",
                      f"상태 {status if isinstance(status, int) else '없음'}", f"오류 출력 {len(err or '')}자"])


def _answer_chars(data: dict) -> int | None:
    """답의 글자 수 (다른 엔진의 out_chars와 같은 뜻: 겉의 JSON은 빼고)."""
    so = data.get("structured_output")
    if isinstance(so, dict):
        return len(json.dumps(so, ensure_ascii=False))
    return len(data["result"]) if isinstance(data.get("result"), str) else None


def _sent_chars(args: list[str], kw: dict) -> int:
    """지시문의 글자 수: 표준 입력으로 보냈으면 그것, 아니면 ‘-p’ 뒤의 인자."""
    if kw.get("input_text") is not None:
        return len(kw["input_text"])
    i = args.index("-p") + 1 if "-p" in args else len(args)
    return len(args[i]) if i < len(args) and not args[i].startswith("--") else 0


class ClaudeCodeClient:
    """`claude -p`를 부르는 엔진. runner를 바꿔 끼우면 테스트에서 실제로 띄우지 않는다."""

    engine = "claude-code"

    def __init__(self, exe: str | None = None, runner=None):
        self.exe = exe or find_claude()
        self.runner = runner or _run_subprocess
        if not self.exe and runner is None:
            raise NotAvailable("claude 명령을 찾지 못했습니다 (Claude Code 설치·PATH 확인)")

    def read_card(self, project, page_no: int, src_doc, model: str, work_dir: Path, schema: dict,
                  regions=None) -> CCReply:
        return self.run_card(self.prepare_card(project, page_no, src_doc, model, work_dir, schema, regions))

    def prepare_card(self, project, page_no: int, src_doc, model: str, work_dir: Path, schema: dict,
                     regions=None) -> tuple:
        """영역 이미지를 만들고 실행할 명령을 정한다 (PDF를 다루므로 주 스레드에서). run_card로 실행한다."""
        from app.extract import region_hint
        from app.settings import claude_model

        model = claude_model(model)  # 저렴·고급 자리 -> 설정의 모델 (답의 model도 실제로 쓴 모델)
        regions = project.template.regions_for(page_no) if regions is None else regions
        crop_dir = Path(work_dir) / "crops" / f"page-{page_no:03d}"
        crop_dir.mkdir(parents=True, exist_ok=True)
        lines = []
        lang = {"ja": "Japanese", "en": "English"}.get(project.template.source_language,
                                                       project.template.source_language)
        page = src_doc[page_no - 1]
        for i, reg in enumerate(regions, start=1):
            f = crop_dir / f"region{i:02d}.png"
            f.write_bytes(region_crop_png(page, reg, exclude=ocr_excludes(project.template, page_no)))
            lines.append(f"- {f.name}: region name {reg.name} (kind: {reg.kind}). {region_hint(reg)}")
        prompt = (f"Source language: {lang}. Card page {page_no}. Read these region images in order:\n"
                  + "\n".join(lines) + "\nReturn one entry per region, in the order given.")
        args = [self.exe or "claude", "-p", prompt,
                "--output-format", "json",
                "--json-schema", json.dumps(schema, ensure_ascii=False),
                "--model", CC_MODEL_ALIAS.get(model, model),
                "--system-prompt", CC_SYSTEM_PROMPT,
                "--tools", "Read", "--allowedTools", "Read",
                "--permission-prompts", "none",
                "--no-session-persistence", *NO_HOOKS, *NO_MCP]
        return args, crop_dir, model

    def run_card(self, prepared: tuple) -> CCReply:
        """prepare_card로 준비한 요청을 실행한다 (PDF를 다루지 않아 여러 스레드에서 동시에 불러도 된다)."""
        args, crop_dir, model = prepared
        return self._request(args, crop_dir, model)

    def _request(self, args: list[str], cwd: Path, model: str, **kw) -> CCReply:
        """`claude -p` 한 번 (모든 요청이 여기를 지난다: 이벤트 로그의 ai 동작 하나)."""
        with eventlog.op("ai", engine=self.engine, model=model, in_chars=_sent_chars(args, kw)) as op:
            try:
                code, out, err = self.runner(args, cwd, CALL_TIMEOUT_S, **kw)
            except subprocess.TimeoutExpired:
                raise Paused("Claude Code 응답이 너무 오래 걸림 (다시 실행하면 이어 감)", 60)
            except FileNotFoundError:
                raise NotAvailable("claude 명령을 실행하지 못했습니다")
            op.add(exit_code=code, stdout_chars=len(out or ""))
            data = _cc_data(out) or {}  # 답을 못 쓰는 요청(오류·구조화 출력 없음)도 쓴 만큼 남긴다
            op.add(**eventlog.token_counts(data.get("usage")), cost_equiv_usd=data.get("total_cost_usd"),
                   out_chars=_answer_chars(data),
                   # api_ms: 서버를 기다린 시간 (나머지는 claude를 띄우고 그림을 여는 시간), turns: 도구를 쓰며 오간 횟수
                   **{k: v for k, name in (("api_ms", "duration_api_ms"), ("turns", "num_turns"))
                      if isinstance(v := data.get(name), (int, float))})
            return parse_cc_output(code, out, err, model)

    def ask_json(self, prompt: str, schema: dict, model: str, system: str, work_dir: Path,
                 images: list[Path] | None = None) -> CCReply:
        """JSON 요청 (예: 용어 후보 뽑기·번역). 지시문은 표준 입력으로 보낸다. 도구는 쓰지 않는다.
        images가 있으면 작업 폴더에 복사해 두고 Read 도구로 열게 한다 (예: 아이콘 이름 제안)."""
        import shutil

        from app.settings import claude_model

        model = claude_model(model)  # 저렴·고급 자리 -> 설정의 모델
        work_dir = Path(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        tools = ""
        if images:
            for p in images:
                if Path(p).resolve().parent != work_dir.resolve():
                    shutil.copy2(p, work_dir / Path(p).name)
            prompt = ("Image files in the current folder (open each with Read): "
                      + ", ".join(Path(p).name for p in images) + "\n" + prompt)
            tools = "Read"
        args = [self.exe or "claude", "-p",
                "--output-format", "json",
                "--json-schema", json.dumps(schema, ensure_ascii=False),
                "--model", CC_MODEL_ALIAS.get(model, model),
                "--system-prompt", system,
                "--tools", tools, *(["--allowedTools", "Read"] if tools else []),
                "--permission-prompts", "none",
                "--no-session-persistence", *NO_HOOKS, *NO_MCP]
        return self._request(args, work_dir, model, input_text=prompt)


_LIMIT_RE = re.compile(r"usage limit|rate limit|limit reached|hit your limit|too many requests|overloaded|"
                       r"quota|resets?\b|try again later", re.I)
_GIT_RE = re.compile(r"git[- ]?bash|git for windows|CLAUDE_CODE_GIT_BASH_PATH", re.I)
GIT_NEEDED = ("Claude Code를 쓰려면 Git for Windows가 필요합니다 — https://git-scm.com/download/win 에서 받아 "
              "설치(모두 기본값)한 뒤 이 프로그램을 다시 켜세요")
_LOGIN_RE = re.compile(r"not logged in|please run /login|/login|authentication|invalid api key|unauthori", re.I)


def _reset_seconds(text: str, now: float | None = None) -> float | None:
    """재설정 시각이 있으면 남은 초. 두 형식을 읽는다.

    - '...|1767312000' (유닉스 시각)
    - 'resets 1:10pm (Asia/Seoul)' / 'resets 3pm' / 'resets 13:10' (이 컴퓨터 시각 기준. 지났으면 다음 날)
    """
    now = time.time() if now is None else now
    m = re.search(r"\|(\d{10})\b", text)
    if m:
        return max(60.0, float(m.group(1)) - now)
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text, re.I)
    if m:
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        lt = time.localtime(now)
        target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, mi, 0, 0, 0, -1))
        if target <= now:
            target += 24 * 3600
        return max(60.0, target - now + 60)  # 1분 여유
    return None


def _cc_data(out: str) -> dict | None:
    """`--output-format json`의 답. JSON 사전이 아니면 None."""
    try:
        data = json.loads((out or "").strip())
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def parse_cc_output(code: int, out: str, err: str, model: str) -> CCReply:
    text = (out or "").strip()
    data = _cc_data(out)
    if data is None:
        said = (err or text).strip()[:300]
        msg = eventlog.outside_text(said) if said else f"종료 코드 {code}"
        if _GIT_RE.search(msg):  # Windows의 Claude Code가 Git Bash를 찾지 못함
            raise NotAvailable(GIT_NEEDED + f" ({eventlog.outside_text(msg[:160])})")
        if _LOGIN_RE.search(msg):
            raise NotAvailable(f"Claude Code에 로그인되어 있지 않습니다: {msg}")
        if _LIMIT_RE.search(msg):
            raise Paused(f"Claude Code 사용 한도: {msg}", _reset_seconds(msg) or 300)
        raise CardError(f"claude 실행 오류: {msg}")
    if data.get("is_error") or data.get("subtype") not in (None, "success"):
        said = str(data.get("result") or "")[:300]
        msg = eventlog.outside_text(said) if said else str(data.get("subtype") or "오류")[:300]
        status = data.get("api_error_status")
        if _LOGIN_RE.search(msg) or status in (401, 403):
            raise NotAvailable(f"Claude Code 인증 오류: {msg}")
        if status in (429, 529) or _LIMIT_RE.search(msg):
            raise Paused(f"Claude Code 사용 한도·과부하: {msg}", _reset_seconds(msg) or 300)
        if isinstance(status, int) and status >= 500:
            raise Paused(f"API 서버 오류({status})", 120)
        failed = CardError(f"Claude Code 오류: {msg}", equiv_usd=float(data.get("total_cost_usd") or 0.0))
        failed.status_code = status  # 이벤트 로그의 지문: 상태 번호가 다르면 다른 원인
        raise failed
    so = data.get("structured_output")
    if not isinstance(so, dict):
        try:
            so = json.loads(data.get("result") or "")
        except (json.JSONDecodeError, TypeError):
            raise CardError("구조화 출력이 없음", equiv_usd=float(data.get("total_cost_usd") or 0.0))
    used = list((data.get("modelUsage") or {}).keys())
    return CCReply(so, used[0] if used else model, float(data.get("total_cost_usd") or 0.0), data.get("usage") or {})

"""자기 점검·라이선스, 삭제·초기화, API 키·Claude 로그인, 로그, 이미지 넣기."""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from app import applog
from app.claude_setup import find_claude
from app.service import _base
from app.service import _extract
from app.service import _fonts
from app.service import _settings


def self_check() -> dict:
    """설치(exe) 점검: 글꼴·라이브러리·한글 그리기가 되는지. {"ok": bool, ...}."""
    import pymupdf

    from app.typeset import ROOT, TextStyle, finalize, typeset_region

    from app import font_files, settings

    out: dict = {"root": str(ROOT), "data_dir": str(_settings.data_dir()), "frozen": settings.is_frozen()}
    fonts = _fonts.font_choices()
    out["fonts"] = len(fonts)
    libs = {}
    for name in ("pymupdf", "cv2", "numpy", "openpyxl", "PIL", "anthropic", "fontTools"):
        try:
            m = __import__(name)
            libs[name] = getattr(m, "__version__", getattr(m, "VersionBind", "ok"))
        except Exception as e:  # noqa: BLE001
            libs[name] = f"없음: {e}"
    out["libs"] = libs
    try:
        doc = pymupdf.open()
        page = doc.new_page(width=200, height=100)
        ff = font_files.resolve(fonts[0]["file"] if fonts else "fonts/notosanskr/NotoSansKR-Regular.ttf")
        r = typeset_region(page, (10, 10, 190, 60), "한글 점검", TextStyle(font_file=str(ff), size_pt=10))
        finalize(doc)
        data = doc.tobytes()
        text = pymupdf.open(stream=data, filetype="pdf")[0].get_text()
        out["typeset"] = bool(r.drawn and "한글점검" in "".join(text.split()))
    except Exception as e:  # noqa: BLE001
        out["typeset"] = f"실패: {e}"
    out["engine"] = _settings.engine_status()
    out["release_notes"] = bool(release_notes()) and bool(release_notes("features"))
    out["license"] = "BEER-WARE" in license_text() and "AGPL" in license_text()
    from app import parallel

    # 글자 지우기·한글 넣기 동시 처리: 작업 프로세스가 뜨는지 (안 되면 한 프로세스로 하지만 느리다 — 빌드가 잘못된 것이므로 점검 실패로 본다).
    # 동시 처리를 끈 환경(테스트)이면 None: 점검하지 않는다
    out["parallel"] = parallel.self_check()
    out["font_pack"] = font_files.pack_status()  # 글꼴 묶음은 따로 설치하므로 점검 실패로 보지 않는다
    out["ok"] = bool(out["fonts"]) and out["typeset"] is True and out["release_notes"] and out["license"] and out["parallel"] is not False and not any(
        str(v).startswith("없음") for v in libs.values())
    return out


def license_text() -> str:
    """도움말 > 라이선스: 이 프로그램의 라이선스(Beerware)와 제3자 구성 요소 고지 (마크다운). 없으면 ''."""
    from app import release_notes as rn

    return rn.license_text()


def release_notes(kind: str = "full") -> str:
    """사용자용 릴리스 노트 글 (최신이 위). kind: "features" 고객용(새 기능만) / "full" 전체(바뀐 점·고친 점·개발 사항까지).
    없거나 읽지 못하면 ''."""
    from app import release_notes as rn

    return rn.load(kind=kind)


# ---------------------------------------------------------------- 화면용: 지우기(휴지통) — 프로젝트·그룹·파일
TRASH_INFO = ".info"  # .trash/.info/<휴지통 이름>.json: 원래 자리 (되살리기용). 이 기록이 없는 예전 것은 되살리지 못한다
TRASH_KINDS = {"project": "프로젝트", "game": "게임", "group": "그룹", "file": "파일", "output": "작업 결과",
               "excel": "예전 엑셀"}


def _to_trash(path: Path, root: Path, label: str, kind: str = "", title: str = "", project: Path | None = None) -> Path:
    """완전히 지우지 않고 데이터 폴더의 .trash/<시각>-<이름>으로 옮긴다 (되살릴 수 있게).
    원래 자리·종류·보일 이름은 .trash/.info/<이름>.json에 남긴다 (list_trash·restore_trash)."""
    path = Path(path).resolve()
    trash = Path(root).resolve() / ".trash"
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}"
    n = 1
    while dest.exists():
        n += 1
        dest = trash / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}-{n}"
    shutil.move(str(path), str(dest))
    try:
        from app import jsonio

        (trash / TRASH_INFO).mkdir(exist_ok=True)
        try:  # 데이터 폴더 안이면 상대 경로로 (폴더를 옮기거나 드라이브 문자가 바뀌어도 지금 데이터 폴더로 되살리게)
            orig = path.relative_to(trash.parent).as_posix()
        except ValueError:
            orig = str(path)
        jsonio.write_json(trash / TRASH_INFO / f"{dest.name}.json", {
            "original": orig, "kind": kind, "title": title or path.name,
            "project": str(Path(project).resolve()) if project else "",
            "deleted_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    except OSError:  # 기록을 못 남겨도 옮기기는 끝났다 (되살리기 목록에서 ‘원래 자리 모름’으로 보인다)
        applog.log.debug("휴지통 기록을 남기지 못함: %s", dest, exc_info=True)
    return dest


def list_trash(root: Path | str | None = None) -> list[dict]:
    """데이터 폴더 휴지통(.trash)의 항목 (최근 것이 위). 항목마다
    {"path", "name", "kind", "kind_label", "title", "original", "deleted_at", "restorable": bool, "why": 되살릴 수 없는 이유}."""
    from app import workspace

    trash = Path(root or workspace.DEFAULT_ROOT).resolve() / ".trash"
    if not trash.is_dir():
        return []
    out = []
    for p in trash.iterdir():
        if p.name.startswith("."):
            continue
        meta = {}
        f = trash / TRASH_INFO / f"{p.name}.json"
        if f.exists():
            try:
                meta = workspace.read_json(f) or {}
            except (OSError, ValueError):
                meta = {}
        orig = meta.get("original", "")
        if orig and not Path(orig).is_absolute():
            orig = str(trash.parent / orig)
        why = _restore_problem(Path(orig), meta) if orig else "예전 버전에서 지운 것이라 원래 자리를 모릅니다"
        kind = meta.get("kind", "")
        out.append({"path": str(p), "name": p.name, "kind": kind, "kind_label": TRASH_KINDS.get(kind, "기타"),
                    "title": meta.get("title") or p.name, "original": orig,
                    "deleted_at": meta.get("deleted_at") or time.strftime("%Y-%m-%d %H:%M:%S",
                                                                          time.localtime(p.stat().st_mtime)),
                    "restorable": not why, "why": why})
    out.sort(key=lambda e: e["deleted_at"], reverse=True)
    return out


def _restore_problem(orig: Path, meta: dict) -> str:
    """되살릴 수 없으면 그 이유, 되살릴 수 있으면 ''."""
    if orig.exists():
        return "원래 자리에 같은 이름이 이미 있습니다 (새로 만든 것)"
    if not orig.parent.exists():
        up = {"group": "프로젝트", "file": "그룹", "output": "파일"}.get(meta.get("kind", ""), "원래 폴더")
        return f"들어갈 {up}가 없습니다 (먼저 그것을 되살리세요)"
    return ""


def restore_trash(entry: Path | str) -> dict:
    """휴지통 항목을 원래 자리로 되돌린다. 돌려줌 {"original": 경로, "kind", "title", "note": 알릴 말}.
    파일·그룹을 되살리면 카드를 새로 넣은 것과 같으므로 그 프로젝트를 ‘추출 중’으로 되돌린다 (용어집·번역 캐시는 남음)."""
    from app import workspace

    p = Path(entry).resolve()
    trash = p.parent
    if trash.name != ".trash" or not p.exists():
        raise FileNotFoundError(f"휴지통 항목이 없습니다: {p}")
    rows = [e for e in list_trash(trash.parent) if Path(e["path"]).resolve() == p]
    if not rows:
        raise FileNotFoundError(f"휴지통 항목이 없습니다: {p}")
    e = rows[0]
    if not e["restorable"]:
        raise ValueError(e["why"])
    orig = Path(e["original"])
    with workspace.OUTPUT_LOCK:  # 결과 폴더(cleared/ 등)를 되살릴 때 다른 작업이 바꿔 넣는 중이 아니게
        if orig.exists():
            raise ValueError("원래 자리에 같은 이름이 이미 있습니다 (새로 만든 것)")
        shutil.move(str(p), str(orig))
    try:  # 여기부터는 실패해도 되살리기는 끝났다 (기록 파일 지우기·프로젝트 상태 되돌리기)
        (trash / TRASH_INFO / f"{p.name}.json").unlink(missing_ok=True)
        note = _after_restore(e["kind"], orig)
    except (OSError, ValueError, KeyError):
        applog.log.warning("되살린 뒤 정리를 마치지 못함: %s", orig, exc_info=True)
        note = "되살렸지만 프로젝트 상태를 고치지 못했습니다 (프로젝트를 다시 열어 보세요)."
    return {"original": str(orig), "kind": e["kind"], "title": e["title"], "note": note}


def _after_restore(kind: str, orig: Path) -> str:
    """되살린 뒤: 파일·그룹이면 그 프로젝트를 ‘추출 중’으로 (카드를 새로 넣은 것과 같다). 알릴 말을 돌려준다."""
    from app import workspace

    note = ""
    if kind in ("group", "file"):
        info = workspace.project_of(orig) if kind == "file" else None
        if info is None:
            try:
                info = workspace.load_project_info(orig.parent.parent)
            except (OSError, ValueError, KeyError):
                info = None
        if info is not None and _extract.back_to_extracting(info):
            note = "카드가 다시 들어와 프로젝트를 ‘추출 중’으로 되돌렸습니다 (용어집·번역은 남아 있습니다)."
    elif kind == "game":
        note = "이 게임의 프로젝트는 ‘추출 중’ 상태로 남아 있을 수 있습니다 (② 원문 확인부터 다시 이어 가세요)."
    return note


def delete_project(project_dir: Path | str) -> Path:
    """프로젝트 폴더를 휴지통(.trash)으로. 게임 용어집·아이콘 사전(games/)은 그대로 둔다."""
    from app import workspace

    info = workspace.load_project_info(project_dir)
    return _to_trash(info.dir, info.dir.parent.parent, f"project-{info.dir.name}", "project", info.name)


def delete_game(game: Path | str, root: Path | None = None, with_projects: bool = False) -> Path:
    """게임 폴더(games/<게임>: 용어집·아이콘 사전·검수 엑셀)를 휴지통(.trash)으로. 게임 이름이나 폴더 경로를 받는다.
    with_projects=True면 그 게임의 프로젝트도 모두 휴지통으로 옮긴다 (아니면 프로젝트는 그대로).
    마지막으로 연 프로젝트가 이 게임 것이면 설정에서 지운다. 게임 폴더가 옮겨진 휴지통 경로를 돌려준다."""
    from app import settings, workspace

    root = Path(root) if root else workspace.DEFAULT_ROOT
    g = Path(game)
    if g.is_dir() and (g / "game.json").exists():
        gdir = g.resolve()
        root = gdir.parent.parent
        name = workspace.read_json(gdir / "game.json").get("name", gdir.name)
    else:
        name = str(game)
        gdir = workspace.game_dir(name, root).resolve()
        if not (gdir / "game.json").exists():
            raise FileNotFoundError(f"게임 폴더가 없습니다: {name}")
    mine = [p for p in workspace.list_projects(root) if p["game"] == name]
    gone = {Path(p["dir"]).resolve() for p in mine}
    if with_projects:
        for p in mine:
            delete_project(p["dir"])
    dest = _to_trash(gdir, root, f"game-{gdir.name}", "game", name)
    if not with_projects:  # 남은 프로젝트: 용어집·아이콘 사전이 없어졌으니 ‘용어집 확정·번역 끝’ 상태가 맞지 않는다
        for p in mine:
            try:
                _extract.back_to_extracting(workspace.load_project_info(p["dir"]))
            except (OSError, ValueError, KeyError):
                pass
    s = settings.load()
    if s.last_project:
        lp = Path(s.last_project)
        if with_projects and lp.resolve() in gone or not lp.exists():
            s.last_project = ""
            settings.save(s)
    return dest


RESET_LABEL = {"extract": "추출", "cleared": "지운 카드", "translated": "한글 카드"}
RESET_WHAT = {
    "all":("extract", "cleared", "translated"),  # 글자 추출부터 다시
    "output": ("cleared", "translated"),  # 지운 카드·한글 카드만 다시
}


def reset_files(project_dir: Path | str, files: list | None = None, what: str = "output") -> dict:
    """초기화: 고른 파일(없으면 전체)의 작업 결과를 휴지통(.trash)으로 옮긴다. 파일·영역·뺄 쪽 설정은 그대로.
    (삭제와 다름: 삭제는 그룹·파일 자체를 프로젝트에서 뺀다.)
    what="all"이면 추출 결과까지 -> 프로젝트 상태를 ‘추출 중’으로 되돌린다. 돌려준다 {"moved": [...], "files": n}."""
    from app import workspace

    if what not in RESET_WHAT:
        raise ValueError(f"모르는 초기화: {what}")
    info = workspace.load_project_info(project_dir)
    root = workspace.data_root(info)
    moved = []
    fds = _extract.scoped_file_dirs(info, None, files)
    from app.service import _translate_erase

    for fd in fds:
        _translate_erase.set_erase_paused(fd, True)  # 비운 뒤 뒤에서 지우기가 바로 다시 지우지 않게 (⑥ 한글 넣기·‘글자 지우기…’를 누르면 풀림)
        for sub in RESET_WHAT[what]:
            d = fd / sub
            with workspace.OUTPUT_LOCK:  # 다른 작업이 결과 폴더를 바꿔 넣는 중이면 끝난 뒤에 옮긴다
                if not d.exists():
                    continue
                moved.append(str(_to_trash(d, root, f"{info.name}-{fd.parent.parent.name}-{fd.name}-{sub}", "output",
                                           f"{info.name} · {workspace.file_key(fd)} · {RESET_LABEL[sub]}", info.dir)))
    if what == "all" and fds and info.status != "extracting":
        workspace.set_status(info, "extracting")
    return {"moved": moved, "files": len(fds)}


def rename_group(project_dir: Path | str, old: str, new: str) -> Path:
    """그룹 이름을 바꾼다 (새 그룹 폴더). 검수 엑셀은 다시 만들기 전까지 예전 이름으로도 찾는다."""
    from app import workspace

    return workspace.rename_group(workspace.load_project_info(project_dir), old, new)


def delete_group(project_dir: Path | str, group: str) -> Path:
    """그룹(영역 템플릿과 그 안의 파일 결과)을 휴지통으로."""
    from app import workspace

    info = workspace.load_project_info(project_dir)
    gdir = workspace.group_dir(info, group)
    if not (gdir / "group.json").exists():
        raise KeyError(f"그룹이 없습니다: {group}")
    dest = _to_trash(gdir, info.dir.parent.parent, f"group-{info.dir.name}-{gdir.name}", "group",
                     f"{info.name} · {group}", info.dir)
    if not workspace.file_dirs(info):  # 파일이 하나도 남지 않으면 처음부터
        _extract.back_to_extracting(info)
    return dest


def delete_file(file_dir: Path | str) -> Path:
    """그룹에서 파일 하나(원본 사본·추출·지운 카드·한글 카드)를 휴지통으로. 원래 PDF는 건드리지 않는다."""
    from app import workspace

    fd = Path(file_dir).resolve()
    info = workspace.project_of(fd)
    if info is None or fd.parent.name != "files":
        raise ValueError(f"그룹 안의 파일 폴더가 아닙니다: {fd}")
    dest = _to_trash(fd, info.dir.parent.parent, f"file-{info.dir.name}-{fd.parent.parent.name}-{fd.name}", "file",
                     f"{info.name} · {workspace.file_key(fd)}", info.dir)
    if not workspace.file_dirs(info):  # 파일이 하나도 남지 않으면 처음부터
        _extract.back_to_extracting(info)
    return dest


# ---------------------------------------------------------------- 화면용: 로그인 (Claude 구독 / API 키)
def api_key_info() -> dict:
    """{"has_key", "source", "masked"}: 키 값 자체는 돌려주지 않는다."""
    from app.credentials import masked
    from app.extract import api_key_source

    k, src = api_key_source()
    return {"has_key": bool(k), "source": src, "masked": masked(k)}


def set_api_key(key: str, *, validate: bool = True, client_factory=None) -> tuple[bool, str]:
    """API 키를 확인한 뒤 암호화해 저장한다. (성공, 메시지). validate=False면 확인 없이 저장."""
    from app.credentials import save_api_key
    from app.extract import make_client

    key = (key or "").strip()
    if not key.startswith("sk-"):
        return False, "Claude API 키 형식이 아닙니다 (sk-ant-… 로 시작)"
    if validate:
        try:
            client = (client_factory or make_client)(key)
            client.models.list(limit=1)  # 토큰을 쓰지 않는 확인
        except Exception as e:  # noqa: BLE001
            msg = str(getattr(e, "message", e))
            if "401" in msg or "authentication" in msg.lower() or "invalid" in msg.lower():
                return False, "키가 맞지 않습니다 (인증 실패)"
            return False, f"키를 확인하지 못했습니다: {msg[:200]}"
    save_api_key(key)
    return True, "Claude API 키를 확인하고 이 컴퓨터에 암호화해 저장했습니다"


def clear_api_key() -> None:
    from app.credentials import delete_api_key

    delete_api_key()


def claude_login_status(check: bool = False, runner=None) -> dict:
    """Claude Code(구독) 상태: {"installed", "logged_in": True/False/None, "message"}.
    check=True면 아주 짧은 요청(Haiku)을 한 번 보내 로그인을 확인한다 (사용량이 조금 든다)."""
    from app.extract import Paused
    from app.extract_cc import CardError, ClaudeCodeClient, NotAvailable

    exe = find_claude()
    if not exe and runner is None:
        return {"installed": False, "logged_in": False,
                "message": "Claude Code가 설치되어 있지 않습니다 (claude 명령 없음)"}
    if not check:
        return {"installed": True, "logged_in": None, "message": "Claude Code를 찾았습니다 (로그인 확인 전)"}
    try:
        client = ClaudeCodeClient(exe=exe or "claude", runner=runner)
        client.ask_json("Reply with ok=true.", {"type": "object", "properties": {"ok": {"type": "boolean"}},
                                                "required": ["ok"], "additionalProperties": False},
                        "claude-haiku-5-5", "You are a health check.", _settings.data_dir() / "work" / "login-check")
    except NotAvailable as e:
        if "Git for Windows" in str(e):
            return {"installed": True, "logged_in": False, "message": str(e)[:300]}
        return {"installed": True, "logged_in": False,
                "message": f"로그인되어 있지 않습니다 — ‘로그인 창 열기’에서 로그인하세요 ({str(e)[:160]})"}
    except Paused as e:
        return {"installed": True, "logged_in": True, "message": f"로그인됨 (지금은 사용 한도: {e.reason[:120]})"}
    except CardError as e:
        return {"installed": True, "logged_in": None, "message": f"확인하지 못했습니다: {str(e)[:200]}"}
    return {"installed": True, "logged_in": True, "message": "Claude에 로그인되어 있습니다"}


def launch_claude_login() -> None:
    """새 터미널 창에서 claude를 띄운다 (사용자가 /login 으로 로그인)."""
    import subprocess
    import sys

    exe = find_claude()
    if not exe:
        raise OSError("Claude Code가 설치되어 있지 않습니다 — ‘Claude Code 설치’를 누르세요")
    if sys.platform == "win32":
        guide = ("echo ===== Claude 로그인 ===== & "
                 "echo  처음이면 안내가 차례로 나옵니다: 글자 색은 아무거나 Enter, "
                 "로그인 방법은 Claude account with subscription 을 골라 Enter, 브라우저에서 승인. & "
                 "echo  코드를 붙여 넣으라고 하면 브라우저의 코드를 복사해 마우스 오른쪽 클릭 후 Enter. & "
                 "echo  안내 없이 바로 ^> 입력 칸이 나오면 /login 을 입력하고 Enter. & "
                 "echo  로그인이 끝나면 이 창을 닫고 CardTranslater에서 [로그인 확인]을 누르세요. & echo.")
        subprocess.Popen(["cmd", "/c", "start", "Claude 로그인", "cmd", "/k", f'{guide} & "{exe}"'])
    else:
        subprocess.Popen(["x-terminal-emulator", "-e", exe])


def install_claude_code(progress: _base.ProgressFn = _base._noop, cancel: _base.CancelToken | None = None) -> str:
    """Claude Code가 없으면 Node.js(없을 때만, 사용자 폴더)와 Claude Code(npm)를 설치한다. claude 경로를 돌려준다.
    실패하면 claude_setup.SetupError (메시지는 그대로 보여 줘도 된다)."""
    from app import claude_setup

    def say(stage, done, total, message):
        progress(_base.ProgressEvent(stage, done, total, message))

    return claude_setup.install_claude_code(say, cancel)


def start_logging() -> Path:
    """동작 로그를 열고 시작 정보(버전·Windows·데이터 폴더·엔진·Claude Code 위치)를 남긴다. 로그 파일 경로."""
    from app import applog, eventlog, settings

    path = applog.setup()
    extra = {"data_dir": str(_settings.data_dir()), "engine": _settings.engine_status(), "claude": find_claude()}
    applog.log_startup(extra)
    extra["settings"] = settings.logged_values(vars(settings.load()))
    eventlog.start("gui", extra)  # 기계 분석용 이벤트 로그 (scripts/events.py)
    return path


def log_folder() -> Path:
    """동작 로그 폴더 (테스트하는 사람이 보내 줄 파일)."""
    from app import applog

    return Path(applog._state["file"]).parent if applog._state.get("file") else applog.log_dir()


def log_job_time(name: str, secs: float, state: str) -> None:
    """화면 작업 하나가 끝날 때 사이클 시간표 한 줄 (‘[시간] 작업 ① 글자 추출 …’)."""
    applog.log_job_time(name, secs, state)


def timing_report(text: str | None = None, last: int = 400) -> str:
    """로그의 단계별 시간만 모은 표 (오래된 것부터). text를 주면 그 로그 글에서 (명령줄 log-times)."""
    return applog.timing_report(text, last=last)


def export_logs(dest: Path) -> Path:
    """최근 이틀의 로그(이벤트 로그 포함)와 환경 정보(버전·Windows·엔진·Claude Code 위치)를 zip 하나로 묶는다.
    API 키는 가린다."""
    from app import applog

    extra = {"data_dir": str(_settings.data_dir()), "engine": _settings.engine_status(), "claude": find_claude()}
    return applog.export(Path(dest), extra)


def set_engine(engine: str) -> None:
    """로그인 방식(엔진)만 바꾼다: claude-code(Claude 구독) | api(API 키) | gemini(Gemini API 키)."""
    from app import settings

    s = settings.load()
    s.engine = engine
    settings.save(s)


# ---------------------------------------------------------------- 이미지(JPG·PNG) 카드 넣기 (F27)
@dataclass
class ImageAddResult:
    group: str
    file_dir: Path | None
    pages: int = 0
    warnings: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    has_regions: bool = False


def image_preview(image: Path | str, cols: int = 1, rows: int = 1, card_mm: tuple[float, float] | None = None,
                  max_px: int = 900, dpi: float | None = None, from_pdf: bool = False) -> tuple[bytes, dict]:
    """자를 자리를 표시한 미리 보기 PNG와 {"cards", "gutters_found", "warnings", "size", "card_px", "card_mm"(자른 카드
    크기 (가로, 세로) mm, 해상도를 모르면 None), "dpi"(모르면 None)}. card_mm: 사람이 정한 카드 크기 — 그 크기의 카드로
    다시 찾는다 (파일에 해상도가 없는 그림이면 자리는 그대로 두고 해상도만 구한다: "dpi_from_size"가 True).
    dpi: 이미 알려 준 해상도. from_pdf: pdf_sheet_images로 그린 그림."""
    from app import images

    png, cut = images.preview_png(image, cols, rows, max_px=max_px, card_mm_size=card_mm, dpi=dpi, from_pdf=from_pdf)
    return png, {"cards": len(cut.boxes), "gutters_found": cut.gutters_found, "warnings": cut.warnings,
                 "size": cut.size, "card_px": images.card_px(cut), "card_mm": images.card_mm(cut),
                 "dpi": cut.dpi if cut.dpi_known else None,
                 "dpi_from_size": images.known_dpi(image, from_pdf) is None}


def sheet_card_px(image: Path | str, cols: int = 1, rows: int = 1, boxes: list | None = None) -> tuple[float, float]:
    """이미지에서 찾은 카드의 (가로, 세로) px. boxes: 사람이 그린 카드 자리. 카드를 못 찾으면 ValueError."""
    from app import images

    return images.sheet_card_px(image, cols, rows, boxes)


def dpi_from_card(card_px: tuple[float, float], card_mm: tuple[float, float]) -> float:
    """카드의 픽셀 크기와 실제 크기(mm)로 구한 해상도. 서로 맞지 않으면 ValueError (까닭은 화면에 그대로)."""
    from app import images

    return images.dpi_from_card(card_px, card_mm)


def card_size_dpis(files: list, card_mm: tuple[float, float], cols: int = 1, rows: int = 1,
                   boxes: dict | None = None) -> tuple[dict[str, float], list[str]]:
    """해상도를 모르는 이미지들의 해상도를 실제 카드 크기로 구한다: ({경로: dpi}, 알릴 말). 맞지 않으면 ValueError."""
    from app import images

    return images.card_size_dpis(files, card_mm, cols, rows, boxes)


def image_display(image: Path | str, max_px: int = 1600) -> tuple[bytes, tuple[int, int], float]:
    """수동으로 카드 자리를 그릴 때 보여 줄 그림: (PNG, 원본 크기 (w, h), 축소 배율). 화면 px / 배율 = 원본 px."""
    from app import images

    return images.display_png(image, max_px)


def card_reading_order(boxes: list) -> list:
    """카드 상자를 PDF 쪽 순서(위 줄부터, 줄 안에서는 왼쪽부터)로."""
    from app import images

    return images.reading_order(boxes)


def pdf_page_count(pdf: Path | str) -> int:
    """PDF 파일의 쪽 수 (열 수 없으면 0)."""
    import pymupdf

    try:
        with pymupdf.open(pdf) as doc:
            return doc.page_count
    except Exception:  # noqa: BLE001 - 깨진 PDF는 넣을 때 따로 알린다
        return 0


def pdf_sheet_images(pdf: Path | str, out_dir: Path | str, pages: list[int] | None = None) -> list[Path]:
    """한 쪽에 카드가 여러 장인 PDF: 쪽마다 PNG로 바꿔 out_dir에 둔다 (이미지 시트처럼 배열·수동으로 자르려고).
    pages: 그 쪽(1부터)만 (None = 모든 쪽)."""
    from app import images

    return images.pdf_to_images(pdf, out_dir, pages=pages)


def file_dpi(path: Path | str) -> tuple[float | None, int]:
    """파일 넣기 창에 보일 해상도: (dpi 또는 None, 쪽 수). 이미지는 파일에 적힌 dpi
    (None = 적혀 있지 않거나 믿을 수 없어 모름), PDF는 첫 쪽이 스캔 그림 한 장이면 그 해상도
    (None = 스캔 그림이 아님)."""
    from app import images

    if Path(path).suffix.lower() == ".pdf":
        n, dpi = images.pdf_info(path)
        return dpi, n
    return images.known_dpi(path), 1


def _layouts(sheets: list, imgs: list[Path], names: list[str]) -> list[dict]:
    """file.json에 남길 배치. 파일 이름은 사본 이름으로 (다른 폴더의 같은 이름은 사본이 1_2.png가 된다)."""
    kept = {str(f): nm for f, nm in zip(imgs, names)}
    return [{**c.layout(), "file": kept.get(c.source, Path(c.source).name)} for c in sheets]


def add_images(project_dir: Path | str, files: list, group: str, *, cols: int = 1, rows: int = 1,
               name: str | None = None, new_group: bool = False,
               regions_from: Path | str | None = None, boxes: dict | None = None,
               origin_pdf: Path | str | None = None, card_mm: tuple[float, float] | None = None,
               dpis: dict | None = None) -> ImageAddResult:
    """이미지 여러 장을 카드 한 장이 한 쪽인 PDF 하나로 바꿔 그룹에 넣는다 (파일 이름 name, 없으면 첫 이미지 이름).
    한 이미지에 카드가 가로 cols × 세로 rows로 놓여 있으면 잘라서 넣는다. 원본 이미지는 source/images/에 사본을 둔다.
    boxes: 수동으로 영역 지정 {이미지 경로: [(x0, y0, x1, y1) 원본 px, …]} (있으면 cols·rows 대신).
    origin_pdf: 이미지가 PDF 쪽을 그린 것(pdf_sheet_images)이면 그 PDF. 사본을 source/images/에 함께 둔다.
    card_mm: 사람이 정한 카드 크기 (가로, 세로) mm — 배열 자르기에서 그 크기의 카드로 찾는다 (다시 자를 때도 쓰려고 남긴다).
    dpis: 파일에 해상도가 없는 이미지의 해상도 {이미지 경로: dpi} (card_size_dpis). 없으면 ‘알 수 없음’으로 남는다."""
    import tempfile

    from app import images, workspace

    info = workspace.load_project_info(project_dir)
    imgs = [Path(f) for f in files if images.is_image(f)]
    skipped = [f"{Path(f).name}: 이미지가 아님" for f in files if not images.is_image(f)]
    if not imgs:
        raise ValueError("넣을 이미지가 없습니다 (JPG·PNG·WEBP·BMP·TIFF)")
    stem = (name or imgs[0].stem).strip()
    with tempfile.TemporaryDirectory() as td:
        pdf = Path(td) / f"{stem}.pdf"
        res = images.images_to_pdf(imgs, pdf, cols, rows, boxes=boxes, dpis=dpis, from_pdf=origin_pdf is not None,
                                   card_mm_size=card_mm if boxes is None else None)
        r = workspace.add_files(info, [pdf], group, new_group=new_group, regions_from=regions_from)
    skipped += r["skipped"]
    if not r["added"]:
        return ImageAddResult(group, None, 0, res.warnings, skipped, r["has_regions"])
    fd = Path(r["added"][0])
    keep = fd / "source" / "images"
    keep.mkdir(parents=True, exist_ok=True)
    # 사본 이름: 다른 폴더의 같은 이름(front/1.png, back/1.png)이 서로 덮지 않게 겹치면 _2, _3을 붙인다
    names: list[str] = []
    for f in imgs:
        nm, k = f.name, 2
        while nm.lower() in {x.lower() for x in names}:
            nm, k = f"{f.stem}_{k}{f.suffix}", k + 1
        names.append(nm)
    pdf_name = None
    if origin_pdf:
        pdf_name, k = Path(origin_pdf).name, 2
        while pdf_name.lower() in {x.lower() for x in names}:
            pdf_name, k = f"{Path(origin_pdf).stem}_{k}{Path(origin_pdf).suffix}", k + 1
    # 설정을 먼저 쓴다: 사본 복사가 중간에 실패해도 나중에 원래 배열로 다시 합칠 정보는 남는다
    settings = workspace.file_settings(fd)
    settings["from_images"] = {"files": names, "cols": cols, "rows": rows,
                               **({"manual": True} if boxes is not None else {}),
                               **({"pdf": pdf_name} if pdf_name else {}),
                               **({"card_mm": [float(card_mm[0]), float(card_mm[1])]}
                                  if card_mm and boxes is None else {}),
                               "sheets": _layouts(res.sheets, imgs, names)}  # 결과를 원래 배열로 다시 합칠 때
    workspace.write_file_settings(fd, settings)
    for f, nm in zip(imgs, names):  # 원본 이미지 사본 (나중에 다시 자를 때·확인용)
        shutil.copyfile(f, keep / nm)
    if origin_pdf:  # source/ 바로 아래에는 카드 PDF 하나만 둔다 (원래 PDF는 images/에)
        shutil.copyfile(origin_pdf, keep / pdf_name)
    if fd is not None:
        _extract.back_to_extracting(workspace.load_project_info(project_dir))  # 새 카드: add_files와 같은 이유
    return ImageAddResult(group, fd, res.pages, res.warnings, skipped, r["has_regions"])


def append_images(file_dir: Path | str, files: list, *, cols: int = 1, rows: int = 1, boxes: dict | None = None,
                  card_mm: tuple[float, float] | None = None, dpis: dict | None = None,
                  progress=None, cancel=None) -> ImageAddResult:
    """add_images로 넣은 파일에 시트 이미지를 더 잘라 카드를 뒤에 붙인다 (파일 넣기: 첫 시트만 먼저 넣어 영역 지정 창을
    열고, 나머지 시트는 뒤에서 이것으로 붙인다). 모든 시트를 다 자른 뒤 카드 PDF를 한 번에 바꾼다: 중간에 취소하면
    아무것도 붙이지 않는다 (반쯤 붙은 파일이 남지 않게). 원본 이미지 사본·원래 배열 정보(from_images)도 이어 적는다."""
    import os
    import tempfile
    import time

    import pymupdf

    from app import images, workspace
    from app.progress import noop

    fd = Path(file_dir)
    progress = progress or noop
    imgs = [Path(f) for f in files if images.is_image(f)]
    skipped = [f"{Path(f).name}: 이미지가 아님" for f in files if not images.is_image(f)]
    group = workspace.read_json(fd.parents[1] / "group.json")["name"]
    if not imgs:
        return ImageAddResult(group, fd, 0, [], skipped)
    src = sorted((fd / "source").glob("*.pdf"))
    if not src:
        raise ValueError(f"{fd.name}: 카드 PDF가 없습니다")
    warnings: list[str] = []
    sheets = []
    from_pdf = bool((workspace.file_settings(fd).get("from_images") or {}).get("pdf"))
    with tempfile.TemporaryDirectory() as td:
        parts = []
        norm = {str(Path(k)): v for k, v in (boxes or {}).items()}
        for i, f in enumerate(imgs):
            if cancel is not None:
                cancel.check()
            if boxes is not None and norm.get(str(f)) == []:  # 수동: 카드 자리를 그리지 않은 시트는 넣지 않는다
                continue
            progress(_base.ProgressEvent("import", i, len(imgs), f"카드 자르는 중: {f.name} ({i + 1}/{len(imgs)})"))
            res = images.images_to_pdf([f], Path(td) / f"part{i:04d}.pdf", cols, rows, boxes=boxes,
                                       dpis=dpis, from_pdf=from_pdf, card_mm_size=card_mm if boxes is None else None)
            parts.append(res.pdf)
            sheets += res.sheets
            warnings += res.warnings
        if cancel is not None:
            cancel.check()
        progress(_base.ProgressEvent("import", len(imgs), len(imgs), "카드 PDF에 붙이는 중"))
        tmp = Path(td) / "merged.pdf"
        if not parts:
            return ImageAddResult(group, fd, 0, warnings, skipped)
        with pymupdf.open(src[0]) as doc:
            before = doc.page_count
            for p in parts:
                with pymupdf.open(p) as part:
                    doc.insert_pdf(part)
            added = doc.page_count - before
            doc.save(tmp, garbage=3, deflate=True)
        for k in range(120):  # 화면이 그 쪽을 그리려고 잠깐 열고 있으면 바꾸지 못한다: 30초까지 기다려 다시
            try:
                os.replace(tmp, src[0])
                break
            except PermissionError:
                if k == 119:
                    raise
                time.sleep(0.25)
    keep = fd / "source" / "images"
    keep.mkdir(parents=True, exist_ok=True)
    settings = workspace.file_settings(fd)  # 붙이는 동안 화면이 쓴 값(뺄 쪽 등)을 덮지 않게 지금 다시 읽는다
    fi = dict(settings.get("from_images") or {"files": [], "cols": cols, "rows": rows, "sheets": []})
    names = list(fi.get("files") or [])
    new_names = []
    for f in imgs:
        nm, k = f.name, 2
        while nm.lower() in {x.lower() for x in names + new_names}:
            nm, k = f"{f.stem}_{k}{f.suffix}", k + 1
        new_names.append(nm)
    fi["files"] = names + new_names
    fi["sheets"] = list(fi.get("sheets") or []) + _layouts(sheets, imgs, new_names)
    settings["from_images"] = fi
    workspace.write_file_settings(fd, settings)
    for f, nm in zip(imgs, new_names):
        shutil.copyfile(f, keep / nm)
    _extract.back_to_extracting(workspace.load_project_info(fd.parents[3]))  # 새 카드: add_images와 같은 이유
    return ImageAddResult(group, fd, added, warnings, skipped)


# ---------------------------------------------------------------- 이미지 시트 다시 자르기
RECUT_TOL_PX = 3  # 카드 꼭짓점이 이 px 넘게 움직여야 ‘다르게 잘림’


@dataclass
class RecutCheck:
    can: bool  # 다시 자를 수 있는 파일인가
    reason: str = ""  # 못 하는 까닭 (화면에 그대로)
    changed: bool = False  # 지금 방식으로 자르면 카드 자리가 달라지나
    moved_px: int = 0  # 가장 많이 움직인 카드 꼭짓점 (원본 이미지 px)
    cards_before: int = 0
    cards_after: int = 0
    image: str = ""  # 다시 자르기 화면에서 미리 볼 원본 이미지 (첫 장)
    cols: int = 1
    rows: int = 1
    card_mm: tuple[float, float] | None = None  # 이 크기의 카드로 다시 자른다 (None = 자동으로 찾음)
    dpis: dict[str, float] = field(default_factory=dict)  # 원본 이미지 이름 -> 다시 자를 때 쓸 해상도 (모르는 것은 없음)
    from_pdf: bool = False  # 원본 이미지가 PDF 쪽을 그린 것
    dpi: float | None = None  # 첫 이미지의 지금 해상도 (모르면 None)
    notes: list[str] = field(default_factory=list)  # 알릴 말 (새 크기가 맞지 않아 해상도를 그대로 둔 그림)
    new_dpi: float | None = None  # 다시 자르면 바뀔 해상도 (그대로면 None)


def _recut_sources(fd: Path) -> tuple[dict, list[Path], Path | None]:
    """(from_images 설정, 원본 이미지 사본 목록, 원래 PDF 사본 또는 None)."""
    from app import workspace

    fi = workspace.file_settings(fd).get("from_images") or {}
    keep = fd / "source" / "images"
    imgs = [keep / n for n in fi.get("files", [])]
    pdf = keep / fi["pdf"] if fi.get("pdf") else None
    return fi, imgs, pdf


def recut_check(file_dir: Path | str, card_mm: tuple[float, float] | None | str = "saved") -> RecutCheck:
    """이미지 시트로 넣은 파일을 지금 자르는 방식으로 다시 자르면 카드 자리가 달라지는지 본다 (파일은 바꾸지 않는다).
    예전 버전에서 잘못 잘린 파일을 찾을 때 쓴다 (1.21.1 붙은 시트 고침 등).
    card_mm: 카드 크기 (가로, 세로) mm로 다시 찾기. "saved"(기본)면 넣을 때 정한 크기(없으면 자동), None이면 자동."""
    from app import images
    from app.service import _translate_erase  # _translate_erase가 이 모듈을 불러 위에서 부르지 않는다

    fd = Path(file_dir)
    fi, imgs, _pdf = _recut_sources(fd)
    if not fi:
        return RecutCheck(False, "이미지(JPG·PNG 등)로 넣은 파일만 다시 자를 수 있습니다")
    if fi.get("manual"):
        return RecutCheck(False, "카드 자리를 직접 그려 넣은 파일입니다. 다시 그리려면 파일을 삭제하고 다시 넣으세요")
    _owner, members = _translate_erase.sheet_family(fd)
    if len(members) > 1:
        return RecutCheck(False, "쪽 일부를 다른 그룹으로 옮긴 파일은 다시 자를 수 없습니다. 파일을 삭제하고 다시 넣으세요")
    missing = [p.name for p in imgs if not p.exists()]
    if not imgs or missing:
        return RecutCheck(False, "원본 이미지 사본이 없습니다 (source/images/): " + ", ".join(missing))
    cols, rows = fi.get("cols", 1), fi.get("rows", 1)
    old = _translate_erase.image_sheet_layouts(fd)
    from_pdf = bool(fi.get("pdf"))
    before = {s["file"]: images.layout_dpi(s, imgs[0].parent, from_pdf) for s in old}
    dpis = {p.name: before.get(p.name) for p in imgs}
    notes: list[str] = []
    blank = [p for p in imgs if images.known_dpi(p, from_pdf) is None]  # 파일에 해상도가 없는 그림
    if card_mm == "saved":
        card_mm = tuple(fi["card_mm"]) if fi.get("card_mm") else None
        if not all(dpis.values()):  # 1.61까지 모르는 해상도를 300으로 보고 정한 크기: 실제 mm가 아니라 쓸 수 없다
            card_mm = None
    elif card_mm and blank:  # 새로 넣은 실제 크기: 파일에 없는 해상도는 그 크기로 다시 구한다
        got, missed = images.card_size_dpis(blank, card_mm, cols, rows)
        dpis.update({p.name: got[str(p)] for p in blank if str(p) in got})  # 맞지 않는 그림은 알던 해상도 그대로
        notes = [f"{n} — 이 그림의 해상도는 그대로 둡니다" for n in missed]
    dpis = {k: v for k, v in dpis.items() if v}
    moved_dpi = next((v for k, v in dpis.items() if before.get(k) is None or abs(v - before[k]) > 0.005 * before[k]), None)
    base = {"image": str(imgs[0]), "cols": cols, "rows": rows, "card_mm": card_mm, "dpis": dpis, "from_pdf": from_pdf,
            "notes": notes, "dpi": before.get(imgs[0].name), "new_dpi": moved_dpi}
    new = []
    for src in imgs:
        dpi = dpis.get(src.name)
        size = images.fit_size_px(src, card_mm, from_pdf)
        for frame in range(len(images.load_images(src))):
            new.append(images.cut_sheet(src, cols, rows, frame=frame, card_size=size, dpi=dpi, from_pdf=from_pdf).layout())
    ob = [b for s in old for b in s.get("boxes", [])]
    nb = [b for s in new for b in s.get("boxes", [])]
    if len(ob) != len(nb):
        return RecutCheck(True, changed=True, cards_before=len(ob), cards_after=len(nb), **base)
    moved = max((abs(int(u) - int(v)) for a, b in zip(ob, nb) for u, v in zip(a, b)), default=0)
    return RecutCheck(True, changed=moved > RECUT_TOL_PX or moved_dpi is not None, moved_px=moved, cards_before=len(ob), cards_after=len(nb),
                      **base)


def recut_file(file_dir: Path | str, check: RecutCheck | None = None) -> ImageAddResult:
    """이미지 시트 파일을 지금 방식으로 다시 자른다: 파일을 휴지통으로 옮기고 같은 그룹·이름·배열로 다시 넣는다.
    카드 그림이 바뀌므로 추출·지운 카드·한글 카드는 함께 휴지통으로 가고 ① 글자 추출부터 다시 한다.
    카드 수가 그대로면 뺄 쪽 설정은 이어받는다. 다시 넣다가 실패하면 휴지통의 예전 파일을 되돌린다."""
    import tempfile

    from app import workspace

    fd = Path(file_dir).resolve()
    chk = check if check is not None else recut_check(fd)  # 화면이 방금 본 결과를 다시 재지 않게
    if not chk.can:
        raise ValueError(chk.reason)
    info = workspace.project_of(fd)
    if info is None or fd.parent.name != "files":
        raise ValueError(f"그룹 안의 파일 폴더가 아닙니다: {fd}")
    group = workspace.read_json(fd.parents[1] / "group.json")["name"]
    settings = workspace.file_settings(fd)
    fi, imgs, pdf = _recut_sources(fd)
    with tempfile.TemporaryDirectory(prefix="recut-") as td:
        tmp = Path(td)
        copies = []
        for p in imgs:  # 사본 이름 그대로 (다시 넣으면 같은 이름이 된다)
            shutil.copyfile(p, tmp / p.name)
            copies.append(tmp / p.name)
        pdf_copy = None
        if pdf is not None and pdf.exists():
            (tmp / "pdf").mkdir()
            pdf_copy = tmp / "pdf" / pdf.name
            shutil.copyfile(pdf, pdf_copy)
        # 예전 폴더는 이름 바꾸기로만 옮긴다: 열린 파일(엑셀·PDF)이 있으면 아무것도 바꾸지 않고 바로 실패한다
        # (shutil.move는 복사 + 지우기로 넘어가 반쯤 지운 폴더를 남길 수 있다). delete_file은 쓰지 않는다:
        # 프로젝트 진행 상태를 처음으로 되돌리는데, 실패해 예전 파일을 되살리면 그 상태가 남는다.
        root = info.dir.parent.parent
        trash = root / ".trash"
        trash.mkdir(parents=True, exist_ok=True)
        trashed = trash / f"{time.strftime('%Y%m%d-%H%M%S')}-recut-{info.dir.name}-{fd.parent.parent.name}-{fd.name}"
        n = 1
        while trashed.exists():
            n += 1
            trashed = trashed.with_name(f"{trashed.name}-{n}")
        project_json = (info.dir / "project.json").read_bytes()
        try:
            os.rename(fd, trashed)
        except OSError as e:
            raise OSError(f"파일 폴더를 옮기지 못했습니다 (열려 있는 파일이 있나요?): {e}") from e
        try:
            res = add_images(info.dir, copies, group, cols=fi.get("cols", 1), rows=fi.get("rows", 1),
                             name=fd.name, origin_pdf=pdf_copy, card_mm=chk.card_mm,
                             dpis={p: chk.dpis[p.name] for p in copies if p.name in chk.dpis})
            if res.file_dir is None:
                raise RuntimeError("다시 넣지 못했습니다: " + "; ".join(res.skipped))
        except BaseException:
            # 다시 넣다가 멈춤: 반쯤 만든 새 폴더는 휴지통으로, 예전 폴더와 프로젝트 상태는 그대로 되돌린다
            (info.dir / "project.json").write_bytes(project_json)
            if fd.exists():
                partial = trashed.with_name(trashed.name + "-partial")
                try:
                    os.rename(fd, partial)
                except OSError:
                    shutil.rmtree(fd, ignore_errors=True)
            try:
                if fd.exists():
                    raise OSError(f"반쯤 만든 새 폴더를 치우지 못했습니다: {fd}")
                os.rename(trashed, fd)
            except OSError as e2:  # 되돌리기도 실패: 예전 파일이 어디 있는지 알린다
                raise OSError(f"다시 자르다 멈췄고 예전 파일을 되돌리지 못했습니다. 예전 파일은 휴지통에 있습니다: "
                              f"{trashed} ({e2})") from e2
            raise
    if chk.cards_before == chk.cards_after and settings.get("exclude_pages"):
        workspace.set_excluded_pages(res.file_dir, settings["exclude_pages"], settings.get("exclude_reason", ""))
    applog.log.info("다시 자르기: %s (예전 파일: %s, 카드 %d -> %d, 최대 %dpx)", workspace.file_key(res.file_dir),
                    trashed, chk.cards_before, chk.cards_after, chk.moved_px)
    return res


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
__all__ = [
    "self_check",
    "license_text",
    "release_notes",
    "delete_project",
    "delete_game",
    "RESET_WHAT",
    "reset_files",
    "rename_group",
    "delete_group",
    "delete_file",
    "list_trash",
    "restore_trash",
    "api_key_info",
    "set_api_key",
    "clear_api_key",
    "claude_login_status",
    "launch_claude_login",
    "install_claude_code",
    "start_logging",
    "log_folder",
    "log_job_time",
    "timing_report",
    "export_logs",
    "set_engine",
    "ImageAddResult",
    "image_preview",
    "image_display",
    "card_reading_order",
    "pdf_page_count",
    "pdf_sheet_images",
    "file_dpi",
    "sheet_card_px",
    "dpi_from_card",
    "card_size_dpis",
    "add_images",
    "append_images",
    "RecutCheck",
    "recut_check",
    "recut_file",
]

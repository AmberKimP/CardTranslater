"""④ 번역, 검수 엑셀, 프로젝트 단위 지우기·⑥ 합성, 이미지 시트, 고친 PDF 가져오기."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from app import costs
from app import formats
from app import workspace
from app.extract import KEEP_PARAGRAPHS
from app.excel_io import cards_from_translation, review_xlsx_for  # noqa: F401 (font_plan도 쓰므로 엔진에 있다)
from app.project import load_project, page_rotation
from app.settings import SETTINGS_MODEL_ENGINES
from app.service import _base
from app.service import _erase_compose
from app.service import _extract
from app.service import _manage
from app.service import _review
from app.service import _settings


# ---------------------------------------------------------------- 5단계: 초벌 번역 (확정 용어집 기준)
TRANSLATE_MODELS = {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}


def _can_write(path: Path) -> bool:
    """파일이 없거나 지금 고쳐 쓸 수 있는가 (엑셀에서 열려 있으면 False)."""
    try:
        with open(path, "r+b"):
            return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _excel_pending(project_dir: Path) -> Path:
    """이 프로젝트의 새 번역이 아직 검수 엑셀에 들어가지 않았다는 표시 파일 (엑셀이 열려 있어 다시 만들지 못했을 때 등)."""
    return Path(project_dir) / "translate" / "excel_pending"


def _rebase_edits(file_dirs, cleaned: dict) -> None:
    """초벌 번역을 바로잡은 칸에서 사람이 고쳐 둔 번역이 계속 쓰이게 한다 (card_edits.rebase)."""
    from app import card_edits
    from app.excel_io import source_of
    from app.extract import load_extracted
    from app.project import load_project

    for fd in file_dirs:
        if card_edits.load(fd):
            try:
                proj, extracted = load_project(fd), load_extracted(fd)
            except FileNotFoundError:
                continue  # 영역이 아직 없는 파일
            card_edits.rebase(fd, cleaned, lambda p, r, a=proj, b=extracted: source_of(a, b, p, r)[0])


def translate_project(project_dir: Path | str, *, model: str = "sonnet", engine: str = "claude-code",
                      client=None, progress: _base.ProgressFn | None = None, cancel: _base.CancelToken | None = None,
                      files: list | None = None):
    """확정 게임 용어집을 기준으로 프로젝트의 모든 그룹·파일 원문을 번역한다 (같은 원문은 한 번).
    files를 주면 그 파일의 원문만 (상태는 프로젝트 전체를 번역했을 때만 ‘번역 완료’가 된다).
    engine: claude-code | api | local(설정의 로컬 서버와 모델, model은 쓰지 않는다).
    용어집이 확정되기 전에는 막는다. 끊겨도 다시 부르면 남은 칸부터 이어 간다."""
    from app import glossary, workspace
    from app.translate import TranslateResult, run_translate

    info = workspace.load_project_info(project_dir)
    if info.status not in ("glossary_confirmed", "translating", "translated"):
        return TranslateResult("blocked", reason=f"용어집이 확정되지 않았습니다 (지금 상태: {info.status}). "
                                                 "finish-extraction -> import-glossary 를 먼저 하세요")
    terms = glossary.load_glossary(info).get("terms", [])
    sources = glossary.collect_sources(info)
    partial = False
    if files is not None:
        keys = {workspace.file_key(fd) for fd in _extract.scoped_file_dirs(info, None, files)}
        partial = keys != {workspace.file_key(fd) for fd in workspace.file_dirs(info)}
        sources = [s_ for s_ in sources if s_.key.split("#", 1)[0] in keys]
    if not sources:
        return TranslateResult("blocked", reason="번역할 원문이 없습니다")
    if model not in TRANSLATE_MODELS:
        return TranslateResult("blocked", reason=f"모르는 모델: {model} (sonnet, opus)")
    model_id = label = TRANSLATE_MODELS[model]
    if client is None:
        try:
            client, model_id, label = _settings.text_client(engine, model_id)
        except Exception as e:  # noqa: BLE001
            return TranslateResult("blocked", reason=str(e) if engine in SETTINGS_MODEL_ENGINES
                                   else f"{engine} 엔진을 쓸 수 없습니다: {e}")
    costs.attach(client, info.dir)
    if not (partial and info.status == "translated"):
        workspace.set_status(info, "translating")
    from app.icons import load_dictionary

    # 검수 엑셀을 다시 만들어야 한다는 표시를 먼저 남긴다: 번역하다 취소하거나 꺼져도 다음 실행이 다시 만든다
    xlsx, pending = info.game_dir / "번역_검수.xlsx", _excel_pending(info.dir)
    was_pending = pending.exists()
    if xlsx.exists():
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.touch()
    r = run_translate(info.dir, sources, terms, client, model_id, by=label, game=info.game,
                      work_dir=info.dir / "work" / "translate", progress=progress or _base._noop, cancel=cancel,
                      icons=load_dictionary(info)["icons"], clean_saved=_can_write(xlsx),
                      # 결과 보기에서 고친 번역을 바로잡은 초벌 번역에 이어 준다
                      on_cleaned=lambda cleaned: _rebase_edits(workspace.file_dirs(info), cleaned))
    if r.clean_waiting:
        r.excel_note = (f"원문에 없는 괄호나 ‘을/를’이 든 번역 {r.clean_waiting}칸은 검수 엑셀이 열려 있어 고치지 않았습니다. "
                        "엑셀을 닫고 다시 번역하면 고칩니다 (AI에 다시 묻지 않습니다)")
    if r.state == "done":
        if not partial or info.status == "translated":
            workspace.set_status(info, "translated")
    if not (r.translated or r.from_glossary or r.cleaned or r.restated or was_pending):
        pending.unlink(missing_ok=True)  # 바뀐 번역도 상태도 없다
    elif xlsx.exists():
        # 검수 엑셀이 이미 있으면 새 번역으로 다시 만든다 (한글 넣기는 엑셀을 먼저 쓰므로, 옛 번역이 남지 않게).
        # 중간에 멈췄거나 일부 칸을 못 했어도 저장한 번역이 있으면 한다 (다음 실행에는 새 번역이 없을 수 있다).
        # 사람이 엑셀에서 고친 번역·메모·글자 크기는 옮겨 담는다.
        # 다 만들면 export_project_excel이 표시를 지운다.
        try:
            export_project_excel(info.dir, force=True)
        except OSError as e:
            r.excel_note = "\n".join(x for x in (r.excel_note, (
                "검수 엑셀을 새 번역으로 다시 만들지 못했습니다. 엑셀을 닫고 다시 번역하면 만듭니다 "
                f"(AI에 다시 묻지 않습니다): {e}")) if x)
    return r


def game_dir(project_dir: Path | str) -> Path:
    """프로젝트가 속한 게임 폴더 (용어집·아이콘 검증, 번역 검수 엑셀이 있는 곳)."""
    from app import workspace

    return workspace.load_project_info(project_dir).game_dir


def export_project_excel(project_dir: Path | str, force: bool = False) -> list[Path]:
    """게임의 번역 검수 엑셀 하나(games/<게임>/번역_검수.xlsx)를 만든다: 같은 게임의 모든 프로젝트, 그룹마다 시트.
    이미 있으면 FileExistsError (force면 다시 만들되 사람이 고친 번역·메모·글자 크기는 옮겨 담는다)."""
    from app import workspace
    from app.excel_io import export_game, group_of, read_human_edits

    info = workspace.load_project_info(project_dir)
    out = info.game_dir / "번역_검수.xlsx"
    if out.exists() and not force:
        raise FileExistsError(str(out))
    keep = read_human_edits(out) if out.exists() else {}
    entries = []
    for p_ in workspace.game_projects(info):
        for fd in workspace.file_dirs(p_):
            try:
                proj = load_project(fd)
            except FileNotFoundError:
                continue  # 영역 템플릿이 없는 그룹
            pages = workspace.included_pages(fd)
            if pages:
                entries.append({"project_name": p_.name, "group": group_of(proj), "project": proj, "pages": pages,
                                "old_groups": sorted(workspace.group_names(fd.parent.parent) - {group_of(proj)})})
    path = export_game(info.game, entries, out, keep=keep)
    for p_ in workspace.game_projects(info):
        _excel_pending(p_.dir).unlink(missing_ok=True)  # 게임의 모든 프로젝트가 이 엑셀에 들어갔다
    _retire_legacy(info, [], per_file=True)
    return [path]


def _retire_legacy(info, names: list[str], per_file: bool = False) -> list[Path]:
    """게임 폴더로 옮겨 간 검증·검수 엑셀의 예전 사본(프로젝트 폴더, 파일 폴더)을 휴지통(.trash)으로.
    폴더를 열었을 때 옛 엑셀을 고치는 일이 없게 한다. 열려 있어 못 옮기면 그대로 둔다."""
    from app import workspace

    moved = []
    for p_ in workspace.game_projects(info):
        olds = [p_.dir / n for n in names]
        if per_file:
            olds += [fd / "번역_검수.xlsx" for fd in workspace.file_dirs(p_)]
        for old in olds:
            if old.exists():
                try:
                    moved.append(_manage._to_trash(old, workspace.data_root(p_), f"{p_.name}-{old.parent.name}-{old.name}",
                                                   "excel", f"{p_.name} · {old.name}", p_.dir))
                except OSError:
                    pass
    return moved


# ---------------------------------------------------------------- 7·8단계를 프로젝트 단위로 (모든 그룹·파일)
@dataclass
class ProjectStepResult:
    state: str  # done | blocked | needs_confirmation | failed
    files: list[dict] = field(default_factory=list)
    reason: str = ""


def erase_project(project_dir: Path | str, group: str | None = None, *, redo: bool = False,
                  progress: _base.ProgressFn | None = None, cancel: _base.CancelToken | None = None,
                  files: list | None = None, stale: bool = True, workers: int | None = None) -> ProjectStepResult:
    """7단계를 모든 그룹·파일에. 이미 지운 파일(cleared/)은 건너뛴다(redo=True면 다시).
    stale=True면 지운 뒤 원문·영역·카드별 지우기 방식이 바뀐 파일은 다시 지운다.
    workers: 파일마다 쪽을 나눠 동시에 돌릴 프로세스 수 (None이면 자동, 뒤에서 지우기는 1)."""
    from app import workspace

    info = workspace.load_project_info(project_dir)
    out = ProjectStepResult("done")
    for fd in _extract.scoped_file_dirs(info, group, files):
        key = workspace.file_key(fd)
        set_erase_paused(fd, False)  # 지우기를 하면(⑥ 한글 넣기·‘글자 지우기…’·뒤에서) 초기화로 멈춰 둔 것이 풀린다
        pages = workspace.included_pages(fd)
        if ((fd / "cleared" / "cleared.pdf").exists() and not redo and set(pages) <= _cleared_pages(fd)
                and not (stale and stale_erased_pages(fd))):
            out.files.append({"file": key, "state": "skipped", "reason": "이미 지움 (다시 지우려면 목록 오른쪽 클릭 ‘글자 지우기…’의 ‘그래도 다시 지우기’)"})
            continue
        if not pages:
            out.files.append({"file": key, "state": "skipped", "reason": "처리할 쪽 없음"})
            continue
        try:
            r = _erase_compose.erase(fd, workspace.pages_spec(pages), progress=progress, cancel=cancel, workers=workers)
        except FileNotFoundError as e:  # 영역 템플릿 없음 등
            out.files.append({"file": key, "state": "blocked", "reason": str(e)})
            out.state, out.reason = "blocked", f"{key}: {e}"
            return out
        out.files.append({"file": key, "state": "done" if r.ok else "failed", "pages": len(r.pages),
                          "warnings": sum(len(w) for w in r.warnings.values()), "dir": str(r.output_dir)})
        if not r.ok:
            out.state, out.reason = "failed", f"{key}: {r.error}"
            return out
    return out


def erase_sig(project, page: int, sources: dict, modes: dict | None, kept=(), keep_lines: dict | None = None,
              icon_boxes: dict | None = None) -> str:
    """지운 결과가 무엇으로 만들어졌나 (원문·그 쪽 영역 설정·카드별 지우기 방식·‘번역 안 함’ 칸·아이콘 문단만 남길 칸).
    바뀌면 다시 지워야 한다."""
    import hashlib

    regs = [{"name": r.name, "kind": r.kind, "rect": r.rect.to_dict(), "style": r.style, "erase": r.erase}
            for r in project.template.regions_for(int(page))]
    # ‘번역 안 함’ 칸은 원문 대신 표시를 넣는다 (1.15.0과 같은 서명이 되게: 이미 지운 쪽을 괜히 다시 지우지 않는다)
    src_sig = {k: (dict(KEEP_ORIGINAL) if k in kept else v) for k, v in (sources or {}).items()}
    d = {"src": src_sig, "regions": regs, "modes": modes or {}}
    skip = icon_only_regions(sources, kept)
    if skip:  # 아이콘만 있는 칸을 건너뛰게 된 뒤로는 예전에 지운 쪽도 다시 지운다 (없는 쪽은 서명이 그대로)
        d["icon_only"] = skip
    names = {r["name"] for r in regs}
    blank = [n for n in blank_regions(sources) if n in names and n not in skip]
    if blank:  # 원문이 빈 칸을 지우지 않게 된 뒤로는(1.72.7) 예전에 지운 쪽도 다시 지운다
        d["blank"] = blank
    turned = page_rotation(project.source_pdf, page)
    if turned:  # 돌려 놓은 쪽을 엉뚱한 자리에 지우던 것을 고친 뒤로는(1.72.7) 예전에 지운 쪽도 다시 지운다
        d["page_rotation"] = turned
    if keep_lines:  # 아이콘 문단만 원본 그대로 둘 칸 (없으면 서명이 예전 그대로: 이미 지운 쪽을 괜히 다시 지우지 않는다)
        d["keep_lines"] = keep_lines
    if icon_boxes:  # 사람이 확정한 아이콘 자리 (1.29.0부터 지우기에 쓴다: 있는 쪽은 다시 지운다). 정수 pt로
        # (쪽 크기를 메타에서 읽어 다시 셀 때 소수점 끝자리가 달라져도 서명이 같게)
        d["icon_boxes"] = {rn: [[nm, k, [round(float(c)) for c in b]] for nm, k, b in v]
                           for rn, v in sorted(icon_boxes.items())}
    blob = json.dumps(d, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


KEEP_ORIGINAL = {"keep_original": True}  # 서명(erase_sig)에서만 쓰는 표시: 사람이 ‘전체가 아이콘 — 번역 안 함’으로 정한 칸


def erase_sources(regions: dict | None) -> tuple[dict, set]:
    """쪽의 추출 결과 -> 지우기에 넘길 ({칸: 원문 글(또는 None)}, ‘번역 안 함’으로 정한 칸 이름들).
    원문 사전에는 늘 글만 든다. ‘번역 안 함’ 칸은 원본 그대로 두고, 표시를 바꾸면 서명도 바뀌어 다시 지운다.
    아이콘 문단만 남기기로 했는데 원문 줄 수가 바뀌어 맞출 수 없는 칸도 ‘번역 안 함’ 칸에 넣는다 (칸 전체를 원본 그대로)."""
    from app.extract import keep_whole

    regions = regions or {}
    return ({k: v.get("source") for k, v in regions.items()},
            {k for k, v in regions.items() if keep_whole(v)})


KEEP_BLANK_LINE = "·"  # 지우기에 넘기는 원문에서 비게 된 남길 줄 자리 (아이콘·기호만 있는 줄로 보이게)


def erase_keep_lines(regions: dict | None) -> dict[str, dict]:
    """쪽의 추출 결과 -> 아이콘 문단만 원본 그대로인 칸마다 지우기에 넘길 것
    {칸: {"source": 지우기용 원문, "lines": 남길 줄 번호, "boxes_pt": 카드 보기의 아이콘 자리(원본 쪽 pt)}}.
    번호는 지우기용 원문의 빈 줄을 뺀 줄 기준 (erase_text.match_source_lines가 원문 줄을 찾은 줄에 맞출 때 쓰는 번호).
    확정으로 [[?]]가 빠져 비게 된 남길 줄(아이콘 줄)은 KEEP_BLANK_LINE으로 채워 줄 수를 지킨다 (빠지면 지우기가 그 아이콘
    줄을 글 줄로 잘못 맞춰 지울 수 있다)."""
    from app.extract import keep_state

    out = {}
    for k, v in (regions or {}).items():
        mode, lines = keep_state(v)
        if mode != "partial":
            continue
        rows = v["source"].split("\n")
        rows = [KEEP_BLANK_LINE if i in lines and not t.strip() else t for i, t in enumerate(rows)]
        idx, n = [], 0
        for i, t in enumerate(rows):
            if not t.strip():
                continue
            if i in lines:
                idx.append(n)
            n += 1
        out[k] = {"source": "\n".join(rows), "lines": idx,
                  "boxes_pt": [list(b) for b in (v.get(KEEP_PARAGRAPHS) or {}).get("boxes_pt") or []]}
    return out


def icon_only_regions(sources: dict | None, kept=()) -> list[str]:
    """원문이 아이콘(과 숫자·기호)만으로 된 칸 이름 (예: ‘[[sword]][[sword]]’, ‘2[[coin]] [[book]]’),
    그리고 사람이 ‘전체가 아이콘 — 번역 안 함’으로 정한 칸 (kept).
    번역해도 같으므로 글자 지우기·한글 넣기를 하지 않고 원본 그대로 둔다. 아이콘이 하나도 없는 칸(빈 칸·숫자만)은
    넣지 않는다 (그런 칸은 예전처럼 처리)."""
    from app.erase_text import is_icon_line
    from app.icons import TOKEN_RE

    out = set(kept)
    for name, src in (sources or {}).items():
        if isinstance(src, str) and TOKEN_RE.search(src) and is_icon_line(src):
            out.add(name)
    return sorted(out)


def blank_regions(sources: dict | None) -> list[str]:
    """읽었는데 글자가 하나도 없던 칸 이름 (아직 읽지 않은 칸 None은 아니다). 지우지 않고 원본 그대로 둔다."""
    return sorted(name for name, src in (sources or {}).items()
                  if (isinstance(src, str) and not src.strip())
                  or (isinstance(src, list) and not any(str(t).strip() for t in src)))


def set_keep_original(file_dir: Path | str, page: int, region: str, keep: bool = True) -> None:
    """② 원문 확인 ‘전체가 아이콘 — 번역 안 함’: 그 칸은 번역·용어집에서 빼고, 글자 지우기·한글 넣기도 하지 않고
    원본 그대로 둔다 (원문은 그대로 남긴다). keep=False면 되돌린다. 사람이 확인한 칸이 된다."""
    from app.extract import page_file

    fd = Path(file_dir)
    files = [p for p in (page_file(fd / "extract", page), fd / "extract" / f"page-{page:03d}.json") if p.exists()]
    if not files:
        raise FileNotFoundError(f"{page}쪽은 아직 읽지 않았습니다")
    if keep:  # 아직 읽지 않은 칸은 정할 수 없다 (읽기 전에 지우기·한글 넣기에서 빠져 버린다)
        recs = [formats.read_page(f) for f in files]
        if not any(((rec.get("regions") or {}).get(region) or {}).get("source") is not None for rec in recs):
            raise ValueError(f"{page}쪽 {region} 칸은 아직 읽지 않았습니다")
    for f in files:
        rec = formats.read_page(f)
        r = rec.setdefault("regions", {}).setdefault(region, {"source": None, "uncertain": False, "note": ""})
        r.pop(KEEP_PARAGRAPHS, None)  # 칸 전체로 정하거나 풀면 아이콘 문단만 남기기도 끝난다
        if keep:
            r["keep_original"] = True
            r.pop("icon_changed", None)  # 원본 그대로 둘 칸: ② 원문 확인 뒤 확인·다시 읽기도 필요 없다
            r.pop("icon_reread", None)
            r["uncertain"] = False
            r["checked_by"] = "사람"
        else:
            r.pop("keep_original", None)
        formats.write_page(f, rec)  # 임시 파일로 쓰고 바꿔 넣기 (뒤에서 지우는 스레드가 읽는 중이면 다시 시도)
    _review._clear_review_caches()  # 번역 검수 줄(이 칸이 빠지거나 다시 나옴)·진행 수를 새로 센다


def set_keep_paragraphs(file_dir: Path | str, page: int, region: str, lines: list[int],
                        boxes_pt: list | None = None) -> None:
    """카드 보기 ‘이 칸 원본 그대로’(문단마다 다른 글꼴 영역): 칸 전체 대신 아이콘이 있는 문단(lines: 원문 줄 번호,
    extract.keep_paragraph_lines)만 원본 그대로 둔다. 그 줄은 지우지도 번역하지도 한글을 넣지도 않고, 다른 문단은
    그대로 한글화한다. boxes_pt: 그 칸 아이콘 자리(원본 쪽 pt) — 지우기가 남길 줄을 찾고 아이콘을 지킨다.
    끄는 것은 set_keep_original(keep=False). 남은 문단은 그대로 번역하므로 ‘확인 필요’·확인한 사람은 바꾸지 않는다.
    남길 줄의 지문(extract.keep_row_print)도 적어 둔다: 원문 확인에서 줄을 옮기면 맞출 수 없는 칸(broken)이 된다."""
    from app.extract import keep_row_print, page_file

    fd = Path(file_dir)
    files = [p for p in (page_file(fd / "extract", page), fd / "extract" / f"page-{page:03d}.json") if p.exists()]
    if not files:
        raise FileNotFoundError(f"{page}쪽은 아직 읽지 않았습니다")
    for f in files:
        rec = formats.read_page(f)
        r = (rec.get("regions") or {}).get(region)
        if r is None or not isinstance(r.get("source"), str):
            continue
        r.pop("keep_original", None)
        rows = r["source"].split("\n")
        keep = sorted({int(i) for i in lines})
        r[KEEP_PARAGRAPHS] = {"lines": keep, "n": len(rows),
                              "rows": [keep_row_print(rows[i]) if 0 <= i < len(rows) else "" for i in keep],
                              **({"boxes_pt": [list(b) for b in boxes_pt]} if boxes_pt else {})}
        # 아이콘이 든 줄을 모두 남기면 ② 원문 확인 뒤 확인·다시 읽기도 필요 없다. 아이콘 줄이 남은 문장(번역하는 쪽)에도
        # 있으면 그 문장은 아이콘 자리가 바뀐 채 번역되므로 표시를 두어 다시 읽게 한다
        from app.icons import TOKEN_RE

        icon_rows = {i for i, t in enumerate(rows) if TOKEN_RE.search(t)}
        if icon_rows <= set(keep):
            r.pop("icon_changed", None)
            r.pop("icon_reread", None)
        formats.write_page(f, rec)
    _review._clear_review_caches()


def stale_erased_pages(file_dir: Path | str) -> list[int]:
    """지운 뒤 원문(② 원문 확인)이나 영역·카드별 지우기 방식이 바뀌어 다시 지워야 하는 쪽.
    예전 버전으로 지운 쪽(기록 없음)은 모르니 넣지 않는다."""
    from app.extract import load_extracted
    from app.workspace import file_settings

    fd = Path(file_dir)
    meta_dir = fd / "cleared" / "meta"
    if not meta_dir.exists():
        return []
    try:
        project = load_project(fd)
        extracted = load_extracted(fd)
    except Exception:  # noqa: BLE001
        return []
    modes = file_settings(fd).get("erase_modes", {})
    out = []
    for f in sorted(meta_dir.glob("page-*.json")):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sig = m.get("erase_sig")
        pno = int(m.get("source_page") or f.stem.split("-")[-1])
        if not sig:
            continue
        srcs, kept = erase_sources(extracted.get(pno))
        try:
            conf = {}
            if m.get("page_rect_pt"):
                import pymupdf

                conf = erase_icon_boxes(extracted.get(pno), pymupdf.Rect(m["page_rect_pt"]),
                                        project.template.regions_for(pno))
            now = erase_sig(project, pno, srcs, modes.get(str(pno)), kept, erase_keep_lines(extracted.get(pno)), conf)
        except Exception:  # noqa: BLE001 - 그 쪽 영역이 없어짐 등
            continue
        if now != sig:
            out.append(pno)
    return out


def files_needing_erase(project_dir: Path | str, files: list | None = None, *,
                        include_paused: bool = False) -> list[Path]:
    """지워야 하는 파일 (아직 안 지움·처리할 쪽이 늘어남·지운 뒤 원문이나 설정이 바뀜). 뒤에서 지울 차례."""
    from app import workspace

    info = workspace.load_project_info(project_dir)
    out = []
    for fd in _extract.scoped_file_dirs(info, None, files):
        pages = workspace.included_pages(fd)
        if not pages:
            continue
        try:
            load_project(fd)
        except FileNotFoundError:
            continue  # 영역이 아직 없는 그룹
        if erase_paused(fd) and not include_paused:  # 초기화한 파일: ⑥ 한글 넣기·‘글자 지우기…’를 누를 때까지 뒤에서 지우지 않는다
            # (include_paused: ⑥ 한글 넣기·‘글자 지우기…’를 누른 경우 — 초기화한 파일도 지울 차례다)
            continue
        done = (fd / "cleared" / "cleared.pdf").exists() and set(pages) <= _cleared_pages(fd)
        if not done or stale_erased_pages(fd):
            out.append(fd)
    return out


ERASE_PAUSED = "erase_paused"  # file.json: 초기화로 지운 결과를 비운 파일 (뒤에서 지우기가 바로 다시 지우지 않게)


def erase_paused(file_dir: Path | str) -> bool:
    from app import workspace

    return bool(workspace.file_settings(Path(file_dir)).get(ERASE_PAUSED))


def set_erase_paused(file_dir: Path | str, paused: bool) -> None:
    """초기화한 파일을 뒤에서 지우기에서 뺀다 (paused=True). 글자 지우기(erase_project)가 그 파일을 지우면 풀린다."""
    from app import workspace

    fd = Path(file_dir)
    data = workspace.file_settings(fd)
    if bool(data.get(ERASE_PAUSED)) == paused:
        return
    if paused:
        data[ERASE_PAUSED] = True
    else:
        data.pop(ERASE_PAUSED, None)
    workspace.write_file_settings(fd, data)


def stale_erase_files(file_dirs, cells: list[dict] | None = None) -> list[Path]:
    """이미 글자를 지운(cleared/cleared.pdf가 있는) 파일 중 그 뒤 원문·설정이 바뀌어 다시 지울 쪽이 있는 파일.
    ② 원문 확인에서 아이콘이 바뀐 칸을 다시 읽은 뒤 묻지 않고 다시 지울 때 (아직 안 지운 파일은 넣지 않는다).
    cells([{"file_dir", "page", "region"}], ② 뒤 바뀐 칸)를 주면 그 칸이 모두 확인된 파일만: 두 번 읽어 같았거나 사람이
    저장해 icon_changed가 풀린 칸. 다시 읽기를 취소·실패해 아직 ‘확인 필요’인 칸이 있는 파일은 확인 전 원문으로 무거운
    지우기를 하지 않는다 (확인한 뒤 ⑥ 한글 넣기나 뒤에서 지우기가 한다)."""
    from app.extract import load_extracted

    unsure: set[str] = set()
    by_file: dict[str, list[dict]] = {}
    for c in cells or []:
        by_file.setdefault(str(Path(c["file_dir"])), []).append(c)
    for key, cs in by_file.items():
        try:
            ext = load_extracted(Path(key))
        except Exception:  # noqa: BLE001 - 못 읽으면 확인 안 된 것으로
            unsure.add(key)
            continue
        if any(((ext.get(int(c["page"])) or {}).get(c["region"]) or {}).get("icon_changed") for c in cs):
            unsure.add(key)
    out = []
    for fd in map(Path, file_dirs or []):
        if str(fd) in unsure:
            continue
        if (fd / "cleared" / "cleared.pdf").exists() and stale_erased_pages(fd):
            out.append(fd)
    return out


def _cleared_pages(fd: Path) -> set[int]:
    """지운 결과(cleared/run.json)에 든 쪽. 시험 모드로 일부만 지웠다가 장수를 늘리면 다시 지운다."""
    f = fd / "cleared" / "run.json"
    try:
        return set(json.loads(f.read_text(encoding="utf-8")).get("pages", []))
    except (OSError, ValueError):
        return set()


def set_card_limit(project_dir: Path | str, n: int | None) -> int | None:
    """시험 모드: 파일마다 앞 n장까지만 추출하고, 번역·검수 엑셀·지우기·한글 넣기도 그 카드만 한다.
    None·0이면 끈다(전체). 늘리거나 끄고 다시 추출하면 남은 카드부터 이어 읽는다. 지금 값을 돌려준다."""
    from app import workspace

    info = workspace.load_project_info(project_dir)
    workspace.set_card_limit(info, n)
    return workspace.card_limit(info)


def compose_project(project_dir: Path | str, group: str | None = None, *, accept_issues: bool = False,
                    use_draft: bool = False, progress: _base.ProgressFn | None = None,
                    cancel: _base.CancelToken | None = None, files: list | None = None) -> ProjectStepResult:
    """8단계를 모든 그룹·파일에. 파일마다 검수한 번역_검수.xlsx가 있으면 그것, 없으면(또는 use_draft)
    초벌 번역으로 한글을 넣는다. 지우기는 다시 하지 않는다."""
    from app import workspace

    info = workspace.load_project_info(project_dir)
    out = ProjectStepResult("done")
    for fd in _extract.scoped_file_dirs(info, group, files):
        key = workspace.file_key(fd)
        if not (fd / "cleared").exists():
            out.files.append({"file": key, "state": "blocked", "reason": "지운 결과 없음 (⑥ 한글 넣기를 누르면 먼저 지웁니다)"})
            out.state, out.reason = "blocked", f"{key}: 지운 결과가 없습니다"
            continue
        xlsx = review_xlsx_for(fd)
        if xlsx and not use_draft:
            r = _erase_compose.compose(fd, excel=xlsx, accept_issues=accept_issues, progress=progress, cancel=cancel)
            src = "번역_검수.xlsx"
        else:
            r = _compose_with_cards(fd, cards_from_translation(fd), progress, cancel)
            src = "초벌 번역"
        rec = {"file": key, "state": r.state, "from": src, "issues": r.issues, "blocking": r.blocking,
               "summary": {k: len(v) for k, v in r.status_summary.items()},
               "dir": str(r.output_dir) if r.output_dir else None,
               "sheet_images": [str(p) for p in r.sheet_images], "sheet_error": r.sheet_error,
               "reused": len(r.reused_pages), "composed": len(r.composed_pages)}
        out.files.append(rec)
        if r.state in ("blocked", "failed"):
            out.state, out.reason = r.state, f"{key}: {(r.blocking or [r.error or ''])[0]}"
        elif r.state == "needs_confirmation" and out.state == "done":
            out.state, out.reason = "needs_confirmation", f"{key}: 엑셀에 확인할 항목이 있습니다"
    return out


def image_sheet_layouts(file_dir: Path | str) -> list[dict]:
    """이미지로 넣은 파일이면 시트마다 카드 자리 [{"file", "frame", "size", "dpi", "boxes"}], 아니면 [].
    예전에 넣어 배치가 남아 있지 않으면 원본 이미지 사본(source/images/)을 같은 가로×세로로 다시 잘라 구한다."""
    from app import images, workspace

    fd = Path(file_dir)
    fi = workspace.file_settings(fd).get("from_images")
    if not fi:
        return []
    if fi.get("sheets"):
        return _copy_names(fi["sheets"], fi.get("files") or [])
    out = []
    for name in fi.get("files", []):
        src = fd / "source" / "images" / name
        for frame in range(len(images.load_images(src))):
            out.append(images.cut_sheet(src, fi.get("cols", 1), fi.get("rows", 1), frame=frame).layout())
    return out


def _copy_names(sheets: list[dict], files: list[str]) -> list[dict]:
    """1.62 전에 넣은 배치는 시트 "file"에 원래 그림 이름을 적었다. 다른 폴더의 같은 이름 그림은 사본이 1_2.png라
    두 번째 그림의 시트가 첫 사본을 가리킨다. 사본 이름(files, 넣은 순서) 중 가리키는 시트가 없는 것이 있으면
    시트 순서대로 (새 그림은 frame 0에서 시작) 사본 이름으로 고쳐 돌려준다. 수가 맞지 않으면 그대로."""
    if not files or {s.get("file") for s in sheets} >= set(files):
        return sheets
    out, k, prev = [], -1, None
    for s in sheets:
        if prev is None or int(s.get("frame", 0) or 0) == 0 or s.get("file") != prev:
            k += 1
        prev = s.get("file")
        if k >= len(files):
            return sheets
        out.append({**s, "file": files[k]})
    return out if k == len(files) - 1 else sheets


def _drawn_from_pdf(file_dir: Path | str) -> bool:
    """이미지 시트가 PDF 쪽을 그린 것인가 (images.known_dpi의 from_pdf)."""
    from app import workspace

    return bool((workspace.file_settings(file_dir).get("from_images") or {}).get("pdf"))


def dpi_unknown(file_dir: Path | str) -> bool:
    """이미지로 넣은 파일인데 해상도를 모르는 시트가 있나 (쪽 크기·해상도가 가정한 값이라 화면에 숫자를 보이지 않는다).
    다른 그룹으로 옮긴 쪽은 원래 파일을 본다 (원래 파일에서 해상도를 정했으면 옮긴 쪽도 안다).
    프로젝트 화면을 새로 고칠 때마다 부르므로 원래 파일의 file.json이 그대로면 시트 그림을 다시 열지 않는다."""
    from app import images, workspace

    s = workspace.file_settings(file_dir)
    owner = None
    if s.get("from_images"):
        owner = Path(file_dir)
    elif s.get("pages_in_groups"):
        owner = sheet_family(file_dir)[0]
    if owner is None:  # 옮길 때 남긴 표시: 원래 파일을 지워도 모르는 것은 모르는 것
        return bool(s.get("dpi_unknown"))
    try:
        st = (owner / "file.json").stat()
    except OSError:
        return bool(s.get("dpi_unknown"))
    key, stamp = str(owner), (st.st_size, st.st_mtime_ns)
    hit = _DPI_UNKNOWN_CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    fi = workspace.file_settings(owner).get("from_images") or {}
    keep = owner / "source" / "images"
    sheets = _copy_names(fi.get("sheets") or [], fi.get("files") or []) or [{"file": n} for n in fi.get("files", [])]
    value = any(images.layout_dpi(x, keep, bool(fi.get("pdf"))) is None for x in sheets)
    _DPI_UNKNOWN_CACHE[key] = (stamp, value)
    return value


_DPI_UNKNOWN_CACHE: dict[str, tuple[tuple[int, int], bool]] = {}  # 원래 파일 폴더 -> (file.json 크기·수정 시각, 값)


def sheet_family(file_dir: Path | str) -> tuple[Path | None, list[Path]]:
    """같은 이미지 시트에서 나온 파일 폴더들: (이미지로 넣은 원래 파일, [다른 그룹으로 옮긴 쪽의 파일들 포함 전부]).
    쪽을 다른 그룹으로 옮기면(workspace.move_pages) 그 그룹에 같은 이름의 파일이 생기고 file.json의
    pages_in_groups로 서로 이어진다. 이미지로 넣지 않은 파일이면 (None, [file_dir])."""
    from app import workspace

    fd = Path(file_dir)
    info = workspace.project_of(fd)
    members = [fd]
    if info is not None:
        todo = [fd]
        while todo:
            d = todo.pop()
            for g in (workspace.file_settings(d).get("pages_in_groups") or {}):
                try:
                    other = workspace.group_dir(info, g) / "files" / d.name
                except Exception:  # noqa: BLE001 - 지운 그룹
                    continue
                if other.exists() and all(other.resolve() != m.resolve() for m in members):
                    members.append(other)
                    todo.append(other)
    owner = next((m for m in members if workspace.file_settings(m).get("from_images")), None)
    return owner, members


def _attach_sheet_images(file_dir: Path, final_dir: Path, res, progress: _base.ProgressFn,
                         pdf_name: str = "translated.pdf", test: bool = False) -> None:
    """배열 이미지로 넣은 파일이면 한글 넣기 결과를 원래 시트 크기·배열의 이미지로도 저장한다 (결과 폴더/images/).
    같은 시트의 카드를 다른 그룹에서도 넣었으면(쪽 옮기기) 그 결과도 함께 붙이고, 그 그룹의 결과 폴더에도 같은
    시트를 쓴다. 시험 실행(test)은 그 실행의 쪽만 붙이고 시험 폴더에만 쓴다."""
    import logging

    from app import images

    try:
        owner, members = sheet_family(file_dir)
        layouts = image_sheet_layouts(owner) if owner else []
        if not layouts:
            return
        progress(_base.ProgressEvent("render", 0, 1, "원래 배열 이미지로 합치는 중"))
        rep = json.loads((final_dir / "report.json").read_text(encoding="utf-8"))
        extra, others = [], []
        if not test:
            for m in members:
                if m.resolve() == Path(file_dir).resolve():
                    continue
                t = m / "translated"
                if (t / "translated.pdf").exists() and (t / "report.json").exists():
                    extra.append((t / "translated.pdf", json.loads((t / "report.json").read_text(encoding="utf-8"))["pages"]))
                    others.append(t)
        outs = images.compose_sheets(layouts, owner / "source" / "images", final_dir / pdf_name, rep["pages"],
                                     final_dir / "images", extra=extra, from_pdf=_drawn_from_pdf(owner))
        for t in others:  # 다른 그룹의 결과에도 같은 시트를
            (t / "images").mkdir(exist_ok=True)
            for o in outs:
                shutil.copyfile(o, t / "images" / o.name)
        if hasattr(res, "sheet_images"):
            res.sheet_images = outs
    except Exception as e:  # noqa: BLE001 - 한글 넣기 결과(PDF)는 그대로 둔다
        logging.getLogger("cardtranslater.compose").exception("시트 이미지 합치기 실패: %s", file_dir)
        if hasattr(res, "sheet_error"):
            res.sheet_error = f"원래 배열 이미지로 합치지 못했습니다: {e}"


EDITED_DIR = "edited"  # 파일 폴더 안: 사람이 고친 한글 PDF와 그것으로 합친 배열 이미지 (한글 넣기를 다시 해도 남는다)
EDITED_PDF = "edited.pdf"


@dataclass
class EditedImportResult:
    pdf: Path
    sheet_images: list[Path]
    warnings: list[str] = field(default_factory=list)


def can_import_edited(file_dir: Path | str) -> bool:
    """고친 PDF를 넣어 원래 배열 이미지로 합칠 수 있는 파일인가: 배열 이미지로 넣었고 한글 넣기 결과가 있다.
    결과 보기가 화면을 그리면서 부르므로 시트 그림을 열지 않는다 (배치가 남지 않은 예전 파일을 다시 자르면 몇 초 멈춘다)."""
    from app import workspace

    fd = Path(file_dir)
    t = fd / "translated"
    if not ((t / "translated.pdf").exists() and (t / "report.json").exists()):
        return False
    try:
        owner, _members = sheet_family(fd)
        fi = (workspace.file_settings(owner).get("from_images") or {}) if owner else {}
        files = fi.get("files") or []
        return bool(fi.get("sheets") or files and all((owner / "source" / "images" / n).is_file() for n in files))
    except Exception:  # noqa: BLE001
        return False


def edited_sheet_images(file_dir: Path | str) -> list[Path]:
    """고친 PDF로 합친 배열 이미지 (없으면 [])."""
    d = Path(file_dir) / EDITED_DIR / "images"
    return sorted(p for p in d.glob("*") if p.suffix.lower() in (".png", ".jpg")) if d.is_dir() else []


def import_edited_pdf(file_dir: Path | str, pdf: Path | str, progress: _base.ProgressFn | None = None,
                      cancel: _base.CancelToken | None = None) -> EditedImportResult:
    """한글 넣기 결과 PDF(translated/translated.pdf)를 사람이 고친 것을 받아, 원래 시트 크기·배열의 이미지로 합친다.
    고친 PDF는 파일 폴더의 edited/edited.pdf로 복사하고, 이미지는 edited/images/에 쓴다 (한글 넣기를 다시 해도 남는다).
    쪽 수가 한글 넣기 결과와 다르면 ValueError. 받은 PDF 원본은 바꾸지 않는다."""
    import pymupdf

    from app import images

    progress = progress or _base._noop
    fd = Path(file_dir)
    pdf = Path(pdf)
    t = fd / "translated"
    if not ((t / "translated.pdf").exists() and (t / "report.json").exists()):
        raise ValueError("이 파일은 아직 한글 넣기 결과가 없습니다. 먼저 ⑥ 한글 넣기를 하세요.")
    owner, members = sheet_family(fd)
    layouts = image_sheet_layouts(owner) if owner else []
    if not layouts:
        raise ValueError("배열 이미지로 넣은 파일이 아니라 원래 배열 이미지로 합칠 수 없습니다.")
    rep = json.loads((t / "report.json").read_text(encoding="utf-8"))
    try:
        new = pymupdf.open(pdf)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"PDF를 열 수 없습니다: {e}") from e
    warnings: list[str] = []
    with new, pymupdf.open(t / "translated.pdf") as old:
        if new.page_count != old.page_count:
            raise ValueError(f"쪽 수가 다릅니다: 고친 PDF {new.page_count}쪽, 한글 넣기 결과 {old.page_count}쪽.\n"
                             "쪽을 더하거나 빼지 말고 내용만 고친 PDF를 넣으세요.")
        odd = []
        for i in range(old.page_count):
            a, b = old[i].rect, new[i].rect
            if abs(a.width / a.height - b.width / b.height) > 0.02 * (a.width / a.height):
                odd.append(rep["pages"][i] if i < len(rep["pages"]) else i + 1)
        if odd:
            warnings.append("쪽 가로세로 비율이 한글 넣기 결과와 다른 쪽이 있어 카드 자리에 맞춰 늘이거나 줄였습니다: "
                            + ", ".join(f"{p}쪽" for p in odd[:10]) + (" …" if len(odd) > 10 else ""))
    if cancel:
        cancel.check()
    progress(_base.ProgressEvent("render", 0, 1, "고친 PDF를 원래 배열 이미지로 합치는 중"))
    out = fd / EDITED_DIR
    out.mkdir(exist_ok=True)
    tmp_pdf = out / (EDITED_PDF + ".tmp")
    shutil.copyfile(pdf, tmp_pdf)
    extra = []
    for m in members:  # 같은 시트의 다른 그룹 카드: 그쪽도 고친 PDF가 있으면 그것을
        if m.resolve() == fd.resolve():
            continue
        mt = m / "translated"
        if (mt / "translated.pdf").exists() and (mt / "report.json").exists():
            mp = m / EDITED_DIR / EDITED_PDF
            extra.append((mp if mp.exists() else mt / "translated.pdf",
                          json.loads((mt / "report.json").read_text(encoding="utf-8"))["pages"]))
    tmp_imgs = out / ".images-tmp"
    if tmp_imgs.exists():
        shutil.rmtree(tmp_imgs)
    try:
        outs = images.compose_sheets(layouts, owner / "source" / "images", tmp_pdf, rep["pages"], tmp_imgs, extra=extra,
                                     from_pdf=_drawn_from_pdf(owner))
    except Exception:
        tmp_pdf.unlink(missing_ok=True)
        shutil.rmtree(tmp_imgs, ignore_errors=True)
        raise
    tmp_pdf.replace(out / EDITED_PDF)
    final_imgs = out / "images"
    if final_imgs.exists():
        shutil.rmtree(final_imgs)
    tmp_imgs.rename(final_imgs)
    progress(_base.ProgressEvent("done", 1, 1, "고친 PDF 합치기 완료"))
    return EditedImportResult(out / EDITED_PDF, [final_imgs / o.name for o in outs], warnings)


_STALE_COMPOSED_CACHE: dict[str, tuple] = {}  # {파일 폴더: (재료 도장, 결과)} — 못 센 것도 []로 담는다


def stale_composed_pages(file_dir: Path | str, shared_stamp: tuple | None = None) -> list[int]:
    """한글을 넣은(translated/translated.pdf가 있는) 파일에서, 그 뒤 번역·글꼴·크기·정렬·글 위치·영역 서식·아이콘·
    지운 결과 등 넣을 재료가 바뀌어 다시 넣어야 하는 쪽 (처리할 쪽 중). 결과에 기록이 없는 쪽·아직 안 지운 쪽도 넣는다.
    앱 버전만 바뀐 것은 넣지 않는다 (report의 content_sig와 견준다). content_sig가 없는 예전 결과는 몰라서 [].
    재료는 ⑥ 한글 넣기(compose_project)가 지금 쓸 것과 같다: 검수 엑셀이 있으면 그것, 없으면 초벌 번역
    (예전 결과가 samples.json으로 넣은 것이면 samples.json). 한글을 넣지 않은 파일·못 읽음·오류는 [].
    화면을 새로 고칠 때마다 부르므로 재료 파일의 크기·수정 시각이 그대로면 다시 세지 않는다 (못 센 것도 그대로 []).
    shared_stamp: 여러 파일을 잇달아 볼 때 compose_stamp_shared()로 한 번 구해 넘기는 공통 도장 (아이콘·글꼴 폴더)."""
    fd = Path(file_dir)
    stamp = None
    try:
        if not (fd / "translated" / "translated.pdf").exists():
            return []
        stamp = (_stale_composed_stamp(fd), compose_stamp_shared(fd) if shared_stamp is None else shared_stamp)
        hit = _STALE_COMPOSED_CACHE.get(str(fd))
        if hit and hit[0] == stamp:
            return list(hit[1])
        value = _stale_composed(fd)
    except Exception:  # noqa: BLE001 - 현황 표시는 못 해도 화면은 열린다
        from app import applog

        applog.log.debug("다시 넣을 쪽을 세지 못함: %s", fd, exc_info=True)
        value = []
    if stamp is not None:
        _STALE_COMPOSED_CACHE[str(fd)] = (stamp, value)
    return list(value)


def _mtime_stat(p: Path):
    try:
        s = p.stat()
        return (s.st_size, s.st_mtime_ns)
    except OSError:
        return None


def _tree_stat(d: Path):
    """폴더 안 파일 수·가장 늦은 수정 시각 (지운 파일도 잡도록 폴더 자체의 시각도). 없으면 None."""
    if not d.is_dir():
        return None
    try:
        files = [p.stat().st_mtime_ns for p in d.rglob("*") if p.is_file()]
    except OSError:
        return None
    return (len(files), max(files, default=0), _mtime_stat(d))


def compose_stamp_shared(file_dir: Path | str) -> tuple:
    """stale_composed_pages 도장 중 여러 파일이 함께 쓰는 부분: 게임 아이콘 폴더, 프로그램 글꼴 폴더(fonts/), 내려받은
    글꼴 묶음 폴더 (빠진 글꼴을 깔면 바뀐다), 해상도 키우기 설정 (설정 창에서 바꾸면 다시 센다). 현황 한 번에 한 번만 구한다."""
    from app import font_files, icons, upscale

    info = workspace.project_of(Path(file_dir))
    trees = [font_files.bundled_dir(), font_files.pack_dir()]
    if info is not None:
        trees.append(icons.icons_dir(info))
    up = upscale.current_config()
    return tuple((str(d), _tree_stat(d)) for d in trees) + (("upscale", tuple(sorted((up or {}).items()))),)


def _stale_composed_stamp(fd: Path) -> tuple:
    """stale_composed_pages의 파일별 도장: 한글 넣기 재료가 되는 파일들의 (경로, 크기, 수정 시각)과 추출·지우기 메타
    폴더. 앱 버전은 넣지 않는다 (앱 버전만 바뀐 것은 다시 넣을 일이 아니다)."""
    from app.translate import cache_path

    info = workspace.project_of(fd)
    group = fd.parent.parent
    files = [fd / "file.json", fd / "fonts.json", fd / "align.json", fd / "samples.json", fd / "regions.json",
             fd / "번역_검수.xlsx", group / "regions.json", group / "group.json",
             fd / "cleared" / "run.json", fd / "cleared" / "cleared.pdf",
             fd / "translated" / "report.json", fd / "translated" / "translated.pdf"]
    files += sorted((fd / "source").glob("*.pdf"))
    if info is not None:
        files += [info.dir / "project.json", cache_path(info.dir), info.game_dir / "번역_검수.xlsx",
                  info.game_dir / "glossary.json"]
    trees = [fd / "extract", fd / "cleared" / "meta"]
    return (tuple((str(p), _mtime_stat(p)) for p in files), tuple((str(d), _tree_stat(d)) for d in trees))


def _stale_composed(fd: Path) -> list[int]:
    from app.excel_io import import_translation
    from app.typeset_compose import compose_signatures

    rep = json.loads((fd / "translated" / "report.json").read_text(encoding="utf-8"))
    details = rep.get("pages_detail") or []
    if not any(r.get("content_sig") for r in details):
        return []  # 앱 버전을 뺀 지문이 없는 예전 결과: 바뀌었는지 모른다
    old = {int(r["page"]): r.get("content_sig") for r in details}
    if rep.get("translation_source") == "samples.json":
        cards = None  # 엑셀·번역 캐시 없이 samples.json으로 넣은 결과 (예전 방식·시험용 프로젝트)
    else:
        xlsx = review_xlsx_for(fd)
        if xlsx:
            imp = import_translation(load_project(fd), xlsx)
            if imp.blocking:  # 엑셀을 쓸 수 없으면 ⑥이 막힌다: 그때 알리므로 여기서는 세지 않는다
                return []
            cards = imp.cards
        else:
            cards = cards_from_translation(fd)
    cleared = fd / "cleared"
    pages = workspace.included_pages(fd)
    have_meta = [p for p in pages if (cleared / "meta" / f"page-{p:03d}.json").exists()]  # 안 지운 쪽은 다시 넣을 쪽
    now = compose_signatures(fd, cleared, cards, pages=have_meta) if have_meta else {}
    return [p for p in pages if p not in old or (old[p] and now.get(p) != old[p])]


def _compose_with_cards(fd: Path, cards: dict, progress, cancel) -> _erase_compose.ComposeResult:
    """번역 카드(dict)로 바로 한글 넣기 (엑셀 없이)."""
    project = load_project(fd)
    return _erase_compose._compose_into_final(project, fd / "cleared", cards, "초벌 번역 (translate/cache.json)",
                                              progress, cancel)


def erase_icon_boxes(regions: dict | None, page_rect, template_regions) -> dict[str, list]:
    """쪽의 추출 결과 -> 지우기에 넘길 사람이 확정한 아이콘 자리 {칸: [(이름, 같은 이름의 몇째, 원본 쪽 pt 상자)]}.
    ② 원문 확인에서 확정한 자리(icon_boxes, 영역 그림 px)를 pt로 바꾼다. 상자 순서가 원문 순서와 어긋난 칸(위아래
    아이콘을 엇갈려 잡음)의 그 자리들은 넘기지 않는다: 그대로 쓰면 엉뚱한 아이콘을 지운다 (② 원문 확인이 ‘볼 것’으로 알린다)."""
    from app.icons import TOKEN_RE, region_box_to_pt

    by_name = {r.name: r for r in template_regions}
    out: dict[str, list] = {}
    for name, v in (regions or {}).items():
        src, boxes, reg = (v or {}).get("source"), (v or {}).get("icon_boxes"), by_name.get(name)
        if not isinstance(src, str) or not boxes or reg is None:
            continue
        pos: dict[tuple, tuple] = {}  # (이름, 몇째) -> (원문 줄, 그 줄의 몇째)
        seen: dict[str, int] = {}
        for li, line in enumerate(x for x in src.splitlines() if x.strip()):
            for oi, t in enumerate(TOKEN_RE.finditer(line)):
                k = seen.get(t.group(1), 0)
                seen[t.group(1)] = k + 1
                pos[(t.group(1), k)] = (li, oi)
        items = [(e["name"], int(e.get("k", 0)), e["box"]) for e in boxes
                 if isinstance(e, dict) and (e.get("name"), int(e.get("k", 0))) in pos and len(e.get("box") or []) == 4]
        bad = _out_of_order(items, pos)
        items = [it for it in items if (it[0], it[1]) not in bad]  # 엇갈린 자리만 빼고 (8쪽 house는 쓴다)
        if not items:
            continue
        conv = [(nm, k, region_box_to_pt(page_rect, reg, box)) for nm, k, box in items]
        conv = [(nm, k, b) for nm, k, b in conv if b is not None]
        if conv:
            out[name] = conv
    return out


def _out_of_order(items: list, pos: dict, tol: float = 2.0) -> set:
    """확정한 상자 순서가 원문 순서와 어긋나는 자리들 {(이름, 몇째)} (원문 앞 줄 아이콘이 뒤 줄 아이콘보다 완전히 아래,
    같은 줄 앞 아이콘이 완전히 오른쪽이면 두 자리 모두 — icons.order_conflicts와 같은 규칙)."""
    bad: set = set()
    for i, (na, ka, ba) in enumerate(items):
        for nb, kb, bb in items[i + 1:]:
            (a, ab), (b, bbx) = sorted([(pos[(na, ka)], ba), (pos[(nb, kb)], bb)])
            if a == b:
                continue
            if (ab[1] >= bbx[3] - tol) if a[0] != b[0] else (ab[0] >= bbx[2] - tol):
                bad |= {(na, ka), (nb, kb)}
    return bad


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
__all__ = [
    "TRANSLATE_MODELS",
    "translate_project",
    "game_dir",
    "review_xlsx_for",
    "export_project_excel",
    "cards_from_translation",
    "ProjectStepResult",
    "erase_project",
    "erase_sig",
    "KEEP_ORIGINAL",
    "erase_sources",
    "blank_regions",
    "icon_only_regions",
    "set_keep_original",
    "set_keep_paragraphs",
    "erase_keep_lines",
    "stale_erased_pages",
    "stale_composed_pages",
    "compose_stamp_shared",
    "files_needing_erase",
    "stale_erase_files",
    "erase_paused",
    "set_erase_paused",
    "set_card_limit",
    "compose_project",
    "image_sheet_layouts",
    "sheet_family",
    "EDITED_DIR",
    "EDITED_PDF",
    "EditedImportResult",
    "can_import_edited",
    "edited_sheet_images",
    "import_edited_pdf",
]

"""② 원문 확인의 칸(읽은 결과·다시 읽기)과 아이콘 동작."""

from __future__ import annotations

import copy
import dataclasses
import functools
import json
import logging
import re
import time
from difflib import SequenceMatcher
from dataclasses import dataclass
from pathlib import Path

from app import costs
from app import eventlog
from app import formats
from app import workspace
from app.project import load_project
from app.regions import text_only
from app.service import _base
from app.service import _extract
from app.service import _settings

log = logging.getLogger("cardtranslater.icons")  # 카드 보기 조작 기록 (나중에 로그로 무엇을 눌렀는지 본다)


# ---------------------------------------------------------------- 화면용: 원문 확인 (2차)


def _locked(fn):
    """추출 결과(쪽 파일)를 고치는 조작을 workspace.EXTRACT_LOCK 안에서 (뒤에서 다시 읽는 스레드와 섞이지 않게)."""
    import functools

    @functools.wraps(fn)
    def run(*a, **k):
        with workspace.EXTRACT_LOCK:
            return fn(*a, **k)
    return run


_review_due: set[Path] = set()  # 카드 보기에서 아이콘을 고쳐 검증 엑셀을 새로 만들어야 하는 프로젝트


def icon_review_due(project_dir: Path | str) -> bool:
    """카드 보기에서 고친 것이 아직 ‘아이콘_검증.xlsx’에 들어가지 않았나."""
    return Path(project_dir) in _review_due


@_locked
def flush_icon_review(project_dir: Path | str) -> None:
    """미뤄 둔 ‘아이콘_검증.xlsx’를 새로 만든다 (고친 것이 없으면 아무것도 안 함). 만드는 데 0.3초쯤 걸려 카드 보기의
    조작마다 만들면 화면이 멈춘다: 카드 보기는 닫을 때 뒤에서 한 번 부른다. 화면의 확정에는 이 엑셀을 쓰지 않는다."""
    from app import icons

    if Path(project_dir) not in _review_due:
        return
    try:
        info = workspace.load_project_info(project_dir)
        icons.export_review(info, icons.load_scan(info.game_dir / "work" / "icons"), info.game_dir / "아이콘_검증.xlsx")
    except FileNotFoundError:  # 그 사이 아이콘 목록·프로젝트를 지움: 만들 것이 없다
        pass
    except OSError:  # 엑셀이 열려 있으면 못 쓴다: 카드 보기를 다음에 닫을 때 다시 한다
        log.info("아이콘 검증 엑셀을 새로 만들지 못함", exc_info=True)
        return
    _review_due.discard(Path(project_dir))


@_locked
def drop_icon_review(project_dir: Path | str) -> None:
    """아이콘을 처음부터 다시 찾기 직전: 미뤄 둔 엑셀 만들기를 버리고(찾은 뒤 새로 만든다), 만드는 중이면 끝나기를 기다린다
    (만드는 동안 열어 둔 그림 때문에 작업 폴더를 지우지 못하거나 같은 엑셀을 둘이 쓰지 않게)."""
    _review_due.discard(Path(project_dir))


def _reader_kind(model: str) -> str:
    """읽은 방식: opus(정밀 읽기) | sonnet(보통 읽기) | haiku | "" (모르는 이름·‘지금 원문’).
    Gemini는 Pro가 정밀 읽기, Flash가 보통 읽기 자리다 (app.llm_gemini.GeminiClient.model_for)."""
    from app.settings import model_slot

    slot = model_slot(model)  # 설정 창에서 고른 저렴·고급 모델 (이름에 opus·pro가 없어도)
    if slot:
        return "opus" if slot == "strong" else "sonnet"
    low = (model or "").lower()
    if low.startswith("gemini"):
        return "opus" if "-pro" in low else "sonnet" if "flash" in low else ""
    return next((k for k in ("opus", "sonnet", "haiku") if k in low), "")


def extracted_cells(file_dir: Path | str) -> list[dict]:
    """파일의 추출 결과를 칸마다: {"page", "region", "kind", "source", "label", "uncertain", "note",
    "readings", "edited"}. 뺀 쪽은 빠지고, 아직 읽지 않은 쪽은 source=None.
    readings = 화면의 읽은 결과 표: 두 번 읽기 결과, 그 뒤에 마지막 ‘이 칸 다시 읽기’ 결과(reread=True) 하나.
    다시 읽기 결과만 있으면 지금 원문을 처음 줄(original=True)로 넣어 비교할 수 있게 한다."""
    from app import workspace
    from app.extract import (
        MODEL_LABEL, breaks_for_text, cell_rereads, keep_state, load_extracted, model_readings, verification_label,
    )

    def row(x: dict, **flags) -> dict:
        return {"model": MODEL_LABEL.get(x["model"], x["model"]), "source": x["source"],
                "reread": False, "original": False, "note": x.get("note", ""),
                "uncertain": bool(x.get("uncertain")), **flags}

    from app import font_plan

    fd = Path(file_dir)
    proj = load_project(fd)
    ext = load_extracted(fd)
    try:  # ‘문단마다 다른 글꼴’ 영역 (원문 편집 칸에 문단 나눔 표시 [====])
        region_modes = font_plan.region_font_modes(fd)
    except Exception:  # noqa: BLE001 - 설정을 못 읽으면 표시만 안 한다
        region_modes = {}

    def para_mode(reg) -> bool:
        # region_keep_mode와 같은 규칙 (카드별 영역 설정이 있으면 그것, 없으면 기본 영역 설정). 칸마다 프로젝트를
        # 다시 읽지 않도록 이미 읽은 영역(reg)으로 정한다
        mode = (getattr(reg, "style", None) or {}).get("font_mode") or region_modes.get(reg.name) or "cell"
        return mode == "sentence" and reg.kind == "text"
    out = []
    for pno in workspace.included_pages(fd):
        for reg in proj.template.regions_for(pno):
            r = (ext.get(pno) or {}).get(reg.name)
            readings = [row(x) for x in model_readings(r or {})]
            had_readings = bool(readings)
            # 다시 읽은 결과는 마지막 것만 보여 준다 (읽을 때마다 표에 줄이 쌓이지 않게. 기록은 파일에 모두 남는다).
            # 마지막이 정밀 읽기(Opus)가 아니면 가장 최근 정밀 읽기도 함께 (편집 칸 기본값·비교 기준이 그것이다)
            all_re = cell_rereads(r or {})
            keep = all_re[-1:]
            if keep and _reader_kind(keep[0].get("model")) != "opus":
                opus = [x for x in all_re[:-1] if _reader_kind(x.get("model")) == "opus"]
                keep = opus[-1:] + keep
            rereads = [row(x, reread=True) for x in keep]
            # 같은 방식(보통·정밀)으로 다시 읽었으면 처음의 그 결과는 보이지 않는다 (같은 모델의 예전 결과라 헷갈리고,
            # 표에 ‘보통 읽기’가 두 번 보였다. 기록은 파일에). 표시 이름 Sonnet·Opus와 모델 id 모두
            again = {_reader_kind(x["model"]) for x in rereads} - {""}
            readings = [x for x in readings if _reader_kind(x["model"]) not in again]
            # 처음부터 두 번 읽기 결과가 없을 때만 지금 원문을 비교 줄로 넣는다. 보통·정밀을 모두 다시 읽어 처음 결과가
            # 숨겨진 것이면 넣지 않는다 (처음 읽은 모델 이름 ‘Sonnet’이 ‘보통 읽기’로 보여 표에 보통 읽기가 둘이 되었다: 10쪽)
            if rereads and not had_readings and r is not None and r.get("source") is not None:
                first = "지금 원문" if r.get("edited_by") else (r.get("read_by") or "처음 읽은 결과")
                if _reader_kind(first) in again:  # 같은 방식으로 다시 읽은 것과 이름이 겹치면 (‘보통 읽기’ 둘)
                    first = "처음 읽은 결과"
                readings = [row({"model": first, "source": r["source"]}, original=True)]
            out.append({
                "page": pno, "region": reg.name, "kind": reg.kind,
                "source": None if r is None else r.get("source"),
                "label": "읽지 않음" if r is None else verification_label(r),
                "uncertain": bool(r and r.get("uncertain")),
                "note": (r or {}).get("note", ""),
                "readings": readings + rereads,
                "edited": bool(r and (r.get("edited_by") or r.get("checked_by"))),
                # 전체가 아이콘 — 번역 안 함 (아이콘 문단만으로 정했는데 글 줄이 모두 남길 줄인 칸도 칸 전체)
                "keep_original": keep_state(r)[0] == "whole",
                # ‘원본 그대로’: "" | whole(칸 전체) | partial(아이콘 문단만) | broken(아이콘 문단만인데 원문 줄 수가
                # 바뀌어 맞출 수 없음 — 칸 전체를 원본 그대로 둔다)
                "keep_mode": keep_state(r)[0],
                "keep_lines": keep_state(r)[1],  # partial일 때 원본 그대로 둘 원문 줄 번호 (빈 줄 포함, 0부터)
                "icon_changed": list((r or {}).get("icon_changed") or []),  # ② 원문 확인에서 자리가 바뀜
                # ② 원문 확인에서 ‘아이콘 아님’으로 뺀 [[?]] 수 (None = 그 기록 전에 정한 칸·정한 적 없음)
                "icon_removed": None if (r or {}).get("icon_removed") is None else int(r["icon_removed"]),
                # 문단마다 다른 글꼴 영역 (글 칸): 원문 편집 칸에 문단 나눔을 [====] 줄로 보이고 고칠 수 있다
                "paragraph_mode": para_mode(reg),
                # ②에서 정한 문단 나눔 (원문의 빈 줄 뺀 줄 번호), 정한 적이 없거나 맞출 수 없으면 None (기본 규칙)
                "paragraph_breaks": breaks_for_text(r, (r or {}).get("source")) if r else None,
            })
    return out


def icon_reread_pending(file_dirs) -> list[dict]:
    """② 원문 확인에서 아이콘 자리가 바뀌었는데 아직 다시 읽지 않은 칸 [{"file_dir", "page", "region"}].
    ‘나중에 (원문 확인에서)’를 고르면 ② 원문 확인을 열 때 이 칸들을 먼저 다시 읽는다."""
    from app import workspace
    from app.extract import keep_state, load_extracted

    out = []
    for fd in map(Path, file_dirs):
        inc = set(workspace.included_pages(fd))
        tpl = load_project(fd).template
        for pno, regs in sorted(load_extracted(fd).items()):
            if pno not in inc:
                continue
            # 영역을 지운 칸은 다시 읽을 수 없다. ‘글자만’ 영역은 아이콘을 찾지 않으므로 아이콘 때문에 다시 읽지 않는다
            names = {reg.name for reg in tpl.regions_for(pno) if not text_only(reg)}
            out += [{"file_dir": fd, "page": pno, "region": name} for name, r in regs.items()
                    if r and r.get("icon_reread") and r.get("icon_changed") and name in names
                    # 칸 전체 원본 그대로만 뺀다: 문장만 원본 그대로(partial)인 칸은 나머지 문장을 번역하므로 다시 읽는다
                    and not r.get("keep_original") and keep_state(r)[0] not in ("whole", "broken")]
    return out


def skip_icon_reread(cells: list[dict]) -> None:
    """원문 확인을 열 때 먼저 다시 읽기를 이 칸들은 하지 않는다 (취소했거나 그 칸만 읽지 못함).
    ‘확인 필요’·icon_changed는 그대로라 원문 확인에서 보이고 ‘이 칸 다시 읽기’로 읽을 수 있다."""
    from app.icons import extract_files

    for c in cells:
        fd, page, region = Path(c["file_dir"]), c["page"], c["region"]
        for f in extract_files(fd, page):
            rec = formats.read_page(f)
            cell = (rec.get("regions") or {}).get(region)
            if cell is None or "icon_reread" not in cell:
                continue
            cell.pop("icon_reread")
            formats.write_page(f, rec)


def known_icon_names(file_dir: Path | str) -> list[str]:
    """이 파일이 속한 게임의 아이콘 사전에 있는(이름을 정한) 아이콘 이름 (원문 확인 화면, 읽기만 함)."""
    from app import icons, workspace

    info = workspace.project_of(Path(file_dir))
    return sorted(icons.load_dictionary(info)["icons"]) if info else []


def region_crop(file_dir: Path | str, page: int, region: str) -> bytes:
    """원본에서 영역을 잘라 바로 세운 PNG (원문 확인 화면)."""
    import pymupdf

    from app.extract import ocr_excludes, region_crop_png

    fd = Path(file_dir)
    proj = load_project(fd)
    reg = next(r for r in proj.template.regions_for(page) if r.name == region)
    with pymupdf.open(proj.source_pdf) as d:  # 원문 확인도 모델이 본 그림 그대로 (읽기 제외 영역은 가림)
        return region_crop_png(d[page - 1], reg, 1600, exclude=ocr_excludes(proj.template, page))


def save_source(file_dir: Path | str, page: int, region: str, source, paragraph_breaks: list[int] | None = None) -> None:
    """사람이 고친 원문을 추출 결과에 저장한다 (확인 필요를 지우고, 모델이 읽은 값은 note에 남긴다).
    source: 글자 칸은 문자열, 태그 칸은 목록. 그 칸의 번역은 다음 번역 때 새 원문으로 다시 한다.
    paragraph_breaks: ②의 [====]로 정한 문단 나눔 (문단마다 다른 글꼴 영역, 빈 줄 뺀 줄 번호; None이면 그대로 둔다).
    기본 규칙과 같고 아직 정한 적이 없으면 적지 않는다 (나중에 규칙이 나아지면 따르게)."""
    from app.extract import PARAGRAPH_BREAKS, page_file
    from app.service._review import paragraph_starts

    fd = Path(file_dir)
    files = [p for p in (page_file(fd / "extract", page), fd / "extract" / f"page-{page:03d}.json") if p.exists()]
    if not files:  # 아직 읽지 않은 쪽: 손 입력으로 새로 만든다
        f = page_file(fd / "extract", page)
        f.parent.mkdir(parents=True, exist_ok=True)
        formats.write_page(f, {"page": page, "model": "사람", "regions": {}, formats.KEY: formats.PAGE})
        files = [f]
    with workspace.EXTRACT_LOCK:
        eventlog.emit_from("edit.saved", lambda: {**eventlog.where(fd), "page": page, "region": region,
                                                  **_source_edit(formats.read_page(files[0]), region, source)})
        _save_source_files(files, region, source, paragraph_breaks)


def _source_edit(rec: dict, region: str, source) -> dict:
    """이벤트 로그: 저장하기 직전의 칸(rec)과 사람이 저장하는 원문을 견준 것 (글은 빼고 개수만)."""
    from app.card_edits import norm
    from app.extract import cell_rereads, model_readings

    r = (rec.get("regions") or {}).get(region) or {}
    old, new = norm(r.get("source")), norm(source)
    reads = [*model_readings(r), *cell_rereads(r)]
    made_by = r.get("read_by")
    if not made_by and model_readings(r) and (
            (r.get("note") or "").startswith("두 모델이 다르게 읽음") or ICON_PRECISE_NOTE in (r.get("note") or "")):
        made_by = model_readings(r)[-1].get("model")  # 1.60.1까지 읽은 칸은 read_by가 없다: 원문은 마지막으로 읽은 모델의 것
    saved = _icon_core(source, r.get("icon_numbers"))  # 아이콘 그림에 넣어 원문에서 뺀 숫자는 되살려 견준다
    return {"what": "source", "changed": old != new, "chars": len(old), "chars_changed": eventlog.chars_changed(old, new),
            "first": not (r.get("edited_by") or r.get("checked_by")),  # 사람이 이 칸을 처음 저장함
            "flagged": bool(r.get("uncertain")),  # ‘확인 필요’였다
            "made_by": made_by or (rec.get("model") if r.get("source") is not None else None),
            "readings": [x.get("model") for x in reads] or None,
            # 저장한 글과 같게 읽은 모델 (아이콘 이름·공백·전각/반각은 보지 않음): 두 번째 확인이 맞았는지
            "same_as": [x.get("model") for x in reads if _icon_core(x.get("source")) == saved] or None}


def _save_source_files(files, region: str, source, paragraph_breaks) -> None:
    from app.extract import PARAGRAPH_BREAKS
    from app.service._review import paragraph_starts

    for f in files:
        rec = formats.read_page(f)
        r = rec.setdefault("regions", {}).setdefault(region, {"source": None, "uncertain": False, "note": ""})
        old = r.get("source")
        r["uncertain"] = False
        r.pop("icon_changed", None)  # 아이콘 정의 뒤 확인할 칸: 사람이 보고 저장했으니 풀린다
        r.pop("icon_reread", None)
        r.pop("icon_settled", None)  # ‘아이콘 고침’ 알림도: 사람이 보고 저장했다
        if paragraph_breaks is not None and isinstance(source, str):
            br = sorted({int(i) for i in paragraph_breaks})
            if PARAGRAPH_BREAKS in r or br != paragraph_starts(source):
                r[PARAGRAPH_BREAKS] = br
        if old == source:  # 고치지 않고 저장 = 사람이 보고 맞다고 확인함
            r["checked_by"] = "사람"
            if not r.get("edited_by"):
                r["note"] = "사람이 확인 (읽은 그대로)"
        else:
            r["source"] = source
            kp = _remap_blank_lines(old, source, r.get("keep_paragraphs"))
            if kp is not None:
                # 빈 줄만 넣거나 뺐다: 아이콘 문단만 원본 그대로의 줄 번호를 새 원문에 맞춘다
                # (그대로 두면 줄 수가 달라 ‘맞출 수 없음’ → 칸 전체가 말없이 원본 그대로가 된다). 아이콘·숫자도 그대로
                r["keep_paragraphs"] = kp
            else:
                # 아이콘에 넣으며 뺀 숫자의 기록(몇 번째 [[…]], 그 옆 숫자)은 예전 원문 기준이다. 새 원문에 두면
                # ‘다시 정하기’가 숫자를 엉뚱한 자리에 되살리므로 버린다 (숫자는 사람이 고친 원문에 있는 그대로)
                r.pop("icon_numbers", None)
                r.pop("icon_number_note", None)
            r["edited_by"] = "사람"
            r["note"] = (f"사람이 고침 (모델: {json.dumps(old, ensure_ascii=False)})" if old is not None
                         else "사람이 입력")
        formats.write_page(f, rec)  # 임시 파일로 쓰고 바꿔 넣기 (뒤에서 지우는 스레드가 읽는 중이면 다시 시도)


def _remap_blank_lines(old, new, kp: dict | None) -> dict | None:
    """원문이 빈 줄만 달라졌을 때(글 줄은 순서·글 그대로) 아이콘 문단만 원본 그대로(keep_paragraphs)의 줄 번호·줄 수를
    새 원문에 맞춘 값. 빈 줄 말고도 바뀌었거나 그 기록이 없으면 None (예전처럼: 줄 수가 달라지면 맞출 수 없는 칸)."""
    if not kp or not isinstance(old, str) or not isinstance(new, str):
        return None
    o_rows, n_rows = old.split("\n"), new.split("\n")
    o_idx = [i for i, t in enumerate(o_rows) if t.strip()]
    n_idx = [i for i, t in enumerate(n_rows) if t.strip()]
    if [o_rows[i] for i in o_idx] != [n_rows[i] for i in n_idx] or kp.get("n") != len(o_rows):
        return None
    from app.extract import keep_row_print

    where = dict(zip(o_idx, n_idx))  # 예전 글 줄 번호 -> 새 번호 (남길 줄 중 빈 줄은 뺀다)
    lines = sorted(where[i] for i in kp.get("lines") or [] if i in where)
    out = {**kp, "lines": lines, "n": len(n_rows)}
    if isinstance(kp.get("rows"), list):
        out["rows"] = [keep_row_print(n_rows[i]) for i in lines]
    return out


@dataclass
class RereadResult:
    state: str  # done | paused | blocked
    source: object = None  # 다시 읽은 원문 (글자 칸은 문자열, 태그 칸은 목록)
    uncertain: bool = False
    note: str = ""
    spent_usd: float = 0.0  # API로 실제 쓴 비용
    equiv_usd: float = 0.0  # Claude Code 요금제로 읽은 분량의 API 정가 환산 (청구되지 않음)
    reason: str = ""  # 멈춘·못 한 이유
    retry_after: str | None = None
    # 아이콘이 바뀐 칸을 정밀 읽기로 읽어(double=True) 그 결과를 원문으로 씀 (아이콘 수가 원문과 같을 때)
    settled: bool = False


CELL_BLOCKED = ("다시 읽지 못했습니다", "응답에 이 칸의 결과가 없습니다")  # 로그인·한도가 아닌, 그 칸만의 실패


def reread_cells(cells: list[dict], *, model: str | None = None, engine: str | None = None, client=None,
                 progress: _base.ProgressFn | None = None, cancel: _base.CancelToken | None = None) -> dict:
    """② 원문 확인에서 아이콘 자리가 바뀐 칸을 차례로 다시 읽는다. cells: [{"file_dir", "page", "region"}].
    model=None(기본): 정밀 읽기(원문 추출 꼼꼼히 모드의 다시 확인 모델) 하나로만 읽어 그 결과를 원문으로 쓴다
    (확정한 [[이름]]·그림에 넣은 옆 숫자는 옮김, icon_changed가 풀림). 아이콘 수가 원문과 다르면 쓰지 않고
    ‘아이콘 고침 · 확인 필요’로 둔다 (사용자 요청: 보통 읽기와 견주지 않는다).
    model을 주면 그 모델로 한 번만 읽어 rereads에 덧붙인다 (예전 동작, 원문·상태는 그대로).
    {"done": 읽은 수, "settled": 확인이 끝난 수, "failed": [(칸, 이유)], "state": done|paused|blocked, "reason",
    "retry_after", "spent_usd"}.
    한도에 걸리면 거기서 멈춘다 (남은 칸은 ‘확인 필요’로 남아 원문 확인에서 하나씩 다시 읽을 수 있다)."""
    progress = progress or _base._noop
    out = {"done": 0, "settled": 0, "failed": [], "state": "done", "reason": "", "retry_after": None,
           "spent_usd": 0.0}
    for i, c in enumerate(cells):
        if cancel:
            cancel.check()
        progress(_base.ProgressEvent("reread", i, len(cells), f"{c['page']}쪽 {c['region']} 다시 읽는 중"))
        with _base.cancelling(cancel):  # 취소하면 읽던 칸도 기다리지 않는다
            if model is None:
                r = reread_region(c["file_dir"], c["page"], c["region"], engine=engine, client=client, double=True)
            else:
                r = reread_region(c["file_dir"], c["page"], c["region"], model=model, engine=engine, client=client)
        out["spent_usd"] += r.spent_usd
        if r.state == "done":
            out["done"] += 1
            out["settled"] += bool(getattr(r, "settled", False))
        elif r.state == "blocked" and r.reason.startswith(CELL_BLOCKED):  # 이 칸만의 문제: 기록하고 다음 칸
            out["failed"].append((f"{c['page']}쪽 {c['region']}", r.reason))
            skip_icon_reread([c])  # 다음에 원문 확인을 열 때 또 읽지(돈을 쓰지) 않는다 — ‘이 칸 다시 읽기’로 읽는다
        elif r.state in ("paused", "blocked"):
            out.update(state=r.state, reason=r.reason, retry_after=r.retry_after)
            # 한도·로그인: 남은 칸은 다음에 원문 확인을 열 때 또 자동으로 읽지 않는다 (또 한도에 걸려 못 넘어감).
            # ‘확인 필요’·icon_changed는 남아 원문 확인에서 ‘이 칸 다시 읽기’로 읽는다
            skip_icon_reread(cells[i:])
            break
        else:
            out["failed"].append((f"{c['page']}쪽 {c['region']}", r.reason))
            skip_icon_reread([c])
    progress(_base.ProgressEvent("reread", len(cells), len(cells), "다시 읽기 끝"))
    return out


def reread_region(file_dir: Path | str, page: int, region: str, *, model: str = "opus",
                  engine: str | None = None, client=None, double: bool = False,
                  progress: _base.ProgressFn | None = None, cancel: _base.CancelToken | None = None) -> RereadResult:
    """원문 확인 화면에서 고른 칸 하나만 다시 읽는다. 결과는 그 칸의 rereads에 덧붙이고, 원문(source)·
    readings(두 번 읽기 결과)·확인 필요는 바꾸지 않는다 — 칸 상태는 사람이 보고 저장할 때 바뀐다.
    double=True: ② 원문 확인에서 아이콘 자리가 바뀐 칸 — 정밀 읽기(원문 추출 꼼꼼히 모드의 다시 확인 모델) 하나로만 읽어
    그 결과를 원문으로 쓴다 (_adopt_precise, 사용자 요청: 보통 읽기와 견주지 않는다). model은 쓰지 않는다.
    시험 모드·뺀 쪽이어도 읽는다(사람이 고른 칸).
    한도·로그인 문제는 state="paused"·"blocked"로 돌려준다 (예외 아님). cancel: 답을 기다리는 동안에도 보고, 취소하면
    칸을 바꾸지 않고 Cancelled (막 온 답도 버린다. 안 주면 부른 쪽의 cancelling을 따른다). progress는 쓰지 않는다 (칸 하나라 단계가 없다)."""
    from app.extract import resolve_model
    from app.progress import call_or_leave

    log = logging.getLogger("cardtranslater.extract")
    fd = Path(file_dir)
    try:
        model_ids = ([resolve_model(_extract.EXTRACT_MODES["double-check"][1])] if double
                     else [resolve_model(model)])
    except ValueError as e:
        return RereadResult("blocked", reason=str(e))
    proj = load_project(fd)
    reg = next((r for r in proj.template.regions_for(page) if r.name == region), None)
    if reg is None:
        return RereadResult("blocked", reason=f"{page}쪽에 ‘{region}’ 영역이 없습니다")
    if client is None:
        try:
            client = _settings.ai_client(engine)
        except Exception as e:  # noqa: BLE001  (키·claude 명령이 없을 때 등)
            return RereadResult("blocked", reason=f"AI에 연결할 수 없습니다: {e}")
    costs.attach(client, fd)
    try:
        boxed = _boxed_icon_lines(fd, page, reg)
    except Exception:  # noqa: BLE001 - 아이콘 자리를 모르면 가리지 않고 읽는다
        log.warning("감싼 아이콘 자리를 찾지 못해 가리지 않고 읽음: %d쪽", page, exc_info=True)
        boxed = None
    if boxed:
        proj = _with_icon_masks(proj, reg, boxed)
    entries: list[dict] = []
    spent = equiv = 0.0
    for model_id in model_ids:
        read = functools.partial(_read_cell, client, proj, page, reg, model_id, fd / "extract")
        if cancel is None:
            got = read()
        else:
            with _base.cancelling(cancel):
                got = call_or_leave(read, cancel)
        if isinstance(got, RereadResult):  # 멈춤·실패: 먼저 읽은 결과는 ‘이 칸 다시 읽기’ 결과로 남긴다 (쓴 돈을 버리지 않게)
            if entries:
                _update_cell(fd, page, region, lambda cell: cell.setdefault("rereads", []).extend(entries))
            got.spent_usd += spent
            got.equiv_usd += equiv
            return got
        entry, s, e = got
        if boxed:
            try:
                _put_boxed_icons(entry, boxed)
            except Exception:  # noqa: BLE001 - 돈을 들여 읽은 글은 버리지 않는다 (아이콘 수가 달라 사람이 확인한다)
                log.warning("가린 아이콘 줄을 되돌려 넣지 못함: %d쪽", page, exc_info=True)
        entries.append(entry)
        spent, equiv = spent + s, equiv + e
    if double:
        b = entries[0]
        _restore_icon_lines(fd, page, region, b)
        settled = _update_cell(fd, page, region, lambda cell: _adopt_precise(cell, b))
        log.info("아이콘 고친 칸 정밀 읽기: %d쪽 %s (%s)", page, region,
                 "원문으로 씀" if settled else "아이콘 수가 달라 확인 필요")
        return RereadResult("done", b["source"], b["uncertain"], b["note"], spent, equiv, settled=bool(settled))

    # 이미 읽은 칸에만 덧붙인다 (아직 읽지 않은 칸은 편집 칸에 넣어 주고, 저장할 때 원문이 생긴다)
    def add(cell: dict):
        cell.setdefault("rereads", []).append(entries[0])
        cell.pop("icon_reread", None)  # ② 원문 확인 뒤 다시 읽기를 마침
    _update_cell(fd, page, region, add)
    log.info("칸 다시 읽음: %d쪽 %s (%s)", page, region, model_ids[0])
    e0 = entries[0]
    return RereadResult("done", e0["source"], e0["uncertain"], e0["note"], spent, equiv)


@dataclass
class _BoxedIcons:
    """사람이 감싼, 혼자 한 줄을 차지하는 아이콘 줄들 (다시 읽을 때 가리고, 읽은 글에 [[?]] 줄로 되돌려 넣는다)."""

    img: object  # 영역 그림 (자리 px의 기준)
    source: str  # 지금 원문
    lines: list  # 원문 차례대로 줄마다 그 줄 아이콘들의 상자 [(x0, y0, x1, y1), …]
    all_icons: bool  # 원문의 아이콘이 모두 이 줄들에 있다
    before: list  # 줄마다 원문에서 그 앞에 있는 글 줄 수 (숫자·아이콘만 있는 줄은 세지 않는다)
    counts: list | None = None  # 줄마다 원문의 [[…]] 수 (지우기로 해 확정하면 빠질 것도 센다). None이면 상자 수

    def tokens(self) -> list[int]:
        return self.counts or [len(ln) for ln in self.lines]


def _alone_in_row(img, boxes: list[tuple]) -> bool:
    """상자들과 같은 높이에 상자 밖 인쇄가 없는가 (그 줄이 모두 상자 안이다). 상자보다 훨씬 크거나 영역을 가로지르는 것(테두리)은
    보지 않는다. 영역 가장자리에 걸린 실낱(카드 테두리가 2px쯤 남은 조각)도 보지 않는다: 그것 때문에 상자를 가리지 않고 읽었다.
    상자보다 조금 큰 글자(‘3 [[?]]’의 3)는 인쇄로 본다."""
    from app import icons

    y0, y1 = min(b[1] for b in boxes), max(b[3] for b in boxes)
    em = min(y1 - y0, min(img.shape[:2]) / 15)  # 글자 크기쯤: 큰 상자 높이로 재면 종이 질감까지 잉크로 잡힌다
    comps, _rules = icons._text_components(icons._ink(img, em))
    H, W = img.shape[:2]
    thin = max(3, 0.06 * em)  # 잉크로 잰 폭 (_ink가 1px쯤 넓힌다). 위·아래 끝에 닿은 것은 _text_components가 이미 뺀다
    return not any(a >= 30 and max(cw, ch) >= 0.25 * em and ch <= 2 * (y1 - y0) and ch < 0.6 * H and cw < 0.6 * W
                   and not (cw <= thin and (cx <= 1 or cx + cw >= W - 1))
                   and min(cy + ch, y1) - max(cy, y0) >= 0.3 * min(ch, y1 - y0)
                   and not any(b[0] <= cx + cw / 2 <= b[2] for b in boxes) for cx, cy, cw, ch, a in comps)


PRINT_DIFF = 40  # 바탕색과 이만큼 다르면 인쇄 (종이 얼룩은 20 안, icons_place._box_reach와 같은 기준)


def _nothing_between(img, boxes: list[tuple], y0: float, y1: float, beside: bool = False) -> bool:
    """높이 y0~y1에 상자들 밖의 인쇄가 없는가. 어두운 카드의 밝은 인쇄도 본다. 영역을 가로지르는 테두리·영역 끝의 실낱과,
    바탕과 색이 거의 같은 종이 얼룩은 보지 않는다 (글 줄 가장자리의 얼룩은 글자 크기만큼 크게도 잡힌다).
    beside: 상자 옆을 본다 — 그 높이에 조금이라도 걸친 키 큰 것까지 (아니면 절반 넘게 들어온 것만: 아래 글 줄은 빼고)."""
    import numpy as np

    from app import icons

    y0, y1 = int(max(0, y0)), int(min(img.shape[0], y1))
    if y1 - y0 < 1:
        return True
    H, W = img.shape[:2]
    em = min(H, W) / 15
    band = img[y0:y1].astype(np.int16)
    out = np.ones(band.shape[:2], bool)  # 바탕색은 상자 밖에서 잰다 (큰 그림이 높이를 거의 다 채운다)
    for b in boxes:
        out[max(0, int(b[1]) - y0):max(0, int(b[3]) - y0), max(0, int(b[0])):max(0, int(b[2]))] = False
    if not out.any():
        return True
    paper = np.median(band[out], axis=0)
    differs = (np.abs(band - paper).max(axis=-1) > PRINT_DIFF) & out

    def printed(cx, cy, cw, ch, a) -> bool:
        if a < 30 or max(cw, ch) < 0.25 * em or ch >= 0.6 * H or cw >= 0.6 * W:
            return False
        if cw <= max(3, 0.06 * em) and (cx <= 1 or cx + cw >= W - 1):
            return False
        shared = min(cy + ch, y1) - max(cy, y0)
        if shared < (0.3 * min(ch, y1 - y0) if beside else 0.5 * ch):
            return False
        if any(b[0] <= cx + cw / 2 <= b[2] and (beside or b[1] <= cy + ch / 2 <= b[3]) for b in boxes):
            return False
        here = differs[max(0, cy - y0):max(0, cy + ch - y0), cx:cx + cw]
        return here.size > 0 and float(here.mean()) >= 0.05

    return not any(printed(*(int(v) for v in c)) for pic in (img, 255 - img)
                   for c in icons._text_components(icons._ink(pic, em))[0])


def _row_inside(img, b: tuple) -> bool:
    """상자와 같은 높이의 인쇄가 모두 상자 안인가."""
    return _alone_in_row(img, [b]) and _nothing_between(img, [b], b[1], b[3], beside=True)


def _dropped_line_box(img, i: int, line: dict, lines: list[dict], text: dict[int, list]) -> tuple | None:
    """아이콘을 모두 지우거나 합친 줄(원문 i째)이 들어 있는, 사람이 잡은 상자. 분명하지 않으면 None (그 줄은 세지 않는다).
    그림 하나를 두 줄로 읽은 칸을 상자 하나로 감싸고 나머지를 지우면 둘째 줄에는 상자가 하나도 없다.
    - 합친 자리: 합친 아이콘의 상자. 따로 찾은 자리: 그 자리를 거의 다 덮은 상자.
    - 자리를 모르는 것: 글 줄 없이 이어진 아이콘 줄의 상자이고, 상자 옆과 그 글 줄까지 사이에 다른 인쇄가 없을 때만.
    숫자·기호도 있는 줄(‘3 [[?]]’)은 상자 옆에 인쇄가 없을 때만: 상자 밖의 숫자를 잃거나 다른 줄로 옮긴다.
    line·lines: {"row": 원문 줄 순번, "boxes": 상자들, "near": 앞의 글 줄 수, "gone": [(합친 상자 | None, 찾은 자리 | None)],
    "pure": 아이콘만 있는 줄}.
    text: 확실한 글 줄 {원문 줄 순번: 자리}."""
    every = [b for ln in lines for b in ln["boxes"]]
    hosts, unknown = [], False
    for host, own in line["gone"]:
        if own:
            area = max(1.0, (own[2] - own[0]) * (own[3] - own[1]))
            b = next((b for b in every if max(0, min(b[2], own[2]) - max(b[0], own[0]))
                      * max(0, min(b[3], own[3]) - max(b[1], own[1])) >= VERTICAL_COVER_MIN * area), None)
            if b is None:
                return None
            hosts.append(b)
        elif host is not None:
            if host not in every:
                return None
            hosts.append(host)
        else:
            unknown = True
    if not unknown:
        return hosts[0] if hosts and (line["pure"] or all(_row_inside(img, b) for b in set(hosts))) else None
    beside = [ln for ln in lines if ln["near"] == line["near"]]  # 글 줄 없이 이어진 아이콘 줄
    if not beside:
        return None
    near = min(beside, key=lambda ln: abs(ln["row"] - i))
    if len(near["boxes"]) != 1:  # 상자가 여럿이면 어느 상자 안인지 모른다
        return None
    b = near["boxes"][0]
    if near["row"] < i:
        after = [t for k, t in text.items() if k > i]
        if not after:
            return None  # 아래 글 줄의 자리를 모른다
        y0, y1 = b[3], min(t[1] for t in after)
    else:
        before = [t for k, t in text.items() if k < i]
        if not before and line["near"]:
            return None
        y0, y1 = max((t[3] for t in before), default=0.0), b[1]
    return b if _row_inside(img, b) and _nothing_between(img, every, y0, y1) else None


def _rest_in_box(info, res, occ_id: str, box) -> list[tuple[str, bool]]:
    """방금 잡은 상자 안에 든 같은 칸의 다른 [[?]] [(자리 id, 다른 줄인가)] (원문 차례). 이미 정한 자리는 빼고.
    찾은 자리는 상자가 거의 다 덮을 때, 자리를 모르는 것은 그 줄이 상자 안이 분명할 때만 (_dropped_line_box와 같은 기준:
    ‘포함’으로 합친 칸을 다시 읽을 때도 그 기준을 지난다)."""
    from app import icons, icons_place
    from app.erase_text import is_icon_line
    from app.extract import load_extracted

    o = next(x for x in res.occurrences if x.id == occ_id)
    src = (load_extracted(icons.occ_dir(info, o.file)).get(o.page, {}).get(o.region) or {}).get("source")
    if not isinstance(src, str):
        return []
    slots = icons_place.cell_occurrences(res, o, src)
    rows = [ln for ln in src.split("\n") if ln.strip()]
    where, text_before, n_text = {}, [], 0  # 토큰 순번 -> 줄, 줄마다 그 앞의 글 줄 수
    for i, ln in enumerate(rows):
        for _t in icons.TOKEN_RE.findall(ln):
            where[len(where)] = i
        text_before.append(n_text)
        n_text += not is_icon_line(icons.FORMAT_TAG_RE.sub("", ln))
    at = next((where[ti] for ti, x in slots.items() if x.id == o.id and ti in where), None)
    if at is None:
        return []
    box = tuple(float(v) for v in box)
    img = sure = None
    inside: dict[int, bool] = {}  # 줄 -> 자리를 모르는 아이콘까지 상자 안인가
    out = []
    for ti, x in sorted(slots.items()):
        gi = res.groups.get(x.group) or {}
        if x.id == o.id or x.named or x.set_of or ti not in where or gi.get("not_icon") or gi.get("absorbed") \
                or (gi.get("staged") or {}).get("not_icon"):
            continue
        i = where[ti]
        if len(x.box or []) == 4:
            b = x.box
            cover = max(0, min(box[2], b[2]) - max(box[0], b[0])) * max(0, min(box[3], b[3]) - max(box[1], b[1]))
            if cover >= VERTICAL_COVER_MIN * max(1.0, (b[2] - b[0]) * (b[3] - b[1])):
                out.append((x.id, i != at))
            continue
        if i not in inside:
            img = icons_place._occ_picture(info, o)[0] if img is None else img
            lo, hi = sorted((i, at))
            if i == at:
                inside[i] = _row_inside(img, box)
            elif not is_icon_line(icons.FORMAT_TAG_RE.sub("", rows[i])) or text_before[hi] - text_before[lo + 1]:
                inside[i] = False  # 글 줄 속이거나, 두 줄 사이에 글 줄이 있다
            else:
                sure = icons_place.sure_text_rows(img, rows) if sure is None else sure
                line = {"row": i, "boxes": [], "near": 0, "gone": [(None, None)], "pure": False}
                inside[i] = _dropped_line_box(img, i, line, [{"row": at, "boxes": [box], "near": 0}], sure) is not None
        if inside[i]:
            out.append((x.id, i != at))
    return out


def _boxed_icon_lines(fd: Path, page: int, reg) -> _BoxedIcons | None:
    """그 칸에서 가리고 읽을 아이콘 줄. 아이콘·숫자·기호만 있는 줄이고 그 줄 아이콘의 자리를 모두 알 때만 (글 줄 속 아이콘을
    가리면 자리를 잃는다). 아이콘을 모두 지우거나 합친 줄은 사람이 잡은 상자 안이 분명할 때만 (_dropped_line_box). 글 줄에 걸친 상자, 글 줄이 없는 칸(가리면 빈 그림이 된다)은 가리지 않는다. 없으면 None.
    자리: 확정한 아이콘은 칸의 icon_boxes, 확정하기 전에 사람이 감싼 것은 찾기 결과(scan.json)."""
    from app import icons, icons_place
    from app.erase_text import is_icon_line
    from app.extract import load_extracted

    cell = (load_extracted(fd).get(page) or {}).get(reg.name) or {}
    src = cell.get("source")
    if not isinstance(src, str) or not icons.TOKEN_RE.search(src):
        return None
    boxes: dict[int, tuple] = {}
    dropped: dict[int, tuple] = {}  # -> (합친 아이콘의 상자 | None, 찾은 자리 | None). 지우기로 했거나 옆 아이콘에 합친 자리 (확정하기 전이라 원문에는 아직 있다)
    saved = {(e["name"], e["k"]): e["box"] for e in cell.get("icon_boxes") or [] if len(e.get("box") or []) == 4}
    seen: dict[str, int] = {}
    names = [t.group(1) for t in icons.TOKEN_RE.finditer(src)]
    n_saved = [name for name, _k in saved]
    for ti, name in enumerate(names):
        k = seen.get(name, 0)
        seen[name] = k + 1
        # 자리를 모르는 것이 있거나 원문을 고쳐 같은 이름의 수가 다르면 몇 번째 자리인지 믿을 수 없다
        if (name, k) in saved and n_saved.count(name) == names.count(name):
            boxes[ti] = tuple(float(v) for v in saved[(name, k)])
    info = workspace.project_of(fd)
    work = info.game_dir / "work" / "icons" if info is not None else None
    if work is not None and (work / "scan.json").exists():
        res = icons.load_scan(work)
        a = next((o for o in res.occurrences if o.page == page and o.region == reg.name
                  and icons.occ_dir(info, o.file).resolve() == fd.resolve()), None)
        by_id = {o.id: o for o in res.occurrences}
        for ti, o in (icons_place.cell_occurrences(res, a, src) if a is not None else {}).items():
            gi = res.groups.get(o.group) or {}
            if gi.get("not_icon") or gi.get("absorbed") or (gi.get("staged") or {}).get("not_icon"):
                h = by_id.get(gi.get("absorbed") or "")
                dropped[ti] = (tuple(float(v) for v in h.box) if h is not None and h.manual and len(h.box or []) == 4 else None,
                               tuple(float(v) for v in o.box) if len(o.box or []) == 4 else None)
                boxes.pop(ti, None)
            elif o.manual and len(o.box or []) == 4:
                boxes[ti] = tuple(float(v) for v in o.box)
    img = icons.source_region(load_project(fd).source_pdf, page, reg)[0]
    lines, gone, ti, n_text = [], [], 0, 0
    row = -1  # 빈 줄을 뺀 원문 줄 순번 (sure_text_rows와 같다)
    for ln in src.split("\n"):
        row += bool(ln.strip())
        here = range(ti, ti + len(icons.TOKEN_RE.findall(ln)))
        ti = here.stop
        known = [boxes[k] for k in here if k in boxes]
        if here and all(k in boxes or k in dropped for k in here) and is_icon_line(icons.FORMAT_TAG_RE.sub("", ln)):
            e = {"row": row, "boxes": known, "near": n_text, "count": len(here)}
            # 지운 아이콘이나 ‘+’ 같은 기호·숫자가 함께 있는 줄(‘[[?]] + [[?]]’을 한 상자로 감쌈)은 줄이 모두 상자 안일 때만
            pure = len(known) == len(here) and not icons.TOKEN_RE.sub("", ln).strip()
            if not known:
                gone.append({**e, "gone": [dropped[k] for k in here],
                             "pure": not icons.TOKEN_RE.sub("", icons.FORMAT_TAG_RE.sub("", ln)).strip()})
            elif pure or _alone_in_row(img, known):
                lines.append(e)
        n_text += bool(ln.strip()) and not is_icon_line(ln)
    if not lines or not n_text:
        return None
    rows = [ln for ln in src.split("\n") if ln.strip()]
    sure = icons_place.sure_text_rows(img, rows)
    text = [(t, len(icons.FORMAT_TAG_RE.sub("", rows[i]).strip())) for i, t in sure.items()]

    def covers_text(b) -> bool:
        """글 줄을 덮는 상자. 짧은 글이 통째로 든 것만 사람이 그림으로 감싼 글자(‘FREE’)로 본다: 조금이라도 밖에 남으면
        가리고 읽은 글이 토막 나고, 긴 줄은 상자를 너무 크게 잡은 것일 수 있다."""
        def inside(t) -> bool:
            return b[0] - 3 <= t[0] and b[1] - 3 <= t[1] and t[2] <= b[2] + 3 and t[3] <= b[3] + 3

        return any(max(0, min(b[2], t[2]) - max(b[0], t[0])) * max(0, min(b[3], t[3]) - max(b[1], t[1]))
                   > 0.1 * (t[2] - t[0]) * (t[3] - t[1]) and not (n <= 12 and inside(t)) for t, n in text)

    lines = [ln for ln in lines if not any(covers_text(b) for b in ln["boxes"])]
    if not lines:
        return None
    inside = [(ln, _dropped_line_box(img, ln["row"], ln, lines, sure)) for ln in gone]
    lines = sorted(lines + [{**ln, "boxes": [b]} for ln, b in inside if b is not None], key=lambda ln: ln["row"])
    counts = [ln["count"] for ln in lines]
    return _BoxedIcons(img, src, [ln["boxes"] for ln in lines], sum(counts) == ti, [ln["near"] for ln in lines], counts)


def _with_icon_masks(proj, reg, boxed: _BoxedIcons):
    """감싼 아이콘 자리를 가리고 읽는 proj (사본. 저장하지 않는다). 그대로 보내면 아이콘 그림 속 숫자·글자(‘2’·‘FREE’)를
    또 읽어 원문에 넣었다."""
    H, W = boxed.img.shape[:2]
    turned = int((reg.style or {}).get("rotate", 0)) % 360 == 180  # 자리 px는 바로 세운 그림 기준
    masks = []
    r = reg.rect
    rx, ry = max(0.0, r.x), max(0.0, r.y)  # 영역 그림은 쪽 안쪽만이다
    rw, rh = min(1.0, r.x + r.w) - rx, min(1.0, r.y + r.h) - ry
    for x0, y0, x1, y1 in dict.fromkeys(b for ln in boxed.lines for b in ln):  # 두 줄이 같은 상자일 수 있다
        if turned:
            x0, y0, x1, y1 = W - x1, H - y1, W - x0, H - y0
        masks.append(dataclasses.replace(reg, rect=type(r)(rx + rw * x0 / W, ry + rh * y0 / H,
                                                           rw * (x1 - x0) / W, rh * (y1 - y0) / H)))
    out = copy.copy(proj)
    out.template = copy.copy(proj.template)
    out.template.icon_masks = masks
    return out


def _lines_above(src_text: list[str], n: int, read_text: list[str]) -> int:
    """원문에서 글 줄 n개 뒤에 있던 아이콘 줄이 읽은 글에서는 글 줄 몇 개 뒤인가. 글 줄 수가 같으면 n.
    상자 속 글자(‘FREE FREE’)는 가려져 읽은 글에 없으므로, 줄 수가 다르면 앞·뒤 글과 가장 잘 맞는 자리로."""
    from app.erase_text import _TOKEN

    if not src_text or len(src_text) == len(read_text):
        return n

    def best(line: str, among: list[str]) -> float:
        a = _TOKEN.sub("", line)
        return max((SequenceMatcher(None, a, _TOKEN.sub("", x), autojunk=False).ratio() for x in among), default=0.0)

    up, down = [best(r, src_text[:n]) for r in read_text], [best(r, src_text[n:]) for r in read_text]
    return max(range(len(read_text) + 1), key=lambda g: (sum(up[:g]) + sum(down[g:]), -abs(g - n)))


def _put_boxed_icons(entry: dict, boxed: _BoxedIcons) -> None:
    """가리고 읽은 글(entry)에 그 아이콘 줄을 [[?]]로 넣는다. 자리는 그림에서 글 줄과의 위아래로 정한다. 다른 아이콘도 있거나
    자리를 정하지 못하면 지금 원문에서 그 앞에 있던 글 줄 수로 (가린 아이콘은 모델이 못 보았으니 빠뜨리지 않는다).
    읽은 그대로의 글은 entry["read"]에 남긴다."""
    from app.erase_text import is_icon_line
    from app.icons import PLACEHOLDER, TOKEN_RE
    from app.icons_place import own_line_gap

    read = entry["source"]
    if not isinstance(read, str):
        return
    rows = [ln for ln in read.split("\n") if ln.strip()]
    if all(is_icon_line(ln) for ln in rows):
        return  # 글이 있는 칸인데 글이 없는 답: 아이콘만 채우면 수가 맞아 원문이 이 답으로 바뀌고 본문을 잃는다
    tops = [min(b[1] for b in ln) for ln in boxed.lines]
    gaps: list = []
    if rows and boxed.all_icons and not TOKEN_RE.search(read) and tops == sorted(tops):
        for ln in boxed.lines:
            box = (min(b[0] for b in ln), min(b[1] for b in ln), max(b[2] for b in ln), max(b[3] for b in ln))
            gaps.append(own_line_gap(boxed.img, read, box, {}))
    if not gaps or None in gaps or gaps != sorted(gaps):
        text = [i for i, ln in enumerate(rows) if not is_icon_line(ln)]
        was = [ln for ln in boxed.source.split("\n") if ln.strip() and not is_icon_line(ln)]
        at = [_lines_above(was, n, [rows[i] for i in text]) for n in boxed.before]
        gaps = [text[n] if n < len(text) else len(rows) for n in at]
    out = []
    for i in range(len(rows) + 1):
        out += [" ".join([PLACEHOLDER] * n) for n, g in zip(boxed.tokens(), gaps) if g == i]
        out += rows[i:i + 1]
    entry["read"], entry["source"] = read, "\n".join(out)


def _restore_icon_lines(fd: Path, page: int, region: str, b: dict) -> None:
    """정밀 읽기가 큰 그림으로 보고 건너뛴 아이콘 줄을 지금 원문에서 되살린다 (아이콘은 사람이 모두 정했다).
    읽은 그대로의 글은 b["read"]에 남긴다."""
    from app.extract import keep_icon_lines, load_extracted

    cell = (load_extracted(fd).get(page) or {}).get(region) or {}
    full = keep_icon_lines(b["source"], cell.get("source"))
    if full != b["source"]:
        b["read"], b["source"] = b["source"], full


def _read_cell(client, proj, page: int, reg, model_id: str, base: Path):
    """칸 하나를 한 모델로 읽는다. (rereads·readings에 넣을 결과, API 비용, 요금제 환산), 못 읽으면 RereadResult."""
    import pymupdf

    from app.extract import Paused, _iso_after, _read_regions_once, actual_model
    from app.extract_cc import CardError, NotAvailable

    log = logging.getLogger("cardtranslater.extract")
    try:
        # 잘라 낸 그림은 extract/reread/에 둔다 (extract/crops/의 그 쪽 첫 칸 그림을 덮어쓰지 않게)
        with pymupdf.open(proj.source_pdf) as src_doc:
            got, spent, equiv = eventlog.labelled(_read_regions_once, purpose="reread", page=page, cells=1)(
                client, proj, page, src_doc, model_id, base / "reread", [reg])
    except Paused as p:
        log.warning("칸 다시 읽기 일시 정지 (%d쪽 %s): %s", page, reg.name, p.reason)
        return RereadResult("paused", reason=p.reason, retry_after=_iso_after(p.retry_after_s))
    except NotAvailable as e:
        return RereadResult("blocked", reason=str(e))
    except CardError as e:
        log.warning("칸 다시 읽기 실패 (%d쪽 %s): %s", page, reg.name, e)
        return RereadResult("blocked", reason=f"다시 읽지 못했습니다: {e}", spent_usd=e.spent_usd, equiv_usd=e.equiv_usd)
    r = got.get(reg.name)
    if r is None:
        return RereadResult("blocked", reason="응답에 이 칸의 결과가 없습니다", spent_usd=spent, equiv_usd=equiv)
    entry = {"model": actual_model(client, model_id), "source": r["source"], "uncertain": bool(r.get("uncertain")),
             "note": r.get("note", ""), "at": time.strftime("%Y-%m-%d %H:%M:%S"),
             "cost_usd": round(spent, 6), "cost_equiv_usd": round(equiv, 6)}
    return entry, spent, equiv


def _update_cell(fd: Path, page: int, region: str, fn):
    """그 쪽의 추출 결과 파일들에서 칸 하나를 fn(cell)로 고쳐 저장한다 (이미 읽은 칸만). 마지막 fn의 반환값."""
    from app.extract import cell_rereads, model_readings, page_file

    with workspace.EXTRACT_LOCK:
        return _update_cell_locked(fd, page, region, fn)


def _update_cell_locked(fd: Path, page: int, region: str, fn):
    from app.extract import cell_rereads, model_readings, page_file

    base = fd / "extract"
    ret = None
    for f in (page_file(base, page), base / f"page-{page:03d}.json"):
        if not f.exists():
            continue
        rec = formats.read_page(f)
        cell = (rec.get("regions") or {}).get(region)
        if cell is None:
            continue
        # 1.12.0이 readings에 넣은 다시 읽기 결과(와 그 앞에 넣은 처음 결과)는 rereads로 옮긴다
        legacy = [x for x in cell.get("readings") or [] if x.get("reread")]
        if legacy:
            keep = model_readings(cell)
            cell["rereads"] = cell_rereads(cell)
            if keep:
                cell["readings"] = keep
            else:
                cell.pop("readings", None)
        ret = fn(cell)
        formats.write_page(f, rec)  # 임시 파일로 쓰고 바꿔 넣기 (뒤에서 지우는 스레드가 읽는 중이면 다시 시도)
    return ret


ICON_SETTLED_NOTE = "아이콘 고친 뒤 보통 읽기·정밀 읽기가 같게 읽음"
ICON_PRECISE_NOTE = "아이콘 고친 뒤 정밀 읽기로 다시 읽음"


def _icon_core(text, numbers: list | None = None, sets: bool = False) -> str:
    """지금 원문과 다시 읽은 결과를 견줄 글 (추출 비교처럼 공백·전각/반각 무시).
    아이콘 토큰은 이름과 상관없이 같은 표시 하나로 바꾼다: 모델은 이름을 모르고 [[?]]로 읽지만, 아이콘의 자리와 수는
    같아야 한다 (② 카드 보기에서 넣은 아이콘의 자리가 틀렸으면 확인 끝으로 보지 않는다).
    numbers: 칸의 icon_numbers — ②가 아이콘 그림에 넣어 원문에서 뺀 숫자를 그 자리에 되살려 견준다
    (다른 숫자는 그대로 견준다: 숫자를 잘못 읽은 것을 숨기지 않게)."""
    from app.extract import _agree_norm
    from app.icons import TOKEN_RE

    if isinstance(text, list):
        text = "\n".join(text)
    text = text or ""
    by_idx = {e["index"]: e for e in (numbers or []) if isinstance(e, dict) and isinstance(e.get("index"), int)}
    out, last = [], 0
    for ti, t in enumerate(TOKEN_RE.finditer(text)):
        out.append(text[last:t.start()])
        rep = MARK
        e = by_idx.get(ti)
        if e and e.get("text"):
            sep = e.get("sep", "")
            rep = f"{e['text']}{sep}{MARK}" if e.get("side") == "before" else f"{MARK}{sep}{e['text']}"
        out.append(rep)
        last = t.end()
    out.append(text[last:])
    # 문장 부호 ‘、’=‘，’·‘。’=‘．’ (B6). sets: ②에서 세트로 합친 칸 — 붙어 있는 아이콘 여럿을 하나로 본다
    # (세트 아이콘은 원문에 [[이름]] 하나지만 그림을 읽는 모델은 [[?]][[?]][[?]]로 읽는다: 일본어 그림 카드 5쪽 quatrefoil_x3)
    s = _agree_norm("".join(out))
    return re.sub(MARK + "+", MARK, s) if sets else s


MARK = "\x00"  # 견줄 때 아이콘 하나 (글자로 나올 일이 없는 표시)


def _reading_with_icons(cell: dict, reading: str, sets: bool = False) -> str | None:
    """정밀 읽기 결과(reading, 아이콘은 [[?]])에 지금 원문의 아이콘 토큰([[이름]])을 순서대로 옮기고, ②가 아이콘
    그림에 넣어 원문에서 뺀 옆 숫자(icon_numbers)도 같은 자리에서 뺀다. 아이콘 수가 원문과 다르면 None (옮길 수 없다).
    sets: ②에서 세트로 합친 칸 — 붙어 있는 [[?]] 여럿을 원문의 토큰 하나로 본다."""
    from app.icons import FORMAT_TAG_RE, TOKEN_RE, drop_empty_tags, number_near

    src = cell.get("source")
    src = "\n".join(src) if isinstance(src, list) else (src or "")
    text = reading if isinstance(reading, str) else "\n".join(reading or [])
    if sets:
        text = re.sub(r"(\[\[[^\[\]]*\]\])(?:\s*\[\[[^\[\]]*\]\])+", r"\1", text)
    names = [m.group(0) for m in TOKEN_RE.finditer(src)]
    toks = list(TOKEN_RE.finditer(text))
    if len(toks) != len(names):
        return None
    strip = {e["index"]: e for e in (cell.get("icon_numbers") or [])
             if isinstance(e, dict) and isinstance(e.get("index"), int) and e.get("text")}
    out, last = [], 0
    for ti, t in enumerate(toks):
        start, end = t.start(), t.end()
        e = strip.get(ti)
        hit = number_near(text, start, end) if e else None
        cut_before = cut_after = None
        if hit is not None and hit[0] == e.get("side", hit[0]) and text[hit[1]:hit[2]] == e["text"]:
            if hit[0] == "before" and hit[1] >= last:
                cut_before = hit[1]
            elif hit[0] == "after":
                cut_after = hit[2]
        # 숫자와 아이콘 사이 빈칸은 숫자와 함께 빠진다 (그 사이 글을 넣지 않으므로)
        # 서식 태그(‘<b>3</b>[[?]]’의 </b>)는 짝이 맞게 남기고, 빈 짝은 끝에서 없앤다
        out.append(text[last:cut_before if cut_before is not None else start])
        if cut_before is not None:
            out += FORMAT_TAG_RE.findall(text[hit[2]:start])
        out.append(names[ti])
        if cut_after is not None:
            out += FORMAT_TAG_RE.findall(text[end:hit[1]])
        last = cut_after if cut_after is not None else end
    out.append(text[last:])
    return drop_empty_tags("".join(out)) if strip else "".join(out)


def _adopt_precise(cell: dict, b: dict) -> bool:
    """아이콘이 바뀐 칸을 정밀 읽기(b) 하나로 읽은 결과를 원문으로 쓴다. 썼으면 True.
    - 원문의 [[이름]]·그림에 넣은 옆 숫자는 _reading_with_icons로 옮긴다 (② 원문 확인에서 정한 이름을 지킨다).
    - 정밀 읽기의 아이콘 수가 원문과 다르면 쓰지 않고 ‘아이콘 고침 · 확인 필요’로 둔다 (사람이 ②에서 고른다).
    결과는 readings에 둔다. 예전 readings·rereads는 아이콘을 고치기 전 결과라 before_icon_reread에 기록만 남긴다."""
    from app.extract import prefer_punct
    from app.icons import ICON_CHANGED_NOTE

    sets = any("세트" in str(w) for w in (cell.get("icon_changed") or []))
    new = _reading_with_icons(cell, b["source"], sets=sets)
    prev = {k: cell[k] for k in ("readings", "rereads") if cell.get(k)}
    if prev:
        cell.setdefault("before_icon_reread", []).append({**prev, "at": b["at"]})
    cell.pop("rereads", None)
    cell["readings"] = [b]
    cell.pop("icon_reread", None)  # ② 원문 확인 뒤 다시 읽기를 마침
    notes = [s for s in (cell.get("note") or "").split(" / ") if s]
    if new is not None:
        cell.pop("icon_changed", None)
        cell["icon_settled"] = True  # ‘아이콘 고침’ 알림 (확인할 칸 아님)
        cell["source"] = prefer_punct(new, b["source"])
        cell["read_by"] = b.get("model")  # 원문이 된 글을 읽은 모델 (쪽의 model은 1차로 읽은 모델)
        cell["uncertain"] = bool(b.get("uncertain"))
        cell["note"] = " / ".join([s for s in notes if not s.startswith((ICON_CHANGED_NOTE, "아이콘 고친 뒤"))]
                                 + [ICON_PRECISE_NOTE] + ([b["note"]] if b.get("note") else []))
        return True
    cell["uncertain"] = True
    cell.pop("icon_settled", None)
    cell["icon_changed"] = cell.get("icon_changed") or ["다시 읽어 확인 필요"]
    cell["note"] = " / ".join([s for s in notes if not s.startswith("아이콘 고친 뒤")]
                              + ["아이콘 고친 뒤 정밀 읽기의 아이콘 수가 원문과 다름"
                                 + (f". {b['note']}" if b.get("note") else "")])
    return False


def _settle_icon_cell(cell: dict, a: dict, b: dict) -> bool:
    """아이콘이 바뀐 칸을 보통 읽기(a)·정밀 읽기(b)로 읽은 결과를 칸에 적는다. 확인이 끝났으면 True.
    - 두 결과가 같고(추출의 두 번 읽기와 같은 비교) 둘 다 확실하고, 지금 원문과도 (아이콘 말고) 같으면: 확인 끝 —
      icon_changed·확인 필요를 지운다. 원문은 그대로 둔다 (② 원문 확인에서 정한 [[이름]]을 지키려고).
    - 아니면 ‘아이콘 고침 · 확인 필요’(icon_changed 남김)로 두고 ② 원문 확인에서 사람이 고른다. 원문은 그대로.
    두 결과는 readings에 둔다 (원문 확인이 두 번 읽은 칸처럼 나란히 보인다). 예전 readings·rereads는 아이콘을 고치기 전
    결과라 before_icon_reread에 기록만 남긴다."""
    from app.extract import _agree_norm, prefer_punct
    from app.icons import ICON_CHANGED_NOTE

    # 문장 부호(、/，·。/．)만 다르면 같게 읽은 것 (B6: 추출의 두 번 읽기와 같은 비교)
    same = _agree_norm(a["source"]) == _agree_norm(b["source"])
    sure = not a["uncertain"] and not b["uncertain"]
    sets = any("세트" in str(w) for w in (cell.get("icon_changed") or []))
    as_source = (_icon_core(b["source"], sets=sets)
                 == _icon_core(cell.get("source"), cell.get("icon_numbers"), sets=sets))
    # 두 읽기가 같으면 ‘확실하지 않음’이어도 확인 끝 (모델은 ‘、’와 ‘,’를 못 가린다는 정도로도 확실하지 않다고 한다:
    # 사용자 요청 — 두 읽기가 같으면 ‘아이콘 고침’ 표시만). 지금 원문과 아이콘 자리·수가 다르면 확인 필요 그대로
    settled = same and as_source
    prev = {k: cell[k] for k in ("readings", "rereads") if cell.get(k)}
    if prev:
        cell.setdefault("before_icon_reread", []).append({**prev, "at": b["at"]})
    cell.pop("rereads", None)
    cell["readings"] = [a, b]
    cell.pop("icon_reread", None)  # ② 원문 확인 뒤 다시 읽기를 마침
    notes = [s for s in (cell.get("note") or "").split(" / ") if s]
    if settled:
        cell.pop("icon_changed", None)
        # 확인 끝이지만 아이콘을 고친 칸이라는 알림은 남긴다: ‘아이콘 고침’ (보라·확인할 칸 아님, 용어집도 막지 않음)
        cell["icon_settled"] = True
        # 문장 부호만 맞선 곳은 ‘，’·‘．’ 쪽으로 (원문의 [[이름]]·줄바꿈은 그대로)
        cell["source"] = prefer_punct(prefer_punct(cell.get("source"), a["source"]), b["source"])
        cell["uncertain"] = False
        cell["note"] = " / ".join([s for s in notes if not s.startswith((ICON_CHANGED_NOTE, "아이콘 고친 뒤"))]
                                 + [ICON_SETTLED_NOTE])
        return True
    if not same:
        why = "두 모델이 다르게 읽음"
    elif not sure:
        why = "두 모델이 같게 읽었지만 확실하지 않다고 함"
    else:
        why = "두 모델이 같게 읽었지만 지금 원문과 다름"
    cell["uncertain"] = True
    cell.pop("icon_settled", None)
    cell["icon_changed"] = cell.get("icon_changed") or ["다시 읽어 확인 필요"]
    extra = " ".join(x for x in (a.get("note"), b.get("note")) if x)
    cell["note"] = " / ".join([s for s in notes if not s.startswith("아이콘 고친 뒤")]
                              + [f"아이콘 고친 뒤 {why}" + (f". {extra}" if extra else "")])
    return False


def resettle_icon_cells(file_dirs) -> int:
    """이미 두 번 읽어 ‘아이콘 고침 · 확인 필요’로 남은 칸을 지금 규칙으로 다시 견준다 (다시 읽지 않음, 사용료 없음).
    규칙이 바뀐 뒤(세트 아이콘·확실하지 않음) 예전에 남은 칸이 확인 끝이 되게. 확인 끝이 된 칸 수를 돌려준다."""
    import copy

    n = 0
    for fd in file_dirs:
        fd = Path(fd)
        pages = sorted({int(p.stem.split("-")[-1]) for p in (fd / "extract").rglob("page-*.json")
                        if p.stem.split("-")[-1].isdigit()})
        for page in pages:
            for region, cell in _page_cells(fd, page).items():
                rd = cell.get("readings") or []
                if (not cell.get("icon_changed") or cell.get("icon_reread") or len(rd) != 2
                        or not all(isinstance(x, dict) and "source" in x for x in rd)
                        or "아이콘 고친 뒤" not in (cell.get("note") or "")):
                    continue

                def resettle(c: dict, a=rd[0], b=rd[1]) -> bool:
                    trial = copy.deepcopy(c)
                    trial.pop("readings", None)  # 같은 두 결과를 before_icon_reread에 또 넣지 않게
                    trial.pop("rereads", None)
                    if not _settle_icon_cell(trial, dict(a, uncertain=bool(a.get("uncertain"))),
                                             dict(b, uncertain=bool(b.get("uncertain")))):
                        return False
                    trial["rereads"] = c.get("rereads") or []
                    if not trial["rereads"]:
                        trial.pop("rereads")
                    c.clear()
                    c.update(trial)
                    return True
                if _update_cell(fd, page, region, resettle):
                    n += 1
    return n


def _page_cells(fd: Path, page: int) -> dict:
    from app.extract import page_file

    base = fd / "extract"
    for f in (page_file(base, page), base / f"page-{page:03d}.json"):
        if f.exists():
            return (formats.read_page(f).get("regions") or {})
    return {}


# ---------------------------------------------------------------- 화면용: 아이콘 이름 확인 (2차)
ICON_HOW_LABEL = {"named": "확정됨", "same": "사전과 모양 같음", "legacy": "사전 그림과 비슷 (확인)",
                  "prev": "확정됨 · 다시 잡는 중", "variant": "사전 아이콘과 숫자만 다름"}


def icons_pending(project_dir: Path | str) -> int:
    """게임 원문(모든 프로젝트, 뺀 쪽 제외)에 남은 이름 없는 아이콘 [[?]] 수. ③ 용어집이 멈출지 본다."""
    from app import icons, workspace

    return icons.pending_count(workspace.load_project_info(project_dir))


def icon_review(project_dir: Path | str) -> dict | None:
    """find_icons 뒤 ② 원문 확인 표: 카드의 아이콘 하나 = 한 줄 (세트에 포함된 자리는 빼고).
    {"groups": [{"group", "occ", "image", "dict_image", "suggest"(이름 칸에 처음 보일 이름), "meaning", "scale",
    "named"(원문에 이미 있는 이름), "dict", "dict_how", "how_label", "shape", "shape_count"(같은 모양 줄 수), "count"(1),
    "card": (파일 폴더, 쪽), "card_label", "region", "line", "order", "examples", "where": [자리 하나], "not_icon",
    "absorbed_group", "absorbed_name", "reason", "first", "set_size", "issue"}], "known": [사전 이름]}.
    줄은 카드 순서(파일·쪽, 그 안에서는 원문 순서). 찾기 결과가 없으면 None.
    이름 칸: 확정된 이름 → 사전과 모양이 같은 이름 → 모델 제안. 그 이름이 사전에 있으면 뜻·크기는 사전 값."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    if not (work / "scan.json").exists():
        return None
    res = icons.load_scan(work)
    dic = icons.load_dictionary(info)["icons"]
    by_id = {o.id: o for o in res.occurrences}
    order = {o.id: i for i, o in enumerate(res.occurrences)}
    set_extra: dict[str, int] = {}  # 세트 첫 자리 id -> 함께 붙은 아이콘 수 (자동으로 합친 것)
    for gi in res.groups.values():
        if gi.get("auto") and gi.get("absorbed"):
            set_extra[gi["absorbed"]] = set_extra.get(gi["absorbed"], 0) + 1
    shape_n: dict[str, int] = {}
    for gi in res.groups.values():
        if gi.get("shape") and not (gi.get("auto") and gi.get("absorbed")):
            shape_n[gi["shape"]] = shape_n.get(gi["shape"], 0) + 1
    multi_files = len({o.file for o in res.occurrences}) > 1
    groups = []
    for g, gi in res.groups.items():
        if gi.get("auto") and gi.get("absorbed"):  # 세트의 나머지 자리: 표에 따로 보이지 않는다 (확정하면 원문에서 뺀다)
            continue
        members = [o for o in res.occurrences if o.group == g]
        if not members:
            continue
        o = members[0]
        name = icons.prefill_name(gi)
        e = dic.get(name)
        de = dic.get(o.named or gi.get("dict") or "") or {}
        dimg = icons.icons_dir(info) / de.get("file", f"{o.named or gi.get('dict')}.png") if de else None
        fd = icons.occ_dir(info, o.file)
        card_label = (f"{o.file_key} " if multi_files else "") + f"{o.page}"
        groups.append({
            "group": g, "occ": o.id,
            "set_size": max((set_extra.get(x.id, 0) + 1 for x in members), default=1),
            "image": by_id[gi["rep"]].png if gi.get("rep") in by_id else None,
            "dict_image": str(dimg) if dimg is not None and dimg.exists() else None,
            "suggest": name,
            "meaning": (e.get("meaning", "") if e else gi.get("meaning", "")) or "",
            "scale": float(e.get("scale", icons.DEFAULT_SCALE)) if e else icons.DEFAULT_SCALE,
            "named": o.named, "dict": gi.get("dict", ""), "dict_how": gi.get("dict_how", ""),
            "how_label": ICON_HOW_LABEL.get(gi.get("dict_how", ""), ""),
            "shape": gi.get("shape", ""), "shape_count": shape_n.get(gi.get("shape", ""), 1),
            "added": o.added,
            "count": len(members),
            "card": (str(fd), o.page), "card_label": card_label, "region": o.region, "line": o.line, "order": o.order,
            "examples": [f"{x.file_key} p{x.page} {x.region} {x.line}줄: {x.context}" for x in members],
            "where": [{"file_dir": icons.occ_dir(info, x.file), "page": x.page, "region": x.region, "line": x.line,
                       "png": x.png or None, "occ": x.id, "manual": x.manual, "named": x.named,
                       "label": f"{x.file_key} {x.page}쪽 {x.region} {x.line}줄"}
                      for x in members],
            "not_icon": bool(gi.get("not_icon")),  # 카드 보기에서 ‘이 자리는 아이콘 아님’으로 뺀 자리
            "absorbed_group": by_id[gi["absorbed"]].group if gi.get("absorbed") in by_id else "",
            "absorbed_name": gi.get("absorbed_name", ""),  # (예전) 세트 첫 자리가 사전 이름으로 바로 바뀐 경우
            "reason": o.reason if not gi.get("rep") else "",
            "first": min(order[x.id] for x in members)})
    for g in groups:  # 사람이 봐야 하는 것 (창에서 노랑): 위치 못 찾음·이름 빈 칸 (아이콘 아님이면 없음)
        g["issue"] = "" if g["not_icon"] else (
            "위치 못 찾음" if not (g["image"] or g["named"]) else "이름 없음" if not g["suggest"].strip() else "")
    # 카드 순서 (문제 카드를 위로 올리는 것은 화면이 한다: 사람이 적는 값에 따라 바뀌므로)
    groups.sort(key=lambda g: g["first"])
    return {"groups": groups, "known": sorted(dic)}


def icon_place(project_dir: Path | str, occ_id: str) -> dict:
    """카드 보기에서 아이콘 자리를 잡는 화면용: {"png": 영역 그림 PNG, "size": (w, h), "box": 지금 자리 | None,
    "guess": 예상 자리 | None, "marks": [{"box", "name" | "group", "occ"}]} (좌표는 그 그림의 px)."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    p = icons.place_info(info, work, occ_id)
    # 못 찾은 자리인데 바로 옆에 붙은 자리에 그림이 있으면: 그 상자가 이 자리까지 감쌌을 수 있다
    # (같은 줄에 붙은 자리만: 위아래 줄의 아이콘에 포함하자고 제안하지 않는다)
    p["run_host"] = icons.run_partners(info, work, occ_id)["boxed_line"][:1] if not p["box"] else []
    img = p.pop("image")
    return {**p, "size": (img.shape[1], img.shape[0])}


def warm_regions(project_dir: Path | str, places: list[dict], rows: list[dict], stale=lambda: False) -> int:
    """카드 보기가 곧 할 자리 계산을 작업 스레드에서 미리 한다 (결과는 그림 내용·파일로 찾는 캐시에 남는다. 아무것도 고치지 않는다).
    영역: {"file_dir", "page", "region", "occ"(그 영역의 아이콘 자리 하나 | None)}. places: 화면에 열 영역(icon_place),
    rows: 상자를 저장하거나 다시 읽을 영역(글 줄·잉크, 지금 보는 영역이 먼저). 상자를 저장할 때 견주는 사전 그림의 모양도 셈한다
    (프로그램을 켜고 처음 저장할 때 몇 초씩 멈췄다). stale()이면 그만둔다 (다른 카드로 옮겼다). 마친 영역 수."""
    from app import icons, icons_place

    def region_image(r: dict):
        proj = load_project(Path(r["file_dir"]))
        reg = next(x for x in proj.template.regions_for(int(r["page"])) if x.name == r["region"])
        return icons.source_region(proj.source_pdf, int(r["page"]), reg)[0]

    def place(r: dict) -> None:
        if r.get("occ"):
            icon_place(project_dir, r["occ"])
        else:
            region_image(r)

    def row(r: dict) -> None:
        img = region_image(r)
        icons_place._found_rows(img)
        for pic in (img, 255 - img):  # _nothing_between과 같은 크기 (큰 상자의 _alone_in_row도)
            icons._ink(pic, min(img.shape[:2]) / 15)

    def shapes() -> None:
        info = workspace.load_project_info(project_dir)
        for name, e in icons.load_dictionary(info)["icons"].items():
            if stale():
                return
            p = icons.icons_dir(info) / e.get("file", f"{name}.png")
            if p.exists():
                icons._picture_shape(p)

    steps = [(1, row, r) for r in rows[:1]] + [(1, place, r) for r in places]
    steps += [(0, shapes, None)] + [(1, row, r) for r in rows[1:]]
    done = 0
    for n, fn, r in steps:
        if stale():
            break
        try:
            fn(r) if r is not None else fn()
            done += n
        except Exception as ex:  # noqa: BLE001 - 미리 하는 일이다: 못 하면 화면이 쓸 때 계산한다
            log.debug("미리 계산하지 못함: %s (%s)", fn.__name__, type(ex).__name__)
    return done


CARD_OVERVIEW_DPI = 60


def card_regions(file_dir: Path | str, page: int, dpi: int = CARD_OVERVIEW_DPI) -> dict:
    """② 원문 확인 카드 보기의 카드 전체 그림과 영역 자리: {"png": bytes, "size": (w, h), "regions": {이름: (x0, y0, x1, y1)}}
    (좌표는 그 그림의 px). 영역은 그 쪽의 영역 (카드별 영역이 있으면 그것)."""
    import pymupdf

    from app.regions import ratio_to_pt

    proj = load_project(Path(file_dir))
    with pymupdf.open(proj.source_pdf) as doc:
        pg = doc[int(page) - 1]
        pm = pg.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), alpha=False)
        png, pr = pm.tobytes("png"), tuple(pg.rect)
    k = dpi / 72
    regs = {r.name: tuple(int(round((v - o) * k)) for v, o in zip(ratio_to_pt(r.rect, pr), (pr[0], pr[1], pr[0], pr[1])))
            for r in proj.template.regions_for(int(page))}
    return {"png": png, "size": (pm.width, pm.height), "regions": regs}


@_locked
def add_icon_box(project_dir: Path | str, anchor_occ: str, box) -> dict:
    """카드 보기 ‘아이콘 추가’: 원문에 없던 아이콘을 그림에서 감싼 자리에 넣는다. 그 칸 원문에 [[?]]가 하나 늘고
    (그 줄에서 상자 가로 위치에 맞는 글자 사이 — icons.insert_at) 표에 새 줄이 생긴다.
    {"occ", "group", "line", "order", "dict"}. 상자가 너무 작으면 ValueError."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.add_icon(info, work, anchor_occ, tuple(box))
    log.info("아이콘 추가: %s 칸에 %s (%d줄 %d번째)", anchor_occ, r.get("occ"), r.get("line", 0), r.get("order", 0))
    _review_due.add(Path(project_dir))
    return r


VERTICAL_COVER_MIN = 0.8  # 위아래 줄의 찾은 자리는 잡은 상자가 이만큼 감쌀 때만 ‘한 세트로’ 후보


def region_icon_image(file_dir: Path | str, page: int, region: str) -> bytes:
    """아이콘 자리를 잡는 영역 그림 PNG (icon_place의 png와 같은 좌표: 그 위에서 감싼 상자를 add_icon_box_region에 넘긴다)."""
    from app import icons

    proj = load_project(Path(file_dir))
    reg = next(r for r in proj.template.regions_for(int(page)) if r.name == region)
    return icons.source_region(proj.source_pdf, int(page), reg)[1]


@_locked
def add_icon_box_region(project_dir: Path | str, file_dir: Path | str, page: int, region: str, box) -> dict:
    """② 원문 확인 카드 보기 ‘아이콘 추가’ — 아이콘이 하나도 없는 영역에 (add_icon_box는 같은 칸의 자리가 있어야 함).
    {"occ", "group", "line", "order", "dict"}. 상자가 너무 작거나 ‘글자만’ 영역이면 ValueError."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.add_icon_in_region(info, work, Path(file_dir), int(page), region, tuple(box))
    log.info("아이콘 추가 (빈 영역): %s %s쪽 %s에 %s", file_dir, page, region, r.get("occ"))
    _review_due.add(Path(project_dir))
    return r


@_locked
def set_icon_box(project_dir: Path | str, occ_id: str, box) -> dict:
    """사람이 잡은 자리로 아이콘 그림을 다시 자르고 묶음을 다시 정한다 (검증 엑셀은 flush_icon_review에서).
    {"group", "old", "old_gone", "new_group", "dict", "boxed_number"(상자가 감싼 옆 숫자, 확정할 때 원문에서 뺌),
    "order_conflict"(같은 영역에서 상자 순서가 원문 순서와 어긋나는 다른 자리 id들),
    "run_unfound"(바로 옆에 붙어 있어 함께 감쌌을 수 있는 자리), "box_rest"(그 밖에 상자 안에 든 자리),
    "run_vertical"(둘 중에 다른 줄의 자리가 있다)}. 합치지는 않는다: 화면이 한 번에 묻는다.
    자리가 너무 작으면 ValueError."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.set_manual_box(info, work, occ_id, tuple(box))
    # 줄 이름(group)은 적지 않는다: 손으로 잡아도 예전 이름 ‘위치 못 찾음 …’이 남아 저장에 실패한 것처럼 읽혔다
    log.info("자리 저장: %s %s → 저장됨 (사전 이름 %s)", occ_id, list(box), r.get("dict") or "없음")
    # 바로 옆에 붙은 [[?]] 중 합칠 후보: 못 찾은 자리, 그리고 찾은 자리 중 이 상자와 겹친 것 (세트를 한 상자로 잡음).
    # 겹친 넓이가 작은 쪽 상자의 OVERLAP_MIN 이상이면 후보 (‘겹친 아이콘 흡수’와 같은 기준. 가운데 점으로 보면
    # 상자를 몇 px 작게 그렸을 때 옆 아이콘이 빠졌다)
    part = icons.run_partners(info, work, occ_id)
    res = icons.load_scan(work)
    boxes = {o.id: o.box for o in res.occurrences}
    # 다른 줄(위아래)의 자리는 사람이 상자로 거의 다 감쌌을 때만 후보 (자동으로 합치지 않는다: 화면이 ‘한 세트로’를
    # 묻고, 위아래가 섞이면 기본 답은 ‘따로 있는 아이콘’ — run_vertical)
    covered = [i for i in part["boxed"] if boxes.get(i)
               and icons._overlap_ratio(r["box"], boxes[i]) >= (
                   VERTICAL_COVER_MIN if i in part["other_line"] else icons.OVERLAP_MIN)]
    r["run_unfound"] = part["unfound"] + covered
    try:
        rest = [(i, other) for i, other in _rest_in_box(info, res, occ_id, r["box"]) if i not in r["run_unfound"]]
    except Exception:  # noqa: BLE001 - 자리는 이미 저장했다: 나머지를 못 찾으면 예전처럼 하나씩 정한다
        log.warning("상자 안의 나머지 아이콘을 찾지 못함: %s", occ_id, exc_info=True)
        rest = []
    r["box_rest"] = [i for i, _other in rest]
    r["run_vertical"] = any(i in part["other_line"] for i in r["run_unfound"]) or any(other for _i, other in rest)
    _review_due.add(Path(project_dir))
    return r


@_locked
def swap_icon_boxes(project_dir: Path | str, occ_a: str, occ_b: str) -> dict:
    """같은 영역 두 아이콘의 자리(그림)를 서로 바꾼다 (원문 순서와 상자 순서가 어긋났을 때: set_icon_box의
    order_conflict). 확정 전 이름도 그림을 따라 바꾼다. {"a", "b"}."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.swap_boxes(info, work, occ_a, occ_b)
    log.info("자리 바꾸기: %s ↔ %s", occ_a, occ_b)
    _review_due.add(Path(project_dir))
    return r


@_locked
def absorb_icon_run(project_dir: Path | str, host_occ: str, occ_ids: list[str]) -> dict:
    """붙어 있는 [[?]] 자리들을 host 자리의 아이콘 하나에 포함한다 (상자 하나로 문양 여러 개를 감싼 경우).
    그 자리들은 ‘아이콘 아님’으로 옮겨 확정할 때 원문에서 빠진다. {"groups": [옮긴 묶음]}"""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    groups = icons.absorb_into(info, work, host_occ, list(occ_ids))
    log.info("합치기: %s ← %s", host_occ, list(occ_ids))
    _review_due.add(Path(project_dir))
    return {"groups": groups}


def overlapping_icons(marks: list[dict], box, exclude: str = "", row: int | None = None) -> list[str]:
    """카드 보기 표시(icon_place의 marks) 중 box와 겹친 다른 [[?]] 자리 id (흡수 후보). row: 지금 자리의 원문 줄
    (주면 다른 줄의 자리는 빼고 — 위아래 아이콘은 흡수 후보가 아니다)."""
    from app import icons

    return icons.overlapping_occ(marks, box, exclude, row)


@_locked
def split_icon_box(project_dir: Path | str, occ_id: str, part_box) -> dict:
    """한 자리 상자에 아이콘이 둘이면 둘로: part_box(그중 하나)와 나머지. 원문에 [[?]]가 하나 늘어난다.
    {"first", "second", "groups"}. 나눌 수 없으면 ValueError."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.split_icon(info, work, occ_id, part_box)
    log.info("둘로 나누기: %s → %s", occ_id, r.get("second"))
    try:
        icons.export_review(info, icons.load_scan(work), info.game_dir / "아이콘_검증.xlsx")
    except OSError:
        pass
    return r


@_locked
def set_icon_not_icon(project_dir: Path | str, occ_id: str) -> dict:
    """한 자리만 ‘아이콘 아님’: 그 자리를 ‘아이콘 아님’으로 표시한 혼자인 묶음으로 옮긴다 (검증 엑셀도 새로).
    {"group", "old", "old_gone", "new_group"}. 그 줄의 ‘뜻’ 칸에 글자를 적으면 [[?]]를 그 글자로, 비우면 뺀다."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.set_not_icon(info, work, occ_id)
    log.info("아이콘 아님: %s", occ_id)
    _review_due.add(Path(project_dir))
    return r


@_locked
def reopen_icon(project_dir: Path | str, anchor_occ: str, ti: int) -> dict:
    """카드 보기: 이름을 정한 아이콘(그 칸 ti번째 토큰)을 다시 고칠 수 있게 [[?]] 자리로 연다. {"occ", "group"}."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.reopen_icon(info, work, anchor_occ, int(ti))
    log.info("확정 아이콘 다시 열기: %s 칸 %d번째 → %s", anchor_occ, int(ti), r.get("occ"))
    _review_due.add(Path(project_dir))
    return r


def icon_box_problem(project_dir: Path | str, occ_id: str, box) -> str:
    """사람이 잡으려는 상자가 아이콘 하나로 맞지 않으면 그 이유 (글자 두 줄 높이인데 글자와 섞임), 맞으면 "".
    원문에서 아이콘만 있는 줄의 아이콘은 높이를 따지지 않는다."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    o = next(x for x in icons.load_scan(work).occurrences if x.id == occ_id)
    _fd, img, text = icons._occ_region(info, o)
    # 같은 줄에 글이 없으면(숫자·기호는 글로 보지 않음) 묻지 않는다: 이 검사는 글 두 줄 사이의 위아래 아이콘 두 개를 한
    # 상자로 잡는 것을 막으려는 것인데, 아이콘만 있는 줄의 큰 아이콘은 그림 속 조각이 글자로 보여 걸렸다
    m = icons._occ_token(text, o)
    if m is not None:
        end = text.find("\n", m.end())
        line = text[text.rfind("\n", 0, m.start()) + 1:end if end >= 0 else None]
        rest = icons.TOKEN_RE.sub("", icons.FORMAT_TAG_RE.sub("", line))
        if not any(ch.isalpha() and ch not in "xXｘＸ" for ch in rest):  # x는 곱하기 표
            return ""
    return icons.tall_box_problem(img, text, box)


@_locked
def keep_cell_original(project_dir: Path | str, occ_id: str, keep: bool = True, whole: bool = False) -> dict:
    """카드 보기 ‘이 칸 원본 그대로’: 그 자리가 있는 칸을 한글화하지 않는다.
    whole=True(카드 보기 ‘이 칸 전체 원본 그대로’): 영역 설정과 상관없이 칸 전체 (set_keep_original).
    whole=False(예전 동작): 영역이 ‘한 칸 모두 같은 글꼴’이면 칸 전체, ‘문단마다 다른 글꼴’이면 아이콘이 있는 문단 모두만
    원본 그대로 두고(set_keep_paragraphs, extract.keep_paragraph_lines) 다른 문단은 그대로 한글화한다. 아이콘 문단이
    칸의 글 줄 전부면 칸 전체와 같다 (문단마다 아이콘이 있으면 칸 전체가 되어 버리므로 카드 보기는 whole=True 또는
    문장 하나만 고르는 keep_sentence_original을 쓴다).
    켜면 그 칸의 [[?]] 자리들은 이름이 필요 없으므로 ‘아이콘 아님’으로 한다 (그 묶음에 by_keep 표시. 확정하면 [[?]]는
    원문에서 빠지지만 줄바꿈은 남아 남길 줄 번호가 맞는다).
    끄면 그렇게 ‘아이콘 아님’이 된 자리만 다시 아이콘 자리로 되돌린다 (사람이 따로 지운 자리는 그대로).
    {"file_dir", "page", "region", "keep", "mode": "whole" | "partial" | "" (끔), "paragraphs": 남긴 원문 줄 수(partial),
     "not_icon": [자리 id], "restored": [자리 id], "left": 끈 뒤에도 남은 그 칸의 ‘아이콘 아님’ 자리 (옆 아이콘에 포함은 뺌)}"""
    from app import icons, workspace
    from app.extract import breaks_for_text, keep_paragraph_lines, load_extracted

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    o = next(x for x in res.occurrences if x.id == occ_id)
    fd = icons.occ_dir(info, o.file)
    from app.service._translate_erase import set_keep_original, set_keep_paragraphs
    mode, kept_lines = ("whole" if keep else ""), []
    cell0 = load_extracted(fd).get(o.page, {}).get(o.region) or {}
    src = cell0.get("source")
    if keep and not whole and region_keep_mode(fd, o.page, o.region) == "sentence" and isinstance(src, str):
        kept_lines = keep_paragraph_lines(src, breaks_for_text(cell0, src))  # ②에서 정한 문단 나눔
        rows = src.split("\n")
        if kept_lines and any(t.strip() and i not in kept_lines for i, t in enumerate(rows)):
            mode = "partial"  # 아이콘 문단 밖에 글 줄이 남는다: 그 줄만 한글화
    if mode == "partial":
        set_keep_paragraphs(fd, o.page, o.region, kept_lines, _keep_boxes(res, o, fd, src, kept_lines))
    else:
        set_keep_original(fd, o.page, o.region, keep)
    done, restored = [], []
    # 이미 이름이 있는 아이콘(named)은 그대로 둔다 (원본 그대로여도 원문의 [[이름]]은 남는다: 예전과 같게)
    cell = [x for x in res.occurrences if (x.file, x.page, x.region) == (o.file, o.page, o.region) and not x.set_of
            and not x.named]
    if keep:
        done = _mark_keep_slots(info, work, res, cell)
    left = []
    if not keep:
        restored, left = _restore_keep_slots(info, work, o.file, o.page, o.region)
    log.info("원본 그대로 %s: %s %d쪽 %s (아이콘 아님 %s, 되돌림 %s, 남은 아이콘 아님 %s)",
             {"whole": "켬 (칸 전체)", "partial": f"켬 (아이콘 문단만, 원문 줄 {kept_lines})"}.get(mode, "끔"),
             o.file_key, o.page, o.region, done, restored, left)
    if done or restored:
        try:
            icons.export_review(info, icons.load_scan(work), info.game_dir / "아이콘_검증.xlsx")
        except OSError:
            pass
    return {"file_dir": fd, "page": o.page, "region": o.region, "keep": keep, "mode": mode,
            "paragraphs": len(kept_lines) if mode == "partial" else 0, "not_icon": done, "restored": restored,
            "left": left}


def region_keep_mode(file_dir: Path | str, page: int, region: str) -> str:
    """그 쪽 그 영역의 글꼴 단위 "cell" | "sentence" (카드별 영역에 설정이 있으면 그것, 없으면 기본 영역 설정)."""
    from app import font_plan

    fd = Path(file_dir)
    try:
        reg = next((r for r in load_project(fd).template.regions_for(int(page)) if r.name == region), None)
    except Exception:  # noqa: BLE001
        reg = None
    mode = (getattr(reg, "style", None) or {}).get("font_mode") if reg is not None else None
    return mode or font_plan.region_font_modes(fd).get(region) or "cell"


def _keep_boxes(res, o, fd: Path, src: str, kept_lines: list[int]) -> list:
    """남길 줄에 있는 그 칸 아이콘 자리(원본 쪽 pt): 지우기가 남길 줄을 찾고 아이콘을 지키는 데 쓴다 (확정하면 아이콘 찾기
    결과가 지워지므로 칸에 적어 둔다). 이미 ‘아이콘 아님’·옆 아이콘에 포함으로 정한 자리는 넣지 않는다 (글 줄의 잘못 찾은
    자리일 수 있다: 넣으면 지우기가 그 줄을 남길 줄로 세고 일본어 글자를 지키지 못하게 된다)."""
    import pymupdf

    from app import icons

    proj = load_project(fd)
    reg = next((r for r in proj.template.regions_for(o.page) if r.name == o.region), None)
    if reg is None:
        return []
    # 자리의 원문 줄 번호: 지금 원문의 index번째 [[?]]가 있는 줄 (scan의 line은 찾을 때의 원문 기준)
    ph_rows = [src[:m.start()].count("\n") for m in icons.TOKEN_RE.finditer(src) if m.group(1) == "?"]

    def row_of(x) -> int:
        return ph_rows[x.index] if 0 <= x.index < len(ph_rows) else x.line - 1

    def keeps(x) -> bool:
        gi = res.groups.get(x.group, {})
        # 원본 그대로 때문에 아이콘 아님이 된 자리(by_keep: 앞서 남긴 문장의 아이콘)는 넣는다 — set_keep_paragraphs가
        # boxes_pt를 통째로 바꾸므로 빼면 문장을 더하거나 뺄 때 앞 문장의 아이콘 자리를 잃는다
        return not gi.get("absorbed") and (not gi.get("not_icon") or bool(gi.get("by_keep")))

    with pymupdf.open(proj.source_pdf) as doc:
        prect = doc[o.page - 1].rect
    return [b for x in res.occurrences if (x.file, x.page, x.region) == (o.file, o.page, o.region)
            and not x.named and not x.set_of and row_of(x) in kept_lines and keeps(x)
            for b in [icons.region_box_to_pt(prect, reg, x.box)] if b]


def _mark_keep_slots(info, work: Path, res, slots: list) -> list[str]:
    """원본 그대로로 둘 [[?]] 자리들을 ‘아이콘 아님’(by_keep: 끄면 되돌림)으로. 이미 아이콘 아님·포함인 자리는 그대로."""
    from app import icons

    done = []
    for x in slots:
        gi = res.groups.get(x.group, {})
        if not gi.get("not_icon") and not gi.get("absorbed"):
            g = icons.set_not_icon(info, work, x.id)["group"]
            cur = icons.load_scan(work)
            cur.groups[g]["by_keep"] = True  # 원본 그대로 때문에 아이콘 아님 (끄면 되돌린다)
            icons.save_scan(work, cur)
            done.append(x.id)
    return done


def sentence_units(source: str | None, breaks: list[int] | None = None) -> list[list[int]]:
    """원문을 ‘문장(문단)’ 단위 줄 묶음으로: [[원문 줄 번호, …], …] (source.split("\n") 기준, 빈 줄은 없음).
    extract.keep_paragraph_lines와 같은 규칙 (typeset_layout.paragraph_spans, breaks = 칸의 문단 나눔,
    아이콘·숫자·기호만 있는 줄은 혼자 한 문단)."""
    from app.erase_text import is_icon_line
    from app.typeset_layout import paragraph_spans

    src = source or ""
    rows, pos = [], 0
    for ln in src.split("\n"):
        rows.append((pos, pos + len(ln)))
        pos += len(ln) + 1
    units: list[list[int]] = []
    for a, b in paragraph_spans(src, breaks):
        cur: list[int] = []
        for i, (la, lb) in enumerate(rows):
            if max(a, la) >= min(b, lb):
                continue
            if is_icon_line(src[la:lb]):
                if cur:
                    units.append(cur)
                    cur = []
                units.append([i])
            else:
                cur.append(i)
        if cur:
            units.append(cur)
    return units


def _sentence_rows(src: str, tis) -> set[int]:
    """그 칸 원문에서 토큰 순번 tis가 있는 원문 줄 번호."""
    from app import icons

    toks = list(icons.TOKEN_RE.finditer(src))
    return {src[:toks[int(t)].start()].count("\n") for t in tis if 0 <= int(t) < len(toks)}


@_locked
def keep_sentence_original(project_dir: Path | str, anchor_occ: str, tis: list[int], keep: bool = True) -> dict:
    """카드 보기 ‘이 문장만 원본 그대로’: 그 칸에서 고른 아이콘(그 칸 토큰 순번 tis)이 든 문장(문단)만 원본 그대로 둔다
    (지우기·번역·한글 넣기 안 함, set_keep_paragraphs). 다른 문장은 그대로 한글화한다. 이미 남긴 문장에 더한다.
    keep=False면 그 문장만 다시 한글화한다 (남은 문장이 없으면 칸의 원본 그대로를 끈다). 그 문장의 [[?]] 자리는
    ‘아이콘 아님’(by_keep)으로 하고, 다시 한글화하면 되돌린다. anchor_occ = 같은 칸의 아무 자리.
    {"file_dir", "page", "region", "keep", "mode": "partial" | "whole" | "", "lines": 남긴 원문 줄, "changed": 이번에 바뀐 줄,
     "not_icon": [자리 id], "restored": [자리 id]}. 고른 토큰이 원문에 없으면 ValueError."""
    from app import icons, workspace
    from app.extract import keep_state, load_extracted
    from app.service._translate_erase import set_keep_original, set_keep_paragraphs

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    o = next(x for x in res.occurrences if x.id == anchor_occ)
    fd = icons.occ_dir(info, o.file)
    r = load_extracted(fd).get(o.page, {}).get(o.region) or {}
    src = r.get("source")
    if not isinstance(src, str):
        raise ValueError("이 칸의 원문을 찾지 못했습니다")
    picked = _sentence_rows(src, tis)
    if not picked:
        raise ValueError("고른 아이콘을 원문에서 찾지 못했습니다 (원문이 바뀌었으면 ② 원문 확인을 다시 누르세요)")
    from app.extract import breaks_for_text

    changed = sorted({i for u in sentence_units(src, breaks_for_text(r, src)) if picked & set(u) for i in u})
    mode0, lines0 = keep_state(r)
    rows = src.split("\n")
    kept = {i for i, t in enumerate(rows) if t.strip()} if mode0 in ("whole", "broken") else set(lines0)
    kept = (kept | set(changed)) if keep else (kept - set(changed))
    same = [x for x in res.occurrences if (x.file, x.page, x.region) == (o.file, o.page, o.region)
            and not x.set_of and not x.named]
    ph_rows = [src[:t.start()].count("\n") for t in icons.TOKEN_RE.finditer(src) if t.group(1) == "?"]

    def row_of(x) -> int:
        return ph_rows[x.index] if 0 <= x.index < len(ph_rows) else x.line - 1

    done, restored = [], []
    if not kept:
        set_keep_original(fd, o.page, o.region, False)
        mode = ""
    else:
        set_keep_paragraphs(fd, o.page, o.region, sorted(kept), _keep_boxes(res, o, fd, src, sorted(kept)))
        mode = keep_state(load_extracted(fd).get(o.page, {}).get(o.region) or {})[0]
    if keep:
        done = _mark_keep_slots(info, work, res, [x for x in same if row_of(x) in changed])
    else:
        ids = {x.id: row_of(x) for x in same}
        cur = icons.load_scan(work)
        for x in [x for x in cur.occurrences if x.id in ids and ids[x.id] in changed]:
            if cur.groups.get(x.group, {}).get("by_keep"):
                icons.restore_icon(info, work, x.id)
                restored.append(x.id)
                cur = icons.load_scan(work)
    log.info("문장만 원본 그대로 %s: %s %d쪽 %s 원문 줄 %s (남긴 줄 %s, 아이콘 아님 %s, 되돌림 %s)",
             "켬" if keep else "끔", o.file_key, o.page, o.region, changed, sorted(kept), done, restored)
    if done or restored:
        _review_due.add(Path(project_dir))
    return {"file_dir": fd, "page": o.page, "region": o.region, "keep": keep, "mode": mode, "lines": sorted(kept),
            "changed": changed, "not_icon": done, "restored": restored}


def sentence_kept(project_dir: Path | str, anchor_occ: str, tis: list[int]) -> bool | None:
    """고른 아이콘들이 든 문장이 모두 원본 그대로인가 (칸 전체 원본 그대로면 True). 고를 것이 없으면 None."""
    from app import icons, workspace
    from app.extract import keep_state, load_extracted

    info = workspace.load_project_info(project_dir)
    o = next(x for x in icons.load_scan(info.game_dir / "work" / "icons").occurrences if x.id == anchor_occ)
    r = load_extracted(icons.occ_dir(info, o.file)).get(o.page, {}).get(o.region) or {}
    src = r.get("source")
    if not isinstance(src, str):
        return None
    picked = _sentence_rows(src, tis)
    if not picked:
        return None
    mode, lines = keep_state(r)
    if mode in ("whole", "broken"):
        return True
    return picked <= set(lines)


def _restore_keep_slots(info, work: Path, file: str, page: int, region: str) -> tuple[list[str], list[str]]:
    """원본 그대로 때문에 ‘아이콘 아님’이 된(by_keep) 그 칸의 자리를 다시 아이콘 자리로.
    (되돌린 자리 id, 되돌린 뒤에도 남은 그 칸의 ‘아이콘 아님’ 자리 id (옆 아이콘에 포함은 뺌))."""
    from app import icons

    restored = []
    cur = icons.load_scan(work)
    for x in [x for x in cur.occurrences if (x.file, x.page, x.region) == (file, page, region) and not x.set_of]:
        if cur.groups.get(x.group, {}).get("by_keep"):
            icons.restore_icon(info, work, x.id)
            restored.append(x.id)
            cur = icons.load_scan(work)
    left = [x.id for x in cur.occurrences if (x.file, x.page, x.region) == (file, page, region)
            and not x.set_of and cur.groups.get(x.group, {}).get("not_icon")
            and not cur.groups.get(x.group, {}).get("absorbed")]
    return restored, left


@_locked
def set_cell_keep_original(file_dir: Path | str, page: int, region: str, keep: bool) -> dict:
    """결과 보기·원문 확인의 ‘원본 그대로’ 단추: 켜면 칸 전체를 원본 그대로 (set_keep_original). 끄면 칸 전체든 아이콘
    문단만이든 풀고, 원본 그대로 때문에 ‘아이콘 아님’이 된 그 칸의 자리도 다시 아이콘 자리로 되돌린다
    (카드 보기에서 끈 것과 같게). {"restored": [자리 id], "left": [남은 ‘아이콘 아님’ 자리 id]}."""
    from app import icons
    from app.service._translate_erase import set_keep_original

    fd = Path(file_dir)
    set_keep_original(fd, page, region, keep)
    restored, left = [], []
    if keep:
        return {"restored": restored, "left": left}
    info = workspace.project_of(fd)
    work = info.game_dir / "work" / "icons" if info is not None else None
    if work is None or not (work / "scan.json").exists():
        return {"restored": restored, "left": left}
    target = fd.resolve()
    files = {x.file for x in icons.load_scan(work).occurrences
             if (x.page, x.region) == (int(page), region) and icons.occ_dir(info, x.file).resolve() == target}
    for f in sorted(files):
        r_, l_ = _restore_keep_slots(info, work, f, int(page), region)
        restored += r_
        left += l_
    if restored:
        log.info("원본 그대로 끔: %s %d쪽 %s (되돌림 %s)", fd.name, int(page), region, restored)
        try:
            icons.export_review(info, icons.load_scan(work), info.game_dir / "아이콘_검증.xlsx")
        except OSError:
            pass
    return {"restored": restored, "left": left}


def has_text_besides_icons(source: str | None) -> bool:
    """원문에 아이콘·숫자·기호 말고 글자도 있는가 (‘원본 그대로’ 칸이면 글자도 번역되지 않고 남는다)."""
    from app.erase_text import is_icon_line

    src = (source or "").strip()
    return bool(src) and not is_icon_line(src)


def cell_kept(project_dir: Path | str, occ_id: str) -> bool:
    """그 자리가 있는 칸이 ‘원본 그대로’인가 (칸 전체든 아이콘 문단만이든)."""
    return bool(cell_keep_mode(project_dir, occ_id))


def cell_keep_mode(project_dir: Path | str, occ_id: str) -> str:
    """그 자리가 있는 칸의 ‘원본 그대로’: "" | "whole" 칸 전체 | "partial" 아이콘 문단만 |
    "broken" 아이콘 문단만으로 정했는데 원문 줄 수가 바뀌어 칸 전체를 원본 그대로 둠 (extract.keep_state)."""
    from app import icons, workspace
    from app.extract import keep_state, load_extracted

    info = workspace.load_project_info(project_dir)
    o = next(x for x in icons.load_scan(info.game_dir / "work" / "icons").occurrences if x.id == occ_id)
    r = load_extracted(icons.occ_dir(info, o.file)).get(o.page, {}).get(o.region) or {}
    return keep_state(r)[0]


@_locked
def restore_icon(project_dir: Path | str, occ_id: str) -> dict:
    """카드 보기: ‘아이콘 아님’·옆 아이콘에 포함으로 정한 자리를 다시 아이콘 자리로 (검증 엑셀도 새로). {"group"}.
    되돌릴 것이 없으면 ValueError."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    r = icons.restore_icon(info, work, occ_id)
    log.info("되돌리기: %s → %s", occ_id, r.get("group"))
    _review_due.add(Path(project_dir))
    return r


def suggest_icon_name(project_dir: Path | str, group: str, *, engine: str | None = None, client=None) -> dict:
    """한 묶음(직접 잡아 새로 생긴 줄)만 이름·뜻을 제안 받아 저장한다.
    {"suggest", "meaning"} (못 받으면 빈 값과 "note")."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    gi = res.groups.get(group)
    if not gi or not gi.get("rep"):
        return {"suggest": "", "meaning": "", "note": "그림이 없는 줄"}
    if not _settings.get_settings().icon_ai_names:  # AI에게 묻지 않는 설정
        return {"suggest": number_icon_name(project_dir, group), "meaning": ""}
    one = icons.ScanResult([o for o in res.occurrences if o.id == gi["rep"]], {group: dict(gi)})
    try:
        if client is None:
            client = _settings.ai_client(engine)
        costs.attach(client, info.dir)
        icons.suggest_names(one, client, _extract.ICON_SUGGEST_MODEL, work / "suggest")
    except Exception as e:  # noqa: BLE001 - 제안 없이도 직접 적으면 된다
        return {"suggest": "", "meaning": "", "note": f"이름 제안을 받지 못함: {getattr(e, 'reason', e)}"}
    res = icons.load_scan(work)  # 그사이 바뀌었을 수 있어 다시 읽고 이 줄만 고친다
    how = ""
    if group in res.groups:
        for k in ("suggest", "meaning"):
            if one.groups[group].get(k):
                res.groups[group][k] = one.groups[group][k]
        how = icons.resolve_suggested_name(info, res, group)  # 이미 있는 이름과 겹치면 같은 아이콘 / 다른 이름
        icons.save_scan(work, res)
    g = res.groups.get(group) or one.groups[group]
    return {"suggest": g.get("suggest", ""), "meaning": g.get("meaning", ""),
            "dict": g.get("dict", ""), "name_clash": how}


@_locked
def number_icon_name(project_dir: Path | str, group: str) -> str:
    """설정에서 AI 이름을 껐을 때: 한 묶음에 구분용 번호 이름(icon_1 …)을 넣는다. 돌려줌: 그 줄의 이름 (없으면 "")."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    if group not in res.groups:
        return ""
    if icons.number_names(info, res, {group}):
        icons.save_scan(work, res)
    gi = res.groups[group]
    return str((gi.get("staged") or {}).get("name") or icons.prefill_name(gi))


FALLBACK_ICON_NAME = "icon"


@_locked
def fallback_icon_name(project_dir: Path | str, group: str) -> str:
    """이름 제안을 받지 못한 줄에 임시 이름 ‘icon’을 제안으로 넣는다 (이미 있으면 icon_2, icon_3 …). 이름이 이미 있거나
    그림이 없거나 ‘아이콘 아님’인 줄은 그대로. 돌려줌: 그 줄의 이름 (없으면 "")."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    res = icons.load_scan(work)
    gi = res.groups.get(group)
    if not gi or not gi.get("rep") or gi.get("not_icon") or gi.get("absorbed"):
        return ""
    have = str((gi.get("staged") or {}).get("name") or icons.prefill_name(gi)).strip()
    if have and icons.NAME_RE.match(have):
        return have
    taken = set(icons.load_dictionary(info)["icons"])
    for g, x in res.groups.items():
        if g != group:
            taken |= {str((x.get("staged") or {}).get("name") or ""), icons.prefill_name(x)}
    low = {t.casefold() for t in taken}
    name, k = FALLBACK_ICON_NAME, 2
    while name in low:
        name, k = f"{FALLBACK_ICON_NAME}_{k}", k + 1
    gi["suggest"] = name
    icons.save_scan(work, res)
    log.info("이름 제안이 없어 임시 이름을 넣음: %s → %s", group, name)
    return name


def icon_dictionary(project_dir: Path | str) -> list[dict]:
    """게임 아이콘 사전: [{"name", "image", "meaning", "scale", "uses"}] (이름 순)."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    d = icons.load_dictionary(info)["icons"]
    uses = icons.icon_uses(info)
    out = []
    for name, e in sorted(d.items()):
        png = icons.icons_dir(info) / e.get("file", f"{name}.png")
        out.append({"name": name, "image": str(png) if png.exists() else None, "meaning": e.get("meaning", ""), "scale": float(e.get("scale", icons.DEFAULT_SCALE)),
                    "uses": uses.get(name, 0)})
    return out


@_locked
def update_icon_dictionary(project_dir: Path | str, rows: list[dict]) -> dict:
    """사전 고치기. rows: [{"name", "meaning", "scale", "reset"}].
    reset이면 그 아이콘을 원문에서 [[?]]로 되돌리고 사전에서 뺀다 (다시 ‘아이콘 이름’으로 정한다).
    돌려줌 {"updated": [이름], "reset": {이름: 되돌린 곳 수}}."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    d = icons.load_dictionary(info)
    out = {"updated": [], "reset": {}}
    for r in rows:
        name = r["name"]
        e = d["icons"].get(name)
        if e is None or r.get("reset"):
            continue
        new = {"meaning": r.get("meaning", e.get("meaning", "")),
               "scale": float(r.get("scale") or e.get("scale", icons.DEFAULT_SCALE))}
        if any(e.get(k) != v for k, v in new.items()):
            e.update(new)
            out["updated"].append(name)
    icons.save_dictionary(info, d)
    for r in rows:
        if r.get("reset"):
            out["reset"][r["name"]] = icons.reset_icon(info, r["name"])
    return out


@_locked
def confirm_icons(project_dir: Path | str, rows: list[dict], partial: bool = False) -> _extract.IconImportResult:
    """화면에서 정한 아이콘 이름을 사전에 넣고 원문을 바꾼다.
    rows: [{"group", "name", "meaning", "scale", "not_icon"}].
    partial: 넘긴 줄만 확정하고 찾기 결과를 남긴다 (② 원문 확인의 영역 확정, icons_review.import_rows)."""
    from app import icons, workspace

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    if not (work / "scan.json").exists():
        return _extract.IconImportResult("blocked", blocking=["아이콘 찾기 결과가 없습니다"])
    xl = [{"묶음": r["group"], "이름": r.get("name", ""), "뜻(원문)": r.get("meaning", ""),
           "처리": icons.NOT_ICON if r.get("not_icon") else "",
           "글자": r.get("text", ""),
           # keep_dict: 사전에 있는 아이콘과 같다고 고른 줄 — 사전의 뜻·크기를 덮어쓰지 않는다
           "표시 크기": "" if r.get("keep_dict") else (r.get("scale") or icons.DEFAULT_SCALE)} for r in rows]
    r = icons.import_rows(info, xl, work, partial=partial)
    if r.blocking:
        return _extract.IconImportResult("blocked", blocking=r.blocking)
    return _extract.IconImportResult("confirmed", r.added, r.reused, r.replaced, r.removed,
                            changed_cells=[{"file_dir": fd, "page": pg, "region": rg} for fd, pg, rg in r.changed_cells],
                            notes=r.notes)


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
# ---------------------------------------------------------------- 카드 보기: 확정 전으로 초기화


def _cell_occ_ids(info, res, file_dir: Path, page: int, region: str) -> set[str]:
    from app import icons

    files = {f for f in {o.file for o in res.occurrences} if Path(icons.occ_dir(info, f)).resolve() == file_dir.resolve()}
    return {o.id for o in res.occurrences if o.file in files and o.page == page and o.region == region}


@_locked
def icon_edit_snapshot(project_dir: Path | str, key: tuple) -> dict:
    """카드 보기에서 영역 (파일 폴더, 쪽, 영역)을 처음 고치기 직전의 상태: 아이콘 자리·이름(찾기 결과)과 그 칸의 원문 기록.
    restore_icon_edits에 넘기면 이때로 되돌아간다. 파일은 바꾸지 않는다."""
    from app import icons
    from app.extract import page_file

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    fd, page, region = Path(key[0]), int(key[1]), key[2]
    records = {}
    for f in (page_file(fd / "extract", page), fd / "extract" / f"page-{page:03d}.json"):
        if f.exists():
            records[f] = copy.deepcopy((formats.read_page(f).get("regions") or {}).get(region))
    scan = icons.load_scan(work) if (work / "scan.json").exists() else None
    return {"key": (fd, page, region), "records": records, "scan": scan,
            "ids": _cell_occ_ids(info, scan, fd, page, region) if scan else set()}


def _paid_reads(cell: dict | None) -> list[dict]:
    """칸에 남은 읽은 결과 모두 (두 번 읽기·다시 읽기, 아이콘을 고친 뒤 정밀 읽기가 밀어낸 기록까지), 읽은 차례대로."""
    cell = cell or {}
    out = []
    for c in (*(cell.get("before_icon_reread") or []), cell):
        out += [*(c.get("readings") or []), *(c.get("rereads") or [])]
    return out


def _restored_cell(old: dict, cur: dict | None) -> dict:
    """old로 되돌린 칸. 그 뒤에 AI가 다시 읽은 결과는 rereads에 남기고, 다시 읽을 칸 표시(icon_reread)가 그때 풀렸으면
    되살리지 않는다 (쓴 돈을 버리거나 같은 칸을 돈 내고 또 읽지 않게)."""
    out = copy.deepcopy(old)
    have = _paid_reads(old)
    new = [copy.deepcopy(x) for x in _paid_reads(cur) if x not in have]
    if new:
        out["rereads"] = [*(out.get("rereads") or []), *new]
        if not cur.get("icon_reread"):
            out.pop("icon_reread", None)
    return out


def icon_edits_changed(project_dir: Path | str, snap: dict) -> bool:
    """icon_edit_snapshot 뒤로 그 영역의 아이콘 자리·이름·원문이 달라졌나 (조작이 실패했거나 제자리로 돌아왔으면 False).
    ‘이 영역 다시 읽기’ 결과만 늘어난 것은 고친 것이 아니다 (되돌려도 남는다)."""
    now = icon_edit_snapshot(project_dir, snap["key"])

    def cells(s):
        return [(o.__dict__, s["scan"].groups.get(o.group)) for o in s["scan"].occurrences if o.id in s["ids"]] \
            if s["scan"] else []

    def text(s):
        return {f: r and {k: v for k, v in r.items() if k not in ("rereads", "icon_reread")} for f, r in s["records"].items()}
    return text(now) != text(snap) or cells(now) != cells(snap)


@_locked
def restore_icon_edits(project_dir: Path | str, snap: dict) -> None:
    """그 영역의 아이콘 자리·확정 전 이름·원문을 icon_edit_snapshot 때로 되돌린다. 같은 모양에 함께 적은 이름도 되돌린다
    (stage_icon_names가 snap["named"]에 적어 둔 줄 가운데 그 뒤에 바뀌지 않은 것만: 다른 창에서 다른 영역의 아이콘에 적은 이름은 남긴다).
    그 사이 뒤에서 다시 읽은 다른 영역의 자리와 원문, 이 영역을 다시 읽은 결과(rereads)는 그대로 둔다."""
    from app import icons
    from app.service._review import _clear_review_caches

    info = workspace.load_project_info(project_dir)
    work = info.game_dir / "work" / "icons"
    fd, page, region = snap["key"]
    old = snap["scan"]
    if old is not None:
        now = icons.load_scan(work)
        mine = _cell_occ_ids(info, now, fd, page, region)
        others = {o.id: o for o in now.occurrences if o.id not in mine}
        if snap["ids"] & set(others):  # 그 사이 다른 영역이 같은 자리 번호를 새로 썼다: 섞지 않는다
            raise RuntimeError("그 사이 아이콘 찾기 결과가 바뀌어 초기화할 수 없습니다")
        occ = []  # 예전 순서대로. 그 뒤에 생긴 다른 영역의 자리는 끝에
        for o in old.occurrences:
            if o.id in snap["ids"]:
                occ.append(copy.deepcopy(o))
            elif o.id in others:
                occ.append(others.pop(o.id))
        occ += others.values()
        members: dict[str, list] = {}
        for o in occ:
            members.setdefault(o.group, []).append(o)
        # 이 영역의 자리가 든 묶음만 통째로 되돌린다. 다른 영역만의 묶음은 지금 것 그대로 (그 사이 목록에서 확정했을 수
        # 있다), 카드 보기에서 함께 적은 확정 전 이름만 되돌린다
        touched = {o.group for o in old.occurrences if o.id in snap["ids"]} | \
                  {o.group for o in now.occurrences if o.id in mine}
        groups = {}
        for g, gi in {**now.groups, **old.groups}.items():
            was, cur = old.groups.get(g), now.groups.get(g)
            if g not in touched:
                if cur is None:
                    continue
                gi = copy.deepcopy(cur)
                first, last = snap.get("named", {}).get(g, (None, None))
                if first != last and gi.get("staged") == last and not (gi.get("named") and not (was or {}).get("named")):
                    gi.pop("staged", None)
                    if first:
                        gi["staged"] = copy.deepcopy(first)
                groups[g] = gi
                continue
            if g not in members and (was is None or was.get("count")):
                continue  # 고치면서 생긴 묶음
            if was and cur and cur.get("named") and not was.get("named"):
                raise RuntimeError("그 사이 같은 모양의 아이콘이 다른 곳에서 확정되어 초기화할 수 없습니다")
            gi = copy.deepcopy(gi)
            ids = [o.id for o in members.get(g, [])]
            before = [o.id for o in old.occurrences if o.group == g]
            if sorted(ids) != sorted(before):
                gi["count"] = len(ids)
                if gi.get("rep") not in ids:
                    gi["rep"] = next((o.id for o in members[g] if o.png), "") if ids else ""
            groups[g] = gi
        now.occurrences, now.groups = occ, groups
        icons.save_scan(work, now)
    for f, old_rec in snap["records"].items():
        rec = formats.read_page(f)
        regs = rec.setdefault("regions", {})
        if regs.get(region) == old_rec:
            continue
        if old_rec is None:
            regs.pop(region, None)
        else:
            regs[region] = _restored_cell(old_rec, regs.get(region))
        formats.write_page(f, rec)
    _clear_review_caches()
    log.info("확정 전으로 초기화: %s쪽 %s", page, region)
    _review_due.add(Path(project_dir))


__all__ = [
    "extracted_cells",
    "icon_reread_pending",
    "resettle_icon_cells",
    "skip_icon_reread",
    "known_icon_names",
    "region_crop",
    "save_source",
    "RereadResult",
    "reread_cells",
    "reread_region",
    "icon_review",
    "icons_pending",
    "icon_place",
    "warm_regions",
    "card_regions",
    "add_icon_box_region",
    "region_icon_image",
    "set_icon_box",
    "icon_edit_snapshot",
    "icon_edits_changed",
    "icon_review_due",
    "flush_icon_review",
    "swap_icon_boxes",
    "absorb_icon_run",
    "overlapping_icons",
    "split_icon_box",
    "add_icon_box",
    "set_icon_not_icon",
    "restore_icon",
    "restore_icon_edits",
    "reopen_icon",
    "icon_box_problem",
    "keep_cell_original",
    "set_cell_keep_original",
    "cell_kept",
    "cell_keep_mode",
    "has_text_besides_icons",
    "suggest_icon_name",
    "number_icon_name",
    "fallback_icon_name",
    "icon_dictionary",
    "update_icon_dictionary",
    "confirm_icons",
    "keep_sentence_original",
    "sentence_kept",
    "region_keep_mode",
]

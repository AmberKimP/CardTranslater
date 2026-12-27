"""글자 지우기·⑥ 한글 넣기의 바탕 흐름 (진행률·취소, 쪽 단위 지우기·검사, 합성, 엑셀 내보내기)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from app.jsonio import write_json
from app import applog, eventlog, report
from app.erase import erase_page, find_background_image, image_infos, load_image_rgb, render_on_image_grid
from app.erase_fill import channel_max
from app.project import ensure_not_source, load_project, open_upright, parse_page_spec, sha256_file
from app.typeset_compose import safe_name
from app.service import _base
from app.service import _translate_erase


# ---------------------------------------------------------------- 결과
@dataclass
class EraseResult:
    ok: bool  # 원본이 바뀌지 않았고 결과를 최종 폴더에 넣었다
    output_dir: Path  # 최종 폴더 (ok가 아니면 예전 결과가 그대로 있는 곳. 실패한 작업 폴더는 지운다)
    pages: list[int]
    warnings: dict[int, list[str]] = field(default_factory=dict)  # 쪽 -> 경고
    error: str | None = None


@dataclass
class ComposeResult:
    state: str  # "done" | "needs_confirmation" | "blocked" | "failed"
    output_dir: Path | None = None
    blocking: list[str] = field(default_factory=list)  # 이것이 있으면 진행할 수 없다
    issues: list[str] = field(default_factory=list)  # 사용자 확인이 필요한 항목
    status_summary: dict[str, list[str]] = field(default_factory=dict)  # 글자 축소·넘침 등 -> 칸 key
    rows: int = 0
    error: str | None = None
    sheet_images: list[Path] = field(default_factory=list)  # 배열 이미지로 넣었으면 원래 배열로 다시 합친 이미지
    sheet_error: str | None = None  # 합치지 못한 이유 (한글 넣기 결과는 그대로 쓸 수 있다)
    reused_pages: list[int] = field(default_factory=list)  # 바뀌지 않아 예전 결과를 그대로 쓴 쪽 (F19)
    composed_pages: list[int] = field(default_factory=list)  # 새로 한글을 넣은 쪽


# ---------------------------------------------------------------- 폴더
def _output_dirs(project_root: Path, folder: str, kind: str, test: bool, out_root: Path) -> tuple[Path, Path]:
    """(최종 폴더, 작업 폴더). 프로젝트 모드는 숨은 작업 폴더에 다 쓴 뒤 _commit으로 바꿔 넣는다."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if test:
        d = Path(out_root).resolve() / f"{stamp}-{kind}"
        n = 2
        while d.exists():  # 같은 초에 여러 번 (그룹 시험 실행의 파일마다): 겹쳐 쓰지 않게
            d = Path(out_root).resolve() / f"{stamp}-{n}-{kind}"
            n += 1
        return d, d
    run = project_root / f".{folder}-{stamp}-p{os.getpid()}"  # 프로세스 번호: 다른 창(앱)의 작업 폴더를 지우지 않게
    _ACTIVE.add(str(run.resolve()))
    return project_root / folder, run


# 이 프로세스에서 지금 쓰는 작업 폴더 (남은 작업 폴더 정리가 돌고 있는 작업의 폴더를 지우지 않게)
_ACTIVE: set[str] = set()
WORK_PREFIXES = (".cleared-", ".translated-")  # 프로젝트 모드 작업 폴더, 그리고 _commit이 잠시 옮겨 둔 예전 결과
_LEFTOVER_AGE_S = 600  # 이보다 최근에 바뀐 것이 있으면 다른 창(앱)의 작업일 수 있어 두다


class ResultLockedError(OSError):
    """예전 결과 폴더의 파일을 다른 프로그램(PDF 뷰어 등)이 열고 있어 바꿔 넣지 못했다. 예전 결과는 그대로다."""

    MARK = "다른 프로그램에서 열려 있어"  # 화면이 오류 글에서 이 경우를 알아보는 문구


_PID_RE = re.compile(r"-p(\d+)(?:-|$)")


def _owner_alive(d: Path) -> bool:
    """작업 폴더 이름의 프로세스 번호가 다른, 살아 있는 프로세스면 True (그 창이 아직 쓰는 중일 수 있다)."""
    m = _PID_RE.search(d.name)
    if not m:
        return False
    pid = int(m.group(1))
    if pid == os.getpid():
        return False  # 이 프로세스의 것은 _ACTIVE로 가린다
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001 - 알 수 없으면 쓰는 중으로 본다
        return True


def _commit(tmp: Path, final: Path) -> None:
    """다 쓴 작업 폴더를 최종 폴더로 바꿔 넣는다. 예전 결과는 먼저 옆 이름(.<폴더>-old-…)으로 옮기고, 새 결과를
    넣은 뒤 지운다. 어느 단계에서 실패해도 예전 결과가 반쯤 지워진 채 남지 않는다 (옮기기에 실패하면 그대로 두고,
    새 결과 넣기에 실패하면 예전 결과를 되돌린다)."""
    if tmp == final:
        return
    from app import workspace

    with workspace.OUTPUT_LOCK:
        old = _commit_locked(tmp, final)
    if old is not None:  # 잠금 밖에서 (큰 폴더 지우기가 다른 작업·화면을 붙잡지 않게)
        shutil.rmtree(old, ignore_errors=True)  # 못 지운 것은 다음에 프로젝트를 열 때 정리 (cleanup_work_dirs)


def _commit_locked(tmp: Path, final: Path) -> Path | None:
    """바꿔 넣기. 옆 이름으로 옮겨 둔 예전 결과 폴더(지울 것)를 돌려준다 (없으면 None)."""
    try:
        old = None
        if final.exists():
            old = final.with_name(f".{final.name}-old-{time.strftime('%Y%m%d-%H%M%S')}-p{os.getpid()}")
            try:
                final.rename(old)
            except OSError as e:  # Windows: 안의 파일이 열려 있으면 폴더 이름을 바꿀 수 없다
                shutil.rmtree(tmp, ignore_errors=True)
                raise ResultLockedError(
                    f"{final.name} 폴더의 파일이 {ResultLockedError.MARK} 새 결과로 바꾸지 못했습니다 ({e}). "
                    "결과 PDF를 연 프로그램을 닫고 다시 하세요. 예전 결과는 그대로입니다.") from e
        try:
            tmp.rename(final)
        except OSError:
            if old is not None:
                try:
                    old.rename(final)  # 예전 결과 되돌리기
                except OSError:  # 되돌리지도 못함: 예전 결과는 old에 남는다 (최종 폴더가 없으면 정리가 지우지 않는다)
                    applog.log.error("예전 결과를 되돌리지 못함: %s -> %s", old, final, exc_info=True)
            raise
        return old
    finally:
        _ACTIVE.discard(str(tmp.resolve()))


def _discard(tmp: Path, final: Path) -> None:
    if tmp != final:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        _ACTIVE.discard(str(tmp.resolve()))


def _newest_mtime(d: Path) -> float:
    newest = d.stat().st_mtime
    for p in d.rglob("*"):
        try:
            newest = max(newest, p.stat().st_mtime)
        except OSError:
            pass
    return newest


def cleanup_work_dirs(project_dir: Path | str) -> list[Path]:
    """프로젝트의 파일 폴더마다 남은 작업 폴더(.cleared-*·.translated-*, 바꿔 넣다 남은 예전 결과)를 지운다.
    앱이 중간에 꺼졌거나 원본 해시가 바뀌어 멈춘 작업이 남긴 것. 지금 이 앱에서 쓰는 폴더와 최근 10분 안에 바뀐
    폴더, 이름의 프로세스 번호가 살아 있는 다른 프로세스인 폴더, 최종 폴더가 없을 때의 예전 결과(-old-)는 그대로 둔다.
    지운 폴더 목록."""
    from app import workspace

    try:
        info = workspace.load_project_info(project_dir)
    except (OSError, ValueError):
        return []
    now, out = time.time(), []
    for fd in workspace.file_dirs(info):
        for d in fd.iterdir() if fd.exists() else []:
            if not d.is_dir() or not d.name.startswith(WORK_PREFIXES) or str(d.resolve()) in _ACTIVE:
                continue
            if "-old-" in d.name and not (fd / d.name[1:].split("-old-")[0]).exists():
                continue  # 새 결과를 넣지 못하고 되돌리지도 못한 예전 결과: 이것뿐이다
            if _owner_alive(d):
                continue
            try:
                if now - _newest_mtime(d) < _LEFTOVER_AGE_S:
                    continue
                shutil.rmtree(d)
                out.append(d)
            except OSError:
                applog.log.debug("남은 작업 폴더를 지우지 못함: %s", d, exc_info=True)
    return out


def _included(file_dir: Path, page_count: int) -> list[int]:
    """쪽을 따로 주지 않았을 때 처리할 쪽: 파일 설정(file.json)에서 뺀 쪽을 제외한 전부
    (프로젝트가 시험 모드면 그중 앞 card_limit장)."""
    from app.workspace import file_settings

    from app.workspace import limit_pages

    excl = set(file_settings(file_dir).get("exclude_pages", []))
    return limit_pages(file_dir, [p for p in range(1, page_count + 1) if p not in excl])


def _boxes(page) -> dict:
    doc = page.parent
    out = {"mediabox": [round(v, 3) for v in page.mediabox], "cropbox": [round(v, 3) for v in page.cropbox]}
    for key in ("BleedBox", "TrimBox", "ArtBox"):
        out[key] = doc.xref_get_key(page.xref, key)[1]
    return out


# ---------------------------------------------------------------- 7단계: 지우기
@eventlog.traced("file", lambda project_dir, pages, *, test=False, **k: {
    "step": "erase", **eventlog.where(project_dir), "test": test})
def erase(project_dir: Path | str, pages: str, *, test: bool = False, out_root: Path | str = "test_runs",
          progress: _base.ProgressFn | None = None, cancel: _base.CancelToken | None = None,
          workers: int | None = None) -> EraseResult:
    """영역 글자를 지워 cleared/ (test면 test_runs/<시각>-erase/)에 쓴다. 원본은 읽기만 한다.
    workers: 동시에 돌릴 프로세스 수 (None이면 쪽 수·CPU에 맞춰, 1이면 나누지 않음: app.parallel)."""
    progress = progress or _base._noop
    project = load_project(Path(project_dir))
    final_dir, run_dir = _output_dirs(project.root, "cleared", "erase", test, Path(out_root))
    run_dir.mkdir(parents=True, exist_ok=False)
    try:
        return _erase(project, pages, final_dir, run_dir, test, progress, cancel, workers)
    except BaseException:
        _discard(run_dir, final_dir)
        raise


def _erase(project, pages_spec, final_dir, run_dir, test, progress, cancel, workers=None) -> EraseResult:
    import pymupdf

    from app import parallel

    src_path = project.source_pdf
    sha_before = sha256_file(src_path)
    ensure_not_source(run_dir / "x", src_path)
    pdf_name = "erased.pdf" if test else "cleared.pdf"
    with pymupdf.open(src_path) as d:
        pages = parse_page_spec(pages_spec, d.page_count)
    w = parallel.worker_count(len(pages), workers)
    t_start = time.monotonic()

    def serial():
        return _erase_chunk(project, pages, run_dir, pdf_name, progress, cancel)
    if w <= 1:
        page_metas, box_checks = serial()
    else:  # 작업 프로세스를 못 띄웠거나 합친 결과가 다르면 한 프로세스로 (결과는 같다)
        page_metas, box_checks = parallel.run_or_fallback(
            lambda: _erase_parallel(project, pages, run_dir, pdf_name, w, progress, cancel), serial, run_dir)
    res = _finish_erase(project, pages, page_metas, box_checks, final_dir, run_dir, pdf_name, sha_before,
                        progress, cancel)
    from app import runlog

    applog.safe(runlog.log_erase, project.root.name, page_metas, time.monotonic() - t_start, w)
    return res


CATALOG_KEEP = ("OutputIntents", "Lang", "Metadata")  # select()가 지우는 문서 목록 키 중 인쇄·색에 필요한 것


def _catalog_keys(doc) -> dict:
    """문서 목록(Catalog)에서 select() 뒤에도 남길 키 {이름: (종류, 값)}."""
    cat = doc.pdf_catalog()
    out = {}
    for k in CATALOG_KEEP:
        kind, val = doc.xref_get_key(cat, k)
        if kind != "null":
            out[k] = val
    return out


def _restore_catalog_keys(doc, keys: dict) -> None:
    """select()가 지운 문서 목록 키를 되살린다. 인쇄용 PDF/X의 OutputIntents(CMYK 출력 프로필)가 빠지면
    렌더링 색이 바뀌고 인쇄소 확인에서 걸린다 (같은 문서 안이라 참조 번호가 그대로 맞다)."""
    cat = doc.pdf_catalog()
    for k, val in keys.items():
        if doc.xref_get_key(cat, k)[0] == "null":
            doc.xref_set_key(cat, k, val)


def _erase_chunk(project, pages, run_dir, pdf_name, progress, cancel) -> tuple[list, list]:
    """pages를 지워 run_dir/pdf_name에 저장하고 확인·비교 이미지(run_dir/compare)를 만든다. (쪽 메타, 상자 확인).
    취소는 쪽 사이뿐 아니라 쪽 안의 영역마다도 확인한다 (app.erase.set_cancel_check: 쪽 하나가 30초 넘게 걸린다)."""
    from app import erase as _erase_mod

    _erase_mod.set_cancel_check(cancel.check if cancel else None)
    try:
        return _erase_chunk_pages(project, pages, run_dir, pdf_name, progress, cancel)
    finally:
        _erase_mod.set_cancel_check(None)  # 스레드 풀의 스레드는 다른 작업에 다시 쓰인다


def _erase_chunk_pages(project, pages, run_dir, pdf_name, progress, cancel) -> tuple[list, list]:
    import pymupdf

    src_path = project.source_pdf
    src_doc = open_upright(src_path)  # 원본은 메모리로만 읽는다
    n = len(pages)

    out_doc = open_upright(src_path)
    cat_keep = _catalog_keys(out_doc)
    out_doc.select([p - 1 for p in pages])
    _restore_catalog_keys(out_doc, cat_keep)

    from app.workspace import file_settings

    card_modes = file_settings(project.root).get("erase_modes", {})  # 카드별 지우기 방식 {쪽: {영역: 방식}}
    try:  # 읽은 원문: 지울 줄을 원문 줄에 맞춘다 (원문에 없는 작은 줄·아이콘만 있는 줄은 남긴다)
        from app.extract import load_extracted

        extracted = load_extracted(project.root)
    except Exception:  # noqa: BLE001 - 원문이 없어도 지우기는 한다
        extracted = {}
    from app import icons as _icons

    templates = _icons.templates_for(project.root)  # 글 속 아이콘 자리를 사전 그림으로 다시 확인한다
    page_metas = []
    results = []
    for i, pno in enumerate(pages):
        if cancel:
            cancel.check()
        progress(_base.ProgressEvent("erase", i, n, f"{pno}쪽 지우는 중", pno))
        srcs, kept = _translate_erase.erase_sources(extracted.get(pno))
        t_page = time.monotonic()
        tpl = project.template.for_page(pno)
        skip = _translate_erase.icon_only_regions(srcs, kept)
        keep_lines = _translate_erase.erase_keep_lines(extracted.get(pno))
        try:  # ② 원문 확인에서 확정한 아이콘 자리 (찾기가 못 찾은 아이콘도 지운다)
            conf_boxes = _translate_erase.erase_icon_boxes(extracted.get(pno), out_doc[i].rect, tpl.regions)
        except Exception:  # noqa: BLE001 - 없어도 지우기는 한다 (예전처럼 찾기만)
            conf_boxes = {}
        sig = _translate_erase.erase_sig(project, pno, srcs, card_modes.get(str(pno)), kept, keep_lines, conf_boxes)
        whole: list[str] = []
        if keep_lines:
            # 아이콘 문단만 남길 칸은 글자 모양만 지우는 방식에서만 줄을 골라 남길 수 있다. 영역을 통째로 지우는 방식
            # (텍스트 레이어가 있는 쪽 등)이면 남길 수 없어 칸 전체를 원본 그대로 둔다 (아이콘을 지우는 것보다 안전)
            from app.erase import page_spans, uses_text_mask

            has_layer = bool(page_spans(out_doc[i]))
            modes_here = card_modes.get(str(pno)) or {}
            whole = [reg.name for reg in tpl.regions if reg.name in keep_lines
                     and not (modes_here.get(reg.name) or uses_text_mask(reg, has_layer))]
            skip = sorted(set(skip) | set(whole))
            keep_lines = {k: v for k, v in keep_lines.items() if k not in whole}
            srcs = {**srcs, **{k: v["source"] for k, v in keep_lines.items()}}  # 비게 된 남길 줄도 줄 수에 든다
        if skip:  # 아이콘(과 숫자·기호)만 있는 칸: 지우지도 한글을 넣지도 않고 원본 그대로 (메타에 없으면 한글 넣기도 건너뛴다)
            tpl.regions = [reg for reg in tpl.regions if reg.name not in skip]
        # 원문이 빈 칸: 지울 글자가 없다. 지우면 배경 그림을 글자로 잘못 보고 갉아먹는다 (사람이 이 카드의 지우기 방식을 정한 칸은 지운다)
        regs, blank = tpl.regions, set(_translate_erase.blank_regions(srcs)) - set(skip)
        leave = blank - set(card_modes.get(str(pno)) or {})
        tpl.regions = [reg for reg in regs if reg.name not in leave]
        with applog.context(프로젝트=project.root.name, 쪽=pno):
            r = erase_page(out_doc[i], tpl, project.samples.get(pno), seed=pno,
                           modes=card_modes.get(str(pno)), sources=srcs, icon_templates=templates,
                           keep_lines=keep_lines, icon_boxes=conf_boxes)
        done = {m["name"]: m for m in r.meta["regions"]}  # 남긴 칸도 메타에는 넣는다 (결과 보기에서 번역을 직접 넣을 수 있게)
        r.meta["regions"] = [{**(done.get(reg.name) or _untouched_region(reg, r.meta)),
                              **({"source_blank": True} if reg.name in blank else {})} for reg in regs]
        if skip:
            r.meta["icon_only_regions"] = skip
        if whole:  # 결과 보기에서 알린다 (아이콘 문단만 남기려 했는데 칸 전체가 원본 그대로)
            r.meta["keep_fallback_regions"] = whole
        page_metas.append({
            "timing": {"erase_s": round(time.monotonic() - t_page, 3),
                       "stages_s": {k: round(v, 3) for k, v in r.stages_s.items()}},
            "schema": _base.SCHEMA,
            "source_pdf": str(src_path),
            "source_page": pno,
            "output_pdf": pdf_name,
            "output_page_index": i,
            "erase_sig": sig,
            **r.meta,
        })
        results.append(r)

    out_pdf = run_dir / pdf_name
    ensure_not_source(out_pdf, src_path)
    out_doc.save(out_pdf, garbage=3, deflate=True)
    out_doc.close()

    # ---- 검증 + 비교 이미지
    check = pymupdf.open(out_pdf)
    try:
        box_checks = _verify(pymupdf, project, pages, page_metas, results, src_doc, check, run_dir, progress, cancel)
    finally:  # 취소·오류 때도 닫는다 (Windows는 열린 파일이 든 작업 폴더를 지우지 못한다)
        check.close()
        src_doc.close()
    return page_metas, box_checks


def _untouched_region(reg, meta: dict) -> dict:
    """지우지 않은 영역의 메타 (erase_page가 적는 것 중 자리·서식만). meta: 그 쪽의 지우기 메타."""
    from app.regions import px_box_outer, ratio_to_pt

    rect = [round(v, 3) for v in ratio_to_pt(reg.rect, tuple(meta["page_rect_pt"]))]
    w, h = meta["background_image"]["size_px"]
    px = px_box_outer(ratio_to_pt(reg.rect, (0.0, 0.0, float(w), float(h))), (w, h))
    return {"name": reg.name, "kind": reg.kind, "rect_ratio": reg.rect.to_dict(), "rect_pt": rect, "work_rect_pt": rect,
            "work_rect_px": list(px), "style_defaults": reg.style,
            "text_layer": {"present": False, "spans": [], "size_pt": None, "color": None, "union_bbox_pt": None},
            "tag_labels": [] if reg.kind == "tag_pills" else None, "inline_images_pt": [], "image_text_box_pt": None,
            "warnings": []}


def _erase_part(pages: list[int], k: int, project_root: str, run_dir: str) -> tuple[list, list]:
    """(작업 프로세스) 이어진 쪽 묶음 하나를 지워 run_dir/.part-k.pdf에 쓴다. 비교 이미지는 run_dir/compare에 바로.
    쪽마다 지우기(erase)·확인(verify) 단계를 알리고, 화면에서 취소하면 다음 쪽에서 멈춘다."""
    from app.parallel import tick_progress, worker_cancel, write_part_digests

    project = load_project(Path(project_root))
    out = _erase_chunk(project, pages, Path(run_dir), f".part-{k:03d}.pdf", tick_progress(), worker_cancel())
    write_part_digests(Path(run_dir) / f".part-{k:03d}.pdf")  # 합칠 때 이 쪽들을 다시 그리지 않게
    return out


def _erase_parallel(project, pages, run_dir, pdf_name, workers, progress, cancel) -> tuple[list, list]:
    """쪽을 묶음으로 나눠 여러 프로세스로 지우고 한 PDF로 합친다 (쪽 순서·output_page_index를 맞춘다)."""
    import pymupdf

    from app import parallel

    n = len(pages)
    parts = parallel.split(pages, workers * parallel.PARTS_PER_WORKER)
    progress(_base.ProgressEvent("erase", 0, 2 * n, f"{n}쪽 지우는 중 (동시에 {workers}개)"))

    def on_tick(c: dict):  # 쪽마다 지우기 + 확인 두 단계
        e, v = min(c.get("erase", 0), n), min(c.get("verify", 0), n)
        msg = f"지우기 {e}/{n}쪽 · 확인 {v}/{n}쪽 (동시에 {workers}개)"
        progress(_base.ProgressEvent("erase", e + v, 2 * n, msg))
    res = parallel.run_parts(_erase_part, parts, [(str(project.root), str(run_dir))] * len(parts), workers,
                             on_tick, cancel)
    progress(_base.ProgressEvent("verify", n, n, "지운 쪽을 한 파일로 합치는 중"))
    page_metas, box_checks = [], []
    offset = 0
    for k, (metas, boxes) in enumerate(res):
        for m in metas:
            m["output_page_index"] += offset
            m["output_pdf"] = pdf_name  # 묶음 파일 이름 대신 합친 파일
        offset += len(parts[k])
        page_metas += metas
        box_checks += boxes
    out_pdf = run_dir / pdf_name
    ensure_not_source(out_pdf, project.source_pdf)
    # 합치면 PDF 안의 번호(xref)가 바뀐다: 배경·패치 그림의 번호를 합친 파일의 번호로 옮겨 적는다.
    # 같은 바이트의 그림을 찾아 옮긴다 (그림 목록을 다시 구하면 그림마다 풀어 해시해 18쪽에 약 3.6초).
    missed: list[int] = []

    def remap(i, part_doc, j, merged):
        if not _remap_stream_meta(page_metas[i], part_doc, merged, i):
            missed.append(i)
    parallel.merge_parts(run_dir, len(parts), out_pdf, on_page=remap)  # 합친 쪽이 묶음 쪽과 똑같이 그려지는지도 확인
    if missed:  # 옮기지 못한 쪽만 예전 방법으로 (원본과 합친 파일에서 다시 찾는다)
        src_doc = open_upright(project.source_pdf)
        check = pymupdf.open(out_pdf)
        try:
            for i in missed:
                _stream_meta(src_doc, check, pages[i], i, page_metas[i])
        finally:
            check.close()
            src_doc.close()
    return page_metas, box_checks


def _remap_stream_meta(meta: dict, part_doc, merged, i: int) -> bool:
    """묶음 파일에서 적은 배경·패치 그림의 xref·압축 방식을 합친 파일(merged의 i번째 쪽)의 것으로 바꾼다.
    그림 스트림은 합쳐도 바이트가 그대로라 바이트 해시로 짝을 찾는다 (같은 바이트면 어느 쪽이어도 같은 그림).
    짝을 못 찾은 그림이 있으면 meta를 바꾸지 않고 False (부르는 쪽이 _stream_meta로 다시 찾는다)."""
    def sha(doc, xref):
        return hashlib.sha256(doc.xref_stream_raw(xref)).hexdigest()

    try:
        by_sha: dict[str, int | None] = {}
        for x in merged[i].get_images(full=True):
            h = sha(merged, x[0])
            # 같은 바이트인데 다른 그림 객체 둘 (설정이 달라 합쳐지지 않음): 어느 것인지 몰라 예전 방법(자리로 찾기)으로
            by_sha[h] = x[0] if by_sha.get(h, x[0]) == x[0] else None
        bgm = meta["background_image"]
        olds = [] if bgm.get("virtual") else [bgm["output_xref"]]
        olds += [pt["xref"] for pt in meta["patches"]]
        new = {}
        for old in olds:
            h = sha(part_doc, old)
            if by_sha.get(h) is None:
                return False
            new[old] = (by_sha[h], h)
    except Exception:  # noqa: BLE001 - 모양이 다른 메타·그림: 예전 방법으로
        return False
    if not bgm.get("virtual"):
        x, h = new[bgm["output_xref"]]
        bgm["stream_sha256_output"] = h
        bgm["stream_untouched"] = h == bgm.get("stream_sha256_source")
        bgm["filter"] = merged.xref_get_key(x, "Filter")[1]
        bgm["output_xref"] = x
    for pt in meta["patches"]:
        x, _h = new[pt["xref"]]
        pt["xref"] = x
        pt["filter"] = merged.xref_get_key(x, "Filter")[1]
        pt["stream_bytes"] = len(merged.xref_stream_raw(x))
    return True


def _stream_meta(src_doc, check, pno: int, i: int, meta: dict, infos: tuple | None = None):
    """원본 배경 이미지 스트림이 바이트 그대로인지와 패치 이미지의 xref·압축 방식을 meta에 적는다. (bg_o, 패치 정보).
    infos: 이미 구한 (원본 쪽, 결과 쪽)의 image_infos (구하는 데 오래 걸린다: 확인 단계가 한 번 구해 넘긴다)."""
    sp, op = src_doc[pno - 1], check[i]
    s_infos, o_infos = infos or (None, None)
    if meta["background_image"].get("virtual"):  # 벡터 쪽: 배경 스캔 이미지가 없다. 그림 방식 패치만 다시 찾는다
        _patch_meta(check, op, meta, (), o_infos)
        return
    bg = find_background_image(sp, s_infos)
    bg_o = find_background_image(op, o_infos)
    s_raw = src_doc.xref_stream_raw(bg.xref)
    o_raw = check.xref_stream_raw(bg_o.xref)
    bgm = meta["background_image"]
    bgm["stream_sha256_source"] = hashlib.sha256(s_raw).hexdigest()
    bgm["stream_sha256_output"] = hashlib.sha256(o_raw).hexdigest()
    bgm["stream_untouched"] = s_raw == o_raw
    bgm["filter"] = check.xref_get_key(bg_o.xref, "Filter")[1]
    bgm["output_xref"] = bg_o.xref
    _patch_meta(check, op, meta, (bg_o.xref,), o_infos)


def _patch_meta(check, op, meta: dict, skip: tuple, o_infos: list | None = None) -> None:
    """패치: 저장 뒤 xref·압축 방식 다시 확인 (garbage 정리로 번호가 바뀔 수 있음). o_infos: 이미 구한 image_infos(op)."""
    infos = [x for x in (image_infos(op) if o_infos is None else o_infos) if x.get("xref", 0) not in (0, *skip)]
    for pt in meta["patches"]:
        match = min(infos, key=lambda x: sum(abs(a - b) for a, b in zip(x["bbox"], pt["bbox_pt"])))
        pt["xref"] = match["xref"]
        pt["filter"] = check.xref_get_key(match["xref"], "Filter")[1]
        pt["stream_bytes"] = len(check.xref_stream_raw(match["xref"]))


def _verify(pymupdf, project, pages, page_metas, results, src_doc, check, run_dir, progress, cancel) -> list:
    """쪽마다 결과를 원본과 견주고 비교 그림(run_dir/compare)을 만든다. 그림은 뒤에서 쓰고(report.BackgroundSaver)
    끝에서 다 쓸 때까지 기다린다. 기다린 시간은 쪽의 확인 시간(verify_s)에 넣지 않고 이 묶음 마지막 쪽 timing의
    png_wait_s에 따로 적는다 (verify_s에 넣으면 묶음마다 마지막 쪽이 가장 느린 쪽으로 보인다: runlog가 묶음들의 값을 더한다)."""
    with report.BackgroundSaver(max_pending=PNG_PENDING) as bs:
        box_checks = _verify_pages(pymupdf, pages, page_metas, results, src_doc, check, run_dir, progress, cancel, bs)
        t_wait = time.monotonic()
        bs.wait()
    if page_metas:
        page_metas[-1].setdefault("timing", {})["png_wait_s"] = round(time.monotonic() - t_wait, 3)
    return box_checks


PNG_PENDING = 3  # 프로세스마다 기다리는 비교 그림 수 (한 장이 수십 MB: 작업 프로세스 수 × 이만큼이 메모리에 쌓인다)

# 영역별 비교 그림(원본·결과·그림 층·마스크 4줄을 2배로, 쪽마다 약 30MB)과 600dpi 이음새 그림은 앱이 읽지 않는 디버깅용이라
# 이 환경 변수가 켜져 있을 때만 만든다 (12-21 사용자 결정: 확인 단계에서 가장 큰 비용). 카드 전체 비교 그림은 늘 만든다.
DETAIL_ENV = "CARDTRANSLATER_ERASE_DETAIL"


def detail_images() -> bool:
    return os.environ.get(DETAIL_ENV, "").strip() not in ("", "0")


def _verify_pages(pymupdf, pages, page_metas, results, src_doc, check, run_dir, progress, cancel, bs) -> list:
    n = len(pages)
    box_checks = []
    for i, pno in enumerate(pages):
        if cancel:
            cancel.check()
        progress(_base.ProgressEvent("verify", i, n, f"{pno}쪽 확인·비교 이미지", pno))
        t_page = time.monotonic()
        sp, op = src_doc[pno - 1], check[i]
        sb, ob = _boxes(sp), _boxes(op)
        box_checks.append({"source_page": pno, "same": sb == ob, "source": sb, "output": ob})

        vector = bool(page_metas[i]["background_image"].get("virtual"))
        # 쪽의 그림 목록은 쪽마다 한 번만 구한다 (그림마다 풀어 해시를 내 오래 걸린다. 두 쪽 모두 읽기만 한다)
        s_infos = None if vector else image_infos(sp)
        o_infos = image_infos(op)
        if vector:  # 벡터 쪽 (배경 스캔 이미지 없음): 같은 렌더링 격자로 원본·결과를 견준다
            from app.erase_vector import render_page

            before, after = render_page(sp), render_page(op)
            raw = before
            if after.shape != before.shape:
                page_metas[i]["warnings"].append(f"렌더 크기가 바뀜 {before.shape} -> {after.shape}")
                after = cv2.resize(after, (before.shape[1], before.shape[0]))
        else:
            bg = find_background_image(sp, s_infos)
            raw = load_image_rgb(src_doc, bg.xref, bg.turns)
            before, _ = render_on_image_grid(sp, bg, raw)
            bg_o = find_background_image(op, o_infos)
            raw_o = load_image_rgb(check, bg_o.xref, bg_o.turns)
            after, _ = render_on_image_grid(op, bg_o, raw_o)
            if raw_o.shape != raw.shape:
                page_metas[i]["warnings"].append(f"이미지 크기가 바뀜 {raw.shape} -> {raw_o.shape}")

        # 원본 배경 스트림 그대로인지, 패치 xref·압축
        _stream_meta(src_doc, check, pno, i, page_metas[i], (s_infos, o_infos))
        outside = np.ones(raw.shape[:2], bool)
        for pt in page_metas[i]["patches"]:
            x0, y0, x1, y1 = pt["bbox_px"]
            outside[y0:y1, x0:x1] = False
        if vector:  # 텍스트 레이어 글자를 지운 영역도 바뀐 곳이다
            for m in page_metas[i]["regions"]:
                x0, y0, x1, y1 = m.get("work_rect_px") or (0, 0, 0, 0)
                outside[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2] = False
            k_ = raw.shape[1] / max(1e-6, sp.rect.width)  # 지운 글자 그림자·광선 효과 자리도 바뀐 곳이다
            for e in page_metas[i].get("removed_text_effects_pt") or []:
                outside[max(0, int(e[1] * k_) - 2):int(e[3] * k_) + 3, max(0, int(e[0] * k_) - 2):int(e[2] * k_) + 3] = False
        diff = channel_max(np.abs(after.astype(int) - before.astype(int)))
        page_metas[i]["verify"] = {
            "outside_patches_changed_px_at_image_grid": int((diff[outside] > 0).sum()),
            "outside_patches_max_diff": int(diff[outside].max()) if outside.any() else 0,
        }

        def one_page_size(d, idx):
            t = pymupdf.open()
            t.insert_pdf(d, from_page=idx, to_page=idx)
            size = len(t.tobytes(garbage=3, deflate=True))
            t.close()
            return size

        page_metas[i]["verify"]["single_page_pdf_bytes"] = {
            "source": one_page_size(src_doc, pno - 1),
            "output": one_page_size(check, i),
        }

        region_names = [m["name"] for m in page_metas[i]["regions"]]
        detail = detail_images()
        # 다른 해상도(600dpi)에서 패치 경계 확인용 확대
        for pt in page_metas[i]["patches"] if detail else []:
            r = pymupdf.Rect(pt["bbox_pt"])
            clip = pymupdf.Rect(r.x0 - 4, r.y0 - 4, min(r.x0 + 60, r.x1 + 4), r.y1 + 4) & sp.rect
            a = sp.get_pixmap(dpi=600, clip=clip, alpha=False)
            b = op.get_pixmap(dpi=600, clip=clip, alpha=False)
            A = np.frombuffer(a.samples, np.uint8).reshape(a.h, a.w, 3)
            B = np.frombuffer(b.samples, np.uint8).reshape(b.h, b.w, 3)
            safe_r = safe_name(pt["region"], region_names.index(pt["region"]))
            pth = run_dir / "compare" / f"p{pno:03d}_seam600_{safe_r}.png"
            bs.save(report.stacked([("ORIGINAL 600dpi (left edge of patch)", A), ("RESULT 600dpi", B)], scale=1), pth)
            pt["seam_png_600dpi"] = str(pth)

        pdir = run_dir / "compare"
        tag = f"p{pno:03d}"
        bs.save(report.side_by_side(before, after), pdir / f"{tag}_card.png")
        res = results[i]
        if detail and vector and res.clean is None:  # 벡터 쪽: 영역마다 원본·결과 렌더를 나란히
            for ri, m in enumerate(page_metas[i]["regions"]):
                if not m.get("work_rect_px"):
                    continue
                x0, y0, x1, y1 = m["work_rect_px"]
                pad = 14
                x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
                x1, y1 = min(raw.shape[1], x1 + pad), min(raw.shape[0], y1 + pad)
                img = report.stacked([("ORIGINAL (rendered)", before[y0:y1, x0:x1]),
                                      ("RESULT (rendered, vector page)", after[y0:y1, x0:x1])], scale=2)
                m["compare_png"] = str(bs.save(img, pdir / f"{tag}_{safe_name(m['name'], ri)}.png"))
        if res.clean is None or not detail:  # 지울 영역이 없는 쪽(아이콘만 있는 칸만) 또는 디버깅 그림 끔: 카드 비교 그림만
            page_metas[i]["compare_card_png"] = str(pdir / f"{tag}_card.png")
            page_metas[i].setdefault("timing", {})["verify_s"] = round(time.monotonic() - t_page, 3)
            continue
        cx0, cy0, cx1, cy1 = res.crop_px
        overlay_full = before.copy()
        overlay_full[cy0:cy1, cx0:cx1] = report.mask_overlay(
            before[cy0:cy1, cx0:cx1], res.clean.flat_mask, res.clean.inpaint_mask
        )
        for ri, m in enumerate(page_metas[i]["regions"]):
            x0, y0, x1, y1 = m["work_rect_px"]
            pad = 14
            x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
            x1, y1 = min(raw.shape[1], x1 + pad), min(raw.shape[0], y1 + pad)
            img = report.stacked(
                [
                    ("ORIGINAL (rendered)", before[y0:y1, x0:x1]),
                    ("RESULT (rendered, labels redrawn)", after[y0:y1, x0:x1]),
                    ("RESULT image layers only (original + patch, no vector)", res.cleaned[y0:y1, x0:x1]),
                    ("MASK red=flat/gradient fill, blue=inpaint", overlay_full[y0:y1, x0:x1]),
                ],
                scale=2,
            )
            path = bs.save(img, pdir / f"{tag}_{safe_name(m['name'], ri)}.png")
            m["compare_png"] = str(path)
        page_metas[i]["compare_card_png"] = str(pdir / f"{tag}_card.png")
        page_metas[i].setdefault("timing", {})["verify_s"] = round(time.monotonic() - t_page, 3)
    return box_checks


def _finish_erase(project, pages, page_metas, box_checks, final_dir, run_dir, pdf_name, sha_before,
                  progress, cancel) -> EraseResult:
    src_path = project.source_pdf
    n = len(pages)
    sha_after = sha256_file(src_path)
    mdir = run_dir / "meta"
    mdir.mkdir()
    for meta in page_metas:
        (mdir / f"page-{meta['source_page']:03d}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    run = {
        "command": "erase",
        "project": str(project.root),
        "pages": pages,
        "source_pdf": str(src_path),
        "source_sha256_before": sha_before,
        "source_sha256_after": sha_after,
        "source_unchanged": sha_before == sha_after,
        "output_pdf": str(final_dir / pdf_name),
        "page_boxes": box_checks,
        "meta_files": [str(mdir / f"page-{p:03d}.json") for p in pages],
    }
    write_json(run_dir / "run.json", run)
    (run_dir / "source.sha256").write_text(
        f"before {sha_before}  {src_path.name}\nafter  {sha_after}  {src_path.name}\n", encoding="utf-8"
    )
    warnings = {m["source_page"]: list(m["warnings"]) for m in page_metas if m["warnings"]}
    if sha_before != sha_after:
        _discard(run_dir, final_dir)  # 시험 실행(작업 폴더 = 결과 폴더)은 그대로 둔다
        return EraseResult(False, final_dir, pages, warnings, error="원본 PDF 해시가 바뀌었습니다")
    if cancel:
        cancel.check()  # 마지막 확인: 취소했으면 예전 cleared/를 바꾸지 않는다
    _commit(run_dir, final_dir)
    progress(_base.ProgressEvent("done", n, n, "지우기 완료"))
    return EraseResult(True, final_dir, pages, warnings)


# ---------------------------------------------------------------- 번역 엑셀
def export_excel(project_dir: Path | str, out: Path | str | None = None, pages: str | None = None,
                 force: bool = False) -> Path:
    """번역 검수 엑셀을 만든다. 이미 있으면 검수 내용을 지키려고 FileExistsError.
    force로 다시 만들 때도 이전 엑셀에서 사람이 고친 번역·메모·글자 크기는 옮겨 담는다."""
    import pymupdf

    from app.excel_io import export_translation, read_human_edits

    project = load_project(Path(project_dir))
    out = Path(out) if out else project.root / "번역_검수.xlsx"
    if out.exists() and not force:
        raise FileExistsError(str(out))
    with pymupdf.open(project.source_pdf) as d:
        page_list = parse_page_spec(pages, d.page_count) if pages else _included(project.root, d.page_count)
    keep = read_human_edits(out) if out.exists() else {}
    return export_translation(project, out, page_list, keep=keep)


# ---------------------------------------------------------------- 8단계: 한글 넣기
def _reuse_dir(final_dir: Path, cleared_dir: Path) -> Path | None:
    """예전 translated/가 같은 지운 결과로 만든 것이면 그 폴더 (바뀐 카드만 다시 넣는다, F19), 아니면 None."""
    try:
        old = json.loads((final_dir / "report.json").read_text(encoding="utf-8"))
        same = Path(old["erase_run"]).resolve() == Path(cleared_dir).resolve()
    except Exception:  # noqa: BLE001 - 없음·깨짐: 전부 새로 넣는다
        return None
    return final_dir if same else None


def compose(project_dir: Path | str, *, excel: Path | str | None = None, cleared: Path | str | None = None,
            pages: str | None = None, accept_issues: bool = False, test: bool = False,
            out_root: Path | str = "test_runs", progress: _base.ProgressFn | None = None,
            cancel: _base.CancelToken | None = None) -> ComposeResult:
    """지운 카드(cleared/) 위에 한글을 넣어 translated/에 쓴다. 지우기는 다시 하지 않는다.

    엑셀에 확인 항목이 있으면 state="needs_confirmation"으로 돌아온다. 화면은 issues를 보여 주고
    사용자가 계속을 고르면 accept_issues=True로 다시 부른다.
    """
    from app.excel_io import import_translation

    progress = progress or _base._noop
    project = load_project(Path(project_dir))
    cleared_dir = Path(cleared) if cleared else project.root / "cleared"
    if not cleared_dir.exists():
        return ComposeResult("blocked", blocking=[f"지운 결과가 없습니다: {cleared_dir} (먼저 7단계 지우기)"])
    cards, source, rows, issues = None, "samples.json", 0, []
    if excel:
        imp = import_translation(project, Path(excel))
        rows, issues = imp.rows, list(imp.issues)
        if imp.blocking:
            return ComposeResult("blocked", blocking=list(imp.blocking), issues=issues, rows=rows)
        if issues and not accept_issues:
            return ComposeResult("needs_confirmation", issues=issues, rows=rows)
        cards, source = imp.cards, str(Path(excel).resolve())

    res = _compose_into_final(project, cleared_dir, cards, source, progress, cancel, pages=pages, test=test,
                              out_root=out_root, issues=issues, rows=rows)
    if res.state == "done":
        progress(_base.ProgressEvent("done", 1, 1, "한글 넣기 완료"))
    return res


def _doubled_numbers(rep: dict) -> int | None:
    """새로 넣은 쪽에서 아이콘 그림의 숫자와 겹쳐 뺀 글자 숫자의 수 (예전 결과를 그대로 쓴 쪽은 세지 않는다). 없으면 None."""
    n = sum(int((r or {}).get("doubled_numbers") or 0) for pr in rep.get("pages_detail") or [] if not pr.get("reused")
            for r in (pr.get("regions") or {}).values())
    return n or None


@eventlog.traced("file", lambda project, *a, test=False, **k: {
    "step": "compose", **eventlog.where(project.root), "test": test})
def _compose_into_final(project, cleared_dir: Path, cards: dict | None, source: str, progress, cancel, *,
                        pages: str | None = None, test: bool = False, out_root: Path | str = "test_runs",
                        issues: list[str] | None = None, rows: int = 0) -> ComposeResult:
    """한글 넣기를 작업 폴더에 하고 translated/로 바꿔 넣는다 (compose와 엑셀 없이 하는 한글 넣기가 함께 씀).
    시험(test)이면 test_runs/에 쓰고 배열 이미지는 다시 합치지 않는다. 쪽 지정·시험이 아니면 바뀌지 않은 쪽은 예전
    결과를 그대로 쓴다. 원본·지운 PDF 해시가 바뀌면 작업 폴더를 지우고 "failed"."""
    from app.typeset_compose import run_compose

    progress = progress or _base._noop
    issues = list(issues or [])
    final_dir, run_dir = _output_dirs(project.root, "translated", "compose", test, Path(out_root))
    out_name = "composed.pdf" if test else "translated.pdf"
    reuse = None if (test or pages) else _reuse_dir(final_dir, cleared_dir)  # 시험·쪽 지정은 늘 전부 새로
    try:
        run_dir, code = run_compose(project.root, cleared_dir, pages, run_dir, cards=cards,
                                    translation_source=source, out_name=out_name,
                                    progress=progress, cancel=cancel, reuse_dir=reuse)
        rep = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
        summary = rep["status_summary"]
        eventlog.add(doubled_numbers=_doubled_numbers(rep))
        if code:
            _discard(run_dir, final_dir)
            return ComposeResult("failed", final_dir, issues=issues, status_summary=summary, rows=rows,
                                 error="원본 또는 지운 PDF 해시가 바뀌었습니다")
        if cancel:
            cancel.check()  # 마지막 확인: 취소했으면 예전 translated/를 바꾸지 않는다
    except BaseException:
        _discard(run_dir, final_dir)
        raise
    _commit(run_dir, final_dir)
    res = ComposeResult("done", final_dir, issues=issues, status_summary=summary, rows=rows,
                        reused_pages=rep.get("reused_pages", []), composed_pages=rep.get("composed_pages", []))
    if not test:
        _translate_erase._attach_sheet_images(project.root, final_dir, res, progress)
    return res


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
__all__ = [
    "EraseResult",
    "ComposeResult",
    "ResultLockedError",
    "cleanup_work_dirs",
    "erase",
    "export_excel",
    "compose",
]

"""한글 카드를 A4에 모아 인쇄용 PDF로 (결과 보기 다음 단계). 배치는 app.print_sheet."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from app import applog, eventlog
from app.service import _base, _erase_compose, _translate_erase

PRINT_DIR = "print"  # 그룹 폴더 안


@dataclass
class PrintResult:
    pdf: Path | None  # 모을 카드가 없으면 None
    cards: int = 0
    sheets: int = 0
    skipped: int = 0  # 배열 시트의 카드라 뺀 수
    shrunk: int = 0  # 90% 자리보다 커서 줄인 수
    sizes: int = 1  # 크기가 다른 카드 묶음 수
    size_unknown: bool = False  # 실제 크기를 모르는 카드가 있다
    edited_unused: list[str] = field(default_factory=list)  # 고친 PDF를 쓰지 못해 한글 넣기 결과를 쓴 파일 이름


def array_pages(file_dir: Path | str) -> set[int] | None:
    """한 장에 카드가 여러 장인 시트에서 자른 쪽 번호 (원래 배열 이미지가 따로 나온다). None이면 모든 쪽."""
    from app import workspace

    owner, _members = _translate_erase.sheet_family(file_dir)
    if owner is None:  # 이미지로 넣지 않았거나, 쪽을 옮긴 뒤 원래 파일을 지웠다 (옮길 때 적어 둔 것을 본다)
        kept = workspace.file_settings(file_dir).get("array_pages")
        return None if kept == "all" else set(kept or [])
    fi = workspace.file_settings(owner).get("from_images") or {}
    if not fi.get("sheets"):  # 예전에 넣은 파일: 배열은 파일마다 하나
        return None if int(fi.get("cols") or 1) * int(fi.get("rows") or 1) > 1 else set()
    out, page = set(), 0
    for s in fi["sheets"]:
        n = len(s["boxes"])
        if n > 1:
            out.update(range(page + 1, page + n + 1))
        page += n
    return out


def keep_array_pages(file_dir: Path | str, target: Path | str) -> None:
    """쪽을 다른 그룹으로 옮길 때 배열 시트의 쪽을 옮긴 파일에도 적어 둔다 (원래 파일을 지워도 A4에 모을 때 빼게)."""
    from app import workspace

    s, array = workspace.file_settings(target), array_pages(file_dir)
    if not s.get("from_images") and (array is None or array):
        workspace.write_file_settings(Path(target), {**s, "array_pages": "all" if array is None else sorted(array)})


def _result_pdf(file_dir: Path, pages: int) -> tuple[Path, bool]:
    """(모을 한글 카드 PDF, 고친 PDF를 쓰지 못했나). 한글 넣기 뒤에 넣은 고친 PDF가 있으면 그것을 쓰고, 그것을 열 수 없거나
    쪽 수가 다르면 한글 넣기 결과를 쓴다."""
    import pymupdf

    pdf = file_dir / "translated" / "translated.pdf"
    edited = file_dir / _translate_erase.EDITED_DIR / _translate_erase.EDITED_PDF
    if edited.exists() and edited.stat().st_mtime >= pdf.stat().st_mtime:
        try:
            with pymupdf.open(edited) as d:
                if d.page_count == pages:
                    return edited, False
        except (RuntimeError, ValueError, OSError):  # 깨진 PDF (pymupdf의 오류는 RuntimeError)
            applog.log.warning("고친 PDF를 열지 못함: %s", edited, exc_info=True)
        return pdf, True
    return pdf, False


def printable_cards(file_dir: Path | str) -> tuple[list[tuple[Path, int]], int, bool]:
    """(A4에 모을 카드 [(PDF, 0부터 센 쪽 차례)], 배열 시트라 뺀 카드 수, 고친 PDF를 쓰지 못했나).
    한글을 넣지 않은 파일은 ([], 0, False)."""
    from app import workspace

    fd = Path(file_dir)
    t = fd / "translated"
    if not ((t / "translated.pdf").exists() and (t / "report.json").exists()):
        return [], 0, False
    pages = json.loads((t / "report.json").read_text(encoding="utf-8"))["pages"]
    excluded = set(workspace.file_settings(fd).get("exclude_pages", []))  # 한글을 넣은 뒤에 뺀 쪽
    array, (pdf, unused) = array_pages(fd), _result_pdf(fd, len(pages))
    cards, skipped = [], 0
    for i, p in enumerate(pages):
        if p in excluded:
            continue
        if array is None or p in array:
            skipped += 1
        else:
            cards.append((pdf, i))
    return cards, skipped, unused


@eventlog.traced("file", lambda files, **k: {"step": "print", **(eventlog.where(files[0]) if files else {})})
def print_a4(files: list, *, crosshair: bool | None = None, progress: _base.ProgressFn | None = None,
             cancel: _base.CancelToken | None = None) -> PrintResult:
    """한 그룹의 파일들(files: 파일 폴더)의 한글 카드를 A4에 모아 <그룹>/print/<이름>_A4.pdf로. 파일이 하나면 파일 이름,
    여럿이면 그룹 이름. crosshair: 십자선 (None이면 설정대로). 모을 카드가 없으면 pdf가 None, 예전 PDF가 열려 있으면
    ResultLockedError (예전 PDF는 그대로)."""
    from app import print_sheet, settings

    dirs = [Path(f) for f in files]
    cards, skipped, unknown, edited_unused = [], 0, False, []
    for fd in dirs:
        got, n, unused = printable_cards(fd)
        cards += got
        if unused and got:
            edited_unused.append(fd.name)
        skipped += n
        unknown = unknown or bool(got and _translate_erase.dpi_unknown(fd))
    if not cards:
        return PrintResult(None, skipped=skipped)
    group = dirs[0].parent.parent
    out = group / PRINT_DIR / f"{dirs[0].name if len(dirs) == 1 else group.name + '_전체'}_A4.pdf"
    if crosshair is None:
        crosshair = bool(settings.load().print_crosshair)
    try:
        r = print_sheet.make_pdf(cards, out, crosshair, progress, cancel)
    except PermissionError as e:
        raise _erase_compose.ResultLockedError(
            f"{out.name} 파일이 {_erase_compose.ResultLockedError.MARK} 새로 쓰지 못했습니다 ({e}). "
            "그 PDF를 연 프로그램을 닫고 다시 하세요. 예전 파일은 그대로입니다.") from e
    eventlog.add(cards=r.cards, sheets=r.sheets, skipped=skipped, crosshair=crosshair)
    return PrintResult(r.pdf, r.cards, r.sheets, skipped, r.shrunk, r.sizes, unknown, edited_unused)


def save_print_crosshair(on: bool) -> Path:
    """설정 ‘A4에 모을 때 십자선 넣기’."""
    from app import settings

    s = settings.load()
    s.print_crosshair = bool(on)
    return settings.save(s)


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
__all__ = [
    "PrintResult",
    "array_pages",
    "keep_array_pages",
    "printable_cards",
    "print_a4",
    "save_print_crosshair",
]

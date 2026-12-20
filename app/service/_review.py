"""결과 쪽·카드별 지우기 방식·카드 고치기와 ⑤ 번역 검수 표."""

from __future__ import annotations

import json
from pathlib import Path

from app import eventlog
from app import formats
from app.project import load_project
from app.service import _base
from app.service import _erase_compose
from app.service import _extract
from app.service import _overview
from app.service import _translate_erase


# ---------------------------------------------------------------- 화면용: 결과 보기·테스트 실행 (3차)
def result_pages(run_dir: Path | str) -> list[dict]:
    """한글 넣기 결과 폴더(translated/ 또는 시험 폴더)의 쪽마다: {"page", "card_png", "status": [..],
    "regions": [{"name", "status", "png", "errors", "overflow"(넣지 못한 글자)}]}.
    상태(넘침·글자 축소·아이콘 오류 등)가 있는 칸을 표시하는 데 쓴다."""
    from app.typeset_compose import safe_name

    d = Path(run_dir)
    rep_f = d / "report.json"
    if not rep_f.exists():
        return []
    rep = json.loads(rep_f.read_text(encoding="utf-8"))
    out = []
    for pd in rep.get("pages_detail", []):
        pno = int(pd["page"])
        regions, page_status = [], set()
        for idx, (name, rec) in enumerate(pd.get("regions", {}).items()):
            st = list(rec.get("status") or [])
            for r in rec.get("results") or []:  # 태그 라벨마다
                st += [s for s in r.get("status") or [] if s not in st]
            page_status.update(st)
            png = d / "compare" / f"p{pno:03d}_{safe_name(name, idx)}.png"
            regions.append({"name": name, "status": st, "png": png if png.exists() else None,
                            "errors": rec.get("errors") or [],
                            "overflow": " ".join((rec.get("overflow_text") or "").split())})  # 넣지 못한 글자
        card = d / "compare" / f"p{pno:03d}_card.png"
        out.append({"page": pno, "card_png": card if card.exists() else None, "status": sorted(page_status),
                    "regions": regions})
    return out


def card_erase_info(file_dir: Path | str, page: int) -> dict:
    """카드 한 장의 영역별 지우기: {영역: {"mode": 이 카드에 정한 방식, "default": 영역 설정, "used": 실제로 쓴 방식,
    "needs_choice": 그림 배경이라 확인이 필요한가, "text_mask": 글자 모양만 지우는 영역인가}}."""
    from app.workspace import file_settings

    fd = Path(file_dir)
    meta_f = fd / "cleared" / "meta" / f"page-{int(page):03d}.json"
    meta = json.loads(meta_f.read_text(encoding="utf-8")) if meta_f.exists() else {"regions": []}
    over = file_settings(fd).get("erase_modes", {}).get(str(int(page)), {})
    proj = load_project(fd)
    out = {}
    for reg in proj.template.regions_for(int(page)):
        m = next((r for r in meta["regions"] if r["name"] == reg.name), None)
        tm = ((m or {}).get("erase") or {}).get("text_mask")
        out[reg.name] = {"mode": over.get(reg.name), "default": (reg.erase or {}).get("mode") or "auto",
                         "used": (tm or {}).get("used"), "needs_choice": bool((tm or {}).get("needs_choice")),
                         "text_mask": tm is not None, "kind": reg.kind}
    return out


def set_card_erase_mode(file_dir: Path | str, page: int, region: str, mode: str | None) -> None:
    """이 카드의 이 영역만 다른 방식으로 지운다 (None·빈 값이면 영역 설정을 따름). 반영은 redo_file로."""
    from app import workspace

    fd = Path(file_dir)
    if mode and mode not in dict(_overview.ERASE_MODES):
        raise ValueError(f"모르는 지우기 방식: {mode}")
    data = workspace.file_settings(fd)
    modes = data.setdefault("erase_modes", {})
    card = modes.setdefault(str(int(page)), {})
    if mode:
        card[region] = mode
    else:
        card.pop(region, None)
    if not card:
        modes.pop(str(int(page)), None)
    if not modes:
        data.pop("erase_modes", None)
    workspace.write_file_settings(fd, data)


def card_text_offset(file_dir: Path | str, page: int, region: str) -> tuple[float, float]:
    """결과 보기에서 옮긴 이 카드·이 영역의 글 위치 (dx, dy) pt (오른쪽·아래가 +). 옮기지 않았으면 (0.0, 0.0)."""
    from app.typeset_compose import text_offsets_for_page

    return text_offsets_for_page(Path(file_dir), int(page)).get(region, (0.0, 0.0))


def card_text_offsets(file_dir: Path | str, page: int) -> dict:
    """이 카드에서 옮긴 영역 모두 {영역: (dx, dy)} pt."""
    from app.typeset_compose import text_offsets_for_page

    return text_offsets_for_page(Path(file_dir), int(page))


def set_card_text_offset(file_dir: Path | str, page: int, region: str, dx: float, dy: float) -> None:
    """이 카드의 이 영역 글을 원래 자리에서 (dx, dy) pt만큼 옮겨 넣는다 (둘 다 0이면 옮긴 것을 지움).
    file.json에 적는다. 한글 넣기 재료(compose_sig)에 들어가므로 recompose_file이 이 쪽만 다시 넣는다."""
    from app import workspace
    from app.typeset_compose import TEXT_OFFSETS_KEY

    dx, dy = float(dx), float(dy)
    if not all(abs(v) < 1e4 for v in (dx, dy)):  # NaN·터무니없는 값
        raise ValueError(f"옮길 거리가 이상합니다: {dx}, {dy}")
    fd = Path(file_dir)
    data = workspace.file_settings(fd)
    offs = data.setdefault(TEXT_OFFSETS_KEY, {})
    card = offs.setdefault(str(int(page)), {})
    if abs(dx) > 1e-6 or abs(dy) > 1e-6:
        card[region] = [round(dx, 3), round(dy, 3)]
    else:
        card.pop(region, None)
    if not card:
        offs.pop(str(int(page)), None)
    if not offs:
        data.pop(TEXT_OFFSETS_KEY, None)
    workspace.write_file_settings(fd, data)


def card_edit_info(file_dir: Path | str, page: int, region: str) -> dict:
    """결과 보기에서 고칠 칸의 지금 값: {"ko": 쓰는 번역(글, 태그 칸은 줄마다), "base": 엑셀·초벌 번역 그대로,
    "edited": 결과 보기에서 고쳤나, "font": 이 카드만 고른 글꼴(없으면 ''), "region_font": 영역 글꼴, "kind",
    "size": 이 카드만 정한 글자 크기 배율(없으면 None), "region_size": 영역 배율, "align": 이 카드만 정한 정렬(없으면 ''),
    "region_align": 영역 정렬(글꼴 창, 없으면 ''), "paragraph_mode": 문단마다 글꼴 영역인가,
    "paragraph_fonts": {문단 번호: 이 카드에서 고른 글꼴}}."""
    from app import card_edits, font_plan

    fd = Path(file_dir)
    font_plan._raw_cache.clear()  # 엑셀·고친 것이 바뀌었을 수 있다
    base_cards = _translation_cards(fd)
    entry = (base_cards.get(int(page)) or {}).get(region) or {}
    base = entry.get("ko") if isinstance(entry, dict) else None
    e = card_edits.edit_for(card_edits.load(fd), page, region, base)
    data = font_plan.load(fd)
    pg = str(int(page))
    region_font = (data.get("regions") or {}).get(region) or ""
    card_font = ((data.get("cards") or {}).get(pg) or {}).get(region) or ""
    reg = next((r for r in load_project(fd).template.regions_for(int(page)) if r.name == region), None)
    card_size = ((data.get("card_sizes") or {}).get(pg) or {}).get(region)
    card_align = ((data.get("card_aligns") or {}).get(pg) or {}).get(region) or ""
    paras = ((data.get("sentences") or {}).get(pg) or {}).get(region) or {}
    # 카드별 영역 설정이 있으면 그것 (원문 확인·카드 보기와 같은 규칙)
    fm = ((getattr(reg, "style", None) or {}).get("font_mode") if reg is not None else None) \
        or font_plan.region_font_modes(fd).get(region)
    mode = fm == "sentence" and (reg is None or reg.kind == "text")
    from app.extract import keep_state, load_extracted

    from app.extract import breaks_for_text

    ext = (load_extracted(fd).get(int(page)) or {}).get(region) or {}
    keep_mode, keep_lines = keep_state(ext)
    ko_now = card_edits.norm(e["ko"] if e else base)
    # 번역문 문단 나눔 (한글 넣기와 같은 차례): 결과 보기에서 정한 것 → 원문 쪽 나눔을 맞춘 것 → None(기본 규칙)
    ko_breaks = e.get("paragraph_breaks") if e and isinstance(e.get("paragraph_breaks"), list) else None
    if ko_breaks is None and mode:
        ko_breaks = breaks_for_text(ext, ko_now)
    return {"ko": ko_now, "base": card_edits.norm(base), "edited": bool(e),
            # 문단마다 다른 글꼴 영역: 번역 칸의 [====] 자리 (빈 줄 뺀 줄 번호, None = 기본 규칙)
            "ko_paragraph_breaks": ko_breaks,
            "base_paragraph_breaks": breaks_for_text(ext, card_edits.norm(base)) if mode else None,
            # 칸 전체 원본 그대로 (지우기·한글 넣기 안 함). 아이콘 문단만 원본 그대로인데 맞출 수 없는 칸도 칸 전체
            "keep_original": keep_mode in ("whole", "broken"),
            # 아이콘 문단만 원본 그대로: 남긴 원문 줄 수 (그 문단은 번역·한글 넣기 안 함, 나머지 문단만 고친다)
            "keep_partial": len(keep_lines) if keep_mode == "partial" else 0,
            "can_keep": ext.get("source") is not None,
            "font": card_font, "region_font": region_font, "kind": reg.kind if reg else "text",
            "size": float(card_size) if card_size else None,
            "region_size": float((data.get("sizes") or {}).get(region) or 1.0),
            "align": card_align, "region_align": font_plan.align_choices(data).get(region, ""),
            "paragraph_mode": mode, "paragraph_fonts": {int(i): f for i, f in paras.items() if f}}


def split_paragraphs(text: str, file_dir: Path | str | None = None, page: int | None = None,
                     region: str | None = None, breaks: list[int] | None = None) -> list[str]:
    """글을 문단으로 (결과 보기·글꼴 창의 문단 목록용, 한글 넣기와 같은 규칙). breaks를 주면 그 나눔(결과 보기의
    [====])으로, 칸(file_dir·page·region)을 주면 ②에서 정한 문단 나눔을 이 글의 줄에 맞춰 쓴다 (맞출 수 없으면 기본 규칙)."""
    from app.typeset_layout import paragraphs

    if breaks is not None:
        return paragraphs(text or "", breaks)
    if file_dir is not None and page is not None and region:
        from app.extract import breaks_for_text, load_extracted

        try:
            breaks = breaks_for_text((load_extracted(Path(file_dir)).get(int(page)) or {}).get(region), text or "")
        except Exception:  # noqa: BLE001 - 못 읽으면 기본 규칙
            breaks = None
    return paragraphs(text or "", breaks)


# ---------------------------------------------------------------- ② 원문 확인: 문단 나눔 [====] (1.24 B4)
# ‘문단마다 다른 글꼴’ 영역의 문단은 사람이 정한다: 원문 편집 칸에 문단이 시작하는 줄 앞마다 [====] 줄을 보이고,
# 저장하면 그 자리를 칸의 paragraph_breaks(extract.PARAGRAPH_BREAKS: 빈 줄 뺀 줄 번호)로 적는다. 원문 글은 바꾸지 않는다
# (빈 줄을 넣지 않음). 나눔을 정한 적이 없는 칸은 기본 규칙(빈 줄·머리 줄·‘——이름’, 문장 끝으로는 나누지 않음)으로 보인다.
PARAGRAPH_MARK = "[====]"


def paragraph_starts(text: str | None, breaks: list[int] | None = None) -> list[int]:
    """글에서 문단이 시작하는 줄 번호 (빈 줄 뺀 번호, 0 빼고). breaks가 있으면 그것, 없으면 기본 규칙.
    줄 가운데에서 나뉘는 ‘——이름’은 줄 번호로 적을 수 없어 넣지 않는다."""
    from app.typeset_layout import paragraph_spans

    text = text or ""
    starts, pos = [], 0  # 빈 줄 아닌 줄의 시작 위치 (앞 공백 뺌)
    for ln in text.split("\n"):
        if ln.strip():
            starts.append(pos + len(ln) - len(ln.lstrip()))
        pos += len(ln) + 1
    pos_of = {s: k for k, s in enumerate(starts)}
    return sorted({pos_of[a] for a, _b in paragraph_spans(text, breaks)[1:] if a in pos_of and pos_of[a] > 0})


def mark_paragraphs(text: str | None, breaks: list[int] | None = None) -> str:
    """원문 편집 칸에 보일 글: 문단이 시작하는 줄 앞에 [====] 줄을 넣는다 (빈 줄은 그대로).
    breaks: 칸에 저장된 나눔 (이 글의 줄 번호, 없으면 기본 규칙)."""
    if not text:
        return text or ""
    want = set(paragraph_starts(text, breaks))
    out, k = [], 0
    for ln in text.split("\n"):
        if ln.strip():
            if k in want:
                out.append(PARAGRAPH_MARK)
            k += 1
        out.append(ln)
    return "\n".join(out)


def unmark_paragraphs(text: str) -> tuple[str, list[int]]:
    """편집 칸 글(mark_paragraphs 형식)을 (저장할 원문, 문단 나눔)으로. [====] 줄만 빼고 원문은 그대로 (빈 줄도 그대로).
    문단 나눔 = [====] 다음 첫 글 줄의 번호 (빈 줄 뺀 번호, 첫 줄 앞의 [====]는 뜻이 없어 버린다)."""
    lines, breaks, pending = [], set(), False
    k = 0
    for ln in (text or "").split("\n"):
        if ln.strip() == PARAGRAPH_MARK:
            pending = True
            continue
        lines.append(ln)
        if ln.strip():
            if pending and k > 0:
                breaks.add(k)
            pending = False
            k += 1
    return "\n".join(lines), sorted(breaks)


_TRANSLATION_CARDS: dict = {}
_NOT_FOR_CARDS = ("card_edits", "review_checked", "erase_modes", "text_offsets")  # 번역 읽기와 상관없는 file.json 키


def _file_json_sig(fd: Path) -> str:
    """file.json 중 번역 읽기에 쓰는 부분(뺀 쪽 등)의 지문. 검수 표시·고친 번역만 바뀌면 그대로 (엑셀을 다시 읽지 않게)."""
    import hashlib

    try:
        data = json.loads((Path(fd) / "file.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    data = {k: v for k, v in data.items() if k not in _NOT_FOR_CARDS} if isinstance(data, dict) else data
    return hashlib.sha1(json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _regions_sig(fd: Path) -> tuple:
    """파일·그룹의 영역 템플릿(regions.json)·자동 정렬(align.json) 시각 (영역이 바뀌면 칸 목록이 바뀐다)."""
    out = []
    for p in (Path(fd) / "regions.json", Path(fd).parent.parent / "regions.json", Path(fd) / "align.json"):
        try:
            out.append(p.stat().st_mtime)
        except OSError:
            out.append(0.0)
    return tuple(out)


def _translation_cards(fd: Path) -> dict:
    """한글 넣기가 쓰는 번역 (고친 것을 덮기 전): 검수 엑셀이 있으면 그것, 없으면 초벌 번역.
    엑셀·번역 캐시·추출·file.json이 바뀌지 않았으면 다시 읽지 않는다 (게임 검수 엑셀은 그림이 있어 느리다)."""
    from app import workspace
    from app.translate import cache_path

    fd = Path(fd)
    xlsx = _translate_erase.review_xlsx_for(fd)

    def mt(p) -> float:
        try:
            return Path(p).stat().st_mtime
        except OSError:
            return 0.0

    info = workspace.project_of(fd)
    stamp = (str(xlsx), mt(xlsx) if xlsx else 0.0, mt(cache_path(info.dir)) if info else 0.0, _file_json_sig(fd),
             _regions_sig(fd), max([mt(p) for p in (fd / "extract").glob("**/page-*.json")] + [0.0]))
    hit = _TRANSLATION_CARDS.get(str(fd))
    if hit and hit[0] == stamp:
        return hit[1]
    value = _translation_cards_read(fd, xlsx)
    _TRANSLATION_CARDS[str(fd)] = (stamp, value)
    return value


def _translation_cards_read(fd: Path, xlsx) -> dict:
    if xlsx:
        from app.excel_io import import_translation

        imp = import_translation(load_project(fd), xlsx)
        if not imp.blocking:
            return {int(k): v for k, v in (imp.cards or {}).items()}
    return {int(k): v for k, v in _translate_erase.cards_from_translation(fd).items()}


def save_card_edit(file_dir: Path | str, page: int, region: str, *, text: str | None = None,
                   font: str | None = None, set_font: bool = False, size: float | None = None,
                   set_size: bool = False, align: str | None = None, set_align: bool = False,
                   paragraph_fonts: dict | None = None, paragraph_breaks: list[int] | None = None) -> None:
    """결과 보기에서 고친 것을 저장한다 (반영은 recompose_file·redo_file로).
    text: 고친 번역 (None이면 그대로, 엑셀·초벌 번역과 같으면 고친 것을 지움). 태그 칸은 줄마다 태그 하나.
    paragraph_breaks: 문단마다 다른 글꼴 영역에서 번역 칸의 [====]로 정한 번역문 문단 나눔 (빈 줄 뺀 줄 번호).
    card_edits에 번역과 함께 두어 한글 넣기가 이 카드에 그대로 쓴다. 번역 줄 수가 원문과 같으면(아이콘 문단만 원본
    그대로인 칸이 아닐 때) 원문 칸의 paragraph_breaks도 같게 고친다 (② 원문 확인의 [====]가 같게 보이도록).
    set_font=True면 font(None·''이면 영역 글꼴을 따름)를 이 카드의 이 영역 글꼴로.
    set_size·set_align: 이 카드만의 글자 크기 배율·정렬 (None·''이면 글꼴 창의 영역 설정).
    paragraph_fonts: {문단 번호: 글꼴 | None} — 이 카드의 문단마다 글꼴 (주면 그것으로 바꾼다)."""
    from app import card_edits, font_plan

    fd = Path(file_dir)
    if text is None and paragraph_breaks is not None:  # 번역은 그대로, 문단 나눔만 바꿈
        entry = (_translation_cards(fd).get(int(page)) or {}).get(region) or {}
        base0 = entry.get("ko") if isinstance(entry, dict) else None
        e0 = card_edits.edit_for(card_edits.load(fd), page, region, base0)
        text = card_edits.norm(e0["ko"] if e0 else base0)
    if text is not None:
        if PARAGRAPH_MARK in text:  # [====] 줄은 번역 글이 아니다 (화면이 빼지 못했을 때도 새지 않게)
            text, br = unmark_paragraphs(text)
            paragraph_breaks = br if paragraph_breaks is None else paragraph_breaks
        entry = (_translation_cards(fd).get(int(page)) or {}).get(region) or {}
        base = entry.get("ko") if isinstance(entry, dict) else None
        ko = [t.strip() for t in text.splitlines() if t.strip()] if isinstance(base, list) else text.strip()
        _log_ko_edit("result", fd, page, region, lambda: _review_row(fd, page, region), ko)
        card_edits.set_text(fd, page, region, ko, base,
                            paragraph_breaks if isinstance(ko, str) else None)
        if paragraph_breaks is not None and isinstance(ko, str):
            _sync_source_breaks(fd, page, region, ko, paragraph_breaks)
        from app import review_marks

        review_marks.mark(fd, page, region, ko)  # 결과 보기에서 고쳐 저장한 칸 = 사람이 본 칸
        _clear_review_caches()
    if set_font:
        font_plan.set_card_font(fd, page, region, font or None)
    if set_size or set_align or paragraph_fonts is not None:
        font_plan.set_card_style(fd, page, region, size=size, align=align, set_size=set_size,
                                 set_align=set_align, paragraphs=paragraph_fonts)
    font_plan._raw_cache.clear()


def _log_ko_edit(via: str, fd: Path, page: int, region: str, row_of, new=None, **more) -> None:
    """이벤트 로그: 사람이 저장·확인한 번역(new, None이면 그대로 확인)을 저장하기 직전의 검수 줄(row_of())·모델이 낸 번역(초벌)과 견준 것 (글은 빼고 개수만).
    via: review(번역 검수) | result(결과 보기)."""
    def fields() -> dict:
        from app.card_edits import norm
        from app.excel_io import _project_translation
        from app.translate import lookup

        row = row_of()
        source = row["source"].split("\n") if row["kind"] == "tag_pills" else row["source"]  # 번역 캐시에서 찾을 모양
        cache, _terms = _project_translation(fd)
        hit = lookup(cache, source) if cache else None
        one = (cache.get(source[0] if isinstance(source, list) else source) or {}) if hit else {}
        a = norm(row["ko"])
        b = a if new is None else norm(new)
        return {"what": "translation", "via": via, **eventlog.where(fd), "page": int(page), "region": region,
                "changed": a != b, "chars": len(a), "chars_changed": eventlog.chars_changed(a, b),
                "first": not (row["checked"] or row["checked_stale"] or row["edited"]),  # 사람이 이 칸을 처음 저장·확인함
                "flagged": row["level"] != "ok", "level": row["level"],  # 꼭 고칠·확인해 볼 칸이었다
                "made_by": one.get("by"), "retried": one.get("retried"),
                "draft_changed": eventlog.chars_changed(norm(hit["ko"]), b) if hit else None, **more}
    eventlog.emit_from("edit.saved", fields)


def _sync_source_breaks(fd: Path, page: int, region: str, ko: str, breaks: list[int]) -> None:
    """결과 보기에서 정한 번역문 문단 나눔을 원문 칸에도 (② 원문 확인이 같은 [====]를 보이게). 번역과 원문의 줄 수
    (빈 줄 뺌)가 같고, 아이콘 문단만 원본 그대로인 칸이 아닐 때만 (줄을 맞출 수 없으면 원문 쪽은 그대로)."""
    from app import workspace
    from app.extract import PARAGRAPH_BREAKS, keep_state, page_file
    from app.typeset_layout import nonblank_count

    for f in (page_file(fd / "extract", page), fd / "extract" / f"page-{int(page):03d}.json"):
        if not f.exists():
            continue
        rec = formats.read_page(f)
        cell = (rec.get("regions") or {}).get(region)
        src = (cell or {}).get("source")
        if not isinstance(src, str) or keep_state(cell)[0] or nonblank_count(src) != nonblank_count(ko):
            continue
        new = sorted({int(i) for i in breaks})
        if cell.get(PARAGRAPH_BREAKS) == new:
            continue
        cell[PARAGRAPH_BREAKS] = new
        formats.write_page(f, rec)


# ‘원본 | 미리 보기’ 배율: 한글 넣기가 저장하는 영역 비교 그림(typeset_compose, 600dpi)과 같게.
# 더 작게 그리면 결과 보기는 그림을 키우지 않으므로 미리 보기만 작게 보인다.
COMPARE_ZOOM = 600 / 72


def card_preview(file_dir: Path | str, page: int, region: str, text: str | None, font: str | None,
                 size: float | None = None, align: str | None = None,
                 paragraph_fonts: dict | None = None, offset: tuple[float, float] | None = None,
                 paragraph_breaks: list[int] | None = None, compare: bool = False) -> bytes | None:
    """결과 보기에서 저장 전에 그 칸을 한글 넣기와 똑같이 그려 본 PNG (지금 지운 카드 위). 못 그리면 None.
    compare: 원본 칸을 같은 배율로 왼쪽에 붙인 ‘원본 | 미리 보기’ 그림 (결과 보기의 평소 비교 그림처럼).
    offset: 화면에서 옮기는 중인 글 위치 (dx, dy) pt (None이면 저장된 위치).
    화면에서 고른 그대로 그린다: font·size가 None이면 영역 글꼴·영역 크기, align ''이면 영역 정렬
    (None이면 저장된 정렬), paragraph_fonts: 이 카드의 문단마다 글꼴 (None이면 저장된 것)."""
    from app import font_plan

    fd = Path(file_dir)
    data = font_plan.load(fd)
    f = font or (data.get("regions") or {}).get(region)  # 없으면 영역 글꼴 (화면이 ‘영역 글꼴대로’를 고른 것)
    entry = (_translation_cards(fd).get(int(page)) or {}).get(region) or {}
    if isinstance(text, str) and PARAGRAPH_MARK in text:  # [====] 줄은 그리지 않는다 (나눔으로만)
        text, br = unmark_paragraphs(text)
        paragraph_breaks = br if paragraph_breaks is None else paragraph_breaks
    ko = text
    if text is not None and isinstance(entry.get("ko"), list):
        ko = [t.strip() for t in text.splitlines() if t.strip()]
    scale = size if size else font_plan.size_scales(data).get(region, 1.0)  # 없으면 영역 크기
    if align:  # 이 카드만 고른 정렬
        al = align
    elif align == "":  # ‘영역 설정대로’: 글꼴 창의 영역 정렬
        al = font_plan.align_choices(data).get(region)
    else:  # 저장된 것 (카드별 위에 영역)
        al = font_plan.aligns_for_page(data, int(page)).get(region)
    slots = (data.get("sentence_slots") or {}).get(region)
    paras = paragraph_fonts if paragraph_fonts is not None else \
        {int(i): v for i, v in ((((data.get("sentences") or {}).get(str(int(page))) or {}).get(region)) or {}).items()}
    off = tuple(offset) if offset is not None else tuple(card_text_offset(fd, page, region))
    png = font_plan.preview_render(fd, page, region, f, scale, al or None, None, ko, slots=slots, para_fonts=paras,
                                   offset=off, para_breaks=paragraph_breaks, zoom=COMPARE_ZOOM if compare else None)
    if not (compare and png):
        return png
    orig = font_plan.original_png(fd, page, region, COMPARE_ZOOM)
    return _side_by_side_png(orig, png) if orig else png


# 비교 그림(원본 | 결과)의 구분선: 화면이 좌우 그림을 위아래로 다시 붙일 때 쓴다 (app.report와 같은 값)
from app.report import SEP as COMPARE_SEP, SEP_COLOR as COMPARE_SEP_COLOR  # noqa: E402


def _side_by_side_png(left: bytes, right: bytes) -> bytes:
    """PNG 둘을 ‘ORIGINAL | PREVIEW’로 나란히 (결과 보기의 원본 | 결과 비교 그림과 같은 모양)."""
    import io

    import numpy as np
    from PIL import Image

    from app import report

    a = np.asarray(Image.open(io.BytesIO(left)).convert("RGB"))
    b = np.asarray(Image.open(io.BytesIO(right)).convert("RGB"))
    buf = io.BytesIO()
    report.side_by_side(a, b, ("ORIGINAL", "PREVIEW (not saved)")).save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- 화면용: 번역 검수
REVIEW_STATUS = {  # 엔진 상태 -> (화면 문구, 등급)
    "빈 영역": ("번역 없음", "must"), "원문 글자 남음": ("일본어 남음", "must"), "아이콘 불일치": ("아이콘 불일치", "must"),
    "결론 못 냄": ("원문 결론 못 냄", "must"), "용어 불일치": ("용어 불일치", "look"), "확인 필요": ("원문 불확실", "look"),
    "조사 확인": ("조사 확인", "look"), "조사 보정": ("조사 보정", "ok"),  # 보정: 앱이 이미 고침 (알림일 뿐)
}


def _review_check(source, ko, terms: list[dict], ext: dict | None, icons: dict | None = None,
                  draft: dict | None = None) -> dict:
    """번역 글 검사 (모델을 부르지 않음): {"status": [화면 문구], "level", "missing_terms", "terms",
    "josa": 틀린 조사 ["금화을 → 금화를"], "josa_fixed": 번역할 때 앱이 고친 조사 (같은 모양)}.
    icons: 게임 아이콘 사전, draft: 초벌 번역 캐시 항목 (글이 그 번역 그대로일 때만 ‘조사 보정’을 보인다)."""
    from app.card_edits import norm
    from app.extract import verification_label
    from app.josa import describe
    from app.translate import STATUS_JOSA, STATUS_JOSA_FIXED, check, josa_errors, ko_term_used, terms_in

    src, text = norm(source), norm(ko)
    raw: list[str] = []
    missing: list[str] = []
    wrong: list[str] = []
    fixed: list[str] = []
    if not text:
        raw.append("빈 영역")
    else:
        st, missing = check(src, text, terms, icons)
        raw += st
        if STATUS_JOSA in st:
            wrong = describe(josa_errors(src, text, terms, icons))
        if draft and draft.get("josa_fixed") and norm(draft.get("ko")) == text:
            fixed = list(draft["josa_fixed"])
            raw.append(STATUS_JOSA_FIXED)
    if ext is not None and verification_label(ext) == "결론 못 냄":
        raw.append("결론 못 냄")
    elif ext is not None and ext.get("uncertain"):
        raw.append("확인 필요")
    labels = [REVIEW_STATUS[s][0] for s in raw if s in REVIEW_STATUS]
    levels = {REVIEW_STATUS[s][1] for s in raw if s in REVIEW_STATUS}
    level = "must" if "must" in levels else "look" if "look" in levels else "ok"
    term_list = [{"source": t["source"], "ko": t["ko"], "ok": bool(text) and ko_term_used(t["ko"], text)}
                 for t in terms_in(src, terms)]
    return {"status": labels, "level": level, "missing_terms": list(missing), "terms": term_list,
            "josa": wrong, "josa_fixed": fixed}


def _review_file_rows(fd: Path) -> list[dict]:
    """파일 하나의 검수 줄 (아래 review_rows의 줄 모양, same_source 빼고)."""
    import hashlib

    from app import card_edits, review_marks, workspace
    from app.excel_io import _project_icons, _project_translation, source_of
    from app.extract import keep_whole, load_extracted, verification_label
    from app.translate import lookup

    proj = load_project(fd)
    extracted = load_extracted(fd)
    cache, terms = _project_translation(fd)
    icon_dic = _project_icons(fd)
    base_cards = _translation_cards(fd)
    edits = card_edits.load(fd)
    marks = review_marks.load(fd)
    key = workspace.file_key(fd)
    group = workspace.group_names(fd.parent.parent)
    gname = json.loads((fd.parent.parent / "group.json").read_text(encoding="utf-8")).get("name") \
        if (fd.parent.parent / "group.json").exists() else fd.parent.parent.name
    erased = (fd / "cleared" / "cleared.pdf").exists()
    composed = (fd / "translated" / "translated.pdf").exists()
    rows = []
    for pno in workspace.included_pages(fd):
        for reg in proj.template.regions_for(pno):
            if reg.kind not in ("text", "tag_pills"):
                continue
            src, _unsure = source_of(proj, extracted, pno, reg.name)
            if src is None or not card_edits.norm(src):
                continue
            ext = (extracted.get(pno) or {}).get(reg.name)
            if ext and keep_whole(ext):  # 칸 전체 ‘원본 그대로’: 번역하지 않으므로 검수할 것도 없다
                continue
            hit = lookup(cache, src) if cache else None
            draft = card_edits.norm(hit["ko"]) if hit else ""
            entry = (base_cards.get(pno) or {}).get(reg.name)
            base = entry.get("ko") if isinstance(entry, dict) else None
            e = card_edits.edit_for(edits, pno, reg.name, base)
            raw_e = (edits.get(pno) or {}).get(reg.name)
            now = e["ko"] if e else base
            conflict = ({"app": card_edits.norm(raw_e.get("ko")), "now": card_edits.norm(base)}
                        if raw_e and not e and card_edits.norm(raw_e.get("ko")) != card_edits.norm(base) else None)

            chk = _review_check(src, now, terms, ext, icon_dic, hit)
            checked, checked_stale = review_marks.state(marks, pno, reg.name, now)
            rows.append({
                "id": f"{key}#p{pno}#{reg.name}", "file_dir": fd, "file_key": key, "group": gname,
                "group_names": sorted(group), "page": pno, "region": reg.name, "kind": reg.kind,
                "source": card_edits.norm(src), "source_check": verification_label(ext),
                "draft": draft, "base": card_edits.norm(base), "excel_changed": card_edits.norm(base) != draft,
                "ko": card_edits.norm(now), "edited": bool(e), "edit_conflict": conflict,
                **chk, "source_id": hashlib.sha1(card_edits.norm(src).encode("utf-8")).hexdigest()[:12],
                "checked": checked, "checked_stale": checked_stale, "erased": erased, "composed": composed,
            })
    return rows


def _review_counts(rows: list[dict]) -> dict:
    return {"total": len(rows), "checked": sum(1 for r in rows if r["checked"]),
            "edited": sum(1 for r in rows if r["edited"]),
            "must_left": sum(1 for r in rows if r["level"] == "must" and not r["checked"]),
            "look_left": sum(1 for r in rows if r["level"] == "look" and not r["checked"])}


def _excel_info(fds: list[Path], info) -> dict:
    path = next((p for p in (_translate_erase.review_xlsx_for(fd) for fd in fds) if p), None)
    if path is None and info is not None:
        g = info.game_dir / "번역_검수.xlsx"
        path = g if g.exists() else None
    is_open = bool(path) and (Path(path).parent / f"~${Path(path).name}").exists()
    return {"path": str(path) if path else None, "open": is_open}


def review_rows(project_dir: Path | str, files: list | None = None) -> dict:
    """번역 검수 화면의 칸 목록 (범위: files = 파일 폴더 목록, None이면 프로젝트 전체; 처리할 쪽의 글·태그 칸).
    {"rows": [{id, file_dir, file_key, group, page, region, kind, source, source_check, draft, base, excel_changed,
               ko(한글 넣기가 쓸 글), edited, edit_conflict, status[화면 문구], level(must|look|ok), missing_terms,
               terms[{source, ko, ok}], josa, josa_fixed, source_id, same_source, checked, checked_stale, erased, composed}],
     "excel": {"path", "open"}, "counts": {total, checked, edited, must_left, look_left}}. 모델은 부르지 않는다."""
    from app import workspace

    info = workspace.load_project_info(project_dir)
    fds = _extract.scoped_file_dirs(info, None, files)
    rows: list[dict] = []
    for fd in fds:
        try:
            rows += _review_file_rows(fd)
        except FileNotFoundError:
            continue  # 영역 템플릿이 없는 그룹
    seen: dict[tuple, int] = {}
    for r in rows:
        k = (r["source"], r["ko"])
        seen[k] = seen.get(k, 0) + 1
    for r in rows:
        r["same_source"] = seen[(r["source"], r["ko"])] - 1
    return {"rows": rows, "excel": _excel_info(fds, info), "counts": _review_counts(rows)}


def _review_row(fd: Path, page: int, region: str) -> dict | None:
    return next((r for r in _review_file_rows(Path(fd)) if r["page"] == int(page) and r["region"] == region), None)


def check_review_text(file_dir: Path | str, page: int, region: str, text: str) -> dict:
    """입력 중 검사 (모델을 부르지 않음): _review_check의 값 그대로. 태그 칸은 한 줄에 태그 하나."""
    from app.excel_io import _project_icons, _project_translation, source_of
    from app.extract import load_extracted
    from app.translate import lookup

    fd = Path(file_dir)
    proj = load_project(fd)
    extracted = load_extracted(fd)
    src, _u = source_of(proj, extracted, int(page), region)
    cache, terms = _project_translation(fd)
    return _review_check(src, text, terms, (extracted.get(int(page)) or {}).get(region), _project_icons(fd),
                         lookup(cache, src) if cache and src else None)


def save_review(file_dir: Path | str, page: int, region: str, text: str | None, *, checked: bool = True,
                same_source: bool = False, scope_files: list | None = None) -> list[dict]:
    """검수에서 고친 번역 저장(결과 보기와 같은 card_edits)·확인 표시. text가 None이면 확인 표시만.
    same_source=True면 범위(scope_files, None이면 이 파일) 안에서 원문이 같고 지금 번역도 같은 칸에도 같은 글을 넣고
    확인한다 (다른 번역을 쓰던 칸은 그대로). 바뀐 칸들의 새 줄을 돌려준다."""
    from app import card_edits, review_marks, workspace

    fd = Path(file_dir).resolve()
    before: dict[str, list[dict]] = {}

    def rows_of(d: Path) -> list[dict]:  # 파일마다 한 번만 (칸마다 파일 전체 줄을 다시 만들면 느리다)
        if str(d) not in before:
            before[str(d)] = _review_file_rows(d)
        return before[str(d)]
    me = next((r for r in rows_of(fd) if r["page"] == int(page) and r["region"] == region), None)
    if me is None:
        raise KeyError(f"검수할 칸이 없습니다: {page}쪽 {region}")
    targets = [(fd, int(page), region)]
    if same_source and text is not None:
        info = workspace.project_of(fd)
        scope = list(dict.fromkeys(Path(x).resolve() for x in (scope_files or [fd])))  # 같은 파일을 두 번 보지 않게
        for d in scope:
            for r in (rows_of(d) if info is not None else []):
                if (r["source"] == me["source"] and r["ko"] == me["ko"]
                        and not (Path(r["file_dir"]).resolve() == fd and int(r["page"]) == int(page)
                                 and r["region"] == region)):
                    targets.append((Path(r["file_dir"]).resolve(), int(r["page"]), r["region"]))
    for d, p_, reg in targets:
        if text is not None or checked:
            _log_ko_edit("review", d, p_, reg,
                         lambda: next(r for r in rows_of(d) if r["page"] == p_ and r["region"] == reg),  # noqa: B023 - 바로 부른다
                         text, checked=checked, copied=(d, p_, reg) != targets[0])
        if text is not None:
            entry = (_translation_cards(d).get(p_) or {}).get(reg) or {}
            base = entry.get("ko") if isinstance(entry, dict) else None
            ko = [t.strip() for t in text.splitlines() if t.strip()] if isinstance(base, list) else text.strip()
            card_edits.set_text(d, p_, reg, ko, base)
            final = ko
        else:
            final = me["ko"] if (d, p_, reg) == targets[0] else None
        if checked and final is not None:
            review_marks.mark(d, p_, reg, final)
    _clear_review_caches()
    after: dict = {}
    for d in dict.fromkeys(str(t[0]) for t in targets):
        for r in _review_file_rows(Path(d)):
            after[(d, int(r["page"]), r["region"])] = r
    return [after[k] for k in ((str(d), p_, reg) for d, p_, reg in targets) if k in after]


def set_review_checked(file_dir: Path | str, page: int, region: str, checked: bool) -> dict:
    """확인 표시/취소. 새 줄을 돌려준다."""
    from app import review_marks

    fd = Path(file_dir)
    r = _review_row(fd, page, region)
    if r is None:
        raise KeyError(f"검수할 칸이 없습니다: {page}쪽 {region}")
    review_marks.mark(fd, page, region, r["ko"] if checked else None)
    _clear_review_caches()
    return _review_row(fd, page, region)


def resolve_review_conflict(file_dir: Path | str, page: int, region: str, keep: str) -> dict:
    """앱에서 고친 뒤 엑셀·재번역으로 번역이 바뀐 칸: keep="app"이면 앱에서 고친 글을 지금 번역 위에 다시 쓰고,
    "now"면 앱에서 고친 것을 지운다 (바뀐 번역을 씀). 새 줄을 돌려준다."""
    from app import card_edits

    fd = Path(file_dir)
    r = _review_row(fd, page, region)
    if r is None or not r["edit_conflict"]:
        return r
    entry = (_translation_cards(fd).get(int(page)) or {}).get(region) or {}
    base = entry.get("ko") if isinstance(entry, dict) else None
    if keep == "app":
        app_ko = r["edit_conflict"]["app"]
        ko = [t for t in app_ko.splitlines() if t.strip()] if isinstance(base, list) else app_ko
        card_edits.set_text(fd, page, region, ko, base)
    else:
        card_edits.set_text(fd, page, region, base, base)  # 같으면 고친 것을 지운다
    _clear_review_caches()
    return _review_row(fd, page, region)


_REVIEW_PROGRESS: dict = {}


def _clear_review_caches() -> None:
    """검수 표시·고친 번역이 바뀜: 진행 수만 다시 센다 (번역 읽기 캐시는 지문으로 알아서 맞춘다)."""
    _REVIEW_PROGRESS.clear()


def review_progress(project_dir: Path | str) -> dict:
    """검수 진행 {"total", "checked", "must_left", "look_left", "by_file": {파일 키: 같은 키들}}.
    프로젝트 화면을 새로 고칠 때마다 부르므로 번역 캐시·용어집·엑셀·file.json·추출 파일 시각으로 캐시한다."""
    from app import glossary, icons, workspace
    from app.translate import cache_path

    info = workspace.load_project_info(project_dir)

    def mt(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    fds = workspace.file_dirs(info)
    xl = _excel_info(fds, info)["path"]
    stamp = (str(info.dir), mt(cache_path(info.dir)), mt(glossary.glossary_path(info)), mt(Path(xl)) if xl else 0.0,
             mt(icons.dictionary_path(info)),  # 아이콘의 뜻이 바뀌면 그 뒤 조사 검사가 바뀐다
             mt(info.dir / "project.json"),  # 시험 모드(card_limit)가 바뀌면 칸 수가 바뀐다
             tuple((str(fd), mt(fd / "file.json"), _regions_sig(fd),
                    max([mt(p) for p in (fd / "extract").glob("**/page-*.json")] + [0.0])) for fd in fds))
    if _REVIEW_PROGRESS.get("stamp") == stamp:
        return _REVIEW_PROGRESS["value"]
    by_file = {}
    allrows: list[dict] = []
    for fd in fds:
        try:
            rows = _review_file_rows(fd)
        except FileNotFoundError:
            continue
        by_file[workspace.file_key(fd)] = _review_counts(rows)
        allrows += rows
    value = {**_review_counts(allrows), "by_file": by_file}
    _REVIEW_PROGRESS.update(stamp=stamp, value=value)
    return value


def recompose_file(file_dir: Path | str, progress: _base.ProgressFn | None = None,
                   cancel: _base.CancelToken | None = None) -> _erase_compose.ComposeResult:
    """파일 하나에 한글만 다시 넣는다 (지우기는 그대로). 고친 번역·글꼴을 반영할 때.
    검수 엑셀이 있으면 그것(확인 항목은 이미 본 것으로 봄), 없으면 초벌 번역."""
    fd = Path(file_dir)
    xlsx = _translate_erase.review_xlsx_for(fd)
    if xlsx:
        return _erase_compose.compose(fd, excel=xlsx, accept_issues=True, progress=progress, cancel=cancel)
    return _translate_erase._compose_with_cards(fd, _translate_erase.cards_from_translation(fd), progress, cancel)


def redo_file(file_dir: Path | str, progress: _base.ProgressFn | None = None,
              cancel: _base.CancelToken | None = None) -> _erase_compose.ComposeResult:
    """파일 하나를 다시 지우고(지금 설정·카드별 방식으로) 한글을 다시 넣는다. 지운 쪽은 그대로.
    검수 엑셀이 있으면 그것(확인 항목은 이미 본 것으로 봄), 없으면 초벌 번역으로 넣는다."""
    from app import workspace

    fd = Path(file_dir)
    pages = sorted(_translate_erase._cleared_pages(fd)) or workspace.included_pages(fd)
    r = _erase_compose.erase(fd, workspace.pages_spec(pages), progress=progress, cancel=cancel)
    if not r.ok:
        return _erase_compose.ComposeResult("failed", error=r.error or "지우기 실패")
    xlsx = _translate_erase.review_xlsx_for(fd)
    if xlsx:
        return _erase_compose.compose(fd, excel=xlsx, accept_issues=True, progress=progress, cancel=cancel)
    return _translate_erase._compose_with_cards(fd, _translate_erase.cards_from_translation(fd), progress, cancel)


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
__all__ = [
    "COMPARE_SEP",
    "COMPARE_SEP_COLOR",
    "result_pages",
    "card_erase_info",
    "set_card_erase_mode",
    "card_text_offset",
    "card_text_offsets",
    "set_card_text_offset",
    "card_edit_info",
    "split_paragraphs",
    "PARAGRAPH_MARK",
    "paragraph_starts",
    "mark_paragraphs",
    "unmark_paragraphs",
    "save_card_edit",
    "card_preview",
    "REVIEW_STATUS",
    "review_rows",
    "check_review_text",
    "save_review",
    "set_review_checked",
    "resolve_review_conflict",
    "review_progress",
    "recompose_file",
    "redo_file",
]

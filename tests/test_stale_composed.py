"""한글을 넣은 뒤 재료(번역·글 위치 등)가 바뀐 카드: stale_composed_pages와 현황의 다음 할 일."""

from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

import pytest

from app import service, workspace
from app.service import _overview, _translate_erase
from tests.test_service import GAEGU, make_project

needs_fonts = pytest.mark.skipif(not GAEGU.exists(), reason="fonts/ 없음 (scripts/fetch_fonts.py)")


def _set_ko(proj, page, ko):
    p = proj / "samples.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    for c in data["cards"]:
        if c["page"] == page:
            c["이름"]["ko"] = ko
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def composed(tmp_path):
    proj = make_project(tmp_path, pages=3)
    assert service.erase(proj, "1-3").ok
    assert service.compose(proj).state == "done"
    return proj


def test_not_composed_is_empty(tmp_path):
    proj = make_project(tmp_path, pages=2)
    assert service.stale_composed_pages(proj) == []
    assert service.erase(proj, "1-2").ok
    assert service.stale_composed_pages(proj) == []  # 지웠지만 아직 안 넣음


@needs_fonts
def test_unchanged_inputs_are_not_stale(composed):
    assert service.stale_composed_pages(composed) == []


@needs_fonts
def test_signatures_match_report_without_composing(composed):
    from app.typeset_compose import compose_signatures

    rep = json.loads((composed / "translated" / "report.json").read_text(encoding="utf-8"))
    assert compose_signatures(composed, composed / "cleared") == {
        r["page"]: r["content_sig"] for r in rep["pages_detail"]}
    assert all(r["content_sig"] != r["compose_sig"] for r in rep["pages_detail"])


@needs_fonts
def test_text_offset_change_marks_that_page_until_recomposed(composed):
    service.set_card_text_offset(composed, 2, "이름", 3.0, 0.0)
    assert service.stale_composed_pages(composed) == [2]
    r = service.compose(composed)
    assert r.composed_pages == [2]
    assert service.stale_composed_pages(composed) == []


@needs_fonts
def test_translation_change_marks_that_page(composed):
    _set_ko(composed, 3, "반가워요")
    assert service.stale_composed_pages(composed) == [3]


@needs_fonts
def test_page_missing_from_result_is_stale(composed):
    rp = composed / "translated" / "report.json"
    rep = json.loads(rp.read_text(encoding="utf-8"))
    rep["pages_detail"] = [r for r in rep["pages_detail"] if r["page"] != 1]
    rp.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    assert service.stale_composed_pages(composed) == [1]


@needs_fonts
def test_cache_reuses_until_an_input_file_changes(composed, monkeypatch):
    _translate_erase._STALE_COMPOSED_CACHE.clear()
    calls = []
    real = _translate_erase._stale_composed
    monkeypatch.setattr(_translate_erase, "_stale_composed", lambda fd: calls.append(fd) or real(fd))
    assert service.stale_composed_pages(composed) == []
    assert service.stale_composed_pages(composed) == []
    assert len(calls) == 1  # 재료가 그대로면 다시 세지 않는다
    _set_ko(composed, 1, "다른 말")
    st = os.stat(composed / "samples.json")  # 같은 시각 안에 쓴 경우에도 바뀐 것으로 보이게
    os.utime(composed / "samples.json", ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
    assert service.stale_composed_pages(composed) == [1]
    assert service.stale_composed_pages(composed) == [1]
    assert len(calls) == 2


def test_errors_return_empty(tmp_path, monkeypatch):
    fd = tmp_path / "f"
    (fd / "translated").mkdir(parents=True)
    (fd / "translated" / "translated.pdf").write_bytes(b"x")
    (fd / "translated" / "report.json").write_text("{깨짐", encoding="utf-8")
    assert service.stale_composed_pages(fd) == []


@needs_fonts
def test_game_project_draft_then_excel(tmp_path):
    """게임 프로젝트: 초벌 번역으로 넣은 뒤 그대로면 [], 검수 엑셀에서 번역을 고치면 그 쪽이 바뀐 카드."""
    from openpyxl import load_workbook

    from app import glossary
    from app.extract_cc import ClaudeCodeClient
    from tests.test_extract import FakeRunner
    from tests.test_project_steps import _project
    from tests.test_translate import _write_extract

    info, fd = _project(tmp_path)
    _write_extract(fd, 1, "HELLO")
    _write_extract(fd, 2, "HELLO")
    glossary.confirm(info, [{"source": "HELLO", "ko": "안녕", "category": "기타"}])
    workspace.set_status(info, "glossary_confirmed")
    service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])))
    assert service.erase_project(info.dir).state == "done"
    r = service.compose_project(info.dir)
    assert r.state == "done" and r.files[0]["from"] == "초벌 번역"
    assert service.stale_composed_pages(fd) == []

    x = service.export_excel(fd)  # 번역 열 = 초벌 번역: 넣을 글은 같다
    r = service.compose_project(info.dir, accept_issues=True)
    assert r.files[0]["from"] == "번역_검수.xlsx" and r.state == "done", r
    assert service.stale_composed_pages(fd) == []

    wb = load_workbook(x)
    ws = wb.active if "번역" not in wb.sheetnames else wb["번역"]
    head = [c.value for c in ws[1]]
    for row in ws.iter_rows(min_row=2):
        if row[head.index("key")].value and "#p2#" in str(row[head.index("key")].value):
            row[head.index("번역")].value = "반가워"
    wb.save(x)
    time.sleep(0.01)
    assert service.stale_composed_pages(fd) == [2]

    ov = service.project_overview(info.dir)
    f = ov["groups"][0]["files"][0]
    assert f["composed"] and f["stale_composed"] == 1


# ---------------------------------------------------------------- 다음 할 일
def _groups(*files):
    return [{"name": "g", "has_regions": True, "per_card": False, "files": list(files)}]


def _f(composed=True, stale=0):
    return {"key": "g/a", "extracted": 1, "included": 1, "no_regions": [], "composed": composed,
            "stale_composed": stale}


def test_next_step_all_composed_and_fresh_goes_to_results():
    info = SimpleNamespace(status="translated")
    g = _groups(_f(), _f())
    assert _overview._next_key(info, g) == "results"
    assert _overview._next_step(info, g) == "결과를 확인하세요"


def test_next_step_stale_cards_go_back_to_compose():
    info = SimpleNamespace(status="translated")
    g = _groups(_f(stale=2), _f(stale=1))
    assert _overview._next_key(info, g) == "compose"
    step = _overview._next_step(info, g)
    assert "⑥ 한글 넣기" in step and "다시" in step and "3장" in step


def test_next_step_not_composed_still_says_compose():
    info = SimpleNamespace(status="translated")
    g = _groups(_f(composed=False), _f(stale=4))
    assert _overview._next_key(info, g) == "compose"
    assert _overview._next_step(info, g) == "한글을 넣으세요"


def test_next_step_must_fix_left_checks_before_compose_only():
    """꼭 고칠 칸이 남았으면 한글 넣기 전에는 번역 검수, 알고도 다 넣었으면 결과 보기 (남은 수는 문장에)."""
    info = SimpleNamespace(status="translated")
    review = {"must_left": 2, "checked": 3, "total": 9}
    g = _groups(_f(), _f(composed=False))
    assert _overview._next_key(info, g, review) == "check"
    assert "번역을 검수하세요" in _overview._next_step(info, g, review)
    g = _groups(_f(), _f())
    assert _overview._next_key(info, g, review) == "results"
    assert _overview._next_step(info, g, review) == "결과를 확인하세요 (꼭 고칠 칸 2개 남음)"
    g = _groups(_f(stale=1))  # 다 넣었지만 바뀐 카드가 있으면 다시 넣기
    assert _overview._next_key(info, g, review) == "compose"
    assert "바뀐 카드 1장" in _overview._next_step(info, g, review)


def test_next_step_files_without_stale_field_are_fresh():
    """예전 현황 dict(stale_composed 없음)도 그대로 결과 보기."""
    info = SimpleNamespace(status="translated")
    f = _f()
    f.pop("stale_composed")
    assert _overview._next_key(info, _groups(f)) == "results"


# ---------------------------------------------------------------- 앱 버전·예전 결과·도장
@needs_fonts
def test_app_version_change_alone_is_not_stale(composed, monkeypatch):
    _translate_erase._STALE_COMPOSED_CACHE.clear()
    monkeypatch.setattr("app.version.VERSION", "999.0.0")
    assert service.stale_composed_pages(composed) == []
    _set_ko(composed, 2, "또 다른 말")  # 버전이 달라도 재료가 바뀐 쪽은 잡는다
    assert service.stale_composed_pages(composed) == [2]


@needs_fonts
def test_old_report_without_content_sig_is_unknown(composed):
    rp = composed / "translated" / "report.json"
    rep = json.loads(rp.read_text(encoding="utf-8"))
    for r in rep["pages_detail"]:
        r.pop("content_sig")
    rp.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    _set_ko(composed, 1, "바뀜")
    assert service.stale_composed_pages(composed) == []


@needs_fonts
def test_reuse_still_uses_full_sig_with_version(composed, monkeypatch):
    """F19 다시 쓰기는 앱 버전까지 본다 (content_sig와 따로)."""
    monkeypatch.setattr("app.version.VERSION", "999.0.0")
    r = service.compose(composed)
    assert r.reused_pages == [] and r.composed_pages == [1, 2, 3]


@needs_fonts
def test_failure_is_cached_until_stamp_changes(composed, monkeypatch):
    _translate_erase._STALE_COMPOSED_CACHE.clear()
    calls = []

    def boom(fd):
        calls.append(fd)
        raise RuntimeError("깨짐")

    monkeypatch.setattr(_translate_erase, "_stale_composed", boom)
    assert service.stale_composed_pages(composed) == []
    assert service.stale_composed_pages(composed) == []
    assert len(calls) == 1  # 못 센 것도 담아 두어 새로 고칠 때마다 다시 하지 않는다


@needs_fonts
def test_installed_font_changes_shared_stamp(composed, tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    pack.mkdir()
    monkeypatch.setattr("app.font_files.pack_dir", lambda: pack)
    before = service.compose_stamp_shared(composed)
    (pack / "new.ttf").write_bytes(b"x")
    assert service.compose_stamp_shared(composed) != before


@needs_fonts
def test_overview_counts_stale_only_with_source_fix(composed, monkeypatch):
    """홈 목록(with_source_fix=False)은 세지 않는다. 공통 도장은 현황 한 번에 한 번."""
    import shutil

    from tests.test_project_steps import _project

    calls = []
    real = _translate_erase.compose_stamp_shared
    monkeypatch.setattr(_translate_erase, "compose_stamp_shared", lambda fd: calls.append(fd) or real(fd))
    info, fd = _project(composed.parent / "game")
    other = composed.parent / "other.pdf"
    shutil.copy(next((fd / "source").glob("*.pdf")), other)
    workspace.add_files(info, [other], "카드")  # 같은 그룹에 둘째 파일
    fds = workspace.file_dirs(info)
    assert len(fds) == 2
    for f in fds:  # 한글 넣은 결과가 있는 것처럼 (report 없음 -> 세지 못해 0)
        (f / "translated").mkdir(exist_ok=True)
        shutil.copy(composed / "translated" / "translated.pdf", f / "translated" / "translated.pdf")
    ov = service.project_overview(info.dir)
    assert len(calls) == 1 and all(f["stale_composed"] == 0 for f in ov["groups"][0]["files"])
    calls.clear()
    service.project_overview(info.dir, with_source_fix=False)
    assert calls == []

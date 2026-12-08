"""② 원문 확인: 아이콘 자리가 바뀐 칸은 정밀 읽기 하나로만 다시 읽고 그 결과를 원문으로 쓴다 (사용자 요청).
정밀 읽기의 아이콘 수가 원문과 다르면 쓰지 않고 ‘아이콘 고침 · 확인 필요’로 남는다. ‘(다시 읽기)’ 표시는 없다.
아래 _settle_icon_cell 테스트는 예전 두 번 읽기 비교 함수(아직 남아 있는 예전 칸 정리용)를 지킨다."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app import glossary, service
from app.extract import ICON_REVIEW_LABEL, MODELS, Paused
from app.extract_cc import CardError
from tests.test_icon_review import _changed_project

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _cell(fd: Path, page: int = 1) -> dict:
    return json.loads((fd / "extract" / "pages" / f"page-{page:03d}.json").read_text(encoding="utf-8"))[
        "regions"]["본문"]


def _fake_reads(monkeypatch, by_model: dict, calls: list):
    """모델마다 돌려줄 결과: {"opus": {"source", "uncertain"} | 예외}."""
    def fake_read(client, proj, page, src_doc, model_id, out_dir, regs):
        calls.append(model_id)
        got = by_model[next(k for k, v in MODELS.items() if v == model_id)]
        if isinstance(got, Exception):
            raise got
        return {regs[0].name: dict(got)}, 0.01, 0.0

    monkeypatch.setattr("app.extract._read_regions_once", fake_read)


def _status(info) -> dict:
    return glossary.extraction_status(info, game=True)[0]


def _token(src: str) -> str:
    from app.icons import TOKEN_RE

    return TOKEN_RE.search(src).group(0)


def test_precise_reading_becomes_source(tmp_path, monkeypatch):
    """정밀 읽기 하나로만 읽고, 그 결과를 원문으로 쓴다 (확정한 아이콘 토큰은 원문의 것을 옮긴다)."""
    info, fd = _changed_project(tmp_path, "adopt")
    src = _cell(fd)["source"]
    calls = []
    _fake_reads(monkeypatch, {"opus": {"source": "XB[[?]]CD", "uncertain": False}}, calls)
    r = service.reread_cells(service.icon_reread_pending([fd]), client=object())
    assert calls == [MODELS["opus"]] and r["done"] == 1 and r["settled"] == 1  # 보통 읽기는 하지 않는다
    cell = _cell(fd)
    assert cell["source"] == "XB" + _token(src) + "CD"
    assert not cell.get("icon_changed") and not cell["uncertain"] and not cell.get("icon_reread")
    assert [x["source"] for x in cell["readings"]] == ["XB[[?]]CD"]
    assert _status(info)["icon_changed"] == 0


def test_precise_reading_with_other_icon_count_needs_check(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "count")
    src = _cell(fd)["source"]
    calls = []
    _fake_reads(monkeypatch, {"opus": {"source": "AB[[?]] [[?]]CD", "uncertain": False}}, calls)
    r = service.reread_cells(service.icon_reread_pending([fd]), client=object())
    assert calls == [MODELS["opus"]] and r["done"] == 1 and r["settled"] == 0
    cell = _cell(fd)
    assert cell["source"] == src and cell["uncertain"] and cell["icon_changed"]  # 이름을 옮길 수 없어 쓰지 않는다
    assert "아이콘 수가 원문과 다름" in cell["note"]
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1)
    assert c["label"] == ICON_REVIEW_LABEL


def test_precise_read_paused_keeps_pending_semantics(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "pause2")
    calls = []
    _fake_reads(monkeypatch, {"opus": Paused("한도", 60)}, calls)
    r = service.reread_cells(service.icon_reread_pending([fd]), client=object())
    assert r["state"] == "paused" and r["done"] == 0 and r["retry_after"]
    assert service.icon_reread_pending([fd]) == []  # 다음에 원문 확인을 열 때 또 자동으로 읽지 않는다
    cell = _cell(fd)
    assert cell["icon_changed"] and cell["uncertain"] and not cell.get("rereads")


def test_card_error_is_failed_and_not_reread_again(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "err")
    calls = []
    _fake_reads(monkeypatch, {"opus": CardError("응답 없음")}, calls)
    r = service.reread_cells(service.icon_reread_pending([fd]), client=object())
    assert calls == [MODELS["opus"]]
    assert r["failed"] and r["state"] == "done" and r["done"] == 0
    assert service.icon_reread_pending([fd]) == []
    assert _cell(fd)["icon_changed"]


def test_single_model_reread_keeps_old_behaviour(tmp_path, monkeypatch):
    """model을 주면 예전처럼 한 번만 읽어 rereads에 덧붙이고 상태는 그대로."""
    info, fd = _changed_project(tmp_path, "single")
    calls = []
    _fake_reads(monkeypatch, {"opus": {"source": "AB[[?]]CD", "uncertain": False}}, calls)
    r = service.reread_cells(service.icon_reread_pending([fd]), model="opus", client=object())
    assert calls == [MODELS["opus"]] and r["done"] == 1 and r["settled"] == 0
    assert _cell(fd)["icon_changed"]


def test_save_source_clears_icon_review_status(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "save")
    _fake_reads(monkeypatch, {"sonnet": {"source": "AB[[?]]CO", "uncertain": False},
                              "opus": {"source": "AB[[?]]CD", "uncertain": False}}, [])
    service.reread_cells(service.icon_reread_pending([fd]), client=object())
    service.save_source(fd, 1, "본문", _cell(fd)["source"])
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1)
    assert c["label"] != ICON_REVIEW_LABEL and not c["icon_changed"]


# ---------------------------------------------------------------- 화면
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 견주기: 아이콘 자리·수, 아이콘에 넣은 숫자만 무시
def _r(source, uncertain=False):
    return {"model": "m", "source": source, "uncertain": uncertain, "note": "", "at": "t"}


def test_settle_needs_same_icon_place_and_count():
    from app.service._cells_icons import _settle_icon_cell

    cell = {"source": "AB[[coin]]CD", "icon_changed": ["아이콘을 추가함"]}
    assert _settle_icon_cell(cell, _r("AB[[?]]CD"), _r("AB[[?]]CD"))  # 이름은 몰라도 자리·수가 같으면 끝
    for read in ("ABCD[[?]]", "AB[[?]][[?]]CD", "ABCD"):  # 자리가 다름 / 수가 다름
        cell = {"source": "AB[[coin]]CD", "icon_changed": ["아이콘을 추가함"]}
        assert not _settle_icon_cell(cell, _r(read), _r(read)), read
        assert cell["icon_changed"]


def test_settle_ignores_only_numbers_put_into_icons():
    from app.service._cells_icons import _settle_icon_cell

    nums = [{"index": 0, "name": "coin", "text": "2", "side": "before", "sep": ""}]
    cell = {"source": "攻撃力3 [[coin]]", "icon_numbers": nums, "icon_changed": ["x"]}
    assert _settle_icon_cell(cell, _r("攻撃力3 2[[?]]"), _r("攻撃力3 2[[?]]"))
    cell = {"source": "攻撃力3 [[coin]]", "icon_numbers": nums, "icon_changed": ["x"]}
    assert not _settle_icon_cell(cell, _r("攻撃力8 2[[?]]"), _r("攻撃力8 2[[?]]"))  # 다른 숫자를 잘못 읽음


def test_set_icon_counts_as_one_and_unsure_but_equal_settles():
    from app.service._cells_icons import _settle_icon_cell

    # ②에서 세트로 합친 아이콘(원문 [[이름]] 하나) — 모델은 [[?]][[?]][[?]]로 읽는다. 둘 다 ‘확실하지 않음’이어도 같으면 끝
    cell = {"source": "[[quatrefoil_x3]]の山札を見て,任意の1枚", "icon_changed": ["세트로 합침"]}
    read = "[[?]][[?]][[?]]の山札を見て、任意の1枚"
    assert _settle_icon_cell(cell, _r(read, True), _r(read.replace("、", ","), True))
    assert cell.get("icon_settled") and not cell.get("icon_changed")
    # 글자를 사이에 둔 아이콘 수가 다르면 그대로 확인 필요
    cell = {"source": "A[[x]]B", "icon_changed": ["x"]}
    assert not _settle_icon_cell(cell, _r("A[[?]]B[[?]]"), _r("A[[?]]B[[?]]"))


def test_resettle_old_cells_without_rereading(tmp_path):
    import json

    from app.service._cells_icons import resettle_icon_cells

    fd = tmp_path / "f"
    (fd / "extract" / "pages").mkdir(parents=True)
    read = "[[?]][[?]]の山札、"
    cell = {"source": "[[quatrefoil_x3]]の山札,", "icon_changed": ["세트로 합침"], "uncertain": True,
            "note": "아이콘 고친 뒤 두 모델이 같게 읽었지만 확실하지 않다고 함",
            "readings": [_r(read, True), _r(read, True)]}
    other = {"source": "AB", "icon_changed": ["x"], "note": "아이콘 고친 뒤 두 모델이 다르게 읽음",
             "readings": [_r("AB"), _r("AC")]}
    f = fd / "extract" / "pages" / "page-001.json"
    f.write_text(json.dumps({"page": 1, "regions": {"본문": cell, "이름": other}}, ensure_ascii=False), encoding="utf-8")
    assert resettle_icon_cells([fd]) == 1
    regs = json.loads(f.read_text(encoding="utf-8"))["regions"]
    assert regs["본문"].get("icon_settled") and not regs["본문"].get("icon_changed")
    assert not regs["본문"].get("before_icon_reread")  # 같은 두 결과를 기록에 또 넣지 않음
    assert regs["이름"]["icon_changed"] == ["x"]  # 다르게 읽은 칸은 그대로
    assert resettle_icon_cells([fd]) == 0


def test_unsure_but_same_readings_settle():
    from app.service._cells_icons import _settle_icon_cell

    cell = {"source": "AB[[coin]]CD", "icon_changed": ["손으로 자리를 다시 잡음"]}
    assert _settle_icon_cell(cell, _r("AB[[?]]CD", True), _r("AB[[?]]CD", False))  # 같으면 ‘확실하지 않음’이어도 끝

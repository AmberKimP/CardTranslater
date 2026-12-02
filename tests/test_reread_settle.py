"""두 번 읽기 결과 정리: ‘아이콘 고침’ 표시와 문장 부호(、/，·。/．) 충돌 처리.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_flow_124.py: 1.24 B: ② 원문 확인 → ② 원문 확인 흐름. B1 ②는 늘 아이콘 정의 표, B2 확정 뒤 묻지 않음 (test_qt), B3 ② 뒤 지웠던 파일 다시 지우기, B4 문단 나눔 [====], B5 두 번 읽어 같으면 ‘아이콘 고침’ 알림만, B6 문장 부호(、/，·。/．) 충돌 자동 선택.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from app import service
from app.extract import MODELS, _agree_norm, prefer_punct, verification_label

from tests.test_icon_review import _changed_project
from tests.test_paragraph_breaks import _cell


def _r(source, uncertain=False):
    return {"model": "m", "source": source, "uncertain": uncertain, "note": "", "at": "t"}


# ---------------------------------------------------------------- B5: 두 번 읽어 같으면 ‘아이콘 고침’ 알림만
def test_settled_mark_cleared_when_person_saves(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "b5")

    def fake_read(client, proj, page, src_doc, model_id, out_dir, regs):
        return {regs[0].name: {"source": "AB[[?]]CD", "uncertain": False}}, 0.0, 0.0

    monkeypatch.setattr("app.extract._read_regions_once", fake_read)
    r = service.reread_cells(service.icon_reread_pending([fd]), client=object())
    assert r["settled"] == 1
    c = next(c for c in service.extracted_cells(fd) if c["page"] == 1)
    assert c["label"] == "아이콘 고침" and not c["icon_changed"]
    service.save_source(fd, 1, "본문", _cell(fd)["source"])
    assert not _cell(fd).get("icon_settled") and verification_label(_cell(fd)) == "사람이 확인"


# ---------------------------------------------------------------- B6: 문장 부호 충돌
def test_punctuation_conflicts_count_as_same():
    assert _agree_norm("A、B。") == _agree_norm("A，B．")
    assert _agree_norm("A、B") != _agree_norm("A。B")  # 다른 부호끼리는 다르다
    assert prefer_punct("A、B。C、", "A，B．C、") == "A，B．C、"  # 맞선 곳만 ‘，’·‘．’
    assert prefer_punct("A，B．", "A、B。") == "A，B．"
    assert prefer_punct("あ、\nい。", "あ，い．") == "あ，\nい．"  # 줄바꿈·공백은 base 그대로
    assert prefer_punct(["A、", "B"], ["A，", "B"]) == ["A，", "B"]


def test_settle_with_punctuation_conflict_picks_fullwidth_comma():
    from app.service._cells_icons import _settle_icon_cell

    cell = {"source": "AB、[[coin]]CD。", "icon_changed": ["x"]}
    assert _settle_icon_cell(cell, _r("AB、[[?]]CD．"), _r("AB，[[?]]CD。"))
    assert cell["source"] == "AB，[[coin]]CD．"  # [[이름]]은 그대로, 부호만 고른 쪽


def test_recheck_agrees_when_only_punctuation_differs(tmp_path, monkeypatch):
    from app import extract
    from app.project import load_project
    from tests.test_extract import extract_dir, make_project

    proj = make_project(tmp_path, pages=1)
    base = extract_dir(proj)
    (base / "pages").mkdir(parents=True)
    rec = {"page": 1, "model": MODELS["sonnet"],
           "regions": {"이름": {"source": "攻撃、移動。", "uncertain": True, "note": ""}}}
    (base / "pages" / "page-001.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(extract, "_prepare_read",
                        lambda *a, **k: (lambda: ({"이름": {"source": "攻撃，移動。", "uncertain": False}}, 0.0, 0.0)))
    rc = extract.run_recheck(load_project(proj), [1], SimpleNamespace(engine="api"), base=base,
                             check_model=MODELS["opus"])
    assert rc.agreed == 1 and rc.disagreed == 0
    out = json.loads((base / "pages" / "page-001.json").read_text(encoding="utf-8"))["regions"]["이름"]
    assert out["source"] == "攻撃，移動。" and not out["uncertain"]


def test_punct_parens_and_spacing_follow_precise_reading():
    """두 읽기가 ‘、’/‘，’·‘。’/‘．’·전각/반각 괄호·문장 부호 둘레 빈칸만 다르면 같게 읽은 것이고,
    원문은 ‘，’·‘．’ 쪽, 괄호와 그 둘레 빈칸은 정밀 읽기를 따른다 (줄바꿈은 원래 읽기 그대로)."""
    from app.extract import _agree_norm, compare_unit, prefer_punct

    normal, precise = "得る . なら(最大6枚)", "得る．なら （最大6枚）"
    assert _agree_norm(normal) == _agree_norm(precise)
    assert prefer_punct(normal, precise) == "得る．なら （最大6枚）"
    assert prefer_punct("A、 B (c)", "A，B（c）") == "A，B（c）"
    assert prefer_punct("X。\nY", "X．Y") == "X．\nY"  # 줄바꿈은 그대로
    assert prefer_punct("A，B", "A、B") == "A，B"  # 고른 ‘，’는 그대로
    assert [compare_unit(u) for u in ("、", "，", ",", "（", " ", "\n", "[[?]]")] == [",", ",", ",", "(", None, None,
                                                                                    "[[?]]"]


def test_agree_norm_ignores_format_tags_and_prefer_punct_keeps_first_reading_tags():
    """통째로 굵은 줄에도 태그를 붙이게 한 뒤(1.38.4): 두 읽기가 서식 태그만 다르면 같게 읽은 것. 원문은 첫 읽기(태그 포함)."""
    from app.extract import SYSTEM_PROMPT, _agree_norm, prefer_punct

    a = "<b>During this round only...</b>\nBefore Heroes choose"
    b = "During this round only...\nBefore Heroes choose"
    assert _agree_norm(a) == _agree_norm(b)
    assert _agree_norm("a<c1>b</c1>、") == _agree_norm("ab，")
    assert prefer_punct(a, b) == a
    assert "whole line" in SYSTEM_PROMPT and "Do not tag a whole line" not in SYSTEM_PROMPT

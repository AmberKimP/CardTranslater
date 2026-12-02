"""문단 나눔 [====]: 칸의 paragraph_breaks가 문단·줄 지키기·글꼴 계획·조판에 쓰이는 흐름.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_flow_124.py: 1.24 B: ② 원문 확인 → ② 원문 확인 흐름. B1 ②는 늘 아이콘 정의 표, B2 확정 뒤 묻지 않음 (test_qt), B3 ② 뒤 지웠던 파일 다시 지우기, B4 문단 나눔 [====], B5 두 번 읽어 같으면 ‘아이콘 고침’ 알림만, B6 문장 부호(、/，·。/．) 충돌 자동 선택.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import service  # noqa: E402

from tests.test_icon_review import _changed_project  # noqa: E402
from tests.test_result_viewer_qt import _r9a_project  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _cell(fd: Path, page: int = 1) -> dict:
    return json.loads((fd / "extract" / "pages" / f"page-{page:03d}.json").read_text(encoding="utf-8"))[
        "regions"]["본문"]


def _acts(qapp, tmp_path, name):
    from app.qt.main import MainWindow

    info, fd = _changed_project(tmp_path, name)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    return info, fd, win.project.steps


# ---------------------------------------------------------------- B4: 문단 나눔 [====] = 칸의 paragraph_breaks
def test_default_paragraphs_do_not_split_at_sentence_end():
    from app.typeset_layout import paragraphs

    assert paragraphs("攻撃する。\n次に移動する。") == ["攻撃する。 次に移動する。"]  # 문장 끝만으로는 안 나눔
    assert len(paragraphs("A。\n\nB")) == 2  # 빈 줄
    assert len(paragraphs("効果：\n1枚引く")) == 2  # 짧은 머리 줄
    assert len(paragraphs("言葉だ\n——探検家")) == 2  # 말한 사람


def test_stored_breaks_define_paragraphs():
    from app.typeset_layout import paragraph_spans, paragraphs, wrap_sentence_fonts

    text = "一行目\n二行目\n\n三行目\n——四"
    assert paragraphs(text, [2]) == ["一行目 二行目", "三行目 ——四"]  # 정한 줄에서만 (빈 줄·‘——’ 무시)
    assert paragraphs(text, []) == ["一行目 二行目 三行目 ——四"]  # 빈 목록 = 한 문단
    assert paragraphs(text, [1, 9]) == ["一行目", "二行目 三行目 ——四"]  # 맞지 않는 번호는 버림
    assert len(paragraph_spans(text, [1, 3])) == 3
    out, fonts = wrap_sentence_fonts("가\n나\n다", {1: "x.ttf"}, [1])
    assert out == "가\n<f1>나</f1>\n<f1>다</f1>" and fonts == {"f1": "x.ttf"}


@pytest.mark.parametrize("text,breaks", [
    ("攻撃する。\n次に移動する", None), ("A。\n\nB", None), ("あいう\nえお", [1]), ("効果：\n1枚引く。\n[[coin]]2", [2]),
    ("一\n\n二\n三", []),
])
def test_paragraph_marks_round_trip(text, breaks):
    marked = service.mark_paragraphs(text, breaks)
    src, br = service.unmark_paragraphs(marked)
    assert src == text  # 원문 글은 그대로 (빈 줄을 넣거나 빼지 않음)
    assert br == service.paragraph_starts(text, breaks)


def test_paragraph_marks_insert_move_remove_without_touching_source():
    assert service.mark_paragraphs("攻撃する。\n次に移動する") == "攻撃する。\n次に移動する"  # 기본: 문장 끝은 안 나눔
    assert service.unmark_paragraphs("攻撃する。\n[====]\n次に移動する") == ("攻撃する。\n次に移動する", [1])  # 넣기
    assert service.mark_paragraphs("A\nB\nC", [1]) == "A\n[====]\nB\nC"
    assert service.unmark_paragraphs("A\nB\n[====]\nC") == ("A\nB\nC", [2])  # 옮기기
    assert service.unmark_paragraphs("A。\n\nB") == ("A。\n\nB", [])  # 빈 줄 나눔도 뺄 수 있다 (빈 줄은 그대로)
    assert service.unmark_paragraphs("[====]\nA\n\n[====]\nB") == ("A\n\nB", [1])  # 첫 줄 앞은 버림, 빈 줄 뒤 첫 글 줄


def test_breaks_for_text_maps_to_translation_and_partial_keep():
    from app.extract import breaks_for_text, with_paragraph_breaks

    cell = {"source": "一\n\n二\n三\n四", "paragraph_breaks": [1, 3]}
    assert breaks_for_text(cell, "가\n나\n다\n라") == [1, 3]  # 줄 수(빈 줄 뺌)가 같은 번역문
    assert breaks_for_text(cell, "가\n나") is None  # 맞출 수 없으면 기본 규칙
    assert breaks_for_text({"source": "一\n二"}, "가\n나") is None  # 정한 적 없음
    # 아이콘 문단만 원본 그대로 (원문 줄 0·2 남김: 빈 줄 뺀 0·1): 번역 원문은 三·四 → 3에서 시작하던 문단은 1번
    kp = {"source": "一\n\n二\n三\n四", "paragraph_breaks": [1, 3],
          "keep_paragraphs": {"lines": [0, 2], "n": 5}}
    assert breaks_for_text(kp, "三\n四") == [1]
    cards = {1: {"본문": {"ko": "가\n나\n다\n라", "source": "一\n二\n三\n四"}, "이름": {"ko": "x"}}}
    got = with_paragraph_breaks(cards, {1: {"본문": cell, "이름": {"source": "x"}}})
    assert got[1]["본문"]["paragraph_breaks"] == [1, 3] and got[1]["본문"]["source_paragraph_breaks"] == [1, 3]
    assert "paragraph_breaks" not in got[1]["이름"] and "paragraph_breaks" not in cards[1]["본문"]  # 원래 dict 그대로


def test_stored_breaks_drive_keep_lines_font_plan_and_blocks():
    from app import font_plan
    from app.extract import keep_paragraph_lines
    from app.typeset_compose import sentence_blocks

    src = "攻撃する。\n[[coin]]を得る。\n次に移動する。"
    assert keep_paragraph_lines(src) == [0, 1, 2]  # 기본: 한 문단 (문장 끝으로 안 나눔) → 칸 전체
    assert keep_paragraph_lines(src, [1, 2]) == [1]  # [====]로 나눈 문단만 남긴다
    # 글꼴 창·한글 넣기의 문단 수 (문장 자리별 글꼴을 문단 수에 맞춰 펼침)
    data = {"sentence_slots": {"본문": {"ref": ["a.ttf", "b.ttf"]}}}
    card = {"본문": {"ko": "가.\n나.\n다.", "paragraph_breaks": [2]}}
    assert font_plan.sentences_for_page(data, 1, card)["본문"] == {0: "a.ttf", 1: "b.ttf"}
    # 줄 정렬 묶음: 나눔이 있으면 그 줄에서만 (문장 끝으로 나누지 않음)
    lines = [{"bbox_pt": [10, y, 100, y + 8], "glyph_h_pt": 8, "_g": 0} for y in (0, 10, 20)]
    kos = ["가다.", "나다.", "라"]
    assert len({id(b) for b in sentence_blocks(lines, kos).values()}) == 0  # 기본: 두 줄 이상 문장이 없음
    blk = sentence_blocks(lines, kos, None, {id(lines[2])})
    assert id(lines[0]) in blk and blk[id(lines[0])] is blk[id(lines[1])] and id(lines[2]) not in blk


def test_result_viewer_paragraphs_use_stored_breaks(tmp_path):
    _info, fd = _changed_project(tmp_path, "b4r")
    service.save_source(fd, 1, "본문", "一。\n二。\n三。", paragraph_breaks=[2])
    assert service.split_paragraphs("가.\n나.\n다.", fd, 1, "본문") == ["가. 나.", "다."]  # 번역문 줄에 맞춤
    assert service.split_paragraphs("가.\n나.", fd, 1, "본문") == ["가. 나."]  # 줄 수가 다르면 기본 규칙


# ---------------------------------------------------------------- 1.24.5: 결과 보기(9A)의 [====]
def test_card_edit_breaks_win_in_compose_cards(tmp_path):
    from app import card_edits
    from app.extract import with_paragraph_breaks

    fd = tmp_path / "f"
    fd.mkdir()
    (fd / "file.json").write_text("{}", encoding="utf-8")
    card_edits.set_text(fd, 1, "본문", "가\n나\n다", "가\n나\n다", [2])  # 번역은 그대로, 나눔만
    assert card_edits.load(fd)[1]["본문"]["paragraph_breaks"] == [2]
    cards, _ = card_edits.apply(fd, {1: {"본문": {"ko": "가\n나\n다", "source": "一\n二\n三"}}})
    assert cards[1]["본문"]["paragraph_breaks"] == [2]
    ext = {1: {"본문": {"source": "一\n二\n三", "paragraph_breaks": [1]}}}
    got = with_paragraph_breaks(cards, ext)
    assert got[1]["본문"]["paragraph_breaks"] == [2]  # 결과 보기에서 정한 번역문 나눔이 원문 쪽보다 먼저
    assert got[1]["본문"]["source_paragraph_breaks"] == [1]
    card_edits.set_text(fd, 1, "본문", "가\n나\n다", "가\n나\n다")  # 나눔 없이 같은 번역 = 고친 것 지움
    assert card_edits.load(fd) == {}


def test_saved_korean_breaks_reach_compose_and_never_leak(tmp_path, monkeypatch):
    from app import typeset_compose

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    service.save_card_edit(fd, 1, "이름", text="첫째 줄이다.\n[====]\n둘째 줄이다.\n셋째 줄.")  # 화면이 못 뺐어도
    seen = {}
    real = typeset_compose.compose_page

    def spy(page, src_page, meta, card, *a, **k):
        if card and "이름" in card:
            seen[meta.get("source_page") or len(seen) + 1] = dict(card["이름"])
        return real(page, src_page, meta, card, *a, **k)

    monkeypatch.setattr(typeset_compose, "compose_page", spy)
    assert service._translate_erase._compose_with_cards(fd, cards, None, None).state == "done"
    first = next(v for v in seen.values() if "첫째" in v["ko"])
    assert "[====]" not in first["ko"] and first["paragraph_breaks"] == [1]
    # 원문 칸에는 줄 수가 같을 때만 같은 나눔 (이 견본은 원문이 없거나 줄 수가 달라 그대로)
    assert "[====]" not in json_dumps_file(fd / "file.json")


def test_korean_breaks_copied_to_source_when_lines_match(tmp_path):
    from app.service._review import _sync_source_breaks

    _info, fd = _changed_project(tmp_path, "sync")
    service.save_source(fd, 1, "본문", "一。\n二。\n三。")
    _sync_source_breaks(fd, 1, "본문", "가.\n나.", [1])  # 줄 수가 다름: 원문 쪽은 그대로
    assert "paragraph_breaks" not in _cell(fd)
    _sync_source_breaks(fd, 1, "본문", "가.\n나.\n다.", [2])
    assert _cell(fd)["paragraph_breaks"] == [2]  # ② 원문 확인도 같은 [====]


def json_dumps_file(p):
    return Path(p).read_text(encoding="utf-8")


def test_breaks_do_not_break_partial_keep(tmp_path):
    from app.extract import keep_state

    _info, fd = _changed_project(tmp_path, "b4k")
    src = "攻撃する\n[[coin]]を得る。\n次に移動する\nそして終わる"
    service.save_source(fd, 1, "본문", src)
    service.set_keep_paragraphs(fd, 1, "본문", [0, 1])
    assert keep_state(_cell(fd)) == ("partial", [0, 1])
    new, br = service.unmark_paragraphs("攻撃する\n[[coin]]を得る。\n[====]\n次に移動する\n[====]\nそして終わる")
    service.save_source(fd, 1, "본문", new, paragraph_breaks=br)
    assert keep_state(_cell(fd)) == ("partial", [0, 1]) and _cell(fd)["paragraph_breaks"] == [2, 3]
    # 빈 줄을 넣어도 남길 줄 번호를 맞춘다 (나눔 번호는 빈 줄을 뺀 번호라 그대로)
    service.save_source(fd, 1, "본문", "\n" + src)
    assert keep_state(_cell(fd)) == ("partial", [1, 2]) and _cell(fd)["paragraph_breaks"] == [2, 3]


def test_paragraph_mode_uses_per_card_region_style(tmp_path, monkeypatch):
    """리뷰 1.24: 카드별 영역 설정(style.font_mode="sentence")도 문단 나눔 표시 대상."""
    from app.service import _cells_icons

    _info, fd = _changed_project(tmp_path, "b4p")
    real = _cells_icons.load_project

    def fake_load(d):
        p = real(d)
        orig = p.template.regions_for

        def regions_for(pno):
            import copy

            regs = [copy.copy(r) for r in orig(pno)]  # 영역 객체는 쪽끼리 같은 것: 1쪽만 따로
            for r in regs:
                if pno == 1 and r.name == "본문":
                    r.style = {**(r.style or {}), "font_mode": "sentence"}
            return regs
        p.template.regions_for = regions_for
        return p

    monkeypatch.setattr(_cells_icons, "load_project", fake_load)
    modes = {c["page"]: c["paragraph_mode"] for c in service.extracted_cells(fd) if c["region"] == "본문"}
    assert modes[1] and not modes.get(2)

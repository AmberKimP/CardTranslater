"""줄 자리 배치: 번역 줄을 구분선·문단 묶음에 나누기 (굵은 머리 줄·아이콘만 있는 줄), 문단 정렬, 상자로 잰 아이콘 크기.

SEV_07(T2) 1쪽: 번역이 원문보다 한 줄 짧아 구분선 위 굵은 머리 줄이 구분선 아래 첫 줄 자리로 내려가고, 위 문단과 아래
문단이 섞여 보였다. 2쪽: 두 줄에 걸친 줄 앞 아이콘을 지우기가 크기로 남기지 않아 사전 기본 크기로 작게 그렸다.
"""

from __future__ import annotations

import pymupdf

from app.typeset_compose import (box_icon_scales, compose_layout_region, layout_icon_scales, layout_sections,
                                 paragraph_align, split_by_source, whole_line_tags)

RECT = (8.111, 58.827, 108.02, 154.362)
SOURCE = ("[[steampunk_man]] [[fist_lightning_x2]]\n"
          "The Heroes collectively discard\n2 more Trust > Identify a Famous\nCitizen in a random District.\n"
          "<b>The Master Plan <i>does not</i> advance if...</b>\n"
          "During this round, at least\n2 Heroes chose an Access card\nto a District where a different\n"
          "Hero began the round.")
KO_7 = ("[[steampunk_man]] [[fist_lightning_x2]]\n"
        "영웅들이 신뢰를 2 더 함께 버린다 >\n무작위 구역에서 유명 시민의 정체 파악을 한다.\n"
        "<b>다음 경우 마스터 플랜은 <i>진행되지 않는다</i>...</b>\n"
        "이번 라운드에 영웅 2명 이상이\n다른 영웅이 라운드를 시작한\n구역으로 가는 출입 카드를 선택했다.")


def _ln(box, align="left", gh=3.84, weight=0.15):
    return {"bbox_pt": list(box), "glyph_h_pt": gh, "cy_pt": (box[1] + box[3]) / 2, "color": "#3b3f2a",
            "stroke_color": None, "stroke_pt": 0.0, "weight": weight, "bold": True, "align": align, "accents": []}


def _sev07_p1():
    """지우기가 잰 SEV_07 1쪽 본문 줄 모양 (위 문단 3줄, 굵은 머리 줄, 구분선, 아래 문단 4줄). 큰 그림 줄은 줄이 아니다."""
    return {"lines": [_ln((12.0, 82.8, 101.52, 88.32), gh=4.08), _ln((11.76, 88.8, 103.2, 93.84), gh=4.08),
                      _ln((27.6, 96.48, 96.96, 100.56), "center"),
                      _ln((13.44, 114.0, 103.2, 117.84), gh=3.6, weight=0.21),
                      _ln((26.4, 124.8, 90.48, 128.88), "center"), _ln((19.44, 131.52, 97.2, 135.6)),
                      _ln((22.08, 138.24, 94.8, 142.32)), _ln((30.24, 144.96, 86.64, 149.04), "center")],
            "dividers_pt": [[13.92, 120.0, 102.96, 120.96]], "icons": []}


def test_whole_line_tags():
    assert whole_line_tags("<b>다음 경우 <i>진행되지 않는다</i>...</b>") == {"b"}
    assert whole_line_tags("<i>구금됨</i> 상태가 된 영웅이 없다") == frozenset()
    assert whole_line_tags("<c1>[[coin]] 빨간 글</c1>") == {"c1"}
    assert whole_line_tags("<b>깨진 태그") == frozenset() and whole_line_tags("") == frozenset()
    assert whole_line_tags("[[coin]] [[coin]]") == frozenset()


def test_split_puts_bold_header_with_its_source_section():
    lay = _sev07_p1()
    src = [t for t in SOURCE.split("\n")[1:]]
    for ln, s in zip(lay["lines"], src):
        ln["_src"] = s
    secs = layout_sections(lay, RECT)
    assert [len(s["lines"]) for s in secs] == [4, 4]
    ko = KO_7.split("\n")[1:]  # 6줄: 아래 묶음부터 4줄을 주면 머리 줄이 구분선 아래로 간다
    parts, score = split_by_source(ko, secs)
    assert parts[0][-1].startswith("<b>") and len(parts[1]) == 3
    assert score[0] == 0 and score[1] == 0
    assert split_by_source(["한 줄"], secs) is None  # 묶음보다 줄이 적으면 나누지 않는다


def test_compose_keeps_header_above_divider_and_drops_kept_icon_line():
    doc = pymupdf.open()
    page = doc.new_page(width=119.28, height=166.32)
    rec = compose_layout_region(page, RECT, KO_7, {}, _sev07_p1(), source_text=SOURCE)
    assert rec is not None and not rec["overflow_text"]
    lines, boxes = rec["lines"], rec["line_boxes_pt"]
    # 아이콘만 있는 줄은 원본 그대로 남았다(지우기가 지우지 않음): 다시 그리지 않는다 (사전에 없는 아이콘 오류도 없다)
    assert len(lines) == 6 and not any("[[" in t for t in lines) and "아이콘 오류" not in rec["status"]
    head = next(b for t, b in zip(lines, boxes) if t.startswith("다음 경우"))
    assert head[3] < 120.0  # 굵은 머리 줄은 구분선 위
    body = [b for t, b in zip(lines, boxes) if t.startswith(("이번", "다른", "구역으로"))]
    assert len(body) == 3 and all(b[1] > 121.0 for b in body)  # 아래 문단은 구분선 아래에만
    top = [b for t, b in zip(lines, boxes) if t.startswith(("영웅들이", "무작위"))]
    assert all(b[3] < 110.0 for b in top)  # 위 문단은 머리 줄과 떨어져 제자리
    # 그린 차례 = 읽는 차례 (글 추출 순서), 위에서 아래로
    assert [b[1] for b in boxes] == sorted(b[1] for b in boxes)
    text = page.get_text()
    assert text.index("무작위") < text.index("마스터") < text.index("이번")
    # 가운데 정렬 문단: 줄 가운데가 원문 글 칸 가운데 둘레
    for b in body:
        assert abs((b[0] + b[2]) / 2 - 58.4) < 3.0
    # 영문 원문의 왼쪽 정렬 줄은 원문 왼쪽 끝에 그대로 둔다 (가운데 쪽으로 옮기는 것은 일본어·한글 원문만)
    assert abs(head[0] - 13.44) < 0.5


def test_equal_line_count_reassigns_header_to_its_section():
    lay = _sev07_p1()
    # 번역 8줄(아이콘 줄 없이): 위 문단 4줄 + 머리 줄 + 아래 3줄. 차례대로 넣으면 머리 줄이 구분선 아래로 간다
    ko = ("영웅들이 신뢰를\n2 더 함께 버린다 >\n무작위 구역에서 유명 시민의\n정체 파악을 한다.\n"
          "<b>다음 경우 마스터 플랜은 진행되지 않는다...</b>\n이번 라운드에 영웅 2명 이상이\n"
          "다른 영웅이 라운드를 시작한\n구역으로 가는 출입 카드를 선택했다.")
    src = "\n".join(SOURCE.split("\n")[1:])
    doc = pymupdf.open()
    page = doc.new_page(width=119.28, height=166.32)
    rec = compose_layout_region(page, RECT, ko, {}, lay, source_text=src)
    head = next(b for t, b in zip(rec["lines"], rec["line_boxes_pt"]) if t.startswith("다음 경우"))
    assert head[3] < 120.0


def test_paragraph_align_by_spread_not_vote():
    lay = _sev07_p1()
    below = lay["lines"][4:]  # center 2 · left 2 (가운데 정렬 문단의 긴 줄을 지우기가 left로 봄)
    assert paragraph_align(below) == "center"
    for _ in range(3):  # 표가 같아도 실행마다 같은 답
        assert paragraph_align(list(reversed(below))) == "center"
    left = [_ln((12, 10, 100, 14)), _ln((12, 16, 80, 20)), _ln((12, 22, 60, 26), "center")]
    assert paragraph_align(left) == "left"
    assert paragraph_align([_ln((30, 10, 60, 14), "center")]) == "center"


def test_box_icon_scale_for_tall_lead_icon_without_measured_scale():
    lines = [_ln((12.48, 82.56, 97.68, 87.12), gh=4.08), _ln((12.48, 88.08, 95.52, 93.84), gh=4.08)]
    lay = {"lines": lines, "icons": [{"name": "top_hat", "bbox_pt": [11.28, 81.12, 22.08, 95.52], "scale": None},
                                     {"name": "coin", "bbox_pt": [50, 82, 55, 88], "scale": 1.4},
                                     {"name": "huge", "bbox_pt": [0, 60, 30, 100], "scale": None}]}
    sc = box_icon_scales(lay)
    assert abs(sc["top_hat"] - 14.4 / 4.08) < 0.01
    assert "huge" not in sc and "coin" not in sc  # 글자 높이의 4.5배 넘는 상자는 그림으로 본다, 잰 크기는 그대로
    fit = layout_icon_scales(lay, "[[top_hat]] 글 [[coin]] [[star]]", {})
    assert fit["coin"] == 1.4 and abs(fit["top_hat"] - 3.529) < 0.01
    assert fit["star"] == 1.4  # 못 잰 다른 아이콘 짐작에는 상자로 잰 큰 아이콘을 섞지 않는다


# ---------------------------------------------------------------- 리뷰: DP 나누기·같은 줄 수 다시 나누기·튜플 견주기
def _secs(sizes, bold_at=(), plain="plain."):
    """크기대로 묶음 (bold_at: 원문 줄 전체가 <b>인 (묶음, 줄) 자리). 보통 원문 줄은 문장 끝(plain.)."""
    out = []
    for j, n in enumerate(sizes):
        out.append({"lines": [{"_src": "<b>H</b>" if (j, i) in bold_at else plain} for i in range(n)]})
    return out


def _brute(ko, secs):
    from itertools import combinations

    from app.typeset_compose import _split_score

    n, k = len(ko), len(secs)
    best = None
    for cuts in combinations(range(1, n), k - 1):
        b = [0, *cuts, n]
        parts = [ko[b[j]:b[j + 1]] for j in range(k)]
        sc = _split_score(parts, secs)
        if best is None or sc < best:
            best = sc
    return best


def test_split_dp_matches_exhaustive_score():
    import random

    from app.typeset_compose import _split_score

    rng = random.Random(7)
    pool = ["문장 끝이다.", "이어지는 줄", "<b>머리 줄...</b>", "<b>굵은 끝이다.</b>", "또 이어지고"]
    for _ in range(60):
        k = rng.randint(1, 4)
        sizes = [rng.randint(1, 4) for _ in range(k)]
        bold = {(rng.randrange(k), 0)} if rng.random() < 0.6 else set()
        secs = _secs(sizes, bold, rng.choice(["plain.", "plain"]))
        ko = [rng.choice(pool) for _ in range(rng.randint(k, 9))]
        parts, score = split_by_source(ko, secs)
        assert [t for p_ in parts for t in p_] == ko and all(parts) and len(parts) == k
        assert tuple(score) == _split_score(parts, secs) == _brute(ko, secs)


def test_split_is_fast_for_long_cells():
    import time

    secs = _secs([5, 4, 5, 4, 4], {(1, 0), (3, 0)})
    ko = ["줄 " + str(i) + ("이다." if i % 3 == 0 else "") for i in range(22)]
    ko[5], ko[14] = "<b>머리...</b>", "<b>머리 둘...</b>"
    t0 = time.perf_counter()
    for _ in range(4):
        split_by_source(ko, secs)
    assert time.perf_counter() - t0 < 0.5  # 모든 나눔(5985가지)을 견주면 한 번에 2초 남짓


def test_split_compares_tuples_not_weighted_sum():
    # 문장 중간에서 나누기(경계 1)보다 줄 수 차이 22가 낫다 (가중 합 10 대 22로 보면 문장 중간에서 나눴다)
    secs = _secs([12, 1])
    ko = ["첫 문장이다."] + [f"이어지는 줄 {i}" for i in range(12)]
    parts, score = split_by_source(ko, secs)
    assert parts[0] == ["첫 문장이다."] and tuple(score) == (0, 0, 22)


def test_title_section_without_sentence_end_does_not_pull_body_sentence_up():
    """원문 묶음이 문장 부호 없이 끝나면(제목 ‘Night Phase’) 번역 줄도 문장 끝일 필요가 없다 (리뷰 MEDIUM)."""
    secs = [{"lines": [{"_src": "Night Phase"}]},
            {"lines": [{"_src": "All players discard"}, {"_src": "one card."}, {"_src": "Then the round ends."}]}]
    ko = ["밤 단계", "모든 플레이어는 카드를 1장 버린다.", "그 뒤 라운드가 끝난다."]
    parts, score = split_by_source(ko, secs)
    assert parts == [ko[:1], ko[1:]] and tuple(score) == (0, 0, 1)


def test_unequal_count_falls_back_to_finer_cut_when_too_long(monkeypatch):
    """줄이 너무 많아 DP를 건너뛰어도 예전 규칙(줄 사이 넓은 곳에서 문장 끝이면 더 나눔)은 그대로 (리뷰 LOW)."""
    from app import typeset_slots as tc  # SPLIT_MAX_CELLS는 줄 자리 배치 모듈이 읽는다

    def ln(y, src):
        return {**_ln((12, y, 100, y + 4)), "_src": src}

    lay = {"lines": [ln(80, "First rule ends."), ln(86, "Second rule ends."),
                     ln(120, "After the gap ends."), ln(126, "Last line ends.")], "dividers_pt": [], "icons": []}
    ko = ["첫 규칙이다.", "둘째 규칙이다.", "넓은 틈 뒤 줄이다."]
    monkeypatch.setattr(tc, "SPLIT_MAX_CELLS", 0)
    secs, parts = tc._sections_and_parts(lay, RECT, ko, lay["lines"])
    assert len(secs) == 2 and parts == [ko[:1], ko[1:]]  # 예전 규칙 assign_lines: 아래 묶음부터 원문 줄 수만큼


def test_equal_count_keeps_order_when_translation_bolds_other_line():
    from app.typeset_compose import _sections_and_parts

    def ln(y, src):
        return {**_ln((12, y, 100, y + 4)), "_src": src}

    lay = {"lines": [ln(80, "Discard this card"), ln(86, "and exhaust it."),
                     ln(110, "<b>The Master Plan does not advance if...</b>"), ln(116, "During this round")],
           "dividers_pt": [[12, 100, 100, 101]], "icons": []}
    # 번역이 위 묶음의 낱말 줄 전체를 굵게, 머리 줄은 굵게 하지 않았다: 서식 수만 보면 굵은 줄이 구분선 아래로 간다
    ko = ["이 카드를 버리고", "<b>소진한다.</b>", "다음 경우 마스터 플랜은 진행되지 않는다...", "이번 라운드에"]
    secs, parts = _sections_and_parts(lay, RECT, ko, lay["lines"])
    assert parts == [ko[:2], ko[2:]]

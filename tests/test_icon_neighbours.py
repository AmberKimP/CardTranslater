"""이웃 아이콘 처리: 다른 줄을 건드리는 상자, 한 상자를 나눠 쓰는 이름, 세로 이웃 합치기·겹침 흡수.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_icons_1240.py: 1.24 ② 원문 확인: 위아래 아이콘 자동 합치기 금지(A1), 아이콘 아님 줄은 문제 아님(A3), 분홍은 문제 줄만(A4), 카드 칸 합치기·버튼 하나(A5), 문장만 원본 그대로(A6·A8), 자동으로 닫지 않음(A10), 칸 옮기기(A11), 뜻 열 없음(A13), 표시 크기 휠 무시(A14), 확정 실패 알림의 줄 번호가 먼저 + 그 줄로(A15).
"""

from __future__ import annotations

import json

from app import icons, service

from tests.test_icons import _add_run_partner, _project


def _scan_path(info):
    return info.game_dir / "work" / "icons" / "scan.json"


def _edit_scan(info, fn):
    sp = _scan_path(info)
    scan = json.loads(sp.read_text(encoding="utf-8"))
    fn(scan)
    sp.write_text(json.dumps(scan, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- A1: 위아래 아이콘을 자동으로 합치지 않는다
def test_crosses_other_line_catches_box_reaching_next_text_line():
    """찾은 상자 안에 다른 글 줄의 글자가 있으면(일본어 그림 카드 5쪽: 1줄 백합 문장 상자가 2줄 ‘加える’까지) 걸린다.
    상자 옆에만 글자가 있는 큰 아이콘, 아이콘 그림 속 작은 글씨는 걸리지 않는다."""
    em = 30.0
    line1 = [(x, 20, 24, 28, 400) for x in (10, 40, 70, 300, 330, 360)]  # 1줄 글자 (가운데 34)
    line2 = [(x, 80, 24, 28, 400) for x in (10, 40, 70, 300, 330, 360)]  # 2줄 글자 (가운데 94)
    comps = line1 + line2
    # 1줄 아이콘(x 100~200)인데 상자가 2줄까지 내려와 2줄 글자(x 120)를 감쌈
    reach = comps + [(120, 80, 24, 28, 400)]
    assert icons.crosses_other_line(reach, (100, 15, 200, 110), em, 34)
    # 한 줄 높이 상자: 괜찮음
    assert not icons.crosses_other_line(reach, (100, 15, 200, 52), em, 34)
    # 글 두 줄 왼쪽의 큰 아이콘: 상자 안에 글자가 없다
    assert not icons.crosses_other_line(comps, (100, 15, 200, 110), em, 34)
    # 아이콘 속 작은 글씨(상자 밖으로 이어지지 않는 높이 150): 다른 글 줄이 아니다
    label = comps + [(130, 140, 20, 20, 300), (155, 140, 20, 20, 300)]
    assert not icons.crosses_other_line(label, (100, 15, 200, 170), em, 34)


def test_named_tokens_sharing_one_box_are_both_unlocated():
    """일본어 그림 카드 6쪽: 2줄 crown_4·city 두 토큰이 1줄 사교 아이콘까지 감싼 같은 상자로 잡혔다. 같은 상자는 적어도 하나가
    틀렸으므로 둘 다 ‘위치 못 찾음’ (자리를 사람이 잡는다)."""
    a = icons.Occurrence("o1", "f", "k", 1, "본문", -1, "", png="a.png", box=[10, 0, 100, 90], named="crown_4", ti=1)
    b = icons.Occurrence("o2", "f", "k", 1, "본문", -1, "", png="b.png", box=[12, 2, 101, 90], named="city", ti=2)
    c = icons.Occurrence("o3", "f", "k", 1, "본문", 0, "", png="c.png", box=[200, 0, 260, 60], ti=0)
    icons._drop_shared_named([a, b, c])
    assert (a.box, a.png, b.box, b.png) == ([], "", [], "")
    assert a.reason == b.reason == icons.SHARED_BOX_REASON
    assert c.box == [200, 0, 260, 60] and c.png  # 다른 자리는 그대로


def _vertical_partner(info, fd, extra_box):
    """1쪽 원문을 ‘AB[[?]]\\n[[?]]CD’로: 둘째 자리(extra)는 아랫줄인데 그림·상자가 있다 (찾은 자리)."""
    host, extra = _add_run_partner(info, fd)
    p = fd / "extract" / "pages" / "page-001.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["regions"]["본문"]["source"] = "AB[[?]]\n[[?]]CD"
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

    def fix(scan):
        h = next(o for o in scan["occurrences"] if o["id"] == host)
        for o in scan["occurrences"]:
            if o["id"] == extra:
                o.update(line=2, order=1, png=h["png"], box=list(extra_box), reason="")
                scan["groups"].pop(o["group"], None)
                o["group"] = "g90"
                scan["groups"]["g90"] = {"rep": extra, "count": 1}
    _edit_scan(info, fix)
    return host, extra


def test_vertical_neighbour_is_never_suggested_or_merged_by_found_path(tmp_path):
    info, fd = _project(tmp_path, "vert", pages=1)
    work = info.game_dir / "work" / "icons"
    service.find_icons(info.dir, suggest=False)
    hb = service.icon_place(info.dir, icons.load_scan(work).occurrences[0].id)["box"]  # [300, 54, 384, 139]
    eb = [hb[2] + 6, hb[1] + 6, hb[2] + 86, hb[3] + 1]  # 아랫줄 자리 (그림이 작아 옆에 둠: 줄 번호로만 아랫줄)
    host, extra = _vertical_partner(info, fd, eb)
    part = icons.run_partners(info, work, host)
    assert part["boxed"] == [extra] and part["boxed_line"] == [] and part["other_line"] == [extra]
    # 위치 못 찾은 자리에 ‘아랫줄 아이콘에 포함됨’을 제안하지 않는다 (같은 줄일 때만)
    _edit_scan(info, lambda s: [o.update(png="", box=[]) for o in s["occurrences"] if o["id"] == host])
    assert service.icon_place(info.dir, host)["run_host"] == []
    # 사람이 상자를 다시 잡을 때: 아랫줄 자리를 반쯤 덮은 것만으로는 ‘한 세트로’ 후보가 아니다 (같은 줄은 0.4면 후보)
    half = [hb[0], hb[1], eb[0] + (eb[2] - eb[0]) // 2, hb[3]]
    r = service.set_icon_box(info.dir, host, half)
    assert r["run_unfound"] == [] and not r["run_vertical"]
    # 거의 다 감싸면 묻기는 하지만(사람이 고름) 위아래가 섞였다고 알린다 (화면의 기본 답은 ‘따로 있는 아이콘’)
    both = [hb[0], hb[1], eb[2] + 2, max(hb[3], eb[3]) + 2]
    r = service.set_icon_box(info.dir, host, both)
    assert r["run_unfound"] == [extra] and r["run_vertical"]
    # 묻기만 하고 합치지는 않았다
    rev = service.icon_review(info.dir)
    assert not next(g for g in rev["groups"] if g["occ"] == extra)["not_icon"]


# ---------------------------------------------------------------- 2A 표
def test_overlap_absorb_skips_other_line_slots():
    marks = [{"box": [0, 0, 10, 10], "occ": "o2", "row": 0}, {"box": [1, 1, 11, 11], "occ": "o3", "row": 1}]
    assert icons.overlapping_occ(marks, [0, 0, 10, 10], exclude="o1", row=0) == ["o2"]
    assert icons.overlapping_occ(marks, [0, 0, 10, 10], exclude="o1") == ["o2", "o3"]  # 줄을 모르면 예전처럼

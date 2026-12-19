"""눈에 보이는 결함: 라벨 테두리를 글자로 잡지 않기, 보호 영역에 걸친 획, 남은 획·테두리·겹친 아이콘 알리기."""

from types import SimpleNamespace as NS

import cv2
import numpy as np

from app import compose_check as cc
from app import erase, erase_text as et
from app.typeset_compose import even_label_heights, evened_regions

PAPER, RED = (238, 232, 214), (185, 90, 97)


def _label_card():
    """종이 위 빨간 라벨(가장자리에 밝은 테) + 흰 글자."""
    img = np.full((260, 900, 3), PAPER, np.uint8)
    cv2.rectangle(img, (208, 78), (692, 170), (252, 250, 245), -1)
    cv2.rectangle(img, (210, 80), (690, 168), RED, -1)
    for i in range(6):
        cv2.rectangle(img, (300 + 50 * i, 102), (330 + 50 * i, 146), (252, 251, 248), 8)
    return img


def test_label_rim_is_not_text():
    keep = np.zeros((260, 900), bool)
    keep[80:82, 260:420] = keep[166:168, 300:500] = keep[80:108, 210:214] = True  # 위·아래 테, 모서리 곡선
    keep[102:146, 300:330] = True
    et._drop_band_rim(keep, (210, 80, 690, 168))
    ys, xs = np.nonzero(keep)
    assert (xs.min(), ys.min(), xs.max(), ys.max()) == (300, 102, 329, 145)


def test_label_height_and_band_are_measured_from_letters():
    img = _label_card()
    box = (24, 24, 876, 236)
    tm = et.text_mask(img, box)
    lines = et.text_layout(img, tm, box)["lines"]
    assert len(lines) == 1 and 40 <= lines[0]["glyph_h"] <= 60
    x0, y0, x1, y1 = et.band_around(img, lines[0])
    assert abs(x0 - 210) <= 2 and abs(x1 - 691) <= 2 and abs(y0 - 80) <= 2 and abs(y1 - 169) <= 2


def test_outlined_letters_have_no_band():
    img = np.full((200, 600, 3), PAPER, np.uint8)
    for i in range(4):
        cv2.putText(img, "H", (60 + 110 * i, 130), cv2.FONT_HERSHEY_SIMPLEX, 3, (30, 30, 30), 22)
        cv2.putText(img, "H", (60 + 110 * i, 130), cv2.FONT_HERSHEY_SIMPLEX, 3, (250, 250, 250), 8)
    assert et.band_around(img, {"bbox": [60, 60, 450, 135], "glyph_h": 70, "stroke_color": "#1e1e1e"}) is None


def _tm(core):
    return NS(core=core, mask=core.copy())


def test_glyph_crossing_a_protected_corner_is_erased_whole():
    core = np.zeros((100, 200), bool)
    core[40:50, 20:120] = True  # 보호 영역에 30%만 걸친 획
    core[5:15, 5:25] = True  # 보호 영역 안의 카드 번호
    zone = np.zeros_like(core)
    zone[:60, :50] = True
    tm = _tm(core)
    tm.mask &= ~zone
    erase._erase_whole_glyphs(tm, zone, zone.copy(), [])
    assert tm.mask[40:50, 20:120].all() and not tm.mask[5:15, 5:25].any()
    tm = _tm(core)
    tm.mask &= ~zone
    erase._erase_whole_glyphs(tm, zone, zone.copy(), [(20, 38, 50, 52)])  # 원본 그대로 둘 아이콘 자리는 지킨다
    assert not tm.mask[40:50, 20:50].any()


def test_leftover_stroke_is_noticed():
    before = np.full((80, 200, 3), PAPER, np.uint8)
    before[20:60, 30:36] = before[20:26, 80:140] = (40, 42, 40)
    core = before.max(2) < 100
    line = {"bbox": [30, 20, 140, 60], "glyph_h": 40}
    clean = np.full_like(before, PAPER)
    half = clean.copy()
    half[20:24, 80:140] = (45, 45, 45)
    assert not et.leftover_strokes(before, clean, core, [line])
    assert et.leftover_strokes(before, half, core, [line])
    assert not et.leftover_strokes(before, half, core, [{**line, "keep": True}])


def test_line_kept_by_a_protected_area_is_not_leftover():
    img = np.full((80, 200, 3), PAPER, np.uint8)
    img[20:60, 30:140] = (40, 42, 40)
    line = {"bbox": [30, 20, 140, 60], "glyph_h": 40}
    core = img.max(2) < 100
    assert et.leftover_strokes(img, img, core, [line])
    assert not et.leftover_strokes(img, img, core, [{**line, "protected": True}])


def test_text_paired_with_the_card_number_line_is_noticed():
    number, text = {"bbox": [1, 1, 9, 9], "protected": True}, {"bbox": [1, 20, 90, 40]}
    assert erase._line_misplaced("プレイ時効果\n2", [number, text])
    assert not erase._line_misplaced("<c1>A-065</c1>\nプレイ時効果", [number, text])  # 카드 번호까지 읽은 원문
    assert not erase._line_misplaced("プレイ時効果", [text]) and not erase._line_misplaced(None, [number])
    reg = _reg()
    reg["erase"]["text_mask"]["misplaced"] = True
    assert cc.issues(reg, {"drawn": False}) == [cc.STATUS_MISPLACED]


def test_specks_do_not_hide_the_few_text_warning():
    src = "プレイ時効果\n[[coin]] [[coin]]"
    label = {"bbox": [0, 0, 250, 40], "glyph_h": 40}
    assert erase._lines_match(NS(src=src, lay={"lines": [label]}))
    assert not erase._lines_match(NS(src=src, lay={"lines": [{"bbox": [0, 0, 8, 8], "glyph_h": 8}]}))
    assert not erase._lines_match(NS(src=src, lay={"lines": [label, label]}))


def test_divider_is_dropped_before_a_short_label():
    """구분선 조각이 글 줄로 잡혀도, 원문 2줄에 맞출 때 짧은 이름표가 아니라 구분선을 뺀다."""
    rule = {"bbox": [79, 44, 1175, 61], "glyph_h": 14.0}
    label = {"bbox": [407, 225, 847, 272], "glyph_h": 46.0}
    text = {"bbox": [187, 671, 1060, 725], "glyph_h": 50.0}
    src = ["プレイ時効果", "すべてのプレイヤーは剣を得て進む"]
    assert et._extra_lines([rule, label, text], src, glyph_px=49.5) == [rule]


def test_frame_around_a_word_is_found():
    img = np.full((120, 400, 3), PAPER, np.uint8)
    cv2.rectangle(img, (40, 30), (140, 90), (40, 40, 40), 2)
    core = np.zeros((120, 400), bool)
    core[42:78, 55:62] = core[42:78, 100:125] = core[42:78, 170:300] = True
    img[core] = (40, 40, 40)
    line = {"bbox": [55, 42, 300, 78], "glyph_h": 36}
    (f,) = et.frames_around(img, core, line)
    assert abs(f[0] - 39) <= 2 and abs(f[2] - 142) <= 2
    img[20:100, 130:150] = PAPER  # 오른쪽 변이 없으면 테두리가 아니다
    assert et.frames_around(img, core, line) == []


# ---------------------------------------------------------------- 한글 넣은 뒤
def _reg(**layout):
    return {"name": "본문", "erase": {"text_mask": {"leftover": False}}, "text_layout": {"lines": [], **layout}}


def _rec(box, text="플레이 시 효과"):
    return {"drawn": True, "lines": [text], "line_boxes_pt": [box]}


def test_issues():
    band = _reg(lines=[{"band_pt": [60, 90, 118, 100]}])
    assert cc.issues(band, _rec([70, 92, 107, 98])) == []
    assert cc.issues(band, _rec([58, 92, 120, 98])) == [cc.STATUS_OUT_OF_LABEL]
    assert cc.issues(band, _rec([20, 120, 150, 126])) == []  # 다른 줄
    icon = "플레이[[coin]] 시 효과"
    on = [70, 92, 107, 98]
    assert cc.issues(band, _rec(on, icon)) == [cc.STATUS_ICON_TWICE]
    assert cc.issues(_reg(lines=band["text_layout"]["lines"], icons=[{"name": "coin"}]), _rec(on, icon)) == []
    assert cc.issues(band, _rec(on, "[[coin]] +2")) == []  # 아이콘만 있는 줄
    assert cc.issues(band, _rec([20, 120, 150, 126], icon)) == []  # 라벨이 아닌 글 줄: 글자와 함께 지워졌을 수 있다
    frame = _reg(frames_pt=[[56, 108, 73, 118]])
    assert cc.issues(frame, _rec([66, 110, 110, 116])) == [cc.STATUS_FRAME]
    assert cc.issues(frame, _rec([58, 110, 72, 116])) == [] == cc.issues(frame, _rec([75, 110, 120, 116]))
    left = _reg()
    left["erase"]["text_mask"]["leftover"] = True
    assert cc.issues(left, {"drawn": False}) == [cc.STATUS_STROKE_LEFT]
    assert cc.issues({"name": "옛 메타"}, _rec([0, 0, 9, 9], icon)) == []


def test_new_statuses_are_problems_on_screen_and_in_the_log():
    from app.qt.results import OK_STATUS, STATUS_TEXT
    from app.runlog import COMPOSE_PROBLEMS

    assert set(cc.STATUSES) <= set(STATUS_TEXT) & set(COMPOSE_PROBLEMS) and not set(cc.STATUSES) & OK_STATUS


def _meta(h, w, y=90.0):
    return {"regions": [{"name": "본문", "text_layout": {"lines": [
        {"bbox_pt": [60, y, 118, y + h], "glyph_h_pt": h, "cy_pt": y + h / 2, "weight": w, "stroke_color": "#b95a61",
         "align": "left"}]}}]}


def test_wrongly_measured_label_height_uses_other_pages(tmp_path):
    import json

    metas = {1: _meta(5.4, 0.13), 2: _meta(5.5, 0.1), 3: _meta(5.3, 0.13), 4: _meta(10.6, 0.04)}
    out = even_label_heights(metas)
    ln = out[4]["regions"][0]["text_layout"]["lines"][0]
    title = _meta(10.6, 0.04, y=20.0)["regions"][0]["text_layout"]["lines"]  # 라벨과 다른 높이에 있는 큰 제목은 그대로
    one = {1: {"regions": [{"name": "본문", "text_layout": {"lines": [
        *_meta(5, 0.13)["regions"][0]["text_layout"]["lines"], *_meta(5, 0.13)["regions"][0]["text_layout"]["lines"],
        *metas[4]["regions"][0]["text_layout"]["lines"]]}}]}}
    assert even_label_heights(one) is one  # 줄은 셋이어도 한 쪽뿐
    far = {1: metas[1], 2: metas[2], 3: metas[3], 4: {"regions": [{"name": "본문", "text_layout": {"lines": title}}]}}
    assert even_label_heights(far) is far
    assert ln["glyph_h_pt"] == 5.4 and ln["align"] == "center" and abs(ln["cy_pt"] - 95.3) < 1e-6
    assert out[1]["regions"][0] is metas[1]["regions"][0] and metas[4]["regions"][0]["text_layout"]["lines"][0]["glyph_h_pt"] == 10.6
    big = {**metas, 4: _meta(10.6, 0.13)}  # 획도 굵으면 정말 큰 라벨이다
    assert even_label_heights(big) is big
    assert even_label_heights({1: metas[1], 4: metas[4]})[4] is metas[4]  # 견줄 쪽이 모자람
    for p, m in metas.items():
        (tmp_path / f"page-{p:03d}.json").write_text(json.dumps(m), encoding="utf-8")
    assert evened_regions(tmp_path, 4) == out[4]["regions"] and evened_regions(tmp_path, 1) is None

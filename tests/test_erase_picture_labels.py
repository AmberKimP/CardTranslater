"""그림마다 이름표가 붙은 칸 (app.erase_picture): '工房 / 馬車 / 商館'처럼 그림 셋 아래에 짧은 이름표가 있고,
이름표 글자 밑에 어두운 그림자가 받쳐 있으며, 그 바로 위 그림 속에 글자처럼 줄지어 선 조각(문·바퀴)이 있다.

예전에는 그림자가 이름표 줄에 묶여 줄이 너무 높다고 빠지고, 그림 속 문 줄이 둘째 글 줄로 잡혀 그림을 지웠다
(일본어 그림 카드 1쪽). 합성 그림으로 본다.
"""

from __future__ import annotations

import cv2
import numpy as np

from app import erase_picture

W, H = 520, 240
BOX = (20, 20, 500, 220)
SOURCE = "ずれかを2つまで選択し実行する\n工房 / 馬車 / 商館"
SH_CY, SH_RY, FRAG = 188, 10, (192, 212)  # 예전 방식이면 문 줄을 둘째 줄로 잡고 이름표는 남기던 모양


def _art(seed: int = 0) -> np.ndarray:
    """연한 그림 배경: 그라데이션 + 비스듬한 밝은 띠 + 스캔 잡음."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    img = np.empty((H, W, 3), np.float32)
    img[..., 0] = 215 + 15 * np.sin(xx / 23.0) + 8 * np.cos(yy / 9.0)
    img[..., 1] = 205 + 14 * np.sin((xx + yy) / 17.0)
    img[..., 2] = 225 + 10 * np.cos(xx / 31.0)
    img[np.abs((xx - 2.0 * yy) % 90 - 45) < 9] += 20
    img += rng.normal(0, 3.0, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def _glyphs(ink: np.ndarray, x0: int, y0: int, n: int, size: int) -> None:
    """글자 비슷한 덩어리(ㅁ·ㅏ·ㅗ 모양) n개를 ink에 그린다."""
    for k in range(n):
        x = x0 + k * (size + 3)
        kind = k % 3
        if kind == 0:
            cv2.rectangle(ink, (x, y0), (x + size - 2, y0 + size - 1), 1, 2)
        elif kind == 1:
            cv2.line(ink, (x + 3, y0), (x + 3, y0 + size - 1), 1, 2)
            cv2.line(ink, (x + 3, y0 + size // 2), (x + size - 2, y0 + size // 2), 1, 2)
        else:
            cv2.line(ink, (x, y0 + size - 2), (x + size - 2, y0 + size - 2), 1, 2)
            cv2.line(ink, (x + size // 2 - 1, y0 + 1), (x + size // 2 - 1, y0 + size - 2), 1, 2)


def _card(sh_cy: int = SH_CY, sh_ry: int = SH_RY, frag: tuple = FRAG):
    """(그림, 문장 글자, 이름표 글자, 그림 속 문 조각, 그림 전체) 마스크.
    sh_cy·sh_ry: 이름표 밑 그림자의 세로 가운데·반높이, frag: 첫 이름표 왼쪽 아래 그림 조각 (y0, y1) (옆 문장(紋章) 끝)."""
    img = _art()
    sentence = np.zeros((H, W), np.uint8)
    _glyphs(sentence, 60, 30, 18, 15)
    picture = np.zeros((H, W), np.uint8)
    doors = np.zeros((H, W), np.uint8)
    for k, x in enumerate((50, 200, 350)):
        cv2.rectangle(picture, (x, 70), (x + 120, 158), 1, 2)  # 그림 테두리 (글자보다 훨씬 큼)
        cv2.line(picture, (x + 6, 84), (x + 114, 84), 1, 2)  # 지붕선
        if k > 0:  # 둘째·셋째 그림의 문 (글자 크기의 '∩' 넷, 아래 테두리와는 떨어져 있다)
            for j in range(4):
                dx = x + 30 + j * 18
                cv2.ellipse(doors, (dx + 6, 128), (6, 6), 0, 180, 360, 1, 3)
                cv2.line(doors, (dx, 128), (dx, 146), 1, 3)
                cv2.line(doors, (dx + 12, 128), (dx + 12, 146), 1, 3)
    for x in (180, 330):  # 그림 사이의 굵은 '/' 그림
        cv2.line(picture, (x + 14, 80), (x, 175), 1, 5)
    labels = np.zeros((H, W), np.uint8)
    shadow = np.zeros((H, W), np.uint8)
    for x in (50, 200, 350):
        lx = x + 40
        _glyphs(labels, lx, 168, 2, 18)
        cv2.ellipse(shadow, (lx + 19, sh_cy), (30, sh_ry), 0, 0, 360, 1, -1)  # 이름표 밑을 받친 어두운 그림자
    if frag:  # 그림자에 이어져 같은 줄로 묶이는 옆 그림 조각 (줄을 더 높게 만든다)
        cv2.rectangle(picture, (90 - 26, frag[0]), (90 - 14, frag[1]), 1, 3)
    labels_b, shadow_b = labels.astype(bool), shadow.astype(bool)
    glow = cv2.dilate(labels, np.ones((5, 5), np.uint8)).astype(bool) & ~labels_b
    img[shadow_b] = (90, 80, 85)
    img[glow] = (245, 245, 245)
    img[labels_b] = (50, 45, 48)
    sb = sentence.astype(bool)
    sg = cv2.dilate(sentence, np.ones((5, 5), np.uint8)).astype(bool) & ~sb
    img[sg] = (0.3 * img[sg] + 0.7 * 255).astype(np.uint8)
    img[sb] = (50, 45, 48)
    img[picture.astype(bool)] = (60, 50, 45)
    img[doors.astype(bool)] = (70, 55, 45)
    return img, sb, labels_b, doors.astype(bool), (picture | doors).astype(bool)


def _region(img):
    import app.erase_text as et

    tm = et.TextMask(np.zeros((H, W), bool), np.zeros((H, W), bool), True, 10.0, 15.0, [], [])
    return erase_picture.region_text_mask(img, BOX, None, tm, SOURCE, True)


def test_label_row_with_shadow_is_text():
    """이름표 밑 그림자가 줄을 높게 만들어도 이름표 줄은 글자 줄이다 (그림자는 줄에 딸린 그림자로 붙는다)."""
    img, _sentence, labels, _doors, _pic = _card()
    pic = erase_picture.picture_text_mask(img, BOX, expected_rows=2)
    assert pic is not None
    label_rows = [r for r in pic.rows if r["box"][1] >= 160]
    assert label_rows, [r["box"] for r in pic.rows]
    assert (pic.mask & labels).sum() >= 0.9 * labels.sum()


def test_list_line_keeps_picture_row_untouched():
    """원문 둘째 줄이 '/' 목록(조각 셋)이면 묶음이 셋인 이름표 줄을 맞추고, 그림 속 문 줄은 지우지 않는다."""
    img, sentence, labels, doors, picture = _card()
    pic, tm = _region(img)
    assert pic is not None
    assert len(pic.rows) == 2
    assert pic.rows[0]["box"][3] < 60 and pic.rows[1]["box"][1] >= 160
    assert (tm.mask & sentence).sum() >= 0.95 * sentence.sum()
    assert (tm.mask & labels).sum() >= 0.9 * labels.sum()
    assert not (tm.mask & doors).any()
    assert (tm.mask & picture).sum() <= 0.01 * picture.sum()


def test_list_segments_and_clusters():
    assert erase_picture._list_segments("工房 / 馬車 / 商館") == 3
    assert erase_picture._list_segments("工房／馬車") == 2
    assert erase_picture._list_segments("選択し実行") == 1
    assert erase_picture._list_segments("[[coin]] / 工房") == 1
    core = np.zeros((40, 300), bool)
    core[10:25, 10:40] = True
    core[10:25, 120:150] = True
    core[10:25, 250:280] = True
    core[30:31, 200:202] = True  # 티끌은 세지 않는다
    assert erase_picture._row_clusters({"core": core}, 15.0) == 3


def test_no_list_line_leaves_rows_alone():
    """원문에 '/' 목록 줄이 없으면 keep_list_rows는 아무것도 바꾸지 않는다."""
    img, *_ = _card()
    pic = erase_picture.picture_text_mask(img, BOX, expected_rows=2)
    assert erase_picture.keep_list_rows(pic, ["選択し実行する", "工房 馬車 商館"]) is pic


def test_misses_solid_glyphs_falls_back_when_picture_rows_catch_only_part_of_bold_letters():
    """그림 카드 3쪽 제목: 거친 무늬 명판 위 굵은 글자. 색으로 고른 글자는 거의 다 찾은 줄 안인데 그림 방식은 22%만 잡았다."""
    from types import SimpleNamespace

    import numpy as np

    from app.erase_picture import PictureText, _misses_solid_glyphs

    h, w = 100, 340
    color_core = np.zeros((h, w), bool)
    color_core[50:72, 40:300] = True  # 굵은 글자 줄 (색으로 고름)
    part = np.zeros((h, w), bool)
    part[50:72, 40:95] = True  # 그림 방식: 일부만
    empty = np.zeros((h, w), bool)

    def pic(core):
        return PictureText(core.copy(), core.copy(), empty, empty, 18.0, -1,
                           [{"box": (38, 51, 302, 72), "core": core, "under_icon": False}])

    assert _misses_solid_glyphs(pic(part), SimpleNamespace(core=color_core))
    assert not _misses_solid_glyphs(pic(color_core), SimpleNamespace(core=color_core))
    # 진짜 그림 배경: 색으로 고른 픽셀이 줄 밖 그림에 흩어져 있으면 그림 방식을 쓴다
    busy = color_core.copy()
    busy[0:45, :] = True
    assert not _misses_solid_glyphs(pic(part), SimpleNamespace(core=busy))


def test_misses_solid_glyphs_borderline_asks_whether_color_mask_is_kept():
    """영문 카드 1쪽 제목: 그림 방식이 굵은 글자를 꼭 절반(50%)만 잡아 그림 방식이 남았고, 채운 자리에 원래 글자가
    읽혔다. 절반~MISS_CORE_SHARE_KEPT 사이면 기존 방식이 색으로 고른 글자를 그대로 쓸 때(획 방식으로 바꾸지 않을 때)만
    기존 방식으로 간다. 묻는 함수가 없으면(사람이 그림 방식을 고름) 예전처럼 절반 기준만 본다."""
    from types import SimpleNamespace

    from app.erase_picture import MISS_CORE_SHARE_KEPT, PictureText, _miss_share, _misses_solid_glyphs

    h, w = 100, 340
    color_core = np.zeros((h, w), bool)
    color_core[50:72, 40:300] = True
    empty = np.zeros((h, w), bool)

    def pic(x1):
        core = np.zeros((h, w), bool)
        core[50:72, 40:x1] = True
        return PictureText(core.copy(), core.copy(), empty, empty, 18.0, -1,
                           [{"box": (38, 51, 302, 72), "core": core, "under_icon": False}])

    tm = SimpleNamespace(core=color_core)
    half = pic(170)  # 260px 중 130px = 꼭 50% (영문 카드 1쪽: 931/1862)
    assert _miss_share(half, tm) == 0.5
    asked = []

    def kept(v):
        return lambda: asked.append(v) or v

    assert _misses_solid_glyphs(half, tm, kept(True))  # 기존 방식이 색 글자를 쓴다: 기존 방식으로
    assert not _misses_solid_glyphs(half, tm, kept(False))  # 기존 방식도 획 방식으로 바꾼다: 그림 방식 그대로
    assert not _misses_solid_glyphs(half, tm, None)  # 사람이 그림 방식을 고름: 절반 기준만
    assert asked == [True, False]
    asked.clear()
    most = pic(40 + int(260 * (MISS_CORE_SHARE_KEPT + 0.05)))
    assert not _misses_solid_glyphs(most, tm, kept(True))  # 충분히 잡았다: 묻지도 않는다
    assert _misses_solid_glyphs(pic(95), tm, kept(False))  # 절반도 못 잡았다 (그림 카드 3쪽): 묻지 않고 기존 방식
    assert asked == []
    busy = color_core.copy()
    busy[0:45, :] = True  # 진짜 그림 배경: 색 픽셀이 줄 밖에 흩어짐
    assert _miss_share(half, SimpleNamespace(core=busy)) is None
    assert not _misses_solid_glyphs(half, SimpleNamespace(core=busy), kept(True)) and asked == []


def test_color_rows_that_match_the_source_win_over_a_partial_picture_mask(monkeypatch):
    """그림 위 굵은 흰 이름표: 그림 방식이 획 조각만 잡고, 색으로 고른 줄이 원문과 꼭 맞으면 색으로 고른 것을 쓴다."""
    from app import erase_picture as ep
    from app.erase_text import TextMask

    core = np.zeros((80, 300), bool)
    for i in range(4):  # 글자 넷 (높이 40px)
        core[20:60, 40 + 50 * i:80 + 50 * i] = True
    part = np.zeros_like(core)
    part[20:26, 40:80] = True
    pic = ep.PictureText(**{f.name: None for f in ep.PictureText.__dataclass_fields__.values()})
    pic.core, pic.mask, pic.rows, pic.glyph_px, pic.polarity = part, part, [{"box": (40, 20, 80, 26)}], 6.0, 1
    monkeypatch.setattr(ep, "picture_text_mask", lambda *a, **k: pic)
    sub = np.full((80, 300, 3), 200, np.uint8)
    sub[core] = 250

    def run(source, caught=part, color_kept=lambda: False):
        pic.core = caught
        tm = TextMask(core.copy(), core.copy(), True, 15.0, 40.0)
        got = ep.region_text_mask(sub, (0, 0, 300, 80), None, tm, source, True, color_kept)
        return got[0] is None, got[1].sure

    assert run("キマイラ") == (True, True)
    assert run("キマイラキマイラキマ")[1] is False  # 폭이 글자 수와 안 맞음
    assert run("キマイラ\nノーム")[1] is False  # 줄 수가 다름
    assert run("[[coin]]キマイラ")[1] is False  # 아이콘이 낀 줄
    core[58:60, 40:230] = True  # 이름표 테두리가 글자와 함께 잡힘: 쓰면 테두리까지 지워진다
    assert run("キマイラ")[1] is False
    core[58:60, 80:90] = core[58:60, 130:140] = core[58:60, 180:190] = False
    assert run("キマイラ", caught=core) == (False, False)  # 그림 방식이 잘 잡았으면 그대로
    assert run("キマイラ", color_kept=None)[1] is False  # 사람이 ‘복잡한 그림 배경’을 고름


def test_label_frame_of_another_colour_is_left_out(monkeypatch):
    """흰 글자와 초록 테두리가 함께 잡힌 이름표: 색으로 갈라 글자만 지운다. 글자도 같은 색이거나 원문과 안 맞으면 쓰지 않는다."""
    from app.erase_text import TextMask

    letters, frame = np.zeros((100, 300), bool), np.zeros((100, 300), bool)
    for i in range(4):
        letters[26:66, 40 + 50 * i:80 + 50 * i] = True
    frame[78:88, 10:290] = frame[20:78, 10:14] = frame[20:78, 286:290] = True
    core = letters | frame
    sub = np.full((100, 300, 3), 30, np.uint8)
    sub[letters], sub[frame] = (240, 240, 235), (90, 190, 100)
    grown = cv2.dilate(core.astype(np.uint8), np.ones((13, 13), np.uint8)).astype(bool)  # 글자와 테두리가 맞닿을 만큼
    strokes = letters.copy()
    strokes[:40] = False  # 그림 방식은 글자를 일부만 잡았다
    pic = erase_picture.PictureText(**{f: None for f in erase_picture.PictureText.__dataclass_fields__})
    pic.core, pic.mask, pic.rows, pic.glyph_px, pic.polarity = strokes, strokes, [{"box": (40, 40, 230, 66)}], 26.0, 1
    monkeypatch.setattr(erase_picture, "picture_text_mask", lambda *a, **k: pic)

    def run(text, picture=sub, core=core):
        tm = TextMask(grown.copy(), core.copy(), True, 15.0, 60.0)
        _pic, got = erase_picture.region_text_mask(picture, (0, 0, 300, 100), None, tm, text, True, lambda: False)
        assert (tm.core == core).all() and (tm.mask == grown).all()  # 받은 것은 바꾸지 않는다
        return got if got.sure else None

    got = run("キマイラ")
    assert got is not None and (got.core == letters).all() and got.glyph_px == 40
    assert got.mask[letters].all() and not (got.mask & frame).any()
    assert run("キマイラキマイラキマ") is None  # 폭이 글자 수와 안 맞음

    def painted(where, rgb):
        out = sub.copy()
        out[where] = rgb
        return out

    second = np.zeros_like(core)
    second[26:66, 90:130] = True
    assert run("キマイラ", painted(frame, (235, 235, 235))) is None  # 글자와 테두리가 같은 색
    assert run("キマイラ", painted(second, (90, 190, 100))) is None  # 색이 다른 글자가 테두리 색과 같음
    plain = run("キマイラ", painted(second, (90, 190, 100)), letters)  # 테두리 없이 글자 색만 다름: 빼는 글자 없이 모두
    assert plain is not None and (plain.core == letters).all()
    assert run("キマイラ", painted(second, (230, 60, 60))) is None  # 색이 셋
    art = np.zeros_like(core)
    art[72:92, 120:290] = True  # 한쪽에만 있는 넓은 그림: 글자를 감싸지 않는다
    assert run("キマイラ", painted(art, (90, 190, 100)), letters | art) is None
    closed = frame.copy()
    closed[10:20, 10:290] = True  # 네 변이 다 이어진 테두리: 가운데가 글자 상자 안이어도 테두리다
    shut = run("キマイラ", painted(closed, (90, 190, 100)), letters | closed)
    assert shut is not None and (shut.core == letters).all() and not (shut.mask & closed).any()
    pic.core = frame  # 그림 방식이 찾은 획이 테두리 쪽이면 글자가 어느 쪽인지 알 수 없다
    assert run("キマイラ") is None


def test_tall_letters_in_a_tight_one_line_region_are_kept():
    """영역을 한 줄 제목에 빠듯하게 그려 글자가 영역 높이의 0.6을 넘어도 글자로 본다 (그림 카드 1쪽 ‘에’·‘서’의 세로획).
    색이 다른 키 큰 그림과 줄 밖으로 나간 그림은 지우지 않는다."""
    def picture(extra):
        rng = np.random.default_rng(3)
        img = np.clip(30 + rng.normal(0, 3, (90, 400, 3)), 0, 255).astype(np.uint8)
        low, tall, art = (np.zeros((90, 400), np.uint8) for _ in range(3))
        for x in (60, 84, 108, 180):  # 낮은 글자 (21px)
            cv2.rectangle(low, (x, 30), (x + 16, 49), 1, 2)
        for x in (134, 164, 206):  # 키 큰 세로획 (27px, 영역 높이 40의 0.6보다 크다). 206은 되살린 획을 거쳐야 이웃이 둘
            cv2.line(tall, (x, 27), (x, 52), 1, 2)
        cv2.line(art, *extra, 1, 2)
        img[(low | tall).astype(bool)] = (230, 230, 215)
        return img, (low | tall).astype(bool), art.astype(bool)

    for ends, colour in ((((232, 27), (232, 52)), (230, 120, 60)), (((232, 10), (232, 80)), (230, 230, 215))):
        img, letters, art = picture(ends)
        img[art] = colour
        pic = erase_picture.picture_text_mask(img, (20, 24, 380, 64), expected_rows=1)
        assert pic is not None and len(pic.rows) == 1
        assert (pic.core & letters).sum() >= 0.97 * letters.sum()
        assert not (pic.mask & art).any()
        assert pic.rows[0]["box"][3] >= 53
    img, _letters, _art = picture(((216, 27), (216, 27)))
    joined = np.zeros((90, 400), np.uint8)
    cv2.rectangle(joined, (216, 27), (266, 52), 1, 2)  # 붙은 두 글자 (8쪽 ‘화국’): 폭이 낮은 글자의 2.2배를 넘는다
    img[joined.astype(bool)] = (230, 230, 215)
    pic = erase_picture.picture_text_mask(img, (20, 24, 380, 64), expected_rows=1)
    assert (pic.core & joined.astype(bool)).sum() >= 0.9 * joined.sum()


def test_bright_art_is_not_taken_for_dark_letters():
    """색으로 고른 것이 글자와 명암이 반대이거나 색이 제각각이면 배경 그림이다."""
    from types import SimpleNamespace

    from app.erase_picture import _color_like_letters

    core = np.zeros((40, 100), bool)
    core[10:30, 10:60] = True
    sub = np.full((40, 100, 3), 100, np.uint8)
    sub[core] = 240
    tm = SimpleNamespace(core=core, mask=core)
    assert _color_like_letters(sub, tm, 1) and not _color_like_letters(sub, tm, -1)
    sub[10:30, 10:30], sub[10:30, 30:45] = (250, 30, 30), (30, 250, 30)
    assert not _color_like_letters(sub, tm, 1)

"""글자 모양만 지우기 (텍스트 레이어가 없는 그림 카드). PRD 5.4.

영역 상자 전체를 덮지 않고 **글자 픽셀만** 찾아, 그 픽셀만 주변에 맞춰 채운다.

글자 찾기 (``text_mask``)
  1. 큰 중앙값 흐림(글자 획보다 넓은 창)을 배경으로 보고, 배경과 크게 다른 픽셀을 밝은 쪽·어두운 쪽으로 나눠
     덩어리로 묶는다. 흰 글자 + 검은 테두리 + 스테인드글라스 납선이 한 덩어리로 붙지 않게 하려는 것이다.
  2. 글자가 아닌 덩어리는 뺀다: 상자 밖으로 이어지는 것(그림·선), 상자만큼 큰 것(테두리), 긴 가로선(구분선),
     글자 크기의 3배를 넘는 것(테두리 곡선).
  3. 상자 배경이 고르면(종이·무늬) 남은 덩어리 중 주변이 바쁜 것(상자에 걸친 그림 조각)을 빼되, 주요 글자색과 같은
     것(획이 빽빽한 한자)은 되살린다. 배경이 그림이면 덩어리를 색으로 묶어 ‘가장 넓고 상자 밖에 드문 색’ 묶음만 글자로 본다.
  4. 글자에 붙은 테두리·그림자(배경과 조금 다른 픽셀)를 몇 px 넓혀 포함하고, 글자 속 닫힌 빈칸(코인 아이콘 속 등)을 채운다.

글자 상자로 좁히기 (``label_panel``)
  영역이 밝고 고른 글자 상자(흰 띠·흰 박스)보다 크게 잡혀 그림·테두리까지 걸치면, 글자 찾기·지우기·줄 재기를
  그 상자 안으로만 한다 (영역 위쪽의 그림·띠 밖 테두리를 글자로 읽지 않게). 상자가 영역 대부분이거나, 밝은 상자가
  아니거나(흰 글자 + 어두운 띠), 상자 모양이 아니면 그대로 둔다.

채우기 (``fill_text``) — 영역 설정 ``erase.mode``(카드별로 바꿀 수 있음)
  auto      배경을 보고 고름: 단색 -> solid, 무늬 -> pattern, 그림 -> inpaint (그림이면 ‘방식 확인’ 표시)
  solid     글자 자리를 주변 색(매끄러운 배경 추정)으로 덮음
  pattern   글자 자리를 주변 무늬로 이어 채움 (복원, 좁은 반경)
  rect_avg  글자 줄마다 사각형으로 지우고 사각형 둘레의 평균색으로 채움
  inpaint   글자 뒤 그림을 주변에서 유추해 채움 (복원, 넓은 반경)
numpy 배열만 다룬다(PDF·화면을 모름).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import NamedTuple

import cv2
import numpy as np

from app.erase_fill import _disk, channel_max

MODES = ("auto", "solid", "pattern", "rect_avg", "inpaint")
MODE_LABELS = {
    "auto": "자동 (배경 보고 고름)",
    "solid": "단색: 주변 색으로 덮기",
    "pattern": "무늬: 주변 무늬로 채우기",
    "rect_avg": "그림: 사각형 + 평균색",
    "inpaint": "그림: 뒤 그림 유추해 채우기",
    "picture": "복잡한 그림 배경: 획 모양으로 찾아 그림 결 따라 채우기",  # app.erase_picture. fill_text는 이 방식을 모른다: erase_page가 따로 채운다
}
STRONG = 60.0  # 배경과 이만큼(RGB 최대 채널) 다르면 글자 후보
WEAK = 30.0  # 글자에 붙은 테두리·그림자로 넓힐 때의 기준
GAP_MIN = 1.2  # 원문과 맞춘 줄 안에서 잉크가 이만큼(글자 높이 배) 넘게 비면 놓친 글자일 수 있다 (연한 회색 글자)
GAP_DIFF = 20.0  # 그 빈 곳에서 배경과 이만큼 다르면 글자로 본다 (줄 안이라 STRONG보다 낮게)
GAP_COLOR_TOL = 45.0  # 그리고 그 줄 글자색과 이만큼 안이어야 한다
MIN_PIECE = 6  # 이보다 작은(px) 덩어리는 글자로 세지 않는다
GROW_REACH = 9  # 글자에 붙은 테두리·그림자로 넓힐 수 있는 거리 (px)
OUTLINE_MAX = 12  # 영역 밖까지 따라가는 글자 테두리의 두께 (px)
EDGE_NEAR = 8  # 상자 위·아래 끝에서 이만큼(px) 안의 바깥 조각은 가장자리에 걸친 글자의 획일 수 있다
TRIM_KEEP = 0.8  # 끝 조각을 빼면 줄 폭이 원문 길이(글자 수 × 글자 높이)의 이만큼보다 짧아지면 빼지 않는다
COLOR_TOL = 45.0  # 같은 색으로 묶는 거리
BAND_THICK = 0.22  # 색 띠에 들어가는 가장 큰 원의 반지름은 띠 높이의 이 배보다 크다 (글자 획은 이보다 가늘다)
BOLD_WEIGHT = 0.13  # 획 두께 / 글자 높이가 이 이상이면 굵은 글자 (줄 하나만 있을 때)
BOLD_BAND = 0.12  # 양 끝에 ◆가 있는 색 띠 이름표: ◆를 빼고 재면 예전보다 가늘게 재지고, 띠 색도 글자로 번진다
BOLD_UNIFORM = 0.15  # 굵기가 고른 여러 줄: 가운데 값이 이 이상이어야 모두 굵은 글자 (기울인 작은 보통 글씨가 0.12~0.14)
BOLD_SPREAD = 0.2  # 줄 굵기의 (최대-최소)/가운데 값이 이보다 작으면 같은 굵기의 줄들로 본다
BOLD_STROKE_GAP = 1.25  # 굵기가 고르지 않을 때: 획 두께가 이 배 이상 벌어진 틈이 있으면 그 위 무리만 굵은 글자
BOLD_SAME_SIZE = 0.7  # 그리고 모든 줄 글자 높이가 기준 높이의 이 배 이상일 때만 (크기가 다른 줄이 섞이면 줄마다)


def _lum(a: np.ndarray) -> np.ndarray:
    return a @ np.array([0.299, 0.587, 0.114], np.float32)


PANEL_NARROW = True  # label_panel을 쓴다 (비교·되돌리기용 스위치)
PANEL_MIN_LUM = 170.0  # 이보다 밝은 상자만 (흰·크림색 글자 상자)
PANEL_COLOR_TOL = 40.0  # 상자 색과 이만큼 안이면 상자 바탕
PANEL_SHRINK = 0.10  # 상자가 영역보다 이만큼(넓이 비율) 넘게 작을 때만 좁힌다
PANEL_FILL = 0.85  # 가로·세로줄의 이만큼이 상자색이면 상자 몸통 (글자 자리는 구멍으로 메워 센다)
PANEL_EDGE_ROW = 0.4  # 몸통 위·아래로 이만큼 상자색인 줄(가장자리에 붙은 글자 줄, 굵은 글자 줄은 0.45쯤)까지 넓힌다 (그림 줄은 0~0.3)
PANEL_OUTSIDE_MAX = 0.35  # 빼는 부분에서 상자색이 이보다 많으면 좁히지 않는다 (흰 바탕 카드)
PANEL_MIN_AREA = 0.30  # 상자가 영역의 이만큼은 돼야 한다


def label_panel(img: np.ndarray, box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """영역 box 안의 밝고 고른 글자 상자. 영역이 상자보다 눈에 띄게 크면 상자 사각형을, 아니면 box 그대로."""
    if not PANEL_NARROW:
        return box
    x0, y0, x1, y1 = (int(v) for v in box)
    H, W = img.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    sub = img[y0:y1, x0:x1].astype(np.float32)
    h, w = sub.shape[:2]
    if h < 12 or w < 12:
        return box
    lum = _lum(sub)
    light = lum >= np.percentile(lum, 55)
    paper = np.median(sub[light], axis=0)
    if float(_lum(paper[None, :])[0]) < PANEL_MIN_LUM:
        return box  # 어두운 띠(흰 글자) 등: 그대로
    near_raw = channel_max(np.abs(sub - paper)) < PANEL_COLOR_TOL  # 아래 가장자리 줄 넓히기에서도 쓴다
    near = near_raw.astype(np.uint8)
    k = max(3, int(min(h, w) * 0.08)) | 1  # 글자 사이 틈을 잇는다 (상자 밖 그림과는 잇지 않을 만큼)
    near = cv2.morphologyEx(near, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    n, lab, st, _c = cv2.connectedComponentsWithStats(near, connectivity=4)
    if n <= 1:
        return box
    i = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    comp = (lab == i).astype(np.uint8)
    # 글자 자리(구멍)를 메운다: 덩어리 바깥에서 채워 나가 닿지 않는 곳이 구멍
    pad = np.pad(1 - comp, 1, constant_values=1)
    ff = pad.copy()
    cv2.floodFill(ff, np.zeros((ff.shape[0] + 2, ff.shape[1] + 2), np.uint8), (0, 0), 2)
    filled = comp | (ff[1:-1, 1:-1] == 1).astype(np.uint8)
    # 상자 몸통: 가로줄의 대부분(PANEL_FILL)이 상자인 줄들의 가장 긴 연속 구간, 그 안에서 같은 방법으로 세로줄
    # (상자에 붙은 밝은 그림 조각·띠 밖 테두리는 줄의 일부만 차지하므로 빠진다)
    def longest(good: np.ndarray) -> tuple[int, int] | None:
        best, start = None, None
        for j, g in enumerate(list(good) + [False]):
            if g and start is None:
                start = j
            elif not g and start is not None:
                if best is None or j - start > best[1] - best[0]:
                    best = (start, j)
                start = None
        return best
    rows = longest(filled.mean(axis=1) >= PANEL_FILL)
    if rows is None:
        return box
    cols = longest(filled[rows[0]:rows[1]].mean(axis=0) >= PANEL_FILL)
    if cols is None:
        return box
    px0, py0, px1, py1 = cols[0], rows[0], cols[1], rows[1]
    # 상자 위·아래 끝에 붙은 글자 줄은 구멍이 닫히지 않아 몸통에서 빠질 수 있다: 상자색이 절반 넘는 줄까지 넓힌다
    row_paper = np.convolve(near_raw[:, px0:px1].mean(axis=1), np.ones(3) / 3, mode="same")  # 3줄 평균 (굵은 글자 한 줄에서 멈추지 않게)
    ny0, ny1 = py0, py1
    while ny0 > 0 and row_paper[ny0 - 1] >= PANEL_EDGE_ROW:
        ny0 -= 1
    while ny1 < h and row_paper[ny1] >= PANEL_EDGE_ROW:
        ny1 += 1
    need = max(3, int(0.15 * (py1 - py0)))  # 글자 줄 하나쯤 늘 때만 (띠 가장자리 번짐 한두 줄은 넣지 않는다)
    if py0 - ny0 >= need:
        py0 = ny0
    if ny1 - py1 >= need:
        py1 = ny1
    if (px1 - px0) * (py1 - py0) < PANEL_MIN_AREA * h * w:
        return box
    if (px1 - px0) * (py1 - py0) > (1 - PANEL_SHRINK) * h * w:
        return box  # 영역이 이미 상자에 맞다
    # 안전장치: 빼는 부분(영역 - 상자)이 대부분 상자색이면(흰 바탕 카드 등) 상자를 잘못 고른 것일 수 있다: 그대로
    out = np.ones((h, w), bool)
    out[py0:py1, px0:px1] = False
    if float(near_raw[out].mean()) > PANEL_OUTSIDE_MAX:
        return box
    m = 0  # 여유를 두면 띠 가장자리(테두리)를 글자 줄로 읽는다 (몸통은 이미 글자 줄을 다 품는다)
    return (x0 + max(0, px0 - m), y0 + max(0, py0 - m), x0 + min(w, px1 + m), y0 + min(h, py1 + m))


def paint_outside(img: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """box(글자 상자) 밖을 상자 바탕색으로 칠한 사본: 글자 찾기의 바탕 추정(넓은 창)에 상자 밖 테두리·그림이 섞이지
    않게 한다 (얇은 띠 위 글자가 띠 가장자리와 한 덩어리로 붙어 ‘상자 밖 그림’으로 빠지는 것을 막는다)."""
    x0, y0, x1, y1 = (int(v) for v in box)
    inside = img[y0:y1, x0:x1].astype(np.float32)
    lum = _lum(inside)
    paper = np.median(inside[lum >= np.percentile(lum, 55)], axis=0)
    out = np.empty_like(img)
    out[...] = paper.astype(img.dtype)
    out[y0:y1, x0:x1] = img[y0:y1, x0:x1]
    return out


def _local_std(lum: np.ndarray, k: int = 15) -> np.ndarray:
    m1 = cv2.blur(lum, (k, k))
    m2 = cv2.blur(lum * lum, (k, k))
    return np.sqrt(np.maximum(m2 - m1 * m1, 0))


@dataclass
class TextMask:
    mask: np.ndarray  # 지울 픽셀 (글자 + 테두리 + 닫힌 빈칸)
    core: np.ndarray  # 글자로 고른 덩어리 (넓히기 전)
    busy: bool  # 상자 배경이 그림(바쁨)인가
    texture: float  # 상자 배경의 국소 표준편차 중앙값
    glyph_px: float = 0.0  # 글자 크기 추정 (px)
    notes: list[str] = field(default_factory=list)
    dividers: list[tuple[int, int, int, int]] = field(default_factory=list)  # 남긴 가로 구분선 (x0,y0,x1,y1)
    ornaments: list[tuple[int, int, int, int]] = field(default_factory=list)  # 남긴 이름표 띠 양 끝 장식 상자
    sure: bool = False  # 찾은 줄이 원문과 꼭 맞음: 배경이 그림이어도 다른 방식으로 바꾸지 않는다 (erase_picture)


class _Piece(NamedTuple):
    """배경과 크게 다른 덩어리 하나. 마스크는 덩어리 상자만큼만 둔다: 조각이 수백 개라 영역 크기로 두면 조각마다
    영역 전체를 훑게 된다 (지우기 시간의 대부분이었다)."""
    mask: np.ndarray  # h×w bool (덩어리 상자에 꼭 맞음)
    x: int  # 상자 왼쪽 위 (영역 그림 좌표)
    y: int
    color: np.ndarray  # 평균색
    area: int
    edge: bool = False  # 위·아래 가장자리에 걸쳤지만 글자로 받아들인 것

    @property
    def w(self) -> int:
        return self.mask.shape[1]

    @property
    def h(self) -> int:
        return self.mask.shape[0]

    @property
    def size(self) -> int:
        return max(self.w, self.h)

    @property
    def x1(self) -> int:  # 마지막 열 (포함)
        return self.x + self.w - 1

    @property
    def y1(self) -> int:  # 마지막 줄 (포함)
        return self.y + self.h - 1

    @property
    def window(self) -> tuple[slice, slice]:
        return np.s_[self.y:self.y + self.h, self.x:self.x + self.w]


def _around(c: _Piece, shape: tuple, outer: int, inner: int = 0) -> tuple[tuple[slice, slice], np.ndarray]:
    """덩어리를 outer px 넓힌 자리 (inner가 있으면 inner px 넓힌 자리를 뺀 고리). (영역 그림에서의 창, 창 크기 bool)"""
    top, left = min(outer, c.y), min(outer, c.x)
    win = np.s_[c.y - top:min(shape[0], c.y + c.h + outer), c.x - left:min(shape[1], c.x + c.w + outer)]
    m = np.zeros((win[0].stop - win[0].start, win[1].stop - win[1].start), np.uint8)
    m[top:top + c.h, left:left + c.w] = c.mask
    ring = cv2.dilate(m, _disk(outer)).astype(bool)
    if inner:
        ring &= ~cv2.dilate(m, _disk(inner)).astype(bool)
    return win, ring


def _ground_edge(I: np.ndarray, D: np.ndarray, c: _Piece, glyph: float) -> bool:
    """글자보다 큰 덩어리가 더 넓은 같은 색 바탕의 끝자락인가. 색 띠가 배경 창보다 조금 높으면 띠 가운데는 배경이 띠 색이고
    끝만 배경과 달라, 띠 끝이 초승달 모양 글자로 잡혔다. 글자 바로 곁에는 배경으로 본 글자색 픽셀이 없다."""
    if not glyph or c.size <= 1.2 * glyph:
        return False
    win, ring = _around(c, I.shape, 3)
    top, left = c.y - win[0].start, c.x - win[1].start
    ring[top:top + c.h, left:left + c.w] &= ~c.mask
    same = ring & (D[win] <= STRONG) & (np.abs(I[win] - c.color).max(axis=2) < COLOR_TOL)
    return float(same.sum()) >= 0.25 * float(ring.sum())


def _outlined(I: np.ndarray, c: _Piece) -> bool:
    """덩어리 둘레(2~4px 고리)가 고른 한 색이고 덩어리 색과 크게 다르면 테두리 두른 글자 획."""
    win, ring = _around(c, I.shape, 4, 1)
    if ring.sum() < 20:
        return False
    rp = I[win][ring]
    med = np.median(rp, axis=0)
    coherent = float((np.abs(rp - med).max(axis=1) < COLOR_TOL).mean())
    if coherent < 0.6 or float(np.abs(med - c.color).max()) < 100:
        return False
    # 글자 테두리는 흰 글자 + 어두운 테두리(또는 그 반대)다. 납선에 둘러싸인 색유리 조각은 빼다
    col = np.asarray(c.color)
    light_on_dark = col.min() >= 190 and med.max() <= 110
    dark_on_light = col.max() <= 80 and med.min() >= 170
    return bool(light_on_dark or dark_on_light)


def text_mask(img: np.ndarray, box: tuple[int, int, int, int], protect: np.ndarray | None = None,
              size_box: tuple[int, int, int, int] | None = None) -> TextMask:
    """_text_mask로 글자를 찾는다. 거의 찾지 못하면(영역의 1% 미만) 영역 밖을 종이색으로 칠하고 한 번 더: 획이 아주 굵은 제목이 그림 바로
    밑에 붙으면 배경을 재는 창이 획과 그림으로 가득 차 글자가 배경으로 보였다. 한 줄로 늘어선 같은 색 조각일 때만 받는다."""
    tm = _text_mask(img, box, protect, size_box)
    found = int(tm.core.sum())
    if tm.busy or found >= 0.01 * max(1, (box[2] - box[0]) * (box[3] - box[1])):
        return tm
    plain = paint_outside(img, box)
    if np.mean(np.abs(plain.astype(np.int16) - img).max(axis=2) > WEAK) < 0.02:  # 밖이 이미 종이색: 다시 찾아도 같다
        return tm
    again = _text_mask(plain, box, protect, size_box)
    if again.busy or again.core.sum() <= 3 * found:
        return tm
    n, lab, st, _ = cv2.connectedComponentsWithStats(again.core.astype(np.uint8), connectivity=8)
    f = img.astype(np.float32)
    items = [_Piece(lab[y:y + h, x:x + w] == i, x, y, f[lab == i].mean(axis=0), a)
             for i, (x, y, w, h, a) in enumerate(st.tolist()) if i and a >= 20]
    ink = np.median(f[again.core], axis=0)
    same = [c for c in items if np.abs(c.color - ink).max() < COLOR_TOL]
    area = sum(c.area for c in same)
    if not same or np.median([c.h for c in same]) < 30:  # 큰 제목만: 작은 점은 그림의 점무늬일 수 있다
        return tm
    if area < 0.9 * again.core.sum() or _text_row_group([{"items": same, "area": area}], box) is None:
        return tm
    again.notes.append("그림에 붙은 굵은 글자를 다시 찾음")
    return again


def _text_mask(img: np.ndarray, box: tuple[int, int, int, int], protect: np.ndarray | None = None,
               size_box: tuple[int, int, int, int] | None = None) -> TextMask:
    """img(H×W×3 uint8, 상자 둘레에 여유가 있는 자른 그림) 안 box(x0,y0,x1,y1)의 글자 픽셀.
    size_box: 크기 기준(너무 큰 덩어리·배경 창 크기)에 쓸 상자. 영역을 글자 상자(label_panel)로 좁혀 찾을 때 원래 영역을
    넘긴다 (좁힌 상자 높이로 재면 그림에 붙은 큰 글자를 ‘큰 그림’으로 잘못 뺀다)."""
    x0, y0, x1, y1 = box
    H, W = img.shape[:2]
    sb = size_box or box
    bw, bh = max(1, sb[2] - sb[0]), max(1, sb[3] - sb[1])
    I = img.astype(np.float32)
    k = int(max(31, min(81, bh * 0.6))) | 1  # 글자 획보다 넓은 창
    med = np.dstack([cv2.medianBlur(np.ascontiguousarray(img[..., c]), k) for c in range(3)]).astype(np.float32)
    D = channel_max(np.abs(I - med))
    bands = _band_backgrounds(I, med, D, bw, bh)  # med의 띠 안을 띠 색으로 바꾼다
    D = channel_max(np.abs(I - med))
    lum, lmed = _lum(I), _lum(med)
    inbox = np.zeros((H, W), bool)
    inbox[max(0, y0):y1, max(0, x0):x1] = True
    strong_all = D > STRONG
    near = cv2.dilate(strong_all.astype(np.uint8), _disk(4)).astype(bool)
    sel = inbox & ~near
    texture = float(np.median(_local_std(lum)[sel])) if sel.sum() > 50 else 99.0
    busy = texture >= 8.0

    # inbox는 가장자리에 걸친 글자만큼 넓어진다
    cands, lines = _glyph_candidates(I, lum, lmed, strong_all, inbox, busy, box, bw, bh)
    cands, glyph, dividers = _drop_divider_parts(cands, lines, box)

    notes: list[str] = []
    if not busy:
        paper = np.median(I[sel], axis=0) if sel.sum() > 50 else None
        if paper is not None:  # 종이색 조각은 그림 사이로 보이는 종이일 수 있어 그대로 둔다 (빼면 아이콘 조각의 줄 짝이 바뀐다)
            cands = [c for c in cands if np.abs(c.color - paper).max() <= STRONG or not _ground_edge(I, D, c, glyph)]
        keep = _keep_paper_glyphs(I, cands, glyph, near, lum, lmed, texture, sel, strong_all, inbox, box)
    else:
        keep = _keep_picture_glyphs(I, cands, inbox, box, notes)
    ornaments = _fill_band_glyphs(keep, bands, I, inbox)
    grown = _grow_text_mask(keep, D, inbox, busy, bw, bh, protect, glyph)
    if busy:
        more = _outline_outside(I, keep, grown, inbox)
        grown |= more if protect is None else more & ~protect
    elif paper is not None:
        grown &= ~_edge_frame(I, paper, keep, inbox)
    return TextMask(grown, keep, busy, texture, glyph, notes, dividers, ornaments)


def _band_backgrounds(I: np.ndarray, med: np.ndarray, D: np.ndarray, bw: int, bh: int) -> list:
    """색 라벨 띠(가로로 길고 속이 찬 덩어리) 안은 띠 색을 배경으로 본다: 넓은 창의 중앙값은 종이색이라
    띠 위 흰 글자가 배경과 다르게 보이지 않는다. med의 띠 안을 띠 색으로 바꾸고 찾은 띠 [(상자, 띠 색)]를 돌려준다
    (text_mask가 띠 위 글자를 빠짐없이 채운다)."""
    H, W = I.shape[:2]
    bands: list = []  # 찾은 색 라벨 띠 [(상자, 띠 색)] (아래에서 띠 위 글자를 빠짐없이 채운다)
    for pol in (1, -1):
        sl = ((D > STRONG) & (np.sign(_lum(I) - _lum(med)) == pol)).astype(np.uint8)
        n_, lab_, st_, _c = cv2.connectedComponentsWithStats(sl, connectivity=8)
        means_ = None  # 덩어리 평균 색 (띠를 찾았을 때 한 번만 잰다)
        for i in range(1, n_):
            x, y, w, h, a_ = (int(v) for v in st_[i])
            # 폭은 영역의 15%부터: 넓은 영역 안의 작은 이름표 띠(‘常時効果’)도 띠로 본다 (25%면 띠를 못 찾아 넓은 창의
            # 종이색을 배경으로 봐 흰 글자 앞쪽이 덜 지워졌다 — 4·5·8쪽)
            if not (w > 0.15 * bw and w > 3 * h and h < 0.2 * bh and h >= 12 and a_ >= 0.25 * w * h):
                continue
            if a_ < 0.6 * w * h:
                # 글자를 구멍으로 품은 띠(빨간 ‘プレイ時効果’): 구멍을 메우면 거의 꽉 찬다 (가는 테두리선만 있는 상자는 위에서 빠진다)
                patch = (lab_[y:y + h, x:x + w] == i).astype(np.uint8)
                flood = np.pad(patch, 1)
                cv2.floodFill(flood, None, (0, 0), 1)
                holes = flood[1:-1, 1:-1] == 0
                if (patch.sum() + holes.sum()) < 0.75 * w * h:
                    # 획뿐인 덩어리(옆 글자와 붙은 낱말 조각)는 띠가 아니다: 띠로 보면 글자색이 배경이 되어 그 자리 글자가 남는다
                    # (가운데가 배경으로 잡혀 테두리만 남은 띠는 위아래 끝이 모두 곧게 이어진다)
                    thick = cv2.distanceTransform(np.pad(patch, 1), cv2.DIST_L2, 5).max()
                    edges = min(patch[:3].any(axis=0).mean(), patch[-3:].any(axis=0).mean())
                    if a_ < 0.4 * w * h or (thick <= BAND_THICK * h and edges < 0.8):
                        continue
            comp = lab_ == i
            fill = np.median(I[comp], axis=0)
            bx0, by0, bx1, by1 = x, y, x + w, y + h
            # 글자에 갈려 위·아래로 떨어진 같은 색 띠 조각을 붙인다 (띠 위 글자 줄 전체를 띠 색 배경으로).
            # 덩어리 평균 색은 한 번에 잰다 (덩어리마다 그림 전체를 훑으면 쪽 하나에 몇 분이 걸렸다)
            if means_ is None:
                cnt = np.maximum(np.bincount(lab_.ravel(), minlength=n_), 1)
                means_ = np.stack([np.bincount(lab_.ravel(), weights=I[..., c].ravel(), minlength=n_) / cnt
                                   for c in range(3)], axis=1)
            for j in range(1, n_):
                if j == i:
                    continue
                xj, yj, wj, hj, aj = (int(v) for v in st_[j])
                # 처음 찾은 띠 상자(x, y, w, h)를 기준으로 잰다: 커지는 상자로 재면 진한 띠 아래 본문 줄까지 줄줄이
                # 붙어 종이를 띠 색으로 칠했다. 조각은 띠 모양(띠 폭의 30% 이상, 높이의 2배 이상 넓음)만
                ov = min(x + w, xj + wj) - max(x, xj)
                gap = max(yj - (y + h), y - (yj + hj))
                if (aj >= 30 and ov >= 0.6 * wj and gap <= h and hj <= h and wj >= 0.3 * w and wj >= 2 * hj
                        and np.abs(means_[j] - fill).max() < 40
                        and max(by1, yj + hj) - min(by0, yj) <= 3 * h):
                    bx0, by0, bx1, by1 = min(bx0, xj), min(by0, yj), max(bx1, xj + wj), max(by1, yj + hj)
            inside = np.zeros((H, W), bool)
            inside[by0:by1, bx0:bx1] = True
            med[inside] = fill
            bands.append(((bx0, by0, bx1, by1), fill))
    return bands


def _mirrored(comp: np.ndarray, rows: np.ndarray) -> bool:
    """장식 줄(rows 행)에 붙은 무늬가 좌우 대칭인가. 줄에 닿은 글자(y·p·g)는 대칭이 아니다."""
    rest = comp.copy()
    rest[max(0, rows[0] - 1):rows[-1] + 2] = False
    cols = rest.sum(axis=0).astype(np.float32)[None]
    if cols.sum() < max(MIN_PIECE, 0.15 * comp.sum()):
        return True  # 무늬 없는 줄 (스캔이 기울어 조금 어긋난 픽셀뿐)
    k = int(max(3, 0.02 * cols.shape[1])) | 1  # 스캔이 조금 어긋난 것은 봐준다
    cols = cv2.blur(cols, (k, 1))
    return float(np.minimum(cols, cols[:, ::-1]).sum()) >= 0.6 * float(cols.sum())


def _glyph_candidates(I: np.ndarray, lum: np.ndarray, lmed: np.ndarray, strong_all: np.ndarray, inbox: np.ndarray,
                      busy: bool, box: tuple[int, int, int, int], bw: int, bh: int):
    """배경과 크게 다른 덩어리 중 글자 후보 (cands, lines).
    cands [_Piece], lines: 가로 구분선 [(세로 중심, 두께, 상자)]. 가장자리에 걸친 글자만큼 inbox를 넓힌다."""
    x0, y0, x1, y1 = box
    H, W = I.shape[:2]
    cands: list[_Piece] = []
    edge_boxes: list = []  # 위·아래 가장자리에 걸쳐 글자로 받아들인 덩어리들의 상자와 가장자리 (t|b)
    outside_near: list = []  # 상자 바로 밖의 작은 조각 (가장자리 글자 옆이면 글자 획)
    lines = []  # 가로 구분선의 (세로 중심, 두께): 선 사이의 장식(◆)도 남긴다
    ornate: list = []  # 무늬가 달린 긴 장식 줄 상자
    for pol in (1, -1):
        strong = (strong_all & (np.sign(lum - lmed) == pol)).astype(np.uint8)
        n, lab, st, _ = cv2.connectedComponentsWithStats(strong, connectivity=8)
        for i in range(1, n):
            x, y, w, h, a = (int(v) for v in st[i])
            if a < MIN_PIECE:
                continue
            if not busy and w > 0.25 * bw and w > 4 * h and h < 0.15 * bh and a >= 0.45 * w * h:  # 종이 위 가로 구분선 (그림 위의 긴 'ー'는 글자)
                lines.append((y + h / 2, h, (x, y, x + w, y + h)))
                continue
            if w > 0.6 * bw or h > 0.8 * bh:  # 테두리·큰 그림
                if not busy and w > 8 * h and (h < 0.15 * bh or w > 15 * h):  # 제목만 두른 낮은 영역에서는 무늬가 영역 높이의 15%를 넘는다
                    # 가운데에 무늬가 달린 가는 장식 줄(‘◇──▽──◇’): 줄이 몰린 행은 얇다 (글을 감싼 상자는 위·아래로 떨어져 있다)
                    full = np.nonzero((lab[y:y + h, x:x + w] == i).mean(axis=1) >= 0.5)[0]
                    if len(full) and full[-1] - full[0] < max(4, 0.4 * h) and _mirrored(lab[y:y + h, x:x + w] == i, full):
                        ornate.append((x, y, x + w, y + h))
                continue
            win = np.s_[y:y + h, x:x + w]
            comp = lab[win] == i
            piece = _Piece(comp, x, y, I[win][comp].mean(axis=0), a)
            out_frac = (comp & ~inbox[win]).sum() / a
            if out_frac > 0.03:  # 상자 밖으로 이어지는 그림·선
                # 영역을 글자에 조금 빠듯하게 그려 위·아래 가장자리에 걸친 글자 조각: 대부분 안에 있고 글자 크기이면
                # 글자로 보고 상자를 그만큼 넓힌다 (좌우로 걸친 것·큰 것은 그림·테두리로 두고 그대로 뺀다)
                edge = (y < y0 <= y + h or y < y1 <= y + h) and x >= x0 and x + w <= x1
                if not (edge and out_frac <= 0.6 and h <= 0.5 * bh and w <= 0.2 * bw):
                    # 상자 바로 밖(EDGE_NEAR px 안)의 작은 조각: 가장자리에 걸친 글자 옆이면 아래에서 그 글자의 획으로 본다
                    near_top = y + h <= y0 and y0 - (y + h) <= EDGE_NEAR
                    near_bot = y >= y1 and y - y1 <= EDGE_NEAR
                    if (near_top or near_bot) and x >= x0 and x + w <= x1 and h <= 0.1 * bh and w <= 0.1 * bw:
                        outside_near.append((piece, "t" if near_top else "b"))
                    continue
                inbox[max(0, y - 2):min(H, y + h + 2), max(0, x - 2):min(W, x + w + 2)] = True
                piece = piece._replace(edge=True)
                edge_boxes.append(((x, y, x + w, y + h), "t" if y < y0 <= y + h else "b"))
            cands.append(piece)
    # 영역을 글자 위 끝에 빠듯하게 그려 획 하나(‘こ’·‘に’의 윗 획)가 통째로 상자 밖에 떨어진 것: 같은 가장자리에 걸친
    # 글자 바로 옆이면 그 글자의 획으로 보고 지운다 (4쪽 작은 제목에 짧은 가로줄 자국이 남던 것)
    for piece, side in outside_near:
        cx0, cy0, cx1, cy1 = piece.x, piece.y, piece.x + piece.w, piece.y + piece.h
        ref = [b for b, s in edge_boxes if s == side and b[0] - (b[3] - b[1]) <= cx1 and cx0 <= b[2] + (b[3] - b[1])]
        if not ref:
            continue
        inbox[max(0, cy0 - 2):min(H, cy1 + 2), max(0, cx0 - 2):min(W, cx1 + 2)] = True
        cands.append(piece._replace(edge=True))
    # 장식 줄 높이 안에 든 작은 조각(양 끝 ◇, 가운데 무늬의 안쪽)은 그 장식이다
    # 글자 크기인 것은 장식 줄에 바짝 붙은 제목이다
    big = 0.6 * float(np.percentile([c.h for c in cands], 75)) if cands else 0.0
    def ornament(c, b) -> bool:
        near = max(4, 0.6 * c.h)
        if c.y > b[3] + near or c.y1 < b[1] - near or c.x1 < b[0] - 2 * c.w or c.x > b[2] + 2 * c.w:
            return False
        if c.y >= b[1] - 4 and c.y1 <= b[3] + 4:
            return True
        mid = (c.x + c.x1) / 2  # 줄 위아래로 나온 무늬는 가운데나 양 끝에 있다
        return abs(mid - (b[0] + b[2]) / 2) <= 0.03 * (b[2] - b[0]) or min(abs(mid - b[0]), abs(mid - b[2])) <= 2 * c.w

    cands = [c for c in cands if c.h >= big or not any(ornament(c, b) for b in ornate)]
    return cands, lines


def _drop_divider_parts(cands: list, lines: list, box: tuple[int, int, int, int]):
    """구분선을 가려 남기고(dividers), 구분선 위 장식·너무 큰 덩어리를 후보에서 뺀다. (cands, glyph, dividers)"""
    x0, y0, x1, y1 = box
    dividers = []
    # 가로로 긴 덩어리 중 글자보다 두꺼운 것은 구분선이 아니라 색 라벨(예: 빨간 ‘プレイ時効果’ 띠): 라벨은 남기고
    # 안의 글자는 글자로 본다. 진짜 구분선은 글자 획 굵기쯤으로 가늘다
    sizes0 = [c.size for c in cands if c.area >= 30]
    glyph0 = float(np.percentile(sizes0, 75)) if sizes0 else 0.0
    lines = [ln for ln in lines if not glyph0 or ln[1] <= max(4.0, 0.35 * glyph0)]
    for _cy, _h, (lx0, ly0, lx1, ly1) in lines:
        if x0 <= (lx0 + lx1) / 2 <= x1 and y0 <= (ly0 + ly1) / 2 <= y1:
            dividers.append((lx0, ly0, lx1, ly1))

    def on_line(c):
        cy = (c.y + c.y1) / 2
        return any(abs(cy - ly) <= max(3.0, lh) and c.h <= 4 * lh + 6 for ly, lh, _b in lines)

    cands = [c for c in cands if not on_line(c)]  # 구분선 위의 작은 장식
    sizes = [c.size for c in cands if c.area >= 30]
    glyph = float(np.percentile(sizes, 75)) if sizes else 0.0
    if glyph:
        # 테두리 곡선·큰 그림. 해상도가 낮은 카드에서 한 덩어리로 붙은 굵은 낱말(글자 높이의 긴 덩어리)은 글자다
        ink = np.median([c.color for c in cands if c.size <= 3.0 * glyph], axis=0)
        cands = [c for c in cands if c.size <= 3.0 * glyph or (
            c.h <= 1.3 * glyph and c.w <= 8 * glyph and 0.25 <= c.area / (c.w * c.h) <= 0.7
            and np.abs(c.color - ink).max() < STRONG)]
    return cands, glyph, dividers


def _on_label(c: _Piece, I: np.ndarray, paper0) -> bool:
    """색 라벨 위 글자: 둘레가 한 색으로 고르고(종이색 아님) 글자와 대비가 크다."""
    H, W = I.shape[:2]
    win, ring = _around(c, I.shape, 5, 1)
    if ring.sum() < 15:
        return False
    rp = I[win][ring]
    med = np.median(rp, axis=0)
    if paper0 is not None and float(np.abs(med - paper0).max()) < 40:
        return False  # 둘레가 종이색이면 라벨이 아니다 (종이 위 글자는 원래 규칙대로)
    if not (float((np.abs(rp - med).max(axis=1) < 30).mean()) >= 0.75
            and float(np.abs(med - c.color).max()) >= 90):
        return False
    # 라벨은 가로 띠다: 글자 바로 위·아래 줄을 글자 폭의 다섯 배쯤 넓게 보면 대부분 띠 색이다.
    # 동전·배지 위 숫자 ‘5’처럼 작은 둥근 그림 위의 것은 곧 다른 색이 나와 글자가 아니다
    a_, b_ = max(0, c.x - 2 * c.size), min(W, c.x1 + 1 + 2 * c.size)
    strips = [I[max(0, c.y - 4):max(0, c.y - 1), a_:b_], I[c.y1 + 2:min(H, c.y1 + 5), a_:b_]]
    px = np.concatenate([st_.reshape(-1, 3) for st_ in strips])
    return len(px) > 0 and float((np.abs(px - med).max(axis=1) < 30).mean()) >= 0.6


def _thin_edge(c: _Piece, _t, glyph: float, pieces: list) -> bool:
    """글자보다 길고 속이 빈 가는 곡선(패널 테두리 조각)인가 (글자가 아니다)."""
    if not (bool(glyph) and c.size > 1.5 * glyph and c.area < 0.25 * c.w * c.h):
        return False
    # 큰 글자의 가는 획(‘魔’의 广)은 같은 색 글자 조각을 품고, 가는 글자(‘ド’의 ト)는 같은 줄에 비슷한 높이의
    # 같은 색 글자가 바로 옆에 있다: 테두리 조각이 아니다 (윗첨자(루비)가 있으면 글자 크기가 작게 잡혀 이렇게 걸린다)
    inner = 0
    beside = False
    for d in pieces:
        if d is c or np.abs(d.color - c.color).max() >= 35:
            continue
        cx_, cy_ = (d.x + d.x1) / 2, (d.y + d.y1) / 2
        if c.x <= cx_ <= c.x1 and c.y <= cy_ <= c.y1 and d.area >= 0.2 * c.area:
            inner += d.area
        ov = min(c.y1, d.y1) - max(c.y, d.y) + 1
        gap = max(d.x - c.x1, c.x - d.x1)
        if d.h >= 0.7 * c.h and ov >= 0.6 * min(c.h, d.h) and gap <= c.size:
            beside = True
    if not _t and beside and c.size <= 2.5 * glyph:
        return False
    return inner < 0.3 * c.area


def _keep_paper_glyphs(I: np.ndarray, cands: list, glyph: float, near: np.ndarray, lum: np.ndarray,
                       lmed: np.ndarray, texture: float, sel: np.ndarray, strong_all: np.ndarray, inbox: np.ndarray,
                       box: tuple[int, int, int, int]) -> np.ndarray:
    """상자 배경이 고를 때(종이·무늬): 주변이 바쁜 덩어리(상자에 걸친 그림 조각)를 빼되 주요 글자색은 되살린 글자 픽셀."""
    x0, y0, x1, y1 = box
    H, W = I.shape[:2]
    keep = np.zeros((H, W), bool)
    lum2 = np.where(near, lmed, lum)  # 글자 근처는 배경값으로 바꿔 놓고 바쁜 곳을 잰다
    busy_map = _local_std(lum2) > 2.5 * texture + 8
    busy_map = cv2.dilate(busy_map.astype(np.uint8), _disk(10)).astype(bool)

    paper0 = np.median(I[sel], axis=0) if sel.sum() > 50 else None
    kept, dropped = [], []
    for c in cands:
        if _on_label(c, I, paper0):
            kept.append((c, False))
            continue
        # 위·아래 가장자리에 걸친 글자로 이미 받아들인 것은 그쪽 가장자리에 닿아도 그림 조각으로 보지 않는다
        # 위·아래에만 닿은 글자 크기 덩어리는 "tb": 영역을 빠듯하게 그려 글자 밑동이 닿은 것일 수 있다
        touch = "lr" if (c.x <= x0 + 2 or c.x1 >= x1 - 3) else (
            "tb" if not c.edge and (c.y <= y0 + 2 or c.y1 >= y1 - 3) else "")
        ov = (c.mask & busy_map[c.window]).sum() / c.area
        (dropped if ov > 0.3 or (touch and ov > 0.05) else kept).append((c, touch))
    # 글자보다 길고 속이 빈 가는 곡선(패널 테두리 조각)은 글자가 아니다
    pieces = [c for c, _t in kept] + [c for c, _t in dropped]
    kept = [c for c, t in kept if not _thin_edge(c, t, glyph, pieces)]
    dropped = [(c, t) for c, t in dropped if not _thin_edge(c, t, glyph, pieces)]
    # 종이 위 글자는 둘레가 종이색이다. 둘레가 그림(유리 조각·테두리)인 조각은 빼다
    paper = paper0  # 위에서 잰 종이색과 같다 (같은 픽셀의 중앙값: 두 번 재지 않는다)
    free = ~cv2.dilate(strong_all.astype(np.uint8), _disk(2)).astype(bool) & inbox

    def on_paper(c) -> bool:
        if paper is None:
            return True
        win, ring = _around(c, I.shape, 6)
        ring &= free[win]
        if ring.sum() < 15:
            return True
        if float((np.abs(I[win][ring] - paper).max(axis=1) < 45).mean()) >= 0.5:
            return True
        return _on_label(c, I, paper0)  # 색 라벨 위 글자 (유리 조각은 둘레가 여러 색이라 빠진다)

    kept = [c for c in kept if on_paper(c)]
    dropped = [(c, t) for c, t in dropped if on_paper(c)]
    if kept:  # 획이 빽빽한 글자는 주변이 바빠 보인다: 주요 글자색이고 가장자리에 닿지 않으면 되살린다
        tot = sum(c.area for c in kept)
        main = []
        # 같은 색 덩어리 넓이 합: 덩어리 수천 개끼리 하나씩 견주면 느려 한 번에 견준다. 색이 모두 같은 자료형일 때만
        # (섞이면 numpy가 넓은 형으로 바꿔 빼기 결과가 하나씩 견줄 때와 달라질 수 있다: 그때는 예전처럼 하나씩)
        cols = np.array([d.color for d in kept])
        areas = np.array([d.area for d in kept], np.int64)
        same_type = all(isinstance(d.color, np.ndarray) and d.color.dtype == cols.dtype for d in kept)
        for c in sorted(kept, key=lambda c: -c.area):
            if any(np.abs(m - c.color).max() < COLOR_TOL for m in main):
                continue
            if same_type:
                near_area = int(areas[channel_max(np.abs(cols - c.color)) < COLOR_TOL].sum())
            else:
                near_area = sum(d.area for d in kept if np.abs(d.color - c.color).max() < COLOR_TOL)
            if near_area / tot >= 0.2:
                main.append(c.color)
        # 위·아래에만 닿은 것도 글자 크기면 되살린다 (빽빽한 글자 ‘殻城’의 밑동이 빠듯한 영역 끝에 닿은 경우)
        kept += [c for c, t in dropped if (not t or (t == "tb" and glyph and c.size <= 2.0 * glyph))
                 and any(np.abs(m - c.color).max() < 35 for m in main)]
    for c in kept:
        keep[c.window] |= c.mask
    return keep


def _keep_picture_glyphs(I: np.ndarray, cands: list, inbox: np.ndarray, box: tuple[int, int, int, int],
                         notes: list[str]) -> np.ndarray:
    """상자 배경이 그림일 때: 덩어리를 색으로 묶어 ‘가장 넓고 상자 밖에 드문 색’(또는 테두리 두른 글자) 묶음을 글자로."""
    x0, y0, x1, y1 = box
    H, W = I.shape[:2]
    keep = np.zeros((H, W), bool)
    ring_out = cv2.dilate(inbox.astype(np.uint8), _disk(14)).astype(bool) & ~inbox
    out_cols = I[ring_out]
    groups: list[dict] = []
    for c in sorted(cands, key=lambda c: -c.area):
        for g in groups:
            if np.abs(g["color"] - c.color).max() < COLOR_TOL:
                g["items"].append(c)
                g["area"] += c.area
                break
        else:
            groups.append({"color": c.color, "items": [c], "area": c.area})
    best, best_score = None, 0.0
    for g in groups:
        g["rare"] = float((np.abs(out_cols - g["color"]).max(axis=1) < COLOR_TOL).mean()) if len(out_cols) else 0.0
        g["outlined"] = sum(c.area for c in g["items"] if _outlined(I, c)) / max(1, g["area"])
        score = g["area"] * max(0.0, 1 - g["rare"] * 8)
        if score > best_score:
            best, best_score = g, score
    # 테두리 두른 글자(흰 글자 + 검은 외곽선 등): 둘레가 고르고 글자와 대비가 큰 색 묶음이 있으면 그것이 글자다.
    # 상자 밖에 같은 색(예: 띠 위아래 흰 패널)이 많아도 놓치지 않게 ‘드묾’보다 먼저 본다.
    lined = [g for g in groups if g["outlined"] >= 0.5 and g["area"] >= 0.3 * max(gg["area"] for gg in groups)]
    if lined:
        best = max(lined, key=lambda g: g["area"] * g["outlined"])
    if not lined:
        # 상자 바로 밖에 글자와 같은 색(띠 테두리선·카드 검은 테두리)이 많으면 ‘드묾’으로는 못 고른다 (못 고르거나
        # 작은 장식 조각을 고른다). 그때는 한 줄 글자처럼 늘어선 색 묶음을 글자로
        row = _text_row_group(groups, (x0, y0, x1, y1))
        if row is not None and row is not best and (best is None or best["area"] < 0.3 * row["area"]):
            best = row
            notes.append("상자 밖에 글자색이 많아 한 줄로 늘어선 색을 글자로 봄")
    for g in groups:
        if g is best or g["rare"] < 0.005:
            for c in g["items"]:
                keep[c.window] |= c.mask
    if best is None:
        notes.append("그림 배경에서 글자색을 찾지 못함")
    return keep


def _drop_band_rim(keep: np.ndarray, band: tuple[int, int, int, int]) -> None:
    """띠 가장자리를 따라 난 가는 조각(인쇄 번짐의 밝은 테·모서리 곡선)은 글자가 아니다: 고른 덩어리에서 뺀다.
    그대로 두면 글자 범위가 띠 전체로 늘어나, 띠 테두리까지 지워 모서리가 뭉개지고 글자 높이를 띠 높이로 쟀다
    (실제 카드 10·11·14·16쪽: 라벨 글자가 1.5~2배로 커짐)."""
    bx0, by0, bx1, by1 = band
    e = max(2, int(0.05 * (by1 - by0)))
    ax0, ay0 = max(0, bx0 - 2), max(0, by0 - 2)
    part = keep[ay0:by1 + 2, ax0:bx1 + 2]
    n, lab, st, _ = cv2.connectedComponentsWithStats(part.astype(np.uint8), connectivity=8)
    for i in range(1, n):
        x, y, w, h = (int(v) for v in st[i, :4])
        x, y = x + ax0, y + ay0
        # 위·아래 끝에 붙은 얇은 조각, 또는 왼쪽·오른쪽 끝에 닿은 조각(모서리 곡선: 글자는 띠 끝에 닿지 않는다)
        if y + h <= by0 + e or y >= by1 - e or x <= bx0 + e or x + w >= bx1 - e:
            part[lab == i] = False


def band_around(img: np.ndarray, line: dict) -> list[int] | None:
    """이름표 띠 위 글자 줄(테두리 색이 띠 색)의 띠 상자 [x0, y0, x1, y1]. 띠가 아니면(테두리만 두른 글자) None."""
    h_ = (line.get("stroke_color") or "").lstrip("#")
    if len(h_) != 6:
        return None
    ring = np.array([int(h_[i:i + 2], 16) for i in (0, 2, 4)], np.float32)
    x0, y0, x1, y1 = (int(v) for v in line["bbox"])
    gh = max(3, int(line.get("glyph_h") or (y1 - y0)))
    H, W = img.shape[:2]
    ax0, ay0, ax1, ay1 = max(0, x0 - 6 * gh), max(0, y0 - 2 * gh), min(W, x1 + 6 * gh), min(H, y1 + 2 * gh)
    near = (np.abs(img[ay0:ay1, ax0:ax1].astype(np.float32) - ring).max(axis=2) < 50).astype(np.uint8)
    near = cv2.morphologyEx(near, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(near, connectivity=4)
    if n <= 1:
        return None
    i = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = (int(v) for v in st[i, :4])
    flood = np.pad((lab[y:y + h, x:x + w] == i).astype(np.uint8), 1)
    cv2.floodFill(flood, None, (0, 0), 1)
    solid = (lab[y:y + h, x:x + w] == i) | (flood[1:-1, 1:-1] == 0)  # 띠 + 글자 구멍
    bx = [ax0 + x, ay0 + y, ax0 + x + w, ay0 + y + h]
    if solid.mean() < 0.8 or h > 3 * gh or bx[0] > x0 or bx[2] < x1 or bx[1] > y0 + 2 or bx[3] < y1 - 2:
        return None
    return bx


def frames_around(img: np.ndarray, core: np.ndarray, line: dict) -> list[list[int]]:
    """줄 안의 낱말을 감싼 가는 네모 테두리 상자들 (word_frames의 상자만)."""
    return [box for box, _comp in word_frames(img, core, line)]


# 글자로 잡힌 테두리는 글자 높이의 FRAME_AS_TEXT배보다 높고 넓으며, 선이 글자 획보다 가늘어야 한다 (글자 높이의
# FRAME_THIN배 안): ‘国’·‘回’ 같은 글자를 테두리로 보고 남기지 않게
FRAME_AS_TEXT = 1.25
FRAME_THIN = 0.08


def word_frames(img: np.ndarray, core: np.ndarray, line: dict) -> list[tuple[list[int], np.ndarray]]:
    """줄 안의 낱말을 감싼 가는 네모 테두리들 [(상자, 상자 안 테두리 픽셀)].
    같은 테두리가 카드에 따라 글자 픽셀(core)로 잡히기도 하고 아니기도 하므로 둘 다 찾는다."""
    x0, y0, x1, y1 = (int(v) for v in line["bbox"])
    gh = max(3, int(line.get("glyph_h") or (y1 - y0)))
    H, W = img.shape[:2]
    ax0, ay0, ax1, ay1 = max(0, x0 - 2 * gh), max(0, y0 - gh), min(W, x1 + 2 * gh), min(H, y1 + gh)
    I = img[ay0:ay1, ax0:ax1].astype(np.float32)
    ink = core[ay0:ay1, ax0:ax1]
    strong = channel_max(np.abs(I - np.median(I.reshape(-1, 3), axis=0))) > STRONG
    out: list = []
    for dark, least in ((strong & ~ink, 1.0), (strong & ink, FRAME_AS_TEXT)):
        n, lab, st, _ = cv2.connectedComponentsWithStats(dark.astype(np.uint8), connectivity=8)
        for i in range(1, n):
            x, y, w, h, area = (int(v) for v in st[i])
            if not (max(1.05, least) * gh <= h <= 2.5 * gh and w >= least * gh):
                continue
            if least > 1 and area > 2 * (w + h) * max(2.0, FRAME_THIN * gh):
                continue
            comp = lab[y:y + h, x:x + w] == i
            t = max(2, int(0.12 * h))
            # 네 변이 모두 이어지고(가장자리 띠에 선이 있음) 안에는 글자가 있다
            sides = (comp[:t].any(0), comp[-t:].any(0), comp[:, :t].any(1), comp[:, -t:].any(1))
            if min(float(s.mean()) for s in sides) >= 0.9 and not comp[t + 1:-t - 1, t + 1:-t - 1].any() \
                    and (ink[y:y + h, x:x + w] & ~comp).sum() >= 0.05 * w * h:
                out.append(([ax0 + x, ay0 + y, ax0 + x + w, ay0 + y + h], comp))
    return out


def leftover_strokes(before: np.ndarray, after: np.ndarray, core: np.ndarray, lines: list[dict]) -> bool:
    """지운 뒤에도 글자 획이 남았나: 글자로 고른 픽셀 중 채운 뒤에도 원래 글자색인 덩어리가 글자 획 크기만큼 있다."""
    H, W = core.shape
    for ln in lines:
        if ln.get("keep") or ln.get("protected"):  # 일부러 남긴 줄 (아이콘 줄, 보호 영역 안의 카드 번호)
            continue
        x0, y0, x1, y1 = (int(v) for v in ln["bbox"])
        s =(slice(max(0, y0), min(H, y1)), slice(max(0, x0), min(W, x1)))
        b, a = before[s].astype(np.float32), after[s].astype(np.float32)
        ink = core[s]
        if ink.sum() < 30:
            continue
        fg = np.median(b[ink], axis=0)
        same = (ink & (np.abs(b - fg).max(axis=2) < COLOR_TOL) & (np.abs(a - fg).max(axis=2) < COLOR_TOL)).astype(np.uint8)
        n, _lab, st, _ = cv2.connectedComponentsWithStats(same, connectivity=8)
        gh = float(ln.get("glyph_h") or (y1 - y0))
        if n > 1 and any(int(st[i, 4]) >= 0.02 * gh * gh and max(st[i, 2], st[i, 3]) >= 0.25 * gh for i in range(1, n)):
            return True
    return False


def _fill_band_glyphs(keep: np.ndarray, bands: list, I: np.ndarray, inbox: np.ndarray) -> list:
    """띠 위 글자: 글자로 고른 덩어리들의 가로 범위(조금 넉넉히) 안에서 띠 색이 아닌 픽셀은 모두 글자다 (keep에 더한다).
    획이 조각나 몇 조각이 빠지면 ‘常’의 윗 획처럼 잔상이 남았다 (4·5·7쪽). 범위 밖의 ◆ 장식은 그대로.
    돌려줌: 글자에서 뺀 장식 상자들."""
    ornaments: list = []
    for (bx0, by0, bx1, by1), fill in bands:
        _drop_band_rim(keep, (bx0, by0, bx1, by1))
        ornaments += _drop_band_ornaments(keep, (bx0, by0, bx1, by1))
        inb = keep[by0:by1, bx0:bx1]
        if not inb.any():
            continue
        ys, xs = np.nonzero(inb)
        gh_ = int(ys.max() - ys.min() + 1)
        ax0, ax1 = max(bx0, bx0 + int(xs.min()) - int(0.3 * gh_)), min(bx1, bx0 + int(xs.max()) + 1 + int(0.3 * gh_))
        ay0, ay1 = max(by0, by0 + int(ys.min()) - int(0.15 * gh_)), min(by1, by0 + int(ys.max()) + 1 + int(0.15 * gh_))
        off = np.abs(I[ay0:ay1, ax0:ax1] - fill).max(axis=2) > STRONG
        keep[ay0:ay1, ax0:ax1] |= off & inbox[ay0:ay1, ax0:ax1]
    return ornaments


def _edge_lines(keep: np.ndarray, inbox: np.ndarray, glyph: float) -> np.ndarray:
    """영역 위·아래 끝에 걸린 얇고 긴 줄 (영역이 그림 테두리를 1~2px 물었을 때): 큰 제목이 바로 곁이면 글자로 묶였다."""
    out = np.zeros_like(keep)
    ys = np.nonzero(inbox.any(axis=1))[0]
    thin = max(2, int(0.05 * glyph))
    if len(ys) <= 4 * thin:
        return out
    for part in (np.s_[ys[0]:ys[0] + thin + 1], np.s_[ys[-1] - thin:ys[-1] + 1]):
        n, lab, st, _ = cv2.connectedComponentsWithStats(keep[part].astype(np.uint8), connectivity=8)
        for i in range(1, n):
            if st[i, 3] <= thin and st[i, 2] >= 3 * glyph:
                out[part] |= lab == i
    return out


def _edge_frame(I: np.ndarray, paper: np.ndarray, keep: np.ndarray, inbox: np.ndarray) -> np.ndarray:
    """영역 위·아래 끝을 가로질러 걸친 그림 테두리의 픽셀 (글자가 놓인 줄보다 밖에 있는 것만: 글자가 든 색 띠는 뺀다).
    큰 글자 곁에서는 배경을 재는 창이 테두리로 차서 테두리가 배경으로 보이고, 번짐이 그리로 넘어가 종이색이 테두리를 덮었다."""
    out = np.zeros_like(keep)
    ys, xs = np.nonzero(inbox.any(axis=1))[0], np.nonzero(inbox.any(axis=0))[0]
    rows = np.nonzero(keep.any(axis=1))[0]
    if not len(ys) or not len(rows):
        return out
    far = (np.abs(I - paper).max(axis=2) > STRONG) & inbox
    across = far[:, xs[0]:xs[-1] + 1].mean(axis=1) >= 0.95  # 테두리는 영역의 폭을 다 지난다
    for edge, stop, step in ((ys[0], rows[0], 1), (ys[-1], rows[-1], -1)):
        y = edge
        while y != stop and across[y]:
            y += step
        if y in (edge, stop):  # 테두리가 없거나, 글자 줄까지 이어진다 (글자가 든 띠: 글자의 번진 가장자리까지 지워야 한다)
            continue
        part = np.s_[min(edge, y + 1):max(edge, y - 1) + 1]
        out[part] = far[part]
    return out


def _others_ink(D: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """글자 곁을 지나는 그림 테두리·구분선의 픽셀. 번짐(WEAK)을 넓힐 때 이쪽으로 번지면 제목 바로 위 그림의 아래
    테두리나 제목 밑 장식 줄이 함께 지워졌다. 글자의 테두리·그림자는 대부분 글자에서 넓힐 수 있는 거리 안에 있고,
    그림·선은 대부분 그 밖에 있다."""
    near = cv2.dilate(keep.astype(np.uint8), _disk(2)).astype(bool)
    reach = cv2.dilate(keep.astype(np.uint8), _disk(GROW_REACH)).astype(bool)
    n, lab = cv2.connectedComponents(((D > WEAK) & ~near).astype(np.uint8), connectivity=8)
    total = np.maximum(np.bincount(lab.ravel(), minlength=n), 1)
    out = np.bincount(lab[~reach], minlength=n) > 0.5 * total
    out[0] = False
    return out[lab]


def _specks(D: np.ndarray, keep: np.ndarray, glyph: float) -> np.ndarray:
    """글자 바로 곁의 아주 작은 획 (해상도가 낮은 카드의 i 점처럼 덩어리로 세기에는 작은 것)."""
    n, lab, st, _ = cv2.connectedComponentsWithStats((D > STRONG).astype(np.uint8), connectivity=8)
    near = cv2.dilate(keep.astype(np.uint8), _disk(max(2, int(0.3 * glyph)))).astype(bool)
    small = st[:, cv2.CC_STAT_AREA] < MIN_PIECE
    small &= np.bincount(lab[near], minlength=n) > 0
    small[0] = False
    return small[lab]


def bridge_rules(img: np.ndarray, filled: np.ndarray, mask: np.ndarray, glyph: float) -> np.ndarray:
    """글자에 닿아 끊긴 가로 장식 줄을 잇는다: 지운 틈의 양옆이 같은 색으로 곧게 이어지고 종이색과 다르면 그 사이는 줄이다."""
    side = int(max(12, 1.5 * glyph))
    out = filled
    H, W = mask.shape
    f = img.astype(np.float32)
    paper = np.median(f[~mask], axis=0) if (~mask).any() else None
    if paper is None:
        return out
    off = (np.abs(f - paper).max(axis=2) > WEAK / 2) & ~mask
    # 양옆이 모두 줄이어야 하므로 줄 픽셀이 충분한 행만 본다
    for y in np.nonzero(off.sum(axis=1) >= 2 * side)[0]:
        edge = np.diff(np.concatenate([[0], mask[y].astype(np.int8), [0]]))
        for u, v in zip(np.nonzero(edge == 1)[0], np.nonzero(edge == -1)[0]):
            if u < side or v + side > W or v - u > max(12, 2 * glyph):
                continue
            a, b = f[y, u - side:u], f[y, v:v + side]
            if not (off[y, u - side:u].all() and off[y, v:v + side].all()):
                continue
            ca, cb = np.median(a, axis=0), np.median(b, axis=0)
            if np.abs(ca - cb).max() > 25 or np.abs(a - ca).max() > 40 or np.abs(b - cb).max() > 40:
                continue
            t = ((np.arange(v - u) + 0.5) / (v - u))[:, None]
            if out is filled:
                out = filled.copy()
            out[y, u:v] = np.clip(np.rint(ca * (1 - t) + cb * t), 0, 255).astype(np.uint8)
    return out


def _drop_band_ornaments(keep: np.ndarray, band: tuple[int, int, int, int]) -> list[tuple[int, int, int, int]]:
    """이름표 띠 양 끝에 마주 놓인 작은 장식(◆ … ◆)은 글자가 아니다: 고른 덩어리에서 뺀다. 양 끝의 덩어리가 글자보다
    작고 크기가 서로 같고, 띠 가운데에서 같은 거리에 있고, 글자와 떨어져 있을 때만. 돌려줌: 뺀 덩어리의 상자들."""
    bx0, by0, bx1, by1 = band
    part = keep[by0:by1, bx0:bx1]
    n, lab, st, _ = cv2.connectedComponentsWithStats(part.astype(np.uint8), connectivity=8)
    order = sorted((i for i in range(1, n) if st[i, 4] >= 20), key=lambda i: st[i, 0])  # 티끌은 빼고 본다
    if len(order) < 3:
        return []
    a, b = order[0], order[-1]
    (ax, ay, aw, ah, _a), (cx, cy, cw, ch, _c) = st[a], st[b]
    mid = order[1:-1]
    left, right = min(st[i, 0] for i in mid), max(st[i, 0] + st[i, 2] for i in mid)
    gh = max(st[i, 1] + st[i, 3] for i in mid) - min(st[i, 1] for i in mid)
    tol = max(2, 0.12 * gh)
    if (max(aw, ah, cw, ch) <= 0.7 * gh and max(aw, cw) <= 2 * min(ah, ch)  # 납작한 것은 줄표(- 글 -)다
            and abs(int(aw) - int(cw)) <= tol and abs(int(ah) - int(ch)) <= tol
            and abs(int(ay) - int(cy)) <= 2 * tol and abs(int(ax) - (bx1 - bx0 - int(cx) - int(cw))) <= 3 * tol
            and min(left - (ax + aw), cx - right) >= 0.4 * gh):
        part[(lab == a) | (lab == b)] = False
        return [(int(bx0 + x), int(by0 + y), int(bx0 + x + w), int(by0 + y + h))
                for x, y, w, h in ((ax, ay, aw, ah), (cx, cy, cw, ch))]
    return []


def keep_band_ornaments(img: np.ndarray, tm: TextMask, lines: list[dict]) -> bool:
    """text_mask가 띠로 보지 못한 이름표(글자 줄을 재고서야 띠를 안다)의 양 끝 장식도 남긴다. 뺀 것이 있으면 True."""
    found = False
    for ln in lines:
        band = band_around(img, ln)
        for box in _drop_band_ornaments(tm.core, tuple(band)) if band else []:
            x0, y0, x1, y1 = box
            near = np.s_[max(0, y0 - 6):y1 + 6, max(0, x0 - 6):x1 + 6]
            tm.mask[near] &= tm.core[near]  # 장식에 바짝 붙은 글자는 그대로 지운다
            tm.ornaments.append(box)
            found = True
    return found


def _grow_text_mask(keep: np.ndarray, D: np.ndarray, inbox: np.ndarray, busy: bool, bw: int, bh: int,
                    protect: np.ndarray | None, glyph: float) -> np.ndarray:
    """글자 픽셀에 붙은 테두리·그림자를 넓혀 넣고 닫힌 빈칸을 채운 지울 픽셀."""
    H, W = keep.shape
    if not busy:
        keep = keep & ~_edge_lines(keep, inbox, glyph)
    grown = keep.copy()
    weak = D > WEAK
    if not busy:
        grown |= _specks(D, keep, glyph) & inbox
        weak &= ~_others_ink(D, keep)
    for _ in range(4):  # 글자에 붙은 테두리·그림자
        grown |= cv2.dilate(grown.astype(np.uint8), _disk(2)).astype(bool) & weak & inbox
    inv = (~grown).astype(np.uint8)  # 닫힌 빈칸 채우기 (글자 속, 코인 속)
    n, lab, st, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    lim = (0.5 * bh) ** 2 if busy else (0.25 * bh) ** 2
    for i in range(1, n):
        x, y, w, h, a = (int(v) for v in st[i])
        if x == 0 or y == 0 or x + w >= W or y + h >= H:
            continue
        if a <= lim and w < 0.3 * bw:
            win = np.s_[y:y + h, x:x + w]
            grown[win] |= lab[win] == i
    # 번짐: 종이 1px, 그림 배경은 흰 채움·테두리 잔상이 남지 않게 3px
    grown = cv2.dilate(grown.astype(np.uint8), _disk(3 if busy else 1)).astype(bool) & inbox
    if not busy:  # 스캔·압축이 글자 둘레에 남긴 옅은 테: 채울 색으로 쓰면 글자 모양 얼룩이 남는다. 그림·선은 그대로 둔다
        halo = cv2.dilate(grown.astype(np.uint8), _disk(int(min(5, max(2, 0.07 * glyph))))).astype(bool)
        grown |= halo & (D <= WEAK) & inbox
    if protect is not None:
        grown &= ~protect
    return grown


def _outline_outside(I: np.ndarray, keep: np.ndarray, grown: np.ndarray, inbox: np.ndarray) -> np.ndarray:
    """영역 끝을 넘어간 글자 테두리의 픽셀 (그림 위에 테두리를 두른 제목). 영역 안만 지우면 끝에 남은 테두리 조각의 색이
    지운 자리로 번져 세로 얼룩이 된다. 테두리 두께를 영역 안에서 재서 그 두께까지만 넘어간다 (같은 색의 그림 선은 남는다)."""
    out = np.zeros_like(keep)
    dist = cv2.distanceTransform((~keep).astype(np.uint8), cv2.DIST_L2, 5)
    if not keep.any() or not (~inbox & (dist <= OUTLINE_MAX)).any():
        return out
    ring = inbox & (dist > 1.5) & (dist <= 3.5)
    if ring.sum() < 50:
        return out
    color = np.median(I[ring], axis=0)
    if np.abs(color - np.median(I[keep], axis=0)).max() < 100:
        return out
    near = np.abs(I - color).max(axis=2) < COLOR_TOL
    if near[ring].mean() < 0.6:
        return out
    width = 0
    for d in range(3, OUTLINE_MAX + 1):
        at = inbox & (dist > d - 1) & (dist <= d)
        if at.sum() < 20 or near[at].mean() < 0.5:
            break
        width = d
    beyond = inbox & (dist > width + 2) & (dist <= width + 8)
    if not width or width >= OUTLINE_MAX or (beyond.any() and near[beyond].mean() > 0.4):
        return out  # 끝이 없으면 테두리가 아니라 바탕(어두운 띠)이다
    reach = ~inbox & (dist <= width + 3)  # 흐린 가장자리까지
    line = near & (dist <= width + 1)
    out = reach & cv2.dilate(line.astype(np.uint8), _disk(2)).astype(bool)
    # 두 글자의 테두리 사이에 갇혀 지울 자리에서 빠진 테두리색 섬: 남으면 그 색이 둘레로 크게 번진다
    n, lab = cv2.connectedComponents((~(grown | out)).astype(np.uint8), connectivity=4)
    total = np.maximum(np.bincount(lab.ravel(), minlength=n), 1)
    island = (np.bincount(lab[near & (dist <= width + 3)], minlength=n) >= 0.6 * total)
    island[0] = False
    return out | (island[lab] & inbox)


def _text_row_group(groups: list[dict], box: tuple[int, int, int, int]) -> dict | None:
    """색 묶음 중 한 줄 글자처럼 늘어선 가장 큰 것 (없으면 None).
    조각 3개 이상, 조각들의 세로 범위가 보통 조각 높이의 2.5배 이내(한 줄), 가로 폭이 세로의 2배 이상,
    상자 왼쪽·오른쪽 끝에 닿는 조각이 없다 (그림·테두리 조각은 흩어져 있거나 끝에 걸친다. 위·아래는 영역을
    빠듯하게 그리면 글자가 걸칠 수 있어 본다)."""
    x0, y0, x1, y1 = box
    for g in sorted(groups, key=lambda g: -g["area"]):
        items = [c for c in g["items"] if c.area >= 20]
        if len(items) < 3:
            continue
        boxes = [(c.x, c.y, c.x1, c.y1) for c in items]
        if any(b[0] <= x0 + 2 or b[2] >= x1 - 3 for b in boxes):
            continue
        hs = sorted(b[3] - b[1] + 1 for b in boxes)
        h_med = hs[len(hs) // 2]
        uy0, uy1 = min(b[1] for b in boxes), max(b[3] for b in boxes)
        ux0, ux1 = min(b[0] for b in boxes), max(b[2] for b in boxes)
        if uy1 - uy0 + 1 <= 2.5 * h_med and ux1 - ux0 >= 2 * (uy1 - uy0 + 1):
            return g
    return None


def background_kind(img: np.ndarray, tm: TextMask) -> str:
    """글자 주변 배경: solid(단색) | pattern(무늬) | image(그림)."""
    if tm.busy:
        return "image"
    ring = cv2.dilate(tm.mask.astype(np.uint8), _disk(8)).astype(bool) & ~tm.mask
    if ring.sum() < 20:
        return "solid"
    # 글자를 뺀 주변만으로 고주파(무늬) 세기를 잰다 (완만한 색 변화는 단색으로 본다)
    lum = _lum(img.astype(np.float32))
    known = (~tm.mask).astype(np.float32)
    smooth = cv2.GaussianBlur(lum * known, (0, 0), 4) / np.maximum(cv2.GaussianBlur(known, (0, 0), 4), 1e-4)
    s = float(np.std((lum - smooth)[ring]))
    return "solid" if s < 2.0 else "pattern"


def _rects(mask: np.ndarray, glyph: float) -> list[tuple[int, int, int, int]]:
    """글자 줄마다 사각형 (가로로 이어 붙여 묶음)."""
    gx = int(max(5, glyph * 0.8)) | 1
    joined = cv2.dilate(mask.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_RECT, (gx, 3)))
    n, _lab, st, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    return [(int(st[i, 0]), int(st[i, 1]), int(st[i, 0] + st[i, 2]), int(st[i, 1] + st[i, 3])) for i in range(1, n)]


def _paper_near(img: np.ndarray, m: np.ndarray, glyph: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(지울 자리 둘레의 종이색, 종이가 아닌 픽셀, 살펴본 둘레). 지울 자리 곁의 그림 테두리·장식 줄·글자 가장자리의 색으로 채우면
    번져서 점·얼룩이 된다. 종이색은 둘레의 가운뎃값에서 시작해 종이인 픽셀만으로 다시 잰다."""
    f = img.astype(np.float32)
    known = ~cv2.dilate(m.astype(np.uint8), _disk(1)).astype(bool)
    s = max(8.0, float(glyph))
    # 줄마다 따로 잰다: 본문 종이와 색 띠 이름표가 한 영역에 있으면 가운뎃값 하나로는 띠가 종이가 아닌 것이 된다
    n, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(m.astype(np.uint8), _disk(max(3, int(0.4 * s)))))
    paper = f.copy()
    for i in range(1, n):
        x, y, w, h = (int(v) for v in st[i, :4])
        part = np.s_[y:y + h, x:x + w]
        own = lab[part] == i
        ring = own & known[part]
        if not ring.any():
            continue
        g = f[part]
        here = np.broadcast_to(np.median(g[ring], axis=0), g.shape)
        small = (max(1, int(w / max(1, s // 5))), max(1, int(h / max(1, s // 5))))  # 종이색은 천천히 바뀐다: 줄여서 흐린다
        for limit in (2 * WEAK, WEAK):  # 종이색이 서서히 바뀌는 카드는 처음에 넉넉히 받고 자리마다 다시 잰다
            good = (ring & (np.abs(g - here).max(axis=2) <= limit)).astype(np.float32)
            wt, local = (cv2.resize(cv2.GaussianBlur(cv2.resize(v, small, interpolation=cv2.INTER_AREA), (0, 0),
                                                     s * small[0] / w, sigmaY=s * small[1] / h),
                                    (w, h), interpolation=cv2.INTER_LINEAR) for v in (good, g * good[..., None]))
            here = np.where(wt[..., None] > 0.02, local / np.maximum(wt[..., None], 1e-3), here)
        # 둘레가 거의 종이일 때만 (그림 위 제목은 하나로 잴 종이색이 없다)
        far = np.abs(g - here).max(axis=2) > WEAK
        rows = np.nonzero((own & m[part]).any(axis=1))[0]
        beside = np.zeros_like(ring)  # 글자 높이 안의 둘레: 큰 제목 바로 위아래에 그림이 붙어도 여기는 종이다
        if len(rows):
            beside[rows[0]:rows[-1] + 1] = ring[rows[0]:rows[-1] + 1]
        others = float(far[ring].mean())
        if others <= 0.3 or (others <= 0.6 and beside.any() and far[beside].mean() <= 0.3):
            # 글자를 감싸는 다른 바탕(줄 끝이 걸친 색 칸)은 그 색으로 채운다: 줄 높이만큼 넓게 이어진 곳.
            # 글자 위·아래 옆에만 닿은 그림 테두리는 둘레가 좁아 여기에 들지 않는다
            z = max(1.0, s / 12)  # 큰 글자는 줄여서 본다 (넓이만 보면 된다)
            r, e = max(2, int(0.5 * s / z)), max(3, int(0.9 * s / z))
            size = (max(1, int(w / z)), max(1, int(h / z)))
            seen, same, area = (cv2.resize(v.astype(np.float32), size, interpolation=cv2.INTER_AREA) > 0.4
                                for v in (far & ring, ring & ~far, own))
            c = max(3, int(np.ceil(s / z)))  # 둘레만 본 고리의 가운데(지울 자리: 글자 높이의 1.4배쯤)를 메운다
            wide = cv2.copyMakeBorder(seen.astype(np.uint8), c, c, c, c, cv2.BORDER_CONSTANT)
            wide = cv2.morphologyEx(wide, cv2.MORPH_CLOSE, _disk(c))[c:-c, c:-c] & (area & ~same).astype(np.uint8)
            core = cv2.morphologyEx(wide, cv2.MORPH_OPEN, np.ones((e, e), np.uint8))
            # 메운 자리의 바로 둘레가 다른 색보다 종이인 곳은 종이 위의 글자다 (위아래로 띠 밖이 살짝 보이는 이름표)
            # 글자가 거의 없는 곳은 글자를 감싼 바탕이 아니라 곁에 붙은 그림이다 (큰 제목 바로 위 그림)
            k, comp = cv2.connectedComponents(core, connectivity=8)
            text = cv2.resize((own & m[part]).astype(np.float32), size, interpolation=cv2.INTER_AREA) > 0.4
            for j in range(1, k):
                near = cv2.dilate((comp == j).astype(np.uint8), _disk(2)).astype(bool)
                if (near & seen).sum() < (near & same).sum() or (text & (comp == j)).sum() < 0.25 * (comp == j).sum():
                    core[comp == j] = 0
            wide = (cv2.dilate(core, _disk(r)) & cv2.dilate(wide, _disk(max(1, r // 2)))) if core.any() else core
            own = own & ~cv2.resize(wide, (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)
            paper[part][own] = here[own]
    return paper, ~m & (lab > 0) & (np.abs(f - paper).max(axis=2) > WEAK), lab > 0


def _calm_rim(src: np.ndarray, m: np.ndarray, paper: np.ndarray, img: np.ndarray) -> np.ndarray:
    """지울 자리 바로 곁의 튀는 픽셀(스캔·압축 잡음)을 둘레의 가운뎃값으로 바꾼다. 복원은 곁의 픽셀 하나를 넓게 끌고 가서
    잡음 한 점이 큰 파란 점·어두운 점이 되었다."""
    known = src.copy()
    known[m] = np.clip(np.rint(paper[m]), 0, 255).astype(np.uint8)
    unsure = m & (paper == img).all(axis=2)  # 종이색을 재지 못한 곳은 아직 글자색이다: 그 둘레는 그대로 둔다
    rim = cv2.dilate(m.astype(np.uint8), _disk(2)).astype(bool) & ~m
    rim &= ~cv2.dilate(unsure.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    out = src.copy()
    out[rim] = cv2.medianBlur(known, 5)[rim]
    return out


def fill_text(img: np.ndarray, tm: TextMask, mode: str = "auto",
              box: tuple[int, int, int, int] | None = None) -> tuple[np.ndarray, str, np.ndarray]:
    """(채운 그림, 실제로 쓴 방식, 바뀐 픽셀). 바뀌는 픽셀은 글자 자리(rect_avg면 줄 사각형)뿐이다."""
    if mode not in MODES:
        mode = "auto"
    kind = background_kind(img, tm)
    used = mode if mode != "auto" else {"solid": "solid", "pattern": "pattern", "image": "inpaint"}[kind]
    out = img.copy()
    m = tm.mask
    if not m.any():
        return out, used, m
    if used == "rect_avg":
        changed = np.zeros(m.shape, bool)
        H, W = m.shape
        bx0, by0, bx1, by1 = box or (0, 0, W, H)
        for x0, y0, x1, y1 in _rects(m, tm.glyph_px):
            x0, y0, x1, y1 = max(bx0, x0 - 1), max(by0, y0 - 1), min(bx1, x1 + 1), min(by1, y1 + 1)
            r = np.zeros(m.shape, bool)
            r[max(0, y0 - 3):min(H, y1 + 3), max(0, x0 - 3):min(W, x1 + 3)] = True
            r[y0:y1, x0:x1] = False
            r &= ~m
            col = img[r].mean(axis=0) if r.sum() else img[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)
            out[y0:y1, x0:x1] = np.clip(np.rint(col), 0, 255).astype(np.uint8)
            changed[y0:y1, x0:x1] = True
        return out, used, changed
    if used == "solid":
        known = ~cv2.dilate(m.astype(np.uint8), _disk(1)).astype(bool)
        if not tm.busy:
            _paper, other, around = _paper_near(img, m, tm.glyph_px)
            known &= around & ~other  # 둘레 밖(색 띠 밖의 종이)의 색도 섞지 않는다
        f = img.astype(np.float32)
        w = cv2.GaussianBlur(known.astype(np.float32), (0, 0), 6)
        bgs = cv2.GaussianBlur(f * known[..., None], (0, 0), 6) / np.maximum(w, 1e-4)[..., None]
        for s in (12, 24, 48):  # 큰 글자 속처럼 주변이 먼 곳은 더 넓게
            hole = w < 0.02
            if not hole.any():
                break
            w2 = cv2.GaussianBlur(known.astype(np.float32), (0, 0), s)
            b2 = cv2.GaussianBlur(f * known[..., None], (0, 0), s) / np.maximum(w2, 1e-4)[..., None]
            bgs = np.where(hole[..., None], b2, bgs)
            w = np.where(hole, w2, w)
        out[m] = np.clip(np.rint(bgs[m]), 0, 255).astype(np.uint8)
        return out, used, m
    radius = 3 if used == "pattern" else 5
    src = img
    if used == "pattern" and not tm.busy:
        paper, other, _around = _paper_near(img, m, tm.glyph_px)
        src = img.copy()  # 채울 때만 종이색으로 바꿔 보고, 아래에서 원본으로 되돌린다
        src[other] = np.clip(np.rint(paper[other]), 0, 255).astype(np.uint8)
        src = _calm_rim(src, m, paper, img)
    bgr = cv2.cvtColor(src, cv2.COLOR_RGB2BGR)
    bgr = cv2.inpaint(bgr, m.astype(np.uint8) * 255, radius, cv2.INPAINT_TELEA)
    out = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    out[~m] = img[~m]
    return out, used, m


# ---------------------------------------------------------------- 원문 줄 모양 (한글 넣기용)
def _hex(c) -> str:
    c = np.clip(np.rint(np.asarray(c, np.float32)), 0, 255).astype(int)
    return "#%02x%02x%02x" % tuple(c)


def _bands(rows: np.ndarray, gap: int) -> list[list[int]]:
    out: list[list[int]] = []
    for i in np.nonzero(rows)[0]:
        if out and i - out[-1][1] <= gap + 1:
            out[-1][1] = int(i)
        else:
            out.append([int(i), int(i)])
    return out


def _merge_thin_bands(bands: list[list[int]], glyph: float, gap: int) -> list[list[int]]:
    """얇은 띠(글자 높이의 45% 미만)를 gap 안의 가까운 이웃 띠에 붙인다. 두꺼운 띠끼리는 붙이지 않는다."""
    out = [list(b) for b in bands]
    thin = lambda b: b[1] - b[0] + 1 < 0.45 * glyph  # noqa: E731
    changed = True
    while changed and len(out) > 1:
        changed = False
        for i, b in enumerate(out):
            if not thin(b):
                continue
            prev_d = b[0] - out[i - 1][1] - 1 if i > 0 else None
            next_d = out[i + 1][0] - b[1] - 1 if i + 1 < len(out) else None
            cands = [(d, j) for d, j in ((prev_d, i - 1), (next_d, i + 1)) if d is not None and d <= gap + 1]
            if not cands:
                continue
            _d, j = min(cands)
            lo, hi = min(i, j), max(i, j)
            out[lo] = [out[lo][0], out[hi][1]]
            del out[hi]
            changed = True
            break
    return out


def _seg_height(m: np.ndarray) -> float | None:
    """빈 세로줄로 나뉜 조각의 높이 중 큰 쪽(75%) = 대표 글자 높이 (작은 ー・、 를 피함)."""
    rows_all = np.nonzero(m.any(1))[0]
    if not len(rows_all):
        return None
    bh = rows_all[-1] - rows_all[0] + 1
    cols = m.any(0)
    hs, i, n = [], 0, len(cols)
    while i < n:
        if cols[i]:
            j = i
            while j < n and cols[j]:
                j += 1
            r = np.nonzero(m[:, i:j].any(1))[0]
            if j - i >= 0.25 * bh:
                hs.append(r[-1] - r[0] + 1)
            i = j
        else:
            i += 1
    return float(np.percentile(hs, 75)) if hs else float(bh)


def _comp_color(I: np.ndarray, lab: np.ndarray, st: np.ndarray, i: int) -> np.ndarray:
    """덩어리 i(connectedComponentsWithStats의 lab·st)의 색: 1px 깎은 속의 중앙값 (깎아 4px 미만이면 덩어리 전체).
    덩어리 상자 + 1px(깎기 반지름)만 본다: 그림 전체를 덩어리마다 훑으면 줄 재기가 지우기 시간의 큰 몫이었다.
    상자 밖은 이 덩어리가 아니므로 깎기 결과·고른 픽셀이 그림 전체로 잴 때와 같다 (그림 끝에서는 둘 다 그림 끝)."""
    H, W = lab.shape
    x, y, w, h = (int(v) for v in st[i, :4])
    win = np.s_[max(0, y - 1):min(H, y + h + 1), max(0, x - 1):min(W, x + w + 1)]
    cm = lab[win] == i
    e = cv2.erode(cm.astype(np.uint8), _disk(1)).astype(bool)
    Iw = I[win]
    return np.median(Iw[e] if e.sum() >= 4 else Iw[cm], axis=0)


def text_layout(img: np.ndarray, tm: TextMask, box: tuple[int, int, int, int]) -> dict:
    """지운 글자의 줄 모양: 줄마다 위치·대표 글자 높이·글자색·테두리색·굵기·정렬, 다른 색 낱말, 구분선.

    좌표는 img 픽셀. 한글 넣기가 원문 줄 자리·서식을 그대로 따르게 지우기 때 함께 기록한다.
    """
    x0, y0, x1, y1 = box
    bw = max(1, x1 - x0)
    I = img.astype(np.float32)
    inbox = np.zeros(tm.core.shape, bool)
    inbox[max(0, y0):y1, max(0, x0):x1] = True
    core = tm.core & inbox
    divs = [list(map(int, d)) for d in tm.dividers]
    if not core.any():
        return {"lines": [], "dividers": divs}
    glyph = tm.glyph_px or 10.0
    rows = core.sum(1)
    on = rows >= max(1, 0.04 * rows.max())  # 작은 티끌이 줄을 잇지 않게
    # 줄 사이가 2~3px뿐인 빽빽한 글(줄 간격 좁은 본문)도 줄마다 나눈다: 빈 행에서 모두 나눈 뒤,
    # 글자 높이의 45%보다 얇은 조각(탁점·점·위로 튀어나온 획)만 가까운 이웃 줄에 붙인다
    bands = _merge_thin_bands(_bands(on, 0), glyph, max(2, int(glyph * 0.12)))
    hmax = max(b - a + 1 for a, b in bands)
    # 큰 그림보다 훨씬 얇은 줄은 뺀다. 본문·각주일 수도 있어 따로 돌려준다 (match_source_lines가 원문과 맞을 때만 쓴다)
    thin = {b[0] for b in bands if b[1] - b[0] + 1 < 0.25 * hmax}
    bands = [b for b in bands if b[0] not in thin or b[1] - b[0] + 1 >= THIN_LINE * glyph]
    bg_px = I[inbox & ~tm.mask]
    bg = np.median(bg_px, axis=0) if len(bg_px) > 20 else None
    lines = []
    for a, b in bands:
        sub = np.zeros_like(core)
        sub[a:b + 1] = core[a:b + 1]
        ys, xs = np.nonzero(sub)
        # 글자색: 덩어리마다 색을 재서, 가장 넓은 색 = 줄 기본색, 그와 다른 색 = 강조 낱말
        n, lab, st, _ = cv2.connectedComponentsWithStats(sub.astype(np.uint8), connectivity=8)
        comps = []
        for i in range(1, n):
            col = _comp_color(I, lab, st, i)
            comps.append((col, int(st[i, 4]), int(st[i, 0]), int(st[i, 0] + st[i, 2])))
        groups: list[dict] = []
        for col, area, cx0, cx1 in sorted(comps, key=lambda c: -c[1]):
            for g in groups:
                if np.abs(g["color"] - col).max() < COLOR_TOL:
                    g["area"] += area
                    g["x"].append((cx0, cx1))
                    break
            else:
                groups.append({"color": col, "area": area, "x": [(cx0, cx1)]})
        groups.sort(key=lambda g: -g["area"])
        tot = sum(g["area"] for g in groups) or 1
        main = groups[0]["color"]
        accents = [g for g in groups[1:] if g["area"] / tot >= 0.04 and np.abs(g["color"] - main).max() >= 80
                   and (bg is None or np.abs(g["color"] - bg).max() >= 60)]  # 코인 속 흰 곳 같은 배경색은 빼다
        accents.sort(key=lambda g: min(x for x, _ in g["x"]))
        gh = _seg_height(sub[a:b + 1]) or float(b - a + 1)
        # 테두리: 글자 바로 바깥 고리가 고른 색이고 글자색·배경색과 많이 다르면 외곽선이 있는 글자
        stroke, stroke_px = None, 0.0
        r = max(2, int(round(gh * 0.1)))
        ring = cv2.dilate(sub.astype(np.uint8), _disk(r)).astype(bool) & ~sub & inbox
        if ring.sum() >= 30:
            rp = I[ring]
            rmed = np.median(rp, axis=0)
            coherent = float((np.abs(rp - rmed).max(axis=1) < COLOR_TOL).mean())
            far_fill = np.abs(rmed - main).max() >= 90
            far_bg = bg is None or tm.busy or np.abs(rmed - bg).max() >= 70
            if coherent >= 0.55 and far_fill and far_bg:
                stroke = rmed
                near = (channel_max(np.abs(I - rmed)) < COLOR_TOL) & ~sub
                dist = cv2.distanceTransform((~sub).astype(np.uint8), cv2.DIST_L2, 3)
                d = dist[near & (dist <= 4 * r) & inbox]
                stroke_px = float(np.median(d)) if len(d) else float(r)
        # 굵기: 획 두께(2 x 넓이 / 둘레) / 글자 높이
        cnts, _ = cv2.findContours(sub.astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        per = sum(cv2.arcLength(c, True) for c in cnts) or 1.0
        weight = 2.0 * float(sub.sum()) / per / max(gh, 1.0)
        # 줄 폭: 글자에서 멀리 떨어진 작은 티끌(테두리 옆 점)은 빼고 잰다
        big = [(c[2], c[3]) for c in comps if c[1] >= 0.05 * gh * gh]
        lx0, lx1 = (min(u for u, _ in big), max(v for _, v in big)) if big else (int(xs.min()), int(xs.max()) + 1)
        for _col, area, u, v in comps:
            if (u >= lx1 and u - lx1 <= gh) or (v <= lx0 and lx0 - v <= gh):
                lx0, lx1 = min(lx0, u), max(lx1, v)
        lines.append({
            "bbox": [int(lx0), int(a), int(lx1), int(b) + 1],
            "glyph_h": round(gh, 2),
            "color": _hex(main),
            "accents": [{"color": _hex(g["color"]), "x": [[int(u), int(v)] for u, v in sorted(g["x"])]}
                        for g in accents],
            "stroke_color": _hex(stroke) if stroke is not None else None,
            "stroke_px": round(stroke_px, 2),
            "weight": round(weight, 3),
            "slant": slant_of(sub[a:b + 1, lx0:lx1], gh),
            "bold": weight >= (BOLD_BAND if any(o[1] <= b and o[3] > a for o in tm.ornaments) else BOLD_WEIGHT),
            # 줄의 세로 가운데: 잉크가 몰린 곳(행 10~90%) 기준. 「 」·ー 같은 튀어나온 획에 끌리지 않게
            "cy": round(float(np.mean(np.percentile(ys, [10, 90]))) + 0.5, 2),
        })
    # 정렬: 구분선으로 나뉜 묶음마다 본다. 줄 가운데가 상자 가운데에 가깝고, 묶음의 다른 줄보다 들어가 있거나
    # 묶음에 줄이 하나뿐이면 가운데 정렬
    cx = (x0 + x1) / 2
    cuts = sorted((d[1] + d[3]) / 2 for d in divs)

    def section(ln):
        return sum((ln["bbox"][1] + ln["bbox"][3]) / 2 > c for c in cuts)

    small = [ln for ln in lines if ln["bbox"][1] in thin]
    lines = [ln for ln in lines if ln["bbox"][1] not in thin]
    for ln in lines + small:
        left, _t, right, _b = ln["bbox"]
        mid = (left + right) / 2
        same = [o for o in lines if section(o) == section(ln)] or [ln]
        lmin = min(o["bbox"][0] for o in same)
        if abs(mid - cx) <= 0.06 * bw and (left - lmin > 0.04 * bw or len(same) == 1):
            ln["align"] = "center"
        elif len(same) == 1 and min(left - x0, x1 - right) > 0.1 * bw:
            # 묶음에 줄이 하나이고 양옆이 다 비었다: 영역을 글자보다 한쪽으로 넓게 그렸어도 그 줄은 가운데 정렬
            # (한글 넣기가 원문 줄의 가운데에 맞춘다. 왼쪽 정렬로 보면 한글 길이만큼 한쪽으로 쏠린다)
            ln["align"] = "center"
        elif right >= x1 - 0.04 * bw and left - lmin > 0.15 * bw:
            ln["align"] = "right"
        else:
            ln["align"] = "left"
    _center_widest(lines, x0, x1, cuts)
    _even_bold(lines)
    return {"lines": lines, "dividers": divs, "box_x": [x0, x1], "cuts": cuts, **({"small": small} if small else {})}


_SLANTS = np.arange(-12, 25)  # 재어 볼 기울기 (도)


def slant_of(ink: np.ndarray, gh: float) -> int | None:
    """글 줄 잉크가 오른쪽으로 기운 각도 (도): 그만큼 바로 세웠을 때 세로획이 가장 또렷이 서는 각도.
    똑바른 글은 ±3도, 기울임은 9~13도로 재진다. 글자 넷보다 짧은 줄은 재지 않는다 (None)."""
    if gh <= 0 or ink.shape[1] < 4 * gh:
        return None
    ys, xs = np.nonzero(ink)
    if len(ys) < 50:
        return None
    up = ys - ys.mean()
    score = []
    for a in _SLANTS:
        x = xs + np.tan(np.radians(a)) * up
        cols = np.bincount(np.rint(x - x.min()).astype(int)).astype(float)
        score.append(float((np.diff(cols) ** 2).sum()))
    return int(_SLANTS[int(np.argmax(score))])


def _even_bold(lines: list[dict], gh_key: str = "glyph_h", uniform: bool = True) -> None:
    """줄마다 잰 굵기는 작은 글씨에서 흔들린다 (0.12~0.14): 같은 글씨인 줄 몇 개만 굵은 글자로 잡혀 한글이 줄마다
    굵었다 가늘었다 했다 (1·3·4·5·7·8·9쪽 본문3, 기울인 작은 글씨). 테두리 없는 글 줄끼리 견준다:
    - 굵기가 고르면(차이 BOLD_SPREAD 미만) 모두 같게: 가운데 값이 BOLD_UNIFORM 이상일 때만 굵은 글자.
    - 고르지 않으면: 같은 크기 줄의 획 두께가 두 무리로 갈리면 두꺼운 무리만 굵은 글자 (_split_bold_by_stroke).
      그 밖에는 예전처럼 줄마다 (BOLD_WEIGHT): 크기가 다른 줄이 섞인 영역 (작은 글씨는 굵기를 크게 잰다).
      굵은 글씨 영역(캐릭터 카드 4쪽 0.137~0.19)이 가늘게 바뀌지 않게.
    gh_key: 줄의 글자 높이 키 (지울 때 px ‘glyph_h’, 메타에 쓴 pt ‘glyph_h_pt’). 몇 번 불러도 결과가 같다.
    uniform=False: 고른 줄은 건드리지 않고 획 두께로 가르기만 (한글 넣기가 이미 지운 카드의 메타 줄에 쓸 때).
    테두리 글자(이름표 띠)는 따로 둔다."""
    # bold_src: 원문의 <b> 표시로 정한 줄 (erase._bold_from_source)은 다시 재지 않는다
    body = [ln for ln in lines if not ln.get("stroke_color") and ln.get("weight") is not None and not ln.get("bold_src")]
    if len(body) < 2:
        return
    ws = sorted(float(ln["weight"]) for ln in body)
    med = ws[len(ws) // 2] if len(ws) % 2 else (ws[len(ws) // 2 - 1] + ws[len(ws) // 2]) / 2
    if med <= 0:
        return
    if (ws[-1] - ws[0]) / med < BOLD_SPREAD:
        if uniform:
            for ln in body:
                ln["bold"] = med >= BOLD_UNIFORM
        return
    _split_bold_by_stroke(body, gh_key)


def split_bold_lines(lines: list[dict], gh_key: str = "glyph_h_pt") -> None:
    """한글 넣기가 메타의 줄로 굵기를 다시 고를 때 (typeset_compose): 획 두께로 가르기만 한다."""
    _even_bold(lines, gh_key, uniform=False)


def _split_bold_by_stroke(body: list[dict], gh_key: str) -> None:
    """굵기가 고르지 않은 같은 크기 글 줄: 획 두께(굵기 × 글자 높이)가 두 무리로 뚜렷이 갈리면 두꺼운 무리만 굵은 글자.
    굵기는 줄의 글자 높이로 나눈 값이라, 높은 획이 적은 짧은 줄(“at round's end.”)은 높이가 작게 재져 보통 글씨가
    굵게 잡혔다 (그림 카드 1~3쪽 본문2: 보통 줄 0.12~0.16, 굵은 제목 줄 0.18). 획 두께는 보통 0.55~0.61, 굵은 0.86~0.91로
    깨끗이 갈린다. 크기가 다른 줄이 섞였거나(작은 글씨는 굵기를 크게 잰다) 뚜렷한 틈이 없으면 줄마다 잰 값 그대로."""
    if any(ln.get(gh_key) is None for ln in body):
        return
    ghs = sorted(float(ln[gh_key]) for ln in body)
    gh_ref = ghs[min(len(ghs) - 1, int(0.75 * len(ghs)))]  # 높은 획이 있는 줄의 높이 (대문자·올림 획)
    if gh_ref <= 0 or ghs[0] < BOLD_SAME_SIZE * gh_ref:
        return
    strokes = sorted((float(ln["weight"]) * float(ln[gh_key]), i) for i, ln in enumerate(body))
    if strokes[0][0] <= 0:  # 잉크를 못 잰 줄이 있으면 가르지 않는다 (0으로 나눈 틈이 다른 줄을 모두 굵게 만든다)
        return
    ratios = [(strokes[k + 1][0] / strokes[k][0], k) for k in range(len(strokes) - 1)]
    gap, k = max(ratios)
    if gap < BOLD_STROKE_GAP:
        return
    upper = [s for s, _ in strokes[k + 1:]]
    if upper[len(upper) // 2] / gh_ref < BOLD_WEIGHT:  # 두꺼운 무리도 굵은 글자만큼 두껍지 않다: 가는 글꼴의 잡음
        return
    lower = [s for s, _ in strokes[:k + 1]]
    lower_bold = lower[len(lower) // 2] / gh_ref >= BOLD_UNIFORM
    for j, (_s, i) in enumerate(strokes):
        body[i]["bold"] = True if j > k else lower_bold


def _center_widest(lines: list[dict], x0: float, x1: float, cuts: list) -> None:
    """가운데 정렬 묶음의 가장 긴 줄: 다른 줄보다 들어가 있지 않아 ‘left’로 잡힌다. 그 줄도 상자 가운데에 있고
    묶음의 다른 줄이 모두 가운데 정렬이면 가운데 정렬 (한글이 짧아져도 왼쪽으로 쏠리지 않게)."""
    cx, bw = (x0 + x1) / 2, max(1.0, x1 - x0)

    def section(ln):
        return sum((ln["bbox"][1] + ln["bbox"][3]) / 2 > c for c in cuts)

    for ln in lines:
        if ln.get("align") != "left":
            continue
        others = [o for o in lines if o is not ln and section(o) == section(ln) and not o.get("keep")]
        mid = (ln["bbox"][0] + ln["bbox"][2]) / 2
        if others and all(o.get("align") == "center" for o in others) and abs(mid - cx) <= 0.06 * bw:
            ln["align"] = "center"


_WORD = __import__("re").compile(r"[ぁ-んァ-ヶ一-龯々A-Za-zＡ-Ｚａ-ｚ가-힣]")
_TOKEN = __import__("re").compile(r"\[\[[^\[\]]*\]\]|</?(?:b|i|c\d+)>")


def is_icon_line(text: str) -> bool:
    """아이콘·숫자·기호만 있는 줄 (예: ‘4[[coin]] [[tile]]’). 번역해도 같으므로 원문 그대로 둔다."""
    return not _WORD.search(_TOKEN.sub("", text))


def _ink_segments(row_cols: np.ndarray) -> list[tuple[int, int]]:
    """잉크가 있는 열(bool)을 틈으로 나눈 덩이 [(시작, 끝)]."""
    xs = np.nonzero(row_cols)[0]
    if not len(xs):
        return []
    segs, start = [], xs[0]
    for a, b in zip(xs[:-1], xs[1:]):
        if b - a > 1:
            segs.append((int(start), int(a + 1)))
            start = b
    segs.append((int(start), int(xs[-1] + 1)))
    return segs


def fill_line_gaps(tm: "TextMask", img: np.ndarray, ln: dict, allowed: np.ndarray | None = None) -> int:
    """원문과 맞춘 줄 안에 넓게 빈 곳(GAP_MIN 글자 넘게)이 있으면, 그 자리에서만 배경과 조금(GAP_DIFF) 다른 픽셀을
    지울 글자로 더한다. 그림 위 연한 회색 글자는 STRONG 기준으로는 일부만 잡혀, 줄 중간 글자가 지워지지 않고
    남던 것 (예: 회색 인용문 앞부분). allowed: 지워도 되는 곳 (보호 영역·글자 상자 밖은 False). 더한 픽셀 수."""
    x0, y0, x1, y1 = (int(v) for v in ln["bbox"])
    gh = float(ln.get("glyph_h") or 0)
    H, W = tm.mask.shape
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    if gh <= 0 or x1 - x0 < 3 * gh or y1 <= y0:
        return 0
    segs = _ink_segments(tm.mask[y0:y1, x0:x1].any(axis=0))
    gaps = [(a[1], b[0]) for a, b in zip(segs[:-1], segs[1:]) if b[0] - a[1] > GAP_MIN * gh]
    if not gaps:
        return 0
    pad = int(max(2, 0.3 * gh))
    by0, by1 = max(0, y0 - pad), min(H, y1 + pad)
    band = img[by0:by1, max(0, x0 - int(2 * gh)):min(W, x1 + int(2 * gh))].astype(np.float32)
    bx0 = max(0, x0 - int(2 * gh))
    k = int(max(15, min(81, 3 * gh))) | 1  # 글자보다 넓은 창의 중앙값 = 배경
    med = np.dstack([cv2.medianBlur(np.ascontiguousarray(band[..., c]).astype(np.uint8), k)
                     for c in range(3)]).astype(np.float32)
    cand = np.abs(band - med).max(axis=2) > GAP_DIFF
    ink = ln.get("color")
    if not ink:
        return 0
    col = np.array([int(ink[i:i + 2], 16) for i in (1, 3, 5)], np.float32)
    cand &= np.abs(band - col).max(axis=2) < GAP_COLOR_TOL  # 그 줄 글자색에 가까운 것만 (바쁜 배경의 티끌·테두리 색 빼기)
    added = 0
    for a, b in gaps:
        ga, gb = x0 + a - bx0, x0 + b - bx0
        sub = cand[:, ga:gb]
        if sub.sum() < 0.02 * sub.size:
            continue  # 정말 빈 곳 (낱말 사이 넓은 띄어쓰기 등)
        sub = cv2.dilate(sub.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        if allowed is not None:
            sub &= allowed[by0:by1, x0 + a:x0 + b]
        region = tm.mask[by0:by1, x0 + a:x0 + b]
        added += int((sub & ~region).sum())
        region |= sub
    return added


def _trim_stray_end(tm: "TextMask", ln: dict, text: str) -> bool:
    """줄 맨 앞·맨 뒤에 넓은 틈을 두고 떨어진 작은 조각(글자 하나 크기)이 원문에 없으면 줄에서 뺀다.
    예: 제목 영역 왼쪽 위 배지 안의 숫자 ‘5’가 ‘緊急クエスト’ 줄에 붙어 같이 지워지던 것.
    원문 그 끝이 숫자·기호면 진짜 글자일 수 있어 그대로 둔다. 줄 상자(ln["bbox"])를 고친다."""
    from app.icons import TOKEN_RE, _line_units

    x0, y0, x1, y1 = ln["bbox"]
    gh = float(ln.get("glyph_h") or 0)
    plain = TOKEN_RE.sub("■", text).strip()
    if gh <= 0 or len(plain) < 2 or x1 - x0 < 4 * gh:
        return False
    cols = tm.mask[max(0, y0):y1, max(0, x0):x1].any(axis=0)
    xs = np.nonzero(cols)[0]
    if len(xs) < 2:
        return False
    # 잉크가 있는 열을 틈으로 나눈 덩이들
    segs, start = [], xs[0]
    for a, b in zip(xs[:-1], xs[1:]):
        if b - a > 1:
            segs.append((start, a + 1))
            start = b
    segs.append((start, xs[-1] + 1))
    if len(segs) < 2:
        return False
    changed = False
    for end in ("left", "right"):
        if len(segs) < 2:
            break
        s, nxt = (segs[0], segs[1]) if end == "left" else (segs[-1], segs[-2])
        gap = (nxt[0] - s[1]) if end == "left" else (s[0] - nxt[1])
        ch = plain[0] if end == "left" else plain[-1]
        rest = (segs[-1][1] - nxt[0]) if end == "left" else (nxt[1] - segs[0][0])
        need = TRIM_KEEP * _line_units(text) * gh  # 원문 글자가 차지할 폭 (어림)
        if (gap >= 2.5 * gh and s[1] - s[0] <= 1.6 * gh and rest >= need
                and not re.match(r"[0-9０-９+＋\-−×xX■]", ch)):
            a, b = x0 + int(s[0]), x0 + int(s[1])
            tm.mask[max(0, y0 - int(gh)):y1 + int(gh), max(0, a - 2):b + 2] = False
            segs = segs[1:] if end == "left" else segs[:-1]
            changed = True
    if changed:
        ln["bbox"] = [x0 + int(segs[0][0]), y0, x0 + int(segs[-1][1]), y1]
    return changed


CHAR_W = 1.05  # 글자 한 개의 폭 / 줄의 글자 높이 (일본어 본문에서 0.98~1.16)
CLEAR_FIT = 0.15  # 줄 폭이 글자 수 × 글자 크기와 평균 이만큼 안에서 맞으면 확실히 그 원문의 줄들로 본다
CLEAR_GAP = 0.03  # 다른 줄을 골라도 이만큼 안에서 비슷하게 맞으면 폭만으로는 확실하지 않은 것으로 본다
HEIGHT_GAP = 0.03  # 그때는 글자 높이가 이만큼 더 고른 쪽을 고른다 (본문 줄끼리는 글자 크기가 같다)
THIN_LINE = 0.4  # 큰 그림 옆의 얇은 줄도 글자 높이의 이만큼은 되어야 글 줄 후보로 본다 (각주)
LABEL_TALL = 1.6  # 영문·기호와 아이콘뿐인 줄이 본문 글자보다 이만큼 크면 그림의 일부로 본다
MAX_FITS = 5000  # 견줄 조합 수의 상한 (줄 14개에서 6개를 빼면 3003)


def _clear_lines(lines: list[dict], src: list[str]) -> list[dict] | None:
    """원문 줄과 확실히 맞는 줄들 (원문 차례대로). 줄마다 폭이 ‘글자 수 × 그 줄의 글자 크기’와 맞는지 보므로, 그림·문양·큰
    숫자가 여러 개 섞여 있거나 각주처럼 글자 크기가 다른 줄이 있어도 가려낸다. 확실하지 않으면 None.
    아이콘이 든 줄은 아이콘 크기를 몰라 재지 않는다 (차례만 맞추고, 여럿이면 폭이 가까운 줄)."""
    from itertools import combinations
    from math import comb

    from app.icons import TOKEN_RE, _line_units

    plain = [j for j, t in enumerate(src) if not is_icon_line(t) and not TOKEN_RE.search(t)]
    mixed = [j for j, t in enumerate(src) if not is_icon_line(t) and TOKEN_RE.search(t)]
    if len(plain) < 2 or len(lines) < len(src) or comb(len(lines), len(src)) > MAX_FITS:
        return None  # 글 한 줄은 우연히 맞는 그림 조각이 많다
    # 영어 대문자는 반각(0.5)보다 넓다 (‘START (通過/STOP) で’)
    src = [_TOKEN.sub(lambda m: m[0] if m[0].startswith("[[") else "", t) for t in src]  # <b> 같은 서식 태그는 폭이 없다
    units = [_line_units(t) + 0.25 * sum("A" <= ch <= "Z" for ch in TOKEN_RE.sub("", t)) for t in src]
    # 숫자는 글꼴에 따라 반각부터 전각까지다 (‘6を9、9を6として’): 그 사이의 폭이면 맞는 것으로 본다
    wide = [u + 0.5 * sum("0" <= ch <= "9" for ch in TOKEN_RE.sub("", t)) for u, t in zip(units, src)]

    def misfit(ln, lo: float, hi: float) -> float:
        n = (ln["bbox"][2] - ln["bbox"][0]) / max(ln["glyph_h"] * CHAR_W, 1e-6)  # 이 줄에 들어가는 글자 수
        return max(0.0, 1 - n / max(lo, 1e-6), n / max(hi, 1e-6) - 1)
    off = [[misfit(ln, lo, hi) for lo, hi in zip(units, wide)] for ln in lines]
    fits: dict[tuple, tuple] = {}  # 재는 줄의 짝 -> (어긋남, 아이콘 섞인 줄의 어긋남, 줄 번호들)
    for keep in combinations(range(len(lines)), len(src)):
        errs = [off[keep[j]][j] for j in plain]
        err = sum(errs) / len(errs)
        if err <= CLEAR_FIT and max(errs) <= 2 * CLEAR_FIT:
            fit = (err, sum(off[keep[j]][j] for j in mixed), keep)
            key = tuple(keep[j] for j in plain)
            fits[key] = min(fits.get(key, fit), fit)
    if not fits:
        return None

    def uneven(key: tuple) -> float:
        hs = [lines[i]["glyph_h"] for i in key]
        return float(np.std(hs) / np.mean(hs))

    best = min(fits, key=fits.get)
    near = [k for k, f in fits.items() if f[0] - fits[best][0] < CLEAR_GAP]
    if len(near) > 1:
        ranked = sorted((uneven(k), k) for k in near)
        if ranked[1][0] - ranked[0][0] < HEIGHT_GAP:
            return None  # 폭도 높이도 비슷한 이름표와 본문 줄처럼 어느 쪽인지 알 수 없다
        best = ranked[0][1]
    return [lines[i] for i in fits[best][2]]


def _extra_lines(lines: list[dict], src: list[str], box_y: tuple | None = None,
                 glyph_px: float | None = None, edge_y: tuple | None = None) -> list[dict]:
    """찾은 줄이 원문보다 많을 때 원문에 없는 줄을 고른다.
    줄 폭이 원문 줄 길이(글자 수)와 가장 잘 맞게 남는 줄을 뺀다 (원문이 빠뜨린 숫자 타일·카드 번호 등).
    폭이 같게 맞으면 상자 위·아래 끝에 붙은 줄(띠 안으로 들어온 그림 조각)을 먼저 뺀다. 그다음은 영역의 대표 글자
    크기(glyph_px)를 알면 그와 가장 다른 줄부터 (주사위 속 큰 숫자·작은 카드 번호), 모르면 글자가 작은 줄부터 뺀다.
    (원문이 한 줄이면 폭 맞춤은 늘 같아서, 작은 줄부터 빼면 진짜 글 줄 대신 주사위 숫자 줄이 남았다: 2쪽)"""
    from itertools import combinations

    from app.icons import TOKEN_RE, _line_units

    n_drop = len(lines) - len(src)
    if n_drop <= 0:
        return []
    # 영역 지정의 보호 영역(읽기 제외: 카드 번호 등) 안의 줄부터 뺀다 (erase._mark_protected_lines)
    prot = [ln for ln in lines if ln.get("protected")][:n_drop]
    if prot:
        rest = [ln for ln in lines if ln not in prot]
        return prot + (_extra_lines(rest, src, box_y, glyph_px, edge_y) if len(prot) < n_drop else [])

    # 글자 크기까지 확실히 맞는 줄들이 있으면 나머지를 뺀다. 카드 전체를 영역으로 잡으면 문양·큰 숫자가 여러 줄로 잡히는데,
    # 작은 줄부터 빼면 그것들이 남고 본문이 빠져, 본문은 지우지 않고 한글이 그림 위에 들어갔다
    clear = _clear_lines(lines, src)
    if clear is not None:
        return [ln for ln in lines if not any(ln is c for c in clear)]

    def smallest() -> list[dict]:
        out: list[dict] = []
        while len(lines) - len(out) > len(src):
            out.append(min((ln for ln in lines if ln not in out), key=lambda ln: ln["glyph_h"]))
        return out

    if n_drop > 3 or len(lines) > 14:
        return smallest()

    def at_edge(ln) -> bool:  # 상자 위·아래 끝에 닿은 줄: 글자 줄은 보통 상자 가장자리에 붙지 않는다
        return box_y is not None and (ln["bbox"][1] <= box_y[0] + 1 or ln["bbox"][3] >= box_y[1] - 1)

    # 가늘고 긴 구분선 조각: 어떤 원문 줄도 그 높이의 글자로는 그만큼 길 수 없다. 폭 맞춤보다 먼저 뺀다
    # (폭 맞춤이 구분선을 긴 글 줄로 보고 짧은 이름표 줄을 빼, 이름표의 일본어가 남았다)
    longest = max((_line_units(t) for t in src), default=0)
    rules = [ln for ln in lines if glyph_px and ln["glyph_h"] < 0.5 * glyph_px
             and ln["bbox"][2] - ln["bbox"][0] > 2 * (longest + 2) * ln["glyph_h"]][:n_drop]
    if rules:
        rest = [ln for ln in lines if ln not in rules]
        return rules + (_extra_lines(rest, src, box_y, glyph_px, edge_y) if len(rules) < n_drop else [])

    # 상자 끝에 닿은 짧은 조각(글자 3개 폭 미만: 구석에 걸친 그림·테두리 조각)은 폭 맞춤보다 먼저 뺀다. 폭 맞춤이 그 조각
    # 대신 짧은 이름표 줄(‘常時効果’)을 빼 이름표가 지워지지 않던 것 (9쪽)
    ey = edge_y or box_y
    # 원문의 짧은 줄(3글자 이하)과 폭이 맞는 줄은 조각으로 보지 않는다 (진짜 ‘3’·‘+1’ 줄을 빼지 않게)
    ghs = sorted(ln["glyph_h"] for ln in lines)
    gh_med = ghs[len(ghs) // 2] if ghs else 0
    short_w = [_line_units(t) * gh_med for t in src
               if 0 < _line_units(t) <= 3 and TOKEN_RE.sub("", t).strip()]  # 아이콘만 있는 줄은 지우지 않는 줄

    def fits_short(ln) -> bool:
        w = ln["bbox"][2] - ln["bbox"][0]
        return any(abs(w - e) <= 0.4 * e for e in short_w)
    stubs = [ln for ln in lines if ey is not None and ln["bbox"][2] - ln["bbox"][0] < 3 * ln["glyph_h"]
             and (ln["bbox"][1] <= ey[0] + 3 or ln["bbox"][3] >= ey[1] - 3) and not fits_short(ln)]
    if stubs:
        stubs = sorted(stubs, key=lambda ln: ln["bbox"][2] - ln["bbox"][0])[:n_drop]
        if len(stubs) == n_drop:
            return stubs
        rest = [ln for ln in lines if ln not in stubs]
        return stubs + _extra_lines(rest, src, box_y, glyph_px)
    widths = [ln["bbox"][2] - ln["bbox"][0] for ln in lines]
    units = [_line_units(t) for t in src]
    icon_only = [bool(TOKEN_RE.findall(t)) and not TOKEN_RE.sub("", t).strip() for t in src]
    best, best_key = None, None
    for drop in combinations(range(len(lines)), n_drop):
        keep = [i for i in range(len(lines)) if i not in drop]
        txt = [(i, j) for i, j in zip(keep, range(len(src))) if not icon_only[j]] or list(zip(keep, range(len(src))))
        r = sum(widths[i] for i, _j in txt) / max(sum(units[j] for _i, j in txt), 1e-6)
        err = sum(abs(widths[i] - units[j] * r) for i, j in txt) / max(sum(widths[i] for i, _j in txt), 1)
        size_key = (-sum(abs(lines[i]["glyph_h"] - glyph_px) for i in drop) if glyph_px
                    else sum(lines[i]["glyph_h"] for i in drop))
        key = (round(err, 2), sum(1 for i in keep if at_edge(lines[i])), size_key)
        if best_key is None or key < best_key:
            best, best_key = drop, key
    if best is None or best_key[0] >= 0.35:
        return smallest()
    return [lines[i] for i in best]


def _line_tails(core: np.ndarray, lines: list[dict], allowed: np.ndarray) -> np.ndarray:
    """지울 줄의 글자 가운데 줄 둘레(allowed) 밖으로 나간 획과 그 흐린 가장자리. 줄 상자는 잉크가 적은 행을 빼고 재므로
    소문자가 대부분인 줄에서는 하나뿐인 y·p의 꼬리가 상자에서 빠져, 꼬리 끝이 점으로 남았다."""
    out = np.zeros_like(allowed)
    if not lines or not (core & ~allowed).any():
        return out
    H, W = core.shape
    boxes = np.zeros_like(allowed)
    for ln in lines:
        if not ln.get("keep"):
            x0, y0, x1, y1 = ln["bbox"]
            boxes[max(0, y0):min(H, y1), max(0, x0):min(W, x1)] = True
    n, lab = cv2.connectedComponents(core.astype(np.uint8), connectivity=8)
    total = np.bincount(lab.ravel(), minlength=n)
    # 절반 넘게 줄 안에 있는 조각만 그 줄의 글자다. 줄 상자 위에 따로 떨어진 i의 점은 줄 둘레에 절반 넘게 들어 있으면
    dot = total <= (0.3 * max(ln["glyph_h"] for ln in lines)) ** 2
    tails = (((np.bincount(lab[boxes], minlength=n) >= 0.5 * total)
              | (dot & (np.bincount(lab[allowed], minlength=n) >= 0.5 * total)))
             & (np.bincount(lab[~allowed], minlength=n) > 0))
    tails[0] = False
    if tails.any():
        r = max(4, int(0.2 * max(ln["glyph_h"] for ln in lines)))
        out = cv2.dilate(tails[lab].astype(np.uint8), _disk(r)).astype(bool)
    return out


_CJK = re.compile(r"[ぁ-んァ-ヶ一-龯々가-힣]")


def _picture_labels(lines: list[dict], src: list[str]) -> list[int]:
    """그림의 일부로 보고 원본 그대로 둘 원문 줄 번호: 아이콘과 영문·숫자·기호뿐인 줄(‘FREE [[?]]’, ‘[[?]] or [[?]] +1/1’) 가운데
    이름 없는 아이콘이 있거나(지우면 다시 그릴 수 없다) 본문보다 훨씬 크게 그려진 것. 본문이 일본어·한국어이고 나머지 줄을
    확실히 찾았을 때만 (아니면 [])."""
    labels = [i for i, t in enumerate(src) if "[[" in t and not is_icon_line(t) and not _CJK.search(_TOKEN.sub("", t))]
    body = [t for i, t in enumerate(src) if i not in labels and not is_icon_line(t)]
    found = _clear_lines(lines, body) if labels and all(_CJK.search(t) for t in body) else None
    if found is None:
        return []
    out = [i for i in labels if "[[?]]" in src[i]]
    rest = [i for i in range(len(src)) if i not in out and not is_icon_line(src[i])]
    tall = LABEL_TALL * float(np.median([ln["glyph_h"] for ln in found]))
    for i, ln in zip(rest, _clear_lines(lines, [src[i] for i in rest]) or []):
        if i in labels and ln["glyph_h"] > tall:
            out.append(i)
    return sorted(out)


def _misplaced_labels(kept: list[dict], src: list[str], on_icon: list[dict], core: np.ndarray) -> list[int]:
    """영문·기호뿐인 원문 줄(‘FREE FREE’)이 그 글이 들어갈 수 없게 짧은 줄과 짝지어진 것의 번호: 그 줄은 글자가 아니라 문양이다.
    아이콘 바로 위에 인쇄된 ‘FREE’ 줄을 아이콘 자리로 보고 빼면(on_icon), 남은 문양이 줄 수를 채워 문양이 지워졌다.
    일본어·한국어 본문을 확실히 찾았을 때만 (아니면 [])."""
    from app.icons import _line_units

    if len(kept) != len(src):
        return []
    body = [(ln, t) for ln, t in zip(kept, src) if not is_icon_line(t) and _CJK.search(_TOKEN.sub("", t))]
    if _clear_lines([ln for ln, _t in body], [t for _ln, t in body]) is None:
        return []
    tall = LABEL_TALL * float(np.median([ln["glyph_h"] for ln, _t in body]))

    def fill(ln, units: float) -> float:  # 줄 폭 / 그 줄 글자 크기로 쓴 글의 폭
        return (ln["bbox"][2] - ln["bbox"][0]) / max(units * CHAR_W * ln["glyph_h"], 1e-6)
    out = []
    for j, (ln, t) in enumerate(zip(kept, src)):
        text = _TOKEN.sub("", t).strip()
        if "[[" in t or is_icon_line(t) or _CJK.search(text) or len(text) < 3:  # ‘II’는 글자가 가늘어 폭으로 알 수 없다
            continue
        units = _line_units(text) + 0.25 * sum("A" <= ch <= "Z" for ch in text)  # _clear_lines와 같은 대문자 폭
        # ‘FREE’처럼 짧은 글은 문양 폭으로도 절반이 찬다: 본문보다 훨씬 크고, 뺀 줄에 그 글이 들어갈 때는 더 엄하게 본다.
        # 좁은 글꼴의 큰 제목도 폭은 문양과 같지만 글자마다 떨어져 있다 (문양은 한두 덩이)
        x0, y0, x1, y1 = (max(0, int(v)) for v in ln["bbox"])
        pieces = len(_ink_segments(core[y0:y1, x0:x1].any(axis=0)))
        strict = (ln["glyph_h"] > tall and pieces < 0.5 * len(re.sub(r"\s", "", text))
                  and any(fill(o, units) >= 1 - CLEAR_FIT for o in on_icon))
        if fill(ln, units) < (1 - 2 * CLEAR_FIT if strict else 0.35):
            out.append(j)
    return out


def without_lines(text: str, idx) -> str:
    """빈 줄을 뺀 번호가 idx인 줄을 뺀 글."""
    out, n = [], 0
    for t in text.split("\n"):
        if t.strip():
            n += 1
            if n - 1 in idx:
                continue
        out.append(t)
    return "\n".join(out)


def _piece_of(ln: dict, body: dict) -> bool:
    """ln이 body 줄 글자의 떨어져 나온 획인가 (바로 붙어 있고 얇고 그 줄의 폭 안: ‘3’의 윗부분)."""
    a, b = ln["bbox"], body["bbox"]
    gap = max(a[1] - b[3], b[1] - a[3])
    if a[2] - a[0] > 4 * (a[3] - a[1]):
        return False  # 넓고 납작한 것은 획이 아니라 밑줄·장식 선이다
    return gap <= 2 and a[3] - a[1] < 0.5 * body["glyph_h"] and a[0] >= b[0] - 2 and a[2] <= b[2] + 2


def match_source_lines(tm: TextMask, lay: dict, source: str, icon_rows: list | None = None,
                       img: np.ndarray | None = None, allowed_px: np.ndarray | None = None,
                       keep_idx: list[int] | None = None, keep_rows: list | None = None,
                       _info: dict | None = None) -> dict:
    """찾은 줄을 읽은 원문 줄에 맞춘다. tm.mask를 고친다(남길 줄은 지우지 않음).

    - 원문보다 줄이 많으면 가장 작은 글자 줄(카드 번호 ‘A-001’ 같은 것)부터 원문에 없는 줄로 보고 남긴다
    - 아이콘·숫자만 있는 원문 줄은 그 자리를 지우지 않고 keep=True로 표시 (한글 넣기도 그리지 않는다)
    - keep_idx: 원본 그대로 남길 원문 줄 번호 (빈 줄 뺀 기준. 아이콘 문단만 원본 그대로인 칸), keep_rows: 그 칸 아이콘
      자리의 세로 범위 (sub px). 그 줄도 keep=True로 남긴다. 남길 줄을 확실히 찾지 못하면 영역을 하나도 지우지 않고
      keep_failed=True (_match_keeping)
    _info: 주면 원문 줄과 맞췄는지 적는다 ({"matched": bool})
    """
    if keep_idx is not None:
        return _match_keeping(tm, lay, source, keep_idx, keep_rows or [], icon_rows, img, allowed_px)
    src = [t for t in source.split("\n") if t.strip()]
    lines = list(lay.get("lines") or [])
    small = lay.get("small") or []
    lay = {k: v for k, v in lay.items() if k != "small"}
    if not src or not lines:
        return lay
    if small:  # 큰 그림에 견줘 얇아서 뺀 줄: 그 줄까지 있어야 본문이 확실히 맞을 때만 넣는다
        body = [t for t in src if not is_icon_line(t) and _CJK.search(_TOKEN.sub("", t))]
        more = sorted(lines + small, key=lambda ln: ln["bbox"][1])
        if _clear_lines(lines, body) is None and _clear_lines(more, body) is not None:
            lines = more
    labels = _picture_labels(lines, src) if _info is None else []
    if labels:
        src = [t for i, t in enumerate(src) if i not in labels]
        lay["kept_labels"] = labels
        tm.notes.append(f"그림의 일부인 줄 {len(labels)}개는 지우지 않음")
    all_src, on = src, []
    src_text = [t for t in src if not is_icon_line(t)]
    if len(src_text) < len(src):
        # 색 그림 아이콘만 있는 줄(예: 큰 칼 두 개)은 글자로 잡히지 않는다: 그 줄은 그대로 두고 글 줄끼리 맞춘다.
        # 아이콘 자리(icon_rows: 아이콘만 있는 줄의 아이콘 세로 범위)를 알면, 그 높이에 잡힌 줄이 없을 때만.
        def on_icon(ln) -> bool:
            y0, y1 = ln["bbox"][1], ln["bbox"][3]
            return any(min(y1, b) - max(y0, a) > 0.5 * max(1, y1 - y0) for a, b in icon_rows or [])

        if icon_rows is not None:
            # 아이콘 자리에 잡힌 줄은 아이콘 조각이다: 지우지 않고 빼 둔 뒤, 남은 줄을 글 줄끼리 맞춘다
            # (그대로 두면 아이콘 조각이 줄 수를 늘려 카드 번호가 제목 자리를 차지하는 식으로 한 칸씩 밀린다)
            # 글 줄과 확실히 맞는 줄은 빼지 않는다: 못 알아본 아이콘의 자리가 본문 줄로 잘못 잡힌 카드에서 그 줄이 지워지지 않았다
            sure = [ln for ln, t in zip(_clear_lines(lines, src_text) or [], src_text) if "[[" not in t]
            on = [ln for ln in lines if on_icon(ln) and not any(ln is c for c in sure)]
            if on:
                H_, W_ = tm.mask.shape
                for ln in on:
                    x0, y0, x1, y1 = ln["bbox"]
                    pad = int(max(3, 0.35 * ln["glyph_h"]))
                    tm.mask[max(0, y0 - pad):min(H_, y1 + pad), max(0, x0 - pad):min(W_, x1 + pad)] = False
                lines = [ln for ln in lines if not any(ln is x for x in on)]
                if not lines:
                    return {**lay, "lines": []}
            src = src_text
        elif len(lines) == len(src_text) or (_clear_lines(lines, src) is None and _clear_lines(lines, src_text) is not None):
            # 뒤쪽: 숫자만 있는 줄(쪽 번호 ‘- 45 -’ 등)은 글자로 잡히지 않고 그림 조각이 그 수를 채운 경우. 그대로 두면 짝이
            # 한 칸씩 밀려 마지막 글 줄이 숫자 줄로 남았다
            src = src_text
    extra = _extra_lines(lines, src, lay.get("box_y"), tm.glyph_px or None, lay.get("edge_y"))
    kept = [ln for ln in lines if ln not in extra]
    wrong = _misplaced_labels(kept, src, on, tm.core) if _info is None and not labels else []
    if wrong:  # 그 자리의 줄(문양)은 되살리고, 원문 줄은 그림의 일부로 남긴다
        at = [i for i, t in enumerate(all_src) if src is not src_text or not is_icon_line(t)]
        labels = lay["kept_labels"] = [at[j] for j in wrong]
        extra = extra + [kept[j] for j in wrong]
        kept = [ln for j, ln in enumerate(kept) if j not in wrong]
        src = [t for j, t in enumerate(src) if j not in wrong]
        tm.notes.append(f"자리를 찾지 못한 영문 줄 {len(labels)}개는 지우지 않음")
    restore = [ln for ln in extra if len(kept) != len(src) or not any(_piece_of(ln, k) for k in kept)]
    if _info is not None:
        _info["matched"] = len(kept) == len(src)
    if len(kept) == len(src):
        for ln, t in zip(kept, src):
            if is_icon_line(t):
                ln["keep"] = True
                restore.append(ln)
    H, W = tm.mask.shape
    if len(kept) == len(src):
        trimmed = 0
        for ln, t in zip(kept, src):
            if not ln.get("keep") and _trim_stray_end(tm, ln, t):
                trimmed += 1
        # 줄 끝 조각을 정리한 뒤에(빼낸 배지 숫자와 줄 사이 틈을 채우지 않게) 줄 안의 넓은 빈 곳에서 연한 글자를 다시 찾는다
        if img is not None:
            refound = sum(fill_line_gaps(tm, img, ln, allowed=allowed_px) for ln in kept if not ln.get("keep"))
            if refound:
                tm.notes.append("줄 안에서 연한 글자를 더 찾아 지움")
        if trimmed:
            tm.notes.append(f"줄 끝에 떨어진 원문에 없는 조각 {trimmed}개는 지우지 않음")
        # 원문 줄과 맞으면: 지울 줄(아이콘만 있는 줄 빼고) 둘레 밖의 지울 픽셀은 원문에 없는 것(작은 카드 번호 등)이라 남긴다
        allowed = np.zeros_like(tm.mask)
        for ln in kept:
            if ln.get("keep"):
                continue
            x0, y0, x1, y1 = ln["bbox"]
            pad = int(max(4, 0.5 * ln["glyph_h"]))
            allowed[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)] = True
        tm.mask &= allowed | _line_tails(tm.core, kept, allowed)
    before = tm.mask.copy() if labels else None
    for ln in restore:
        x0, y0, x1, y1 = ln["bbox"]
        pad = int(max(3, 0.35 * ln["glyph_h"]))
        tm.mask[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)] = False
    if labels:
        # 남긴 그림 줄이 본문에 바짝 붙어 있으면 둘레 여백이 본문 줄의 윗부분까지 되살린다: 지울 줄의 자리는 돌려놓는다
        for ln in kept:
            if not ln.get("keep"):
                x0, y0, x1, y1 = (max(0, v) for v in ln["bbox"])
                tm.mask[y0:y1, x0:x1] = before[y0:y1, x0:x1]
        for ln in restore:
            x0, y0, x1, y1 = (max(0, v) for v in ln["bbox"])
            tm.mask[y0:y1, x0:x1] = False
        lay["kept_boxes"] = [ln["bbox"] for ln in restore]  # 그 줄의 아이콘을 본문 아이콘으로 지우지 않게 (erase)
    if lay.get("box_x"):  # 원문에 없는 줄·아이콘 조각을 뺀 뒤 정렬을 다시 본다
        _center_widest(kept, lay["box_x"][0], lay["box_x"][1], lay.get("cuts") or [])
    out = dict(lay)
    out["lines"] = kept
    if extra:
        out["extra"] = extra  # 원문에 없는 줄 (이름표를 읽지 못한 칸을 알린다: erase._unread_label)
        tm.notes.append(f"원문에 없는 줄 {len(extra)}개는 지우지 않음")
    return out


def _match_keeping(tm: TextMask, lay: dict, source: str, keep_idx: list[int], keep_rows: list,
                   icon_rows: list | None, img: np.ndarray | None, allowed_px: np.ndarray | None) -> dict:
    """아이콘 문단만 원본 그대로인 칸: 남길 원문 줄(keep_idx)이 찾은 줄 중 어느 것인지 정해 keep=True로 남기고, 나머지 줄만
    원문의 나머지 줄에 맞춰 지운다. 남길 줄은 이렇게 찾는다 (확실할 때만):
    1) 카드 보기의 아이콘 자리(keep_rows) 높이에 잡힌 줄이 남길 줄 수와 같으면 그 줄들
    2) 남길 줄이 아이콘 줄뿐이고 그 자리에 잡힌 줄이 없으면 (색 그림 아이콘은 글자로 잡히지 않는다) 남길 줄 없음
       (아이콘 자리는 지우기가 지킨다)
    3) 찾은 줄 수가 원문 줄 수와 같으면 순서대로 (아이콘 자리에 잡힌 줄이 남길 줄이 아니면 맞지 않음)
    어느 것도 아니거나 나머지 줄을 맞추지 못하면 영역을 하나도 지우지 않고 keep_failed=True
    (아이콘 줄을 글 줄로 잘못 맞춰 지우는 것보다 칸 전체를 원본 그대로 두는 것이 안전하다)."""
    src_all = [t for t in source.split("\n") if t.strip()]
    lines = list(lay.get("lines") or [])
    keep_set = {i for i in keep_idx if 0 <= i < len(src_all)}

    def fail(why: str) -> dict:
        tm.mask[:] = False
        tm.core[:] = False
        tm.notes.append(f"원본 그대로 둘 문단의 줄을 찾지 못해 이 영역은 지우지 않음 ({why})")
        return {**lay, "lines": [], "keep_failed": True}

    rest_src = [t for i, t in enumerate(src_all) if i not in keep_set]
    if not lines:
        return fail("글자 줄을 찾지 못함")
    if not rest_src:
        return fail("남길 줄 밖에 원문이 없음")

    def on_keep(ln) -> bool:
        y0, y1 = ln["bbox"][1], ln["bbox"][3]
        return any(min(y1, b) - max(y0, a) > 0.5 * max(1, y1 - y0) for a, b in keep_rows)

    on = {id(ln) for ln in lines if on_keep(ln)}
    kept_src = [src_all[i] for i in sorted(keep_set)]
    if keep_rows and len(on) == len(keep_set):
        kept_lines = [ln for ln in lines if id(ln) in on]
    elif keep_rows and not on and all(is_icon_line(t) for t in kept_src):
        kept_lines = []
    elif len(lines) == len(src_all) and all(i in keep_set for i, ln in enumerate(lines) if id(ln) in on):
        kept_lines = [lines[i] for i in sorted(keep_set)]
    else:
        return fail(f"찾은 줄 {len(lines)}개, 원문 줄 {len(src_all)}개")
    ids = {id(ln) for ln in kept_lines}
    rest_lines = [ln for ln in lines if id(ln) not in ids]
    if not rest_lines:
        return fail("번역할 줄을 찾지 못함")
    info: dict = {}
    rest_rows = icon_rows if any(is_icon_line(t) for t in rest_src) else None
    out = match_source_lines(tm, {**lay, "lines": rest_lines}, "\n".join(rest_src), icon_rows=rest_rows, img=img,
                             allowed_px=allowed_px, _info=info)
    if not info.get("matched"):
        return fail(f"번역할 줄 {len(rest_lines)}개, 원문 {len(rest_src)}줄")
    H, W = tm.mask.shape
    for ln in kept_lines:
        ln["keep"] = True
        ln["keep_para"] = True  # 원본 그대로 둔 문단의 줄 (남은 글의 아이콘·숫자만 있는 줄 keep과 가른다: 합성이 이 줄만 뺀다)
        x0, y0, x1, y1 = ln["bbox"]
        pad = int(max(3, 0.35 * ln["glyph_h"]))
        tm.mask[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)] = False
    out = dict(out)
    out["lines"] = sorted(list(out["lines"]) + kept_lines, key=lambda ln: ln["bbox"][1])
    tm.notes.append(f"원본 그대로 둘 문단 줄 {len(kept_src)}개는 지우지 않음")
    return out

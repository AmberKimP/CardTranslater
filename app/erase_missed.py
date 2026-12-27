"""놓친 글자 찾기: 이미 찾은 글자와 같은 줄에 있고 색이 같은데 지울 자리에서 빠진 획.

글자를 찾는 방식(색·획 모양)은 저마다 크기나 영역 끝을 기준으로 조각을 버려, 빠듯하게 그린 제목 영역에서는 키 큰
세로획이나 영역 끝에 걸친 글자가 빠진다. 여기서는 찾은 글자의 색과 줄 높이만 보고 빠진 조각을 고른다. 지우기 전에는
되살릴 글자를(recover), 채운 뒤에는 아직 남은 글자를(remains) 같은 기준으로 찾는다.
"""

from __future__ import annotations

import re

import cv2
import numpy as np

from app.erase import _disk

LIKE = 70.0  # 글자색과 이만큼(RGB 최대 채널) 안이면 글자색 픽셀
SAME = 45.0  # 새로 더할 조각의 중간색은 글자색과 이만큼 안이어야 한다
CONTRAST = 100.0  # 글자색이 줄 바탕과 이만큼은 달라야 색으로 고를 수 있다
BAND_SLACK = 0.3  # 줄 위·아래로 줄 높이의 이만큼까지 벗어난 조각도 그 줄의 글자
MAX_H, MAX_W = 1.4, 2.5  # 조각의 높이·폭 한도 (줄 높이 배). 넘으면 그림·테두리
MIN_SIZE = 0.2  # 조각의 긴 쪽이 줄 높이의 이만큼은 되어야 한다 (티끌 빼기)
MAX_STROKE = 0.17  # 획 굵기의 절반 ÷ 줄 높이. 더 두꺼우면 글자가 아니라 그림 덩어리
INSIDE_H = 0.2  # 새로 더할 조각의 높이 가운데 영역 안에 들어야 하는 비율 (아래 끝에 걸친 받침은 절반 넘게 밖에 있다)
NEAR = 1.0  # 옆 글자와의 가로 틈 한도 (줄 높이 배)
TIGHT = 0.25  # 줄 폭이 이미 원문과 맞을 때 줄 밖 조각의 가로 틈 한도: 글자 사이 틈만 (띄어 놓은 •·◆ 장식은 빼기)
MAX_CHAR_W = 1.5  # 되살린 뒤의 줄 폭 ÷ (글자 수 × 줄 높이) 한도
MIN_CHAR_W = 0.5
FULL_W = 0.8  # 줄 폭 ÷ (글자 수 × 줄 높이)가 이만큼이면 원문 글자가 다 들어 있다고 본다
RIM_THIN = 0.15  # 글자색이 아니고 이만큼(줄 높이 배)보다 얇은 조각이 줄 옆에 떨어져 있으면 명판 테두리 조각이다
FLAT_ENDS = set("ー一二三ニミこ-‐–—―−－─━~〜～=_ㅡ")  # 납작한 획만으로 된 글자: 원문 끝이 이것이면 줄 옆의 납작한 조각도 글자다
EDGE = 0.12  # 지울 자리에서 이만큼(줄 높이 배) 안의 빠진 픽셀은 이미 지우는 획의 끝이다


def title_units(source) -> float:
    """원문이 글만 있는 한 줄이면 글자 수 (한글·가나·한자는 한 칸, 나머지는 반 칸, 빈칸은 0.4), 아니면 0."""
    if not isinstance(source, str) or "[[" in source:
        return 0.0
    lines = [t for t in (re.sub(r"</?[a-z]+\d*>", "", s).strip() for s in source.splitlines()) if t]
    if len(lines) != 1:
        return 0.0
    return sum(0.4 if c.isspace() else 1.0 if ord(c) >= 0x2E80 else 0.5 for c in lines[0])


def _letter_line(img: np.ndarray, letters: np.ndarray):
    """찾은 글자(letters)의 (색, 상자): 다른 색 조각(명판 테두리)은 빼고 잰다. 색이 고르지 않으면 None."""
    if not letters.any():
        return None
    px = img[letters].astype(np.float32)
    color = np.median(px, axis=0)
    if float((np.abs(px - color).max(axis=1) < LIKE).mean()) < 0.5:
        return None
    n, lab, st, _ = cv2.connectedComponentsWithStats(letters.astype(np.uint8), connectivity=8)
    like = np.abs(img.astype(np.float32) - color).max(axis=2) < LIKE
    hits = np.bincount(lab[like], minlength=n)
    own = [i for i in range(1, n) if st[i, 4] >= 6 and hits[i] >= 0.4 * st[i, 4]]
    if not own:
        return None
    x0, y0 = min(st[i, 0] for i in own), min(st[i, 1] for i in own)
    x1, y1 = max(st[i, 0] + st[i, 2] for i in own), max(st[i, 1] + st[i, 3] for i in own)
    return color, (int(x0), int(y0), int(x1), int(y1))


def without_rims(img: np.ndarray, letters: np.ndarray, source) -> np.ndarray:
    """줄 모양을 잴 글자 픽셀: 한 줄 제목 옆으로 떨어진 얇은 다른 색 조각(명판 테두리)을 뺀 것. 그 조각이 줄 폭에 들면 가운데
    제목도 왼쪽·오른쪽으로 치우친 줄로 재진다 (그림 카드 7·15쪽). 남은 줄 폭이 원문 글자 수에 모자라거나 원문에
    다른 색 글자(<cN>)가 있으면 글자일 수 있어 그대로 둔다."""
    units = 0 if isinstance(source, str) and "<c" in source else title_units(source)
    line = _letter_line(img, letters) if units else None
    if line is None:
        return letters
    x0, y0, x1, y1 = line[1]
    if x1 - x0 < FULL_W * units * (y1 - y0):
        return letters
    n, lab, st, _ = cv2.connectedComponentsWithStats(letters.astype(np.uint8), connectivity=8)
    rim = np.zeros(n, bool)
    for i in range(1, n):
        x, _y, w, h, _a = (int(v) for v in st[i])
        rim[i] = (x + w <= x0 or x >= x1) and min(w, h) <= RIM_THIN * (y1 - y0)
    return letters & ~rim[lab]


def _end_chars(source) -> tuple[str, str]:
    """원문의 첫 글자와 끝 글자 (서식 태그·빈칸과 끝의 작은 부호 빼고)."""
    t = re.sub(r"</?[a-z]+\d*>", "", source).strip(" \u3000.,·…。、!?！？'\"“”‘’「」『』()（）") if isinstance(source, str) else ""
    return (t[0], t[-1]) if t else ("", "")


def within(letters: np.ndarray, lines: list[dict]) -> np.ndarray:
    """원문과 맞춘 줄 안의 글자만 (원문에 없어 뺀 줄에는 명판 테두리가 들어 있다)."""
    out = np.zeros(letters.shape, bool)
    for ln in lines:
        x0, y0, x1, y1 = (max(0, int(v)) for v in ln["bbox"])
        out[y0:y1, x0:x1] = letters[y0:y1, x0:x1]
    return out


def with_edges(letters: np.ndarray, box: tuple) -> np.ndarray:
    """글자에 흐린 가장자리(줄 높이의 10%)까지 더한 지울 자리."""
    return cv2.dilate(letters.astype(np.uint8), _disk(max(2, int(round(0.1 * (box[3] - box[1])))))).astype(bool)


def _pieces(img: np.ndarray, color: np.ndarray, box: tuple, tm, source, region: tuple,
            letters: np.ndarray, flipped: bool = False) -> np.ndarray:
    """줄(box)에 이어지는 글자색 조각들 (bool). tm을 주면 지울 자리에서 빠진 픽셀이 있는 조각만.
    region: 영역 상자. 옆으로 절반 넘게 벗어났거나 위아래로 거의 다 벗어난 조각은 옆 칸의 글자·숫자다
    (그림에는 영역 둘레의 여유가 있다). letters: 이미 찾은 글자. flipped: 180도 돌린 영역 (img는 돌리기 전이라
    원문의 첫 글자가 오른쪽 끝에 있다)."""
    units = title_units(source)
    first, last = _end_chars(source)
    if flipped:
        first, last = last, first
    rx0, ry0, rx1, ry1 = (max(0, int(v)) for v in region)
    out = np.zeros(img.shape[:2], bool)
    x0, y0, x1, y1 = box
    gh = y1 - y0
    if gh < 8:
        return out
    like = np.abs(img.astype(np.float32) - color).max(axis=2) < LIKE
    n, lab, st, _ = cv2.connectedComponentsWithStats(like.astype(np.uint8), connectivity=8)
    near = None if tm is None else cv2.dilate(
        tm.mask.astype(np.uint8), _disk(max(2, int(round(EDGE * gh))))).astype(bool)
    full = x1 - x0 >= FULL_W * units * gh
    cands = []
    for i in range(1, n):
        x, y, w, h, _a = (int(v) for v in st[i])
        if y < y0 - BAND_SLACK * gh or y + h > y1 + BAND_SLACK * gh or h > MAX_H * gh:
            continue
        win = np.s_[y:y + h, x:x + w]
        comp = lab[win] == i
        new = comp if tm is None else comp & ~tm.mask[win]
        fresh = int(new.sum())
        if tm is not None and fresh <= 0.5 * comp.sum() and not (new & ~near[win]).any():
            if fresh:  # 이미 지우는 조각의 끝 몇 픽셀: 채울 때 번지지 않게 마저 지운다
                cands.append((x, y, w, h, comp, False))
            continue
        flat = h < MIN_SIZE * gh
        if full and flat and (x >= x1 or x + w <= x0):
            continue  # 줄 폭이 이미 원문과 맞으면 줄 밖의 납작한 조각은 제목 옆 장식 줄이다
        if fresh < max(6.0, 0.01 * gh * gh) or w > MAX_W * gh or max(w, h) < MIN_SIZE * gh:
            continue
        if min(x + w, rx1) - max(x, rx0) < 0.5 * w or min(y + h, ry1) - max(y, ry0) < INSIDE_H * h:
            continue
        # 명판 테두리: 글자 줄의 위·아래 끝에 걸리거나 글자와 색이 조금 다르다
        if not y0 <= y + h / 2 <= y1 or float(np.abs(np.median(img[win][comp], axis=0) - color).max()) > SAME:
            continue
        if h > 1.05 * gh and (letters[win] & ~comp).any() and min(comp[:3].any(0).mean(), comp[-3:].any(0).mean(),
                                 comp[:, :3].any(1).mean(), comp[:, -3:].any(1).mean()) > 0.7:
            continue  # 줄보다 높고 네 변이 다 이어졌고 안에 찾은 글자가 있음: 글자를 감싼 테두리 (国 같은 글자는 안이 비었다)
        thick = cv2.distanceTransform(np.pad(comp, 1).astype(np.uint8), cv2.DIST_L2, 3).max()
        if thick <= max(2.5, MAX_STROKE * gh):
            cands.append((x, y, w, h, comp, flat))

    def joins(c: tuple) -> bool:
        x, w = c[0], c[2]
        # 줄 폭이 모자라게 재졌어도 줄 밖에 홀로 있는 납작한 조각은 장식 줄이다. 글자의 한 획이면 그 글자의 다른 획이
        # 먼저 이어져 줄 안에 들어온다 (원문 그쪽 끝이 ‘ー’ 같은 글자면 납작한 조각이 글자다)
        if c[5] and (x >= x1 and last not in FLAT_ENDS or x + w <= x0 and first not in FLAT_ENDS):
            return False
        width = max(x1, x + w) - min(x0, x)
        gap = max(x - x1, x0 - (x + w))
        # 줄 폭이 다 찼으면 줄 밖 조각은 바로 옆 획만 (띄어 놓은 •·◆ 장식 빼기). 그쪽 원문 끝이 한 칸 글자(한글·가나·한자)일
        # 때만: 영문은 글자 폭을 반 칸으로 세어 글자가 남았어도 다 찼다고 재지고, 낱말 사이 띄어쓰기도 줄 높이의 절반쯤이다
        end = last if x >= x1 else first
        tight = full and gap > 0 and end and ord(end) >= 0x2E80
        return gap <= (TIGHT if tight else NEAR) * gh and (width == x1 - x0 or width <= MAX_CHAR_W * units * gh)

    grew = True
    while grew:  # 되살린 글자도 다음 글자의 이웃이다: 줄이 더 길어지지 않을 때까지
        grew, rest = False, []
        for c in cands:
            if not joins(c):
                rest.append(c)
                continue
            x, y, w, h, comp, _flat = c
            out[y:y + h, x:x + w] |= comp
            grew = grew or x < x0 or x + w > x1
            x0, x1 = min(x0, x), max(x1, x + w)
        cands = rest
    return out


def _stands_out(img: np.ndarray, color: np.ndarray, box: tuple, letters: np.ndarray) -> bool:
    """글자색이 줄 바탕과 뚜렷이 다른가 (비슷한 색 그림 위에서는 색으로 고르지 않는다)."""
    ground = ~cv2.dilate(letters.astype(np.uint8), _disk(3)).astype(bool)
    for m in (0, max(4, (box[3] - box[1]) // 2)):  # 작은 글자는 줄 안에 바탕이 거의 없어 둘레까지 본다
        win = np.s_[max(0, box[1] - m):box[3] + m, max(0, box[0] - m):box[2] + m]
        px = img[win][ground[win]].astype(np.float32)
        if len(px) >= 20:
            return float(np.abs(np.median(px, axis=0) - color).max()) >= CONTRAST
    return False


def one_coloured_line(img: np.ndarray, letters: np.ndarray) -> bool:
    """찾은 글자가 고른 한 색이고 줄 바탕과 뚜렷이 다른가 (제목 글자다운가. 그림 조각은 색이 여럿이다)."""
    line = _letter_line(img, letters)
    return line is not None and _stands_out(img, *line, letters)


def recover(img: np.ndarray, tm, source, allowed: np.ndarray, region: tuple, flipped: bool = False) -> int:
    """한 줄 제목에서 놓친 글자를 tm.core·tm.mask에 더한다. 더한 글자 픽셀 수. region: 영역 상자 (img 좌표).
    flipped: 180도 돌린 영역."""
    units = title_units(source)
    line = _letter_line(img, tm.core) if units else None
    if line is None or not _stands_out(img, *line, tm.core):
        return 0
    found = _pieces(img, *line, tm, source, region, tm.core, flipped) & allowed & ~tm.mask
    if not found.any():
        return 0
    tm.core |= found
    tm.mask |= with_edges(found, line[1]) & allowed
    return int(found.sum())


def remains(before: np.ndarray, after: np.ndarray, letters: np.ndarray, source, allowed: np.ndarray,
            region: tuple, flipped: bool = False) -> bool:
    """채운 뒤에도 한 줄 제목의 글자가 남았나 (찾은 글자와 색이 같은 획이 그 줄에 그대로 있다)."""
    units = title_units(source)
    line = _letter_line(before, letters) if units else None
    if line is None or not _stands_out(before, *line, letters):
        return False
    color, box = line
    was = np.abs(before.astype(np.float32) - color).max(axis=2) < LIKE  # 원래도 글자색이던 곳만 (채운 색이 비슷한 것 빼기)
    left = _pieces(after, color, box, None, source, region, letters, flipped) & was & allowed
    return bool(left.sum() >= 0.01 * (box[3] - box[1]) ** 2)


def fits_title(rows: list[dict], source) -> bool:
    """찾은 줄이 한 줄이고 폭이 원문 글자 수와 맞나 (글자를 하나도 못 찾아 다시 찾은 결과를 믿어도 되나)."""
    units = title_units(source)
    if not units or len(rows) != 1:
        return False
    x0, y0, x1, y1 = rows[0]["box"]
    return MIN_CHAR_W <= (x1 - x0) / max(1.0, units * (y1 - y0)) <= MAX_CHAR_W

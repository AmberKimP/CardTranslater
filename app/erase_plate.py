"""이름 띠·라벨 상자 위 한 줄 글을 지운 자리 (app.erase가 채운 뒤에 부른다).

테두리를 두른 띠나 라벨은 글의 왼쪽과 오른쪽이 같은 모양이다: 행마다 양옆 색이 같다. 그런 자리에서는 둘레에서 번져 오는 색
대신 그 행의 양옆 색으로 채운다. 그래야 글 뒤로 지나가는 위아래 가는 테두리가 이어지고, 밝은 테두리 색이 라벨 안으로
번진 얼룩이 생기지 않는다. 그림 위 글은 행마다 양옆 색이 달라 여기에 들지 않는다 (채운 그대로 둔다).
"""

from __future__ import annotations

import cv2
import numpy as np

from app.erase_fill import _disk, channel_max

PLATE_ROWS = 0.8  # 글 높이 안의 행 가운데 이만큼이 양옆 색이 같아야 띠 위의 글로 본다
SAME = 25.0  # 한쪽 옆에서 같은 색으로 보는 차이
SIDES = 40.0  # 왼쪽과 오른쪽 색의 차이 (띠의 색은 천천히 바뀔 수 있다)
RULE = 15.0  # 띠 바탕과 이만큼 다르면 테두리 행
CALM = 12.0  # 이미 채운 바탕이 양옆 색과 이만큼 안이면 그대로 둔다


def _side(px: np.ndarray, full: int, least: int) -> tuple[np.ndarray, int] | None:
    """글 바로 옆에서 바깥으로 가는 픽셀 px의 (색, 이어진 길이). 고르지 않으면 None."""
    if len(px) < 3:
        return None
    med = np.median(px, axis=0)
    if len(px) >= full and float((np.abs(px - med).max(axis=1) <= SAME).mean()) >= 0.75:
        return med, len(px)
    same = np.abs(px - np.median(px[:3], axis=0)).max(axis=1) <= SAME  # 라벨을 거의 채운 글: 옆이 몇 px뿐이고 곧 라벨 테두리다
    first = 0 if same[0] or least >= 3 else 1  # 글자에 바로 닿은 픽셀은 번진 색일 수 있다
    off = np.nonzero(~same[first:])[0]
    n = int(off[0]) if len(off) else len(px) - first
    return (np.median(px[first:first + n], axis=0), n) if n >= least else None


def _rows(f: np.ndarray, mask: np.ndarray, span: tuple[int, int, int, int], full: int, least: int) -> dict:
    """span(왼쪽, 위, 오른쪽, 아래) 안에서 지운 자리의 양옆 색이 같은 행 {y: (왼쪽 끝, 오른쪽 끝, 왼쪽 색, 오른쪽 색, 옆 길이)}."""
    ax0, top, ax1, bottom = span
    out: dict[int, tuple] = {}
    for y in range(top, bottom):
        xs = np.nonzero(mask[y, ax0:ax1])[0]
        if not len(xs):
            continue
        u, v = ax0 + int(xs[0]), ax0 + int(xs[-1]) + 1
        a, b = _side(f[y, max(0, u - full):u][::-1], full, least), _side(f[y, v:v + full], full, least)
        if a is not None and b is not None and np.abs(a[0] - b[0]).max() <= SIDES:
            out[y] = (u, v, a[0], b[0], min(a[1], b[1]))
    return out


def _thin_rule(f: np.ndarray, y: int, row: tuple, ground: np.ndarray, full: int, limit: int) -> bool:
    """이 행의 색이 양옆에서 모두 가는 가로줄인가. 두꺼운 것은 띠 밖의 다른 바탕이거나, 가운데가 비어 있는 테두리 장식이다."""
    u, v, a, b, n = row
    if n < full:
        return False
    for x0, x1, c in ((max(0, u - full), u, a), (v, v + full, b)):
        off = np.abs(c - ground).max()
        if off <= RULE:
            return False
        prof = np.median(f[:, x0:x1], axis=1)  # 행마다 옆의 색
        far = np.abs(prof - ground).max(axis=1)
        # 줄의 가장 진한 행까지 올라가 거기서 두께를 잰다 (줄 바로 밖이 그림이면 바탕색까지 내려가지 않는다)
        k = y
        while True:
            step = max((j for j in (k - 1, k + 1) if 0 <= j < len(far)), key=lambda j: far[j])
            if far[step] <= far[k]:
                break
            k = step
            if abs(k - y) > limit:
                return False
        top, end = k, k + 1
        while top > 0 and far[top - 1] > 0.75 * far[k]:
            top -= 1
        while end < len(far) and far[end] > 0.75 * far[k]:
            end += 1
        if end - top > limit:
            return False
    return True


def _two_grounds(f: np.ndarray, core: np.ndarray, rows: list, bbox) -> bool:
    """글자 사이로 보이는 바탕이 왼쪽 색과 오른쪽 색으로 갈라지나 (천천히 바뀌는 한 바탕이 아니라 밝기만 조금 다른 두 바탕)."""
    a, b = (np.median([r[i] for _y, r in rows], axis=0) for i in (2, 3))
    if np.abs(a - b).max() <= RULE:
        return False
    x0, x1 = min(r[0] for _y, r in rows), max(r[1] for _y, r in rows)
    ys = np.array([y for y, _r in rows])
    text = np.zeros(core.shape, bool)
    s = np.s_[max(0, int(bbox[1]) - 2):int(bbox[3]) + 2]
    text[s] = core[s]
    seen = ~cv2.dilate(text.astype(np.uint8), _disk(3)).astype(bool)[ys, x0:x1]
    px, d = f[ys, x0:x1], b - a
    p = (px - a) @ d / float(d @ d)  # 0: 왼쪽 색, 1: 오른쪽 색
    seen &= np.abs(px - (a + p[..., None] * d)).max(axis=2) <= RULE  # 두 색 사이가 아닌 것(글의 그림자·그림)은 뺀다
    seen &= (p > -0.3) & (p < 1.3)
    if seen.sum() < 50:
        return False
    t = np.broadcast_to((np.arange(x1 - x0) + 0.5) / (x1 - x0), p.shape)[seen]
    p = p[seen]
    slope = np.abs(p - t).mean()
    step = min(np.abs(p - (t > c)).mean() for c in np.linspace(0.05, 0.95, 37))
    return bool(step < 0.5 * slope)


def fill_plate(img: np.ndarray, filled: np.ndarray, mask: np.ndarray, core: np.ndarray, line: dict, flat: bool,
               allowed: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray] | None:
    """띠 위 한 줄 글이면 (다시 채운 그림, 바뀐 픽셀), 아니면 None.
    img 원본, filled 채운 그림, mask 지운 자리, core 글자 픽셀. flat: 고른 바탕이라 이미 잘 채워졌으면 테두리만 잇는다."""
    x0, y0, x1, y1 = (int(v) for v in line["bbox"])
    gh = float(line.get("glyph_h") or (y1 - y0))
    H, W = mask.shape
    full = int(max(8, 0.8 * gh))
    reach = int(1.5 * gh)
    ax0, ax1 = max(0, x0 - reach), min(W, x1 + reach)
    top, bottom = max(0, int(y0 - 0.8 * gh)), min(H, int(y1 + 0.8 * gh) + 1)
    f = img.astype(np.float32)
    inner = range(max(0, y0), min(H, y1))
    rows = _rows(f, mask, (ax0, top, ax1, bottom), full, 3)
    if sum(y in rows for y in inner) < PLATE_ROWS * len(inner) and not flat:
        # 글이 라벨을 거의 채우면 지울 자리와 라벨 테두리 사이가 2px쯤이다
        rows = {**_rows(f, mask, (ax0, max(0, y0), ax1, min(H, y1)), full, 2), **rows}
    inside = [y for y in inner if y in rows]
    if not inside or len(inside) < PLATE_ROWS * len(inner):
        return None
    if _two_grounds(f, core, [(y, rows[y]) for y in inside], line["bbox"]):
        return None
    ground = np.median([(rows[y][2] + rows[y][3]) / 2 for y in inside], axis=0)
    limit = int(max(3, 0.1 * gh))
    rule = {y for y, row in rows.items() if _thin_rule(f, y, row, ground, full, limit)}

    for y in rule:  # 지울 자리 바로 밖에서도 글의 그림자가 테두리를 덮고 있으면 테두리가 보이는 데까지 넓힌다
        u, v, a, b, n = rows[y]
        dim = np.abs(f[y] - ground).max(axis=1)
        for _ in range(int(0.3 * gh)):
            if u > ax0 and dim[u - 1] < 0.8 * np.abs(a - ground).max():
                u -= 1
            if v < ax1 and dim[v] < 0.8 * np.abs(b - ground).max():
                v += 1
        rows[y] = (u, v, a, b, n)

    def want(y):
        u, v, a, b, _n = rows[y]
        t = ((np.arange(v - u) + 0.5) / (v - u))[:, None]
        return a * (1 - t) + b * t

    if flat:  # 띠 바로 밖 그림의 색이 번졌으면 고른 바탕이어도 다시 채운다
        off = [np.abs(filled[y, rows[y][0]:rows[y][1]] - want(y)).max(axis=1)[mask[y, rows[y][0]:rows[y][1]]]
               for y in inside if y not in rule]
        flat = not off or float(np.percentile(np.concatenate(off), 75)) <= CALM
    out = filled.copy()
    done = np.zeros((H, W), bool)
    shown = np.zeros((H, W), bool)
    near = cv2.dilate(mask.astype(np.uint8), _disk(int(max(3, 0.5 * gh)))).astype(bool)
    letters = np.zeros((H, W), bool)
    s = np.s_[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2]
    letters[s] = core[s]
    letters = cv2.dilate(letters.astype(np.uint8), _disk(3)).astype(bool)
    for y, (u, v, a, b, _n) in rows.items():
        plain = y0 <= y < y1 or max(np.abs(a - ground).max(), np.abs(b - ground).max()) <= 2 * RULE
        if y not in rule and (flat or not plain):
            continue
        c = want(y)
        put = mask[y, u:v].copy()
        if y in rule:  # 글자 사이에서 글의 그림자에 묻힌 테두리. 테두리보다 뚜렷한 것은 다른 그림이다
            seen = np.abs(f[y, u:v] - ground).max(axis=1)
            wish = np.abs(c - ground).max(axis=1)
            put |= near[y, u:v] & (seen <= wish + RULE)
            # 글자에 가리지 않아 원본에 그대로 보이는 테두리는 원본을 쓴다
            clear = ~letters[y, u:v] & (seen >= 0.8 * wish) & (np.abs(f[y, u:v] - c).max(axis=1) <= 2 * SIDES)
            out[y, u:v][clear] = img[y, u:v][clear]
            shown[y, u:v] = clear
            put &= ~clear
        if allowed is not None:
            put &= allowed[y, u:v]
        out[y, u:v][put] = np.clip(np.rint(c[put]), 0, 255).astype(np.uint8)
        done[y, u:v] = put
    changed = (mask & ~shown) | done
    # 글에서 떨어진 아래위 테두리까지 지울 자리가 번진 곳은 원본으로 되돌린다 (글자색인 픽셀은 글자의 끝이다)
    pad = int(max(3, 0.15 * gh))
    text = np.zeros((H, W), bool)
    text[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad] = True
    around = np.zeros((H, W), bool)
    around[top:bottom, ax0:ax1] = True
    same = np.zeros((H, W), bool)  # 그 행의 띠·테두리 색 그대로인 픽셀만: 두꺼운 글자 테두리나 다른 색 루비는 되살리지 않는다
    for y, (u, v, *_rest) in rows.items():
        same[y, u:v] = np.abs(f[y, u:v] - want(y)).max(axis=1) <= SAME
    back = mask & ~done & around & ~text & same
    ink = (line.get("color") or "").lstrip("#")
    if len(ink) == 6:
        c = np.array([int(ink[i:i + 2], 16) for i in (0, 2, 4)], np.float32)
        letter = channel_max(np.abs(f - c)) < 2 * SIDES
        back &= ~cv2.dilate(letter.astype(np.uint8), _disk(2)).astype(bool)
    out[back] = img[back]
    changed &= ~back
    rest = changed & ~done & around
    if not flat and rest.any():  # 양옆이 다른 행: 이어 놓은 띠에서 이어 채운다
        bgr = cv2.inpaint(cv2.cvtColor(out, cv2.COLOR_RGB2BGR), rest.astype(np.uint8) * 255, 3, cv2.INPAINT_TELEA)
        out[rest] = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)[rest]
    return out, changed

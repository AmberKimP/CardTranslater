"""한글을 넣은 카드(한 쪽 = 카드 한 장)를 A4에 모아 인쇄용 PDF로 만든다.

- 자리: 종이 가운데 가로·세로 90% 안에 카드를 실제 크기로, 틈 없이 격자로 놓는다. 자르는 선이 종이 끝에서 끝까지 곧고,
  한 번 자르면 두 카드가 나뉜다. 세로·가로 종이 가운데 카드가 더 많이 들어가는 쪽을 쓴다.
- 스캔한 카드는 같은 카드도 크기가 1mm쯤 다르다: 비슷한 크기끼리 묶어 가운뎃값 크기로 맞춘다. 크기가 다른 묶음은 다른 장에 놓는다.
- 카드 쪽을 그림으로 바꾸지 않고 그대로 옮긴다 (글자는 벡터, 배경은 원래 해상도).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from app.progress import CancelToken, ProgressEvent, ProgressFn, noop

MM = 72 / 25.4
A4 = (210 * MM, 297 * MM)  # 세로로 놓은 종이 (pt)
AREA = 0.9  # 카드를 놓는 자리: 종이 가로·세로의 90%
# 자리를 이만큼까지는 넘어도 한 줄 더 놓는다: 흔한 카드(63.5mm)는 세 장이 190.5mm라 90%(189mm)를 0.8% 넘는다
OVER = 0.01
SAME_SIZE = 0.03  # 한 묶음에서 가장 큰 카드와 작은 카드의 가로·세로 차이가 모두 이 안
CROSS_ARM = 3 * MM  # 십자선 한 팔의 길이


@dataclass
class Grid:
    """한 장의 배치: 종이 크기, 열·행, 칸 크기 (pt). shrunk: 카드가 90% 자리보다 커서 줄였다."""

    page: tuple[float, float]
    cols: int
    rows: int
    cell: tuple[float, float]
    shrunk: bool = False

    @property
    def per_page(self) -> int:
        return self.cols * self.rows

    def origin(self) -> tuple[float, float]:
        return ((self.page[0] - self.cols * self.cell[0]) / 2, (self.page[1] - self.rows * self.cell[1]) / 2)

    def box(self, i: int) -> tuple[float, float, float, float]:
        """i번째 칸 (왼쪽 위부터 오른쪽으로)."""
        (x, y), (w, h) = self.origin(), self.cell
        r, c = divmod(i, self.cols)
        return x + c * w, y + r * h, x + (c + 1) * w, y + (r + 1) * h


@dataclass
class SheetResult:
    pdf: Path
    cards: int
    sheets: int
    shrunk: int = 0  # 90% 자리보다 커서 줄인 카드 수
    sizes: int = 1  # 크기가 다른 카드 묶음 수


def plan(w: float, h: float) -> Grid:
    """가로 w × 세로 h(pt) 카드를 가장 많이 놓는 배치 (같으면 세로 종이)."""
    best = None
    for page in (A4, A4[::-1]):
        cols, rows = (int(p * AREA * (1 + OVER) / s) for p, s in zip(page, (w, h)))
        g = Grid(page, cols, rows, (w, h))
        if best is None or g.per_page > best.per_page:
            best = g
    if best.per_page:
        return best
    k, page = max(((min(p[0] * AREA / w, p[1] * AREA / h), p) for p in (A4, A4[::-1])), key=lambda x: x[0])
    return Grid(page, 1, 1, (w * k, h * k), shrunk=True)


def by_size(sizes: list[tuple[float, float]]) -> list[list[int]]:
    """크기가 비슷한 카드끼리 묶은 번호 목록 (처음 나온 순서)."""
    groups: list[list[int]] = []
    for i, s in enumerate(sizes):
        for g in groups:
            if all(max(v) <= min(v) * (1 + SAME_SIZE) for v in zip(s, *(sizes[j] for j in g))):
                g.append(i)
                break
        else:
            groups.append([i])
    return groups


def cross_points(grid: Grid, n: int) -> list[tuple[float, float]]:
    """카드 n장이 놓인 칸의 모서리 (겹치는 모서리는 하나로)."""
    (x, y), (w, h) = grid.origin(), grid.cell
    pts = {(c + dc, r + dr) for r, c in (divmod(i, grid.cols) for i in range(n)) for dc in (0, 1) for dr in (0, 1)}
    return [(x + c * w, y + r * h) for c, r in sorted(pts)]


def _draw_crosses(page, points: list[tuple[float, float]]) -> None:
    """모서리마다 십자선. 어두운 카드에서도 보이게 흰 선 위에 가는 검은 선을 긋는다."""
    for color, width in (((1, 1, 1), 1.0), ((0, 0, 0), 0.3)):
        shape = page.new_shape()
        for x, y in points:
            shape.draw_line((x - CROSS_ARM, y), (x + CROSS_ARM, y))
            shape.draw_line((x, y - CROSS_ARM), (x, y + CROSS_ARM))
        shape.finish(color=color, width=width, closePath=False)
        shape.commit()


def make_pdf(cards: list[tuple[Path, int]], out_pdf: Path | str, crosshair: bool = False,
             progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> SheetResult:
    """cards: [(카드 PDF, 0부터 센 쪽 차례)]. 이 순서대로 놓는다. 다 만든 뒤에 out_pdf로 바꿔 넣는다
    (취소·실패하면 예전 파일이 그대로 남는다). out_pdf가 다른 프로그램에서 열려 있으면 PermissionError."""
    import pymupdf

    if not cards:
        raise ValueError("모을 카드가 없습니다")
    progress, out_pdf = progress or noop, Path(out_pdf)
    docs: dict[Path, pymupdf.Document] = {}
    tmp = out_pdf.with_name(f".{out_pdf.stem}-p{os.getpid()}.tmp")
    try:
        for path, _i in cards:
            if path not in docs:
                docs[path] = pymupdf.open(path)
                docs[path].bake()  # 다른 프로그램에서 주석으로 고친 글도 쪽 내용으로 (show_pdf_page는 주석을 옮기지 않는다)
        for path, i in cards:
            if docs[path][i].rotation:  # 돌린 쪽은 보이는 모양 그대로 바로 세운다 (연 문서에서만, 파일은 그대로):
                docs[path][i].remove_rotation()  # show_pdf_page는 90도 돌리며 칸에 맞추면 가로·세로 비율이 틀린다
        sizes = [(docs[p][i].rect.width, docs[p][i].rect.height) for p, i in cards]
        groups, done = by_size(sizes), 0
        res = SheetResult(out_pdf, len(cards), 0, sizes=len(groups))
        with pymupdf.open() as out:
            for group in groups:
                grid = plan(median(sizes[i][0] for i in group), median(sizes[i][1] for i in group))
                if grid.shrunk:
                    res.shrunk += len(group)
                for at in range(0, len(group), grid.per_page):
                    part = group[at:at + grid.per_page]
                    page = out.new_page(width=grid.page[0], height=grid.page[1])
                    for slot, i in enumerate(part):
                        if cancel:
                            cancel.check()
                        path, idx = cards[i]
                        page.show_pdf_page(pymupdf.Rect(grid.box(slot)), docs[path], idx, keep_proportion=False)
                        done += 1
                        progress(ProgressEvent("render", done, len(cards), "카드를 A4에 놓는 중"))
                    if crosshair:
                        _draw_crosses(page, cross_points(grid, len(part)))
            res.sheets = out.page_count
            # 인쇄 창이 ‘용지에 맞춤’으로 카드를 줄이지 않게 (이 값을 따르는 PDF 프로그램에서)
            out.xref_set_key(out.pdf_catalog(), "ViewerPreferences", "<</PrintScaling/None>>")
            if cancel:
                cancel.check()
            out_pdf.parent.mkdir(parents=True, exist_ok=True)
            out.save(tmp, garbage=3, deflate=True)
        os.replace(tmp, out_pdf)
        return res
    finally:
        for d in docs.values():
            d.close()
        tmp.unlink(missing_ok=True)

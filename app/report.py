"""원본 | 결과 비교 이미지 (visual-qa 검사용)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SEP = 12
SEP_COLOR = (255, 0, 255)


def _label(img: Image.Image, text: str) -> Image.Image:
    bar = Image.new("RGB", (img.width, 18), (30, 30, 30))
    ImageDraw.Draw(bar).text((4, 3), text, fill=(255, 255, 255))
    out = Image.new("RGB", (img.width, img.height + bar.height), (0, 0, 0))
    out.paste(bar, (0, 0))
    out.paste(img, (0, bar.height))
    return out


def side_by_side(left: np.ndarray, right: np.ndarray, titles=("ORIGINAL", "RESULT")) -> Image.Image:
    a = _label(Image.fromarray(left), titles[0])
    b = _label(Image.fromarray(right), titles[1])
    out = Image.new("RGB", (a.width + SEP + b.width, max(a.height, b.height)), SEP_COLOR)
    out.paste(a, (0, 0))
    out.paste(b, (a.width + SEP, 0))
    return out


def stacked(rows: list[tuple[str, np.ndarray]], scale: int = 2) -> Image.Image:
    ims = []
    for title, arr in rows:
        im = Image.fromarray(arr)
        if scale != 1:
            im = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
        ims.append(_label(im, title))
    W = max(i.width for i in ims)
    H = sum(i.height for i in ims) + SEP * (len(ims) - 1)
    out = Image.new("RGB", (W, H), SEP_COLOR)
    y = 0
    for im in ims:
        out.paste(im, (0, y))
        y += im.height + SEP
    return out


def mask_overlay(base: np.ndarray, flat: np.ndarray, inpaint: np.ndarray) -> np.ndarray:
    """정리한 픽셀 표시: 추정 배경 채움 = 빨강, 인페인팅 = 파랑."""
    out = base.astype(np.float32).copy()
    out[flat] = out[flat] * 0.45 + np.array([255, 0, 0]) * 0.55
    out[inpaint] = out[inpaint] * 0.45 + np.array([0, 80, 255]) * 0.55
    return np.clip(out, 0, 255).astype(np.uint8)


def save(img: Image.Image, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".png":
        img.save(path, compress_level=3)  # 기본(6)보다 40% 빠르고 크기는 3%만 크다 (지우기·한글 넣기마다 수십 장)
    else:
        img.save(path)
    return path


class BackgroundSaver:
    """비교 그림을 뒤에서 쓴다 (save와 같은 파일). Pillow는 PNG를 압축하는 동안 GIL을 놓으므로 다음 쪽 일과 겹쳐 돈다:
    지우기 확인 단계 시간의 절반 이상이 이 압축이었다 (쪽마다 수천만 화소).

        with report.BackgroundSaver() as bs:
            p = bs.save(img, path)   # 경로는 바로 돌려준다 (파일은 with를 나올 때까지 다 쓴다)

    with를 나올 때 모두 다 쓸 때까지 기다리고, 쓰다가 난 첫 오류를 낸다 (with 안에서 오류가 났으면 그 오류를 그대로 둔다).
    기다리는 그림이 max_pending장을 넘으면 save가 기다린다 (큰 그림을 메모리에 쌓지 않게)."""

    def __init__(self, workers: int = 3, max_pending: int = 8):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        self._pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="png")
        self._slots = threading.BoundedSemaphore(max(1, max_pending))
        self._futures: list = []

    def save(self, img: Image.Image, path: Path) -> Path:
        self._slots.acquire()
        try:
            fut = self._pool.submit(save, img, path)
        except BaseException:
            self._slots.release()
            raise
        fut.add_done_callback(lambda _f: self._slots.release())
        self._futures.append(fut)
        return path

    def wait(self) -> None:
        """지금까지 맡긴 그림을 다 쓸 때까지 기다린다. 실패한 것이 있으면 첫 오류를 낸다."""
        futures, self._futures = self._futures, []
        first = None
        for f in futures:
            e = f.exception()
            if e is not None and first is None:
                first = e
        if first is not None:
            raise first

    def __enter__(self) -> BackgroundSaver:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                self.wait()
            else:  # 이미 오류(취소 포함)가 났다: 아직 시작하지 않은 그림은 버리고, 쓰는 중인 것만 마저 쓴 뒤
                # (반쯤 쓴 파일 없이, 부른 쪽이 작업 폴더를 지운 뒤에 파일이 생기지 않게) 그 오류만 올린다
                for f in self._futures:
                    f.cancel()
                for f in self._futures:
                    if not f.cancelled():
                        f.exception()
                self._futures = []
        finally:
            self._pool.shutdown(wait=True)

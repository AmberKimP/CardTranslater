"""지우기를 빠르게 하려고 바꾼 계산이 예전 계산과 똑같은 값을 내는지 (이슈 #22).

- channel_max/channel_min: numpy의 max/min(axis=-1)과 같은 값
- erase_text._comp_color: 덩어리 상자만 보고 잰 색 = 그림 전체로 잰 색 (그림 끝에 닿은 덩어리도)
- icons._ink: 같은 그림이면 저장해 둔 잉크를 쓰되 사본을 주고, 그림 내용이 바뀌면 다시 잰다
- find_background_image(page, infos): 미리 구한 그림 목록을 넘겨도 같은 배경을 고른다
- report.BackgroundSaver: 뒤에서 쓴 PNG가 save와 같고, 실패하면 with를 나올 때 알린다
"""

from pathlib import Path

import cv2
import numpy as np
import pymupdf
import pytest
from PIL import Image

from app import erase, icons, report
from app import erase_text as et
from app.erase_fill import _disk, channel_max, channel_min


@pytest.mark.parametrize("dtype", [np.uint8, np.int16, np.int64, np.float32, np.float64])
def test_channel_max_min_match_numpy(dtype):
    rng = np.random.default_rng(1)
    a = (rng.random((37, 53, 3)) * 255).astype(dtype)
    if np.issubdtype(dtype, np.signedinteger) or np.issubdtype(dtype, np.floating):
        a = a - 100  # 음수도
    for got, want in ((channel_max(a), a.max(axis=-1)), (channel_min(a), a.min(axis=-1))):
        assert got.dtype == want.dtype and got.shape == want.shape
        assert np.array_equal(got, want)
    one = a[..., :1]
    assert np.array_equal(channel_max(one), one.max(axis=-1)) and not np.shares_memory(channel_max(one), one)
    rows = a.reshape(-1, 3)  # N×3 (픽셀 목록)
    assert np.array_equal(channel_max(rows), rows.max(axis=1))


def _full_image_color(I, lab, i):
    """예전 계산: 그림 전체 크기로 덩어리를 깎아 색을 잰다."""
    cm = lab == i
    e = cv2.erode(cm.astype(np.uint8), _disk(1)).astype(bool)
    return np.median(I[e] if e.sum() >= 4 else I[cm], axis=0)


def test_component_color_from_its_box_matches_whole_image():
    rng = np.random.default_rng(7)
    H, W = 60, 90
    I = (rng.random((H, W, 3)) * 255).astype(np.float32)
    m = np.zeros((H, W), np.uint8)
    m[0:6, 0:9] = 1  # 왼쪽 위 끝에 닿음 (깎기가 그림 밖을 1로 본다)
    m[54:60, 80:90] = 1  # 오른쪽 아래 끝
    m[20:30, 20:24] = 1
    m[30:40, 24:28] = 1  # 대각선으로 이어진 이웃 (8방향이면 한 덩어리)
    m[10:12, 40:42] = 1  # 깎으면 사라지는 작은 덩어리 (원래 픽셀로 잰다)
    m[0:60, 60] = 1  # 위아래 끝에 닿은 가는 세로선
    cv2.circle(m, (45, 45), 7, 1, -1)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    assert n >= 6
    for i in range(1, n):
        assert np.array_equal(et._comp_color(I, lab, st, i), _full_image_color(I, lab, i))


def test_ink_cache_returns_copies_and_follows_content():
    icons._INK_CACHE.clear()
    rng = np.random.default_rng(3)
    img = np.full((80, 120, 3), 235, np.uint8)
    img[30:50, 20:100] = (rng.random((20, 80, 3)) * 80).astype(np.uint8)
    want = icons._ink_uncached(img, int(max(31, 20 * 2.2)) | 1)
    a = icons._ink(img, 20)
    assert np.array_equal(a, want)
    a[:] = False  # 받은 것을 고쳐도 저장한 것은 그대로
    b = icons._ink(img.copy(), 20)  # 같은 내용의 다른 배열
    assert np.array_equal(b, want) and len(icons._INK_CACHE) == 1
    img2 = img.copy()
    img2[5:15, 5:15] = 0  # 내용이 바뀌면 다시 잰다
    c = icons._ink(img2, 20)
    assert np.array_equal(c, icons._ink_uncached(img2, int(max(31, 20 * 2.2)) | 1))
    assert c[5:15, 5:15].any() and not want[5:15, 5:15].any() and len(icons._INK_CACHE) == 2
    d = icons._ink(img, 40)  # 창 크기가 다르면 따로
    assert np.array_equal(d, icons._ink_uncached(img, int(max(31, 40 * 2.2)) | 1)) and len(icons._INK_CACHE) == 3
    view = np.zeros((100, 150, 3), np.uint8)
    view[10:90, 15:135] = img
    assert np.array_equal(icons._ink(view[10:90, 15:135], 20), want)  # 이어지지 않은 조각도 내용으로 맞춘다
    for k in range(icons._INK_CACHE_MAX + 3):
        icons._ink(np.full((10, 10, 3), k, np.uint8), 5)
    assert len(icons._INK_CACHE) == icons._INK_CACHE_MAX
    icons._INK_CACHE.clear()


def test_ink_matches_old_float_formula():
    rng = np.random.default_rng(5)
    img = (rng.random((50, 70, 3)) * 255).astype(np.uint8)
    from app.erase_fill import ink_depth

    depth = ink_depth(img, 45)
    f = img.astype(np.float32) / 255.0
    mx, mn = f.max(axis=2), f.min(axis=2)
    sat = (mx - mn) / np.maximum(mx, 1e-6)
    assert np.array_equal(icons._ink_uncached(img, 45), (depth > 50.0) | ((sat > 0.35) & (depth > 20.0)))


@pytest.mark.parametrize("bg_px", [31, 133, 1321])  # 상자 둘레만 보는 창, 그림보다 큰 창 (여러 번 되비춤)
def test_ink_depth_in_box_equals_cropped_full_image(bg_px):
    import cv2

    from app.erase_fill import ink_depth, luminance

    rng = np.random.default_rng(7)
    img = cv2.resize((rng.random((24, 18, 3)) * 255).astype(np.uint8), (360, 480))
    lum = cv2.GaussianBlur(luminance(img), (0, 0), 1.2)  # 그림 전체를 재던 예전 식
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (bg_px, bg_px))
    want = cv2.GaussianBlur(cv2.dilate(lum, k), (0, 0), bg_px / 6) - lum
    assert np.array_equal(ink_depth(img, bg_px), want)
    for x0, y0, x1, y1 in [(150, 200, 210, 260), (0, 0, 40, 30), (320, 440, 360, 480), (0, 0, 360, 480)]:
        got = ink_depth(img, bg_px, (x0, y0, x1, y1))
        assert got.dtype == np.float32 and np.allclose(got, want[y0:y1, x0:x1], rtol=0, atol=2e-3)


def _page_with_images():
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=140)
    big = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 28), 0)
    big.set_rect(big.irect, (200, 180, 150))
    page.insert_image(page.rect, pixmap=big)
    small = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), 0)
    small.set_rect(small.irect, (10, 20, 30))
    page.insert_image(pymupdf.Rect(10, 10, 20, 20), pixmap=small)
    return doc, page


def test_background_image_from_given_infos_is_the_same():
    doc, page = _page_with_images()
    infos = erase.image_infos(page)
    assert len(infos) == 2
    a, b = erase.find_background_image(page), erase.find_background_image(page, infos)
    assert (a.xref, a.bbox, a.size, a.transform) == (b.xref, b.bbox, b.size, b.transform)
    assert erase.find_background_image_or_none(page, infos).xref == a.xref
    empty = doc.new_page(width=100, height=100)
    assert erase.find_background_image_or_none(empty, erase.image_infos(empty)) is None
    doc.close()


def test_background_saver_writes_same_png(tmp_path: Path):
    rng = np.random.default_rng(2)
    imgs = [Image.fromarray((rng.random((40 + k, 60, 3)) * 255).astype(np.uint8)) for k in range(5)]
    with report.BackgroundSaver(workers=2, max_pending=2) as bs:
        paths = [bs.save(im, tmp_path / "sub" / f"{k}.png") for k, im in enumerate(imgs)]
    for k, (im, p) in enumerate(zip(imgs, paths)):
        assert p == tmp_path / "sub" / f"{k}.png" and p.is_file()
        ref = report.save(im, tmp_path / f"ref{k}.png")
        assert p.read_bytes() == ref.read_bytes()


def test_background_saver_raises_write_error_on_exit(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    im = Image.new("RGB", (4, 4))
    with pytest.raises(OSError):
        with report.BackgroundSaver() as bs:
            bs.save(im, tmp_path / "ok.png")
            bs.save(im, blocker / "bad.png")  # 폴더 자리에 파일이 있어 만들 수 없다
    assert (tmp_path / "ok.png").is_file()


def test_background_saver_keeps_the_body_error(tmp_path: Path, monkeypatch):
    """with 안에서 오류(취소)가 나면 쓰는 중인 그림만 마저 쓰고, 아직 시작하지 않은 그림은 쓰지 않는다
    (부른 쪽이 작업 폴더를 지운 뒤에 파일이 생기면 안 된다)."""
    import threading

    started, release = threading.Event(), threading.Event()
    real = report.save

    def slow_save(img, path):
        if path.name == "a.png":
            started.set()
            release.wait(5)
        return real(img, path)

    monkeypatch.setattr(report, "save", slow_save)
    im = Image.new("RGB", (4, 4))
    timer = threading.Timer(0.2, release.set)
    with pytest.raises(KeyError):
        with report.BackgroundSaver(workers=1, max_pending=3) as bs:
            bs.save(im, tmp_path / "a.png")
            bs.save(im, tmp_path / "b.png")
            bs.save(im, tmp_path / "c.png")
            assert started.wait(5)
            timer.start()
            raise KeyError("취소")
    timer.join()
    assert (tmp_path / "a.png").is_file()  # 쓰던 것은 끝까지 (반쯤 쓴 파일이 남지 않게)
    assert not (tmp_path / "b.png").exists() and not (tmp_path / "c.png").exists()


def test_erase_verify_bounds_pending_pngs():
    from app.service import _erase_compose

    assert 1 <= _erase_compose.PNG_PENDING <= 3

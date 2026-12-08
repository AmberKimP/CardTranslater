"""한글 넣기 전 해상도 키우기 (app.upscale): 설정, 그림 키우기, 지운 쪽 배경 바꿔 넣기, 한글 넣기 연결, 화면."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pymupdf
import pytest

from app import erase, service, settings, upscale
from tests.test_service import GAEGU

W150, H150 = 372, 520  # 63×88mm 카드를 150dpi로 스캔한 크기


def _scan(w=W150, h=H150, seed=0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    grad = np.tile(np.linspace(60, 220, w), (h, 1))
    img = np.dstack([grad] * 3) + rng.normal(0, 6, (h, w, 3))
    img[100:140, 50:300] = 20  # 그림에 박힌 ‘글자’
    return img.clip(0, 255).astype(np.uint8)


def _page_with_patch(jpeg: bool, dpi: float = 150):
    """배경 스캔(dpi) 위에 지우기 패치 하나를 덮은 쪽 (doc, meta). 패치는 ‘글자’ 자리를 200으로 칠한 것."""
    img = _scan()
    doc = pymupdf.open()
    page = doc.new_page(width=W150 * 72 / dpi, height=H150 * 72 / dpi)
    if jpeg:
        ok, enc = cv2.imencode(".jpg", img[:, :, ::-1])
        page.insert_image(page.rect, stream=enc.tobytes())
    else:
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, W150, H150, img.tobytes(), 0))
    bg = erase.find_background_image(page)
    pm = erase.place_patch(page, np.full((40, 250, 3), 200, np.uint8), (50, 100, 300, 140), bg)
    return doc, {"background_image": {"dpi": list(bg.dpi)}, "patches": [pm]}


def _render(page, dpi) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3)


# ---------------------------------------------------------------- 설정
def test_config_off_by_default_and_from_settings():
    s = settings.Settings()
    assert s.upscale_on is False and upscale.config_from_settings(s) is None
    s.upscale_on, s.upscale_method = True, "waifu2x"
    cfg = upscale.config_from_settings(s)
    assert cfg == {"method": "waifu2x", "descreen": True, "target_dpi": 300, "model": upscale.MODEL_REL.name}
    s.upscale_method = "nonsense"  # 모르는 방법은 lanczos로
    assert upscale.config_from_settings(s)["method"] == "lanczos"


def test_save_upscale_round_trip_and_rejects_unknown_method():
    service.save_upscale(True, "waifu2x", False)
    s = settings.load()
    assert (s.upscale_on, s.upscale_method, s.upscale_descreen) == (True, "waifu2x", False)
    assert upscale.current_config()["method"] == "waifu2x"
    with pytest.raises(ValueError):
        service.save_upscale(True, "realesrgan")


def test_config_for_page_only_low_dpi_scans():
    cfg = {"method": "lanczos", "descreen": True, "target_dpi": 300}
    assert upscale.config_for_page(cfg, {"background_image": {"dpi": [150.0, 150.0]}}) == cfg
    assert upscale.config_for_page(cfg, {"background_image": {"dpi": [299.0, 299.0]}}) is None
    assert upscale.config_for_page(cfg, {"background_image": {"dpi": [600.0, 600.0]}}) is None
    assert upscale.config_for_page(cfg, {"background_image": {"virtual": True}}) is None  # 벡터 쪽
    assert upscale.config_for_page(None, {"background_image": {"dpi": [150.0, 150.0]}}) is None


# ---------------------------------------------------------------- 그림 키우기
def test_lanczos_exact_size_and_flat_stays_flat():
    flat = np.full((50, 80, 3), 128, np.uint8)
    out = upscale.upscale_image(flat, (160, 100), "lanczos")
    assert out.shape == (100, 160, 3) and out.dtype == np.uint8
    assert int(np.abs(out.astype(int) - 128).max()) <= 1
    assert upscale.target_size((372, 520), 150) == (744, 1040)
    with pytest.raises(ValueError):
        upscale.upscale_image(flat, (10, 10), "bicubic")


class _FakeModel:
    """waifu2x처럼 네 변 MODEL_OFFSET을 깎고 2배로 (가장 가까운 이웃). 조각 나누기·여유 깎기를 검사한다.
    진짜 모델처럼 (입력 - 2 × MODEL_OFFSET)이 MODEL_MULTIPLE의 배수가 아니면 실패한다."""

    def __init__(self):
        self.calls = 0

    def run(self, _names, feeds):
        self.calls += 1
        x = feeds["x"][0]
        o = upscale.MODEL_OFFSET
        assert all((n - 2 * o) % upscale.MODEL_MULTIPLE == 0 for n in x.shape[1:]), x.shape
        x = x[:, o:x.shape[1] - o, o:x.shape[2] - o]
        return [np.repeat(np.repeat(x, 2, axis=1), 2, axis=2)[None]]


def test_waifu2x_tiles_match_whole_image():
    img = _scan(130, 97)
    fake = _FakeModel()
    out = upscale.waifu2x_2x(img, fake, tile=48)
    assert fake.calls == 3 * 3  # 130×97 그림을 48 조각으로
    want = np.repeat(np.repeat(img, 2, axis=0), 2, axis=1)
    assert out.shape == want.shape and np.array_equal(out, want)  # 조각 경계·여유 깎기가 맞으면 한 번에 한 것과 같다


def test_waifu2x_method_doubles_then_fits_target():
    img = _scan(100, 60)
    out = upscale.upscale_image(img, (170, 102), "waifu2x", descreen_on=False, session=_FakeModel())
    assert out.shape == (102, 170, 3)
    out4 = upscale.upscale_image(img, (310, 186), "waifu2x", descreen_on=False, session=_FakeModel())
    assert out4.shape == (186, 310, 3)  # 3배가 넘으면 두 번 2배 뒤 줄인다


# ---------------------------------------------------------------- 지운 쪽 바꿔 넣기
@pytest.mark.parametrize("jpeg", [True, False])
def test_upscale_page_keeps_page_and_erased_patch(jpeg):
    doc, meta = _page_with_patch(jpeg)
    page = doc[0]
    before = _render(page, 150).astype(int)
    rect = page.rect
    cs_before = doc.xref_get_key(erase.find_background_image(page).xref, "ColorSpace")
    rec = upscale.upscale_page(page, meta, {"method": "lanczos", "descreen": True, "target_dpi": 300})
    assert rec["from_dpi"] == 150.0 and rec["to_dpi"] == 300.0 and rec["patches"] == 1
    assert page.rect == rect  # 쪽 크기 그대로
    bg = erase.find_background_image(page)
    assert bg.size == (744, 1040) and [round(v) for v in bg.dpi] == [300, 300]
    assert "DCT" in doc.xref_get_key(bg.xref, "Filter")[1] if jpeg else True  # JPEG 배경은 JPEG로
    assert doc.xref_get_key(bg.xref, "ColorSpace") == cs_before  # 원래 색 공간 그대로
    after = _render(page, 150).astype(int)
    assert abs(after[105:135, 60:290].mean() - 200) < 2  # 지운 자리(패치)가 키운 배경에 들어 있다 (글자가 되살아나지 않음)
    assert np.abs(after - before)[150:, :].mean() < 6  # 나머지는 거의 그대로
    # 패치는 같은 자리에 키운 그림으로 (그리는 순서 그대로)
    small = [i for i in page.get_image_info(xrefs=True) if i["xref"] != bg.xref]
    assert [(i["width"], i["height"]) for i in small] == [(500, 80)]


def test_upscale_page_keeps_vector_under_patch_hidden():
    """지우기는 글자만 레드랙션하고 벡터 도형은 남긴다: 패치가 그 위를 덮어 가린다. 키운 뒤에도 가려져 있어야 한다."""
    img = _scan()
    doc = pymupdf.open()
    page = doc.new_page(width=W150 * 72 / 150, height=H150 * 72 / 150)
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, W150, H150, img.tobytes(), 0))
    bg = erase.find_background_image(page)
    page.draw_rect(bg.px_to_pt((60, 105, 290, 135)), color=None, fill=(0, 0, 0))  # 남은 벡터 (밑줄·외곽선 글자 등)
    pm = erase.place_patch(page, np.full((40, 250, 3), 200, np.uint8), (50, 100, 300, 140), bg)
    meta = {"background_image": {"dpi": list(bg.dpi)}, "patches": [pm]}
    assert abs(_render(page, 150)[105:135, 60:290].mean() - 200) < 2
    page = doc.reload_page(page)  # PyMuPDF는 쪽의 그림 목록을 기억해 둔다 (한글 넣기는 새로 연 쪽을 쓴다)
    rec = upscale.upscale_page(page, meta, {"method": "lanczos", "descreen": True, "target_dpi": 300})
    assert rec.get("patches") == 1 and rec["to_dpi"] == 300.0, rec
    assert abs(_render(page, 150).astype(int)[108:132, 63:287].mean() - 200) < 3


def test_upscale_page_rotated_background():
    """조금 돌려 놓은 스캔(Acrobat 바로 세우기, 1~2도)도 패치를 찾아 키운다."""
    img = _scan()
    doc = pymupdf.open()
    page = doc.new_page(width=W150 * 72 / 150, height=H150 * 72 / 150)
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, W150, H150, img.tobytes(), 0), rotate=0)
    import math

    xref = page.get_images()[0][0]
    name = page.get_images(full=True)[0][7]
    a = math.radians(1.5)
    W, H = page.rect.width, page.rect.height
    c, s_ = math.cos(a), math.sin(a)
    # PDF 좌표(아래가 0)에서 가운데를 축으로 1.5도 돌린 이미지 행렬 (단위 사각형 -> 쪽)
    e = W / 2 - (c * W / 2 - s_ * H / 2)
    f = H / 2 - (s_ * W / 2 + c * H / 2)
    content = f"q {c * W:.6f} {s_ * W:.6f} {-s_ * H:.6f} {c * H:.6f} {e:.6f} {f:.6f} cm /{name} Do Q"
    doc.update_stream(page.get_contents()[0], content.encode())
    for extra in page.get_contents()[1:]:
        doc.update_stream(extra, b"")
    bg = erase.find_background_image(page)
    assert bg.rotated and bg.xref == xref
    pm = erase.place_patch(page, np.full((40, 250, 3), 200, np.uint8), (50, 100, 300, 140), bg)
    meta = {"background_image": {"dpi": list(bg.dpi)}, "patches": [pm]}
    page = doc.reload_page(page)  # PyMuPDF는 쪽의 그림 목록을 기억해 둔다 (한글 넣기는 새로 연 쪽을 쓴다)
    rec = upscale.upscale_page(page, meta, {"method": "lanczos", "descreen": True, "target_dpi": 300})
    assert rec.get("patches") == 1 and rec["to_dpi"] == 300.0, rec
    bg2 = erase.find_background_image(page)
    assert bg2.size == (744, 1040) and bg2.rotated


def test_waifu2x_failure_falls_back_to_lanczos(monkeypatch):
    doc, meta = _page_with_patch(False)

    class Broken:
        def run(self, *_a, **_k):
            raise RuntimeError("onnx 깨짐")

    rec = upscale.upscale_page(doc[0], meta, {"method": "waifu2x", "descreen": True, "target_dpi": 300},
                               session=Broken())
    assert rec["method"] == "lanczos" and "waifu2x 실패" in rec["fallback"] and rec["to_dpi"] == 300.0


def test_missing_model_uses_lanczos(monkeypatch):
    monkeypatch.setattr(upscale, "model_available", lambda: False)
    s = settings.Settings(upscale_on=True, upscale_method="waifu2x")
    assert upscale.config_from_settings(s)["method"] == "lanczos"


def test_upscale_page_skips_high_dpi_and_missing_patch():
    doc, meta = _page_with_patch(False, dpi=300)
    assert upscale.upscale_page(doc[0], meta, {"method": "lanczos"}) == {"skipped": "이미 300dpi"}
    doc, meta = _page_with_patch(False)
    meta["patches"][0]["bbox_px"] = [10, 10, 260, 50]  # 놓인 자리와 다르다
    xref = erase.find_background_image(doc[0]).xref
    before = doc.xref_stream_raw(xref)
    assert upscale.upscale_page(doc[0], meta, {"method": "lanczos"}) == {"skipped": "지운 조각을 찾지 못함"}
    assert doc.xref_stream_raw(xref) == before  # 배경 그림을 바꾸지 않음
    assert len(doc[0].get_image_info()) == 2 and doc[0].get_image_info()[1]["width"] == 250  # 패치도 그대로
    vec = pymupdf.open()
    vec.new_page()
    assert upscale.upscale_page(vec[0], {}, {"method": "lanczos"}) == {"skipped": "배경 스캔 그림이 없는 쪽"}


@pytest.mark.skipif(not upscale.model_available(), reason="models/ 없음 (scripts/fetch_models.py)")
def test_real_waifu2x_model_doubles_without_seams():
    img = _scan(301, 259)  # 4의 배수가 아닌 크기 (가장자리 조각)
    out = upscale.waifu2x_2x(img)
    assert out.shape == (518, 602, 3)
    ref = cv2.resize(img, (602, 518), interpolation=cv2.INTER_LANCZOS4).astype(int)
    assert np.abs(out.astype(int) - ref).mean() < 12  # 같은 그림을 키웠다 (색·자리 그대로)
    # 조각 경계(입력 240px = 출력 480px)에 줄이 생기지 않는다
    col = np.abs(np.diff(out.astype(int), axis=1)).mean(axis=(0, 2))
    assert col[479] < 3 * np.median(col) + 4


# ---------------------------------------------------------------- 한글 넣기 연결
def _low_dpi_project(tmp: Path) -> Path:
    """150dpi 스캔 배경 카드 2장 프로젝트 (tests.test_service.make_project와 같은 영역)."""
    p = tmp / "proj"
    (p / "source").mkdir(parents=True)
    w, h = 525, 371  # 252×178pt를 150dpi로
    yy = np.mgrid[0:h, 0:w][0].astype(np.float32)
    img = np.stack([180 + yy / h * 55] * 3, axis=2)
    img[:, :30] = (135, 106, 124)
    img[300:320, 75:200] = 15  # 이미지에 박힌 ‘글자’
    img = np.clip(img, 0, 255).astype(np.uint8)
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=252, height=178)
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, w, h, img.tobytes(), 0),
                          keep_proportion=False)
        page.insert_text((40, 120), "HELLO", fontsize=18, color=(0.03, 0.03, 0.04))
    doc.save(p / "source" / "cards.pdf", deflate=True)
    style = {"color": "#08070b", "font": {"file": str(GAEGU)}}
    (p / "regions.json").write_text(json.dumps({"regions": [
        {"name": "이름", "rect": {"x": 0.15, "y": 0.58, "w": 0.6, "h": 0.12}, "kind": "text", "style": style},
    ], "protect_rects": [{"name": "띠", "rect": {"x": 0, "y": 0, "w": 0.1, "h": 1}}]}), encoding="utf-8")
    (p / "samples.json").write_text(json.dumps({"cards": [
        {"page": i + 1, "이름": {"source": "HELLO", "ko": "안녕"}} for i in range(2)]}, ensure_ascii=False),
        encoding="utf-8")
    return p


@pytest.mark.skipif(not GAEGU.exists(), reason="fonts/ 없음 (scripts/fetch_fonts.py)")
def test_compose_upscales_low_dpi_pages_and_marks_them_changed(tmp_path):
    proj = _low_dpi_project(tmp_path)
    assert service.erase(proj, "1-2").ok
    off = service.compose(proj)
    assert off.state == "done"
    out = proj / "translated" / "translated.pdf"
    with pymupdf.open(out) as d:
        assert [round(v) for v in erase.find_background_image(d[0]).dpi] == [150, 150]
    assert service.stale_composed_pages(proj) == []

    service.save_upscale(True, "lanczos", True)
    assert service.stale_composed_pages(proj) == [1, 2]  # 설정을 바꾸면 ⑥에 ‘다시 넣기 2장’ (도장에 설정이 들어간다)
    r = service.compose(proj)
    assert r.state == "done" and r.composed_pages == [1, 2]  # 설정이 바뀌어 낮은 해상도 쪽은 다시 넣는다
    rep = json.loads((proj / "translated" / "report.json").read_text(encoding="utf-8"))
    assert [d["upscale"]["to_dpi"] for d in rep["pages_detail"]] == [300.0, 300.0]
    with pymupdf.open(out) as d, pymupdf.open(proj / "source" / "cards.pdf") as src:
        assert d[0].rect == src[0].rect  # 쪽 크기 그대로
        assert [round(v) for v in erase.find_background_image(d[0]).dpi] == [300, 300]
        assert "안녕" in d[0].get_text()  # 글자는 키운 배경 위에
    assert service.stale_composed_pages(proj) == []
    again = service.compose(proj)
    assert again.reused_pages == [1, 2]  # 같은 설정이면 그대로 쓴다


@pytest.mark.skipif(not GAEGU.exists(), reason="fonts/ 없음 (scripts/fetch_fonts.py)")
def test_upscale_setting_does_not_touch_high_dpi_pages(tmp_path):
    from tests.test_service import make_project  # 300dpi 배경

    proj = make_project(tmp_path, pages=1)
    assert service.erase(proj, "1").ok
    assert service.compose(proj).state == "done"
    service.save_upscale(True, "lanczos", True)
    r = service.compose(proj)
    assert r.reused_pages == [1]  # 이미 300dpi: 설정을 켜도 다시 넣지 않는다


# ---------------------------------------------------------------- 화면
@pytest.fixture
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_settings_dialog_saves_upscale(qapp, monkeypatch):
    from app.qt.dialogs import SettingsDialog

    dlg = SettingsDialog()
    assert not dlg.up_on.isChecked() and not dlg.up_method.isEnabled()
    dlg.up_on.setChecked(True)
    assert dlg.up_method.isEnabled() and dlg.up_descreen.isEnabled()
    dlg.up_method.setCurrentIndex(dlg.up_method.findData("lanczos"))
    dlg.up_descreen.setChecked(False)
    monkeypatch.setattr(service, "save_settings", lambda *a, **k: None)  # 데이터 폴더는 건드리지 않음
    dlg.accept()
    s = settings.load()
    assert (s.upscale_on, s.upscale_method, s.upscale_descreen) == (True, "lanczos", False)


def test_settings_dialog_disables_waifu2x_without_model(qapp, monkeypatch):
    from app.qt.dialogs import SettingsDialog

    service.save_upscale(True, "waifu2x", True)
    monkeypatch.setattr(service, "upscale_model_available", lambda: False)
    dlg = SettingsDialog()
    i = dlg.up_method.findData("waifu2x")
    assert not dlg.up_method.model().item(i).isEnabled() and "모델 파일 없음" in dlg.up_method.itemText(i)
    assert dlg.up_method.currentData() == "lanczos"  # 고를 수 없는 방법은 고른 채로 두지 않는다


def test_add_files_asks_to_turn_on_upscale_for_low_dpi(qapp, tmp_path, monkeypatch):
    from app import workspace
    from app.qt import dialogs
    from tests.test_images import _grid

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    low, high = tmp_path / "in" / "low.png", tmp_path / "in" / "high.png"
    _grid(low, dpi=150)
    _grid(high, dpi=300)
    dlg = dialogs.AddFilesDialog(info.dir, files=[str(low), str(high)])
    assert [(n, round(d)) for n, d in dlg.low_dpi_files([str(low), str(high)])] == [("low.png", 150)]
    asked = []
    monkeypatch.setattr(dialogs, "ask_choice", lambda *a, **k: asked.append(a[2]) or 1)  # 그대로 두기
    dlg._ask_upscale([str(low), str(high)])
    assert len(asked) == 1 and "low.png (150dpi)" in asked[0] and "high.png" not in asked[0]
    assert settings.load().upscale_on is False
    monkeypatch.setattr(dialogs, "ask_choice", lambda *a, **k: asked.append(a[2]) or 0)  # 키우기 켜기
    dlg._ask_upscale([str(low)])
    assert settings.load().upscale_on is True and settings.load().upscale_method == "lanczos"
    dlg._ask_upscale([str(low)])  # 이미 켰으면 묻지 않는다
    assert len(asked) == 2
    dlg._ask_upscale([str(high)])
    assert len(asked) == 2
    dlg._cleanup()


def test_project_screen_shows_scan_dpi(qapp, tmp_path):
    """0B 파일 목록(0B-L01)의 ‘해상도’ 칸: 스캔 해상도, 키우기를 켰으면 ‘→ 300’."""
    from app import workspace
    from app.qt.main import ProjectPage
    from tests.test_images import _grid

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    _grid(tmp_path / "in" / "low.png", dpi=150)
    service.add_images(info.dir, [tmp_path / "in" / "low.png"], "카드", cols=3, rows=2, name="시트", new_group=True)
    f = service.project_overview(info.dir)["groups"][0]["files"][0]
    assert round(f["dpi"]) == 150
    assert ProjectPage._dpi_cell(f["dpi"], False)[0] == "150dpi"
    assert ProjectPage._dpi_cell(f["dpi"], True)[0] == "150dpi → 300"
    assert ProjectPage._dpi_cell(600, True)[0] == "600dpi"
    assert ProjectPage._dpi_cell(None, True)[0] == "벡터"

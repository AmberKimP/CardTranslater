"""스캐너가 돌려 놓은 쪽(/Rotate)도 보이는 카드 자리에 지우고 한글을 넣는다. 원문이 빈 칸은 지우지 않고 문제로 보이지 않는다."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pymupdf
import pytest

from app import service
from app.erase import find_background_image, load_image_rgb
from app.project import open_upright, page_rotation
from tests.test_icon_only_regions import _clip_pix, _write_sources
from tests.test_service import GAEGU

W, H = 520, 740  # 카드 그림 (px, 300dpi쯤)


def _card() -> np.ndarray:
    img = np.full((H, W, 3), (222, 170, 160), np.uint8)
    cv2.putText(img, "HELLO", (150, 130), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (30, 10, 16), 6, cv2.LINE_AA)
    cv2.rectangle(img, (330, 600), (450, 625), (245, 230, 228), -1)  # 본문 자리의 배경 무늬
    cv2.rectangle(img, (60, 640), (160, 660), (245, 230, 228), -1)
    return img


def _project(tmp_path, rotations):
    """보이는 모양은 모두 같고 /Rotate만 다른 카드들."""
    p = tmp_path / "proj"
    (p / "source").mkdir(parents=True)
    doc = pymupdf.open()
    for rot in rotations:
        img = np.ascontiguousarray(np.rot90(_card(), rot // 90))  # 저장된 그림은 반대로 돌아 있다
        h, w = img.shape[:2]
        page = doc.new_page(width=w * 0.24, height=h * 0.24)
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, w, h, img.tobytes(), 0))
        page.set_rotation(rot)
    doc.save(p / "source" / "cards.pdf", deflate=True)
    doc.close()
    style = {"font": {"file": str(GAEGU)}}
    (p / "regions.json").write_text(json.dumps({"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.06, "w": 0.8, "h": 0.17}, "kind": "text", "style": style},
        {"name": "본문", "rect": {"x": 0.06, "y": 0.75, "w": 0.88, "h": 0.2}, "kind": "text", "style": style},
    ]}), encoding="utf-8")
    (p / "samples.json").write_text(json.dumps({"cards": [
        {"page": i + 1, "이름": {"source": "HELLO", "ko": "안녕"}} for i in range(len(rotations))]}), encoding="utf-8")
    _write_sources(p, {i + 1: "HELLO" for i in range(len(rotations))})
    for f in (p / "extract" / "pages").glob("*.json"):
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec["regions"]["본문"] = {"source": "", "uncertain": False}
        f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return p


def _page_px(pdf, i):
    with pymupdf.open(pdf) as d:
        pm = d[i].get_pixmap(dpi=150, alpha=False)
        return np.frombuffer(pm.samples, np.uint8).reshape(pm.h, pm.w, 3).astype(int)


@pytest.mark.skipif(not GAEGU.exists(), reason="fonts/ 없음 (scripts/fetch_fonts.py)")
def test_rotated_pages_come_out_like_the_upright_one(tmp_path):
    proj = _project(tmp_path, [0, 90, 180, 270])
    src = proj / "source" / "cards.pdf"
    before = src.read_bytes()
    assert service.erase(proj, "1-4").ok
    metas = [json.loads((proj / "cleared" / "meta" / f"page-{p:03d}.json").read_text(encoding="utf-8")) for p in range(1, 5)]
    assert all(not m["background_image"].get("virtual") and m["background_image"]["stream_untouched"] for m in metas)
    assert service.compose(proj).state == "done"
    assert src.read_bytes() == before
    for pdf in (proj / "cleared" / "cleared.pdf", proj / "translated" / "translated.pdf"):
        want = _page_px(pdf, 0)
        assert abs(want - _page_px(src, 0)).max() > 100  # 글자를 지웠다
        for i in (1, 2, 3):
            got = _page_px(pdf, i)
            assert got.shape == want.shape
            assert np.abs(got - want).mean() < 0.5, (pdf.name, i)
    boxes = [r["regions"]["이름"]["line_boxes_pt"][0] for r in
             json.loads((proj / "translated" / "report.json").read_text(encoding="utf-8"))["pages_detail"]]
    assert all(np.allclose(b, boxes[0], atol=0.5) for b in boxes)


@pytest.mark.skipif(not GAEGU.exists(), reason="fonts/ 없음 (scripts/fetch_fonts.py)")
def test_blank_source_region_is_left_alone_and_is_not_a_problem(tmp_path):
    proj = _project(tmp_path, [0])
    src = proj / "source" / "cards.pdf"
    assert service.erase(proj, "1").ok
    assert service.compose(proj).state == "done"
    body = json.loads((proj / "cleared" / "meta" / "page-001.json").read_text(encoding="utf-8"))["regions"][1]
    assert body["name"] == "본문" and body["source_blank"]
    assert _clip_pix(proj / "translated" / "translated.pdf", 0, body["rect_pt"]) == _clip_pix(src, 0, body["rect_pt"])
    page = service.result_pages(proj / "translated")[0]
    assert {r["name"]: r["status"] for r in page["regions"]} == {"이름": [], "본문": []} and page["status"] == []
    # 결과 보기에서 번역을 직접 적으면 그 칸에 들어간다
    service.save_card_edit(proj, 1, "본문", text="덧붙인 글")
    assert service.compose(proj).state == "done"
    rep = json.loads((proj / "translated" / "report.json").read_text(encoding="utf-8"))["pages_detail"][0]
    assert rep["regions"]["본문"]["lines"] == ["덧붙인 글"]


@pytest.mark.skipif(not GAEGU.exists(), reason="fonts/ 없음 (scripts/fetch_fonts.py)")
def test_blank_source_region_is_erased_when_a_person_picked_the_mode(tmp_path):
    proj = _project(tmp_path, [0])
    service.set_card_erase_mode(proj, 1, "본문", "pattern")
    assert service.erase(proj, "1").ok and service.compose(proj).state == "done"
    body = json.loads((proj / "cleared" / "meta" / "page-001.json").read_text(encoding="utf-8"))["regions"][1]
    assert body["erase"]["text_mask"] and body["source_blank"]
    assert service.result_pages(proj / "translated")[0]["regions"][1]["status"] == []


def test_pages_erased_before_the_fix_are_erased_again(tmp_path):
    from app.project import load_project
    from app.service._translate_erase import erase_sig

    p = load_project(_project(tmp_path, [0, 180]))
    upright, turned = (erase_sig(p, n, {"이름": "HELLO", "본문": "x"}, None) for n in (1, 2))
    assert upright != turned
    assert erase_sig(p, 1, {"이름": "HELLO", "본문": ""}, None) != upright
    assert [page_rotation(p.source_pdf, n) for n in (1, 2)] == [0, 180]
    assert service.blank_regions({"a": "", "b": " \n", "c": None, "d": [], "e": [""], "f": "x", "g": ["x"]}) == ["a", "b", "d", "e"]


@pytest.mark.parametrize("rot", [90, 180, 270])
@pytest.mark.parametrize("cropped", [False, True])
def test_open_upright_keeps_the_look_and_the_boxes(tmp_path, rot, cropped):
    img = _card()
    doc = pymupdf.open()
    page = doc.new_page(width=W * 0.24, height=H * 0.24)
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, W, H, img.tobytes(), 0))
    if cropped:
        doc.xref_set_key(page.xref, "CropBox", "[3 4 120 170]")
        doc.xref_set_key(page.xref, "TrimBox", "[5 6 118 168]")
    page.set_rotation(rot)
    f = tmp_path / "a.pdf"
    doc.save(f)
    up = open_upright(f)
    with pymupdf.open(f) as d:
        want = d[0].get_pixmap(dpi=100, alpha=False)
    got = up[0].get_pixmap(dpi=100, alpha=False)
    assert up[0].rotation == 0 and (got.w, got.h) == (want.w, want.h)
    a, b = (np.frombuffer(p.samples, np.uint8).astype(int) for p in (got, want))
    assert np.abs(a - b).max() <= 2
    if cropped:
        t = up.xref_get_key(up[0].xref, "TrimBox")[1].strip("[]").split()
        size = sorted((round(float(t[2]) - float(t[0])), round(float(t[3]) - float(t[1]))))
        assert size == [113, 162]
    bg = find_background_image(up[0])
    assert bg.turns == rot // 90 and not bg.rotated
    assert np.array_equal(load_image_rgb(up, bg.xref, bg.turns), np.rot90(img, -(rot // 90)))


@pytest.mark.skipif(not GAEGU.exists(), reason="fonts/ 없음 (scripts/fetch_fonts.py)")
def test_translation_typed_into_a_blank_tag_region_is_drawn(tmp_path):
    proj = _project(tmp_path, [0])
    reg = json.loads((proj / "regions.json").read_text(encoding="utf-8"))
    reg["regions"][1]["kind"] = "tag_pills"
    (proj / "regions.json").write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
    f = next((proj / "extract" / "pages").glob("*.json"))
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["regions"]["본문"]["source"] = []
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    assert service.erase(proj, "1").ok and service.compose(proj).state == "done"
    assert service.result_pages(proj / "translated")[0]["regions"][1]["status"] == []
    service.save_card_edit(proj, 1, "본문", text="새 태그")
    assert service.compose(proj).state == "done"
    out = json.loads((proj / "translated" / "report.json").read_text(encoding="utf-8"))["pages_detail"][0]["regions"]["본문"]
    assert "라벨 없음" not in out["status"] and out["lines"] == ["새 태그"]

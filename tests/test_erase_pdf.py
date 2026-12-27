"""작은 합성 PDF로 erase_page 전체 흐름을 확인한다 (실제 카드 PDF 불필요)."""

import numpy as np
import pymupdf
import pytest

from app.erase import (
    erase_page,
    find_background_image,
    load_image_rgb,
    patch_rect_pt,
    remove_inline_images,
    render_on_image_grid,
    BackgroundImage,
)
from app.project import ensure_not_source
from app.regions import RatioRect, Region, RegionTemplate


def make_card_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=252, height=178)
    w, h = 1050, 742
    yy = np.mgrid[0:h, 0:w][0].astype(np.float32)
    img = np.stack([180 + yy / h * 55] * 3, axis=2)
    img[:, :60] = (135, 106, 124)  # 왼쪽 띠
    img[600:640, 150:400] = 15  # 이미지에 박힌 '글자'
    img = np.clip(img, 0, 255).astype(np.uint8)
    pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, img.tobytes(), 0)
    page.insert_image(page.rect, pixmap=pix, keep_proportion=False)
    page.insert_text((40, 120), "HELLO", fontsize=18, color=(0.03, 0.03, 0.04))
    page.draw_rect(pymupdf.Rect(40, 100, 80, 108), color=None, fill=(0.13, 0.25, 0.47), radius=0.5)
    return doc.tobytes(deflate=True)  # 실제 입력처럼 이미 압축된 이미지 스트림


def template() -> RegionTemplate:
    return RegionTemplate(
        regions=[
            Region("이름", RatioRect(0.15, 0.58, 0.6, 0.12), "text"),
            Region("본문", RatioRect(0.15, 0.78, 0.6, 0.12), "text"),
        ],
        protect=[Region("띠", RatioRect(0.0, 0.0, 0.1, 1.0), "protect")],
    )


def test_erase_page_removes_text_and_image_text_keeps_size():
    data = make_card_pdf()
    doc = pymupdf.open(stream=data, filetype="pdf")
    page = doc[0]
    bg = find_background_image(page)
    before = load_image_rgb(doc, bg.xref)
    stream_before = doc.xref_stream_raw(bg.xref)
    render_before, _ = render_on_image_grid(page, bg, before)
    r = erase_page(page, template(), seed=0)

    assert not [s for s in page.get_text("words") if s[4] == "HELLO"]
    # 원본 배경 이미지 스트림은 바이트 그대로
    bg2 = find_background_image(page)
    assert bg2.xref == bg.xref
    assert doc.xref_stream_raw(bg.xref) == stream_before
    # 정리 결과는 패치로 들어감
    assert r.meta["patches"]
    cleaned = r.cleaned
    assert cleaned[600:640, 150:400].mean() > 150  # 이미지 속 글자도 지워짐
    assert np.array_equal(cleaned[:, :60], before[:, :60])  # 보호 띠 그대로
    # 렌더링: 패치 밖은 원본과 완전히 같고, 패치 안은 정리 결과와 같다 (격자 정렬)
    render_after, _ = render_on_image_grid(page, bg, before)
    outside = np.ones(before.shape[:2], bool)
    for p in r.meta["patches"]:
        x0, y0, x1, y1 = p["bbox_px"]
        outside[y0:y1, x0:x1] = False
    # 저장(deflate) 뒤 패치는 무손실 Flate, 원본 이미지 스트림은 그대로
    saved = pymupdf.open(stream=doc.tobytes(garbage=3, deflate=True), filetype="pdf")
    sp = saved[0]
    sbg = find_background_image(sp)
    assert saved.xref_stream_raw(sbg.xref) == stream_before
    patch_xrefs = [i["xref"] for i in sp.get_image_info(xrefs=True) if i["xref"] not in (0, sbg.xref)]
    assert len(patch_xrefs) == len(r.meta["patches"])
    assert all(saved.xref_get_key(x, "Filter")[1] == "/FlateDecode" for x in patch_xrefs)
    assert np.array_equal(render_after[outside], render_before[outside])
    x0, y0, x1, y1 = [p for p in r.meta["patches"] if p["region"] == "본문"][0]["bbox_px"]
    assert np.array_equal(render_after[y0:y1, x0:x1], cleaned[y0:y1, x0:x1])
    names = [m["name"] for m in r.meta["regions"]]
    assert names == ["이름", "본문"]
    name, body = r.meta["regions"]
    assert name["text_layer"]["present"] and name["text_layer"]["size_pt"] == pytest.approx(18, abs=0.1)
    assert not body["text_layer"]["present"] and body["missing_from_text_layer"]
    # 벡터 도형(영역 밖 라벨 모양)은 레드랙션에 지워지지 않음
    assert page.get_drawings()


def test_remove_inline_images_only_inside_rect():
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=100)
    stream = (
        b"q 0.72 0 0 0.72 50 50 cm .2 .2 .2 rg BI /W 3 /H 3 /IM true /BPC 1 /F /AHx ID bf1f1f> EI Q\n"
        b"q 0.72 0 0 0.72 150 50 cm BI /W 3 /H 3 /IM true /BPC 1 /F /AHx ID bf1f1f> EI Q\n"
    )
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, stream)
    doc.xref_set_key(page.xref, "Contents", f"{xref} 0 R")
    page = doc[0]
    assert len(page.get_image_info()) == 2
    # 페이지 좌표: PDF y=50 -> 위에서 50 - 0.72
    removed = remove_inline_images(page, [(40, 40, 60, 60)])
    assert len(removed) == 1
    assert len(page.get_image_info()) == 1


def test_ensure_not_source(tmp_path):
    src = tmp_path / "source" / "a.pdf"
    src.parent.mkdir()
    src.write_bytes(b"x")
    with pytest.raises(PermissionError):
        ensure_not_source(src, src)
    with pytest.raises(PermissionError):
        ensure_not_source(src.parent / "b.pdf", src)
    ensure_not_source(tmp_path / "out" / "b.pdf", src)


def test_patch_rect_on_pixel_grid():
    bg = BackgroundImage(xref=1, bbox=(0.0, -0.24, 252.0, 177.84), size=(1050, 742))
    r = patch_rect_pt((94, 458, 422, 515), bg)
    s = 1050 / 252.0
    assert (r[0] - bg.bbox[0]) * s == pytest.approx(94)
    assert (r[1] - bg.bbox[1]) * 742 / 178.08 == pytest.approx(458)
    assert (r[2] - bg.bbox[0]) * s == pytest.approx(422)
    assert (r[3] - bg.bbox[1]) * 742 / 178.08 == pytest.approx(515)


# ---------------------------------------------------------------- 형 검사(pyright)로 찾은 실제 오류
def test_erase_page_with_extra_small_image_does_not_crash():
    """배경 말고 작은 그림이 더 있는 쪽: erase_page 안의 지역 이름 area(라벨 띠 계산)가 위쪽 area 호출을
    UnboundLocalError로 만들었다 (pyright reportUnboundVariable)."""
    import numpy as np
    import pymupdf

    from app.erase import erase_page

    doc = pymupdf.open(stream=make_card_pdf(), filetype="pdf")
    page = doc[0]
    small = np.full((10, 10, 3), 40, np.uint8)
    page.insert_image(pymupdf.Rect(200, 20, 210, 30), pixmap=pymupdf.Pixmap(pymupdf.csRGB, 10, 10, small.tobytes(), 0))
    r = erase_page(page, template(), seed=0)
    assert r.meta["patches"] is not None


def test_lines_inside_protect_zone_are_dropped_first_when_too_many():
    """보호 영역(카드 번호 ‘A-065’ 같은 읽기 제외 자리) 안의 줄은, 찾은 줄이 원문보다 많을 때 먼저 뺀다 (1.44.3).
    예전에는 크기 차이로 이름표 줄을 대신 빼, 이름표가 지워지지 않고 한글이 카드 번호 기준으로 작게 들어갔다 (일본어 카드 1쪽).
    줄 수가 원문과 같으면 빼지 않는다 (원문에 카드 번호까지 읽은 카드: 일본어 카드 1쪽)."""
    import numpy as np

    from app.erase import _mark_protected_lines
    from app.erase_text import _extra_lines

    zone = np.zeros((300, 1200), bool)
    zone[0:80, 1000:1200] = True  # 오른쪽 위 카드 번호 자리
    number = {"bbox": [1093, 35, 1176, 63], "glyph_h": 28.0}
    label = {"bbox": [383, 191, 862, 279], "glyph_h": 88.0}  # 띠 테두리까지 붙어 크게 잰 이름표
    edge = {"bbox": [900, 10, 1100, 40], "glyph_h": 30.0}  # 보호 영역에 조금만 걸친 줄
    lines = _mark_protected_lines([number, label, edge], zone)
    assert number.get("protected") and not label.get("protected") and not edge.get("protected")
    assert _extra_lines([number, label], ["プレイ時効果"], glyph_px=53.0) == [number]
    assert _extra_lines([number, label], ["A-066", "プレイ時効果"], glyph_px=53.0) == []
    assert _mark_protected_lines(lines, None) is lines


def test_tag_label_must_differ_from_its_surroundings():
    """단색 라벨(분홍 바탕 흰 글자)만 태그 라벨로 지우고 다시 그린다. 어두운 카드의 테두리 라벨은 속이 바탕과 같은
    색이라 라벨로 보지 않는다 (그림 카드: 라벨로 지우고 다시 그려 테두리·글자가 사라지고 빈 칸만 남았다, 1.44.3)."""
    import numpy as np

    from app.erase import label_stands_out

    paper = np.full((80, 200, 3), 235, np.uint8)
    paper[30:50, 60:140] = (186, 95, 100)  # 분홍 단색 라벨
    assert label_stands_out(paper, (60, 30, 140, 50), (186, 95, 100))
    dark = np.full((80, 200, 3), (30, 17, 10), np.uint8)
    dark[28:52, 58:142] = (60, 170, 60)  # 초록 테두리
    dark[30:50, 60:140] = (19, 26, 15)  # 속은 바탕과 같은 어두운 색
    assert not label_stands_out(dark, (60, 30, 140, 50), (19, 26, 15))
    assert label_stands_out(paper[:2, :2], (0, 0, 2, 2), (0, 0, 0))  # 둘레를 잴 수 없으면 예전처럼 라벨
    # 촘촘한 라벨: 이웃 라벨(같은 색)이 둘레를 차지해도 그 상자를 빼고 재면 라벨이다
    tight = np.full((80, 260, 3), 235, np.uint8)
    for x in (20, 84, 148, 212):
        tight[30:50, x:x + 60] = (186, 95, 100)
    boxes = [(x, 30, x + 60, 50) for x in (20, 84, 148, 212)]
    assert label_stands_out(tight, boxes[1], (186, 95, 100), others=[boxes[0], boxes[2]])


def test_plain_tag_region_composes_like_text():
    from app.typeset_compose import _tag_as_text, _tag_entry_as_text

    lay = {"lines": [{"bbox_pt": [0, 0, 1, 1]}]}
    assert _tag_as_text({"tag_plain": True, "tag_labels": [], "text_layout": lay})
    assert not _tag_as_text({"tag_plain": True, "tag_labels": [{"bbox_pt": [0, 0, 1, 1]}], "text_layout": lay})
    assert not _tag_as_text({"tag_labels": [], "text_layout": lay})  # 예전 메타 (tag_plain 없음): 예전처럼
    plain = {"tag_plain": True, "tag_labels": [], "text_layout": lay}
    assert _tag_as_text(plain, {"ko": ["구조물"]}) and not _tag_as_text(plain, {"ko": []})  # 태그 없는 카드는 예전처럼
    assert not _tag_as_text(plain, {"ko": ["", " "]})
    reg = {"text_layout": lay}
    assert _tag_entry_as_text({"ko": ["구조물"], "source": ["構造物"]}, reg) == {"ko": "구조물", "source": "構造物"}
    assert _tag_entry_as_text({"ko": ["가", "나"]}, reg)["ko"] == "가 나"  # 줄이 하나면 한 줄에 띄어
    two = {"text_layout": {"lines": [{}, {}]}}
    assert _tag_entry_as_text({"ko": ["가", "나"]}, two)["ko"] == "가\n나"

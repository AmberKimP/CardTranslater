"""A4에 모으기: 배치(app.print_sheet), 모을 카드 고르기(service.print_a4), 화면 단추·설정 십자선."""

from __future__ import annotations

import json
import os

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import print_sheet as ps  # noqa: E402
from app import service  # noqa: E402

MM = ps.MM
RED, BLUE = (1, 0, 0), (0, 0, 1)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _cards_pdf(path, sizes_mm, rotation=0):
    """쪽마다 위쪽 절반은 빨강, 아래쪽 절반은 파랑인 카드."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as d:
        for w, h in sizes_mm:
            p = d.new_page(width=w * MM, height=h * MM)
            p.draw_rect((0, 0, w * MM, h * MM / 2), color=None, fill=RED)
            p.draw_rect((0, h * MM / 2, w * MM, h * MM), color=None, fill=BLUE)
            if rotation:
                p.set_rotation(rotation)
        d.save(path)
    return path


def _file(group, name, sizes_mm, from_images=None, **settings):
    fd = group / "files" / name
    _cards_pdf(fd / "translated" / "translated.pdf", sizes_mm)
    (fd / "translated" / "report.json").write_text(json.dumps({"pages": list(range(1, len(sizes_mm) + 1))}), encoding="utf-8")
    if from_images:
        settings["from_images"] = from_images
    (fd / "file.json").write_text(json.dumps(settings), encoding="utf-8")
    return fd


def _px(page, x, y):
    pix = page.get_pixmap(dpi=72)
    return pix.pixel(int(x), int(y))


# ---------------------------------------------------------------- 배치
@pytest.mark.parametrize("w,h,per,landscape", [
    (63, 88, 9, False), (63.5, 88.9, 9, False), (62.6, 89.5, 9, False),  # 흔한 카드: 90%를 1% 안에서 넘어도 9장
    (88, 63, 9, True),  # 가로 카드는 가로 종이
    (70, 120, 4, False), (44, 67, 16, False)])
def test_plan_picks_the_page_that_holds_more(w, h, per, landscape):
    g = ps.plan(w * MM, h * MM)
    assert g.per_page == per and (g.page[0] > g.page[1]) == landscape and not g.shrunk
    assert g.cell == (w * MM, h * MM)  # 실제 크기
    x0, y0 = g.origin()
    x1, y1 = g.box(per - 1)[2:]
    assert x1 - x0 <= g.page[0] * .9 * 1.01 + .01 and y1 - y0 <= g.page[1] * .9 * 1.01 + .01
    assert x0 == pytest.approx(g.page[0] - x1) and y0 == pytest.approx(g.page[1] - y1)  # 가운데


def test_plan_shrinks_a_card_bigger_than_the_area():
    g = ps.plan(210 * MM, 297 * MM)
    assert g.shrunk and g.per_page == 1 and g.cell == pytest.approx((189 * MM, 267.3 * MM))


def test_close_sizes_share_one_cell_and_others_go_to_another_sheet(tmp_path):
    src = _cards_pdf(tmp_path / "c.pdf", [(62.2, 88.5), (63.1, 90.1), (44, 67), (62.6, 89.5)])
    r = ps.make_pdf([(src, i) for i in range(4)], tmp_path / "o.pdf")
    assert (r.cards, r.sheets, r.sizes, r.shrunk) == (4, 2, 2, 0)
    with pymupdf.open(r.pdf) as d:
        # 첫 장: 가운뎃값 크기 세 장이 빈틈없이 한 줄
        g = ps.plan(62.6 * MM, 89.5 * MM)
        x0, y0, _x1, y1 = g.box(0)
        x3 = g.box(2)[2]
        row = [_px(d[0], x, y0 + 20) for x in range(int(x0) + 2, int(x3) - 2)]
        assert all(r == 255 and g_ == b < 128 for r, g_, b in row)  # 칸 경계의 번진 픽셀까지, 흰 틈은 없다
        assert _px(d[0], x0 + 20, y1 + 10) == (255, 255, 255)  # 둘째 줄은 비었다


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_cards_keep_their_look_when_the_source_page_is_rotated(tmp_path, rotation):
    src = _cards_pdf(tmp_path / "c.pdf", [(63, 88)], rotation)
    r = ps.make_pdf([(src, 0)], tmp_path / "o.pdf")
    with pymupdf.open(src) as s, pymupdf.open(r.pdf) as d:
        x0, y0, x1, y1 = ps.plan(s[0].rect.width, s[0].rect.height).box(0)
        for fx, fy in ((.1, .1), (.9, .1), (.1, .9), (.9, .9)):
            assert _px(d[0], x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy) == _px(s[0], s[0].rect.width * fx, s[0].rect.height * fy)


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_rotated_page_with_a_crop_box_keeps_its_look(tmp_path, rotation):
    raw, src = _cards_pdf(tmp_path / "raw.pdf", [(63, 88)], rotation), tmp_path / "c.pdf"
    with pymupdf.open(raw) as d:
        d.xref_set_key(d[0].xref, "CropBox", "[10 60 150 240]")
        d.save(src)
    r = ps.make_pdf([(src, 0)], tmp_path / "o.pdf")
    with pymupdf.open(src) as s, pymupdf.open(r.pdf) as d:
        w, h = s[0].rect.width, s[0].rect.height
        x0, y0, x1, y1 = ps.plan(w, h).box(0)
        for fx in (.05, .35, .65, .95):
            for fy in (.05, .35, .65, .95):
                assert _px(d[0], x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy) == _px(s[0], w * fx, h * fy)


def test_pages_are_a4_and_ask_for_actual_size(tmp_path):
    src = _cards_pdf(tmp_path / "c.pdf", [(63, 88)] * 10)
    r = ps.make_pdf([(src, i) for i in range(10)], tmp_path / "o.pdf")
    assert r.sheets == 2
    with pymupdf.open(r.pdf) as d:
        assert all((p.rect.width, p.rect.height) == pytest.approx(ps.A4, abs=.01) for p in d)
        assert "PrintScaling/None" in d.xref_get_key(d.pdf_catalog(), "ViewerPreferences")[1].replace(" ", "")


def test_crosshair_marks_only_corners_of_placed_cards(tmp_path):
    g = ps.plan(63 * MM, 88 * MM)
    assert len(ps.cross_points(g, 1)) == 4 and len(ps.cross_points(g, 9)) == 16
    assert len(ps.cross_points(g, 4)) == 10  # 첫 줄 셋 + 둘째 줄 하나
    src = _cards_pdf(tmp_path / "c.pdf", [(63, 88)])
    off = ps.make_pdf([(src, 0)], tmp_path / "off.pdf")
    on = ps.make_pdf([(src, 0)], tmp_path / "on.pdf", crosshair=True)
    with pymupdf.open(off.pdf) as a, pymupdf.open(on.pdf) as b:
        assert not a[0].get_drawings()[2:]  # 카드의 두 사각형뿐
        lines = [it for dr in b[0].get_drawings() for it in dr["items"] if it[0] == "l"]
        assert len(lines) == 4 * 2 * 2  # 모서리 4 × 선 2 × (흰 선·검은 선)


def test_cancel_and_failure_keep_the_old_file(tmp_path):
    src = _cards_pdf(tmp_path / "c.pdf", [(63, 88)])
    out = tmp_path / "o.pdf"
    out.write_bytes(b"old")
    c = service.CancelToken()
    c.cancel()
    with pytest.raises(service.Cancelled):
        ps.make_pdf([(src, 0)], out, cancel=c)
    assert out.read_bytes() == b"old" and sorted(p.name for p in tmp_path.iterdir()) == ["c.pdf", "o.pdf"]


# ---------------------------------------------------------------- 모을 카드
def _sheets(*counts):
    return {"files": ["a.png"], "cols": 1, "rows": 1, "sheets": [{"file": "a.png", "boxes": [[0, 0, 1, 1]] * n} for n in counts]}


def test_only_cards_added_one_per_sheet_are_collected(tmp_path):
    g = tmp_path / "그룹"
    pdf = _file(g, "pdf", [(63, 88)] * 3, exclude_pages=[2])
    single = _file(g, "single", [(63, 88)] * 2, _sheets(1, 1))
    mixed = _file(g, "mixed", [(63, 88)] * 6, _sheets(1, 4, 1))
    old_grid = _file(g, "old", [(63, 88)] * 9, {"files": ["a.png"], "cols": 3, "rows": 3})
    assert [i for _p, i in service.printable_cards(pdf)[0]] == [0, 2]  # 뺀 쪽은 모으지 않는다
    assert len(service.printable_cards(single)[0]) == 2
    cards, skipped, _unused = service.printable_cards(mixed)
    assert [i for _p, i in cards] == [0, 5] and skipped == 4
    assert service.printable_cards(old_grid) == ([], 9, False)
    assert service.printable_cards(g / "files" / "none") == ([], 0, False)
    r = service.print_a4([pdf, single, mixed, old_grid])
    assert (r.cards, r.sheets, r.skipped) == (6, 1, 13) and r.pdf == g / "print" / "그룹_전체_A4.pdf" and r.pdf.exists()
    assert service.print_a4([pdf]).pdf.name == "pdf_A4.pdf"
    none = service.print_a4([old_grid])
    assert none.pdf is None and none.skipped == 9


def test_newer_edited_pdf_is_used(tmp_path):
    fd = _file(tmp_path / "g", "a", [(63, 88)] * 2, _sheets(1, 1))
    t = fd / "translated" / "translated.pdf"
    e = _cards_pdf(fd / "edited" / "edited.pdf", [(63, 88)] * 2)
    os.utime(t, (1000, 1000))
    assert {p for p, _i in service.printable_cards(fd)[0]} == {e}
    os.utime(t, (e.stat().st_mtime + 10,) * 2)  # 그 뒤에 한글을 다시 넣었다
    assert {p for p, _i in service.printable_cards(fd)[0]} == {t}
    os.utime(t, (1000, 1000))
    _cards_pdf(e, [(63, 88)])  # 쪽 수가 달라졌다: 한글 넣기 결과를 쓰고 알린다
    assert {p for p, _i in service.printable_cards(fd)[0]} == {t} and service.print_a4([fd]).edited_unused == ["a"]
    e.write_bytes(b"")  # 깨진 파일
    assert service.print_a4([fd]).edited_unused == ["a"]


def test_text_added_as_annotation_is_printed(tmp_path):
    """다른 프로그램이 주석(FreeText)으로 고친 글도 A4에 나온다."""
    src = _cards_pdf(tmp_path / "c.pdf", [(63, 88)])
    with pymupdf.open(src) as d:
        d[0].add_freetext_annot((10, 10, 160, 60), "HELLO", fontsize=30, text_color=(0, 0, 0), fill_color=(0, 1, 0)).update()
        d.saveIncr()
    before = src.read_bytes()
    with pymupdf.open(ps.make_pdf([(src, 0)], tmp_path / "o.pdf").pdf) as d:
        x, y = ps.plan(63 * MM, 88 * MM).origin()
        assert _px(d[0], x + 150, y + 50) == (0, 255, 0)
    assert src.read_bytes() == before


def test_size_groups_never_span_more_than_three_percent():
    for order in ([63, 61.2, 64.8, 64.8], [61.2, 64.8, 63], [64.8, 61.2, 63]):
        sizes = [(w * MM, 88 * MM) for w in order]
        for g in ps.by_size(sizes):
            w = [sizes[i][0] for i in g]
            assert max(w) <= min(w) * 1.03001


def test_moved_array_cards_stay_out_after_the_original_file_is_deleted(tmp_path):
    a = _file(tmp_path / "a", "f", [(63, 88)] * 3, _sheets(2, 1))
    b = _file(tmp_path / "b", "f", [(63, 88)] * 3, pages_in_groups={"a": [1]})
    service.keep_array_pages(a, b)  # 쪽을 옮길 때 (move_pages_to_group)
    cards, skipped, _unused = service.printable_cards(b)  # 원래 파일과 이어지지 않는 상태 = 지운 것과 같다
    assert [i for _p, i in cards] == [2] and skipped == 2
    old = _file(tmp_path / "a", "old", [(63, 88)] * 4, {"files": ["a.png"], "cols": 2, "rows": 2})
    service.keep_array_pages(old, b)
    assert service.printable_cards(b)[:2] == ([], 3)


def test_open_pdf_is_reported_and_kept(tmp_path, monkeypatch):
    fd = _file(tmp_path / "g", "a", [(63, 88)])
    out = service.print_a4([fd]).pdf
    before = out.read_bytes()

    def locked(*_a):
        raise PermissionError(13, "사용 중")
    monkeypatch.setattr(ps.os, "replace", locked)
    with pytest.raises(service.ResultLockedError, match=service.ResultLockedError.MARK):
        service.print_a4([fd])
    assert out.read_bytes() == before and [p.name for p in out.parent.iterdir()] == [out.name]


# ---------------------------------------------------------------- 화면
def test_settings_dialog_saves_crosshair_and_print_uses_it(qapp, tmp_path):
    from app.qt.dialogs import SettingsDialog

    fd = _file(tmp_path / "g", "a", [(63, 88)])

    def lines():
        with pymupdf.open(service.print_a4([fd]).pdf) as d:
            return sum(it[0] == "l" for dr in d[0].get_drawings() for it in dr["items"])
    d = SettingsDialog()
    assert not d.print_cross.isChecked() and lines() == 0
    d.print_cross.setChecked(True)
    d.accept()
    assert service.get_settings().print_crosshair is True and lines() == 16
    assert SettingsDialog().print_cross.isChecked()


def test_project_button_collects_cards_into_a4(qapp, tmp_path, monkeypatch):
    from app.qt import results, worker
    from app.qt.main import MainWindow
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    ran, shown = [], []
    monkeypatch.setattr(worker, "run_with_dialog", lambda parent, title, job, done, failed=None, **k: ran.append((job, done)))
    monkeypatch.setattr(results.QMessageBox, "exec", lambda self: shown.append((self.text(), self.informativeText())))
    page.step_buttons["print"].click()
    assert len(ran) == 1
    job, done = ran[0]
    r = job.fn(*job.args, **job.kwargs)
    assert r.cards == 2 and r.pdf.parent == fd.parent.parent / "print"
    done(r)
    assert "카드 2장" in shown[0][0] and "실제 크기" in shown[0][0] and shown[0][1] == ""
    # 한 장에 여러 카드인 파일뿐이면 만들지 않고 알린다
    s = json.loads((fd / "file.json").read_text(encoding="utf-8")) if (fd / "file.json").exists() else {}
    (fd / "file.json").write_text(json.dumps({**s, "from_images": _sheets(2)}), encoding="utf-8")
    told = []
    monkeypatch.setattr(results.QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    page.step_buttons["print"].click()
    job, done = ran[1]
    done(job.fn(*job.args, **job.kwargs))
    assert len(shown) == 1 and "원래 배열 이미지" in told[0]

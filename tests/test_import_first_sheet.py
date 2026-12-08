"""파일 넣기: 첫 시트만 먼저 넣고 나머지는 뒤에서 붙인다 (service.append_images), 첫 쪽만 그리기, 해상도 표시."""
from __future__ import annotations

from app import service, workspace
from app.progress import CancelToken


def test_pdf_sheet_images_renders_only_chosen_pages(tmp_path):
    from tests.test_images import _grid_pdf

    pdf = _grid_pdf(tmp_path / "in" / "s.pdf", pages=3)
    one = service.pdf_sheet_images(pdf, tmp_path / "o", pages=[1])
    assert [p.name for p in one] == ["s_p001.png"] and len(list((tmp_path / "o").glob("*.png"))) == 1
    rest = service.pdf_sheet_images(pdf, tmp_path / "o", pages=[2, 3])
    assert [p.name for p in rest] == ["s_p002.png", "s_p003.png"]


def test_first_sheet_then_append_equals_adding_all(tmp_path):
    from tests.test_images import _grid_pdf

    pdf = _grid_pdf(tmp_path / "in" / "s.pdf", pages=3)
    sheets = service.pdf_sheet_images(pdf, tmp_path / "png")
    a, _ = workspace.create_project("a", "G", root=tmp_path / "a")
    b, _ = workspace.create_project("b", "G", root=tmp_path / "b")
    whole = service.add_images(a.dir, sheets, "카드", cols=3, rows=2, name="s", new_group=True, origin_pdf=pdf)
    first = service.add_images(b.dir, sheets[:1], "카드", cols=3, rows=2, name="s", new_group=True, origin_pdf=pdf)
    seen = []
    more = service.append_images(first.file_dir, sheets[1:], cols=3, rows=2, progress=seen.append)
    assert first.pages + more.pages == whole.pages == service.page_count(first.file_dir)
    fa = workspace.file_settings(whole.file_dir)["from_images"]
    fb = workspace.file_settings(first.file_dir)["from_images"]
    assert fa["files"] == fb["files"] and fa["sheets"] == fb["sheets"] and fb["pdf"] == "s.pdf"
    assert sorted(p.name for p in (first.file_dir / "source" / "images").iterdir()) == \
        sorted(p.name for p in (whole.file_dir / "source" / "images").iterdir())
    assert seen and seen[-1].done == seen[-1].total == 2


def test_append_cancelled_adds_nothing(tmp_path):
    import pytest

    from tests.test_images import _grid_pdf

    pdf = _grid_pdf(tmp_path / "in" / "s.pdf", pages=2)
    sheets = service.pdf_sheet_images(pdf, tmp_path / "png")
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    first = service.add_images(info.dir, sheets[:1], "카드", cols=3, rows=2, name="s", new_group=True)
    n = service.page_count(first.file_dir)
    tok = CancelToken()
    tok.cancel()
    with pytest.raises(service.Cancelled):
        service.append_images(first.file_dir, sheets[1:], cols=3, rows=2, cancel=tok)
    assert service.page_count(first.file_dir) == n
    assert len(workspace.file_settings(first.file_dir)["from_images"]["sheets"]) == 1


def test_file_dpi_reports_scan_and_image_resolution(tmp_path):
    from PIL import Image

    from tests.test_images import _grid_pdf

    png = tmp_path / "a.png"
    Image.new("RGB", (100, 100), "white").save(png, dpi=(400, 400))
    dpi, n = service.file_dpi(png)
    assert round(dpi) == 400 and n == 1
    pdf = _grid_pdf(tmp_path / "in" / "s.pdf", pages=2)
    dpi, n = service.file_dpi(pdf)
    assert n == 2 and (dpi is None or dpi > 0)


# ---------------------------------------------------------------- 화면: 0D 미리 보기는 첫 쪽만, 0F 미리보기는 넣기를 기다림
def _qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_cut_preview_renders_only_first_pdf_page(tmp_path, monkeypatch):
    _qapp()
    from app.qt import cut_preview
    from app.qt.dialogs import AddFilesDialog
    from tests.test_images import _grid_pdf

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    pdf = _grid_pdf(tmp_path / "in" / "s.pdf", pages=3)
    dlg = AddFilesDialog(info.dir, files=[str(pdf)])
    assert "3쪽" in dlg.files.item(0).text()  # 해상도·쪽 수 표시
    dlg.r_grid.setChecked(True)
    dlg.cols.setValue(3)
    dlg.rows.setValue(2)
    asked = []
    real = service.pdf_sheet_images
    monkeypatch.setattr(service, "pdf_sheet_images", lambda *a, **k: (asked.append(k.get("pages")), real(*a, **k))[1])
    monkeypatch.setattr(cut_preview.CutPreviewDialog, "exec", lambda self: 0)
    dlg.preview()
    assert asked == [[1]]  # 첫 쪽만 그린다
    assert len(dlg.pdf_pages(str(pdf))) == 3 and asked[-1] == [2, 3]  # 모든 쪽이 필요하면 나머지만 더 그린다
    dlg.finished.emit(0)


def test_region_editor_preview_waits_for_background_import(tmp_path):
    import threading

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog

    _qapp()
    from pathlib import Path

    from app.qt import bg_import
    from app.qt.region_editor import RegionEditor
    from tests.test_images import _grid_pdf

    pdf = _grid_pdf(tmp_path / "in" / "s.pdf", pages=3)
    sheets = service.pdf_sheet_images(pdf, tmp_path / "png")
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    first = service.add_images(info.dir, sheets[:1], "카드", cols=3, rows=2, name="s", new_group=True)
    go = threading.Event()

    def rest(progress, cancel):
        go.wait(20)
        return service.append_images(first.file_dir, sheets[1:], cols=3, rows=2, progress=progress).pages

    run = bg_import.start(first.file_dir, rest)
    g = service.project_overview(info.dir)["groups"][0]
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.show()
    assert ed.page_spin.maximum() == 6  # 첫 시트 카드만

    # 기다리다 닫으면 미리보기를 켜지 않는다 (넣기는 계속)
    def close_wait():
        box = next(w for w in QApplication.topLevelWidgets() if isinstance(w, QProgressDialog) and w.isVisible())
        box.cancel()
    QTimer.singleShot(100, close_wait)
    ed.preview_btn.setChecked(True)
    assert not ed.preview_btn.isChecked() and not run.done

    # 다시 누르면 끝날 때까지 진행 창, 끝나면 늘어난 쪽으로 미리보기
    QTimer.singleShot(100, go.set)
    ed.preview_btn.setChecked(True)
    assert bg_import.wait(run) and run.ok
    QApplication.processEvents()
    assert ed.preview_btn.isChecked() and ed.page_spin.maximum() == 18 and len(ed.preview.pages) == 18
    ed.dirty = False
    ed.close()


def test_second_pdf_is_added_when_first_is_already_in_group(tmp_path):
    """첫 PDF가 이미 그룹에 있어 아무것도 넣지 못해도 다음 PDF는 넣는다 (예전에는 말없이 빠졌다)."""
    _qapp()
    from app.qt import bg_import
    from app.qt.dialogs import AddFilesDialog
    from tests.test_images import _grid_pdf

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    a = _grid_pdf(tmp_path / "in" / "a.pdf", pages=1)
    b = _grid_pdf(tmp_path / "in" / "b.pdf", pages=2)
    service.add_images(info.dir, service.pdf_sheet_images(a, tmp_path / "png"), "카드", cols=3, rows=2,
                       name="a", new_group=True)
    dlg = AddFilesDialog(info.dir, files=[str(a), str(b)])
    dlg.r_grid.setChecked(True)
    dlg.cols.setValue(3)
    dlg.rows.setValue(2)
    dlg.r_exist.setChecked(True)
    dlg.accept()
    assert len(dlg.result_info["added"]) == 1 and "b.pdf: 첫 시트 카드 6장" in dlg.result_info["warnings"][0]
    run = dlg.result_info["background"]
    assert bg_import.wait(run) and run.ok, run.message
    files = service.project_overview(info.dir)["groups"][0]["files"]
    assert sorted(f["pages"] for f in files) == [6, 12]


def test_one_page_pdf_starts_no_background_job(tmp_path):
    _qapp()
    from app.qt.dialogs import AddFilesDialog
    from tests.test_images import _grid_pdf

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    a = _grid_pdf(tmp_path / "in" / "a.pdf", pages=1)
    dlg = AddFilesDialog(info.dir, files=[str(a)])
    dlg.r_grid.setChecked(True)
    dlg.cols.setValue(3)
    dlg.rows.setValue(2)
    dlg.new_name.setText("카드")
    dlg.accept()
    assert dlg.result_info["added"] and dlg.result_info["background"] is None
    dlg.finished.emit(0)

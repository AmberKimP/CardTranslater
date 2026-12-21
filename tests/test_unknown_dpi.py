"""해상도 정보가 없는 그림: 300이라고 적지 않고 ‘알 수 없음’으로 두며, 실제 카드 크기(mm)로 해상도를 구한다."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageDraw

from app import images, service, workspace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
MM = (390 * 25.4 / 200, 510 * 25.4 / 200)  # 390×510px 카드를 200dpi로 스캔했을 때의 실제 크기


def _sheet(path: Path, dpi=None, shrink: int = 0) -> Path:
    im = Image.new("RGB", (900 - shrink, 600), "white")
    d = ImageDraw.Draw(im)
    for x in (30, 480 - shrink):
        d.rectangle([x, 30, x + 389, 539], fill=(200, 60, 60))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, **({"dpi": (dpi, dpi)} if dpi else {}))
    return path


def _add(tmp_path, dpi=None, **kw):
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    r = service.add_images(info.dir, [_sheet(tmp_path / "in" / "s.png", dpi)], "A", cols=2, rows=1, new_group=True, **kw)
    return info, r.file_dir


def _sheets(fd: Path) -> list[dict]:
    return json.loads((fd / "file.json").read_text(encoding="utf-8"))["from_images"]["sheets"]


def _overview_file(info) -> dict:
    return service.project_overview(info.dir)["groups"][0]["files"][0]


@pytest.mark.parametrize("tag, want", [(None, None), (72, None), (96, None), (150, 150), (300, 300), (600, 600)])
def test_known_dpi_trusts_only_real_scan_values(tmp_path, tag, want):
    p = _sheet(tmp_path / "a.png", tag)
    got = images.known_dpi(p)
    assert got is None if want is None else got == pytest.approx(want, abs=1)
    assert service.file_dpi(p)[0] == got
    if tag == 96:
        assert images.known_dpi(p, from_pdf=True) == pytest.approx(96, abs=1)  # PDF 쪽을 그린 그림은 우리가 적은 값


def test_unknown_dpi_is_not_written_as_300(tmp_path):
    info, fd = _add(tmp_path)
    s = _sheets(fd)[0]
    assert s["dpi"] is None and s["dpi_known"] is False
    f = _overview_file(info)
    assert f["dpi"] is None and f["dpi_unknown"] is True
    out = images.compose_sheets(_sheets(fd), fd / "source" / "images", next((fd / "source").glob("*.pdf")), [1, 2],
                                tmp_path / "out")
    assert "dpi" not in Image.open(out[0]).info  # 결과 이미지에도 해상도를 지어내지 않는다


def test_card_size_gives_dpi_page_size_and_output_tag(tmp_path):
    src = _sheet(tmp_path / "in" / "s.png")
    dpis, notes = service.card_size_dpis([src], MM, 2, 1)
    assert not notes and dpis[str(src)] == pytest.approx(200, abs=2)
    info, fd = _add(tmp_path, dpis=dpis)
    assert _sheets(fd)[0]["dpi_known"] and _overview_file(info)["dpi"] == pytest.approx(200, abs=2)
    pdf = next((fd / "source").glob("*.pdf"))
    with pymupdf.open(pdf) as doc:  # 쪽 크기 = 실제 카드 크기
        assert doc[0].rect.width * 25.4 / 72 == pytest.approx(MM[0], rel=0.02)
        assert doc[0].rect.height * 25.4 / 72 == pytest.approx(MM[1], rel=0.02)
    out = images.compose_sheets(_sheets(fd), fd / "source" / "images", pdf, [1, 2], tmp_path / "out")
    assert Image.open(out[0]).info["dpi"][0] == pytest.approx(200, abs=2)
    assert not service.recut_check(fd).changed  # 알려 준 해상도는 다시 자를 때도 남는다


def test_wrong_card_size_is_refused(tmp_path):
    src = _sheet(tmp_path / "s.png")
    with pytest.raises(ValueError, match="바꿔 넣지"):
        service.card_size_dpis([src], (MM[1], MM[0]), 2, 1)
    with pytest.raises(ValueError, match="mm로"):
        service.card_size_dpis([src], (MM[0] / 100, MM[1] / 100), 2, 1)


def test_similar_images_share_one_dpi(tmp_path):
    a, b = _sheet(tmp_path / "a.png"), _sheet(tmp_path / "b.png", shrink=20)
    dpis, _ = service.card_size_dpis([a, b], MM, 2, 1)
    assert dpis[str(a)] == dpis[str(b)]


def test_append_keeps_given_dpi(tmp_path):
    a, b = _sheet(tmp_path / "in" / "s.png"), _sheet(tmp_path / "in" / "t.png")
    dpis, _ = service.card_size_dpis([a, b], MM, 2, 1)
    _info, fd = _add(tmp_path, dpis=dpis)
    service.append_images(fd, [b], cols=2, rows=1, dpis=dpis)
    assert [s["dpi"] for s in _sheets(fd)] == [dpis[str(a)]] * 2


def _as_old_version(fd: Path, card_mm=None) -> None:
    """1.61까지의 file.json: 모르는 해상도도 300으로 적었다."""
    data = json.loads((fd / "file.json").read_text(encoding="utf-8"))
    for s in data["from_images"]["sheets"]:
        s.pop("dpi_known")
        s["dpi"] = 300
    if card_mm:
        data["from_images"]["card_mm"] = list(card_mm)
    (fd / "file.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_old_file_shows_unknown_and_recut_with_card_size_fixes_it(tmp_path):
    info, fd = _add(tmp_path)
    _as_old_version(fd, card_mm=(33.0, 43.2))  # 300dpi로 보고 정한 크기는 실제 크기가 아니다
    assert _overview_file(info)["dpi_unknown"] is True
    chk = service.recut_check(fd)
    assert chk.can and chk.dpi is None and chk.new_dpi is None and chk.card_mm is None and not chk.changed
    chk = service.recut_check(fd, card_mm=MM)
    assert chk.changed and chk.new_dpi == pytest.approx(200, abs=2) and chk.moved_px == 0  # 자른 자리는 그대로
    res = service.recut_file(fd, chk)
    assert _sheets(res.file_dir)[0]["dpi"] == pytest.approx(200, abs=2)
    f = _overview_file(info)
    assert f["dpi"] == pytest.approx(200, abs=2) and f["dpi_unknown"] is False
    again = service.recut_check(res.file_dir, card_mm=(MM[0] * 2, MM[1] * 2))  # 잘못 넣은 크기를 다시 고칠 수 있다
    assert again.new_dpi == pytest.approx(100, abs=2)


def test_old_file_with_dpi_tag_stays_known(tmp_path):
    info, fd = _add(tmp_path, dpi=300)
    _as_old_version(fd)
    f = _overview_file(info)
    assert not f["dpi_unknown"] and round(f["dpi"]) == 300


def test_low_dpi_from_card_size_is_upscaled(tmp_path):
    """이번 문제: 해상도 정보가 없는 낮은 해상도 그림도 카드 크기를 알려 주면 키우기 대상이 된다."""
    from app import upscale

    src = _sheet(tmp_path / "in" / "s.png")
    info, _fd = _add(tmp_path, dpis=service.card_size_dpis([src], MM, 2, 1)[0])
    assert upscale.needs_upscale(_overview_file(info)["dpi"])


# ---------------------------------------------------------------- 화면
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_card_size_dialog_calculates_refuses_and_allows_unknown(qapp, tmp_path):
    from app.qt.card_size_dialog import CardSizeDialog

    src = str(_sheet(tmp_path / "s.png"))
    dlg = CardSizeDialog([src], 2, 1)
    assert "알 수 없음" in dlg.result_text.text() and "300" not in dlg.result_text.text() and not dlg.ok.isEnabled()
    dlg.w_mm.setValue(MM[1])
    dlg.h_mm.setValue(MM[0])
    assert "바꿔 넣지" in dlg.result_text.text() and not dlg.ok.isEnabled()
    dlg.w_mm.setValue(MM[0])
    dlg.h_mm.setValue(MM[1])
    assert dlg.ok.isEnabled() and "dpi" in dlg.result_text.text()
    dlg.ok.click()
    assert dlg.result() == dlg.DialogCode.Accepted and dlg.dpis[src] == pytest.approx(200, abs=2)
    other = CardSizeDialog([src], 2, 1)
    other.b_unknown.click()
    assert other.result() == other.DialogCode.Accepted and other.dpis == {}


def test_card_size_is_worked_out_off_the_ui_thread(qapp, tmp_path, monkeypatch):
    """사진이 많으면 오래 걸린다: 해상도 구하기는 작업 스레드에서, 맞지 않는 크기의 오류는 창에 보인다."""
    import threading

    from app.qt.card_size_dialog import CardSizeDialog

    src = str(_sheet(tmp_path / "s.png"))
    seen = []
    real = service.card_size_dpis

    def spy(*a, **k):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(*a, **k)

    monkeypatch.setattr(service, "card_size_dpis", spy)
    dlg = CardSizeDialog([src], 2, 1)
    dlg.w_mm.setValue(MM[0])
    dlg.h_mm.setValue(MM[1])
    dlg.ok.click()
    assert seen == [False] and dlg.result() == dlg.DialogCode.Accepted

    def bad(*a, **k):
        raise ValueError("크기가 맞지 않음")

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from app.qt import worker

    tries = []

    def slow(*a, **k):  # 기다리는 동안 Esc·닫기를 눌러도 진행 창이 닫히지 않는다
        import time

        time.sleep(0.4)
        return real(*a, **k)

    def poke():
        w = next(w for w in QApplication.topLevelWidgets() if isinstance(w, worker._StayingProgress) and w.isVisible())
        w.reject()
        w.close()
        tries.append(w.isVisible())

    monkeypatch.setattr(service, "card_size_dpis", slow)
    dlg = CardSizeDialog([src], 2, 1)
    dlg.w_mm.setValue(MM[0])
    dlg.h_mm.setValue(MM[1])
    QTimer.singleShot(100, poke)
    dlg.ok.click()
    assert tries == [True] and dlg.result() == dlg.DialogCode.Accepted

    monkeypatch.setattr(service, "card_size_dpis", bad)
    dlg = CardSizeDialog([src], 2, 1)
    dlg.w_mm.setValue(MM[0])
    dlg.h_mm.setValue(MM[1])
    dlg.ok.click()
    assert dlg.result() != dlg.DialogCode.Accepted and dlg.result_text.text() == "크기가 맞지 않음"


def test_add_files_asks_size_once_and_cancel_adds_nothing(qapp, tmp_path, monkeypatch):
    from app.qt import card_size_dialog, dialogs

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    src = str(_sheet(tmp_path / "in" / "s.png"))
    dlg = dialogs.AddFilesDialog(info.dir, files=[src])
    assert "해상도 알 수 없음" in dlg.files.item(0).text()
    dlg.r_grid.setChecked(True)
    dlg.cols.setValue(2)
    dlg.rows.setValue(1)
    asked = []
    low = []
    monkeypatch.setattr(dialogs, "ask_choice", lambda *a, **k: low.append(a[2]) or 1)

    def cancelled(self):
        asked.append(self.files)
        return 0

    monkeypatch.setattr(card_size_dialog.CardSizeDialog, "exec", cancelled)
    dlg.accept()
    assert asked == [[src]] and dlg.result_info is None and not workspace.file_dirs(info)

    def sized(self):
        self.w_mm.setValue(MM[0])
        self.h_mm.setValue(MM[1])
        self.accept()
        return self.result()

    monkeypatch.setattr(card_size_dialog.CardSizeDialog, "exec", sized)
    dlg.accept()
    assert dlg.result_info and _overview_file(info)["dpi"] == pytest.approx(200, abs=2)
    assert len(low) == 1 and "(200dpi)" in low[0]  # 계산한 해상도가 낮으면 키울지도 묻는다


def test_preview_size_is_reused_without_asking(qapp, tmp_path, monkeypatch):
    from app.qt import card_size_dialog, dialogs

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    src = str(_sheet(tmp_path / "in" / "s.png"))
    dlg = dialogs.AddFilesDialog(info.dir, files=[src])
    dlg.r_grid.setChecked(True)
    dlg.cols.setValue(2)
    dlg.rows.setValue(1)
    dlg.card_mm = (round(MM[0], 1), round(MM[1], 1))
    auto = images.cut_sheet(src, 2, 1).boxes
    monkeypatch.setattr(card_size_dialog.CardSizeDialog, "exec", lambda self: pytest.fail("또 묻지 않는다"))
    monkeypatch.setattr(dialogs, "ask_choice", lambda *a, **k: 1)
    dlg.accept()
    assert _sheets(workspace.file_dirs(info)[0])[0]["boxes"] == [list(b) for b in auto]
    assert _overview_file(info)["dpi"] == pytest.approx(200, abs=2)


def test_preview_shows_unknown_then_dpi_from_size(qapp, tmp_path, monkeypatch):
    from app.qt import cut_preview

    problems = []
    monkeypatch.setattr(cut_preview, "show_problem", lambda *a, **k: problems.append(a[1]))
    dlg = cut_preview.CutPreviewDialog(_sheet(tmp_path / "s.png"), 2, 1)
    assert "알 수 없음" in dlg.px.text() and "300" not in dlg.px.text() and dlg.w_mm.text() == "모름"
    dlg.w_mm.setValue(MM[0])
    dlg.find_with_size()  # 세로를 안 넣음
    assert problems == ["카드 크기를 넣으세요"] and dlg.chosen_mm() is None
    dlg.h_mm.setValue(MM[1])
    dlg.find_with_size()
    assert dlg.chosen_mm() == (round(MM[0], 1), round(MM[1], 1)) and "200dpi" in dlg.px.text()
    assert "카드 자리는 그대로" in dlg.note.text()
    dlg.find_auto()
    assert dlg.chosen_mm() is None and "알 수 없음" in dlg.px.text()


def test_file_list_cell_says_unknown(qapp):
    from app.qt.main import ProjectPage

    text, tip = ProjectPage._dpi_cell(None, True, True)
    assert text == "알 수 없음" and "다시 자르기" in tip


def _odd(path: Path) -> Path:
    """크기도 카드 비율도 다른 시트 (같은 카드 크기가 맞지 않는다)."""
    im = Image.new("RGB", (1500, 500), "white")
    d = ImageDraw.Draw(im)
    for x in (30, 780):
        d.rectangle([x, 30, x + 689, 469], fill=(60, 60, 200))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def test_answer_in_dialog_replaces_unfitting_preview_size(qapp, tmp_path, monkeypatch):
    from app.qt import card_size_dialog, dialogs

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    odd, src = str(_odd(tmp_path / "in" / "a.png")), str(_sheet(tmp_path / "in" / "b.png"))
    dlg = dialogs.AddFilesDialog(info.dir, files=[odd, src])
    dlg.r_grid.setChecked(True)
    dlg.cols.setValue(2)
    dlg.rows.setValue(1)
    dlg.card_mm = (round(MM[0], 1), round(MM[1], 1))  # b에서 정한 크기: 첫 그림 a와 맞지 않는다
    monkeypatch.setattr(card_size_dialog.CardSizeDialog, "exec", lambda self: (self.b_unknown.click(), 1)[1])
    seen = {}
    monkeypatch.setattr(dialogs.AddFilesDialog, "_start_rest", lambda self, *a: seen.update(card_mm=a[5], dpis=a[6]))
    dlg.accept()
    assert seen == {"card_mm": None, "dpis": {}}
    assert "card_mm" not in json.loads((workspace.file_dirs(info)[0] / "file.json").read_text(encoding="utf-8"))["from_images"]


def test_recut_keeps_known_dpi_of_image_that_does_not_fit(tmp_path):
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    a, b = _sheet(tmp_path / "in" / "a.png"), _odd(tmp_path / "in" / "b.png")
    fd = service.add_images(info.dir, [a, b], "A", cols=2, rows=1, new_group=True,
                            dpis={str(a): 150.0, str(b): 180.0}).file_dir
    chk = service.recut_check(fd, card_mm=MM)
    assert chk.dpis["a.png"] == pytest.approx(200, abs=2) and chk.dpis["b.png"] == 180.0
    assert len(chk.notes) == 1 and "b.png" in chk.notes[0] and "그대로" in chk.notes[0]


def test_same_named_images_keep_their_own_layout(tmp_path):
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    a, b = _sheet(tmp_path / "front" / "1.png"), _sheet(tmp_path / "back" / "1.png", shrink=20)
    fd = service.add_images(info.dir, [a, b], "A", cols=2, rows=1, new_group=True,
                            dpis={str(a): 200.0, str(b): 180.0}).file_dir
    assert [(s["file"], s["dpi"]) for s in _sheets(fd)] == [("1.png", 200.0), ("1_2.png", 180.0)]
    assert service.recut_check(fd).dpis == {"1.png": 200.0, "1_2.png": 180.0}
    data = json.loads((fd / "file.json").read_text(encoding="utf-8"))  # 1.62 전: 시트에 원래 그림 이름을 적었다
    for s in data["from_images"]["sheets"]:
        s["file"] = "1.png"
    workspace.write_file_settings(fd, data)
    chk = service.recut_check(fd)
    assert chk.dpis == {"1.png": 200.0, "1_2.png": 180.0} and not chk.changed


def test_moved_pages_stay_unknown_without_the_original(tmp_path):
    info, fd = _add(tmp_path)
    target = service.move_pages_to_group(fd, [2], "B", new_group=True)
    service.delete_file(fd)
    f = next(f for g in service.project_overview(info.dir)["groups"] for f in g["files"] if f["dir"] == target)
    assert f["dpi_unknown"] and f["dpi"] is None


def test_moved_pages_learn_the_resolution_set_later_on_the_original(tmp_path):
    """옮긴 쪽에 남긴 ‘모름’ 표시가 원래 파일에서 해상도를 정한 뒤에도 남아 있던 것."""
    info, fd = _add(tmp_path)
    target = service.move_pages_to_group(fd, [2], "B", new_group=True)

    def moved():
        return next(f for g in service.project_overview(info.dir)["groups"] for f in g["files"] if f["dir"] == target)

    assert moved()["dpi_unknown"]
    data = json.loads((fd / "file.json").read_text(encoding="utf-8"))  # 원래 파일의 해상도를 나중에 알게 됨
    for s in data["from_images"]["sheets"]:
        s["dpi"], s["dpi_known"] = 200.0, True
    workspace.write_file_settings(fd, data)
    assert not moved()["dpi_unknown"]


def test_single_card_dialog_warns_about_margins(qapp, tmp_path):
    from app.qt.card_size_dialog import CardSizeDialog

    p = tmp_path / "a4.png"
    Image.new("RGB", (2480, 3508), "white").save(p)
    dlg = CardSizeDialog([str(p)])
    dlg.w_mm.setValue(63)
    dlg.h_mm.setValue(88)
    assert "드문 값" in dlg.result_text.text()

"""PySide6 화면 (화면 없이 offscreen으로). 실제 모델 호출 없음."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEventLoop, QPointF, QRectF, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import service, workspace  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(tmp_path / "settings.json"))


def _pdf(path: Path, pages: int = 3) -> Path:
    import pymupdf

    doc = pymupdf.open()
    for i in range(pages):
        pg = doc.new_page(width=250, height=180)
        pg.insert_text((30, 140), f"card {i + 1}", fontsize=10)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


def _project(tmp_path):
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    service.add_files(info.dir, [_pdf(tmp_path / "in" / "cards.pdf")], "카드", new_group=True)
    return info


def test_settings_roundtrip(tmp_path):
    assert service.data_dir() == ROOT  # 개발 중 기본값은 저장소 폴더
    service.save_settings(tmp_path / "data", "api")
    assert service.data_dir() == tmp_path / "data" and service.get_settings().engine == "api"


def test_region_template_validation(tmp_path):
    good = {"regions": [{"name": "본문", "kind": "text", "rect": {"x": 0.1, "y": 0.5, "w": 0.5, "h": 0.2}}]}
    assert service.validate_region_template(good) == []
    bad = {"regions": [{"name": "a", "rect": {"x": 0.8, "y": 0.5, "w": 0.5, "h": 0.2}},
                       {"name": "a", "rect": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1},
                        "style": {"rotate": 90, "font": {"file": "fonts/없음.ttf"}}}]}
    p = service.validate_region_template(bad)
    assert any("겹칩니다" in x for x in p) and any("카드 밖" in x for x in p)
    assert any("회전" in x for x in p) and any("글꼴 파일" in x for x in p)
    assert service.save_region_template(tmp_path, bad) and not (tmp_path / "regions.json").exists()


def test_overview_and_next_step(tmp_path):
    info = _project(tmp_path)
    o = service.project_overview(info.dir)
    assert o["next_step"].startswith("영역을 지정하세요") and o["groups"][0]["files"][0]["pages"] == 3
    fd = o["groups"][0]["files"][0]["dir"]
    service.set_pages(fd, [2], "규칙 카드")
    f = service.project_overview(info.dir)["groups"][0]["files"][0]
    assert f["excluded"] == [2] and f["included"] == 2 and f["exclude_reason"] == "규칙 카드"
    with pytest.raises(ValueError):
        service.set_pages(fd, [9])


def test_next_step_after_extract_goes_to_source_check_when_fix_left():
    """추출이 끝나도 ② 원문 확인에 ‘고칠 것’이 남았으면 다음 할 일은 ③ 용어집이 아니라 ② 원문 확인."""
    from types import SimpleNamespace

    from app.service import _overview

    info = SimpleNamespace(status="extracting")
    groups = [{"name": "g", "has_regions": True, "per_card": False,
               "files": [{"key": "a", "extracted": 3, "included": 3, "no_regions": []}]}]
    assert _overview._next_key(info, groups, None, 2) == "review"
    assert "② 원문 확인" in _overview._next_step(info, groups, None, 2) and "2곳" in _overview._next_step(info, groups, None, 2)
    for fix in (0, None):  # 고칠 것이 없거나 못 셌으면 예전처럼 ③ 용어집
        assert _overview._next_key(info, groups, None, fix) == "glossary"
        assert "③ 용어집" in _overview._next_step(info, groups, None, fix)


def test_region_editor_draw_edit_save_keeps_unknown_keys(qapp, tmp_path):
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    gdir = Path(g["dir"])
    # 손으로 쓴 템플릿의 모르는 항목(태그 색 사전·메모·글꼴 고른 이유)은 저장해도 남아야 한다
    (gdir / "regions.json").write_text(json.dumps({
        "_comment": "손으로 씀", "source_language": "ja", "reference_page": 2,
        "regions": [{"name": "태그", "kind": "tag_pills", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1},
                     "extract": {"tag_colors": [{"color": "#9d2e3c", "text": "炎"}]},
                     "style": {"color": "#ffffff", "font": {"family": "Noto Sans KR Black",
                                                            "file": "fonts/notosanskr/NotoSansKR-Black.ttf",
                                                            "chosen": "사용자 선택"}}}],
        "protect_rects": []}, ensure_ascii=False), encoding="utf-8")
    ed = RegionEditor(gdir, [Path(f["dir"]) for f in g["files"]])
    assert ed.page_spin.value() == 2 and len(ed.items()) == 1
    pr = ed.scene.page_rect

    # 새 글자 영역 그리기 (빈 곳 끌기)
    ed._set_add_kind("text")
    from app.qt.region_editor import RegionItem
    item = RegionItem(QRectF(pr.width() * 0.1, pr.height() * 0.6, pr.width() * 0.5, pr.height() * 0.2),
                      {"name": "", "kind": "text"})
    ed.scene.addItem(item)
    ed.scene.created_item.emit(item)
    assert item.name == "제목" and ed.scene.add_kind is None  # 1.41: 카드의 첫 글자 영역은 ‘제목’
    item.setSelected(True)
    ed.f_rotate.setChecked(True)
    ed.f_align.setCurrentIndex(ed.f_align.findData("center"))
    ed.f_keep_tall.setValue(9)
    ed.f_font.setCurrentIndex(ed.f_font.findData("fonts/gaegu/Gaegu-Regular.ttf"))
    ed.f_name.setText("설명")
    ed._from_form()
    # 화살표로 1px 옮기기
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import QEvent
    x0 = item.rect().left()
    ed.view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
    assert item.rect().left() == pytest.approx(x0 + 1)
    # 보호 영역
    prot = RegionItem(QRectF(0, 0, pr.width() * 0.1, pr.height()), {"name": "", "kind": "text"}, protect=True)
    ed.scene.addItem(prot)
    ed.scene.created_item.emit(prot)
    assert ed.save() and not ed.dirty

    data = json.loads((gdir / "regions.json").read_text(encoding="utf-8"))
    assert data["_comment"] == "손으로 씀" and data["reference_page"] == 2
    tag = next(r for r in data["regions"] if r["name"] == "태그")
    assert tag["extract"]["tag_colors"][0]["text"] == "炎" and tag["style"]["font"]["chosen"] == "사용자 선택"
    body = next(r for r in data["regions"] if r["name"] == "설명")
    assert body["kind"] == "text" and body["style"]["rotate"] == 180 and body["style"]["align"] == "center"
    assert body["erase"]["keep_ink_taller_than_pt"] == 9 and body["style"]["font"]["file"].endswith("Gaegu-Regular.ttf")
    assert body["rect"]["x"] == pytest.approx(0.1 + 1 / pr.width(), abs=1e-3) and body["rect"]["w"] == pytest.approx(0.5)
    assert data["protect_rects"][0]["name"] == "보호" and "kind" not in data["protect_rects"][0]
    assert (gdir / "regions.json.bak").exists()
    # 다시 열면 같은 영역
    ed2 = RegionEditor(gdir, [Path(f["dir"]) for f in g["files"]])
    assert [i.name for i in ed2.items()] == ["태그", "설명", "보호"]  # 템플릿 순서 그대로
    ed.dirty = ed2.dirty = False


def test_region_item_drag_resize_stays_on_page(qapp, tmp_path):
    from app.qt.region_editor import PageScene, RegionItem

    sc = PageScene()
    sc.page_rect = QRectF(0, 0, 100, 80)
    it = RegionItem(QRectF(10, 10, 20, 20), {"name": "a"})
    sc.addItem(it)
    it.set_scene_rect(QRectF(90, 70, 20, 20))  # 밖으로 끌면 안으로 맞춘다
    assert it.rect() == QRectF(80, 60, 20, 20)


def test_main_window_home_and_project(qapp, tmp_path):
    from app.qt.main import MainWindow

    info = _project(tmp_path)
    win = MainWindow(root=tmp_path)
    g = win.home.tree.topLevelItem(0)  # 게임 > 프로젝트
    assert win.home.tree.topLevelItemCount() == 1 and g.text(0) == "G" and g.child(0).text(0) == "p"
    win.open_project(info.dir)
    assert win.stack.currentWidget() is win.project
    allit = win.project.tree.topLevelItem(0)  # 맨 위 ‘전체’ 아래에 그룹 > 파일
    assert allit.text(0).startswith("전체") and win.project.tree.currentItem() is allit
    top = allit.child(0)
    assert "영역 없음" in top.text(0) and top.child(0).text(1) == "3"
    assert "영역을 지정하세요" in win.project.next.text()


def test_new_project_and_add_files_dialogs(qapp, tmp_path):
    from app.qt.dialogs import AddFilesDialog, ExcludePagesDialog, NewProjectDialog

    d = NewProjectDialog(tmp_path)
    d.name.setText("1차")
    d.game.setCurrentText("Dungeon")
    assert "새 게임" in d.hint.text()
    d.accept()
    assert d.created and (d.created / "project.json").exists()
    a = AddFilesDialog(d.created, files=[str(_pdf(tmp_path / "in" / "a.pdf", 2))])
    assert a.r_new.isChecked() and not a.r_exist.isEnabled()  # 그룹이 없으면 새 그룹만
    a.new_name.setText("카드")
    a.accept()
    assert a.result_info["added"] and not a.result_info["has_regions"]
    fd = a.result_info["added"][0]
    e = ExcludePagesDialog(fd, [])
    e.list.item(0).setCheckState(Qt.CheckState.Checked)
    e.reason.setText("규칙")
    e.accept()
    assert workspace.included_pages(fd) == [2]


def test_worker_runs_service_function_with_progress(qapp):
    from app.qt import worker

    def fn(n, progress=None, cancel=None):
        for i in range(n):
            cancel.check()
            progress(service.ProgressEvent("x", i + 1, n, "일"))
        return n * 2

    got, events = {}, []
    loop = QEventLoop()
    job = worker.Job(fn, 3)
    job.signals.progress.connect(events.append)
    job.signals.done.connect(lambda r: (got.update(r=r), loop.quit()))
    worker.start(job)
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    assert got["r"] == 6 and [e.done for e in events] == [1, 2, 3]

    cancelled = {}
    loop2 = QEventLoop()
    job2 = worker.Job(fn, 3)
    job2.cancel()
    job2.signals.cancelled.connect(lambda: (cancelled.update(ok=True), loop2.quit()))
    worker.start(job2)
    QTimer.singleShot(5000, loop2.quit)
    loop2.exec()
    assert cancelled.get("ok")
    _ = QPointF  # noqa


def test_region_editor_mouse_draw_move_resize(qapp, tmp_path):
    """실제 마우스 끌기로 그리기·옮기기·크기 조절."""
    from PySide6.QtTest import QTest

    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.resize(1000, 700)
    ed.show()
    qapp.processEvents()
    ed.view.resetTransform()  # 1:1 (장면 px = 화면 px)
    ed.view.centerOn(ed.scene.page_rect.center())
    qapp.processEvents()
    vp = ed.view.viewport()

    def at(x, y):
        return ed.view.mapFromScene(QPointF(x, y))

    ed._set_add_kind("text")
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(50, 60))
    QTest.mouseMove(vp, at(120, 90))
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(150, 100))
    assert len(ed.items()) == 1
    it = ed.items()[0]
    r = it.rect()
    assert (r.left(), r.top()) == pytest.approx((50, 60), abs=1.5) and r.width() == pytest.approx(100, abs=1.5)
    # 안쪽을 끌어 옮기기
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(100, 80))
    QTest.mouseMove(vp, at(110, 85))
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(120, 90))
    assert it.rect().left() == pytest.approx(70, abs=1.5) and it.rect().width() == pytest.approx(100, abs=1.5)
    # 오른쪽 가장자리를 끌어 넓히기
    right = it.rect().right()
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(right, 100))
    QTest.mouseMove(vp, at(right + 10, 100))
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(right + 30, 100))
    assert it.rect().width() == pytest.approx(130, abs=2) and it.rect().left() == pytest.approx(70, abs=1.5)
    ed.dirty = False
    ed.close()


def test_region_editor_selected_region_on_top_for_resize(qapp, tmp_path):
    """겹친 영역: 고른 영역이 맨 위로 와서, 다른 영역에 덮인 가장자리도 끌어 크기를 바꿀 수 있다."""
    from PySide6.QtTest import QTest

    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.resize(1000, 700)
    ed.show()
    qapp.processEvents()
    ed.view.resetTransform()
    ed.view.centerOn(ed.scene.page_rect.center())
    qapp.processEvents()
    vp = ed.view.viewport()

    def at(x, y):
        return ed.view.mapFromScene(QPointF(x, y))

    def draw(x0, y0, x1, y1):
        ed._set_add_kind("text")
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(x0, y0))
        QTest.mouseMove(vp, at((x0 + x1) / 2, (y0 + y1) / 2))
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(x1, y1))

    draw(40, 40, 140, 120)   # A
    draw(100, 30, 200, 130)  # B: A의 오른쪽 가장자리(x=140)를 덮는다
    a, b = ed.items()
    assert ed.scene.itemAt(QPointF(140, 80), ed.view.transform()) is b  # 지금은 B가 위
    a.setSelected(True)  # 목록에서 A를 고른 것과 같다
    b.setSelected(False)
    qapp.processEvents()
    assert a.zValue() > b.zValue()
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(140, 80))
    QTest.mouseMove(vp, at(150, 80))
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(160, 80))
    assert a.rect().right() == pytest.approx(160, abs=2)  # A가 넓어지고
    assert b.rect().left() == pytest.approx(100, abs=1.5) and b.rect().width() == pytest.approx(100, abs=1.5)  # B는 그대로
    assert a.isSelected() and a.zValue() > b.zValue()
    b.setSelected(True)  # 다른 영역을 고르면 그 영역이 위로
    a.setSelected(False)
    assert b.zValue() > a.zValue()
    ed.dirty = False
    ed.close()


# ================================================================ 2차: 추출 → 원문 확인 → 아이콘 → 용어집 → 번역
def _project_with_extract(tmp_path):
    """영역 2개(이름, 태그) + 1쪽은 결론 못 냄, 2쪽은 두 번 확인, 3쪽은 아직 안 읽음."""
    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "kind": "text", "rect": {"x": 0.1, "y": 0.7, "w": 0.6, "h": 0.15}},
        {"name": "태그", "kind": "tag_pills", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]})
    fd = Path(g["files"][0]["dir"])
    d = fd / "extract" / "pages"
    d.mkdir(parents=True)
    (d / "page-001.json").write_text(json.dumps({"page": 1, "model": "claude-sonnet-5-5", "regions": {
        "이름": {"source": "盗賊フェレット", "uncertain": True, "note": "다르게 읽음",
                "readings": [{"model": "claude-sonnet-5-5", "source": "盗賊フェレット"},
                             {"model": "claude-opus-5-5", "source": "盗掘フェレット"}]},
        "태그": {"source": ["人族"], "uncertain": False, "note": ""}}}, ensure_ascii=False), encoding="utf-8")
    (d / "page-002.json").write_text(json.dumps({"page": 2, "model": "claude-sonnet-5-5", "regions": {
        "이름": {"source": "竜", "uncertain": False, "note": "",
                "readings": [{"model": "claude-sonnet-5-5", "source": "竜"}, {"model": "claude-opus-5-5", "source": "竜"}]},
        "태그": {"source": ["竜"], "uncertain": False, "note": ""}}}, ensure_ascii=False), encoding="utf-8")
    return info, fd


def test_extracted_cells_and_save_source(tmp_path):
    info, fd = _project_with_extract(tmp_path)
    cells = {(c["page"], c["region"]): c for c in service.extracted_cells(fd)}
    assert cells[(1, "이름")]["label"] == "결론 못 냄" and cells[(1, "이름")]["readings"][1]["model"] == "Opus"
    assert cells[(2, "이름")]["label"] == "두 번 확인" and cells[(3, "이름")]["label"] == "읽지 않음"
    assert service.region_crop(fd, 1, "이름")[:4] == b"\x89PNG"
    service.save_source(fd, 1, "이름", "盗掘フェレット")
    service.save_source(fd, 3, "태그", ["人族", "魔"])  # 읽지 않은 쪽도 손으로 넣을 수 있다
    cells = {(c["page"], c["region"]): c for c in service.extracted_cells(fd)}
    c = cells[(1, "이름")]
    assert c["source"] == "盗掘フェレット" and not c["uncertain"] and c["label"] == "사람이 고침" and c["edited"]
    assert "盗賊フェレット" in c["note"] and cells[(3, "태그")]["source"] == ["人族", "魔"]


def test_project_step_buttons_follow_status(qapp, tmp_path):
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    on = {k: b.isEnabled() for k, b in win.project.step_buttons.items()}
    # ③ 용어집은 후보 만들기와 확정을 한 버튼으로, 글자 지우기는 ⑥ 한글 넣기에 합쳤다
    assert on == {"extract": True, "review": True, "glossary": True,
                  "translate": False, "check": False, "compose": False, "results": False,
                  "print": False, "test": False}
    assert list(win.project.step_buttons) == ["extract", "review", "glossary", "translate", "check",
                                             "compose", "results", "print", "test"]
    assert [win.project.step_buttons[k].text() for k in ("glossary", "translate", "check", "compose")] == [
        "③ 용어집", "④ 전체 번역", "⑤ 번역 검수", "⑥ 한글 넣기"]
    workspace.set_status(workspace.load_project_info(info.dir), "glossary_confirmed")
    win.project.refresh()
    # 확정 뒤에도 용어집을 고쳐 다시 확정할 수 있다
    assert win.project.step_buttons["translate"].isEnabled() and win.project.step_buttons["glossary"].isEnabled()


def test_step_flows_ask_and_continue(qapp, tmp_path, monkeypatch):
    """엔진이 확인을 요구하면 묻고, ‘예’면 accept로 다시 부른다. 한도로 멈추면 자동 이어 하기 타이머."""
    from app.qt import steps
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    monkeypatch.setattr(steps, "_ask_list", lambda *a, **k: True)
    called = {}
    monkeypatch.setattr(act, "finish", lambda accept=False: called.update(accept=accept))
    act._finish_done(service.GlossaryReviewResult("needs_confirmation", issues=["카드 1장 남음"]))
    assert called == {"accept": True}

    import datetime as dt
    soon = (dt.datetime.now() + dt.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    r = service.ProjectExtractResult("paused", files=[{"file": "카드/cards", "state": "paused", "done": 1,
                                                       "remaining": 2, "failed": 0, "recheck": (0, 0)}],
                                     reason="사용 한도", retry_after=soon)
    act._extract_done(r, (None, "double-check", "claude-code"))
    assert act.resume_timer is not None and act.resume_timer.isActive()
    assert 5 * 60_000 <= act.resume_timer.remainingTime() <= 7 * 60_000
    act.resume_timer.stop()


def test_region_editor_moves_between_groups_and_shows_used_fonts_first(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    service.add_files(info.dir, [_pdf(tmp_path / "in2" / "items.pdf", 2)], "아이템", new_group=True)
    ov = service.project_overview(info.dir)
    g1, g2 = sorted(ov["groups"], key=lambda g: g["name"] != "카드")
    service.save_region_template(g1["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1},
         "style": {"font": {"family": "Jua", "file": "fonts/jua/Jua-Regular.ttf"}}},
        {"name": "본문", "rect": {"x": 0.1, "y": 0.5, "w": 0.3, "h": 0.1}}]})
    service.save_region_template(g2["dir"], {"regions": [
        {"name": "효과", "rect": {"x": 0.2, "y": 0.6, "w": 0.5, "h": 0.2},
         "style": {"font": {"family": "Gaegu", "file": "fonts/gaegu/Gaegu-Regular.ttf"}}}]})
    groups = [{"name": g["name"], "dir": g["dir"], "files": [f["dir"] for f in g["files"]]} for g in (g1, g2)]
    ed = RegionEditor(Path(g1["dir"]), groups[0]["files"], groups=groups)
    assert ed.file_combo.count() == 2 and ed.file_combo.itemText(1).startswith("아이템 / ")

    # 본문을 고르면 글꼴 목록 맨 위에 다른 영역(이름: Jua, 아이템/효과: Gaegu)에서 쓰는 글꼴이 굵게
    body = next(i for i in ed.items() if i.name == "본문")
    body.setSelected(True)
    top = [ed.f_font.itemText(i) for i in range(2)]
    assert "Jua" in top[0] and "쓰는 곳: 이름" in top[0] and "Gaegu" in top[1] and "아이템/효과" in top[1]
    assert ed.f_font.itemData(0, Qt.ItemDataRole.FontRole).bold()
    assert not (ed.f_font.itemData(4, Qt.ItemDataRole.FontRole) or ed.f_font.font()).bold()

    # 바꾼 게 있으면 그룹을 옮길 때 묻는다: 취소면 그대로
    ed._mark_dirty()
    monkeypatch.setattr("app.qt.step_common.ask_choice", lambda *a, **k: 2)  # 취소
    ed.file_combo.setCurrentIndex(1)
    assert ed.group_dir == Path(g1["dir"]) and ed.file_combo.currentIndex() == 0
    # 버리면 아이템 그룹 영역으로
    monkeypatch.setattr("app.qt.step_common.ask_choice", lambda *a, **k: 1)  # 저장 안 함
    ed.file_combo.setCurrentIndex(1)
    assert ed.group_dir == Path(g2["dir"]) and [i.name for i in ed.items()] == ["효과"] and not ed.dirty
    assert "아이템" in ed.windowTitle() and ed.page_total.text() == "/ 2"


# ================================================================ 3차: 지우기 → 한글 넣기 → 결과 보기, 시험 실행, 이어 하기
def _translated_project(tmp_path):
    from app.extract_cc import ClaudeCodeClient
    from app import glossary
    from tests.test_extract import FakeRunner
    from tests.test_project_steps import _project as steps_project
    from tests.test_service import GAEGU
    from tests.test_translate import _write_extract

    if not GAEGU.exists():
        pytest.skip("fonts/ 없음")
    info, fd = steps_project(tmp_path)
    _write_extract(fd, 1, "HELLO")
    _write_extract(fd, 2, "HELLO")
    glossary.confirm(info, [{"source": "HELLO", "ko": "안녕", "category": "기타"}])
    workspace.set_status(info, "glossary_confirmed")
    service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])))
    return info, fd


def test_test_run_and_results_do_not_touch_project(tmp_path):
    import hashlib

    info, fd = _translated_project(tmp_path)
    assert service.erase_project(info.dir).state == "done"
    assert service.compose_project(info.dir).state == "done"
    pdf = fd / "translated" / "translated.pdf"
    before = hashlib.sha256(pdf.read_bytes()).hexdigest()
    pages = service.result_pages(fd / "translated")
    assert [p["page"] for p in pages] == [1, 2] and pages[0]["card_png"].exists()
    assert pages[0]["regions"][0]["name"] == "이름" and pages[0]["regions"][0]["png"].exists()

    r = service.test_run(fd, "2", out_root=tmp_path / "runs")
    assert r.state == "done" and r.pages == [2] and r.run_dir.parent == tmp_path / "runs"
    assert [p["page"] for p in service.result_pages(r.run_dir)] == [2]
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() == before  # 프로젝트 결과는 그대로


def test_result_viewer_and_output_buttons(qapp, tmp_path):
    from app.qt.main import MainWindow
    from app.qt.results import ResultViewer

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    assert v.pages.count() == 2 and v.image.pixmap() is not None and v.regions.count() == 2  # 카드 전체 + 영역 1
    assert v.regions.item(0).text() == "카드 전체" and v.regions.currentRow() == 0
    v.regions.setCurrentRow(1)
    v._wheel(-120)  # 아래로 한 칸: 다음 쪽
    assert v.pages.currentRow() == 1
    v._wheel(-120)  # 마지막 쪽에서 더 내려도 그대로
    assert v.pages.currentRow() == 1
    v._wheel(60)
    assert v.pages.currentRow() == 1  # 터치패드의 작은 값은 모아서
    v._wheel(60)
    assert v.pages.currentRow() == 0
    v.only.setChecked(True)  # 문제 있는 쪽만: 없음
    assert v.pages.count() == 0 and "문제 있는 쪽 0" in v.info.text()

    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    on = {k: win.project.step_buttons[k].isEnabled() for k in ("compose", "results", "print", "test")}
    assert on == {"compose": True, "results": True, "print": True, "test": True} and "erase" not in win.project.step_buttons
    # 다시 켜면 ‘내 프로젝트’ 화면에서 시작하고, 마지막에 연 프로젝트를 골라 둔다
    win2 = MainWindow(root=tmp_path)
    assert win2.stack.currentWidget() is win2.home
    sel = win2.home.tree.currentItem()
    assert sel is not None and Path(sel.data(0, Qt.ItemDataRole.UserRole)[1]["dir"]).resolve() == info.dir.resolve()


def test_delete_project_group_file_go_to_trash(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.qt.main import MainWindow

    info = _project(tmp_path)
    service.add_files(info.dir, [_pdf(tmp_path / "in" / "b.pdf", 2)], "카드")
    ov = service.project_overview(info.dir)
    f0 = ov["groups"][0]["files"][0]
    dest = service.delete_file(f0["dir"])
    assert dest.parent == tmp_path / ".trash" and (dest / "source").exists() and not Path(f0["dir"]).exists()
    assert len(service.project_overview(info.dir)["groups"][0]["files"]) == 1
    # 화면: 그룹 삭제 (예)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    assert not win.project.b_delete.isEnabled()  # ‘전체’는 지울 수 없다
    win.project.tree.setCurrentItem(win.project.tree.topLevelItem(0).child(0))
    assert win.project.b_delete.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    win.project.delete_selected()
    assert service.project_overview(info.dir)["groups"] == []
    # 알림 줄 ‘되돌리기’ (E-1): 방금 지운 그룹을 되살리고, 다시 지운다
    assert win.project.notice_btn.text() == "되돌리기" and "휴지통" in win.project.notice_label.text()
    win.project.notice_btn.click()
    assert len(service.project_overview(info.dir)["groups"]) == 1 and "되살렸습니다" in win.project.notice_label.text()
    win.project.tree.setCurrentItem(win.project.tree.topLevelItem(0).child(0))
    win.project.delete_selected()
    assert service.project_overview(info.dir)["groups"] == []
    # 홈: 프로젝트 삭제. 게임(용어집 폴더)은 남는다
    win.show_home()
    assert win.home.select_project("p")
    win.home.delete_selected()
    assert service.list_projects(tmp_path) == [] and (tmp_path / "games" / "G" / "game.json").exists()
    assert len([p for p in (tmp_path / ".trash").iterdir() if not p.name.startswith(".")]) == 3


def test_delete_game_moves_game_and_projects_to_trash(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.qt.main import MainWindow

    info = _project(tmp_path)  # 게임 G, 프로젝트 p
    other, _ = workspace.create_project("q", "H", root=tmp_path)
    (tmp_path / "games" / "G" / "용어집_검증.xlsx").write_bytes(b"x")
    service.remember_project(info.dir)
    # 서비스: 프로젝트는 그대로 두는 경우
    dest = service.delete_game("H", tmp_path)
    assert dest.parent == tmp_path / ".trash" and (dest / "game.json").exists()
    assert not (tmp_path / "games" / "H").exists() and other.dir.exists()
    # 화면: 게임 줄을 골라 삭제 (예) -> 프로젝트도 함께
    win = MainWindow(root=tmp_path)
    win.show_home()
    win.home.refresh()
    asked = []

    def fake_q(self, title, msg, *a, **k):
        asked.append(msg)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", staticmethod(fake_q))
    win.home.tree.setCurrentItem(win.home.tree.topLevelItem(0))
    assert win.home.b_delete_game.isEnabled()
    win.home.delete_game_selected()
    assert "‘G’ 게임을 삭제할까요?" in asked[0] and "프로젝트 1개(p)" in asked[0]
    assert not (tmp_path / "games" / "G").exists() and not info.dir.exists()
    assert [p["name"] for p in service.list_projects(tmp_path)] == ["q"] and service.last_project() is None
    assert len([p for p in (tmp_path / ".trash").iterdir() if not p.name.startswith(".")]) == 3  # H, G, 프로젝트 p
    # 아니오면 그대로
    workspace.create_project("z", "Z", root=tmp_path)
    win.home.refresh()
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.No))
    win.home.tree.setCurrentItem(win.home.tree.topLevelItem(0))
    win.home.delete_game_selected()
    assert (tmp_path / "games" / "Z" / "game.json").exists()


def test_region_editor_page_navigation(qapp, tmp_path):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)  # 3쪽
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])

    def key(k):
        ed.view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, k, Qt.KeyboardModifier.NoModifier))

    assert ed.page_spin.value() == 1 and not ed.prev_btn.isEnabled()
    key(Qt.Key.Key_Right)  # 영역을 고르지 않았으면 다음 쪽
    assert ed.page_spin.value() == 2
    ed.next_btn.click()
    assert ed.page_spin.value() == 3 and not ed.next_btn.isEnabled()
    key(Qt.Key.Key_Right)  # 끝에서는 멈춤
    assert ed.page_spin.value() == 3
    it = ed.items()[0]
    it.setSelected(True)
    x0 = it.rect().left()
    key(Qt.Key.Key_Left)  # 영역을 고르면 화살표는 그 영역을 옮긴다
    assert ed.page_spin.value() == 3 and it.rect().left() == pytest.approx(x0 - 1)
    key(Qt.Key.Key_PageUp)  # PageUp은 언제나 쪽 넘기기
    assert ed.page_spin.value() == 2
    key(Qt.Key.Key_Escape)
    key(Qt.Key.Key_Left)
    assert ed.page_spin.value() == 1 and ed.prev_btn.isEnabled() is False
    ed.dirty = False


# ================================================================ 카드마다 영역, 휠, 처음 열 때 화면 맞춤
def test_per_card_template_engine(tmp_path):
    from app.project import load_project
    from app.regions import load_template

    info = _project(tmp_path)  # 3쪽
    g = service.project_overview(info.dir)["groups"][0]
    fd = Path(g["files"][0]["dir"])
    data = {"layout": "per_card", "regions": [], "protect_rects": [], "page_regions": {
        f"{fd.name}/1": {"regions": [{"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]},
        f"{fd.name}/3": {"regions": [{"name": "설명", "rect": {"x": 0.2, "y": 0.5, "w": 0.5, "h": 0.2}}],
                         "protect_rects": [{"name": "그림", "rect": {"x": 0, "y": 0, "w": 0.2, "h": 0.2}}]},
        "다른파일/2": {"regions": [{"name": "x", "rect": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1}}]}}}
    assert service.save_region_template(g["dir"], data) == []
    t = load_project(fd).template
    assert [r.name for r in t.regions_for(1)] == ["이름"] and t.regions_for(2) == []
    assert [r.name for r in t.regions_for(3)] == ["설명"] and [p.name for p in t.protect_for(3)] == ["그림"]
    assert sorted(r.name for r in t.regions) == ["설명", "이름"]  # 다른 파일의 카드 영역은 섞이지 않는다
    assert [r.name for r in t.for_page(3).regions] == ["설명"]
    assert load_template(Path(g["dir"]) / "regions.json").layout == "per_card"
    grp = service.project_overview(info.dir)["groups"][0]
    assert grp["per_card"] and grp["files"][0]["no_regions"] == [2]
    assert "카드마다 영역을 지정하세요" in service.project_overview(info.dir)["next_step"]
    assert service.validate_region_template({"layout": "per_card", "page_regions": {}}) == [
        "영역을 정한 카드가 하나도 없습니다"]


def test_extract_skips_cards_without_regions(tmp_path):
    from app.extract import NO_REGIONS
    from app.extract_cc import ClaudeCodeClient
    from tests.test_extract import FakeRunner, _cc_ok

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    fd = Path(g["files"][0]["dir"])
    reg = [{"name": "이름", "rect": {"x": 0.1, "y": 0.6, "w": 0.6, "h": 0.15}}]
    service.save_region_template(g["dir"], {"layout": "per_card", "page_regions": {f"{fd.name}/2": {"regions": reg}}})
    run = FakeRunner([(0, _cc_ok(), "")])
    r = service.extract(fd, mode="opus", client=ClaudeCodeClient(exe="claude", runner=run))
    assert r.done_pages == [2] and r.failed == {1: NO_REGIONS, 3: NO_REGIONS} and len(run.calls) == 1
    # 1쪽 영역을 정하면 다음 실행에서 그 카드만 읽는다
    service.save_region_template(g["dir"], {"layout": "per_card", "page_regions": {
        f"{fd.name}/1": {"regions": reg}, f"{fd.name}/2": {"regions": reg}}})
    run2 = FakeRunner([(0, _cc_ok(), "")])
    r2 = service.extract(fd, mode="opus", client=ClaudeCodeClient(exe="claude", runner=run2))
    assert 1 in r2.done_pages and r2.failed == {3: NO_REGIONS} and len(run2.calls) == 1


def test_region_editor_per_card_mode(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.qt.region_editor import RegionEditor, RegionItem

    info = _project(tmp_path)  # 3쪽
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    ed.per_card.setChecked(True)  # 지금(공통) 영역이 모든 카드에 그대로 남는다
    assert "이 카드: 영역 1개" in ed.card_info.text() and "지정한 카드 3/3" in ed.card_info.text()
    ed.step_page(1)  # 2쪽: 공통 영역을 그대로 가짐 -> 이 카드만 비우고 새로 그린다
    assert [i.name for i in ed.items()] == ["이름"]
    ed.items()[0].setSelected(True)
    ed.delete_selected()
    ed._stash_card()
    ed._load_card(ed.card_key())
    assert ed.items() == []
    pr = ed.scene.page_rect
    it = RegionItem(QRectF(pr.width() * 0.2, pr.height() * 0.5, pr.width() * 0.4, pr.height() * 0.2),
                    {"name": "", "kind": "text"})
    ed.scene.addItem(it)
    ed.scene.created_item.emit(it)
    ed.step_page(1)  # 3쪽: 앞 카드 영역 복사
    ed.copy_previous_card()
    assert [i.name for i in ed.items()] == ["제목"]
    ed.step_page(-1)
    ed.step_page(-1)  # 1쪽으로 돌아오면 1쪽 영역
    assert [i.name for i in ed.items()] == ["이름"]
    assert ed.save()
    data = json.loads((Path(g["dir"]) / "regions.json").read_text(encoding="utf-8"))
    fname = Path(g["files"][0]["dir"]).name
    assert data["layout"] == "per_card" and data["regions"] == []
    assert sorted(data["page_regions"]) == [f"{fname}/1", f"{fname}/2", f"{fname}/3"]
    assert data["page_regions"][f"{fname}/3"]["regions"][0]["name"] == "제목"
    # 다시 열면 카드마다 모드, 1쪽 영역
    ed2 = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    assert ed2.per_card.isChecked() and [i.name for i in ed2.items()] == ["이름"]
    ed2.step_page(1)
    assert [i.name for i in ed2.items()] == ["제목"]
    ed.dirty = ed2.dirty = False


def test_region_editor_wheel_pages_and_auto_fit(qapp, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QWheelEvent

    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])

    def wheel(dy, mods=Qt.KeyboardModifier.NoModifier):
        ev = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, dy), Qt.MouseButton.NoButton,
                         mods, Qt.ScrollPhase.NoScrollPhase, False)
        ed.view.wheelEvent(ev)

    wheel(-120)  # 아래로: 다음 쪽
    assert ed.page_spin.value() == 2
    wheel(-60)
    assert ed.page_spin.value() == 2  # 터치패드의 작은 움직임은 모아서
    wheel(-60)
    assert ed.page_spin.value() == 3
    wheel(120)
    assert ed.page_spin.value() == 2
    # 처음 열 때: 창이 커지면 카드도 따라 커진다 (사용자가 확대하기 전까지)
    ed.resize(900, 650)
    ed.show()
    qapp.processEvents()
    s1 = ed.view.transform().m11()
    ed.resize(1700, 1200)
    qapp.processEvents()
    assert ed.view.transform().m11() > s1 * 1.3
    wheel(120, Qt.KeyboardModifier.ControlModifier)  # Ctrl+휠 확대 뒤에는 창 크기를 따라가지 않는다
    s2 = ed.view.transform().m11()
    ed.resize(1000, 700)
    qapp.processEvents()
    assert ed.view.transform().m11() == pytest.approx(s2)
    ed.dirty = False
    ed.close()


# ================================================================ 로그인: Claude 구독 / API 키
def test_api_key_is_encrypted_and_sources_in_order(tmp_path, monkeypatch):
    from app import credentials
    from app.extract import api_key_source

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("app.settings.REPO_ROOT", tmp_path / "repo")  # 저장소의 .env는 보지 않게
    assert api_key_source() == (None, "")
    p = credentials.save_api_key("sk-ant-api03-TESTKEY-abcdefgh")
    assert b"sk-ant" not in p.read_bytes()  # 평문으로 남지 않는다
    assert api_key_source() == ("sk-ant-api03-TESTKEY-abcdefgh", "저장한 키")
    info = service.api_key_info()
    assert info == {"has_key": True, "source": "저장한 키", "masked": "sk-ant-…efgh"}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env-0000000000")
    assert api_key_source()[1] == "환경 변수"
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    service.clear_api_key()
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-dotenv-1111111111\n", encoding="utf-8")
    service.save_settings(tmp_path, "api")
    assert api_key_source() == ("sk-ant-dotenv-1111111111", ".env")


def test_set_api_key_validates_without_real_calls(tmp_path, monkeypatch):
    from app import credentials

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    class Models:
        def __init__(self, ok):
            self.ok = ok

        def list(self, limit=1):
            if not self.ok:
                raise RuntimeError("Error code: 401 - authentication_error")
            return []

    class Fake:
        def __init__(self, ok):
            self.models = Models(ok)

    ok, msg = service.set_api_key("not-a-key")
    assert not ok and "형식" in msg
    ok, msg = service.set_api_key("sk-ant-bad-0000000000", client_factory=lambda k: Fake(False))
    assert not ok and "인증 실패" in msg and credentials.load_api_key() is None
    ok, msg = service.set_api_key("sk-ant-good-0000000000", client_factory=lambda k: Fake(True))
    assert ok and credentials.load_api_key() == "sk-ant-good-0000000000"


def test_claude_login_status(tmp_path, monkeypatch):
    from tests.test_extract import FakeRunner

    monkeypatch.setattr("app.service.find_claude", lambda: None)
    assert service.claude_login_status()["installed"] is False
    ok = (0, json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.0,
                         "modelUsage": {}, "structured_output": {"ok": True}}), "")
    st = service.claude_login_status(check=True, runner=FakeRunner([ok]))
    assert st["logged_in"] is True
    bad = (1, json.dumps({"type": "result", "subtype": "error", "is_error": True,
                          "result": "Not logged in · Please run /login"}), "")
    st = service.claude_login_status(check=True, runner=FakeRunner([bad]))
    assert st["logged_in"] is False and "로그인" in st["message"]


def test_login_dialog_sets_engine(qapp, tmp_path, monkeypatch):
    from app.qt.login import LoginDialog

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("app.settings.REPO_ROOT", tmp_path / "repo")
    dlg = LoginDialog()
    assert service.VERSION in dlg.windowTitle()  # 창 이름 옆에 버전
    assert dlg.r_claude.isChecked()  # 기본: Claude 구독
    dlg.r_api.setChecked(True)
    assert dlg.key.isEnabled() and not dlg.b_check.isEnabled()
    dlg.accept()  # 키가 없으면 시작하지 않는다
    assert dlg.result() != 1 and service.get_settings().engine == "claude-code"
    service.set_api_key("sk-ant-good-0000000000", validate=False)
    dlg._refresh_api()
    dlg.accept()
    assert service.get_settings().engine == "api" and "sk-ant-…0000" in dlg.api_status.text()
    assert service.engine_status()["message"].startswith("Claude API 키로 실행")
    dlg2 = LoginDialog(first_run=False)
    assert dlg2.r_api.isChecked()  # 다음에 열면 고른 방식


@pytest.mark.parametrize("size", [(1366, 768), (1400, 850), (1600, 900), (1920, 1080)])
def test_region_editor_number_fields_not_clipped(qapp, tmp_path, size):
    from PySide6.QtWidgets import QAbstractSpinBox, QComboBox

    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.0863, "y": 0.0863, "w": 0.3, "h": 0.1}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.resize(*size)
    ed.show()
    qapp.processEvents()
    ed.items()[0].setSelected(True)
    qapp.processEvents()
    assert ed.minimumSizeHint().width() <= 900
    for sp in (ed.f_x, ed.f_y, ed.f_w, ed.f_h):
        need = sp.fontMetrics().horizontalAdvance("0.0863") + 30  # 글자 + 위/아래 버튼
        assert sp.width() >= need, (size, sp.width(), need)
        assert sp.lineEdit().width() >= sp.fontMetrics().horizontalAdvance("0.0863")
    assert ed.f_keep_tall.width() >= ed.f_keep_tall.fontMetrics().horizontalAdvance("200.0 pt") + 30
    for cb in (ed.f_kind, ed.f_align, ed.f_font):
        assert cb.width() >= 80
    ed.dirty = False
    ed.close()


# ---------------------------------------------------------------- 화면 개선 (ui-ux 검토 P1)
def test_korean_standard_buttons_and_action_names(qapp, tmp_path):
    """표준 버튼은 한국어 번역으로, 확인 버튼은 하는 일 이름으로."""
    from PySide6.QtWidgets import QDialogButtonBox

    from app.qt.dialogs import AddFilesDialog, ExcludePagesDialog, NewProjectDialog, SettingsDialog, install_korean

    assert install_korean(qapp)
    try:
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Yes)
        assert bb.button(QDialogButtonBox.StandardButton.Cancel).text() == "취소"
        info = _project(tmp_path)
        file_dir = service.project_overview(info.dir)["groups"][0]["files"][0]["dir"]
        for dlg, ok in ((NewProjectDialog(tmp_path), "만들기"), (AddFilesDialog(info.dir), "넣기"),
                        (ExcludePagesDialog(Path(file_dir), [], ""), "체크한 쪽 빼기"), (SettingsDialog(), "저장")):
            bb = dlg.findChild(QDialogButtonBox)
            assert bb.button(QDialogButtonBox.StandardButton.Ok).text() == ok, type(dlg).__name__
            assert bb.button(QDialogButtonBox.StandardButton.Cancel).text() == "취소"
    finally:
        qapp.removeTranslator(qapp._ko_translator)


def test_region_editor_enter_in_name_keeps_zoom_and_help_folds(qapp, tmp_path, monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    from app.qt import region_editor
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [{"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.2}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.show()
    qapp.processEvents()
    assert all(not b.autoDefault() for b in ed.findChildren(QPushButton))
    ed.items()[0].setSelected(True)
    ed.view.auto_fit = False  # 확대해서 보는 중
    ed.f_name.setFocus()
    QTest.keyClick(ed.f_name, Qt.Key.Key_Return)
    qapp.processEvents()
    assert ed.view.auto_fit is False  # ‘화면에 맞춤’이 눌리지 않는다
    # 도움말: 낮은 화면(900 미만)에서는 접힌 채 시작, 버튼으로 펼침·접힘, 툴팁에 전체 문장
    low = ed.screen().availableGeometry().height() < 900
    assert ed.help_btn.isChecked() != low and ed.help_btn.text() == "단축키 도움말 (F1)"
    assert "Ctrl+휠" in ed.help_btn.toolTip()
    ed.help_btn.setChecked(False)
    assert ed.help_label.isHidden()
    ed.help_btn.setChecked(True)
    assert not ed.help_label.isHidden()
    # 저장 확인 버튼 이름
    seen = {}

    def fake(parent, title, text, buttons, **k):
        seen["buttons"] = [t for t, _r in buttons]
        return 2

    monkeypatch.setattr("app.qt.step_common.ask_choice", fake)
    ed.dirty = True
    assert ed._confirm_leave() is False and seen["buttons"] == ["저장", "버리기", "취소"]
    ed.dirty = False
    ed.close()


def test_fit_to_screen_never_exceeds_screen(qapp):
    from PySide6.QtWidgets import QDialog

    from app.qt.dialogs import fit_to_screen

    g = qapp.primaryScreen().availableGeometry()
    w = QDialog()
    fit_to_screen(w, 5000, 5000, maximize_below=0)
    assert w.width() <= g.width() and w.height() <= g.height()
    w2 = QDialog()
    fit_to_screen(w2, 100, 100, maximize_below=g.height() + 1)  # 낮은 화면으로 보고 최대화
    assert w2.windowState() & Qt.WindowState.WindowMaximized
    w3 = QDialog()
    fit_to_screen(w3, 300, 200, maximize_below=0)
    assert (w3.width(), w3.height()) == (300, 200)


def test_result_viewer_refits_image_and_has_whole_card_row(qapp, tmp_path):
    from PySide6.QtWidgets import QLabel

    from app.qt.results import ResultViewer

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    g = qapp.primaryScreen().availableGeometry()
    assert v.width() <= g.width() and v.height() <= g.height()
    v.setWindowState(Qt.WindowState.WindowNoState)
    v.resize(500, 420)
    v.show()
    qapp.processEvents()
    small = v.image.pixmap().width()
    vp = v.scroll.viewport()
    assert small <= vp.width() and v.image.pixmap().height() <= vp.height()  # 작은 창에서도 칸에 맞춤
    v.resize(min(1400, g.width()), min(900, g.height()))
    qapp.processEvents()
    qapp.processEvents()
    assert v.image.pixmap().width() >= small  # 세 칸 배치라 창 최소 폭이 넓어 작은 그림은 이미 원래 크기일 수 있다
    assert v.image.pixmap().width() <= vp.width() and v.image.pixmap().height() <= vp.height()
    assert not any("600" in w.text() for w in v.findChildren(QLabel))
    # 영역을 고르면 그 영역, ‘카드 전체’를 고르면 다시 카드
    path_card = v._img_path
    v.regions.setCurrentRow(1)
    assert v._img_path != path_card
    v.regions.setCurrentRow(0)
    assert v._img_path == path_card
    v.close()


def test_finish_asks_before_redoing_confirmed_glossary(qapp, tmp_path, monkeypatch):
    from app.qt import steps, worker
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    workspace.set_status(workspace.load_project_info(info.dir), "translated", glossary_version=6)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    started = []
    monkeypatch.setattr(act, "_engine", lambda: "claude-code")
    monkeypatch.setattr(worker, "run_with_dialog", lambda *a, **k: started.append(a[1]))
    asked = {}

    def answer(n):
        def f(parent, title, text, buttons, **k):
            asked.update(title=title, text=text, buttons=[t for t, _r in buttons], more=k.get("informative", ""))
            return n
        return f

    monkeypatch.setattr(steps, "ask_choice", answer(1))  # 취소
    act.finish()
    assert started == [] and asked["title"] == "용어집 다시 만들기" and "6번째 확정본" in asked["text"]
    assert "v6" not in asked["text"]
    assert asked["buttons"] == ["다시 만들기", "취소"] and "용어집 검증 중" in asked["more"]
    monkeypatch.setattr(steps, "ask_choice", answer(0))
    act.finish()
    assert len(started) == 1
    # 아직 확정 전이면 묻지 않는다
    workspace.set_status(workspace.load_project_info(info.dir), "extracting")
    win.project.refresh()
    asked.clear()
    act.finish()
    assert not asked and len(started) == 2


def test_screens_do_not_show_developer_words(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.qt.main import MainWindow
    from app.qt.step_common import state_label

    shown = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda p, title, text, *a, **k: shown.append((title, text))))
    # 오류 창(show_error)은 QMessageBox를 만들어 exec한다: 제목·본문·할 일·자세히를 모두 모은다
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(
        (self.windowTitle(), "\n".join([self.text(), self.informativeText(), self.detailedText()]))))
    info, fd = _translated_project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    r = service.ProjectExtractResult("blocked", files=[{"file": "카드/cards", "state": "blocked", "done": 0,
                                                        "remaining": 2, "failed": 0}], reason="엔진 없음")
    act._extract_done(r, (None, "double-check", "claude-code"))
    act._finish_done(service.GlossaryReviewResult("blocked", reason="x"))
    first = service.erase_project(info.dir)
    again = service.erase_project(info.dir)  # 이미 지운 파일: 건너뜀 문구
    win.project.out._erase_done(again)
    assert first.state == "done"
    assert "한도" not in state_label("paused")  # 네트워크·서버 문제로도 멈춘다
    assert state_label("done") == "끝남" and state_label("blocked") == "할 수 없음" and state_label("x") == "x"
    text = "\n".join(f"{t}\n{x}" for t, x in shown)
    for bad in ("done", "blocked", "skipped", "paused", "--redo", "erase-project", "cleared/", "translated/", "600dpi"):
        assert bad not in text, (bad, text)
    assert "건너뜀" in text and "‘그래도 다시 지우기’" in text
    assert any("할 수 없음" in t for t, _x in shown)  # 창 제목도 한국어


def test_selftest_reports_korean_translation(qapp, tmp_path):
    """exe 점검(--selftest)이 표준 버튼 한국어 번역을 불렀는지 알려 준다."""
    from app.qt.main import main

    out = tmp_path / "st.json"
    try:
        main(["prog", "--selftest", str(out)])
    finally:
        tr = getattr(qapp, "_ko_translator", None)
        if tr is not None:
            qapp.removeTranslator(tr)
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["ko_translation"] is True and res["ko_cancel_text"] == "취소" and res["ui"] is True


def test_card_erase_mode_override_and_redo(qapp, tmp_path):
    """결과 보기에서 카드 한 장의 영역만 다른 방식으로 다시 지우고 한글을 다시 넣는다."""
    from app.qt.results import ResultViewer

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    region = next(iter(service.card_erase_info(fd, 1)))
    with pytest.raises(ValueError):
        service.set_card_erase_mode(fd, 1, region, "bogus")
    service.set_card_erase_mode(fd, 1, region, "rect_avg")
    assert workspace.file_settings(fd)["erase_modes"] == {"1": {region: "rect_avg"}}
    r = service.redo_file(fd)
    assert r.state == "done"
    info1, info2 = service.card_erase_info(fd, 1)[region], service.card_erase_info(fd, 2)[region]
    assert info1["mode"] == "rect_avg" and info1["used"] == "rect_avg" and info1["text_mask"]
    assert info2["mode"] is None and not info2["text_mask"]  # 다른 카드는 영역 설정대로 (예전 방식)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.regions.setCurrentRow(1)
    assert v.erase_mode.currentData() == "rect_avg" and not v.redo_btn.isEnabled()  # 고친 것이 없으면 꺼짐
    v.erase_mode.setCurrentIndex(0)
    assert v.redo_btn.isEnabled()
    assert "지우기: 사각형으로 덮기" in v.regions.item(1).text()
    service.set_card_erase_mode(fd, 1, region, None)  # 영역 설정대로 되돌리기
    assert "erase_modes" not in workspace.file_settings(fd)


def test_home_new_project_starts_with_empty_game(qapp, tmp_path, monkeypatch):
    """‘+ 새 프로젝트’는 고른 게임이 있어도 게임 이름을 비운 채 연다 (사용자 요청). 목록에는 기존 게임이 있다."""
    from app.qt import main as qmain
    from app.qt.dialogs import NewProjectDialog
    from app.qt.main import MainWindow

    _project(tmp_path)
    win = MainWindow(root=tmp_path)
    seen = []

    class Fake:
        created = None

        def __init__(self, root, parent=None, game=None):
            seen.append(game)

        def exec(self):
            return 0

    monkeypatch.setattr(qmain, "NewProjectDialog", Fake)
    win.home.tree.setCurrentItem(win.home.tree.topLevelItem(0))  # 게임을 고른 채
    win.home.new_project()
    assert seen == [None]
    d = NewProjectDialog(tmp_path)
    assert d.game.currentText() == "" and d.game.count() >= 1


def test_region_editor_erase_mode_saves_and_loads(qapp, tmp_path):
    """영역 지정 창의 ‘글자 지우기’ 콤보가 regions.json erase.mode로 저장되고 다시 열면 보이며, 자동이면 키가 없어진다."""
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    gdir = Path(g["dir"])
    service.save_region_template(gdir, {"regions": [
        {"name": "본문", "kind": "text", "rect": {"x": 0.1, "y": 0.5, "w": 0.5, "h": 0.2}}]})
    files = [Path(f["dir"]) for f in g["files"]]
    ed = RegionEditor(gdir, files)
    it = ed.items()[0]
    it.setSelected(True)
    ed.f_erase_mode.setCurrentIndex(ed.f_erase_mode.findData("inpaint"))
    ed._from_form()
    assert ed.save()
    data = json.loads((gdir / "regions.json").read_text(encoding="utf-8"))
    assert data["regions"][0]["erase"]["mode"] == "inpaint"
    ed2 = RegionEditor(gdir, files)
    ed2.items()[0].setSelected(True)
    assert ed2.f_erase_mode.currentData() == "inpaint"
    ed2.f_erase_mode.setCurrentIndex(ed2.f_erase_mode.findData("auto"))
    ed2._from_form()
    assert ed2.save()
    data = json.loads((gdir / "regions.json").read_text(encoding="utf-8"))
    assert "erase" not in data["regions"][0]
    ed.dirty = ed2.dirty = False


def test_exclude_dialog_send_to_group(qapp, tmp_path, monkeypatch):
    """‘뺄 쪽’ 창에서 체크한 쪽을 다른 그룹으로 보내면 이 그룹에서는 빠지고, 체크가 없으면 아무것도 하지 않는다."""
    from PySide6.QtWidgets import QInputDialog

    from app.qt.dialogs import ExcludePagesDialog

    info = _project(tmp_path)
    fd = Path(service.project_overview(info.dir)["groups"][0]["files"][0]["dir"])
    e = ExcludePagesDialog(fd, [])
    e.send_to_group()  # 체크 없음
    assert not e.moved and workspace.included_pages(fd) == [1, 2, 3]
    e.list.item(1).setCheckState(Qt.CheckState.Checked)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("정예", True)))
    assert e.target.currentData() is None  # 다른 그룹이 없으면 ‘새 그룹 만들기’
    e.send_to_group()
    assert e.moved and workspace.included_pages(fd) == [1, 3]
    names = [x["name"] for x in service.list_groups(info.dir)]
    assert "정예" in names


# ================================================================ 쉬운 화면: 다음 할 일 버튼·단계 표시·빈 화면·오류 안내
def _boxes(monkeypatch):
    """show_error가 띄우는 창을 모은다: (제목, 본문, 할 일, 자세히)."""
    from PySide6.QtWidgets import QMessageBox

    got = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: got.append(
        (self.windowTitle(), self.text(), self.informativeText(), self.detailedText())))
    return got


def test_home_has_no_path_and_shows_empty_guide(qapp, tmp_path):
    from PySide6.QtWidgets import QLabel

    from app.qt.main import MainWindow

    win = MainWindow(root=tmp_path)
    assert win.home.body.currentWidget() is win.home.empty and "새 프로젝트" in win.home.empty.text()
    assert not any(str(tmp_path) in w.text() for w in win.home.findChildren(QLabel))  # 데이터 폴더 경로를 보이지 않는다
    _project(tmp_path)
    win.home.refresh()
    assert win.home.body.currentWidget() is win.home.tree


def test_next_button_runs_next_step_and_steps_show_progress(qapp, tmp_path, monkeypatch):
    from app.qt.main import MainWindow

    # 빈 프로젝트: 표 대신 안내, 큰 버튼은 ‘파일 넣기’
    info, _ = workspace.create_project("빈", "G", root=tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    assert page.body.currentWidget() is page.empty and page.next_btn.text() == "▶ 파일 넣기"
    called = []
    monkeypatch.setattr(page, "add_files", lambda: called.append("add"))
    page.do_next()
    assert called == ["add"]
    # 영역 없는 그룹: ‘영역 지정’ 버튼이 그 그룹을 연다. 꺼진 단계 버튼은 이유를 툴팁으로
    info = _project(tmp_path)
    win.open_project(info.dir)
    assert page.body.currentWidget() is page.tree and page.next_btn.text() == "▶ 영역 지정"
    assert "영역을 지정하세요" in page.next.text()
    monkeypatch.setattr(page, "_open_editor", lambda g: called.append(g["name"]))
    page.do_next()
    assert called[-1] == "카드"
    b = page.step_buttons["review"]
    assert not b.isEnabled() and "먼저 ① 글자 추출" in b.toolTip()
    # 추출 중: ① 글자 추출이 ‘지금’, 큰 버튼도 같은 동작
    info2, _fd = _project_with_extract(tmp_path / "x")
    win2 = MainWindow(root=tmp_path / "x")
    win2.open_project(info2.dir)
    p2 = win2.project
    assert p2.ov["next_key"] == "extract" and p2.step_buttons["extract"].property("step") == "now"
    assert p2.next_btn.text() == "▶ ① 글자 추출"
    monkeypatch.setitem(p2.step_fns, "extract", lambda: called.append("extract"))
    p2.do_next()
    assert called[-1] == "extract"
    # 파일 표: 쉬운 표기
    fi = p2.tree.topLevelItem(0).child(0).child(0)
    assert fi.text(3) == "2/3장" and fi.text(4) == "—" and fi.text(5) == "—" and fi.text(2) == "—"


def test_translated_project_marks_done_steps(qapp, tmp_path):
    from app.qt.main import MainWindow

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    st = page.step_states()
    assert st["translate"] == "done" and st["compose"] == "done"
    assert st["results"] == "now" and page.next_btn.text() == "▶ 결과 보기"
    b = page.step_buttons["translate"]
    assert b.text().endswith("✓") and b.property("step") == "done" and "끝난 단계" in b.toolTip()
    fi = page.tree.topLevelItem(0).child(0).child(0)
    assert fi.text(4) == "완료" and fi.text(5) == "완료"
    assert "v" not in page.sub.text()  # 용어집 버전은 ‘N번째 확정본’으로


def test_card_limit_banner_and_turn_off(qapp, tmp_path):
    from app.qt.main import MainWindow

    info = _project(tmp_path)
    service.set_card_limit(info.dir, 2)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    assert not page.banner.isHidden() and "앞 2장만" in page.banner_text.text()
    assert "(시험)" in page.tree.topLevelItem(0).child(0).child(0).text(3)
    page.turn_off_card_limit()
    assert page.banner.isHidden() and service.project_overview(info.dir)["card_limit"] is None


def test_error_boxes_say_why_and_what_to_do(qapp, monkeypatch):
    from app.qt.dialogs import UNKNOWN_TODO, explain_error, show_failure, show_problem

    got = _boxes(monkeypatch)
    # 파일이 열려 있음: 쉬운 안내, 원문은 ‘자세히 보기’
    raw = "[Errno 13] Permission denied: 'C:/x/검수.xlsx'\n\nTraceback (most recent call last):\n  File ..."
    show_failure(None, "검수 엑셀을 만들지 못했습니다", raw)
    title, why, todo, detail = got[-1]
    assert title == "검수 엑셀을 만들지 못했습니다" and "열려 있어" in why and "닫고" in todo
    assert "Permission denied" not in why + todo and "Traceback" in detail and "Permission denied" in detail
    # 사용 한도로 멈춤: 언제 다시 하면 되는지
    show_problem(None, "번역을 끝내지 못했습니다", "rate limit (429)", retry_after="2026-11-05 14:30:00")
    _t, why, todo, detail = got[-1]
    assert "사용 한도" in why and "2026-11-05 14:30:00 이후" in todo and "rate limit" in detail
    # 크레딧 부족: 기다려도 풀리지 않는다 (글에 ‘사용 한도’가 있어도 ‘잠시 뒤 다시’라고 하지 않는다)
    for raw in ("API 크레딧·사용 한도 부족 (충전하거나 한도를 올린 뒤 다시 실행)",
                "Error code: 400 - Your credit balance is too low to access the Anthropic API"):
        why, todo = explain_error(raw)
        assert "크레딧" in why and "충전" in todo and "로그인 방식" in todo and "잠시 뒤" not in todo
    # 네트워크·서버 문제로 멈춤: 다시 할 시각이 있어도 사용 한도라고 하지 않는다
    for raw, want in (("네트워크 연결 오류", "인터넷"), ("API 서버가 바쁨·오류(529)", "서버가 바쁘"),
                      ("Claude Code 응답이 너무 오래 걸림 (다시 실행하면 이어 감)", "응답이 너무 늦")):
        show_problem(None, "번역을 끝내지 못했습니다 (멈춤)", raw, retry_after="2026-11-05 14:30:00")
        _t, why, todo, detail = got[-1]
        assert want in why and "한도" not in why and "14:30:00 이후" in todo and raw in detail
    # 로그인 문제
    assert "로그인 방식" in explain_error("NotAvailable: Claude Code에 로그인되어 있지 않습니다")[1]
    # 모르는 오류: 다시 해 보고 ‘자세히 보기’ 내용을 알려 달라고
    show_failure(None, "글자 지우기를 끝내지 못했습니다", "ZeroDivisionError: division by zero\nTraceback ...")
    _t, why, todo, detail = got[-1]
    assert todo == UNKNOWN_TODO and "ZeroDivisionError" not in why and "ZeroDivisionError" in detail
    # 문제 목록(items)이면 첫 항목 + 나머지 건수, ‘자세히 보기’에는 문제별로 묶어서
    show_problem(None, "용어집을 가져오지 못했습니다", todo="엑셀을 고치세요.",
                 items=["번역이 비어 있음: 炎", "번역이 비어 있음: 氷"])
    _t, why, todo, detail = got[-1]
    assert why.startswith("번역이 비어 있음: 炎") and "외 1건" in why and todo == "엑셀을 고치세요."
    assert detail.startswith("번역이 비어 있음 (2건)") and "  - 氷" in detail
    # 줄글 이유(목록 아님)는 묶지 않고 그대로
    show_problem(None, "칸을 저장하지 못했습니다", "원문 칸: 알 수 없는 응답\n같은 칸을 한 번 더 저장해 보세요", "다시 하세요.")
    _t, why, _todo, detail = got[-1]
    assert why == "원문 칸: 알 수 없는 응답\n같은 칸을 한 번 더 저장해 보세요"
    assert "(1건)" not in (detail or "") and "기타" not in (detail or "")


def test_step_failures_use_plain_error_boxes(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.qt.main import MainWindow

    got = _boxes(monkeypatch)
    info = _project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    act._translate_done(SimpleNamespace(state="paused", reason="사용 한도에 걸림", retry_after="2026-11-05 14:30:00"))
    title, why, todo, _d = got[-1]
    assert title.startswith("번역을 끝내지 못했습니다") and "사용 한도" in why and "14:30:00 이후" in todo
    from app.qt.step_common import _fail

    _fail(win.project, "PermissionError: [WinError 32] 다른 프로세스가 파일을 사용 중\nTraceback ...")
    title, why, todo, detail = got[-1]
    assert title == "작업을 끝내지 못했습니다" and "닫고" in todo and "WinError 32" in detail


def test_region_editor_per_card_copy_rest_reset_and_sync_by_name(qapp, tmp_path, monkeypatch):
    """카드마다 영역: 나머지 카드에 복사(빈 카드만/모두) · 초기화(이 카드/모두) · 설정은 같은 이름 영역에 함께."""
    from PySide6.QtWidgets import QMessageBox

    from app.qt import region_editor as re_mod
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)  # 3쪽
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    ed.per_card.setChecked(True)
    fname = Path(g["files"][0]["dir"]).name
    ed._cards()[f"{fname}/3"] = {"regions": [{"name": "다른", "kind": "text",
                                              "rect": {"x": 0.5, "y": 0.5, "w": 0.2, "h": 0.1}}], "protect_rects": []}
    answers = iter([0, 1])  # 처음: 빈 카드에만, 다음: 모두 덮어쓰기
    monkeypatch.setattr(re_mod, "ask_choice", lambda *a, **k: next(answers))
    ed.copy_to_rest()
    assert ed._cards()[f"{fname}/2"]["regions"][0]["name"] == "이름"
    assert ed._cards()[f"{fname}/3"]["regions"][0]["name"] == "다른"  # 영역 있던 카드는 그대로
    ed.copy_to_rest()
    assert ed._cards()[f"{fname}/3"]["regions"][0]["name"] == "이름"
    # 설정은 같은 이름 영역에 함께 (위치는 카드마다)
    ed._cards()[f"{fname}/2"]["regions"][0]["rect"] = {"x": 0.2, "y": 0.6, "w": 0.3, "h": 0.1}
    ed.items()[0].setSelected(True)
    ed.f_rotate.setChecked(True)
    ed.f_name.setText("위 효과")
    ed._from_form()
    r2 = ed._cards()[f"{fname}/2"]["regions"][0]
    assert r2["name"] == "위 효과" and r2["style"]["rotate"] == 180 and r2["rect"]["y"] == 0.6
    assert "적용했습니다" in ed.status.text()
    # 초기화: 이 카드만 -> 모든 카드
    answers2 = iter([0, 1])
    monkeypatch.setattr(re_mod, "ask_choice", lambda *a, **k: next(answers2))
    ed.reset_regions()
    assert ed.items() == [] and f"{fname}/2" in ed._cards()
    ed.reset_regions()
    ed._stash_card()
    assert not any(v.get("regions") for v in ed._cards().values())
    ed.dirty = False


def test_region_editor_shortcuts_and_fit_without_scrollbars(qapp, tmp_path):
    from PySide6.QtGui import QKeyEvent

    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)  # 3쪽
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}},
        {"name": "본문", "rect": {"x": 0.1, "y": 0.5, "w": 0.6, "h": 0.2}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.resize(900, 600)
    ed.show()
    qapp.processEvents()
    v = ed.view
    # 화면에 맞춤: 카드 전체가 보이고 스크롤 막대 없음
    vis = v.mapToScene(v.viewport().rect()).boundingRect()
    assert vis.contains(ed.scene.page_rect)
    assert not v.verticalScrollBar().isVisible() and not v.horizontalScrollBar().isVisible()

    def key(k, mods=Qt.KeyboardModifier.NoModifier):
        v.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, k, mods))

    key(Qt.Key.Key_T)
    assert ed.scene.add_kind == "text"
    key(Qt.Key.Key_T)
    assert ed.scene.add_kind is None
    key(Qt.Key.Key_End)
    assert ed.page_spin.value() == 3
    key(Qt.Key.Key_Home)
    assert ed.page_spin.value() == 1
    ed._key_action("next_region")
    assert ed.selected().name == "이름"
    ed._key_action("next_region")
    assert ed.selected().name == "본문"
    key(Qt.Key.Key_R)
    assert ed.selected().data["style"]["rotate"] == 180
    ed.duplicate_selected()
    assert [i.name for i in ed.items()] == ["이름", "본문", "본문2"]
    ed.scene.clearSelection()
    ed.copy_regions()  # 고른 것 없으면 이 카드 전부
    assert len(ed._clip) == 3
    ed.paste_regions()
    assert len(ed.items()) == 6 and len({i.name for i in ed.items()}) == 6  # 이름은 겹치지 않게
    ed.dirty = False
    ed.close()


def _two_group_project(tmp_path):
    info = _project(tmp_path)
    service.add_files(info.dir, [_pdf(tmp_path / "in" / "more.pdf")], "둘째", new_group=True)
    return info


def test_project_tree_all_row_scope_and_buttons_use_selection(qapp, tmp_path, monkeypatch):
    """그리드 맨 위 ‘전체’. 작업·결과 버튼은 고른 범위(전체·그룹·파일)에 대해 한다."""
    from app.qt import results as res_mod
    from app.qt.main import MainWindow

    info = _two_group_project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    allit = page.tree.topLevelItem(0)
    assert page.tree.topLevelItemCount() == 1 and allit.childCount() == 2
    assert page.scope() == ("전체", None) and "전체" in page.scope_label.text()
    g2 = next(allit.child(i) for i in range(allit.childCount()) if allit.child(i).text(0).startswith("둘째"))
    page.tree.setCurrentItem(g2)
    label, dirs = page.scope()
    assert "둘째" in label and len(dirs) == 1 and "둘째" in page.scope_label.text()
    page.tree.setCurrentItem(g2.child(0))
    assert page.scope()[0].startswith("파일") and len(page.scoped_files()) == 1
    # 새로 고쳐도 고른 항목 유지
    page.refresh()
    assert page.scope()[0].startswith("파일")
    # 오른쪽 클릭 ‘글자 지우기…’: 고른 파일만 erase_project(files=...)로 (묻지 않음)
    seen = {}

    def fake_run(parent, title, job, done, fail, **k):
        seen["files"] = job.kwargs.get("files")
        job.signals.done.emit(service.ProjectStepResult("done"))  # run_exclusive가 뒤에서 지우기를 놓아 준다
        done(service.ProjectStepResult("done"))
    monkeypatch.setattr(res_mod.worker, "run_with_dialog", fake_run)
    monkeypatch.setattr(res_mod.QMessageBox, "information", lambda *a, **k: None)
    all_dirs = [f["dir"] for g in page.ov["groups"] for f in g["files"]]
    monkeypatch.setattr(service, "files_needing_erase",  # 아직 안 지운 파일들 (지울 것만 지운다)
                        lambda _p, files=None, **_k: [str(d) for d in (files if files is not None else all_dirs)])
    import app.qt.dialogs as dlg_mod

    monkeypatch.setattr(dlg_mod, "ask_choice", lambda *a, **k: pytest.fail("묻지 않아야 함"))
    for g in page.ov["groups"]:
        g["has_regions"] = True  # 이 시험 프로젝트는 영역이 없다: 영역이 있는 것으로
    page.erase_selected()
    assert seen["files"] == sorted(str(d) for d in dirs)
    page.select_all()
    for g in page.ov["groups"]:
        g["has_regions"] = True
    page.erase_selected()
    assert seen["files"] == sorted(str(d) for d in all_dirs) and page.scope()[0] == "전체"
    assert page.bg.holds == 0 and page.bg.idle


def test_extract_asks_all_or_selected_and_moves_grid_to_all(qapp, tmp_path, monkeypatch):
    from app.qt import steps as steps_mod
    from app.qt.main import MainWindow

    info = _two_group_project(tmp_path)
    for g in service.project_overview(info.dir)["groups"]:
        service.save_region_template(g["dir"], {"regions": [
            {"name": "이름", "kind": "text", "rect": {"x": 0.1, "y": 0.7, "w": 0.6, "h": 0.15}}]})
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    page.tree.setCurrentItem(page.tree.topLevelItem(0).child(1))
    asked = []
    answers = iter([1, 0])  # 처음: 고른 항목만, 다음: 전체
    monkeypatch.setattr("app.qt.dialogs.ask_choice", lambda *a, **k: (asked.append(a[2]), next(answers))[1])

    class FakeDlg:
        def __init__(self, *a, **k):
            pass

        def exec(self):
            return True

        def card_limit(self):
            return None

        def choice(self):
            return None, "double-check", "claude-code"
    monkeypatch.setattr(steps_mod, "ExtractDialog", FakeDlg)
    runs = []
    monkeypatch.setattr(steps_mod.StepActions, "_run_extract", lambda self, files, m, e: runs.append(files))
    page.steps.extract()
    assert len(runs[0]) == 1 and "고른" not in asked[0]
    page.steps.extract()
    assert runs[1] is None and page.tree.currentItem() is page.tree.topLevelItem(0)  # 전체로 옮김
    # 이미 ‘전체’를 고른 상태면 묻지 않는다
    page.steps.extract()
    assert len(asked) == 2 and runs[2] is None


def test_reset_keeps_files_and_regions_unlike_delete(qapp, tmp_path, monkeypatch):
    from app.qt.main import MainWindow

    info, fd = _project_with_extract(tmp_path)
    (fd / "cleared").mkdir()
    (fd / "cleared" / "cleared.pdf").write_bytes(b"x")
    (fd / "translated").mkdir()
    workspace.set_status(workspace.load_project_info(info.dir), "translated")
    r = service.reset_files(info.dir, [fd], "output")
    assert len(r["moved"]) == 2 and not (fd / "cleared").exists() and (fd / "extract").exists()
    assert workspace.load_project_info(info.dir).status == "translated"
    # 화면: 전체 초기화 -> 추출부터 모두
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    monkeypatch.setattr("app.qt.dialogs.ask_choice", lambda *a, **k: 1)
    win.project.reset_selected()
    assert not (fd / "extract").exists() and (fd / "source").exists()
    assert (Path(service.project_overview(info.dir)["groups"][0]["dir"]) / "regions.json").exists()
    assert workspace.load_project_info(info.dir).status == "extracting"


def test_scoped_service_steps(tmp_path):
    info = _two_group_project(tmp_path)
    fds = workspace.file_dirs(workspace.load_project_info(info.dir))
    assert service.scoped_file_dirs(workspace.load_project_info(info.dir), None, [fds[1]]) == [fds[1]]
    r = service.erase_project(info.dir, files=[fds[1]])
    assert [f["file"] for f in r.files] == [workspace.file_key(fds[1])]


def test_add_files_new_group_defaults_to_file_name(qapp, tmp_path):
    from app.qt.dialogs import AddFilesDialog

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    dlg = AddFilesDialog(info.dir, files=[str(tmp_path / "in" / "Monster Cards.pdf")])
    assert dlg.r_new.isChecked() and dlg.new_name.text() == "Monster Cards"
    dlg.new_name.setText("내 이름")
    dlg.files.addItem(str(tmp_path / "in" / "other.pdf"))
    assert dlg.new_name.text() == "내 이름"  # 사람이 고친 이름은 그대로


def test_region_editor_select_keeps_view_and_zoom_pan(qapp, tmp_path):
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    service.save_region_template(g["dir"], {"regions": [
        {"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}},
        {"name": "본문", "rect": {"x": 0.1, "y": 0.8, "w": 0.6, "h": 0.1}}]})
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.resize(900, 600)
    ed.show()
    qapp.processEvents()
    before = (ed.view.transform().m11(), ed.view.horizontalScrollBar().value(), ed.view.verticalScrollBar().value())
    ed.list.setCurrentRow(1)
    qapp.processEvents()
    assert (ed.view.transform().m11(), ed.view.horizontalScrollBar().value(),
            ed.view.verticalScrollBar().value()) == before  # 카드가 움직이지 않는다
    s0 = ed.view.transform().m11()
    ed.view.zoom(1.25)
    assert abs(ed.view.transform().m11() / s0 - 1.25) < 1e-6 and not ed.view.auto_fit
    ed.view.fit_again()
    assert ed.view.auto_fit
    ed.dirty = False
    ed.close()


def test_project_names_unique_per_game_and_new_project_dialog_defaults(qapp, tmp_path):
    from app.qt.dialogs import NewProjectDialog

    a, _ = workspace.create_project("기본판", "게임A", root=tmp_path)
    b, _ = workspace.create_project("기본판", "게임B", root=tmp_path)  # 다른 게임이면 같은 이름도 된다
    assert a.dir != b.dir and b.name == "기본판" and b.game == "게임B"
    try:
        workspace.create_project("기본판", "게임A", root=tmp_path)
        raise AssertionError("같은 게임에 같은 이름은 안 된다")
    except FileExistsError:
        pass
    # 창: 게임이 먼저, 새 게임이면 프로젝트 이름 = 게임 이름, 기존 게임이면 비움
    dlg = NewProjectDialog(tmp_path)
    form = dlg.form  # 흰 카드 안의 입력 칸 묶음
    assert form.itemAt(0, form.ItemRole.FieldRole).widget() is dlg.game
    dlg.game.setCurrentText("새게임")
    assert dlg.name.text() == "새게임"
    dlg.game.setCurrentText("게임A")
    assert dlg.name.text() == ""
    dlg.name.setText("내 프로젝트")
    dlg.name.textEdited.emit("내 프로젝트")
    dlg.game.setCurrentText("또다른게임")
    assert dlg.name.text() == "내 프로젝트"  # 사람이 넣은 이름은 그대로
    dlg2 = NewProjectDialog(tmp_path, game="게임B")
    assert dlg2.name.text() == ""


def test_extract_summary_counts_cards_not_files(qapp, tmp_path):
    from app.qt.main import MainWindow

    info = _project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    n = sum(f["included"] for f in page.scoped_files())
    s = page.steps.extract_summary()
    assert f"카드 {n}장" in s and "파일" in s
    win.close()


def test_login_shows_banner_image_only_at_startup(qapp):
    from app.qt.login import LOGIN_IMAGE, LoginDialog

    assert LOGIN_IMAGE.exists()
    d1 = LoginDialog(None, first_run=True)
    assert d1.banner is not None and not d1.banner.pixmap().isNull()
    assert d1.banner.pixmap().width() <= 620
    d2 = LoginDialog(None, first_run=False)  # 파일 > 로그인 방식에서 열 때는 그림 없이
    assert d2.banner is None


# ---------------------------------------------------------------- 화면 재구성 (UI 제안)
def test_hint_bar_and_primary_helpers(qapp):
    from PySide6.QtWidgets import QDialogButtonBox

    from app.qt.dialogs import PRIMARY_QSS, hint_bar, set_hint, set_ok_text

    lb = hint_bar("안내", "todo")
    assert lb.text() == "안내" and "#FFE066" in lb.styleSheet() and lb.wordWrap()
    set_hint(lb, "끝", "done")
    assert "#D9EAD3" in lb.styleSheet() and lb.property("hint_kind") == "done"
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    set_ok_text(bb, "넣기")
    assert bb.button(QDialogButtonBox.StandardButton.Ok).styleSheet() == PRIMARY_QSS
    bb2 = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
    set_ok_text(bb2, "넣기", primary=False)
    assert bb2.button(QDialogButtonBox.StandardButton.Ok).styleSheet() == ""


def test_new_project_dialog_min_width_and_hint(qapp, tmp_path):
    from app.qt.dialogs import NewProjectDialog

    dlg = NewProjectDialog(tmp_path)
    assert dlg.minimumWidth() >= 460
    assert dlg.hint.isHidden()  # 게임을 안 골랐으면 힌트 줄이 없다
    dlg.game.setCurrentText("새게임")
    assert not dlg.hint.isHidden()


def test_add_files_dialog_empty_state(qapp, tmp_path):
    from PySide6.QtWidgets import QDialogButtonBox

    from app.qt.dialogs import AddFilesDialog

    info = _project(tmp_path)
    dlg = AddFilesDialog(info.dir)
    ok = dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
    assert dlg.files_stack.currentWidget() is dlg.empty_hint and not ok.isEnabled()
    assert "#0071E3" in dlg.pick.styleSheet()
    dlg.files.addItem(str(tmp_path / "in" / "cards.pdf"))
    assert dlg.files_stack.currentWidget() is dlg.files and ok.isEnabled() and dlg.pick.styleSheet() == ""


def test_exclude_pages_click_toggles_and_counts(qapp, tmp_path):
    from PySide6.QtTest import QTest

    from app.qt.dialogs import ExcludePagesDialog

    info = _project(tmp_path)
    fd = Path(service.project_overview(info.dir)["groups"][0]["files"][0]["dir"])
    dlg = ExcludePagesDialog(fd, [], "")
    dlg.show()
    qapp.processEvents()
    assert dlg.count.text() == "체크한 쪽: 0쪽" and dlg.checked() == []
    rect = dlg.list.visualItemRect(dlg.list.item(1))
    QTest.mouseClick(dlg.list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())  # 그림을 눌러도 체크
    assert dlg.checked() == [2] and dlg.count.text() == "체크한 쪽: 1쪽 (2쪽)"
    assert dlg.list.item(1).background().color().name().upper() == "#F4B183"
    QTest.mouseClick(dlg.list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert dlg.checked() == []


def test_project_page_layout_next_why_and_menu(qapp, tmp_path):
    from app.qt.main import MainWindow

    info = _project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    assert page.b_reset.text() == "초기화…" and page.b_delete.text() == "삭제…"
    assert page.scope_label.text() == "작업 대상: 전체" and "목록에서" in page.scope_hint.text()
    assert page.next_why.text()  # 영역 지정 단계
    assert page.b_folders.menu().actions()[0].text().startswith("이 그룹")
    assert page.a_folder is not None and page.a_game_folder is not None
    group = page.all_item.child(0)
    page.tree.setCurrentItem(group)
    assert page.scope_label.text().startswith("작업 대상: 그룹") and "전체" in page.scope_hint.text()
    assert [e[0] if e else None for e in page._menu_items("group")] == [
        "영역 지정", "이름 바꾸기…", "폴더 열기", None, "글자 지우기…", "초기화…", "삭제…"]
    assert page.b_rename.isEnabled()  # 그룹을 고르면 이름 바꾸기 버튼이 켜진다
    # 단계 버튼에서 뺀 ‘글자 지우기’는 목록 오른쪽 클릭으로 (미리 지우기·처음부터 다시 지우기)
    assert [e[0] for e in page._menu_items("all") if e] == ["파일 넣기", "글자 지우기…", "초기화…"]
    assert "글자 지우기…" in [e[0] for e in page._menu_items("file") if e]
    assert "영역 지정" in [e[0] for e in page._menu_items("file") if e]
    # 모두 끝난 뒤의 다음 할 일 문구
    page.ov["next_key"] = "results"
    page._sync_next_why()
    assert "⑤ 번역 검수" in page.next_why.text() and "⑥ 한글 넣기" in page.next_why.text()
    page.ov["next_key"] = "extract"
    page._sync_next_why()
    assert "대상:" in page.next_why.text()


def test_home_buttons_follow_selection(qapp, tmp_path):
    from app.qt.main import MainWindow

    _project(tmp_path)
    win = MainWindow(root=tmp_path)
    home = win.home
    home.tree.setCurrentItem(None)
    assert not home.b_open.isEnabled() and not home.b_delete.isEnabled()
    g = home.tree.topLevelItem(0)
    home.tree.setCurrentItem(g)
    assert not home.b_open.isEnabled()
    home.tree.setCurrentItem(g.child(0))
    assert home.b_open.isEnabled() and home.b_delete.isEnabled() and home.b_delete.text() == "프로젝트 삭제…"
    from PySide6.QtCore import QThreadPool

    QThreadPool.globalInstance().waitForDone(10000)  # 다음 할 일 열은 작업 스레드가 채운다
    qapp.processEvents()
    assert g.child(0).text(2)  # 다음 할 일 열
    nxt = g.child(0).text(2)
    home.refresh()  # 다시 새로 고치면 지난번 값을 먼저 보인다 (빈칸으로 깜빡이지 않게)
    assert home.tree.topLevelItem(0).child(0).text(2) == nxt


def test_home_next_steps_from_old_refresh_do_not_overwrite_new_list(qapp, tmp_path, monkeypatch):
    """늦게 끝난 예전 새로 고침의 ‘다음 할 일’은 지금 목록에 쓰지도, 새 값 대신 기억하지도 않는다.
    작업이 도는 동안 다시 새로 고치면 두 번째 작업을 겹쳐 띄우지 않고, 끝난 뒤 새 목록으로 한 번 더 구한다."""
    from PySide6.QtCore import QThreadPool

    from app.qt import worker as worker_mod
    from app.qt.main import MainWindow

    _project(tmp_path)
    win = MainWindow(root=tmp_path)
    home = win.home
    QThreadPool.globalInstance().waitForDone(10000)
    qapp.processEvents()
    it = home.tree.topLevelItem(0).child(0)
    from PySide6.QtCore import Qt

    pdir = str(it.data(0, Qt.ItemDataRole.UserRole)[1]["dir"])
    home._next_steps_done((home._next_gen + 1, {pdir: "새 값"}))  # 지금 차례보다 새 결과가 먼저 들어옴
    QThreadPool.globalInstance().waitForDone(10000)  # 차례가 달라 다시 구한 작업
    qapp.processEvents()
    home._next_steps_done((home._next_gen - 1, {pdir: "예전 값"}))
    QThreadPool.globalInstance().waitForDone(10000)
    qapp.processEvents()
    assert it.text(2) != "예전 값" and home._next_known[pdir] != "예전 값"

    started = []
    real_start = worker_mod.start
    monkeypatch.setattr(worker_mod, "start", lambda job: started.append(job) or real_start(job))
    home.refresh()
    home.refresh()  # 첫 작업이 끝나기 전
    assert len(started) == 1
    QThreadPool.globalInstance().waitForDone(10000)
    qapp.processEvents()
    QThreadPool.globalInstance().waitForDone(10000)
    qapp.processEvents()
    assert len(started) == 2 and home._next_job is None  # 끝난 뒤 새 목록으로 한 번 더


def test_region_editor_guide_form_hint_and_save_button(qapp, tmp_path):
    from PySide6.QtCore import QPointF
    from PySide6.QtTest import QTest

    from app.qt.dialogs import PRIMARY_QSS
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.show()
    qapp.processEvents()
    assert "+ 글자 영역" in ed.guide.text() and ed.guide.property("hint_kind") == "todo"
    assert ed.cards_bar.isHidden() and ed.form_box.isHidden() and not ed.form_hint.isHidden()
    assert ed.reset_btn.text() == "초기화…" and ed.save_btn.styleSheet() == PRIMARY_QSS  # 저장하고 닫기는 늘 주 단추
    ed._set_add_kind("text")
    vp = ed.view.viewport()
    c0 = ed.view.mapFromScene(QPointF(100, 100))
    c1 = ed.view.mapFromScene(QPointF(300, 200))
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=c0)
    QTest.mouseMove(vp, c1)
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=c1)
    assert len(ed.items()) == 1
    assert "저장하지 않은 변경" in ed.guide.text() and ed.guide.property("hint_kind") == "warn"
    assert ed.save_btn.styleSheet() == PRIMARY_QSS
    assert not ed.form_box.isHidden() and ed.form_hint.isHidden()
    assert not ed.g_style.isHidden()
    ed.f_kind.setCurrentIndex(ed.f_kind.findData("protect"))
    assert ed.g_style.isHidden() and ed.g_erase.isHidden() and not ed.f_ocr_exclude.isHidden()
    ed.f_kind.setCurrentIndex(ed.f_kind.findData("text"))
    assert not ed.g_style.isHidden() and ed.f_ocr_exclude.isHidden()
    assert ed.save() is True
    assert "① 글자 추출" in ed.guide.text() and ed.save_btn.styleSheet() == PRIMARY_QSS
    ed.per_card.blockSignals(True)
    ed.per_card.setChecked(True)
    ed.per_card.blockSignals(False)
    ed._update_card_info()
    assert not ed.cards_bar.isHidden()
    ed.dirty = False


def test_reading_diff_html_highlights_only_differences():
    from app.qt.step_common import DIFF_STYLE, diff_html

    a, b = diff_html(["盗賊フェレット", "盗掘フェレット"], 1)
    assert f'<span style="{DIFF_STYLE}">賊</span>' in a and f'<span style="{DIFF_STYLE}">掘</span>' in b
    assert "フェレット" in a and "<span" not in a.split("</span>")[1]  # 같은 곳은 그대로
    x, y = diff_html(["a<b>\n4", "a<b>\n４"], 1)  # 글은 이스케이프, 줄바꿈은 <br>
    assert x.startswith("a&lt;b&gt;<br>") and "４</span>" in y and "<b>" not in x
    same = diff_html(["竜", "竜"], 1)
    assert same == ["竜", "竜"]
    # 아이콘 토큰은 한 덩어리로 비교한다
    p, q = diff_html(["[[sword]]が", "[[book]]が"], 1)
    assert f'<span style="{DIFF_STYLE}">[[book]]</span>が' == q


def test_fill_icon_names_uses_confirmed_names():
    from app.qt.step_common import fill_icon_names

    src = "A-007\nプレイ時効果\n[[sword]] [[sword]]\n文明[[book]]が４以下なら[[number_1]]を得る"
    sonnet = "プレイ時効果\n文明[[?]]が4以下なら[[?]]を得る"
    opus = "A-007\nプレイ時効果\n[[?]] [[?]]\n文明[[?]]が４以下なら[[?]]を得る"
    assert fill_icon_names(opus, src) == src
    assert fill_icon_names(sonnet, src) == "プレイ時効果\n文明[[book]]が4以下なら[[number_1]]を得る"
    # 사전에서 정한 이름만 (정하지 않은 것은 [[?]] 그대로)
    assert fill_icon_names(sonnet, src, {"book"}) == "プレイ時効果\n文明[[book]]が4以下なら[[?]]を得る"
    assert fill_icon_names("文[[?]]", "文[[?]]") == "文[[?]]"
    # 아이콘 수가 같으면 옆 글자·빈칸이 달라도 순서대로 이름을 붙인다 (예전에는 [[?]]로 남았다)
    assert fill_icon_names("2 [[?]] [[?]]", "2[[crate]] [[book]]") == "2 [[crate]] [[book]]"
    assert fill_icon_names("[[?]]工房 / [[?]]馬車", "[[workshop]]/[[wagon]]\n工房 馬車") == "[[workshop]]工房 / [[wagon]]馬車"
    # 원문 아이콘을 모두 정했는데 읽은 아이콘이 더 많으면: 짝이 없는 [[?]]는 ‘아이콘 아님’으로 뺀 자리라 뺀다 (1.20.0)
    assert fill_icon_names("[[?]]のとき [[?]]を得る", "のとき [[seal]]を得る") == "のとき [[seal]]を得る"


def _project_with_icon_cell(tmp_path):
    """3쪽 이름 칸: 두 번 읽은 결과가 다르고, 원문에는 아이콘 이름을 정해 넣은 상태."""
    from app import icons

    info, fd = _project_with_extract(tmp_path)
    icons.save_dictionary(workspace.load_project_info(info.dir),
                          {"game": "G", "icons": {"sword": {"file": "sword.png"}, "book": {"file": "book.png"}}})
    (fd / "extract" / "pages" / "page-003.json").write_text(json.dumps({"page": 3, "model": "claude-sonnet-5-5", "regions": {
        "이름": {"source": "[[sword]] 文明[[book]]が４以下", "uncertain": True,
                "note": "두 모델이 다르게 읽음 (claude-sonnet-5-5: x / claude-opus-5-5: y). 二文字目が薄い",
                "readings": [{"model": "claude-sonnet-5-5", "source": "文明[[?]]が4以下"},
                             {"model": "claude-opus-5-5", "source": "[[?]] 文明[[?]]が４以下"}]},
        "태그": {"source": ["人族"], "uncertain": False, "note": ""}}}, ensure_ascii=False), encoding="utf-8")
    return info, fd


def test_result_viewer_colors_and_footer(qapp, tmp_path):
    from app.qt.results import ResultViewer

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    assert "문제 있는 쪽 0" in v.info.text() and "번역·글꼴·크기·정렬·지우기 방식을 고치고 저장" in v.footer.text()
    assert v.state_chip.text() in ("문제 없음", "알림 있음") and "1쪽" in v.title.text()
    assert v.only.text() == "문제 있는 쪽만 보기"
    assert v.regions.count() >= 1
    r = service.test_run(fd, "2", out_root=tmp_path / "runs")
    v2 = ResultViewer([("시험", r.run_dir)])
    assert "시험 결과입니다" in v2.footer.text() and "바꿀 수 없습니다" in v2.erase_hint.text()


def _g(name, files):
    return {"name": name, "dir": f"D/{name}", "files": files}


def _f(**k):
    return {"included": 3, "erased": False, "translated": False, "composed": False, "dir": "x", "key": "k", **k}


def test_group_pick_dialog_only_ready_groups_and_card_count(qapp):
    """한글 넣기·시험 실행의 그룹 고르기: 할 수 있는 그룹만 고를 수 있고, 시험 실행은 몇 장인지도 고른다."""
    from app.qt.results import GroupPickDialog, OutputActions

    ready = _g("카드", [_f(erased=True, translated=True), _f(erased=True, translated=True, composed=True)])
    not_erased = _g("아이템", [_f(translated=True)])
    not_translated = _g("규칙", [_f(erased=True)])
    dlg = GroupPickDialog("⑥ 한글 넣기", [not_translated, ready, not_erased], OutputActions._can_compose)
    assert not dlg.radios.button(0).isEnabled() and "④ 전체 번역" in dlg.radios.button(0).text()
    assert dlg.radios.button(1).isChecked() and dlg.chosen() is ready and "한글 1/2" in dlg.radios.button(1).text()
    assert dlg.radios.button(2).isEnabled()  # 아직 안 지운 그룹도 고를 수 있다 (⑥이 먼저 지운다)
    untranslated = _g("던전", [_f()])
    t = GroupPickDialog("시험 실행", [untranslated, ready, not_erased], OutputActions._can_test, cards=True,
                        current=not_erased)
    assert not t.radios.button(0).isEnabled()  # 번역 전 그룹은 시험 못 함
    assert t.chosen() is not_erased and t.n.maximum() == 3  # 목록에서 고른 그룹이 먼저 (시험은 스스로 지운다)
    t.radios.button(1).setChecked(True)
    assert t.chosen() is ready and t.n.maximum() == 6  # 3장 x 2파일
    assert OutputActions._can_test(_g("빈", []))[0] is False


def test_compose_picks_group_when_all_selected(qapp, tmp_path, monkeypatch):
    """목록에서 ‘전체’를 고른 채 ⑥: 그룹이 하나면 묻지 않고 그 그룹으로, 둘이면 그룹 고르기 창."""
    from app.qt import results as res_mod

    class Page:
        def __init__(self, groups):
            self.ov = {"groups": groups}
            self.picked = None

        def _selected(self):
            return ("all", None)

        def select_group(self, g):
            self.picked = g

    one = _g("카드", [_f(erased=True, translated=True)])
    page = Page([one])
    acts = res_mod.OutputActions(page)
    assert acts._pick_group("⑥ 한글 넣기", acts._can_compose) and page.picked is one
    other = _g("아이템", [_f(translated=True)])
    page2 = Page([other, one])
    shown = {}

    class Dlg:
        def __init__(self, title, groups, check, parent=None, **k):
            shown["n"] = len(groups)

        def exec(self):
            return True

        def chosen(self):
            return one
    monkeypatch.setattr(res_mod, "GroupPickDialog", Dlg)
    acts2 = res_mod.OutputActions(page2)
    assert acts2._pick_group("⑥ 한글 넣기", acts2._can_compose) and shown["n"] == 2 and page2.picked is one


# ---------------------------------------------------------------- 앱 전체 모양 (theme)
def test_theme_applies_whole_app_style_and_restores(qapp, tmp_path):
    """테마: Fusion + 스타일시트(둥근 칸·주/보조/위험 버튼)를 앱에 입힌다. 화살표·체크 그림 파일도 만든다."""
    from pathlib import Path as _P

    from app.qt import theme
    from app.qt.main import MainWindow

    old_sheet, old_pal = qapp.styleSheet(), qapp.palette()
    try:
        theme.apply(qapp)
        sheet = qapp.styleSheet()
        assert "QPushButton" in sheet and "border-radius" in sheet and 'danger="true"' in sheet
        for name in ("down", "up", "check", "dot"):
            assert f"{name}.svg" in sheet
        for line in sheet.splitlines():
            if "url(" in line:
                assert _P(line.split("url(", 1)[1].split(")", 1)[0]).exists()
        theme.apply(qapp)  # 두 번 불러도 괜찮다
        info = _project(tmp_path)
        win = MainWindow(root=tmp_path)
        assert win.home.b_delete.property("danger") is True
        win.open_project(info.dir)
        page = win.project
        assert page.b_delete.property("danger") is True and page.b_reset.property("danger") is True
        assert page.next_btn.text().startswith("▶ ")
        win.close()
    finally:
        qapp.setStyleSheet(old_sheet)
        qapp.setPalette(old_pal)


def test_file_label_hides_repeated_group_name():
    from app.qt.dialogs import file_label

    assert file_label("카드/카드") == "카드"
    assert file_label("아이템/items_b") == "아이템 › items_b"
    assert file_label("하나") == "하나"


def test_add_files_list_shows_names_but_keeps_paths(qapp, tmp_path):
    """파일 넣기 목록은 파일 이름만 보이고(경로는 말풍선), 넣을 때는 전체 경로를 쓴다."""
    from app.qt.dialogs import AddFilesDialog

    info = _project(tmp_path)
    pdf = str(tmp_path / "in" / "cards.pdf")
    dlg = AddFilesDialog(info.dir, files=[pdf, pdf])
    assert dlg.files.count() == 1  # 같은 파일은 한 번만
    it = dlg.files.item(0)
    assert it.text().startswith("cards.pdf") and it.toolTip().startswith(pdf) and dlg.all_files() == [pdf]
    dlg.files.addItem(str(tmp_path / "in" / "other.pdf"))  # 경로를 글자로만 넣은 줄도 그대로 읽는다
    assert dlg.all_files()[1].endswith("other.pdf")


def test_erase_labels_cover_every_service_key_and_keep_keys():
    """쉬운 말 문구는 service.ERASE_MODES의 모든 키를 덮고, 키 자체는 그대로 둔다(저장값이 문구로 바뀌지 않게)."""
    from app.qt.dialogs import ERASE_LABELS, erase_modes

    keys = [k for k, _ in service.ERASE_MODES]
    assert [k for k, _ in erase_modes()] == keys
    assert set(keys) <= set(ERASE_LABELS)
    assert all(k not in v for k, v in erase_modes() if k != "auto")


def test_theme_survives_unwritable_temp_dir(tmp_path, monkeypatch):
    """임시 폴더에 쓸 수 없어도(읽기 전용·없는 폴더) 테마는 화살표 그림 없이 만들어지고 죽지 않는다.
    앱에 입히는 것은 test_theme_applies_whole_app_style_and_restores가 본다 (남은 창을 모두 다시 칠해 30초 넘게 걸린다)."""
    from app.qt import theme

    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")  # 폴더가 와야 할 자리에 파일 -> mkdir 실패
    monkeypatch.setattr(theme.tempfile, "gettempdir", lambda: str(blocker))
    assert theme._arrow_files() == {}
    sheet = theme.stylesheet()
    assert "QPushButton" in sheet and "url(" not in sheet


def test_translate_done_offers_review_without_erasing(qapp, tmp_path, monkeypatch):
    """④ 번역이 끝나면 엑셀 없이 안내 창만 (‘번역 검수 열기’). 지우기는 뒤에서·⑥ 한글 넣기가 한다 (이어 지우기 체크 없음)."""
    from types import SimpleNamespace

    from app.qt.main import MainWindow

    info = _two_group_project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    assert not hasattr(page.steps, "_erase_option")
    exported, ran = [], []
    monkeypatch.setattr(service, "export_project_excel", lambda *a, **k: exported.append(1) or [])
    monkeypatch.setattr("app.qt.steps.worker.run_with_dialog", lambda *a, **k: ran.append(a))
    boxes = []

    class Box:
        class ButtonRole:
            AcceptRole, RejectRole = 0, 1

        def __init__(self, parent=None):
            boxes.append(self)
            self.buttons = []
            self.objs = {}

        def setWindowTitle(self, t): self.title = t
        def setText(self, t): self.text = t
        def addButton(self, t, role):
            self.buttons.append(t)
            self.objs[t] = object()
            return self.objs[t]
        def exec(self): pass
        def clickedButton(self): return self.objs["번역 검수 열기"]
    monkeypatch.setattr("app.qt.steps.QMessageBox", Box)
    called = []
    monkeypatch.setattr(page.steps, "review_translation", lambda: called.append(1))
    done = SimpleNamespace(state="done", reason="", cells=3, translated=3, from_glossary=0, cached=0,
                           term_mismatch=[], icon_mismatch=[], leftover=["a"], josa_wrong=[], josa_fixed=[])  # 확인할 것이 있으면 창을 유지한다
    page.steps._translate_done(done)
    assert not exported and not ran  # 엑셀도 지우기도 하지 않는다
    assert boxes[0].title == "④ 전체 번역" and "⑤ 번역 검수" in boxes[0].text and "엑셀은 다른 사람에게" in boxes[0].text
    assert boxes[0].buttons == ["번역 검수 열기", "닫기"] and called == [1]


def test_compose_erases_unerased_files_first(qapp, tmp_path, monkeypatch):
    """⑥ 한글 넣기: 범위에 안 지운 파일이 있으면 먼저 지우고(끝나면 글꼴 고르기로), 다 지웠으면 바로 글꼴 고르기."""
    from types import SimpleNamespace

    from app.qt import results as res_mod
    from app.qt.main import MainWindow

    info = _two_group_project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    out = win.project.out
    monkeypatch.setattr(out, "_pick_group", lambda *a, **k: True)
    monkeypatch.setattr(out, "_review_left_ok", lambda: True)
    fonts, ran, problems = [], [], []
    monkeypatch.setattr(out, "_ask_fonts", lambda: fonts.append(1))
    monkeypatch.setattr(res_mod.bg_erase, "run_exclusive", lambda parent, title, job, done, fail: ran.append(
        (title, job, done)))
    monkeypatch.setattr(res_mod, "show_problem", lambda *a, **k: problems.append(a[1]))
    monkeypatch.setattr(service, "files_needing_erase", lambda _p, files=None, include_paused=False:
                        ["B", "A"] if include_paused else [])
    out.compose()
    assert len(ran) == 1 and not fonts
    title, job, done = ran[0]
    assert "글자 지우기" in title and job.kwargs["files"] == ["A", "B"]  # 초기화로 멈춘 파일도 지운다
    done(SimpleNamespace(state="failed", reason="오류", files=[{"file": "a", "state": "failed", "reason": "x"}]))
    assert not fonts and problems and "한글을 넣지 않았습니다" in problems[0]  # 못 지우면 멈춘다
    done(SimpleNamespace(state="done", reason="", files=[{"file": "a", "state": "done", "pages": 2, "warnings": 0}]))
    assert fonts == [1]  # 다 지우면 글꼴 고르기로
    monkeypatch.setattr(service, "files_needing_erase", lambda *a, **k: [])
    ran.clear()
    out.compose()
    assert not ran and fonts == [1, 1]  # 지울 것이 없으면 바로 글꼴 고르기


def test_context_menu_erase_uses_clicked_scope_and_checks_regions(qapp, tmp_path, monkeypatch):
    """오른쪽 클릭 ‘글자 지우기…’: 묻지 않고 그 줄 범위만 지운다. 영역이 없는 그룹·파일이 없으면 알리고 멈춘다."""
    from app.qt import results as res_mod
    from app.qt.main import MainWindow

    info = _two_group_project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    shown, ran, asked = [], [], []
    monkeypatch.setattr(res_mod.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(res_mod.bg_erase, "run_exclusive", lambda parent, title, job, done, fail: ran.append(job))
    monkeypatch.setattr(page.steps, "ask_scope", lambda *a: asked.append(a))
    monkeypatch.setattr(page.bg, "busy_with", lambda _scope: False)  # 뒤에서 지우는 중이 아님
    g = page.ov["groups"][0]
    page.select_group(g)
    g["has_regions"] = True  # 이 시험 프로젝트는 영역이 없다: 영역이 있는 것으로
    monkeypatch.setattr(service, "files_needing_erase", lambda _p, files=None, include_paused=False: list(files or []))
    page.erase_selected()
    assert not asked and len(ran) == 1 and sorted(ran[0].kwargs["files"]) == sorted(str(f["dir"]) for f in g["files"])
    page.ov["groups"][0]["has_regions"] = False
    ran.clear()
    page.erase_selected()
    assert not ran and "영역을 지정하지 않은 그룹" in shown[-1] and g["name"] in shown[-1]


def test_glossary_button_builds_or_opens_and_rebuilds(qapp, tmp_path, monkeypatch):
    """③ 용어집: 후보가 없으면 만들고, 있으면 확정 창. 창의 ‘용어 후보 다시 만들기…’는 창을 닫고 다시 만든다."""
    from app.qt import glossary_review
    from app.qt.main import MainWindow

    info, _fd = _project_with_extract(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    act = win.project.steps
    real_dialog = glossary_review.GlossaryReviewDialog
    calls = []
    monkeypatch.setattr(act, "finish", lambda accept=False: calls.append("finish"))
    act.glossary()  # 추출 중: 만든다
    assert calls == ["finish"]
    win.project.ov["status"] = "glossary_review"
    monkeypatch.setattr(service, "glossary_review_rows", lambda _p: None)
    act.glossary()  # 후보가 없다: 만든다
    assert calls == ["finish", "finish"]
    monkeypatch.setattr(service, "glossary_review_rows", lambda _p: [{"원문 용어": "Gold", "번역": "금"}])

    class Dlg:
        rebuild_on = False
        result_on = None

        def __init__(self, *_a):
            self.result = Dlg.result_on
            self.rebuild = Dlg.rebuild_on
            self.translate_next = Dlg.result_on is not None

        def exec(self):
            calls.append("window")
    monkeypatch.setattr(glossary_review, "GlossaryReviewDialog", Dlg)
    act.glossary()  # 후보가 있다: 확정 창만
    assert calls == ["finish", "finish", "window"]
    Dlg.rebuild_on = True
    act.glossary()  # 창에서 ‘다시 만들기’
    assert calls[-2:] == ["window", "finish"]
    # ‘번역 시작’으로 확정: 확정 알림 없이 ④ 전체 번역(0B-09)과 같은 동작으로
    Dlg.rebuild_on = False
    Dlg.result_on = SimpleNamespace(changed_detail=None, changed=[], version=1, terms=1)
    monkeypatch.setattr(act, "translate", lambda model=None: calls.append(("translate", model)))
    win.project.ov["status"] = "glossary_review"  # 창을 닫으면 화면을 새로 읽는다
    act.glossary()
    assert calls[-2:] == ["window", ("translate", "sonnet")]  # 3A에서 고른 방식을 넘긴다 (기본 보통)
    Dlg.result_on = None
    # 실제 창: 다시 만들기 버튼은 닫으면서 rebuild를 남긴다
    dlg = real_dialog(info.dir, [{"원문 용어": "Gold", "번역": "금"}])
    assert dlg.windowTitle().endswith("③ 용어집") and dlg.rebuild_btn.text() == "용어 후보 다시 만들기…"
    dlg._rebuild()
    assert dlg.rebuild and not dlg.isVisible()


def test_region_editor_skips_excluded_pages(qapp, tmp_path):
    """뺄 쪽으로 정한 쪽은 영역 지정에서 보이지 않는다 (▶·◀·처음·끝·쪽 번호 입력 모두 건너뜀)."""
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)  # 3쪽
    g = service.project_overview(info.dir)["groups"][0]
    fd = Path(g["files"][0]["dir"])
    service.set_pages(fd, [2])
    service.save_region_template(g["dir"], {"regions": [{"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]})
    ed = RegionEditor(Path(g["dir"]), [fd])
    assert ed.page_spin.value() == 1 and "뺀 쪽 1개" in ed.page_total.text()
    ed.step_page(1)
    assert ed.page_spin.value() == 3 and not ed.next_btn.isEnabled()
    ed.step_page(-1)
    assert ed.page_spin.value() == 1 and not ed.prev_btn.isEnabled()
    ed.page_spin.setValue(2)  # 직접 넣어도 건너뛴다
    assert ed.page_spin.value() == 3
    ed.jump_page(0)
    assert ed.page_spin.value() == 1
    assert ed.all_card_keys() == [f"{fd.name}/1", f"{fd.name}/3"]
    # 처음 열 때 기준 쪽이 뺀 쪽이면 다음 보일 쪽에서 연다
    service.set_pages(fd, [1])
    ed2 = RegionEditor(Path(g["dir"]), [fd])
    assert ed2.page_spin.value() == 2
    ed.dirty = ed2.dirty = False


def _delete_current(place):
    """카드 보기 목록에서 지금 자리를 골라 ‘삭제 (아이콘 아님)’ (1.21.0: ‘이 자리는 아이콘 아님’ 버튼은 목록 삭제로 합침)."""
    occ = place._cur()["occ"]
    for k in range(place.items.count()):
        it = place.items.item(k)
        it.setSelected(it.data(Qt.ItemDataRole.UserRole) == occ)
    place.del_btn.click()


def test_release_notes_menu_shows_changelog(qapp, tmp_path, monkeypatch):
    import re
    from pathlib import Path

    from app import version
    from app.qt.main import MainWindow, ReleaseNotesDialog

    # 버전은 import 때 한 번 읽히고 CHANGELOG는 지금 읽힌다: 전체 테스트 도중 버전을 올리면 둘이 어긋나 거짓 실패했다
    # (problems.md 3번). 같은 순간에 파일에서 다시 읽어 맞춘다 (/oh-my-claudecode:correct).
    live = re.search(r'^VERSION = "([^"]+)"', Path(version.__file__).read_text(encoding="utf-8"), re.M).group(1)
    monkeypatch.setattr(version, "VERSION", live)
    monkeypatch.setattr(service, "VERSION", live)
    text = service.release_notes()
    assert text.startswith(f"## {version.VERSION}")  # 지금 버전의 노트가 맨 위
    win = MainWindow(root=tmp_path)
    help_menu = next(a.menu() for a in win.menuBar().actions() if a.text() == "도움말")
    acts = {a.text(): a for a in help_menu.actions()}
    assert "릴리스 노트 (새 기능)…" in acts and "릴리스 노트 (전체: 개발 사항·고친 점 포함)…" in acts
    dlg = ReleaseNotesDialog(win)  # 기본은 전체
    assert version.VERSION in dlg.windowTitle() and version.VERSION in dlg.view.toPlainText()
    assert "app/version.py" not in dlg.view.toPlainText()  # 개발용 안내는 빼고 보여 준다
    full = dlg.view.toPlainText()
    feat = ReleaseNotesDialog(win, "features")
    ft = feat.view.toPlainText()
    assert "새 기능" in feat.windowTitle() and ft and len(ft) < len(full)
    assert "설치 파일:" not in ft and "설치 파일:" in full  # 새 기능 항목 밖의 줄은 뺀다
    # 메뉴 항목이 그 종류의 창을 연다
    shown = []
    import app.qt.main as qm

    orig = qm.ReleaseNotesDialog.exec
    qm.ReleaseNotesDialog.exec = lambda self: shown.append(self.kind) or 0
    try:
        acts["릴리스 노트 (새 기능)…"].trigger()
        acts["릴리스 노트 (전체: 개발 사항·고친 점 포함)…"].trigger()
    finally:
        qm.ReleaseNotesDialog.exec = orig
    assert shown == ["features", "full"]
    assert service.self_check()["release_notes"] is True
    assert "라이선스…" in [a.text() for a in help_menu.actions()]
    from app.qt.main import LicenseDialog

    lic = LicenseDialog(win).view.toPlainText()
    assert "BEER-WARE" in lic and "AmberKimP" in lic and "AGPL" in lic and service.self_check()["license"] is True



def test_result_viewer_edits_translation_and_font_then_recomposes(qapp, tmp_path, monkeypatch):
    """결과 보기에서 한 카드의 번역·글꼴을 고쳐 저장하면 그 파일에 한글만 다시 넣는다 (검수 엑셀은 그대로)."""
    import pymupdf

    from app import card_edits
    from app.qt import results as qres
    from app.qt.results import ResultViewer

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    names = [r["name"] for r in v.current()["regions"]]
    v.regions.setCurrentRow(names.index("이름") + 1)
    assert v.edit_form.isVisible() or v.edit_text.toPlainText() == "안녕"
    assert v.edit_text.toPlainText() == "안녕" and not v.redo_btn.isEnabled()
    v.edit_text.setPlainText("반가워")
    font = next(f["file"] for f in service.font_choices() if "gaegu" in f["file"].lower())
    v.edit_font.setCurrentIndex(v.edit_font.findData(font))
    assert v.redo_btn.isEnabled() and "저장하지 않은" in v.edit_note.text()
    png = service.card_preview(fd, 1, "이름", "반가워", font)
    assert png and png[1:4] == b'PNG'
    ran = {}

    def run_now(_parent, _title, job, on_done, _on_fail=None, cancellable=True):  # 작업 스레드 대신 바로
        ran["fn"] = job.fn
        on_done(job.fn(*job.args, **job.kwargs))

    monkeypatch.setattr(qres.worker, "run_with_dialog", run_now)
    v.save_edit()
    assert ran["fn"] is service.recompose_file  # 지우기 방식은 그대로라 다시 지우지 않는다
    assert card_edits.load(fd) == {1: {"이름": {"ko": "반가워", "base": "안녕"}}}
    with pymupdf.open(fd / "translated" / "translated.pdf") as d:
        assert "반가워" in d[0].get_text() and "안녕" in d[1].get_text()  # 2쪽은 그대로
    rep = json.loads((fd / "translated" / "report.json").read_text(encoding="utf-8"))
    assert rep["pages_detail"][0]["regions"]["이름"]["font_file"] == font
    again = service.card_edit_info(fd, 1, "이름")
    assert again["ko"] == "반가워" and again["edited"] and again["base"] == "안녕" and again["font"] == font
    # 원래대로 저장하면 고친 것을 지운다
    service.save_card_edit(fd, 1, "이름", text="안녕", font=None, set_font=True)
    assert card_edits.load(fd) == {} and service.card_edit_info(fd, 1, "이름")["font"] == ""


def test_card_edit_yields_to_newer_excel_edit(tmp_path):
    """결과 보기에서 고친 뒤 검수 엑셀에서 같은 칸을 고치면 엑셀이 우선 (몰래 덮지 않는다)."""
    from app import card_edits

    cards = {1: {"page": 1, "이름": {"source": "HELLO", "ko": "안녕"}}}
    fd = tmp_path / "f"
    fd.mkdir()
    card_edits.set_text(fd, 1, "이름", "반가워", "안녕")
    out, notes = card_edits.apply(fd, cards)
    assert out[1]["이름"]["ko"] == "반가워" and out[1]["이름"]["source"] == "HELLO" and not notes
    assert cards[1]["이름"]["ko"] == "안녕"  # 원래 dict는 그대로
    newer = {1: {"page": 1, "이름": {"source": "HELLO", "ko": "어서 와"}}}
    out, notes = card_edits.apply(fd, newer)
    assert out[1]["이름"]["ko"] == "어서 와" and notes
    # 번역이 아예 없던 칸에도 넣는다 (원문은 찾아서)
    card_edits.set_text(fd, 2, "이름", "새 번역", None)
    out, _ = card_edits.apply(fd, {}, lambda p, r: "SRC")
    assert out[2]["이름"] == {"source": "SRC", "ko": "새 번역"}


def test_rename_group_keeps_review_excel_working(qapp, tmp_path):
    """그룹 이름을 바꿔도 폴더·결과가 따라가고, 예전 이름으로 만든 게임 검수 엑셀을 계속 찾는다."""
    from app.excel_io import import_translation
    from app.project import load_project

    info, fd = _translated_project(tmp_path)
    old = fd.parent.parent.name
    service.export_excel(fd)
    assert service.review_xlsx_for(fd) is not None
    with pytest.raises(ValueError):
        service.rename_group(info.dir, old, "  ")
    gdir = service.rename_group(info.dir, old, "새 그룹")
    assert gdir.name == "새 그룹" and not (fd.parent.parent).exists()
    assert json.loads((gdir / "group.json").read_text(encoding="utf-8"))["old_names"] == [old]
    names = [g["name"] for g in service.project_overview(info.dir)["groups"]]
    assert "새 그룹" in names and old not in names
    nfd = gdir / "files" / fd.name
    x = service.review_xlsx_for(nfd)
    assert x is not None and not import_translation(load_project(nfd), x).blocking  # 예전 이름으로 적힌 엑셀
    workspace.add_files(info, [next((nfd / "source").glob("*.pdf"))], "다른 그룹", new_group=True)
    with pytest.raises(ValueError):
        service.rename_group(info.dir, "새 그룹", "다른 그룹")  # 이미 있는 이름


def test_result_viewer_card_size_align_and_recompose(qapp, tmp_path, monkeypatch):
    """결과 보기에서 이 카드만 글자 크기·정렬을 바꿔 저장하면 그 카드만 그 크기·정렬로 다시 넣는다."""
    from app import font_plan
    from app.qt import results as qres
    from app.qt.results import ResultViewer

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    before = json.loads((fd / "translated" / "report.json").read_text(encoding="utf-8"))
    s1 = before["pages_detail"][0]["regions"]["이름"]["start_size_pt"]
    v = ResultViewer([("카드/cards", fd / "translated")])
    names = [r["name"] for r in v.current()["regions"]]
    v.regions.setCurrentRow(names.index("이름") + 1)
    assert v.edit_size.value() == v.edit_size.minimum() and "영역 설정대로" in v.edit_size.specialValueText()
    assert not v.para_box.isVisible() or not v._para_combos  # 문단마다 영역이 아니면 문단 글꼴 없음
    v.edit_size.setValue(150)
    v.edit_align.setCurrentIndex(v.edit_align.findData("right"))
    assert v.redo_btn.isEnabled()
    monkeypatch.setattr(qres.worker, "run_with_dialog",
                        lambda _p, _t, job, on_done, _f=None, cancellable=True: on_done(job.fn(*job.args, **job.kwargs)))
    v.save_edit()
    data = font_plan.load(fd)
    assert data["card_sizes"] == {"1": {"이름": 1.5}} and data["card_aligns"] == {"1": {"이름": "right"}}
    after = json.loads((fd / "translated" / "report.json").read_text(encoding="utf-8"))
    r1, r2 = after["pages_detail"][0]["regions"]["이름"], after["pages_detail"][1]["regions"]["이름"]
    assert r1["start_size_pt"] > s1 * 1.3 and abs(r2["start_size_pt"] - s1) < 0.01  # 2쪽은 그대로
    info1 = service.card_edit_info(fd, 1, "이름")
    assert info1["size"] == 1.5 and info1["align"] == "right"
    service.save_card_edit(fd, 1, "이름", size=None, set_size=True, align="", set_align=True)  # 영역 설정대로
    assert "card_sizes" not in font_plan.load(fd) and "card_aligns" not in font_plan.load(fd)


def test_result_viewer_paragraph_fonts_for_paragraph_region(qapp, tmp_path, monkeypatch):
    from app import font_plan
    from tests.test_fonts_sentences import GAEGU, _project_with_mode

    info, fd = _project_with_mode(tmp_path, "sentence")
    cards = {1: {"이름": {"ko": "첫 문단.\n\n둘째 문단."}}}
    assert service._translate_erase._compose_with_cards(fd, cards, None, None).state == "done"
    monkeypatch.setattr(service._review, "_translation_cards", lambda _fd: cards)
    i0 = service.card_edit_info(fd, 1, "이름")
    assert i0["paragraph_mode"] and i0["paragraph_fonts"] == {}
    assert service.split_paragraphs("첫 문단.\n\n둘째 문단.") == ["첫 문단.", "둘째 문단."]
    service.save_card_edit(fd, 1, "이름", paragraph_fonts={1: GAEGU})
    assert font_plan.load(fd)["sentences"] == {"1": {"이름": {"1": GAEGU}}}
    assert service.card_edit_info(fd, 1, "이름")["paragraph_fonts"] == {1: GAEGU}
    png = service.card_preview(fd, 1, "이름", "첫 문단.\n\n둘째 문단.", None, paragraph_fonts={1: GAEGU})
    assert png and png[1:4] == b"PNG"


def test_rename_group_keeps_reviewer_edits_links_and_case_only(qapp, tmp_path):
    """이름을 바꾼 그룹: 검수 엑셀을 다시 만들어도 사람 고침이 남고, 다른 그룹의 쪽 연결도 새 이름, 대소문자만 바꿔도 된다."""
    from openpyxl import load_workbook

    from app.excel_io import game_files

    info, fd = _translated_project(tmp_path)
    old = fd.parent.parent.name
    x = service.export_project_excel(info.dir)[0]  # 게임 검수 엑셀
    files = game_files(x)
    wb = load_workbook(x)
    ws = wb[files[0]["시트"]]
    head = [c.value for c in ws[1]]
    ws.cell(2, head.index("번역") + 1, "사람이 고침")
    for s_ in wb.worksheets:
        s_._images = []
    wb.save(x)
    # 다른 그룹 파일이 이 그룹을 이름으로 가리키는 연결
    other = workspace.add_files(info, [next((fd / "source").glob("*.pdf"))], "B", new_group=True)
    ofd = next(d for d in workspace.file_dirs(info) if d.parent.parent.name == "B")
    data = workspace.file_settings(ofd)
    data["pages_in_groups"] = {old: [1]}
    workspace.write_json(ofd / "file.json", data)
    gdir = service.rename_group(info.dir, old, "Monster")
    assert workspace.file_settings(ofd)["pages_in_groups"] == {"Monster": [1]}
    nfd = gdir / "files" / fd.name
    x2 = service.export_project_excel(info.dir, force=True)[0]
    wb2 = load_workbook(x2, data_only=True)
    f2 = next(f for f in game_files(x2) if f["그룹"] == "Monster")
    vals = [r[head.index("번역")] for r in wb2[f2["시트"]].iter_rows(min_row=2, values_only=True)]
    assert "사람이 고침" in vals  # 예전 이름 시트의 고침을 이어받음
    g3 = service.rename_group(info.dir, "Monster", "monster")  # 대소문자만
    assert g3.name == "monster" and (g3 / "group.json").exists()
    assert [p.name for p in g3.parent.iterdir() if p.name.lower() == "monster"] == ["monster"]


def test_result_viewer_keeps_each_cells_paragraph_fonts_and_preview_uses_region(qapp, tmp_path, monkeypatch):
    from app import font_plan
    from app.qt.results import ResultViewer
    from tests.test_fonts_sentences import GAEGU, SANS, _project_with_mode

    info, fd = _project_with_mode(tmp_path, "sentence")
    cards = {1: {"이름": {"ko": "가.\n\nB."}}, 2: {"이름": {"ko": "하나.\n\n둘.\n\n셋."}}}
    assert service._translate_erase._compose_with_cards(fd, cards, None, None).state == "done"
    monkeypatch.setattr(service._review, "_translation_cards", lambda _fd: cards)
    service.save_card_edit(fd, 2, "이름", paragraph_fonts={0: GAEGU})
    v = ResultViewer([("이미지", fd / "translated")])
    v.pages.setCurrentRow(0)
    v.regions.setCurrentRow(1)
    assert len(v._para_combos) == 2 and not v.redo_btn.isEnabled()
    v.pages.setCurrentRow(1)  # 다른 카드: 앞 카드의 문단 칸이 이 카드의 저장된 문단 글꼴을 덮지 않는다
    v.regions.setCurrentRow(1)
    assert v._para_combos[0].currentData() == GAEGU and not v.redo_btn.isEnabled()
    v.edit_size.setValue(v.edit_size.minimum())
    v.edit_size.stepUp()
    base = v.edit_size.base
    assert v.edit_size.value() == base + 5  # 영역 설정대로에서 크게: 영역 크기에서 한 칸 (예전에는 늘 50 %)
    v.edit_size.setValue(v.edit_size.minimum())
    v.edit_size.stepDown()
    assert v.edit_size.value() == max(50, base - 5)  # 작게도 영역 크기에서 한 칸
    # 미리 보기: font·size None = 영역 글꼴·크기 (저장된 이 카드 값이 아님)
    font_plan.save(fd, {"이름": SANS})
    service.save_card_edit(fd, 2, "이름", font=GAEGU, set_font=True, size=1.6, set_size=True)
    calls = []
    monkeypatch.setattr(font_plan, "preview_render", lambda *a, **k: calls.append((a, k)) or b"x")
    service.card_preview(fd, 2, "이름", "하나.", None, None)
    a, _k = calls[-1]
    assert a[3] == SANS and a[4] == 1.0


def test_compose_enabled_when_one_of_two_groups_translated_and_erased(qapp, tmp_path):
    """그룹 2개 중 1개만 번역을 끝내도 ⑥ 한글 넣기가 켜진다 (프로젝트는 아직 ‘번역 중’)."""
    from app import glossary
    from app.extract_cc import ClaudeCodeClient
    from app.qt.main import MainWindow
    from tests.test_extract import FakeRunner
    from tests.test_project_steps import _project as steps_project
    from tests.test_service import GAEGU
    from tests.test_translate import _write_extract

    if not GAEGU.exists():
        pytest.skip("fonts/ 없음")
    info, fd = steps_project(tmp_path)
    _write_extract(fd, 1, "HELLO")
    _write_extract(fd, 2, "HELLO")
    workspace.add_files(info, [next((fd / "source").glob("*.pdf"))], "둘째", new_group=True,
                        regions_from=fd.parent.parent / "regions.json")
    fd2 = next(d for d in workspace.file_dirs(info) if d.parent.parent.name == "둘째")
    _write_extract(fd2, 1, "WORLD")
    glossary.confirm(info, [{"source": "HELLO", "ko": "안녕", "category": "기타"}])
    workspace.set_status(info, "glossary_confirmed")
    r = service.translate_project(info.dir, client=ClaudeCodeClient(exe="claude", runner=FakeRunner([])), files=[fd])
    assert r.state == "done" and workspace.load_project_info(info.dir).status == "translating"
    assert service.erase_project(info.dir, files=[fd]).state == "done"
    ov = service.project_overview(info.dir)
    by = {f["dir"].parent.parent.name: f for g in ov["groups"] for f in g["files"]}
    assert by[fd.parent.parent.name]["translated"] and not by["둘째"]["translated"]
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    assert page.step_buttons["compose"].isEnabled() and page.step_buttons["test"].isEnabled()


def test_scope_review_fixes(qapp, tmp_path, monkeypatch):
    from app.qt import results as res_mod

    # 같은 초의 시험 폴더는 겹치지 않는다
    d1, _ = service._erase_compose._output_dirs(tmp_path, "translated", "compose", True, tmp_path / "t")
    d1.mkdir(parents=True)
    d2, _ = service._erase_compose._output_dirs(tmp_path, "translated", "compose", True, tmp_path / "t")
    assert d2 != d1 and d2.name.endswith("-compose")
    # 목록에서 고른 그룹이 아직 한글 넣기를 못 하면 알리고 멈춘다
    shown = []
    monkeypatch.setattr(res_mod.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))

    class Page:
        ov = {"groups": []}

        def _selected(self):
            return ("group", {"name": "Y", "files": [{"erased": False, "translated": False, "composed": False}]})

    acts = res_mod.OutputActions(Page())
    assert acts._pick_group("⑥ 한글 넣기", acts._can_compose) is False and "④ 전체 번역" in shown[0]


def test_file_without_text_counts_as_translated_when_extracted(tmp_path, monkeypatch):
    from tests.test_project_steps import _project as steps_project
    from tests.test_translate import _write_extract

    info, fd = steps_project(tmp_path)
    _write_extract(fd, 1, "HELLO")
    _write_extract(fd, 2, "HELLO")
    workspace.set_status(info, "translating")
    monkeypatch.setattr(service._overview, "_translated_files", lambda _i: {})  # 번역할 칸이 하나도 없는 경우
    f = service.project_overview(info.dir)["groups"][0]["files"][0]
    assert f["translated"] is True


def test_review_service_rows_save_same_source_marks_and_conflict(qapp, tmp_path):
    """번역 검수 service: 칸 목록·검사·저장(같은 원문 함께)·확인 표시·엑셀과 다름 해결·진행·다음 할 일."""
    from app import card_edits, review_marks

    info, fd = _translated_project(tmp_path)
    data = service.review_rows(info.dir)
    rows = [r for r in data["rows"] if r["region"] == "이름"]
    assert len(rows) == 2 and all(r["ko"] == "안녕" and r["level"] == "ok" for r in rows)
    assert rows[0]["same_source"] == 1 and data["counts"]["total"] >= 2 and data["excel"]["path"] is None
    chk = service.check_review_text(fd, 1, "이름", "HELLO 안녕")
    assert "일본어 남음" not in chk["status"]  # 영어는 일본어가 아님
    chk = service.check_review_text(fd, 1, "이름", "")
    assert chk["status"] == ["번역 없음"] and chk["level"] == "must"
    chk = service.check_review_text(fd, 1, "이름", "こんにちは")
    assert "일본어 남음" in chk["status"] and any(not t["ok"] for t in chk["terms"])  # 용어 HELLO→안녕 빠짐
    out = service.save_review(fd, 1, "이름", "반가워", same_source=True)
    assert {(r["page"], r["ko"], r["checked"]) for r in out} == {(1, "반가워", True), (2, "반가워", True)}
    assert card_edits.load(fd)[2]["이름"]["ko"] == "반가워"
    # 확인만 (글 그대로), 확인 취소
    r = service.set_review_checked(fd, 1, "이름", False)
    assert not r["checked"]
    r = service.save_review(fd, 1, "이름", None)[0]
    assert r["checked"] and r["ko"] == "반가워"
    # 확인한 뒤 글이 바뀌면 ‘확인 안 함’ + 바뀜 표시
    review_marks.mark(fd, 2, "이름", "다른 글")
    r2 = next(x for x in service.review_rows(info.dir, [fd])["rows"] if x["page"] == 2 and x["region"] == "이름")
    assert not r2["checked"] and r2["checked_stale"]
    # 엑셀·재번역으로 바탕 번역이 바뀐 칸: edit_conflict, 해결
    d = workspace.file_settings(fd)
    d["card_edits"]["2"]["이름"]["base"] = "옛 번역"
    workspace.write_json(fd / "file.json", d)
    service._review._clear_review_caches()
    r2 = next(x for x in service.review_rows(info.dir, [fd])["rows"] if x["page"] == 2 and x["region"] == "이름")
    assert r2["edit_conflict"] == {"app": "반가워", "now": "안녕"} and r2["ko"] == "안녕"
    r2 = service.resolve_review_conflict(fd, 2, "이름", "app")
    assert r2["ko"] == "반가워" and not r2["edit_conflict"]
    # 진행·다음 할 일: 지운 뒤 꼭 고칠 칸이 남으면 ‘check’
    service.save_review(fd, 1, "이름", "", checked=False)  # 비움 -> 번역 없음 (꼭 고칠 칸)
    assert service.erase_project(info.dir).state == "done"
    ov = service.project_overview(info.dir)
    assert ov["review"]["must_left"] >= 1 and ov["next_key"] == "check" and "번역을 검수하세요" in ov["next_step"]
    service.save_review(fd, 1, "이름", "안녕")
    ov = service.project_overview(info.dir)
    assert ov["review"]["must_left"] == 0 and ov["next_key"] == "compose"



def test_review_no_conflict_when_excel_already_has_app_edit_and_progress_follows_card_limit(qapp, tmp_path):
    """엑셀을 다시 만들어 앱에서 고친 번역이 엑셀에 들어갔으면 ‘엑셀과 앱이 다름’이 아니다. 시험 모드를 바꾸면 진행 수도 바뀐다."""
    info, fd = _translated_project(tmp_path)
    d = workspace.file_settings(fd)
    d["card_edits"] = {"2": {"이름": {"ko": "안녕", "base": "옛 번역"}}}  # 앱 고침 = 지금 번역
    workspace.write_json(fd / "file.json", d)
    r2 = next(x for x in service.review_rows(info.dir, [fd])["rows"] if x["page"] == 2 and x["region"] == "이름")
    assert r2["edit_conflict"] is None and r2["ko"] == "안녕"
    total = service.review_progress(info.dir)["total"]
    service.set_card_limit(info.dir, 1)
    assert service.review_progress(info.dir)["total"] < total  # 캐시가 시험 모드를 따른다


def test_translate_refreshes_existing_review_excel(tmp_path, monkeypatch):
    """⑤ 전체 번역이 새로 번역하면, 이미 있는 검수 엑셀을 다시 만든다 (한글 넣기가 옛 번역을 쓰지 않게)."""
    from app import translate

    info, _fd = _translated_project(tmp_path)
    made = []
    monkeypatch.setattr(translate, "run_translate", lambda *a, **k: translate.TranslateResult("done", translated=1))
    monkeypatch.setattr(service, "export_project_excel", lambda p, force=False: made.append(force))
    assert service.translate_project(info.dir, client=object()).state == "done" and made == []  # 엑셀 없음: 만들지 않음
    (info.game_dir / "번역_검수.xlsx").write_bytes(b"")
    assert service.translate_project(info.dir, client=object()).state == "done" and made == [True]

    def locked(p, force=False):
        raise PermissionError("열려 있음")
    monkeypatch.setattr(service, "export_project_excel", locked)
    r = service.translate_project(info.dir, client=object())
    assert r.state == "done" and "다시 만들지 못했습니다" in r.excel_note

# ================================================================ 번역 검수 화면
def _sync_workers(monkeypatch):
    """검수 창의 작업 스레드를 그 자리에서 돌려 테스트가 기다리지 않게 한다."""
    from app.qt import review

    def run(parent, title, job, done, fail=None, **k):
        job.signals.done.connect(done)
        if fail:
            job.signals.failed.connect(fail)
        job.run()

    monkeypatch.setattr(review.worker, "run_with_dialog", run)
    monkeypatch.setattr(review.worker, "start", lambda job: job.run())


def _review(tmp_path, monkeypatch, preset=None):
    from app.qt.review import TranslationReviewDialog

    _sync_workers(monkeypatch)
    info, fd = _translated_project(tmp_path)
    return info, fd, TranslationReviewDialog(info.dir, None, preset)


def _answers(monkeypatch, *answers):
    """검수 창이 묻는 말에 차례로 답하고 (제목, 글, 버튼들)을 모은다."""
    from app.qt import review

    asked, it = [], iter(answers)

    def fake(parent, title, text, buttons, default=None, informative=""):
        asked.append((title, text, [b[0] for b in buttons]))
        return next(it)
    monkeypatch.setattr(review, "ask_choice", fake)
    return asked


def test_review_button_follows_translation_and_shows_progress(qapp, tmp_path):
    from app.qt.main import MainWindow

    info = _project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    b = win.project.step_buttons["check"]
    assert b.text() == "⑤ 번역 검수" and not b.isEnabled() and "먼저 ④ 전체 번역" in b.toolTip()
    win.close()
    info2, _fd = _translated_project(tmp_path / "t")
    win = MainWindow(root=tmp_path / "t")
    win.open_project(info2.dir)
    b = win.project.step_buttons["check"]
    assert b.isEnabled() and "확인 0/2칸" in b.toolTip() and "꼭 고칠 칸 0" in b.toolTip()
    keys = list(win.project.step_buttons)
    assert keys.index("check") == keys.index("translate") + 1
    win.close()


def test_review_dialog_defaults_edit_and_confirm_next(qapp, tmp_path, monkeypatch):
    from PySide6.QtTest import QTest

    from app import card_edits

    info, fd, dlg = _review(tmp_path, monkeypatch)
    assert dlg.view.currentData() == "unchecked"  # 꼭 고칠·확인해 볼 칸이 없으면 ‘확인 안 한 칸’부터
    assert len(dlg.view_ids) == 2 and dlg.table.rowCount() == 2 and dlg.table.currentRow() == 0
    assert dlg.same_box.text() == "같은 원문 칸 1개에도 똑같이 넣기" and not dlg.same_box.isHidden()
    assert dlg.pill.text().startswith("확인 0/2")
    assert dlg.table.columnCount() == 3 and dlg.table.item(0, 1).text() == "1쪽"  # 짧은 줄. 파일이 하나라 쪽만
    assert dlg.table.item(0, 2).toolTip() == "안녕"  # 번역은 마우스를 올리면
    assert dlg.state_chip.text() == "확인 안 함" and "1쪽" in dlg.head.text()
    dlg.show()
    dlg.activateWindow()
    QTest.qWaitForWindowActive(dlg)
    dlg.edit.setFocus()
    dlg.edit.setPlainText("안녕하세요")
    QTest.keyClick(dlg.edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert [card_edits.load(fd)[p]["이름"]["ko"] for p in (1, 2)] == ["안녕하세요", "안녕하세요"]
    rows = {r["page"]: r for r in service.review_rows(info.dir)["rows"]}
    assert rows[1]["checked"] and rows[2]["checked"] and rows[1]["edited"]  # 같은 원문 칸도 함께
    assert dlg.counts["checked"] == 2 and dlg.pill.text().startswith("확인 2/2")
    assert dlg.current_row()["page"] == 2 and dlg.table.currentRow() == 1  # 지금 목록의 다음 줄
    assert dlg.table.item(0, 2).background().color().name().upper() == "#CFE2F3"  # 고친 번역은 하늘색
    assert "2개" in dlg.closing_message() and "다음 ⑥" in dlg.closing_message()
    dlg.done(0)


def test_review_confirm_without_change_only_marks_checked(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    asked = _answers(monkeypatch)
    dlg.confirm_next()
    assert not asked
    rows = {r["page"]: r for r in service.review_rows(info.dir)["rows"]}
    assert rows[1]["checked"] and not rows[1]["edited"] and not rows[2]["checked"]
    assert not dlg.closing_message() and dlg.current_row()["page"] == 2
    dlg.done(0)


def test_review_same_source_box_can_be_turned_off(qapp, tmp_path, monkeypatch):
    from app import card_edits

    info, fd, dlg = _review(tmp_path, monkeypatch)
    dlg.edit.setPlainText("다르게")
    dlg.same_box.setChecked(False)
    dlg.confirm_next()
    assert list(card_edits.load(fd)) == [1]
    dlg.done(0)


def test_review_asks_before_confirming_must_or_empty_text(qapp, tmp_path, monkeypatch):
    from app import card_edits

    info, fd, dlg = _review(tmp_path, monkeypatch)
    asked = _answers(monkeypatch, 1, 1, 0)
    dlg.edit.setPlainText("こんにちは")  # 일본어가 남음 = 꼭 고칠 칸
    dlg.confirm_next()
    assert "일본어 남음" in asked[0][1] and asked[0][2] == ["이대로 확인", "돌아가 고치기"] and not card_edits.load(fd)
    dlg.edit.setPlainText("")
    dlg.confirm_next()
    assert "번역이 비어 있습니다" in asked[1][1] and not card_edits.load(fd)
    dlg.confirm_next()  # 이번에는 ‘비운 채로 두기’
    assert card_edits.load(fd)[1]["이름"]["ko"] == ""
    assert next(r for r in service.review_rows(info.dir)["rows"] if r["page"] == 1)["checked"]
    dlg.done(0)


def test_review_unsaved_text_asks_before_moving_or_closing(qapp, tmp_path, monkeypatch):
    from app import card_edits

    info, fd, dlg = _review(tmp_path, monkeypatch)
    asked = _answers(monkeypatch, 2, 1, 0, 2, 1)
    dlg.edit.setPlainText("고침")
    dlg.table.setCurrentCell(1, 0)  # 취소: 그 자리에
    assert dlg.table.currentRow() == 0 and dlg.edit.toPlainText() == "고침" and asked[0][2] == ["저장", "버리기", "취소"]
    dlg.table.setCurrentCell(1, 0)  # 버리기: 옮기고 저장 안 함
    assert dlg.table.currentRow() == 1 and not card_edits.load(fd) and dlg.edit.toPlainText() == "안녕"
    dlg.edit.setPlainText("둘째")
    dlg.same_box.setChecked(False)
    dlg.table.setCurrentCell(0, 0)  # 저장
    assert dlg.table.currentRow() == 0 and card_edits.load(fd)[2]["이름"]["ko"] == "둘째"
    # 거르기를 바꿔 보던 칸이 사라질 때도, 닫을 때도 묻는다
    dlg.edit.setPlainText("또")
    dlg.view.setCurrentIndex(4)  # 확인한 칸: 지금 칸이 빠진다 -> 취소
    assert dlg.view.currentData() == "unchecked" and dlg.edit.toPlainText() == "또"
    dlg.done(0)  # 버리고 닫기
    assert dlg._closed and len(asked) == 5


def test_review_revert_and_use_base(qapp, tmp_path, monkeypatch):
    from app import card_edits

    info, fd, dlg = _review(tmp_path, monkeypatch)
    dlg.edit.setPlainText("고침")
    dlg.same_box.setChecked(False)
    dlg.save_here()
    assert card_edits.load(fd)[1]["이름"]["ko"] == "고침" and dlg.current_row()["edited"]
    dlg.edit.setPlainText("또 고침")
    dlg.use_base()  # 편집 칸만 초벌로
    assert dlg.edit.toPlainText() == "안녕" and card_edits.load(fd)[1]["이름"]["ko"] == "고침"
    dlg.revert_to_base(dlg.current_row()["id"])
    assert not card_edits.load(fd) and not dlg.current_row()["edited"] and dlg.edit.toPlainText() == "안녕"
    dlg.done(0)


def test_review_edit_conflict_buttons(qapp, tmp_path, monkeypatch):
    from app import card_edits

    info, fd, dlg = _review(tmp_path, monkeypatch)
    assert dlg.conflict.isHidden()
    for keep, want in (("now", None), ("app", "앱고침")):
        card_edits.set_text(fd, 1, "이름", "앱고침", "옛번역")  # 앱에서 고친 뒤 번역이 바뀐 칸
        service._review._clear_review_caches()
        dlg.load()
        dlg.status.setCurrentIndex(dlg.status.findText("엑셀과 앱이 다름"))
        assert dlg.view_ids and dlg.current_row()["edit_conflict"] == {"app": "앱고침", "now": "안녕"}
        assert not dlg.conflict.isHidden() and dlg.edit.toPlainText() == "안녕"
        (dlg.keep_now if keep == "now" else dlg.keep_app).click()
        got = card_edits.load(fd).get(1, {}).get("이름")
        assert (got["ko"] if got else None) == want
        assert dlg.conflict.isHidden() and dlg.current_row()["edit_conflict"] is None
        dlg.status.setCurrentIndex(0)
    dlg.done(0)


def test_review_filters_and_search(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    dlg.edit.setPlainText("안녕하세요")
    dlg.same_box.setChecked(False)
    dlg.save_here()
    assert len(dlg.view_ids) == 2  # 저장한 줄은 바로 사라지지 않는다
    dlg.view.setCurrentIndex(3)  # 사람이 고친 칸
    assert len(dlg.view_ids) == 1
    dlg.view.setCurrentIndex(4)  # 확인한 칸
    assert len(dlg.view_ids) == 1
    dlg.view.setCurrentIndex(2)
    dlg.search.setText("하세요")
    dlg._on_filter_changed()
    assert len(dlg.view_ids) == 1
    dlg.search.setText("없는말")
    dlg._on_filter_changed()
    assert not dlg.view_ids and not dlg.edit.isEnabled() and "맞는 칸이 없습니다" in dlg.head.text()
    dlg.search.setText("")
    dlg._on_filter_changed()
    dlg.status.setCurrentIndex(1)  # 번역 없음: 없다
    assert not dlg.view_ids
    dlg.done(0)


def test_review_preview_only_for_erased_cards(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(service, "card_preview", lambda *a, **k: calls.append(a) or None)
    dlg.request_preview()
    assert not calls and "글자를 지운 뒤에" in dlg.pv_note.text()  # 지운 카드가 없으면 그리지 않는다
    dlg.current_row()["erased"] = True
    dlg.edit.setPlainText("그릴 글")
    dlg.request_preview()
    assert len(calls) == 1 and calls[0][3] == "그릴 글" and "그려 볼 번역이 없습니다" in dlg.pv_note.text()
    dlg.done(0)


def test_review_stale_preview_result_is_dropped(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    dlg._pv_gen = 5
    dlg.pv_note.setText("그리는 중…")
    dlg._preview_done(4, None)  # 옛 결과는 버린다
    assert dlg.pv_note.text() == "그리는 중…"
    dlg.done(0)
    dlg._preview_done(dlg._pv_gen, None)  # 닫은 뒤에 와도 죽지 않는다


def test_review_excel_row_and_export(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    assert dlg.excel_label.text() == "검수 엑셀: 없음" and dlg.b_xl_make.text() == "엑셀로 내보내기…"
    assert dlg.b_xl_open.isHidden()
    dlg.export_excel()
    assert dlg.excel["path"] and Path(dlg.excel["path"]).exists()
    assert "검수 엑셀이 있습니다" in dlg.excel_label.text() and dlg.b_xl_make.text() == "엑셀 다시 만들기"
    assert not dlg.b_xl_open.isHidden() and dlg.excel_hint.isHidden()
    dlg.excel["open"] = True
    dlg._sync_excel()
    assert not dlg.excel_hint.isHidden() and "한쪽에서만" in dlg.excel_hint.text()
    dlg.done(0)


def test_review_layout_fits_small_screen(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    assert dlg.minimumSizeHint().width() <= 1366
    for c in (dlg.scope, dlg.view, dlg.status, dlg.region):
        assert c.sizeAdjustPolicy() == c.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    # 카드 보기와 같은 틀: 왼쪽 목록 · 가운데 그림 · 오른쪽 글과 큰 ‘확인 → 다음 칸’
    dlg.resize(1400, 880)
    dlg.show()
    qapp.processEvents()

    def x(w):
        return w.mapTo(dlg, w.rect().topLeft()).x()

    assert x(dlg.table) < x(dlg.crop) < x(dlg.edit) and x(dlg.next_btn) > x(dlg.crop)
    assert dlg.crop.mapTo(dlg, dlg.crop.rect().topLeft()).y() < dlg.preview.mapTo(dlg, dlg.preview.rect().topLeft()).y()
    assert dlg.next_btn.text() == "확인 → 다음 칸" and dlg.b_xl_make.mapTo(dlg, dlg.b_xl_make.rect().topLeft()).y() < 60
    dlg.done(0)


def test_review_nav_buttons_and_no_target_notice(qapp, tmp_path, monkeypatch):
    """◀ 이전 칸 · 다음 칸 ▶ · 고칠 칸 이동. 갈 곳이 없으면 알리고 소리 (카드 보기와 같음)."""
    from app.qt import work_layout

    beeps = []
    monkeypatch.setattr(work_layout.QApplication, "beep", staticmethod(lambda: beeps.append(1)))
    info, fd, dlg = _review(tmp_path, monkeypatch)
    assert dlg.table.currentRow() == 0
    dlg.nav.buttons["prev"].click()
    assert dlg.table.currentRow() == 0 and beeps and "앞에 다른 칸" in dlg.flash_label.text()
    dlg.nav.buttons["next"].click()
    assert dlg.table.currentRow() == 1
    dlg.nav.buttons["next_bad"].click()  # 꼭 고칠·확인해 볼 칸이 없다
    assert len(beeps) == 2 and "고칠 칸이 없습니다" in dlg.flash_label.text()
    dlg.done(0)


def test_review_opens_from_next_step_with_selected_scope(qapp, tmp_path, monkeypatch):
    from app.qt import review
    from app.qt.main import MainWindow

    _sync_workers(monkeypatch)
    info, fd = _translated_project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    page = win.project
    shown = []
    monkeypatch.setattr(review.TranslationReviewDialog, "exec", lambda self: shown.append(self.scope.currentText()) or 0)
    page.ov["next_key"] = "check"
    page.do_next()
    assert shown == ["모든 그룹"]
    page.tree.setCurrentItem(page.all_item.child(0))  # 그룹을 고른 채 열면 범위를 미리 고른다
    page.ov["next_key"] = "check"
    page.do_next()
    assert shown[1].startswith("그룹 ")
    win.close()


def test_compose_asks_when_must_cards_left(qapp, tmp_path, monkeypatch):
    from app.qt import results as res_mod
    from app.qt.main import MainWindow

    info, fd = _translated_project(tmp_path)
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    out = win.project.out
    key = win.project.scoped_files()[0]["key"]
    monkeypatch.setattr(service, "review_progress", lambda p: {"by_file": {key: {"must_left": 0}}})
    got = []
    monkeypatch.setattr(res_mod, "ask_choice", lambda *a, **k: got.append(a[2]) or 0)
    assert out._review_left_ok() and not got  # 남은 칸이 없으면 묻지 않는다
    monkeypatch.setattr(service, "review_progress", lambda p: {"by_file": {key: {"must_left": 12}}})
    opened = []
    monkeypatch.setattr(win.project.steps, "review_translation", lambda: opened.append(1))
    assert out._review_left_ok() is False and opened == [1] and "12개" in got[0]  # 번역 검수 열기
    monkeypatch.setattr(res_mod, "ask_choice", lambda *a, **k: 1)
    assert out._review_left_ok() is True  # 그대로 넣기
    monkeypatch.setattr(res_mod, "ask_choice", lambda *a, **k: 2)
    assert out._review_left_ok() is False  # 취소
    win.close()


def test_background_erase_starts_after_glossary_step_reerases_changed_and_boosts(qapp, tmp_path, monkeypatch):
    """뒤에서 글자 지우기: ③부터 저절로, 원문이 바뀐 파일은 다시, ⑥을 누르면 서두르거나 이미 지웠다고 알린다."""
    from app.qt import bg_erase
    from app.qt import results as res_mod
    from app.qt.main import MainWindow
    from tests.test_translate import _write_extract

    monkeypatch.delenv("CARDTRANSLATER_NO_BG_ERASE", raising=False)
    started = []

    def run_now(job):  # 작업 스레드 대신 바로 (테스트가 기다리지 않게)
        if not job.quiet:  # 홈 목록의 ‘다음 할 일’ 같은 조용한 화면용 작업은 세지 않는다
            started.append(job)
        job.run()
        return job
    monkeypatch.setattr(bg_erase.worker, "start", run_now)
    info, fd = _translated_project(tmp_path)
    workspace.set_status(info, "extracting")
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    assert not started and not (fd / "cleared" / "cleared.pdf").exists()  # ③ 전에는 하지 않는다
    workspace.set_status(info, "glossary_review")  # ③ 용어집 만들기를 누름
    win.project.refresh()
    assert len(started) == 1 and (fd / "cleared" / "cleared.pdf").exists() and not win.project.bg.active
    assert win.bg_label.text() == "" and service.files_needing_erase(info.dir) == []
    _write_extract(fd, 2, "HELLO AGAIN")  # ② 원문 확인에서 고침
    win.project.refresh()
    assert len(started) == 2 and service.stale_erased_pages(fd) == []  # 바뀐 파일을 다시 지움
    # ⑥: 다 지웠으면 알리기만
    shown = []
    monkeypatch.setattr(res_mod.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    ran = []
    monkeypatch.setattr(res_mod.worker, "run_with_dialog", lambda *a, **k: ran.append(a))
    asked = []
    monkeypatch.setattr(res_mod, "ask_choice", lambda _p, _t, text, *a, **k: asked.append(text) or 0)
    win.project.out.erase()
    assert "이미 지웠습니다" in asked[-1] and not ran
    monkeypatch.setattr(res_mod, "ask_choice", lambda *a, **k: 1)  # ‘그래도 다시 지우기’
    win.project.out.erase()
    assert len(ran) == 1 and ran[0][2].kwargs.get("redo") is True
    assert win.project.bg.holds == 1  # 다시 지우는 동안 뒤에서 지우기는 쉰다
    ran[0][2].signals.cancelled.emit()  # 취소해도 놓아 준다
    assert win.project.bg.holds == 0
    ran.clear()
    # ⑥: 뒤에서 지우는 중이면 우선순위만 높인다
    bg = win.project.bg
    from types import SimpleNamespace

    bg.job, bg._current, bg.queue = SimpleNamespace(thread=None, cancel=lambda: None), fd, []  # 지우는 중인 척
    bg.text = "뒤에서 글자 지우기 1/1 파일 (천천히)"
    win.project.out.erase()
    assert bg.boosted and "우선순위를 높였습니다" in shown[-1] and not ran
    bg.job = None
    bg.stop()
    assert not bg.active and win.bg_label.text() == ""


def test_run_exclusive_waits_for_stopped_background_thread(qapp, tmp_path, monkeypatch):
    """화면 작업(글자 지우기·⑥ 한글 넣기·결과 보기)은 뒤에서 지우던 스레드가 정말 끝난 뒤에 시작하고, 끝나면(취소도) 뒤에서 지우기를 놓아 준다."""
    from app.qt import bg_erase, worker

    class Page:
        project_dir = None
        ov: dict = {}

    from PySide6.QtWidgets import QWidget

    holder = QWidget()
    bg = bg_erase.BackgroundEraser(holder)
    bg.page = Page()
    old = worker.Job(lambda **k: None)
    bg.job = old  # 지우는 중
    bg.stop()
    assert not bg.active and not bg.idle  # 멈추라고 했지만 스레드는 아직
    started = []
    monkeypatch.setattr(bg_erase.worker, "run_with_dialog", lambda *a, **k: started.append(a[2]))
    fg = worker.Job(lambda **k: None)
    bg_erase.run_exclusive(holder, "글자 지우기", fg, lambda r: None)
    assert started == [] and bg.holds == 1  # 옛 스레드가 끝나기를 기다린다
    bg._ended(old)  # 옛 스레드가 다음 쪽에서 멈춤
    assert started == [fg] and bg.idle
    fg.signals.cancelled.emit()
    assert bg.holds == 0


# ================================================================ 영역 지정: 미리보기·이 카드만 따로 영역
def _region_editor(tmp_path):
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)  # 3쪽
    g = service.project_overview(info.dir)["groups"][0]
    fd = Path(g["files"][0]["dir"])
    service.save_region_template(g["dir"], {"regions": [{"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]})
    return Path(g["dir"]), fd, RegionEditor(Path(g["dir"]), [fd])


def test_region_preview_shows_cards_and_follows_edits(qapp, tmp_path):
    _gdir, fd, ed = _region_editor(tmp_path)
    ed.resize(1400, 900)
    ed.show()
    ed.preview_btn.setChecked(True)  # 미리보기 (G)
    qapp.processEvents()
    assert ed.preview.isVisible() and not ed.side_scroll.isVisible()
    vis = [t for t in ed.preview.thumbs if t.isVisible()]
    assert [t.page for t in vis] == [1, 2, 3] and "지금 카드" in vis[0].num.text()
    it = ed.items()[0]  # 왼쪽에서 영역을 옮기면 다른 카드 미리보기에도 같은 비율로
    r = it.rect()
    r.translate(r.width() * 0.5, 0)
    it.set_scene_rect(r)
    assert abs(ed._preview_regions(2)[0]["rect"]["x"] - ed.ratio_of(it)["x"]) < 1e-6
    ed.preview._on_menu(3, "open")  # 카드를 누르면 왼쪽에서 그 카드
    assert ed.page_spin.value() == 3
    ed.preview_btn.setChecked(False)
    assert ed.side_scroll.isVisible() and not ed.preview.isVisible()
    ed.dirty = False


def test_region_override_one_card_saves_and_engine_uses_it(qapp, tmp_path):
    """공통 영역 그룹에서 2쪽만 따로 영역: 저장하면 page_regions에, 다른 카드는 공통 그대로, 엔진도 그 카드만 따로."""
    from app.regions import load_template
    from app.qt.region_editor import RegionEditor

    gdir, fd, ed = _region_editor(tmp_path)
    ed.page_spin.setValue(2)
    ed.override_btn.setChecked(True)  # 이 카드만 따로 영역
    it = ed.items()[0]
    r = it.rect()
    it.set_scene_rect(r.adjusted(0, 0, 0, r.height()))  # 이 카드만 상자가 크다
    tall = ed.ratio_of(it)["h"]
    ed.page_spin.setValue(3)  # 다른 카드는 공통 영역
    assert not ed.override_btn.isChecked() and abs(ed.ratio_of(ed.items()[0])["h"] - 0.1) < 1e-3
    assert abs(ed._preview_regions(2)[0]["rect"]["h"] - tall) < 1e-6 and ed._preview_info(2)[2]
    assert ed.save()
    data = service.load_region_template(gdir)
    key = f"{fd.name}/2"
    assert data["regions"][0]["rect"]["h"] == 0.1 and list(data["page_regions"]) == [key]
    assert data.get("layout") is None  # 공통 영역 그룹 그대로
    tpl = load_template(gdir / "regions.json", file_name=fd.name)
    assert abs(tpl.regions_for(2)[0].rect.h - tall) < 1e-3 and tpl.regions_for(3)[0].rect.h == 0.1
    # 다시 열면 2쪽은 따로 영역, 되돌리면 page_regions가 빠진다
    ed2 = RegionEditor(gdir, [fd])
    ed2.page_spin.setValue(2)
    assert ed2.override_btn.isChecked() and abs(ed2.ratio_of(ed2.items()[0])["h"] - tall) < 1e-3
    ed2.override_btn.setChecked(False)
    assert abs(ed2.ratio_of(ed2.items()[0])["h"] - 0.1) < 1e-3
    assert ed2.save() and "page_regions" not in service.load_region_template(gdir)
    ed.dirty = ed2.dirty = False


def test_region_per_card_switch_keeps_overrides(qapp, tmp_path):
    _gdir, fd, ed = _region_editor(tmp_path)
    ed.page_spin.setValue(2)
    ed.override_btn.setChecked(True)
    it = ed.items()[0]
    it.set_scene_rect(it.rect().adjusted(0, 0, 0, it.rect().height()))
    tall = ed.ratio_of(it)["h"]
    import app.qt.region_editor as rmod
    from PySide6.QtWidgets import QMessageBox

    orig = rmod.QMessageBox.question
    rmod.QMessageBox.question = lambda *a, **k: QMessageBox.StandardButton.Yes
    try:
        ed.per_card.setChecked(True)  # 카드마다 영역으로: 따로 영역 카드는 그 영역, 나머지는 공통
    finally:
        rmod.QMessageBox.question = orig
    cards = ed._cards()
    assert abs(cards[f"{fd.name}/2"]["regions"][0]["rect"]["h"] - tall) < 1e-3
    assert abs(cards[f"{fd.name}/1"]["regions"][0]["rect"]["h"] - 0.1) < 1e-3 and not ed.override_btn.isVisibleTo(ed)
    ed.dirty = False


def test_region_preview_excludes_and_restores_pages(qapp, tmp_path):
    _gdir, fd, ed = _region_editor(tmp_path)
    ed.page_spin.setValue(2)
    ed.set_page_excluded(2, True)  # 미리보기의 [뺌]
    assert service.shown_pages(fd) == [1, 3] and ed.page_spin.value() != 2 and ed._preview_info(2)[1]
    ed._open_from_preview(2)  # 뺀 쪽은 편집으로 가지 않고 알린다
    assert ed.page_spin.value() != 2 and "뺀 쪽" in ed.status.text()
    ed.set_page_excluded(2, False)
    assert service.shown_pages(fd) == [1, 2, 3]
    ed.set_page_excluded(1, True)
    ed.set_page_excluded(3, True)
    ed.set_page_excluded(2, True)  # 모든 쪽은 뺄 수 없다
    assert service.shown_pages(fd) == [2]
    ed.dirty = False


def test_region_preview_warning_measure():
    """영역 안 줄이 밝은 줄과 어두운 줄로 섞이면 주의 (상자가 밝든 어둡든 한 가지면 주의 아님)."""
    import numpy as np

    from app.qt.region_preview import WARN_SHARE, mixed_share

    img = np.full((100, 100), 240, np.uint8)
    img[:50] = 30  # 위 절반은 어두운 그림
    whole = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    assert mixed_share(img, whole) >= WARN_SHARE
    assert mixed_share(img, {"x": 0.0, "y": 0.6, "w": 1.0, "h": 0.4}) == 0.0  # 밝은 상자만
    assert mixed_share(img, {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.45}) == 0.0  # 어두운 상자만 (흰 글자 상자)
    # 중간 밝기 명판 위 굵은 큰 제목 (그림 카드 본문): 글자가 지나가는 줄은 어둡지만 바탕은 한 가지라 주의 아님
    plate = np.full((9, 42), 152, np.uint8)
    plate[3:7, 2:40:3] = 40
    plate[3:7, 3:40:3] = 40  # 줄의 2/3가 굵은 획
    assert mixed_share(plate, whole) == 0.0


def test_region_override_keeps_empty_and_follows_common_style(qapp, tmp_path):
    """따로 영역: 영역을 다 지워도 남는다(그 카드는 처리 안 함). 서식은 공통 영역을 따르고 위치만 따로. 저장 때 검사한다."""
    from app.regions import load_template
    from app.qt.region_editor import RegionEditor

    gdir, fd, ed = _region_editor(tmp_path)
    ed.page_spin.setValue(2)
    ed.override_btn.setChecked(True)
    ed.items()[0].setSelected(True)
    ed.delete_selected()  # 이 카드만: 처리하지 않게 영역을 다 지움
    ed.page_spin.setValue(3)
    ed.page_spin.setValue(2)
    assert ed.override_btn.isChecked() and ed.items() == []  # 공통 영역으로 돌아가지 않는다
    assert ed.save()
    data = service.load_region_template(gdir)
    assert data["page_regions"][f"{fd.name}/2"]["regions"] == []
    assert load_template(gdir / "regions.json", file_name=fd.name).regions_for(2) == []
    # 서식은 공통 영역을 따른다
    out = RegionEditor._override_with_common_style(
        {"regions": [{"name": "이름", "rect": {"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.2}, "style": {"align": "left"}}]},
        [{"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}, "style": {"align": "center"}}])
    assert out["regions"][0]["style"] == {"align": "center"} and out["regions"][0]["rect"]["x"] == 0.2
    # 따로 영역도 저장 때 검사한다
    bad = {"regions": [{"name": "이름", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}],
           "page_regions": {f"{fd.name}/3": {"regions": [{"name": "", "rect": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.1}}]}}}
    assert any("이름이 빈 영역" in m for m in service.validate_region_template(bad))
    ed.dirty = False


def test_region_editor_auto_alignment_view_nudge_and_preview(qapp, tmp_path):
    """자동 정렬: 기준이 아닌 카드에서 상자를 정렬만큼 옮겨 그리고(템플릿은 기준 좌표 그대로),
    Ctrl+화살표는 그 카드 정렬만 옮기며, 미리보기는 정렬한 자리·‘정렬 확인’ 카드를 보여 준다."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    from app.qt.region_editor import RegionEditor
    from tests.test_align import H, W, _pdf

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    service.add_files(info.dir, [_pdf(tmp_path / "in" / "cards.pdf",
                                      [(0, 0, 1.0, 1), (6.0, 5.0, 1.0, 2), (0, 0, 1.0, 3), "other"])],
                      "카드", new_group=True)
    g = service.project_overview(info.dir)["groups"][0]
    gdir, fd = Path(g["dir"]), Path(g["files"][0]["dir"])
    rect = {"x": 0.1333, "y": 0.6, "w": 0.7333, "h": 0.304}
    assert service.save_region_template(gdir, {"regions": [{"name": "본문", "rect": rect}]}) == []
    ed = RegionEditor(gdir, [fd])
    assert not ed.align_btn.isHidden() and not ed.align_reset_btn.isEnabled()  # 정렬 전: 되돌릴 것 없음
    ed._alignment_done(service.align_group([fd]))  # ‘자동 정렬’ 버튼이 작업 스레드에서 부르는 것
    assert ed.card_info.text().endswith("정렬 기준 카드")
    it = ed.items()[0]
    pw = ed.scene.page_rect.width()
    x1 = it.rect().left()
    ed.page_spin.setValue(2)
    it = ed.items()[0]
    assert it.rect().left() == pytest.approx(x1 + 6 / W * pw, abs=2.0)  # 그 카드의 정렬만큼 옮겨 그린다
    assert ed.ratio_of(it) == rect  # 편집 값은 기준 카드 좌표
    assert "정렬: 자동" in ed.card_info.text() and ed.align_reset_btn.isEnabled()
    pr = ed._preview_regions(2)[0]["rect"]
    assert pr["x"] == pytest.approx(rect["x"] + 6 / W, abs=0.005) and pr["y"] == pytest.approx(rect["y"] + 5 / H, abs=0.005)
    assert ed._preview_info(2)[3] == "ok" and ed._preview_info(4)[3] == "check"

    def key(k, mods=Qt.KeyboardModifier.ControlModifier):
        ed.view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, k, mods))

    x2 = it.rect().left()
    key(Qt.Key.Key_Right)  # Ctrl+→: 이 카드 정렬만 1px
    assert it.rect().left() == pytest.approx(x2 + 1, abs=0.01) and ed.page_spin.value() == 2
    key(Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)  # Shift: 10px
    e = service.align_info(fd)["pages"][2]
    assert e["status"] == "manual" and "손으로 맞춤" in ed.card_info.text()
    assert ed.ratio_of(it) == rect and not ed.dirty  # 영역은 그대로, 정렬은 바로 저장
    ed.reset_alignment()  # 손으로 맞춤 -> 자동 값
    assert service.align_info(fd)["pages"][2]["status"] == "ok" and it.rect().left() == pytest.approx(x2, abs=0.01)
    # 정렬한 카드에서 상자를 옮기면 기준 좌표로 되돌려 공통 영역을 고친다
    it.setSelected(True)
    key(Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier)
    assert ed.ratio_of(it)["x"] == pytest.approx(rect["x"] - 1 / pw, abs=2e-4) and ed.dirty
    assert ed.to_template()["regions"][0]["rect"]["x"] == pytest.approx(rect["x"] - 1 / pw, abs=2e-4)
    # 기준 카드에서는 Ctrl+화살표가 정렬을 옮기지 않는다
    ed.scene.clearSelection()
    ed.page_spin.setValue(1)
    key(Qt.Key.Key_Right)
    assert service.align_info(fd)["pages"][1]["status"] == "ref" and "기준 카드" in ed.status.text()
    # 미리보기: 정렬 확인 카드만
    ed.show()
    ed.preview_btn.setChecked(True)
    qapp.processEvents()
    ed.preview.only_check.setChecked(True)
    assert ed.preview.check_pages() == [4] and ed.preview._visible_list() == [4]
    thumb = ed.preview.thumbs[0]
    assert thumb.page == 4 and "정렬 확인" in thumb.warn_text
    ed.preview.only_warn.setChecked(True)
    assert not ed.preview.only_check.isChecked()
    # 이 카드만 따로 영역: 정렬한 자리 그대로 따로 영역이 되고, 공통 영역은 기준 좌표 그대로
    common_x = ed.to_template()["regions"][0]["rect"]["x"]
    ed.page_spin.setValue(2)
    ed.override_btn.setChecked(True)
    ov = ed._cards()[f"{fd.name}/2"]["regions"][0]["rect"]
    assert ov["x"] == pytest.approx(common_x + 6 / W, abs=0.005) and ed._view_t is None
    assert ed.to_template()["regions"][0]["rect"]["x"] == pytest.approx(common_x, abs=1e-6)
    assert ed._preview_info(2)[3] == "" and ed._align_label() == ""
    ed.override_btn.setChecked(False)
    assert ed.ratio_of(ed.items()[0])["x"] == pytest.approx(common_x, abs=1e-6) and ed._view_t
    ed.dirty = False
    ed.close()


def test_precise_index_prefers_newest_precise_reread():
    from app.qt.step_common import precise_index

    rds = [{"model": "Sonnet"}, {"model": "Opus"}, {"model": "Opus", "reread": True}, {"model": "Sonnet", "reread": True},
           {"model": "Opus", "reread": True}]
    assert precise_index(rds) == 4
    assert precise_index(rds[:2]) == 1 and precise_index([{"model": "Sonnet"}, {"model": "Sonnet", "reread": True}]) == 1


def test_region_override_after_editing_keeps_other_cards(qapp, tmp_path):
    """카드에서 영역을 먼저 고친 뒤 ‘이 카드만 따로 영역’을 누르면, 고친 것은 그 카드에만 쓰고
    다른 카드는 고치기 전 공통 영역 그대로 (예전에는 고친 영역이 공통 영역이 되어 다른 카드도 바뀌었다)."""
    gdir, fd, ed = _region_editor(tmp_path)
    ed.page_spin.setValue(2)
    it = ed.items()[0]
    r = it.rect()
    it.set_scene_rect(r.adjusted(0, 0, 0, r.height()))  # 먼저 고치고
    tall = ed.ratio_of(it)["h"]
    ed.override_btn.setChecked(True)  # 그다음 이 카드만 따로 영역
    assert abs(ed._preview_regions(3)[0]["rect"]["h"] - 0.1) < 1e-3  # 다른 카드는 고치기 전 그대로
    assert abs(ed._preview_regions(2)[0]["rect"]["h"] - tall) < 1e-6
    assert ed.save()
    data = service.load_region_template(gdir)
    assert data["regions"][0]["rect"]["h"] == 0.1
    assert abs(data["page_regions"][f"{fd.name}/2"]["regions"][0]["rect"]["h"] - tall) < 1e-3



def test_result_viewer_nav_buttons_and_page_problems_panel(qapp, tmp_path, monkeypatch):
    """결과 보기 (카드 보기 배치): 쪽 이동 단추·갈 곳 없으면 알림과 소리, 영역을 안 고르면 오른쪽에 이 쪽의 문제,
    영역을 고르면 고치기 칸과 가운데 제목."""
    from app.qt import work_layout
    from app.qt.results import ResultViewer

    beeps = []
    monkeypatch.setattr(work_layout.QApplication, "beep", staticmethod(lambda: beeps.append(1)))
    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    assert v.pages.currentRow() == 0 and "이 쪽의 문제" in v.erase_hint.text()
    v.nav.buttons["prev"].click()
    assert beeps and "앞에 다른 쪽" in v.flash_label.text()
    v.nav.buttons["next"].click()
    assert v.pages.currentRow() == 1 and "2쪽" in v.title.text()
    v.regions.setCurrentRow(1)
    assert v.region_head.text().startswith("영역:") and not v.edit_form.isHidden()
    v.close()


def test_region_editor_save_button_bottom_right_keeps_code(qapp, tmp_path):
    """영역 지정: ‘저장’은 창 오른쪽 아래(주 버튼 자리)에 있지만 버튼 코드는 예전처럼 0F-04."""
    from app.qt import ui_codes
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])
    ed.resize(1200, 800)
    ed.show()
    qapp.processEvents()
    pos = ed.save_btn.mapTo(ed, ed.save_btn.rect().bottomRight())
    cpos = ed.close_btn.mapTo(ed, ed.close_btn.rect().bottomRight())
    # Windows 표준: 주 단추(저장하고 닫기)가 닫기 왼쪽, 닫기가 맨 오른쪽 아래
    assert pos.y() > ed.height() - 60 and cpos.x() > ed.width() - 60 and pos.x() < cpos.x()
    assert ui_codes.button_code(ed.save_btn) == "0F-04"
    ed.dirty = False
    ed.close()


def test_gemini_keys_dialog_lists_masked_keys(qapp, monkeypatch):
    from app.qt.dialogs import GeminiKeysDialog

    monkeypatch.setattr(service, "gemini_key_list",
                        lambda: {"keys": ["aaaa…1111", "bbbb…2222"], "where": "저장한 키", "editable": True,
                                 "removable": True})
    d = GeminiKeysDialog()
    assert d.list.count() == 2 and "aaaa…1111" in d.list.item(0).text()
    d._checked([{"key": "aaaa…1111", "ok": True, "note": "쓸 수 있음"}, {"key": "bbbb…2222", "ok": False, "note": "403"}])
    assert "✔" in d.list.item(0).text() and "✘" in d.list.item(1).text()
    monkeypatch.setattr(service, "gemini_key_list", lambda: {"keys": ["x"], "where": "환경 변수", "editable": False,
                                                             "removable": False})
    d._refresh()
    assert not d.b_add.isEnabled() and not d.b_remove.isEnabled() and d.b_check.isEnabled()


def test_progress_dialog_shows_wait_time_when_no_news(qapp, monkeypatch):
    """AI가 답을 붙잡고 있으면 진행 창에 기다린 시간이 보인다 (멈춘 것처럼 보였다, 2026-12-23)."""
    import time

    from PySide6.QtWidgets import QProgressDialog

    from app.qt import worker

    monkeypatch.setattr(worker, "WAIT_NOTE_AFTER_S", 1)
    done = []
    job = worker.Job(lambda: time.sleep(2.5), with_progress=False, chime=False)
    worker.run_with_dialog(None, "번역 중", job, lambda r: done.append(r))
    texts = set()
    end = time.monotonic() + 6
    while not done and time.monotonic() < end:
        qapp.processEvents()
        for d in qapp.topLevelWidgets():
            if isinstance(d, QProgressDialog) and d.isVisible():
                texts.add(d.labelText())
        time.sleep(0.05)
    assert done and any("초째 기다리는 중 · 취소할 수 있습니다" in t for t in texts)

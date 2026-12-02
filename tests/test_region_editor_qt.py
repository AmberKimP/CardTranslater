"""영역 편집 화면: 기본 이름, 닫기 버튼 위치, 가장자리 크기 조절, 새 영역 그리기.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_batch_1410.py: 1.41 화면 손질: 모두 확정하면 카드 보기·번역 검수가 스스로 닫힘, 영역 기본 이름(제목·본문·본문2), 닫기는 오른쪽 아래, 카드 보기 아이콘 2칸씩, 어두운 바탕 카드의 상자 속 숫자.
- test_review_fixes_1192.py: 1.16.0~1.18.0·1.19.1 코드 리뷰에서 나온 문제 (1.19.2).
- test_review_fixes_1193.py: 1.16~1.19.2 코드 리뷰(2차)에서 나온 문제 (1.19.3).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from app import service  # noqa: E402

from tests.test_card_viewer_qt import _rect  # noqa: E402
from tests.test_qt import _no_modal_boxes, _project, _review  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})


# ---------------------------------------------------------------- 0F 기본 이름
def _editor(tmp_path):
    from app.qt.region_editor import RegionEditor

    info = _project(tmp_path)
    g = service.project_overview(info.dir)["groups"][0]
    return RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]])


def _draw(ed, y):
    from app.qt.region_editor import RegionItem

    pr = ed.scene.page_rect
    it = RegionItem(QRectF(pr.width() * 0.1, pr.height() * y, pr.width() * 0.5, pr.height() * 0.1),
                    {"name": "", "kind": "text"})
    ed.scene.addItem(it)
    ed.scene.created_item.emit(it)
    return it


def test_region_default_names_title_then_body_numbers(qapp, tmp_path):
    ed = _editor(tmp_path)
    ed.per_card.setChecked(True)
    for it in list(ed.items()):
        ed.scene.removeItem(it)
        if it in ed._order:
            ed._order.remove(it)
    names = [_draw(ed, y).name for y in (0.1, 0.3, 0.5, 0.7)]
    assert names == ["제목", "본문", "본문2", "본문3"]
    ed.dirty = False
    ed.close()


def test_region_default_name_skips_title_when_taken_or_not_first_text(qapp, tmp_path):
    from app.qt.region_editor import RegionItem

    ed = _editor(tmp_path)
    ed.per_card.setChecked(True)
    for it in list(ed.items()):
        ed.scene.removeItem(it)
        if it in ed._order:
            ed._order.remove(it)
    pr = ed.scene.page_rect
    prot = RegionItem(QRectF(10, 10, pr.width() * 0.2, pr.height() * 0.1), {"name": "", "kind": "protect"})
    ed.scene.addItem(prot)
    ed.scene.created_item.emit(prot)
    assert prot.name == "보호"  # 글자 영역이 아니면 그 종류 이름
    prot.data["name"] = "제목"  # 다른 영역이 이미 ‘제목’
    assert _draw(ed, 0.5).name == "본문"
    ed.dirty = False
    ed.close()


# ---------------------------------------------------------------- 닫기는 오른쪽 아래
def test_close_buttons_bottom_right_in_review_and_region_editor(qapp, tmp_path, monkeypatch):
    _info, _fd, dlg = _review(tmp_path / "r", monkeypatch)
    dlg.resize(1400, 900)
    dlg.show()
    qapp.processEvents()
    r = _rect(dlg.close_btn, dlg)
    assert r.bottom() > dlg.height() - 40 and r.right() > dlg.width() - 40
    dlg.done(0)
    ed = _editor(tmp_path / "e")
    ed.resize(1200, 800)
    ed.show()
    qapp.processEvents()
    r, s = _rect(ed.close_btn, ed), _rect(ed.save_btn, ed)
    assert r.bottom() > ed.height() - 60 and s.right() <= r.left()  # Windows 표준: 저장하고 닫기(주 버튼)가 닫기 바로 왼쪽
    from app.qt import ui_codes

    assert ui_codes.button_code(ed.close_btn) == "0F-05"  # 자리가 바뀌어도 코드는 그대로
    ed.dirty = False
    ed.close()


# ---------------------------------------------------------------- 8. 확대한 채 상자 바로 밖 가장자리를 끌면 크기가 바뀐다
def test_region_edge_just_outside_rect_resizes_when_zoomed(qapp):
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QGraphicsView

    from app.qt.region_editor import PageScene, RegionItem

    sc = PageScene()
    sc.page_rect = QRectF(0, 0, 400, 300)
    sc.setSceneRect(sc.page_rect)
    v = QGraphicsView(sc)
    v.resize(800, 600)
    v.scale(2, 2)  # 고른 영역은 굵은 테두리(3)가 상자 밖 1.5까지 잡히므로, 그보다 넓은 띠가 생기는 배율
    it = RegionItem(QRectF(50, 20, 40, 30), {"name": "본문", "kind": "text"})
    sc.addItem(it)
    sc.add_kind = "text"  # 그리기 모드여도 고른 영역은 새 영역을 그리지 않고 가장자리를 잡는다
    it.setSelected(True)
    v.show()
    qapp.processEvents()
    v.centerOn(it)
    qapp.processEvents()
    start = v.mapFromScene(QPointF(90, 35)) + type(v.mapFromScene(QPointF(0, 0)))(5, 0)  # 오른쪽 변 바로 밖 5px
    assert not it.contains(it.mapFromScene(v.mapToScene(start)))
    assert sc.edge_outside(v.mapToScene(start)) is it
    end = start + type(start)(40, 0)
    QTest.mousePress(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(v.viewport(), end)
    QTest.mouseRelease(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    qapp.processEvents()
    assert len([x for x in sc.items() if isinstance(x, RegionItem)]) == 1  # 새 영역을 그리지 않았다
    assert it.rect().width() > 45 and abs(it.rect().left() - 50) < 0.5  # 오른쪽으로 늘었다
    assert sc.mouseGrabberItem() is None  # 마우스를 풀어 주었다
    v.close()


# ---------------------------------------------------------------- 4·5. 영역 지정: 그리기 모드에서 옆 영역 가장자리를 잡지 않음, 커서
def _scene(qapp):
    from PySide6.QtCore import QRectF
    from PySide6.QtWidgets import QGraphicsView

    from app.qt.region_editor import PageScene, RegionItem

    sc = PageScene()
    sc.page_rect = QRectF(0, 0, 400, 300)
    sc.setSceneRect(sc.page_rect)
    v = QGraphicsView(sc)
    v.resize(800, 600)
    it = RegionItem(QRectF(50, 20, 40, 30), {"name": "본문", "kind": "text"})
    sc.addItem(it)
    v.show()
    qapp.processEvents()
    return sc, v, it


def test_add_mode_draws_new_region_beside_unselected(qapp):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest

    from app.qt.region_editor import RegionItem

    sc, v, it = _scene(qapp)
    sc.add_kind = "text"
    near = QPointF(92, 25)  # 오른쪽 변 바로 밖 (화면 EDGE px 안)
    assert sc.region_at(near) is it and sc.edge_outside(near) is None
    start = v.mapFromScene(near)
    end = v.mapFromScene(QPointF(150, 80))
    QTest.mousePress(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(v.viewport(), end)
    QTest.mouseRelease(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    qapp.processEvents()
    assert len([x for x in sc.items() if isinstance(x, RegionItem)]) == 2  # 새 영역을 그렸다
    assert abs(it.rect().width() - 40) < 0.5  # 옆 영역은 그대로
    v.close()


def test_edge_outside_shows_resize_cursor(qapp):
    from PySide6.QtCore import QPointF, Qt

    sc, v, it = _scene(qapp)
    # 마우스 이동 이벤트는 다른 테스트 창이 남아 있으면 전달되지 않을 수 있어, 장면이 이동마다 부르는 함수를 직접 부른다
    sc._update_edge_cursor(QPointF(92, 35))
    assert v.viewport().cursor().shape() == Qt.CursorShape.SizeHorCursor
    sc._update_edge_cursor(QPointF(200, 200))
    assert v.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
    sc.add_kind = "text"  # 그리기 모드: 고르지 않은 영역 옆에서는 크기 조절 커서를 보이지 않는다
    sc._update_edge_cursor(QPointF(92, 35))
    assert v.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
    v.close()


# ---------------------------------------------------------------- P2-2: 0F 주 단추 ‘저장하고 닫기’ · Ctrl+S는 저장만
def test_save_and_close_primary_closes_window_but_ctrl_s_only_saves(qapp, tmp_path):
    from PySide6.QtCore import Qt

    from app.qt.dialogs import PRIMARY_QSS

    ed = _editor(tmp_path / "sc")
    ed.resize(1200, 800)
    ed.show()
    ed.activateWindow()
    qapp.processEvents()
    assert ed.save_btn.text() == "저장하고 닫기" and ed.save_btn.objectName() == "save_btn"
    assert ed.save_btn.styleSheet() == PRIMARY_QSS and ed.close_btn.objectName() == "close_btn"
    saved = []
    ed.saved.connect(lambda *a: saved.append(1))
    _draw(ed, 0.1)
    assert ed.dirty
    QTest.keyClick(ed, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert saved == [1] and not ed.dirty and ed.isVisible()  # Ctrl+S: 저장만, 창은 그대로
    _draw(ed, 0.4)
    assert ed.dirty
    ed.save_btn.click()  # 주 단추 한 번: 저장하고 닫힘
    assert saved == [1, 1] and not ed.dirty and not ed.isVisible()


def test_save_and_close_keeps_window_when_save_fails(qapp, tmp_path, monkeypatch):
    ed = _editor(tmp_path / "sc2")
    ed.show()
    qapp.processEvents()
    _draw(ed, 0.1)
    monkeypatch.setattr(service, "save_region_template", lambda *a, **k: ["영역 겹침"])
    ed.save_btn.click()
    assert ed.isVisible() and ed.dirty  # 저장하지 못했으면 닫지 않는다
    monkeypatch.undo()
    ed.dirty = False
    ed.close()


def test_primary_left_of_close_in_0f(qapp, tmp_path):
    ed = _editor(tmp_path / "ord")
    ed.resize(1200, 800)
    ed.show()
    qapp.processEvents()
    s, c = _rect(ed.save_btn, ed), _rect(ed.close_btn, ed)
    assert abs(s.center().y() - c.center().y()) <= 3 and s.right() <= c.left()
    assert c.right() > ed.width() - 40  # 닫기가 맨 오른쪽, 주 단추는 그 왼쪽 (오른쪽 정렬)
    ed.dirty = False
    ed.close()

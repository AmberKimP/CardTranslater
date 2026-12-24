"""번역 검수 창: 확정 뒤 다음 문제로 가기·닫기, 범위 바꾸기, 번역 뒤 곧장 결과로.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_batch_1180.py: 1.18.0 묶음: 아이콘 정의 뒤 ‘나중에’ 고른 칸 다시 읽기, 용어집 만들기 멈춤, 이름 겹침, 사전 값 지키기, ‘아이콘만 있음 · 원본 그대로’, 아이콘 정의 창의 사전 탭.
- test_batch_1410.py: 1.41 화면 손질: 모두 확정하면 카드 보기·번역 검수가 스스로 닫힘, 영역 기본 이름(제목·본문·본문2), 닫기는 오른쪽 아래, 카드 보기 아이콘 2칸씩, 어두운 바탕 카드의 상자 속 숫자.
- test_ui_1390.py: 1.39 화면 손질: 번역 검수 ‘확인 → 다음 칸’의 이슈 순서·닫고 ⑥ 한글 넣기, 한글 넣기 뒤 바로 결과 보기, 카드 보기 아이콘 칸 배치.
"""

from __future__ import annotations

import os
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import service  # noqa: E402

from tests.test_qt import _answers, _review  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})


# ---------------------------------------------------------------- 5A-06 → 5A-13
def test_review_closes_when_last_unchecked_row_is_confirmed(qapp, tmp_path, monkeypatch):
    _info, _fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    assert not dlg._saw_issues
    clicked = []
    dlg.close_btn.clicked.connect(lambda: clicked.append(1))
    dlg.confirm_next()  # 1쪽 확인 → 다음 칸 (2쪽이 남음)
    assert clicked == [] and dlg.current_row()["page"] == 2
    dlg.confirm_next()  # 마지막 남은 칸까지 확인: 닫기를 누른 것처럼 (닫기만: ⑥ 한글 넣기로 이어 가지 않음)
    assert clicked == [1] and dlg._closed and not dlg.resolved_all


def test_review_reopened_fully_checked_scope_does_not_close(qapp, tmp_path, monkeypatch):
    _info, _fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    for r in dlg.rows:
        r["checked"] = True
    dlg._fill_table()
    dlg._select_id(dlg.view_ids[0])
    dlg.confirm_next()
    assert not dlg._closed
    dlg.done(0)


def _issues(dlg, *levels):
    """검수 창의 줄에 이슈(꼭 고칠·확인해 볼 칸) 모양을 입힌다 (저장하지 않은 화면 자료만)."""
    for r, lv in zip(dlg.rows, levels):
        r["level"] = lv
        r["status"] = []
    dlg._saw_issues = any(dlg._is_issue(r) for r in dlg.rows)  # 불러올 때처럼
    dlg.view.setCurrentIndex(1)  # 확인 안 한 칸
    dlg._apply_filter(force=True)


def test_review_confirm_goes_to_next_issue_then_first_then_closes(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    _issues(dlg, "must", "look")
    assert dlg.current_row()["page"] == 1
    dlg.confirm_next()  # 뒤에 남은 이슈 -> 다음 이슈
    assert dlg.current_row()["page"] == 2 and not dlg.resolved_all
    # 앞(1쪽)을 다시 이슈로 만들어 두고 뒤에는 없는 상태: 첫 이슈로
    r1 = dlg.by_id[dlg.view_ids[0]]
    r1["checked"], r1["level"] = False, "must"
    dlg._fill_table()
    dlg.confirm_next()
    assert dlg.current_row()["page"] == 1 and not dlg.resolved_all
    dlg.confirm_next()  # 마지막 이슈까지 처리: 창이 닫힌다
    assert dlg.resolved_all and dlg._closed


def test_review_closes_on_plain_row_after_issues_handled_another_way(qapp, tmp_path, monkeypatch):
    """이슈를 ‘저장’(확인 표시)으로 다 처리한 뒤 보통 칸에서 ‘확인 → 다음 칸’을 눌러도 닫힌다 (1.39.0: 다음 줄로만 감)."""
    info, fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    _issues(dlg, "ok", "must")
    dlg._select_id(dlg.view_ids[1])
    dlg.save_here()  # 2쪽 이슈를 저장으로 확인
    assert not any(dlg._is_issue(r) for r in dlg.rows) and not dlg._closed
    dlg._select_id(dlg.view_ids[0])  # 이슈 아닌 1쪽에서
    dlg.confirm_next()
    assert dlg.resolved_all and dlg._closed


def test_review_scope_change_forgets_issues_of_previous_scope(qapp, tmp_path, monkeypatch):
    """앞 범위에서 본 이슈 때문에, 이슈가 없는 다른 범위의 보통 칸에서 닫고 ⑥을 시작하지 않는다."""
    info, fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    dlg._saw_issues = True  # 앞 범위에 이슈가 있었다
    dlg._on_scope_changed()
    qapp.processEvents()
    assert not dlg._saw_issues
    dlg._select_id(dlg.view_ids[0])
    dlg.confirm_next()
    assert not dlg.resolved_all and not dlg._closed
    dlg.done(0)


def test_review_without_any_issue_keeps_plain_next_row(qapp, tmp_path, monkeypatch):
    info, fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    dlg.confirm_next()
    assert dlg.current_row()["page"] == 2 and not dlg.resolved_all and not dlg._closed
    dlg.done(0)


def test_review_reopened_after_all_issues_checked_keeps_plain_next_row(qapp, tmp_path, monkeypatch):
    """예전에 이슈를 모두 확인한 범위(level은 남고 checked)를 다시 열어 보통 칸을 확인하면 닫지 않고 다음 줄."""
    info, fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    for r in dlg.rows:
        r["level"], r["checked"] = "must", True
    dlg._fill_table()
    dlg._select_id(dlg.view_ids[0])
    dlg.confirm_next()
    assert not dlg.resolved_all and not dlg._closed
    dlg.done(0)


def test_review_issue_hidden_by_filter_does_not_close(qapp, tmp_path, monkeypatch):
    """남은 이슈가 지금 거르기에 안 보이면 닫지도 옮기지도 않고 알린다."""
    info, fd, dlg = _review(tmp_path, monkeypatch)
    _answers(monkeypatch)
    _issues(dlg, "must", "must")
    dlg.view_ids = dlg.view_ids[:1]  # 2쪽 이슈를 목록에서만 뺀다
    dlg._fill_table()
    dlg._select_id(dlg.view_ids[0])
    dlg.confirm_next()
    assert not dlg.resolved_all and not dlg._closed and dlg.current_row()["page"] == 1
    assert "보이지 않습니다" in dlg.flash_label.text()
    dlg.done(0)


def test_review_translation_clicks_compose_after_resolved_close(qapp, tmp_path, monkeypatch):
    """이슈를 모두 처리하고 닫히면 ⑥ 한글 넣기 단추(0B-11)를 누른다."""
    from PySide6.QtWidgets import QPushButton

    from app.qt import review, steps

    clicks = []

    class FakeDlg:
        resolved = True

        def __init__(self, *a, **k):
            self.resolved_all = FakeDlg.resolved

        def exec(self):
            return 1

        def closing_message(self):
            return ""

    monkeypatch.setattr(review, "TranslationReviewDialog", FakeDlg)
    compose = QPushButton("⑥ 한글 넣기")
    compose.clicked.connect(lambda: clicks.append(1))
    page = types.SimpleNamespace(project_dir=tmp_path, step_buttons={"compose": compose}, win=None,
                                 _selected=lambda: None, refresh=lambda: None)
    act = steps.StepActions(page)
    act.review_translation()
    assert clicks == [1]
    compose.setEnabled(False)  # 아직 못 하는 상태면 누르지 않는다
    act.review_translation()
    assert clicks == [1]
    compose.setEnabled(True)
    FakeDlg.resolved = False  # 그냥 닫으면 누르지 않는다
    act.review_translation()
    assert clicks == [1]


def test_compose_done_goes_straight_to_results(qapp, tmp_path, monkeypatch):
    """한글 넣기가 모두 잘 끝나면 묻지 않고 결과 보기로, 문제가 있으면 예전처럼 알림 창."""
    from PySide6.QtWidgets import QMessageBox

    from app import service
    from app.qt import results

    shown = []
    boxes = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: boxes.append(self.text()) or 0)
    from PySide6.QtWidgets import QWidget

    page = QWidget()
    page.project_dir, page.refresh = tmp_path, lambda: None
    acts = results.OutputActions(page)
    monkeypatch.setattr(acts, "results", lambda note="": shown.append(note))
    ok = service.ProjectStepResult("done")
    ok.files = [{"file": "a", "state": "done", "from": "초벌"}]
    def settle():  # 결과 보기는 진행 창 콜백이 돌아온 뒤 한 박자 뒤에 열린다
        for _ in range(5):
            qapp.processEvents()
    acts._compose_done(ok)
    assert shown == []  # 콜백 안에서는 아직 열리지 않았다
    settle()
    assert shown == [""] and not boxes
    warn = service.ProjectStepResult("done")
    warn.files = [{"file": "a", "state": "done", "summary": {"넘침": 2}, "sheet_error": "합치지 못했습니다"}]
    acts._compose_done(warn)  # 알림은 창 대신 결과 보기 안내에
    settle()
    assert not boxes and "넘침 2" in shown[-1] and "합치지 못했습니다" in shown[-1]
    re_ = service.ProjectStepResult("done")
    re_.files = [{"file": "a", "state": "done", "reused": 5, "composed": 2,
                  "sheet_images": [str(tmp_path / "sheets" / "s1.png")]}]
    acts._compose_done(re_)  # 바뀐 카드만 다시 넣음·배열 이미지 폴더도 안내에 (리뷰 LOW)
    settle()
    assert not boxes and "2장만 다시" in shown[-1] and "배열 이미지 1장" in shown[-1]
    shown.clear()
    bad = service.ProjectStepResult("blocked", reason="a: 지운 결과가 없습니다")
    bad.files = [{"file": "a", "state": "blocked", "reason": "x", "blocking": ["x"]}]
    acts._compose_done(bad)
    assert shown == [] and len(boxes) == 1 and "지운 결과" in boxes[0]


def _save_auto_open(**flags):
    from app import service

    service.save_auto_open(flags)


def test_review_to_fonts_respects_setting_and_project(qapp, tmp_path, monkeypatch):
    """5A → 6A(⑥ 한글 넣기)도 설정 ‘auto_open_fonts’를 따른다: 끄면 누르지 않고 알림 줄에 단추만, 켜 두면 예전처럼."""
    from PySide6.QtWidgets import QPushButton

    from app.qt import review, steps

    clicks, notes = [], []

    class FakeDlg:
        def __init__(self, *a, **k):
            self.resolved_all = True

        def exec(self):
            return 1

        def closing_message(self):
            return "검수 끝"

    monkeypatch.setattr(review, "TranslationReviewDialog", FakeDlg)
    compose = QPushButton("⑥ 한글 넣기")
    compose.clicked.connect(lambda: clicks.append(1))
    page = types.SimpleNamespace(project_dir=tmp_path, step_buttons={"compose": compose}, win=None,
                                 _selected=lambda: None, refresh=lambda: None,
                                 notify=lambda text, button=None, fn=None: notes.append((text, button)))
    act = steps.StepActions(page)
    act.review_translation()
    assert clicks == [1]  # 기본 켬: 지금 동작 그대로
    _save_auto_open(auto_open_fonts=False)
    act.review_translation()
    assert clicks == [1] and notes[-1][1] == "⑥ 한글 넣기" and "검수를 마쳤습니다" in notes[-1][0]
    _save_auto_open(auto_open_fonts=True)

    class OtherProject(FakeDlg):
        def exec(self):
            page.project_dir = tmp_path / "other"  # 검수 창이 열려 있는 동안 다른 프로젝트로 바꿨다
            return 1
    monkeypatch.setattr(review, "TranslationReviewDialog", OtherProject)
    act.review_translation()
    assert clicks == [1]


def test_compose_done_respects_results_setting_and_project(qapp, tmp_path, monkeypatch):
    """한글 넣기 → 결과 보기(9A)는 설정 ‘auto_open_results’·같은 프로젝트일 때만 열린다 (콜백 안에서는 열지 않음)."""
    from PySide6.QtWidgets import QWidget

    from app import service
    from app.qt import results

    shown, notes = [], []
    page = QWidget()
    page.project_dir, page.refresh = tmp_path, lambda: None
    page.notify = lambda text, button=None, fn=None: notes.append((text, button))
    acts = results.OutputActions(page)
    monkeypatch.setattr(acts, "results", lambda note="": shown.append(note))
    ok = service.ProjectStepResult("done")
    ok.files = [{"file": "a", "state": "done", "from": "초벌"}]

    def settle():
        for _ in range(5):
            qapp.processEvents()
    _save_auto_open(auto_open_results=False)
    acts._compose_done(ok, tmp_path)
    settle()
    assert shown == [] and notes[-1][1] == "결과 보기"  # 끔: 열지 않고 알림 줄에 단추
    _save_auto_open(auto_open_results=True)
    acts._compose_done(ok, tmp_path / "other")  # 다른 프로젝트: 열지 않는다
    settle()
    assert shown == []
    acts._compose_done(ok, tmp_path)
    assert shown == []
    settle()
    assert shown == [""]


# ---------------------------------------------------------------- 5A 원문·한글 비교: 좌우 ↔ 위아래
def _shown_side(dlg):
    """화면에 놓인 모양: 두 칸의 자리로 본다 (좌우면 "side", 위아래면 "stack")."""
    a, b = (w.mapTo(dlg, w.rect().topLeft()) for w in (dlg.crop, dlg.preview))
    return "side" if b.x() > a.x() and a.y() == b.y() else "stack" if b.y() > a.y() and a.x() == b.x() else "?"


def test_review_compare_starts_with_the_bigger_layout_and_button_switches(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSize

    from app.qt import ui_codes

    _info, _fd, dlg = _review(tmp_path, monkeypatch)
    before = ui_codes.button_code(dlg.close_btn)
    dlg.resize(1400, 880)
    dlg.show()

    def put(w, h):
        dlg.panes.set_picture(QSize(w, h))
        qapp.processEvents()
        return _shown_side(dlg), dlg.layout_btn.text()
    assert put(900, 100) == ("stack", "좌우로 보기")  # 납작한 칸
    assert put(300, 500) == ("side", "위아래로 보기")  # 세로로 긴 칸
    assert abs(dlg.crop.width() - dlg.preview.width()) <= 1  # 좌우 폭이 같다
    assert put(900, 100) == ("stack", "좌우로 보기")  # 고르기 전에는 칸마다 다시 고른다
    dlg.layout_btn.click()
    qapp.processEvents()
    assert _shown_side(dlg) == "side" and dlg.layout_btn.text() == "위아래로 보기"
    assert put(900, 50)[0] == "side"  # 고른 뒤에는 칸이 바뀌어도 그대로
    dlg.move_row(1)
    dlg.resize(1100, 900)
    qapp.processEvents()
    assert _shown_side(dlg) == "side"
    dlg.layout_btn.click()
    qapp.processEvents()
    assert _shown_side(dlg) == "stack"
    n = max(int(ui_codes.button_code(b)[3:]) for b in (dlg.close_btn, *dlg.nav.buttons.values()))
    assert int(ui_codes.button_code(dlg.layout_btn)[3:]) > n and ui_codes.button_code(dlg.close_btn) == before
    dlg.done(0)


def test_compare_panes_pick_the_layout_that_shows_the_picture_bigger(qapp):
    """고른 쪽의 그림 배율이 다른 쪽보다 작지 않다 (여러 창·그림 비율). 창 크기가 바뀌면 다시 고른다."""
    from PySide6.QtCore import QSize

    from app.qt.step_common import FitImage
    from app.qt.work_layout import ComparePanes, panel

    a, b = FitImage(120), FitImage(120)
    panes = ComparePanes(panel("원문", a), panel("한글", b), (a, b))
    panes.show()

    def scale(pic):
        qapp.processEvents()
        return min(min(i.width() / pic.width(), i.height() / pic.height()) for i in (a, b))
    seen = set()
    for size in ((1000, 600), (600, 800), (700, 700)):
        for pic in (QSize(400, 80), QSize(400, 250), QSize(300, 300), QSize(200, 420)):
            panes.resize(*size)
            panes.set_picture(pic)
            picked, auto = panes.stacked, scale(pic)
            panes._set(not picked)
            assert auto >= scale(pic) * 0.99, (size, pic)
            panes._set(picked)
            seen.add(picked)
    assert seen == {True, False}
    panes.set_picture(QSize(300, 300))
    panes.resize(1000, 500)
    qapp.processEvents()
    assert not panes.stacked
    panes.resize(500, 1000)
    qapp.processEvents()
    assert panes.stacked
    panes.close()

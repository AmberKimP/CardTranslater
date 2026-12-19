"""UI 흐름 2·3단계 (P0-1·P0-2): 알림 한 줄 · 번역 방식 단추 · 끝나면 다음 창 자동 열기 (단계별 설정). 실제 모델 호출 없음."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app import service, workspace  # noqa: E402
from tests.test_qt import _project, _project_with_extract  # noqa: E402,F401


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _wait_until(qapp, cond, ms: int = 2000) -> bool:
    from PySide6.QtTest import QTest

    waited = 0
    while not cond() and waited < ms:
        QTest.qWait(10)
        waited += 10
    return bool(cond())


def _quiet(qapp, ms: int = 120) -> None:
    """뭔가 열렸어야 한다면 열릴 만큼 기다린다 (열리지 않아야 하는 시험용)."""
    from PySide6.QtTest import QTest

    QTest.qWait(ms)


def _no_info(monkeypatch):
    """알리기만 하는 창(QMessageBox.information)이 뜨면 실패."""
    def boom(*a, **k):
        raise AssertionError("알림 창이 떴습니다: " + " | ".join(str(x) for x in a[1:3]))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(boom))


def _exec_log(monkeypatch):
    """QMessageBox.exec가 불릴 때마다 (제목, 단추 글)을 모은다."""
    got = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: got.append(
        (self.windowTitle(), [b.text() for b in self.buttons()])) or 0)
    return got


def _open_page(tmp_path, extracted: bool = True):
    from app.qt.main import MainWindow

    info = _project_with_extract(tmp_path)[0] if extracted else _project(tmp_path)  # 영역과 읽은 칸이 있는 프로젝트 | 영역 없음
    win = MainWindow(root=tmp_path)
    win.open_project(info.dir)
    return win, win.project, info


def _extract_result(failed=0, remaining=0, state="done"):
    return SimpleNamespace(state=state, reason="", retry_after=None, files=[
        {"file": "카드/cards", "state": "done", "done": 3, "remaining": remaining, "failed": failed}])


def _translate_result(state="done", **kw):
    d = dict(state=state, reason="", retry_after=None, cells=3, translated=3, from_glossary=0, cached=0,
             term_mismatch=[], icon_mismatch=[], leftover=[], josa_wrong=[], josa_fixed=[])
    d.update(kw)
    return SimpleNamespace(**d)


def _fake_run(monkeypatch):
    """worker.run_with_dialog를 가짜로: 만든 작업을 모은다 (실제로 돌리지 않는다)."""
    ran = []
    monkeypatch.setattr("app.qt.steps.worker.run_with_dialog", lambda parent, title, job, *a, **k: ran.append(job))
    return ran


# ---------------------------------------------------------------- 설정
def test_settings_auto_open_defaults_roundtrip_and_old_file(tmp_path, monkeypatch):
    """단계별 ‘다음 창 열기’ 설정: 기본 모두 켬, 옛 설정 파일(새 키 없음)·모르는 키도 읽힌다, 저장하면 남는다."""
    from app import settings

    keys = ("auto_open_source_check", "auto_open_review", "auto_open_regions", "auto_open_fonts", "auto_open_results")
    assert tuple(service.AUTO_OPEN_KEYS) == keys
    p = tmp_path / "old_settings.json"
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(p))
    p.write_text(json.dumps({"data_dir": "x", "engine": "api", "future_key": 1}), encoding="utf-8")  # 옛 파일
    s = settings.load()
    assert s.engine == "api" and all(getattr(s, k) is True for k in keys)
    assert all(service.auto_open_enabled(k) for k in keys)
    service.save_auto_open({"auto_open_review": False, "nope": False})  # 모르는 이름은 무시
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert saved["auto_open_review"] is False and saved["auto_open_fonts"] is True and "nope" not in saved
    assert saved["engine"] == "api"  # 다른 설정은 그대로
    assert not service.auto_open_enabled("auto_open_review") and service.auto_open_enabled("auto_open_results")
    with pytest.raises(KeyError):
        service.auto_open_enabled("nope")


def test_settings_dialog_saves_auto_open_checks_without_shifting_codes(qapp, tmp_path):
    """0H 설정: ‘작업이 끝나면 다음 창 열기’ 체크 5개 (처음엔 모두 켬). 저장하면 값이 남고, 기존 단추 번호는 그대로."""
    from PySide6.QtWidgets import QPushButton

    from app.qt import ui_codes
    from app.qt.dialogs import AUTO_OPEN_LABELS, SettingsDialog

    d = SettingsDialog()
    assert set(d.auto_checks) == set(service.AUTO_OPEN_KEYS) == {k for k, _t in AUTO_OPEN_LABELS}
    assert all(cb.isChecked() for cb in d.auto_checks.values())
    codes = {b.text(): ui_codes.button_code(b) for b in d.findChildren(QPushButton) if b.text()}
    d.auto_checks["auto_open_fonts"].setChecked(False)
    d.auto_checks["auto_open_regions"].setChecked(False)
    d.accept()
    s = service.get_settings()
    assert s.auto_open_fonts is False and s.auto_open_regions is False
    assert s.auto_open_review and s.auto_open_source_check and s.auto_open_results
    d2 = SettingsDialog()  # 다시 열면 저장한 값
    assert not d2.auto_checks["auto_open_fonts"].isChecked() and d2.auto_checks["auto_open_review"].isChecked()
    assert codes["폴더 열기"] == "0H-05" and codes["저장"] == "0H-06"  # 체크 단추는 뒤에 센다: 기존 번호 그대로
    assert sorted(ui_codes.button_code(cb) for cb in d.auto_checks.values()) == [f"0H-{n:02d}" for n in range(8, 13)]


# ---------------------------------------------------------------- 알림 한 줄
def test_notice_line_lives_in_step_card_and_keeps_until_next(qapp, tmp_path):
    """0B 알림 한 줄: 단계 카드 안(단계 단추 아래), 글(+작은 단추 하나), 다음 알림이 올 때까지 남는다. 프로젝트를 새로 열면 지운다."""
    win, page, info = _open_page(tmp_path)
    win.show()
    qapp.processEvents()
    assert not page.notice_row.isVisible()  # 알릴 것이 없으면 줄이 없다
    got = []
    page.notify("글자 추출 끝:\n  다 읽었습니다", "② 원문 확인 열기", lambda: got.append(1))
    assert page.notice_row.isVisible() and page.notice_label.text() == "글자 추출 끝: 다 읽었습니다"
    assert page.notice_btn.isVisible() and page.notice_btn.text() == "② 원문 확인 열기"
    compose = page.step_buttons["compose"]
    assert page.notice_row.mapTo(page, page.notice_row.rect().topLeft()).y() > \
        compose.mapTo(page, compose.rect().topLeft()).y()  # 단계 단추 아래
    assert page.notice_row.parentWidget() is compose.parentWidget().parentWidget()  # 같은 카드 안 (단추는 ‘대상’ 글과 한 칸)
    page.notice_btn.click()
    assert got == [1]
    page.notify("다음 알림")
    assert page.notice_label.text() == "다음 알림" and not page.notice_btn.isVisible()
    page.load(info.dir)
    assert not page.notice_row.isVisible()
    win.close()


def test_extract_done_clean_is_notice_only_and_problems_keep_popup(qapp, tmp_path, monkeypatch):
    """P0-1 ①②: 실패 0·남은 0이면 알림 창 없이 알림 줄, 실패나 남은 카드가 있으면 요약 창 [② 원문 확인 열기 | 닫기]."""
    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    service.save_auto_open({"auto_open_source_check": False})  # 자동 열기와 따로: 알림만 본다
    opened = []
    monkeypatch.setattr(steps, "source_check", lambda *a, **k: opened.append(1))
    _no_info(monkeypatch)
    execs = _exec_log(monkeypatch)
    steps._extract_done(_extract_result(), ("f", "m", "e"), Path(page.project_dir))
    assert not execs and "글자 추출 끝" in page.notice_label.text() and "확인할 칸" in page.notice_label.text()
    assert page.notice_btn.text() == "② 원문 확인 열기"
    page.notice_btn.click()  # 자동으로 안 열었으니 알림 줄 단추로 연다
    assert opened == [1]
    for kw in ({"failed": 1}, {"remaining": 2}):
        execs.clear()
        page.notify("이전 알림")
        steps._extract_done(_extract_result(**kw), ("f", "m", "e"), Path(page.project_dir))
        assert execs == [("추출 끝", ["② 원문 확인 열기", "닫기"])]  # 요약 창 유지
        assert page.notice_label.text() == "이전 알림"
    win.close()


def test_exclude_dialog_send_flash_keeps_dialog_open(qapp, tmp_path, monkeypatch):
    """0G(P0-1): 다른 그룹으로 보낸 뒤 알림 창 대신 창 안 한 줄. 창은 닫히지 않고, 보낸 쪽은 잠기고 계속 빠진다."""
    from PySide6.QtWidgets import QInputDialog

    from app.qt.dialogs import ExcludePagesDialog

    info = _project(tmp_path)
    fd = Path(service.project_overview(info.dir)["groups"][0]["files"][0]["dir"])
    e = ExcludePagesDialog(fd, [])
    e.show()
    e.list.item(1).setCheckState(Qt.CheckState.Checked)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("정예", True)))
    _no_info(monkeypatch)
    e.send_to_group()
    assert e.isVisible() and e.moved and "2" in e.flash.text() and "정예" in e.flash.text()
    assert not (e.list.item(1).flags() & Qt.ItemFlag.ItemIsUserCheckable) and e.checked() == [2]
    e.send_to_group()  # 보낼 쪽이 남지 않았다: 다시 보내지 않는다 (오류 창 — 테스트에서는 자동으로 닫힘)
    assert workspace.included_pages(fd) == [1, 3]
    reason = workspace.file_settings(fd).get("exclude_reason")
    assert reason  # 보내면서 적힌 이유 (예: 다른 그룹에서 처리)
    e.accept()  # ‘체크한 쪽 빼기’ (이유 칸은 비어 있음): 보낸 쪽은 계속 빠져 있고 이유도 그대로
    assert workspace.included_pages(fd) == [1, 3]
    assert workspace.file_settings(fd).get("exclude_reason") == reason


def test_home_buttons_disabled_without_selection_with_tooltip(qapp, tmp_path):
    """0A(P0-1): 고르지 않으면 열기·게임 폴더 열기·삭제 단추를 꺼 두고 이유를 말풍선으로 (‘고르세요’ 알림 대신)."""
    from app.qt.main import MainWindow

    _project(tmp_path)
    win = MainWindow(root=tmp_path)
    home = win.home
    home.refresh()
    home.tree.setCurrentItem(None)
    home._sync_buttons()
    for b in (home.b_open, home.b_folder, home.b_delete, home.b_delete_game):
        assert not b.isEnabled() and "고르세요" in b.toolTip()
    assert home.select_project("p")
    for b in (home.b_open, home.b_folder, home.b_delete, home.b_delete_game):
        assert b.isEnabled() and "고르세요" not in b.toolTip()
    win.close()


def test_delete_and_reset_still_ask(qapp, tmp_path, monkeypatch):
    """P0-1 ⑤: 삭제·초기화는 여전히 질문이 뜬다 (아니오/취소면 아무것도 안 함)."""
    win, page, _info = _open_page(tmp_path)
    page.select_group(page.ov["groups"][0])
    asked = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *a, **k: asked.append(a[1]) or QMessageBox.StandardButton.No))
    execs = _exec_log(monkeypatch)
    page.delete_selected()
    assert asked == ["삭제"]
    page.reset_selected()
    assert execs and execs[-1][0] == "초기화" and "취소" in execs[-1][1]
    assert page.ov["groups"]  # 그대로
    win.close()


def test_term_changes_end_is_notice_not_popup(qapp, tmp_path, monkeypatch):
    """3B 끝(P0-1): 바뀐 용어를 반영한 뒤 알림 창 대신 0B 알림 한 줄. 이어서 할 일(then)은 그대로 한다."""
    import app.qt.term_changes as tc

    win, page, _info = _open_page(tmp_path)
    steps = page.steps

    class FakeDlg:
        def __init__(self, *a, **k):
            self.result = SimpleNamespace(applied=3, status_restored=False)

        def exec(self):
            return 1
    monkeypatch.setattr(tc, "TermChangesDialog", FakeDlg)
    _no_info(monkeypatch)
    r = SimpleNamespace(version=2, terms=5, changed=["炎"], changed_detail=[{"x": 1}], prev_status="translated",
                        prev_statuses=None)
    then = []
    steps._term_changes(r, [{"row": 1}], lambda: then.append(1))
    assert "3칸을 바꿨습니다" in page.notice_label.text() and then == [1]
    FakeDlg.exec = lambda self: 0  # ‘나중에’
    steps._term_changes(r, [{"row": 1}], None)
    assert "용어집 버전 2" in page.notice_label.text() and "炎" in page.notice_label.text()
    win.close()


# ---------------------------------------------------------------- 번역 방식
def test_glossary_dialog_mode_combo_defaults_to_normal_and_confirms_precise(qapp, tmp_path, monkeypatch):
    """P0-1 ③ (3A): [보통 번역 / 정밀 번역] 고르기, 단추 글에 방식, 늘 보통으로 시작, 정밀은 확인 한 번 (취소하면 창에 남음)."""
    from app.qt import step_common
    from app.qt.glossary_review import GlossaryReviewDialog

    rows = [{"원문 용어": "Gold", "번역": "금"}]
    d = GlossaryReviewDialog(tmp_path, rows)
    assert d.mode_combo.currentText() == "보통 번역" and d.ok_btn.text() == "번역 시작 (보통)"
    assert d.translate_model == "sonnet"
    d.mode_combo.setCurrentIndex(1)
    assert d.ok_btn.text() == "번역 시작 (정밀)" and d.translate_model == "opus"
    asked = []
    monkeypatch.setattr(step_common, "ask_choice", lambda *a, **k: asked.append(a[1]) or 1)  # 취소
    confirmed = []
    monkeypatch.setattr(d, "confirm", lambda: confirmed.append(1))
    d.start_translate()
    assert asked == ["정밀 번역"] and not confirmed and not d.translate_next  # 확인에서 취소: 아무것도 안 함
    monkeypatch.setattr(step_common, "ask_choice", lambda *a, **k: asked.append(a[1]) or 0)
    d.start_translate()
    assert confirmed == [1]
    d.mode_combo.setCurrentIndex(0)  # 보통은 묻지 않는다
    asked.clear()
    confirmed.clear()
    d.start_translate()
    assert not asked and confirmed == [1]
    d.mode_combo.setCurrentIndex(1)  # 정밀을 골랐다 닫아도 다음에 열면 다시 보통
    assert GlossaryReviewDialog(tmp_path, rows).mode_combo.currentText() == "보통 번역"


def test_glossary_start_translate_runs_with_chosen_model_without_mode_window(qapp, tmp_path, monkeypatch):
    """3A에서 고른 방식(보통/정밀)이 translate_project에 그대로 가고, 번역 방식 창은 다시 뜨지 않는다."""
    from app.qt import glossary_review
    from app.qt.translate_options import TranslateOptionsDialog

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    monkeypatch.setattr(steps, "_engine", lambda: "claude-code")
    monkeypatch.setattr(service, "glossary_review_rows", lambda _p: [{"원문 용어": "Gold", "번역": "금"}])
    ran = _fake_run(monkeypatch)
    execs = _exec_log(monkeypatch)

    def no_window(self):
        raise AssertionError("방식 창이 떴습니다")
    monkeypatch.setattr(TranslateOptionsDialog, "exec", no_window)

    class Dlg:
        model = "sonnet"

        def __init__(self, *_a):
            self.result = SimpleNamespace(changed_detail=None, changed=[], version=1, terms=1)
            self.translate_next, self.rebuild, self.translate_model = True, False, Dlg.model

        def exec(self):
            return 1
    monkeypatch.setattr(glossary_review, "GlossaryReviewDialog", Dlg)
    steps.review_glossary()
    assert len(ran) == 1 and ran[0].fn is service.translate_project and ran[0].kwargs["model"] == "sonnet"
    assert not execs
    Dlg.model = "opus"
    steps.review_glossary()
    assert ran[1].kwargs["model"] == "opus" and not execs  # 정밀 확인은 3A 창에서 이미 했다
    win.close()


def test_translate_button_one_window_for_scope_and_mode(qapp, tmp_path, monkeypatch):
    """P0-1 ④: 0B ④를 그룹을 고른 채 누르면 범위+방식 창 하나만. 전체면 방식만 고르는 작은 창. 정밀은 확인 한 번."""
    from app.qt import step_common
    from app.qt.translate_options import TranslateOptionsDialog

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    monkeypatch.setattr(steps, "_engine", lambda: "claude-code")
    ran = _fake_run(monkeypatch)
    execs = _exec_log(monkeypatch)
    seen = []
    pick = {"sel": False, "model": 0, "ok": True}

    def fake_exec(self):
        seen.append((self.scoped, self.only_selected, self.model))
        if self.scoped and pick["sel"]:
            self.scope_sel.setChecked(True)
        self.mode.setCurrentIndex(pick["model"])
        return pick["ok"]
    monkeypatch.setattr(TranslateOptionsDialog, "exec", fake_exec)
    steps.translate()  # 전체: 방식만
    assert seen == [(False, False, "sonnet")] and ran[0].kwargs["model"] == "sonnet" and ran[0].kwargs["files"] is None
    g = page.ov["groups"][0]
    page.select_group(g)
    seen.clear()
    pick["sel"] = True
    steps.translate()  # 그룹을 고른 채: 창 하나, 고른 항목만
    assert len(seen) == 1 and seen[0][0] is True and not execs
    assert ran[1].kwargs["files"] == [f["dir"] for f in g["files"]]
    pick["sel"] = False
    steps.translate()  # 같은 창에서 ‘전체’를 고르면 전체
    assert ran[2].kwargs["files"] is None and page.scope() == ("전체", None)
    page.select_group(g)
    n = len(ran)
    pick["ok"] = False
    steps.translate()  # 취소
    assert len(ran) == n
    pick.update(ok=True, model=1)
    asked = []
    monkeypatch.setattr(step_common, "ask_choice", lambda *a, **k: asked.append(a[1]) or 1)  # 정밀 확인에서 취소
    steps.translate()
    assert asked == ["정밀 번역"] and len(ran) == n
    monkeypatch.setattr(step_common, "ask_choice", lambda *a, **k: asked.append(a[1]) or 0)
    steps.translate()
    assert len(ran) == n + 1 and ran[-1].kwargs["model"] == "opus"
    win.close()


# ---------------------------------------------------------------- 다음 창 자동 열기 (P0-2)
def test_extract_done_auto_opens_source_check_after_callback_returns(qapp, tmp_path, monkeypatch):
    """P0-2 ①③: 조건이 다 맞으면 ② 원문 확인이 열린다 — 콜백이 돌아온 뒤에, 알림 줄에 요약."""
    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    opened = []
    monkeypatch.setattr(steps, "source_check", lambda *a, **k: opened.append(1))
    _no_info(monkeypatch)
    steps._extract_done(_extract_result(), ("f", "m", "e"), Path(page.project_dir))
    assert opened == []  # 콜백 안에서는 아직 열리지 않았다
    assert "다 읽었습니다" in page.notice_label.text() and "원문 확인" in page.notice_label.text()
    assert not page.notice_btn.isVisible()
    assert _wait_until(qapp, lambda: opened == [1])
    win.close()


@pytest.mark.parametrize("why", ["failed", "remaining", "reading", "other_project", "setting_off", "resume_timer",
                                 "paused"])
def test_extract_done_does_not_auto_open_when_a_condition_fails(qapp, tmp_path, monkeypatch, why):
    """P0-2 ②④: 실패·남은 카드·다시 읽는 중·다른 프로젝트·설정 끔·한도 이어 하기 타이머·한도로 멈춤 — 각각이면 열지 않는다."""
    from PySide6.QtCore import QTimer

    import app.qt.steps as steps_mod

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    opened = []
    monkeypatch.setattr(steps, "source_check", lambda *a, **k: opened.append(1))
    monkeypatch.setattr(steps_mod, "_ask_list", lambda *a, **k: False)
    _exec_log(monkeypatch)
    pdir = Path(page.project_dir)
    r = _extract_result()
    if why == "failed":
        r = _extract_result(failed=1)
    elif why == "remaining":
        r = _extract_result(remaining=1)
    elif why == "reading":
        steps._sc_dlg = SimpleNamespace(reading={("a", 1, "b")})
    elif why == "other_project":
        pdir = pdir / "other"
    elif why == "setting_off":
        service.save_auto_open({"auto_open_source_check": False})
    elif why == "resume_timer":
        steps.resume_timer = QTimer(page)
        steps.resume_timer.setSingleShot(True)
        steps.resume_timer.start(600_000)
    elif why == "paused":
        r = SimpleNamespace(state="paused", reason="한도", retry_after=None, files=r.files)
    steps._extract_done(r, ("f", "m", "e"), pdir)
    _quiet(qapp)
    assert opened == []
    if why == "resume_timer":
        assert steps.resume_timer.isActive()  # 이어 하기 타이머는 그대로 돈다
        steps.resume_timer.stop()
    win.close()


def test_limit_paused_extract_never_auto_opens_and_notes_on_page(qapp, tmp_path, monkeypatch):
    """한도로 멈춘 추출: 이어 하기를 걸면 알림 줄에 알리고(상태 줄 아님) 원문 확인은 열지 않는다. 타이머는 그대로."""
    import app.qt.steps as steps_mod

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    opened = []
    monkeypatch.setattr(steps, "source_check", lambda *a, **k: opened.append(1))
    monkeypatch.setattr(steps_mod, "_ask_list", lambda *a, **k: True)
    status_before = win.statusBar().currentMessage()
    r = SimpleNamespace(state="paused", reason="한도", retry_after=(datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"), files=_extract_result().files)
    steps._extract_done(r, ("f", "m", "e"), Path(page.project_dir))
    _quiet(qapp)
    assert opened == [] and steps.resume_timer.isActive()
    assert "자동으로 이어 합니다" in page.notice_label.text() and win.statusBar().currentMessage() == status_before
    steps.resume_timer.stop()
    win.close()


def test_translate_done_clean_auto_opens_review_after_callback(qapp, tmp_path, monkeypatch):
    """P0-2: 번역이 문제 없이 끝나면 ⑤ 번역 검수가 열리고(콜백이 돌아온 뒤), 요약은 알림 줄에. 창은 뜨지 않는다."""
    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    opened = []
    monkeypatch.setattr(steps, "review_translation", lambda: opened.append(1))
    _no_info(monkeypatch)
    execs = _exec_log(monkeypatch)
    steps._translate_done(_translate_result(), Path(page.project_dir))
    assert opened == [] and not execs and "번역 끝" in page.notice_label.text()
    assert _wait_until(qapp, lambda: opened == [1])
    win.close()


@pytest.mark.parametrize("why", ["issues", "failed", "cancelled", "other_project", "setting_off", "reading",
                                 "resume_timer"])
def test_translate_done_does_not_auto_open_when_a_condition_fails(qapp, tmp_path, monkeypatch, why):
    from PySide6.QtCore import QTimer

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    opened = []
    monkeypatch.setattr(steps, "review_translation", lambda: opened.append(1))
    monkeypatch.setattr("app.qt.steps.show_problem", lambda *a, **k: None)
    execs = _exec_log(monkeypatch)
    pdir = Path(page.project_dir)
    r = _translate_result()
    if why == "issues":
        r = _translate_result(leftover=["a"])
    elif why == "failed":
        r = _translate_result("failed", reason="x")
    elif why == "cancelled":
        r = _translate_result("cancelled")
    elif why == "other_project":
        pdir = pdir / "other"
    elif why == "setting_off":
        service.save_auto_open({"auto_open_review": False})
    elif why == "reading":
        steps._sc_dlg = SimpleNamespace(reading={("a", 1, "b")})
    elif why == "resume_timer":
        steps.resume_timer = QTimer(page)
        steps.resume_timer.setSingleShot(True)
        steps.resume_timer.start(600_000)
    steps._translate_done(r, pdir)
    _quiet(qapp)
    assert opened == []
    if why == "issues":  # 확인할 것이 있으면 창을 유지한다
        assert execs and execs[0][1] == ["번역 검수 열기", "닫기"]
    if why == "setting_off":  # 끈 경우: 알림 줄 단추로 직접 연다
        assert page.notice_btn.text() == "⑤ 번역 검수 열기"
        page.notice_btn.click()
        assert opened == [1]
    if why == "resume_timer":
        assert steps.resume_timer.isActive()
        steps.resume_timer.stop()
    win.close()


def test_add_files_notice_and_regions_auto_open(qapp, tmp_path, monkeypatch):
    """0D: 경고는 0B 알림 한 줄, ‘영역이 없습니다. 지금 지정할까요?’ 질문 대신 영역 지정 창을 열고, 끄면 예전 질문."""
    import app.qt.main as main_mod

    win, page, _info = _open_page(tmp_path, extracted=False)
    info = {"group": "카드", "added": ["x"], "skipped": [], "has_regions": False, "warnings": ["이미지 6장 → 카드 6장"]}

    class FakeAdd:
        def __init__(self, *a, **k):
            self.result_info = dict(info)

        def exec(self):
            return 1
    monkeypatch.setattr(main_mod, "AddFilesDialog", FakeAdd)
    opened, asked = [], []
    monkeypatch.setattr(page, "_open_editor", lambda g: opened.append(g["name"]))
    _no_info(monkeypatch)

    def question(*a, **k):
        asked.append(a[2])
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    page.add_files()
    assert "이미지 6장 → 카드 6장" in page.notice_label.text() and not asked and opened == []
    assert _wait_until(qapp, lambda: opened == ["카드"])
    assert not asked
    service.save_auto_open({"auto_open_regions": False})  # 끔: 예전 질문
    opened.clear()
    page.add_files()
    assert asked and "영역이 없습니다" in asked[0] and opened == ["카드"]
    asked.clear()
    opened.clear()
    service.save_auto_open({"auto_open_regions": True})
    info["has_regions"] = True  # 영역이 있는 그룹: 열지도 묻지도 않는다
    page.add_files()
    _quiet(qapp)
    assert not asked and opened == []
    win.close()


def test_add_files_regions_not_opened_after_switching_project(qapp, tmp_path, monkeypatch):
    import app.qt.main as main_mod

    win, page, _info = _open_page(tmp_path, extracted=False)

    class FakeAdd:
        def __init__(self, *a, **k):
            self.result_info = {"group": "카드", "added": ["x"], "skipped": [], "has_regions": False, "warnings": []}

        def exec(self):
            return 1
    monkeypatch.setattr(main_mod, "AddFilesDialog", FakeAdd)
    opened = []
    monkeypatch.setattr(page, "_open_editor", lambda g: opened.append(1))
    page.add_files()
    page.project_dir = tmp_path / "other"  # 한 박자 사이에 다른 프로젝트로
    _quiet(qapp)
    assert opened == []
    win.close()


# ---------------------------------------------------------------- P1-2: 2A ‘닫고 ③ 용어집으로’ 콜백 (steps.py)
@pytest.mark.parametrize("same_project", [True, False])
def test_source_check_go_glossary_callback_opens_glossary_only_in_same_project(qapp, tmp_path, monkeypatch, same_project):
    import app.qt.source_check as sc
    from app.qt.steps import StepActions

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    made = []

    class FakeDialog:
        def __init__(self, pdir, files, parent=None, engine=None, focus=None, scope=None):
            self.project_dir, self.reading, self.on_idle, self.go_next_requested = pdir, set(), None, False
            made.append(self)

        def exec(self):
            self.go_next_requested = True  # ‘닫고 ③ 용어집으로’
            if not same_project:  # 닫은 뒤 다른 프로젝트를 열었다
                monkeypatch.setattr(StepActions, "pdir", property(lambda s: Path(tmp_path) / "other"))
            return 1

        def refresh(self):
            pass

    monkeypatch.setattr(sc, "SourceCheckDialog", FakeDialog)
    monkeypatch.setattr(steps, "_changed_cells", lambda files: [])
    monkeypatch.setattr(steps, "_erase_stale", lambda *a, **k: False)
    opened = []
    monkeypatch.setattr(steps, "glossary", lambda: opened.append(1))
    steps._open_source_check([], None, None, {})
    assert len(made) == 1
    assert opened == ([1] if same_project else [])
    win.close()


def _fake_sc(monkeypatch, sc, steps, events):
    class FakeDialog:
        def __init__(self, pdir, files, parent=None, engine=None, focus=None, scope=None):
            self.project_dir, self.reading, self.on_idle, self.go_next_requested = pdir, set(), None, False

        def exec(self):
            self.go_next_requested = True
            return 1

        def refresh(self):
            pass

    monkeypatch.setattr(sc, "SourceCheckDialog", FakeDialog)
    monkeypatch.setattr(steps, "glossary", lambda: events.append("glossary"))


def test_go_glossary_opens_after_stale_erase_message_box(qapp, tmp_path, monkeypatch):
    """2A→3A: 다시 지우기 안내 창(확인 안 한 칸)이 먼저 뜨고 닫힌 뒤에 ③이 열린다."""
    import app.qt.source_check as sc

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    events = []
    _fake_sc(monkeypatch, sc, steps, events)
    monkeypatch.setattr(steps, "_changed_cells", lambda files: [{"x": 1}])
    monkeypatch.setattr(service, "stale_erase_files", lambda dirs, cells=None: ["d1"] if not cells else [])
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: events.append("box")))
    steps._open_source_check([], None, None, {})
    assert events == ["box", "glossary"]
    win.close()


def test_go_glossary_waits_for_stale_re_erase_job(qapp, tmp_path, monkeypatch):
    """다시 지우기 작업이 시작되면 ③은 그 작업의 끝(성공·실패)에 연다 (함께 돌지 않는다)."""
    import app.qt.source_check as sc
    from app.qt import bg_erase

    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    events = []
    _fake_sc(monkeypatch, sc, steps, events)
    monkeypatch.setattr(steps, "_changed_cells", lambda files: [])
    monkeypatch.setattr(service, "stale_erase_files", lambda dirs, cells=None: ["d1"])
    jobs = []
    monkeypatch.setattr(bg_erase, "run_exclusive", lambda parent, title, job, done, fail=None: jobs.append((done, fail)))
    monkeypatch.setattr(steps, "_erase_stale_done", lambda r: events.append("erase_done"))
    steps._open_source_check([], None, None, {})
    assert events == [] and len(jobs) == 1  # 지우는 동안 ③은 열리지 않았다
    jobs[0][0](SimpleNamespace(state="done", files=[], reason=""))
    assert events == ["erase_done", "glossary"]
    events.clear()
    steps._open_source_check([], None, None, {})
    jobs[1][1]("실패")  # 실패해도 이어서 연다
    assert events[-1] == "glossary"
    win.close()


def test_translation_excel_note_uses_summary_popup_not_auto_open(qapp, tmp_path, monkeypatch):
    """번역이 문제 없이 끝나도 검수 엑셀을 다시 못 만들었다는 알림이 있으면 알림 줄 자동 열기 대신 요약 창."""
    win, page, _info = _open_page(tmp_path)
    steps = page.steps
    got = _exec_log(monkeypatch)
    opened = []
    monkeypatch.setattr(steps, "review_translation", lambda: opened.append(1))
    monkeypatch.setattr(service, "auto_open_enabled", lambda key: True)
    r = SimpleNamespace(state="done", reason="", retry_after=None, term_mismatch=[], icon_mismatch=[], leftover=[], josa_wrong=[], josa_fixed=[],
                        cells=3, translated=3, from_glossary=0, cached=0, excel_note="검수 엑셀을 다시 만들지 못했습니다")
    steps._translate_done(r, Path(steps.pdir))
    qapp.processEvents()
    assert got and got[0][0] == "④ 전체 번역" and opened == []
    win.close()


# ---------------------------------------------------------------- P2-3: 3A ‘용어 후보 다시 만들기…’는 머리, ‘번역 시작’은 맨 아래
def _center_y(w, win):
    return w.mapTo(win, w.rect().center()).y()


def test_glossary_rebuild_moves_to_header_away_from_start_button(qapp, tmp_path):
    from app.qt.glossary_review import GlossaryReviewDialog

    d = GlossaryReviewDialog(tmp_path, [{"원문 용어": "Gold", "번역": "금"}])
    d.resize(1300, 800)
    d.show()
    qapp.processEvents()
    assert abs(_center_y(d.rebuild_btn, d) - _center_y(d.export_btn, d)) <= 3  # 엑셀 단추와 같은 줄 (머리)
    assert d.rebuild_btn.mapTo(d, d.rebuild_btn.rect().topLeft()).x() > d.export_btn.mapTo(d, d.export_btn.rect().topLeft()).x()
    assert _center_y(d.rebuild_btn, d) < _center_y(d.ok_btn, d) - 300  # 번역 시작과 다른 줄
    d.reject()


# ---------------------------------------------------------------- P2-1: 주 단추가 닫기/취소 왼쪽 (Windows 표준)
def _row_left_of(primary, close, win):
    p, c = primary.mapTo(win, primary.rect().topRight()), close.mapTo(win, close.rect().topLeft())
    return abs(_center_y(primary, win) - _center_y(close, win)) <= 3 and p.x() <= c.x()


def test_primary_button_is_left_of_close_in_custom_bottom_rows(qapp, tmp_path):
    from app.qt.cut_preview import CutPreviewDialog
    from app.qt.dialogs import PRIMARY_QSS
    from app.qt.glossary_review import GlossaryReviewDialog

    d = GlossaryReviewDialog(tmp_path, [{"원문 용어": "Gold", "번역": "금"}])
    d.resize(1300, 800)
    d.show()
    qapp.processEvents()
    from PySide6.QtWidgets import QPushButton

    close = next(b for b in d.findChildren(QPushButton) if b.text().startswith("닫기"))
    assert d.ok_btn.styleSheet() == PRIMARY_QSS and _row_left_of(d.ok_btn, close, d)  # 3A
    assert close.mapTo(d, close.rect().topRight()).x() > d.width() - 40  # 오른쪽 정렬
    d.reject()
    from PIL import Image

    png = tmp_path / "t.png"
    Image.new("RGB", (200, 120), "white").save(png)
    cut = CutPreviewDialog(png, 5, 1)  # 0L (예전부터 확인 | 취소)
    cut.show()
    qapp.processEvents()
    assert cut.ok.styleSheet() == PRIMARY_QSS and _row_left_of(cut.ok, cut.cancel, cut)
    cut.reject()

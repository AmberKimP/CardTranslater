"""테스트가 실제 Claude Code·API를 부르지 않게 막는다 (비용·요금제 사용량 방지)."""

import gc
import hashlib
import os
import sys
from pathlib import Path

import pytest

# 이 PC 사용자의 실제 파일: 테스트가 끝난 뒤 바뀌었으면 실패시킨다 (예전에 last_project가 pytest 임시 폴더로 바뀌었음)
_REAL_USER_FILES = [Path(os.environ.get("APPDATA") or Path.home() / ".cardtranslater") / "CardTranslater" / n
                    for n in ("settings.json", "api_key.bin", "gemini_key.bin")]


def _digest(p: Path) -> str | None:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def pytest_sessionstart(session):
    session.config._real_user_files = {p: _digest(p) for p in _REAL_USER_FILES}


def pytest_sessionfinish(session, exitstatus):
    session.config._ct_session = session
    before = getattr(session.config, "_real_user_files", {})
    changed = [str(p) for p, d in before.items() if _digest(p) != d]
    if changed:
        session.exitstatus = 1
        print("\n[conftest] 테스트가 실제 사용자 파일을 바꿨습니다: " + ", ".join(changed))


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """Qt 화면 테스트를 돌렸으면 파이썬 마무리 정리 없이 끝낸다 (결과·요약·캐시는 이미 다 썼다).
    다 통과해도 파이썬이 남은 Qt 객체를 아무 순서로 지우다 절반쯤 죽어(0xC0000409, ‘Fatal Python error: Aborted’)
    release.py가 테스트 실패로 멈췄다. os._exit도 Qt의 전역 소멸자를 돌려 죽으므로 TerminateProcess로 끝낸다
    (app.qt.main.terminate_now: 앱도 같은 방법으로 끝낸다).
    CT_PYTEST_FULL_TEARDOWN=1이면 예전처럼 정리한다 (끝날 때 죽는지 볼 때)."""
    session = getattr(config, "_ct_session", None)
    if session is None or "PySide6.QtWidgets" not in sys.modules or os.environ.get("CT_PYTEST_FULL_TEARDOWN"):
        return
    from app.qt.main import terminate_now

    terminate_now(int(session.exitstatus))


@pytest.fixture(autouse=True)
def _isolated_user_files(monkeypatch, tmp_path_factory):
    """설정(settings.json)·API 키·로그를 임시 폴더로: 테스트가 사용자의 실제 설정을 바꾸지 않게."""
    d = tmp_path_factory.mktemp("userfiles")
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(d / "settings.json"))
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(d / "logs"))


@pytest.fixture(autouse=True)
def _forget_gemini_limits():
    """앱을 켠 동안 기억하는 Gemini 한도·늦은 모델이 다음 시험으로 넘어가지 않게."""
    yield
    if (m := sys.modules.get("app.llm_gemini")) is not None:
        m.forget_limits()


@pytest.fixture(autouse=True)
def _event_log_off():
    """이벤트 로그를 켠 시험이 다음 시험에 켜진 채로 남기지 않게."""
    yield
    from app import eventlog

    eventlog.stop()


@pytest.fixture(autouse=True)
def _no_installed_font_pack(monkeypatch, tmp_path_factory):
    """이 PC에 설치된 글꼴 묶음(%LOCALAPPDATA%)을 테스트가 보지 않게 (빈 폴더)."""
    monkeypatch.setenv("CARDTRANSLATER_FONT_PACK", str(tmp_path_factory.mktemp("fontpack")))


@pytest.fixture(autouse=True)
def _single_process(monkeypatch):
    """글자 지우기·한글 넣기 동시 처리는 그것을 보는 테스트만 켠다 (프로세스를 띄우면 느리다)."""
    monkeypatch.setenv("CARDTRANSLATER_WORKERS", "1")
    monkeypatch.setenv("CARDTRANSLATER_EXTRACT_WORKERS", "1")  # ① 동시 요청은 그것을 보는 테스트만 (요청 순서를 정해 두려고)


@pytest.fixture(autouse=True)
def _no_background_erase(monkeypatch):
    """프로젝트 화면을 여는 테스트가 뒤에서 글자 지우기를 시작하지 않게 (그것을 보는 테스트만 켠다)."""
    monkeypatch.setenv("CARDTRANSLATER_NO_BG_ERASE", "1")


@pytest.fixture(autouse=True)
def _no_modal_boxes(monkeypatch):
    """알림 창(QMessageBox)이 사람을 기다리지 않게 바로 닫는다. 모든 테스트에 자동으로 적용된다: 예전에는 몇몇
    파일에만 있어서 진짜 창이 뜬 전체 테스트가 80분 동안 멈췄다 (2026-12-07). 화면 테스트 파일은 모음 단계에서
    PySide6를 불러오므로, 아직 안 불러왔으면 고칠 것이 없다 (화면 없는 테스트를 느리게 하지 않으려고)."""
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtWidgets import QMessageBox

    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.No))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.No)


@pytest.fixture(autouse=True)
def _delete_leftover_windows(monkeypatch):
    """이 테스트가 만들고 남긴 창을 지운다. 신호에 이은 람다가 창을 붙잡아 저절로 사라지지 않으므로, 전체 테스트에서 창이
    수백 개 쌓여 앱 테마를 입히는 테스트가 50초씩 걸렸다 (모든 창을 다시 칠한다). 닫기(close)는 저장을 물을 수 있어
    부르지 않는다. monkeypatch를 받는 것은 가짜로 바꾼 것이 되돌려지기 전에 지우려고.
    쓰레기 수집은 앱처럼 화면 스레드에서만 한다 (worker.collect_on_gui_thread): 작업 스레드의 자동 수집이 버려진 창을
    지우다 전체 테스트가 0xC0000005로 죽었다. 남은 작업도 기다린다: 다음 테스트의 가짜 함수를 부르지 않게."""
    widgets = sys.modules.get("PySide6.QtWidgets")
    before = set(widgets.QApplication.topLevelWidgets()) if widgets and widgets.QApplication.instance() else set()
    if widgets is not None and widgets.QApplication.instance() is not None:  # 없으면 끝에서 수집하지 않으므로 켜 둔다
        gc.disable()
    yield
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets is None or widgets.QApplication.instance() is None:
        return
    from PySide6.QtCore import QCoreApplication, QEvent, QThread, QThreadPool

    from app.qt import worker

    finished = QThreadPool.globalInstance().waitForDone(10000)
    for w in widgets.QApplication.topLevelWidgets():
        if w in before or w.parent() is not None:  # 부모가 있는 메뉴·목록 창은 부모와 함께 사라진다
            continue
        if any(t.isRunning() for t in w.findChildren(QThread)):  # 도는 스레드를 지우면 프로세스가 죽는다
            continue
        w.hide()
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    worker.collect_due()
    assert finished, "이 테스트가 시작한 작업이 10초가 지나도 끝나지 않았습니다 (다음 테스트에 섞입니다)"


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    def refuse(*a, **k):
        raise RuntimeError("테스트에서 실제 claude 명령을 실행하려 했습니다. 가짜 runner를 넣으세요")

    monkeypatch.setattr("app.extract_cc._run_subprocess", refuse)

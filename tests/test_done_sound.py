"""5초 넘게 걸린 작업이 끝나면 소리 (설정·작업 스레드·설정 창). 실제 소리는 내지 않는다."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import service, settings


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(tmp_path / "settings.json"))


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_done_sound_setting_round_trip(tmp_path):
    assert settings.load().done_sound_on is True and settings.load().done_sound == ""
    snd = tmp_path / "jobs.mp3"
    snd.write_bytes(b"x")
    service.save_done_sound(True, str(snd))
    assert service.done_sound_file() == snd
    service.save_done_sound(True, str(tmp_path / "없음.mp3"))  # 파일이 없으면 Windows 기본 소리
    assert service.done_sound_file() == service.default_done_sound()
    service.save_done_sound(False, str(snd))
    assert service.done_sound_file() is None


def test_sound_only_after_long_successful_job(qapp, monkeypatch):
    from app.qt import sound, worker

    played = []
    monkeypatch.setattr(sound, "play_done", lambda: played.append(1) or True)
    worker._done_sound(service.DONE_SOUND_MIN_S - 0.1)
    assert played == []
    worker._done_sound(service.DONE_SOUND_MIN_S + 0.1)
    assert played == [1]


def test_job_done_signal_triggers_sound_check(qapp, monkeypatch):
    from PySide6.QtCore import QThreadPool

    from app.qt import worker

    seen = []
    monkeypatch.setattr(worker, "_done_sound", lambda elapsed: seen.append(elapsed))
    job = worker.start(worker.Job(lambda: 1, with_progress=False))
    QThreadPool.globalInstance().waitForDone(3000)
    qapp.processEvents()
    assert len(seen) == 1 and seen[0] >= 0
    fail = worker.start(worker.Job(lambda: 1 / 0, with_progress=False))  # 실패는 소리 없음
    QThreadPool.globalInstance().waitForDone(3000)
    qapp.processEvents()
    assert len(seen) == 1 and job and fail


@pytest.fixture
def chimes(monkeypatch):
    """끝 소리 횟수. 짧은 시험 작업도 ‘오래 걸린 작업’으로 본다."""
    from app.qt import sound

    played = []
    monkeypatch.setattr(service, "DONE_SOUND_MIN_S", 0.0)
    monkeypatch.setattr(sound, "play_done", lambda: played.append(1) or True)
    return played


def _drain(qapp):
    from PySide6.QtCore import QThreadPool

    for _ in range(10):
        QThreadPool.globalInstance().waitForDone(3000)
        qapp.processEvents()


@pytest.mark.parametrize("result, n", [
    ({"state": "done"}, 1), ({"state": "scanned"}, 1), (None, 1), ([1], 1), (SimpleNamespace(state="done"), 1),
    (SimpleNamespace(state="review_ready"), 1), (SimpleNamespace(ok=True), 1),
    ({"state": "paused"}, 0), (SimpleNamespace(state="paused"), 0), (SimpleNamespace(state="blocked"), 0),
    (SimpleNamespace(state="cancelled"), 0), (SimpleNamespace(state="failed"), 0),
    (SimpleNamespace(state="waiting_batch"), 0), (SimpleNamespace(state="needs_confirmation"), 0),
    (SimpleNamespace(ok=False), 0), (SimpleNamespace(state="icons_review"), 0),
    (SimpleNamespace(state="done", files=[{"file": "a", "failed": 0, "remaining": 0}]), 1),
    (SimpleNamespace(state="done", files=[{"file": "a", "failed": 1, "remaining": 0}]), 0)])
def test_no_sound_when_result_is_not_complete(qapp, chimes, result, n):
    from app.qt import worker

    worker.start(worker.Job(lambda: result, with_progress=False))
    _drain(qapp)
    assert len(chimes) == n


def test_intermediate_job_is_silent(qapp, chimes):
    from app.qt import worker

    worker.start(worker.Job(lambda: 1, with_progress=False, chime=False))
    _drain(qapp)
    assert chimes == []


@pytest.mark.parametrize("bad, n", [(None, 1), ("b", 0)])
def test_background_erase_sounds_once_after_all_files(qapp, chimes, monkeypatch, tmp_path, bad, n):
    """파일마다가 아니라 묶음이 다 끝나면 한 번 (실패한 파일이 있으면 내지 않는다)."""
    from PySide6.QtWidgets import QWidget

    from app.qt import bg_erase

    monkeypatch.delenv("CARDTRANSLATER_NO_BG_ERASE", raising=False)
    left, at_sound = [tmp_path / x for x in "abc"], []

    def erase_project(_pdir, files, **_k):
        left.remove(files[0])
        return SimpleNamespace(state="failed" if files[0].name == bad else "done")

    monkeypatch.setattr(service, "files_needing_erase", lambda *_a, **_k: list(left))
    monkeypatch.setattr(service, "erase_project", erase_project)
    page = QWidget()
    page.project_dir, page.ov = tmp_path, {"status": "glossary_review"}
    bg = bg_erase.BackgroundEraser(page)
    bg.file_done.connect(lambda: at_sound.append(len(chimes)))
    bg.kick()
    _drain(qapp)
    assert left == [] and bg.idle and len(chimes) == n
    assert at_sound[:2] == [0, 0]  # 앞 파일이 끝났을 때는 조용하다


def test_split_work_is_silent_while_another_job_runs(qapp, chimes, monkeypatch):
    """뒤에서 지우기가 번역 중에 끝나면 번역이 끝난 것처럼 들린다: 다른 작업이 돌면 소리 없음 (방금 끝난 자신은 빼고)."""
    from app.qt import worker

    own, other = (worker.Job(lambda: 1, with_progress=False) for _ in range(2))
    monkeypatch.setattr(worker, "_running", {own, other})
    worker.chime_all_done(0.0, own)
    assert chimes == []
    monkeypatch.setattr(worker, "_running", {own})
    worker.chime_all_done(0.0, own)
    assert chimes == [1]


def test_quiet_screen_job_does_not_hold_back_sound_or_close(qapp, chimes, monkeypatch):
    """조용한 작업(홈 목록의 다음 할 일 등 화면용 읽기)이 돌고 있어도 소리는 나고, 창을 닫을 때 ‘진행 중’으로 세지 않는다."""
    from app.qt import worker

    own = worker.Job(lambda: 1, with_progress=False)
    quiet = worker.Job(lambda: 1, with_progress=False, quiet=True, chime=False)
    monkeypatch.setattr(worker, "_running", {own, quiet})
    worker.chime_all_done(0.0, own)
    assert chimes == [1]
    assert worker.running_count() == 2 and worker.running_count(quiet=False) == 1


def test_play_done_silent_in_tests():
    from app.qt import sound

    assert sound.play_done() is False


def test_settings_dialog_saves_sound(qapp, tmp_path, monkeypatch):
    from app.qt.dialogs import SettingsDialog

    snd = tmp_path / "jobs.mp3"
    snd.write_bytes(b"x")
    dlg = SettingsDialog()
    assert dlg.sound_on.isChecked() and dlg.b_listen.isEnabled()
    dlg.sound_on.setChecked(False)
    assert not dlg.sound_path.isEnabled()
    dlg.sound_on.setChecked(True)
    dlg.sound_path.setText(str(snd))
    monkeypatch.setattr(service, "save_settings", lambda *a, **k: None)  # 데이터 폴더는 건드리지 않음
    dlg.accept()
    s = settings.load()
    assert s.done_sound_on and s.done_sound == str(snd)

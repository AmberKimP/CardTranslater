"""동작 로그 보강: 시작 시점·가리기·취소·오류 창·claude 호출 기록·도움말 메뉴. 실제 claude/API 없음."""

from __future__ import annotations

import os
import subprocess
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from app import applog, extract_cc, service  # noqa: E402
from tests.test_applog import _read, logdir  # noqa: E402,F401  (고정 장치 재사용)

_REAL_RUN = extract_cc._run_subprocess  # conftest가 막기 전의 진짜 함수 (subprocess.Popen은 가짜로 바꿔 쓴다)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _keep_look(app):
    """main()이 앱 전체의 글꼴·스타일·색을 바꾸므로 다른 화면 테스트에 남지 않게 되돌리는 함수를 준다."""
    font, style, sheet, pal = app.font(), app.style().name(), app.styleSheet(), app.palette()

    def back():
        app.setStyleSheet(sheet)
        app.setStyle(style)
        app.setPalette(pal)
        app.setFont(font)
    return back


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDTRANSLATER_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("CARDTRANSLATER_LOG_DIR", str(tmp_path / "logs"))
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Ok)


def test_selftest와_테스트는_로그를_열지_않는다(qapp, tmp_path):
    """--selftest(와 일반 테스트)는 로그 파일·훅을 만들지 않는다: 실제 LOCALAPPDATA를 건드리지 않는다."""
    from app.qt import main as qmain

    applog._state.clear()
    back = _keep_look(qapp)
    try:
        assert qmain.main(["x", "--selftest", str(tmp_path / "st.json")]) in (0, 1)
    finally:
        back()
    assert not applog._state
    assert not (tmp_path / "logs").exists()


def test_일반_시작은_로그를_연다(qapp, monkeypatch):
    """일반 시작에서는 start_logging을 한 번 부르고, 실패해도 프로그램은 계속 시작한다."""
    from app.qt import main as qmain

    calls = []
    monkeypatch.setattr(service, "start_logging", lambda: calls.append(1) or (_ for _ in ()).throw(OSError("막힘")))
    monkeypatch.setattr(qmain, "MainWindow", lambda *a, **k: type("W", (), {
        "show": lambda s: None})())
    monkeypatch.setattr(QApplication, "exec", lambda self: 0)
    collecting = []  # 쓰레기 수집은 화면 스레드에서만 (작업 스레드가 창을 지우다 죽지 않게)
    monkeypatch.setattr(qmain.worker, "collect_on_gui_thread", collecting.append)
    back = _keep_look(qapp)
    try:
        assert qmain.main(["x", "--no-login"]) == 0
    finally:
        back()
    assert calls == [1] and collecting == [qapp]


def test_예외_본문_안의_키도_가리고_export도_가린다(logdir, tmp_path):
    """예외 메시지·args 형식 인자 안의 sk-ant 키가 파일과 zip 둘 다에서 가려진다."""
    lg = applog.logging.getLogger("cardtranslater.t")
    try:
        raise RuntimeError("401 key=sk-ant-oat01-LEAKLEAKLEAK")
    except RuntimeError:
        lg.error("실패 %s", "sk-ant-api03-ARGLEAKARG", exc_info=True)
    out = applog.export(tmp_path / "e.zip")
    with zipfile.ZipFile(out) as z:
        blob = b"".join(z.read(n) for n in z.namelist()).decode("utf-8")
    assert "LEAKLEAKLEAK" not in blob and "ARGLEAKARG" not in blob
    assert "LEAKLEAKLEAK" not in _read(logdir)


def test_export는_회전된_로그도_담고_로그가_없어도_된다(tmp_path):
    """로그를 연 적 없어도 export가 system.json만 담아 실패하지 않는다."""
    applog._state.clear()
    out = applog.export(tmp_path / "none.zip")
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == ["system.json"]


def test_작업_취소가_기록된다(logdir):
    """Cancelled로 끝난 작업은 '작업 취소'로 남고 실패로 남지 않는다."""
    from app.qt import worker

    def slow(progress=None, cancel=None):
        raise service.Cancelled()

    got = []
    j = worker.Job(slow)
    j.signals.cancelled.connect(lambda: got.append("c"))
    j.run()
    text = _read(logdir)
    assert "작업 취소: slow" in text and "작업 실패" not in text and got == ["c"]


def test_같은_진행_문구는_한번만_기록된다(logdir):
    """같은 진행 메시지가 반복돼도 로그에는 한 줄 (로그 폭주 방지)."""
    from app.qt import worker

    def fn(progress=None, cancel=None):
        for i in range(5):
            progress(service.ProgressEvent("erase", i, 5, "같은 문구"))

    worker.Job(fn).run()
    assert _read(logdir).count("같은 문구") == 1


def test_show_error가_기록된다(qapp, logdir):
    """오류 창을 보여 줄 때 제목·이유·자세히가 로그에 남고 키는 가려진다."""
    from app.qt.dialogs import show_error

    show_error(None, "추출 실패", "연결 안 됨", "다시 시도", detail="Traceback sk-ant-api03-DETAILKEYKEY")
    text = _read(logdir)
    assert "오류 창: 추출 실패 | 연결 안 됨 | 다시 시도" in text and "DETAILKEYKEY" not in text


def test_card_text_in_problem_items_and_overflow_stays_out_of_the_log(qapp, logdir):
    """용어집·엑셀의 막힌 항목과 한글 넣기에서 넘친 글은 화면에만 보이고 로그에는 개수만 남는다."""
    from app import runlog
    from app.qt.dialogs import show_problem

    box = show_problem(None, "용어집을 확정하지 못했습니다", items=["'비밀원문'의 번역이 여러 개입니다: '비밀번역'", "빈 번역: 비밀둘"])
    assert "비밀원문" in box.text() and "비밀둘" in box.detailedText()
    show_problem(None, "추출 실패", "영역 지정이 필요합니다")
    runlog.log_compose("f", [{"page": 1, "regions": {"본문": {
        "status": ["넘침"], "errors": ["글꼴에 없는 글자: 비밀"], "overflow_text": "비밀번역문"}}}], 1.0, 1)
    text = _read(logdir)
    assert "비밀" not in text and "항목 2건" in text and "영역 지정이 필요합니다" in text
    assert "글꼴에 없는 글자 2개; 빠진 글자 5자" in text


def _fake_run(monkeypatch, rc=0, out="ok", err="", raise_=None):
    seen = {}

    class FakePopen:
        returncode = rc

        def __init__(self, args, stdin=None, **kw):
            if raise_:
                raise raise_
            seen["input"] = stdin.read().decode("utf-8") if stdin else None

        def communicate(self, timeout=None):
            return out, err

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    return seen


def test_claude_호출_성공이_기록되고_결과는_그대로(logdir, tmp_path, monkeypatch):
    """긴 지시문은 줄여 기록하고, 반환값(코드·stdout·stderr)은 바뀌지 않는다."""
    seen = _fake_run(monkeypatch, out="결과")
    r = _REAL_RUN(["claude", "-p", "x" * 500], tmp_path, 5, "입력")
    assert r == (0, "결과", "") and seen["input"] == "입력"
    text = _read(logdir)
    assert "claude 실행: claude -p " in text and "(+340자)" in text and "x" * 200 not in text
    assert "claude 끝: 코드 0" in text and "stdout 끝" not in text


def test_claude_호출_실패는_종류와_상태_번호와_글자_수만_기록된다(logdir, tmp_path, monkeypatch):
    import json

    out = json.dumps({"is_error": True, "subtype": "error_during_execution", "api_error_status": 429,
                      "result": "비밀원문 usage limit"}, ensure_ascii=False)
    _fake_run(monkeypatch, rc=1, out=out, err="비밀오류")
    assert _REAL_RUN(["claude"], tmp_path, 5)[0] == 1
    _fake_run(monkeypatch, rc=3, out="비밀답", err="")  # JSON이 아닌 출력
    assert _REAL_RUN(["claude"], tmp_path, 5)[0] == 3
    text = _read(logdir)
    assert "비밀" not in text
    assert "코드 1" in text and f"출력 {len(out)}자" in text
    assert "원인 사용 한도·과부하, 종류 error_during_execution, 상태 429, 오류 출력 4자" in text
    assert "코드 3" in text and "원인 알 수 없음, 종류 없음, 상태 없음, 오류 출력 0자" in text


def test_모델의_답이_낀_오류_문구는_로그에_길이만_남는다(qapp, logdir):
    """화면에는 그대로, 로그에는 길이만: 오류 줄·스택·오류 창(첫 줄만 보일 때도)·작업 결과. 상태 번호는 남는다."""
    import json
    import logging
    from types import SimpleNamespace

    from app.extract_cc import CardError, parse_cc_output
    from app.qt import worker
    from app.qt.dialogs import show_failure, show_problem

    said = "비밀원문 첫째 줄 " * 19 +"\n비밀원문 둘째 줄입니다\n" + "\n".join(f"비밀 {i}번째 줄입니다" for i in range(5))
    out = json.dumps({"is_error": True, "api_error_status": 400, "result": said}, ensure_ascii=False)
    with pytest.raises(CardError) as got:
        parse_cc_output(1, out, "", "m")
    msg = str(got.value)
    assert "비밀원문" in msg
    try:
        raise got.value
    except CardError:
        logging.getLogger("cardtranslater.extract").warning("3쪽 실패: %s", msg, exc_info=True)
    assert "비밀원문" in show_problem(None, "추출 실패", msg).text()
    show_failure(None, "추출 실패", msg)
    worker.Job(lambda: {"state": "blocked", "reason": "가" * 200 + msg}, with_progress=False).run()
    text = _read(logdir)
    assert "비밀" not in text and "바깥 글" in text and "3쪽 실패: Claude Code 오류" in text


def test_실패가_많아도_먼저_난_글까지_가리고_우리_글은_두는다(logdir):
    """실패한 쪽은 끝에 몰아서 적는다: 앞쪽 글이 밀려나 새지 않는다. ‘번역’ 같은 짧은 글은 우리 글과 구별할 수 없어 둔다."""
    import logging

    from app import eventlog

    said = [eventlog.outside_text("\n".join(f"비밀 {p}쪽 {i}줄" for i in range(8))) for p in range(60)]
    eventlog.outside_text("번역")
    lg = logging.getLogger("cardtranslater.extract")
    for s in said:
        lg.warning("읽지 못함: %s", s)
        lg.warning("첫 줄: %s", s.splitlines()[0])
    lg.warning("번역 일시 정지: 3칸")
    text = _read(logdir)
    assert "비밀" not in text and text.count("읽지 못함: (바깥 글") == 60 and "번역 일시 정지: 3칸" in text


def test_claude_호출이_예외로_끝나도_기록하고_다시_던진다(logdir, tmp_path, monkeypatch):
    _fake_run(monkeypatch, raise_=subprocess.TimeoutExpired("claude", 5))
    with pytest.raises(subprocess.TimeoutExpired):
        _REAL_RUN(["claude"], tmp_path, 5)
    assert "claude 실행 실패" in _read(logdir) and "TimeoutExpired" in _read(logdir)


def test_도움말_메뉴와_로그_저장(qapp, tmp_path, monkeypatch, logdir):
    """도움말 메뉴에 두 동작이 있고, 저장 창을 고르면 zip이 만들어진다. 취소하면 아무것도 안 만든다."""
    from app.qt.main import MainWindow

    monkeypatch.setattr("app.service.find_claude", lambda: None)
    win = MainWindow(root=tmp_path)
    menus = {a.text(): a.menu() for a in win.menuBar().actions()}
    assert "도움말" in menus
    assert [a.text() for a in menus["도움말"].actions()] == ["로그 묶어서 저장… (문제 보고용)", "로그 폴더 열기", "", "릴리스 노트 (새 기능)…", "릴리스 노트 (전체: 개발 사항·고친 점 포함)…", "라이선스…"]

    dest = tmp_path / "out" / "r.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    win.save_logs()
    assert not dest.exists()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(dest), "")))
    win.save_logs()
    assert zipfile.is_zipfile(dest)


def test_로그_저장_실패는_오류_창으로(qapp, tmp_path, monkeypatch, logdir):
    """저장 위치에 쓸 수 없으면(OSError) 앱이 죽지 않고 오류 창을 보여 준다."""
    from app.qt import main as qmain

    shown = []
    monkeypatch.setattr(qmain, "show_error", lambda *a, **k: shown.append(a[1]))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path), "")))  # 폴더에 쓰기
    win = qmain.MainWindow(root=tmp_path)
    win.save_logs()
    assert shown == ["로그를 저장하지 못했습니다"]


def test_로그_폴더_열기(qapp, tmp_path, monkeypatch, logdir):
    """폴더가 없어도 만들고 QDesktopServices로 연다 (실제로 탐색기는 열지 않는다)."""
    from PySide6.QtGui import QDesktopServices

    from app.qt.main import MainWindow

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda u: opened.append(u.toLocalFile()) or True))
    MainWindow(root=tmp_path).open_log_folder()
    assert opened and Path(opened[0]) == logdir.parent

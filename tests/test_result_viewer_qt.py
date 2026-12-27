"""결과 보기 화면: 글자 위치 옮기기·미리보기, 문단 나눔 표시와 저장.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_batch_1210.py: 1.21.0: 2B 카드 보기 (확정 아이콘 다시 열기·두 줄 높이 상자·원본 그대로·닫지 않기·이름 이어받기), 3A 가로 스크롤, 디버그 모드 버튼 크기.
- test_flow_124.py: 1.24 B: ② 원문 확인 → ② 원문 확인 흐름. B1 ②는 늘 아이콘 정의 표, B2 확정 뒤 묻지 않음 (test_qt), B3 ② 뒤 지웠던 파일 다시 지우기, B4 문단 나눔 [====], B5 두 번 읽어 같으면 ‘아이콘 고침’ 알림만, B6 문장 부호(、/，·。/．) 충돌 자동 선택.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import service  # noqa: E402



@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _drain(qapp):
    """작업 스레드에서 그리는 미리 보기가 끝나고 결과 신호가 화면 스레드에 처리될 때까지."""
    from PySide6.QtCore import QThreadPool

    for _ in range(5):
        QThreadPool.globalInstance().waitForDone(5000)
        qapp.processEvents()


# ---------------------------------------------------------------- 9A: 글자 위치 옮기기
def test_result_viewer_moves_text_offset(qapp, tmp_path, monkeypatch):
    from app.qt import bg_erase
    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.regions.setCurrentRow(1)  # 첫 영역
    page, region = v._edit["page"], v._edit["region"]
    assert (v.off_x.value(), v.off_y.value()) == (0.0, 0.0) and not v.redo_btn.isEnabled()
    v.nudge_text(1, 0)
    v.nudge_text(0, -1)
    assert v._offset() == (1.0, -1.0) and v.redo_btn.isEnabled()
    ran = []
    monkeypatch.setattr(bg_erase, "run_exclusive", lambda *a, **k: ran.append(a[1]))
    v.save_edit()
    assert tuple(service.card_text_offset(fd, page, region)) == (1.0, -1.0) and ran
    v.close()


# ---------------------------------------------------------------- 1.22.0: 원본 그대로 칸의 원문 확인 문구, 결과 보기 위치
def test_result_viewer_nudge_buttons_show_arrows_and_preview_live(qapp, tmp_path, monkeypatch):
    """위치 화살표 버튼은 글자가 보일 만큼 넓고(테마 여백 없이), 누르면 저장 전에도 옮긴 자리로 미리 보기를 다시 그린다."""
    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.show()
    v.regions.setCurrentRow(1)
    qapp.processEvents()
    for b in v.nudge_btns:  # 버튼 안 글자 칸(테마 여백을 뺀 곳)에 화살표가 들어간다
        assert b.width() >= 30 and b.sizeHint().width() <= b.width() + 2
    seen = []
    real = service.card_preview
    monkeypatch.setattr(service, "card_preview", lambda *a, **k: (seen.append(k.get("offset")), real(*a, **k))[1])
    v.nudge_text(1, 0)
    v._offset_timer.timeout.emit()  # (기다리지 않고 바로)
    _drain(qapp)
    assert seen and seen[-1] == (1.0, 0.0)
    png = real(fd, v._edit["page"], v._edit["region"], None, None, offset=(5.0, 0.0))
    assert png  # 옮긴 자리로도 그려진다
    v.close()


def test_result_viewer_preview_and_reset_keep_picture_size(qapp, tmp_path):
    """‘미리 보기’(9A-13)와, 위치를 옮긴 뒤 ‘원래대로’(9A-12)를 눌러도 그림의 크기·비율이 저장된 비교 그림과 같다."""
    from app.qt import ui_codes
    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.resize(1400, 900)
    v.show()
    v.regions.setCurrentRow(1)
    qapp.processEvents()
    saved_raw, saved = v._raw_pm.size(), v.image.pixmap().size()

    def same_size():
        assert v._img_path is None  # 저장된 그림이 아니라 미리 보기
        assert (v._raw_pm.size(), v.image.pixmap().size()) == (saved_raw, saved)

    assert ui_codes.button_code(v.preview_btn) == "9A-13"
    v.preview_btn.click()
    _drain(qapp)
    same_size()
    v.nudge_text(1, 0)
    v._offset_timer.timeout.emit()  # 글을 옮겨도 칸 안이면 담는 자리는 그대로
    _drain(qapp)
    same_size()
    reset = next(b for b in v.findChildren(type(v.preview_btn)) if ui_codes.button_code(b) == "9A-12")
    reset.click()
    assert v._offset() == (0.0, 0.0) and v._offset_timer.isActive()
    v._offset_timer.timeout.emit()
    _drain(qapp)
    same_size()
    v.close()


def test_result_viewer_reset_redraws_preview_only_when_previewing(qapp, tmp_path, monkeypatch):
    """미리 보기를 보다가 위치는 그대로 두고 ‘원래대로’를 누르면 그림도 되돌린 글로 다시 그린다 (입력칸만 돌아가고 그림은
    앞서 본 미리 보기로 남았다). 저장된 그림을 보는 중이면 그 그림을 그대로 둔다."""
    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.regions.setCurrentRow(1)
    drawn = []
    real = service.card_preview
    monkeypatch.setattr(service, "card_preview", lambda *a, **k: (drawn.append(a[3]), real(*a, **k))[1])
    base = v.edit_text.toPlainText()
    v.edit_text.setPlainText("바꾼 글")
    v.reset_btn.click()
    assert drawn == [] and v._img_path is not None
    v.edit_text.setPlainText("바꾼 글")
    v.preview_btn.click()
    _drain(qapp)
    v.reset_btn.click()
    _drain(qapp)
    assert v.edit_text.toPlainText() == base and drawn == ["바꾼 글", base]
    v.close()


def test_result_viewer_live_preview_failure_does_not_pop_dialog(qapp, tmp_path, monkeypatch):
    """위치를 옮길 때 저절로 하는 미리 보기는 못 만들어도 알림 창을 띄우지 않고 아래 글로만 알린다
    (미리 보기 단추로 부른 것은 예전처럼 창으로)."""
    from app.qt import results
    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.regions.setCurrentRow(1)
    popped = []
    monkeypatch.setattr(results, "show_error", lambda *a, **k: popped.append(a[1]))
    monkeypatch.setattr(results, "show_problem", lambda *a, **k: popped.append(a[1]))
    monkeypatch.setattr(service, "card_preview", lambda *a, **k: None)
    v.nudge_text(1, 0)
    v._offset_timer.timeout.emit()
    _drain(qapp)
    assert not popped and "미리 보기를 만들지 못했습니다" in v.edit_note.text()

    def boom(*a, **k):
        raise RuntimeError("깨짐")

    monkeypatch.setattr(service, "card_preview", boom)
    v._offset_timer.timeout.emit()
    _drain(qapp)
    assert not popped and "깨짐" in v.edit_note.text()
    v.preview_btn.click()  # 사람이 누른 미리 보기는 창으로 알린다
    _drain(qapp)
    assert popped == ["미리 보기를 만들지 못했습니다"]
    v.close()


def _gated_preview(monkeypatch, png):
    """card_preview 대신: 부를 때마다 (글, 겹침 수)를 적고 gate가 열릴 때까지 기다린다."""
    import threading

    gate, calls, running, overlap = threading.Event(), [], [0], [0]

    def fake(fd, page, region, text, *a, **k):
        running[0] += 1
        overlap[0] = max(overlap[0], running[0])
        calls.append(text)
        gate.wait(5)
        running[0] -= 1
        return png

    monkeypatch.setattr(service, "card_preview", fake)
    return gate, calls, overlap


def _viewer_for_preview(qapp, tmp_path):
    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.regions.setCurrentRow(1)
    return v, fd


def test_result_viewer_preview_is_single_flight_with_latest_follow_up(qapp, tmp_path, monkeypatch):
    """그리는 중에 온 요청은 겹쳐 돌리지 않고, 끝난 뒤 최신 입력으로 딱 한 번 더 그린다. 닫으면 다시 시작하지 않는다."""
    from PySide6.QtTest import QTest

    v, fd = _viewer_for_preview(qapp, tmp_path)
    real = service.card_preview
    png = real(fd, v._edit["page"], v._edit["region"], None, None)
    gate, calls, overlap = _gated_preview(monkeypatch, png)
    v.edit_text.setPlainText("첫째")
    v.preview_edit(silent=True)
    for t in ("둘째", "셋째", "넷째"):
        v.edit_text.setPlainText(t)
        v.preview_edit(silent=True)
    for _ in range(200):  # 작업 스레드가 첫 요청을 집을 때까지
        if calls:
            break
        QTest.qWait(10)
    assert v._pv_busy and v._pv_pending == (True, v._edit) and calls == ["첫째"]
    gate.set()
    _drain(qapp)
    assert calls == ["첫째", "넷째"] and overlap[0] == 1 and not v._pv_busy and v._pv_pending is None
    assert v._img_path is None  # 마지막 결과가 보임

    gate.clear()
    v.edit_text.setPlainText("다섯째")
    v.preview_edit(silent=True)
    v.preview_edit(silent=True)
    monkeypatch.setattr(v, "_dirty", lambda: False)  # (저장 여부를 묻지 않고 닫기)
    v.done(0)  # 닫으면 기다리던 요청은 없어진다
    assert v._pv_pending is None
    gate.set()
    _drain(qapp)
    assert calls == ["첫째", "넷째", "다섯째"]


def test_result_viewer_reset_during_preview_redraws_with_reset_text(qapp, tmp_path, monkeypatch):
    v, fd = _viewer_for_preview(qapp, tmp_path)
    png = service.card_preview(fd, v._edit["page"], v._edit["region"], None, None)
    gate, calls, _ = _gated_preview(monkeypatch, png)
    base = v.edit_text.toPlainText()
    v.edit_text.setPlainText("바꾼 글")
    v.preview_edit(silent=True)  # 그리는 중 (아직 저장된 그림이 보임)
    assert v._img_path is not None and v._pv_busy
    gen = v._pv_gen
    v.reset_btn.click()
    assert v._pv_gen > gen and v._pv_pending == (True, v._edit)  # 옛 결과는 버리고 되돌린 글로 다시
    gate.set()
    _drain(qapp)
    assert calls == ["바꾼 글", base] and v._img_path is None
    v.close()


def test_result_viewer_pending_preview_is_dropped_when_the_cell_changes(qapp, tmp_path, monkeypatch):
    """그리는 사이 쌓인 요청은 그 칸의 것: 다른 칸으로 옮기면 그 칸에 묻지 않은 미리 보기를 그리지 않는다."""
    from PySide6.QtTest import QTest

    v, fd = _viewer_for_preview(qapp, tmp_path)
    png = service.card_preview(fd, v._edit["page"], v._edit["region"], None, None)
    gate, calls, _ = _gated_preview(monkeypatch, png)
    v.edit_text.setPlainText("첫째")
    v.preview_edit(silent=True)
    v.edit_text.setPlainText("둘째")
    v.preview_edit()  # 단추로 한 요청이 쌓임
    for _ in range(200):
        if calls:
            break
        QTest.qWait(10)
    first = v._edit
    monkeypatch.setattr(v, "_dirty", lambda: False)  # (저장 여부를 묻지 않고 옮기기)
    v.regions.setCurrentRow(0)
    assert v._edit is not first and v._pv_pending is not None
    gate.set()
    _drain(qapp)
    assert calls == ["첫째"] and v._pv_pending is None and not v._pv_busy
    v.close()


def test_quiet_job_skips_event_log_and_stack(qapp, monkeypatch, caplog):
    import logging

    from PySide6.QtCore import QThreadPool

    from app.qt import worker

    opened = []
    monkeypatch.setattr(worker.eventlog, "job", lambda *a, **k: opened.append(a) or (_ for _ in ()).throw(AssertionError))
    got = []
    ok = worker.Job(lambda t: t + "!", "비밀글", with_progress=False, chime=False, quiet=True)
    ok.signals.done.connect(got.append)
    bad = worker.Job(lambda t: 1 / 0, "비밀글", with_progress=False, chime=False, quiet=True)
    bad.signals.failed.connect(got.append)
    with caplog.at_level(logging.DEBUG, logger="cardtranslater.job"):
        worker.start(ok)
        worker.start(bad)
        for _ in range(5):
            QThreadPool.globalInstance().waitForDone(5000)
            qapp.processEvents()
    assert not opened and "비밀글!" in got and any("division" in str(g) for g in got)
    assert all(r.levelno <= logging.DEBUG and not r.exc_info and "비밀글" not in r.getMessage() for r in caplog.records
               if r.name == "cardtranslater.job")


def test_result_viewer_preview_renders_off_the_ui_thread_and_drops_stale(qapp, tmp_path, monkeypatch):
    """미리 보기는 작업 스레드에서 그리고(화면이 멈추지 않음), 새 요청·칸 바꿈·창 닫기 뒤에 온 옛 결과는 버린다."""
    import threading

    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.regions.setCurrentRow(1)
    ui, seen = threading.get_ident(), []
    real = service.card_preview
    monkeypatch.setattr(service, "card_preview", lambda *a, **k: (seen.append(threading.get_ident()), real(*a, **k))[1])
    v.preview_btn.click()
    assert "그리는 중" in v.edit_note.text() and v._img_path is not None  # 아직 저장된 그림
    _drain(qapp)
    assert seen and seen[0] != ui and v._img_path is None and "저장 전 미리 보기" in v.edit_note.text()

    e, gen = v._edit, v._pv_gen
    v.preview_edit(silent=True)
    assert v._pv_gen == gen + 1
    v._preview_done(gen, e, True, None, "옛 오류")  # 옛 번호
    assert "옛 오류" not in v.edit_note.text()
    v._preview_done(v._pv_gen, {}, True, None, "다른 칸")  # 다른 칸
    assert "다른 칸" not in v.edit_note.text()
    _drain(qapp)
    before = v._pv_gen
    v.done(0)
    assert v._pv_gen == before + 1
    v._preview_done(before, e, True, b"", None)  # 닫은 뒤에 온 옛 결과: 버리고, 죽지 않는다
    assert "그려 볼 수 없습니다" not in v.edit_note.text()


def _r9a_project(tmp_path, monkeypatch):
    from tests.test_fonts_sentences import _project_with_mode

    info, fd = _project_with_mode(tmp_path, "sentence")
    cards = {1: {"이름": {"ko": "첫째 줄이다.\n둘째 줄이다.\n셋째 줄."}}, 2: {"이름": {"ko": "하나뿐"}}}
    assert service._translate_erase._compose_with_cards(fd, cards, None, None).state == "done"
    monkeypatch.setattr(service._review, "_translation_cards", lambda _fd: cards)
    return info, fd, cards


def test_result_viewer_shows_markers_follows_and_saves_breaks(qapp, tmp_path, monkeypatch):
    from app import card_edits
    from app.qt import results
    from app.qt.results import ResultViewer

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    v = ResultViewer([("이미지", fd / "translated")])
    v.pages.setCurrentRow(0)
    v.regions.setCurrentRow(1)
    ko = cards[1]["이름"]["ko"]
    assert v.edit_text.toPlainText() == ko and len(v._para_combos) == 1  # 기본: 문장 끝으로는 안 나눔
    v.edit_text.setPlainText("첫째 줄이다.\n[====]\n둘째 줄이다.\n[====]\n셋째 줄.")
    v._rebuild_paragraphs()  # (화면은 잠시 뒤 타이머로)
    assert len(v._para_combos) == 3 and v.redo_btn.isEnabled()  # 문단 목록이 [====]를 따른다
    jobs = []
    monkeypatch.setattr(results.bg_erase, "run_exclusive", lambda *a, **k: jobs.append(a))
    v.save_edit()
    e = card_edits.load(fd)[1]["이름"]
    assert e["ko"] == ko and e["paragraph_breaks"] == [1, 2] and "[====]" not in e["ko"]  # 기호는 번역에 없다
    info1 = service.card_edit_info(fd, 1, "이름")
    assert info1["ko"] == ko and info1["ko_paragraph_breaks"] == [1, 2]
    assert service.mark_paragraphs(info1["ko"], info1["ko_paragraph_breaks"]).count("[====]") == 2
    v.close()


# ---------------------------------------------------------------- P1-3: 9A 저장하고 다시 넣고 다음 문제 쪽으로
def _problem_pages(monkeypatch, bad=(1, 2)):
    real = service.result_pages
    monkeypatch.setattr(service, "result_pages",
                        lambda d: [dict(p, status=["넘침"] if p["page"] in bad else []) for p in real(d)])


def _dirty_edit(v):
    v.pages.setCurrentRow(0)
    v.regions.setCurrentRow(1)
    v.edit_text.setPlainText(v.edit_text.toPlainText() + " 고침")
    assert v.redo_btn.isEnabled()


def test_next_bad_button_sits_under_redo_button_and_goes_to_problem_page(qapp, tmp_path, monkeypatch):
    from app.qt.results import ResultViewer

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    _problem_pages(monkeypatch)
    v = ResultViewer([("이미지", fd / "translated")])
    v.resize(1500, 900)
    v.show()
    qapp.processEvents()
    b, r = v.next_bad_btn, v.redo_btn
    assert b.text() == "문제 쪽 ▶▶"
    assert b.mapTo(v, b.rect().topLeft()).y() >= r.mapTo(v, r.rect().bottomLeft()).y()  # 바로 아래
    assert v.nav.buttons["next_bad"].text() == "문제 쪽 ▶▶"  # 왼쪽 이동 단추는 그대로
    v.pages.setCurrentRow(0)
    b.click()
    assert v.pages.currentRow() == 1
    b.click()  # 더 뒤에 문제 쪽이 없으면 머문다 (알림)
    assert v.pages.currentRow() == 1
    v.close()


def test_ctrl_enter_saves_recomposes_then_moves_to_next_problem_page_but_button_stays(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from app.qt import results
    from app.qt.results import ResultViewer

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    _problem_pages(monkeypatch)
    v = ResultViewer([("이미지", fd / "translated")])
    v.show()
    v.activateWindow()
    qapp.processEvents()
    jobs = []
    monkeypatch.setattr(results.bg_erase, "run_exclusive", lambda *a, **k: jobs.append(a))
    # 단추: 저장하고 다시 넣은 뒤에도 그 쪽에 머문다
    _dirty_edit(v)
    v.redo_btn.click()
    assert len(jobs) == 1
    jobs[0][3](SimpleNamespace(state="done", error="", blocking=[]))  # 다시 넣기가 끝난 것을 흉내
    assert v.pages.currentRow() == 0
    # Ctrl+Enter: 끝나면 다음 문제 쪽
    _dirty_edit(v)
    QTest.keyClick(v, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert len(jobs) == 2
    assert v.pages.currentRow() == 0  # 끝나기 전에는 그대로
    jobs[1][3](SimpleNamespace(state="done", error="", blocking=[]))
    assert v.pages.currentRow() == 1
    # 다시 넣기가 실패하면 옮기지 않는다
    v.pages.setCurrentRow(0)
    _dirty_edit(v)
    v.save_edit(advance=True)
    monkeypatch.setattr(results, "show_problem", lambda *a, **k: None)
    jobs[2][3](SimpleNamespace(state="failed", error="x", blocking=[]))
    assert v.pages.currentRow() == 0
    v.close()


# ---------------------------------------------------------------- 오른쪽 고치기 칸이 칸 폭을 넘지 않음
@pytest.fixture
def app_theme(qapp):
    """앱이 실제로 쓰는 테마 (끝나면 되돌린다). 글꼴·여백이 달라 테마 없이 잰 폭은 앱과 다르다."""
    from app.qt import theme
    from tests.test_applog_more import _keep_look

    back = _keep_look(qapp)
    theme.apply(qapp)
    yield
    back()


def test_paragraph_font_rows_fit_right_panel(qapp, app_theme, tmp_path, monkeypatch):
    """‘문단마다’ 영역의 문단 글꼴 줄(문단 이름 28자 + 글꼴 칸)이 오른쪽 칸보다 넓어 번역 칸 오른쪽이 화면 밖으로 밀렸다.
    가로 스크롤이 없는 칸이므로 안의 최소 폭이 칸 폭 안이어야 한다. 테마 없이 재면 통과하는데 앱에서는 13px이 잘렸다
    (앞 테스트가 테마를 켜 둔 순서에서만 실패했다)."""
    from app.qt.results import ResultViewer

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    v = ResultViewer([("이미지", fd / "translated")])
    v.show()
    v.pages.setCurrentRow(0)
    v.regions.setCurrentRow(1)
    v.edit_text.setPlainText("아주 긴 첫째 문단입니다 이것은 스물여덟 글자를 넘는 아주 아주 긴 문단입니다.\n[====]\n둘째 줄이다.")
    v._rebuild_paragraphs()
    qapp.processEvents()
    viewport = v.erase_box.parentWidget()
    assert v.para_box.isVisible() and len(v._para_combos) == 2
    bar = v.erase_box.parentWidget().parentWidget().verticalScrollBar()  # 창이 낮으면 세로 막대가 폭을 먹는다
    room = viewport.width() - (0 if bar.isVisible() else bar.sizeHint().width())
    assert v.erase_box.minimumSizeHint().width() <= room
    right = v.edit_text.mapTo(viewport, v.edit_text.rect().topRight()).x()
    assert right <= viewport.width()
    v.edit_text.setPlainText(v._edit["box0"])  # 닫을 때 저장을 묻지 않게
    v.close()


# ---------------------------------------------------------------- 9A: 비교 그림 좌우 ↔ 위아래
def test_stack_compare_splits_side_by_side_at_separator(qapp):
    import tempfile
    from pathlib import Path

    import numpy as np
    from PySide6.QtGui import QPixmap

    from app import report
    from app.qt.results import stack_compare

    left = np.full((40, 60, 3), 200, np.uint8)
    right = np.full((30, 60, 3), 100, np.uint8)  # 짧은 쪽 아래는 분홍으로 채워진다
    path = report.save(report.side_by_side(left, right), Path(tempfile.mkdtemp()) / "c.png")
    pm = QPixmap(str(path))
    out = stack_compare(pm)
    bar = 18  # 이름 띠
    assert (out.width(), out.height()) == (60, (40 + bar) + report.SEP + (30 + bar))
    img = out.toImage()
    assert img.pixelColor(5, bar + 5).red() == 200 and img.pixelColor(5, 40 + bar + report.SEP + bar + 5).red() == 100
    plain = QPixmap(20, 10)
    plain.fill()
    assert stack_compare(plain).size() == plain.size()  # 비교 그림이 아니면 그대로


def test_result_viewer_compare_layout_defaults_and_toggle(qapp, tmp_path):
    from app.qt import ui_codes
    from app.qt.results import ResultViewer
    from tests.test_qt import _translated_project

    info, fd = _translated_project(tmp_path)
    service.erase_project(info.dir)
    service.compose_project(info.dir)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.resize(1400, 900)
    v.show()
    wide = v.image.pixmap()
    assert v.layout_btn.text() == "위아래로 보기" and wide.width() > wide.height()  # 카드 전체: 좌우
    v.layout_btn.click()
    tall = v.image.pixmap()
    assert v.layout_btn.text() == "좌우로 보기" and tall.height() > tall.width()
    v.regions.setCurrentRow(1)  # 영역: 기본 위아래
    assert v.layout_btn.text() == "좌우로 보기"
    v.layout_btn.click()
    assert v.layout_btn.text() == "위아래로 보기"
    v.regions.setCurrentRow(0)  # 카드 전체는 바꾼 대로(위아래) 기억
    assert v.layout_btn.text() == "좌우로 보기"
    assert ui_codes.button_code(v.layout_btn) == "9A-22"  # 다른 버튼 코드를 밀지 않는다
    v._edit = None
    v.close()


def test_region_layout_follows_its_shape_until_the_user_picks(qapp, tmp_path, monkeypatch):
    """세로로 긴 영역은 좌우로, 가로로 긴 영역은 위아래로 보인다. 단추로 바꾸면 다음 영역도 고른 대로."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QPixmap

    from app import report
    from app.qt.results import ResultViewer, stack_fits

    def pair(w, h):
        import numpy as np

        side = np.full((h, w, 3), 200, np.uint8)
        path = report.save(report.side_by_side(side, side), tmp_path / f"{w}x{h}.png")
        return QPixmap(str(path))

    _info, fd, _cards = _r9a_project(tmp_path, monkeypatch)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.resize(1400, 900)
    v.show()
    v.regions.setCurrentRow(1)
    v._set_pixmap(pair(400, 640))
    assert v.layout_btn.text() == "위아래로 보기" and v.image.pixmap().width() > v.image.pixmap().height()
    v._set_pixmap(pair(900, 120))
    assert v.layout_btn.text() == "좌우로 보기"
    v._set_pixmap(pair(400, 640))
    v.layout_btn.click()  # 사람이 위아래로 고름: 다음 영역도 그대로
    assert v.layout_btn.text() == "좌우로 보기"
    v._set_pixmap(pair(400, 700))
    assert v.layout_btn.text() == "좌우로 보기"
    v._refit()  # 창 크기를 바꿔도 저장 전 미리 보기가 사라지지 않는다
    assert not v.image.pixmap().isNull() and v.layout_btn.isEnabled()
    v.regions.setCurrentRow(0)  # 영역에서 고른 배치는 카드 전체에 옮지 않는다
    assert v.layout_btn.text() == "위아래로 보기"
    v._edit = None
    v.close()
    sep = report.SEP
    assert not stack_fits(QSize(2 * 400 + sep, 640), QSize(0, 0))  # 창이 뜨기 전에도 세로로 길면 좌우
    assert not stack_fits(QSize(2 * 400 + sep, 640), QSize(300, 2000))
    assert stack_fits(QSize(2 * 900 + sep, 120), QSize(900, 700))


def test_other_card_goes_back_to_side_by_side_after_viewing_a_region(qapp, tmp_path, monkeypatch):
    """영역(위아래)을 보다가 다른 카드를 고르면 ‘카드 전체’가 좌우로 보인다."""
    from app.qt.results import ResultViewer

    _info, fd, _cards = _r9a_project(tmp_path, monkeypatch)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.resize(1400, 900)
    v.show()
    v.regions.setCurrentRow(1)
    assert v.layout_btn.text() == "좌우로 보기"
    v.pages.setCurrentRow(1)
    pm = v.image.pixmap()
    assert v.regions.currentRow() == 0 and v.layout_btn.text() == "위아래로 보기" and pm.width() > pm.height()
    v._edit = None
    v.close()


def test_selected_region_shows_its_own_problem(qapp, tmp_path, monkeypatch):
    """문제가 있는 영역을 고르면 오른쪽 칸에도 그 문제가 보이고, 문제가 없는 카드로 옮기면 사라진다."""
    from app.qt.results import ResultViewer

    _info, fd, _cards = _r9a_project(tmp_path, monkeypatch)
    real = service.result_pages

    def pages(d):
        out = real(d)
        for p in out:
            for r in p["regions"]:
                r.update(status=["넘침"] if p["page"] == 1 else [], overflow="빠진<글>" if p["page"] == 1 else "", errors=[])
        return out

    monkeypatch.setattr(service, "result_pages", pages)
    v = ResultViewer([("카드/cards", fd / "translated")])
    v.show()
    assert v.region_note.isHidden()  # 카드 전체: 쪽의 문제 목록이 대신 보인다
    v.regions.setCurrentRow(1)
    assert v.region_note.isVisible() and "이 영역의 문제" in v.region_note.text()
    assert "넘침" in v.region_note.text() and "빠진&lt;글&gt;" in v.region_note.text()
    v.pages.setCurrentRow(1)
    v.regions.setCurrentRow(1)
    assert v.region_note.isHidden()
    v._edit = None
    v.close()


def test_edit_left_behind_by_a_changed_source_can_be_put_back(qapp, tmp_path, monkeypatch):
    """고친 뒤 원문·번역이 바뀐 칸: 저절로 쓰지 않고, 알린 뒤 단추로 다시 넣게 한다."""
    from app import card_edits
    from app.qt import results

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    card_edits.set_text(fd, 1, "이름", "내가 고친 줄.\n둘째.", "바뀌기 전 번역", [1])
    out, notes = card_edits.apply(fd, cards)
    assert out[1]["이름"]["ko"] == cards[1]["이름"]["ko"] and "다시 넣을 수 있음" in notes[0]
    v = results.ResultViewer([("이미지", fd / "translated")])
    v.pages.setCurrentRow(0)
    v.regions.setCurrentRow(1)
    assert not v.lost_box.isHidden() and not v.redo_btn.isEnabled()
    v.edit_text.setPlainText("치던 글")
    v.lost_btn.click()
    v.edit_text.undo()
    assert v.edit_text.toPlainText() == "치던 글"  # 되돌릴 수 있다
    v.lost_btn.click()
    assert v.edit_text.toPlainText() == "내가 고친 줄.\n[====]\n둘째." and v.redo_btn.isEnabled()
    monkeypatch.setattr(results.bg_erase, "run_exclusive", lambda *a, **k: None)
    v.save_edit()
    e = card_edits.edit_for(card_edits.load(fd), 1, "이름", cards[1]["이름"]["ko"])
    assert (e["ko"], e["paragraph_breaks"]) == ("내가 고친 줄.\n둘째.", [1])
    assert service.card_edit_info(fd, 1, "이름")["unused_edit"] == ""
    v.close()


def test_mark_hint_tells_when_paragraph_marks_count(qapp, tmp_path, monkeypatch):
    from app.qt import results

    info, fd, cards = _r9a_project(tmp_path, monkeypatch)
    cards[1]["이름"]["ko"] = "한마디 한다. ——철수"
    v = results.ResultViewer([("이미지", fd / "translated")])
    v.pages.setCurrentRow(0)
    v.regions.setCurrentRow(1)
    assert "따로 문단" in v.mark_hint.text() and "[====]" not in v.edit_text.toPlainText()
    v.edit_text.setPlainText("한마디 한다.\n[====]\n——철수")
    assert v.mark_hint.text().startswith("[====]: 문단 나눔") and "따로 문단" not in v.mark_hint.text()
    v._edit["info"]["paragraph_mode"] = False  # 문단마다 다른 글꼴이 아닌 영역: 그 줄은 번역에 들어가지 않는다
    v._mark_dirty()
    assert "그 줄은 빠집니다" in v.mark_hint.text() and v._box() == ("한마디 한다.\n——철수", None)
    v.edit_text.setPlainText("한마디 한다. ——철수")
    assert v.mark_hint.isHidden()
    v.close()

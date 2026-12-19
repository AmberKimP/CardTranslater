"""큰 아이콘 줄이 원문에서 빠지던 문제와 카드 보기 ‘아이콘 추가’ 뒤 흐름 (이름·정밀 읽기·안내 글). 실제 Claude 호출 없음."""

from __future__ import annotations

import json
import os

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from app import icons, service
from app.extract import keep_icon_lines
from app.icons_place import own_line_gap
from app.qt import source_text
from tests.test_icon_reread_double import _cell, _changed_project, _fake_reads
from tests.test_icons import _project

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("precise, normal, want", [
    ("<c1>見出し</c1>\nタイルを１枚得る", "見出し\n4 [[?]] [[?]]\nタイルを1枚得る", "<c1>見出し</c1>\n4 [[?]] [[?]]\nタイルを１枚得る"),
    ("見出し\n（行う）", "見出し\n[[a]] [[b]]\n[[c]]\n（行う）", "見出し\n[[?]] [[?]]\n[[?]]\n（行う）"),
    ("見出し", "見出し\n[[?]]", "見出し\n[[?]]"),  # 맨 뒤
    ("見出し\n4 [[?]]\n得る", "見出し\n[[?]] [[?]]\n得る", "見出し\n4 [[?]]\n得る"),  # 그 자리에 아이콘 줄이 있으면 정밀 읽기
    ("見出し[[?]]\n得る", "見出し\n[[?]]\n得る", "見出し[[?]]\n得る"),  # 글 줄 속에 읽음: 두 번 넣지 않는다
    ("見出し\n得る", "見出し\n[[?]]\n別の文\n得る", "見出し\n得る"),  # 글 줄 수가 다르면 넣지 않는다
    ("まったく違う", "[[?]]\n見出し", "まったく違う"),
    (["炎"], ["炎"], ["炎"]),
    ("見出し\n得る\n[[?]]", "見出し\n[[lily]]\n得る", "見出し\n得る\n[[?]]"),  # 다른 줄 사이에 읽음: 두 번 넣지 않는다
    ("<b>見出し</b>\n得る", "<b>見出し\n[[a]]</b>\n得る", "<b>見出し</b>\n[[?]]\n得る"),  # 짝 없는 서식 태그를 남기지 않는다
])
def test_keep_icon_lines(precise, normal, want):
    assert keep_icon_lines(precise, normal) == want


def test_recheck_keeps_icon_line_that_precise_reading_skipped(tmp_path, monkeypatch):
    """꼼꼼히 모드: 정밀 읽기가 아이콘 줄을 빼도 원문에는 남고, 읽은 결과 둘은 읽은 그대로·확인 필요."""
    from app import extract, formats
    from app.project import load_project

    _info, fd = _project(tmp_path, "skip", pages=1)
    f = extract.page_file(fd / "extract", 1)
    f = f if f.exists() else fd / "extract" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["model"] = extract.MODELS["sonnet"]
    rec["regions"]["본문"].update(source="見出し\n4 [[?]] [[?]]\n得る", uncertain=True)
    formats.write_page(f, rec)
    read = {"source": "見出し\n得る", "uncertain": False, "note": ""}
    monkeypatch.setattr(extract, "_prepare_read", lambda *a, **k: lambda: ({"본문": dict(read)}, 0.0, 0.0))
    extract.run_recheck(load_project(fd), [1], object(), base=fd / "extract", check_model=extract.MODELS["opus"])
    cell = json.loads(f.read_text(encoding="utf-8"))["regions"]["본문"]
    assert cell["source"] == "見出し\n4 [[?]] [[?]]\n得る" and cell["uncertain"]
    assert [x["source"] for x in cell["readings"]] == ["見出し\n4 [[?]] [[?]]\n得る", "見出し\n得る"]


def test_precise_reread_keeps_icon_line_decided_by_person(tmp_path, monkeypatch):
    info, fd = _changed_project(tmp_path, "line")
    f = fd / "extract" / "pages" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["regions"]["본문"]["source"] = "見出し\n[[lily]]\n得る"
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    _fake_reads(monkeypatch, {"opus": {"source": "<b>見出し</b>\n得る", "uncertain": False}}, [])
    r = service.reread_region(fd, 1, "본문", double=True, client=object())
    assert r.settled and r.source == "<b>見出し</b>\n[[?]]\n得る"
    cell = _cell(fd)
    assert cell["source"] == "<b>見出し</b>\n[[lily]]\n得る"
    assert len(cell["readings"]) == 1 and cell["readings"][0]["read"] == "<b>見出し</b>\n得る"
    assert "정밀 읽기로 다시 읽음" in cell["note"]


def _bars(*rows):
    """흰 그림에 검은 네모들 [(x0, y0, x1, y1)]."""
    img = np.full((400, 600, 3), 255, np.uint8)
    for x0, y0, x1, y1 in rows:
        img[y0:y1, x0:x1] = 0
    return img


def test_big_added_icon_gets_its_own_line():
    text = [(x, y, x + 24, y + 30) for y in (20, 330) for x in range(100, 480, 34)]
    img = _bars(*text, (150, 120, 450, 280))
    assert own_line_gap(img, "あいうえおかきくけこさし\nあいうえおかきくけこさし", (148, 118, 452, 282), {}) == 1
    # 같은 높이에 이미 아는 아이콘이 있으면 그 줄에 (insert_at)
    assert own_line_gap(img, "あ\n[[?]]\nい", (300, 118, 452, 282), {0: [150, 120, 290, 280]}) is None
    # 글 줄 속 아이콘
    assert own_line_gap(_bars(*text), "あいうえお\nあいうえお", (300, 15, 330, 55), {}) is None


# ---------------------------------------------------------------- 카드 보기
def _cached_viewer(tmp_path, name):
    """원문 확인 목록 창처럼 changed를 받아야 새로 읽는 목록으로 연 카드 보기."""
    from app.qt.card_viewer import CardViewer

    info, fd = _project(tmp_path, name, pages=1)
    service.find_icons(info.dir, suggest=False)
    files = [{"dir": fd, "key": "카드/cards"}]
    cache = {"rows": service.source_check_rows(info.dir, files)}
    v = CardViewer(info.dir, lambda: cache["rows"], (str(fd), 1))
    v.changed.connect(lambda: cache.update(rows=service.source_check_rows(info.dir, files)))
    return info, fd, v


def _add(v):
    v.view.new = (1, 1, 40, 40)
    v._add_box()


def _added(v):
    return next(e for e in v._entries if e["manual"])


def test_adding_icon_asks_for_a_name_even_when_list_is_cached(qapp, tmp_path, monkeypatch):
    from app.qt import card_viewer

    monkeypatch.setattr(service, "engine_status", lambda: {"api": True, "claude-code": True, "message": ""})
    monkeypatch.setattr(card_viewer.worker, "run_with_dialog",
                        lambda p, t, job, done, failed=None, **k: done(job.fn(*job.args, **job.kwargs)))
    info, _fd, v = _cached_viewer(tmp_path, "ask")
    asked = []

    def suggest(_dir, group, engine=None):
        asked.append(group)
        return {"suggest": "", "meaning": "", "note": "이름 제안을 받지 못함: 시험"}
    monkeypatch.setattr(service, "suggest_icon_name", suggest)
    _add(v)
    assert len(asked) == 1
    assert _added(v)["name"] == "icon" and not _added(v)["blocking"]  # 제안이 없으면 임시 이름
    assert "icon" in v.flash_label.text()
    v.close()


def test_fallback_name_without_connection_and_numbering(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "연결 안 함"})
    info, _fd, v = _cached_viewer(tmp_path, "off")
    _add(v)
    g = _added(v)["group"]
    assert _added(v)["name"] == "icon"
    assert service.fallback_icon_name(info.dir, g) == "icon"  # 이미 이름이 있으면 그대로
    other = next(e["group"] for e in v._entries if not e["manual"])
    assert service.fallback_icon_name(info.dir, other) == "icon_2"
    assert service.fallback_icon_name(info.dir, "없는 줄") == ""
    v.close()


def test_enter_in_name_field_does_not_press_a_button(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "연결 안 함"})
    _info, _fd, v = _cached_viewer(tmp_path, "enter")
    assert not [b.text() for b in v.findChildren(QPushButton) if b.autoDefault()]
    clicked = []
    v.reread_btn.clicked.connect(lambda: clicked.append(1))
    v.show()
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    row.name.setFocus()
    row.name.setText("lily")
    QTest.keyClick(row.name, Qt.Key.Key_Return)
    QTest.qWait(30)
    assert not clicked
    v.close()


def test_last_name_after_moving_icon_starts_precise_reread_once(qapp, tmp_path, monkeypatch):
    from app.qt.card_viewer import _nk

    monkeypatch.setattr(service, "engine_status", lambda: {"api": True, "claude-code": True, "message": ""})
    _info, _fd, v = _cached_viewer(tmp_path, "last")
    got = []
    monkeypatch.setattr(v, "_reread", lambda double=False: got.append(double))

    def name_it(text):
        row = v.icon_list.itemWidget(v.icon_list.item(0))
        row.name.setText(text)
        QTest.keyClick(row.name, Qt.Key.Key_Return)
        QTest.qWait(30)
    name_it("lily")
    assert got == []  # 자리를 바꾸지 않은 영역은 이름만으로 다시 읽지 않는다
    v._icons_touched.add(_nk(v.key))
    name_it("rose")
    assert got == [True]
    v._icons_touched.discard(_nk(v.key))  # 다시 읽기를 마침
    name_it("tulip")
    assert got == [True]
    v.close()


def test_manual_precise_reread_after_icon_change_replaces_old_readings(qapp, tmp_path, monkeypatch):
    """아이콘을 바꾸고 모두 정한 영역: ‘이 영역 다시 읽기’(정밀)도 정밀 읽기 하나만 남기고 안내 글을 새로 쓴다."""
    from app.qt import card_viewer
    from app.qt.card_viewer import _nk

    monkeypatch.setattr(service, "engine_status", lambda: {"api": True, "claude-code": True, "message": ""})
    info, fd, v = _cached_viewer(tmp_path, "manual")
    f = fd / "extract" / "pages" / "page-001.json"
    f = f if f.exists() else fd / "extract" / "page-001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["regions"]["본문"].update(uncertain=True, note="두 모델이 다르게 읽음 (A: … / B: …). old memo", readings=[
        {"model": "claude-sonnet-5-5", "source": "AB[[?]]C"}, {"model": "claude-opus-5-5", "source": "AB[[?]]CD"}])
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    service.stage_icon_names(info.dir, [{"group": v._entries[0]["group"], "name": "lily"}])
    v._refetch()
    v._reload()
    assert v.readings._rows and len(v.readings._rows) == 2 and "두 번 읽은 결과가 다릅니다" in v.info.text()
    _fake_reads(monkeypatch, {"opus": {"source": "AB[[?]]CD", "uncertain": True, "note": "new memo"}}, [])
    monkeypatch.setattr(service, "reread_region", lambda *a, _f=service.reread_region, **k: _f(*a, client=object(), **k))
    monkeypatch.setattr(card_viewer.worker, "run_with_dialog",
                        lambda p, t, job, done, failed=None, **k: done(job.fn(*job.args, **job.kwargs)))
    v._icons_touched.add(_nk(v.key))
    v.reread_btn.click()
    assert [h.text() for h, _x in v.readings._rows] == ["정밀 읽기"] and v.pick_buttons == []
    assert "new memo" in v.info.text() and "old memo" not in v.info.text()
    v.close()


def test_confirmed_region_is_not_rewritten_by_manual_reread(qapp, tmp_path, monkeypatch):
    from app.qt.card_viewer import _nk

    monkeypatch.setattr(service, "engine_status", lambda: {"message": "연결 안 함"})
    _info, _fd, v = _cached_viewer(tmp_path, "conf")
    key = _nk(v.key)
    v._after_op(icons=False)  # 원본 그대로 켜고 끄기: 아이콘 자리는 그대로
    assert key not in v._icons_touched
    v._after_op()
    assert key in v._icons_touched
    row = v.icon_list.itemWidget(v.icon_list.item(0))
    row.name.setText("lily")
    QTest.keyClick(row.name, Qt.Key.Key_Return)
    QTest.qWait(30)
    assert v._confirm() is not None
    assert key not in v._icons_touched
    v.close()


def test_reread_after_last_name_belongs_to_the_named_region(qapp, tmp_path, monkeypatch):
    from app.qt.card_viewer import _nk

    monkeypatch.setattr(service, "engine_status", lambda: {"api": True, "claude-code": True, "message": ""})
    _info, _fd, v = _cached_viewer(tmp_path, "other")
    got = []
    monkeypatch.setattr(v, "_reread", lambda double=False: got.append(double))
    monkeypatch.setattr(v, "_icons_ready", lambda: True)
    v._reread_when_done = ("다른", 9, "영역")
    v._schedule_reload()
    QTest.qWait(30)
    assert got == []
    v._reread_when_done = _nk(v.key)
    v._schedule_reload()
    QTest.qWait(30)
    assert got == [True]
    v.close()


def test_new_icon_line_shifts_saved_line_numbers():
    from app.extract import keep_state
    from app.icons_place import _shift_line_marks

    src = "見出し\n\nあ\n[[a]]"
    r = {"source": src, "paragraph_breaks": [1, 2], "keep_paragraphs": {"n": 4, "lines": [3]}}
    at = src.index("あ")
    _shift_line_marks(r, src, at)
    r["source"] = src[:at] + "[[?]]\n" + src[at:]
    assert r["paragraph_breaks"] == [2, 3] and keep_state(r) == ("partial", [4])
    r = {"source": src, "paragraph_breaks": [1], "keep_paragraphs": {"n": 4, "lines": [3]}}
    _shift_line_marks(r, src, len(src))  # 맨 뒤
    r["source"] = src + "\n[[?]]"
    assert r["paragraph_breaks"] == [1] and keep_state(r) == ("partial", [3])


# ---------------------------------------------------------------- 노란 안내 글
def _c(**kw):
    return {"label": "결론 못 냄", "uncertain": True, "source": "A", "readings": [], "icons": [], "note": "", **kw}


def test_reason_follows_the_latest_reading():
    old = {"model": "Sonnet", "source": "A", "reread": False, "note": ""}
    new = {"model": "claude-opus-5-5", "source": "B", "reread": True, "note": "fresh"}
    text, memo = source_text.reason_text(_c(note="두 모델이 다르게 읽음 (x). stale", readings=[old, new]), True)
    assert text.startswith("정밀 읽기로 다시 읽은 결과") and memo == "fresh"


def test_reason_before_and_after_icon_change():
    text, memo = source_text.reason_text(
        _c(note="두 모델이 다르게 읽음 (x). stale", icons=[{"manual": True, "pending": True}]), True)
    assert "아이콘 자리를 바꿨습니다" in text and not memo
    from app.extract import ICON_REVIEW_LABEL

    text, memo = source_text.reason_text(_c(
        label=ICON_REVIEW_LABEL, source="A[[x]]", note="아이콘 고친 뒤 정밀 읽기의 아이콘 수가 원문과 다름. m",
        readings=[{"model": "Opus", "source": "A[[?]][[?]]", "reread": False, "note": "m"}]), False)
    assert "정밀 읽기 2개 · 원문 1개" in text and memo == "m"


def test_extra_icons_in_precise_reading_stay_when_nothing_was_removed(qapp, tmp_path, monkeypatch):
    """아이콘 하나를 넣은 칸을 정밀 읽기가 넷으로 읽으면 남는 [[?]]를 지우지 않는다 (숫자만 남았다: ‘4    ’)."""
    _info, _fd, v = _cached_viewer(tmp_path, "extra")
    c = {"source": "見[[?]]出し\n得る", "icon_removed": None, "icons": [
        {"pending": True, "state": "named", "name": "a", "index": 0, "ti": 0, "group": "g", "manual": True}]}
    assert v._icon_ref(c)[1] is False
    c["icons"][0].update(state="not_icon")
    assert v._icon_ref(c)[1] is not False
    v.close()

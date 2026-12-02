"""scripts/ui_usage.py: [UI] 줄 통계."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def _mod():
    p = Path(__file__).resolve().parents[1] / "scripts" / "ui_usage.py"
    spec = importlib.util.spec_from_file_location("ui_usage", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


LOG = """\
2026-12-02 10:00:00,001 INFO    [MainThread] cardtranslater: === CardTranslater 시작 === {"version": "1.40.0"}
2026-12-02 10:00:01,000 INFO    [MainThread] cardtranslater.ui: [UI] 0B step_buttons.check via=click pos=100,100 win=1100x720
2026-12-02 10:00:05,000 INFO    [MainThread] cardtranslater.ui: [UI] 2A row.card_viewer via=click pos=200,200 win=1400x900
2026-12-02 10:00:10,000 INFO    [MainThread] cardtranslater.ui: [UI] 2B cv.box via=drag pos=500,500 win=1400x880
2026-12-02 10:00:12,500 INFO    [MainThread] cardtranslater.ui: [UI] 2B save_btn via=click pos=800,900 win=1400x880
2026-12-02 10:00:20,000 INFO    [MainThread] cardtranslater.ui: [UI] 2B cv.box via=drag pos=500,500 win=1400x880
2026-12-02 10:00:23,000 INFO    [MainThread] cardtranslater.ui: [UI] 2B key:Ctrl+S via=shortcut win=1400x880
2026-12-02 10:00:29,000 ERROR   [MainThread] cardtranslater.job: 실패: "[UI] 2B save_btn via=click" 같은 글이 든 오류
2026-12-02 10:00:30,000 INFO    [MainThread] cardtranslater.ui: [UI] 0B menu:"글자 지우기…" via=menu pos=10,10 win=1100x720
"""


def test_report_counts_transitions_distance_and_icon_loop(tmp_path):
    m = _mod()
    p = tmp_path / "cardtranslater.log"
    p.write_text(LOG, encoding="utf-8")
    ev = m.read([p])
    assert len(ev) == 7 and ev[-1][3] == 'menu:"글자 지우기…"' and ev[-1][4] == "menu"
    out = m.report(ev)
    assert "0B → 2A" in out and "2A → 2B" in out and "2B → 0B" in out
    assert "상자 그림 → 저장: 중앙 2.8초 (2번)" in out
    assert "상자 그림 → 저장 버튼 거리: 중앙 500px (1번" in out
    assert "저장 사이: 중앙 10.5초 (1번" in out


def test_report_without_lines_says_so():
    assert "기록이 없습니다" in _mod().report([])


def _ln(t, win, name, via="click", pos="10,10"):
    p = f" pos={pos}" if pos else ""
    return f"2026-12-02 {t} INFO    [MainThread] cardtranslater.ui: [UI] {win} {name} via={via}{p} win=1100x720\n"


def _start(t, version, nested=True):
    info = {"build": {"version": version}} if nested else {"version": version}
    return f"2026-12-02 {t},001 INFO    [MainThread] cardtranslater: === CardTranslater 시작 === {json.dumps(info)}\n"


def test_via_code_lines_do_not_count_as_window_transitions(tmp_path):
    m = _mod()
    p = tmp_path / "a.log"
    p.write_text(_start("10:00:00", "1.44.4") + _ln("10:00:01", "2B", "confirm_btn") + _ln("10:00:02", "2A", "mode_all", "code", "")
                 + _ln("10:00:03", "2B", "confirm_btn"), encoding="utf-8")
    out = m.report(m.read([p]))
    assert "2B → 2A" not in out and "2A → 2B" not in out and "via=code 1개 제외" in out


def test_since_version_keeps_only_newer_sessions(tmp_path):
    m = _mod()
    p = tmp_path / "a.log"
    p.write_text(_start("10:00:00", "1.44.3") + _ln("10:00:01", "0B", "old_btn")
                 + _start("11:00:00", "1.44.4") + _ln("11:00:01", "0B", "new_btn")
                 + _start("12:00:00", "1.45.0", nested=False) + _ln("12:00:01", "0B", "newer_btn")
                 + _start("13:00:00", "dev") + _ln("13:00:01", "0B", "dev_btn"), encoding="utf-8")
    assert [e[3] for e in m.read([p])] == ["old_btn", "new_btn", "newer_btn", "dev_btn"]
    ev = m.read([p], "1.44.4")
    assert [e[3] for e in ev] == ["new_btn", "newer_btn"] and ev[0][7] == "1.44.4"
    assert [e[3] for e in m.read([p], "1.44.10")] == ["newer_btn"]  # 숫자로 비교 (글자 순서가 아님)
    out = m.report(m.read([p]))
    assert "1.44.3" in out and "1.45.0" in out and "dev" in out and "## 버전별 기록 수" in out


def test_since_version_option_in_main(tmp_path, capsys):
    m = _mod()
    p = tmp_path / "a.log"
    p.write_text(_start("10:00:00", "1.44.3") + _ln("10:00:01", "0B", "old_btn")
                 + _start("11:00:00", "1.44.4") + _ln("11:00:01", "0B", "new_btn"), encoding="utf-8")
    assert m.main(["--since-version", "1.44.4", str(p)]) == 0
    out = capsys.readouterr().out
    assert "new_btn" in out and "old_btn" not in out


def test_old_log_names_merge_with_new_names(tmp_path):
    m = _mod()
    p = tmp_path / "a.log"
    p.write_text(_start("10:00:00", "1.44.3") + _ln("10:00:01", "9A", "9A-16") + _ln("10:00:02", "0F", "_top_order[9]")
                 + _start("11:00:00", "1.44.5") + _ln("11:00:01", "9A", "folder_btn") + _ln("11:00:02", "0F", "close_btn")
                 + _ln("11:00:03", "0B", "9A-16"), encoding="utf-8")  # 다른 창의 같은 이름은 그대로
    ev = m.read([p])
    assert [(e[2], e[3]) for e in ev] == [("9A", "folder_btn"), ("0F", "close_btn"), ("9A", "folder_btn"),
                                          ("0F", "close_btn"), ("0B", "9A-16")]
    out = m.report(ev)
    assert "2  9A folder_btn" in out and "2  0F close_btn" in out


def test_flow_joining_clicks_and_same_spot_other_button(tmp_path):
    m = _mod()
    p = tmp_path / "a.log"
    p.write_text(
        _start("10:00:00", "1.44.4")
        + _ln("10:00:01", "0Z", "msgbox.AcceptRole[0]", pos="500,500")
        + _ln("10:00:03", "0B", "step_buttons.review", pos="100,100")  # 2초 뒤: 흐름 이음
        + _ln("10:00:10", "0Z", "msgbox.AcceptRole[0]", pos="500,500")
        + _ln("10:00:14", "0B", "step_buttons.glossary", pos="100,100")  # 4초 뒤: 아님
        + _ln("10:00:20", "2B", "confirm_btn", pos="1792,858")
        + _ln("10:00:20", "2B", "confirm_btn", "code", "")
        + _ln("10:00:21", "2B", "para_btn", pos="1794,860")  # 1초·2px: 같은 자리 다른 단추
        + _ln("10:00:30", "2B", "confirm_btn", pos="1792,858")
        + _ln("10:00:31", "2B", "confirm_btn", pos="1793,858")  # 같은 단추: 아님
        + _ln("10:00:40", "2B", "para_btn", pos="1792,903"),  # 45px 아래: 아님
        encoding="utf-8")
    ev = m.read([p])
    human = [e for e in ev if e[4] != "code"]
    assert [(a[3], b[3]) for a, b in m.flow_joins(human)] == [("msgbox.AcceptRole[0]", "step_buttons.review")]
    assert [(a[3], b[3]) for a, b in m.same_spot_other_button(human)] == [("confirm_btn", "para_btn")]
    out = m.report(ev)
    assert "## 흐름 이음 클릭" in out and "1번" in out and "## 같은 자리 다른 단추" in out

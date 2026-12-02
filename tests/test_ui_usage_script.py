"""scripts/ui_usage.py: [UI] 줄 통계."""
from __future__ import annotations

import importlib.util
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

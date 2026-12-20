"""결과 보기 머리: 문제 있는 쪽의 번호를 적는다 (전체 쪽 수가 문제 쪽 번호로 읽히지 않게)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")


def test_bad_pages_text_names_the_pages():
    from app.qt.results import bad_pages_text

    assert bad_pages_text([9], 18) == "문제 있는 쪽: 9쪽 (전체 18쪽 중 1개)"
    assert bad_pages_text([2, 9], 18) == "문제 있는 쪽: 2, 9쪽 (전체 18쪽 중 2개)"
    assert bad_pages_text([1, 2, 3, 4, 5, 6], 18) == "문제 있는 쪽: 1, 2, 3, 4쪽 외 2개 (전체 18쪽 중 6개)"
    assert bad_pages_text([], 18) == "전체 18쪽 · 문제 있는 쪽 0"


def test_viewer_header_names_the_bad_page_not_the_total(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication

    from app.qt import results

    _app = QApplication.instance() or QApplication([])
    pages = [{"page": n, "status": ["글자 넘침"] if n == 9 else [], "regions": [], "image": None} for n in range(1, 19)]
    monkeypatch.setattr(results.service, "result_pages", lambda _d: pages)
    monkeypatch.setattr(results.ResultViewer, "_show_page", lambda self: None)
    v = results.ResultViewer([("카드", tmp_path)])
    assert v.problems(["글자 넘침"])
    assert v.info.text() == "문제 있는 쪽: 9쪽 (전체 18쪽 중 1개)" and v.info.toolTip() == "문제 있는 쪽: 9"
    v.close()

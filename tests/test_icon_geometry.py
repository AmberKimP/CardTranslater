"""아이콘 위치·크기를 셈하는 순수 함수(큰 상자 문제, 지워진 테두리 복원, 줄 띠 나누기, 글자 높이).

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_batch_1210.py: 1.21.0: 2B 카드 보기 (확정 아이콘 다시 열기·두 줄 높이 상자·원본 그대로·닫지 않기·이름 이어받기), 3A 가로 스크롤, 디버그 모드 버튼 크기.
- test_card_viewer_1310.py: 1.31.0 카드 보기 묶음: 그림 속 숫자 보이기, 다시 찾은 줄 이름 제안, 확대 칸 고정 자리, 카드 단위 영역 고치기. 실제 Claude는 부르지 않는다.
- test_card_viewer_1330.py: 1.33.0 카드 보기 묶음: ‘이 자리로 저장’ 단축키(Ctrl+S), 아이콘 아님 줄 회색, 위치 못 찾음의 예상 위치를 좁게. 실제 Claude는 부르지 않는다.
"""

from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from app import icons, service  # noqa: E402


@pytest.fixture(autouse=True)
def _no_claude(monkeypatch):
    monkeypatch.setattr(service, "engine_status", lambda: {"message": "시험: 연결 안 함"})
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))


# ---------------------------------------------------------------- 두 줄 높이 상자
def _two_line_image():
    img = np.full((140, 400, 3), 255, np.uint8)
    for y in (20, 80):  # 글자 줄 두 개 (글자 높이 24)
        for x in range(10, 390, 30):
            img[y:y + 24, x:x + 18] = 20
    return img


def test_tall_box_with_text_inside_is_a_problem():
    img = _two_line_image()
    assert icons.tall_box_problem(img, "あいう\nえおか", (95, 15, 160, 110))  # 두 줄 높이, 글자가 상자 안


def test_tall_box_beside_all_text_is_fine():
    img = _two_line_image()
    img[:, :60] = 255  # 왼쪽은 비워 두고 큰 아이콘 자리
    assert icons.tall_box_problem(img, "あいう\nえおか", (0, 15, 55, 110)) == ""
    assert icons.tall_box_problem(img, "あいう\nえおか", (95, 20, 160, 44)) == ""  # 한 줄 높이


def test_regrow_erased_edges_restores_crate_border_but_not_wide_lines():
    """긴 선을 지운 칸(나무 상자의 위·아래 테두리가 지워짐)을 원래 그림으로 다시 넓힌다. 칸보다 넓은 띠 선은 넣지 않는다."""
    import numpy as np

    from app.icons_cells import _regrow_erased_edges

    ink = np.zeros((300, 400), bool)
    ink[100:104, 100:200] = True  # 상자 위 테두리 (칸 폭과 같음)
    ink[196:200, 100:200] = True  # 아래 테두리
    ink[100:200, 100:104] = True  # 왼쪽 세로
    ink[100:200, 196:200] = True  # 오른쪽 세로
    ink[60:63, 0:400] = True  # 칸보다 훨씬 넓은 띠 선
    ink[63:110, 300:303] = True  # 띠 선에 붙은 다른 그림 (상자와 안 겹침)
    cell = (104, 112, 196, 188)  # 긴 선을 지운 뒤 찾은 칸: 위·아래 테두리가 빠져 있다
    assert _regrow_erased_edges(cell, ink, (110, 190), 80) == (100, 100, 200, 200)
    # 상자 테두리가 칸보다 훨씬 넓은 선에 이어져 있으면 넓히지 않는다
    ink[100:104, 0:400] = True
    assert _regrow_erased_edges(cell, ink, (110, 190), 80) == cell


def test_text_height_uses_upper_percentile_not_median():
    """글자 높이는 덩어리 높이의 90번째 백분위: 획 조각(작은 덩어리)이 많아도 실제 글자 높이에 가깝다
    (중간값을 쓰니 일본어 카드 9쪽에서 글자 높이가 17px로 잡혀 멀쩡한 글 줄 아이콘을 ‘2배보다 큼’으로 버렸다)."""
    from app import icons

    comps = [(0, 0, 10, 15, 60)] * 30 + [(0, 0, 40, 50, 900)] * 10  # 획 조각 30개 + 온전한 글자 10개
    assert icons.text_height(comps) == 50
    assert icons.text_height([]) == 0.0


# ---------------------------------------------------------------- 예상 위치: 너무 넓지 않게
def test_band_share_splits_merged_panel_band_by_lines():
    bands = [(62, 390), (655, 845)]
    # 원문 5줄 중 0~2줄이 위 띠(색 판)에 든다: 셋으로 나눈 몫
    assert icons._band_share((62, 390), bands, 5, 1, 901) == (171, 280)
    assert icons._band_share((62, 390), bands, 5, 2, 901) == (280, 390)
    assert icons._band_share((655, 845), [(655, 845)], 1, 0, 901) == (655, 845)  # 한 줄뿐이면 그대로
    assert icons._band_share((1, 2), bands, 5, 1, 901) == (1, 2)  # 목록에 없는 띠는 그대로


def test_estimate_for_lone_icon_line_is_not_whole_width():
    """아이콘 하나뿐인 줄: 배경 조각이 줄 양 끝에 있어도 예상 자리가 영역 폭 전체가 되지 않는다 (7쪽 1201px 폭)."""
    img = np.full((300, 1200, 3), 245, np.uint8)
    img[75:225, 525:675] = (40, 40, 40)  # 아이콘 150x150
    for x in (30, 1160):  # 양 끝 배경 조각
        img[140:150, x:x + 10] = (40, 40, 40)
    g = icons.estimate(img, "[[?]]", 0)
    assert g is not None
    assert g[0] <= 600 <= g[2] and g[1] <= 150 <= g[3]  # 아이콘 가운데를 덮고
    assert g[2] - g[0] <= 2.4 * 150  # 예전: 0~1200 (폭 전체)


def _icon_row(xs, specks=()):
    img = np.full((300, 1200, 3), 245, np.uint8)
    for x in xs:
        img[75:225, x:x + 150] = (40, 40, 40)
    for x in specks:
        img[140:150, x:x + 10] = (40, 40, 40)
    return img


def test_estimate_lone_icon_with_speck_on_one_side_still_covers_icon():
    """좁힌 상자가 글자 칸 비율 자리(배경 조각까지 늘어난 줄의 가운데)에 놓여 아이콘을 벗어나지 않는다 (리뷰 재현)."""
    g = icons.estimate(_icon_row([525], specks=[30]), "[[?]]", 0)
    assert g is not None and g[0] <= 600 <= g[2]

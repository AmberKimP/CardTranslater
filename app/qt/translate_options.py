"""④ 전체 번역을 시작하기 전 한 창: 범위(고른 항목이 있을 때만)와 번역 방식을 함께 고른다.

예전에는 범위 묻기 창과 번역 방식 창이 이어서 두 개 떴다. 범위가 ‘전체’뿐이면 방식만 고르는 작은 창이 된다
(돈이 드는 작업 전 확인이라 없애지 않는다). 방식은 늘 ‘보통’으로 시작한다 (정밀은 기억하지 않는다).
"""

from __future__ import annotations

from PySide6.QtWidgets import QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QLabel, QRadioButton, QVBoxLayout

from app import service
from app.qt.dialogs import grey_note, hint_bar, page_title, set_hint, set_ok_text
from app.qt.glossary_review import TRANSLATE_MODES
from app.qt.step_common import usd


class TranslateOptionsDialog(QDialog):
    """scope_label: 목록에서 고른 항목 설명 (전체를 골랐으면 None — 범위 칸을 보이지 않는다).
    결과: only_selected (고른 항목만?), model ('sonnet' | 'opus')."""

    def __init__(self, parent=None, scope_label: str | None = None, estimates: tuple[dict, dict] | None = None):
        """estimates: API 키일 때만 (전체, 고른 항목)의 service.translate_estimate."""
        super().__init__(parent)
        self.setWindowTitle("④ 전체 번역")
        self.scoped = scope_label is not None
        self.scope_all = QRadioButton("전체")
        self.scope_sel = QRadioButton(f"고른 항목만 ({scope_label})" if self.scoped else "고른 항목만")
        self.scope_all.setChecked(True)  # 기본은 전체
        grp = QButtonGroup(self)
        grp.addButton(self.scope_all)
        grp.addButton(self.scope_sel)
        self.mode = QComboBox()
        for text, model in TRANSLATE_MODES:  # 첫째(보통)가 기본
            self.mode.addItem(text, model)
        self.mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        set_ok_text(bb, "번역 시작")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(8)
        lay.addWidget(page_title("번역을 시작합니다", 13))
        lay.addWidget(grey_note("확정 용어집을 기준으로 원문을 번역합니다. 이미 번역한 칸은 다시 하지 않습니다."))
        if self.scoped:
            lay.addWidget(QLabel("어디에 할까요?"))
            lay.addWidget(self.scope_all)
            lay.addWidget(self.scope_sel)
        st = service.translate_engine_status()
        self.engine_label = QLabel(f"번역 엔진: {st['label']}")
        self.engine_label.setWordWrap(True)
        self.engine_label.setToolTip("설정의 ‘번역 엔진’에서 바꿉니다")
        lay.addWidget(self.engine_label)
        if st["engine"] == "local":  # 설정의 모델 하나뿐이라 방식을 고르지 않는다
            lay.addWidget(grey_note("내 PC에서 번역하므로 사용료가 없습니다. 번역이 거칠 수 있으니 ⑤ 번역 검수에서 확인하세요."))
        elif st["engine"] == "gemini":  # 방식을 고르지 않고 설정의 Gemini 저렴 모델로 번역한다 (예상액도 그 모델)
            lay.addWidget(grey_note("Gemini로 번역합니다 (결제한 프로젝트면 사용한 만큼 요금). 지시문을 Claude에 맞춰 다듬어 "
                                    "번역 품질이 다를 수 있으니 ⑤ 번역 검수에서 확인하세요."))
        else:
            lay.addWidget(QLabel("번역 방식"))
            lay.addWidget(self.mode)
            lay.addWidget(grey_note("보통 번역으로 충분합니다. 정밀 번역은 느리고 사용량이 많습니다."))
        self.estimates = estimates
        self.cost = hint_bar("", "info")
        self.cost.setVisible(estimates is not None)
        lay.addWidget(self.cost)
        lay.addWidget(bb)
        self.setMinimumWidth(420)
        self.mode.currentIndexChanged.connect(self._sync_cost)
        self.scope_sel.toggled.connect(self._sync_cost)
        self._sync_cost()

    def _sync_cost(self, *_a) -> None:
        if self.estimates is not None:
            v = self.estimates[1 if self.only_selected else 0][self.model]
            set_hint(self.cost, f"예상 API 사용료: 약 {usd(v)} (어림한 값이라 실제와 다를 수 있습니다)")

    @property
    def only_selected(self) -> bool:
        return self.scoped and self.scope_sel.isChecked()

    @property
    def model(self) -> str:
        return self.mode.currentData() or "sonnet"

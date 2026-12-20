"""실제 카드 크기 묻기: 해상도 정보가 없는 그림(JPG·PNG)을 넣을 때 카드 크기(mm)로 해상도를 계산한다.
모르면 ‘알 수 없음’으로 넣을 수 있다 (예전처럼 300dpi라고 적지 않는다)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from app import service
from app.qt.dialogs import PRIMARY_QSS, grey_note, section_title

USUAL_DPI = (72, 800)  # 카드 스캔에서 흔한 범위: 벗어나면 크기를 잘못 넣었거나 그림에 여백이 많은 것
MIN_MM = 5.0  # 이보다 작은 카드는 없다 (0 = 아직 안 넣음)


def mm_spin() -> QDoubleSpinBox:
    """카드 크기 칸 (mm). 0이면 ‘모름’으로 보인다."""
    sp = QDoubleSpinBox()
    sp.setRange(0.0, 1000.0)
    sp.setDecimals(1)
    sp.setSingleStep(0.5)
    sp.setSuffix(" mm")
    sp.setSpecialValueText("모름")
    return sp


class CardSizeDialog(QDialog):
    """files: 해상도를 모르는 이미지들. 확인하면 dpis = {경로: 해상도} (모르는 채로 넣기면 빈 dict), notes = 알릴 말."""

    def __init__(self, files: list[str], cols: int = 1, rows: int = 1, boxes: dict | None = None, parent=None):
        super().__init__(parent)
        self.files, self.cols, self.rows, self.boxes = list(files), cols, rows, boxes
        self.dpis: dict[str, float] = {}
        self.notes: list[str] = []
        self.setWindowTitle("실제 카드 크기")
        try:
            self._px = service.sheet_card_px(files[0], cols, rows, (boxes or {}).get(files[0]))
        except Exception:  # noqa: BLE001 - 카드를 못 찾으면 계산할 수 없다: 모르는 채로 넣게 한다
            self._px = None
        names = ", ".join(Path(f).name for f in files[:3]) + (f" 외 {len(files) - 3}개" if len(files) > 3 else "")
        what = QLabel(f"{names}\n이 그림에는 믿을 수 있는 해상도 정보가 없습니다. 카드 한 장의 실제 크기를 넣으면 해상도를 계산합니다."
                      + ("\n그림 한 장 전체를 카드 한 장으로 봅니다. 카드 둘레에 여백이 있으면 맞지 않으니, ‘수동으로 영역 지정’으로 "
                         "카드 자리를 그리거나 모르는 채로 넣으세요." if cols * rows == 1 and not boxes else ""))
        what.setWordWrap(True)
        self.w_mm, self.h_mm = mm_spin(), mm_spin()
        row = QHBoxLayout()
        row.addWidget(QLabel("카드 한 장  가로"))
        row.addWidget(self.w_mm)
        row.addWidget(QLabel("× 세로"))
        row.addWidget(self.h_mm)
        row.addStretch(1)
        self.result_text = QLabel()
        self.result_text.setWordWrap(True)
        self.ok = QPushButton("이 크기로 넣기")
        self.ok.setStyleSheet(PRIMARY_QSS)
        self.ok.clicked.connect(self.accept)
        self.b_unknown = QPushButton("모르는 채로 넣기")
        self.b_unknown.setToolTip("해상도를 ‘알 수 없음’으로 둡니다. "
                                  + ("나중에 정하려면 파일을 삭제하고 다시 넣어야 합니다" if boxes
                                     else "나중에 목록에서 오른쪽 클릭 ‘다시 자르기…’로 정할 수 있습니다"))
        self.b_unknown.clicked.connect(self._unknown)
        cancel = QPushButton("취소")
        cancel.clicked.connect(self.reject)
        btns = QHBoxLayout()
        btns.addStretch(1)
        for b in (self.ok, self.b_unknown, cancel):
            b.setAutoDefault(False)
            btns.addWidget(b)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(section_title("카드의 실제 크기를 알려 주세요"))
        lay.addWidget(what)
        lay.addLayout(row)
        lay.addWidget(self.result_text)
        lay.addWidget(grey_note("자로 잰 카드 크기를 넣으세요 (흔한 크기: 63×88, 57×87, 44×68mm). 모르는 채로 넣으면 낮은 해상도 "
                                "그림 키우기를 하지 않고, 결과 PDF의 카드 크기가 실제와 다를 수 있습니다."))
        lay.addLayout(btns)
        for sp in (self.w_mm, self.h_mm):
            sp.valueChanged.connect(lambda _v: self._sync())
        self.resize(520, 260)
        self._sync()

    def mm(self) -> tuple[float, float]:
        return round(self.w_mm.value(), 1), round(self.h_mm.value(), 1)

    def _sync(self) -> None:
        """넣은 크기로 구한 해상도를 바로 보인다. 맞지 않으면 까닭을 보이고 ‘이 크기로 넣기’를 막는다."""
        ok = False
        if self._px is None:
            text = "그림에서 카드를 찾지 못해 계산할 수 없습니다."
        elif min(self.mm()) < MIN_MM:
            text = f"그림 속 카드 크기: {round(self._px[0])}×{round(self._px[1])}px · 해상도 알 수 없음"
        else:
            try:
                dpi = service.dpi_from_card(self._px, self.mm())
                text, ok = f"해상도 약 {round(dpi)}dpi", True
                if not USUAL_DPI[0] <= dpi <= USUAL_DPI[1]:
                    text += " — 카드 스캔으로는 드문 값입니다. 카드 크기와 그림 둘레의 여백을 확인하세요"
            except ValueError as e:
                text = str(e)
        self.result_text.setText(text)
        self.result_text.setStyleSheet("" if ok else "color: #B25000")
        self.ok.setEnabled(ok)

    def _unknown(self) -> None:
        self.dpis = {}
        super().accept()

    def accept(self) -> None:
        if not self.ok.isEnabled():  # 엔터 키 등
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.dpis, self.notes = service.card_size_dpis(self.files, self.mm(), self.cols, self.rows, self.boxes)
        except (ValueError, OSError) as e:
            self.result_text.setText(str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        super().accept()

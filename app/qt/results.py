"""3차 화면: 결과 보기(원본·결과 비교, 문제 있는 쪽 걸러 보기)와 시험 실행(고른 쪽만 시험 폴더에서)."""

from __future__ import annotations

import html as _html
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QVBoxLayout,
    QWidget,
)

from app import service
from app.qt.step_common import KEEP_LABEL, KEEP_UNDO_LABEL, ask_save_discard
from app.qt import bg_erase, ui_codes, worker
from app.qt.dialogs import (
    allow_maximize,
    ask_choice, card, erase_modes, file_label, fit_to_screen, grey_note, hint_bar, make_primary, page_title, section_title, set_hint, set_ok_text,
    show_error, show_failure, show_problem, subtitle,
)

from app.qt.fonts_dialog import ALIGN_CHOICES  # noqa: E402 (글꼴 창과 같은 정렬 이름)
from app.qt.work_layout import (LEFT_W, FlashLabel, NavBox, adopt, chip_qss, fit_list_rows, make_big_primary,
                                shortcut_hint)

# 오른쪽(고치기) 칸 폭 (px). 위치 줄(칸 2개 + 화살표 4개 + 원래 자리)이 앱 테마의 글꼴·여백(안쪽 521px)과 세로 스크롤 막대까지
# 들어가게 (510일 때 오른쪽 13px이 잘렸다)
RIGHT_W = 540
NAV_HINT = "Alt+←/→ 쪽 · Alt+Shift+←/→ 문제 쪽"
NAV_SPEC = [("prev", "◀ 이전 쪽", "목록의 앞 쪽으로", "Alt+Left"),
            ("next", "다음 쪽 ▶", "목록의 다음 쪽으로", "Alt+Right"),
            ("prev_bad", "◀◀ 문제 쪽", "앞쪽에서 문제 있는 쪽으로", "Alt+Shift+Left"),
            ("next_bad", "문제 쪽 ▶▶", "뒤쪽에서 문제 있는 쪽으로", "Alt+Shift+Right")]
NO_TARGET = {"prev": "앞에 다른 쪽이 없습니다", "next": "뒤에 다른 쪽이 없습니다",
             "prev_bad": "앞쪽에 문제 있는 쪽이 없습니다", "next_bad": "뒤쪽에 문제 있는 쪽이 없습니다"}

ALIGN_TEXT = [(k, t) for k, t in ALIGN_CHOICES if k]
OK_STATUS = {"글자 축소", "모두 아이콘이라 건너뜀"}  # 알려 주기만 하는 상태 (문제로 보지 않음)
STATUS_TEXT = {"글리프 없음": "글꼴에 없는 글자", "글자 축소": "글자 줄임", "넘침": "넘침(글자 빠짐)",
               "줄 자리 대신 영역 전체": "줄 자리에 안 들어가 영역 전체에 넣음 — 위치 확인",
               "라벨 밖으로 나감": "글자가 라벨 밖으로 나감 — 글자 크기나 번역을 고치세요",
               "아이콘 겹침": "원본에 남은 아이콘을 글 속에 또 그림 — 번역에서 아이콘을 빼세요",
               "지운 자리에 획 남음": "원문 획이 덜 지워짐 — 지우기 방식을 바꿔 다시 지우세요",
               "네모 테두리 확인": "낱말을 감싼 네모 테두리가 글자와 겹침 — 용어집에 있는 낱말은 여러 칸 띄운 것을 지우면 자동으로 맞춥니다. 아니면 띄어쓰기로 맞추세요",
               "줄 자리 어긋남": "한글이 카드 번호 줄부터 밀려 들어감 — 원문 줄이 카드와 같은지 확인하고 다시 지우세요",
               "원래 글자를 못 찾음": "원래 글자를 찾지 못해 덜 지워짐 — 영역 위치를 확인하거나 지우기 방식을 바꿔 다시 지우세요",
               "읽지 않은 글 남음": "원문에 없는 글이 카드에 남음 — 영역이 글을 모두 덮는지 보고, ② 원문 확인에서 빠진 줄을 채운 뒤 다시 지우세요",
               "모두 아이콘이라 건너뜀": "모두 아이콘이라 건너뜀 (원본 그대로)"}  # 엔진 상태 낱말을 화면용으로




def status_text(st: list[str]) -> str:
    return ", ".join(STATUS_TEXT.get(x, x) for x in st)


# 시험 문제 목록에 앞에서부터 보일 순서와 이름 (5.9절: 넘침, 글자 축소, 서식·아이콘 불일치, 정렬 확인 필요)
SUMMARY_ORDER = ["넘침", "글자 축소", "서식 불일치", "아이콘 오류", "아이콘 불일치", "정렬 확인 필요"]
SUMMARY_NAME = {"아이콘 오류": "아이콘 불일치"}


def summary_text(summary: dict) -> str:
    """{문제: 수} -> '넘침 1·글자 축소 2' (없으면 빈 문자열)."""
    keys = [k for k in SUMMARY_ORDER if summary.get(k)] + sorted(k for k in summary if k not in SUMMARY_ORDER
                                                                 and summary[k])
    return "·".join(f"{SUMMARY_NAME.get(k, k)} {summary[k]}" for k in keys)


def _open(p: Path):
    from app.qt.main import open_path

    open_path(p)


class SizeSpinBox(QSpinBox):
    """글자 크기 % 칸 (9A-E02). 맨 아래 값(minimum)은 ‘영역 설정대로 (N %)’라는 표시일 뿐이라, 그대로 두면 Qt가
    그 값(45)에서 한 칸 움직여 크게는 늘 50 %가 되었다. ‘영역 설정대로’에서 크게·작게를 누르면 영역 크기(base)에서
    한 칸 움직인다 (작게도 누를 수 있게 한다)."""

    base = 100  # 영역 설정 크기 (%): 화면이 칸을 고를 때 맞춘다

    def stepBy(self, steps: int) -> None:
        if self.value() != self.minimum():
            super().stepBy(steps)
            return
        step = self.singleStep()
        start = step * round(self.base / step)
        self.setValue(max(self.minimum() + step, min(self.maximum(), start + steps * step)))

    def stepEnabled(self):
        if self.value() == self.minimum():
            return QSpinBox.StepEnabledFlag.StepUpEnabled | QSpinBox.StepEnabledFlag.StepDownEnabled
        return super().stepEnabled()


def stack_compare(pm: QPixmap) -> QPixmap:
    """‘원본 | 결과’를 좌우로 붙인 비교 그림(report.side_by_side)을 위아래로 다시 붙인다.
    두 그림 사이 구분선(SEP_COLOR 세로 띠)은 맨 위 줄에서 찾는다: 그림 위의 이름 띠는 어두운 색이라 그 줄의 분홍은
    구분선뿐이다. 구분선이 없으면(좌우 비교 그림이 아님) 그대로 돌려준다. 짧은 쪽 아래를 채운 분홍 줄은 잘라 낸다."""
    import numpy as np

    SEP, SEP_COLOR = service.COMPARE_SEP, service.COMPARE_SEP_COLOR

    img = pm.toImage().convertToFormat(QImage.Format.Format_RGB888)
    w, h = img.width(), img.height()
    if w < 3 or h < 2:
        return pm
    a = np.frombuffer(img.constBits(), np.uint8, count=img.bytesPerLine() * h).reshape(h, img.bytesPerLine())
    a = a[:, : w * 3].reshape(h, w, 3)
    sep = np.all(a[0] == np.array(SEP_COLOR, np.uint8), axis=1)
    xs = np.nonzero(sep)[0]
    if not len(xs):
        return pm
    x0 = int(xs[0])
    x1 = x0
    while x1 < w and sep[x1]:
        x1 += 1
    if x0 == 0 or x1 >= w:
        return pm

    def content_h(part: np.ndarray) -> int:
        filled = np.all(part == np.array(SEP_COLOR, np.uint8), axis=(1, 2))  # 줄 전체가 분홍 = 채움
        hh = part.shape[0]
        while hh > 1 and filled[hh - 1]:
            hh -= 1
        return hh

    left, right = a[:, :x0], a[:, x1:]
    lh, rh = content_h(left), content_h(right)
    out = QPixmap(max(x0, w - x1), lh + SEP + rh)
    out.fill(QColor(*SEP_COLOR))
    painter = QPainter(out)
    painter.drawPixmap(0, 0, pm, 0, 0, x0, lh)
    painter.drawPixmap(0, lh + SEP, pm, x1, 0, w - x1, rh)
    painter.end()
    return out


def stack_fits(pair: QSize, room: QSize) -> bool:
    """좌우로 붙은 비교 그림(pair)을 보일 자리(room)에 위아래로 놓는 편이 나은가. 세로로 긴 영역은 늘 좌우로,
    나머지는 더 크게 보이는 쪽으로 (번역 검수의 ComparePanes와 같은 생각)."""
    sep = service.COMPARE_SEP
    w, h = max(1.0, (pair.width() - sep) / 2), max(1, pair.height())
    if h > w:
        return False
    if room.width() < 50 or room.height() < 50:  # 아직 자리가 정해지지 않은 창
        return True
    return min(room.width() / w, room.height() / (2 * h + sep)) >= min(room.width() / pair.width(), room.height() / h)


def bad_pages_text(bad: list[int], total: int, show: int = 4) -> str:
    """머리의 쪽 요약. 문제 있는 쪽의 번호를 먼저 적고 쪽 수에는 ‘전체’를 붙인다: ‘18쪽 · 문제 있는 쪽 1’은 ‘문제 있음’ 칩
    옆에서 18쪽에 문제가 있다는 말로 읽혔다."""
    if not bad:
        return f"전체 {total}쪽 · 문제 있는 쪽 0"
    more = f" 외 {len(bad) - show}개" if len(bad) > show else ""
    return f"문제 있는 쪽: {', '.join(map(str, bad[:show]))}쪽{more} (전체 {total}쪽 중 {len(bad)}개)"


class ResultViewer(QDialog):
    """한글 넣기 결과를 쪽마다 원본과 나란히 본다. runs: [(이름, 결과 폴더)]."""

    def __init__(self, runs: list[tuple[str, Path]], parent=None, title: str = "결과 보기", note: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._note = note  # 시험 결과일 때 아래 안내에 덧붙일 말 (문제 요약·시험 기록 안내)
        fit_to_screen(self, 1500, 900)  # 낮은 화면에서는 최대화
        self._img_path: Path | None = None
        self.runs = runs
        header_btns = self._build_top_bar()
        self._build_page_list()
        self._build_card_view()
        self._build_edit_fields()
        orow, srow = self._build_position_rows()
        self._build_paragraph_box()
        form = self._build_edit_form(orow, srow)
        self._build_erase_box(form)
        self._init_edit_state()
        self._build_footer()
        self._build_layout(header_btns)
        self.run.currentIndexChanged.connect(lambda _i: self.reload())
        self.only.toggled.connect(lambda _c: self.reload())
        self.items: list[dict] = []
        self.reload()

    def _build_top_bar(self) -> tuple[QPushButton, ...]:
        """머리 오른쪽 끝 단추 (PDF 열기 · 원래 배열 이미지 · 고친 PDF 넣기 · 고친 배열 이미지 · 폴더 열기)와 파일 고르기."""
        self.run = QComboBox()
        for name, d in self.runs:
            self.run.addItem(file_label(name), str(d))
            self.run.setItemData(self.run.count() - 1, name, Qt.ItemDataRole.ToolTipRole)
        self.run.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.run.setMinimumContentsLength(12)
        self.run.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.only = QCheckBox("문제 있는 쪽만 보기")
        self.only.setToolTip("넘침·아이콘 오류·글꼴에 없는 글자 등")
        self.info = QLabel()  # 머리의 쪽 요약 (bad_pages_text)
        self.info.setStyleSheet("color: #6E6E73;")
        self.pdf_btn = pdf_btn = QPushButton("PDF 열기")
        pdf_btn.setAutoDefault(False)
        pdf_btn.clicked.connect(self.open_pdf)
        folder_btn = QPushButton("폴더 열기")
        folder_btn.setObjectName("folder_btn")  # 클릭 기록 이름 (속성이 아니라 9A-16으로 남던 단추)
        folder_btn.setAutoDefault(False)
        folder_btn.clicked.connect(lambda: _open(self.run_dir()))
        self.sheet_btn = QPushButton("원래 배열 이미지")
        self.sheet_btn.setToolTip("배열 이미지로 넣은 카드를 원래 시트 크기·배열로 다시 합친 이미지 (원본 해상도)")
        self.sheet_btn.clicked.connect(self.open_sheets)
        self.import_btn = QPushButton("고친 PDF 넣기…")
        self.import_btn.setToolTip("이 한글 넣기 결과 PDF를 다른 프로그램에서 고쳤다면 그 PDF를 골라 넣으세요.\n"
                                   "카드를 원래 시트 크기·배열의 이미지로 다시 합쳐 보여 줍니다.\n"
                                   "한글 넣기를 다시 해도 고친 PDF와 그 이미지는 지워지지 않습니다.")
        self.import_btn.clicked.connect(self.import_edited)
        self.edited_btn = QPushButton("고친 배열 이미지")
        self.edited_btn.setToolTip("넣은 고친 PDF로 합친 원래 배열 이미지를 엽니다")
        self.edited_btn.clicked.connect(self.open_edited)
        return pdf_btn, self.sheet_btn, self.import_btn, self.edited_btn, folder_btn

    def _build_page_list(self) -> None:
        """왼쪽: 쪽 목록 (self.pages)."""
        self.pages = QListWidget()
        self.pages.currentRowChanged.connect(lambda _r: self._show_page())

    def _build_card_view(self) -> None:
        """오른쪽 위: 영역 목록과 비교 그림 (self.regions, self.image, self.scroll)."""
        self.regions = QListWidget()
        self.regions.currentRowChanged.connect(lambda _r: self._show_region())
        self.image = QLabel()
        self.image.setProperty(ui_codes.IMAGE, True)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 비교 그림을 좌우·위아래로 바꿔 보기. 기본: 카드 전체는 좌우, 영역은 그림 모양대로(None = 자동, stack_fits).
        # 사람이 바꾸면 이 창에서 그 종류에 계속
        self._stacked: dict[str, bool | None] = {"card": False, "region": None}
        self._raw_pm: QPixmap | None = None  # 지금 보이는 비교 그림 (바꾸기 전 좌우 그대로)
        self.layout_btn = QPushButton()
        self.layout_btn.setObjectName("compare_layout_btn")  # 클릭 기록 이름
        self.layout_btn.setAutoDefault(False)
        self.layout_btn.setProperty(ui_codes.LAST, True)  # 버튼 코드를 밀지 않게 맨 뒤에 센다
        self.layout_btn.clicked.connect(self.toggle_compare_layout)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.image)
        self.scroll.setWidgetResizable(True)
        self.scroll.setObjectName("cardview")
        self.scroll.setStyleSheet("QScrollArea#cardview { background: white; border: 1px solid #E5E5EA; border-radius: 10px; }"
                                  " QScrollArea#cardview > QWidget > QWidget { background: white; }")
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.image.setMinimumSize(1, 1)
        self.scroll.viewport().installEventFilter(self)  # 창·칸 크기가 바뀌면 그림을 다시 맞춘다. 휠은 이전/다음 쪽
        self.scroll.setToolTip("마우스 휠: 위로 이전 쪽, 아래로 다음 쪽")

    def _build_edit_fields(self) -> None:
        """이 카드의 이 영역 고치기: 번역·글꼴·지우기·글자 크기·정렬 입력란."""
        # 이 카드의 이 영역 고치기: 번역·글꼴·지우기 방식 (다른 카드는 그대로)
        self.edit_text = QPlainTextEdit()
        self.edit_text.setPlaceholderText("이 칸에 넣을 한글 (줄을 바꾸면 그 자리에서 줄을 바꿉니다)")
        self.edit_text.setMaximumHeight(130)  # 문단마다 영역은 [====] 줄이 더 있다
        self.edit_text.setToolTip("검수 엑셀은 바꾸지 않습니다. 저장하면 이 파일의 한글 넣기에 쓰고, 검수 엑셀을 다시 만들면 들어갑니다.\n"
                                  "그 뒤 검수 엑셀에서 같은 칸을 고치면 엑셀 쪽을 씁니다.")
        self.mark_hint = grey_note("")  # [====] 안내 (_show_mark_hint)
        self.mark_hint.setWordWrap(True)
        self.lost_hint = grey_note("")  # 고쳐 두었지만 쓰이지 않는 번역
        self.lost_hint.setWordWrap(True)
        self.lost_btn = QPushButton("앞서 고친 번역 다시 넣기")
        self.lost_btn.setToolTip("앞서 고친 번역을 번역 칸에 넣습니다. 지금 원문에 맞는지 보고 저장하세요")
        self.lost_btn.setObjectName("restore_lost_btn")  # 클릭 기록 이름
        self.lost_btn.setProperty(ui_codes.LAST, True)  # 있다 없다 하는 단추: 다른 버튼 코드를 밀지 않게 맨 뒤에 센다
        self.lost_btn.clicked.connect(self._restore_lost)
        self.lost_box = QWidget()
        ll = QVBoxLayout(self.lost_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.lost_hint)
        ll.addWidget(self.lost_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.edit_font = QComboBox()
        self.edit_font.setToolTip("이 카드의 이 영역만 쓸 글꼴. 다른 카드는 글꼴 창에서 고른 영역 글꼴 그대로입니다.")
        self.erase_mode = QComboBox()
        self.erase_mode.setToolTip("이 카드의 고른 영역만 다른 방식으로 지웁니다. 다른 카드는 영역 설정대로입니다.")
        # 글자 크기·정렬: 이 카드만 (맨 아래 값 = 글꼴 창의 영역 설정대로)
        self.edit_size = SizeSpinBox()
        self.edit_size.setRange(45, 200)  # 맨 아래(45) = 영역 설정대로, 크게·작게는 영역 크기에서 5씩
        self.edit_size.setSingleStep(5)
        self.edit_size.setSuffix(" %")
        self.edit_size.setMinimumWidth(190)  # ‘영역 설정대로 (100 %)’가 잘리지 않게
        self.edit_size.setToolTip("원본 글자 크기 대비 배율 (이 카드의 이 영역만). 맨 아래로 내리면 글꼴 창의 영역 설정대로입니다.\n"
                                  "한글 넣기는 이 크기로 시작해, 칸에 넘치면 조금씩 줄입니다.")
        self.edit_align = QComboBox()
        self.edit_align.setToolTip("이 카드의 이 영역만 한글을 놓는 방법")
        # 긴 항목(‘영역 설정대로 (…)’)이 오른쪽 칸 폭을 넘지 않게 (잘린 글은 펼치면 다 보인다)
        for c in (self.edit_font, self.erase_mode, self.edit_align):
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(8)

    def _build_position_rows(self) -> tuple[QHBoxLayout, QHBoxLayout]:
        """글자 위치(옮기기 단추)·글자 크기/정렬 줄. (위치 줄, 크기 줄)을 돌려준다."""
        # 글자 위치: 이 카드의 이 영역 한글을 통째로 옮긴다 (pt, 오른쪽·아래가 +)
        self.off_x, self.off_y = QDoubleSpinBox(), QDoubleSpinBox()
        for sb, axis in ((self.off_x, "가로 (오른쪽 +)"), (self.off_y, "세로 (아래 +)")):
            sb.setRange(-200.0, 200.0)
            sb.setSingleStep(0.5)
            sb.setDecimals(1)
            sb.setSuffix(" pt")
            sb.setMaximumWidth(84)
            sb.setToolTip(f"이 카드의 이 영역 한글을 {axis}으로 옮깁니다. 0이면 원래 자리. 저장하면 다시 넣습니다.")
            sb.valueChanged.connect(lambda _v: self._offset_moved())
        # 위치를 바꾸면 잠깐 뒤 미리 보기를 다시 그린다 (누를 때마다 바로 보이게. 연달아 누르면 마지막에 한 번)
        self._offset_timer = QTimer(self)
        self._offset_timer.setSingleShot(True)
        self._offset_timer.setInterval(250)
        self._offset_timer.timeout.connect(self._offset_preview)
        orow = QHBoxLayout()
        orow.setSpacing(4)
        self.nudge_btns = []  # 만드는 순서 ← → ↑ ↓ 그대로 (버튼 코드 9A-06~09)
        for txt, dx, dy, tip in (("←", -1, 0, "왼쪽으로 1pt"), ("→", 1, 0, "오른쪽으로 1pt"),
                                 ("↑", 0, -1, "위로 1pt"), ("↓", 0, 1, "아래로 1pt")):
            b = QPushButton(txt)
            b.setFixedWidth(32)
            b.setStyleSheet("QPushButton { padding: 2px 0px; }")  # 테마 여백(좌우 16px)이면 화살표가 잘려 안 보인다
            b.setAutoDefault(False)
            b.setToolTip(tip + " (Shift를 누른 채면 5pt)")
            b.clicked.connect(lambda _c=False, a=dx, c=dy: self.nudge_text(a, c))
            self.nudge_btns.append(b)
        left, right, up, down = self.nudge_btns
        # 놓는 자리: ← 가로 →  ↑ 세로 ↓ (가로 칸은 좌우 단추 사이, 세로 칸은 위아래 단추 사이)
        for w in (left, self.off_x, right):
            orow.addWidget(w)
        orow.addSpacing(10)
        for w in (up, self.off_y, down):
            orow.addWidget(w)
        self.off_zero = QPushButton("원래 자리")
        self.off_zero.setAutoDefault(False)
        self.off_zero.setToolTip("옮긴 것을 0으로 (저장하면 원래 자리에 다시 넣습니다)")
        self.off_zero.clicked.connect(lambda: (self.off_x.setValue(0.0), self.off_y.setValue(0.0)))
        orow.addWidget(self.off_zero)
        orow.addStretch(1)
        srow = QHBoxLayout()
        srow.addWidget(self.edit_size)
        srow.addSpacing(16)
        srow.addWidget(QLabel("정렬"))
        srow.addWidget(self.edit_align, 1)
        return orow, srow

    def _build_paragraph_box(self) -> None:
        """문단마다 글꼴 (‘문단마다’ 영역만): 번역을 고치면 문단 목록도 바뀐다."""
        # 문단마다 글꼴 (‘문단마다’ 영역만): 번역을 고치면 문단 목록도 바뀐다
        self.para_box = QWidget()
        self.para_form = QFormLayout(self.para_box)
        self.para_form.setContentsMargins(0, 0, 0, 0)
        # 문단 이름(최대 28자)을 글꼴 칸 위 줄에: 옆에 두면 오른쪽 칸 폭(RIGHT_W)을 넘어 번역 칸까지 화면 밖으로 밀렸다
        self.para_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self._para_combos: list[QComboBox] = []
        self._para_picks: dict = {}
        self._fonts: list[tuple[str, str]] | None = None  # (파일, 이름): 창에서 한 번만 만든다
        self._para_timer = QTimer(self)
        self._para_timer.setSingleShot(True)
        self._para_timer.setInterval(400)
        self._para_timer.timeout.connect(self._rebuild_paragraphs)

    def _build_edit_form(self, orow: QHBoxLayout, srow: QHBoxLayout) -> QFormLayout:
        """고치기 입력란을 줄마다 묶은 폼."""
        form = QFormLayout()
        form.addRow("번역", self.edit_text)
        form.addRow("", self.mark_hint)
        form.addRow("", self.lost_box)
        form.addRow("글꼴", self.edit_font)
        self.para_label = QLabel("문단 글꼴")
        self.para_label.setToolTip("문단은 번역 칸의 [====] 줄로 나뉩니다. 줄을 넣거나 빼거나 옮기면 문단 목록이 바로 바뀌고, "
                                   "저장하면 이 카드의 한글 넣기에 그 나눔을 씁니다 ([====]는 번역 글에 들어가지 않음).")
        form.addRow(self.para_label, self.para_box)
        form.addRow("글자 크기", srow)
        form.addRow("위치", orow)
        form.addRow("지우기", self.erase_mode)
        return form

    def _build_erase_box(self, form: QFormLayout) -> None:
        """고치기 단추 줄과 ‘이 카드의 이 영역 고치기’ 상자."""
        self.preview_btn = QPushButton("미리 보기")
        self.preview_btn.setToolTip("저장하기 전에 이 칸을 한글 넣기와 똑같이 그려 봅니다 (지우기 방식 바꾼 것은 저장해야 보입니다)")
        self.preview_btn.clicked.connect(lambda: self.preview_edit())
        self.reset_btn = QPushButton("원래대로")
        self.reset_btn.setToolTip("번역은 검수 엑셀(없으면 초벌 번역) 그대로, 글꼴·문단 글꼴·크기·정렬·지우기는 영역 설정대로 돌려 놓습니다 (저장해야 반영)")
        self.reset_btn.clicked.connect(self.reset_edit)
        self.redo_btn = QPushButton("저장하고 다시 넣기")
        make_big_primary(self.redo_btn)
        self.redo_btn.setToolTip("고친 번역·글꼴·크기·정렬·위치·지우기 방식을 저장하고 이 파일에 한글을 다시 넣습니다 (Ctrl+Enter는 넣은 뒤 다음 문제 쪽으로도 갑니다)")
        self.redo_btn.clicked.connect(self.save_edit)
        self.keep_btn = QPushButton(KEEP_LABEL)
        self.keep_btn.setToolTip("이 칸은 글자 없이 아이콘만 있다: 번역하지 않고 글자 지우기·한글 넣기도 하지 않아 원본 그대로 둡니다.\n"
                                 "다시 누르면 되돌립니다 (② 원문 확인의 같은 버튼과 같음).")
        self.keep_btn.setAutoDefault(False)
        self.keep_btn.clicked.connect(self.toggle_keep_original)
        erow = QHBoxLayout()
        erow.setSpacing(4)
        erow.addWidget(self.keep_btn)
        erow.addWidget(self.reset_btn)
        erow.addWidget(self.preview_btn)
        erow.addStretch(1)
        self.edit_note = grey_note("")
        self.edit_note.setWordWrap(True)
        self.erase_hint = grey_note("")
        self.erase_hint.setWordWrap(True)
        self.erase_hint.setTextFormat(Qt.TextFormat.RichText)
        self.erase_box = QWidget()
        egl = QVBoxLayout(self.erase_box)
        egl.setContentsMargins(10, 8, 10, 8)
        egl.setSpacing(6)
        self.erase_title = QLabel("<b>이 카드의 이 영역 고치기</b>")
        egl.addWidget(self.erase_title)
        self.region_note = QLabel()  # 고른 영역의 문제·알림 (카드 전체일 때는 erase_hint에 쪽의 문제 목록)
        self.region_note.setWordWrap(True)
        self.region_note.setTextFormat(Qt.TextFormat.RichText)
        self.region_note.hide()
        egl.addWidget(self.region_note)
        egl.addWidget(self.erase_hint)
        self.edit_form = QWidget()
        fl = QVBoxLayout(self.edit_form)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.addLayout(form)
        fl.addLayout(erow)
        fl.addWidget(self.edit_note)
        egl.addWidget(self.edit_form)
        egl.addStretch(1)

    def _init_edit_state(self) -> None:
        """고치는 칸 상태와 ‘저장 안 한 고침’ 표시 신호."""
        self._edit = None  # 고치는 칸: {"page", "region", "info", "erase", "erase_ok"}
        self._pv_gen = 0  # 미리 보기 요청 번호 (새 요청·창 닫기마다 올려 옛 결과를 버린다)
        self._pv_busy = False  # 미리 보기 작업이 도는 중 (한 번에 하나)
        self._pv_pending = None  # 도는 사이 온 새 요청: None(없음) 또는 (silent, 요청한 칸)
        self._sel = (-1, -1)  # 저장 안 한 고침이 있을 때 되돌릴 (쪽 줄, 영역 줄)
        self.edit_text.textChanged.connect(self._mark_dirty)
        self.edit_text.textChanged.connect(lambda: self._para_timer.start())
        self.edit_font.currentIndexChanged.connect(lambda _i: self._mark_dirty())
        self.erase_mode.currentIndexChanged.connect(lambda _i: self._mark_dirty())
        self.edit_size.valueChanged.connect(lambda _v: self._mark_dirty())
        self.edit_align.currentIndexChanged.connect(lambda _i: self._mark_dirty())

    # 배치 (카드 보기와 같은 틀, work_layout):
    #   머리: 파일·쪽 제목 · 상태 칩 · 진행 · 알림 · (PDF 열기 · 배열 이미지 · 고친 PDF · 폴더 열기 · 닫기)
    #   왼쪽(어디): 파일 · 문제 있는 쪽만 · 쪽 목록 · 이 쪽 영역 · 이동 단추
    #   가운데(무엇): 고른 영역 이름 · 원본 | 결과 그림 (크게) · 안내
    #   오른쪽(어떻게): 이 카드의 이 영역 고치기 (영역을 안 고르면 이 쪽의 문제) · 큰 ‘저장하고 다시 넣기’
    # 버튼 코드는 예전 순서(PDF 열기 · 배열 이미지 · 고친 PDF · 고친 이미지 · 폴더 열기 · 위치 ←→↑↓ · 원래 자리 · 원본 그대로 ·
    # 원래대로 · 미리 보기 · 저장하고 다시 넣기 · 문제 있는 쪽만 · 닫기)대로 붙이고, 이동 단추는 맨 뒤에 붙인다.
    def _build_layout(self, header_btns: tuple) -> None:
        close = QPushButton("닫기")
        close.setObjectName("close_btn")  # 클릭 기록 이름
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        self.title = page_title("결과 보기", 14)
        self.state_chip = QLabel()
        self.state_chip.hide()
        self.flash_label = FlashLabel()
        self.region_head = QLabel()
        self.region_head.setStyleSheet("font-size: 15px; font-weight: 600; color: #1D1D1F;")
        right = QScrollArea()
        right.setObjectName("panel")
        right.setStyleSheet("QScrollArea#panel { background: white; border: 1px solid #E5E5EA; border-radius: 10px; }"
                            "QScrollArea#panel > QWidget > QWidget { background: white; }")
        right.setWidgetResizable(True)
        right.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right.setWidget(self.erase_box)
        right.setFixedWidth(RIGHT_W)
        self.redo_hint = shortcut_hint("Ctrl+Enter 저장하고 다음 문제 쪽 · " + NAV_HINT)
        pages_title, regions_title = QLabel("<b>쪽</b>"), QLabel("<b>이 쪽 영역</b>")
        body = QWidget()
        adopt(body, (self.run, self.info, *header_btns, self.region_head, self.layout_btn, self.scroll, self.footer, right, self.redo_btn,
                     self.redo_hint, self.only, pages_title, self.pages, regions_title, self.regions, close, self.title,
                     self.state_chip, self.flash_label))
        self.nav = NavBox(self, NAV_SPEC, self._nav_go, self.flash_label, NO_TARGET)
        nav_w = QWidget()
        nav_w.setLayout(self.nav.grid)
        # 큰 ‘저장하고 다시 넣기’ 밑의 ‘문제 쪽 ▶▶’ (왼쪽 이동 단추와 같은 동작). 버튼 코드는 맨 뒤
        self.next_bad_btn = QPushButton("문제 쪽 ▶▶")
        self.next_bad_btn.setObjectName("next_bad_btn")
        self.next_bad_btn.setAutoDefault(False)
        self.next_bad_btn.setToolTip("뒤쪽에서 문제 있는 쪽으로 (Alt+Shift+→). 저장은 하지 않습니다")
        self.next_bad_btn.clicked.connect(lambda _c=False: self.nav.go("next_bad"))
        adopt(body, (nav_w, self.next_bad_btn))
        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(self.title)
        header.addWidget(self.state_chip)
        header.addWidget(self.info)
        header.addWidget(self.flash_label, 1)
        for b in header_btns:
            header.addWidget(b)
        for w in (self.run, self.only, self.pages, self.regions, nav_w):
            w.setFixedWidth(LEFT_W)
        ll = QVBoxLayout()
        ll.setSpacing(6)
        ll.addWidget(self.run)
        ll.addWidget(self.only)
        ll.addWidget(pages_title)
        ll.addWidget(self.pages, 1)
        ll.addWidget(regions_title)
        ll.addWidget(self.regions)
        ll.addWidget(nav_w)
        cl = QVBoxLayout()
        cl.setSpacing(6)
        head_row = QHBoxLayout()
        head_row.addWidget(self.region_head, 1)
        head_row.addWidget(self.layout_btn)
        cl.addLayout(head_row)
        cl.addWidget(self.scroll, 1)
        cl.addWidget(self.footer)
        rl = QVBoxLayout()
        rl.setSpacing(6)
        rl.addWidget(right, 1)
        rl.addWidget(self.redo_btn)
        rl.addWidget(self.next_bad_btn)
        rl.addWidget(self.redo_hint)
        rl.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)  # 닫기는 모든 창에서 오른쪽 아래
        main = QHBoxLayout()
        main.setSpacing(12)
        main.addLayout(ll)
        main.addLayout(cl, 1)
        main.addLayout(rl)
        bl = QVBoxLayout(body)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(8)
        bl.addLayout(header)
        bl.addLayout(main, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(body)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, activated=lambda: self.save_edit(advance=True))

    def _build_footer(self) -> None:
        """그림 밑 안내 글 (self.footer)."""
        self.footer = grey_note("")
        self.footer.setWordWrap(True)

    # ---- 이동 (단추·단축키)
    def _nav_go(self, kind: str) -> bool:
        """이전·다음 쪽, 이전·다음 문제 쪽. 갈 곳이 없으면 False (NavBox가 알리고 소리를 낸다)."""
        i, n = self.pages.currentRow(), len(self.items)
        if kind in ("prev", "next"):
            j = i + (1 if kind == "next" else -1)
            if i < 0 or not 0 <= j < n:
                return False
            self.pages.setCurrentRow(j)
            return True
        order = range(i + 1, n) if kind == "next_bad" else range(i - 1, -1, -1)
        j = next((k for k in order if self.problems(self.items[k]["status"])), None)
        if j is None:
            return False
        self.pages.setCurrentRow(j)
        return True

    def _show_state(self, p: dict | None) -> None:
        """머리: ‘파일 · n쪽’과 상태 칩 (문제 있음 = 주황, 알림만 = 회색, 없음 = 연두)."""
        if p is None:
            self.title.setText("결과 보기")
            self.state_chip.hide()
            return
        self.title.setText(f"{self.run.currentText()} · {p['page']}쪽")
        bad = self.problems(p["status"])
        text, bg = (("문제 있음", "#F4B183") if bad else ("알림 있음", "#E5E5EA") if p["status"] else ("문제 없음", "#D9EAD3"))
        self.state_chip.setText(text)
        self.state_chip.setStyleSheet(chip_qss(bg))
        self.state_chip.setToolTip(status_text(p["status"]))
        self.state_chip.show()

    def _region_problem_html(self, r: dict) -> str:
        """영역 하나의 문제(주황)나 알림(회색) 글. 없으면 빈 글."""
        bits = [status_text(r["status"])] if r["status"] else []
        if r.get("overflow"):
            bits.append(f"빠진 글자 «{r['overflow'][:60]}{'…' if len(r['overflow']) > 60 else ''}»")
        if r["errors"]:
            bits.append("; ".join(r["errors"])[:100])
        if not bits:
            return ""
        color = "#B35C00" if self.problems(r["status"]) or r.get("overflow") else "#6E6E73"
        return f'<span style="color:{color}">{_html.escape(" · ".join(bits))}</span>'

    def _page_problems_html(self, p: dict) -> str:
        """영역을 고르지 않았을 때 오른쪽 칸: 이 쪽의 영역별 문제 목록."""
        notes = [(r["name"], self._region_problem_html(r)) for r in p["regions"]]
        rows = [f"<li><b>{_html.escape(name)}</b> — {note}</li>" for name, note in notes if note]
        head = "<b>이 쪽의 문제</b>"
        body = f"<ul style='margin-left:-20px'>{''.join(rows)}</ul>" if rows else "<p>이 쪽에는 문제가 없습니다.</p>"
        tail = ("<p>왼쪽 ‘이 쪽 영역’에서 영역을 고르면 그 칸의 번역·글꼴·크기·정렬·위치·지우기 방식을 여기서 고칩니다.</p>"
                if self.file_dir() is not None else "<p>시험 결과에서는 바꿀 수 없습니다.</p>")
        return head + body + tail

    def run_dir(self) -> Path:
        return Path(self.run.currentData())

    def file_dir(self) -> Path | None:
        """프로젝트 결과(translated/)를 볼 때의 파일 폴더. 시험 폴더면 None (다시 지우기 없음)."""
        d = self.run_dir()
        return d.parent if d.name == "translated" and (d.parent / "cleared").exists() else None

    @staticmethod
    def problems(st: list[str]) -> list[str]:
        return [s for s in st if s not in OK_STATUS]

    def reload(self):
        self.sheet_btn.setVisible(bool(self.sheet_images()))  # 배열 이미지로 넣은 파일만
        fd = self.file_dir()
        self.import_btn.setVisible(fd is not None and service.can_import_edited(fd))  # 시험 결과는 빼고
        self.edited_btn.setVisible(fd is not None and bool(service.edited_sheet_images(fd)))
        allp = service.result_pages(self.run_dir())
        bad = [p["page"] for p in allp if self.problems(p["status"])]
        n_bad = len(bad)
        self.info.setText(bad_pages_text(bad, len(allp)))
        self.info.setToolTip("문제 있는 쪽: " + ", ".join(map(str, bad)) if bad else "")
        self.info.setStyleSheet("color: #B35C00; font-weight: 600;" if n_bad else "color: #6E6E73;")
        self.footer.setText(("영역을 고르면 오른쪽에서 그 칸의 번역·글꼴·크기·정렬·지우기 방식을 고치고 저장할 수 있습니다."
                             if self.file_dir() is not None
                             else "시험 결과입니다. 프로젝트의 지운 카드·한글 카드는 바뀌지 않았습니다.")
                            + (f" {self._note}" if self._note else ""))
        self.items = [p for p in allp if self.problems(p["status"])] if self.only.isChecked() else allp
        self.pages.clear()
        for p in self.items:
            it = QListWidgetItem(f"{p['page']}쪽" + (f" · {status_text(p['status'])}" if p["status"] else ""))
            if self.problems(p["status"]):
                it.setBackground(QColor("#F4B183"))
            elif p["status"]:  # 알림만 있는 쪽: 배경 없이 회색 글자
                it.setForeground(QColor("#666"))
            self.pages.addItem(it)
        if self.items:
            self.pages.setCurrentRow(0)
        else:
            self.image.setText("보여 줄 쪽이 없습니다")
            self.regions.clear()
            self._show_state(None)
            self.region_head.setText("")

    def current(self) -> dict | None:
        r = self.pages.currentRow()
        return self.items[r] if 0 <= r < len(self.items) else None

    def eventFilter(self, obj: QObject, ev: QEvent) -> bool:
        if obj is self.scroll.viewport() and ev.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self._refit)
        if obj is self.scroll.viewport() and ev.type() == QEvent.Type.Wheel:
            self._wheel(ev.angleDelta().y())
            return True
        return super().eventFilter(obj, ev)

    def _wheel(self, dy: int):
        """그림 위에서 휠: 아래로 굴리면 다음 쪽, 위로 굴리면 이전 쪽 (터치패드의 작은 값은 모아서 한 칸)."""
        self._wheel_acc = getattr(self, "_wheel_acc", 0) + dy
        step = 0
        while abs(self._wheel_acc) >= 120:
            step += -1 if self._wheel_acc > 0 else 1
            self._wheel_acc -= 120 if self._wheel_acc > 0 else -120
        if step and self.items:
            row = max(0, min(len(self.items) - 1, self.pages.currentRow() + step))
            self.pages.setCurrentRow(row)

    def showEvent(self, ev):
        super().showEvent(ev)
        QTimer.singleShot(0, self._refit)

    def _refit(self):
        try:
            if self._img_path is None and self._raw_pm is not None:  # 저장 전 미리 보기: 파일이 없으니 그 그림을 다시 맞춘다
                self._show_compare(self._raw_pm)
            else:
                self._set_image(self._img_path)
        except RuntimeError:  # 창이 이미 닫혀 지워졌을 때
            pass

    def _set_pixmap(self, pm: QPixmap):
        """파일이 아닌 그림(저장 전 미리 보기)을 보여 준다."""
        self._img_path = None
        self._show_compare(pm)

    def _set_image(self, path: Path | None):
        self._img_path = path
        if not path:
            self._raw_pm = None
            self._sync_layout_btn()
            self.image.setPixmap(QPixmap())
            self.image.setText("비교 이미지가 없습니다")
            return
        self._show_compare(QPixmap(str(path)))

    def _layout_kind(self) -> str:
        return "card" if self.regions.currentRow() <= 0 else "region"

    def _show_compare(self, pm: QPixmap) -> None:
        """비교 그림을 지금 고른 배치(좌우·위아래)로 창에 맞춰 보여 준다 (원본보다 크게 키우지 않는다)."""
        self._raw_pm = pm
        self._sync_layout_btn()
        if self._is_stacked() and not pm.isNull():
            pm = stack_compare(pm)
        room = self._room()
        if room.width() > 50 and room.height() > 50 and (pm.width() > room.width() or pm.height() > room.height()):
            pm = pm.scaled(room, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.image.setPixmap(pm)

    def _room(self) -> QSize:
        return self.scroll.viewport().size() - QSize(10, 10)

    def _is_stacked(self) -> bool:
        """지금 그림을 위아래로 놓나: 사람이 고른 배치, 없으면 그림 모양대로."""
        chosen = self._stacked[self._layout_kind()]
        if chosen is not None:
            return chosen
        return self._raw_pm is None or self._raw_pm.isNull() or stack_fits(self._raw_pm.size(), self._room())

    def _sync_layout_btn(self) -> None:
        stacked = self._is_stacked()
        self.layout_btn.setText("좌우로 보기" if stacked else "위아래로 보기")
        self.layout_btn.setToolTip("원본과 결과를 " + ("좌우로" if stacked else "위아래로") + " 놓아 봅니다"
                                   ".\n처음에는 카드 전체를 좌우로, 영역은 모양에 맞춰 놓습니다 (세로로 긴 영역은 좌우). "
                                   "한 번 누르면 이 창을 닫을 때까지 고른 대로 둡니다 (카드 전체·영역 따로).")
        self.layout_btn.setEnabled(self._raw_pm is not None and not self._raw_pm.isNull())

    def toggle_compare_layout(self) -> None:
        """9A 비교 그림 좌우 ↔ 위아래."""
        self._stacked[self._layout_kind()] = not self._is_stacked()
        if self._raw_pm is not None:
            self._show_compare(self._raw_pm)
        else:
            self._sync_layout_btn()

    def _leave_ok(self, closing: bool = False) -> bool:
        """저장하지 않은 고침이 있으면 저장 / 버리기 / 취소를 묻는다 (기본 = 저장). 넘어가도 되면 True.
        저장은 다시 넣기가 뒤에서 도는 동안 끝나지 않으므로 칸을 옮길 때는 그 칸에 머물고, 닫을 때는 다시 넣기가
        끝나면 닫는다 (실패하면 열어 둔다)."""
        if not self._dirty():
            return True
        r = ask_save_discard(self, "저장하지 않은 고침", "이 칸에서 고친 번역·글꼴·지우기 방식을 저장하지 않았습니다.")
        if r == "discard":
            self._edit = None
            return True
        if r == "save":
            self.save_edit(close_after=closing)  # 저장은 바로 하고 다시 넣기는 뒤에서 돈다. 실패하면 _edit이 남는다
        pr, rr = self._sel
        for w, row in ((self.pages, pr), (self.regions, rr)):
            w.blockSignals(True)
            w.setCurrentRow(row)
            w.blockSignals(False)
        return False

    def done(self, r):  # noqa: D102 - QDialog
        """닫기·Esc·X: 저장 안 한 고침이 있으면 묻는다 (저장 / 버리기 / 취소). 닫을 때 타이머를 멈춘다."""
        if not self._leave_ok(closing=True):
            return
        self._pv_gen += 1  # 그리는 중이던 미리 보기는 버리고 뒤에 기다리던 요청도 없앤다
        self._pv_pending = None
        for t in (self._offset_timer, self._para_timer):
            t.stop()
        super().done(r)

    def _show_page(self):
        if not self._leave_ok():
            return
        p = self.current()
        if p is None:
            return
        self.regions.blockSignals(True)
        self.regions.clear()
        self.regions.addItem("카드 전체")
        fd = self.file_dir()
        self._erase_info = service.card_erase_info(fd, p["page"]) if fd else {}
        for r in p["regions"]:
            text = f"{r['name']}" + (f" · {status_text(r['status'])}" if r["status"] else "")
            ei = self._erase_info.get(r["name"]) or {}
            if ei.get("mode"):
                text += f" · 지우기: {dict(erase_modes())[ei['mode']]}"
            elif ei.get("needs_choice"):
                text += " · 그림 배경: 지우기 방식 확인"
            if r.get("overflow"):  # 넣지 못해 카드에서 빠진 글자: 빨간 글자로 바로 보이게
                text += f" — 빠진 글자: «{r['overflow'][:80]}{'…' if len(r['overflow']) > 80 else ''}»"
            if r["errors"]:
                text += f" — {'; '.join(r['errors'])[:120]}"
            it = QListWidgetItem(text)
            if r.get("overflow"):
                it.setForeground(QColor("#D70015"))
                it.setToolTip("카드에 들어가지 못한 글자: " + r["overflow"] +
                              "\n영역이 글자 상자에 맞는지(영역 지정의 미리보기), 번역을 줄일 수 있는지 확인하세요")
            if self.problems(r["status"]):
                it.setBackground(QColor("#F4B183"))
            elif not ei.get("mode") and ei.get("needs_choice"):
                it.setBackground(QColor("#FFE066"))
            self.regions.addItem(it)
        self.regions.setCurrentRow(0)
        self.regions.blockSignals(False)
        self._set_image(p["card_png"])  # ‘카드 전체’를 고른 뒤에: 먼저 그리면 앞 카드에서 보던 영역의 배치(위아래)를 따른다
        fit_list_rows(self.regions, 2, 8)
        self._show_state(p)
        self.region_head.setText("카드 전체")
        self._sync_erase()

    def _region_name(self) -> str | None:
        p, r = self.current(), self.regions.currentRow() - 1
        return p["regions"][r]["name"] if p and 0 <= r < len(p["regions"]) else None

    def _sync_erase(self):
        """고른 칸의 지금 값(번역·글꼴·지우기 방식)을 고치기 칸에 채운다."""
        p, name, fd = self.current(), self._region_name(), self.file_dir()
        ei = (getattr(self, "_erase_info", {}) or {}).get(name) if name else None
        self._edit = None
        note = self._region_problem_html(p["regions"][self.regions.currentRow() - 1]) if name else ""
        self.region_note.setText(f"<b>이 영역의 문제</b> — {note}" if "#B35C00" in note else f"<b>알림</b> — {note}" if note else "")
        self.region_note.setVisible(bool(note))
        info = None
        if p and name and fd:
            try:
                info = service.card_edit_info(fd, p["page"], name)
            except Exception as e:  # noqa: BLE001 - 고치기는 못 해도 보기는 된다
                self.erase_hint.setText(f"이 칸의 번역을 읽지 못했습니다: {e}")
        ok = info is not None
        kept = bool(ok and info.get("keep_original"))
        partial = int(info.get("keep_partial") or 0) if ok else 0  # 아이콘 문단만 원본 그대로 (남은 문단은 고칠 수 있다)
        self.keep_btn.setText(KEEP_UNDO_LABEL if kept or partial else KEEP_LABEL)
        self.keep_btn.setToolTip("이 칸은 아이콘이 있는 문단만 원본 그대로 둡니다 (카드 보기에서 정함). 번역 칸에는 다른 문단만 "
                                 "있고, 누르면 풀어서 칸 전체를 다시 한글화합니다." if partial else "")
        self.keep_btn.setEnabled(bool(ok and info.get("can_keep", True)))
        for w in (self.edit_text, self.edit_font, self.edit_size, self.edit_align):
            w.setEnabled(not kept)  # 원본 그대로인 칸은 한글을 넣지 않으므로 고칠 것이 없다
        self.edit_form.setVisible(ok)
        self.erase_hint.setVisible(not ok)
        self._sel = (self.pages.currentRow(), self.regions.currentRow())
        if not ok:
            if not (p and name and fd):
                self.erase_hint.setText(self._page_problems_html(p) if p else "")
            self.erase_title.setVisible(bool(name and fd))
            self.redo_btn.setEnabled(False)
            return
        self.erase_title.setVisible(True)
        for w in (self.edit_text, self.edit_font, self.erase_mode, self.edit_size, self.edit_align):
            w.blockSignals(True)
        # 문단마다 다른 글꼴 영역: 문단이 시작하는 줄 앞에 [====] (한글 넣기가 쓰는 나눔 그대로, 고칠 수 있다)
        box0 = (service.mark_paragraphs(info["ko"], info.get("ko_paragraph_breaks"))
                if info["paragraph_mode"] else info["ko"])
        self.edit_text.setPlainText(box0)
        self.edit_size.setSpecialValueText(f"영역 설정대로 ({round(info['region_size'] * 100)} %)")
        self.edit_size.base = round(info["region_size"] * 100)
        self.edit_size.setValue(round(info["size"] * 100) if info["size"] else self.edit_size.minimum())
        self.edit_align.clear()
        ra = dict(ALIGN_TEXT).get(info["region_align"], "원문 줄을 따라감")
        self.edit_align.addItem(f"영역 설정대로 ({ra})", "")
        for k, t in ALIGN_TEXT:
            self.edit_align.addItem(t, k)
        self.edit_align.setCurrentIndex(max(0, self.edit_align.findData(info["align"])) if info["align"] else 0)
        self.edit_font.clear()
        rf = info["region_font"]
        self.edit_font.addItem(f"영역 글꼴대로 ({service.font_label(rf) if rf else '영역 설정'})", "")
        fonts = list(self._font_list())
        if info["font"] and all(f != info["font"] for f, _l in fonts):
            fonts.append((info["font"], service.font_label(info["font"])))
        for f, label in fonts:
            self.edit_font.addItem(label, f)
        self.edit_font.setCurrentIndex(max(0, self.edit_font.findData(info["font"])) if info["font"] else 0)
        self.erase_mode.clear()
        erase_ok = bool(ei) and ei.get("kind") == "text"
        if erase_ok:
            labels = dict(erase_modes())
            used = f", 이번에 쓴 방식: {labels.get(ei['used'], ei['used'])}" if ei.get("used") else ""
            self.erase_mode.addItem(f"영역 설정대로 ({labels.get(ei['default'], ei['default'])}{used})", None)
            for k, t in erase_modes():
                if k != "auto":
                    self.erase_mode.addItem(t, k)
            self.erase_mode.setCurrentIndex(max(0, self.erase_mode.findData(ei.get("mode"))) if ei.get("mode") else 0)
        self.erase_mode.setEnabled(erase_ok)
        for w in (self.edit_text, self.edit_font, self.erase_mode, self.edit_size, self.edit_align):
            w.blockSignals(False)
        try:
            off = tuple(service.card_text_offset(fd, p["page"], name))
        except Exception:  # noqa: BLE001 - 표시만
            off = (0.0, 0.0)
        for sb, v in ((self.off_x, off[0]), (self.off_y, off[1])):
            sb.blockSignals(True)
            sb.setValue(float(v))
            sb.blockSignals(False)
        text_kind = (ei or {}).get("kind", "text") == "text"  # 태그 영역은 라벨을 다시 그려 옮기면 두 번 그려질 수 있다
        for w in (self.off_x, self.off_y, self.off_zero, *self.nudge_btns):
            w.setEnabled(not kept and text_kind)
        self._edit = {"page": p["page"], "region": name, "info": info, "offset": (float(off[0]), float(off[1])),
                      "erase": self.erase_mode.currentData() if erase_ok else None, "erase_ok": erase_ok,
                      "box0": box0}
        self._para_picks = dict(info["paragraph_fonts"])
        lost = "" if kept else info.get("unused_edit") or ""
        self.lost_box.setVisible(bool(lost))
        self.lost_hint.setText("앞서 고친 번역이 있지만 그 뒤에 원문이나 번역이 바뀌어 쓰지 않습니다." if lost else "")
        self.lost_btn.setToolTip("지금 원문에 맞는지 보고 저장하세요. 앞서 고친 번역:\n" + lost if lost else "")
        self._rebuild_paragraphs(load=True)
        self._mark_dirty()

    def _restore_lost(self) -> None:
        """쓰이지 않게 된 고친 번역을 번역 칸에 넣는다 (저장은 사람이 보고 한다)."""
        info = (self._edit or {}).get("info") or {}
        if info.get("unused_edit"):
            cur = self.edit_text.textCursor()  # setPlainText와 달리 되돌리기(Ctrl+Z)가 남아, 치던 글을 잃지 않는다
            cur.select(cur.SelectionType.Document)
            cur.insertText(service.mark_paragraphs(info["unused_edit"], info.get("unused_breaks"))
                           if self._para_on() else info["unused_edit"])

    def _show_mark_hint(self) -> None:
        """번역 칸 아래의 [====] 안내: 그 줄이 있거나, 줄 가운데에서 나뉘어 [====]로 보이지 않는 문단이 있을 때만."""
        info = self._edit["info"]
        raw = self.edit_text.toPlainText()
        marks = sum(1 for ln in raw.split("\n") if ln.strip() == service.PARAGRAPH_MARK)
        text = ""
        if not self._para_on():
            if marks:
                text = ("[====]는 ‘문단마다 다른 글꼴’ 영역에서만 씁니다. 이 영역은 문단을 나누지 않으며, "
                        "저장하면 그 줄은 빠집니다.")
        else:
            if marks:
                text = "[====]: 문단 나눔 (문단마다 다른 글꼴)"
            if (info.get("ko_paragraph_breaks") is None and raw == self._edit["box0"]
                    and len(service.split_paragraphs(info["ko"])) > marks + 1):
                text += ("\n" if text else "") + ("줄 가운데의 ‘——이름’도 지금은 따로 문단입니다. 글꼴을 고르려면 그 앞에서 "
                                                  "줄을 바꾸고 [====] 줄을 넣으세요.")
        self.mark_hint.setText(text)
        self.mark_hint.setVisible(bool(text))

    # ---- 문단 글꼴 (‘문단마다’ 영역)
    def _font_list(self) -> list[tuple[str, str]]:
        if self._fonts is None:
            self._fonts = [(f["file"], f["label"]) for f in service.font_choices()]
        return self._fonts

    def _rebuild_paragraphs(self, load: bool = False):
        """번역 글의 문단마다 글꼴 칸을 다시 만든다 (고른 것은 문단 번호로 지킨다).
        load=True: 새 칸을 열 때 (앞 칸의 문단 칸 값을 이어받지 않는다)."""
        e = self._edit
        on = bool(e and e["info"]["paragraph_mode"])
        self.para_label.setVisible(on)
        self.para_box.setVisible(on)
        if not on:
            while self.para_form.rowCount():
                self.para_form.removeRow(0)
            self._para_combos = []
            return
        if not load:
            for i, cb in enumerate(self._para_combos):  # 글을 고치는 중: 지금 고른 것을 기억
                self._para_picks[i] = cb.currentData() or None
        while self.para_form.rowCount():
            self.para_form.removeRow(0)
        self._para_combos = []
        # 번역 칸의 [====]대로 (한글 넣기와 같게)
        text, br = self._box()
        paras = service.split_paragraphs(text, breaks=br)
        fonts = list(self._font_list())
        fonts += [(f, service.font_label(f)) for f in set(self._para_picks.values())
                  if f and all(f != x for x, _l in fonts)]
        for i, t in enumerate(paras):
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)  # 긴 글꼴 이름이 칸 폭을 넘지 않게 (펼치면 다 보인다)
            cb.addItem("(기준 카드 문단 설정대로)", "")
            for f, label in fonts:
                cb.addItem(label, f)
            pick = self._para_picks.get(i)
            cb.setCurrentIndex(max(0, cb.findData(pick)) if pick else 0)
            cb.setToolTip("이 카드의 이 문단만 쓸 글꼴. ‘기준 카드 문단 설정대로’는 글꼴 창에서 정한 문단 글꼴(없으면 영역 글꼴)")
            cb.currentIndexChanged.connect(lambda _i: self._mark_dirty())
            lab = QLabel(f"{i + 1}. {t[:28]}{'…' if len(t) > 28 else ''}")
            lab.setWordWrap(True)
            lab.setToolTip(t)
            self.para_form.addRow(lab, cb)
            self._para_combos.append(cb)
        self._mark_dirty()

    def _para_on(self) -> bool:
        e = getattr(self, "_edit", None)
        return bool(e and e["info"].get("paragraph_mode"))

    def _box(self) -> tuple[str, list[int] | None]:
        """[====] 줄을 뺀 번역 칸 글과 문단 나눔. 나눔은 문단마다 다른 글꼴 영역에서만 (아니면 None)."""
        text, br = service.unmark_paragraphs(self.edit_text.toPlainText())
        return text, br if self._para_on() else None

    def _breaks_changed(self) -> bool:
        """[====] 자리가 칸을 열 때(한글 넣기가 쓰던 나눔)와 달라졌나 (글은 따로 비교)."""
        if not self._para_on():
            return False
        info = self._edit["info"]
        text, br = self._box()
        return br != service.paragraph_starts(text, info.get("ko_paragraph_breaks")) \
            if text.strip() == info["ko"].strip() else True

    def _saved_paras(self) -> dict:
        """저장된 문단 글꼴 중 지금 글에 있는 문단만 (글이 짧아져 없는 문단은 비교하지 않는다)."""
        n = len(self._para_combos)
        return {i: f for i, f in ((self._edit or {}).get("info") or {}).get("paragraph_fonts", {}).items() if i < n}

    def _para_fonts(self) -> dict:
        """지금 고른 문단 글꼴 {문단 번호: 글꼴} (‘설정대로’는 빠짐)."""
        return {i: cb.currentData() for i, cb in enumerate(self._para_combos) if cb.currentData()}

    def _size_value(self) -> float | None:
        v = self.edit_size.value()
        return None if v == self.edit_size.minimum() else v / 100.0

    def _dirty(self) -> bool:
        e = getattr(self, "_edit", None)
        if not e:
            return False
        info = e["info"]
        return (self._box()[0].strip() != info["ko"].strip() or self._breaks_changed()
                or (self.edit_font.currentData() or "") != info["font"]
                or (e["erase_ok"] and self.erase_mode.currentData() != e["erase"])
                or self._size_value() != info["size"]
                or (self.edit_align.currentData() or "") != info["align"]
                or self._offset_changed()
                or (info["paragraph_mode"] and self._para_fonts() != self._saved_paras()))

    def _offset(self) -> tuple[float, float]:
        return round(self.off_x.value(), 2), round(self.off_y.value(), 2)

    def _offset_changed(self) -> bool:
        e = getattr(self, "_edit", None)
        return bool(e) and self._offset() != tuple(round(v, 2) for v in e.get("offset", (0.0, 0.0)))

    def nudge_text(self, dx: float, dy: float) -> None:
        """글자 위치 화살표: 1pt씩 (Shift를 누른 채면 5pt)."""
        from PySide6.QtWidgets import QApplication

        step = 5.0 if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
        self.off_x.setValue(self.off_x.value() + dx * step)
        self.off_y.setValue(self.off_y.value() + dy * step)

    def _offset_moved(self) -> None:
        self._mark_dirty()
        if self._edit:
            self._offset_timer.start()

    def _offset_preview(self) -> None:
        """위치 칸·화살표를 바꾼 뒤: 옮긴 자리로 미리 보기 (저장은 ‘저장하고 다시 넣기’)."""
        if self._edit and self.off_x.isEnabled():
            self.preview_edit(silent=True)  # 저절로 하는 미리 보기: 못 만들어도 창을 띄우지 않는다

    def _mark_dirty(self):
        e = self._edit
        if not e:
            return
        self._show_mark_hint()
        bits = []
        if e["info"]["edited"]:
            bits.append("번역: 결과 보기에서 고친 것")
        if e["info"]["font"]:
            bits.append("글꼴: 이 카드만 따로")
        if e["info"]["size"] or e["info"]["align"]:
            bits.append("크기·정렬: 이 카드만 따로")
        if e["info"]["paragraph_fonts"]:
            bits.append("문단 글꼴: 이 카드만 따로")
        if any(e.get("offset", (0.0, 0.0))):
            bits.append("위치: 옮김")
        if self._dirty():
            bits.append("저장하지 않은 고침 있음")
        self.edit_note.setText(" · ".join(bits))
        self.redo_btn.setEnabled(self._dirty())

    def reset_edit(self):
        e = self._edit
        if not e:
            return
        # 미리 보기를 보는 중이거나 그리는 중(또는 기다리는 중)이면 되돌린 값으로 다시 그린다. 그리던 옛 결과는 버린다
        previewing = (self._img_path is None and self._raw_pm is not None) or self._pv_busy or self._pv_pending is not None
        self._pv_gen += 1
        base = e["info"]["base"]
        self.edit_text.setPlainText(service.mark_paragraphs(base, e["info"].get("base_paragraph_breaks"))
                                    if self._para_on() else base)
        self.edit_font.setCurrentIndex(0)
        self.edit_size.setValue(self.edit_size.minimum())
        self.edit_align.setCurrentIndex(0)
        self._para_picks = {}
        for cb in self._para_combos:
            cb.setCurrentIndex(0)
        if e["erase_ok"]:
            self.erase_mode.setCurrentIndex(0)
        self.off_x.setValue(0.0)
        self.off_y.setValue(0.0)
        # 미리 보기를 보던 중이면 그림도 되돌린 값으로 (위치를 옮겼으면 _offset_timer가 곧 다시 그린다)
        if previewing and not self._offset_timer.isActive():
            self.preview_edit(silent=True)

    def preview_edit(self, silent: bool = False):
        """저장 전 미리 보기. silent: 위치를 옮길 때 저절로 하는 미리 보기 — 못 만들면 알림 창 대신 아래 글로만 알린다."""
        if not (self._edit and self.file_dir()):
            return
        self._pv_gen += 1  # 늦게 온 옛 결과는 버린다
        if self._pv_busy:  # 한 번에 하나만 그린다 (글꼴 캐시를 두 스레드가 함께 쓰지 않게): 끝나면 최신 입력으로 한 번 더
            if self._pv_pending is not None and self._pv_pending[1] is self._edit:
                silent = self._pv_pending[0] and silent  # 단추로 한 요청이 섞이면 알림 창도 그대로
            self._pv_pending = (silent, self._edit)  # 어느 칸의 요청인지도: 그 사이 칸을 옮기면 버린다
            return
        self.edit_note.setText("미리 보기를 그리는 중…")
        self._pv_launch(silent)

    def _pv_launch(self, silent: bool) -> None:
        e, fd = self._edit, self.file_dir()
        if not (e and fd):
            return
        try:  # 입력은 화면 스레드에서 모두 모은다 (작업 스레드는 위젯을 만지지 않는다)
            text, br = self._box()  # [====]는 그리지 않고 나눔으로
            args = (fd, e["page"], e["region"], text, self.edit_font.currentData() or None, self._size_value(),
                    self.edit_align.currentData() or "",
                    self._para_fonts() if e["info"]["paragraph_mode"] else None)
            kwargs = {"offset": self._offset(), "paragraph_breaks": br, "compare": True}
        except Exception as ex:  # noqa: BLE001
            self._preview_failed(silent, ex)
            return
        gen = self._pv_gen
        self._pv_busy = True
        job = worker.Job(service.card_preview, *args, with_progress=False, chime=False, quiet=True, **kwargs)
        job.signals.done.connect(lambda png, g=gen, ed=e, s=silent: self._preview_done(g, ed, s, png))
        job.signals.failed.connect(lambda m, g=gen, ed=e, s=silent: self._preview_done(g, ed, s, None, m))
        worker.start(job)

    def _preview_failed(self, silent: bool, why) -> None:
        if silent:
            self.edit_note.setText(f"미리 보기를 만들지 못했습니다: {why}")
        else:
            show_error(self, "미리 보기를 만들지 못했습니다", why)

    def _preview_done(self, gen: int, e: dict, silent: bool, png, error: str | None = None) -> None:
        """작업 스레드에서 그린 미리 보기가 왔다. 그 사이 새 요청이 있었거나 칸·쪽을 옮겼거나 창을 닫았으면 버린다."""
        try:
            self._pv_busy = False
            if self._pv_pending is not None:  # 그리는 사이 새 요청이 왔다: 이 결과는 버리고 최신 입력으로 한 번 더
                (silent_next, asked), self._pv_pending = self._pv_pending, None
                if asked is self._edit:  # 다른 칸으로 옮겼으면 그 칸에 묻지 않은 미리 보기를 그리지 않는다
                    self._pv_launch(silent_next)
                return
            if gen != self._pv_gen or self._edit is not e:
                return
            if error is not None:
                self._preview_failed(silent, error.split("\n\n", 1)[0])
                return
            if not png:
                why = "이 칸은 그려 볼 수 없습니다 (번역이 비었거나 지운 결과가 없음)."
                if silent:
                    self.edit_note.setText(f"미리 보기를 만들지 못했습니다: {why}")
                else:
                    show_problem(self, "미리 보기를 만들지 못했습니다", why)
                return
            pm = QPixmap()
            pm.loadFromData(png, "PNG")
            self._set_pixmap(pm)
            self.edit_note.setText("위 그림은 원본 | 저장 전 미리 보기입니다 (지우기 방식을 바꾼 것은 저장해야 보입니다)")
        except RuntimeError:  # 창이 이미 닫혀 지워짐 (Internal C++ object already deleted)
            return

    def _advance_to_next_problem(self, page: int) -> None:
        """다시 넣은 뒤: page 뒤쪽에서 문제 있는 첫 쪽으로 (없으면 알린다). ‘문제 쪽만’ 보기에서 고친 쪽이 빠져도 맞게 센다."""
        j = next((k for k, it in enumerate(self.items) if it["page"] > page and self.problems(it["status"])), None)
        if j is None:
            self.flash_label.flash(NO_TARGET["next_bad"], "warn")
            return
        self.pages.setCurrentRow(j)

    def save_edit(self, advance: bool = False, close_after: bool = False):
        """고친 번역·글꼴·지우기 방식을 저장하고 이 파일에 다시 넣는다 (지우기 방식을 바꿨을 때만 다시 지운다).
        advance(Ctrl+Enter): 다시 넣기가 끝나면 다음 문제 쪽으로 간다 (단추 ‘저장하고 다시 넣기’는 그 쪽에 머문다)."""
        advance = advance is True  # 단추의 clicked(checked) 값이 들어와도 머문다
        e, fd = self._edit, self.file_dir()
        if not (e and fd and self._dirty()):
            return
        page, region = e["page"], e["region"]
        text, br = self._box()  # [====] 줄은 번역에 남기지 않는다 (문단 나눔으로 따로 저장)
        erase_changed = bool(e["erase_ok"] and self.erase_mode.currentData() != e["erase"])
        try:
            info = e["info"]
            paras = self._para_fonts() if info["paragraph_mode"] else None
            text_changed = text.strip() != info["ko"].strip()
            service.save_card_edit(fd, page, region,
                                   text=text if text_changed else None,
                                   paragraph_breaks=br if br is not None and (text_changed or self._breaks_changed())
                                   else None,
                                   font=self.edit_font.currentData() or None,
                                   set_font=(self.edit_font.currentData() or "") != info["font"],
                                   size=self._size_value(), set_size=self._size_value() != info["size"],
                                   align=self.edit_align.currentData() or "",
                                   set_align=(self.edit_align.currentData() or "") != info["align"],
                                   paragraph_fonts=paras if paras is not None and paras != self._saved_paras()
                                   else None)
            if erase_changed:
                service.set_card_erase_mode(fd, page, region, self.erase_mode.currentData())
            if self._offset_changed():
                service.set_card_text_offset(fd, page, region, *self._offset())
        except Exception as ex:  # noqa: BLE001
            show_error(self, "저장하지 못했습니다", ex)
            return
        self._edit = None

        def done(res):
            if res.state != "done":
                show_problem(self, "다시 넣지 못했습니다", res.error or ("" if res.blocking else res.state),
                             items=None if res.error else res.blocking)
            row = next((i for i, it in enumerate(self.items) if it["page"] == page), 0)
            self.reload()
            self.pages.setCurrentRow(min(row, max(0, len(self.items) - 1)))
            names = [x["name"] for x in (self.current() or {}).get("regions", [])]
            if region in names:
                self.regions.setCurrentRow(names.index(region) + 1)
            if advance and res.state == "done":
                self._advance_to_next_problem(page)
            if close_after and res.state == "done":
                self.accept()  # 취소·실패면 이 줄에 오지 않거나 열어 둔다

        job = worker.Job(service.redo_file if erase_changed else service.recompose_file, fd)
        bg_erase.run_exclusive(self, "다시 지우고 한글 넣기" if erase_changed else "한글 다시 넣기", job, done,
                               lambda m: show_failure(self, "다시 넣지 못했습니다", m))

    redo_card = save_edit  # 예전 이름

    def toggle_keep_original(self):
        """‘아이콘만 있음 — 원본 그대로’: 이 칸을 번역·지우기·한글 넣기에서 빼고 원본 그대로 둔다 (다시 누르면 되돌림).
        바꾸면 이 파일을 다시 지우고 한글을 다시 넣는다."""
        e, fd = self._edit, self.file_dir()
        if not (e and fd):
            return
        if not self._leave_ok():  # 저장 안 한 고침이 있으면 먼저 묻는다
            return
        page, region = e["page"], e["region"]
        keep = not (e["info"].get("keep_original") or e["info"].get("keep_partial"))  # 아이콘 문단만이면 풀기
        try:
            service.set_cell_keep_original(fd, page, region, keep)  # 끄면 ‘아이콘 아님’이 된 자리도 되돌린다
        except Exception as ex:  # noqa: BLE001
            show_error(self, "바꾸지 못했습니다", ex)
            return
        self._edit = None

        def done(res):
            if res.state != "done":
                show_problem(self, "다시 넣지 못했습니다", res.error or ("" if res.blocking else res.state),
                             items=None if res.error else res.blocking)
            row = next((i for i, it in enumerate(self.items) if it["page"] == page), 0)
            self.reload()
            self.pages.setCurrentRow(min(row, max(0, len(self.items) - 1)))
            names = [x["name"] for x in (self.current() or {}).get("regions", [])]
            if region in names:
                self.regions.setCurrentRow(names.index(region) + 1)

        bg_erase.run_exclusive(self, "다시 지우고 한글 넣기", worker.Job(service.redo_file, fd), done,
                               lambda m: show_failure(self, "다시 넣지 못했습니다", m))

    def _show_region(self):
        if not self._leave_ok():
            return
        self._sync_erase()
        p, r = self.current(), self.regions.currentRow() - 1  # 0번 줄은 ‘카드 전체’
        if p is None:
            return
        if r < 0:
            self._set_image(p["card_png"])
            self.region_head.setText("카드 전체")
        elif r < len(p["regions"]):
            self._set_image(p["regions"][r]["png"])
            self.region_head.setText(f"영역: {p['regions'][r]['name']} — 원본·결과 크게 비교")

    def sheet_images(self) -> list[Path]:
        d = self.run_dir()
        return sorted(p for p in (d / "images").glob("*") if p.suffix.lower() in (".png", ".jpg")) if d else []

    def open_sheets(self):
        """시트가 하나면 그 이미지를, 여럿이면 폴더를 연다 (사진 보기 프로그램에서 원본 해상도로 확대)."""
        imgs = self.sheet_images()
        if imgs:
            _open(imgs[0] if len(imgs) == 1 else imgs[0].parent)

    def import_edited(self):
        """고친 한글 PDF를 골라 원래 배열 이미지로 합치고, 다 되면 그 이미지를 연다."""
        from PySide6.QtWidgets import QFileDialog

        fd = self.file_dir()
        if fd is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "고친 PDF 고르기", str(self.run_dir()), "PDF (*.pdf)")
        if not path:
            return

        def done(r):
            self.reload()
            msg = f"고친 PDF로 원래 배열 이미지 {len(r.sheet_images)}장을 만들었습니다."
            if r.warnings:
                msg += "\n\n" + "\n".join(r.warnings)
            QMessageBox.information(self, "고친 PDF 넣기", msg)
            self.open_edited()

        job = worker.Job(service.import_edited_pdf, fd, path)
        worker.run_with_dialog(self, "고친 PDF 넣기", job, done,
                               lambda m: show_failure(self, "고친 PDF를 넣지 못했습니다", m))

    def open_edited(self):
        """고친 배열 이미지가 하나면 그 이미지를, 여럿이면 폴더를 연다."""
        fd = self.file_dir()
        imgs = service.edited_sheet_images(fd) if fd else []
        if imgs:
            _open(imgs[0] if len(imgs) == 1 else imgs[0].parent)

    def open_pdf(self):
        d = self.run_dir()
        pdf = next((d / n for n in ("translated.pdf", "composed.pdf") if (d / n).exists()), None)
        if pdf:
            _open(pdf)


def _group_cards(g: dict) -> int:
    return sum(f["included"] for f in g["files"])


class GroupPickDialog(QDialog):
    """어느 그룹에 할지 고른다 (한글 넣기·결과 보기·시험 실행). 할 수 없는 그룹은 흐리게 이유와 함께.
    groups: overview 그룹 dict, check(g) -> (할 수 있나, 설명). cards=True면 몇 장 할지도 고른다 (시험 실행)."""

    def __init__(self, title: str, groups: list[dict], check, parent=None, cards: bool = False,
                 current: dict | None = None):
        from PySide6.QtWidgets import QButtonGroup, QRadioButton

        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        self.groups = groups
        self.radios = QButtonGroup(self)
        box = QVBoxLayout()
        first = None
        for i, g in enumerate(groups):
            ok, note = check(g)
            rb = QRadioButton(f"{g['name']}    {note}")
            rb.setEnabled(ok)
            self.radios.addButton(rb, i)
            box.addWidget(rb)
            if ok and (first is None or (current is not None and str(g["dir"]) == str(current["dir"]))):
                first = rb
        if first is not None:
            first.setChecked(True)
        self.n = None
        self.mode = None
        self._picks: list[dict] = []
        form = QVBoxLayout()
        if cards:  # 시험 실행: 앞에서부터 N장 · 쪽 지정 · 어려운 카드 자동 고르기
            self.mode = QButtonGroup(self)
            m_front = QRadioButton("앞에서부터")
            m_pages = QRadioButton("쪽 지정")
            m_hard = QRadioButton("어려운 카드 자동 고르기 (글자가 가장 긴 3장 + 아이콘이 가장 많은 2장)")
            for k, rb in enumerate((m_front, m_pages, m_hard)):
                self.mode.addButton(rb, k)
            m_front.setChecked(True)
            self.n = QSpinBox()
            self.n.setRange(1, 999)
            self.n.setValue(3)
            self.n.setSuffix(" 장")
            self.n.setToolTip("그룹의 파일 순서대로, 처리할 카드 앞에서부터 이만큼만 시험합니다")
            row1 = QHBoxLayout()
            row1.addWidget(m_front)
            row1.addWidget(self.n)
            row1.addStretch(1)
            self.file_combo = QComboBox()
            self.file_combo.setToolTip("쪽 번호를 적을 파일")
            self.pages_edit = QLineEdit()
            self.pages_edit.setPlaceholderText("예: 1, 5, 12-14")
            self.pages_edit.textEdited.connect(lambda _t: m_pages.setChecked(True))
            row2 = QHBoxLayout()
            row2.addWidget(m_pages)
            row2.addWidget(self.file_combo)
            row2.addWidget(self.pages_edit, 1)
            self.picked = grey_note("")
            self.picked.setWordWrap(True)
            self.error = QLabel("")
            self.error.setStyleSheet("color: #C0392B")
            self.error.setWordWrap(True)
            self.error.setVisible(False)
            form.addLayout(row1)
            form.addLayout(row2)
            form.addWidget(m_hard)
            form.addWidget(self.picked)
            form.addWidget(self.error)
            self.radios.idToggled.connect(lambda i, on: on and self._limit(i))
            self.mode.idToggled.connect(lambda _i, on: on and self._mode_changed())
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        set_ok_text(bb, "시험 실행" if cards else "다음")
        self.ok_btn = bb.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setEnabled(first is not None)
        self.radios.idToggled.connect(lambda _i, _on: self.ok_btn.setEnabled(self.radios.checkedId() >= 0))
        bb.accepted.connect(self._ok if cards else self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)
        lay.addWidget(page_title(title, 14))
        lay.addWidget(subtitle("어느 그룹에 할까요?" + (" 고른 그룹의 카드 몇 장만 따로 지우고 한글을 넣어 봅니다 "
                                                    "(프로젝트의 지운 카드·한글 카드는 바뀌지 않습니다)." if cards else "")))
        lay.addLayout(box)
        if cards:
            lay.addLayout(form)
            if self.radios.checkedId() >= 0:
                self._limit(self.radios.checkedId())
        lay.addWidget(bb)

    def _limit(self, i: int):
        n = max(1, _group_cards(self.groups[i]))
        self.n.setMaximum(n)
        self.n.setValue(min(self.n.value(), n))
        files = self.groups[i]["files"]
        self.file_combo.clear()
        for f in files:
            self.file_combo.addItem(file_label(f.get("key", "")), str(f["dir"]))
        self.file_combo.setVisible(len(files) > 1)  # 파일이 하나면 고를 것 없음
        self._picks = []
        self._mode_changed()

    def _mode_changed(self):
        """방식이 바뀌거나 그룹이 바뀌면: 어려운 카드는 바로 골라 보여 주고, 오류 문구는 지운다."""
        self.error.setVisible(False)
        if self.mode.checkedId() != 2:
            self.picked.setText("")
            return
        g = self.chosen()
        if g is None:
            return
        if not self._picks:
            try:
                self._picks = service.pick_hard_cards([f["dir"] for f in g["files"]])
            except Exception as e:  # noqa: BLE001 - 고르지 못하면 이유를 보여 준다
                self._picks = []
                self.picked.setText(f"카드를 고르지 못했습니다: {e}")
                return
        if not self._picks:
            self.picked.setText("고를 카드가 없습니다 (먼저 ① 글자 추출을 하세요)")
            return
        self.picked.setText("고른 카드: " + ", ".join(
            f"{file_label(p['file_key'].split('/')[-1])} p{p['page']}" for p in self._picks)
            + "\n" + "\n".join(f"  · {file_label(p['file_key'].split('/')[-1])} p{p['page']}: {p['reason']}"
                               for p in self._picks))

    def selection(self) -> tuple[list, str]:
        """쪽 지정·어려운 카드: ([(파일 폴더, [쪽])], 기록 이름). 잘못 적었으면 ValueError(보일 문구)."""
        if self.mode.checkedId() == 1:
            fd = self.file_combo.currentData()
            spec = self.pages_edit.text().strip()
            if not spec:
                raise ValueError("시험할 쪽을 적으세요 (예: 1, 5, 12-14)")
            pages = service.parse_test_pages(fd, spec)
            shown = ", ".join(p.strip() for p in spec.split(",") if p.strip())
            prefix = f"{file_label(self.file_combo.currentText())} " if self.file_combo.count() > 1 else ""
            return [(fd, pages)], f"{prefix}쪽 {shown}"
        sel: list[tuple[str, list[int]]] = []
        for p in self._picks:  # 같은 파일의 쪽은 한 번에 (고른 순서대로)
            hit = next((s for s in sel if s[0] == p["file_dir"]), None)
            if hit:
                hit[1].append(p["page"])
            else:
                sel.append((p["file_dir"], [p["page"]]))
        if not sel:
            raise ValueError("고를 카드가 없습니다 (먼저 ① 글자 추출을 하세요)")
        return sel, f"어려운 카드 {len(self._picks)}장"

    def _ok(self):
        """시험 실행: 쪽 지정·어려운 카드는 먼저 확인하고, 틀리면 창 안에 이유를 보여 준다."""
        if self.mode.checkedId() in (1, 2):
            try:
                self.selection()
            except ValueError as e:
                self.error.setText(str(e))
                self.error.setVisible(True)
                return
        self.accept()

    def chosen(self) -> dict | None:
        i = self.radios.checkedId()
        return self.groups[i] if i >= 0 else None

    def cards(self) -> int:
        return self.n.value() if self.n is not None else 0

    def test_mode(self) -> str:
        """시험 방식: front(앞에서부터 N장) · pages(쪽 지정) · hard(어려운 카드)."""
        return ("front", "pages", "hard")[max(0, self.mode.checkedId())] if self.mode is not None else "front"


class OutputActions:
    """프로젝트 화면의 ⑥ 한글 넣기(안 지운 파일은 먼저 지우기) · 결과 보기 · A4에 모으기 · 시험 실행 · 오른쪽 클릭 ‘글자 지우기…’."""

    def __init__(self, page):
        self.page = page

    @property
    def pdir(self) -> Path:
        return self.page.project_dir

    def _files(self) -> list[dict]:
        """그리드에서 고른 범위(전체·그룹·파일)의 파일."""
        return self.page.scoped_files()

    # ---- 지우기
    def erase(self):
        """목록 오른쪽 클릭 ‘글자 지우기…’: 오른쪽 클릭한 줄(전체·그룹·파일)을 지금 지운다 (묻지 않고 그 범위만).
        보통은 뒤에서 지우기와 ⑥ 한글 넣기가 지운다."""
        files = self.page.scoped_files()
        if not files:
            QMessageBox.information(self.page, "글자 지우기", "지울 파일이 없습니다.")
            return
        no_regions = [g["name"] for g in self.page.ov.get("groups", []) if not g.get("has_regions")
                      and any(str(f["dir"]) == str(x["dir"]) for f in g["files"] for x in files)]
        if no_regions:  # 영역이 없는 그룹은 지울 수 없다 (‘이미 지웠다’고 잘못 알리지 않게)
            QMessageBox.information(self.page, "글자 지우기",
                                    f"영역을 지정하지 않은 그룹이 있어 지울 수 없습니다: {', '.join(no_regions)}\n"
                                    "먼저 ‘영역 지정’을 하세요.")
            return
        scope = self.page.scope()[1]
        bg = getattr(self.page, "bg", None)
        if bg is not None and bg.busy_with(scope):  # 뒤에서 지우는 중: 서두르게만 한다
            bg.boost()
            QMessageBox.information(self.page, "글자 지우기",
                                    f"뒤에서 글자를 지우는 중입니다 ({bg.text or '진행 중'}).\n"
                                    "우선순위를 높였습니다. 끝나면 목록의 ‘글자 지움’이 채워집니다.")
            return
        # 초기화로 멈춰 둔 파일도 여기서 누르면 지운다 (뒤에서 지우기만 그 파일을 건너뛴다)
        need = {str(d) for d in service.files_needing_erase(self.pdir, scope, include_paused=True)}
        if not need:  # 이미 다 지웠고 그 뒤 원문·설정도 그대로: 알리기만
            again = ask_choice(self.page, "글자 지우기", "이미 지웠습니다 (그 뒤 원문·영역 설정도 바뀌지 않았습니다).",
                               [("확인", "accept"), ("그래도 다시 지우기", "destructive")], default=0,
                               informative="카드 한 장만 다르게 지우려면 결과 보기에서 그 영역의 ‘지우기’를 바꾸세요.\n"
                                           "‘그래도 다시 지우기’는 고른 범위를 처음부터 다시 지웁니다.")
            if again != 1:
                return
            job = worker.Job(service.erase_project, self.pdir, redo=True, files=scope)
        else:
            job = worker.Job(service.erase_project, self.pdir, files=sorted(need))
        bg_erase.run_exclusive(self.page, "글자 지우기", job, self._erase_done, self._erase_failed)

    def _erase_failed(self, m):
        show_failure(self.page, "글자 지우기를 끝내지 못했습니다", m)

    def _erase_done(self, r):
        from app.qt.step_common import state_label

        self.page.refresh()
        lines = self._erase_lines(r)
        if r.state in ("done", "skipped"):
            QMessageBox.information(self.page, "글자 지우기", "\n".join(lines) + (f"\n\n{r.reason}" if r.reason else ""))
        else:
            show_problem(self.page, f"글자 지우기를 끝내지 못했습니다 ({state_label(r.state)})", r.reason or "",
                         detail="\n".join(lines))

    @staticmethod
    def _erase_lines(r) -> list[str]:
        from app.qt.step_common import state_label

        return [f"{f['file']}: {state_label(f['state'])}" + (f" — {f['pages']}쪽, 경고 {f['warnings']}" if "pages" in f
                                                         else f" — {f.get('reason', '')}") for f in r.files]

    # ---- ⑥ 한글 넣기
    def compose(self, accept: bool = False):
        """⑥ 한글 넣기. 고른 범위에 아직 지우지 않은 파일(초기화로 멈춘 파일 포함)이 있으면 먼저 지우고,
        글꼴 고르기 창을 띄운 뒤 넣는다 (엑셀 확인 뒤 다시 부를 때는 묻지 않음)."""
        if accept:
            self._run_compose(True)
            return
        if not self._pick_group("⑥ 한글 넣기", self._can_compose):
            return
        if not self._review_left_ok():
            return
        need = sorted({str(d) for d in service.files_needing_erase(self.pdir, self.page.scope()[1], include_paused=True)})
        if need:  # 뒤에서 지우는 중이면 run_exclusive가 그 쪽을 마무리하기를 기다린 뒤 지운다
            job = worker.Job(service.erase_project, self.pdir, files=need, chime=False)  # 중간 단계: ⑥이 다 끝나면 소리
            bg_erase.run_exclusive(self.page, "한글 넣기 전에 글자 지우기", job, self._erased_for_compose,
                                   self._erase_failed)
            return
        self._ask_fonts()

    def _erased_for_compose(self, r):
        """⑥ 한글 넣기 앞의 글자 지우기가 끝남: 다 지웠으면 글꼴 고르기로, 아니면 멈추고 알린다."""
        from app.qt.step_common import state_label

        self.page.refresh()
        if r.state not in ("done", "skipped"):
            show_problem(self.page, f"글자 지우기를 끝내지 못해 한글을 넣지 않았습니다 ({state_label(r.state)})",
                         r.reason or "", detail="\n".join(self._erase_lines(r)))
            return
        self._ask_fonts()

    def _ask_fonts(self):
        job = worker.Job(service.font_plans, self.pdir, files=self.page.scope()[1], chime=False)
        worker.run_with_dialog(self.page, "글꼴 추천 받는 중", job, self._fonts_ready,
                               lambda m: show_failure(self.page, "글꼴 추천을 받지 못했습니다", m))

    def _review_left_ok(self) -> bool:
        """고른 범위에 번역 검수에서 ‘꼭 고칠 칸’이 남았으면 묻는다. 넣어도 되면 True."""
        try:
            by_file = (service.review_progress(self.pdir) or {}).get("by_file") or {}
        except Exception:  # noqa: BLE001 - 검수 숫자를 못 구해도 한글 넣기는 막지 않는다
            return True
        left = sum((by_file.get(f["key"]) or {}).get("must_left", 0) for f in self._files())
        if not left:
            return True
        r = ask_choice(self.page, "번역 검수", f"꼭 고칠 칸이 {left}개 남았습니다. 그대로 한글을 넣을까요?",
                       [("번역 검수 열기", "accept"), ("그대로 넣기", "accept"), ("취소", "reject")], default=0)
        if r == 0:
            self.page.steps.review_translation()
        return r == 1

    def _fonts_ready(self, plans):
        from app.qt.fonts_dialog import FontPlanDialog

        if plans:  # 지운 결과가 없는 파일만 있으면 글꼴 창 없이 (한글 넣기가 이유를 알려 준다)
            dlg = FontPlanDialog(plans, self.page)
            if not dlg.exec():
                return
            for c in dlg.choices():
                service.save_font_choices(c["file_dir"], c["regions"], c["cards"], c["sentences"],
                                          c.get("sizes"), c.get("aligns"), c.get("slots"))
        self._run_compose(False)

    def _run_compose(self, accept: bool):
        pdir = Path(self.pdir)  # 끝났을 때 같은 프로젝트인지 보려고 기억한다
        job = worker.Job(service.compose_project, self.pdir, accept_issues=accept, files=self.page.scope()[1])
        bg_erase.run_exclusive(self.page, "한글 넣기", job, lambda r: self._compose_done(r, pdir),
                               lambda m: show_failure(self.page, "한글 넣기를 끝내지 못했습니다", m))

    def _open_results_later(self, pdir: Path | None, note: str) -> None:
        """한글 넣기가 잘 끝났을 때 결과 보기를 연다 (설정 ‘끝나면 결과 보기 열기’). 진행 창이 닫히는 콜백 안에서 바로 열지 않고
        한 박자 뒤에, 그사이 다른 프로젝트로 옮겼으면 열지 않는다. 끄면 알림 한 줄에 단추만 남긴다."""
        def same() -> bool:
            try:
                return pdir is None or (self.pdir is not None and Path(self.pdir) == Path(pdir))
            except RuntimeError:  # 지워진 화면
                return False
        if not same():
            return
        if not service.auto_open_enabled("auto_open_results"):
            if hasattr(self.page, "notify"):
                self.page.notify("한글 넣기 끝" + (f": {note}" if note else ""), "결과 보기", lambda: self.results(note=note))
            return

        def go():
            try:
                if same():
                    self.results(note=note)
            except RuntimeError:  # 지워진 화면
                return
        QTimer.singleShot(0, go)

    def _compose_done(self, r, pdir: Path | None = None):
        from app.qt.step_common import _ask_list, state_label

        self.page.refresh()
        if r.state == "needs_confirmation":
            # ‘문제: 대상’ 모양을 지켜 파일 이름은 대상 앞에 붙인다
            issues = [f"{h}: {f['file']} / {t}" if sep else f"{i}: {f['file']}"
                      for f in r.files for i in f.get("issues", []) for h, sep, t in [i.partition(": ")]]
            if _ask_list(self.page, "한글 넣기 확인", "검수 엑셀에 확인할 항목이 있어 그 파일은 넣지 않았습니다.",
                         issues, "확인했으면 이대로 넣을까요?"):
                self.compose(accept=True)
            return
        lines = []
        for f in r.files:
            summ = ", ".join(f"{k} {v}" for k, v in (f.get("summary") or {}).items())
            lines.append(f"{f['file']}: {state_label(f['state'])} ({f.get('from', '')})" + (f" — {summ}" if summ else "")
                         + (f" — {'; '.join(f.get('blocking') or [])}" if f.get("blocking") else ""))
            if f.get("reused"):  # 바뀐 카드만 다시 넣었으면 (F19)
                lines.append(f"    바뀐 카드 {f.get('composed', 0)}장만 다시 넣었습니다 (그대로인 카드 {f['reused']}장)")
            if f.get("sheet_images"):
                lines.append(f"    원래 배열 이미지 {len(f['sheet_images'])}장: {Path(f['sheet_images'][0]).parent}")
            if f.get("sheet_error"):
                lines.append(f"    {f['sheet_error']}")
        if r.state == "done" and all(f.get("state") == "done" for f in r.files):
            # 모두 끝났다: 묻지 않고 바로 결과 보기. 글자 축소·넘침·배열 이미지 실패 같은 알림은 결과 보기 아래 안내에 붙인다
            warn = []
            for f in r.files:
                if f.get("summary"):
                    warn.append(f"{f['file']}: " + ", ".join(f"{k} {v}" for k, v in f["summary"].items()))
                if f.get("reused"):
                    warn.append(f"{f['file']}: 바뀐 카드 {f.get('composed', 0)}장만 다시 넣음 (그대로 {f['reused']}장)")
                if f.get("sheet_images"):
                    warn.append(f"{f['file']}: 원래 배열 이미지 {len(f['sheet_images'])}장 → "
                                f"{Path(f['sheet_images'][0]).parent}")
                if f.get("sheet_error"):
                    warn.append(f"{f['file']}: {f['sheet_error']}")
            self._open_results_later(pdir, " / ".join(warn))
            return
        box = QMessageBox(self.page)
        box.setWindowTitle("한글 넣기")
        box.setText("\n".join(lines) + (f"\n\n{r.reason}" if r.reason else ""))
        view = box.addButton("결과 보기", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is view:
            self.results()

    # ---- 그룹 고르기 (한글 넣기부터는 그룹 단위)
    @staticmethod
    def _can_compose(g: dict) -> tuple[bool, str]:
        files = g["files"]
        n = len(files)
        if not files:
            return False, "파일 없음"
        if not all(f.get("translated") for f in files):
            return False, "아직 못 함: 먼저 ④ 전체 번역"
        done = sum(1 for f in files if f["composed"])
        return True, f"파일 {n}개 · 한글 {done}/{n}" + (" 완료" if done == n else "")

    @staticmethod
    def _can_view(g: dict) -> tuple[bool, str]:
        done = sum(1 for f in g["files"] if f["composed"])
        return (done > 0, f"한글 넣은 파일 {done}/{len(g['files'])}" if done else "아직 한글을 넣지 않음")

    @staticmethod
    def _can_test(g: dict) -> tuple[bool, str]:
        if not g["files"] or not all(f.get("translated") for f in g["files"]):
            return False, "아직 못 함: 먼저 ④ 전체 번역"
        return True, f"카드 {_group_cards(g)}장"

    def _pick_group(self, title: str, check) -> bool:
        """목록에서 ‘전체’를 고른 채면 그룹을 고른다 (그룹이 하나면 묻지 않음). 고른 그룹을 목록에서도 고른다.
        그룹·파일을 고른 채면 그대로. 진행하면 True."""
        sel = self.page._selected()
        if sel and sel[0] in ("group", "file"):  # 고른 그룹·파일 그대로, 다만 할 수 있는지는 본다
            target = sel[1] if sel[0] == "group" else {"name": sel[1].get("key", ""), "files": [sel[1]]}
            ok, note = check(target)
            if not ok:
                QMessageBox.information(self.page, title, f"{target.get('name', '')}: {note}")
            return ok
        groups = [g for g in self.page.ov["groups"] if g["files"]]
        if not groups:
            return False
        if len(groups) == 1:
            ok, note = check(groups[0])
            if not ok:
                QMessageBox.information(self.page, title, note)
                return False
            self.page.select_group(groups[0])
            return True
        if not any(check(g)[0] for g in groups):
            QMessageBox.information(self.page, title, "할 수 있는 그룹이 없습니다\n\n"
                                    + "\n".join(f"{g['name']}: {check(g)[1]}" for g in groups))
            return False
        dlg = GroupPickDialog(f"{title} — 그룹 고르기", groups, check, self.page)
        if not dlg.exec() or dlg.chosen() is None:
            return False
        self.page.select_group(dlg.chosen())
        return True

    # ---- 결과 보기
    def results(self, note: str = ""):
        if not self._pick_group("결과 보기", self._can_view):
            return
        runs = [(f["key"], Path(f["dir"]) / "translated") for f in self._files() if f["composed"]]
        if not runs:
            QMessageBox.information(self.page, "결과 보기", "아직 한글을 넣은 파일이 없습니다")
            return
        ResultViewer(runs, self.page, note=f"한글 넣기 알림: {note}" if note else "").exec()

    # ---- A4에 모으기
    def print_a4(self):
        """고른 그룹·파일의 한글 카드를 A4 PDF에 모은다 (한 장씩 넣은 카드만)."""
        if not self._pick_group("A4에 모으기", self._can_view):
            return
        scoped = self._files()
        files = [f["dir"] for f in scoped if f["composed"]]
        if not files:
            QMessageBox.information(self.page, "A4에 모으기", "아직 한글을 넣은 파일이 없습니다")
            return
        stale, left = (self.page.stale_composed(scoped=True),
                       sum(1 for f in scoped if not f["composed"] and f["included"]))  # 쪽을 모두 뺀 파일은 세지 않는다
        worker.run_with_dialog(self.page, "A4에 모으는 중", worker.Job(service.print_a4, files),
                               lambda r: self._print_done(r, stale, left),
                               lambda m: show_failure(self.page, "A4에 모으지 못했습니다", m))

    def _print_done(self, r, stale: int = 0, left: int = 0):
        """stale: 한글을 넣은 뒤 바뀐 카드 수, left: 고른 범위에서 아직 한글을 넣지 않은 파일 수."""
        if r.pdf is None:
            QMessageBox.information(self.page, "A4에 모으기",
                                    "한 장씩 넣은 카드가 없습니다.\n한 장에 카드가 여러 장인 그림·PDF로 넣은 파일은 "
                                    "결과 보기의 ‘원래 배열 이미지’를 인쇄하세요.")
            return
        notes = []
        if left:
            notes.append(f"아직 한글을 넣지 않은 파일 {left}개는 빠졌습니다 (⑥ 한글 넣기).")
        if r.edited_unused:
            notes.append("넣어 둔 ‘고친 PDF’를 열 수 없거나 쪽 수가 달라 한글 넣기 결과를 썼습니다: " + ", ".join(r.edited_unused))
        if stale:
            notes.append(f"한글을 넣은 뒤 번역·글꼴 등이 바뀐 카드가 {stale}장 있습니다. 바뀐 내용까지 인쇄하려면 "
                         "‘⑥ 한글 넣기’를 다시 한 뒤 모으세요.")
        if r.skipped:
            notes.append(f"한 장에 여러 카드가 있는 시트에서 자른 카드 {r.skipped}장은 뺐습니다 "
                         "(결과 보기의 ‘원래 배열 이미지’를 인쇄하세요).")
        if r.size_unknown:
            notes.append("실제 카드 크기를 모르는 그림이 있어, 인쇄한 카드 크기가 원래 카드와 다를 수 있습니다.")
        if r.sizes > 1:
            notes.append(f"카드 크기가 {r.sizes}가지라 크기마다 다른 장에 놓았습니다.")
        if r.shrunk:
            notes.append(f"A4의 90% 자리보다 큰 카드 {r.shrunk}장은 줄여서 놓았습니다.")
        box = QMessageBox(self.page)
        box.setWindowTitle("A4에 모으기")
        box.setText(f"카드 {r.cards}장을 A4 {r.sheets}장에 모았습니다.\n"
                    "인쇄 창에서 배율을 ‘실제 크기(100%)’로 고르세요. ‘용지에 맞춤’이면 카드 크기가 달라집니다.")
        box.setInformativeText("\n\n".join(notes))
        view = box.addButton("PDF 열기", QMessageBox.ButtonRole.AcceptRole)
        folder = box.addButton("폴더 열기", QMessageBox.ButtonRole.ActionRole)
        box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is view:
            _open(r.pdf)
        elif box.clickedButton() is folder:
            _open(r.pdf.parent)

    # ---- 시험 실행
    def test_run(self):
        """시험 실행: 그룹을 고르고 그 그룹의 앞 몇 장만 시험 폴더에서 지우기 -> 한글 넣기."""
        groups = [g for g in self.page.ov["groups"] if g["files"]]
        if not groups:
            return
        sel = self.page._selected()
        current = None
        if sel and sel[0] == "group":
            current = sel[1]
        elif sel and sel[0] == "file":
            current = next((g for g in groups if any(str(f["dir"]) == str(sel[1]["dir"]) for f in g["files"])), None)
        dlg = GroupPickDialog("시험 실행 (몇 장만)", groups, self._can_test, self.page, cards=True, current=current)
        if not dlg.exec() or dlg.chosen() is None:
            return
        g = dlg.chosen()
        self.page.select_group(g)
        if dlg.test_mode() == "front":
            job = worker.Job(service.test_run_cards, [f["dir"] for f in g["files"]], dlg.cards())
        else:
            sel, label = dlg.selection()
            job = worker.Job(service.test_run_selection, sel, label)
        self._run_test_job(job)

    def _run_test_job(self, job):
        bg_erase.run_exclusive(self.page, "시험 실행", job, self._test_done,
                               lambda m: show_failure(self.page, "시험 실행을 끝내지 못했습니다", m))

    def _test_done(self, r):
        if r.state != "done":
            show_problem(self.page, "시험 실행을 끝내지 못했습니다", r.reason or "")
            return
        runs = [(f"시험: {x.run_dir.name}", x.run_dir) for x in r.runs]
        summ = summary_text(getattr(r, "summary", None) or {})
        note = f"문제: {summ}. " if summ else "문제 없음. "
        ResultViewer(runs, self.page, title="시험 실행 결과",
                     note=note + "이전 시험과 비교하려면 프로젝트 화면의 ‘시험 기록’을 누르세요.").exec()

    # ---- 시험 기록 (최근 5번, 다시 시험·두 시험 비교)
    def test_history(self):
        groups = [g for g in self.page.ov["groups"] if g["files"]]
        if not groups:
            return
        sel = self.page._selected()
        current = None
        if sel and sel[0] == "group":
            current = sel[1]
        elif sel and sel[0] == "file":
            current = next((g for g in groups if any(str(f["dir"]) == str(sel[1]["dir"]) for f in g["files"])), None)
        counts = {str(g["dir"]): len(service.test_history(g["dir"])) for g in groups}
        has = [g for g in groups if counts[str(g["dir"])]]
        if not has:
            QMessageBox.information(self.page, "시험 기록", "아직 시험 기록이 없습니다.\n"
                                    "‘시험 실행’을 하면 그룹마다 최근 5번의 시험이 남습니다.")
            return
        if current is None or not counts.get(str(current["dir"])):
            if len(has) == 1:
                current = has[0]
            else:
                dlg = GroupPickDialog("시험 기록 — 그룹 고르기", groups,
                                      lambda g: (bool(counts[str(g["dir"])]), f"시험 {counts[str(g['dir'])]}번"
                                                 if counts[str(g["dir"])] else "기록 없음"), self.page)
                if not dlg.exec() or dlg.chosen() is None:
                    return
                current = dlg.chosen()
        self.page.select_group(current)
        TestHistoryDialog(Path(current["dir"]), self.page, on_rerun=self._rerun).exec()

    def _rerun(self, group_dir: Path, entry_id: str):
        self._run_test_job(worker.Job(service.rerun_test, group_dir, entry_id))


def _card_name(file_key: str, page: int) -> str:
    return f"{file_label(file_key.split('/')[-1])} p{page}"


class TestHistoryDialog(QDialog):
    """그룹의 최근 시험 5번: 결과 보기 · 같은 카드로 다시 시험 · 두 시험 비교 (5.9절 되돌아가기)."""

    def __init__(self, group_dir: Path, parent=None, on_rerun=None):
        from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

        super().__init__(parent)
        self.setWindowTitle("시험 기록")
        allow_maximize(self)
        self.setMinimumSize(760, 360)
        self.group_dir = Path(group_dir)
        self.on_rerun = on_rerun
        self.entries = service.test_history(self.group_dir)
        self.table = QTableWidget(len(self.entries), 3)
        self.table.setHorizontalHeaderLabels(["시각", "방식 · 카드", "문제"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i, e in enumerate(self.entries):
            cards = e.get("cards") or []
            names = ", ".join(_card_name(c["file_key"], c["page"]) for c in cards[:6]) + (" …" if len(cards) > 6 else "")
            vals = [e.get("at", ""), f"{e.get('label', '')} — {names}", summary_text(e.get("summary") or {}) or "없음"]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(v)
                self.table.setItem(i, j, it)
        self.table.resizeColumnToContents(0)
        self.table.itemSelectionChanged.connect(self._sync)
        self.b_view = QPushButton("결과 보기")
        self.b_view.clicked.connect(self.view)
        self.b_rerun = QPushButton("같은 카드로 다시 시험")
        self.b_rerun.setToolTip("영역·서식 설정을 고친 뒤 같은 카드로 다시 시험해 새 기록을 남깁니다")
        self.b_rerun.clicked.connect(self.rerun)
        self.b_compare = QPushButton("두 시험 비교")
        self.b_compare.setToolTip("두 줄을 고르면 같은 카드의 결과를 나란히 봅니다")
        self.b_compare.clicked.connect(self.compare)
        close = QPushButton("닫기")
        close.clicked.connect(self.reject)
        btns = QHBoxLayout()
        for b in (self.b_view, self.b_rerun, self.b_compare):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(close)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)
        lay.addWidget(page_title(f"시험 기록 — {self.group_dir.name}", 14))
        lay.addWidget(subtitle("최근 시험 5번이 남습니다 (오래된 시험 폴더는 지웁니다). "
                               "한 줄을 고르면 결과 보기·다시 시험, 두 줄을 고르면 비교할 수 있습니다."))
        lay.addWidget(self.table, 1)
        lay.addLayout(btns)
        if self.entries:
            self.table.selectRow(0)
        self._sync()

    def selected(self) -> list[dict]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.entries[r] for r in rows]

    def _sync(self):
        n = len(self.selected())
        self.b_view.setEnabled(n == 1)
        self.b_rerun.setEnabled(n == 1 and self.on_rerun is not None)
        self.b_compare.setEnabled(n == 2)

    def view(self):
        sel = self.selected()
        if len(sel) != 1:
            return
        e = sel[0]
        runs = [(f"시험: {r['file_key']}", Path(r["compose_dir"])) for r in e.get("runs") or []]
        summ = summary_text(e.get("summary") or {})
        ResultViewer(runs, self, title=f"시험 결과 — {e.get('at', '')} {e.get('label', '')}",
                     note=f"문제: {summ}." if summ else "문제 없음.").exec()

    def rerun(self):
        sel = self.selected()
        if len(sel) != 1 or self.on_rerun is None:
            return
        self.accept()
        self.on_rerun(self.group_dir, sel[0]["id"])

    def compare(self):
        sel = self.selected()
        if len(sel) != 2:
            return
        new, old = sel  # 표는 새것부터: 왼쪽에 먼저 한 시험
        rows = service.compare_tests(self.group_dir, old["id"], new["id"])
        if not rows:
            QMessageBox.information(self, "두 시험 비교", "두 시험에 함께 있는 카드가 없습니다")
            return
        TestCompareDialog(rows, f"{old.get('at', '')} {old.get('label', '')}",
                          f"{new.get('at', '')} {new.get('label', '')}", self).exec()


class _FitImage(QLabel):
    """창 크기에 맞춰 비율을 지키며 줄여 보이는 그림."""

    def __init__(self):
        super().__init__()
        self.setProperty("ui_code_image", True)  # ui_codes.IMAGE
        self._pix: QPixmap | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 200)
        self.setStyleSheet("background: #F3F4F6")

    def set_path(self, p: Path | None):
        self._pix = QPixmap(str(p)) if p else None
        if self._pix is not None and self._pix.isNull():
            self._pix = None
        self._fit()

    def _fit(self):
        if self._pix is None:
            self.setPixmap(QPixmap())
            self.setText("그림 없음")
            return
        self.setText("")
        self.setPixmap(self._pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e):  # noqa: N802 (Qt)
        super().resizeEvent(e)
        self._fit()


class TestCompareDialog(QDialog):
    """두 시험에 함께 있는 카드마다 결과를 좌우로 나란히 (각 쪽의 문제 목록과 함께). rows: service.compare_tests."""

    def __init__(self, rows: list[dict], label_a: str, label_b: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("두 시험 비교")
        fit_to_screen(self, 1400, 900)
        self.rows = rows
        self.i = 0
        self.pos = QLabel("")
        self.pos.setStyleSheet("font-weight: bold")
        self.prev_btn = QPushButton("◀ 이전 카드")
        self.prev_btn.clicked.connect(lambda: self.go(self.i - 1))
        self.next_btn = QPushButton("다음 카드 ▶")
        self.next_btn.clicked.connect(lambda: self.go(self.i + 1))
        top = QHBoxLayout()
        top.addWidget(self.prev_btn)
        top.addWidget(self.pos, 1, Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.next_btn)
        self.img_a, self.img_b = _FitImage(), _FitImage()
        self.st_a, self.st_b = QLabel(""), QLabel("")
        sides = QHBoxLayout()
        for label, img, st in ((label_a, self.img_a, self.st_a), (label_b, self.img_b, self.st_b)):
            col = QVBoxLayout()
            col.addWidget(section_title(label))
            col.addWidget(img, 1)
            st.setWordWrap(True)
            col.addWidget(st)
            sides.addLayout(col, 1)
        close = QPushButton("닫기")
        close.clicked.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(sides, 1)
        lay.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        self.go(0)

    def go(self, i: int):
        if not self.rows:
            return
        self.i = max(0, min(i, len(self.rows) - 1))
        r = self.rows[self.i]
        self.pos.setText(f"{self.i + 1}/{len(self.rows)}  {_card_name(r['file_key'], r['page'])}")
        self.img_a.set_path(r.get("a_png"))
        self.img_b.set_path(r.get("b_png"))
        for st, label in ((r.get("a_status") or [], self.st_a), (r.get("b_status") or [], self.st_b)):
            probs = ResultViewer.problems(st)
            label.setText("문제: " + status_text(st) if st else "문제 없음")
            label.setStyleSheet("color: #C0392B" if probs else "color: #6E6E73")
        self.prev_btn.setEnabled(self.i > 0)
        self.next_btn.setEnabled(self.i < len(self.rows) - 1)

"""② 원문 확인: 카드 보기 (카드 한 장을 보고 영역 하나씩 고친다).

한 영역을 왼쪽 → 오른쪽으로 한 번에 처리하게 놓는다: 왼쪽에 카드 전체(영역 상자는 상태 색 테두리)·영역 목록·이동 단추,
가운데에 그 영역의 그림(아이콘 상자·끌어 감싸기, 가장 크게)과 그 아래 아이콘 띠(이름 칸)·고른 아이콘 조작,
오른쪽에 고른 아이콘 확대·원문(읽은 결과·편집 칸)·확정 단추가 있다. 아이콘 이름·아이콘 아님은 ‘확정 전’으로 적어 두었다가
‘이 영역 확정’에서 원문에 넣는다 (service.confirm_regions). 자리 잡기·합치기 같은 아이콘 조작은 바로 저장한다.

목록 창(source_check)이 modeless로 띄우거나 exec()로 쓴다:
    CardViewer(project_dir, rows_fn, start, parent, engine, reading_fn)
    rows_fn() -> service.source_check_rows 모양의 카드 목록 (바꿀 때마다 다시 부른다)
    start = (파일 폴더, 쪽) 또는 (파일 폴더, 쪽, 영역)
    reading_fn() -> 뒤에서 다시 읽는 중인 영역 키 집합
    changed: 데이터를 바꾼 뒤 (목록을 새로 그리게), confirmed(dict): confirm_regions 결과 (목록이 result["reread"]를 읽게)
화면은 app.service만 부른다. 나눠 둔 곳: 이동·목록 card_nav, 아이콘·확정 규칙 card_icons, 저장 명령(service 부르기)
card_commands, 화면 채우기(색·아이콘 줄·읽은 결과 표·지금 영역 그리기) card_fill.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from app import service
from app.qt import worker
from app.qt.card_nav import NO_TARGET, CardNav  # noqa: F401 (NO_TARGET: 예전처럼 여기서도)
from app.qt import card_icons, card_nav
from app.qt.card_commands import CardCommands
from app.qt.card_icons import CONFIRM_ONLY_TEXT, NEXT_CONFIRM_TEXT, PREV_CONFIRM_TEXT  # noqa: F401 (시험이 여기서 읽는다)
from app.qt.card_nav import nk as _nk
from app.qt.dialogs import PRIMARY_QSS, ask_choice, fit_to_screen, hint_bar, page_title, show_error, show_problem
from app.qt.icon_place import IconPlaceView, busy
from app.qt import source_text, ui_codes
from app.qt.work_layout import CardMap, FlashLabel, adopt as _adopt, make_big_primary, panel as _panel  # noqa: F401 - CardMap: 예전 import 자리
from app.qt.step_common import (KEEP_LABEL, REREAD_MODELS, UNKNOWN_ICON, _fail_as, as_text, fill_icon_names,
                                source_font, state_label)
from app.qt.card_fill import (  # noqa: F401 - 색·위젯: 예전처럼 여기서도 (시험이 읽는다)
    ENTRY_TEXT, GRAY_BG, ICON_CARD_W, ICON_MIN_W, ICON_ROW_H, ICON_STRIP_CARDS, LEFT_W, MAG_SIZE, NAV_HINT, PINK_BG,
    RIGHT_MIN_W, RIGHT_W, SENTENCE_TEXT, SENTENCE_UNDO_TEXT, STAGED_BG, STATUS_COLOR, CardFillMixin, IconRow,
    ReadingsTable, _badge, _dot,
)

log = logging.getLogger("cardtranslater.card_viewer")
VIEW_MIN_W = 180  # 영역 그림 최소 폭 (px): 오른쪽에 확대 칸이 붙어도 창 최소 폭이 늘지 않게


# ================================================================ 카드 보기 창
class CardViewer(CardFillMixin, QDialog):
    changed = Signal()
    confirmed = Signal(dict)

    # 목록은 self.nav(CardNav)가 갖는다. 예전 이름으로도 읽고 쓸 수 있게 둔다
    cards = property(lambda self: self.nav.cards, lambda self, v: setattr(self.nav, "cards", v))
    flat = property(lambda self: self.nav.flat, lambda self, v: setattr(self.nav, "flat", v))
    _by_key = property(lambda self: self.nav.by_key, lambda self, v: setattr(self.nav, "by_key", v))
    _reading = property(lambda self: self.nav.reading, lambda self, v: setattr(self.nav, "reading", v))

    def __init__(self, project_dir: Path, rows_fn: Callable[[], list[dict]], start: tuple, parent=None,
                 engine: str | None = None, reading_fn: Callable[[], set] | None = None,
                 all_done_fn: Callable[[], bool] | None = None):
        super().__init__(parent)
        self.project_dir = Path(project_dir)
        self.rows_fn = rows_fn
        self.reading_fn = reading_fn
        # 확정 뒤 부름: 고칠 것·볼 것도, 확정 전 영역도, 다시 읽는 중도 없나 (원문 확인 창 전체 기준).
        # 원문 확인 창은 이때 문제가 없고 확정 전만 남았으면 그것을 먼저 모두 확정한다 (SourceCheckDialog.finish_rest)
        self.all_done_fn = all_done_fn
        self.cmd = CardCommands(project_dir)  # service를 부르는 저장 명령 (Qt 없음)
        self._undo: dict | None = None  # 이 영역을 처음 바꾸기 직전의 아이콘·원문 (확정·초기화하면 비운다)
        self._save_failed = None  # 확정이나 초기화가 파일 문제로 실패한 영역 (_ask_leave가 나갈 길을 준다)
        self._leaving = False  # 떠나도 되는지 묻는 중
        self.cmd.before_change = self._remember
        self.engine = engine
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        fit_to_screen(self, 1400, 880, maximize_below=0)
        self._busy_depth = 0
        self._refresh_pending = False  # 뒤에서 다시 읽기가 이 카드를 바꿨는데 사람이 조작 중이라 아직 다시 그리지 않음
        self._rereading = False
        self._loading = False
        self._warm_gen, self._warm_job, self._warm_off = 0, None, False  # 자리 미리 계산 (_warm_soon)
        self._card_cache: dict[tuple, dict] = {}
        self._known: list[str] = []
        self.nav = CardNav()  # 카드·영역 목록과 이동 (Qt 없음)
        self.key: tuple | None = None
        self._entries: list[dict] = []
        self._cur_occ: str | None = None
        self._place: dict = {}
        self._orig_text = ""
        self._overlaps: list[str] = []
        self._run_host: str | None = None
        self._region_mode = "cell"
        self._pending_reload = False
        self._shown_key: tuple | None = None
        self._fresh_reread: set = set()  # 아이콘을 모두 정한 뒤 정밀 읽기로 다시 읽은 영역 (확정 때 또 읽지 않음)
        self._icons_touched: set = set()  # 이 창에서 아이콘 자리를 바꾸고 아직 정밀 읽기로 다시 읽지 않은 영역
        self._build()
        for b in self.findChildren(QPushButton):
            # 이름 칸에서 Enter를 치면 대화상자가 자동 기본 단추(‘이 영역 다시 읽기’)까지 눌러, 부탁하지 않은 다시 읽기가 돌았다
            b.setAutoDefault(False)
        self._fetch()
        self._show_region(self._initial_key(start))

    # ------------------------------------------------------------ 화면 만들기
    # 배치(시안 A): 한 영역을 왼쪽 → 오른쪽, 위 → 아래로 한 번에 처리한다.
    #   머리: 쪽 제목 · 이 카드 진행 · (이 카드 영역 고치기 · 목록으로)
    #   왼쪽(이동): 카드 전체 · 영역 목록 · 이전/다음 영역 · 다음 카드
    #   가운데(그림): 영역 머리 · 영역 그림(가장 크게, 오른쪽 위 확대·축소, 오른쪽에 고른 아이콘 확대) · 색 설명 · 아이콘 띠 · 고른 아이콘 조작 한 줄
    #   오른쪽(글·확정): 원문(읽은 결과·사용·편집 칸·도구) · 확정 단추
    # 버튼 코드(ui_codes)는 창 안 위젯 나무의 순서다: 위치가 바뀌어도 예전 번호가 그대로이게 부모를 정해 둔 순서로 붙인다
    # (_adopt). 새 버튼은 맨 뒤에 붙인다.
    def _build(self) -> None:
        self.title = page_title("카드 보기", 14)
        self.progress_label = QLabel()
        self.progress_label.setStyleSheet("color: #6E6E73;")
        self.progress_label.setToolTip("이 카드의 영역 중 확인됨·원본 그대로인 영역 수 / 전체 영역 수")
        left = self._build_left_panel()
        head = self._build_region_head()
        view_frame = self._build_view_box()
        self._build_icon_panel()
        self._build_source_panel()
        self._build_bottom_row()
        body = QWidget()
        self.body = body
        # 버튼 코드 순서: 아이콘 칸(01~09) → 원문 칸(10~12) → 확대·축소(13~15) → 목록으로(16) → 이동·확정(17~21)
        _adopt(body, (self.icon_panel, self.source_panel, view_frame, self.close_btn,
                      *(self.nav_btns[k] for k in ("prev_bad", "prev", "next", "next_card")), self.confirm_btn))
        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(self.title)
        header.addWidget(self.progress_label)
        header.addStretch(1)
        center = self._build_center(head, view_frame)
        right = self._build_right_panel()
        main = QHBoxLayout()
        main.setSpacing(12)
        main.addLayout(left)
        main.addLayout(center, 1)
        main.addLayout(right)
        bl = QVBoxLayout(body)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(8)
        bl.addLayout(header)
        bl.addLayout(main, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(body)
        self._build_late_widgets(header)

    def _build_left_panel(self) -> QVBoxLayout:
        """왼쪽(이동): 카드 전체 + 영역 목록 (이전·다음 단추는 _build_right_panel 앞에서 만든 뒤 _left에 붙인다)."""
        self.card_map = CardMap()
        self.card_map.setMinimumSize(200, 150)
        self.card_map.picked.connect(self._pick_name)
        self.region_list = QListWidget()
        self.region_list.setFixedHeight(90)  # 영역 수에 맞춰 _fit_region_list가 줄인다 (남는 높이는 카드 전체로)
        self.region_list.setToolTip("영역 목록 (↑/↓로 고르고, Alt+←/→·Alt+↑/↓로도 옮깁니다)")
        self.region_list.currentRowChanged.connect(self._region_row_changed)
        for w in (self.card_map, self.region_list):
            w.setFixedWidth(LEFT_W)
        ll = QVBoxLayout()
        ll.setSpacing(6)
        ll.addWidget(QLabel("<b>카드 전체</b>"))
        ll.addWidget(self.card_map, 1)
        ll.addWidget(QLabel("<b>영역 목록</b>"))
        ll.addWidget(self.region_list)
        self._left = ll
        return ll

    def _build_region_head(self) -> QHBoxLayout:
        """가운데 머리: 영역 이름·상태 표시·알림 글."""
        self.region_title = QLabel()
        self.region_title.setStyleSheet("font-size: 15px; font-weight: 600; color: #1D1D1F;")
        self.status_badge = QLabel()
        self.pending_badge = QLabel("확정 전")
        self.pending_badge.setStyleSheet(_badge("확정 전", "#7B2CBF", solid=False))
        self.flash_label = FlashLabel()  # 늘 한 줄 (줄을 바꾸면 머리가 높아져 아래 그림 배율이 바뀌었다)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self.region_title)
        head.addWidget(self.status_badge)
        head.addWidget(self.pending_badge)
        head.addWidget(self.flash_label, 1)
        return head

    def _build_view_box(self) -> QFrame:
        """영역 그림 틀: 오른쪽 위 얇은 줄에 확대·축소, 그 아래 그림과 그 오른쪽에 고른 아이콘 확대 칸(mag). 색 설명(view_hint)도 만든다."""
        self.view = IconPlaceView()
        self.view.setMinimumWidth(VIEW_MIN_W)
        self.view.drawn.connect(self._drawn)
        self.view.picked.connect(self._pick_icon)
        self.view.zoomed.connect(self._zoomed)
        self.view_hint = QLabel('<span style="color:#2E8B57">■</span> 찾은 아이콘 &nbsp; '
                                '<span style="color:#1F6FEB">■</span> 고른 아이콘 &nbsp; '
                                '<span style="color:#E67E22">■</span> 예상 위치 &nbsp; '
                                '<span style="color:#D62828">■</span> 새로 잡은 자리 &nbsp; '
                                '<span style="color:#8A8A8A">■</span> 아이콘 아님·포함')
        self.view_hint.setStyleSheet("color: #6E6E73;")
        self.view_hint.setToolTip("빈 곳을 끌어 감싸면 새 자리 · 상자 테두리·모서리를 끌면 크기 바꾸기 · 아이콘 상자를 누르면 그 아이콘 고르기\n"
                                  "휠: 확대·축소 · 확대한 뒤 오른쪽(가운데) 단추로 끌면 옮기기")
        # 좁은 창에서 한 줄 설명이 창 최소 폭을 늘리지 않게 (잘리면 마우스를 올려 봄)
        self.view_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.zoom_out_btn = QPushButton("축소")  # 전각 ‘－’·‘＋’는 좁은 버튼에서 글자가 보이지 않았다
        self.zoom_in_btn = QPushButton("확대")
        self.fit_btn = QPushButton("화면 맞춤")
        self.zoom_label = QLabel("100%")
        self.zoom_label.setStyleSheet("color: #6E6E73; border: none;")
        self.zoom_label.setMinimumWidth(44)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_out_btn.setToolTip("축소 (휠을 아래로)")
        self.zoom_in_btn.setToolTip("확대 (휠을 위로: 마우스가 있는 곳을 크게)")
        self.fit_btn.setToolTip("그림 전체가 보이게 (영역을 옮기면 늘 화면 맞춤으로 엽니다)")
        self.zoom_out_btn.clicked.connect(lambda: self.view.zoom_by(0.8))
        self.zoom_in_btn.clicked.connect(lambda: self.view.zoom_by(1.25))
        self.fit_btn.clicked.connect(self.view.fit)
        view_tools = QHBoxLayout()
        view_tools.setContentsMargins(0, 0, 0, 0)
        view_tools.setSpacing(4)
        view_tools.addStretch(1)
        view_tools.addWidget(self.zoom_out_btn)
        view_tools.addWidget(self.zoom_label)
        view_tools.addWidget(self.zoom_in_btn)
        view_tools.addWidget(self.fit_btn)
        # 고른 아이콘 확대 칸 (고정 크기, 그림 오른쪽): 지금 자리, 새 자리를 그리거나 크기를 바꾸면 따라 그린다
        self.mag = QLabel()
        self.mag.setFixedSize(MAG_SIZE, MAG_SIZE)
        self.mag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mag.setWordWrap(True)
        self.mag.setStyleSheet("background: #FAFAFA; border: 1px solid #E5E5EA; border-radius: 6px; color: #8E8E93;")
        self.mag.setToolTip("고른 아이콘을 크게 봅니다 (파랑 = 지금 자리, 빨강 = 새로 잡는 자리)")
        self.mag.setProperty(ui_codes.IMAGE, True)
        self.view.box_moved.connect(self._update_mag)
        # 확대 칸 아래: 원문의 어느 [[…]]인가 (그림과 같은 눈높이에서 견주고, 오른쪽 칸은 원문이 다 쓴다)
        self.mag_title = QLabel("<b>고른 아이콘</b>")
        self.mag_where = QLabel()
        self.mag_where.setFixedWidth(MAG_SIZE)
        self.mag_where.setWordWrap(True)
        self.mag_where.setStyleSheet("color: #3A3A3C;")
        self.mag_where.setFont(source_font(self.mag_where.font(), 1))
        self.mag_where.setToolTip("고른 아이콘이 원문 몇 번 줄의 어느 [[…]]인가 (■ = 이 아이콘, □ = 같은 줄의 다른 아이콘)")
        mag_col = QVBoxLayout()
        mag_col.setSpacing(4)
        mag_col.addWidget(self.mag_title)
        mag_col.addWidget(self.mag)
        mag_col.addWidget(self.mag_where)
        mag_col.addStretch(1)
        pic_row = QHBoxLayout()
        pic_row.setSpacing(8)
        pic_row.addWidget(self.view, 1)
        pic_row.addLayout(mag_col)
        frame = QFrame()
        frame.setObjectName("viewframe")
        frame.setStyleSheet("QFrame#viewframe { background: white; border: 1px solid #E5E5EA; border-radius: 10px; }")
        vl = QVBoxLayout(frame)
        vl.setContentsMargins(6, 4, 6, 6)
        vl.setSpacing(2)
        _adopt(frame, (self.view, self.zoom_out_btn, self.zoom_label, self.zoom_in_btn, self.fit_btn,
                       self.mag_title, self.mag, self.mag_where))
        vl.addLayout(view_tools)
        vl.addLayout(pic_row, 1)
        self.view_frame = frame
        return frame

    def _build_icon_panel(self) -> None:
        """‘이 영역의 아이콘’ 칸 (self.icon_panel): 아이콘 띠(가로로 놓고 넘치면 다음 줄) + 고른 아이콘 조작 한 줄."""
        self.icon_list = QListWidget()
        self.icon_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.icon_list.setFlow(QListView.Flow.LeftToRight)
        self.icon_list.setWrapping(True)
        self.icon_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.icon_list.setSpacing(2)
        self.icon_list.setMinimumHeight(ICON_ROW_H + 8)
        self.icon_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.icon_list.setStyleSheet("QListWidget { border: none; background: white; }"
                                     "QListWidget::item { background: transparent; }"
                                     "QListWidget::item:selected { background: transparent; }")
        self.icon_list.itemSelectionChanged.connect(self._icon_selection_changed)
        self.icon_list.installEventFilter(self)  # 띠 폭이 바뀌면(창 크기와 따로 배치가 바뀔 때도) 4칸 높이를 다시 맞춘다
        self.same_shape = QCheckBox("같은 모양에 모두 적용")
        self.same_shape.setChecked(True)
        self.same_shape.setToolTip("이름을 정하면 프로젝트 안의 모양이 같은 이름 없는 아이콘에도 같은 이름을 적습니다 (확정 전)")
        self.save_btn = QPushButton("이 자리로 저장")
        self.add_btn = QPushButton("아이콘 추가")
        self.del_btn = QPushButton("삭제 (아이콘 아님)")
        self.merge_btn = QPushButton("합치기")
        self.restore_btn = QPushButton("되돌리기")
        self.sentence_btn = QPushButton(SENTENCE_TEXT)
        self.absorb_btn = QPushButton("옆 아이콘에 포함됨")
        self.overlap_btn = QPushButton("겹친 아이콘 흡수")
        self.save_btn.setToolTip("고른 아이콘을 그림에서 끌어 감싼 자리로 다시 자릅니다 (바로 저장, Ctrl+S)")
        self.add_btn.setToolTip("원문에 빠진 아이콘: 그림에서 끌어 감싼 뒤 누르세요. 원문에 [[?]]가 하나 늘어납니다")
        self.del_btn.setToolTip("고른 아이콘을 ‘아이콘 아님’으로 합니다 (확정하면 원문에서 빠짐)")
        self.merge_btn.setToolTip("2개 이상 고르면 하나의 아이콘으로 합칩니다 (나머지는 원문에서 빠짐)")
        self.restore_btn.setToolTip("‘아이콘 아님’·포함으로 정한 자리를 다시 아이콘으로 되돌립니다")
        self.save_btn.clicked.connect(self._save_box)
        self.add_btn.clicked.connect(self._add_box)
        self.del_btn.clicked.connect(self._delete)
        self.merge_btn.clicked.connect(self._merge)
        self.restore_btn.clicked.connect(self._restore)
        self.sentence_btn.clicked.connect(self._toggle_sentence)
        self.absorb_btn.clicked.connect(self._absorb)
        self.overlap_btn.clicked.connect(self._absorb_overlaps)
        for b in (self.absorb_btn, self.overlap_btn):
            b.hide()
        icons_body = QWidget()
        # 버튼 코드 순서 (01~09): 같은 모양 · 저장 · 추가 · 삭제 · 합치기 · 되돌리기 · 문장 · 포함 · 흡수
        _adopt(icons_body, (self.icon_list, self.same_shape, self.save_btn, self.add_btn, self.del_btn, self.merge_btn,
                            self.restore_btn, self.sentence_btn, self.absorb_btn, self.overlap_btn))
        # 띠 오른쪽 한 열 (01~04 차례): 같은 모양에 모두 적용 · 이 자리로 저장 · 아이콘 추가 · 삭제.
        # 1.41: 2x2였을 때는 띠에 아이콘이 한 줄에 1칸만 들어갔다 — 한 열로 좁혀 아이콘을 한 줄에 2칸씩 보인다.
        # (조작 줄에 다 두면 작은 노트북에서 창 최소 폭이 화면보다 넓어졌다.) 버튼 코드는 _adopt 순서라 자리가 바뀌어도 같다.
        side_box = QVBoxLayout()
        side_box.setSpacing(4)
        for w in (self.same_shape, self.save_btn, self.add_btn, self.del_btn):
            side_box.addWidget(w)
        side_box.addStretch(1)
        strip = QHBoxLayout()
        strip.setSpacing(8)
        strip.addWidget(self.icon_list, 1)
        strip.addLayout(side_box)
        # 조작 줄: 아이콘 단위(합치기·되돌리기·포함·흡수)는 왼쪽, 문장 단위(이 문장만 원본 그대로)는 오른쪽 끝
        acts = QHBoxLayout()
        acts.setSpacing(4)
        for b in (self.merge_btn, self.restore_btn, self.absorb_btn, self.overlap_btn):
            acts.addWidget(b)
        acts.addStretch(1)
        acts.addWidget(self.sentence_btn)
        il = QVBoxLayout(icons_body)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(4)
        il.addLayout(strip)
        il.addLayout(acts)
        self.icon_panel = _panel("이 영역의 아이콘", icons_body)

    def _build_source_panel(self) -> None:
        """‘원문’ 칸 (self.source_panel): 안내 · 읽은 결과(줄마다 ‘사용’) · 편집 칸 · 도구."""
        self.info = hint_bar("", "info")
        self.info.setTextFormat(Qt.TextFormat.RichText)
        self.readings = ReadingsTable()
        # ‘사용’ 단추는 읽은 결과 표의 각 줄 왼쪽 칸(읽은 방식 이름 아래)에 붙는다 (_fill_picks)
        self.pick_buttons: list[QPushButton] = []
        self.edit = QPlainTextEdit()
        self._read_lines = 0  # 읽은 결과 중 가장 긴 것의 줄 수 (편집 칸 높이: _fit_edit)
        self.edit.setFont(source_font(self.edit.font(), 3))
        self.edit.setPlaceholderText("원문 (줄바꿈 그대로. 태그 칸은 한 줄에 하나. 아이콘은 [[이름]]). "
                                     "맞으면 고치지 않고 확정해도 ‘사람이 확인’이 됩니다")
        self.para_note = QLabel("<b>[====]</b>: 문단 나눔 (문단마다 다른 글꼴)")
        self.para_note.setStyleSheet("color: #6E6E73;")
        self.para_note.hide()
        # 글이나 칸 폭이 바뀌어 줄 수(접힌 줄 포함)가 달라지면 높이를 다시 맞춘다
        self.edit.textChanged.connect(self._fit_edit)
        self.edit.installEventFilter(self)
        self.reread_btn = QPushButton("이 영역 다시 읽기")
        self.reread_btn.clicked.connect(self._reread)
        self.reread_model = QComboBox()
        for k, t in REREAD_MODELS:
            self.reread_model.addItem(t, k)
        self.reread_model.setToolTip("다시 읽을 방식 (정밀 읽기가 더 정확하지만 느리고 사용량이 많음)")
        self.reread_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.keep_btn = QPushButton(KEEP_LABEL)
        self.keep_btn.setCheckable(True)
        self.keep_btn.setToolTip("이 영역은 글자 없이 아이콘(그림)만 있습니다.\n번역·글자 지우기·한글 넣기를 하지 않고 원본 그대로 둡니다 "
                                 "(다시 누르면 풀림).")
        self.keep_btn.clicked.connect(self._toggle_keep)
        # 문단 나눔 [====]: ‘문단마다 다른 글꼴’ 영역에서 커서가 있는 줄 위에 나눔 줄을 넣는다 (지우려면 그 줄을 지움)
        self.para_btn = QPushButton("[====] 문단 나눔")  # 짧게: ‘원본 그대로’와 한 줄에 오른쪽 칸(가로 스크롤 없음) 폭 안에 들어가게
        self.para_btn.clicked.connect(self._insert_paragraph_mark)
        # 도구: 좁은 오른쪽 칸에 맞게 두 줄 (다시 읽기 + 방식 / 문단 나눔 · 원본 그대로)
        tools = QGridLayout()
        tools.setHorizontalSpacing(6)
        tools.setVerticalSpacing(4)
        tools.addWidget(self.reread_btn, 0, 0)
        tools.addWidget(self.reread_model, 0, 1)
        tools.addWidget(self.para_btn, 1, 0)
        tools.addWidget(self.keep_btn, 1, 1)
        tools.setColumnStretch(1, 1)
        src_body = QWidget()
        # 버튼 코드 순서 (10~12): 다시 읽기 · 문단 나눔 · 원본 그대로
        _adopt(src_body, (self.info, self.readings, self.edit, self.para_note, self.reread_btn, self.reread_model,
                          self.para_btn, self.keep_btn))
        sl = QVBoxLayout(src_body)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(6)
        sl.addWidget(self.info)
        sl.addWidget(self.readings)
        sl.addWidget(self.edit, 1000)  # 빈 곳(아래 stretch)보다 먼저 자란다, _fit_edit가 정한 높이까지 (0이면 192px에서 멈췄다)
        sl.addWidget(self.para_note)
        sl.addLayout(tools)
        sl.addStretch(1)
        src_scroll = QScrollArea()
        src_scroll.setWidgetResizable(True)
        src_scroll.setFrameShape(QFrame.Shape.NoFrame)
        src_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        src_scroll.setWidget(src_body)
        self.source_panel = _panel("원문", src_scroll)

    def _build_center(self, head: QHBoxLayout, view_frame: QFrame) -> QVBoxLayout:
        """가운데(그림 작업): 영역 머리 · 영역 그림(가장 크게) · 색 설명 · 아이콘 칸."""
        cl = QVBoxLayout()
        cl.setSpacing(6)
        cl.addLayout(head)
        cl.addWidget(view_frame, 1)
        cl.addWidget(self.view_hint)
        cl.addWidget(self.icon_panel)
        return cl

    def _build_right_panel(self) -> QVBoxLayout:
        """오른쪽(글·확정): 원문 칸(맨 위부터) · 큰 확정 단추 · ◀◀ 확정 → 이전 문제 · 단축키 안내.
        왼쪽 칸 아래에 이전·다음 영역·다음 카드 단추와 안내도 붙인다."""
        # 왼쪽 칸 아래: ◀ 이전 영역 | 다음 영역 ▶, 다음 카드 ▶▶, 안내
        # 자주 쓰지 않는 이동 단추 5개는 작은 한 줄에: ◀ ▶ (영역) · ◀◀ ▶▶ (문제 카드, 맨 나중에 만들어 가운데에 끼운다) · 카드▶ (다음 카드)
        pn = QHBoxLayout()
        pn.setSpacing(3)
        pn.addWidget(self.nav_btns["prev"])
        pn.addWidget(self.nav_btns["next"])
        pn.addWidget(self.nav_btns["next_card"])
        self._nav_row = pn
        for k, text in (("prev", "◀"), ("next", "▶"), ("next_card", "카드▶")):
            self._compact_nav(self.nav_btns[k], text)
        self._left.addLayout(pn)
        nav_hint = QLabel(NAV_HINT)
        nav_hint.setWordWrap(True)
        nav_hint.setStyleSheet("color: #8E8E93;")
        nav_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._left.addWidget(nav_hint)
        self.source_panel.setMinimumWidth(RIGHT_MIN_W)
        self.source_panel.setMaximumWidth(RIGHT_W)
        make_big_primary(self.confirm_btn)
        # 영역·문제 카드 이동 키는 왼쪽 칸 아래에 있으므로 여기서는 이 칸의 키만
        hint = QLabel("Ctrl+Enter 확정 · Ctrl+S 자리 저장")
        hint.setStyleSheet("color: #8E8E93")
        hint.setToolTip("Ctrl+Enter 확정 · Ctrl+S 이 자리로 저장 · " + NAV_HINT)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        # 글이 길어져도 창 최소 폭을 늘리지 않는다 (좁으면 잘려 보이고, 마우스를 올리면 다 보인다)
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        rl = QVBoxLayout()
        rl.setSpacing(6)
        rl.addWidget(self.source_panel, 1)
        rl.addWidget(self.confirm_btn)
        prev_sp = self.nav_btns["prev_bad"].sizePolicy()
        prev_sp.setRetainSizeWhenHidden(True)  # 숨겨도 자리는 남긴다: 확정 단추가 내려가 다른 단추가 그 자리에 오지 않게
        self.nav_btns["prev_bad"].setSizePolicy(prev_sp)
        rl.addWidget(self.nav_btns["prev_bad"])
        rl.addWidget(hint)
        rl.addWidget(self.close_btn, alignment=Qt.AlignmentFlag.AlignRight)  # 닫기는 모든 창에서 오른쪽 아래
        return rl

    def _build_bottom_row(self) -> None:
        """이동·확정·목록으로 단추 (예전 아래 줄에 있던 것. 자리는 머리·왼쪽·오른쪽 칸으로 나뉘었다)."""
        self.close_btn = QPushButton("목록으로")
        self.close_btn.setAutoDefault(False)
        self.close_btn.clicked.connect(self.close)
        self.nav_btns: dict[str, QPushButton] = {}
        for kind, text, tip in (
                ("prev_bad", PREV_CONFIRM_TEXT, "이 영역을 확정하고 앞쪽에서 고칠 것·볼 것(사전과 비슷한 모양으로 채운 아이콘 이름 포함)이 있는 영역으로"),
                ("prev", "◀ 이전 영역", "목록 순서로 앞 영역으로 (Alt+← 또는 Alt+↑, 첫 영역에서는 마지막 영역으로)"),
                ("next", "다음 영역 ▶", "목록 순서로 다음 영역으로 (Alt+→ 또는 Alt+↓, 마지막 영역에서는 첫 영역으로)"),
                ("next_card", "다음 카드 ▶▶", "다음 카드의 첫 문제 영역으로")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setAutoDefault(False)
            b.clicked.connect(self._confirm_prev if kind == "prev_bad" else (lambda _c=False, k=kind: self._go(k)))
            self.nav_btns[kind] = b
        self.confirm_btn = QPushButton(NEXT_CONFIRM_TEXT)
        self.confirm_btn.setStyleSheet(PRIMARY_QSS)
        self.confirm_btn.setAutoDefault(False)
        self.confirm_btn.setToolTip("확정 전 아이콘 이름을 원문에 넣고, 원문을 ‘사람이 확인’으로 저장합니다 (Ctrl+Enter)")
        self.confirm_btn.clicked.connect(self._confirm_next)
        for b in (*self.nav_btns.values(), self.confirm_btn, self.close_btn, self.reread_btn, self.keep_btn):
            b.setMinimumWidth(b.sizeHint().width())

    @staticmethod
    def _compact_nav(b: QPushButton, text: str) -> None:
        """왼쪽 칸의 작은 이동 단추: 짧은 글·작은 글씨, 칸 폭(LEFT_W)을 넓히지 않게 폭은 나눠 쓴다 (전체 이름은 말풍선)."""
        b.setText(text)
        f = b.font()
        f.setPointSizeF(max(8.0, f.pointSizeF() - 1.5))
        b.setFont(f)
        b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        b.setMinimumWidth(0)
        b.setStyleSheet("padding: 3px 2px;")

    def _build_float_save(self) -> None:
        """상자를 그리면 상자 바깥 모서리에 뜨는 작은 ‘저장 (Enter)’ 단추 (그림 틀의 자식). 코드는 맨 뒤 (다른 번호를 밀지 않는다)."""
        b = QPushButton("저장 (Enter)", self.view)
        b.setObjectName("float_save_btn")
        b.setProperty(ui_codes.LATE, True)  # 그때그때 뜨는 단추: 고정 버튼 목록(시험·코드 표)에서 빠지고
        b.setProperty(ui_codes.LAST, True)  # 코드는 읽은 결과 단추들(LATE)보다도 뒤
        b.setAutoDefault(False)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setStyleSheet(PRIMARY_QSS.replace("padding: 6px 18px; min-height: 22px;", "padding: 2px 10px; min-height: 16px;")
                        .replace("border-radius: 8px", "border-radius: 6px"))  # 그림을 덜 가리게 작게
        b.setToolTip("방금 그린 자리를 저장합니다 (Enter 또는 Ctrl+S). 다른 곳을 누르면 사라집니다")
        b.adjustSize()
        b.hide()
        b.clicked.connect(self._save_box)
        self.float_btn = b
        self.view.float_btn = b

    def _sync_float(self) -> None:
        """새 자리 상자를 다 그렸고 저장할 수 있으면 떠 있는 단추를 보이고, 아니면 숨긴다."""
        b = getattr(self, "float_btn", None)
        if b is None:
            return
        v = self.view
        want = v.new is not None and not v.drawing() and self.save_btn.isEnabled() and not self._pm_null()
        if want and not b.isVisible():
            b.show()
            app = QApplication.instance()
            if app is not None:
                app.installEventFilter(self)
        elif not want and b.isVisible():
            b.hide()
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
        if want:
            v.place_float()

    def _pm_null(self) -> bool:
        return self.view._pm.isNull()

    def _float_event(self, obj, ev) -> bool:
        """떠 있는 단추가 보이는 동안: Enter(글 입력 칸이 아닐 때)로 저장, 다른 곳을 누르면 숨김. 처리했으면 True."""
        b = getattr(self, "float_btn", None)
        if b is None or not b.isVisible():
            return False
        t = ev.type()
        if t == QEvent.Type.KeyPress and ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and ev.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
            fw = QApplication.focusWidget()
            if isinstance(fw, (QPlainTextEdit, QLineEdit)) or isinstance(obj, (QPlainTextEdit, QLineEdit)):
                return False
            if not (isinstance(obj, QWidget) and obj.window() is self.window()):
                return False
            self._save_box()
            return True
        if t == QEvent.Type.MouseButtonPress and isinstance(obj, QWidget) and obj.window() is self.window():
            if obj is b or b.isAncestorOf(obj):
                return False
            if obj is self.view:
                return False  # 그림 위: 그리기·크기 바꾸기가 끝나면 _drawn이 다시 정한다
            b.hide()
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
        return False

    def _build_late_widgets(self, header: QHBoxLayout) -> None:
        """맨 나중에 만드는 단추(버튼 코드가 밀리지 않게)·기본 단추 해제·단축키."""
        # 카드 단위로 영역 고치기 (영역 지정 창을 이 카드로 연다). 버튼 코드가 밀리지 않게 맨 나중에 만든다
        self.card_regions_btn = QPushButton("이 카드 영역 고치기")
        self.card_regions_btn.setAutoDefault(False)
        self.card_regions_btn.setToolTip("영역 지정 창을 이 카드로 엽니다. ‘이 카드만 따로 영역’으로 이 카드의 영역 상자만 "
                                         "옮기거나 크기를 바꿀 수 있습니다.\n상자가 바뀐 카드는 아이콘을 다시 찾습니다 "
                                         "(글은 ‘이 영역 다시 읽기’로 다시 읽으세요).")
        self.card_regions_btn.clicked.connect(self._edit_card_regions)
        header.addWidget(self.card_regions_btn)
        # 이전·다음 문제 카드 (고칠 것·볼 것 영역이 있는 카드의 첫 문제 영역). 버튼 코드가 밀리지 않게 맨 뒤(2B-23·24)
        for at, (kind, text, tip) in enumerate((("prev_card_bad", "◀◀", "이전 문제 카드: 앞쪽에서 고칠 것·볼 것 영역이 있는 "
                                                                         "가장 가까운 카드의 첫 문제 영역으로 (Alt+Shift+←)"),
                                                ("next_card_bad", "▶▶", "다음 문제 카드: 뒤쪽에서 고칠 것·볼 것 영역이 있는 "
                                                                         "가장 가까운 카드의 첫 문제 영역으로 (Alt+Shift+→)")), 2):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setAutoDefault(False)
            self._compact_nav(b, text)
            b.clicked.connect(lambda _c=False, k=kind: self._go(k))
            self.nav_btns[kind] = b
            self._nav_row.insertWidget(at, b)  # 단추 코드는 만든 순서 그대로 (줄 안 자리만 가운데)
        for b in (self.save_btn, self.add_btn, self.del_btn, self.merge_btn, self.restore_btn, self.sentence_btn,
                  self.absorb_btn, self.overlap_btn, self.zoom_in_btn, self.zoom_out_btn, self.fit_btn):
            b.setAutoDefault(False)
        self._build_float_save()
        self.view.box_moved.connect(self._sync_float)
        for keys, fn in (("Ctrl+Return", self._confirm_shortcut), ("Ctrl+Enter", self._confirm_shortcut),
                         ("Ctrl+S", self._save_shortcut),
                         ("Alt+Down", lambda: self._go("next")), ("Alt+Up", lambda: self._go("prev")),
                         ("Alt+Right", lambda: self._go("next")), ("Alt+Left", lambda: self._go("prev")),
                         ("Alt+Shift+Right", lambda: self._go("next_card_bad")),
                         ("Alt+Shift+Left", lambda: self._go("prev_card_bad"))):
            QShortcut(QKeySequence(keys), self, activated=fn)

    def resizeEvent(self, e):  # noqa: N802 - Qt 이름
        super().resizeEvent(e)
        if hasattr(self, "icon_list"):
            self._fit_icon_strip()

    def hideEvent(self, e):  # noqa: N802 - Qt 이름
        if getattr(self, "float_btn", None) is not None and self.float_btn.isVisible():
            self.float_btn.hide()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)  # 떠 있는 단추를 위해 건 앱 필터 (창이 숨으면 뗀다)
        super().hideEvent(e)

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt 이름
        if obj is not getattr(self, "icon_list", None) and self._float_event(obj, ev):
            return True
        if obj is getattr(self, "icon_list", None) and ev.type() == QEvent.Type.Resize                 and ev.size().width() != ev.oldSize().width():
            QTimer.singleShot(0, self, self._fit_icon_strip)  # 크기를 바꾸는 신호 안에서 다시 크기를 바꾸지 않게
        if obj is getattr(self, "edit", None) and ev.type() == QEvent.Type.Resize \
                and ev.size().width() != ev.oldSize().width():
            QTimer.singleShot(0, self, self._fit_edit)  # 폭이 바뀌면 접히는 줄 수가 달라진다
        return super().eventFilter(obj, ev)

    def _icon_card_w(self) -> int:
        """아이콘 한 칸 폭: 보통 ICON_CARD_W. 띠에 그 폭으로 2칸이 안 들어가면 ICON_MIN_W까지 좁혀 2칸씩."""
        vw = self.icon_list.viewport().width() - 4
        if vw >= 2 * (ICON_CARD_W + 4):
            return ICON_CARD_W
        half = vw // 2 - 4
        return half if half >= ICON_MIN_W else ICON_CARD_W

    @staticmethod
    def _size_icon_row(it: QListWidgetItem, row: QWidget, w: int) -> None:
        row.setFixedWidth(w)  # 띠에 가로로 놓으므로 칸 폭을 같게 (긴 상태 글은 줄을 바꾼다)
        h = row.heightForWidth(w) if row.hasHeightForWidth() else row.sizeHint().height()
        it.setSizeHint(QSize(w, max(ICON_ROW_H, h)))

    def _fit_icon_strip(self) -> None:
        """아이콘 띠 높이: 아이콘 수와 상관없이 아이콘 4칸이 보이는 높이 (한 줄에 4칸이 안 들어가면 줄을 늘림, 2줄까지).
        더 많으면 띠 안에서 스크롤, 적으면 빈칸 (영역마다 띠 높이가 바뀌어 그림이 움직이지 않게). 남는 높이는 그림에 준다."""
        cw = self._icon_card_w()
        for i in range(self.icon_list.count()):  # 띠 폭이 바뀌면 칸 폭도 (좁으면 2칸씩 들어가게 좁힘)
            it = self.icon_list.item(i)
            row = self.icon_list.itemWidget(it)
            if row is not None and row.width() != cw:
                self._size_icon_row(it, row, cw)
        per = max(1, (self.icon_list.viewport().width() - 4) // (cw + 4))
        # 좁아서 한 줄에 1칸이면 4줄이 되어 영역 그림보다 커진다: 2줄까지만 (나머지는 띠 안에서 스크롤)
        rows = min(-(-ICON_STRIP_CARDS // per), 2)
        row_h = max([ICON_ROW_H] + [self.icon_list.item(i).sizeHint().height() for i in range(self.icon_list.count())])
        self.icon_list.setFixedHeight(rows * (row_h + 4) + 8)

    def _save_shortcut(self) -> None:
        """Ctrl+S = ‘이 자리로 저장’ (버튼을 누를 수 있을 때만: 새 자리를 그리지 않았으면 아무것도 하지 않는다)."""
        if self.save_btn.isEnabled() and self.save_btn.isVisible():
            self._save_box()

    # ------------------------------------------------------------ 데이터
    def _fetch(self) -> None:
        self._refresh_pending = False
        try:
            self.cards = list(self.rows_fn() or [])
        except Exception as e:  # noqa: BLE001
            # 뒤에서 다시 읽는 스레드가 추출 결과 파일을 바꿔 쓰는 순간에 읽으면 잠깐 실패할 수 있다: 목록을 비우면 ‘보여 줄
            # 영역이 없습니다’가 떠 창을 다시 열어야 했다 (8쪽). 예전 목록을 그대로 두고 조금 뒤 다시 읽는다
            logging.getLogger("cardtranslater.ui").warning("카드 보기 목록을 읽지 못함 (예전 목록 유지)", exc_info=True)
            if not self.cards:
                self._flash(f"목록을 읽지 못했습니다: {e}", "warn")
            QTimer.singleShot(1500, self, self._retry_fetch)
            return
        self.nav.set_rows(self.cards)
        try:
            self._reading = {_nk(k) for k in (self.reading_fn() if self.reading_fn else set())}
        except Exception:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            self._reading = set()

    def _refetch(self) -> None:
        """저장한 뒤 목록을 새로. 목록 창은 카드 목록을 들고 있다가 changed를 받아야 다시 읽는다: 알리지 않고 _fetch만
        하면 예전 목록이 온다 (방금 넣은 아이콘이 없어 이름 제안을 건너뛰었다)."""
        self.changed.emit()
        self._fetch()

    def _retry_fetch(self) -> None:
        """목록을 잠깐 못 읽었을 때 조금 뒤 다시 (사람이 조작 중이면 쉴 때)."""
        try:
            if not self.isVisible():
                return
            if self._idle():
                self.refresh()
            else:
                QTimer.singleShot(1500, self, self._retry_fetch)
        except RuntimeError:  # 창이 이미 지워짐
            pass

    @staticmethod
    def is_problem(r: dict) -> bool:
        return card_nav.is_problem(r)  # CardNav와 같은 기준 (시험은 card_nav.is_problem을 바꿔 끼운다)

    def _eff_status(self, r: dict) -> str:
        return self.nav.eff_status(r)

    def _initial_key(self, start: tuple) -> tuple | None:
        return self.nav.initial_key(start)

    def _region(self) -> dict | None:
        return self.nav.region(self.key)

    def _card(self) -> dict | None:
        return self.nav.card(self.key)

    def _dirty(self) -> bool:
        return self.key is not None and self.edit.toPlainText() != self._orig_text

    # ------------------------------------------------------------ 아이콘 목록 조작
    def _row_focused(self, occ: str) -> None:
        if occ == self._cur_occ:
            return
        self.icon_list.clearSelection()
        for i in range(self.icon_list.count()):
            if self.icon_list.item(i).data(Qt.ItemDataRole.UserRole) == occ:
                self.icon_list.item(i).setSelected(True)
                self.icon_list.setCurrentRow(i)
                break

    def _icon_selection_changed(self) -> None:
        if self._loading:
            return
        self._mark_rows()
        cur = self.icon_list.currentItem()
        occ = cur.data(Qt.ItemDataRole.UserRole) if cur is not None and cur.isSelected() else None
        if occ is None:
            sel = self._selected()
            occ = sel[0]["occ"] if sel else None
        if occ is not None and occ != self._cur_occ:
            self._cur_occ = occ
            reg = self._region()
            if reg is not None:
                self._fill_view(reg)
        self._icon_tools()
        self._repaint_marks()

    def _repaint_marks(self) -> None:
        sel = {e["occ"] for e in self._selected()}
        self.view.marks = [(*m[:4], bool(m[5]) and m[5] in sel, m[5]) if len(m) > 5 else m for m in self.view.marks]
        self.view.update()

    def _drawn(self) -> None:
        self._icon_tools()
        if self.view.new is not None and self.save_btn.isEnabled():
            self._flash("새 자리를 잡았습니다. ‘이 자리로 저장’(Ctrl+S)을 누르면 저장됩니다"
                        + (" (원문에 빠진 아이콘이면 ‘아이콘 추가’)" if self.add_btn.isEnabled() else ""))
        self._sync_float()

    def _pick_icon(self, occ: str) -> None:
        """그림에서 다른 아이콘 상자를 눌렀다: 목록에서 그 아이콘을 고른다 (그 상자의 테두리를 끌어 크기를 바꿀 수 있게)."""
        for i in range(self.icon_list.count()):
            it = self.icon_list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == occ:
                self.icon_list.clearSelection()
                it.setSelected(True)
                self.icon_list.setCurrentItem(it)
                self.icon_list.scrollToItem(it)
                return

    def _update_mag(self) -> None:
        pm = self.view.focus_crop(self.mag.size() - QSize(8, 8))
        if pm.isNull():
            self.mag.setPixmap(QPixmap())
            self.mag.setText("아이콘을 고르면\n크게 보입니다")
        else:
            self.mag.setText("")
            self.mag.setPixmap(pm)

    def _zoomed(self, z: float) -> None:
        self.zoom_label.setText(f"{round(z * 100)}%")

    def _guard(self) -> bool:
        """원문 칸을 고쳐 둔 채 아이콘을 바꾸면 원문 칸을 새로 채우므로 먼저 묻는다."""
        if not self._dirty():
            return True
        r = ask_choice(self, "고친 원문이 있습니다", "아이콘을 바꾸면 원문 칸을 새로 채웁니다. 고친 원문은 사라집니다.",
                       [("계속", "destructive"), ("취소", "reject")], default=1)
        return r == 0

    def _name_edited(self, occ: str, name: str) -> None:
        """이름을 적었다: ‘확정 전’으로 적어 둔다 (원문은 확정할 때 바뀜). 같은 모양 모두 적용이 켜져 있으면 모두.
        자리를 먼저 저장할 때 묻는 창이 뜨면 입력 칸이 포커스를 잃어 같은 신호가 또 올 수 있다: 한 번만 처리한다."""
        if getattr(self, "_naming", False):
            return
        self._naming = True
        try:
            self._name_edited_now(occ, name)
        finally:
            self._naming = False

    def _name_edited_now(self, occ: str, name: str) -> None:
        e = next((x for x in self._entries if x["occ"] == occ), None)
        if e is None or self._loading or self._rereading:
            return
        if name == e["name"]:
            return
        if not self._guard():
            self._schedule_reload()  # 적던 값을 되돌린다
            return
        notes = []
        if name and self.view.new and self._cur_entry() is not None and self._cur_entry()["occ"] == occ:
            # 이 아이콘의 자리를 새로 잡고 저장하지 않은 채 이름을 적었다: 다시 그리면 잡은 상자가 사라졌다. 자리를 먼저 저장
            stored = self._store_box(self.view.new, e)
            if stored is None:  # 취소했거나 저장하지 못함: 상자와 적은 이름을 그대로 둔다 (다시 Enter로 적는다)
                return
            saved_occ, box_msg = stored
            notes.append("자리도 저장함")
            if box_msg:
                notes.append(box_msg)
            self._fresh_reread.discard(_nk(self.key))
            self._icons_touched.add(_nk(self.key))
            self._refetch()
            e = next((x for _c, r in self.flat for x in r.get("icons") or [] if x["occ"] == occ), e)
            if saved_occ != occ:  # 상자는 다른 [[?]]의 자리로 저장했다: 이름은 적은 줄(occ)에 그대로
                self._cur_occ = occ
        flat_icons = [x for _c, r in self.flat for x in r.get("icons") or []]
        targets = self.cmd.name_targets(e, flat_icons, self.same_shape.isChecked())
        if name:
            name, more = self.cmd.resolve_name(e, name, targets)
            notes += more
        rows = self.cmd.name_rows(targets, name)
        try:
            self.cmd.stage_names(rows)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "이름을 적지 못했습니다", ex)
            return
        self.changed.emit()
        self._cur_occ = occ
        self._reread_when_done = _nk(self.key) if name else None  # 마지막 이름이었으면 다시 그린 뒤 정밀 읽기로
        self._schedule_reload(discard=True)  # 고친 원문은 버린다고 했다: 확정 전 이름이 든 미리 보기로 새로 채운다
        n = len(targets) - 1
        warn = any("다른 아이콘" in x for x in notes)
        self._flash(f"이름을 적었습니다 (확정 전)" + (f" · 같은 모양 {n}개에도" if n else "")
                    + "".join(f" · {x}" for x in notes), "warn" if warn else "info")

    def _schedule_reload(self, discard: bool = False) -> None:
        """입력 칸의 신호 안에서 줄을 지우지 않게 이벤트 루프에서 다시 그린다. discard: 고친 원문을 버리고 새로 채운다."""
        self._discard_edit = getattr(self, "_discard_edit", False) or discard
        if self._pending_reload:
            return
        self._pending_reload = True

        def run():
            self._pending_reload = False
            discard_now, self._discard_edit = self._discard_edit, False
            self._reload(discard=discard_now)
            named, self._reread_when_done = getattr(self, "_reread_when_done", None), None
            # 이름을 적은 영역에 아직 있을 때만 (다른 영역을 눌러 이름 칸을 떠났으면 그 영역을 읽지 않는다. 확정하면 뒤에서 읽는다)
            if named is not None and self.key is not None and named == _nk(self.key) and self._icons_ready() \
                    and service.engine_status().get(self.engine or service.get_settings().engine):
                self._reread(double=True)
        QTimer.singleShot(0, self, run)

    def _reload(self, keep_occ: str | None = None, discard: bool = False) -> None:
        """목록을 다시 받아 지금 영역을 다시 그린다 (고친 원문은 그대로, discard면 버림)."""
        text = self.edit.toPlainText() if self._dirty() and not discard else None
        self._fetch()
        self._show_region(self.key, prefill=text, keep_occ=keep_occ or self._cur_occ)

    def background_done(self, cells: list[dict]) -> None:
        """뒤에서 다시 읽기가 끝났다 (목록 창이 부른다). 지금 카드의 영역이면 다시 그리되, 사람이 상자를 그리거나 이름을
        적는 중이면 끝날 때까지 미룬다 (그린 상자·적던 이름이 사라지지 않게). 다른 카드면 ‘읽는 중’ 표시만 고친다."""
        card = self._card()
        mine = card is not None and any(_nk((c["file_dir"], c["page"])) == _nk(card["key"]) for c in cells)
        if not mine:
            try:
                self._reading = {_nk(k) for k in (self.reading_fn() if self.reading_fn else set())}
            except Exception:  # noqa: BLE001
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
            self._update_buttons()
            return
        self._refresh_pending = True
        self._refresh_when_idle()

    def _idle(self) -> bool:
        # 이름 칸에 커서만 있는 것은 적는 중이 아니다 (Enter 뒤에도 커서가 남아 다시 그리기가 끝없이 미뤄졌다)
        typing = self._typed_name() is not None
        editing = self.edit.hasFocus() and self._dirty()  # 원문 칸을 고치는 중 (다시 그리면 커서가 맨 앞으로 간다)
        return not (self._busy_depth or self._rereading or self._loading or self.view.new is not None
                    or self.view.drawing() or typing or editing)

    def _refresh_when_idle(self) -> None:
        try:
            if not self._refresh_pending or not self.isVisible():
                return
            if self._idle():
                self.refresh()
                self._flash("뒤에서 다시 읽기가 끝나 읽은 결과를 새로 보입니다")
            else:
                QTimer.singleShot(1500, self, self._refresh_when_idle)
        except RuntimeError:  # 창이 지워짐
            return

    def refresh(self) -> None:
        """목록 창이 바뀐 뒤 (뒤에서 다시 읽기 끝남 등) 다시 그린다."""
        self._card_cache.clear()
        self._reload()

    def _after_op(self, occ: str | None = None, msg: str = "", advance: str | None = None, icons: bool = True,
                  fetched: bool = False) -> None:
        """조작 뒤 다시 그린다. advance(조작 전 고른 자리 id)를 주면 다음 문제 아이콘으로 옮기고, 남은 문제가 없으면
        이 영역을 정밀 읽기로 다시 읽는다 (이 자리로 저장·아이콘 추가·삭제·합치기 뒤).
        icons=False: 아이콘 자리는 그대로인 조작 (원본 그대로 켜고 끄기).
        fetched=True: 바로 앞에서 _refetch를 했고 그 뒤 바뀐 것이 없다 (목록 전체를 두 번 그리지 않게)."""
        if self.key is not None:  # 아이콘을 바꿨다: 앞서 다시 읽은 결과는 지금 아이콘 자리와 맞지 않을 수 있다
            self._fresh_reread.discard(_nk(self.key))
            if icons:
                self._icons_touched.add(_nk(self.key))
        if not fetched:
            self._refetch()
        self._show_region(self.key, keep_occ=occ or self._cur_occ)
        if msg:
            self._flash(msg)
        if advance is not None:
            self._advance_icons(advance)

    def _advance_icons(self, from_occ: str) -> None:
        """다음 문제(이름 없음·위치 못 찾음) 아이콘으로: 목록에서 from_occ 뒤의 것 → 없으면 첫 문제 아이콘.
        문제가 하나도 없으면 새 아이콘 자리로 정밀 읽기를 다시 해 읽은 결과 표·원문 칸을 고친다."""
        probs = [e for e in self._entries if e.get("blocking")]
        if probs:
            order = [e["occ"] for e in self._entries]
            i = order.index(from_occ) if from_occ in order else -1
            nxt = next((e for e in self._entries[i + 1:] if e.get("blocking")), None) or probs[0]
            self._pick_icon(nxt["occ"])
            return
        reg = self._region()
        if reg is not None and self._entries and reg.get("kind") == "text" and isinstance(reg.get("source"), str):
            self._reread(double=True)

    def _icons_ready(self) -> bool:
        """이 창에서 아이콘 자리를 바꾼 영역의 아이콘을 모두 정했고, 그 뒤 정밀 읽기로 다시 읽지 않았나."""
        reg = self._region()
        return (reg is not None and _nk(reg["key"]) in self._icons_touched and bool(self._entries)
                and not any(e.get("blocking") for e in self._entries)
                and reg.get("kind") == "text" and isinstance(reg.get("source"), str))

    def _open_entries(self, entries: list[dict]) -> dict[str, str]:
        """확정된 아이콘은 [[?]] 자리로 연 뒤 자리 id를 돌려준다 (그 영역 토큰 수는 그대로)."""
        return self.cmd.open_entries(entries, self._entries)

    @busy
    def _delete(self) -> None:
        sel = [e for e in self._selected() if e["state"] not in ("not_icon", "absorbed")]
        if not sel or not self._guard():
            return
        was = self._cur_occ or sel[0]["occ"]
        try:
            self.cmd.set_not_icon(sel, self._entries)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "‘아이콘 아님’으로 정하지 못했습니다", ex)
            self._after_op()  # 새로 그리기만 (다음 아이콘으로 옮기거나 다시 읽지 않는다)
            return
        self._after_op(msg="‘아이콘 아님’으로 했습니다 (확정하면 원문에서 빠집니다)", advance=was)

    def _merge_plan(self) -> tuple[str | None, list[str]]:
        return card_icons.merge_plan(self._selected(), self._cur_occ)

    @busy
    def _merge(self) -> None:
        host, others = self._merge_plan()
        if not host or not others or not self._guard():
            return
        try:
            self.cmd.merge(host, others, self._entries)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "아이콘을 합치지 못했습니다", ex)
            return
        self._after_op(host, "아이콘을 합쳤습니다", advance=host)

    @busy
    def _restore(self) -> None:
        sel = [e for e in self._selected() if e["state"] in ("not_icon", "absorbed")]
        if not sel or not self._guard():
            return
        try:
            self.cmd.restore(sel)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "되돌리지 못했습니다", ex)
        self._after_op(msg="아이콘으로 되돌렸습니다")

    @busy
    def _absorb(self) -> None:
        e = self._cur_entry()
        if e is None or not self._run_host or not self._guard():
            return
        try:
            self.cmd.absorb(self._run_host, [e["occ"]])
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "아이콘을 합치지 못했습니다", ex)
            return
        self._after_op(self._run_host, "옆 아이콘에 포함했습니다")

    @busy
    def _absorb_overlaps(self) -> None:
        e = self._cur_entry()
        if e is None or not self._overlaps or not self._guard():
            return
        if self.view.new is not None:
            try:
                self.cmd.set_box(e["occ"], self.view.new)
            except ValueError as ex:
                show_problem(self, "자리를 저장하지 못했습니다", str(ex), "아이콘을 조금 더 크게 감싸 주세요.")
                return
            except Exception as ex:  # noqa: BLE001
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
                show_error(self, "자리를 저장하지 못했습니다", ex)
                return
        try:
            self.cmd.absorb(e["occ"], list(self._overlaps))
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "아이콘을 흡수하지 못했습니다", ex)
            return
        self._after_op(e["occ"], "겹친 아이콘을 흡수했습니다")

    def _sentence_tis(self) -> list[int]:
        return card_icons.sentence_tis(self._selected(), self._cur_entry())

    @busy
    def _toggle_sentence(self) -> None:
        tis = self._sentence_tis()
        anchor = self._entries[0]["occ"] if self._entries else None
        if not tis or anchor is None or not self._guard():
            return
        try:
            keep = self.cmd.toggle_sentence(anchor, tis)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "문장 원본 그대로를 바꾸지 못했습니다", ex)
            return
        self._after_op(msg="그 문장을 원본 그대로 둡니다" if keep else "그 문장을 다시 한글화합니다", icons=False)

    def _where(self, e: dict | None) -> str:
        """아이콘이 원문 몇 번 줄의 어느 [[…]]인가: ‘3번 줄 · ■を得る’ (이 아이콘 = ■, 같은 줄의 다른 아이콘 = □)."""
        line_no, snippet = self._where_parts(e)
        return f"{line_no} · {snippet}" if line_no else ""

    def _where_parts(self, e: dict | None) -> tuple[str, str]:
        """(‘3번 줄’, ‘■を得る’). 모르면 ("", "")."""
        return card_icons.where_parts((self._region() or {}).get("source"), e)

    def _box_owner(self, e: dict, box) -> dict | None:
        """방금 잡은 상자가 다른 ‘위치 못 찾음·이름 없음’ 아이콘의 예상 자리면 그 아이콘 (card_icons.box_owner)."""
        return card_icons.box_owner(self._place, self._entries, e, box)

    @busy
    def _save_box(self) -> None:
        box, e = self.view.new, self._cur_entry()
        if not box or e is None or not self._guard():
            return
        stored = self._store_box(box, e)
        if stored is not None:
            occ, extra = stored
            msg = "자리를 저장했습니다. 확정하면 이 영역을 다시 읽습니다"
            if extra:
                msg = extra if extra.startswith("두 아이콘") else f"{msg} ({extra})"
            self._suggest_then(occ, msg)

    def _store_box(self, box, e: dict) -> tuple[str, str] | None:
        """잡은 상자를 아이콘 e의 자리로 저장한다 (다른 [[?]]의 예상 자리 안이면 어느 것인지 묻고, 상자 크기·붙은 아이콘·
        순서도 묻는다). 돌려줌 (저장한 자리 id, 덧붙일 알림 글) — 취소했거나 저장하지 못했으면 None.
        ‘이 자리로 저장’과 상자를 잡은 채 이름을 적었을 때(_name_edited)가 함께 쓴다."""
        other = self._box_owner(e, box)
        if other is not None:
            c = ask_choice(self, "어느 아이콘의 자리인가요",
                           f"방금 잡은 자리는 고른 아이콘({self._where(e)})의 예상 자리 밖이고,\n"
                           f"원문의 다른 아이콘({self._where(other)})의 예상 자리 안에 있습니다.\n"
                           "어느 아이콘의 자리로 저장할까요?",
                           [("그 아이콘에 저장", "accept"), ("고른 아이콘에 저장", "destructive"), ("취소", "reject")],
                           default=0,
                           informative="다른 [[?]]에 저장하면 한글 넣기에서 아이콘이 원문의 다른 줄·자리에 들어갑니다.")
            if c == 0:
                e = other  # 고른 줄(_cur_occ)은 저장에 성공한 뒤에 바꾼다 (실패하면 목록과 어긋나지 않게)
            elif c != 1:
                return None
        prob = self.cmd.box_problem(e["occ"], box)
        if prob and ask_choice(self, "아이콘 상자 확인", prob,
                               [("다시 잡기", "reject"), ("그래도 아이콘 하나로 저장", "accept")], default=0,
                               informative="큰 아이콘은 모든 글자의 왼쪽·오른쪽에 있거나 한 줄을 아이콘이 다 차지할 때만 있습니다.") != 1:
            return None
        try:
            r = self.cmd.set_box(e["occ"], box)
        except ValueError as ex:
            show_problem(self, "자리를 저장하지 못했습니다", str(ex), "아이콘을 조금 더 크게 감싸 주세요.")
            return None
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "자리를 저장하지 못했습니다", ex)
            return None
        self._cur_occ = e["occ"]
        # 바로 옆에 붙은 [[?]]를 못 찾았거나(run_unfound) 상자 안에 다른 [[?]]가 더 있다(box_rest): 한 번만 묻고 한꺼번에 합친다
        run, rest = list(r.get("run_unfound") or []), list(r.get("box_rest") or [])
        merged: list[str] = []
        if run or rest:
            n = len(run) + len(rest)
            if rest:
                title, text = "나머지 아이콘", (f"방금 잡은 상자 안에 원문의 다른 아이콘([[?]])이 더 있습니다.\n"
                                          f"나머지 아이콘 {n}개도 이 그림에 포함할까요?")
                yes = f"{n}개도 포함"
            else:
                title, text = "붙어 있는 아이콘", (f"이 자리 바로 옆에 아이콘([[?]]) {n}개가 붙어 있습니다.\n"
                                            f"방금 잡은 상자가 아이콘 {n + 1}개를 한 세트로 감싸고 있나요?")
                yes = f"아이콘 {n + 1}개를 한 세트로"
            c = ask_choice(self, title, text, [(yes, "accept"), ("따로 있는 아이콘임", "reject")],
                           default=1 if r.get("run_vertical") else 0)
            if c == 0:
                try:
                    self.cmd.absorb(e["occ"], run + rest)
                    merged = run + rest
                except Exception as ex:  # noqa: BLE001
                    log.debug("카드 보기: 넘어간 오류", exc_info=True)
                    show_error(self, "아이콘을 합치지 못했습니다", ex)
        extra = []
        conflict = [x for x in r.get("order_conflict") or [] if x not in merged]  # 방금 합친 자리와는 순서를 따지지 않는다
        if conflict:
            swapped = self._ask_swap(e, conflict[0])
            if swapped:
                extra.append(swapped)
        if r.get("boxed_number"):
            extra.append(f"상자 안의 숫자 ‘{r['boxed_number']}’는 아이콘 그림이라 원문에서 뺍니다")
        return e["occ"], " · ".join(extra)

    def _ask_swap(self, e: dict, other: str) -> str:
        """방금 잡은 상자가 원문 순서와 어긋난다 (원문에서 앞 아이콘인데 상자가 뒤 줄·오른쪽): 두 자리를 바꿀지 묻는다.
        바꿨으면 알림 글, 아니면 ""."""
        x = next((y for y in self._entries if y["occ"] == other), None)
        nm = lambda y: f"[[{y['name']}]]" if y and y.get("name") else "다른 아이콘"  # noqa: E731
        c = ask_choice(self, "아이콘 순서 확인",
                       f"방금 잡은 자리와 {nm(x)}의 자리가 원문 순서와 반대입니다.\n"
                       "원문에서 앞(위 줄·왼쪽)에 있는 아이콘의 상자가 뒤쪽 아이콘의 상자보다 아래(오른쪽)에 있습니다.\n"
                       "두 아이콘의 자리(그림)를 서로 바꿀까요?",
                       [("자리 바꾸기", "accept"), ("그대로 두기", "reject")], default=0,
                       informative="바꾸지 않으면 한글 넣기에서 아이콘 그림이 서로 엇갈려 들어갈 수 있습니다. "
                                   "확정 전 이름도 그림을 따라 바뀝니다.")
        if c != 0:
            return ""
        try:
            self.cmd.swap(e["occ"], other)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "자리를 바꾸지 못했습니다", ex)
            return ""
        return "두 아이콘의 자리를 원문 순서대로 바꿨습니다. 이름이 그림과 맞는지 확인하세요"

    def _suggest_then(self, occ: str, msg: str) -> None:
        """손으로 잡은 자리에 이름이 없으면 Claude에게 이름·뜻을 제안 받아(설정에서 껐으면 번호 이름) 이름 칸에 채운 뒤 다시 그린다
        (사전과 모양이 같아 이름이 정해졌거나 연결할 수 없으면 바로). 제안은 ‘확정 전’ 값이 아니라 줄의 제안으로 남는다."""
        def after(note: str = "", fetched: bool = False):
            try:
                self._after_op(occ, msg + (f" — {note}" if note else ""), advance=occ, fetched=fetched)
            except RuntimeError:  # 제안을 받는 동안 창이 지워짐
                return
        # 자리를 저장한 뒤의 줄(새 줄로 옮겨졌을 수 있다)의 이름으로 정한다: 이름이 있으면(사전·확정·적어 둔 값) 묻지 않는다
        self._refetch()
        reg = self._region() or {}
        entry = next((x for x in reg.get("icons") or [] if x["occ"] == occ), None)
        group = entry["group"] if entry else None
        if entry is None or entry.get("name") or entry["state"] in ("not_icon", "absorbed"):
            after(fetched=True)
            return
        eng = self.engine or service.get_settings().engine

        def fallback(why: str) -> None:
            """제안을 받지 못했다: 이름 칸을 비워 두지 않고 임시 이름(icon)을 넣는다."""
            name = ""
            try:
                name = service.fallback_icon_name(self.project_dir, group)
            except Exception:  # noqa: BLE001 - 못 넣으면 예전처럼 사람이 적는다
                log.warning("카드 보기: 임시 이름을 넣지 못함", exc_info=True)
            after(f"{why}. 임시 이름 {name} (이름 칸에서 바꿀 수 있습니다)" if name else f"{why}. 이름을 적으세요")

        if not service.get_settings().icon_ai_names:  # 설정 ‘아이콘 이름 자동 생성하지 않음’: 바로 번호 이름
            try:
                name = service.number_icon_name(self.project_dir, group)
            except Exception:  # noqa: BLE001 - 못 넣으면 사람이 적는다
                log.warning("카드 보기: 번호 이름을 넣지 못함", exc_info=True)
                name = ""
            after(f"이름: {name}" if name else "이름을 적으세요")
            return
        if not service.engine_status().get(eng):
            fallback("AI에 연결할 수 없어 이름 제안 없음")
            return

        def done(res):
            res = res or {}
            name = res.get("suggest") or res.get("dict")
            if name:
                after(f"이름 제안: {name}")
            else:
                fallback(res.get("note") or "이름 제안 없음")
        job = worker.Job(service.suggest_icon_name, self.project_dir, group, engine=eng, with_progress=False)
        worker.run_with_dialog(self, "아이콘 이름 제안 받는 중", job, done, lambda _m: fallback("이름 제안을 받지 못함"),
                               cancellable=False)

    @busy
    def _add_box(self) -> None:
        box = self.view.new
        reg = self._region()
        if not box or reg is None or not self._guard():
            return
        try:
            r = self.cmd.add_box(reg, self._entries, self._cur_occ, box)  # 아이콘이 없던 영역이면 영역에 넣는다
        except ValueError as ex:
            show_problem(self, "아이콘을 넣지 못했습니다", str(ex),
                         "" if "글자만" in str(ex) else "아이콘을 조금 더 크게 감싸 주세요.")
            return
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "아이콘을 넣지 못했습니다", ex)
            return
        self._suggest_then(r["occ"], f"원문 {r['line']}줄에 아이콘을 넣었습니다")

    # ------------------------------------------------------------ 원문 칸 조작
    def _edit_value(self, reg: dict) -> tuple:
        """편집 칸 -> (저장할 값, 문단 나눔)."""
        text = self.edit.toPlainText().strip("\n")
        if reg["kind"] == "tag_pills":
            return [t.strip() for t in text.split("\n") if t.strip()], None
        if reg.get("paragraph_mode"):
            text, breaks = service.unmark_paragraphs(text)
            return text.strip("\n"), breaks
        return text, None

    def _freeze_buttons(self) -> Callable[[], None]:
        """영역 지정 창을 띄운 동안 뒤에 보이는 카드 보기·원문 확인 목록의 버튼·입력 칸을 흐리게 (누를 수 없음을 보인다:
        영역 지정 창이 모달이라 눌러도 동작하지 않는데 눌리는 것처럼 보였다). 돌려준 함수를 부르면 원래대로."""
        from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit

        wins = [self] + ([self.parentWidget().window()] if self.parentWidget() is not None else [])
        frozen = []
        for w in wins:
            for cls in (QAbstractButton, QComboBox, QLineEdit):
                for x in w.findChildren(cls):
                    if x.isEnabled() and x.window() is w:  # 다른 창(영역 지정 창 등) 것은 건드리지 않는다
                        x.setEnabled(False)
                        frozen.append(x)

        def thaw() -> None:
            for x in frozen:
                try:
                    x.setEnabled(True)
                except RuntimeError:  # 그 사이 지워진 위젯
                    pass
            self._update_buttons()  # 버튼마다 할 수 있는지 다시 정한다
            owner = self.parentWidget().window() if self.parentWidget() is not None else None
            if owner is not None and hasattr(owner, "_update_chips"):  # 원문 확인 목록도 (그 사이 뒤 작업이 바꿨을 수 있다)
                try:
                    owner._update_chips()
                except Exception:  # noqa: BLE001
                    log.debug("카드 보기: 넘어간 오류", exc_info=True)
        return thaw

    def _edit_card_regions(self) -> None:
        """이 카드 영역 고치기: 영역 지정 창(그 카드의 그룹)을 이 카드로 연다. 닫은 뒤 영역 상자가 바뀐 카드는 아이콘을
        다시 찾고(아이콘 자리는 영역 그림 기준), 카드 그림·영역 목록을 새로 그린다."""
        def reading_now(c) -> bool:
            if any(self._eff_status(r) == "reading" for r in c["regions"]):
                self._flash("이 카드는 뒤에서 다시 읽는 중입니다. 다 읽은 뒤에 영역을 고치세요", "warn")
                return True
            return False

        card = self._card()
        if card is None or self._rereading or reading_now(card):
            return
        if not self._leave_ok():
            return
        # 고친 원문을 ‘확정’하고 왔으면 그 영역이 뒤에서 다시 읽기에 들어갔을 수 있다: 읽는 동안 상자를 바꾸면 안 된다
        self._fetch()
        card = self._card()
        if card is None or reading_now(card):
            return
        from app.qt.region_editor import RegionEditor

        fd, page = Path(card["file_dir"]), int(card["page"])
        gdir = fd.parent.parent  # <그룹>/files/<파일>
        try:
            groups = service.list_groups(gdir.parent.parent)
        except Exception:  # noqa: BLE001 - 그룹 목록을 못 읽으면 이 파일만
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            groups = []
        g = next((x for x in groups if _nk((x["dir"],)) == _nk((gdir,))), None)
        files = [Path(g["dir"]) / "files" / f for f in g["files"]] if g else [fd]
        # 공통 영역을 바꾸면 그룹의 모든 카드가 바뀐다: 이 창에 보이는 그 그룹 카드를 모두 견준다
        mine = [c for c in self.cards if _nk((Path(c["file_dir"]).parent.parent,)) == _nk((gdir,))]

        def rects() -> dict:
            out = {}
            for f in {str(c["file_dir"]) for c in mine}:
                try:
                    pages = [int(c["page"]) for c in mine if str(c["file_dir"]) == f]
                    out.update({(f, p): v for p, v in service.card_region_rects(f, pages).items()})
                except Exception:  # noqa: BLE001 - 못 읽은 파일은 견주지 않는다
                    log.debug("카드 보기: 넘어간 오류", exc_info=True)
            return out
        before = rects()
        ed = RegionEditor(gdir, files, self)
        thaw = self._freeze_buttons()
        try:
            ed.go_to(fd, page)
            ed.setWindowState(ed.windowState() | Qt.WindowState.WindowMaximized)
            ed.exec()
        finally:
            thaw()
            ed.deleteLater()  # 카드 보기의 자식으로 남아 그림·장면이 쌓이지 않게
        after = rects()
        changed = [k for k in after if after[k] != before.get(k)]
        self._card_cache.clear()
        msg = ""
        if changed:
            try:
                with_busy = QApplication.overrideCursor() is None
                if with_busy:
                    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    service.rescan_card_icons(self.project_dir, changed)
                finally:
                    if with_busy:
                        QApplication.restoreOverrideCursor()
                msg = (f"영역이 바뀐 카드 {len(changed)}장의 아이콘을 다시 찾았습니다. "
                       "바뀐 영역의 글은 ‘이 영역 다시 읽기’로 다시 읽으세요")
            except Exception as ex:  # noqa: BLE001
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
                show_error(self, "아이콘을 다시 찾지 못했습니다", ex)
            self.changed.emit()
        self._fetch()
        key = self.key
        if key is not None and _nk(key) not in self._by_key:  # 영역 이름이 바뀌었거나 빠짐: 같은 카드의 첫 영역
            c = next((c for c in self.cards if _nk(c["key"]) == _nk((fd, page))), None)
            key = c["regions"][0]["key"] if c and c["regions"] else None
        self._shown_key = None
        self._show_region(key)
        if msg:
            self._flash(msg, "warn")

    @busy
    def _toggle_keep(self) -> None:
        reg = self._region()
        if reg is None:
            return
        keep = self.keep_btn.isChecked()
        if not self._guard():
            self.keep_btn.setChecked(not keep)
            return
        try:
            self._remember()
            service.set_cell_keep_original(reg["file_dir"], reg["page"], reg["region"], keep)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            show_error(self, "정하지 못했습니다", ex)
            self.keep_btn.setChecked(not keep)
            return
        self._after_op(msg="이 영역은 원본 그대로 둡니다" if keep else "이 영역을 다시 한글화합니다", icons=False)

    def _reread(self, double: bool = False) -> None:
        """이 영역 다시 읽기. double: 아이콘을 모두 정한 뒤 자동으로 — 정밀 읽기 하나로 (새 아이콘 자리로, 그 결과를 원문으로 씀)."""
        reg = self._region()
        if reg is None or self._rereading or self._leaving or not self._guard():
            return
        if not double and self.reread_model.currentData() == "opus" and self._icons_ready():
            double = True  # 아이콘을 바꾸고 모두 정한 영역을 손으로 다시 읽음: 자동 정밀 읽기와 같게 (정밀 읽기 하나만 남긴다)
        eng = self.engine or service.get_settings().engine
        st = service.engine_status()
        if not st.get(eng):
            if double:
                self._flash("아이콘을 모두 정했습니다. AI에 연결할 수 없어 다시 읽지 못했습니다 (확정하면 뒤에서 다시 읽습니다)",
                            "warn")
                return
            show_error(self, "AI에 연결할 수 없습니다", st["message"],
                       "‘파일 > 로그인 방식’에서 로그인하거나 다른 방식을 고른 뒤 다시 하세요.")
            return
        key = reg["key"]
        if double:
            job = worker.Job(service.reread_region, reg["file_dir"], reg["page"], reg["region"], double=True,
                             engine=eng)
            title = f"아이콘을 모두 정했습니다 — {reg['page']}쪽 {reg['region']} 정밀 읽기로 다시 읽는 중"
        else:
            job = worker.Job(service.reread_region, reg["file_dir"], reg["page"], reg["region"],
                             model=self.reread_model.currentData(), engine=eng)
            title = f"{reg['page']}쪽 {reg['region']} 다시 읽는 중"
        self._lock(True)
        worker.run_with_dialog(self, title, job, lambda r: self._reread_done(r, key, double), self._reread_failed,
                               on_cancelled=self._reread_cancelled)

    def _lock(self, on: bool) -> None:
        self._rereading = on
        try:
            self.body.setEnabled(not on)
        except RuntimeError:  # 창이 이미 지워짐
            pass

    def _reread_cancelled(self) -> None:
        self._lock(False)
        self._flash("다시 읽기를 취소했습니다. 원문은 그대로입니다")

    def _reread_failed(self, msg: str) -> None:
        self._lock(False)
        _fail_as(self, "다시 읽지 못했습니다")(msg)

    def _reread_done(self, r, key: tuple, double: bool = False) -> None:
        try:
            self._lock(False)
            if r.state != "done":
                show_problem(self, f"다시 읽지 못했습니다 ({state_label(r.state)})", r.reason or "",
                             retry_after=r.retry_after)
                return
            self._fresh_reread.discard(_nk(key))  # 취소·실패하면 앞의 정밀 읽기가 그대로 유효하다 (확정할 때 또 읽지 않게)
            if double:  # 확정할 때 또 읽지 않게 (원문 칸 글을 사람이 확인한 원문으로 저장한다: _confirm)
                self._fresh_reread.add(_nk(key))
                self._icons_touched.discard(_nk(key))
            self.changed.emit()
            self._fetch()
            reg = self._by_key.get(_nk(key), (None, None))[1]
            if reg is None or self.key is None or _nk(self.key) != _nk(key):
                return
            ref, removed = self._icon_ref(reg)
            text = fill_icon_names(as_text(r.source), ref, self._names_for(reg), removed)
            # 아이콘 그림에 든 옆 숫자는 ‘사용’과 같은 규칙(자리 번호로)으로 먼저 뺀다. 이름으로만 찾으면
            # 이름이 붙지 않은 [[?]]나 확정한 아이콘 옆 숫자가 원문 칸에 남았다 (읽은 결과 표에서는 빠지는데: 10쪽)
            text = service.strip_icon_numbers(text, reg, named_only=True)
            current = service.preview_source(reg)
            human = bool(reg.get("set_members")) or any(
                e.get("manual") or e["state"] == "absorbed" or (e["state"] == "not_icon" and e.get("staged"))
                for e in reg.get("icons") or [])
            if source_text.same_but_icon_layout(text, current, human):
                # 글은 같고 아이콘 자리·합친 아이콘 수만 다르다: 카드 보기에서 정한 아이콘(자리·합치기)을 따른다
                self._show_region(key)
                n_r, n_c = text.count("[["), current.count("[[")
                self._flash("다시 읽은 글이 지금 원문과 같습니다. 아이콘 자리·합친 아이콘은 카드 보기에서 정한 대로 둡니다"
                            + (f" (다시 읽은 아이콘 {n_r}개 · 원문 {n_c}개)" if n_r != n_c else "")
                            + ". 다르게 쓰려면 위 표의 ‘사용’"
                            + (" (다시 읽은 결과도 확실하지 않다고 했습니다)" if r.uncertain else ""), "info")
                return
            text = self._strip_boxed(text, reg)
            self._show_region(key, prefill=source_text.for_edit(reg, text))
            msg = "다시 읽은 결과를 원문 칸에 넣었습니다. 맞으면 확정하세요."
            if UNKNOWN_ICON in text:
                msg += " 이름 없는 아이콘 [[?]]는 이름을 적어 주세요."
            if r.uncertain:
                msg += " (다시 읽은 결과도 확실하지 않다고 했습니다)"
            self._flash(msg, "warn")
        except RuntimeError:  # 읽는 동안 창이 닫혀 C++ 객체가 지워짐
            return

    # ------------------------------------------------------------ 확정
    def _confirm(self) -> dict | None:
        """지금 영역을 확정한다. 성공하면 confirm_regions 결과, 막히거나 실패하면 None."""
        reg = self._region()
        if reg is None or self._eff_status(reg) == "reading" or self._rereading:
            return None
        edits = {}
        if self._dirty() or _nk(reg["key"]) in self._fresh_reread:
            # 고친 원문, 또는 아이콘을 모두 정한 뒤 이미 정밀 읽기로 다시 읽은 영역: 원문 칸 글을 사람이 확인한 원문으로
            # 저장한다 (확정 뒤 뒤에서 또 읽지 않게)
            value, breaks = self._edit_value(reg)
            edits = {tuple(reg["key"]): {"source": value, "breaks": breaks}}
        try:
            r = self.cmd.confirm(reg["key"], edits)
        except Exception as ex:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            self._save_failed = _nk(reg["key"])
            show_error(self, "확정하지 못했습니다", ex)
            return None
        self._save_failed = None
        if r["state"] != "confirmed":
            show_problem(self, "확정하지 못했습니다", "", "아이콘 이름을 적거나 ‘아이콘 아님’으로 정한 뒤 다시 확정하세요.",
                         items=[str(x) for x in r["blocking"]])
            return None
        self._undo = None
        in_reread, in_still = r["in_reread"], r["in_still"]
        # 확정한 원문은 사람이 정한 글: 나중에 ‘이 영역 다시 읽기’를 눌러도 원문을 바꾸지 않고 읽은 결과만 더한다
        self._icons_touched.discard(_nk(reg["key"]))
        self.changed.emit()
        self.confirmed.emit(r)
        self._flash("확정 → 다시 읽는 중" if in_reread else
                    "아이콘이 덜 끝나 다시 읽지 않았습니다" if in_still else "확인됨", "warn" if in_still else "ok")
        return r

    def _typed_name(self) -> QLineEdit | None:
        """아직 적용하지 않은 이름이 든, 포커스가 있는 이름 칸 (없으면 None). isModified로 보지 않는다: 자동 완성 목록에서
        고른 이름은 고침 표시가 꺼져, 화면에 보이는 이름 대신 예전 이름이 확정됐다."""
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit) and self.icon_list.isAncestorOf(fw) \
                and fw.text().strip() != fw.parentWidget().entry["name"]:
            return fw
        return None

    def _confirm_shortcut(self) -> None:
        """Ctrl+Enter. 이름 칸에 적던 이름이 있으면 Enter처럼 그 이름부터 적는다 (단추를 누를 때와 달리 포커스가 옮겨지지 않아
        적던 이름이 빠진 채 확정되거나, 이름이 없다고 꺼진 단추 때문에 아무 일도 없었다). 확정은 결과를 보고 한 번 더 누른다."""
        field = self._typed_name()
        if field is not None:
            field.editingFinished.emit()
            return
        if not self.confirm_btn.isEnabled():
            self._flash("아직 확정할 수 없습니다. " + self.confirm_btn.toolTip(), "warn")
            QApplication.beep()
            return
        self._confirm_next()

    def _confirm_next(self) -> None:
        if not self.confirm_btn.isEnabled():  # Ctrl+Enter도 버튼이 꺼져 있으면 하지 않는다
            return
        cur, order = self.key, self.nav.order()  # 확정 전 순서 (확정하면 목록에서 빠질 수 있다)
        if self._confirm() is None:
            return
        if self._all_done():  # 모든 문제를 고치고 모두 확정함: ‘목록으로’를 누른 것처럼 닫는다
            self._orig_text = self.edit.toPlainText()  # 방금 확정해 저장함: 닫을 때 ‘고친 원문’을 다시 묻지 않게
            self.close_btn.click()
            return
        self._fetch()
        self._show_region(self._after_confirm(cur, order, +1, wrap=True))

    def _all_done(self) -> bool:
        try:
            return bool(self.all_done_fn and self.all_done_fn())
        except Exception:  # noqa: BLE001 - 알 수 없으면 닫지 않고 다음 문제로
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            return False

    def _confirm_prev(self) -> None:
        """◀◀ 확정 → 이전 문제: 이 영역을 확정하고 앞쪽 문제 영역으로 (없으면 확정만 하고 머문다)."""
        cur, order = self.key, self.nav.order()
        if self._confirm() is None:
            return
        self._fetch()
        self._show_region(self._after_confirm(cur, order, -1, wrap=False))

    def _after_confirm(self, cur, order: list, step: int, wrap: bool):
        """확정한 뒤 갈 영역 (CardNav.after_confirm)."""
        return self.nav.after_confirm(cur, order, step, wrap)

    # ------------------------------------------------------------ 옮기기
    def _index(self, key) -> int | None:
        return self.nav.index(key)

    def _neighbor(self, key, step: int, only_problem: bool, wrap: bool = False) -> tuple | None:
        return self.nav.neighbor(key, step, only_problem, wrap)

    def _target(self, kind: str) -> tuple | None:
        return self.nav.target(self.key, kind)

    def _go(self, kind: str) -> None:
        """이동 (단추·단축키). 갈 곳이 없으면 알린다 (단축키는 꺼진 단추와 달리 눌러도 아무 표시가 없었다)."""
        t = self._target(kind)
        if t is None:
            self._flash(NO_TARGET.get(kind, "갈 곳이 없습니다"), "warn")
            QApplication.beep()
            return
        self._select(t)

    def _select(self, key: tuple) -> bool:
        """다른 영역으로. 고친 원문이 있으면 묻는다 (확정 / 버리기 / 취소)."""
        if self.key is not None and _nk(key) == _nk(self.key):
            return True
        if not self._leave_ok():
            self._sync_list()
            return False
        self._cur_occ = None
        self._fetch()
        self._show_region(key)
        return True

    def _sync_list(self) -> None:
        """영역 목록·카드 그림의 고른 줄을 지금 영역으로 되돌린다."""
        reg = self._region()
        if reg is None:
            return
        self.region_list.blockSignals(True)
        for i in range(self.region_list.count()):
            if self.region_list.item(i).data(Qt.ItemDataRole.UserRole) == reg["region"]:
                self.region_list.setCurrentRow(i)
        self.region_list.blockSignals(False)

    def _pick_name(self, name: str) -> None:
        card = self._card()
        r = next((x for x in card["regions"] if x["region"] == name), None) if card else None
        if r is not None:
            self._select(r["key"])

    def _region_row_changed(self, row: int) -> None:
        if self._loading or row < 0:
            return
        self._pick_name(self.region_list.item(row).data(Qt.ItemDataRole.UserRole))

    def _leave_ok(self) -> bool:
        """이 영역을 떠나도 되나. 확정하지 않은 것(고친 원문, 아이콘 자리·이름, 저장하지 않은 상자)이 있으면 묻는다."""
        if self._leaving:  # 묻는 동안 온 신호
            return False
        self._leaving = True  # 묻는 동안 자동 다시 읽기를 시작하지 않는다 (_reread)
        try:
            return self._ask_leave()
        finally:
            self._leaving = False

    def _ask_leave(self) -> bool:
        field = self._typed_name()
        if field is not None:  # 단축키로 옮기면 포커스가 남아 적던 이름이 아직 적용되지 않았다
            field.editingFinished.emit()
        unread = ""
        if self._undo is not None:
            try:
                if not service.icon_edits_changed(self.project_dir, self._undo):
                    self._undo = None  # 조작이 실패했거나 제자리로 돌아왔다
            except Exception as ex:  # noqa: BLE001 - 쪽 파일·scan.json을 못 읽음: 바뀐 것으로 보고 묻는다
                log.warning("카드 보기: 고친 내용을 확인하지 못함", exc_info=True)
                unread = (f"파일을 읽지 못해 고친 내용을 확인할 수 없습니다 ({ex}). 확정과 초기화도 실패할 수 있습니다.\n"
                          "‘확정하지 않고 나가기’를 누르면 저장하지 않은 원문과 상자는 사라지고, 이미 저장된 아이콘 자리·이름은 그대로 남습니다.\n")
        if not unread and self.key is not None and self._save_failed == _nk(self.key):
            unread = ("파일 문제로 확정이나 초기화를 하지 못했습니다. ‘확정하지 않고 나가기’를 누르면 저장하지 않은 원문과 상자는 사라지고, "
                      "이미 저장된 아이콘 자리·이름은 그대로 남습니다.\n")
        # 확정도 초기화도 되지 않으면 창에 갇힌다: 파일을 못 읽거나 쓰지 못한 때만 그대로 나가는 길을 더 준다
        way_out = [("확정하지 않고 나가기", "destructive")] if unread else []
        icons = self._undo is not None
        reg = self._region() or {}
        where = f"{reg.get('page', '')}쪽 {reg.get('region', '')}"
        if self.view.new is not None:  # 자리로 저장할지 새 아이콘으로 추가할지는 사람이 정한다: 대신 저장하지 않는다
            r = ask_choice(self, "저장하지 않은 상자가 있습니다", f"{where}에 그린 상자를 아직 저장하지 않았습니다.",
                           [("돌아가기", "reject"), ("초기화", "destructive"), *way_out], default=0,
                           informative=unread + "확정하려면 돌아가서 상자를 저장하거나 아이콘으로 추가한 뒤 확정하세요. "
                                       "초기화하면 상자와 이 영역에서 고친 내용을 모두 고치기 전으로 되돌립니다.")
            return self._leave_unconfirmed() if r == 2 else r == 1 and self._reset_edits()
        if not self._dirty() and not icons:
            return True
        r = ask_choice(self, "확정하지 않은 내용이 있습니다",
                       f"{where}에서 고친 내용을 확정할까요?",
                       [("확정", "accept"), ("초기화", "destructive"), ("취소", "reject"), *way_out], default=0,
                       informative=unread + (
                           "초기화하면 이 영역에서 고친 원문·아이콘 자리·이름을 고치기 전으로 되돌립니다." if icons
                           else "초기화하면 고친 원문을 고치기 전으로 되돌립니다."))
        if r == 0:
            return self._confirm() is not None
        return self._leave_unconfirmed() if r == 3 else r == 1 and self._reset_edits()

    def _leave_unconfirmed(self) -> bool:
        """파일을 못 읽어 확정도 초기화도 할 수 없을 때: 저장된 아이콘 자리·이름은 확정 전 상태로 남기고 떠난다.
        원문 칸에 적은 글과 그리던 상자는 버린다 (안내 글에서 알린 뒤 사람이 고른 것)."""
        self._undo = None
        return True

    def confirmed_elsewhere(self, keys: list[tuple]) -> None:
        """목록 창에서 확정했다: 지금 영역이 들었으면 ‘초기화’할 것이 없다 (확정한 원문을 되돌리지 않게)."""
        if self.key is not None and _nk(self.key) in {_nk(k) for k in keys}:
            self._undo = None

    def _remember(self) -> dict | None:
        """아이콘·이름을 바꾸기 직전: 이 영역을 처음 바꾸는 것이면 지금 상태를 보관한다 (‘초기화’용). 보관한 상태를 돌려준다."""
        if self._undo is None and self.key is not None:
            self._undo = service.icon_edit_snapshot(self.project_dir, self.key)
        return self._undo

    def _reset_edits(self) -> bool:
        """이 영역에서 확정하지 않고 고친 것을 모두 되돌린다. 되돌리지 못하면 알리고 False (그 자리에 머문다)."""
        if self._undo is not None:
            try:
                service.restore_icon_edits(self.project_dir, self._undo)
            except Exception as ex:  # noqa: BLE001
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
                self._save_failed = _nk(self.key)
                show_error(self, "초기화하지 못했습니다", ex)
                return False
            self._undo = self._save_failed = None
            self._icons_touched.discard(_nk(self.key))
            self._fresh_reread.discard(_nk(self.key))
            self.changed.emit()
        self._reload(discard=True)
        return True

    def done(self, r):  # noqa: D102 - QDialog
        if self._rereading:  # 읽은 결과를 이 칸에 넣는 중: 닫으면 결과가 갈 곳이 없다 → 닫지 않고 알린다
            self._flash("다시 읽는 중입니다 — 끝나면 닫을 수 있습니다", "warn")
            return
        if self._leave_ok():
            super().done(r)
            self._warm_off = True  # 닫았다: 도는 미리 계산은 다음 단계에서 그만둔다
            self._warm_gen += 1
            if service.icon_review_due(self.project_dir):  # 고친 아이콘을 검증 엑셀에: 뒤에서 한 번 (조작마다 하면 멈춘다)
                worker.start(worker.Job(service.flush_icon_review, self.project_dir, with_progress=False, chime=False))

    # ------------------------------------------------------------ 알림
    def _flash(self, text: str, kind: str = "info") -> None:
        self.flash_label.flash(text, kind)


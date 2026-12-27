"""메인 창: 홈(게임·프로젝트 목록) ↔ 프로젝트 화면(그룹·파일·다음 할 일)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QMainWindow,
    QInputDialog, QMenu, QMessageBox, QPushButton, QSizePolicy, QStackedWidget, QTextBrowser, QTableWidget, QTableWidgetItem, QTreeWidget, QToolButton, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from app import service
from app.qt.dialogs import (
    BANNER_QSS, DONE_BG, EMPTY_QSS, NEXT_QSS, PRIMARY_QSS, AddFilesDialog, ExcludePagesDialog, NewProjectDialog,
    SettingsDialog, ask_choice, card, file_label, fit_to_screen, grey_note, hint_bar, install_korean, make_danger, make_primary, page_title,
    section_title, set_hint, show_error, show_problem, subtitle,
)
from app.qt import theme, worker
from app.qt.region_editor import RegionEditor
from app.qt.results import OutputActions
from app.qt.steps import StepActions

log = logging.getLogger("cardtranslater.main")

APP_NAME = "CardTranslater"

STEP_QSS = (
    'QPushButton[step="todo"], QPushButton[step="done"], QPushButton[step="now"] {'
    " padding: 6px 8px; border: 1px solid #D0D6DE; border-radius: 8px; background: white; min-height: 20px; }"
    'QPushButton[step="todo"]:hover, QPushButton[step="done"]:hover { border-color: #0071E3; background: #F0F6FE; }'
    'QPushButton[step="done"] { background: #E7F2E2; border-color: #B5D3A7; color: #2F5E23; }'
    'QPushButton[step="done"]:hover { background: #DCEDD5; }'
    'QPushButton[step="now"] { background: #0071E3; color: white; border-color: #0071E3; font-weight: bold; }'
    'QPushButton[step="now"]:hover { background: #0062C4; }'
    'QPushButton[step="todo"]:disabled, QPushButton[step="done"]:disabled {'
    " color: #AEAEB2; background: #F2F2F7; border: 1px dashed #D1D1D6; }")

# 단계 버튼: (키, 글자, 하는 일, 아직 못 쓸 때 이유)
STEP_INFO = {
    "extract": ("① 글자 추출", "카드 이미지에서 원문 글자를 읽습니다", "먼저 파일을 넣고 영역을 지정하세요"),
    "review": ("② 원문 확인", "읽은 원문과 아이콘을 카드 그림과 비교해 고치고 영역마다 확정합니다 (아이콘 이름 정하기 포함)",
               "먼저 ① 글자 추출을 하세요"),
    "glossary": ("③ 용어집", "용어 후보를 모아(없거나 다시 만들 때) 번역을 확인·고쳐 확정합니다 "
                 "(엑셀로 내보내기·가져오기, 후보 다시 만들기도 이 창에서)", "먼저 ① 글자 추출을 하세요"),
    "translate": ("④ 전체 번역", "확정한 용어집으로 번역합니다",
                  "먼저 ③ 용어집을 확정하세요"),
    "check": ("⑤ 번역 검수", "번역을 칸마다 원문과 비교해 고치고 확인합니다", "먼저 ④ 전체 번역을 하세요"),
    "compose": ("⑥ 한글 넣기", "번역한 한글을 카드에 넣습니다 (원문 글자를 아직 지우지 않은 파일은 먼저 지웁니다)",
                "먼저 ④ 전체 번역을 하세요"),
    "results": ("결과 보기", "한글을 넣은 카드를 원본과 나란히 봅니다", "아직 한글을 넣은 파일이 없습니다 (⑥ 한글 넣기)"),
    "print": ("A4에 모으기", "한 장씩 넣은 한글 카드를 A4 PDF에 실제 크기로 모아 붙여, 인쇄해서 자르기 좋게 만듭니다\n"
              "(모서리 십자선은 설정에서 켭니다)", "아직 한글을 넣은 파일이 없습니다 (⑥ 한글 넣기)"),
    "test": ("시험 실행 (몇 쪽만)", "고른 쪽만 따로 지우고 한글을 넣어 봅니다 (프로젝트 결과는 그대로)",
             "④ 전체 번역을 끝낸 뒤 쓸 수 있습니다"),
}
# ‘다음 할 일’ 큰 버튼 글자 (service.project_overview의 next_key)
NEXT_TEXT = {"add": "파일 넣기", "regions": "영역 지정", **{k: v[0] for k, v in STEP_INFO.items()}}


def open_path(p: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


def _next_steps(dirs: list, gen: int) -> tuple[int, dict[str, str]]:
    """(작업 스레드) 프로젝트마다 ‘다음 할 일’ 글 {폴더: 글}. 요약을 못 읽은 프로젝트는 빈 글 (목록은 그대로 보인다)."""
    out = {}
    for d in dirs:
        try:
            out[str(d)] = service.project_overview(d, with_source_fix=False).get("next_step") or ""
        except Exception:  # noqa: BLE001 - 요약을 못 읽어도 목록은 보인다
            out[str(d)] = ""
    return gen, out


class HomePage(QWidget):
    """게임 > 프로젝트 목록. 용어집·아이콘 사전·검수 엑셀은 게임에 속하고, 프로젝트는 게임 안의 작업 한 건이다."""

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self._next_gen = 0  # ‘다음 할 일’을 구하는 작업 차례 (늦게 끝난 예전 작업이 새 목록을 덮지 않게)
        self._next_known: dict[str, str] = {}  # 프로젝트 폴더 -> 마지막으로 구한 ‘다음 할 일’
        self._next_merged = 0  # _next_known에 넣은 가장 새 차례
        self._next_job = None  # 돌고 있는 ‘다음 할 일’ 작업
        self._next_dirs: list = []  # 지금 목록의 프로젝트 폴더
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["게임 / 프로젝트", "상태", "다음 할 일", "게임 자료"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            self.tree.header().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(lambda *_a: self._sync_buttons())
        self.tree.itemDoubleClicked.connect(lambda _it, _c: self.open_selected())
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(18)
        new = QPushButton("＋  새 프로젝트")
        new.setObjectName("home.new_project")  # 클릭 기록 이름 (ui_log)
        new.setStyleSheet(PRIMARY_QSS)
        new.setToolTip("고른 게임에 프로젝트를 만듭니다 (게임을 고르지 않았으면 새 게임도 만들 수 있음)")
        new.clicked.connect(self.new_project)
        self.b_open = QPushButton("열기")
        self.b_open.setToolTip("고른 프로젝트를 엽니다 (두 번 눌러도 열림)")
        self.b_open.clicked.connect(self.open_selected)
        folder = self.b_folder = QPushButton("게임 폴더 열기")
        folder.setObjectName("home.game_folder")
        folder.clicked.connect(self.open_game_folder)
        ref = QPushButton("새로 고침")
        ref.setObjectName("home.refresh")
        ref.clicked.connect(self.refresh)
        self.b_delete = QPushButton("프로젝트 삭제…")
        self.b_delete.setToolTip("고른 프로젝트를 휴지통으로 옮깁니다 (확인 창이 뜹니다)")
        self.b_delete.clicked.connect(self.delete_selected)
        make_danger(self.b_delete)
        self.b_delete_game = QPushButton("게임 삭제…")
        self.b_delete_game.setToolTip("고른 게임(프로젝트를 골랐으면 그 게임)의 용어집·아이콘 사전·검수 엑셀을 휴지통으로 옮깁니다 "
                                      "(확인 창이 뜹니다)")
        self.b_delete_game.clicked.connect(self.delete_game_selected)
        make_danger(self.b_delete_game)
        trash = self.b_trash = QPushButton("휴지통…")
        trash.setObjectName("home.trash")
        trash.setToolTip("지운 프로젝트·게임·그룹·파일을 원래 자리로 되살립니다")
        trash.clicked.connect(self.open_trash)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        for b in (self.b_open, folder):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(ref)
        btns.addWidget(self.b_delete)
        btns.addWidget(self.b_delete_game)
        btns.addWidget(trash)  # 맨 끝: 버튼 번호는 레이아웃 차례로 세므로 기존 0A 번호가 밀리지 않게
        title = page_title("내 프로젝트", 18)
        guide = subtitle("번역할 보드게임 카드를 게임별로 모아 둡니다. 프로젝트를 두 번 누르면 열립니다.")
        head = QHBoxLayout()
        hl = QVBoxLayout()
        hl.setSpacing(2)
        hl.addWidget(title)
        hl.addWidget(guide)
        head.addLayout(hl, 1)
        head.addWidget(new, alignment=Qt.AlignmentFlag.AlignBottom)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 16)
        lay.setSpacing(12)
        self.empty = QLabel("아직 프로젝트가 없습니다.\n\n오른쪽 위 ‘＋ 새 프로젝트’를 눌러 게임 이름과 프로젝트 이름을 정하면\n"
                            "바로 시작할 수 있습니다.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet(EMPTY_QSS)
        self.body = QStackedWidget()
        self.body.addWidget(self.tree)
        self.body.addWidget(self.empty)
        note = grey_note("용어집·아이콘 사전·검수 엑셀은 게임마다 하나씩 있어, 같은 게임의 프로젝트가 함께 씁니다.")
        lay.addLayout(head)
        lay.addSpacing(4)
        lay.addLayout(btns)
        lay.addWidget(self.body, 1)
        lay.addWidget(note)
        self.projects: list[dict] = []
        self.games: list[dict] = []
        self._sync_buttons()

    def _sync_buttons(self):
        sel = self.selected()
        is_project = bool(sel) and sel[0] == "project"
        # 고르지 않으면 단추를 꺼 두고 말풍선으로 이유를 알린다 (눌러서 ‘고르세요’ 알림을 보지 않게)
        self.b_open.setEnabled(is_project)
        self.b_open.setToolTip("고른 프로젝트를 엽니다 (두 번 눌러도 열림)" if is_project else "먼저 아래 목록에서 프로젝트를 고르세요")
        self.b_delete.setEnabled(is_project)
        self.b_delete.setToolTip("고른 프로젝트를 휴지통으로 옮깁니다 (확인 창이 뜹니다)" if is_project
                                 else "먼저 아래 목록에서 삭제할 프로젝트를 고르세요 (게임은 지우지 않습니다)")
        self.b_delete_game.setEnabled(bool(sel))
        self.b_delete_game.setToolTip(
            "고른 게임(프로젝트를 골랐으면 그 게임)의 용어집·아이콘 사전·검수 엑셀을 휴지통으로 옮깁니다 (확인 창이 뜹니다)"
            if sel else "먼저 아래 목록에서 삭제할 게임(또는 그 게임의 프로젝트)을 고르세요")
        self.b_folder.setEnabled(bool(sel))
        self.b_folder.setToolTip("용어집·아이콘 검증 엑셀과 번역 검수 엑셀이 있는 게임 폴더" if sel
                                 else "먼저 아래 목록에서 게임(또는 그 게임의 프로젝트)을 고르세요")

    def refresh(self):
        root = self.win.root
        self.projects = service.list_projects(root)
        self.games = service.list_games(root)
        known = {g["name"] for g in self.games}
        for p in self.projects:  # 게임 폴더가 없는 프로젝트(예전 데이터)도 보여 준다
            if p["game"] not in known:
                self.games.append({"name": p["game"], "dir": None, "terms": 0, "projects": [], "files": {}})
                known.add(p["game"])
        self.tree.clear()
        bold = QFont(self.tree.font())
        bold.setBold(True)
        for g in self.games:
            ps = [p for p in self.projects if p["game"] == g["name"]]
            extra = [f"용어 {g['terms']}개"] if g.get("terms") else []
            extra += [label for key, label in (("glossary_review", "용어집 검증"), ("icon_review", "아이콘 검증"),
                                               ("translation_review", "검수 엑셀")) if (g.get("files") or {}).get(key)]
            gi = QTreeWidgetItem([g["name"], f"프로젝트 {len(ps)}개", "", " · ".join(extra)])
            gi.setFont(0, bold)
            for c in (1, 3):
                gi.setForeground(c, QColor("#6E6E73"))
            gi.setData(0, Qt.ItemDataRole.UserRole, ("game", g))
            for p in ps:
                nxt = self._next_known.get(str(p["dir"]), "")  # 지난번 값을 먼저 보이고 작업 스레드가 새 값으로 바꾼다
                pi = QTreeWidgetItem([p["name"], service.PROJECT_STATUS_LABEL.get(p["status"], p["status"]), nxt, ""])
                pi.setData(0, Qt.ItemDataRole.UserRole, ("project", p))
                pi.setForeground(1, QColor("#2F6B1F" if p["status"] == "translated" else "#0071E3"))
                pi.setForeground(2, QColor("#6E6E73"))
                pi.setToolTip(0, "두 번 누르면 열립니다")
                gi.addChild(pi)
            self.tree.addTopLevelItem(gi)
            gi.setExpanded(True)
        self.body.setCurrentWidget(self.tree if self.games else self.empty)
        self._start_next_steps([p["dir"] for p in self.projects])

    # ---- ‘다음 할 일’ 열: 프로젝트마다 현황(검수 진행률 등)을 세야 해 화면 스레드에서 하면 0.4~1.2초 멈춘다
    def _start_next_steps(self, dirs: list) -> None:
        self._next_gen += 1
        self._next_dirs = list(dirs)
        if self._next_job is not None:  # 하나만 돌린다 (프로젝트 파일을 여럿이 함께 열지 않게): 끝나면 새 목록으로 한 번 더
            return
        if not dirs:
            return
        job = self._next_job = worker.Job(_next_steps, list(dirs), self._next_gen, with_progress=False, chime=False,
                                          quiet=True)
        job.signals.done.connect(self._next_steps_done)  # 화면이 먼저 닫히면 Qt가 연결을 끊는다
        job.signals.failed.connect(self._next_steps_failed)
        worker.start(job)

    def _next_steps_failed(self, _msg: str = "") -> None:
        self._next_job = None

    def _next_steps_done(self, result) -> None:
        self._next_job = None
        gen, steps = result
        if gen > self._next_merged:  # 늦게 끝난 예전 결과가 새 값을 덮지 않게
            self._next_merged = gen
            self._next_known.update(steps)
        if gen != self._next_gen:  # 그 사이 다시 새로 고침: 새 목록으로 다시 구한다
            self._start_next_steps(self._next_dirs)
            return
        for i in range(self.tree.topLevelItemCount()):
            gi = self.tree.topLevelItem(i)
            for j in range(gi.childCount()):
                it = gi.child(j)
                data = it.data(0, Qt.ItemDataRole.UserRole)
                if data and data[0] == "project" and str(data[1]["dir"]) in steps:
                    it.setText(2, steps[str(data[1]["dir"])])

    def selected(self):
        it = self.tree.currentItem()
        return it.data(0, Qt.ItemDataRole.UserRole) if it else None

    def select_project(self, name: str) -> bool:
        for i in range(self.tree.topLevelItemCount()):
            gi = self.tree.topLevelItem(i)
            for j in range(gi.childCount()):
                if gi.child(j).data(0, Qt.ItemDataRole.UserRole)[1]["name"] == name:
                    self.tree.setCurrentItem(gi.child(j))
                    return True
        return False

    def select_dir(self, project_dir: Path) -> bool:
        want = Path(project_dir).resolve()
        for i in range(self.tree.topLevelItemCount()):
            gi = self.tree.topLevelItem(i)
            for j in range(gi.childCount()):
                if Path(gi.child(j).data(0, Qt.ItemDataRole.UserRole)[1]["dir"]).resolve() == want:
                    self.tree.setCurrentItem(gi.child(j))
                    return True
        return False

    def open_selected(self):
        sel = self.selected()
        if not sel:
            return
        if sel[0] == "project":
            self.win.open_project(Path(sel[1]["dir"]))
        else:
            it = self.tree.currentItem()
            it.setExpanded(not it.isExpanded())

    def _game_of_selection(self) -> str | None:
        sel = self.selected()
        return sel[1]["name"] if sel and sel[0] == "game" else (sel[1]["game"] if sel else None)

    def open_game_folder(self):
        game = self._game_of_selection()
        g = next((x for x in self.games if x["name"] == game), None)
        if not g or not g.get("dir"):
            QMessageBox.information(self, "게임 고르기", "폴더를 열 게임(또는 그 게임의 프로젝트)을 고르세요")
            return
        open_path(Path(g["dir"]))

    def delete_selected(self):
        sel = self.selected()
        if not sel or sel[0] != "project":
            QMessageBox.information(self, "프로젝트 고르기", "삭제할 프로젝트를 고르세요 (게임은 지우지 않습니다)")
            return
        p = sel[1]
        if QMessageBox.question(
                self, "프로젝트 삭제",
                f"‘{p['name']}’ 프로젝트를 삭제할까요?\n\n그룹·파일·추출·번역·결과를 모두 휴지통으로 옮깁니다 "
                f"(데이터 폴더의 휴지통(.trash)에 남습니다).\n게임 ‘{p['game']}’의 용어집·아이콘 사전·검수 엑셀은 그대로 둡니다.") \
                != QMessageBox.StandardButton.Yes:
            return
        self._when_eraser_idle(lambda: self._delete_project(p))

    def _when_eraser_idle(self, fn, title: str = "삭제"):
        """뒤에서 지우던 스레드가 완전히 끝난 뒤 fn() (지우는 중인 폴더를 옮기면 반쯤 남는다)."""
        self.win.project.bg.stop_then(self, title, fn)

    def open_trash(self):
        """휴지통 (0M): 지운 것을 원래 자리로. 되살린 것이 있으면 목록을 새로 그린다."""
        from app.qt.trash_dialog import TrashDialog

        def restored(r):
            self.win.statusBar().showMessage(f"휴지통에서 ‘{r['title']}’을(를) 되살렸습니다")
            self.refresh()
        dlg = TrashDialog(self.win.root, self, run_idle=lambda fn: self._when_eraser_idle(fn, "되살리기"),
                          on_restored=restored)
        dlg.exec()

    def _delete_project(self, p: dict):
        try:
            service.delete_project(p["dir"])
        except OSError as e:
            show_problem(self, "프로젝트를 삭제하지 못했습니다", str(e),
                         "이 프로젝트의 엑셀·PDF가 열려 있으면 닫고 다시 하세요.")
            return
        self.win.statusBar().showMessage(f"‘{p['name']}’ 프로젝트를 휴지통으로 옮겼습니다")
        self.refresh()

    def delete_game_selected(self):
        """게임 삭제: 게임 줄을 골랐으면 그 게임, 프로젝트를 골랐으면 게임 목록에서 고르게 한다."""
        sel = self.selected()
        if not sel or not self.games:
            QMessageBox.information(self, "게임 고르기", "삭제할 게임을 고르세요")
            return
        if sel[0] == "game":
            game = sel[1]["name"]
        else:
            names = [g["name"] for g in self.games]
            cur = names.index(sel[1]["game"]) if sel[1]["game"] in names else 0
            game, ok = QInputDialog.getItem(self, "게임 삭제", "삭제할 게임을 고르세요", names, cur, False)
            if not ok or not game:
                return
        ps = [p for p in self.projects if p["game"] == game]
        msg = f"‘{game}’ 게임을 삭제할까요?\n\n용어집·아이콘 사전·검수 엑셀을 휴지통(.trash)으로 옮깁니다."
        if ps:
            names_txt = ", ".join(p["name"] for p in ps)
            msg += f"\n\n이 게임의 프로젝트 {len(ps)}개({names_txt})도 함께 휴지통으로 옮깁니다."
        if QMessageBox.question(self, "게임 삭제", msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._when_eraser_idle(lambda: self._delete_game(game))

    def _delete_game(self, game: str):
        try:
            service.delete_game(game, self.win.root, with_projects=True)
        except (OSError, FileNotFoundError) as e:
            show_problem(self, "게임을 삭제하지 못했습니다", str(e),
                         "이 게임의 엑셀·PDF가 열려 있으면 닫고 다시 하세요.")
            self.refresh()
            return
        self.win.statusBar().showMessage(f"‘{game}’ 게임을 휴지통으로 옮겼습니다")
        self.refresh()

    def new_project(self):
        dlg = NewProjectDialog(self.win.root, self)  # 게임 이름은 비운 채로 (목록에서 고르거나 새로 입력)
        if dlg.exec() and dlg.created:
            self.refresh()
            self.win.open_project(dlg.created)


class ProjectPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.project_dir: Path | None = None
        self.ov: dict = {}
        from app.qt.bg_erase import BackgroundEraser

        self.bg = BackgroundEraser(self)  # 원문이 확정되면(③부터) 뒤에서 글자 지우기
        self.bg.file_done.connect(self.refresh)
        self.title = page_title("", 17)
        self.sub = subtitle("")
        # 시험 모드 띠 (파일마다 앞 몇 장만)
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        self.banner.setStyleSheet(f"QFrame#banner {{ {BANNER_QSS} }}")
        self.banner_text = QLabel()
        self.banner_off = QPushButton("시험 모드 끄기")
        self.banner_off.setToolTip("다음 작업부터 모든 카드를 합니다. 다시 켜려면 ‘① 글자 추출’ 창에서 켭니다")
        self.banner_off.clicked.connect(self.turn_off_card_limit)
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(12, 6, 8, 6)
        bl.addWidget(self.banner_text, 1)
        bl.addWidget(self.banner_off)
        # 다음 할 일: 큰 버튼 + 설명 두 줄 (무엇을 · 왜/대상)
        self.next_btn = QPushButton()
        self.next_btn.setStyleSheet(NEXT_QSS)
        self.next_btn.clicked.connect(self.do_next)
        self.next = QLabel()
        self.next.setWordWrap(True)
        self.next.setStyleSheet("color: #1D1D1F; font-weight: bold; font-size: 12pt; border: none; background: transparent;")
        self.next_why = QLabel()
        self.next_why.setWordWrap(True)
        self.next_why.setStyleSheet("color: #52606D; border: none; background: transparent;")
        self.next_box = QFrame()
        self.next_box.setObjectName("nextbox")
        self.next_box.setStyleSheet("QFrame#nextbox { background: #EAF2FC; border: 1px solid #C9D9EE; border-radius: 12px; }")
        next_box = QHBoxLayout(self.next_box)
        next_box.setContentsMargins(18, 12, 14, 12)
        next_box.setSpacing(16)
        cap = QLabel("다음 할 일")
        cap.setStyleSheet("color: #0071E3; font-weight: bold; border: none; background: transparent;")
        why_col = QVBoxLayout()
        why_col.setSpacing(3)
        why_col.addWidget(cap)
        why_col.addWidget(self.next)
        why_col.addWidget(self.next_why)
        next_box.addLayout(why_col, 1)
        next_box.addWidget(self.next_btn, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["그룹 / 파일", "쪽", "뺀 쪽", "글자 추출", "글자 지움", "한글", "해상도"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, w in ((1, 60), (2, 80), (3, 110), (4, 100), (5, 90), (6, 120)):
            self.tree.setColumnWidth(c, w)
        self.tree.header().setStretchLastSection(False)
        self.tree.itemSelectionChanged.connect(self._sync_buttons)
        self.tree.itemDoubleClicked.connect(lambda *_a: self.edit_regions())
        back = QPushButton("← 프로젝트 목록")
        back.setObjectName("project.back")  # 클릭 기록 이름 (ui_log)
        back.setFlat(True)
        back.clicked.connect(self.win.show_home)
        self.b_add = QPushButton("파일 넣기")
        self.b_add.clicked.connect(self.add_files)
        self.b_regions = QPushButton("영역 지정")
        self.b_regions.clicked.connect(self.edit_regions)
        self.b_pages = QPushButton("뺄 쪽")
        self.b_pages.clicked.connect(self.exclude_pages)
        self.b_rename = QPushButton("이름 바꾸기…")
        self.b_rename.setToolTip("고른 그룹의 이름을 바꿉니다 (그룹 안 파일·결과는 그대로)")
        self.b_rename.clicked.connect(self.rename_group)
        self.b_folders = QToolButton()
        self.b_folders.setText("폴더 ▾")
        self.b_folders.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        fmenu = QMenu(self.b_folders)
        self.a_folder = fmenu.addAction("이 그룹·파일 폴더 열기")
        self.a_folder.setToolTip("고른 그룹·파일의 작업 폴더 (안 골랐으면 이 프로젝트 폴더)")
        self.a_folder.triggered.connect(lambda _c=False: self.open_folder())
        self.a_game_folder = fmenu.addAction("게임 폴더 열기 (용어집·검수 엑셀)")
        self.a_game_folder.setToolTip("용어집·아이콘 검증 엑셀과 번역 검수 엑셀이 있는 게임 폴더")
        self.a_game_folder.triggered.connect(lambda _c=False: self.open_game_folder())
        self.b_folders.setMenu(fmenu)
        self.b_refresh = QPushButton("새로 고침")
        self.b_refresh.clicked.connect(self.refresh)
        self.b_delete = QPushButton("삭제…")
        self.b_delete.setToolTip("고른 그룹 또는 파일을 휴지통으로 옮깁니다 (확인 창이 뜹니다)")
        self.b_delete.clicked.connect(self.delete_selected)
        self.b_reset = QPushButton("초기화…")
        self.b_reset.clicked.connect(self.reset_selected)
        make_danger(self.b_delete)
        make_danger(self.b_reset)
        # 맨 위 줄: 이동 | 폴더·새로 고침, 그 아래 제목·부제
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(self.title)
        titles.addWidget(self.sub)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addLayout(titles, 1)
        # 편집 줄 (목록 바로 위): 만들기·고치기 | 되돌리기 어려운 것은 오른쪽 끝
        edit = QHBoxLayout()
        edit.setSpacing(6)
        edit.addWidget(section_title("카드 파일"))
        edit.addSpacing(8)
        for b in (self.b_add, self.b_regions, self.b_pages, self.b_rename):
            edit.addWidget(b)
        edit.addStretch(1)
        edit.addWidget(self.b_reset)
        edit.addWidget(self.b_delete)
        # 원문·번역: 추출 -> 아이콘 -> 원문 확인 -> 용어집 -> 번역 -> 번역 검수
        self.steps = StepActions(self)
        self.step_buttons = {}
        self.step_scope: dict[str, QLabel] = {}  # 단계 단추 밑에 보이는 ‘대상: …’ 글
        steps = QHBoxLayout()
        steps.addWidget(self._row_caption("원문·번역"))
        self.step_fns = {}
        for i, (key, fn) in enumerate((
                ("extract", self.steps.extract),
                ("review", self.steps.source_check),
                ("glossary", self.steps.glossary),
                ("translate", self.steps.translate),
                ("check", self.steps.review_translation))):
            if i:
                steps.addWidget(self._arrow())
            steps.addWidget(self._step_button(key, fn))
        steps.addStretch(1)
        # 카드 만들기: 한글 넣기(안 지운 파일은 먼저 지움) -> 결과 보기, 시험 실행
        self.out = OutputActions(self)
        outs = QHBoxLayout()
        outs.addWidget(self._row_caption("카드 만들기"))
        for i, (key, fn) in enumerate((
                ("compose", self.out.compose),
                ("results", self.out.results),
                ("print", self.out.print_a4))):
            if i:
                outs.addWidget(self._arrow())
            outs.addWidget(self._step_button(key, fn))
        self.step_buttons["print"].setProperty("ui_code_last", True)  # ui_codes.LAST: 뒤 단추 번호를 밀지 않게
        outs.addStretch(1)
        outs.addWidget(self._step_button("test", self.out.test_run))
        self.b_test_history = QPushButton("시험 기록")
        self.b_test_history.setToolTip("최근 시험 5번: 결과 다시 보기 · 같은 카드로 다시 시험 · 두 시험 비교")
        self.b_test_history.clicked.connect(lambda _c=False: self.out.test_history())
        outs.addWidget(self.b_test_history)
        # 작업 대상: 목록 바로 위. 목록에서 고른 것이 위 단계 버튼의 범위가 된다
        self.scope_label = QLabel("작업 대상: 전체")
        self.scope_label.setStyleSheet("color: #0071E3; font-weight: bold")
        self.scope_label.setToolTip("아래 목록에서 고른 항목.\n"
                                    "① 글자 추출 · ④ 전체 번역: 보통 전체에 합니다 "
                                    "(그룹·파일을 고른 채 누르면 전체/고른 항목만을 묻습니다).\n"
                                    "⑥ 한글 넣기 · 결과 보기 · A4에 모으기 · 시험 실행: 그룹마다 합니다 (전체를 고른 채 누르면 그룹을 고릅니다).\n"
                                    "② 원문 확인 · ③ 용어집: 늘 게임 전체에 합니다 (원문 확인 창에서 파일로 거를 수 있습니다).")
        self.scope_hint = QLabel()
        self.scope_hint.setStyleSheet("color: #6E6E73")
        scope_row = QHBoxLayout()
        scope_row.addWidget(self.scope_label)
        scope_row.addWidget(self.scope_hint, 1)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.setStyleSheet(STEP_QSS)
        # 파일이 없을 때 표 자리에 보이는 안내
        empty = QWidget()
        empty.setObjectName("empty")
        empty.setStyleSheet(f"QWidget#empty {{ {EMPTY_QSS} }}")
        el = QVBoxLayout(empty)
        el.addStretch(1)
        msg = QLabel("아직 카드 파일이 없습니다.\n카드 PDF나 그림(JPG·PNG)을 넣으면 여기에 파일과 진행 상황이 보입니다.")
        msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        msg.setStyleSheet("color: #6E6E73; font-size: 11pt; border: none; background: transparent;")
        el.addWidget(msg)
        add2 = QPushButton("＋  파일 넣기")
        add2.setObjectName("project.add_files_empty")
        add2.setStyleSheet(PRIMARY_QSS)
        add2.clicked.connect(self.add_files)
        el.addWidget(add2, alignment=Qt.AlignmentFlag.AlignCenter)
        el.addStretch(1)
        self.empty = empty
        self.body = QStackedWidget()
        self.body.addWidget(self.tree)
        self.body.addWidget(empty)
        nav = QHBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.addWidget(back)
        nav.addStretch(1)
        nav.addWidget(self.b_folders)
        nav.addWidget(self.b_refresh)
        # 단계 버튼 두 줄은 흰 카드 하나에, 파일 목록은 다른 카드에
        steps.setSpacing(3)
        outs.setSpacing(3)
        # 알림 한 줄: 단계가 끝난 뒤 알릴 것(창 대신). 다음 알림이 올 때까지 남는다. 없으면 줄을 감춘다
        self.notice_row = QWidget()
        self.notice_row.setObjectName("notice_row")
        self.notice_label = QLabel()
        self.notice_label.setObjectName("notice_label")
        self.notice_label.setWordWrap(True)
        self.notice_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notice_label.setStyleSheet("color: #3A3A3C; border: none; background: transparent;")
        self.notice_btn = QPushButton()
        self.notice_btn.setObjectName("notice_btn")
        self.notice_btn.setProperty("ui_code_late", True)  # ui_codes.LATE: 있다 없다 하는 단추라 번호를 밀지 않게 뒤에 센다
        self.notice_btn.clicked.connect(self._notice_clicked)
        self._notice_fn = None
        nl = QHBoxLayout(self.notice_row)
        nl.setContentsMargins(4, 2, 4, 0)
        nl.setSpacing(8)
        nl.addWidget(self.notice_label, 1)
        nl.addWidget(self.notice_btn)
        self.notice_row.setVisible(False)
        # API 키로 쓸 때만: 지금까지 쓴 금액과 예산
        self.cost_row = QWidget()
        self.cost_label = QLabel()
        self.cost_label.setStyleSheet("color: #52606D")
        self.cost_label.setToolTip("이 프로젝트에서 API 키로 쓴 금액을 앱이 정가로 계산한 값입니다 (1.57.0부터 셉니다).\n"
                                   "실제 청구액은 Anthropic 콘솔에서 확인하세요.")
        self.b_budget = QPushButton("예산…")
        self.b_budget.setToolTip("예산에 닿으면 새 요청을 보내지 않고 멈춘 뒤 물어봅니다")
        self.b_budget.setProperty("ui_code_late", True)
        self.b_budget.clicked.connect(lambda _c=False: self.edit_budget())
        cl = QHBoxLayout(self.cost_row)
        cl.setContentsMargins(0, 2, 0, 0)
        cl.setSpacing(8)
        cl.addWidget(self.cost_label)
        cl.addWidget(self.b_budget)
        cl.addStretch(1)
        titles.addWidget(self.cost_row)
        steps_card = card(steps, outs, self.notice_row, margins=(10, 10, 10, 10), spacing=8)
        files_card = card(edit, scope_row, self.body, margins=(12, 10, 12, 12), spacing=8)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 4, 12, 10)
        lay.setSpacing(10)
        lay.addLayout(nav)
        lay.addLayout(head)
        lay.addWidget(self.banner)
        lay.addWidget(self.next_box)
        lay.addWidget(steps_card)
        lay.addWidget(files_card, 1)

    # ---- 알림 한 줄 (단계 카드 안, 단계 단추 바로 아래)
    def notify(self, text: str, button: str | None = None, fn=None) -> None:
        """알림 한 줄을 바꾼다. 다음 알림이 오거나 프로젝트를 닫을 때까지 남는다. button: 작은 단추 글, fn: 누르면 할 일."""
        text = " ".join(str(text).split())
        self.notice_label.setText(text)
        self.notice_label.setToolTip(text)
        self._notice_fn = fn if button else None
        self.notice_btn.setText(button or "")
        self.notice_btn.setVisible(bool(button))
        self.notice_row.setVisible(bool(text))

    def clear_notice(self) -> None:
        self.notify("")

    def _notice_clicked(self) -> None:
        fn = self._notice_fn
        if fn is not None:
            fn()

    @staticmethod
    def _row_caption(text: str) -> QLabel:
        lb = QLabel(text)
        lb.setFixedWidth(70)
        lb.setStyleSheet("color: #3A3A3C; font-weight: bold")
        return lb

    @staticmethod
    def _arrow() -> QLabel:
        lb = QLabel("›")
        lb.setStyleSheet("color: #AEAEB2; font-size: 12pt;")
        return lb

    # ---- 목록 오른쪽 클릭 메뉴
    def _menu_items(self, kind: str, d: dict | None = None) -> list[tuple[str, object] | None]:
        """줄 종류별 메뉴 [(글자, 부를 함수)], None은 구분선. d: 고른 줄의 정보 (이미지로 넣은 파일이면 ‘다시 자르기’)."""
        if kind == "file":
            recut = [("다시 자르기…", self.recut_selected)] if (d or {}).get("from_images") else []
            return [("영역 지정", self.edit_regions), ("뺄 쪽…", self.exclude_pages), ("폴더 열기", self.open_folder),
                    None, ("글자 지우기…", self.erase_selected), *recut, ("초기화…", self.reset_selected),
                    ("삭제…", self.delete_selected)]
        if kind == "group":
            return [("영역 지정", self.edit_regions), ("이름 바꾸기…", self.rename_group), ("폴더 열기", self.open_folder),
                    None, ("글자 지우기…", self.erase_selected), ("초기화…", self.reset_selected),
                    ("삭제…", self.delete_selected)]
        return [("파일 넣기", self.add_files), ("글자 지우기…", self.erase_selected), ("초기화…", self.reset_selected)]

    def erase_selected(self):
        """오른쪽 클릭 ‘글자 지우기…’: 고른 범위의 원문 글자를 지금 지운다 (이미 지웠으면 ‘그래도 다시 지우기’를 묻는다).
        보통은 뒤에서 지우기와 ⑥ 한글 넣기가 알아서 지우므로, 미리 지워 두거나 처음부터 다시 지울 때 쓴다."""
        self.out.erase()

    def _context_menu(self, pos):
        it = self.tree.itemAt(pos)
        if it is None:
            return
        self.tree.setCurrentItem(it)
        sel = self._selected()
        if not sel:
            return
        menu = QMenu(self)
        for entry in self._menu_items(sel[0], sel[1] if isinstance(sel[1], dict) else None):
            if entry is None:
                menu.addSeparator()
            else:
                text, fn = entry
                menu.addAction(text, lambda f=fn: f())
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _step_button(self, key: str, fn) -> QPushButton:
        b = QPushButton(STEP_INFO[key][0])
        b.setProperty("step", "todo")
        b.clicked.connect(lambda _c=False, f=fn: f())
        self.step_buttons[key] = b
        self.step_fns[key] = fn
        cap = QLabel()
        cap.setObjectName(f"step_scope_{key}")
        cap.setStyleSheet(f"color: {theme.TEXT_SUB}; font-size: 9pt; border: none; background: transparent;")
        cap.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        cap.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)  # 글이 단추보다 길어도 잘리지 않게
        self.step_scope[key] = cap
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(1)
        bl.addWidget(b)
        bl.addWidget(cap)
        return box

    def load(self, project_dir: Path):
        old = self.project_dir
        if old is not None and Path(old) != Path(project_dir):
            if self.steps.resume_pdir is not None:  # 다른 프로젝트의 자동 이어 하기 예약은 멈추고 알린다
                self.win.statusBar().showMessage("다른 프로젝트를 열어 자동 이어 하기 예약을 취소했습니다. 원래 프로젝트에서 "
                                                 "‘① 글자 추출’을 누르면 남은 카드부터 이어서 읽습니다", 15000)
            self.steps.cancel_resume(notify=False)
        self.project_dir = Path(project_dir)
        self.clear_notice()  # 지난 프로젝트의 알림은 지운다
        try:  # 앱이 중간에 꺼지는 등으로 남은 작업 폴더(.cleared-*·.translated-*) 정리 (지금 쓰는 폴더는 두다)
            service.cleanup_work_dirs(self.project_dir)
        except service.NewerFormatError:
            raise
        except Exception:  # noqa: BLE001 - 정리를 못 해도 프로젝트는 연다
            log.debug("남은 작업 폴더 정리 실패", exc_info=True)
        self.refresh()

    def refresh(self):
        if self.project_dir is None:
            return
        self.ov = service.project_overview(self.project_dir)
        o = self.ov
        self.title.setText(o["name"])
        gv = f" · 용어집 {o['glossary_version']}번째 확정본" if o.get("glossary_version") else ""
        self.sub.setText(f"게임: {o['game']} · 상태: {o['status_label']}{gv}")
        self._show_cost(o["api_cost"])
        lim = o.get("card_limit")
        self.banner.setVisible(bool(lim))
        if lim:
            self.banner_text.setText(f"시험 모드: 파일마다 앞 {lim}장만 작업합니다 "
                                     "(추출·번역·검수 엑셀·지우기·한글 넣기 모두)")
        key = o.get("next_key") or "add"
        self.next_btn.setText(f"▶ {NEXT_TEXT.get(key, key)}")
        self.next.setText(o["next_step"])
        keep = self._selection_key()
        self.tree.blockSignals(True)  # 다시 채우는 동안 선택 바뀜 신호(옛 항목)를 막는다
        self.tree.clear()
        files_all = [f for g in o["groups"] for f in g["files"]]
        up_on = bool(service.get_settings().upscale_on)  # 해상도 칸: 한글 넣기 전에 키울 파일 표시
        allit = QTreeWidgetItem([f"전체  (그룹 {len(o['groups'])}개 · 파일 {len(files_all)}개)"])
        allit.setData(0, Qt.ItemDataRole.UserRole, ("all", {"name": "전체"}))
        bold = QFont(self.tree.font())
        bold.setBold(True)
        allit.setFont(0, bold)
        allit.setToolTip(0, "전체를 고르면 작업·결과 버튼이 프로젝트의 모든 파일에 대해 진행합니다.\n"
                            "그룹이나 파일을 고르면 그것만 합니다.")
        self.tree.addTopLevelItem(allit)
        self.all_item = allit
        for g in o["groups"]:
            if g.get("per_card"):
                left = sum(len(f["no_regions"]) for f in g["files"])
                total = sum(f["included"] for f in g["files"])
                label = f"{g['name']}  (카드마다 영역 — 지정 {total - left}/{total}장)"
            elif g["has_regions"]:
                label = f"{g['name']}  (영역 {g['regions']}개)"
            else:
                label = f"{g['name']}  (영역 없음 — 영역 지정 필요)"
            gi = QTreeWidgetItem([label])
            gi.setData(0, Qt.ItemDataRole.UserRole, ("group", g))
            gi.setFont(0, bold)
            gi.setToolTip(0, "그룹: 같은 형식의 카드 파일 묶음. 두 번 누르면 영역 지정 창이 열립니다")
            if not g["has_regions"]:
                gi.setBackground(0, QColor("#F4B183"))
            allit.addChild(gi)
            for f in g["files"]:
                ex = f"{len(f['excluded'])}쪽 뺌" if f["excluded"] else "—"
                full = f["included"] > 0 and f["extracted"] >= f["included"]
                ext = f"{f['extracted']}/{f['included']}장" + (" (시험)" if lim else "")
                res, res_tip = self._dpi_cell(f.get("dpi"), up_on, bool(f.get("dpi_unknown")))
                fi = QTreeWidgetItem([f["name"], str(f["pages"]), ex, ext,
                                      "완료" if f["erased"] else "—", "완료" if f["composed"] else "—", res])
                fi.setToolTip(6, res_tip)
                fi.setData(0, Qt.ItemDataRole.UserRole, ("file", f))
                fi.setToolTip(3, "읽은 카드 / 작업할 카드")
                fi.setToolTip(4, "완료 = 이 파일 전체를 했습니다")
                fi.setToolTip(5, "완료 = 이 파일 전체를 했습니다")
                if f["excluded"]:
                    tip = "뺀 쪽: " + ", ".join(map(str, f["excluded"]))
                    fi.setToolTip(2, tip + (f"\n이유: {f['exclude_reason']}" if f["exclude_reason"] else ""))
                if f.get("dpi_unknown") or (f.get("dpi") and f["dpi"] < service.UPSCALE_ASK_BELOW_DPI):  # 낮은 해상도: 눈에 띄게
                    fi.setForeground(6, QColor("#B25000"))
                for col in range(1, 7):
                    fi.setTextAlignment(col, Qt.AlignmentFlag.AlignCenter)
                    if fi.text(col) == "—":
                        fi.setForeground(col, QColor("#AEAEB2"))
                for col, done in ((3, full), (4, f["erased"]), (5, f["composed"])):
                    if done:
                        fi.setBackground(col, QColor(DONE_BG))
                        fi.setForeground(col, QColor("#2F5E23"))
                gi.addChild(fi)
            gi.setExpanded(True)
        allit.setExpanded(True)
        self._restore_selection(keep)
        self.tree.blockSignals(False)
        self.body.setCurrentWidget(self.tree if o["groups"] else self.empty)
        self._sync_buttons()
        self._sync_steps()
        self.bg.kick()  # 지워야 할 파일이 있으면 뒤에서 지운다 (③ 용어집부터, 원문이 바뀐 카드도)

    def step_states(self) -> dict[str, str]:
        """단계 버튼마다 ‘done’(끝남) · ‘now’(다음에 할 일) · ‘todo’. overview 값으로만 판단한다."""
        o = self.ov
        files = [f for g in o["groups"] for f in g["files"]]
        st = o["status"]
        past_extract = st in ("glossary_review", "glossary_confirmed", "translating", "translated")
        done = {
            "extract": bool(files) and all(f["included"] > 0 and f["extracted"] >= f["included"] for f in files),
            # ② 원문 확인: 용어집으로 넘어갔거나, 추출이 끝났고 ‘고칠 것’(빨강) 영역이 없을 때
            "review": past_extract or (bool(files) and o.get("source_fix") == 0 and all(
                f["included"] > 0 and f["extracted"] >= f["included"] for f in files)),
            "glossary": st in ("glossary_confirmed", "translating", "translated"),
            "translate": st == "translated",
            "check": self._review_done(),
            "compose": bool(files) and all(f["composed"] for f in files) and not self.stale_composed(),
            "results": False, "print": False, "test": False,
        }
        nxt = o.get("next_key")  # 낡은 한글 넣기 결과가 있으면 서비스가 compose를 준다
        return {k: "now" if k == nxt else ("done" if done[k] else "todo") for k in self.step_buttons}

    def stale_composed(self, scoped: bool = False) -> int:
        """재료가 바뀌어 한글 넣기 결과가 낡은 카드(쪽) 수 (overview 파일 dict의 stale_composed).
        scoped: 목록에서 고른 범위만 (아무것도 안 골랐으면 프로젝트 전체)."""
        files = self.scoped_files() if scoped else [f for g in self.ov.get("groups", []) for f in g["files"]]
        return sum(int(f.get("stale_composed", 0) or 0) for f in files)

    def _review_done(self) -> bool:
        """번역 검수 끝남: 확인할 칸(꼭 고칠·확인해 볼)을 모두 확인함."""
        rv = self.ov.get("review")
        return bool(rv and rv.get("total", 0) > 0 and not rv.get("must_left") and not rv.get("look_left"))

    def do_next(self):
        """‘다음 할 일’ 큰 버튼: next_key에 맞는 단계를 부른다."""
        key = self.ov.get("next_key") or "add"
        if key == "add":
            self.add_files()
        elif key == "regions":
            g = next((g for g in self.ov["groups"] if g["files"] and not g["has_regions"]), None) or next(
                (g for g in self.ov["groups"] if g.get("per_card") and any(f["no_regions"] for f in g["files"])), None)
            if g is not None:
                self._open_editor(g)
            else:
                self.edit_regions()
        elif key in self.step_fns:
            self.step_fns[key]()

    def _show_cost(self, c: dict) -> None:
        from app.qt.step_common import usd

        # 설정은 구독이어도 ① 추출 창에서 이번만 API 키를 골랐으면 보인다
        self.cost_row.setVisible(service.uses_api() or self.steps.extract_engine in ("api", "gemini"))
        self.cost_label.setText(f"API 사용료: 지금까지 약 {usd(c['spent_usd'])} · 예산 "
                                + (usd(c["budget_usd"]) if c["budget_usd"] else "없음"))

    def edit_budget(self) -> bool:
        """프로젝트의 API 예산을 정한다. 바꿨으면 True."""
        c = service.api_cost(self.project_dir)
        v, ok = QInputDialog.getDouble(self, "프로젝트 예산",
                                       "이 프로젝트에 API로 쓸 최대 금액(달러)입니다. 0이면 예산 없이 씁니다.\n"
                                       "닿으면 멈추고 물어봅니다 (이미 보낸 요청 몫만큼은 조금 넘을 수 있습니다).",
                                       c["budget_usd"] or 0.0, 0.0, 100000.0, 2)
        if not ok:
            return False
        try:
            self._show_cost(service.set_api_budget(self.project_dir, v))
        except OSError as e:
            show_problem(self, "예산을 저장하지 못했습니다", str(e))
            return False
        return True

    def turn_off_card_limit(self):
        service.set_card_limit(self.project_dir, None)
        self.win.statusBar().showMessage("시험 모드를 껐습니다. 다음 작업부터 모든 카드를 합니다")
        self.refresh()

    def _sync_steps(self):
        o = self.ov
        files = [f for g in o["groups"] for f in g["files"]]
        ready = bool(files) and all(g["has_regions"] for g in o["groups"] if g["files"])
        extracted = any(f["extracted"] for f in files)
        st = o["status"]
        on = {
            "extract": ready, "review": extracted,
            # 후보 만들기(추출 중)·확정(검증 중)·확정 뒤 고치기 (바뀐 용어가 든 칸만 다시 번역됨)
            "glossary": extracted and st in ("extracting", "glossary_review", "glossary_confirmed", "translating",
                                             "translated"),
            "translate": st in ("glossary_confirmed", "translating", "translated"),
            "check": st in ("translating", "translated") and any(f.get("translated") for f in files),
            # 그룹만 번역을 끝내도 그 그룹은 한글을 넣을 수 있다 (안 지운 파일은 한글 넣기가 먼저 지운다)
            "compose": st in ("translating", "translated") and any(f.get("translated") for f in files),
            "results": any(f["composed"] for f in files),
            "print": any(f["composed"] for f in files),
            "test": ready and st in ("translating", "translated") and any(f.get("translated") for f in files),
        }
        states = self.step_states()
        self.b_test_history.setEnabled(bool(files))  # 기록이 없으면 누를 때 알려 준다
        for k, b in self.step_buttons.items():
            b.setEnabled(on[k])
            text, what, why = STEP_INFO[k]
            stt = states[k] if on[k] or states[k] == "done" else "todo"
            stale = self.stale_composed(scoped=True) if k == "compose" else 0
            if stale:
                b.setText(f"{text.split(' ')[0]} 다시 넣기 {stale}장")  # ⑥ 다시 넣기 3장
            else:
                b.setText(text + (" ✓" if stt == "done" else ""))
            if not on[k]:
                b.setToolTip(f"{what}\n지금은 쓸 수 없음: {why}")
            elif k == "check" and o.get("review"):
                rv = o["review"]
                b.setToolTip(f"{what}\n확인 {rv['checked']}/{rv['total']}칸 · 꼭 고칠 칸 {rv['must_left']} · "
                             f"확인해 볼 칸 {rv['look_left']}")
            elif stt == "done":
                b.setToolTip(f"{what}\n끝난 단계입니다 (다시 할 수도 있습니다)")
            else:
                b.setToolTip(what)
            if b.property("step") != stt:
                b.setProperty("step", stt)
                b.style().unpolish(b)
                b.style().polish(b)

    def _selected(self):
        it = self.tree.currentItem()
        return it.data(0, Qt.ItemDataRole.UserRole) if it else None

    def _selection_key(self):
        sel = self._selected()
        if not sel:
            return ("all", None)
        kind, d = sel
        return (kind, None if kind == "all" else str(d["dir"]))

    @staticmethod
    def _dpi_cell(dpi, up_on: bool, unknown: bool = False) -> tuple[str, str]:
        """파일 목록의 해상도 칸 (글, 말풍선): ‘150dpi → 300’(키울 때), ‘600dpi’, 벡터 PDF는 ‘벡터’,
        해상도 정보 없이 넣은 그림은 ‘알 수 없음’."""
        if unknown:
            return "알 수 없음", ("이 그림에는 믿을 수 있는 해상도 정보가 없습니다. 300dpi로 키우기가 맞게 되지 않고, "
                                "결과 PDF의 카드 크기가 실제와 다를 수 있습니다.\n오른쪽 클릭 ‘다시 자르기…’에서 실제 카드 크기를 "
                                "넣으면 해상도를 계산합니다 (카드 자리를 직접 그린 파일은 삭제하고 다시 넣으세요)")
        if not dpi:
            return "벡터", "배경 스캔 그림이 없는 PDF (글자가 벡터): 해상도 키우기와 상관없습니다"
        text, tip = f"{round(dpi)}dpi", f"카드 배경 스캔 해상도 {round(dpi)}dpi"
        if service.upscale_applies(dpi):
            if up_on:
                text += f" → {service.UPSCALE_TARGET_DPI}"
                tip += f"\n한글을 넣기 전에 {service.UPSCALE_TARGET_DPI}dpi로 키웁니다 (설정 > 한글 넣기 전 해상도 키우기)"
            elif dpi < service.UPSCALE_ASK_BELOW_DPI:
                tip += "\n해상도가 낮습니다. 설정 > ‘한글 넣기 전 해상도 키우기’를 켜면 인쇄가 덜 거칠어집니다"
        return text, tip

    def _restore_selection(self, key):
        """새로 고친 뒤에도 고른 항목을 그대로 (없어졌으면 ‘전체’)."""
        kind, ident = key or ("all", None)
        target = self.all_item
        if kind != "all":
            stack = [self.all_item]
            while stack:
                it = stack.pop()
                d = it.data(0, Qt.ItemDataRole.UserRole)
                if d and d[0] == kind and str(d[1].get("dir")) == ident:
                    target = it
                    break
                stack += [it.child(i) for i in range(it.childCount())]
        self.tree.setCurrentItem(target)

    def select_group(self, g: dict):
        """그리드에서 그 그룹을 고른다 (한글 넣기·결과 보기·시험 실행에서 고른 그룹을 목록에도 보이게)."""
        stack = [self.all_item] if getattr(self, "all_item", None) is not None else []
        while stack:
            it = stack.pop()
            d = it.data(0, Qt.ItemDataRole.UserRole)
            if d and d[0] == "group" and str(d[1].get("dir")) == str(g["dir"]):
                self.tree.setCurrentItem(it)
                return
            stack += [it.child(i) for i in range(it.childCount())]

    def select_all(self):
        """그리드에서 ‘전체’를 고른다."""
        if getattr(self, "all_item", None) is not None:
            self.tree.setCurrentItem(self.all_item)

    def scope(self) -> tuple[str, list | None]:
        """작업·결과 버튼이 할 범위: (설명, 파일 폴더 목록 | None=전체)."""
        sel = self._selected()
        if not sel or sel[0] == "all":
            return "전체", None
        kind, d = sel
        if kind == "group":
            return f"그룹 ‘{d['name']}’", [f["dir"] for f in d["files"]]
        return f"파일 ‘{d['key']}’", [d["dir"]]

    def scoped_files(self) -> list[dict]:
        """범위 안 파일(overview의 파일 dict)."""
        _label, dirs = self.scope()
        files = [f for g in self.ov["groups"] for f in g["files"]]
        if dirs is None:
            return files
        want = {str(Path(x)) for x in dirs}
        return [f for f in files if str(Path(f["dir"])) in want]

    def _group_of_selection(self) -> dict | None:
        sel = self._selected()
        if not sel or sel[0] == "all":
            return self.ov["groups"][0] if len(self.ov.get("groups", [])) == 1 else None
        kind, d = sel
        if kind == "group":
            return d
        # 목록을 다시 채우는 사이에는 옛 항목이 잠깐 남을 수 있다: 못 찾으면 None
        return next((g for g in self.ov["groups"] if any(str(f["dir"]) == str(d["dir"]) for f in g["files"])), None)

    def _sync_next_why(self):
        """‘다음 할 일’ 상자 둘째 줄: 그 단계가 하는 일과 대상."""
        if not hasattr(self, "next_why"):
            return
        key = self.ov.get("next_key") or "add"
        if key == "add":
            why = "카드 PDF나 그림(JPG·PNG)을 프로젝트에 넣습니다"
        elif key == "regions":
            why = "카드에서 번역할 글자가 있는 곳을 영역으로 지정합니다"
        elif key == "results":
            why = "모든 카드에 한글을 넣었습니다. 번역을 고치려면 ‘⑤ 번역 검수’에서 고친 뒤 ‘⑥ 한글 넣기’를 다시 누르세요."
        elif key in STEP_INFO:
            why = STEP_INFO[key][1] + " · 대상: " + self.scope()[0]
        else:
            why = ""
        self.next_why.setText(why)

    # 단계마다 무엇에 하는가: 'ask'(①·④: 전체, 고른 것이 있으면 묻는다) · 'game'(②·③: 늘 게임 전체) ·
    # 'group'(⑥·결과 보기·A4에 모으기·시험 실행: 그룹마다) · 'pick'(⑤: 고른 그룹·파일, 없으면 전체)
    STEP_SCOPE = {"extract": "ask", "translate": "ask", "review": "game", "glossary": "game", "check": "pick",
                  "compose": "group", "results": "group", "print": "group", "test": "group"}

    def step_scope_text(self, key: str) -> str:
        """단계 단추 밑에 보일 ‘대상: …’ 글 (목록에서 고른 항목에 따라 바뀐다)."""
        kind = self.STEP_SCOPE.get(key, "game")
        sel = self._selected()
        picked = bool(sel) and sel[0] != "all"
        if kind == "game":
            return "대상: 게임 전체"
        if kind == "ask":
            return "대상: 누를 때 고르기" if picked else "대상: 전체"
        if kind == "pick":
            return f"대상: {self.scope()[0]}"
        if key in ("compose", "results", "print") and picked and sel[0] == "file":
            return f"대상: {self.scope()[0]}"  # 파일을 고르면 그 파일만
        g = self._group_of_selection()
        if g is not None:
            return f"대상: 그룹 {g['name']}"
        return "대상: 그룹 고르기"

    def _sync_scope_captions(self) -> None:
        for k, cap in self.step_scope.items():
            cap.setText(self.step_scope_text(k))
            cap.ensurePolished()  # 스타일시트 글자 크기를 반영한 뒤 폭을 잰다
            w = cap.fontMetrics().horizontalAdvance(cap.text()) + 8
            cap.setMinimumWidth(w)
            if cap.parentWidget() is not None:  # 글이 단추보다 길면 단추 칸도 넓힌다 (겹치거나 잘리지 않게)
                cap.parentWidget().setMinimumWidth(w)

    def _sync_buttons(self):
        sel = self._selected()
        self.b_delete.setEnabled(bool(sel) and sel[0] != "all")
        if hasattr(self, "b_rename"):
            self.b_rename.setEnabled(bool(sel) and sel[0] == "group")
        self._sync_next_why()
        self._sync_scope_captions()
        if hasattr(self, "b_reset"):
            self.b_reset.setEnabled(bool(self.ov.get("groups")))
            label, _d = self.scope()
            self.b_reset.setToolTip(f"{label}의 작업 결과(추출·지운 카드·한글 카드)를 비우고 다시 할 수 있게 합니다.\n"
                                    "파일·영역·뺄 쪽 설정은 그대로입니다 (‘삭제’는 그룹·파일 자체를 뺍니다).")
        if hasattr(self, "scope_label"):
            label = self.scope()[0]
            self.scope_label.setText(f"작업 대상: {label}")
            self.scope_hint.setText(" — 추출·번역은 전체에, ⑥ 한글 넣기부터는 그룹마다 합니다 (목록에서 그룹을 고르면 그 그룹만)"
                                    if label == "전체"
                                    else " — ⑥ 한글 넣기·결과 보기는 이 범위에, 추출·번역은 누를 때 전체/이것만을 묻습니다")
        self.b_pages.setEnabled(bool(sel and sel[0] == "file"))
        self.b_regions.setEnabled(self._group_of_selection() is not None)

    def add_files(self):
        pdir = Path(self.project_dir)
        dlg = AddFilesDialog(self.project_dir, self)
        if dlg.exec():
            self.refresh()
            info = dlg.result_info or {}
            run = info.get("background")
            if run is not None:  # 나머지 시트는 뒤에서 넣는다: 끝나면 목록을 새로 고치고 알린다
                run.finished.connect(lambda ok, msg: self._import_finished(pdir, ok, msg))
                if run.done:  # 창이 닫히는 사이에 이미 끝났다 (신호를 놓쳤다)
                    self._import_finished(pdir, run.ok, run.message)
            extra = " · ".join(list(info.get("warnings") or []) + list(info.get("skipped") or []))  # 0D 경고는 알림 한 줄로
            if extra:
                self.notify(extra)
            if info.get("added") and not info.get("has_regions"):
                g = next((g for g in self.ov["groups"] if g["name"] == info["group"]), None)
                if g is None:
                    return
                if service.auto_open_enabled("auto_open_regions"):
                    # 영역 지정 창은 이 대화상자 처리가 끝난 뒤에 연다 (같은 프로젝트일 때만)
                    self.notify((extra + " · " if extra else "") + f"‘{info['group']}’ 그룹에 영역이 없어 영역 지정 창을 엽니다")
                    QTimer.singleShot(0, lambda: self._open_editor_later(pdir, info["group"]))
                elif QMessageBox.question(self, "영역 지정", f"‘{info['group']}’ 그룹에 영역이 없습니다. 지금 지정할까요?") \
                        == QMessageBox.StandardButton.Yes:
                    self._open_editor(g)

    def _import_finished(self, pdir: Path, ok: bool, msg: str):
        """뒤에서 파일 넣기가 끝남 (bg_import): 같은 프로젝트를 보고 있으면 목록을 새로 고치고 알림 한 줄."""
        try:
            if self.project_dir is None or Path(self.project_dir) != pdir:
                return
            self.refresh()
            if msg:  # 실패면 무엇이 빠졌는지(단위마다)가 msg에 있다
                self.notify(msg if ok else f"뒤에서 넣기에 문제가 있었습니다: {msg}")
        except RuntimeError:  # 화면이 이미 지워짐
            return

    def _open_editor_later(self, pdir: Path, group: str):
        """add_files가 미룬 영역 지정 창 열기: 그사이 다른 프로젝트로 옮겼거나 그룹이 사라졌으면 열지 않는다."""
        try:
            if self.project_dir is None or Path(self.project_dir) != pdir:
                return
            g = next((g for g in self.ov["groups"] if g["name"] == group), None)
            if g and not g["has_regions"]:
                self._open_editor(g)
        except RuntimeError:  # 창이 이미 지워짐
            return

    def edit_regions(self):
        g = self._group_of_selection()
        if g is None:
            QMessageBox.information(self, "그룹 고르기", "영역을 지정할 그룹(또는 그 안의 파일)을 고르세요")
            return
        self._open_editor(g)

    def _open_editor(self, g: dict):
        if not g["files"]:
            QMessageBox.information(self, "파일 없음", "그룹에 파일을 먼저 넣으세요")
            return
        groups = [{"name": x["name"], "dir": x["dir"], "files": [f["dir"] for f in x["files"]]}
                  for x in self.ov["groups"]]
        ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]], self, groups=groups)
        ed.saved.connect(self.refresh)
        ed.setWindowState(ed.windowState() | Qt.WindowState.WindowMaximized)
        ed.exec()
        self.refresh()

    def reset_selected(self):
        """초기화: 고른 범위(전체·그룹·파일)의 작업 결과를 비운다. 파일·영역은 남긴다 (삭제와 다름)."""
        from app.qt.dialogs import ask_choice, show_failure

        label, dirs = self.scope()
        r = ask_choice(self, "초기화", f"{label}의 작업 결과를 비울까요?",
                       [("지운 카드·한글 카드만", "accept"), ("글자 추출부터 모두", "destructive"), ("취소", "reject")],
                       default=0,
                       informative="파일·영역·뺄 쪽 설정은 그대로 두고 결과만 휴지통(.trash)으로 옮깁니다.\n"
                                   "‘삭제’는 다릅니다: 그룹·파일 자체를 프로젝트에서 뺍니다.\n"
                                   "‘글자 추출부터 모두’는 읽은 원문도 비우므로 ① 글자 추출부터 다시 해야 합니다.")
        if r not in (0, 1):
            return
        what = "output" if r == 0 else "all"
        # 뒤에서 지우는 중이면 그 스레드가 끝난 뒤에 비운다 (지우던 파일이 비운 뒤에 다시 생기지 않게)
        self.bg.stop_then(self, "초기화", lambda: self._do_reset(label, dirs, what))

    def _do_reset(self, label: str, dirs, what: str):
        from app.qt.dialogs import show_failure

        try:
            res = service.reset_files(self.project_dir, dirs, what)
        except OSError as e:
            show_failure(self, "초기화하지 못했습니다", str(e))
            self.refresh()
            return
        self.win.statusBar().showMessage(f"{label}: 결과 {len(res['moved'])}개를 휴지통으로 옮겼습니다 "
                                         "(⑥ 한글 넣기나 오른쪽 클릭 ‘글자 지우기…’를 누를 때까지 뒤에서 다시 지우지 않습니다)")
        self.refresh()

    def rename_group(self):
        """고른 그룹의 이름을 바꾼다."""
        from PySide6.QtWidgets import QInputDialog, QLineEdit

        sel = self._selected()
        if not sel or sel[0] != "group":
            QMessageBox.information(self, "그룹 고르기", "이름을 바꿀 그룹을 목록에서 고르세요")
            return
        d = sel[1]
        new, ok = QInputDialog.getText(self, "그룹 이름 바꾸기", f"‘{d['name']}’ 그룹의 새 이름:", QLineEdit.EchoMode.Normal,
                                       d["name"])
        new = (new or "").strip()
        if not ok or not new or new == d["name"]:
            return
        try:
            gdir = service.rename_group(self.project_dir, d["name"], new)
        except (OSError, KeyError, ValueError) as e:
            show_problem(self, "그룹 이름을 바꾸지 못했습니다", str(e),
                         "이 그룹의 엑셀·PDF가 열려 있으면 닫고 다시 하세요." if isinstance(e, OSError) else "다른 이름을 쓰세요.")
            return
        self.win.statusBar().showMessage(f"그룹 이름을 ‘{d['name']}’에서 ‘{new}’(으)로 바꿨습니다")
        self.refresh()
        self._restore_selection(("group", str(gdir)))

    def delete_selected(self):
        sel = self._selected()
        if not sel:
            return
        kind, d = sel
        if kind == "group":
            what = (f"‘{d['name']}’ 그룹을 삭제할까요?\n\n그룹의 영역과 그룹 안 파일 {len(d['files'])}개의 "
                    "추출·지운 카드·한글 카드를 모두 휴지통으로 옮깁니다 (데이터 폴더의 휴지통(.trash)에 남습니다).")
        else:
            what = (f"‘{d['key']}’ 파일을 그룹에서 삭제할까요?\n\n이 파일의 원본 사본·추출·지운 카드·한글 카드를 "
                    "휴지통으로 옮깁니다 (데이터 폴더의 휴지통(.trash)에 남습니다). 처음에 고른 원래 PDF는 그대로입니다.")
        if QMessageBox.question(self, "삭제", what, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        # 뒤에서 지우던 스레드가 지우는 중인 폴더를 옮기면 반쯤 남는다: 멈추고 끝난 뒤에 옮긴다
        pdir = Path(self.project_dir)
        self.bg.stop_then(self, "삭제", lambda: self._delete_now(kind, dict(d), pdir))

    def _delete_now(self, kind: str, d: dict, pdir: Path) -> None:
        if self.project_dir is None or Path(self.project_dir) != pdir:  # 기다리는 사이 홈으로 나갔거나 다른 프로젝트를 열었다
            return
        try:
            dest = service.delete_group(self.project_dir, d["name"]) if kind == "group" else service.delete_file(d["dir"])
        except (OSError, KeyError, ValueError) as e:
            show_problem(self, "삭제하지 못했습니다", str(e), "이 파일의 엑셀·PDF가 열려 있으면 닫고 다시 하세요.")
            return
        label = d.get('key') or d['name']
        self.refresh()
        self.notify(f"‘{label}’을(를) 휴지통으로 옮겼습니다", "되돌리기", lambda: self._undo_delete(dest, label))

    def _undo_delete(self, dest, label: str) -> None:
        """알림 줄 ‘되돌리기’: 방금 휴지통으로 옮긴 그룹·파일을 원래 자리로 (E-1). 뒤에서 지우기를 멈춘 뒤에."""
        self.bg.stop_then(self, "되돌리기", lambda: self._undo_delete_now(dest, label))

    def _undo_delete_now(self, dest, label: str) -> None:
        try:
            r = service.restore_trash(dest)
        except (OSError, ValueError) as e:
            show_problem(self, "되돌리지 못했습니다", str(e), "홈의 ‘휴지통…’에서 다시 해 보세요.")
            return
        self.refresh()
        self.notify(f"‘{label}’을(를) 되살렸습니다. {r['note']}".strip())

    def recut_selected(self):
        """이미지 시트로 넣은 파일을 지금 방식으로 다시 자른다 (예전 버전에서 잘못 잘린 시트)."""
        sel = self._selected()
        if not sel or sel[0] != "file":
            return
        d = sel[1]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            chk = service.recut_check(d["dir"])
        except (OSError, ValueError) as e:
            chk = service.RecutCheck(False, str(e))
        finally:
            QApplication.restoreOverrideCursor()
        if not chk.can:
            show_problem(self, "다시 자를 수 없습니다", chk.reason)
            return
        # 자를 자리를 보고 카드 크기를 정한다 (예상 카드 크기를 바꾸면 그 크기의 카드로 다시 찾는다)
        from app.qt.cut_preview import CutPreviewDialog

        dlg = CutPreviewDialog(chk.image, chk.cols, chk.rows, chk.card_mm, self, ok_text="이대로 다시 자르기",
                               dpi=chk.dpi, from_pdf=chk.from_pdf)
        if not dlg.exec():
            return
        mm = dlg.chosen_mm()
        if mm != chk.card_mm:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                chk = service.recut_check(d["dir"], card_mm=mm)
            except (OSError, ValueError) as e:
                chk = service.RecutCheck(False, str(e))
            finally:
                QApplication.restoreOverrideCursor()
            if not chk.can:
                show_problem(self, "다시 자를 수 없습니다", chk.reason)
                return
        if not chk.changed:
            QMessageBox.information(self, "다시 자르기", f"‘{d['key']}’은(는) 지금 방식으로 잘라도 카드 자리가 같습니다 "
                                    f"(카드 {chk.cards_after}장). 다시 자를 필요가 없습니다.")
            return
        diff = (f"카드 수가 {chk.cards_before}장에서 {chk.cards_after}장으로 바뀝니다." if chk.cards_before != chk.cards_after
                else f"카드 {chk.cards_after}장의 자리가 최대 {chk.moved_px}px 달라집니다." if chk.moved_px else "카드 자리는 그대로입니다.")
        if chk.new_dpi:
            diff += (f"\n해상도가 {f'{round(chk.dpi)}dpi' if chk.dpi else '알 수 없음'}에서 {round(chk.new_dpi)}dpi로 바뀝니다 "
                     "(카드 쪽 크기도 실제 크기로).")
        if chk.notes:
            diff += "\n" + "\n".join(chk.notes)
        what = (f"‘{d['key']}’을(를) 지금 방식으로 다시 자를까요?\n\n{diff}\n\n"
                "카드 그림이 바뀌므로 이 파일의 추출·지운 카드·한글 카드는 휴지통(.trash)으로 옮기고, "
                "① 글자 추출부터 다시 해야 합니다. 그룹의 영역은 그대로입니다."
                + (" 뺄 쪽 설정도 그대로 이어받습니다." if chk.cards_before == chk.cards_after else ""))
        if QMessageBox.question(self, "다시 자르기", what) != QMessageBox.StandardButton.Yes:
            return
        # 뒤에서 글자를 지우는 중이면 끝난 뒤에 (지우는 중인 폴더를 옮기면 반쯤 남는다)
        self.bg.stop_then(self, "다시 자르기", lambda: self._do_recut(d, chk))

    def _do_recut(self, d: dict, chk):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            res = service.recut_file(d["dir"], check=chk)
        except Exception as e:  # noqa: BLE001 - 무엇이 실패해도 알리고 (예전 파일은 recut_file이 되돌린다)
            res = None
            err = str(e) or type(e).__name__
        finally:
            QApplication.restoreOverrideCursor()
        if res is None:
            show_problem(self, "다시 자르지 못했습니다", err,
                         "보통은 예전 파일을 그대로 되돌립니다 (되돌리지 못하면 위에 휴지통 위치가 나옵니다). "
                         "이 파일의 엑셀·PDF가 열려 있으면 닫고 다시 하세요.")
            self.refresh()
            return
        self.win.statusBar().showMessage(f"‘{d['key']}’을(를) 다시 잘랐습니다 (카드 {res.pages}장). ① 글자 추출부터 다시 하세요")
        self.refresh()
        self._restore_selection(("file", str(res.file_dir)))

    def exclude_pages(self):
        sel = self._selected()
        if not sel or sel[0] != "file":
            return
        f = sel[1]
        dlg = ExcludePagesDialog(Path(f["dir"]), f["excluded"], f["exclude_reason"], self)
        if dlg.exec() or dlg.moved:  # 다른 그룹으로 보낸 뒤 ‘취소’로 닫아도 목록은 바뀌었다
            self.refresh()

    def open_folder(self):
        sel = self._selected()
        if sel:
            open_path(Path(sel[1]["dir"]).resolve())
        elif self.project_dir:
            open_path(Path(self.project_dir).resolve())

    def open_game_folder(self):
        if self.project_dir:
            d = service.game_dir(self.project_dir)
            d.mkdir(parents=True, exist_ok=True)
            open_path(d.resolve())


class ReleaseNotesDialog(QDialog):
    """도움말 > 릴리스 노트: kind "features"는 버전마다 새 기능만(고객용), "full"은 바뀐 점·고친 점·개발 사항까지 (CHANGELOG.md)."""

    KIND_NAMES = {"features": "새 기능", "full": "전체"}

    def __init__(self, parent=None, kind: str = "full"):
        super().__init__(parent)
        self.kind = kind
        name = self.KIND_NAMES[kind]
        self.setWindowTitle(f"릴리스 노트 ({name}) — {APP_NAME} {service.VERSION}")
        fit_to_screen(self, 900, 760, maximize_below=0)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        text = service.release_notes(kind)  # 개발용 안내는 service가 빼고 준다
        if text:
            self.view.setMarkdown(text)
        else:
            self.view.setPlainText("릴리스 노트 파일을 찾지 못했습니다.")
        self.view.setStyleSheet("QTextBrowser { padding: 10px 14px; }")
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("닫기")
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(page_title(f"릴리스 노트 ({name}) · 지금 버전 {service.VERSION}", 14))
        if kind == "features":
            hint = QLabel("버전마다 새로 생긴 기능만 보여 줍니다. 바뀐 점·고친 점은 도움말 > 릴리스 노트 (전체)에서 봅니다.")
            hint.setStyleSheet("color: #6E6E73")
            hint.setWordWrap(True)
            lay.addWidget(hint)
        lay.addWidget(self.view, 1)
        lay.addWidget(bb)


class LicenseDialog(QDialog):
    """도움말 > 라이선스: 이 프로그램(Beerware)과 함께 든 구성 요소의 라이선스, 소스 코드 받는 곳."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"라이선스 — {APP_NAME} {service.VERSION}")
        fit_to_screen(self, 900, 760, maximize_below=0)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        text = service.license_text()
        if text:
            self.view.setMarkdown(text)
        else:
            self.view.setPlainText("라이선스 파일을 찾지 못했습니다. https://github.com/AmberKimP/CardTranslater 를 보세요.")
        self.view.setStyleSheet("QTextBrowser { padding: 10px 14px; }")
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("닫기")
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(page_title("라이선스", 14))
        lay.addWidget(self.view, 1)
        lay.addWidget(bb)


class MainWindow(QMainWindow):
    def __init__(self, root: Path | None = None):
        super().__init__()
        self.root = Path(root) if root else service.data_dir()
        self.setWindowTitle(f"{APP_NAME} {service.VERSION}")
        self.resize(1100, 720)
        self.stack = QStackedWidget()
        self.home = HomePage(self)
        self.project = ProjectPage(self)
        self.bg_label = QLabel()  # 상태 줄 오른쪽: 뒤에서 글자 지우기 진행
        self.bg_label.setStyleSheet("color: #6E6E73; padding-right: 8px")
        self.statusBar().addPermanentWidget(self.bg_label)
        self.project.bg.changed.connect(self.bg_label.setText)
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.project)
        self.setCentralWidget(self.stack)
        menu = self.menuBar().addMenu("파일")
        login = QAction("로그인 방식…", self)
        login.triggered.connect(self.change_login)
        menu.addAction(login)
        act = QAction("설정…", self)
        act.triggered.connect(self.open_settings)
        menu.addAction(act)
        quit_ = QAction("끝내기", self)
        quit_.triggered.connect(self.close)
        menu.addAction(quit_)
        help_ = self.menuBar().addMenu("도움말")
        act = QAction("로그 묶어서 저장… (문제 보고용)", self)
        act.triggered.connect(self.save_logs)
        help_.addAction(act)
        act = QAction("로그 폴더 열기", self)
        act.triggered.connect(self.open_log_folder)
        help_.addAction(act)
        help_.addSeparator()
        act = QAction("릴리스 노트 (새 기능)…", self)
        act.triggered.connect(lambda: self.show_release_notes("features"))
        help_.addAction(act)
        act = QAction("릴리스 노트 (전체: 개발 사항·고친 점 포함)…", self)
        act.triggered.connect(lambda: self.show_release_notes("full"))
        help_.addAction(act)
        act = QAction("라이선스…", self)
        act.triggered.connect(lambda: LicenseDialog(self).exec())
        help_.addAction(act)
        st = service.engine_status()
        self.statusBar().showMessage(st["message"])
        self.show_home()
        self._select_last()

    def _select_last(self):
        """홈에서 마지막에 연 프로젝트를 골라 둔다."""
        try:
            last = service.last_project()
            if last and self.root.resolve() in last.resolve().parents:
                self.home.select_dir(last)
        except Exception:  # noqa: BLE001
            pass

    def show_home(self):
        # 홈에서는 뒤에서 지우기를 멈춘다: 계속 돌면 게임·프로젝트 삭제가 지우는 중인 폴더를 옮기다 반쯤 남는다
        self.project.bg.stop()
        was_waiting = self.project.steps.resume_pdir is not None
        self.project.steps.cancel_resume(notify=False)
        self.project.project_dir = None
        if was_waiting:
            self.statusBar().showMessage("홈으로 나와 자동으로 이어 하기 예약을 취소했습니다. 프로젝트를 열고 ‘① 글자 추출’을 누르면 "
                                         "남은 카드부터 이어서 읽습니다", 15000)
        self.home.refresh()
        self.stack.setCurrentWidget(self.home)

    def open_project(self, project_dir: Path):
        try:
            self.project.load(project_dir)
        except service.NewerFormatError as e:
            self.project.project_dir = None  # 열지 못한 프로젝트를 화면이 붙잡고 있지 않게
            show_problem(self, "이 버전으로는 열 수 없는 프로젝트입니다", str(e),
                         "CardTranslater를 새 버전으로 설치한 뒤 다시 여세요.")
            return
        self.stack.setCurrentWidget(self.project)
        service.remember_project(project_dir)

    def change_login(self):
        from app.qt.login import ask_login

        if ask_login(self, first_run=False):
            self.statusBar().showMessage(service.engine_status()["message"])

    def save_logs(self):
        import time

        from PySide6.QtWidgets import QFileDialog, QMessageBox

        name = f"CardTranslater-로그-{time.strftime('%Y%m%d-%H%M')}.zip"
        default = str(Path.home() / "Desktop" / name)
        path, _ = QFileDialog.getSaveFileName(self, "로그 묶어서 저장", default, "ZIP 파일 (*.zip)")
        if not path:
            return
        try:
            out = service.export_logs(Path(path))
        except OSError as e:
            show_error(self, "로그를 저장하지 못했습니다", str(e), "다른 폴더를 골라 다시 저장하세요.")
            return
        QMessageBox.information(self, "로그 저장", f"최근 이틀의 로그를 저장했습니다:\n{out}\n\n이 파일을 보내 주세요. "
                                "(API 키는 가려져 있습니다. 카드 이미지·원문은 들어 있지 않습니다)")

    def open_log_folder(self):
        from app.qt.dialogs import open_log_folder

        open_log_folder(self)

    def show_release_notes(self, kind: str = "full"):
        ReleaseNotesDialog(self, kind).exec()

    def _busy_work(self) -> list[str]:
        """앱을 닫으면 끊기는, 지금 도는 뒤쪽 작업 설명 (없으면 빈 목록). 창 작업(추출·넣기 등)도 센다."""
        out = []
        if not self.project.bg.idle:
            out.append("뒤에서 글자 지우기")
        n = self.project.steps.reread_count()
        if n:
            out.append(f"원문 다시 읽기 {n}개 영역")
        from app.qt import bg_import

        if bg_import.running_count():
            out.append("뒤에서 파일 넣기")
        if not out and worker.running_count(quiet=False):
            out.append("진행 중인 작업")
        return out

    def _scheduled_work(self) -> str:
        """예약만 있는 작업 (닫으면 사라진다). 없으면 빈 글."""
        st = self.project.steps
        return f"자동 이어 하기 예약 {st.resume_when[11:16]}" if st.resume_pdir is not None else ""

    def show_resume_indicator(self, text: str, cancel_fn=None) -> None:
        """상태 줄 오른쪽에 늘 보이는 예약 표시 (빈 글이면 감춘다)."""
        box = getattr(self, "_resume_box", None)
        if box is None:
            box = QWidget()
            hl = QHBoxLayout(box)
            hl.setContentsMargins(6, 0, 6, 0)
            self._resume_label = QLabel()
            self._resume_label.setObjectName("resume_label")
            self._resume_btn = QPushButton("예약 취소")
            self._resume_btn.setObjectName("resume_cancel_btn")
            self._resume_btn.setFlat(True)
            self._resume_cancel_fn = None
            self._resume_btn.clicked.connect(lambda _c=False: self._resume_cancel_fn and self._resume_cancel_fn())
            hl.addWidget(self._resume_label)
            hl.addWidget(self._resume_btn)
            self.statusBar().addPermanentWidget(box)
            self._resume_box = box
        self._resume_cancel_fn = cancel_fn
        self._resume_label.setText(text)
        box.setVisible(bool(text))

    def closeEvent(self, ev):
        if getattr(self, "_stopping", False):  # 멈추고 닫는 중에 다시 닫기 신호가 와도 묻지 않는다
            ev.ignore()
            return
        busy, sched = self._busy_work(), self._scheduled_work()
        if getattr(self, "_close_confirmed", False):  # ‘기다리기’로 이미 닫기로 했다: 다시 묻지 않는다
            busy, sched = [], ""
        if busy or sched:
            lines = busy + ([sched] if sched else [])
            if busy:
                r = ask_choice(self, "작업이 아직 돌고 있습니다", " · ".join(lines) + "이(가) 있습니다.",
                               [("기다리기", "accept"), ("멈추고 닫기", "destructive"), ("취소", "reject")], default=0,
                               informative="기다리면 끝나는 대로 닫습니다 (그동안 다른 일은 할 수 없습니다). 멈추고 닫으면 "
                                           "하던 일을 바로 멈춥니다. 아직 못 읽은 칸은 목록에 ‘볼 것’으로 남고, "
                                           "지우던 파일은 다음에 다시 지웁니다.")
            else:
                r = ask_choice(self, "예약이 있습니다", " · ".join(lines) + " — 닫으면 예약이 사라집니다.",
                               [("닫기", "destructive"), ("취소", "reject")], default=1)
                r = 1 if r == 0 else 2
            if r == 0:
                self._wait_then_close()
                ev.ignore()
                return
            if r != 1:
                self.statusBar().clearMessage()
                ev.ignore()
                return
            if not busy:  # 예약만 있었다: 멈출 작업이 없으니 진행 창 없이 닫는다
                self.project.bg.shutdown()
                self.project.steps.cancel_resume(notify=False)
                super().closeEvent(ev)
                return
            self._stopping = True
            try:
                self._stop_and_shutdown()
            finally:
                self._stopping = False
        else:
            self.project.bg.shutdown()
        self.project.steps.cancel_resume(notify=False)
        super().closeEvent(ev)

    def _stop_and_shutdown(self) -> None:
        """멈추고 닫기: 취소 신호를 보내고 스레드가 끝나기를 기다린다. 그동안 멈춘 화면 대신 진행 창을 보인다."""
        from PySide6.QtWidgets import QProgressDialog

        self.project.steps.cancel_reread()
        box = QProgressDialog("하던 일을 멈추는 중… (몇 초)", None, 0, 0, self)
        box.setWindowTitle("닫는 중")
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.setMinimumDuration(0)
        box.show()
        QApplication.processEvents()
        self.project.bg.hold()  # 고리 안에서 멈춘 작업의 끝 신호가 다음 파일 지우기를 새로 시작하지 않게
        self.project.bg.stop()
        from app.qt import bg_import

        bg_import.cancel_all()  # 뒤에서 파일 넣기: 붙이기 전이면 아무것도 붙이지 않고 멈춘다 (첫 시트 카드만 남음)
        try:
            from PySide6.QtCore import QThreadPool

            pool = QThreadPool.globalInstance()
            import time
            end = time.monotonic() + 15
            while worker.running_count() and time.monotonic() < end:
                QApplication.processEvents()
                pool.waitForDone(50)
            self.project.bg.shutdown(wait_ms=2000)  # 위에서 이미 기다렸다: 남은 것은 exit_process가 기다린다
        finally:
            box.close()

    def _wait_then_close(self) -> None:
        """‘기다리기’: 창을 막는 진행 창을 띄워 두고(새 작업을 못 시작하게), 뒤쪽 작업이 모두 끝나면 닫는다.
        진행 창의 ‘취소’나 Esc는 기다림만 접는다 (창은 그대로)."""
        from PySide6.QtWidgets import QProgressDialog

        box = QProgressDialog("작업이 끝나면 닫습니다", "취소", 0, 0, self)
        box.setWindowTitle("닫기를 기다리는 중")
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.setMinimumDuration(0)
        box.setAutoClose(False)
        box.setAutoReset(False)
        timer = QTimer(self)
        timer.setInterval(500)
        self._close_wait = timer

        def end():
            timer.stop()
            timer.deleteLater()
            self._close_wait = None
            self.statusBar().clearMessage()

        def tick():
            if self._busy_work() or QApplication.activeModalWidget() not in (None, box):
                return  # 아직 도는 중이거나 다른 창이 열려 있다 (열린 창의 저장 안 한 고침을 지키려고 기다린다)
            end()
            box.canceled.disconnect(cancelled)  # close()도 canceled를 내보낸다
            box.close()
            self._close_confirmed = True
            self.close()

        def cancelled():
            end()
        box.canceled.connect(cancelled)
        timer.timeout.connect(tick)
        self.statusBar().showMessage("작업이 끝나면 저절로 닫습니다")
        timer.start()
        box.show()

    def open_settings(self):
        if SettingsDialog(self).exec():
            self.root = service.data_dir()
            self.show_home()


def main(argv: list[str] | None = None) -> int:
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    worker.collect_on_gui_thread(app)
    if sys.platform == "win32":  # 한글 화면 글꼴 (화면 없이 띄우는 점검 모드 포함)
        app.setFont(QFont("Malgun Gothic", 10))

    theme.apply(app)  # 앱 전체 모양 (둥근 칸·버튼 구분·여백)
    from app.qt import ui_codes

    ui_codes.install(app)  # 창 제목 앞 번호 [2B], Ctrl+D 버튼 코드 디버깅 모드
    ko = install_korean(app)  # 표준 버튼(취소·예·아니요)을 한국어로
    args = list(argv if argv is not None else sys.argv)
    if "--selftest" in args:  # exe 점검: 창을 띄우지 않고 결과를 JSON으로 쓴다
        import json

        out = Path(args[args.index("--selftest") + 1]) if len(args) > args.index("--selftest") + 1 else None
        res = service.self_check()
        res["ko_translation"] = ko
        from PySide6.QtWidgets import QDialogButtonBox

        probe = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)  # 취소 버튼 문구가 한국어인지
        res["ko_cancel_text"] = probe.button(QDialogButtonBox.StandardButton.Cancel).text()
        if not ko or res["ko_cancel_text"] != "취소":
            res["ok"] = False
        try:
            MainWindow()
            res["ui"] = True
        except Exception as e:  # noqa: BLE001
            res["ui"] = f"실패: {e}"
            res["ok"] = False
        text = json.dumps(res, ensure_ascii=False, indent=2, default=str)
        if out:
            out.write_text(text, encoding="utf-8")
        return 0 if res["ok"] else 1
    if "--smoke" in args:  # exe 점검: 프로젝트를 열고 몇 쪽 시험 실행, 화면 캡처 (프로젝트 결과는 바뀌지 않음)
        return _smoke(Path(args[args.index("--smoke") + 1]), Path(args[args.index("--smoke") + 2]),
                      args[args.index("--smoke") + 3] if len(args) > args.index("--smoke") + 3 else "1")
    _start_log()
    from app.qt import stall, ui_log

    stall.watch(app)  # 화면이 멈춘 시간을 이벤트 로그에
    ui_log.watch(app)  # 앱을 떠나 있던 시간과 화면 크기
    if "--no-login" not in args:  # 시작할 때 로그인 방식 고르기 (Claude 구독 / API 키)
        from app.qt.login import ask_login

        if not ask_login(None, first_run=True):
            return 0
    win = MainWindow()  # 시작 화면은 ‘내 프로젝트’ (마지막에 연 프로젝트를 골라 둔다)
    win.show()
    return app.exec()


def run_and_exit() -> None:
    """시작점(python -m app.qt·exe): main()을 돌리고 exit_process로 끝낸다. main()이 예외로 끝나도 기록을 남긴 뒤
    같은 길로 끝낸다 (예외가 그냥 올라가면 파이썬 마무리 정리가 돌아 Qt 객체를 지우다 죽던 문제가 다시 난다)."""
    try:
        code = main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException:  # noqa: BLE001 - 시작점: 기록하고 오류 코드로 끝낸다
        sys.excepthook(*sys.exc_info())  # 로그·crash.log (applog가 설치한 훅)
        code = 1
    exit_process(code)


def exit_process(code: int, wait_ms: int = -1) -> None:
    """main()이 끝난 뒤 프로세스를 끝낸다: 작업 스레드를 기다리고 로그를 비운 뒤, 파이썬의 마무리 정리 없이 바로 끝낸다.

    파이썬이 끝나면서 남은 Qt 객체(창·위젯·스레드 풀)를 아무 순서로 지우다 Qt 안에서 죽었다 (crash.log
    ‘Fatal Python error: Aborted’ + access violation, 파이썬 줄 없음; 테스트도 모두 통과한 뒤 같은 모양으로 절반쯤 죽음).
    할 일은 이미 끝났으므로 정리를 건너뛴다. 저장은 쓰는 그 자리에서 끝내고(원자적 쓰기), 지우던 파일은
    창을 닫을 때 멈추고 기다린다 (MainWindow.closeEvent)."""
    import logging
    import os

    from PySide6.QtCore import QThreadPool

    try:  # 남은 작업(뒤에서 다시 읽기 등)은 끝까지 기다린다: 예전에도 Qt가 끝낼 때 스레드 풀을 끝까지 기다렸다
        QThreadPool.globalInstance().waitForDone(wait_ms)
    except RuntimeError:  # 이미 지워진 Qt 객체
        pass
    try:  # 그래도 남은 작업 프로세스(동시 처리)는 멈춘다: 정리 없이 끝내면 join 없이 남아 다음 실행과 겹칠 수 있다
        import multiprocessing

        for child in multiprocessing.active_children():
            child.terminate()
    except Exception:  # noqa: BLE001 - 끝내는 중
        pass
    from app.service import eventlog

    eventlog.stop(int(code or 0))  # 정상 종료 기록 (작업 스레드가 모두 끝난 뒤)
    try:
        logging.shutdown()
    except Exception:  # noqa: BLE001 - 끝내는 중
        pass
    terminate_now(int(code or 0))


def terminate_now(code: int) -> None:
    """표준 출력을 비우고 프로세스를 바로 끝낸다. Windows는 TerminateProcess: os._exit(ExitProcess)도 DLL마다
    끝내기 정리(Qt의 전역 C++ 소멸자)를 돌려 그 안에서 죽었다 (화면 테스트를 다 통과한 뒤 3번 중 3번 access violation,
    faulthandler 위치가 os._exit 줄). 파일은 이미 다 썼고 닫혔다고 보고 부른다."""
    import os

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001 - 콘솔 없는 exe
            pass
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        k32.TerminateProcess(k32.GetCurrentProcess(), code & 0xFFFFFFFF)
    os._exit(code)


def _start_log() -> None:
    """동작 로그 시작 (도움말 > 로그 묶어서 저장). 로그를 못 열어도 프로그램은 계속 쓴다."""
    try:
        service.start_logging()
    except Exception:  # noqa: BLE001
        pass


def _smoke(project_dir: Path, out: Path, pages: str) -> int:
    import json

    from app.qt.region_editor import RegionEditor
    from app.qt.results import ResultViewer

    out.mkdir(parents=True, exist_ok=True)
    res: dict = {}
    win = MainWindow(root=project_dir.parent.parent)
    win.resize(1200, 600)
    win.show()
    win.home.grab().save(str(out / "1_home.png"))
    res["projects"] = win.home.tree.topLevelItemCount()
    win.open_project(project_dir)
    QApplication.processEvents()
    win.grab().save(str(out / "2_project.png"))
    ov = win.project.ov
    g = ov["groups"][-1]
    groups = [{"name": x["name"], "dir": x["dir"], "files": [f["dir"] for f in x["files"]]} for x in ov["groups"]]
    ed = RegionEditor(Path(g["dir"]), [Path(f["dir"]) for f in g["files"]], groups=groups)
    ed.resize(1400, 850)
    ed.show()
    QApplication.processEvents()
    ed.view.fit()
    QApplication.processEvents()
    ed.grab().save(str(out / "3_regions.png"))
    res["regions"] = len(ed.items())
    ed.dirty = False
    ed.close()
    fd = Path(g["files"][0]["dir"])
    r = service.test_run(fd, pages, out_root=out / "runs")
    res["test_run"] = {"state": r.state, "pages": r.pages, "summary": {k: len(v) for k, v in r.status_summary.items()},
                       "run_dir": str(r.run_dir), "reason": r.reason}
    if r.state == "done":
        v = ResultViewer([("시험", r.run_dir)])
        v.resize(1400, 850)
        v.show()
        QApplication.processEvents()
        v._show_page()
        QApplication.processEvents()
        v.grab().save(str(out / "4_result.png"))
    res["ok"] = r.state == "done" and res["regions"] > 0
    (out / "smoke.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if res["ok"] else 1

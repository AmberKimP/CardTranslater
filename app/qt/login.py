"""시작할 때 로그인 방식 고르기: Claude 구독(Claude Code)으로 로그인 / Claude API 키 사용 / Gemini API 키 사용."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton,
    QVBoxLayout,
)

from app import service
from app.qt import worker
from app.qt.dialogs import GEMINI_KEYS_TIP, PRIMARY_QSS, card, open_log_folder, page_title, show_error, show_failure, show_problem


# 시작 화면 그림 (exe에서는 assets/가 함께 묶인다: packaging/build.py)
LOGIN_IMAGE = Path(__file__).resolve().parent.parent.parent / "assets" / "login.jpg"


def login_banner(width: int) -> QLabel | None:
    """로그인 창 위의 그림. 화면이 낮으면 높이를 줄인다. 그림 파일이 없으면 None."""
    if not LOGIN_IMAGE.exists():
        return None
    pm = QPixmap(str(LOGIN_IMAGE))
    if pm.isNull():
        return None
    scr = QGuiApplication.primaryScreen()
    max_h = int(scr.availableGeometry().height() * 0.42) if scr else 420
    pm = pm.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
    if pm.height() > max_h:
        pm = pm.scaledToHeight(max_h, Qt.TransformationMode.SmoothTransformation)
    lab = QLabel()
    lab.setPixmap(pm)
    lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lab


class LoginDialog(QDialog):
    """고른 방식은 설정(엔진)에 저장한다. API 키는 확인한 뒤 이 컴퓨터에 암호화해 저장한다."""

    def __init__(self, parent=None, first_run: bool = True):
        super().__init__(parent)
        self.setWindowTitle(f"CardTranslater {service.VERSION} — 로그인")
        self.setMinimumWidth(620)
        self.group = QButtonGroup(self)
        self.r_claude = QRadioButton("Claude로 로그인 (Claude 구독 · Claude Code)")
        self.r_api = QRadioButton("Claude API 키 사용 (Anthropic · 사용한 만큼 요금)")
        self.r_gemini = QRadioButton("Gemini API 키 사용 (Google · 사용한 만큼 요금)")
        for r in (self.r_claude, self.r_api, self.r_gemini):
            f = r.font()
            f.setBold(True)
            r.setFont(f)
            self.group.addButton(r)

        # ---- Claude 구독
        self.claude_status = QLabel()
        self.claude_status.setWordWrap(True)
        self.b_check = QPushButton("로그인 확인")
        self.b_check.setToolTip("아주 짧은 요청을 한 번 보내 로그인 상태를 확인합니다 (사용량이 조금 듭니다)")
        self.b_check.clicked.connect(self.check_claude)
        self.b_login = QPushButton("로그인 창 열기")
        self.b_login.setToolTip("새 검은 창에서 Claude Code를 띄웁니다. 안내대로 로그인한 뒤 ‘로그인 확인’을 누르세요")
        self.b_login.clicked.connect(self.open_claude_login)
        self.b_install = QPushButton("Claude Code 설치")
        self.b_install.setToolTip("Anthropic 공식 Claude Code를 이 사용자 폴더에 설치합니다 (관리자 권한 필요 없음)")
        self.b_install.clicked.connect(self.install_claude)
        crow = QHBoxLayout()
        crow.addWidget(self.b_install)  # 설치 -> 로그인 창 열기 -> 로그인 확인 순서
        crow.addWidget(self.b_login)
        crow.addWidget(self.b_check)
        crow.addStretch(1)

        # ---- Claude API 키
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("sk-ant-… (붙여 넣기)")
        self.b_save = QPushButton("확인하고 저장")
        self.b_save.clicked.connect(self.save_key)
        self.b_clear = QPushButton("저장한 키 지우기")
        self.b_clear.clicked.connect(self.clear_key)
        self.api_status = QLabel()
        self.api_status.setWordWrap(True)
        krow = QHBoxLayout()
        krow.addWidget(self.key, 1)
        krow.addWidget(self.b_save)
        krow.addWidget(self.b_clear)

        note = QLabel("키는 이 컴퓨터의 이 사용자만 풀 수 있게 암호화해 저장합니다 (소스 코드·프로젝트 폴더에는 남지 않음).")
        note.setStyleSheet("color: #6E6E73")
        note.setWordWrap(True)

        # ---- Gemini API 키 (새 단추·칸은 맨 뒤에 센다: 기존 단추 번호를 밀지 않게)
        self.g_key = QLineEdit()
        self.g_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.g_key.setPlaceholderText("Google AI Studio에서 만든 API 키 (붙여 넣기, 여러 개는 쉼표로)")
        self.g_key.setToolTip(GEMINI_KEYS_TIP)
        self.b_g_save = QPushButton("확인하고 저장")
        self.b_g_save.clicked.connect(self.save_gemini_key)
        self.g_status = QLabel()
        self.g_status.setWordWrap(True)
        for w in (self.r_gemini, self.g_key, self.b_g_save):
            w.setProperty("ui_code_last", True)  # ui_codes.LAST
        grow = QHBoxLayout()
        grow.addWidget(self.g_key, 1)
        grow.addWidget(self.b_g_save)
        self.b_g_keys = QPushButton("키 관리…")
        self.b_g_keys.setProperty("ui_code_last", True)
        self.b_g_keys.clicked.connect(self._manage_gemini_keys)
        grow.addWidget(self.b_g_keys)
        g_note = QLabel("글자 추출·다시 읽기·아이콘 이름·글꼴 추천을 Gemini로 합니다. 보통 읽기는 설정의 Gemini 모델"
                        "(기본 gemini-3.5-flash-lite), 정밀 읽기는 Pro 미리 보기입니다. 결제를 연결하지 않은 무료 등급은 구글이 "
                        "보낸 카드로 제품을 개선하고 검토자가 읽을 수 있습니다. 지시문이 Claude에 맞춰져 있어 읽기 품질이 "
                        "다를 수 있습니다.")
        g_note.setStyleSheet("color: #6E6E73")
        g_note.setWordWrap(True)

        def box(*widgets_or_layouts):
            return card(*widgets_or_layouts, margins=(16, 12, 16, 12))

        self.start = QPushButton("시작" if first_run else "확인")
        self.start.setDefault(True)
        self.start.setStyleSheet(PRIMARY_QSS)
        self.start.clicked.connect(self.accept)
        quit_ = QPushButton("끝내기" if first_run else "취소")
        quit_.clicked.connect(self.reject)
        self.b_log = QPushButton("로그 폴더 열기")
        self.b_log.setFlat(True)
        self.b_log.setToolTip("문제가 생기면 이 폴더의 파일을 보내 주세요")
        self.b_log.clicked.connect(lambda: open_log_folder(self))
        brow = QHBoxLayout()
        brow.addWidget(self.b_log)
        brow.addStretch(1)
        brow.addWidget(self.start)
        brow.addWidget(quit_)

        title = page_title("어떤 방식으로 AI를 쓸까요?", 14)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        banner = login_banner(620) if first_run else None  # 프로그램을 시작할 때만
        if banner is not None:
            lay.addWidget(banner)
        self.banner = banner
        lay.addWidget(title)
        lay.addWidget(box(self.r_claude, self.claude_status, crow))
        lay.addWidget(box(self.r_api, krow, self.api_status, note))
        lay.addWidget(box(self.r_gemini, grow, self.g_status, g_note))
        lay.addLayout(brow)

        {"api": self.r_api, "gemini": self.r_gemini}.get(service.get_settings().engine, self.r_claude).setChecked(True)
        self.group.buttonToggled.connect(lambda *_a: self._sync())
        self._refresh_claude(service.claude_login_status(check=False))
        self._refresh_api()
        self._refresh_gemini()
        self._sync()

    def engine(self) -> str:
        if self.r_gemini.isChecked():
            return "gemini"
        return "api" if self.r_api.isChecked() else "claude-code"

    def _manage_gemini_keys(self):
        from app.qt.dialogs import GeminiKeysDialog

        GeminiKeysDialog(self).exec()
        self._refresh_gemini()
        self._sync()

    def _refresh_gemini(self):
        st = service.gemini_key_status()
        if st["present"]:
            self.g_status.setText(f"● 키 있음: {st['masked']} ({st['where']})")
            self.g_status.setStyleSheet("color: #2F6B1F")
        else:
            self.g_status.setText("○ 저장한 키가 없습니다")
            self.g_status.setStyleSheet("color: #6E6E73")
        self._gemini = st

    # ---- 표시
    def _refresh_claude(self, st: dict):
        mark = {True: "● ", False: "✕ ", None: "○ "}[st["logged_in"]]
        color = {True: "#2F6B1F", False: "#D70015", None: "#6E6E73"}[st["logged_in"]]
        self.claude_status.setText(mark + st["message"])
        self.claude_status.setStyleSheet(f"color: {color}")
        self.b_check.setEnabled(st["installed"])
        self.b_install.setVisible(not st["installed"])
        self.b_login.setEnabled(st["installed"])
        self._claude = st

    def _refresh_api(self):
        info = service.api_key_info()
        if info["has_key"]:
            self.api_status.setText(f"● 키 있음: {info['masked']} ({info['source']})")
            self.api_status.setStyleSheet("color: #2F6B1F")
        else:
            self.api_status.setText("○ 저장한 키가 없습니다")
            self.api_status.setStyleSheet("color: #6E6E73")
        self.b_clear.setEnabled(info["source"] == "저장한 키")
        self._api = info

    def _sync(self):
        api = self.r_api.isChecked()
        gem = self.r_gemini.isChecked()
        for w in (self.key, self.b_save, self.b_clear, self.api_status):
            w.setEnabled(api if w is not self.b_clear else api and self._api["source"] == "저장한 키")
        for w in (self.g_key, self.b_g_save, self.b_g_keys, self.g_status):
            w.setEnabled(gem)
        for w in (self.b_install, self.b_check, self.b_login, self.claude_status):
            needs_cc = w in (self.b_check, self.b_login)
            w.setEnabled(not api and not gem and (not needs_cc or self._claude["installed"]))

    # ---- 동작
    def check_claude(self):
        job = worker.Job(service.claude_login_status, check=True, with_progress=False)
        worker.run_with_dialog(self, "Claude 로그인 확인 중", job, self._refresh_claude,
                               lambda m: show_failure(self, "로그인을 확인하지 못했습니다", m), cancellable=False)

    def install_claude(self):
        msg = ("Claude Code를 설치할까요?\n\n"
               "• Anthropic 공식 사이트에서 Claude Code(약 350MB)를 받아 이 사용자 폴더에 설치합니다\n"
               "• 관리자 권한은 필요 없고, 인터넷 연결이 필요합니다. 보통 1~5분 걸립니다.\n"
               "• 공식 사이트에 연결되지 않으면 Node.js와 npm으로 대신 설치합니다 (더 오래 걸림).\n\n"
               "설치한 뒤 ‘로그인 창 열기’에서 Claude 구독 계정으로 로그인하세요.")
        if QMessageBox.question(self, "Claude Code 설치", msg) != QMessageBox.StandardButton.Yes:
            return
        job = worker.Job(service.install_claude_code)
        worker.run_with_dialog(self, "Claude Code 설치 중", job, self._installed,
                               lambda m: show_failure(self, "Claude Code를 설치하지 못했습니다", m))

    def _installed(self, _exe):
        self._refresh_claude(service.claude_login_status(check=False))
        self._sync()
        if self._claude["installed"]:
            QMessageBox.information(self, "Claude Code 설치", "설치했습니다. 이제 ‘로그인 창 열기’를 눌러 Claude 계정으로 로그인하세요.")

    def open_claude_login(self):
        try:
            service.launch_claude_login()
        except OSError as e:
            show_problem(self, "로그인 창을 열지 못했습니다", str(e),
                         "Claude Code가 설치되어 있는지 확인하세요. 아니면 ‘Claude API 키 사용’을 고르세요.")
            return
        self.claude_status.setText("○ 검은 창의 안내대로 로그인한 뒤(로그인 방법: Claude account with subscription) "
                                   "그 창을 닫고 ‘로그인 확인’을 누르세요")

    def save_key(self):
        key = self.key.text().strip()
        if not key:
            QMessageBox.information(self, "Claude API 키", "키를 붙여 넣으세요")
            return
        job = worker.Job(service.set_api_key, key, with_progress=False, secret_args=True)
        worker.run_with_dialog(self, "Claude API 키 확인 중", job, self._key_saved,
                               lambda m: show_failure(self, "Claude API 키를 확인하지 못했습니다", m), cancellable=False)

    def _key_saved(self, r):
        ok, msg = r
        if ok:
            QMessageBox.information(self, "Claude API 키", msg)
        else:
            show_problem(self, "Claude API 키를 저장하지 못했습니다", msg,
                         "키를 처음부터 끝까지 다시 복사해 붙여 넣고 ‘확인하고 저장’을 누르세요.")
        if ok:
            self.key.clear()
        self._refresh_api()
        self._sync()

    def clear_key(self):
        if QMessageBox.question(self, "Claude API 키", "이 컴퓨터에 저장한 Claude API 키를 지울까요?") == QMessageBox.StandardButton.Yes:
            service.clear_api_key()
            self._refresh_api()
            self._sync()

    def save_gemini_key(self):
        key = self.g_key.text().strip()
        if not key:
            QMessageBox.information(self, "Gemini API 키", "키를 붙여 넣으세요")
            return
        job = worker.Job(service.set_gemini_key, key, with_progress=False, secret_args=True)
        worker.run_with_dialog(self, "Gemini API 키 확인 중", job, self._gemini_saved,
                               lambda m: show_failure(self, "Gemini API 키를 확인하지 못했습니다", m), cancellable=False)

    def _gemini_saved(self, r):
        ok, msg = r
        if ok:
            QMessageBox.information(self, "Gemini API 키", msg)
            self.g_key.clear()
        else:
            show_problem(self, "Gemini API 키를 저장하지 못했습니다", msg,
                         "키를 처음부터 끝까지 다시 복사해 붙여 넣고 ‘확인하고 저장’을 누르세요.")
        self._refresh_gemini()
        self._sync()

    def accept(self):
        eng = self.engine()
        if eng == "gemini" and not self._gemini["present"]:
            show_error(self, "Gemini API 키가 없습니다", "‘Gemini API 키 사용’을 골랐지만 저장한 키가 없습니다.",
                       "키를 붙여 넣고 ‘확인하고 저장’을 누르세요. 아니면 다른 방식을 고르세요.")
            return
        if eng == "api" and not self._api["has_key"]:
            show_error(self, "Claude API 키가 없습니다", "‘Claude API 키 사용’을 골랐지만 저장한 키가 없습니다.",
                       "키를 붙여 넣고 ‘확인하고 저장’을 누르세요. 아니면 ‘Claude로 로그인’을 고르세요.")
            return
        if eng == "claude-code" and not self._claude["installed"]:
            if QMessageBox.question(self, "Claude Code 없음",
                                    "Claude Code가 설치되어 있지 않아 추출·번역을 할 수 없습니다. 그래도 시작할까요?\n"
                                    "(영역 지정·지우기·한글 넣기·결과 보기는 됩니다)") != QMessageBox.StandardButton.Yes:
                return
        service.set_engine(eng)
        super().accept()


def ask_login(parent=None, first_run: bool = True) -> bool:
    return LoginDialog(parent, first_run).exec() == QDialog.DialogCode.Accepted


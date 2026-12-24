"""새 프로젝트·파일 넣기·뺄 쪽·설정 대화상자."""

from __future__ import annotations

from pathlib import Path

import re
import sys

from PySide6.QtCore import QLibraryInfo, QSize, Qt, QTranslator
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout,
    QLabel, QScrollArea, QSpinBox, QStackedWidget, QWidget,
    QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton, QVBoxLayout,
)

from app import service

LANGS = [("ja", "일본어"), ("en", "영어")]


def install_korean(app=None) -> bool:
    """Qt 표준 버튼(취소·예·아니요 등)을 한국어로. 번역 파일을 찾아 불렀으면 True."""
    app = app or QApplication.instance()
    if app is None:
        return False
    tr = QTranslator(app)
    dirs = [QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)]
    try:
        import PySide6

        dirs.append(str(Path(PySide6.__file__).parent / "translations"))
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "_MEIPASS", None):
        dirs.append(str(Path(sys._MEIPASS) / "PySide6" / "translations"))
    for d in dirs:
        if tr.load("qtbase_ko", d):
            app.installTranslator(tr)
            app._ko_translator = tr  # 지워지지 않게 붙들어 둔다
            return True
    return False


# Gemini 키 칸의 풍선 도움말 (로그인 창·설정 창)
GEMINI_KEYS_TIP = ("키를 쉼표나 줄바꿈으로 여러 개 넣으면, 한 키가 한도·과부하로 막히거나 쓸 수 없게 되면 다음 키로 넘깁니다.\n"
                   "한도는 키가 아니라 구글 클라우드 프로젝트 단위라, 같은 프로젝트의 키는 함께 막혀 효과가 없습니다.\n"
                   "주의: 한도를 피하려고 무료 프로젝트를 여러 개 돌려 쓰면 구글 약관 위반으로 계정이 정지될 수 있습니다.")
# 화면 색 약속: 주 버튼 파랑, 끝난 단계 연두(#D9EAD3), 확인할 것 노랑(#FFE066)·주황(#F4B183)
PRIMARY_QSS = ("QPushButton { background: #0071E3; color: white; font-weight: bold; border: 1px solid #0071E3;"
               " border-radius: 8px; padding: 6px 18px; min-height: 22px; }"
               "QPushButton:hover { background: #0062C4; border-color: #0062C4; }"
               "QPushButton:pressed { background: #00529F; }"
               "QPushButton:disabled { background: #9CC3EF; border-color: #9CC3EF; color: #F5F9FF; }")
NEXT_QSS = PRIMARY_QSS.replace("padding: 6px 18px;", "padding: 10px 26px; font-size: 12pt; border-radius: 10px;")
EMPTY_QSS = ("color: #6E6E73; font-size: 11pt; background: white; border: 1px dashed #C7C7CC;"
             " border-radius: 10px;")
BANNER_QSS = "background: #FFF4C2; border: 1px solid #FFE066; border-radius: 8px;"
DONE_BG = "#D9EAD3"

# 안내 띠 종류: (배경, 테두리). 확인할 것 노랑·주황, 끝남 연두 (색 약속), 바탕은 조금 옅게
HINT_COLORS = {"info": ("#EEF4FB", "#C9D9EE"), "todo": ("#FFF4C2", "#FFE066"),
               "done": ("#E7F2E2", "#D9EAD3"), "warn": ("#FCE6D8", "#F4B183")}


def make_primary(btn: QPushButton) -> None:
    """주 버튼(파랑). 엔터로 눌리는 기본 버튼도 된다."""
    btn.setStyleSheet(PRIMARY_QSS)
    btn.setDefault(True)


def make_danger(btn: QPushButton) -> None:
    """되돌리기 어려운 일(삭제·초기화) 버튼: 빨간 글자 (테마의 danger 속성)."""
    btn.setProperty("danger", True)
    btn.style().unpolish(btn)
    btn.style().polish(btn)


def page_title(text: str, size: int = 15) -> QLabel:
    """창·화면 맨 위 큰 제목."""
    lb = QLabel(text)
    f = lb.font()
    f.setPointSize(size)
    f.setBold(True)
    lb.setFont(f)
    lb.setStyleSheet("color: #1D1D1F;")
    return lb


def subtitle(text: str) -> QLabel:
    """제목 바로 아래 한 줄 설명 (회색, 줄바꿈)."""
    lb = QLabel(text)
    lb.setWordWrap(True)
    lb.setStyleSheet("color: #6E6E73;")
    return lb


def section_title(text: str) -> QLabel:
    """창 안의 묶음 제목 (굵게, 조금 크게)."""
    lb = QLabel(text)
    f = lb.font()
    f.setPointSize(f.pointSize() + 1 if f.pointSize() > 0 else 11)
    f.setBold(True)
    lb.setFont(f)
    lb.setStyleSheet("color: #3A3A3C;")
    return lb


def card(*items, margins: tuple[int, int, int, int] = (14, 12, 14, 12), spacing: int = 8) -> QFrame:
    """흰 카드(둥근 테두리) 안에 위젯·배치를 위에서 아래로 담는다."""
    fr = QFrame()
    fr.setObjectName("card")
    fr.setStyleSheet("QFrame#card { background: white; border: 1px solid #E5E5EA; border-radius: 10px; }")
    lay = QVBoxLayout(fr)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    for it in items:
        if it is None:
            continue
        (lay.addLayout if not hasattr(it, "show") else lay.addWidget)(it)
    return fr


def file_label(key: str) -> str:
    """파일 이름 표시: ‘그룹/파일’에서 그룹과 파일 이름이 같으면 하나만, 다르면 ‘그룹 › 파일’."""
    if "/" not in (key or ""):
        return key
    g, f = key.split("/", 1)
    return f if g == f else f"{g} › {f}"


ERASE_LABELS = {
    "auto": "자동 (알아서 고름)",
    "solid": "한 가지 색으로 덮기",
    "pattern": "주변 무늬로 채우기",
    "rect_avg": "사각형으로 덮기",
    "inpaint": "뒤 그림 이어 채우기",
    "picture": "복잡한 그림 배경",
}


def erase_modes() -> list[tuple[str, str]]:
    """글자 지우기 방식 [(키, 쉬운 문구)]. 키는 service.ERASE_MODES 그대로, 문구만 일반 말로."""
    return [(k, ERASE_LABELS.get(k, t)) for k, t in service.ERASE_MODES]


def set_ok_text(bb: QDialogButtonBox, text: str, primary: bool = True) -> None:
    """확인 버튼을 ‘확인’ 대신 하는 일 이름(만들기·넣기·저장)으로. primary이면 파랗게."""
    b = bb.button(QDialogButtonBox.StandardButton.Ok)
    b.setText(text)
    if primary:
        make_primary(b)


def set_hint(label: QLabel, text: str, kind: str = "info") -> None:
    """안내 띠의 글과 종류(info·todo·done·warn)를 바꾼다."""
    bg, border = HINT_COLORS.get(kind, HINT_COLORS["info"])
    label.setText(text)
    label.setProperty("hint_kind", kind)
    label.setStyleSheet(f"background: {bg}; border: 1px solid {border}; border-radius: 8px; padding: 8px 12px;")


def hint_bar(text: str, kind: str = "info") -> QLabel:
    """창 맨 위 같은 곳에 두는 안내 띠 (줄바꿈 허용)."""
    lb = QLabel()
    lb.setWordWrap(True)
    lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    set_hint(lb, text, kind)
    return lb


def grey_note(text: str) -> QLabel:
    """회색 보조 설명."""
    lb = QLabel(text)
    lb.setWordWrap(True)
    lb.setStyleSheet("color: #6E6E73")
    return lb


def allow_maximize(w) -> None:
    """대화상자 제목줄에 최대화 버튼을 붙인다 (Windows 대화상자는 기본으로 없다). 창을 띄우기 전에 부른다.
    최소화 버튼은 붙이지 않는다: 모달 창을 최소화하면 막힌 부모 창만 남는다."""
    if not w.isWindow():
        return
    flags = w.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint
    if flags != w.windowFlags():
        visible = w.isVisible()
        w.setWindowFlags(flags)
        if visible:  # 이미 떠 있던 창은 flags를 바꾸면 숨겨진다
            w.show()


def fit_to_screen(w, width: int, height: int, margin: float = 0.92, maximize_below: int = 800) -> None:
    """원하는 크기로 열되 화면(작업 표시줄 제외)보다 크지 않게 줄인다. 화면 높이가 낮으면 최대화로 연다.
    창 제목줄에 최대화 버튼을 붙인다 (대화상자도 전체 화면으로 키울 수 있게)."""
    allow_maximize(w)
    scr = None
    try:
        scr = (w.parentWidget() or w).screen()
    except Exception:  # noqa: BLE001
        pass
    scr = scr or QGuiApplication.primaryScreen()
    if scr is None:
        w.resize(width, height)
        return
    g = scr.availableGeometry()
    w.resize(min(width, int(g.width() * margin)), min(height, int(g.height() * margin)))
    if maximize_below and g.height() < maximize_below:
        w.setWindowState(w.windowState() | Qt.WindowState.WindowMaximized)


# ---------------------------------------------------------------- 오류 창: 왜 → 무엇을 하면 되는지
UNKNOWN_TODO = "다시 해 보고, 계속되면 ‘자세히 보기’ 내용을 알려 주세요."

# (찾을 낱말들, 왜, 무엇을 하면 되는지). 위에서부터 먼저 맞는 것을 쓴다.
_CAUSES = [
    (("프로젝트 예산",),
     "이 프로젝트에 정해 둔 API 예산을 다 썼습니다.",
     "프로젝트 화면의 ‘예산…’에서 예산을 올리거나 없앤 뒤 다시 하세요. 이미 끝낸 부분은 다시 하지 않습니다."),
    (("PermissionError", "Permission denied", "Errno 13", "WinError 32", "WinError 5", "다른 프로세스",
      "being used by another process", "액세스가 거부"),
     "파일이 다른 프로그램(엑셀·PDF 보기 등)에서 열려 있어 쓸 수 없습니다.",
     "이 프로젝트의 엑셀·PDF 파일을 닫고 다시 하세요."),
    # 로컬 서버 (app.llm_local의 글): 아래 Gemini·Claude 항목보다 먼저 (‘초 안에 답하지’·NotAvailable이 겹친다)
    (("로컬 서버가 요청을 받지 않습니다", "로컬 서버에 연결할 수 없습니다"),
     "내 PC의 로컬 서버에 연결하지 못했습니다.",
     "서버(Ollama 등)가 켜져 있는지, 설정의 ‘번역 엔진’에서 주소와 모델 이름이 맞는지 확인하세요."),
    (("로컬 서버가",),
     "내 PC의 로컬 서버가 답하지 못했거나 너무 오래 걸렸습니다.",
     "잠시 뒤 다시 하고, 계속되면 더 작은 모델을 쓰거나 설정 파일의 local_timeout_s를 늘리세요."),
    # Gemini (app.llm_gemini의 글): 아래 Claude 항목보다 먼저. ‘한도’·‘API 키’ 낱말이 겹쳐 Claude 탓으로 보였다
    (("Gemini 하루 한도",),
     "Gemini 하루 한도를 다 썼습니다.",
     "태평양 시간 자정(한국 시간 오후 4~5시)에 다시 채워집니다. 그때 다시 누르면 이미 끝낸 곳 다음부터 이어서 합니다. "
     "Google AI Studio에서 결제를 연결하면 한도가 크게 오릅니다."),
    (("이 모델의 한도가 없습니다",),
     "이 Gemini 키(프로젝트)로는 이 모델을 쓸 수 없습니다 (무료 등급에서 못 쓰는 모델일 수 있음).",
     "설정 > AI 모델에서 다른 Gemini 모델을 고르거나, Google AI Studio에서 결제를 연결하세요."),
    (("Gemini 분당 한도",),
     "Gemini 분당 한도에 걸렸습니다.",
     "잠시 뒤 다시 누르면 이미 끝낸 곳 다음부터 이어서 합니다."),
    (("Gemini 선불 잔액",),
     "Gemini 선불 잔액이 없거나 지출 한도에 닿았습니다.",
     "Google AI Studio에서 결제를 확인한 뒤 다시 하세요. 이미 끝낸 부분은 다시 하지 않습니다."),
    (("Gemini API 키",),
     "Gemini API 키를 쓸 수 없습니다 (없거나, 틀렸거나, 권한이 없음).",
     "‘파일 > 로그인 방식’이나 설정의 ‘번역 엔진’에서 Gemini 키를 확인하세요."),
    (("Gemini 모델을 찾을 수 없",),
     "설정한 Gemini 모델을 찾을 수 없습니다.",
     "설정에서 ‘연결 시험’을 누른 뒤 목록에서 모델을 고르세요."),
    (("Gemini 서버가 바쁩니다",),
     "Gemini 서버가 바쁘거나 오류가 났습니다.",
     "잠시 뒤 다시 누르면 이미 끝낸 곳 다음부터 이어서 합니다."),
    (("초 안에 답하지 않았습니다", "초 안에 답을 받지 못했습니다", "초 안에 다시 읽지 못했습니다"),
     "Gemini가 너무 오래 답하지 않았습니다.",
     "잠시 뒤 다시 누르면 이미 끝낸 곳 다음부터 이어서 합니다."),
    (("Gemini를 쓸 수 없습니다",),
     "지금 지역이나 이 프로젝트의 결제 상태로는 Gemini를 쓸 수 없습니다.",
     "Google AI Studio에서 결제를 연결했는지, 지금 지역에서 쓸 수 있는지 확인하세요."),
    (("Gemini 오류", "Gemini가 요청을 거절", "Gemini가 일괄 요청을 거절"),
     "Gemini가 요청을 처리하지 못했습니다.",
     "다시 해 보고, 계속되면 설정 > AI 모델에서 다른 Gemini 모델을 골라 보세요."),
    (("쓸 수 없는 모델",),  # 아래 ‘API 키’보다 먼저: 키는 맞는데 모델이 안 되는 것이라 로그인을 다시 해도 같다
     "이 API 키로는 이 작업에 쓰는 Claude 모델을 쓸 수 없습니다.",
     "Anthropic 콘솔에서 그 모델을 쓸 수 있는지 확인하거나, 프로그램을 새 버전으로 바꾼 뒤 다시 하세요."),
    (("NotAvailable", "로그인되어 있지 않", "인증 오류", "claude 명령", "API 키", "api key", "authentication",
      "invalid x-api-key", "error code: 401"),
     "Claude에 연결하지 못했습니다 (로그인이 풀렸거나, Claude 프로그램이나 API 키를 찾지 못함).",
     "‘파일 > 로그인 방식’에서 로그인을 확인한 뒤 다시 하세요."),
    (("크레딧", "credit balance"),  # ‘한도’보다 먼저: 엔진의 글에 ‘사용 한도’도 들어 있지만 기다려도 풀리지 않는다
     "API 크레딧이 부족하거나 정해 둔 사용 한도를 다 썼습니다.",
     "Anthropic 콘솔에서 충전하거나 한도를 올린 뒤 다시 하세요. ‘파일 > 로그인 방식’에서 Claude 구독으로 바꿔도 됩니다. "
     "이미 끝낸 부분은 다시 하지 않습니다."),
    (("API 서버", "overloaded", "error code: 529"),
     "Claude 서버가 바쁘거나 오류가 났습니다.",
     "잠시 뒤 다시 누르면 이미 끝낸 곳 다음부터 이어서 합니다."),
    (("사용 한도", "한도", "속도 제한", "rate limit", "rate_limit", "usage limit", "error code: 429"),
     "Claude 사용 한도에 걸렸습니다.",
     "잠시 뒤 다시 누르면 이미 끝낸 곳 다음부터 이어서 합니다."),
    (("ConnectionError", "connection error", "timed out", "Timeout", "연결이 끊", "연결할 수 없",
      "네트워크 연결", "응답이 너무 오래"),
     "인터넷 연결이 끊겼거나 응답이 너무 늦습니다.",
     "연결을 확인하고 다시 하세요. 이미 끝낸 부분은 다시 하지 않습니다."),
    (("FileNotFoundError", "No such file", "찾을 수 없", "찾지 못했"),
     "필요한 파일을 찾지 못했습니다 (옮겼거나 지웠을 수 있음).",
     "프로젝트 화면에서 ‘새로 고침’을 누른 뒤 다시 하세요. 계속되면 ‘파일 넣기’로 파일을 다시 넣으세요."),
    (("영역 없음", "영역이 없", "영역을 지정"),
     "영역을 지정하지 않은 그룹이나 카드가 있습니다.",
     "‘영역 지정’에서 영역을 그린 뒤 다시 하세요."),
]


def explain_error(text: str) -> tuple[str, str] | None:
    """흔한 오류 원인을 쉬운 말로: (왜, 무엇을 하면 되는지). 모르는 오류면 None."""
    t = text or ""
    low = t.lower()
    for keys, why, todo in _CAUSES:
        if any(k.lower() in low for k in keys):
            return why, todo
    return None


_LIST_BREAKERS = (": ", "(", ")", "=", "←", "→", "—", "\n", "/", "\\")
_FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{2,5}\b")  # 파일 이름 (x.pdf 등): 이름에 쉼표가 있을 수 있다


def _split_keys(target: str) -> list[str]:
    """‘a, b, c’처럼 이름만 쉼표로 이은 것이 분명할 때만 낱개로 쪼갠다. 그 밖의 글이 섞였거나, 파일 이름·경로가
    있거나(‘Cards, Vol 2.pdf 3장’), 줄여서 ‘…’로 끝나는 목록이면 그대로 한 줄 (건수도 1)."""
    parts = [p.strip() for p in target.split(", ")]
    if (len(parts) < 2 or any(not p or len(p) > 40 for p in parts) or any(b in target for b in _LIST_BREAKERS)
            or target.endswith("…") or _FILE_EXT_RE.search(target)):
        return [target]
    return parts


def group_issue_lines(items: list[str]) -> str:
    """‘문제: 대상’ 목록을 문제별로 묶는다: 문제 줄(몇 건) 다음에 대상을 한 줄씩. 처음 나온 순서를 지킨다.
    대상이 하나뿐이어도 똑같이 보이고, ‘: ’가 없는 줄은 ‘기타’ 아래에 둔다."""
    groups: dict[str, list[str]] = {}
    plain: list[str] = []
    for it in items:
        it = (it or "").strip()
        if not it:
            continue
        head, sep, target = it.partition(": ")
        if not sep or not head.strip() or not target.strip():
            plain.append(it)
            continue
        groups.setdefault(head.strip(), []).extend(_split_keys(target.strip()))
    blocks = [f"{h} ({len(t)}건)\n" + "\n".join(f"  - {x}" for x in t) for h, t in groups.items()]
    if plain:
        blocks.append(f"기타 ({len(plain)}건)\n" + "\n".join(f"  - {x}" for x in plain))
    return "\n\n".join(blocks)


def show_error(parent, title: str, why: str | BaseException, todo: str = "", detail: str | None = None,
               warn: bool = True, log_text: str | None = None) -> QMessageBox:
    """오류·경고 창. 제목=무엇이 안 됐는지, 본문=왜, 아래=무엇을 하면 되는지, 원문 메시지는 ‘자세히 보기’에.
    why에 예외를 그대로 넘겨도 된다 (글로 바꾼다: QMessageBox.setText는 str만 받아 예외를 넘기면 오류 창 대신 TypeError가 났다).
    log_text: 본문·자세히에 카드 글이 들어 있을 때 로그에 대신 적을 글."""
    import logging

    why = str(why)
    if log_text is not None:
        logging.getLogger("cardtranslater.ui").warning("오류 창: %s | %s", title, log_text)
    else:
        from app.service import eventlog

        more = eventlog.hide_outside((detail or "").strip(), log_line=True)[:4000]  # 자르기 전에 가린다
        logging.getLogger("cardtranslater.ui").warning("오류 창: %s | %s | %s%s", title, why, todo,
                                                       f"\n  자세히: {more}" if more else "")
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Warning if warn else QMessageBox.Icon.Critical)
    box.setText(why)
    if todo:
        box.setInformativeText(todo)
    if detail and detail.strip() and detail.strip() != why.strip():
        box.setDetailedText(detail.strip()[:6000])
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()
    return box


def _first_line(text: str, limit: int = 200) -> str:
    line = next((x.strip() for x in (text or "").splitlines() if x.strip()), "")
    return line if len(line) <= limit else line[:limit] + "…"


def show_failure(parent, title: str, message: str) -> QMessageBox:
    """작업 중 예외가 난 경우 (worker 실패 콜백). 원인을 알아보면 쉬운 안내, 아니면 ‘자세히 보기’를 알려 달라고."""
    known = explain_error(message)
    if known:
        return show_error(parent, title, known[0], known[1], message)
    return show_error(parent, title, "예상하지 못한 문제가 생겼습니다.", UNKNOWN_TODO, message, warn=False)


def show_problem(parent, title: str, reason: str = "", todo: str = "", retry_after: str | None = None,
                 detail: str | None = None, items: list[str] | None = None) -> QMessageBox:
    """엔진이 ‘할 수 없음·멈춤·실패’ 상태와 이유를 돌려준 경우. reason은 엔진이 쓴 한국어 이유 (여러 줄이어도
    줄글 그대로). items = ‘문제: 대상’ 목록 (blocking·issues 등): 주면 ‘자세히 보기’에 문제별로 묶어 보이고,
    본문에는 reason(없으면 첫 항목)과 건수를 쓴다."""
    items = [x.strip() for x in items or [] if x and x.strip()]
    reason = (reason or "").strip()
    if items:
        shown = group_issue_lines(items) if len(items) > 1 else items[0]
        if reason:
            why = reason + f"\n({len(items)}건 — ‘자세히 보기’에 모두 있습니다)"
        else:
            why = _first_line(items[0]) + (f"\n(외 {len(items) - 1}건 — ‘자세히 보기’에 모두 있습니다)"
                                           if len(items) > 1 else "")
    else:
        shown = reason
        lines = [x for x in reason.splitlines() if x.strip()]
        why = (reason if len(lines) <= 4 and len(reason) <= 600
               else _first_line(reason) + "\n(나머지는 ‘자세히 보기’에 있습니다)")
    full = "\n\n".join(x for x in (shown, (detail or "").strip()) if x)
    known = explain_error("\n".join([reason, *items]))
    # 항목에는 용어집·엑셀의 원문과 번역이 들어 있다: 로그에는 건수만
    # 화면에 첫 줄만 잘라 보이는 이유는 자르지 않은 글로 적는다 (모델의 답이 끼어 있으면 로그 필터가 온전한 글만 알아본다)
    log_text = f"항목 {len(items)}건" if items else full if why != reason else None
    if retry_after:  # 사용 한도만이 아니다: 네트워크·서버 문제로 멈춰도 다시 할 시각이 있다
        return show_error(parent, title, known[0] if known else why or "AI에 요청을 보내지 못해 멈췄습니다.",
                          f"{retry_after} 이후 다시 누르면 멈춘 곳부터 이어서 합니다.", full, log_text=log_text)
    if known:
        return show_error(parent, title, known[0], todo or known[1], full, log_text=log_text)
    return show_error(parent, title, why or "작업을 마치지 못했습니다.", todo or UNKNOWN_TODO, full, log_text=log_text)


def ask_choice(parent, title: str, text: str, buttons: list[tuple[str, str]], default: int | None = None,
               informative: str = "") -> int | None:
    """동작 이름 버튼으로 묻는다. buttons: [(문구, 'accept'|'destructive'|'reject')]. 누른 버튼 번호, 닫으면 None."""
    roles = {"accept": QMessageBox.ButtonRole.AcceptRole, "destructive": QMessageBox.ButtonRole.DestructiveRole,
             "reject": QMessageBox.ButtonRole.RejectRole}
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(text)
    if informative:
        box.setInformativeText(informative)
    made = [box.addButton(t, roles[r]) for t, r in buttons]
    if default is not None:
        box.setDefaultButton(made[default])
    for b, (_t, r) in zip(made, buttons):
        if r == "reject":
            box.setEscapeButton(b)
    box.exec()
    clicked = box.clickedButton()
    return made.index(clicked) if clicked in made else None


class NewProjectDialog(QDialog):
    """새 게임 이름을 넣거나 기존 게임을 골라 프로젝트를 만든다 (PRD 0단계)."""

    def __init__(self, root: Path, parent=None, game: str | None = None):
        super().__init__(parent)
        self.root = Path(root)
        self.created = None
        self.setWindowTitle("새 프로젝트")
        self.setMinimumWidth(460)
        self.name = QLineEdit()
        self.game = QComboBox()
        self.game.setEditable(True)
        self.games = [g["name"] for g in service.list_games(self.root)]
        self.game.addItems(self.games)
        self.game.setCurrentText(game or "")
        self.game.lineEdit().setPlaceholderText("기존 게임을 고르거나 새 게임 이름을 입력")
        self.lang = QComboBox()
        for k, t in LANGS:
            self.lang.addItem(t, k)
        self.hint = QLabel()
        self.hint.setStyleSheet("color: #0071E3")
        self.game.currentTextChanged.connect(self._hint)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(14)
        form.addRow("게임", self.game)  # 프로젝트는 게임 안에 있다: 게임을 먼저
        form.addRow("", self.hint)
        self._hint_label = form.labelForField(self.hint)
        form.addRow("프로젝트 이름", self.name)
        form.addRow("원문 언어", self.lang)
        self.name.textEdited.connect(lambda _t: setattr(self, "_name_auto", False))
        self._name_auto = True
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        set_ok_text(bb, "만들기")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)
        lay.addWidget(page_title("새 프로젝트 만들기", 14))
        lay.addWidget(subtitle("게임 안에 프로젝트를 만듭니다. 같은 게임의 프로젝트는 용어집과 아이콘 사전을 함께 씁니다."))
        self.form = form
        lay.addWidget(card(form))
        lay.addWidget(bb)
        self._hint(self.game.currentText())

    def _hint(self, text: str):
        t = text.strip()
        if not t:
            self.hint.setText("")
        elif t in self.games:
            self.hint.setText("기존 게임: 확정된 용어집과 아이콘 사전을 그대로 씁니다")
        else:
            self.hint.setText("새 게임을 만듭니다")
        # 프로젝트 이름 기본값: 새 게임이면 게임 이름, 기존 게임에 더하는 프로젝트면 비움 (사람이 고친 이름은 둔다)
        if getattr(self, "_name_auto", True):
            self.name.setText("" if (not t or t in self.games) else t)
        self.hint.setVisible(bool(self.hint.text()))
        lab = getattr(self, "_hint_label", None)
        if lab is not None:
            lab.setVisible(bool(self.hint.text()))

    def accept(self):
        name, game = self.name.text().strip(), self.game.currentText().strip()
        if not name or not game:
            show_error(self, "프로젝트를 만들 수 없습니다", "프로젝트 이름이나 게임 이름이 비어 있습니다.",
                       "두 칸을 모두 채운 뒤 ‘만들기’를 누르세요.")
            return
        try:
            info, _new = service.new_project(name, game, self.lang.currentData(), root=self.root)
        except FileExistsError:
            show_error(self, "프로젝트를 만들 수 없습니다", f"‘{game}’ 게임에 같은 이름의 프로젝트(‘{name}’)가 이미 있습니다.",
                       "다른 이름을 넣으세요. (다른 게임에는 같은 이름을 써도 됩니다)")
            return
        except ValueError as e:
            show_problem(self, "프로젝트를 만들 수 없습니다", str(e), "이름에서 쓸 수 없는 글자를 빼고 다시 넣으세요.")
            return
        self.created = info.dir
        super().accept()


IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")


class AddFilesDialog(QDialog):
    """카드 파일(PDF 또는 이미지)을 기존 그룹에 넣거나 새 그룹을 만든다 (PRD 1단계).

    이미지(JPG·PNG 등)는 카드 한 장이 한 쪽인 PDF 하나로 묶어 넣는다. 이미지 한 장(또는 PDF 한 쪽)에 카드가
    가로 X × 세로 Y로 놓여 있으면 ‘여러 장 배열’을 고르고, 미리 보기로 자를 자리를 확인한다.
    카드가 불규칙하게 놓였으면 ‘수동으로 영역 지정’을 골라 카드 자리를 직접 그린다 (CardBoxesDialog).
    PDF를 배열·수동으로 자르면 쪽마다 그림으로 바꿔(임시 폴더) 이미지와 같은 방법으로 자르고, PDF 하나가 파일 하나가 된다."""

    def __init__(self, project_dir: Path, parent=None, files: list[str] | None = None):
        super().__init__(parent)
        self.project_dir = Path(project_dir)
        self.result_info = None
        self._pdf_pages: dict[str, list[str]] = {}  # PDF 경로 -> 쪽 그림 (배열·수동 자르기용, 임시 폴더)
        self._pdf_first: dict[str, str] = {}  # PDF 경로 -> 첫 쪽 그림만 (미리 보기·넣기는 첫 쪽만 먼저 그린다)
        self._pdf_dirs: dict[str, Path] = {}  # PDF 경로 -> 쪽 그림 폴더
        self._tmp = None
        self.finished.connect(lambda _r: self._cleanup())
        self.setWindowTitle("파일 넣기")
        allow_maximize(self)
        self.groups = service.list_groups(self.project_dir)
        self.files = QListWidget()
        self.files.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # 긴 경로는 가운데를 줄여 파일 이름이 보이게
        self.files.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        for f in files or []:
            self._add_path(f)
        self.files.setMinimumHeight(100)
        self.files.setSpacing(1)
        self.pick = QPushButton("파일 고르기… (PDF·JPG·PNG)")
        self.pick.clicked.connect(self._pick)
        remove = QPushButton("목록에서 빼기")
        remove.clicked.connect(self._remove)
        prow = QHBoxLayout()
        prow.addWidget(self.pick)
        prow.addWidget(remove)
        prow.addStretch(1)
        self.r_exist = QRadioButton("기존 그룹에 넣기")
        self.r_new = QRadioButton("새 그룹 만들기")
        bg = QButtonGroup(self)
        bg.addButton(self.r_exist)
        bg.addButton(self.r_new)
        self.group_combo = QComboBox()
        for g in self.groups:
            self.group_combo.addItem(f"{g['name']}  (파일 {len(g['files'])}개, 영역 {g['regions']}개)", g["name"])
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("예: 아이템 카드")
        self.copy_from = QComboBox()
        self.copy_from.addItem("(복사하지 않음: 영역을 새로 그림)", "")
        for g in self.groups:
            if g["regions"]:
                self.copy_from.addItem(f"{g['name']}의 영역 복사", str(Path(g["dir"]) / "regions.json"))
        if self.groups:
            self.r_exist.setChecked(True)
        else:
            self.r_new.setChecked(True)
            self.r_exist.setEnabled(False)
        self.r_exist.toggled.connect(self._sync)
        form = QFormLayout()
        form.addRow(self.r_exist, self.group_combo)
        form.addRow(self.r_new, self.new_name)
        form.addRow("새 그룹 영역", self.copy_from)

        # ---- 이미지일 때
        self.img_box = QGroupBox("② 한 장(이미지 한 장·PDF 한 쪽)에 카드가 몇 장인가요?")
        self.r_single = QRadioButton("한 장에 카드 한 장")
        self.r_grid = QRadioButton("한 장에 카드 여러 장 (배열)")
        self.r_manual = QRadioButton("수동으로 영역 지정")
        self.r_manual.setToolTip("카드가 줄 맞춰 놓이지 않았거나 배열 자르기가 맞지 않을 때, 이미지 위에 카드 자리를 직접 그립니다")
        self.manual_boxes: dict = {}  # {이미지 경로: [(x0, y0, x1, y1) 원본 px]}
        self.card_mm: tuple[float, float] | None = None  # 미리 보기에서 정한 카드 크기 (가로, 세로) mm (None = 자동)
        ib = QButtonGroup(self)
        ib.addButton(self.r_single)
        ib.addButton(self.r_grid)
        ib.addButton(self.r_manual)
        self.r_single.setChecked(True)
        self.cols, self.rows = QSpinBox(), QSpinBox()
        for sp, v in ((self.cols, 3), (self.rows, 3)):
            sp.setRange(1, 20)
            sp.setValue(v)
        grow = QHBoxLayout()
        grow.addWidget(QLabel("가로"))
        grow.addWidget(self.cols)
        grow.addWidget(QLabel("장 × 세로"))
        grow.addWidget(self.rows)
        grow.addWidget(QLabel("장"))
        grow.addStretch(1)
        self.img_name = QLineEdit()
        self.img_name.setPlaceholderText("비워 두면 첫 이미지 이름")
        self.b_preview = QPushButton("자를 자리 미리 보기")
        self.b_preview.clicked.connect(self.preview)
        self.b_draw = QPushButton("카드 자리 그리기…")
        self.b_draw.clicked.connect(self.draw_boxes)
        mrow = QHBoxLayout()
        mrow.addWidget(self.b_draw)
        mrow.addStretch(1)
        self.img_info = QLabel()
        self.img_info.setWordWrap(True)
        self.img_info.setStyleSheet("color: #666")
        il = QFormLayout(self.img_box)
        il.addRow(self.r_single)
        il.addRow(self.r_grid, grow)
        il.addRow(self.r_manual, mrow)
        il.addRow("파일 이름", self.img_name)
        il.addRow(self.b_preview)
        il.addRow(self.img_info)
        for w in (self.r_single, self.r_grid, self.r_manual):
            w.toggled.connect(lambda _c: self._sync())
        for sp in (self.cols, self.rows):
            sp.valueChanged.connect(lambda _v: self._layout_changed())
        # 넣을 파일이 바뀌면 미리 보기에서 정한 카드 크기는 버린다 (다른 시트에 그 크기를 쓰지 않게)
        self.files.model().rowsInserted.connect(lambda *_a: self._layout_changed())
        self.files.model().rowsRemoved.connect(lambda *_a: self._layout_changed())

        self.empty_hint = QLabel("‘파일 고르기…’를 눌러 카드 PDF나 그림(JPG·PNG)을 고르세요.\n여러 개를 한 번에 골라도 됩니다.")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setStyleSheet(EMPTY_QSS)
        self.files_stack = QStackedWidget()
        self.files_stack.addWidget(self.files)
        self.files_stack.addWidget(self.empty_hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        set_ok_text(bb, "넣기")
        self.ok_btn = bb.button(QDialogButtonBox.StandardButton.Ok)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)
        form.setVerticalSpacing(8)
        lay.addWidget(page_title("카드 파일 넣기", 14))
        lay.addWidget(card(section_title("① 넣을 파일"),
                           grey_note("카드 PDF나 그림(JPG·PNG)을 고르세요. 그림은 카드 한 장이 한 쪽인 PDF 하나로 묶어 넣습니다."),
                           prow, self.files_stack), 1)
        lay.addWidget(card(section_title("② 어느 그룹에 넣을까요?"),
                           grey_note("같은 형식의 카드끼리 한 그룹입니다. 그룹마다 영역을 한 번 지정합니다."), form))
        lay.addWidget(self.img_box)
        lay.addWidget(bb)
        self.resize(640, 620)
        self._sync()

    def all_files(self) -> list[str]:
        """고른 파일의 전체 경로 (목록에는 파일 이름만 보이고 경로는 줄에 담아 둔다)."""
        return [self._path_of(self.files.item(i)) for i in range(self.files.count())]

    @staticmethod
    def _path_of(it) -> str:
        return it.data(Qt.ItemDataRole.UserRole) or it.text()

    def _add_path(self, f: str) -> None:
        if f in self.all_files():
            return
        res = self._dpi_text(f)
        it = QListWidgetItem(f"{Path(f).name}" + (f"  ·  {res}" if res else ""))
        it.setData(Qt.ItemDataRole.UserRole, f)
        it.setToolTip(f + (f"\n해상도: {res}" if res else ""))
        self.files.addItem(it)

    @staticmethod
    def _dpi_text(f: str) -> str:
        """목록에 보일 해상도: ‘600dpi’, PDF는 ‘12쪽 · 스캔 600dpi’ 또는 ‘12쪽 · 스캔 아님’ (파일을 못 읽으면 빈 글).
        해상도 정보가 없거나 믿을 수 없는 그림은 ‘해상도 알 수 없음’."""
        try:
            dpi, n = service.file_dpi(f)
        except Exception:  # noqa: BLE001 - 해상도는 보이기만 한다 (깨진 파일은 넣을 때 알린다)
            return ""
        if Path(f).suffix.lower() == ".pdf":
            return f"{n}쪽 · " + (f"스캔 {round(dpi)}dpi" if dpi else "스캔 아님")
        return f"{round(dpi)}dpi" if dpi else "해상도 알 수 없음"

    @staticmethod
    def low_dpi_files(files: list[str], dpis: dict | None = None) -> list[tuple[str, float]]:
        """해상도가 UPSCALE_ASK_BELOW_DPI보다 낮은 스캔 파일 [(이름, dpi)] (스캔 그림이 아닌 PDF·못 읽는 파일·
        해상도를 모르는 그림은 뺀다). dpis: 카드 크기로 구한 해상도 {경로: dpi}."""
        out = []
        for f in files:
            try:
                dpi = (dpis or {}).get(str(Path(f))) or service.file_dpi(f)[0]
            except Exception:  # noqa: BLE001 - 깨진 파일은 넣을 때 알린다
                continue
            if dpi and dpi < service.UPSCALE_ASK_BELOW_DPI:
                out.append((Path(f).name, float(dpi)))
        return out

    def _ask_card_size(self, imgs: list[str], cols: int, rows: int, boxes: dict | None) -> dict | None:
        """해상도를 모르는 그림이 있으면 실제 카드 크기를 물어 해상도를 구한다 {경로: dpi}. 모르는 채로 넣으면 빈 dict,
        취소하면 None. 미리 보기에서 이미 크기를 정했으면 그것으로 구하고 묻지 않는다."""
        blank = []
        for f in imgs:
            if boxes is not None and not boxes.get(f):
                continue  # 카드 자리를 그리지 않아 넣지 않는 그림
            try:
                if service.file_dpi(f)[0] is None:
                    blank.append(f)
            except Exception:  # noqa: BLE001 - 깨진 파일은 넣을 때 알린다
                continue
        self._size_notes = []
        if not blank:
            return {}
        mm = self._card_mm_for(cols, rows)
        if mm:
            from app.qt import worker

            try:
                dpis, self._size_notes = worker.call_waiting(self, "카드 크기로 해상도 구하는 중",
                                                             service.card_size_dpis, blank, mm, cols, rows)
                return dpis
            except (ValueError, OSError):
                pass  # 다른 시트에서 정한 크기가 이 그림과 맞지 않는다: 묻는다
        from app.qt.card_size_dialog import CardSizeDialog

        dlg = CardSizeDialog(blank, cols, rows, boxes, self)
        if not dlg.exec():
            return None
        self.card_mm = None  # 맞지 않던 미리 보기 크기는 버린다: 이 창의 답이 대신한다
        self._size_notes = dlg.notes or ([] if dlg.dpis else [f"그림 {len(blank)}장은 해상도를 알 수 없음으로 넣었습니다"])
        return dlg.dpis

    def _ask_upscale(self, files: list[str], dpis: dict | None = None) -> None:
        """해상도가 낮은 파일이 있고 ‘한글 넣기 전 해상도 키우기’가 꺼져 있으면 켤지 묻는다 (설정에 저장)."""
        s = service.get_settings()
        if s.upscale_on:
            return
        low = self.low_dpi_files(files, dpis)
        if not low:
            return
        names = "\n".join(f"· {n} ({round(d)}dpi)" for n, d in low[:5])
        if len(low) > 5:
            names += f"\n· … 외 {len(low) - 5}개"
        pick = ask_choice(self, "해상도가 낮은 파일",
                          f"해상도가 {service.UPSCALE_ASK_BELOW_DPI}dpi보다 낮은 파일이 있습니다.\n{names}",
                          [("키우기 켜기", "accept"), ("그대로 두기", "reject")], default=0,
                          informative="한글을 넣기 전에 지운 카드 그림을 300dpi로 키우면 인쇄가 덜 거칠어집니다. "
                                      "원문 읽기·지우기는 원본 그대로 합니다. 설정에서 언제든 끄거나 방법을 바꿀 수 있습니다.")
        if pick == 0:
            method = s.upscale_method if s.upscale_method in service.upscale_methods() else "lanczos"
            service.save_upscale(True, method, s.upscale_descreen)

    def image_files(self) -> list[str]:
        return [f for f in self.all_files() if Path(f).suffix.lower() in IMAGE_EXTS]

    def pdf_files(self) -> list[str]:
        return [f for f in self.all_files() if Path(f).suffix.lower() == ".pdf"]

    def _cleanup(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None
            self._pdf_pages, self._pdf_first, self._pdf_dirs = {}, {}, {}

    def _pdf_dir(self, pdf: str) -> Path:
        if pdf not in self._pdf_dirs:
            import tempfile

            if self._tmp is None:
                self._tmp = tempfile.TemporaryDirectory(prefix="ct_pdf_sheets_")
            self._pdf_dirs[pdf] = Path(self._tmp.name) / str(len(self._pdf_dirs))
        return self._pdf_dirs[pdf]

    def pdf_first_page(self, pdf: str) -> str:
        """PDF 첫 쪽 그림만 (자를 자리 미리 보기·넣기의 첫 시트). 모든 쪽을 그리지 않는다 (큰 스캔 PDF는 오래 걸린다)."""
        if pdf in self._pdf_pages:
            return self._pdf_pages[pdf][0]
        if pdf not in self._pdf_first:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self._pdf_first[pdf] = str(service.pdf_sheet_images(pdf, self._pdf_dir(pdf), pages=[1])[0])
            finally:
                QApplication.restoreOverrideCursor()
        return self._pdf_first[pdf]

    def pdf_pages(self, pdf: str) -> list[str]:
        """PDF 쪽 그림 (처음 부를 때 만든다. 첫 쪽을 이미 그렸으면 나머지만). 수동으로 자를 때 쓴다."""
        if pdf not in self._pdf_pages:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                first = self._pdf_first.get(pdf)
                rest = None if first is None else list(range(2, self._page_count(pdf) + 1))
                out = [] if rest == [] else service.pdf_sheet_images(pdf, self._pdf_dir(pdf), pages=rest)
                self._pdf_pages[pdf] = ([first] if first else []) + [str(p) for p in out]
            finally:
                QApplication.restoreOverrideCursor()
        return self._pdf_pages[pdf]

    def sheet_files(self) -> list[str]:
        """배열·수동으로 자를 그림: 이미지 + PDF 쪽 그림 (목록 순서대로)."""
        out = []
        for f in self.all_files():
            if Path(f).suffix.lower() in IMAGE_EXTS:
                out.append(f)
            elif Path(f).suffix.lower() == ".pdf":
                out += self.pdf_pages(f)
        return out

    def _known_sheets(self) -> list[str]:
        """이미 만든 그림만 (화면을 갱신할 때 PDF를 새로 그리지 않게): 이미지 + 만들어 둔 PDF 쪽 그림."""
        return self.image_files() + [p for f in self.pdf_files() for p in self._pdf_pages.get(f, [])]

    def _page_count(self, pdf) -> int:
        """PDF 쪽 수 (파일마다 한 번만 연다: 칸 수를 바꿀 때마다 다시 열지 않게)."""
        cache = self.__dict__.setdefault("_page_counts", {})
        if pdf not in cache:
            cache[pdf] = service.pdf_page_count(pdf)
        return cache[pdf]

    def _sync(self):
        # 새 그룹 이름: 비어 있거나 앞서 자동으로 넣은 이름이면 첫 파일 이름으로 채운다 (사람이 고친 이름은 둔다)
        files = self.all_files()
        stem = Path(files[0]).stem if files else ""
        if self.new_name.text().strip() in ("", getattr(self, "_auto_name", "")):
            self.new_name.setText(stem)
        self._auto_name = stem
        ex = self.r_exist.isChecked()
        self.group_combo.setEnabled(ex)
        self.new_name.setEnabled(not ex)
        self.copy_from.setEnabled(not ex)
        imgs = self.image_files()
        pdfs = self.pdf_files()
        empty = not files
        self.files_stack.setCurrentWidget(self.empty_hint if empty else self.files)
        self.pick.setStyleSheet(PRIMARY_QSS if empty else "")
        self.ok_btn.setEnabled(not empty)
        self.img_box.setVisible(bool(imgs or pdfs))
        grid = self.r_grid.isChecked()
        manual = self.r_manual.isChecked()
        self.cols.setEnabled(grid)
        self.rows.setEnabled(grid)
        self.b_draw.setEnabled(manual)
        self.b_preview.setVisible(not manual)  # 수동이면 그린 자리가 곧 미리 보기
        self.b_preview.setEnabled(bool(imgs) or grid)  # PDF는 배열일 때만 자를 자리를 미리 본다
        self.img_name.setEnabled(bool(imgs))  # 이미지를 묶은 파일 이름 (PDF는 PDF 이름 그대로)
        cut = grid or manual
        n_pdf_pages = sum(self._page_count(f) for f in pdfs) if pdfs and cut else 0
        what = " + ".join(x for x in (f"이미지 {len(imgs)}장" if imgs else "",
                                      f"PDF {len(pdfs)}개({n_pdf_pages}쪽)" if pdfs and cut else "") if x)
        if (imgs or pdfs) and manual:
            boxes = self._manual_for(self._known_sheets())
            if any(boxes.values()):
                n = sum(len(v) for v in boxes.values())
                self.img_info.setText(f"{what} → 카드 {n}장 (그린 자리대로, 한 쪽에 한 장씩 PDF로)")
            else:
                self.img_info.setText("‘카드 자리 그리기…’를 눌러 이미지·PDF 쪽 위에 카드 자리를 그리세요.")
        elif (imgs or pdfs) and grid:
            per = self.cols.value() * self.rows.value()
            size = (f" · 카드 크기 {self.card_mm[0]:.1f}×{self.card_mm[1]:.1f}mm로 찾음" if self.card_mm
                    else " · 끝이 맞지 않으면 ‘자를 자리 미리 보기’에서 카드 크기를 정하세요")
            self.img_info.setText(f"{what} → 카드 약 {(len(imgs) + n_pdf_pages) * per}장 (한 쪽에 한 장씩 PDF로){size}")
        elif imgs:
            self.img_info.setText(f"이미지 {len(imgs)}장 → 카드 {len(imgs)}장 (한 쪽에 한 장씩 PDF로)"
                                  + (" · PDF는 그대로 넣습니다" if pdfs else ""))
        else:
            self.img_info.setText("PDF는 쪽마다 카드 한 장으로 그대로 넣습니다. 한 쪽에 카드가 여러 장이면 위에서 고르세요.")

    def _pick(self):
        exts = " ".join(f"*{e}" for e in IMAGE_EXTS)
        fs, _ = QFileDialog.getOpenFileNames(self, "카드 파일 고르기", "",
                                             f"카드 파일 (*.pdf {exts});;PDF (*.pdf);;이미지 ({exts})")
        for f in sorted(fs):
            self._add_path(f)

    def _remove(self):
        for it in self.files.selectedItems():
            self.files.takeItem(self.files.row(it))

    def _manual_for(self, imgs: list[str]) -> dict:
        """지금 목록의 이미지에 해당하는 그린 자리만 (목록에서 뺀 이미지 것은 버린다)."""
        return {p: b for p, b in self.manual_boxes.items() if p in imgs}  # [] = 그 이미지에서는 카드를 만들지 않음

    def draw_boxes(self) -> None:
        from app.qt.card_boxes import CardBoxesDialog

        try:
            imgs = self.sheet_files()
        except Exception as e:  # noqa: BLE001
            show_problem(self, "PDF 쪽을 그림으로 바꾸지 못했습니다", str(e), "PDF가 열리는지 확인하세요.")
            return
        if not imgs:
            return
        dlg = CardBoxesDialog(imgs, self._manual_for(imgs), self)
        if dlg.exec():
            self.manual_boxes = dlg.result()
        self._sync()

    def _layout_changed(self):
        self.card_mm = None  # 장수가 바뀌면 정한 카드 크기는 다시 정한다
        self._sync()

    def layout_choice(self) -> tuple[int, int]:
        return (self.cols.value(), self.rows.value()) if self.r_grid.isChecked() else (1, 1)

    def preview(self):
        sel = [self._path_of(it) for it in self.files.selectedItems()
               if Path(self._path_of(it)).suffix.lower() in IMAGE_EXTS + (".pdf",)]
        if sel and sel[0].lower().endswith(".pdf") and not self.r_grid.isChecked():
            sel = []
        cands = sel or self.image_files() + (self.pdf_files() if self.r_grid.isChecked() else [])
        if not cands:
            return
        path = cands[0]
        from_pdf = path.lower().endswith(".pdf")
        if from_pdf:  # PDF는 첫 쪽으로 미리 본다 (첫 쪽만 그린다)
            try:
                path = self.pdf_first_page(path)
            except Exception as e:  # noqa: BLE001
                show_problem(self, "PDF 쪽을 그림으로 바꾸지 못했습니다", str(e), "PDF가 열리는지 확인하세요.")
                return
        from app.qt.cut_preview import CutPreviewDialog

        cols, rows = self.layout_choice()
        if cols * rows <= 1:  # 한 장에 카드 한 장: 크기를 정할 것이 없다
            dlg = CutPreviewDialog(path, cols, rows, None, self, ok_text="닫기", from_pdf=from_pdf)
            dlg.size_row_visible(False)
            dlg.exec()
            return
        dlg = CutPreviewDialog(path, cols, rows, self.card_mm, self, ok_text="이대로 자르기", from_pdf=from_pdf)
        if dlg.exec():
            self.card_mm = dlg.chosen_mm()
            self._sync()

    def _card_mm_for(self, cols: int, rows: int) -> tuple[float, float] | None:
        """넣을 때 쓸 카드 크기: 배열로 자를 때 미리 보기에서 정한 것만."""
        return self.card_mm if self.r_grid.isChecked() and cols * rows > 1 else None

    def accept(self):
        files = self.all_files()
        if not files:
            show_error(self, "넣을 파일이 없습니다", "아직 고른 파일이 없습니다.",
                       "‘파일 고르기…’로 카드 PDF나 그림(JPG·PNG)을 고르세요.")
            return
        new = self.r_new.isChecked()
        group = self.new_name.text().strip() if new else self.group_combo.currentData()
        if not group:
            show_error(self, "새 그룹 이름이 비어 있습니다", "새 그룹을 만들려면 이름이 필요합니다.",
                       "‘새 그룹 만들기’ 옆 칸에 이름을 넣으세요 (예: 아이템 카드).")
            return
        regions_from = (self.copy_from.currentData() or None) if new else None
        pdfs = [f for f in files if Path(f).suffix.lower() == ".pdf"]
        imgs = self.image_files()
        others = [f for f in files if f not in pdfs and f not in imgs]
        added, skipped, warnings = [], [f"{Path(f).name}: PDF·이미지가 아님" for f in others], []
        has_regions = False
        boxes = None
        cut_pdfs = bool(pdfs) and (self.r_grid.isChecked() or self.r_manual.isChecked())  # PDF도 쪽을 잘라 넣는다
        if (imgs or cut_pdfs) and self.r_manual.isChecked():  # 아무것도 넣기 전에 확인
            boxes = self._manual_for(self._known_sheets())
            if not any(boxes.values()):
                show_error(self, "카드 자리를 그리지 않았습니다", "‘수동으로 영역 지정’은 카드 자리를 직접 그려야 합니다.",
                           "‘카드 자리 그리기…’를 눌러 이미지·PDF 쪽 위에 카드마다 사각형을 그리세요.")
                return
        cols, rows = self.layout_choice()
        dpis = self._ask_card_size(imgs, cols, rows, boxes)
        if dpis is None:
            return
        card_mm = self._card_mm_for(cols, rows)  # 물은 뒤에: 맞지 않는 크기는 위에서 버렸다
        warnings += self._size_notes
        self._ask_upscale(files, dpis)  # 해상도가 낮은 파일: 한글 넣기 전에 키울지 (넣기는 어느 쪽이든 그대로 한다)
        # 넣을 단위: PDF 하나 = 파일 하나, 이미지 모두 = 파일 하나. 첫 단위의 첫 시트만 여기서 넣고(영역 지정 창을 빨리
        # 열려고) 나머지 시트·파일은 뒤에서 (bg_import). 배열 PDF는 첫 쪽만 먼저 그림으로 바꾼다 (큰 스캔은 오래 걸린다)
        units = []  # [(종류 "pdf"|"img", PDF 경로|None, 시트 목록|None(아직 안 그린 PDF), 수동 상자|None)]
        try:
            if cut_pdfs:
                for pdf in pdfs:
                    if boxes is not None:  # 수동: 그리느라 모든 쪽을 이미 그렸다
                        pages = self.pdf_pages(pdf)
                        own = {p: boxes.get(p, []) for p in pages}  # 안 그린 쪽은 넣지 않음
                        if not any(own.values()):
                            skipped.append(f"{Path(pdf).name}: 카드 자리를 그리지 않아 넣지 않음")
                            continue
                        if not all(own.values()):
                            warnings.append(f"{Path(pdf).name}: 카드 자리를 그리지 않은 "
                                            f"{sum(1 for v in own.values() if not v)}쪽은 넣지 않았습니다")
                        units.append(("pdf", pdf, [p for p in pages if own[p]], own))
                    else:
                        self._page_count(pdf)  # 아무것도 넣기 전에 PDF가 열리는지 (깨진 PDF 때문에 반만 넣지 않게)
                        units.append(("pdf", pdf, None, None))
            if imgs:
                own = None if boxes is None else {p: boxes.get(p, []) for p in imgs}
                units.append(("img", None, [p for p in imgs if own is None or own.get(p) != []] or imgs, own))
            if units and units[0][2] is None:
                kind, pdf, _s, own = units[0]
                units[0] = (kind, pdf, [self.pdf_first_page(pdf)], own)  # 나머지 쪽은 뒤에서 그린다
        except Exception as e:  # noqa: BLE001 - pymupdf는 RuntimeError 계열을 낸다
            show_problem(self, "PDF 쪽을 그림으로 바꾸지 못했습니다", str(e), "PDF가 열리는지 확인하세요.")
            return
        first_fd, later = None, []
        try:
            for idx, (kind, pdf, sheets, own) in enumerate(units):
                # 첫 시트를 넣을 단위: 앞 단위가 아무것도 넣지 못했으면(이미 있는 이름 등) 다음 단위로
                label = Path(pdf).name if pdf else f"이미지 {len(imgs)}장"
                if sheets is None:
                    sheets = [self.pdf_first_page(pdf)]  # 나머지 쪽은 뒤에서 그린다
                rest_n = (self._page_count(pdf) if pdf and own is None else len(sheets)) - 1
                name = Path(pdf).stem if pdf else (self.img_name.text().strip() or None)
                ri = service.add_images(self.project_dir, sheets[:1], group, cols=cols, rows=rows, name=name,
                                        new_group=new, regions_from=regions_from, boxes=own, origin_pdf=pdf,
                                        card_mm=card_mm, dpis=dpis)
                new, regions_from = False, None
                skipped += ri.skipped
                warnings += ri.warnings
                has_regions = ri.has_regions
                if ri.file_dir:
                    added.append(ri.file_dir)
                    first_fd = ri.file_dir
                    warnings.insert(0, f"{label}: 첫 시트 카드 {ri.pages}장" +
                                    (f"을 넣었고 나머지 {rest_n}장은 뒤에서 넣는 중입니다" if rest_n > 0 else ""))
                    if rest_n > 0:
                        later.append(("append", ri.file_dir, pdf if own is None else None, sheets[1:], own, label))
                    later += [("add", None, p, s, o, Path(p).name if p else f"이미지 {len(imgs)}장")
                              for _k, p, s, o in units[idx + 1:]]
                    break
            if pdfs and not cut_pdfs:
                r = service.add_files(self.project_dir, pdfs, group, new_group=new, regions_from=regions_from)
                added += r["added"]
                skipped += r["skipped"]
                has_regions = r["has_regions"]
                new, regions_from = False, None  # 그룹은 이미 만들어졌다
        except (FileExistsError, KeyError, ValueError, OSError, RuntimeError) as e:  # pymupdf 오류는 RuntimeError 계열
            group_made = self.r_new.isChecked() and not new  # 새 그룹은 앞 파일에서 이미 만들어졌다 (다시 만들 수 없음)
            if not added and not group_made:
                show_problem(self, "파일을 넣지 못했습니다", str(e).strip("'"))
                return
            # 앞 파일이 들어갔거나 새 그룹이 만들어졌다: 창을 닫아 목록을 새로 고치고, 못 넣은 것을 알린다
            skipped.append(f"나머지 파일을 넣지 못했습니다: {str(e).strip(chr(39))}")
            if not first_fd:
                later = []
        run = self._start_rest(first_fd, later, group, cols, rows, card_mm, dpis) if first_fd and later else None
        self.result_info = {"group": group, "added": added, "skipped": skipped, "has_regions": has_regions,
                            "warnings": warnings, "background": run}
        super().accept()  # 경고(warnings)·못 넣은 것(skipped)은 부른 쪽(0B)이 알림 한 줄로 보인다

    def _start_rest(self, first_fd: Path, later: list, group: str, cols: int, rows: int, card_mm,
                    dpis: dict | None = None):
        """나머지 시트·파일을 뒤에서 넣는다 (쪽 그림 임시 폴더는 그 작업에 넘긴다). 끝나면 알림 한 줄을 돌려준다.
        단위마다 따로: 한 단위가 실패해도 다른 단위는 넣고, 무엇이 들어가고 무엇이 빠졌는지 알린다."""
        from app.qt import bg_import

        project_dir = self.project_dir
        dirs = {pdf: self._pdf_dir(pdf) for _k, _fd, pdf, _s, _o, _l in later if pdf}
        counts = {pdf: self._page_count(pdf) for pdf in dirs}
        img_name = self.img_name.text().strip() or None

        def rest(progress, cancel):
            ProgressEvent = service.ProgressEvent  # noqa: N806 (화면은 service만 부른다)
            notes, failed = [], []
            for kind, fd, pdf, sheets, own, label in later:
                cancel.check()
                try:
                    sheets = list(sheets or [])
                    want = (list(range(2 if kind == "append" else 1, counts[pdf] + 1))
                            if pdf and own is None else [])  # 배열 PDF: 아직 안 그린 쪽 (첫 파일은 2쪽부터)
                    steps = len(want) + len(sheets) + len(want) or 1  # 그리기 + 자르기 (진행 막대가 되돌아가지 않게)
                    for i, p in enumerate(want):
                        cancel.check()
                        progress(ProgressEvent("import", i, steps,
                                               f"{Path(pdf).name}: 쪽을 그림으로 바꾸는 중 ({i + 1}/{len(want)})"))
                        sheets += [str(x) for x in service.pdf_sheet_images(pdf, dirs[pdf], pages=[p])]

                    def cut_progress(ev, base=len(want)):
                        progress(ProgressEvent(ev.stage, base + ev.done, steps, ev.message))
                    if kind == "append":
                        r = service.append_images(fd, sheets, cols=cols, rows=rows, boxes=own, card_mm=card_mm, dpis=dpis,
                                                  progress=cut_progress, cancel=cancel)
                        notes.append(f"{label}: 나머지 카드 {r.pages}장을 넣었습니다")
                    else:
                        r = service.add_images(project_dir, sheets, group, cols=cols, rows=rows,
                                               name=Path(pdf).stem if pdf else img_name, boxes=own, origin_pdf=pdf,
                                               card_mm=card_mm, dpis=dpis)
                        notes.append(f"{label}: 카드 {r.pages}장을 넣었습니다" if r.file_dir
                                     else f"{label}: 넣지 못함")
                    notes += list(r.warnings) + list(r.skipped)
                except service.Cancelled:
                    raise
                except Exception as e:  # noqa: BLE001 - 다른 단위는 계속 넣는다
                    failed.append(f"{label}: " + ("나머지 카드를 넣지 못해 첫 시트의 카드만 들어 있습니다 (파일을 삭제하고 "
                                                  "다시 넣으세요)" if kind == "append" else "넣지 못했습니다")
                                  + f" — {e}")
            if failed:
                raise RuntimeError(" · ".join(failed + notes))
            return " · ".join(notes)

        tmp, self._tmp = self._tmp, None  # 창을 닫아도 쪽 그림을 지우지 않게 (작업이 끝나면 지운다)
        return bg_import.start(first_fd, rest, tmp)


class ExcludePagesDialog(QDialog):
    """파일에서 그룹 형식과 다른 쪽(예: 규칙 카드)을 뺀다."""

    def __init__(self, file_dir: Path, excluded: list[int], reason: str = "", parent=None):
        super().__init__(parent)
        self.file_dir = Path(file_dir)
        self.setWindowTitle(f"뺄 쪽 — {self.file_dir.name}")
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(150, 150))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setSpacing(6)
        self._pressed_state = None
        for p in range(1, service.page_count(self.file_dir) + 1):
            png, _ = service.page_image(self.file_dir, p, dpi=36)
            pm = QPixmap()
            pm.loadFromData(png, "PNG")
            it = QListWidgetItem(QIcon(pm), f"{p}쪽")
            it.setData(Qt.ItemDataRole.UserRole, p)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if p in excluded else Qt.CheckState.Unchecked)
            self.list.addItem(it)
        self.reason = QLineEdit(reason)
        self.reason.setPlaceholderText("뺀 이유 (예: 규칙 카드라 형식이 다름)")
        # 한 PDF에 형식이 다른 카드가 섞여 있으면: 체크한 쪽을 다른 그룹에서 처리
        self.moved = False
        self.target = QComboBox()
        pdir = self.file_dir.parents[3]
        here = self.file_dir.parent.parent.name
        for g in service.list_groups(pdir):
            if g["dir"].name != here:
                self.target.addItem(g["name"], g["name"])
        self.target.addItem("새 그룹 만들기…", None)
        send = QPushButton("체크한 쪽을 이 그룹으로 보내기")
        send.clicked.connect(self.send_to_group)
        mrow = QHBoxLayout()
        mrow.addWidget(self.target, 1)
        mrow.addWidget(send)
        move_box = QGroupBox("형식이 다른 카드라면")
        mv = QVBoxLayout(move_box)
        mv.addWidget(grey_note("다른 형식의 카드라면 다른 그룹으로 보내 그 그룹의 영역으로 처리합니다."))
        mv.addLayout(mrow)
        from app.qt.work_layout import FlashLabel  # work_layout이 dialogs를 쓰므로 여기서 늦게 가져온다

        self.count = QLabel()
        self.count.setStyleSheet("font-weight: bold")
        self.flash = FlashLabel()  # 보낸 결과 한 줄 (창을 닫지 않는다)
        self.flash.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.list.itemPressed.connect(lambda it: setattr(self, "_pressed_state", it.checkState()))
        self.list.itemClicked.connect(self._toggle_on_click)
        self.list.itemChanged.connect(lambda it: self._paint(it))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        set_ok_text(bb, "체크한 쪽 빼기")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(page_title("뺄 쪽 고르기", 14))
        lay.addWidget(hint_bar("그림이나 쪽 번호를 눌러 뺄 쪽을 체크하세요. 체크한 쪽은 추출·용어집·번역·지우기·한글 넣기에서 모두 빠집니다."))
        lay.addWidget(self.list, 1)
        lay.addWidget(self.count)
        lay.addWidget(self.reason)
        lay.addWidget(move_box)
        lay.addWidget(self.flash)
        lay.addWidget(bb)
        fit_to_screen(self, 900, 640, maximize_below=0)
        for i in range(self.list.count()):
            self._paint(self.list.item(i))
        self._update_count()

    def _toggle_on_click(self, it):
        # 체크 칸을 직접 눌렀으면 보기가 이미 바꿨다. 그림·글자를 눌렀을 때만 우리가 바꾼다.
        if self._pressed_state is not None and it.checkState() == self._pressed_state:
            it.setCheckState(Qt.CheckState.Unchecked if it.checkState() == Qt.CheckState.Checked
                             else Qt.CheckState.Checked)
        self._pressed_state = None

    def _paint(self, it):
        it.setBackground(QColor("#F4B183") if it.checkState() == Qt.CheckState.Checked else QBrush())
        self._update_count()

    def _update_count(self):
        c = self.checked()
        self.count.setText(f"체크한 쪽: {len(c)}쪽" + (f" ({', '.join(f'{p}쪽' for p in c)})" if c else ""))

    def checked(self) -> list[int]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def accept(self):
        service.set_pages(self.file_dir, self.checked(), self.reason.text().strip())  # 빈 이유는 기존 이유를 지우지 않는다
        super().accept()

    def _sendable(self) -> list[int]:
        """체크했고 아직 다른 그룹으로 보내지 않은 쪽 (보낸 쪽은 체크한 채 잠가 둔다)."""
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked
                and self.list.item(i).flags() & Qt.ItemFlag.ItemIsUserCheckable]

    def send_to_group(self):
        pages = self._sendable()
        if not pages:
            show_error(self, "보낼 쪽이 없습니다", "다른 그룹으로 보낼 쪽을 아직 고르지 않았습니다.",
                       "그림 옆 칸을 체크한 뒤 다시 누르세요.")
            return
        group, new = self.target.currentData(), False
        if group is None:
            group, ok = QInputDialog.getText(self, "새 그룹", "새 그룹 이름 (카드 형식, 예: 정예 카드)")
            group = (group or "").strip()
            if not ok or not group:
                return
            new = True
        try:
            service.move_pages_to_group(self.file_dir, pages, group, new_group=new)
        except (ValueError, FileExistsError) as e:
            show_problem(self, "쪽을 다른 그룹으로 보내지 못했습니다", str(e))
            return
        self.moved = True
        for i in range(self.list.count()):  # 보낸 쪽은 체크한 채 잠근다 (‘체크한 쪽 빼기’를 눌러도 계속 빠져 있다)
            it = self.list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) in pages:
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsUserCheckable & ~Qt.ItemFlag.ItemIsEnabled)
                it.setText(f"{it.data(Qt.ItemDataRole.UserRole)}쪽 → {group}")
        if new and self.target.findData(group) < 0:
            self.target.insertItem(max(self.target.count() - 1, 0), group, group)
        self.flash.flash(f"{len(pages)}쪽을 ‘{group}’ 그룹으로 보냈습니다. 이 그룹에서는 빠집니다."
                         + (" 새 그룹이므로 영역을 지정하세요." if new else ""), "ok")


def open_log_folder(parent=None) -> Path:
    """로그 폴더를 탐색기로 연다 (없으면 만든다). 연 폴더 경로."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    folder = service.log_folder()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        show_error(parent, "로그 폴더를 열지 못했습니다", str(e))
        return folder
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
    return folder


# ‘작업이 끝나면 다음 창 열기’: (설정 이름, 체크 글). 설정 이름은 service.AUTO_OPEN_KEYS와 같다
AUTO_OPEN_LABELS = (
    ("auto_open_regions", "파일을 넣으면 ‘영역 지정’ 창 열기 (영역이 없는 그룹일 때)"),
    ("auto_open_source_check", "‘① 글자 추출’이 끝나면 ‘② 원문 확인’ 열기"),
    ("auto_open_review", "‘④ 전체 번역’이 끝나면 ‘⑤ 번역 검수’ 열기"),
    ("auto_open_fonts", "‘⑤ 번역 검수’를 끝내면 글꼴 고르기(‘⑥ 한글 넣기’) 열기"),
    ("auto_open_results", "‘⑥ 한글 넣기’가 끝나면 ‘결과 보기’ 열기"),
)


class GeminiKeysDialog(QDialog):
    """Gemini 키 관리: 저장한 키 목록(가린 값), 키 하나 더하기(연결해 확인한 뒤), 고른 키 빼기, 모든 키 상태 확인
    (모델 목록 받기라 요금 없음). 키 값은 화면에 다시 보이지 않는다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gemini 키 관리")
        self.setMinimumWidth(560)
        self.list = QListWidget()
        self.where = grey_note("")
        self.new_key = QLineEdit()
        self.new_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_key.setPlaceholderText("더할 키 하나 (Google AI Studio에서 만든 API 키)")
        self.b_add = QPushButton("확인하고 더하기")
        self.b_add.clicked.connect(self._add)
        self.b_remove = QPushButton("고른 키 빼기")
        self.b_remove.clicked.connect(self._remove)
        self.b_check = QPushButton("상태 확인")
        self.b_check.setToolTip("키마다 연결해 쓸 수 있는지 봅니다 (요금 없음). 남은 한도는 구글이 알려 주지 않아, "
                                "앱을 켠 뒤 하루 한도에 닿은 모델만 보입니다.")
        self.b_check.clicked.connect(self._check)
        for b in (self.b_add, self.b_remove, self.b_check):
            b.setAutoDefault(False)
        add_row = QHBoxLayout()
        add_row.addWidget(self.new_key, 1)
        add_row.addWidget(self.b_add)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.b_remove)
        btn_row.addWidget(self.b_check)
        btn_row.addStretch(1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.where)
        lay.addWidget(self.list, 1)
        lay.addLayout(btn_row)
        lay.addLayout(add_row)
        lay.addWidget(grey_note(GEMINI_KEYS_TIP))
        lay.addWidget(close)
        self._status: list[dict] | None = None
        self._refresh()

    def _refresh(self):
        info = service.gemini_key_list()
        self.list.clear()
        for i, k in enumerate(info["keys"]):
            st = self._status[i] if self._status and i < len(self._status) else None
            mark = "" if st is None else ("  ✔ " if st["ok"] else "  ✘ ") + st["note"]
            self.list.addItem(f"{i + 1}. {k}{mark}")
        n = len(info["keys"])
        self.where.setText(f"{info['where']}: 키 {n}개 (위에서부터 차례로 씁니다)" if n else "등록된 Gemini 키가 없습니다")
        editable, removable = info["editable"], info["removable"]
        if not editable:
            self.where.setText(self.where.text() + f" — {info['where']}의 키가 먼저 쓰여 여기서 고칠 수 없습니다")
        elif not removable:
            self.where.setText(self.where.text() + " — 아래에서 키를 더하면 이 키 대신 더한 키만 씁니다")
        for w in (self.new_key, self.b_add):
            w.setEnabled(editable)
        self.b_remove.setEnabled(removable)
        self.b_check.setEnabled(n > 0)

    def _add(self):
        from app.qt import worker

        key = self.new_key.text().strip()
        if not key:
            show_problem(self, "키를 넣으세요", "더할 키를 붙여 넣으세요.")
            return
        job = worker.Job(service.add_gemini_key, key, with_progress=False, secret_args=True)
        worker.run_with_dialog(self, "Gemini 키 확인 중", job, self._added,
                               lambda msg: show_problem(self, "키를 더하지 못했습니다", msg), cancellable=False)

    def _added(self, result):
        ok, msg = result
        if not ok:
            show_problem(self, "키를 더하지 못했습니다", msg)
            return
        self.new_key.clear()
        self._status = None
        self._refresh()

    def _remove(self):
        row = self.list.currentRow()
        if row < 0:
            show_problem(self, "뺄 키를 고르세요", "목록에서 뺄 키를 누른 뒤 다시 하세요.")
            return
        if QMessageBox.question(self, "키 빼기", f"{row + 1}번째 키를 뺄까요?\n\n이 키로 보낸 일괄 작업이 있으면, 키를 다시 "
                                "넣기 전에는 결과를 받을 수 없습니다.") != QMessageBox.StandardButton.Yes:
            return
        try:
            service.remove_gemini_key(row)
        except (OSError, IndexError) as e:  # 저장 파일을 쓰지 못함 / 그 사이 목록이 바뀜
            show_problem(self, "키를 빼지 못했습니다", str(e))
        self._status = None
        self._refresh()

    def _check(self):
        from app.qt import worker

        job = worker.Job(service.check_gemini_keys, with_progress=False)
        worker.run_with_dialog(self, "Gemini 키 상태 확인 중", job, self._checked,
                               lambda msg: show_problem(self, "상태를 확인하지 못했습니다", msg), cancellable=False)

    def _checked(self, status: list):
        self._status = status
        self._refresh()


class SettingsDialog(QDialog):
    """데이터 폴더와 기본 엔진."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("설정")
        s = service.get_settings()
        self.dir = QLineEdit(str(service.data_dir()))
        browse = QPushButton("바꾸기…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.dir)
        row.addWidget(browse)
        self.engine = s.engine
        st = service.engine_status()["message"]
        info = QLabel(f"지금: {st}\n바꾸려면 메뉴의 ‘파일 > 로그인 방식…’을 누르세요.")
        info.setWordWrap(True)
        info.setStyleSheet("color: #3A3A3C")
        self.log_path = QLineEdit(str(service.log_folder()))  # 경로는 보이지 않게 두고 버튼 말풍선에 보인다
        self.log_path.setReadOnly(True)
        self.log_path.setVisible(False)
        self.b_log = QPushButton("폴더 열기")
        self.b_log.setToolTip(f"{service.log_folder()}\n문제가 생기면 이 폴더의 파일(또는 도움말 > 로그 묶어서 저장)을 보내 주세요")
        self.b_log.clicked.connect(lambda: open_log_folder(self))
        lrow = QHBoxLayout()
        lrow.addWidget(grey_note("문제가 생기면 ‘도움말 > 로그 묶어서 저장…’으로 만든 파일을 보내 주세요."), 1)
        lrow.addWidget(self.b_log)
        # 작업 끝 소리: 5초 넘게 걸린 작업(추출·지우기·한글 넣기 등)이 끝나면
        self.sound_on = QCheckBox(f"{int(service.DONE_SOUND_MIN_S)}초 넘게 걸린 작업이 끝나면 소리 내기")
        self.sound_on.setChecked(s.done_sound_on)
        self.sound_path = QLineEdit(s.done_sound)
        self.sound_path.setPlaceholderText("비우면 Windows 기본 알림 소리")
        self.b_sound = QPushButton("고르기…")
        self.b_sound.clicked.connect(self._pick_sound)
        self.b_listen = QPushButton("들어 보기")
        self.b_listen.clicked.connect(self._listen)
        srow = QHBoxLayout()
        srow.addWidget(self.sound_path)
        srow.addWidget(self.b_sound)
        srow.addWidget(self.b_listen)
        self.sound_on.toggled.connect(lambda on: [w.setEnabled(on) for w in (self.sound_path, self.b_sound, self.b_listen)])
        self.sound_on.toggled.emit(self.sound_on.isChecked())
        # 작업이 끝나면 다음 창 열기: 단계마다 따로 (기본 켬). 체크 단추는 늦게 센다(기존 단추 번호를 밀지 않게)
        self.auto_checks: dict[str, QCheckBox] = {}
        for key, text in AUTO_OPEN_LABELS:
            cb = QCheckBox(text)
            cb.setChecked(bool(getattr(s, key, True)))
            cb.setProperty("ui_code_late", True)  # ui_codes.LATE
            self.auto_checks[key] = cb
        # 한글 넣기 전 해상도 키우기 (app.upscale): 체크 단추는 늦게 센다(기존 단추 번호를 밀지 않게)
        self.up_on = QCheckBox("한글 넣기 전에 낮은 해상도 카드 그림을 300dpi로 키우기")
        self.up_on.setChecked(bool(s.upscale_on))
        self.up_method = QComboBox()
        model_ok = service.upscale_model_available()
        for key, label in service.upscale_methods().items():
            self.up_method.addItem(label if key != "waifu2x" or model_ok else f"{label} — 모델 파일 없음", key)
            if key == "waifu2x" and not model_ok:  # 모델이 없으면 고를 수 없게
                self.up_method.model().item(self.up_method.count() - 1).setEnabled(False)
        i = self.up_method.findData(s.upscale_method)
        self.up_method.setCurrentIndex(i if i >= 0 and (s.upscale_method != "waifu2x" or model_ok) else 0)
        self.up_descreen = QCheckBox("키우기 전에 인쇄 망점 줄이기")
        self.up_descreen.setChecked(bool(s.upscale_descreen))
        for cb in (self.up_on, self.up_descreen):
            cb.setProperty("ui_code_late", True)  # ui_codes.LATE
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("방법"))
        mrow.addWidget(self.up_method, 1)
        self.up_on.toggled.connect(lambda on: [w.setEnabled(on) for w in (self.up_method, self.up_descreen)])
        self.up_on.toggled.emit(self.up_on.isChecked())
        # A4에 모으기 (app.print_sheet)
        self.print_cross = QCheckBox("카드 모서리마다 십자선 넣기")
        self.print_cross.setChecked(bool(s.print_crosshair))
        self.print_cross.setProperty("ui_code_last", True)  # ui_codes.LAST
        # 번역 엔진 (③ 용어 후보·④ 번역): 새 단추·칸은 맨 뒤에 센다(기존 번호를 밀지 않게)
        self.tr_engine = QComboBox()
        self.tr_engine.addItem("추출과 같음 (로그인 방식)", "")
        self.tr_engine.addItem("로컬 (내 PC의 서버)", "local")
        self.tr_engine.addItem("Gemini (Google API 키, 사용한 만큼 요금)", "gemini")
        self.tr_engine.setCurrentIndex(max(0, self.tr_engine.findData(s.translate_engine or "")))
        self.local_url = QLineEdit(s.local_base_url)
        self.local_url.setPlaceholderText("http://localhost:11434/v1")
        self.local_model = QComboBox()
        self.local_model.setEditable(True)
        self.local_model.setEditText(s.local_model)
        self.local_model.lineEdit().setPlaceholderText("예: qwen3.5:9b (‘연결 시험’을 누르면 고를 수 있습니다)")
        self.b_local = QPushButton("연결 시험")
        self.b_local.setAutoDefault(False)
        self.b_local.clicked.connect(self._test_local)
        self.local_note = grey_note("")
        # Gemini: 키는 암호화해 저장하고 칸에는 다시 보이지 않는다 (저장한 키는 앞뒤 몇 글자만 안내)
        gk = service.gemini_key_status()
        self.gemini_key = QLineEdit()
        self.gemini_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_key.setPlaceholderText(f"저장됨 ({gk['where']}: {gk['masked']}) — 바꿀 때만 넣으세요" if gk["present"]
                                           else "Google AI Studio에서 만든 API 키 (여러 개는 쉼표로)")
        self.gemini_key.setToolTip(GEMINI_KEYS_TIP)
        self.gemini_model = QComboBox()
        self.gemini_model.setEditable(True)
        self.gemini_model.setEditText(s.gemini_model)
        self.gemini_model.lineEdit().setPlaceholderText("예: gemini-3.5-flash-lite (‘연결 시험’을 누르면 고를 수 있습니다)")
        self.b_gemini = QPushButton("연결 시험")
        self.b_gemini.setAutoDefault(False)
        self.b_gemini.clicked.connect(self._test_gemini)
        # 저렴 모델(보통 읽기·번역 등)·고급 모델(정밀 읽기·두 번째 확인·용어 후보): 목록에 없는 ID도 적을 수 있다
        self.gemini_strong = QComboBox()
        self.gemini_strong.setEditable(True)
        self.gemini_strong.setEditText(s.gemini_strong_model)
        self.gemini_strong.lineEdit().setPlaceholderText("예: gemini-3.1-pro-preview")
        # 연결 시험 전에도 펼쳐 고를 수 있게 아는 모델을 넣어 둔다 (목록이 비면 펼침 단추가 아무것도 열지 않았다)
        for box, now in ((self.gemini_model, s.gemini_model), (self.gemini_strong, s.gemini_strong_model)):
            box.addItems(service.gemini_model_choices())
            box.setEditText(now)
        self.claude_cheap, self.claude_strong = QComboBox(), QComboBox()
        for box, now in ((self.claude_cheap, s.claude_cheap_model), (self.claude_strong, s.claude_strong_model)):
            box.setEditable(True)
            box.addItems(service.claude_model_choices())
            box.setEditText(now)
        for w in (self.tr_engine, self.local_url, self.local_model, self.b_local, self.gemini_key, self.gemini_model,
                  self.b_gemini, self.claude_cheap, self.claude_strong, self.gemini_strong):
            w.setProperty("ui_code_last", True)  # ui_codes.LAST
        grow = QHBoxLayout()
        grow.addWidget(QLabel("Gemini 키"))
        grow.addWidget(self.gemini_key, 1)
        self.b_gemini_keys = QPushButton("키 관리…")
        self.b_gemini_keys.setAutoDefault(False)
        self.b_gemini_keys.setProperty("ui_code_last", True)
        self.b_gemini_keys.clicked.connect(self._manage_gemini_keys)
        grow.addWidget(self.b_gemini_keys)
        self.no_icon_names = QCheckBox("아이콘 이름 자동 생성하지 않음")
        self.no_icon_names.setChecked(not s.icon_ai_names)
        self.no_icon_names.setProperty("ui_code_last", True)  # ui_codes.LAST
        grow.addWidget(self.b_gemini)
        model_rows = []
        for label, box in (("Claude 저렴 모델", self.claude_cheap), ("Claude 고급 모델", self.claude_strong),
                           ("Gemini 저렴 모델", self.gemini_model), ("Gemini 고급 모델", self.gemini_strong)):
            r = QHBoxLayout()
            lab = QLabel(label)
            lab.setMinimumWidth(110)
            r.addWidget(lab)
            r.addWidget(box, 1)
            model_rows.append(r)
        erow, urow, morow = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        erow.addWidget(QLabel("번역 엔진"))
        erow.addWidget(self.tr_engine, 1)
        urow.addWidget(QLabel("서버 주소"))
        urow.addWidget(self.local_url, 1)
        urow.addWidget(self.b_local)
        morow.addWidget(QLabel("모델 이름"))
        morow.addWidget(self.local_model, 1)
        self.tr_engine.currentIndexChanged.connect(self._sync_local)
        self._sync_local()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        set_ok_text(bb, "저장")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)
        lay.addWidget(page_title("설정", 14))
        # 카드가 많아져도 낮은 화면(1366x768)에서 잘리지 않게 카드 묶음만 스크롤한다 (제목·저장 단추는 고정)
        body = QWidget()
        body.setObjectName("settings_body")
        body.setStyleSheet("QWidget#settings_body { background: transparent; }")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        bl.addWidget(card(section_title("저장 위치"), row,
                          grey_note("게임·프로젝트가 저장되는 폴더입니다. 바꾸면 새 폴더의 프로젝트 목록이 보입니다 "
                                    "(예전 폴더의 자료는 옮기지 않습니다).")))
        bl.addWidget(card(section_title("AI 연결 (로그인 방식)"), info))
        bl.addWidget(card(section_title("AI 모델"), *model_rows,
                          grey_note("저렴 모델은 보통 읽기·번역·아이콘 이름·글꼴 추천에, 고급 모델은 정밀 읽기·두 번째 "
                                    "확인·용어 후보에 씁니다. 기본값은 처음 고른 모델(Claude Sonnet·Opus, Gemini Flash Lite·"
                                    "Pro 미리 보기)입니다. Gemini 모델은 ‘연결 시험’을 누르면 목록에서 고를 수 있습니다. "
                                    "단가를 모르는 모델의 사용료는 Claude는 Opus, Gemini는 Pro 미리 보기 단가로 "
                                    "어림합니다.")))
        bl.addWidget(card(section_title("아이콘 이름"), self.no_icon_names,
                          grey_note("켜면 새 아이콘의 이름을 AI에게 묻지 않고 icon_1, icon_2처럼 구분용 번호로 붙입니다 "
                                    "(기본 끔). 모양이 같은 아이콘은 같은 이름을 쓰고, 아이콘 사전에 있는 아이콘은 사전 이름을 "
                                    "그대로 씁니다. 이미 붙은 이름은 바뀌지 않습니다. 번호로 붙인 아이콘은 "
                                    "번역할 때 뜻이 AI에게 전해지지 않습니다.")))
        bl.addWidget(card(section_title("번역 엔진"), erow, urow, morow, self.local_note, grow,
                          grey_note("로컬을 고르면 ③ 용어 후보와 ④ 번역을 Ollama·llama.cpp·LM Studio 같은 내 PC의 서버로 "
                                    "보냅니다. 글자 추출과 아이콘 이름은 그대로 로그인 방식으로 합니다. 서버 주소에 다른 "
                                    "컴퓨터를 적으면 카드의 글이 그 컴퓨터로 갑니다. 이미 번역한 칸은 다시 번역하지 않습니다."),
                          grey_note("Gemini를 고르면 ③ 용어 후보와 ④ 번역을 구글로 보냅니다. 로그인 방식이 Gemini면 글자 "
                                    "추출·아이콘 이름·글꼴 추천도 구글로 갑니다 (보통 읽기는 Gemini 저렴 모델, 정밀 읽기는 "
                                    "고급 모델). 결제를 연결하지 않은 무료 등급에서는 구글이 보낸 글로 제품을 개선하고 검토자가 "
                                    "읽을 수 있으니, 공개하면 안 되는 카드는 결제한 프로젝트의 키로 하세요. 한도는 키가 아니라 "
                                    "구글 프로젝트마다 셉니다: 분당 한도는 잠깐 쉬고 이어 하고, 하루 한도면 멈춘 뒤 다음 날"
                                    "(태평양 시간 자정 뒤) 이어 합니다.")))
        bl.addWidget(card(section_title("작업이 끝나면"), self.sound_on, srow))
        bl.addWidget(card(section_title("작업이 끝나면 다음 창 열기"), *self.auto_checks.values(),
                          grey_note("끄면 그 단계는 끝난 뒤 알림 한 줄만 남기고, 다음 창은 직접 엽니다. "
                                    "실패한 것이 있거나 다른 프로젝트로 옮겼을 때는 켜 두어도 열지 않습니다.")))
        bl.addWidget(card(section_title("한글 넣기 전 해상도 키우기"), self.up_on, mrow, self.up_descreen,
                          grey_note(f"지운 카드 그림이 300dpi보다 낮으면 한글을 넣기 직전에 키웁니다 (기본 끔). 원문 읽기·"
                                    f"아이콘 찾기·지우기는 원본 그대로 하고, 쪽 크기도 바뀌지 않습니다. Lanczos는 빠르고, "
                                    f"waifu2x는 카드 한 장에 5~20초 걸리지만 더 선명합니다. 바꾸면 ⑥에 ‘다시 넣기’로 보입니다. "
                                    f"파일을 넣을 때 {service.UPSCALE_ASK_BELOW_DPI}dpi보다 낮은 파일이 있으면 켤지 묻습니다.")))
        bl.addWidget(card(section_title("A4에 모으기"), self.print_cross,
                          grey_note("인쇄한 뒤 자를 자리를 카드 모서리에 작은 십자(+)로 표시합니다 (기본 끔). "
                                    "프로젝트 화면의 ‘A4에 모으기’를 다시 누르면 반영됩니다.")))
        bl.addWidget(card(section_title("문제가 생겼을 때"), lrow))
        bl.addWidget(self.log_path)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; } QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(body)
        scroll.setMinimumHeight(240)
        lay.addWidget(scroll, 1)
        lay.addWidget(bb)
        fit_to_screen(self, 660, 1000, maximize_below=0)

    def _sync_local(self, _i: int = 0):
        on = self.tr_engine.currentData() == "local"
        for w in (self.local_url, self.local_model, self.b_local):
            w.setEnabled(on)
        # 로그인 방식이 Gemini면 번역 엔진과 상관없이 키·모델을 쓴다 (카드 읽기의 보통 읽기 모델)
        gem = self.tr_engine.currentData() == "gemini" or self.engine == "gemini"
        for w in (self.gemini_key, self.b_gemini):  # 모델 칸(‘AI 모델’)은 미리 고를 수 있게 늘 켠다
            w.setEnabled(gem)

    def _manage_gemini_keys(self):
        GeminiKeysDialog(self).exec()
        gk = service.gemini_key_status()  # 더하거나 뺀 뒤 안내 글을 맞춘다
        self.gemini_key.setPlaceholderText(f"저장됨 ({gk['where']}: {gk['masked']}) — 바꿀 때만 넣으세요"
                                           if gk["present"] else "Google AI Studio에서 만든 API 키 (여러 개는 쉼표로)")

    def _test_gemini(self):
        """‘연결 시험’: 키로 쓸 수 있는 Gemini 모델 목록을 불러 고르게 한다 (모델을 돌리지 않아 요금이 없다)."""
        from app.qt import worker

        self.local_note.setText("")
        job = worker.Job(service.gemini_models, self.gemini_key.text(), with_progress=False, secret_args=True)
        worker.run_with_dialog(self, "Gemini에 연결하는 중", job, self._gemini_models, self._gemini_failed,
                               cancellable=False)

    def _gemini_models(self, names: list):
        missing = []
        for box in (self.gemini_model, self.gemini_strong):
            now = box.currentText().strip()
            box.clear()
            box.addItems(names)
            box.setEditText(now or (names[0] if names else ""))  # 고른 모델을 바꾸지 않는다 (없으면 알리기만)
            if now and now not in names:
                missing.append(now)
        self.local_note.setText(f"Gemini 연결됨 · 모델 {len(names)}개"
                                + "".join(f" · ‘{m}’는 목록에 없습니다" for m in missing))

    def _gemini_failed(self, msg: str):
        show_problem(self, "Gemini에 연결하지 못했습니다", str(msg), "API 키와 인터넷 연결을 확인하세요.")

    def _test_local(self):
        """‘연결 시험’: 서버의 모델 목록을 불러 모델 이름 칸에서 고르게 한다 (모델을 돌리지는 않는다)."""
        from app.qt import worker

        self.local_note.setText("")
        job = worker.Job(service.local_models, self.local_url.text(), with_progress=False)
        worker.run_with_dialog(self, "로컬 서버에 연결하는 중", job, self._local_models, self._local_failed,
                               cancellable=False)

    def _local_models(self, names: list):
        now = self.local_model.currentText().strip()
        self.local_model.clear()
        self.local_model.addItems(names)
        self.local_model.setEditText(now or (names[0] if names else ""))
        self.local_note.setText(f"연결됨 · 모델 {len(names)}개: {', '.join(names)}" if names else
                                "연결됨 · 서버에 모델이 없습니다 (먼저 모델을 받으세요)")

    def _local_failed(self, msg: str):
        show_problem(self, "로컬 서버에 연결하지 못했습니다", str(msg), "서버가 켜져 있는지, 주소가 맞는지 확인하세요.")

    def _pick_sound(self):
        f, _ = QFileDialog.getOpenFileName(self, "소리 파일", self.sound_path.text() or "C:/Windows/Media",
                                           "소리 (*.mp3 *.wav)")
        if f:
            self.sound_path.setText(f)

    def _listen(self):
        from app.qt import sound

        path = self.sound_path.text().strip()
        if path and not Path(path).exists():
            show_problem(self, "소리 파일이 없습니다", path, "다른 파일을 고르세요.")
            return
        sound.play(path or service.default_done_sound())

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "데이터 폴더", self.dir.text())
        if d:
            self.dir.setText(d)

    def accept(self):
        d = Path(self.dir.text().strip())
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            show_problem(self, "데이터 폴더를 쓸 수 없습니다", str(e), "다른 폴더를 고르거나, 쓸 수 있는 폴더인지 확인하세요.")
            return
        if self.gemini_key.text().strip():
            try:
                service.save_gemini_key(self.gemini_key.text())
            except (OSError, ValueError) as e:
                show_problem(self, "Gemini API 키를 저장하지 못했습니다", str(e), "다시 넣어 보세요.")
                return
        if self.tr_engine.currentData() == "gemini" and not service.gemini_key_status()["present"]:
            show_problem(self, "Gemini API 키가 없습니다", "Gemini로 번역하려면 API 키가 필요합니다.",
                         "Google AI Studio에서 키를 만들어 ‘Gemini 키’ 칸에 넣으세요.")
            return
        try:
            service.save_translate_engine(self.tr_engine.currentData(), self.local_url.text(),
                                          self.local_model.currentText(), self.gemini_model.currentText())
        except ValueError as e:
            show_problem(self, "로컬 서버 주소가 맞지 않습니다", str(e), "예: http://localhost:11434/v1")
            return
        service.save_ai_models(self.claude_cheap.currentText(), self.claude_strong.currentText(),
                               self.gemini_model.currentText(), self.gemini_strong.currentText())
        service.save_settings(d, self.engine)
        service.save_done_sound(self.sound_on.isChecked(), self.sound_path.text().strip())
        service.save_auto_open({k: cb.isChecked() for k, cb in self.auto_checks.items()})
        service.save_upscale(self.up_on.isChecked(), self.up_method.currentData() or "lanczos",
                             self.up_descreen.isChecked())
        service.save_print_crosshair(self.print_cross.isChecked())
        service.save_icon_ai_names(not self.no_icon_names.isChecked())
        super().accept()

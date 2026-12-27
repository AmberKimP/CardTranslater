"""2차 화면 공용: 상태·라벨 문구, 원문 글꼴, 아이콘 토큰·차이 표시, 그림 칸, 묻기·실패 창."""

from __future__ import annotations

import html as _html
import re
from difflib import SequenceMatcher

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QFontDatabase, QPixmap
from PySide6.QtWidgets import QLabel, QMessageBox, QSizePolicy
from app.qt.dialogs import ask_choice, group_issue_lines, show_failure


def ask_save_discard(parent, title: str, text: str) -> str:
    """저장 안 한 고침을 묻는다: 'save' | 'discard' | 'cancel'. 기본(Enter)은 저장, Esc·닫기는 취소."""
    r = ask_choice(parent, title, text, [("저장", "accept"), ("버리기", "destructive"), ("취소", "reject")], default=0)
    return {0: "save", 1: "discard"}.get(r, "cancel")


MODE_LABELS = [("double-check", "꼼꼼히 (추천) — 보통 읽기 뒤, 애매한 칸만 정밀 읽기로 한 번 더"),
               ("opus", "처음부터 정밀 읽기 (느리고 사용량이 많음)")]
# 화면에 모델 이름 대신 쓰는 말 (service가 주는 Sonnet·Opus, 엔진 메모의 모델 ID)
READER_NAMES = {"sonnet": "보통 읽기", "opus": "정밀 읽기", "haiku": "빠른 읽기"}
# service의 칸 상태 이름을 화면용으로 (색·걸러 보기는 원래 이름으로 한다)
LABEL_TEXT = {"결론 못 냄": "다시 봐야 함"}
JA_FONTS = ["Yu Gothic UI", "Meiryo"]  # 원문(일본어) 칸 글꼴: 차례로, 없으면 기본 글꼴
ENGINE_LABELS = [("claude-code", "Claude 구독 (Claude Code)"), ("api", "API 키 (사용한 만큼 요금)"),
                 ("gemini", "Gemini API 키 (사용한 만큼 요금)")]  # 로그인 창과 같은 말
ICON_REVIEW_LABEL = "아이콘 고침 · 확인 필요"  # app.extract.ICON_REVIEW_LABEL과 같은 상태 (② 원문 확인 뒤 다시 읽어 결론 못 냄)
# 아이콘을 고친 뒤 두 번 읽어 같음 (app.extract.ICON_SETTLED_LABEL): 알림만 — 보라 아님, 확인할 칸 아님
ICON_SETTLED_LABEL = "아이콘 고침"
LABEL_COLORS = {"결론 못 냄": "#F4B183", "두 번 확인": "#D9EAD3", "읽지 않음": "#EEEEEE", "사람이 고침": "#CFE2F3",
                ICON_REVIEW_LABEL: "#D9C3F0", ICON_SETTLED_LABEL: "#E2EFDA"}


STATE_LABEL = {"done": "끝남", "skipped": "건너뜀", "blocked": "할 수 없음", "failed": "실패",
               "paused": "멈춤", "needs_confirmation": "확인 필요", "cancelled": "취소함",
               "icons_review": "아이콘 이름 정하기 필요", "waiting_batch": "처리 기다리는 중"}


def state_label(s: str) -> str:
    """엔진의 상태 낱말(done·blocked…)을 화면용 한국어로."""
    return STATE_LABEL.get(s, s)


def confirm_precise(parent) -> bool:
    """정밀 번역은 느리고 사용량이 많다: 시작 전에 한 번 확인한다 (보통 번역에는 묻지 않는다)."""
    r = ask_choice(parent, "정밀 번역", "정밀 번역으로 시작할까요?",
                   [("정밀 번역으로 시작", "accept"), ("취소", "reject")], default=1,
                   informative="느리고 사용량이 많습니다. 보통 번역으로 충분한 경우가 많습니다.")
    return r == 0


def notify_page(w, text: str, button: str | None = None, fn=None) -> bool:
    """창 w가 속한 프로젝트 화면의 알림 한 줄(0B)을 바꾼다. 프로젝트 화면 밖에서 열었으면(시험) 아무것도 안 하고 False."""
    p = w.parentWidget() if w is not None else None
    while p is not None:
        if hasattr(p, "notify") and hasattr(p, "notice_label"):
            try:
                p.notify(text, button, fn)
            except RuntimeError:  # 이미 지워진 화면
                return False
            return True
        p = p.parentWidget()
    return False


def label_text(label: str) -> str:
    """칸 상태 이름을 화면용으로. 모르는 이름은 모델 이름(Sonnet 등)만 쉬운 말로 바꾼다."""
    return LABEL_TEXT.get(label) or plain_note(label)


def reader_name(model: str) -> str:
    """Sonnet·claude-opus-5-5 같은 모델 이름을 ‘보통 읽기’·‘정밀 읽기’로.
    Gemini는 Pro가 정밀 읽기, Flash가 보통 읽기 자리다 (app.llm_gemini.GeminiClient.model_for)."""
    from app import service

    slot = service.model_slot(model)  # 설정 창에서 고른 저렴·고급 모델 (이름에 opus·pro가 없어도)
    if slot:
        return READER_NAMES["opus" if slot == "strong" else "sonnet"]
    low = (model or "").lower()
    if low.startswith("gemini"):
        return READER_NAMES["opus"] if "-pro" in low else READER_NAMES["sonnet"] if "flash" in low else model
    return next((v for k, v in READER_NAMES.items() if k in low), model)


def plain_note(note: str) -> str:
    """엔진 메모 속 모델 ID·‘두 모델’ 같은 말을 쉬운 말로."""
    import re

    note = re.sub(r"(?:claude|gemini)-[a-z0-9.\-]+", lambda m: reader_name(m.group(0)), note or "")
    note = re.sub(r"\b(Sonnet|Opus|Haiku)\b", lambda m: reader_name(m.group(0)), note)
    return note.replace("두 모델이 다르게 읽음", "두 번 읽은 결과가 다름")


def source_font(base: QFont, bigger: int = 2) -> QFont:
    """일본어 원문을 알아보기 쉬운 글꼴 (Yu Gothic UI → Meiryo → 기본)."""
    f = QFont(base)
    have = set(QFontDatabase.families())
    f.setFamilies([x for x in JA_FONTS if x in have] + [base.family()])
    if f.pointSize() > 0:
        f.setPointSize(f.pointSize() + bigger)
    return f


# ---- 원문 확인: 읽은 결과 비교·아이콘 이름
from app.qt.card_icons import ICON_TOKEN_RE  # noqa: E402,F401 (한 곳에만 둔다)
UNKNOWN_ICON = "[[?]]"
_UNIT_RE = re.compile(r"\[\[[^\[\]]*\]\]|.", re.S)  # 아이콘 토큰은 한 덩어리, 나머지는 한 글자씩
DIFF_STYLE = "color:#C00000; font-weight:bold; background-color:#FFF2CC"
PRECISE = READER_NAMES["opus"]


def as_text(src) -> str:
    """원문 값(글자 칸은 문자열, 태그 칸은 목록)을 편집 칸 글로 (목록은 한 줄에 하나)."""
    return "\n".join(src) if isinstance(src, list) else (src or "")


def _units(text: str) -> list[str]:
    return _UNIT_RE.findall(text or "")


def _line_breaks_between(units: list[str], idx: list[int]) -> list[bool]:
    """이웃한 아이콘 사이에 줄바꿈이 있는지 (아이콘 k와 k+1마다). 글 앞뒤 빈 줄 차이에는 흔들리지 않는다."""
    return ["\n" in "".join(units[i + 1:j]) for i, j in zip(idx, idx[1:])]


def fill_icon_names(reading: str, source: str, known=None, removed: bool | None = None) -> str:
    """읽은 결과 속 이름 없는 아이콘 [[?]]를, 지금 원문의 같은 자리에 있는 [[이름]]으로 바꾼다.

    모델이 읽은 결과에는 아이콘 이름을 정하기 전의 [[?]]가 남아 있고, 이름을 정하면 원문만 [[이름]]이 된다.
    두 글을 맞춰 보아 같은 자리의 아이콘만 바꾼다. known이 있으면 그 안의 이름(사전에서 정한 것)만.
    removed: ② 원문 확인에서 이 칸의 [[?]]를 ‘아이콘 아님’으로 뺀 적이 있음 (칸의 icon_removed).
    None이면 원문에 이름을 정한 아이콘이 있을 때 그렇다고 본다 (icon_removed를 적기 전에 정한 칸).
    그런 칸에서 원문의 아이콘을 모두 정했는데(원문에 [[?]]가 없음) 읽은 결과의 아이콘이 더 많으면, 남는 [[?]]는
    뺀 자리다: 그 자리는 원문 글자를 따른다 (그대로 두면 저장할 때 [[?]]가 되살아난다).
    아이콘을 정한 적 없는 칸에서 다시 읽기가 새로 찾은 [[?]]는 그대로 둔다."""
    a = _units(reading)
    if UNKNOWN_ICON not in a:
        return reading
    b, out = _units(source), list(a)
    ia = [i for i, u in enumerate(a) if ICON_TOKEN_RE.fullmatch(u)]
    jb = [j for j, u in enumerate(b) if ICON_TOKEN_RE.fullmatch(u)]
    if removed is None:
        removed = any(ICON_TOKEN_RE.fullmatch(b[j]) and b[j] != UNKNOWN_ICON for j in jb)
    if removed and len(ia) > len(jb) and UNKNOWN_ICON not in b:
        return _fill_dropping_removed(a, b, known)
    same_lines = "".join(a).strip("\n").count("\n") == "".join(b).strip("\n").count("\n")
    if ia and len(ia) == len(jb) and (not same_lines or _line_breaks_between(a, ia) == _line_breaks_between(b, jb)):
        # 아이콘 수가 같고 줄 나눔(이웃 아이콘이 같은 줄인지)도 같으면 순서대로 짝짓는다 (옆 글자·빈칸이 조금 달라도:
        # ‘2 [[?]]’ ↔ ‘2[[crate]]’, ‘[[?]]工房 / ’ ↔ ‘[[workshop]]/’ — 글자 단위로 맞추면 이런 곳은 이름을 못 붙였다).
        # 줄 나눔이 다르면 순서만으로는 틀리게 짝짓는다 (SEV_07 1쪽: 읽은 결과 ‘[[?]] [[?]][[?]] / [[?]] The…’와
        # 원문 ‘[[a]][[b]] / … Trust [[c]] Identi[[d]]fy’ — c가 셋째 그림 칸, d가 줄 앞 아이콘에 붙었다).
        # 줄 수부터 다르면(사람이 원문 줄바꿈을 고친 칸 등) 줄 나눔으로는 가를 수 없어 예전처럼 순서대로.
        for i, j in zip(ia, jb):
            n = b[j]
            if a[i] == UNKNOWN_ICON and n != UNKNOWN_ICON and (known is None or n[2:-2] in known):
                out[i] = n
        return "".join(out)
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "replace":
            continue
        qs = [i for i in range(i1, i2) if a[i] == UNKNOWN_ICON]
        names = [b[j] for j in range(j1, j2) if ICON_TOKEN_RE.fullmatch(b[j]) and b[j] != UNKNOWN_ICON]
        if qs and len(qs) == len(names):
            for i, n in zip(qs, names):
                if known is None or n[2:-2] in known:
                    out[i] = n
    return "".join(out)


def _drop_inside_symbols(a: list[str], out: list[str], same: set[int], pre: dict[int, str]) -> None:
    """뺀 아이콘 자리 사이의 기호·숫자도 뺀다 (out을 고침): 아이콘 여럿을 상자 하나로 합쳤으면 ‘[[?]] ➡ [[?]]’의 ➡도
    그림 안에 있다. 원문에도 있는 글자(same)와 글자가 섞인 곳은 그대로. 자리를 모두 뺀 줄이 비면 줄째 없앤다."""
    from app.service import symbols_only

    def clear(idx) -> None:
        for i in idx:
            if len(a[i]) == 1 and not a[i].isspace() and i not in same:
                out[i] = ""

    # 합친 아이콘의 이름이 묶음의 마지막 [[?]]에 붙었으면 첫 자리로 옮긴다 (줄 끝에 있고 사이에 글자가 없을 때).
    # 그대로 두면 ‘[[?]] [[?]]\n1 [[?]] ➤ [[?]]’에서 1이 아이콘 앞 숫자처럼 남는다
    icons = [i for i, u in enumerate(a) if ICON_TOKEN_RE.fullmatch(u)]
    for k, i in enumerate(icons):
        tail = a[i + 1:a.index("\n", i) if "\n" in a[i:] else len(a)]
        if not out[i] or "".join(tail).strip():
            continue
        first = k
        while first > 0 and not out[icons[first - 1]] and symbols_only("".join(a[icons[first - 1] + 1:icons[first]])) \
                and not any(j in same and not a[j].isspace() for j in range(icons[first - 1] + 1, icons[first])):
            first -= 1
        if first < k:
            out[icons[first]], out[i] = out[i], ""

    start = 0
    for end in [i for i, u in enumerate(a) if u == "\n"] + [len(a)]:
        line = range(start, end)
        icons_at = [i for i in line if ICON_TOKEN_RE.fullmatch(a[i])]
        gone = [i for i in icons_at if not out[i]]
        for p, q in zip(icons_at, icons_at[1:]):
            between = "".join(a[p + 1:q])
            if (not out[p] or not out[q]) and "<" not in between and symbols_only(between):
                clear(range(p + 1, q))
        if len(gone) >= 2 and gone == icons_at:
            rest = "".join(a[i] for i in line if i not in icons_at)
            if "<" not in rest and symbols_only(rest):
                clear(line)
                if end < len(a) and not "".join(pre.get(i, "") + out[i] for i in line).strip():
                    for i in range(start, end + 1):
                        out[i] = ""
        start = end + 1


def _fill_dropping_removed(a: list[str], b: list[str], known=None) -> str:
    """fill_icon_names에서 읽은 결과(a)의 아이콘이 원문(b)보다 많을 때: 아이콘을 한 기호로 보고 두 글을 맞춘다.
    짝이 맞는 아이콘은 원문 이름으로, 짝이 없는 [[?]]는 빼고, 아이콘만 다른 곳은 원문 글자로 (‘아이콘 아님’에 적은 글자)."""
    def norm(u):
        return "<icon>" if ICON_TOKEN_RE.fullmatch(u) else u

    out = list(a)
    same: set[int] = set()  # 원문에도 있는 글자
    pre: dict[int, str] = {}  # 그 자리 앞에 넣을 원문 글자 (insert). i1 == len(a)면 맨 뒤
    for op, i1, i2, j1, j2 in SequenceMatcher(None, [norm(u) for u in a], [norm(u) for u in b],
                                               autojunk=False).get_opcodes():
        if op == "equal":
            same.update(range(i1, i2))
        if op == "insert":
            # 원문에만 있는 것 (‘아이콘 아님’에 적은 글자 등): 원문을 따라 그 자리에 넣는다
            pre[i1] = pre.get(i1, "") + "".join(b[j1:j2])
            continue
        qs = [i for i in range(i1, i2) if ICON_TOKEN_RE.fullmatch(a[i])]
        names = [b[j] for j in range(j1, j2) if ICON_TOKEN_RE.fullmatch(b[j])]
        if op == "replace" and qs and not names:
            # 아이콘으로 읽었는데 원문은 글자(또는 비움): 원문을 따른다
            out[i1:i2] = ["".join(b[j1:j2])] + [""] * (i2 - i1 - 1)
            continue
        for k, i in enumerate(qs):
            if k < len(names):
                if a[i] == UNKNOWN_ICON and (known is None or names[k][2:-2] in known):
                    out[i] = names[k]
            elif a[i] == UNKNOWN_ICON:
                out[i] = ""  # 원문에 없는 아이콘 자리: ‘아이콘 아님’으로 뺀 자리 (옆 빈칸은 읽은 그대로)
    _drop_inside_symbols(a, out, same, pre)
    return "".join(pre.get(i, "") + u for i, u in enumerate(out)) + pre.get(len(a), "")


def _marked_html(units: list[str], marks: set[int]) -> str:
    out, on = [], False
    for i, u in enumerate(units):
        hit = i in marks
        if hit != on:
            out.append(f'<span style="{DIFF_STYLE}">' if hit else "</span>")
            on = hit
        if u == "\n":
            out.append("↵<br>" if hit else "<br>")  # 줄바꿈 자리가 다르면 보이게
        else:
            out.append("&nbsp;" if hit and u == " " else _html.escape(u, quote=False))  # 다른 빈칸도 배경색으로 보이게
    if on:
        out.append("</span>")
    return "".join(out)


def diff_html(texts: list[str], ref: int) -> list[str]:
    """읽은 결과마다 HTML. texts[ref](정밀 읽기)와 다른 곳을 빨간 굵은 글자로. 줄바꿈은 <br>.
    두 읽기를 ‘같게 읽었나’ 가르는 규칙과 같게 견준다 (service.compare_unit): 빈칸·줄바꿈, ‘、’/‘，’/‘,’·‘。’/‘．’/‘.’,
    전각/반각(‘（’/‘(’ 등)만 다른 곳은 빨갛게 하지 않는다 — 진짜 다른 곳(글자·아이콘 수)만 보이게."""
    from app import service

    units = [_units(t) for t in texts]
    keyed = [[(i, service.compare_unit(x)) for i, x in enumerate(u)] for u in units]
    keyed = [[(i, c) for i, c in ku if c is not None] for ku in keyed]
    marks: list[set[int]] = [set() for _ in texts]
    for k, ku in enumerate(keyed):
        if k == ref:
            continue
        ref_k = keyed[ref]
        for op, i1, i2, j1, j2 in SequenceMatcher(None, [c for _i, c in ku], [c for _i, c in ref_k],
                                                  autojunk=False).get_opcodes():
            if op != "equal":
                marks[k].update(ku[x][0] for x in range(i1, i2))
                marks[ref].update(ref_k[x][0] for x in range(j1, j2))
    return [_marked_html(u, m) for u, m in zip(units, marks)]


def precise_index(readings: list[dict]) -> int | None:
    """정밀 읽기 결과의 자리. ‘이 칸 다시 읽기’로 정밀 읽기를 한 적이 있으면 가장 최근 것
    (정밀 읽기가 없으면 마지막 = 나중에 다시 읽은 결과, 읽은 결과가 없으면 None)."""
    if not readings:
        return None
    precise = [i for i, rd in enumerate(readings) if reader_name(rd["model"]) == PRECISE]
    reread = [i for i in precise if readings[i].get("reread")]
    return reread[-1] if reread else precise[0] if precise else len(readings) - 1


REREAD_MODELS = [("opus", "정밀 읽기 (Opus)"), ("sonnet", "보통 읽기 (Sonnet)")]  # ‘이 칸 다시 읽기’ 모델
KEEP_LABEL = "아이콘만 있음 · 원본 그대로"  # 원문 확인·번역 검수·결과 보기의 같은 버튼
KEEP_UNDO_LABEL = "원본 그대로 두는 중 · 되돌리기"


class FitImage(QLabel):
    """그림을 비율 그대로 주어진 칸 안에 다 보이게 줄이거나(크게는 2배까지) 키운다. 창 크기가 바뀌면 다시 맞춘다."""

    MAX_UP = 2.0

    def __init__(self, min_height: int = 160):
        super().__init__()
        self.setProperty("ui_code_image", True)  # ui_codes.IMAGE
        self._pm = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(120, min_height)
        # 그림 크기가 창 배치를 밀어내지 않게 (칸 크기는 배치가 정하고, 그림이 거기에 맞춘다)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setStyleSheet("background: #FAFAFA; border: 1px solid #DDD;")

    def set_image(self, pm: QPixmap) -> None:
        self._pm = QPixmap(pm)
        self._refit()

    def source_size(self) -> QSize:
        return self._pm.size()

    def clear(self):
        self._pm = QPixmap()
        super().clear()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refit()

    def _refit(self):
        if self._pm.isNull():
            return
        room = self.contentsRect().size()
        w, h = self._pm.width(), self._pm.height()
        if room.width() < 2 or room.height() < 2 or not w or not h:
            return
        scale = min(room.width() / w, room.height() / h, self.MAX_UP)
        dpr = self.devicePixelRatioF() or 1.0
        pm = self._pm.scaled(max(1, int(w * scale * dpr)), max(1, int(h * scale * dpr)),
                             Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        self.setPixmap(pm)


def usd(v: float) -> str:
    """화면에 보일 금액: $1.23. 1센트보다 작으면 ‘$0.01 미만’."""
    return "$0.01 미만" if 0 < v < 0.01 else f"${v:,.2f}"


def _ask_list(parent, title: str, intro: str, items: list[str], question: str) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(intro)
    box.setInformativeText(question)
    box.setDetailedText(group_issue_lines(items))
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    return box.exec() == QMessageBox.StandardButton.Yes


def _fail(parent, msg: str, title: str = "작업을 끝내지 못했습니다"):
    """작업 스레드에서 예외가 난 경우: 왜 → 무엇을 하면 되는지, 원문은 ‘자세히 보기’에."""
    show_failure(parent, title, msg)


def _fail_as(parent, title: str):
    return lambda m: _fail(parent, m, title)

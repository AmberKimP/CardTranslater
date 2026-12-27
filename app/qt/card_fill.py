"""카드 보기(2B) 화면 채우기: 영역 상태 색, 아이콘 줄(IconRow)·읽은 결과 표(ReadingsTable), 그리고 지금 영역을
화면에 그리는 메서드(CardFillMixin — 머리·카드 그림·영역 목록·아이콘 목록·영역 그림·원문 칸·단추 상태).
CardViewer가 이 믹스인을 물려받는다. 저장 명령은 card_commands, 이동은 card_nav, 아이콘 규칙은 card_icons.
"""

from __future__ import annotations

import html as _html
import logging

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QCompleter, QFrame, QGridLayout, QLabel, QLineEdit, QListWidgetItem, QPushButton, QWidget
from shiboken6 import isValid

from app import service
from app.qt import card_icons
from app.qt.card_nav import nk as _nk
from app.qt.dialogs import file_label, set_hint
from app.qt import source_text, ui_codes, worker
from app.qt.step_common import (ICON_TOKEN_RE, KEEP_LABEL, KEEP_UNDO_LABEL, as_text, diff_html, fill_icon_names,
                                precise_index, reader_name, source_font)

# 영역 상태 색 (상자 테두리·점·이름표). 설계안 2.2: 빨강 고칠 것, 주황 볼 것, 파랑 읽는 중, 옅은 회색 확인 안 함, 초록 확인됨, 회색 원본 그대로
STATUS_COLOR = {"fix": "#D62828", "check": "#E67E22", "reading": "#1F6FEB", "todo": "#AEAEB2", "ok": "#2E8B57",
                "keep": "#8A8A8A"}
STAGED_BG = "#F6F0FD"  # 확정 전 줄 (연보라)
PINK_BG = "#FDECEC"  # 이름 없음·위치 못 찾음 줄
GRAY_BG = "#E9E9EC"  # 아이콘 아님·옆 아이콘에 포함 줄 (그림의 회색 상자와 같은 뜻: 확정 전이어도 회색)
ENTRY_TEXT = {"ok": "확정됨", "named": "이름 정함", "unnamed": "이름 없음", "lost": "위치 못 찾음", "not_icon": "아이콘 아님",
              "absorbed": "옆 아이콘에 포함"}
MAG_SIZE = 110  # 고른 아이콘 확대 칸 (px, 영역 그림 오른쪽)
LEFT_W, RIGHT_W, RIGHT_MIN_W = 240, 400, 380  # 왼쪽(이동) 칸 폭, 오른쪽(글·확정) 칸 폭·최소 폭 (px)
ICON_CARD_W, ICON_ROW_H = 250, 92  # 아이콘 띠의 아이콘 한 칸 폭·높이 (px). 이름 · 상태(몇 번 줄) · 그 줄 모양 세 줄
ICON_MIN_W = 190  # 띠가 좁으면 칸을 이만큼까지 좁혀 한 줄에 2칸씩 (1.41)
ICON_STRIP_CARDS = 4  # 아이콘 띠는 아이콘 4칸이 보이는 높이 (더 많으면 띠 안에서 스크롤, 적으면 빈칸)
EDIT_MIN_LINES, EDIT_MIN_H = 2, 80  # 원문 편집 칸의 가장 적은 줄 수, 창이 낮을 때 줄어드는 높이 (px)
NAV_HINT = "Alt+←/→ 영역 · Alt+Shift+←/→ 문제 카드"
SENTENCE_TEXT, SENTENCE_UNDO_TEXT ="이 문장만 원본 그대로", "이 문장 원본 그대로 · 되돌리기"  # 카드 보기·아이콘 자리 잡기와 같은 말


log = logging.getLogger("cardtranslater.card_viewer")


def _dot(color: str, size: int = 12) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)


def _badge(text: str, color: str, solid: bool = True) -> str:
    fg, bg = ("white", color) if solid else (color, "white")
    return (f"color: {fg}; background: {bg}; border: 1px solid {color}; border-radius: 9px; padding: 2px 10px;"
            " font-weight: 600;")


# ================================================================ 카드 전체 그림
# ================================================================ 아이콘 목록의 한 줄
class IconRow(QFrame):
    """아이콘 한 줄: 그림 · 이름 칸 · 상태. 이름은 Enter·포커스를 옮길 때 edited(자리 id, 이름)."""

    edited = Signal(str, str)
    focused = Signal(str)

    def __init__(self, e: dict, names: list[str]):
        super().__init__()
        self.occ = e["occ"]
        self.entry = e
        self.setObjectName("iconrow")
        bg = (GRAY_BG if e["state"] in ("not_icon", "absorbed") else PINK_BG if e["state"] in ("unnamed", "lost")
              else STAGED_BG if e["pending"] else "white")
        self._bg = bg
        self.set_current(False)
        self.img = QLabel()
        self.img.setFixedSize(36, 36)
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img.setStyleSheet("background: white; border: 1px solid #E5E5EA; border-radius: 4px;")
        pm = QPixmap(e["image"]) if e.get("image") else QPixmap()
        if pm.isNull():
            self.img.setText("?")
        else:
            self.img.setPixmap(pm.scaled(34, 34, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
        editable = e["state"] not in ("ok", "not_icon", "absorbed")
        self.name = QLineEdit(e["name"])
        self.name.setPlaceholderText("이름 (영문·숫자·_)")
        self.name.setEnabled(editable)
        self.name.setMinimumWidth(110)
        self.name.setMinimumHeight(28)
        comp = QCompleter(names, self.name)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.name.setCompleter(comp)
        tag = ENTRY_TEXT.get(e["state"], e["state"]) + (" · 확정 전" if e["pending"] else "")
        # 원문 몇 번 줄의 어느 [[…]]인가 (줄마다 [[?]]가 여럿이면 어느 것을 고르는지 헷갈렸다).
        # 상태·줄 번호 한 줄, 그 줄의 모양(2■ □ □)은 다음 줄 (한 줄에 넣으면 괄호 안 아무 데서나 줄이 바뀌었다)
        line_no, snippet = e.get("where") or ("", "")
        if line_no:
            tag += f" ({line_no})"
        self.tag = QLabel(tag)
        self.tag.setStyleSheet("color: #6E6E73;")
        self.tag.setWordWrap(True)  # 아이콘 띠의 칸 폭이 정해져 있다: 긴 상태 글은 줄을 바꾼다
        self.where = QLabel(snippet)
        self.where.setStyleSheet("color: #3A3A3C;")
        self.where.setFont(source_font(self.where.font(), 0))
        lay = QGridLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setHorizontalSpacing(8)
        lay.setVerticalSpacing(3)
        lay.addWidget(self.img, 0, 0, 3, 1, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.name, 0, 1)
        lay.addWidget(self.tag, 1, 1)
        lay.addWidget(self.where, 2, 1)
        self.where.setVisible(bool(snippet))  # 배치에 넣은 뒤에: 부모가 없을 때 보이면 잠깐 별도 창으로 떠 카드 보기가 활성 상태를 잃는다
        lay.setColumnStretch(1, 1)
        self.name.editingFinished.connect(self._done)
        self.name.installEventFilter(self)

    def set_current(self, on: bool) -> None:
        self.setStyleSheet(f"QFrame#iconrow {{ background: {self._bg}; border-radius: 6px;"
                           f" border: {'2px solid #7B2CBF' if on else '1px solid #E5E5EA'}; }}")

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt 이름
        if ev.type() == QEvent.Type.FocusIn:
            self.focused.emit(self.occ)
        return super().eventFilter(obj, ev)

    def _done(self) -> None:
        self.edited.emit(self.occ, self.name.text().strip())


# ================================================================ 읽은 결과 표
class ReadingsTable(QWidget):
    """읽은 결과 표: 왼쪽 ‘보통 읽기’·‘정밀 읽기’, 오른쪽 그 결과 (정밀 읽기와 다른 글자는 노랑·빨간 굵은 글자)."""

    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(0)
        self.grid.setColumnStretch(1, 1)
        self._font = source_font(self.font(), 1)
        self._rows: list[tuple[QLabel, QLabel]] = []

    def fill(self, texts: list[tuple[str, str]], pi: int | None) -> None:
        for h, v in self._rows:
            for w in (h, v):
                self.grid.removeWidget(w)
                w.hide()
                w.deleteLater()
        self._rows = []
        self.setVisible(bool(texts))
        if not texts:
            return
        htmls = diff_html([t for _n, t in texts], pi if pi is not None else len(texts) - 1)
        last = len(texts) - 1
        for i, ((name, _t), body) in enumerate(zip(texts, htmls)):
            edge = "border: 1px solid #D1D1D6;" + ("" if i == last else " border-bottom: none;")
            h = QLabel(name)
            h.setStyleSheet(f"background: #F2F2F7; color: #3A3A3C; font-weight: bold; padding: 5px 6px; {edge}"
                            " border-right: none;")
            h.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            v = QLabel(body or '<span style="color:#888">(빈 칸)</span>')
            v.setTextFormat(Qt.TextFormat.RichText)
            v.setWordWrap(True)
            v.setFont(self._font)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.setStyleSheet(f"background: white; padding: 5px 10px; {edge}")
            self.grid.addWidget(h, i, 0)
            self.grid.addWidget(v, i, 1)
            self._rows.append((h, v))


class CardFillMixin:
    """CardViewer의 화면 채우기 (위젯·상태 속성은 CardViewer가 만든다)."""

    # ------------------------------------------------------------ 보이기
    def _show_region(self, key: tuple | None, prefill: str | None = None, keep_occ: str | None = None) -> None:
        self._loading = True
        try:
            self._show(key, prefill, keep_occ)
        finally:
            self._loading = False

    def _show(self, key, prefill, keep_occ) -> None:
        if key is not None and _nk(key) not in self._by_key:
            key = self.flat[0][1]["key"] if self.flat else None
        self.key = key
        reg, card = self._region(), self._card()
        if reg is None or card is None:
            self.title.setText("카드 보기")
            self.progress_label.setText("")
            self.region_title.setText("보여 줄 영역이 없습니다")
            self.status_badge.hide()
            self.pending_badge.hide()
            self.view.set_data(QPixmap(), None, None, [])
            self.icon_list.clear()
            self.region_list.clear()
            self.edit.clear()
            self._orig_text = ""
            self.card_map.set_data(QPixmap(), {}, {}, "")
            self._update_buttons()
            return
        if self._shown_key is None or _nk(key) != self._shown_key:  # 다른 영역: 그림은 화면 맞춤으로 연다
            self._shown_key = _nk(key)
            self.view.fit()
        fd, page = card["file_dir"], card["page"]
        self.setWindowTitle(f"카드 보기 — {file_label(card['file_key'])} · {page}쪽")
        self.title.setText(f"{file_label(card['file_key'])} · {page}쪽")
        self._known = self._known_names(fd)
        self._fill_header(reg)
        self._fill_progress(card)
        self._fill_card(card, reg)
        self._fill_icons(reg, keep_occ)
        self._fill_view(reg)
        self._fill_source(reg, prefill)
        self._update_buttons()
        self._warm_soon()

    def _warm_soon(self) -> None:
        """이 카드를 보는 동안 다음 문제 영역의 아이콘 자리와, 이 영역의 글 줄을 작업 스레드에서 미리 계산한다: 확정하고 넘어갈 때
        0.4~2.8초씩, 상자를 저장할 때 1초쯤 화면이 멈췄다. 한 번에 하나만 돌고, 그 사이 옮겼으면 마지막 자리에서 다시 한다."""
        self._warm_gen = self._warm_gen + 1
        if self._warm_off or self._warm_job is not None:
            return  # 도는 작업이 그만두고 끝나면 _warm_done이 지금 영역으로 다시 부른다
        here = self._region()
        after = self.nav.region(self._neighbor(self.key, +1, True, wrap=True))

        def spec(r: dict) -> dict:
            icons = r.get("icons") or []
            return {"file_dir": r["file_dir"], "page": r["page"], "region": r["region"],
                    "occ": icons[0]["occ"] if icons else None}

        places = [spec(after)] if after is not None and after is not here else []
        rows = [spec(r) for r in (here, after) if r is not None and r.get("icons")]
        gen = self._warm_gen  # 둘 다 비어도 부른다: 아이콘이 없는 영역에 새로 더할 때도 사전 그림과 견준다
        job = worker.Job(service.warm_regions, self.project_dir, places, rows, stale=lambda: self._warm_gen != gen,
                         with_progress=False, chime=False, quiet=True)
        self._warm_job = job
        job.signals.done.connect(lambda _n, g=gen: self._warm_done(g))
        job.signals.failed.connect(lambda _m, g=gen: self._warm_done(g))
        worker.start(job)

    def _warm_done(self, gen: int) -> None:
        self._warm_job = None
        if gen != self._warm_gen and not self._warm_off and isValid(self):  # 창이 지워진 뒤 온 신호면 다시 시작하지 않는다
            self._warm_soon()

    def _known_names(self, fd) -> list[str]:
        try:
            return list(service.known_icon_names(fd))
        except Exception:  # noqa: BLE001 - 자동 완성만 못 한다
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            return []

    def _fill_header(self, reg: dict) -> None:
        st = self._eff_status(reg)
        self.region_title.setText(f"영역: {reg['region']}")
        self.status_badge.setText(service.REGION_STATUS_LABEL[st])
        self.status_badge.setStyleSheet(_badge(st, STATUS_COLOR[st]))
        self.status_badge.show()
        self.pending_badge.setVisible(bool(reg.get("pending")))

    def _fill_progress(self, card: dict) -> None:
        """머리의 ‘이 카드 1 / 3 영역 확인’ (확인됨·원본 그대로인 영역 / 이 카드의 영역)."""
        regs = card["regions"]
        done = sum(1 for r in regs if r["status"] in ("ok", "keep"))
        self.progress_label.setText(f"이 카드 {done} / {len(regs)} 영역 확인")

    def _card_info(self, card: dict) -> dict:
        k = _nk(card["key"])
        if k not in self._card_cache:
            info = {"pm": QPixmap(), "rects": {}}
            try:
                fn = getattr(service, "card_regions", None)
                if fn is not None:
                    d = fn(card["file_dir"], card["page"])
                    info["pm"].loadFromData(d["png"], "PNG")
                    info["rects"] = {n: tuple(r) for n, r in d["regions"].items()}
                else:  # 영역 상자를 모르면 쪽 그림만 (영역 목록으로 옮긴다)
                    png, _sz = service.page_image(card["file_dir"], card["page"], dpi=60)
                    info["pm"].loadFromData(png, "PNG")
            except Exception:  # noqa: BLE001 - 카드 그림은 보조
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
            self._card_cache[k] = info
        return self._card_cache[k]

    def _region_colors(self, card: dict) -> dict[str, str]:
        return {r["region"]: STATUS_COLOR[self._eff_status(r)] for r in card["regions"]}

    def _fill_card(self, card: dict, reg: dict) -> None:
        info = self._card_info(card)
        self.card_map.set_data(info["pm"], info["rects"], self._region_colors(card), reg["region"])
        self.region_list.blockSignals(True)
        self.region_list.clear()
        for r in card["regions"]:
            st = self._eff_status(r)
            it = QListWidgetItem(_dot(STATUS_COLOR[st]), f"{r['region']}   {service.REGION_STATUS_LABEL[st]}"
                                 + (" · 확정 전" if r.get("pending") else ""))
            it.setData(Qt.ItemDataRole.UserRole, r["region"])
            self.region_list.addItem(it)
            if r["region"] == reg["region"]:
                self.region_list.setCurrentItem(it)
        self.region_list.blockSignals(False)
        self._fit_region_list()

    def _fit_region_list(self) -> None:
        """영역 목록 높이를 영역 수에 맞춘다 (2~8줄, 넘으면 스크롤). 남는 높이는 카드 전체 그림이 쓴다."""
        lst = self.region_list
        row = lst.sizeHintForRow(0) if lst.count() else 0
        row = max(row, lst.fontMetrics().height() + 8)
        n = min(max(lst.count(), 2), 8)
        lst.setFixedHeight(n * row + 2 * lst.frameWidth() + 4)

    def _fill_icons(self, reg: dict, keep_occ: str | None) -> None:
        self._entries = list(reg.get("icons") or [])
        occs = [e["occ"] for e in self._entries]
        if keep_occ not in occs and self._cur_occ not in occs:
            bad = next((e for e in self._entries if e["state"] in ("lost", "unnamed")), None)
            self._cur_occ = (bad or (self._entries[0] if self._entries else {})).get("occ")
        elif keep_occ in occs:
            self._cur_occ = keep_occ
        self.icon_list.blockSignals(True)
        self.icon_list.clear()
        for e in self._entries:
            row = IconRow({**e, "where": self._where_parts(e)}, self._known)
            row.edited.connect(self._name_edited)
            row.focused.connect(self._row_focused)
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, e["occ"])
            self.icon_list.addItem(it)
            self.icon_list.setItemWidget(it, row)
            self._size_icon_row(it, row, self._icon_card_w())
            if e["occ"] == self._cur_occ:
                it.setSelected(True)
                self.icon_list.setCurrentItem(it)
        self.icon_list.blockSignals(False)
        self._mark_rows()
        self._fit_icon_strip()

    def _mark_rows(self) -> None:
        for i in range(self.icon_list.count()):
            it = self.icon_list.item(i)
            row = self.icon_list.itemWidget(it)
            if row is not None:
                row.set_current(it.isSelected())

    def _selected(self) -> list[dict]:
        occs = [self.icon_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.icon_list.count())
                if self.icon_list.item(i).isSelected()]
        return [e for e in self._entries if e["occ"] in occs]

    def _cur_entry(self) -> dict | None:
        return next((e for e in self._entries if e["occ"] == self._cur_occ), None)

    def _fill_view(self, reg: dict) -> None:
        """영역 그림: 고른 아이콘의 자리·같은 영역의 다른 아이콘. 아이콘이 없으면 영역 그림만."""
        self._place, self._overlaps, self._run_host = {}, [], None
        e = self._cur_entry()
        pm = QPixmap()
        if e is not None:
            try:
                self._place = service.icon_place(self.project_dir, e["occ"])
            except Exception:  # noqa: BLE001 - 찾기 결과가 없으면 영역 그림만
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
                self._place = {}
        if self._place:
            pm.loadFromData(self._place["png"], "PNG")
            by_occ = {x["occ"]: x for x in self._entries}
            sel = {x["occ"] for x in self._selected()}
            marks = []
            for m in self._place.get("marks") or []:
                x = by_occ.get(m.get("occ") or "")
                name = (x or {}).get("name") or m.get("name") or ""
                label = (f"[[{name}]]" if name else "?") + (" · 위치 못 찾음" if m.get("guess") else "")
                marks.append((m["box"], label, bool(m.get("guess")), bool(m.get("settled")),
                              bool(m.get("occ")) and m["occ"] in sel, m.get("occ") or f"#ti{m.get('ti')}"))
            self.view.set_data(pm, self._place.get("box"), self._place.get("guess"), marks)
            # 확대해 둔 채 다른 아이콘을 고르면 그 아이콘(지금 자리, 없으면 예상 위치)이 보이게 옮긴다
            self.view.center_on(self._place.get("box") or self._place.get("guess"))
            self._run_host = (self._place.get("run_host") or [None])[0]
        else:
            try:  # 아이콘 자리를 잡는 그림과 같은 좌표 (빈 영역에 ‘아이콘 추가’할 때 감싼 상자를 그대로 넘긴다)
                pm.loadFromData(service.region_icon_image(reg["file_dir"], reg["page"], reg["region"]), "PNG")
            except Exception:  # noqa: BLE001 - 그림만 못 보인다
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
                try:
                    pm.loadFromData(service.region_crop(reg["file_dir"], reg["page"], reg["region"]), "PNG")
                except Exception:  # noqa: BLE001
                    log.debug("카드 보기: 넘어간 오류", exc_info=True)
                    pm = QPixmap()
            self.view.set_data(pm, None, None, [])
        try:
            self._region_mode = service.region_keep_mode(reg["file_dir"], int(reg["page"]), reg["region"])
        except Exception:  # noqa: BLE001 - 표시만
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            self._region_mode = "cell"

    def _fill_source(self, reg: dict, prefill: str | None) -> None:
        c = reg
        src, removed = self._icon_ref(c)
        known = self._names_for(c)
        # 같은 방식으로 다시 읽으면 처음 결과는 숨기므로(service.extracted_cells) 이름은 ‘보통 읽기’·‘정밀 읽기’ 그대로
        filled = [(reader_name(rd["model"]), fill_icon_names(as_text(rd["source"]), src, known, removed))
                  for rd in c["readings"]]
        # 읽은 결과 표: 아이콘 그림에 든 옆 숫자(‘5 [[?]]’의 5)는 이름을 정하기 전에도 뺀다 (보이기만).
        # ‘사용’은 편집 칸(저장되는 글)에 들어가므로 이름 정한 자리의 숫자만 뺀다 (확정 때 빼는 숫자와 같게)
        texts = [(n, service.strip_icon_numbers(t, c)) for n, t in filled]
        picks = [(n, service.strip_icon_numbers(t, c, named_only=True)) for n, t in filled]
        pi = precise_index(c["readings"])
        differ = len({t for _n, t in texts}) >= 2
        reason, memo = source_text.reason_text(c, differ)
        bits = [f"<b>{_html.escape(' · '.join(c['reasons']))}</b>"] if c.get("reasons") else []
        bits.append(_html.escape(reason))
        if memo:
            bits.append(f'<span style="color:#555">읽은 모델의 메모: {_html.escape(memo)}</span>')
        kind = "todo" if reg["status"] in ("fix", "check") else "info"
        set_hint(self.info, "<br>".join(bits), kind)
        self.readings.fill(texts, pi)
        self._fill_picks(picks)
        base = source_text.for_edit(c, service.preview_source(c))
        self._orig_text = base
        self._read_lines = max((t.count("\n") + 1 for _n, t in texts), default=0)
        self.edit.setPlainText(base if prefill is None else prefill)
        self._fit_edit()
        keep = bool(c.get("keep_original") or c.get("keep_mode"))
        self.keep_btn.setChecked(keep)
        self.keep_btn.setText(KEEP_UNDO_LABEL if keep else KEEP_LABEL)

    @staticmethod
    def _strip_boxed(text: str, c: dict) -> str:
        return card_icons.strip_boxed(text, c)

    def _names_for(self, c: dict) -> set:
        """읽은 결과에 붙일 수 있는 아이콘 이름: 사전 이름 + 이 영역에 정해 둔 확정 전 이름."""
        return set(self._known) | {e["name"] for e in c.get("icons") or [] if e.get("name")}

    def _icon_ref(self, c: dict) -> tuple[str, bool | None]:
        """읽은 결과의 [[?]]를 맞출 기준 원문과 ‘뺀 아이콘이 있나’. 확정 전 이름·합치기·아이콘 아님을 넣은 미리 보기를 쓴다
        (원문 그대로 쓰면 확정 전에는 이름이 안 붙고, 넷을 하나로 합쳐도 [[?]]가 넷으로 보였다: 1쪽)."""
        raw = as_text(c.get("source"))
        try:
            ref = service.preview_source(c)
        except Exception:  # noqa: BLE001 - 미리 보기를 못 만들면 원문 그대로
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            ref = raw
        removed = c.get("icon_removed")
        removed = None if removed is None else bool(removed)
        icons = c.get("icons") or []
        if removed is None and any(e.get("pending") for e in icons) \
                and not any(e["state"] in ("not_icon", "absorbed") for e in icons):
            # 확정 전 이름만 있고 뺀 아이콘이 없다: 읽은 결과에 더 있는 [[?]]는 원문이 놓친 아이콘이므로 남긴다
            # (지우면 원문 칸에 ‘4    ’처럼 숫자만 남았다)
            removed = False
        if len(ICON_TOKEN_RE.findall(ref)) < len(ICON_TOKEN_RE.findall(raw)):
            removed = True  # 확정 전 합치기·아이콘 아님으로 줄어든 자리
        return ref, removed

    def _fill_picks(self, texts: list[tuple[str, str]]) -> None:
        for b in self.pick_buttons:
            self.readings.grid.removeWidget(b)
            b.hide()
            b.deleteLater()
        self.pick_buttons = []
        uniq: list[tuple[int, str, str]] = []  # (읽은 결과 표의 줄, 이름, 글): 같은 글은 처음 줄에만 단추
        for row, (name, t) in enumerate(texts):
            if t not in [x for _r, _n, x in uniq]:
                uniq.append((row, name, t))
        if len(uniq) < 2:
            return
        for row, name, t in uniq:
            b = QPushButton("사용")  # 짧게: 오른쪽 결과 글이 넓게 보이도록. 어느 결과인지는 바로 위 이름이 말한다
            b.setAccessibleName(f"{name} 결과 사용")
            b.setProperty(ui_codes.LATE, True)  # 버튼 코드는 고정 버튼 뒤에 (있다 없다 해도 다른 버튼 번호가 밀리지 않게)
            b.setAutoDefault(False)
            b.setToolTip(f"{name} 결과를 아래 편집 칸에 넣습니다:\n{t}")
            b.clicked.connect(lambda _c=False, tt=t: self._use_reading(tt))
            # 그 줄의 왼쪽 칸(‘보통 읽기’ 이름 아래)에 놓는다: 오른쪽에 열을 더 두면 좁은 오른쪽 칸에서 표가 잘렸다
            b.setStyleSheet("margin: 0 4px 4px 4px; padding: 2px 8px;")
            h = self.readings._rows[row][0]
            h.setMinimumHeight(h.sizeHint().height() + b.sizeHint().height() + 4)
            self.readings.grid.addWidget(b, row, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter)
            self.pick_buttons.append(b)

    def _insert_paragraph_mark(self) -> None:
        """커서가 있는 줄 앞에 문단 나눔 줄 [====]를 넣는다 (문단마다 다른 글꼴 영역만)."""
        reg = self._region()
        if reg is None or not reg.get("paragraph_mode"):
            return
        cur = self.edit.textCursor()
        cur.movePosition(cur.MoveOperation.StartOfBlock)
        cur.insertText(service.PARAGRAPH_MARK + "\n")
        self.edit.setTextCursor(cur)
        self.edit.setFocus()

    def _fit_edit(self) -> None:
        """편집 칸 높이: 보통 읽기·정밀 읽기 중 줄이 많은 쪽만큼. 지금 글이 더 길면(좁아서 접힌 줄·[====]·적어 넣은 줄) 그만큼.
        창이 낮으면 EDIT_MIN_H까지 줄어들고 칸 안에서 스크롤한다. [====] 설명은 그 줄이 있을 때만 칸 아래에 보인다."""
        self.para_note.setVisible(any(ln.strip() == service.PARAGRAPH_MARK for ln in self.edit.toPlainText().split("\n")))
        doc = self.edit.document()
        # 접힌 줄까지 세려면 문단마다 지금 폭으로 놓아 본다 (문서 크기는 화면에 그려진 문단만 접어 센다)
        text_h, row, b = 0.0, 0.0, doc.firstBlock()
        while b.isValid():
            text_h += self.edit.blockBoundingRect(b).height()
            if b.layout().lineCount():  # 줄 높이는 실제로 놓인 줄에서 잰다 (일본어 대체 글꼴은 글꼴 정보와 다르다)
                row = max(row, b.layout().lineAt(0).height())
            b = b.next()
        row = row or float(self.edit.fontMetrics().lineSpacing())
        m = self.edit.contentsMargins()
        edge = max(m.top() + m.bottom(), self.edit.height() - self.edit.viewport().height())  # 테두리·테마의 안쪽 여백
        h = int(max(text_h, row * max(self._read_lines, EDIT_MIN_LINES)) + 2 * doc.documentMargin() + edge + 4)
        if h != self.edit.maximumHeight():
            self.edit.setMinimumHeight(min(h, EDIT_MIN_H))
            self.edit.setMaximumHeight(h)

    def _use_reading(self, text: str) -> None:
        reg = self._region() or {}
        self.edit.setPlainText(source_text.for_edit(reg, text))
        self.edit.setFocus()

    def _update_buttons(self) -> None:
        reg = self._region()
        reading = reg is not None and self._eff_status(reg) == "reading"
        cs = card_icons.confirm_state(reg, reading, self._rereading,
                                      has_prev=reg is not None and self._neighbor(self.key, -1, True) is not None,
                                      has_next=reg is not None and self._neighbor(self.key, +1, True, wrap=True) is not None)
        ok = cs.ok
        self.confirm_btn.setEnabled(ok)
        self.reread_btn.setEnabled(ok)
        self.keep_btn.setEnabled(ok and reg["source"] is not None)
        para = reg is not None and bool(reg.get("paragraph_mode")) and isinstance(reg.get("source"), str)
        self.para_btn.setEnabled(ok and para)
        self.para_btn.setToolTip(
            "커서가 있는 줄 앞에 문단 나눔 줄 [====]를 넣습니다. 나눈 문단마다 한글 글꼴·서식을 따로 정합니다 (지우려면 그 줄을 지움)."
            if para else "이 영역은 ‘문단마다 다른 글꼴’이 아니라 문단 나눔을 쓰지 않습니다.\n"
                         "‘영역 지정’에서 이 영역의 글꼴 단위를 ‘문단마다 다른 글꼴’로 바꾸면 쓸 수 있습니다.")
        self.edit.setReadOnly(reading)
        self.confirm_btn.setToolTip("뒤에서 다시 읽는 중인 영역입니다" if reading else
                                    "확정 전 아이콘 이름을 원문에 넣고, 원문을 ‘사람이 확인’으로 저장합니다 (Ctrl+Enter)")
        self._icon_tools()
        for kind in self.nav_btns:
            if kind != "prev_bad":
                self.nav_btns[kind].setEnabled(self._target(kind) is not None)
        # 확정 버튼 둘(◀◀ 확정 → 이전 문제 · 이 영역 확정 → 다음 문제): 이 영역의 아이콘이 모두 끝나야 켜진다.
        # 이전·다음 문제 영역이 없으면 ‘이 영역 확정’ (확정하고 이 영역에 머문다)
        pb = self.nav_btns["prev_bad"]
        pb.setText(cs.prev_text)
        pb.setEnabled(cs.enabled)
        self.confirm_btn.setText(cs.next_text)
        self.confirm_btn.setEnabled(cs.enabled)
        pb.setVisible(cs.show_prev)  # 앞·뒤 문제가 모두 없으면 같은 일을 하는 아래 단추는 숨긴다
        if cs.blocking and ok:
            why = "이 영역에 이름 없는·위치 못 찾은 아이콘이 있습니다. 아이콘을 모두 정한 뒤 확정하세요"
            pb.setToolTip(why)
            self.confirm_btn.setToolTip(why)
        else:
            pb.setToolTip("이 영역을 확정하고 앞쪽에서 고칠 것·볼 것(사전과 비슷한 모양으로 채운 아이콘 이름 포함)이 있는 영역으로")

    def _icon_tools(self) -> None:
        self.mag_where.setText(self._where(self._cur_entry()) or ("아이콘이 없습니다" if not self._entries else ""))
        reg = self._region()
        if reg is not None and self._eff_status(reg) == "reading":  # 뒤에서 다시 읽는 중: 같은 파일을 쓰므로 잠근다
            for b in (self.save_btn, self.add_btn, self.del_btn, self.merge_btn, self.restore_btn, self.sentence_btn):
                b.setEnabled(False)
            for b in (getattr(self, "absorb_btn", None), getattr(self, "overlap_btn", None)):
                if b is not None:
                    b.setEnabled(False)
            return
        cur = self._cur_entry()
        t = card_icons.icon_tools(self._entries, self._selected(), cur, self._cur_occ, self.view.new is not None,
                                  self._region())
        self.save_btn.setEnabled(t.save)
        self.add_btn.setEnabled(t.add)
        self.del_btn.setEnabled(t.delete)
        self.merge_btn.setEnabled(t.merge)
        self.merge_btn.setText(t.merge_text)
        self.restore_btn.setEnabled(t.restore)
        tis = self._sentence_tis() if self._region_mode == "sentence" else []
        anchor = self._entries[0]["occ"] if self._entries else None
        kept = None
        if tis and anchor:
            try:
                kept = service.sentence_kept(self.project_dir, anchor, tis)
            except Exception:  # noqa: BLE001 - 표시만
                log.debug("카드 보기: 넘어간 오류", exc_info=True)
                kept = None
        whole = bool(self.keep_btn.isChecked())
        self.sentence_btn.setEnabled(kept is not None and not whole)
        self.sentence_btn.setText(SENTENCE_UNDO_TEXT if kept and not whole
                                  else SENTENCE_TEXT)
        self.sentence_btn.setToolTip("고른 아이콘이 든 문장(문단)만 원본 그대로 둡니다. 다른 문장은 한글화합니다.\n"
                                     "영역 설정이 ‘문단마다 글꼴 지정’인 영역에서만 쓸 수 있습니다.")
        box = self.view.new or self._place.get("box")
        cur_occ = (cur or {}).get("occ", "")
        try:
            self._overlaps = service.overlapping_icons(self._place.get("marks") or [], box, exclude=cur_occ) \
                if box and self._place else []
        except Exception:  # noqa: BLE001
            log.debug("카드 보기: 넘어간 오류", exc_info=True)
            self._overlaps = []
        n = len(self._overlaps)
        self.overlap_btn.setText(f"겹친 아이콘 {n}개 흡수" if n > 1 else "겹친 아이콘 흡수")
        self.overlap_btn.setVisible(bool(n))
        host_label = "옆 아이콘"
        if self._run_host:
            hm = next((m for m in self._place.get("marks") or [] if m.get("occ") == self._run_host), None)
            hx = next((x for x in self._entries if x["occ"] == self._run_host), None)
            nm = (hx or {}).get("name") or (hm or {}).get("name") or ""
            host_label = f"[[{nm}]]" if nm else "옆 아이콘"
        self.absorb_btn.setText(f"{host_label}에 포함됨")
        self.absorb_btn.setVisible(bool(self._run_host))

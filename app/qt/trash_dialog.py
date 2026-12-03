"""휴지통 (0M): 지운 프로젝트·게임·그룹·파일·작업 결과를 원래 자리로 되살린다 (service.list_trash·restore_trash)."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from app import service
from app.qt.dialogs import fit_to_screen, grey_note, make_primary, page_title, show_problem

log = logging.getLogger(__name__)
ROLE = Qt.ItemDataRole.UserRole


class TrashDialog(QDialog):
    """휴지통 목록과 ‘되살리기’. run_idle(fn): 뒤에서 지우던 스레드를 멈춘 뒤 fn()을 부르는 함수 (없으면 바로).
    되살린 것이 있으면 restored(목록)에 남기고, 닫은 뒤 부른 쪽이 목록을 새로 그린다."""

    def __init__(self, root: Path | str, parent=None, run_idle=None, on_restored=None):
        super().__init__(parent)
        self.root = Path(root)
        self.run_idle = run_idle or (lambda fn: fn())
        self.on_restored = on_restored  # 되살릴 때마다 부름 (뒤에서 지우기를 기다려 창을 닫은 뒤에 끝나도 홈 목록이 바뀌게)
        self.restored: list[dict] = []
        self._waiting = False  # 뒤에서 지우기가 멈추기를 기다리는 중 (두 번 누르지 않게)
        self.setWindowTitle("휴지통")
        fit_to_screen(self, 860, 520, maximize_below=0)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["지운 것", "종류", "지운 때", "상태"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(lambda *_a: self._sync())
        self.tree.itemDoubleClicked.connect(lambda *_a: self.restore_selected())
        self.restore_btn = QPushButton("되살리기")
        self.restore_btn.setObjectName("trash.restore")
        make_primary(self.restore_btn)
        self.restore_btn.clicked.connect(self.restore_selected)
        close = QPushButton("닫기")
        close.setObjectName("trash.close")
        close.clicked.connect(self.reject)
        btns = QHBoxLayout()
        btns.addStretch(1)
        btns.addWidget(self.restore_btn)  # Windows 표준: 주 단추 | 닫기 (오른쪽 정렬)
        btns.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addWidget(page_title("휴지통", 14))
        lay.addWidget(grey_note("지운 것은 데이터 폴더의 휴지통(.trash)에 남습니다. 고른 것을 원래 자리로 되돌립니다. "
                                "그룹·파일은 들어갈 프로젝트·그룹이 있어야 되살릴 수 있습니다."))
        self.result_label = grey_note("")
        self.result_label.setVisible(False)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.result_label)
        lay.addLayout(btns)
        self.refresh()

    def refresh(self) -> None:
        self.tree.clear()
        try:
            entries = service.list_trash(self.root)
        except OSError as e:
            log.debug("휴지통 목록을 읽지 못함", exc_info=True)
            entries = []
            show_problem(self, "휴지통을 읽지 못했습니다", str(e))
        for e in entries:
            it = QTreeWidgetItem([e["title"], e["kind_label"], e["deleted_at"],
                                  "되살릴 수 있음" if e["restorable"] else e["why"]])
            it.setData(0, ROLE, e)
            it.setToolTip(0, e["original"] or e["name"])
            it.setToolTip(3, it.text(3))
            if not e["restorable"]:
                for c in range(4):
                    it.setForeground(c, Qt.GlobalColor.gray)
            self.tree.addTopLevelItem(it)
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._sync()

    def _entry(self) -> dict | None:
        it = self.tree.currentItem()
        return it.data(0, ROLE) if it is not None else None

    def _sync(self) -> None:
        e = self._entry()
        ok = bool(e and e["restorable"]) and not self._waiting
        self.restore_btn.setEnabled(ok)
        self.restore_btn.setToolTip("고른 것을 원래 자리로 되돌립니다" if ok else
                                    (e["why"] if e else "먼저 목록에서 되살릴 것을 고르세요"))

    def restore_selected(self) -> None:
        e = self._entry()
        if not e or not e["restorable"] or self._waiting:
            return
        self._waiting = True
        self._sync()
        self.run_idle(lambda: self._restore(e))

    def _restore(self, e: dict) -> None:
        self._waiting = False
        try:
            r = service.restore_trash(e["path"])
        except (OSError, ValueError) as ex:
            show_problem(self if self.isVisible() else self.parentWidget(), "되살리지 못했습니다", str(ex),
                         "그 폴더의 엑셀·PDF가 열려 있으면 닫고 다시 하세요.")
            self._refresh_alive()
            return
        self.restored.append(r)
        if self.on_restored is not None:
            self.on_restored(r)
        try:
            self.result_label.setText(f"‘{r['title']}’을(를) 되살렸습니다. {r['note']}".strip())
            self.result_label.setVisible(True)
        except RuntimeError:  # 기다리는 동안 창이 지워짐
            return
        self._refresh_alive()

    def _refresh_alive(self) -> None:
        try:
            self.refresh()
        except RuntimeError:  # 기다리는 동안 창이 지워짐
            pass

"""2차 화면: 추출 → 원문 확인 → 아이콘 이름 → ‘추출 완료’(용어집 검증) → 용어집 가져오기 → 번역·검수 엑셀.

긴 작업은 worker.Job으로 작업 스레드에서 돌린다. 엔진이 사람에게 물을 일(needs_confirmation 등)은
결과 상태로 돌려주므로, 여기서 확인 창을 띄우고 ‘계속’이면 다시 부른다 (PRD 6장).
"""

from __future__ import annotations

import functools
import datetime as _dt
import re
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QMessageBox
from app import service
from app.qt import worker
from app.qt.dialogs import ask_choice, show_error, show_problem
from app.qt.step_common import _ask_list, _fail_as, state_label, usd
from app.qt.extract_dialog import ExtractDialog

def _needs_attention(c: dict) -> bool:
    """사람이 보고 판단할 칸 (아직 읽지 않은 칸은 뺀다): 확실하지 않음·결론 못 냄·아이콘 고침 확인 필요."""
    from app.qt.step_common import ICON_REVIEW_LABEL

    return c["label"] != "읽지 않음" and (c["uncertain"] or c["label"] in ("결론 못 냄", ICON_REVIEW_LABEL))


# ================================================================ 흐름 (프로젝트 화면의 버튼)
class StepActions:
    """프로젝트 화면 버튼이 부르는 2단계 흐름. page: ProjectPage (project_dir, ov, refresh)."""

    def __init__(self, page):
        self.page = page
        self.resume_timer: QTimer | None = None
        self.resume_pdir: Path | None = None  # 자동 이어 하기를 예약한 프로젝트
        self.resume_when = ""  # 예약 시각 글 (YYYY-MM-DD HH:MM:SS)
        self.extract_engine: str | None = None  # 마지막 ① 글자 추출에서 고른 로그인 방식
        self._cost0: tuple[Path, float] | None = None  # 작업을 시작할 때의 (프로젝트, API 누적 금액)

    @property
    def pdir(self) -> Path:
        return self.page.project_dir

    # ---- 알림 한 줄 (0B 단계 카드 안)
    def _note(self, text: str, button: str | None = None, fn=None) -> None:
        """남는 알림은 창 대신 0B의 알림 한 줄에 (프로젝트 화면이 아니면 상태 줄)."""
        if hasattr(self.page, "notify"):
            self.page.notify(text, button, fn)
        elif getattr(self.page, "win", None) is not None:
            self.page.win.statusBar().showMessage(text)

    # ---- API 키로 쓴 비용 (구독·로컬이면 늘어나지 않으므로 아무것도 보이지 않는다)
    def _cost_start(self) -> None:
        """작업을 시작할 때의 누적 금액을 기억한다 (_cost_note가 이번 몫을 잰다)."""
        self._cost0 = (Path(self.pdir), service.api_cost(self.pdir)["spent_usd"])

    def _cost_note(self) -> str:
        """‘이번 API 사용료 약 $0.12’ (쓴 것이 없으면 빈 글)."""
        if self._cost0 is None:
            return ""
        pdir, before = self._cost0
        self._cost0 = None
        spent = service.api_cost(pdir)["spent_usd"] - before
        return f"이번 API 사용료 약 {usd(spent)}" if spent > 0 else ""

    def _budget_stop(self, r, retry) -> bool:
        """예산에 닿아 멈췄으면 올리고 이어 할지 묻는다 (물었으면 True). retry: 이어서 할 일."""
        if not service.is_budget_stop(getattr(r, "reason", "")):
            return False
        c = service.api_cost(self.pdir)
        if ask_choice(self.page, "프로젝트 예산에 닿았습니다",
                      f"정해 둔 API 예산 {usd(c['budget_usd'] or 0)}에 닿아 멈췄습니다 (지금까지 약 {usd(c['spent_usd'])}).",
                      [("예산 바꾸고 이어 하기…", "accept"), ("닫기", "reject")], default=1,
                      informative="끝낸 부분은 저장했습니다. 예산을 올리거나 없애면 남은 것부터 이어서 합니다.") != 0:
            return True
        if self.page.edit_budget():
            c = service.api_cost(self.pdir)
            if c["budget_usd"] is None or c["budget_usd"] > c["spent_usd"]:
                retry()
        return True

    # ---- 끝나면 다음 창 자동 열기
    def _same_project(self, pdir: Path | None) -> bool:
        try:
            return pdir is None or (self.pdir is not None and Path(self.pdir) == Path(pdir))
        except RuntimeError:  # 지워진 화면
            return False

    def _reading_in_background(self) -> bool:
        """② 원문 확인 창이 닫힌 뒤에도 뒤에서 다시 읽는 중인가."""
        old = getattr(self, "_sc_dlg", None)
        try:
            return old is not None and bool(old.reading)
        except RuntimeError:  # 지워진 창
            return False

    def reread_count(self) -> int:
        """② 원문 확인이 뒤에서 다시 읽는 영역 수 (없으면 0)."""
        old = getattr(self, "_sc_dlg", None)
        try:
            return len(old.reading) if old is not None else 0
        except RuntimeError:  # 지워진 창
            return 0

    def cancel_reread(self) -> None:
        old = getattr(self, "_sc_dlg", None)
        try:
            if old is not None:
                old.cancel_reread()
        except RuntimeError:  # 지워진 창
            pass

    def _may_auto_open(self, key: str, pdir: Path | None) -> bool:
        """다음 창을 자동으로 열어도 되나: 그 단계의 설정이 켜져 있고, 같은 프로젝트이고, 한도 자동 이어 하기를 기다리는
        중이 아니고, ② 원문 확인이 뒤에서 읽는 중이 아닐 때. (그 작업의 실패 여부는 부르는 쪽이 먼저 본다)"""
        if not service.auto_open_enabled(key) or not self._same_project(pdir):
            return False
        if self.resume_timer is not None and self.resume_timer.isActive():
            return False
        return not self._reading_in_background()

    def _auto_open(self, key: str, pdir: Path | None, fn) -> bool:
        """조건이 맞으면 fn을 한 박자 뒤에 부른다 (진행 창이 닫히는 콜백 안에서 새 모달을 열지 않으려고). 불렀으면 True."""
        if not self._may_auto_open(key, pdir):
            return False

        def go():
            try:
                if self._may_auto_open(key, pdir):  # 그사이 바뀌었으면 열지 않는다
                    fn()
            except RuntimeError:  # 지워진 화면
                return
        QTimer.singleShot(0, go)
        return True

    def _engine(self) -> str | None:
        eng = service.get_settings().engine
        if not service.engine_status()[eng]:
            show_error(self.page, "AI에 연결할 수 없습니다", service.engine_status()["message"],
                       "‘파일 > 로그인 방식’에서 로그인하거나 다른 방식을 고른 뒤 다시 하세요.")
            return None
        return eng

    def _text_engine(self) -> str | None:
        """③ 용어 후보·④ 번역에 쓸 엔진 (설정의 번역 엔진). 로컬이면 Claude 로그인 없이도 된다."""
        eng = service.translate_engine()
        if eng not in ("local", "gemini"):
            return self._engine()
        st = service.translate_engine_status()
        if not st["ok"]:
            if eng == "gemini":
                show_error(self.page, "Gemini 번역 엔진을 쓸 수 없습니다", st["message"],
                           "설정의 ‘번역 엔진’에서 Gemini API 키를 넣고 저장하세요.")
            else:
                show_error(self.page, "로컬 번역 엔진을 쓸 수 없습니다", st["message"],
                           "설정의 ‘번역 엔진’에서 ‘연결 시험’을 누르고 모델을 고르세요.")
            return None
        return eng

    # ---- 추출
    def ask_scope(self, what: str) -> list | None | bool:
        """전체로 할지 고른 항목만 할지 묻는다. 전체면 그리드에서 ‘전체’를 고른다.
        돌려줌: None(전체) | 파일 폴더 목록(고른 항목) | False(취소)."""
        from app.qt.dialogs import ask_choice

        label, dirs = self.page.scope()
        if dirs is None:
            return None
        r = ask_choice(self.page, what, f"{what}을(를) 어디에 할까요?",
                       [("전체", "accept"), (f"고른 항목만 ({label})", "accept"), ("취소", "reject")], default=0)
        if r == 0:
            self.page.select_all()
            return None
        if r == 1:
            return dirs
        return False

    def extract_summary(self) -> str:
        """읽을 범위를 ‘파일 N개 = 카드 M장’으로 보여 준다. 이미지 한 장을 배열로 자르면 파일 수보다 카드가 많다."""
        fs = self.page.scoped_files()
        cards = sum(f.get("included", 0) for f in fs)
        left = sum(max(0, f.get("included", 0) - f.get("extracted", 0)) for f in fs)
        return (f"읽을 곳: 파일 {len(fs)}개 = 카드 {cards}장 (아직 안 읽은 카드 {left}장)\n"
                "카드는 PDF의 쪽, 또는 배열(가로×세로)로 자른 이미지 한 칸입니다.")

    def extract(self):
        files = self.ask_scope("글자 추출")
        if files is False:
            return
        dlg = ExtractDialog([], self.page, self.page.ov.get("card_limit"), self.extract_summary(),
                            service.extract_estimate(self.pdir, files))
        if not dlg.exec():
            return
        service.set_card_limit(self.pdir, dlg.card_limit())
        _group, mode, engine = dlg.choice()
        self._run_extract(files, mode, engine)

    def _run_extract(self, files, mode, engine):
        self.extract_engine = engine  # 원문 확인의 ‘이 칸 다시 읽기’도 같은 방식으로
        pdir = Path(self.pdir)  # 끝났을 때 같은 프로젝트인지 보려고 기억한다
        self._cost_start()
        job = worker.Job(service.extract_project, self.pdir, None, mode=mode, engine=engine, files=files)
        worker.run_with_dialog(self.page, "글자 추출", job,
                               lambda r: self._extract_done(r, (files, mode, engine), pdir),
                               _fail_as(self.page, "글자 추출을 끝내지 못했습니다"))

    def _sync_resume_indicator(self) -> None:
        """예약이 있는 동안 창 아래 상태 줄에 늘 보이는 ‘자동 이어 하기 예약 HH:MM [예약 취소]’ (알림 줄이 바뀌어도 남는다)."""
        win = getattr(self.page, "win", None)
        fn = getattr(win, "show_resume_indicator", None)
        if fn is not None:
            fn(f"자동 이어 하기 예약 {self.resume_when[11:16]}" if self.resume_pdir is not None else "", self.cancel_resume)

    def _schedule_resume(self, when: str, ms: int, args, pdir: Path | None = None) -> None:
        """한도로 멈춘 추출을 when(시각 글) 뒤에 자동으로 이어 하도록 예약한다. 예약한 프로젝트(pdir: 추출을 시작한 곳)를 기억한다."""
        self.cancel_resume(notify=False)
        self.resume_pdir = Path(pdir if pdir is not None else self.pdir)
        self.resume_when = when
        self.resume_timer = QTimer(self.page)
        self.resume_timer.setSingleShot(True)
        self.resume_timer.timeout.connect(lambda: self._resume_extract(args))
        self.resume_timer.start(ms)
        self._note(f"추출을 {when} 이후 자동으로 이어 합니다 (앱을 끄면 예약은 사라집니다). 그 사이 열어 둔 창이 있으면 "
                   "닫을 때까지 미룹니다", "예약 취소", self.cancel_resume)
        self._sync_resume_indicator()

    def cancel_resume(self, notify: bool = True) -> None:
        """예약한 자동 이어 하기를 멈춘다 (예약 취소 단추 · 프로젝트를 바꾸거나 홈으로 갈 때)."""
        t = self.resume_timer
        self.resume_timer = None
        was = self.resume_pdir is not None
        self.resume_pdir = None
        self._sync_resume_indicator()
        if t is not None:
            try:
                t.stop()
                t.deleteLater()
            except RuntimeError:  # 지워진 화면
                pass
        if notify and was:
            msg = "자동으로 이어 하기 예약을 취소했습니다. ‘① 글자 추출’을 누르면 남은 카드부터 이어서 읽습니다"
            win = getattr(self.page, "win", None)
            if getattr(self.page, "project_dir", None) is None and win is not None:
                win.statusBar().showMessage(msg)  # 홈: 알림 줄이 안 보인다
            else:
                self._note(msg)

    def _resume_extract(self, args):
        """한도로 멈춘 추출을 자동으로 이어 한다. 원문 확인 같은 창이 열려 있으면 닫힐 때까지 미룬다: 그 창에서 고치는
        쪽을 추출(두 번째 확인)이 함께 쓰지 않게, 그리고 열린 창 뒤에서 진행률 창이 뜨지 않게.
        예약한 프로젝트가 지금 열려 있지 않으면 하지 않는다."""
        from PySide6.QtWidgets import QApplication

        try:
            cur = self.pdir
        except RuntimeError:  # 지워진 화면
            return
        if self.resume_pdir is None or cur is None or Path(cur) != self.resume_pdir:
            self.cancel_resume()
            return
        if QApplication.activeModalWidget() is not None:
            self.resume_timer.start(30_000)
            self._note("열린 창을 닫으면 추출을 자동으로 이어 합니다", "예약 취소", self.cancel_resume)
            return
        self.resume_timer = None
        self.resume_pdir = None
        self._sync_resume_indicator()
        self._run_extract(*args)

    def _extract_done(self, r, args, pdir: Path | None = None):
        """pdir: 추출을 시작할 때의 프로젝트 (다르게 바뀌었으면 다음 창을 자동으로 열지 않는다)."""
        self.page.refresh()
        cost = self._cost_note()
        if r.state != "done" and self._budget_stop(r, lambda: self._run_extract(*args)):
            return
        lines = [f"{f['file']}: {state_label(f['state'])} — 읽음 {f['done']}장, 남음 {f['remaining']}장, 실패 {f['failed']}장"
                 + (f", 두 번 확인 같음 {f['recheck'][0]}·다름 {f['recheck'][1]}" if f.get("recheck") else "")
                 + (f"·늦어서 못 함 {f['recheck_slow']}" if f.get("recheck_slow") else "")
                 for f in r.files]
        if cost:
            lines.append(cost)
        if r.state == "done":
            n_check = sum(1 for g in self.page.ov["groups"] for f in g["files"]
                          for c in service.extracted_cells(f["dir"]) if _needs_attention(c))
            failed = sum(f.get("failed", 0) for f in r.files)
            left = sum(f.get("remaining", 0) for f in r.files)
            slow = sum(f.get("recheck_slow") or 0 for f in r.files)
            if not failed and not left and not slow:  # 문제 없이 다 읽음: 창 대신 알림 한 줄 (조건이 맞으면 ② 원문 확인도 바로 연다)
                summary = (f"글자 추출 끝: 파일 {len(r.files)}개를 다 읽었습니다 · "
                           + (f"확인할 칸 {n_check}개" if n_check else "확인할 칸 없음") + (f" · {cost}" if cost else ""))
                if not self._same_project(pdir):
                    return
                if self._auto_open("auto_open_source_check", pdir, lambda: self.source_check(chime=False)):
                    self._note(summary + " — ‘② 원문 확인’을 엽니다")
                else:
                    self._note(summary, "② 원문 확인 열기", self.source_check)
                return
            box = QMessageBox(self.page)
            box.setWindowTitle("추출 끝")
            box.setText("\n".join(lines)
                        + (f"\n\n확인할 칸 {n_check}개 — ‘② 원문 확인’에서 이미지와 비교해 고치세요."
                           if n_check else "\n\n확인할 칸이 없습니다.")
                        + ("\n\n실패한 카드나 남은 카드가 있습니다. ‘① 글자 추출’을 다시 누르면 이어서 읽습니다." if failed or left else "")
                        + (f"\n\nAI 서버가 늦어 두 번째 확인을 하지 못한 칸이 {slow}개 있습니다. 첫 읽기 그대로이니 이미지와 "
                           "비교해 주세요. 나중에 ‘① 글자 추출’을 다시 누르면 그 칸만 다시 읽습니다." if slow else ""))
            openb = box.addButton("② 원문 확인 열기", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is openb:
                self.source_check()
            return
        if r.state == "paused" and r.retry_after:
            when = _dt.datetime.strptime(r.retry_after, "%Y-%m-%d %H:%M:%S")
            if _ask_list(self.page, "추출 멈춤", f"{r.reason}", lines,
                         f"{r.retry_after} 이후 이어 할 수 있습니다. 앱을 켜 둔 채 그때 자동으로 이어 할까요?"):
                ms = max(0, int((when - _dt.datetime.now()).total_seconds() * 1000)) + 60_000
                self._schedule_resume(r.retry_after, ms, args, pdir)
            return
        if r.state == "cancelled":
            QMessageBox.information(self.page, "글자 추출을 멈췄습니다",
                                    "읽은 카드는 저장했습니다. ‘① 글자 추출’을 다시 누르면 남은 카드부터 이어서 읽습니다.\n\n"
                                    + "\n".join(lines))
            return
        show_problem(self.page, f"글자 추출을 끝내지 못했습니다 ({state_label(r.state)})", r.reason or "",
                     retry_after=r.retry_after, detail="\n".join(lines))

    # ---- ② 원문 확인 (아이콘 정의 + 원문 확인 한 창)
    def source_check(self, focus_key: str | None = None, focus_label: str | None = None,
                     chime: bool = True):
        """② 원문 확인. 창을 열기 전에 아이콘 찾기 결과를 원문에 맞춘다 (없으면 게임 전체를 찾고, 있으면 원문이 바뀐
        칸만 다시 찾는다). 찾지 못해도 창은 연다. 범위는 늘 이 프로젝트의 모든 파일 (목록 창에서 파일로 거른다).
        focus_key: 처음 보일 파일 키 (용어집 만들기에서 남은 항목을 고치러 왔을 때). focus_label은 예전 이름 (안 씀).
        chime=False: 추출 뒤 저절로 열림 — 추출이 끝날 때 이미 소리를 냈으므로 아이콘 찾기는 소리 없이."""
        mine = [f for g in self.page.ov.get("groups", []) for f in g["files"]]
        if not mine:
            return
        try:  # 같은 게임의 다른 프로젝트 파일도 보인다 (아이콘·용어집은 게임 단위)
            files = service.check_files(self.pdir)
        except Exception:  # noqa: BLE001 - 못 읽으면 이 프로젝트 파일만
            files = [{"dir": f["dir"], "key": f["key"], "mine": True} for f in mine]
        focus = None
        if focus_key:
            f = next((f for f in mine if f["key"] == focus_key), None)
            focus = (str(f["dir"]), None) if f else None
        eng = self.extract_engine or service.get_settings().engine
        # 이름을 AI에게 묻지 않는 설정이면 연결과 상관없이 번호 이름을 넣는다
        ok = bool(service.engine_status().get(eng)) or not service.get_settings().icon_ai_names
        job = worker.Job(service.ensure_icon_scan, self.pdir, engine=eng, suggest=ok, with_progress=False,
                         chime=chime)
        worker.run_with_dialog(self.page, "아이콘 찾는 중", job,
                               lambda r: self._open_source_check(files, focus, eng, r),
                               lambda m: self._open_source_check(files, focus, eng, {"state": "failed", "note": m}),
                               cancellable=False)

    def _open_source_check(self, files: list[dict], focus, engine, scan: dict):
        from app.qt.source_check import SourceCheckDialog

        all_dirs = [str(f["dir"]) for f in files]  # 다른 프로젝트 파일도 그 프로젝트로 다시 지운다
        if scan.get("state") == "failed":
            show_problem(self.page, "아이콘을 찾지 못했습니다", scan.get("note") or "",
                         "원문 확인은 할 수 있습니다. 아이콘은 창의 ‘아이콘 다시 찾기’로 다시 찾을 수 있습니다.")
        elif scan.get("note"):
            self._note(scan["note"])
        # 지난번 창이 아직 뒤에서 다시 읽는 중이면 그 창을 다시 연다 (읽는 중 표시·줄이 이어지게)
        old = getattr(self, "_sc_dlg", None)
        try:
            reuse = old is not None and bool(old.reading) and Path(old.project_dir) == Path(self.pdir)
        except RuntimeError:  # 지워진 창
            reuse = False
        if reuse:
            dlg = old
            dlg.refresh()
            if focus:
                dlg.focus_on(focus)
        else:
            try:
                scope = self.page.scope()  # 목록에서 고른 그룹·파일: 처음 거르기 (전체면 모두)
            except Exception:  # noqa: BLE001
                scope = None
            dlg = SourceCheckDialog(self.pdir, files, self.page, engine=engine, focus=focus, scope=scope)
        self._sc_dlg = dlg
        dlg.on_idle = None
        sc_pdir = Path(self.pdir)

        def go_glossary():
            """2A의 ‘닫고 ③ 용어집으로’: 닫은 뒤 처리(새로 고침·다시 지우기)를 마친 다음에 연다 (그사이 다른 프로젝트를
            열었으면 열지 않는다)."""
            try:
                if self._same_project(sc_pdir):
                    self.glossary()
            except RuntimeError:  # 지워진 화면
                return
        dlg.go_next_requested = False
        dlg.exec()
        go_next = bool(dlg.go_next_requested)
        dlg.go_next_requested = False
        self.page.refresh()
        # 원문이 바뀐 파일 중 이미 글자를 지운 파일은 다시 지운다 (이 프로젝트 파일만, 아직 확인하지 않은 칸이 있는
        # 파일은 확인한 뒤에). 다시 읽는 중이면 다 읽은 뒤에
        pdir = Path(self.pdir)  # 다 읽은 뒤에 지울 때 그사이 다른 프로젝트를 열었으면 지우지 않는다

        def erase(after=None, on_none=None, **kw) -> bool:
            if Path(self.pdir) != pdir:
                if on_none is not None:
                    on_none()
                return False
            return self._erase_stale(all_dirs, self._changed_cells(files), after, on_none=on_none, **kw)
        if dlg.reading:
            def idle():
                dlg.on_idle = None
                if Path(self.pdir) == pdir:
                    self.page.refresh()
                # 다시 읽기의 끝 소리는 여기서: 이어서 지울 파일이 있으면 다 지운 뒤에 (다 읽지 못했으면 내지 않는다)
                since, ok = getattr(dlg, "reread_since", None), getattr(dlg, "reread_ok", True)

                def nothing_left():
                    if ok and since is not None:
                        worker.chime_all_done(since, getattr(dlg, "_reread_job", None))

                def resume():
                    self._glossary_after_reread(ok)
                if not erase(resume if self._glossary_waits(pdir) else None, chime=ok, since=since,
                             on_none=nothing_left):
                    resume()
            dlg.on_idle = idle
            if go_next:  # 다시 읽기는 뒤에서 계속: 지우기는 다 읽은 뒤에 하므로 ③을 먼저 연다
                go_glossary()
            return
        nxt = go_glossary if go_next else None
        if self._glossary_waits(pdir):  # 기다리던 다시 읽기가 이 창이 열린 사이 끝났다 (그때는 on_idle이 없었다)
            if go_next:
                self.glossary_wait = None
            else:
                nxt = functools.partial(self._glossary_after_reread, getattr(dlg, "reread_ok", True))
        if not erase(nxt) and nxt is not None:
            nxt()  # 다시 지우는 일이 없었으면 바로 (있으면 그 작업이 끝난 뒤에 go_glossary가 불린다)

    @staticmethod
    def _changed_cells(files: list[dict]) -> list[dict]:
        """아이콘이 바뀌어 아직 확인(다시 읽기·사람이 확정)이 남은 칸."""
        out = []
        for f in files:
            out += [{"file_dir": f["dir"], "page": c["page"], "region": c["region"]}
                    for c in service.extracted_cells(f["dir"]) if c.get("icon_changed")]
        return out

    def _erase_stale(self, dirs: list[str], cells: list[dict] | None = None, after=None,
                     chime: bool = True, since: float | None = None, on_none=None) -> bool:
        """② 원문 확인을 닫은 뒤: 이미 글자를 지운 파일 중 원문이 바뀐 쪽이 있고 바뀐 칸이 모두 확인된(두 번 읽어 같음·
        사람이 확인) 파일을 묻지 않고 다시 지운다 (지운 결과가 예전 원문 기준이면 한글 넣기가 어긋난다). 확인이 남은
        파일은 지우지 않고 알린다. 판정은 service.stale_erase_files.
        chime=False·after가 있음(이어서 ③ 용어집): 끝 소리 없이. since: 앞선 다시 읽기를 시작한 시각 (걸린 시간에 넣는다).
        on_none: 다시 지울 파일이 없을 때 부를 함수 (알림 창보다 먼저: 창을 닫을 때까지 소리가 밀리지 않게)."""
        from app.qt import bg_erase

        stale = service.stale_erase_files(dirs, cells or [])
        waiting = [d for d in service.stale_erase_files(dirs) if d not in stale] if cells else []
        if not stale and on_none is not None:
            on_none()
        if waiting:
            QMessageBox.information(self.page, "글자 다시 지우기",
                                    f"아이콘이 바뀐 칸 중 아직 확인하지 않은 칸이 있어 파일 {len(waiting)}개는 다시 지우지 "
                                    "않았습니다.\n② 원문 확인에서 그 칸을 확정하면 ⑥ 한글 넣기가 다시 지웁니다.")
        if not stale:
            return False
        job = worker.Job(service.erase_game_files, self.pdir, stale, chime=chime and after is None)
        job.since = since
        fail = _fail_as(self.page, "글자를 다시 지우지 못했습니다")

        def done(r):
            try:
                self._erase_stale_done(r)
            finally:
                if after is not None:
                    after()

        def failed(m):
            try:
                fail(m)
            finally:
                if after is not None:
                    after()

        def cancelled():
            if self.glossary_wait is not None:  # 기다리던 ③도 하지 않는다 (남겨 두면 다음 다시 읽기 뒤에 저절로 열린다)
                self.glossary_wait = None
                self._note("글자 다시 지우기를 취소해 ③ 용어집을 이어서 하지 않았습니다", "③ 용어집", self.glossary)
        job.signals.cancelled.connect(cancelled)
        bg_erase.run_exclusive(self.page, f"원문이 바뀐 파일 {len(stale)}개 글자 다시 지우는 중", job, done, failed)
        return True

    def _erase_stale_done(self, r):
        self.page.refresh()
        lines = [f"{f['file']}: {state_label(f['state'])}" + (f" — {f['pages']}쪽" if "pages" in f else
                                                             f" — {f.get('reason', '')}") for f in r.files]
        if r.state in ("done", "skipped"):
            QMessageBox.information(self.page, "글자 다시 지우기",
                                    "② 원문 확인에서 바뀐 칸이 있어, 이미 지웠던 파일을 다시 지웠습니다.\n\n" + "\n".join(lines))
        else:
            show_problem(self.page, f"글자를 다시 지우지 못했습니다 ({state_label(r.state)})", r.reason or "",
                         "⑥ 한글 넣기를 누르면 다시 지웁니다.", detail="\n".join(lines))

    # ---- ③ 용어집: 후보가 없으면 만들고, 있으면 확정 창
    def glossary(self):
        """③ 용어집. 용어 후보가 없으면(추출 중이거나 아직 안 만듦) 만들고(끝나면 확정 창), 있으면 바로 확정 창.
        후보를 다시 만들려면 확정 창의 ‘용어 후보 다시 만들기…’."""
        self.glossary_wait = None  # 사람이 직접 열었으면 더 기다리지 않는다
        if self.page.ov.get("status") == "extracting" or service.glossary_review_rows(self.pdir) is None:
            self.finish()
            return
        self.review_glossary()

    glossary_wait: Path | None = None  # 다시 읽기가 끝나면 ③을 이어서 할 프로젝트

    def _glossary_waits(self, pdir: Path) -> bool:
        return self.glossary_wait is not None and Path(self.glossary_wait) == Path(pdir)

    def _wait_for_reread(self) -> bool:
        """② 원문 확인이 뒤에서 다시 읽는 중에 용어 후보를 만들려 함: 곧 풀릴 영역까지 ‘남은 항목’으로 묻지 않게, 다 읽은
        뒤 이어서 할지 묻는다. 지금 만들지 않으면 True."""
        self.glossary_wait = None
        n = self.reread_count()
        src = getattr(getattr(self, "_sc_dlg", None), "project_dir", None)
        if not n or (src is not None and service.game_dir(src) != service.game_dir(self.pdir)):
            return False  # 용어집은 게임 단위: 다른 게임을 읽는 중이면 상관없다
        r = ask_choice(self.page, "원문을 다시 읽는 중", f"② 원문 확인에서 고친 영역 {n}개를 뒤에서 다시 읽는 중입니다.",
                       [("다 읽으면 이어서", "accept"), ("지금 만들기", "destructive"), ("취소", "reject")], default=0,
                       informative="지금 만들면 아직 읽지 않은 영역은 예전 원문으로 용어 후보를 만듭니다.")
        if r == 1:
            return False
        if r == 0:
            if not self.reread_count():  # 묻는 사이 다 읽었다
                return False
            self.glossary_wait = Path(self.pdir)
            self._note(f"영역 {n}개를 다 읽으면 ③ 용어집을 이어서 합니다")
        return True

    def _glossary_after_reread(self, ok: bool) -> None:
        """다시 읽기(와 이어진 다시 지우기)가 끝남: 기다리던 ③을 이어서 한다. 다 읽지 못했거나 다른 창이 열려 있으면
        열지 않고 알림 줄에 단추로 남긴다."""
        from PySide6.QtWidgets import QApplication

        try:
            if self.glossary_wait is None:
                return
            same = self._glossary_waits(self.pdir)
            self.glossary_wait = None
            if not same:
                return
            if not ok:
                self._note("영역을 다 읽지 못해 ③ 용어집을 이어서 하지 않았습니다", "③ 용어집", self.glossary)
            elif QApplication.activeModalWidget() is not None:
                self._note("영역을 다 읽었습니다. ③ 용어집을 이어서 하세요", "③ 용어집", self.glossary)
            else:
                self._note("영역을 다 읽어 ③ 용어집을 이어서 합니다")
                QTimer.singleShot(0, self.glossary)
        except RuntimeError:  # 지워진 화면
            return

    def finish(self, accept: bool = False):
        if not accept and self._wait_for_reread():
            return
        if not accept and self.page.ov.get("status") in ("glossary_confirmed", "translating", "translated"):
            ver = self.page.ov.get("glossary_version")
            r = ask_choice(self.page, "용어집 다시 만들기",
                           f"용어집이 이미 확정되었습니다{f' ({ver}번째 확정본)' if ver else ''}.",
                           [("다시 만들기", "destructive"), ("취소", "reject")], default=1,
                           informative="다시 만들면 상태가 ‘용어집 검증 중’으로 돌아가고, ‘③ 용어집’ 창에서 다시 확정해야 "
                                       "번역·한글 넣기를 할 수 있습니다.\n확정된 용어는 그대로 남고 새 용어만 후보로 나옵니다.")
            if r != 0:
                return
        eng = self._text_engine()
        if eng is None:
            return
        self._cost_start()
        job = worker.Job(service.finish_extraction, self.pdir, accept_issues=accept, engine=eng)
        worker.run_with_dialog(self.page, "용어 후보를 만드는 중 (몇 분 걸릴 수 있음)", job, self._finish_done,
                               _fail_as(self.page, "용어 후보를 만들지 못했습니다"), on_cancelled=self._finish_cancelled)

    def _finish_cancelled(self):
        self.page.refresh()
        cost = self._cost_note()
        self._note("용어 후보 만들기를 멈췄습니다. ‘③ 용어집’을 다시 누르면 이어서 합니다" + (f" · {cost}" if cost else ""))

    def _finish_done(self, r):
        self.page.refresh()
        if r.state == "needs_confirmation":
            if _ask_list(self.page, "용어 후보 만들기 확인", "아래 항목이 남아 있습니다.", r.issues,
                         "그래도 용어 후보를 만들까요? (‘아니요’를 누르면 그 항목을 고치는 창으로 갑니다)"):
                self.finish(accept=True)
            else:
                self._fix_finish_issues(r.issues)
            return
        if r.state == "icons_review":
            QMessageBox.information(self.page, "아이콘 먼저", f"먼저 ‘② 원문 확인’에서 아이콘을 정해야 합니다: {r.reason}\n"
                                    "확정한 뒤 ‘③ 용어집’을 다시 누르세요.")
            self.source_check()
            return
        if self._budget_stop(r, lambda: self.finish(accept=True)):
            return
        if r.state in ("blocked", "paused"):
            show_problem(self.page, f"용어 후보를 만들지 못했습니다 ({state_label(r.state)})", r.reason or "",
                         retry_after=r.retry_after)
            return
        cost = self._cost_note()
        if cost:
            self._note(f"용어 후보를 만들었습니다 · {cost}")
        self.review_glossary()  # 바로 프로그램 안에서 번역을 확인·확정 (엑셀은 그 창에서 따로 내보내기·가져오기)

    def _fix_finish_issues(self, issues: list[str]):
        """용어집 만들기에서 남은 항목을 고치는 곳으로 간다: ‘결론 못 냄’ → ② 원문 확인(그 파일의 첫 칸을 골라),
        영역 템플릿 없음 → 영역 지정, 일부만 읽음·실패한 카드 → ① 글자 추출 (이어서 읽기)."""
        # 항목의 파일 이름은 게임 단위 키 ‘프로젝트/그룹/파일’ (같은 게임의 다른 프로젝트 것일 수도 있다).
        # 원문 확인은 이 프로젝트의 ‘그룹/파일’로 찾으므로 이 프로젝트 것만 고른다
        prefix = f"{self.page.ov['name']}/"
        mine = [f["key"] for g in self.page.ov["groups"] for f in g["files"]]
        other = None
        for it in issues:
            m = (re.match(r"‘결론 못 냄’ 칸 \(원문이 틀렸을 수 있음\): (.+) \d+칸$", it)
                 or re.match(r"아이콘이 바뀐 칸 \(② 원문 확인 필요\): (.+) \d+칸$", it))
            if not m:
                continue
            key = m.group(1)
            key = key[len(prefix):] if key.startswith(prefix) else key
            if key in mine:
                label = "결론 못 냄" if it.startswith("‘결론") else None
                self.source_check(focus_key=key, focus_label=label)
                return
            other = other or (m.group(1), "‘결론 못 냄’" if it.startswith("‘결론") else "아이콘이 바뀐")
        if other:  # 같은 게임의 다른 프로젝트에 있는 칸: 그 프로젝트를 열어 고쳐야 한다
            QMessageBox.information(self.page, "다른 프로젝트의 칸",
                                    f"{other[1]} 칸이 같은 게임의 다른 프로젝트에 있습니다: {other[0]}\n"
                                    "그 프로젝트를 열어 ‘② 원문 확인’에서 고치세요.")
            return
        if any(it.startswith("영역 템플릿이 없어") for it in issues):
            g = next((g for g in self.page.ov["groups"] if g["files"] and not g["has_regions"]), None)
            if g is not None:
                self.page._open_editor(g)  # 영역이 없는 그룹의 영역 지정 창
            else:
                self.page.edit_regions()
            return
        if any(it.startswith(("일부만 읽음", "실패한 카드")) for it in issues):
            ans = QMessageBox.question(self.page, "글자 추출 이어 하기",
                                       "아직 읽지 않았거나 읽지 못한 카드가 있습니다. ‘① 글자 추출’로 이어서 읽을까요?")
            if ans == QMessageBox.StandardButton.Yes:
                self.extract()

    # ---- 용어집 확정 (프로그램 안 표; 엑셀은 그 창에서 따로)
    def review_glossary(self):
        from app.qt.glossary_review import GlossaryReviewDialog

        rows = service.glossary_review_rows(self.pdir)
        if rows is None:
            self.finish()  # 아직 후보가 없다: 만든다 (끝나면 이 창이 열린다)
            return
        dlg = GlossaryReviewDialog(self.pdir, rows, self.page)
        dlg.exec()
        self.page.refresh()
        if dlg.result is not None:  # ‘번역 시작’: 확정한 뒤 ④ 전체 번역(0B-09)과 같은 동작을 이어서
            model = getattr(dlg, "translate_model", "sonnet")  # 3A에서 고른 번역 방식 (늘 보통으로 시작)
            self._glossary_confirmed(dlg.result, then=(lambda: self.translate(model))
                                     if getattr(dlg, "translate_next", False) else None)
        elif getattr(dlg, "rebuild", False):  # ‘용어 후보 다시 만들기…’
            self.finish()

    # ---- 용어집 가져오기 (엑셀)
    def import_glossary(self, path: str | None = None, accept: bool = False):
        if path is None:
            default = str(service.game_dir(self.pdir) / "용어집_검증.xlsx")
            path, _ = QFileDialog.getOpenFileName(self.page, "검증한 용어집 엑셀", default, "Excel (*.xlsx)")
            if not path:
                return
        r = service.import_glossary(self.pdir, path, accept_issues=accept)
        if r.state == "blocked":
            show_problem(self.page, "용어집을 가져오지 못했습니다", "", items=r.blocking + r.issues, todo=
                         "엑셀에서 이 내용을 고치고 저장한 뒤 ‘③ 용어집’ 창의 ‘엑셀에서 가져오기’를 다시 누르세요.")
            return
        if r.state == "needs_confirmation":
            if _ask_list(self.page, "용어집 확인", "아래 항목을 확인하세요.", r.issues, "이대로 확정할까요?"):
                self.import_glossary(path, accept=True)
            return
        self.page.refresh()
        self._glossary_confirmed(r)

    def _glossary_confirmed(self, r, then=None):
        """확정한 뒤: 번역이 바뀐 용어가 있으면 그 용어가 든 칸을 찾아 바뀜 후보로 (F20), 없으면 알린다.
        then: 다 끝나면 이어서 할 일 (‘번역 시작’이면 번역). 바뀐 용어가 없으면 확정 알림 없이 바로 한다."""
        if getattr(r, "changed_detail", None):  # 번역이 바뀐 용어: 그 용어가 든 칸을 찾아 바뀜 후보로 (F20)
            job = worker.Job(service.term_change_candidates, self.pdir, r.changed_detail, with_progress=False,
                             chime=False)  # 중간 단계: 찾은 칸을 보여 주거나 바로 이어서 반영한다
            worker.run_with_dialog(self.page, "바뀐 용어가 든 칸을 찾는 중", job,
                                   lambda rows: self._term_changes(r, rows, then),
                                   _fail_as(self.page, "바뀐 용어가 든 칸을 찾지 못했습니다"), cancellable=False)
            return
        if then is not None:
            then()
            return
        QMessageBox.information(self.page, "용어집 확정",
                                f"게임 용어집 버전 {r.version}, 용어 {r.terms}개."
                                + (f"\n번역이 바뀐 용어: {', '.join(r.changed)}\n‘번역’을 다시 하면 이 용어가 든 칸만 다시 번역합니다."
                                   if r.changed else "\n번역을 시작하거나 이어 할 수 있습니다."))

    def _term_changes(self, r, rows: list[dict], then=None):
        """바뀐 용어가 든 칸을 보여 주고, 고른 칸을 한꺼번에 바꾼 뒤 요약을 알린다. then: 끝나면 이어서 할 일."""
        from app.qt.term_changes import TermChangesDialog

        head = f"게임 용어집 버전 {r.version}, 용어 {r.terms}개.\n번역이 바뀐 용어: {', '.join(r.changed)}"
        redo = "\n‘번역’을 다시 하면 이 용어가 든 칸만 다시 번역합니다."
        prev = getattr(r, "prev_statuses", None) or r.prev_status  # 상태가 바뀐 프로젝트마다 그 전 상태
        if not rows:  # 옛 번역을 쓰는 칸이 없음: 초벌 번역 캐시만 맞추고 (다 맞으면 상태를 되돌림) 알린다
            def done(res):
                self.page.refresh()
                QMessageBox.information(self.page, "용어집 확정", head + "\n옛 번역을 쓰는 칸이 없습니다."
                                        + ("\n다시 번역할 필요가 없습니다." if res.status_restored else redo))
                if then is not None:
                    then()
            job = worker.Job(service.apply_term_changes, self.pdir, [], r.changed_detail, prev_status=prev,
                             with_progress=False, chime=then is None)  # 이어서 할 일(번역)이 있으면 그것이 끝날 때
            worker.run_with_dialog(self.page, "초벌 번역을 새 용어로 맞추는 중", job, done,
                                   _fail_as(self.page, "바뀐 용어를 반영하지 못했습니다"), cancellable=False)
            return
        dlg = TermChangesDialog(self.pdir, r.changed_detail, rows, prev, self.page)
        dlg.chime = then is None
        if not dlg.exec() or dlg.result is None:
            self._note(head + redo)  # 알림은 창 대신 0B 알림 한 줄에
            if then is not None:
                then()
            return
        res = dlg.result
        self.page.refresh()
        self._note(f"바뀐 용어 반영: {res.applied}칸을 바꿨습니다. 검수 엑셀은 그대로이고, 바꾼 번역은 한글 넣기·검수 엑셀 다시 "
                   "만들기에 반영됩니다." + (" 다시 번역할 필요가 없습니다." if res.status_restored else redo))
        if then is not None:
            then()

    # ---- 번역
    def translate(self, model: str | None = None):
        """④ 전체 번역. model: 3A 용어집 창에서 이미 고른 방식 (‘sonnet’ 보통 · ‘opus’ 정밀) — 없으면(0B ④ 단추) 범위와
        방식을 한 창에서 고른다."""
        eng = self._text_engine()
        if eng is None:
            return
        if model is None:
            from app.qt.translate_options import TranslateOptionsDialog

            label, dirs = self.page.scope()
            est = None
            if eng in ("api", "gemini"):  # API 키(Claude·Gemini)로 번역하면 예상액
                whole = service.translate_estimate(self.pdir)
                est = (whole, whole if dirs is None else service.translate_estimate(self.pdir, dirs))
            # 전체뿐이면 방식만 고르는 작은 창
            dlg = TranslateOptionsDialog(self.page, None if dirs is None else label, est)
            if not dlg.exec():
                return
            if dlg.model == "opus":
                from app.qt.step_common import confirm_precise

                if not confirm_precise(self.page):
                    return
            if dirs is not None and not dlg.only_selected:
                self.page.select_all()
            model = dlg.model
        elif self.ask_scope("④ 전체 번역") is False:  # 3A에서 왔고 그룹·파일을 골라 둔 채면 전체/고른 항목을 묻는다
            return
        self._run_translate(model, eng, self.page.scope()[1])

    def _run_translate(self, model, eng, files):
        pdir = Path(self.pdir)
        self._cost_start()
        job = worker.Job(service.translate_project, self.pdir, model=model, engine=eng, files=files)
        worker.run_with_dialog(self.page, "번역", job,
                               lambda r: self._translate_done(r, pdir, lambda: self._run_translate(model, eng, files)),
                               _fail_as(self.page, "번역을 끝내지 못했습니다"))

    def _translate_done(self, r, pdir: Path | None = None, retry=lambda: None):
        """번역이 끝나면 요약을 보인다. 문제가 없고 설정이 켜져 있으면 ‘⑤ 번역 검수’를 바로 연다 (검수 엑셀은 자동으로 만들지
        않는다). pdir: 번역을 시작할 때의 프로젝트."""
        self.page.refresh()
        cost = self._cost_note()
        if r.state != "done" and self._budget_stop(r, retry):
            return
        if r.state == "cancelled":
            QMessageBox.information(self.page, "번역을 멈췄습니다",
                                    "번역한 칸은 저장했습니다. ‘④ 전체 번역’을 다시 누르면 남은 칸부터 이어서 합니다.")
            return
        if r.state != "done":
            show_problem(self.page, f"번역을 끝내지 못했습니다 ({state_label(r.state)})", r.reason or "",
                         retry_after=r.retry_after)
            return
        issues = []
        if r.term_mismatch:
            issues.append(f"용어 불일치 {len(r.term_mismatch)}칸")
        if r.icon_mismatch:
            issues.append(f"아이콘 불일치 {len(r.icon_mismatch)}칸")
        if r.leftover:
            issues.append(f"일본어가 남은 번역 {len(r.leftover)}칸")
        if r.josa_wrong:
            issues.append(f"조사 확인 {len(r.josa_wrong)}칸")
        summary = (f"서로 다른 원문 {r.cells}칸: 이번에 번역 {r.translated}, 용어집으로 바로 {r.from_glossary}, "
                   f"이미 번역됨 {r.cached}." + (f" 조사를 고친 칸 {len(r.josa_fixed)}." if r.josa_fixed else "") + ("\n확인: " + ", ".join(issues) if issues else "")
                   + (f"\n{r.excel_note}" if getattr(r, "excel_note", "") else "") + (f"\n{cost}" if cost else ""))
        if not issues and not getattr(r, "excel_note", ""):  # 문제 없이 끝남: 창 대신 알림 한 줄 (조건이 맞으면 ⑤ 번역 검수도 바로 연다)
            if not self._same_project(pdir):
                return
            line = summary.replace("\n", " ")
            if self._auto_open("auto_open_review", pdir, self.review_translation):
                self._note("번역 끝: " + line + " — ‘⑤ 번역 검수’를 엽니다")
            else:
                self._note("번역 끝: " + line, "⑤ 번역 검수 열기", self.review_translation)
            return
        box = QMessageBox(self.page)
        box.setWindowTitle("④ 전체 번역")
        box.setText(summary + "\n\n번역을 마쳤습니다. ‘⑤ 번역 검수’에서 칸마다 확인하세요. "
                    "엑셀은 다른 사람에게 검수를 맡길 때 씁니다.")
        openb = box.addButton("번역 검수 열기", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is openb:
            self.review_translation()

    # ---- ⑤ 번역 검수
    def review_translation(self):
        """번역 검수 창. 목록에서 고른 그룹·파일이 있으면 범위를 그것으로 미리 고른다."""
        from app.qt.review import TranslationReviewDialog

        sel = self.page._selected()
        preset = (sel[0], sel[1]["dir"]) if sel and sel[0] in ("group", "file") else None
        pdir = Path(self.pdir)  # 검수 창이 열려 있는 동안 다른 프로젝트로 옮겼는지 보려고 기억한다
        dlg = TranslationReviewDialog(self.pdir, self.page, preset)
        dlg.exec()
        msg = dlg.closing_message()
        self.page.refresh()
        if msg:
            self._note(msg)
        if dlg.resolved_all:  # 고칠 칸을 모두 처리하고 닫음: 이어서 ⑥ 한글 넣기 (0B의 ⑥ 단추를 누른 것과 같음)
            b = self.page.step_buttons.get("compose")
            if b is not None and b.isEnabled() and self._same_project(pdir) \
                    and service.auto_open_enabled("auto_open_fonts"):
                b.click()
            elif b is not None and b.isEnabled() and self._same_project(pdir):
                self._note((msg + " " if msg else "") + "검수를 마쳤습니다.", "⑥ 한글 넣기", b.click)

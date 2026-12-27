"""카드 보기(2B)의 저장 명령 (Qt 없음: 화면 없이 시험한다).

아이콘을 ‘아이콘 아님’으로·합치기·되돌리기·흡수·자리 저장·추가·이름 적기·문장 원본 그대로 같은, service를 부르는 일만
한다. 묻는 창·오류 알림·다시 그리기는 화면(CardViewer)이 한다. 실패하면 service의 예외를 그대로 올린다.
"""

from __future__ import annotations

import logging
from pathlib import Path

from app import service
from app.qt.card_nav import nk as _nk

log = logging.getLogger(__name__)

GONE = ("not_icon", "absorbed")


class CardCommands:
    """한 프로젝트의 카드 보기 명령. svc: service 모듈 (시험에서 가짜로 바꾼다)."""

    def __init__(self, project_dir: Path | str, svc=None):
        self.project_dir = project_dir
        self.svc = svc or service
        self.before_change = lambda: None  # 아이콘·이름을 바꾸기 직전에 부른다 (카드 보기가 ‘초기화’할 상태를 보관해 돌려준다)

    # ------------------------------------------------------------ 확정된 아이콘 열기
    def open_entries(self, entries: list[dict], all_entries: list[dict]) -> dict[str, str]:
        """확정된 아이콘은 [[?]] 자리로 연 뒤 자리 id를 돌려준다 (그 영역 토큰 수는 그대로). all_entries: 그 영역의 아이콘."""
        self.before_change()
        anchor = all_entries[0]["occ"] if all_entries else None
        out = {}
        for e in entries:
            if e["state"] == "ok" and e.get("ti") is not None and anchor:
                out[e["occ"]] = self.svc.reopen_icon(self.project_dir, anchor, int(e["ti"]))["occ"]
            else:
                out[e["occ"]] = e["occ"]
        return out

    # ------------------------------------------------------------ 아이콘 조작
    def set_not_icon(self, selected: list[dict], all_entries: list[dict]) -> None:
        ids = self.open_entries(selected, all_entries)
        for e in selected:
            self.svc.set_icon_not_icon(self.project_dir, ids[e["occ"]])

    def merge(self, host: str, others: list[str], all_entries: list[dict]) -> None:
        by = {e["occ"]: e for e in all_entries}
        ids = self.open_entries([by[host]] + [by[o] for o in others], all_entries)
        self.svc.absorb_icon_run(self.project_dir, ids[host], [ids[o] for o in others])

    def restore(self, selected: list[dict]) -> None:
        self.before_change()
        for e in selected:
            self.svc.restore_icon(self.project_dir, e["occ"])

    def absorb(self, host: str, occs: list[str]) -> None:
        self.before_change()
        self.svc.absorb_icon_run(self.project_dir, host, list(occs))

    def set_box(self, occ: str, box) -> dict:
        """아이콘 자리 저장. 돌려줌 service.set_icon_box 결과 (run_unfound·order_conflict·boxed_number 등)."""
        self.before_change()
        return self.svc.set_icon_box(self.project_dir, occ, box)

    def box_problem(self, occ: str, box) -> str:
        """상자 크기 검사 글 (없으면 ""). 검사하지 못해도 저장은 되므로 ""."""
        try:
            return self.svc.icon_box_problem(self.project_dir, occ, box) or ""
        except Exception:  # noqa: BLE001 - 검사는 없어도 된다
            log.debug("카드 보기: 상자 검사를 건너뜀", exc_info=True)
            return ""

    def swap(self, occ: str, other: str) -> None:
        self.before_change()
        self.svc.swap_icon_boxes(self.project_dir, occ, other)

    def add_box(self, reg: dict, all_entries: list[dict], cur_occ: str | None, box) -> dict:
        """원문에 없던 아이콘 넣기. 돌려줌 {"occ", "line", ...}."""
        self.before_change()
        if all_entries:
            return self.svc.add_icon_box(self.project_dir, cur_occ or all_entries[0]["occ"], box)
        return self.svc.add_icon_box_region(self.project_dir, reg["file_dir"], reg["page"], reg["region"], box)

    def toggle_sentence(self, anchor: str, tis: list[int]) -> bool:
        """그 문장들을 원본 그대로 두기 ↔ 다시 한글화. 돌려줌: 이제 원본 그대로이면 True."""
        self.before_change()
        keep = not self.svc.sentence_kept(self.project_dir, anchor, tis)
        self.svc.keep_sentence_original(self.project_dir, anchor, tis, keep)
        return keep

    # ------------------------------------------------------------ 이름 적기
    @staticmethod
    def name_targets(e: dict, flat_icons: list[dict], same_shape: bool) -> list[dict]:
        """이름을 적을 아이콘: e, 그리고 같은 모양 모두 적용이면 같은 모양의 이름 없음(또는 같은 이름) 아이콘."""
        targets = [e]
        if same_shape and e.get("shape"):
            for x in flat_icons:
                if x["occ"] != e["occ"] and x.get("shape") == e["shape"] and x["state"] in ("unnamed", "named") \
                        and (x["state"] == "unnamed" or x["name"] == e["name"]):
                    targets.append(x)
        return targets

    def resolve_name(self, e: dict, name: str, targets: list[dict]) -> tuple[str, list[str]]:
        """적은 이름을 사전과 견준다. 돌려줌 (쓸 이름, 알림 글들). 견주지 못하면 적은 이름 그대로."""
        try:
            rn = self.svc.resolve_icon_name(self.project_dir, e["group"], name,
                                            exclude_groups=[x["group"] for x in targets])
        except Exception:  # noqa: BLE001 - 견주지 못하면 적은 이름 그대로
            log.debug("카드 보기: 이름을 견주지 못함", exc_info=True)
            return name, []
        notes = []
        if rn["renamed"]:
            notes.append(f"‘{name}’은(는) 그림이 다른 아이콘의 이름이라 ‘{rn['name']}’(으)로 적음")
        elif rn["same_as"] and rn["same_as"] != name:
            notes.append(f"같은 아이콘의 이름 ‘{rn['same_as']}’(으)로 적음")
        return rn["name"], notes

    @staticmethod
    def name_rows(targets: list[dict], name: str) -> list[dict]:
        """service.stage_icon_names에 넘길 줄. 이름이 비면 지우기."""
        return [{"group": x["group"], "clear": True} if not name else {"group": x["group"], "name": name}
                for x in targets]

    def stage_names(self, rows: list[dict]) -> None:
        undo = self.before_change()
        self.svc.stage_icon_names(self.project_dir, rows, undo=undo)

    # ------------------------------------------------------------ 확정
    def confirm(self, key: tuple, edits: dict) -> dict:
        """영역 하나 확정 (service.confirm_regions). 돌려줌에 이 영역이 다시 읽기·남은 아이콘 쪽에 들었는지를 더한다:
        {"in_reread": bool, "in_still": bool}."""
        r = self.svc.confirm_regions(self.project_dir, [tuple(key)], edits)
        if r.get("state") == "confirmed":
            nk = _nk(key)
            r["in_reread"] = any(_nk((c["file_dir"], c["page"], c["region"])) == nk for c in r.get("reread") or [])
            r["in_still"] = any(_nk(k) == nk for k in r.get("still") or [])
        return r

"""카드 보기(2B)의 아이콘·확정 규칙 (Qt 없음: 화면 없이 시험한다).

아이콘 항목(entry)은 service.icon_place가 주는 {"occ", "ti", "line", "state", "name", "image", "blocking", ...}.
state: ok(확정) · staged(확정 전) · unnamed(이름 없음) · lost(위치 못 찾음) · not_icon(아이콘 아님) · absorbed(옆 아이콘에 포함).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ICON_TOKEN_RE = re.compile(r"\[\[([^\[\]]*)\]\]")
GONE = ("not_icon", "absorbed")  # 되돌리기로만 다시 살리는 상태

PREV_CONFIRM_TEXT = "◀◀ 확정 → 이전 문제"
NEXT_CONFIRM_TEXT = "이 영역 확정 → 다음 문제"
CONFIRM_ONLY_TEXT = "이 영역 확정"


def strip_boxed(text: str, cell: dict) -> str:
    """다시 읽은 글에서 아이콘 그림에 든 옆 숫자를 뺀다 (확정할 때 원문에서 빼는 숫자: 아이콘의 strip).
    그대로 원문 칸에 넣으면 확정 때 숫자가 원문과 아이콘에 두 번 들어갔다."""
    for e in cell.get("icons") or []:
        st, name = e.get("strip"), e.get("name")
        if not st or not name or not st.get("text"):
            continue
        num, tok = re.escape(str(st["text"])), re.escape(f"[[{name}]]")
        num = rf"(?:<(b|i|c\d+)>{num}</\1>|{num})"  # 굵게 읽은 숫자 ‘<b>3</b>’은 태그째
        pat = rf"{num}[ 　]*(?={tok})" if st.get("side", "before") == "before" else rf"(?<={tok})[ 　]*{num}"
        text = re.sub(pat, "", text, count=1)
    return text


def merge_plan(selected: list[dict], cur_occ: str | None) -> tuple[str | None, list[str]]:
    """여러 아이콘을 하나로 합칠 때 (남길 아이콘, 합쳐질 아이콘들). 남길 것은 그림이 있는 것 중 지금 고른 것(없으면 첫째)."""
    if len(selected) < 2:
        return None, []
    boxed = [e["occ"] for e in selected if e["state"] != "lost" and e.get("image")]
    host = cur_occ if cur_occ in boxed else (boxed[0] if boxed else None)
    return host, [e["occ"] for e in selected if e["occ"] != host] if host else []


def sentence_tis(selected: list[dict], current: dict | None) -> list[int]:
    """‘이 문장만 원본 그대로’가 볼 아이콘 자리 번호들 (고른 아이콘들, 없으면 지금 아이콘)."""
    sel = selected or ([current] if current else [])
    return [e["ti"] for e in sel if e.get("ti") is not None]


def where_parts(source, e: dict | None) -> tuple[str, str]:
    """아이콘이 원문 어디에 있나: (‘3번 줄’, ‘■を得る’ — 이 아이콘은 ■, 같은 줄의 다른 아이콘은 □). 모르면 ("", "")."""
    if not e or not isinstance(source, str):
        return "", ""
    lines = source.split("\n")
    li = int(e.get("line") or 0) - 1
    if not 0 <= li < len(lines):
        return "", ""
    before = sum(len(ICON_TOKEN_RE.findall(ln)) for ln in lines[:li])
    k = int(e.get("ti", -1)) - before
    n = iter(range(10_000))
    snippet = ICON_TOKEN_RE.sub(lambda _m: "■" if next(n) == k else "□", lines[li]).strip()
    if len(snippet) > 18:
        snippet = snippet[:17] + "…"
    return f"{li + 1}번 줄", snippet


def box_owner(place: dict, entries: list[dict], e: dict, box) -> dict | None:
    """방금 잡은 상자가 고른 아이콘의 예상 자리 밖이고 다른 ‘위치 못 찾음·이름 없음’ 아이콘의 예상 자리 안이면 그 아이콘.
    (1쪽: 아래 아이콘 줄의 [[?]]를 고른 채 위 글 줄의 동전을 잡아 저장해, 동전이 아래 줄 자리로 들어갔다)"""
    if not place:
        return None
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

    def inside(b) -> bool:
        return bool(b) and b[0] <= cx <= b[2] and b[1] <= cy <= b[3]
    own = place.get("guess") or place.get("box")  # 예상 자리, 자리가 있던 아이콘은 지금 자리
    if own is not None and place.get("guess"):
        # 예상 자리는 짐작이다 (1.33.0부터 아이콘 크기 근처로 좁음): 조금 벗어난 진짜 자리를 옆 [[?]]의 것으로 묻지 않게
        # 가운데 기준 1.5배로 넓혀 본다 (다른 줄의 아이콘을 잡은 경우는 여전히 밖이다)
        mx, my = (own[2] - own[0]) * 0.25, (own[3] - own[1]) * 0.25
        own = (own[0] - mx, own[1] - my, own[2] + mx, own[3] + my)
    if own is None or inside(own):  # 제 자리·예상 자리 안이면 그대로 (자리를 조금 고쳐 잡음)
        return None
    by_occ = {x["occ"]: x for x in entries}
    cands = [m for m in place.get("marks") or []
             if m.get("guess") and m.get("occ") and m["occ"] != e["occ"] and inside(m.get("box"))
             and (by_occ.get(m["occ"]) or {}).get("state") in ("lost", "unnamed")]
    if not cands:
        return None
    best = min(cands, key=lambda m: abs((m["box"][0] + m["box"][2]) / 2 - cx) + abs((m["box"][1] + m["box"][3]) / 2 - cy))
    return by_occ[best["occ"]]


@dataclass
class ConfirmState:
    """확정 단추 둘(◀◀ 확정 → 이전 문제 · 이 영역 확정 → 다음 문제)의 모양."""
    ok: bool  # 영역이 있고 다시 읽는 중이 아님 (다시 읽기·원본 그대로 단추도 이것)
    enabled: bool  # 확정 단추를 누를 수 있음 (아이콘이 모두 끝남)
    blocking: bool  # 이름 없는·위치 못 찾은 아이콘이 남음
    prev_text: str
    next_text: str

    @property
    def show_prev(self) -> bool:
        """앞·뒤 문제가 모두 없으면 두 단추가 모두 ‘이 영역 확정’이 된다: 같은 일을 하는 아래 단추는 숨긴다."""
        return self.prev_text != self.next_text


def confirm_state(reg: dict | None, reading: bool, rereading: bool, has_prev: bool, has_next: bool) -> ConfirmState:
    """reading: 이 영역을 뒤에서 다시 읽는 중, rereading: 이 창에서 다시 읽는 중,
    has_prev·has_next: 앞·뒤에 문제 영역이 있음 (없으면 ‘이 영역 확정’: 확정하고 머문다)."""
    ok = reg is not None and not reading and not rereading
    blocking = reg is not None and any(e.get("blocking") for e in reg.get("icons") or [])
    return ConfirmState(ok, ok and not blocking, blocking,
                        PREV_CONFIRM_TEXT if has_prev else CONFIRM_ONLY_TEXT,
                        NEXT_CONFIRM_TEXT if has_next else CONFIRM_ONLY_TEXT)


@dataclass
class IconTools:
    """고른 아이콘 조작 단추들."""
    save: bool  # 이 자리로 저장
    add: bool  # 아이콘 추가
    delete: bool  # 아이콘 아님
    merge: bool
    merge_text: str
    restore: bool  # 되돌리기


def icon_tools(entries: list[dict], selected: list[dict], current: dict | None, cur_occ: str | None,
               has_new_box: bool, reg: dict | None) -> IconTools:
    """has_new_box: 그림에 새 상자를 그렸음. 아이콘이 하나도 없어도 글 영역이면 새 아이콘을 넣을 수 있다."""
    can_add = bool(entries) or (reg is not None and reg.get("kind") == "text" and isinstance(reg.get("source"), str))
    host, others = merge_plan(selected, cur_occ)
    return IconTools(
        save=has_new_box and current is not None,
        add=has_new_box and can_add,
        delete=any(e["state"] not in GONE for e in selected),
        merge=bool(host and others),
        merge_text=f"합치기 ({len(others) + 1}개)" if host and others else "합치기",
        restore=any(e["state"] in GONE for e in selected),
    )

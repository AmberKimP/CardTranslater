"""카드 보기(2B)의 영역 목록·순서·이동 (Qt 없음: 화면 없이 시험한다).

목록은 원문 확인 목록 창이 주는 카드 [{"key": (파일 폴더, 쪽), "regions": [{"key", "region", "status", ...}]}].
영역 열쇠는 (파일 폴더, 쪽, 영역) — 경로 표기가 달라도 같게 보도록 nk로 비교한다.
"""

from __future__ import annotations

import os

# 이동 종류 -> 갈 곳이 없을 때 알릴 말 (CardViewer가 보여 준다)
NO_TARGET = {"prev": "다른 영역이 없습니다", "next": "다른 영역이 없습니다",
             "next_card": "다음 카드가 없습니다", "prev_card_bad": "앞쪽에 문제 카드가 없습니다",
             "next_card_bad": "뒤쪽에 문제 카드가 없습니다"}


def nk(key) -> tuple:
    """영역·카드 열쇠를 비교하기 좋게 (경로 표기 차이를 없앤다)."""
    key = tuple(key)
    return (os.path.normcase(os.path.abspath(str(key[0]))),) + key[1:]


def is_problem(r: dict) -> bool:
    """고칠 것·볼 것인 영역. 확정 전만으로는 문제가 아니다 (사전과 비슷한 모양으로 채운 아이콘 이름은 region_status가 ‘볼 것’으로 만든다:
    원문 확인 목록과 같은 기준)."""
    return r["status"] in ("fix", "check")


class CardNav:
    """카드·영역 목록과 그 안에서 옮겨 다니기."""

    def __init__(self) -> None:
        self.cards: list[dict] = []
        self.flat: list[tuple[dict, dict]] = []  # (카드, 영역) 화면 순서
        self.by_key: dict = {}  # nk(영역 열쇠) -> (카드, 영역)
        self.reading: set = set()  # 뒤에서 다시 읽는 중인 영역 (nk)

    def set_rows(self, cards: list[dict], reading=()) -> None:
        self.cards = list(cards)
        self.flat = [(c, r) for c in self.cards for r in c["regions"]]
        self.by_key = {nk(r["key"]): (c, r) for c, r in self.flat}
        self.reading = {nk(k) for k in reading}

    # ---- 찾기
    def eff_status(self, r: dict) -> str:
        """보일 상태: 다시 읽는 중이면 "reading"."""
        return "reading" if nk(r["key"]) in self.reading else r["status"]

    def region(self, key) -> dict | None:
        hit = self.by_key.get(nk(key)) if key is not None else None
        return hit[1] if hit else None

    def card(self, key) -> dict | None:
        hit = self.by_key.get(nk(key)) if key is not None else None
        return hit[0] if hit else None

    def index(self, key) -> int | None:
        k = nk(key) if key is not None else None
        return next((i for i, (_c, r) in enumerate(self.flat) if nk(r["key"]) == k), None)

    def order(self) -> list:
        """지금 목록의 영역 열쇠 순서 (확정하기 전에 적어 두었다가 after_confirm에 준다)."""
        return [r["key"] for _c, r in self.flat]

    def initial_key(self, start: tuple) -> tuple | None:
        """창을 열 때 보일 영역: start = (파일 폴더, 쪽[, 영역]). 영역을 주지 않으면 그 카드의 첫 문제 영역(없으면 첫 영역),
        카드가 목록에 없으면 목록의 첫 영역."""
        fd, page = start[0], start[1]
        card = next((c for c in self.cards if nk(c["key"]) == nk((fd, page))), None)
        if card is None:
            return self.flat[0][1]["key"] if self.flat else None
        if len(start) > 2:
            r = next((r for r in card["regions"] if r["region"] == start[2]), None)
            if r is not None:
                return r["key"]
        r = next((r for r in card["regions"] if is_problem(r)), None) or card["regions"][0]
        return r["key"]

    # ---- 옮기기
    def neighbor(self, key, step: int, only_problem: bool, wrap: bool = False) -> tuple | None:
        i = self.index(key)
        n = len(self.flat)
        if i is None or not n:
            return None
        cand = list(range(i + 1, n) if step > 0 else range(i - 1, -1, -1))
        if wrap:
            cand += list(range(0, i)) if step > 0 else list(range(n - 1, i, -1))
        for j in cand:
            r = self.flat[j][1]
            if not only_problem or is_problem(r):
                return r["key"]
        return None

    def target(self, key, kind: str) -> tuple | None:
        """이동 단추·단축키가 갈 영역 (없으면 None). kind는 NO_TARGET의 열쇠와 prev_bad."""
        if key is None:
            return None
        # 이전·다음 영역은 끝에서 돌아간다 (첫 영역의 ◀ 이전 영역 = 마지막 영역): 끝에서 버튼이 꺼져 있었다
        if kind == "prev":
            return self.neighbor(key, -1, False, wrap=True)
        if kind == "next":
            return self.neighbor(key, +1, False, wrap=True)
        if kind == "prev_bad":
            return self.neighbor(key, -1, True)
        if kind == "next_card":
            card = self.card(key)
            i = self.index(key)
            if card is None or i is None:
                return None
            for _c, r in self.flat[i + 1:]:
                if nk(r["key"])[:2] != nk(card["key"]):
                    first = next((x for x in next(c for c in self.cards if nk(c["key"]) == nk(r["key"])[:2])
                                  ["regions"] if is_problem(x)), None)
                    return (first or r)["key"]
        if kind in ("prev_card_bad", "next_card_bad"):
            card = self.card(key)
            idx = next((i for i, c in enumerate(self.cards) if card is not None and nk(c["key"]) == nk(card["key"])),
                       None)
            if idx is None:
                return None
            order = self.cards[idx + 1:] if kind == "next_card_bad" else self.cards[idx - 1::-1] if idx else []
            for c in order:
                first = next((x for x in c["regions"] if is_problem(x)), None)
                if first is not None:
                    return first["key"]
        return None

    def after_confirm(self, cur, order: list, step: int, wrap: bool):
        """확정한 뒤 갈 영역: 확정 전 순서(order)에서 cur 다음(step 방향)의 문제 영역 중 지금 목록에 있는 첫 영역.
        목록 창이 ‘문제만’이면 문제를 다 고친 카드는 목록에서 빠져 cur를 찾지 못했다: 그때 첫 카드의 첫 영역(3쪽 본문)으로
        가던 문제. 문제 영역이 없으면 cur (목록에서 빠졌으면 cur 다음의 아무 영역, 그것도 없으면 cur)."""
        keys = [nk(k) for k in order]
        i = keys.index(nk(cur)) if cur is not None and nk(cur) in keys else -1
        if i < 0:  # 예전 순서에도 없음: 지금 목록 기준
            return self.neighbor(cur, step, only_problem=True, wrap=wrap) or cur
        n = len(order)
        if step > 0:
            rng = list(range(i + 1, n)) + (list(range(0, i)) if wrap else [])
        else:
            rng = list(range(i - 1, -1, -1)) + (list(range(n - 1, i, -1)) if wrap else [])
        for j in rng:
            hit = self.by_key.get(keys[j])
            if hit is not None and is_problem(hit[1]):
                return hit[1]["key"]
        if nk(cur) in self.by_key:
            return cur
        for j in rng:  # cur가 목록에서 빠짐: 순서상 가까운, 아직 목록에 있는 영역
            if keys[j] in self.by_key:
                return self.by_key[keys[j]][1]["key"]
        return cur

"""같은 파일·같은 영역의 카드끼리 견줘 서식을 하나로 맞춘다 (한글 넣기 전에 지우기 메타의 사본을 고친다).

카드 한 장만 보면 흔들리는 두 가지를 다룬다.
- 굵기: 획 두께로 잰 값이 줄마다 0.10~0.14로 흔들려, 같은 글씨인데 몇 카드·몇 줄만 굵게 나왔다.
- 기울임: 글자 읽기가 어떤 카드에는 <i>를 붙이고 어떤 카드에는 안 붙여, 같은 글씨가 카드마다 달랐다.
카드마다 정말 다른 줄은 그대로 둔다: 획이 뚜렷이 다른 굵기, 원본에서 잰 기울기가 다른 글.
"""

from __future__ import annotations

import re

import numpy as np

from app.erase_text import split_bold_lines

EVEN_MIN_PAGES = 3  # 이만큼의 쪽에 있어야 견준다
EVEN_STROKE = 1.35  # 획 두께(굵기 × 글자 높이)가 다수 줄과 이 배 안이면 같은 굵기 (같은 글씨의 흔들림 1.3까지, 정말 굵은 글씨 1.45부터)
EVEN_MARKED = 1.1  # 원문에 굵다고 표시된 줄과 획 두께가 이 배 안이면 같은 굵기 (같은 부제목끼리 1.04까지)
EVEN_MIN_SIZE = 0.6 # 다수 줄 글자 높이의 이 배보다 작은 줄은 다른 글씨로 본다 (높은 획이 없는 짧은 줄은 0.65까지 낮게 재진다)
EVEN_NEAR_SIZE = 0.2  # 글자 높이가 이만큼 안이면 비슷한 크기
EVEN_BAND_SIZE = 0.1  # 띠 위 라벨끼리는 이만큼 안이어야 같은 라벨
EVEN_BAND_SHARE = 1 / 3  # 색 띠 위 밝은 글씨는 띠 색이 번져 실제보다 가늘게 재진다: 이만큼만 굵게 재져도 굵은 글씨
ITALIC_MIN_SLANT = 6.0  # 원본 글자가 오른쪽으로 이 각도(도) 넘게 기울어야 기울임 (똑바른 글은 ±3도, 기울임은 9~13도)
ITALIC_NEAR = 4.0  # 기울임으로 읽은 카드들의 기울기와 이 각도 안

_ITALIC = re.compile(r"<i>.*?</i>", re.S)
_TOKENS = re.compile(r"\[\[[^\[\]]*\]\]|</?(?:b|i|c\d+)>")


def italic_of(source) -> str:
    """원문의 <i>: "all"(글 전체) | "some"(일부) | "none"(없음) | ""(글이 없음)."""
    if not isinstance(source, str) or not _TOKENS.sub("", source).strip():
        return ""
    if "<i>" not in source:
        return "none"
    return "some" if re.search(r"\w", _TOKENS.sub("", _ITALIC.sub("", source))) else "all"


def even_across_cards(metas: dict) -> dict:
    """{쪽: 메타}의 굵기·기울임을 맞춘 사본. 고칠 것이 없으면 metas 그대로."""
    by: dict[str, dict[int, dict]] = {}
    for p, m in metas.items():
        for reg in m.get("regions") or []:
            by.setdefault(reg["name"], {})[p] = reg
    new: dict[tuple, dict] = {}  # (쪽, 영역) -> 고친 text_layout
    for name, regs in by.items():
        if len(regs) < EVEN_MIN_PAGES:
            continue
        for p, flips in _even_bold(regs).items():
            lay = regs[p]["text_layout"]
            new[p, name] = {**lay, "lines": [{**ln, "bold": flips[i], "even_bold": flips[i]} if i in flips else ln
                                             for i, ln in enumerate(lay["lines"])]}
        for p in _missing_italic(regs):
            new[p, name] = {**new.get((p, name), regs[p]["text_layout"]), "even_italic": True}
    if not new:
        return metas
    return {p: {**m, "regions": [{**r, "text_layout": new[p, r["name"]]} if (p, r["name"]) in new else r
                                 for r in m.get("regions") or []]} if any(q == p for q, _ in new) else m
            for p, m in metas.items()}


def settle_bold(lines: list[dict]) -> None:
    """한글 넣기가 쓸 줄 굵기: 카드 안에서 다시 고른 뒤(split_bold_lines), 카드끼리 맞춘 줄은 맞춘 값으로."""
    split_bold_lines(lines)
    for ln in lines:
        if "even_bold" in ln:
            ln["bold"] = ln["even_bold"]


# ---------------------------------------------------------------- 굵기
def _even_bold(regs: dict[int, dict]) -> dict[int, dict[int, bool]]:
    """{쪽: 영역 메타} -> {쪽: {줄 번호: 맞춘 굵기}} (바꿀 줄만)."""
    groups: dict[str, list[dict]] = {}
    for p, reg in regs.items():
        rows = [(i, dict(ln)) for i, ln in enumerate((reg.get("text_layout") or {}).get("lines") or [])
                if not ln.get("keep") and (ln.get("glyph_h_pt") or 0) >= 2.5 and (ln.get("weight") or 0) > 0]
        split_bold_lines([ln for _, ln in rows])  # 한글 넣기가 실제로 쓸 굵기로 견준다
        head = True
        for i, ln in rows:
            # 테두리·띠 글자, 첫 줄(제목 줄일 수 있다), 나머지 줄은 서로 다른 글씨일 수 있어 따로 견준다
            kind = "band" if ln.get("stroke_color") else ("head" if head else "body")
            head = head and kind == "band"
            groups.setdefault(kind, []).append(
                {"page": p, "i": i, "band": kind == "band", "bold": bool(ln.get("bold")),
                 "src": bool(ln.get("bold_src")), "slant": ln.get("slant"), "gh": float(ln["glyph_h_pt"]),
                 "cy": float(ln.get("cy_pt") or 0), "t": float(ln["weight"]) * float(ln["glyph_h_pt"])})
    out: dict[int, dict[int, bool]] = {}
    for kind, rows in groups.items():
        share = EVEN_BAND_SHARE if kind == "band" else 0.5  # 반반이면 보통 글씨
        n_bold = sum(r["bold"] for r in rows)
        if len({r["page"] for r in rows}) < EVEN_MIN_PAGES or n_bold in (0, len(rows)):
            continue
        # 띠 글자는 딱 1/3이어도 굵은 쪽 (세 장 중 한 장만 굵게 재진 이름표를 보통으로 바꾸지 않게)
        to = n_bold > share * len(rows) or (kind == "band" and n_bold == share * len(rows))
        ref = [r for r in rows if r["bold"] == to]
        for r in rows:
            # 원문의 <b> 표시로 정한 줄은 다른 카드를 따라 뒤집지 않는다
            if r["bold"] != to and not r["src"] and (_same_as_bold(r, rows, share) if to else _same_as_regular(r, ref, rows, share)):
                out.setdefault(r["page"], {})[r["i"]] = to
    for rows in groups.values():
        for r in rows:
            if not r["src"] and _marked_bold(r, rows):
                out.setdefault(r["page"], {}).pop(r["i"], None)
                if not r["bold"]:
                    out[r["page"]][r["i"]] = True
    return {p: flips for p, flips in out.items() if flips}


def _marked_bold(r: dict, rows: list[dict]) -> bool:
    """원문 읽기가 굵다고 표시한 다른 카드의 같은 자리 줄과 획 두께가 같은가. 굵은 기울임 부제목은 카드마다 <b>가 빠지기도 하고,
    아래로 내려온 획(g·p)이 있으면 글자 높이가 크게 재져 가늘게 나온다. 획 두께는 고르다.
    표시 하나는 잘못 읽은 것일 수 있어, 그 자리에서 굵게 잡힌 쪽이 여럿이고 보통 굵기라는 표시가 없을 때만.
    곧은 글씨에는 쓰지 않는다: 본문은 표시 하나와 잘못 잰 두 쪽만으로 모든 카드가 굵어질 수 있다."""
    if not r["bold"] and (r["slant"] or 0) < ITALIC_MIN_SLANT:
        return False
    like = [o for o in rows if abs(o["cy"] - r["cy"]) <= 0.5 * r["gh"] and max(o["t"], r["t"]) <= EVEN_MARKED * min(o["t"], r["t"])
            and (o["slant"] is None or r["slant"] is None or (o["slant"] >= ITALIC_MIN_SLANT) == (r["slant"] >= ITALIC_MIN_SLANT))]
    return (any(o["src"] and o["bold"] and (o["slant"] or 0) >= ITALIC_MIN_SLANT for o in like) and not any(o["src"] and not o["bold"] for o in like)
            and len({o["page"] for o in like if o["bold"]}) >= EVEN_MIN_PAGES)


def _mostly_bold(rows: list[dict], share: float) -> bool:
    bold = [o for o in rows if o["bold"]]
    return len({o["page"] for o in bold}) >= EVEN_MIN_PAGES and len(bold) > share * len(rows)


def _near_size(r: dict, rows: list[dict], within: float) -> list[dict]:
    return [o for o in rows if abs(o["gh"] - r["gh"]) <= within * r["gh"]]


def _same_as_regular(r: dict, ref: list[dict], rows: list[dict], share: float) -> bool:
    """굵게 잡힌 줄의 획이 보통 줄들보다 두껍지 않다 (낮게 잰 글자 높이 때문에 굵게 잡힌 줄도 획 두께는 같다).
    여러 쪽의 같은 자리·같은 크기에서 늘 굵은 줄은 다른 글씨다 (한 영역에 다른 종류의 카드가 섞인 파일의 제목)."""
    if _mostly_bold([o for o in _near_size(r, rows, EVEN_NEAR_SIZE) if abs(o["cy"] - r["cy"]) <= 0.5 * r["gh"]], share):
        return False
    return (r["gh"] >= EVEN_MIN_SIZE * float(np.median([o["gh"] for o in ref]))
            and r["t"] <= EVEN_STROKE * float(np.median([o["t"] for o in ref])))


def _same_as_bold(r: dict, rows: list[dict], share: float) -> bool:
    """비슷한 크기의 줄이 여러 쪽에서 굵고, 이 줄의 획도 그만큼 두껍다. 띠 글자(라벨)는 크기가 거의 같은 것만 견준다
    (같은 라벨은 크기가 고르고, 자리는 카드 배치에 따라 달라진다)."""
    near = _near_size(r, rows, EVEN_BAND_SIZE if r["band"] else EVEN_NEAR_SIZE)
    return (_mostly_bold(near, share)
            and r["t"] * EVEN_STROKE >= float(np.median([o["t"] for o in near if o["bold"]])))


# ---------------------------------------------------------------- 기울임
def _slant(reg: dict) -> float | None:
    """지우기가 잰 그 칸 글 줄들의 기울기 가운데 값 (도). 띠 글자와 짧은 줄은 뺀다."""
    v = [ln["slant"] for ln in (reg.get("text_layout") or {}).get("lines") or []
         if ln.get("slant") is not None and not ln.get("keep") and not ln.get("stroke_color")]
    return float(np.median(v)) if v else None


def _missing_italic(regs: dict[int, dict]) -> list[int]:
    """원문에 <i>가 없지만, 글 전체를 기울임으로 읽은 같은 영역의 다른 카드들과 똑같이 기울어 있는 쪽."""
    read = {p: (reg.get("text_layout") or {}).get("italic_src") for p, reg in regs.items()}
    slants = {p: _slant(reg) for p, reg in regs.items()}
    known = [slants[p] for p in regs if read[p] == "all" and slants[p] is not None]
    if len(known) < 2:
        return []
    mid = float(np.median(known))
    if mid < ITALIC_MIN_SLANT:
        return []
    return [p for p in regs if read[p] == "none" and slants[p] is not None
            and slants[p] >= ITALIC_MIN_SLANT and abs(slants[p] - mid) <= ITALIC_NEAR]

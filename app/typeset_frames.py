"""낱말을 감싼 네모 테두리(카드에 남긴다)에 한글 낱말을 맞추기 위한 계산 (그리지 않는다).

테두리 속 원문 낱말은 원문 줄의 글자 폭으로 어림해 찾고, 그 번역은 용어집으로 찾는다. 어순으로 짐작하지 않는다:
엉뚱한 낱말이 테두리에 들어가는 것보다 ‘네모 테두리 확인’으로 알리는 것이 낫다.
"""

from __future__ import annotations

import re

from app.josa import _DOUBLED, TERM_JOSA, is_hangul
from app.typeset_layout import ICON_RE, TAG_RE, close_tags_per_line, strip_tags

FRAME_IOU = 0.4  # 어림한 낱말 자리와 테두리가 이만큼 겹쳐야 그 낱말 (겹친 폭 / 합친 폭)
FRAME_PAD = 1.6  # 테두리는 낱말보다 글자 높이의 이 배까지만 넓다 (더 넓으면 낱말 하나를 감싼 것이 아니다)
FRAME_GAP = 0.2  # 테두리와 옆 글 사이 (글자 높이 대비)
FRAME_GAP_SPACE = 0.35  # 번역에서 그 자리를 띄웠으면

_EMPTY_TAG = re.compile(r"<(\w+)></\1>")
_MANUAL_GAP = re.compile(r"\S[ \t　]{2,}\S")
_OPEN, _CLOSE = "[［「『(（【〈《", "]］」』)）】〉》"


def frames_on_line(line: dict, frames: list) -> list[list[float]]:
    """원문 줄에 걸친 테두리들 (왼쪽부터)."""
    x0, y0, x1, y1 = line["bbox_pt"]
    return sorted(f for f in frames if min(y1, f[3]) - max(y0, f[1]) > 0.5 * (y1 - y0)
                  and min(x1, f[2]) - max(x0, f[0]) > 0.5 * (f[2] - f[0]))


def relevant_terms(source, terms: list[dict]) -> list[list[str]]:
    """원문에 나오는 용어 [[원문 표기, 번역], …] (긴 표기 먼저)."""
    text = strip_tags(source) if isinstance(source, str) else ""
    pairs = {form: t["ko"].strip() for t in terms if (t.get("ko") or "").strip()
             for form in [*(t.get("variants") or []), t.get("source") or ""] if form and form in text}
    return [[k, pairs[k]] for k in sorted(pairs, key=lambda k: (-len(k), k))]


def _unit(ch: str) -> float:
    return 1.0 if ch == "■" or ord(ch) >= 0x2E80 else 0.5  # ■: 아이콘 자리


def _starts(text: str, word: str) -> list[int]:
    """word가 나오는 자리들 (겹치지 않게)."""
    return [m.start() for m in re.finditer(re.escape(word), text)]


def _source_word(line: dict, frame, terms: list[list[str]]) -> tuple[str, str, int, int] | None:
    """테두리 속 원문 낱말 (원문 표기, 번역, 줄 안에서 몇 번째, 그 표기의 수). 못 찾으면 None."""
    src = ICON_RE.sub("■", strip_tags(line.get("_src") or "")).strip()
    total = sum(map(_unit, src))
    if not total:
        return None
    x0, _, x1, _ = line["bbox_pt"]
    x0, x1 = min(x0, frame[0]), max(x1, frame[2])  # 줄 끝의 테두리는 줄 상자보다 조금 나와 있다
    em = (x1 - x0) / total
    best = None
    for form, ko in terms:
        at = _starts(src, form)
        for k, i in enumerate(at):
            u = x0 + em * sum(map(_unit, src[:i]))
            v = u + em * sum(map(_unit, form))
            if not -0.5 * em <= (frame[2] - frame[0]) - (v - u) <= FRAME_PAD * line["glyph_h_pt"]:
                continue
            iou = (min(v, frame[2]) - max(u, frame[0])) / (max(v, frame[2]) - min(u, frame[0]))
            if iou >= FRAME_IOU and (best is None or iou > best[0]):
                best = (iou, (form, ko, k, len(at)))
    return best[1] if best else None


_ANY_TAGS = re.compile(r"(?:</?[a-z0-9]+>)*")
# 낱말 뒤에 붙는 것: 복수 ‘들’과 조사 여럿 (공격들을·공격에는·공격으로는·공격만을)
_PARTICLES = re.compile("들?(?:" + "|".join(sorted(TERM_JOSA, key=len, reverse=True)) + ")*")


def _ends_word(text: str, b: int) -> bool:
    """번역 줄의 b 자리에서 낱말이 끝나는가: 줄 끝·띄어쓰기·부호·닫는 괄호 앞이거나, 조사(‘들’, 이어진 조사, 을/를)만
    붙었다. 다른 한글·글자가 붙으면 더 긴 낱말의 앞부분이다 (공격 -> 공격력을). 서식 태그는 건너뛰고 본다."""
    i = _ANY_TAGS.match(text, b).end()
    if _DOUBLED.match(text, i):  # 공격을/를
        return True
    j = _ANY_TAGS.match(text, _PARTICLES.match(text, i).end()).end()
    nxt = text[j:j + 1]
    return not (is_hangul(nxt) or nxt.isalnum())


def _ko_words(text: str, word: str) -> list[tuple[int, int]]:
    """번역 줄에서 한 낱말로 나오는 word의 (시작, 끝). 바로 둘레의 괄호는 낱말에 넣는다."""
    icons = [m.span() for m in ICON_RE.finditer(text)]
    out = []
    for a in _starts(text, word):
        b = a + len(word)
        before = strip_tags(text[:a])[-1:]
        if any(s < b and a < e for s, e in icons) or before.isalnum() or not _ends_word(text, b):
            continue
        if a and text[a - 1] in _OPEN and text[b:b + 1] == _CLOSE[_OPEN.index(text[a - 1])]:
            a, b = a - 1, b + 1
        out.append((a, b))
    return out


def split_at_frames(line: dict, frames: list, ko: str, terms: list[list[str]]) -> list[dict] | None:
    """번역 한 줄을 테두리에 맞춰 나눈 조각들 (왼쪽부터) [{"text", "frame"(테두리 낱말만), "gap_l", "gap_r"}].
    gap_l·gap_r: 왼쪽·오른쪽 테두리와 띄울 폭 (글자 높이 대비). 하나라도 낱말을 못 찾으면 None.
    두 칸 이상 띄운 줄은 사람이 띄어쓰기로 맞춘 것이므로 None."""
    if not frames or not terms or "\n" in ko or _MANUAL_GAP.search(TAG_RE.sub("", ko)):
        return None
    cuts: list[tuple[int, int]] = []
    for f in frames:
        hit = _source_word(line, f, terms)
        if hit is None:
            return None
        _form, word, k, n = hit
        at = _ko_words(ko, word)
        if len(at) != n or (cuts and at[k][0] < cuts[-1][1]):
            return None  # 낱말 수가 원문과 다르거나 차례가 바뀌었다: 어느 것이 테두리 속 낱말인지 모른다
        cuts.append(at[k])
    marked, pos = "", 0
    for a, b in cuts:
        marked += ko[pos:a] + "\n" + ko[a:b] + "\n"
        pos = b
    parts = _EMPTY_TAG.sub("", close_tags_per_line(marked + ko[pos:])).split("\n")  # 나눈 자리에서 서식 태그를 닫고 다시 연다
    if len(parts) != 2 * len(cuts) + 1:
        return None
    out = []
    for i, t in enumerate(parts):
        plain = strip_tags(t)
        if i % 2:
            out.append({"text": t, "frame": frames[i // 2]})
        elif plain.strip():
            out.append({"text": t.strip(), "gap_l": FRAME_GAP_SPACE if plain[:1].isspace() else FRAME_GAP,
                        "gap_r": FRAME_GAP_SPACE if plain[-1:].isspace() else FRAME_GAP})
    return out

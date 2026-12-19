"""조사 규칙 한 곳: 받침에 맞는 조사 고르기, 번역문의 틀린 조사 찾기·고치기 (모델을 부르지 않는다).

- 용어집 번역 바꾸기(app.service._glossary), 초벌 번역·번역 검사(app.translate), 검수 엑셀(app.excel_io)이 함께 쓴다.
- 보는 자리는 확정 용어의 번역 바로 뒤와 [[아이콘]] 바로 뒤뿐이다 (닫는 서식 태그 뒤에 붙은 조사 포함).
  문장 전체의 맞춤법을 보지 않는다: 맞는 글을 틀렸다고 하지 않는 것이 먼저다.
"""

from __future__ import annotations

import re

# 낱말 바로 뒤에 붙어도 낱말이 끝난 것으로 보는 조사 (긴 것 먼저). 이 밖의 한글이 붙으면 다른 낱말일 수 있다
TERM_JOSA = ("으로서", "으로써", "에서", "에게", "까지", "부터", "보다", "처럼", "으로", "이다", "이며", "이고", "이나",
             "이라", "을", "를", "은", "는", "이", "가", "과", "와", "로", "에", "의", "도", "만", "나", "라", "며", "고",
             "다")
# 받침에 따라 바뀌는 조사: 조사 -> (받침 있을 때, 받침 없을 때)
JOSA_PAIRS: dict[str, tuple[str, str]] = {}
for _a, _b in (("을", "를"), ("은", "는"), ("이", "가"), ("과", "와"), ("이나", "나"), ("이라", "라"), ("이며", "며"),
               ("이고", "고"), ("이다", "다")):
    JOSA_PAIRS[_a] = JOSA_PAIRS[_b] = (_a, _b)

# 받침 없는 말 뒤에서는 '이'를 줄여도 되고 안 줄여도 된다 (금화이다 = 금화다): 틀린 것으로 보지 않는다
_OPTIONAL_I = ("이다", "이며", "이고", "이라")
# 한 글자 용어는 다른 낱말과 겹치기 쉬워 (사용 불가, 하지 말고) 헷갈리지 않는 조사만 본다
_SINGLE_SYLLABLE_JOSA = ("을", "를", "은", "는", "으로")

_CLOSE_TAGS = re.compile(r"(?:</[a-z0-9]+>)*")
_TAGS_BEFORE = re.compile(r"(?:</?[a-z0-9]+>)+$")
_ICON = r"\[\[([A-Za-z0-9_]+)\]\]"
_KO_NAME = re.compile(r"[가-힣0-9 ·+\-]*[가-힣]")
_PAREN = re.compile(r"\s*[(（].*$", re.S)  # 뜻에 붙은 괄호 설명: コイン(金・お金)


def is_hangul(ch: str) -> bool:
    return bool(ch) and "가" <= ch <= "힣"


def fit_josa(word: str, josa: str) -> str:
    """낱말의 받침에 맞춘 조사 (금화를 -> 황금을, 마나나 -> 금이나). 받침과 상관없는 조사는 그대로."""
    last = word[-1:]
    if not josa or not is_hangul(last):
        return josa
    final = (ord(last) - 0xAC00) % 28  # 받침 (0: 없음, 8: ㄹ)
    if josa in JOSA_PAIRS:
        return JOSA_PAIRS[josa][0 if final else 1]
    if josa in ("으로", "로"):
        return "으로" if final and final != 8 else "로"
    return josa


def josa_after(text: str, end: int) -> tuple[str, str | None]:
    """낱말이 끝난 자리(end) 뒤의 (닫는 서식 태그들, 조사). 한글이 붙지 않았으면 조사는 "",
    조사가 아닌 한글이 붙었으면(다른 낱말일 수 있음) None."""
    tags = _CLOSE_TAGS.match(text, end).group(0)
    rest = text[end + len(tags):]
    if not is_hangul(rest[:1]):
        return tags, ""
    return tags, next((j for j in TERM_JOSA if rest.startswith(j) and not is_hangul(rest[len(j):len(j) + 1])), None)


def icon_words(icons: dict | None, terms: list[dict]) -> dict[str, str]:
    """아이콘의 한국어 이름 {아이콘: 이름}. 뜻(meaning)이 한글이면 그것, 아니면 뜻을 원문으로 하는 용어의 번역.
    그대로 없으면 뜻의 괄호 설명을 떼고 한 번 더 찾는다. 이름을 모르는 아이콘은 넣지 않는다."""
    by_source: dict[str, str] = {}
    for t in terms:
        for v in t.get("variants") or []:
            by_source.setdefault(v, t.get("ko") or "")
    by_source.update({t["source"]: t.get("ko") or "" for t in terms})
    out = {}
    for name, e in (icons or {}).items():
        meaning = str(e.get("meaning") or "").strip()
        for m in dict.fromkeys((meaning, _PAREN.sub("", meaning))):
            word = m if _KO_NAME.fullmatch(m) else by_source.get(m, "")
            if is_hangul(word[-1:]):
                out[name] = word
                break
    return out


def _is_wrong(word: str, josa: str, *, term: bool) -> bool:
    if fit_josa(word, josa) == josa or josa in _OPTIONAL_I:
        return False
    return not (term and len(word) == 1 and josa not in _SINGLE_SYLLABLE_JOSA)


def check_particles(ko: str, terms: list[dict], icons: dict | None, *, look: list[dict] | None = None) -> list[dict]:
    """받침과 맞지 않는 조사 [{"word"(용어 번역 또는 [[아이콘]]), "found", "expected", "pos"(조사의 자리)}] (앞에서부터).
    terms: 확정 용어집, icons: 게임 아이콘 사전 {이름: {"meaning"}}, look: 볼 용어만 (원문에 나온 용어. None이면 terms 모두).
    낱말 앞에 한글이 붙은 자리(장검 안의 검, 하트[[heart]]를)와 조사가 아닌 한글이 붙은 자리는 보지 않는다."""
    from app.glossary import is_phrase

    if not ko:
        return []
    words = {t["ko"] for t in (terms if look is None else look)
             if t.get("ko") and not is_phrase(t["source"], t.get("category", ""))}
    names = icon_words(icons, terms) if "[[" in ko else {}
    rx = re.compile("|".join([_ICON] + [re.escape(w) for w in sorted(words, key=len, reverse=True)]))
    out = []
    for mo in rx.finditer(ko):
        icon = mo.group(1)
        word = names.get(icon) if icon else mo.group(0)
        if not word or is_hangul(_TAGS_BEFORE.sub("", ko[:mo.start()])[-1:]):
            continue
        tags, josa = josa_after(ko, mo.end())
        if josa and _is_wrong(word, josa, term=not icon):
            out.append({"word": mo.group(0), "found": josa, "expected": fit_josa(word, josa),
                        "pos": mo.end() + len(tags)})
    return out


def is_sure(e: dict) -> bool:
    """사람이 보지 않고 고쳐도 되는 자리인가. 용어에 붙어 다른 낱말이 되는 글자는 아니다:
    모험가·전문가(받침 + 가), 마을·가은(한 글자 + 을·은). 이런 자리는 ‘조사 확인’으로 알리기만 한다."""
    if e["word"].startswith("[["):
        return True
    return not (e["found"] == "가" or (len(e["word"]) == 1 and e["found"] in ("을", "은")))


def fix_particles(ko: str, terms: list[dict], icons: dict | None, *, look: list[dict] | None = None,
                  sure_only: bool = False) -> str:
    """틀린 조사만 바꾼 글 (나머지 글자는 그대로). sure_only: 다른 낱말일 수 있는 자리(is_sure)는 두고."""
    for e in reversed(check_particles(ko, terms, icons, look=look)):  # 뒤에서부터: 앞자리의 pos가 밀리지 않게
        if sure_only and not is_sure(e):
            continue
        ko = ko[:e["pos"]] + e["expected"] + ko[e["pos"] + len(e["found"]):]
    return ko


def describe(found: list[dict]) -> list[str]:
    """화면·기록용 글 ["금화을 → 금화를"]."""
    return [f"{e['word']}{e['found']} → {e['word']}{e['expected']}" for e in found]

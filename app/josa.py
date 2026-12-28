"""조사 규칙 한 곳: 받침에 맞는 조사 고르기, 번역문의 틀린 조사 찾기·고치기 (모델을 부르지 않는다).

- 용어집 번역 바꾸기(app.service._glossary), 초벌 번역·번역 검사(app.translate), 검수 엑셀(app.excel_io)이 함께 쓴다.
- 보는 자리는 확정 용어의 번역 바로 뒤와 [[아이콘]] 바로 뒤뿐이다 (닫는 서식 태그 뒤에 붙은 조사 포함).
  문장 전체의 맞춤법을 보지 않는다: 맞는 글을 틀렸다고 하지 않는 것이 먼저다.
- ‘을/를’·‘(으)로’처럼 둘을 함께 적은 조사는 어디에 있든 찾는다 (카드에 그대로 인쇄되면 안 된다). 용어집 문구
  ‘을/를 얻는다’를 작은 모델이 그대로 옮기면 생긴다. 이름을 모르는 아이콘 뒤에서는 받침 없는 쪽(를·는·가·와·로)을 쓴다.
"""

from __future__ import annotations

import re
import threading
from contextlib import contextmanager

_SCOPE = threading.local()  # same_inputs() 안에서만 쓰는 계산 기억 (스레드마다 따로)


@contextmanager
def same_inputs():
    """이 안에서는 같은 사전·용어집 객체로 구한 아이콘 이름(icon_words·_icon_endings)과 원문의 용어(translate.terms_in)를
    다시 구하지 않는다. 검수 줄처럼 같은 사전·용어집으로 칸 수십 개를 검사할 때 쓴다 (칸마다 다시 구해 홈 화면이 0.7초 멈춤).
    안에서 사전·용어집 객체를 고치면 안 된다 (객체가 같으면 같은 값으로 본다)."""
    old = getattr(_SCOPE, "memo", None)
    if old is None:
        _SCOPE.memo = {}
    try:
        yield
    finally:
        if old is None:
            _SCOPE.memo = None


def remembered(kind: str, objs: tuple, extra, fn):
    """same_inputs() 안이면 (kind, objs의 객체, extra)마다 fn()을 한 번만 부른다. 밖이면 늘 fn()."""
    memo = getattr(_SCOPE, "memo", None)
    if memo is None:
        return fn()
    key = (kind, tuple(map(id, objs)), extra)
    hit = memo.get(key)
    if hit is not None and all(a is b for a, b in zip(hit[0], objs)):
        return hit[1]
    value = fn()
    memo[key] = (objs, value)  # 객체를 붙잡아 두어 같은 id가 다른 객체에 다시 쓰이지 않게
    return value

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


def _doubled_pattern() -> str:
    """둘을 함께 적은 조사의 정규식: 을/를, 를/을, 을(를), 를(을) … 과 으로/로, (으)로, (이)나. 뒤에 다른 한글이 붙으면 아니다."""
    pairs = [(a, b) for a, b in (("을", "를"), ("은", "는"), ("이", "가"), ("과", "와"))]
    both = [f"{x}/{y}|{x}\\({y}\\)" for a, b in pairs for x, y in ((a, b), (b, a))]
    return (rf"(?:{'|'.join(both)}|\(이\)(?:나|라|며|고|다))(?![가-힣])"
            r"|(?:으로/로|로/으로|\(으\)로)(?=서|써|부터|[^가-힣]|$)")


_DOUBLED = re.compile(_doubled_pattern())
_DOUBLED_SPACED = re.compile(rf"[ ~～]*(?P<josa>{_DOUBLED.pattern})")  # 앞에 띄운 칸·용어집의 ‘~’ 자리 표시까지
_DIGIT_READING = dict(zip("0123456789", "영일이삼사오육칠팔구"))  # 0: 영·십·백·천 모두 ㄹ이 아닌 받침
_LETTER_READING = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
    "에이 비 시 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 제트").split()))
_COUNTERS = {"枚": "장", "個": "개", "人": "명"}  # 수 뒤의 세는 말 (カード2枚): 게임과 상관없이 정해진다
_UNKNOWN_ICON = "그"  # 이름을 모르는 아이콘(icon_1, 뜻 없음)은 받침 없는 말로 읽는다: ‘을(를)’이 그대로 찍히는 것보다 낫다
_TRAILER = re.compile(r"</?[a-z]+\d*>$|[(（][^()（）]*[)）]$|[」』”’\"'\]］】〕]$")  # 조사와 앞말 사이의 태그·괄호 설명·닫는 부호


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
    조사가 아닌 한글이 붙었으면(다른 낱말일 수 있음) None. 둘을 함께 적은 조사(을/를)는 ""로 본다 (doubled_particles가 본다)."""
    tags = _CLOSE_TAGS.match(text, end).group(0)
    rest = text[end + len(tags):]
    if not is_hangul(rest[:1]) or _DOUBLED.match(rest):
        return tags, ""
    return tags, next((j for j in TERM_JOSA if rest.startswith(j) and not is_hangul(rest[len(j):len(j) + 1])), None)


def icon_words(icons: dict | None, terms: list[dict]) -> dict[str, str]:
    """아이콘의 한국어 이름 {아이콘: 이름}. 사전에 적은 한국어 이름(ko)이 먼저고, 없으면 뜻(meaning)이 한글일 때 그것,
    아니면 뜻을 원문으로 하는 용어의 번역. ko가 한글로 끝나지 않으면(‘별 3’) 여기에는 넣지 않는다 (_icon_endings가 읽는다).
    그대로 없으면 뜻의 괄호 설명을 떼고 한 번 더 찾는다. 이름을 모르는 아이콘은 넣지 않는다."""
    return dict(remembered("icon_words", (icons, terms), None, lambda: _icon_words(icons, terms)))


def _ko_name(e: dict) -> str:
    """사전에 적은 한국어 이름 (괄호 설명은 떼고). 없으면 ""."""
    return _PAREN.sub("", str(e.get("ko") or "").strip()).strip()


def _spoken(word: str) -> str:
    """숫자나 로마자 한 글자로 끝나는 말의 끝을 소리로 (별 3 -> 삼, X -> 엑스). 읽는 법을 모르면 ""."""
    last = word[-1:]
    if is_hangul(last):
        return word
    if last.isdecimal():
        return _DIGIT_READING[str(int(last))]
    alone = not re.search(r"[A-Za-z]$", word[:-1])  # 낱말(BOX)은 글자 이름으로 읽지 않는다
    return _LETTER_READING.get(last.upper(), "") if alone else ""


def _icon_words(icons: dict | None, terms: list[dict]) -> dict[str, str]:
    by_source: dict[str, str] = {}
    for t in terms:
        for v in t.get("variants") or []:
            by_source.setdefault(v, t.get("ko") or "")
    by_source.update({t["source"]: t.get("ko") or "" for t in terms})
    out = {}
    for name, e in (icons or {}).items():
        ko = _ko_name(e)
        if ko:
            if is_hangul(ko[-1]):
                out[name] = ko
            continue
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


def _icon_endings(icons: dict | None, terms: list[dict]) -> dict[str, str]:
    """아이콘을 소리 내어 읽은 끝말 {아이콘: 말}: 이름(icon_words), 없으면 뜻의 끝에서 확실히 아는 것
    (数字3のカード -> カード의 번역, カード2枚 -> 장, 剣3 -> 삼). 둘 가운데 하나를 골라야 하는 자리에만 쓴다."""
    return dict(remembered("icon_endings", (icons, terms), None, lambda: _icon_endings_of(icons, terms)))


def _icon_endings_of(icons: dict | None, terms: list[dict]) -> dict[str, str]:
    out = icon_words(icons, terms)
    heads = {}
    for name, e in (icons or {}).items():
        ko = _ko_name(e)
        if ko and name not in out and _spoken(ko):
            out[name] = _spoken(ko)
        meaning = _PAREN.sub("", str(e.get("meaning") or "")).strip()
        if name in out or not meaning:
            continue
        counter = re.search(r"\d\s*([枚個人])$", meaning)
        if counter:
            out[name] = _COUNTERS[counter.group(1)]
        elif meaning[-1].isdecimal():
            out[name] = _DIGIT_READING[str(int(meaning[-1]))]  # 전각 숫자도
        else:
            heads[name] = {"meaning": re.sub(r"^[+＋\d\s]+", "", meaning.rsplit("の", 1)[-1])}
    return {**icon_words(heads, terms), **out}


def _word_before(text: str, end: int, endings: dict[str, str]) -> tuple[str, str]:
    """end 바로 앞의 (보여 줄 말, 받침을 볼 말). 정할 수 없으면 뒤엣것이 "". 줄이 바뀐 자리는 앞이 아이콘일 때만 본다.
    이름을 모르는 아이콘은 받침 없는 말로 본다 (아직 정하지 않은 [[?]]는 정할 수 없음)."""
    before = text[:end].rstrip()
    new_line = "\n" in text[len(before):end]
    while True:
        icon = re.search(_ICON + "$", before)
        if icon:
            return icon.group(0), endings.get(icon.group(1), _UNKNOWN_ICON)
        cut = _TRAILER.search(before)
        if not cut:
            break
        before = before[:cut.start()].rstrip(" ")
    letter = re.search(r"(?<![A-Za-z가-힣0-9])[A-Z]$", before)  # 홀로 선 로마자 (<i>X</i>을(를))
    if letter and not new_line:
        return letter.group(0), _LETTER_READING[letter.group(0)]
    word = re.search(r"[가-힣0-9]*$", before).group(0)
    if new_line or not word:
        return "", ""
    return word, _DIGIT_READING.get(word[-1], word)


def doubled_particles(ko: str, terms: list[dict], icons: dict | None) -> list[dict]:
    """둘을 함께 적은 조사 (check_particles와 같은 모양). 앞말을 몰라 고를 수 없으면 expected가 ""이다."""
    out = []
    endings = _icon_endings(icons, terms) if "[[" in ko else {}
    words = tuple({t["ko"] for t in terms if t.get("ko")})
    for m in _DOUBLED_SPACED.finditer(ko):
        word, read = _word_before(ko, m.start(), endings)
        pair = m["josa"].replace("(으)로", "으로").replace("(이)", "이")
        josa = re.split(r"[/(]", pair)[0]
        if pair in ("이/가", "가/이"):
            # 빗금으로 늘어놓은 말일 수 있다 (카드 추가/이 카드, 차이/가격): 앞말이 확정 용어일 때만 고른다
            before = ko[:m.start()]
            if is_hangul(before[-1:]) and not before.endswith(words):
                read = ""
        out.append({"word": word, "found": m[0], "expected": fit_josa(read, josa) if read else "", "pos": m.start()})
    return out


def split_doubled(text: str) -> list[str]:
    """둘을 함께 적은 조사로 나눈 조각들 (용어집 ‘을/를 얻는다’ -> [얻는다]): 번역에 쓰였는지 볼 때."""
    return [s for s in (p.strip(" ~～") for p in _DOUBLED.sub("\0", text).split("\0")) if s]


def check_particles(ko: str, terms: list[dict], icons: dict | None, *, look: list[dict] | None = None) -> list[dict]:
    """받침과 맞지 않는 조사 [{"word"(용어 번역 또는 [[아이콘]]), "found", "expected", "pos"(조사의 자리)}] (앞에서부터).
    둘을 함께 적은 조사(doubled_particles)도 넣는다: 고를 수 없으면 expected가 "".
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
    return sorted(out + doubled_particles(ko, terms, icons), key=lambda e: e["pos"])


def is_sure(e: dict) -> bool:
    """사람이 보지 않고 고쳐도 되는 자리인가. 용어에 붙어 다른 낱말이 되는 글자는 아니다:
    모험가·전문가(받침 + 가), 마을·가은(한 글자 + 을·은). 이런 자리는 ‘조사 확인’으로 알리기만 한다.
    둘을 함께 적은 조사는 앞말의 받침을 알 때만 고친다."""
    if not e["expected"]:
        return False
    if e["word"].startswith("[["):
        return True
    return not (e["found"] == "가" or (len(e["word"]) == 1 and e["found"] in ("을", "은")))


def fix_particles(ko: str, terms: list[dict], icons: dict | None, *, look: list[dict] | None = None,
                  sure_only: bool = False) -> str:
    """틀린 조사만 바꾼 글 (나머지 글자는 그대로). sure_only: 다른 낱말일 수 있는 자리(is_sure)는 두고."""
    for e in reversed(check_particles(ko, terms, icons, look=look)):  # 뒤에서부터: 앞자리의 pos가 밀리지 않게
        if not e["expected"] or (sure_only and not is_sure(e)):
            continue
        ko = ko[:e["pos"]] + e["expected"] + ko[e["pos"] + len(e["found"]):]
    return ko


def pick_doubled(ko: str, terms: list[dict], icons: dict | None) -> tuple[str, list[dict]]:
    """(고를 수 있는 ‘을/를’을 하나로 고른 글, 고친 자리들). 다른 조사는 건드리지 않는다 (저장된 번역에 쓴다)."""
    picked = [e for e in doubled_particles(ko, terms, icons) if e["expected"]]
    for e in reversed(picked):
        ko = ko[:e["pos"]] + e["expected"] + ko[e["pos"] + len(e["found"]):]
    return ko, picked


def refit_picked(ko: str, fixed: list[str], terms: list[dict], icons: dict | None) -> tuple[str, list[dict]]:
    """앱이 고른 아이콘 뒤 조사(fixed: describe의 글)가 나중에 적은 아이콘 뜻과 안 맞으면 다시 맞춘다: (글, 고친 자리들).
    사람이나 모델이 쓴 조사는 건드리지 않는다."""
    wrong = []
    endings = _icon_endings(icons, terms) if fixed and "[[" in ko else {}  # 고를 때와 같은 이름 (剣3 -> 삼)
    for mo in re.finditer(_ICON, ko):
        word = endings.get(mo.group(1))
        tags, josa = josa_after(ko, mo.end())
        pos = mo.end() + len(tags)
        if josa == "" and ko[pos:pos + 1] == "\n":  # 아이콘 다음 줄의 조사도 골랐다
            pos += 1
            josa = josa_after(ko, pos)[1]
        if word and josa and fit_josa(word, josa) != josa and any(f.endswith(f" → {mo.group(0)}{josa}") for f in fixed):
            wrong.append({"word": mo.group(0), "found": josa, "expected": fit_josa(word, josa), "pos": pos})
    for e in reversed(wrong):
        ko = ko[:e["pos"]] + e["expected"] + ko[e["pos"] + len(e["found"]):]
    return ko, wrong


def picked_cards(cards: dict, terms_icons) -> dict:
    """한글 넣기에 쓸 카드 {쪽: {영역: {"ko"}}}의 번역문에 남은 ‘을/를’을 고를 수 있는 것만 하나로 고른 사본.
    고칠 것이 없으면 cards 그대로. terms_icons: () -> (용어집, 아이콘 사전). ‘을/를’이 있을 때만 부른다."""
    known: list = []

    def pick(text):
        if isinstance(text, list):
            new = [pick(t) for t in text]
            return new if new != text else text
        if not isinstance(text, str) or not _DOUBLED.search(text):
            return text
        if not known:
            known.append(terms_icons())
        return pick_doubled(text, *known[0])[0]

    out = dict(cards)
    for p, card in cards.items():
        for name, e in (card.items() if isinstance(card, dict) else ()):
            new = pick(e["ko"]) if isinstance(e, dict) and "ko" in e else None
            if new is not None and new != e["ko"]:
                out[p] = {**out[p], name: {**e, "ko": new}}
    return out if any(out[p] is not cards[p] for p in cards) else cards


def describe(found: list[dict]) -> list[str]:
    """화면·기록용 글 ["금화을 → 금화를"]. 고르지 못한 것은 ["[[coin]]을/를 → 하나로 고르기"]."""
    return [f"{e['word']}{e['found']} → " + (f"{e['word']}{e['expected']}" if e["expected"] else "하나로 고르기")
            for e in found]

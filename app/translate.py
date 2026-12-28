"""5단계 초벌 번역 (PRD 5.3 나·다). 확정 게임 용어집을 반드시 지키며 프로젝트 전체 원문을 번역한다.

- 용어집이 확정된 프로젝트만 번역한다 (상태 glossary_confirmed 이상).
- 같은 원문은 한 번만 번역한다 (프로젝트 번역 캐시 translate/cache.json, 원문 문자열이 key).
- 칸 전체가 확정 용어와 같으면(카드 이름·태그 라벨) 모델을 부르지 않고 용어집 번역을 쓴다.
- 나머지는 여러 칸을 묶어 한 번에 보낸다. 그 묶음에 나오는 용어와 확정 번역을 함께 주고 반드시 쓰게 한다.
- 번역 뒤 검사(코드): 용어 불일치(원문에 용어가 있는데 번역에 확정 번역이 없음), 아이콘 불일치([[x]]).
  어긋난 칸은 한 번 더 고쳐 달라고 요청하고, 그래도 안 되면 상태로 표시한다.
- 확정 용어·아이콘 뒤의 조사가 받침과 안 맞으면(app.josa) 새로 받은 번역은 모델을 다시 부르지 않고 그 조사만 고쳐
  ‘조사 보정’으로 남긴다. 예전 번역은 고치지 않고 ‘조사 확인’으로 표시만 한다.
  ‘을/를’처럼 둘을 함께 적은 조사는 예전 번역에서도 하나로 고른다 (앞말의 받침을 모르면 ‘조사 확인’).
- 끊겨도(한도·과부하) 묶음마다 저장하므로 다시 부르면 남은 칸부터 이어 간다.
- 용어집이 바뀌면 바뀐 용어가 든 칸만 다시 번역한다.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from app import eventlog, josa
from app.jsonio import write_json

log = logging.getLogger("cardtranslater.translate")

STATUS_TERM = "용어 불일치"
STATUS_ICON = "아이콘 불일치"
STATUS_LEFTOVER = "원문 글자 남음"  # 번역문에 일본어(한자·가나)가 그대로 남음
STATUS_JOSA = "조사 확인"  # 확정 용어·아이콘 뒤의 조사가 받침과 안 맞음 (의심)
STATUS_JOSA_FIXED = "조사 보정"  # 새로 받은 번역의 틀린 조사를 앱이 고침 (알림일 뿐, 고칠 것 없음)
_JA_CHARS = re.compile("[぀-ヿ㐀-䶿一-鿿]")
BATCH_CELLS = 30
BATCH_CELLS_LOCAL = 10  # 로컬 엔진: 작은 모델은 긴 JSON을 자주 깨뜨린다
THINKING_OUT = 2.0  # 예상 출력에 곱하는 추론 몫 (실제 1바퀴: 답만 어림하면 2,738토큰, 실제 5,323토큰)
SPEND_FILE = "spend.json"  # 이 프로젝트가 API로 번역한 실제 기록 (예상액을 맞추는 데만 쓴다)
SPEND_MIN_CELLS = 10  # 이만큼 번역한 기록이 있으면 그 비율로 예상액을 맞춘다
_ICON = re.compile(r"\[\[([A-Za-z0-9_]+)\]\]")

SYSTEM_PROMPT = """You translate board-game card text into natural Korean for a published Korean edition.

Rules:
- Use the glossary translation every time the source term appears. You may conjugate or inflect it to fit
  the sentence (e.g. 버리다 -> 버린다 / 버려진다 / 버린 뒤), but keep its stem, meaning and nuance; never swap it
  for a synonym.
  When a glossary entry shows two particles (을/를, 이(가), (으)로), write only the one that fits the word before it.
- Rule/effect text: concise rulebook style ending in the plain "~한다/~할 수 있다" form.
  Flavor text and quotes: keep the tone. Keep the corner brackets 「」 and 『』 exactly as in the source
  (do not change them to “ ” or ‘ ’). Do not add quotation marks or brackets that are not in the source.
- Keep the same number of lines: the source line breaks (\\n) mark where the card breaks lines.
- Keep [[icon]] placeholders unchanged (move them only to fit Korean word order).
  Only where the source itself prints brackets, such as [炎], keep them as [ ] around the translated word, e.g. [불꽃].
  Never put [ ] around a glossary word that has no brackets in the source.
  Keep formatting tags <b> </b> <i> </i> <c1> </c1> around the corresponding Korean words.
- Card names: short and natural. Do not add explanations.
- Keep numbers, + signs, and HP/POW style abbreviations as they are."""


def _schema() -> dict:
    return {
        "type": "object",
        "properties": {"items": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "ko": {"type": "string"}},
            "required": ["id", "ko"],
            "additionalProperties": False,
        }}},
        "required": ["items"],
        "additionalProperties": False,
    }


# ---------------------------------------------------------------- 용어 검사
def terms_in(text: str, glossary: list[dict]) -> list[dict]:
    """원문에 들어 있는 확정 용어 (긴 용어 우선). 짧은 용어가 더 긴 용어 안에만 들어 있으면 뺀다
    (예: ガストラップドア 안의 トラップ — 이름 용어 '가스 트랩도어'를 따르므로 '함정'을 요구하지 않는다).
    josa.same_inputs() 안에서는 같은 원문·용어집이면 한 번만 찾는다."""
    return list(josa.remembered("terms_in", (glossary,), text, lambda: _terms_in(text, glossary)))


def _terms_in(text: str, glossary: list[dict]) -> list[dict]:
    from app.glossary import is_phrase, occurrences

    out = []
    rest = text
    for t in sorted(glossary, key=lambda t: -len(t["source"])):
        forms = sorted([t["source"], *t.get("variants", [])], key=len, reverse=True)
        if is_phrase(t["source"], t.get("category", "")):
            if any(occurrences(f, text) for f in forms):
                out.append(t)  # 문구는 검사하지 않으므로 안의 용어를 가리지 않는다
            continue
        if any(occurrences(f, rest) for f in forms):
            out.append(t)
            for f in forms:  # 이 용어가 차지한 자리는 더 짧은 용어 검사에서 가린다
                rest = rest.replace(f, "　" * len(f))
    return out


_KO_ENDINGS = ("하기", "하다", "한다", "기", "다")  # 용어집 번역이 동사·명사형일 때 떼고 어간만 본다


def _jamo(s: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFD", s)


def ko_term_used(term_ko: str, ko: str) -> bool:
    """확정 번역이 번역문에 쓰였는가. 한국어는 활용하므로(버리기 -> 버린다·버려·버리고) 끝의 -기·-다를
    떼어 어간으로 보고, 자모 단위로 비교한다(버리 ⊂ 버린: ㅂㅓㄹㅣ ⊂ ㅂㅓㄹㅣㄴ). 두 글자 이상 어간만 뗀다."""
    if not term_ko:
        return True
    if term_ko in ko:
        return True
    parts = josa.split_doubled(term_ko)
    if parts != [term_ko.strip(" ~～")]:  # ‘을/를 얻는다’: 조사는 하나로 골라 쓰므로 나머지만 본다
        return all(ko_term_used(p, ko) for p in parts)
    stem = term_ko
    for e in _KO_ENDINGS:
        if stem.endswith(e) and len(stem) - len(e) >= 2:
            stem = stem[: -len(e)]
            break
    js, jk = _jamo(stem), _jamo(ko)
    if js in jk:
        return True
    # 어간 끝 모음이 어미와 줄어드는 경우 (버리+어 -> 버려, 되+어 -> 돼): 끝 모음만 빼고 비교.
    # NFD는 초성 ㄹ(U+1105)과 받침 ㄹ(U+11AF)을 구분하므로 '버ㄹ(초성)'은 버려·버릴에는 맞고 벌에는 안 맞는다.
    if len(stem) >= 2 and "ᅡ" <= js[-1] <= "ᅵ":
        return js[:-1] in jk
    return False


def josa_errors(source: str, ko: str, glossary: list[dict], icons: dict | None) -> list[dict]:
    """이 칸의 틀린 조사 (josa.check_particles의 결과). 용어는 원문에 나온 것만 본다."""
    return josa.check_particles(ko, glossary, icons, look=terms_in(source, glossary))


def check(source: str, ko: str, glossary: list[dict], icons: dict | None = None) -> tuple[list[str], list[str]]:
    """(상태 목록, 어긴 용어 설명). 용어 불일치·아이콘 불일치·원문 글자 남음·조사 확인.
    icons: 게임 아이콘 사전 (없으면 아이콘 뒤 조사는 보지 않는다)."""
    status, missing = [], []
    from app.glossary import is_phrase

    used = terms_in(source, glossary)
    for t in used:
        if is_phrase(t["source"], t.get("category", "")):
            continue  # 문구는 권장 표현일 뿐 검사하지 않는다
        if not ko_term_used(t["ko"], ko):
            missing.append(f"{t['source']} → {t['ko']}")
    if missing:
        status.append(STATUS_TERM)
    if sorted(_ICON.findall(source)) != sorted(_ICON.findall(ko)):
        status.append(STATUS_ICON)
    if _JA_CHARS.search(_ICON.sub("", ko)):
        status.append(STATUS_LEFTOVER)
    if josa.check_particles(ko, glossary, icons, look=used):
        status.append(STATUS_JOSA)
    return status, missing


def _term_cell_status(ko: str, glossary: list[dict], icons: dict | None) -> list[str]:
    """칸 전체가 확정 용어일 때의 상태: 용어집 번역에 남은 일본어와 ‘을/를’만 본다
    (모델에게 다시 묻지 않는다: 용어집에서 고칠 일이다)."""
    status = [STATUS_LEFTOVER] if _JA_CHARS.search(_ICON.sub("", ko)) else []
    return status + ([STATUS_JOSA] if josa.doubled_particles(ko, glossary, icons) else [])


def _must_retry(status: list[str]) -> list[str]:
    """모델에게 다시 물어야 하는 상태만 (조사는 코드로 고치므로 다시 묻지 않는다)."""
    return [s for s in status if s not in (STATUS_JOSA, STATUS_JOSA_FIXED)]


def _judge_new(source: str, ko: str, glossary: list[dict], icons: dict | None) -> dict:
    """새로 받은 번역 하나를 다듬고 검사한 캐시 값 {"ko", "status", "missing_terms", "josa_fixed"}."""
    ko = drop_added_brackets(source, keep_brackets(source, ko), glossary)
    wrong = [e for e in josa_errors(source, ko, glossary, icons) if josa.is_sure(e)]
    if wrong:
        ko = josa.fix_particles(ko, glossary, icons, look=terms_in(source, glossary), sure_only=True)
    status, missing = check(source, ko, glossary, icons)
    return {"ko": ko, "status": status + ([STATUS_JOSA_FIXED] if wrong else []), "missing_terms": missing,
            "josa_fixed": josa.describe(wrong)}


# ---------------------------------------------------------------- 캐시
def cache_path(project_dir: Path) -> Path:
    return Path(project_dir) / "translate" / "cache.json"


def load_cache(project_dir: Path) -> dict:
    p = cache_path(project_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_cache(project_dir: Path, cache: dict) -> None:
    p = cache_path(project_dir)
    write_json(p, cache)


def _raw_estimate(model: str, cells: int, chars: int, batches: int, engine: str = "api") -> float:
    from app import llm_gemini
    from app.extract import price_of

    answer = chars * 1.2 + cells * 30
    tok_in = batches * (len(SYSTEM_PROMPT) / 4 + 600) + answer  # 600: 용어집·출력 형식
    # 단가표는 엔진으로 고른다 (gemini로 시작하지 않는 Gemini API 모델도 있다). 모르는 모델: Claude는 Opus 단가,
    # Gemini는 가장 비싼 Gemini 단가
    pin, pout = llm_gemini.price_of(model) if engine == "gemini" else price_of(model)
    return (tok_in * pin + answer * THINKING_OUT * pout) / 1_000_000


def _load_spend(project_dir: Path) -> dict:
    """{모델: {"cells", "chars", "batches", "spent_usd"}}. 없거나 깨졌으면 {}. 잠겨서 못 읽으면 OSError
    (빈 것으로 보고 다시 쓰면 쌓인 기록이 지워진다)."""
    try:
        d = json.loads(cache_path(project_dir).with_name(SPEND_FILE).read_text(encoding="utf-8"))
        return {m: {k: float(v[k]) for k in ("cells", "chars", "batches", "spent_usd")} for m, v in d.items()}
    except (FileNotFoundError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def _add_spend(project_dir: Path, model: str, batch: list, usd: float) -> None:
    """API로 번역한 묶음 하나의 실제 비용을 더한다. 적지 못해도 번역은 계속한다."""
    try:
        d = _load_spend(project_dir)
        old = d.get(model) or {"cells": 0, "chars": 0, "batches": 0, "spent_usd": 0.0}
        d[model] = {"cells": old["cells"] + len(batch), "chars": old["chars"] + sum(len(t) for t, *_ in batch),
                    "batches": old["batches"] + 1, "spent_usd": round(old["spent_usd"] + usd, 6)}
        write_json(cache_path(project_dir).with_name(SPEND_FILE), d)
    except OSError:
        log.warning("번역 비용 기록을 적지 못함", exc_info=True)


def spend_model(engine: str, model: str) -> str:
    """번역 비용 기록(spend.json)에 쓰는 모델 이름: 저렴·고급 자리 -> 그 엔진에서 설정한 모델.
    엔진마다 이름이 달라 Claude와 Gemini 기록이 섞이지 않는다."""
    from app.settings import claude_model, gemini_model

    return gemini_model(model) if engine == "gemini" else claude_model(model)


def estimate_usd(project_dir: Path, model: str, texts: list[str], engine: str = "api") -> float:
    """원문들을 API 키(engine: "api" | "gemini")로 번역할 때의 예상액.
    이 프로젝트에서 같은 모델로 번역한 기록이 있으면 실제 ÷ 어림의 비율로 맞춘다."""
    if not texts:
        return 0.0
    model = spend_model(engine, model)  # 기록도 그 이름으로 남는다
    est = _raw_estimate(model, len(texts), sum(map(len, texts)), -(-len(texts) // BATCH_CELLS), engine)
    try:
        past = _load_spend(project_dir).get(model)
    except OSError:
        past = None
    if past and past["cells"] >= SPEND_MIN_CELLS and past["spent_usd"] > 0:
        est *= past["spent_usd"] / _raw_estimate(model, past["cells"], past["chars"], past["batches"], engine)
    return est


def _stale(entry: dict, source: str, glossary: list[dict]) -> bool:
    """캐시된 번역을 만든 뒤 이 원문에 든 용어의 확정 번역이 바뀌었으면 다시 번역한다."""
    used = entry.get("terms_used", {})
    return any(used.get(t["source"]) != t["ko"] for t in terms_in(source, glossary))


_BRACKETS = (("「", "」", "“", "”"), ("『", "』", "‘", "’"))


def keep_brackets(source: str, ko: str) -> str:
    """원문의 「」·『』를 번역이 “ ”·‘ ’로 바꿨으면 원래 괄호로 되돌린다 (원문에 없는 따옴표는 그대로)."""
    for o, c, qo, qc in _BRACKETS:
        n = source.count(o)
        if (n and o not in ko and qo not in source and ko.count(qo) == n
                and ko.count(qc) == source.count(c)):
            ko = ko.replace(qo, o).replace(qc, c)
    return ko


# 낱말을 묶은 대괄호 한 쌍. [[아이콘]]은 먼저 _PLACEHOLDER로 가려 괄호로 세지 않는다
_SQUARE = re.compile(r"[\[［【〔]([^\[\]［］【】〔〕]*)[\]］】〕]")
_PLACEHOLDER = re.compile(r"\[\[[^\[\]]*\]\]")
_HIDDEN = chr(0xE000)  # 개인용 문자: 카드 글에 나오지 않는다
_TAG = re.compile(r"</?[a-z]+\d*>")


def _bracketed(text: str) -> list[str]:
    """[[아이콘]]을 가린 글에서 대괄호 안의 말들 (서식 태그는 빼고)."""
    return [_TAG.sub("", m[1]).strip() for m in _SQUARE.finditer(text)]


def drop_added_brackets(source: str, ko: str, glossary: list[dict]) -> str:
    """원문에 없는데 번역이 붙인 [ ]를 뗀다 (작은 모델은 용어집 낱말마다 괄호를 붙인다).
    원문에도 괄호가 있으면 그 말의 번역을 묶은 것만 남긴다. 어느 것인지 다 찾지 못하거나, 원문에 든 용어의
    확정 번역에 본래 괄호가 있으면 고치지 않는다."""
    inside = _bracketed(_PLACEHOLDER.sub(_HIDDEN, source))
    shown = _PLACEHOLDER.sub(_HIDDEN, ko)
    found = _bracketed(shown)
    if len(found) <= len(inside) or any(_bracketed(t["ko"] or "") for t in terms_in(source, glossary)):
        return ko
    keep: set[int] = set()
    for word in inside:
        # 괄호 안 전체가 용어면 그 번역과 같은 것을 먼저, 없으면 안에 든 용어가 모두 쓰인 것을 남긴다
        exact = next((t["ko"] for t in glossary if t["ko"] and word in (t["source"], *t.get("variants", []))), None)
        used = [t["ko"] for t in terms_in(word, glossary) or [g for g in glossary if g["source"] in word] if t["ko"]]
        left = [(i, w) for i, w in enumerate(found) if i not in keep]
        hit = next((i for i, w in left if w == (exact or word)), None)
        if hit is None and used:
            hit = next((i for i, w in left if all(ko_term_used(k, w) for k in used)), None)
        if hit is None:
            return ko
        keep.add(hit)
    order = iter(range(len(found)))
    shown = _SQUARE.sub(lambda m: m[0] if next(order) in keep else m[1], shown)
    icons = iter(_PLACEHOLDER.findall(ko))
    return re.sub(_HIDDEN, lambda _m: next(icons), shown)


def lookup(cache: dict, source) -> dict | None:
    """원문(문자열 또는 태그 목록) -> 캐시 항목."""
    if isinstance(source, list):
        items = [cache.get(s) for s in source]
        if any(i is None for i in items):
            return None
        status = sorted({x for i in items for x in i.get("status", [])})
        return {"ko": [i["ko"] for i in items], "status": status,
                "josa_fixed": [x for i in items for x in i.get("josa_fixed") or []],
                "terms_used": {k: v for i in items for k, v in i.get("terms_used", {}).items()}}
    return cache.get(source)


# ---------------------------------------------------------------- 실행
@dataclass
class TranslateResult:
    state: str  # done | paused | blocked
    cells: int = 0  # 번역할 서로 다른 원문 수
    from_glossary: int = 0  # 용어집으로 바로 정한 칸
    translated: int = 0  # 이번에 모델로 번역한 칸
    cached: int = 0  # 이미 번역되어 있던 칸
    failed: int = 0  # 묶음의 답이 깨져 번역하지 못한 칸
    term_mismatch: list[str] = field(default_factory=list)  # 고쳐 달라고 해도 남은 용어 불일치 원문
    icon_mismatch: list[str] = field(default_factory=list)
    leftover: list[str] = field(default_factory=list)  # 다시 번역해도 일본어가 남은 원문
    josa_wrong: list[str] = field(default_factory=list)  # 조사를 확인할 원문 (예전 번역: 고치지 않고 표시만)
    josa_fixed: list[str] = field(default_factory=list)  # 이번에 조사를 고친 원문
    cleaned: dict[str, tuple[str, str]] = field(default_factory=dict)  # 괄호·‘을/를’을 바로잡은 저장된 번역 {원문: (예전, 새)}
    clean_waiting: int = 0  # 바로잡을 것이 있지만 clean_saved가 꺼져 다음 실행으로 미룬 칸
    restated: int = 0  # 저장된 용어집 칸 중 상태가 바뀐 칸 (번역은 그대로여도 검수 엑셀을 다시 만든다)
    reason: str = ""
    retry_after: str | None = None
    equiv_usd: float = 0.0
    spent_usd: float = 0.0
    excel_note: str = ""  # 이미 있던 검수 엑셀을 새 번역으로 다시 만들지 못했을 때 (열려 있음 등)


def unique_sources(sources) -> list[tuple[str, str, str]]:
    """[(원문, 영역 이름, 종류)] 서로 다른 원문만. 태그 목록은 라벨 하나하나를 원문으로."""
    out, seen = [], set()
    for s in sources:
        texts = s.text if isinstance(s.text, list) else [s.text]
        for t in texts:
            if t and t not in seen:
                seen.add(t)
                out.append((t, s.region, s.kind))
    return out


def _icon_hint(batch, icons: dict | None) -> str:
    """묶음에 나오는 아이콘의 뜻 (조사 고르기와 보조형/대체형 판단에 쓴다)."""
    names = sorted({n for text, _r, _k in batch for n in _ICON.findall(text)})
    if not names or not icons:
        return ""
    info = {n: icons.get(n, {}).get("meaning", "") for n in names}
    return ("\nIcon meanings (keep each [[name]] exactly as written; when an icon stands alone for a noun, pick the "
            "Korean particle after it as if it were the Korean word for its meaning): "
            + json.dumps(info, ensure_ascii=False))


def _sent_model(client, model: str) -> str:
    """로그에 남길, 실제로 보내는 모델 이름 (Gemini는 Claude 모델 ID를 자기 모델로 바꿔 보낸다)."""
    from app.extract import actual_model

    return actual_model(client, model)


@eventlog.traced("file", lambda project_dir, sources, glossary, client, model, **k: {
    "step": "translate", **eventlog.where(project_dir), "model": _sent_model(client, model), "engine": getattr(client, "engine", "api")})
def run_translate(project_dir: Path, sources, glossary: list[dict], client, model: str, *,
                  game: str, work_dir: Path, progress=None, cancel=None,
                  icons: dict | None = None, by: str | None = None, clean_saved: bool = True,
                  on_cleaned=None) -> TranslateResult:
    """icons: 게임 아이콘 사전 {이름: {"meaning", ...}}. by: 캐시에 남길 번역한 이 (None이면 모델 이름).
    clean_saved: 저장된 번역의 괄호와 ‘을/를’도 바로잡는다 (검수 엑셀에 옮길 수 없을 때는 꺼서 다음 실행에 한다).
    on_cleaned: 바로잡은 번역 {원문: (전, 후)}을 저장한 직후, 모델에 묻기 전에 부른다 (묻다가 취소해도 할 일을 마치게).
    묶음 하나의 답이 깨져도(CardError) 나머지 묶음은 계속하고, 못 한 칸이 있으면 끝에 blocked로 알린다."""
    from app.extract import Paused, _iso_after, _pipelined, engine_name, extract_workers
    from app.extract_cc import CardError, NotAvailable
    from app.llm import complete_json
    from app.progress import ProgressEvent

    from app.applog import Timings

    tm = Timings(f"④ 번역 요청 [{Path(project_dir).name}] {_sent_model(client, model)}")
    cache = load_cache(project_dir)
    by_source = {t["source"]: t for t in glossary}
    items = unique_sources(sources)
    res = TranslateResult("done", cells=len(items))
    todo = []
    again_leftover: set[str] = set()  # 일본어가 남아 다시 번역하는 원문
    for text, region, kind in items:
        if text in cache and not _stale(cache[text], text, glossary):
            if cache[text].get("by") != "glossary":  # 검사 규칙이 바뀌었을 수 있으니 상태만 다시 매긴다 (모델 호출 없음)
                # 예전 번역의 “ ”도 「」로, 원문에 없는 [ ]도 떼고, ‘을/를’은 하나로 고른다
                old = cache[text]["ko"]
                new = drop_added_brackets(text, keep_brackets(text, old), glossary)
                new, picked = josa.pick_doubled(new, glossary, icons)
                # 이름을 모를 때 고른 아이콘 뒤 조사는 뜻을 적은 뒤 다시 맞춘다
                new, refit = josa.refit_picked(new, cache[text].get("josa_fixed") or [], glossary, icons)
                picked += refit
                if new != old and clean_saved:
                    cache[text]["ko"] = new
                    if picked:
                        cache[text]["josa_fixed"] = (cache[text].get("josa_fixed") or []) + josa.describe(picked)
                        res.josa_fixed.append(text)
                    res.cleaned[text] = (old, new)
                elif new != old:
                    res.clean_waiting += 1
                st, missing = check(text, cache[text]["ko"], glossary, icons)
                if cache[text].get("josa_fixed"):
                    st.append(STATUS_JOSA_FIXED)  # 번역할 때 고친 표시는 그대로 둔다
                cache[text].update(status=st, missing_terms=missing)
                if STATUS_LEFTOVER in st and not cache[text].get("retried_leftover"):
                    again_leftover.add(text)  # 답을 받은 뒤에 ‘다시 해 봄’으로 적는다 (실패하면 다음에 또 묻게)
                    todo.append((text, region, kind))  # 일본어가 남은 번역은 한 번 다시 번역한다
                    continue
            else:  # 칸 전체가 확정 용어: ‘을/를’만 하나로 고르고 상태를 다시 매긴다
                old = cache[text]["ko"]
                new, picked = josa.pick_doubled(old, glossary, icons)
                if picked and clean_saved:
                    cache[text]["ko"] = new
                    res.cleaned[text] = (old, new)
                elif picked:
                    res.clean_waiting += 1
                st = _term_cell_status(cache[text]["ko"], glossary, icons)
                res.restated += st != cache[text].get("status", [])
                cache[text]["status"] = st
            res.cached += 1
            continue
        t = by_source.get(text) or next((g for g in glossary if text in g.get("variants", [])), None)
        if t and t["ko"]:  # 칸 전체가 확정 용어 (카드 이름·태그 라벨)
            ko, _picked = josa.pick_doubled(t["ko"], glossary, icons)
            # 칸 전체가 ‘문구’면 안에 든 짧은 용어도 terms_in에 나온다: 함께 적지 않으면 늘 바뀐 것으로 보고 번역할 때마다 다시 채웠다
            used = {u["source"]: u["ko"] for u in [*terms_in(text, glossary), t]}
            cache[text] = {"ko": ko, "status": _term_cell_status(ko, glossary, icons),
                           "terms_used": used, "by": "glossary", "region": region}
            res.from_glossary += 1
            continue
        todo.append((text, region, kind))
    save_cache(project_dir, cache)
    if res.cleaned and on_cleaned:
        on_cleaned(res.cleaned)

    def ask(batch, extra=""):
        from app.glossary import is_phrase

        lines, gl, phrases = [], {}, {}
        for i, (text, region, _kind) in enumerate(batch):
            lines.append(json.dumps({"id": str(i), "region": region, "source": text}, ensure_ascii=False))
            for t in terms_in(text, glossary):
                (phrases if is_phrase(t["source"], t.get("category", "")) else gl)[t["source"]] = t["ko"]
        prompt = (f"Game: {game}.\nGlossary (must use): " + json.dumps(gl, ensure_ascii=False)
                  + ("\nPreferred phrasing (follow when it reads naturally): " + json.dumps(phrases, ensure_ascii=False)
                     if phrases else "")
                  + _icon_hint(batch, icons)
                  + f"\n{extra}\nItems (JSON lines):\n" + "\n".join(lines) + "\nReturn one item per id.")
        return eventlog.labelled(complete_json, purpose="translate_retry" if extra else "translate", cells=len(batch))(
            client, model, SYSTEM_PROMPT, prompt, _schema(), work_dir)

    def work(batch):
        """묶음 하나 번역 (작업 스레드: 모델 요청과 검사만, 캐시는 건드리지 않는다).
        돌려줌: (칸별 결과, API 비용, 요금제 환산, 다시 묻다가 난 예외 또는 None, 다른 모델이 대신 답했나)."""
        def other_model() -> bool:  # Gemini: 이 스레드의 방금 답이 막힌 모델 대신 다른 모델에서 왔나
            used = getattr(client, "last_model", None) if getattr(client, "engine", "api") == "gemini" else None
            return used is not None and used != client.model_for(model)

        def made_by() -> str:  # 대신 답한 모델은 그 이름으로 남긴다 (어느 칸인지 나중에 알 수 있게)
            return f"gemini:{client.last_model}" if other_model() else by or model

        data, api, eq = ask(batch)
        fell, name = other_model(), made_by()
        got = {it["id"]: it["ko"] for it in data.get("items", [])}
        entries, retry = {}, []
        for i, (text, region, _k) in enumerate(batch):
            ko = got.get(str(i))
            if ko is None:
                continue  # 빠진 칸은 다음 실행에서 다시
            entries[text] = {**_judge_new(text, ko, glossary, icons), "by": name, "region": region,
                             "terms_used": {t["source"]: t["ko"] for t in terms_in(text, glossary)},
                             "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            if _must_retry(entries[text]["status"]):
                retry.append((text, region, _k))
        if retry:  # 한 번 더: 어긴 용어를 짚어 고쳐 달라고 한다
            notes = "; ".join(f"{t}: {', '.join(entries[t]['missing_terms']) or ('translate every Japanese word into Korean' if STATUS_LEFTOVER in entries[t]['status'] else 'keep [[icons]]')}" for t, _r, _k in retry)
            try:
                data2, api2, eq2 = ask(retry, extra=f"Previous attempt broke these required terms/icons: {notes}")
            except Exception as e:  # noqa: BLE001 - 첫 번역은 저장하고 나서 멈춘다
                return (entries, api + getattr(e, "spent_usd", 0.0), eq + getattr(e, "equiv_usd", 0.0), e,
                        fell or other_model())
            api, eq, fell = api + api2, eq + eq2, fell or other_model()
            for it in data2.get("items", []):
                # 답의 id가 숫자가 아니거나 범위 밖이면 그 답만 버린다 (예외로 멈추면 첫 번역까지 저장되지 않는다)
                rid = str(it.get("id", "")) if isinstance(it, dict) else ""
                if not (rid.isascii() and rid.isdecimal()) or int(rid) >= len(retry) \
                        or not isinstance(it.get("ko"), str):
                    continue
                text, region, _k = retry[int(rid)]
                again = _judge_new(text, it["ko"], glossary, icons)
                if len(_must_retry(again["status"])) <= len(_must_retry(entries[text]["status"])):
                    entries[text].update(again, retried=True, by=made_by())
        return entries, api, eq, None, fell

    size = BATCH_CELLS_LOCAL if getattr(client, "engine", "api") == "local" else BATCH_CELLS
    batches = [todo[i:i + size] for i in range(0, len(todo), size)]
    failed: list[str] = []  # 답이 깨진 묶음의 이유
    index = {id(b): i for i, b in enumerate(batches)}

    def before(_i, batch):
        if progress:
            progress(ProgressEvent("translate", index[id(batch)], len(batches), f"{len(batch)}칸 번역 중"))

    def finish(batch, out, exc):  # 주 스레드: 캐시 저장·비용
        if isinstance(exc, CardError):  # 이 묶음만 실패: 다른 묶음은 계속
            failed.append(str(exc))
            res.failed += len(batch)
            res.spent_usd += exc.spent_usd
            res.equiv_usd += exc.equiv_usd
            log.warning("번역 묶음 실패 (%d칸): %s", len(batch), exc)
            return
        if exc is not None:
            raise exc
        entries, api, eq, late, fell_back = out
        res.spent_usd += api
        # API 키 엔진만 남긴다 (estimate_usd가 예상액을 맞추는 데 쓴다). 그 엔진의 모델 이름으로 적어 섞이지 않는다.
        # Gemini가 막힌 모델 대신 다른 모델로 답했으면 적지 않는다 (싼 모델 비용이 Pro 예상을 낮추지 않게)
        eng = getattr(client, "engine", "api")
        if api > 0 and eng in ("api", "gemini") and not fell_back:
            _add_spend(project_dir, spend_model(eng, model), batch, api)
        res.equiv_usd += eq
        for t in again_leftover & set(entries):
            entries[t]["retried_leftover"] = True
        n_missing = sum(1 for t, _r, _k in batch if t not in entries)
        if n_missing:  # 모델이 빠뜨린 칸: 조용히 ‘번역 완료’가 되지 않게
            failed.append("모델의 답에 빠진 칸이 있음")
            res.failed += n_missing
        cache.update(entries)
        res.translated += sum(1 for t, _r, _k in batch if t in entries)  # 이번에 답을 받은 칸만 (예전 캐시 칸 제외)
        res.josa_fixed += [t for t, e in entries.items() if e["josa_fixed"]]
        save_cache(project_dir, cache)
        if isinstance(late, CardError):  # 고쳐 달라는 요청만 실패: 첫 번역은 어긋난 상태 표시와 함께 남는다
            log.warning("번역 다시 묻기 실패: %s", late)
        elif late is not None:
            raise late

    try:
        # 묶음 여러 개를 동시에 보낸다 (글자 추출과 같은 수: API 4, Claude Code 2)
        _pipelined(batches, lambda b: tm.timed(f"{engine_name(client)} 요청(묶음)", lambda: work(b)), finish,
                   extract_workers(getattr(client, "engine", "api")), cancel, before)
    except Paused as p:
        res.state, res.reason, res.retry_after = "paused", p.reason, _iso_after(p.retry_after_s)
        log.warning("번역 일시 정지: %s", p.reason)
    except (CardError, NotAvailable) as e:
        res.state, res.reason = "blocked", str(e)
        log.warning("번역 할 수 없음: %s", e)
    if failed and res.state == "done":
        res.state = "blocked"
        res.reason = (f"{res.failed}칸을 번역하지 못했습니다 ({failed[0]}). 나머지는 저장했으니, 다시 번역하면 "
                      "남은 칸만 합니다")
    for text, *_ in items:
        e = cache.get(text)
        if e and STATUS_TERM in e.get("status", []):
            res.term_mismatch.append(text)
        if e and STATUS_ICON in e.get("status", []):
            res.icon_mismatch.append(text)
        if e and STATUS_LEFTOVER in e.get("status", []):
            res.leftover.append(text)
        if e and STATUS_JOSA in e.get("status", []):
            res.josa_wrong.append(text)
    for kind, texts in (("용어 불일치", res.term_mismatch), ("아이콘 불일치", res.icon_mismatch),
                        ("일본어 남음", res.leftover), (STATUS_JOSA, res.josa_wrong)):
        if texts:  # 개수만: 로그에는 카드 원문을 넣지 않는다 (어느 칸인지는 번역 검수에 표시된다)
            log.warning("번역 %s %d칸", kind, len(texts))
    tm.log(상태=res.state, 칸=res.cells, 새로번역=res.translated, 저장된번역=res.cached, 용어집=res.from_glossary,
           조사보정=len(res.josa_fixed) or None,
           비용=f"${res.spent_usd:.3f}" if res.spent_usd else None,
           요금제환산=f"${res.equiv_usd:.3f}" if res.equiv_usd else None)
    return res

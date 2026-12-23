"""API 키로 쓸 때의 비용: 프로젝트 누적·예산과 시작 전 예상액 (app.costs)."""

from __future__ import annotations

from pathlib import Path

from app import costs
from app.service import _extract, _settings, _translate_erase

RECHECK_SHARE = 0.3  # 꼼꼼히 모드에서 두 번째로 읽는 카드 몫 (기록이 없을 때의 어림)
MIN_HISTORY = 3  # 이 프로젝트에서 API로 읽은 카드가 이만큼 있으면 그 평균으로 예상한다


def uses_api() -> bool:
    """추출이나 번역을 API 키로 하나 (비용을 화면에 보일지). Gemini 엔진도 사용료를 같은 곳에 센다."""
    return _settings.get_settings().engine in ("api", "gemini") or _settings.translate_engine() in ("api", "gemini")


def api_cost(project_dir: Path | str) -> dict:
    """{"spent_usd", "budget_usd"(없으면 None)}. 이 기능이 생긴 뒤(1.57)에 쓴 것부터 센다."""
    return costs.read(Path(project_dir))


def set_api_budget(project_dir: Path | str, usd: float | None) -> dict:
    """프로젝트 예산 (None·0이면 없음). 닿으면 새 요청을 보내지 않고 state="paused"로 멈춘다."""
    return costs.set_budget(Path(project_dir), usd)


def is_budget_stop(reason: str | None) -> bool:
    """멈춘 이유가 프로젝트 예산인가."""
    return costs.BUDGET_REASON in (reason or "")


def extract_estimate(project_dir: Path | str, files: list | None = None) -> dict:
    """{"files": 파일마다 [그 쪽은 더 읽을 것이 없나, …](시험 모드로 줄이기 전), "per_card": {모드: 카드 한 장 예상액}(API 키),
    "engines": {"api"|"gemini": 그 엔진의 per_card}}.
    두 번째 확인만 남은 쪽도 읽을 것으로 세고, 실패해 다시 보내지 않는 쪽은 뺀다.
    시험 모드 장수를 창에서 바꿀 때마다 다시 읽지 않게 재료를 준다: 예상액 = 앞 n장 중 안 읽은 장수 × per_card."""
    from app import formats, workspace
    from app.extract import MODELS, ExtractState, _default_cost, load_extracted

    info = workspace.load_project_info(project_dir)
    pages, seen = [], {}
    for fd in _extract.scoped_file_dirs(info, None, files):
        done = set(load_extracted(fd)) | set(ExtractState.load(fd / "extract" / "state.json").failed)
        for f in (fd / "extract" / "pages").glob("page-*.json"):
            rec = formats.read_page(f)
            if (rec.get("recheck_pending") if rec.get("recheck") else
                    any(r.get("uncertain") for r in rec["regions"].values())):
                done.discard(rec["page"])
            if rec.get("cost_usd") and not rec.get("batch"):
                seen.setdefault(rec.get("model"), []).append(
                    rec["cost_usd"] + ((rec.get("recheck") or {}).get("cost_usd") or 0.0))
        pages.append([p in done for p in workspace.included_pages(fd, limited=False)])
    from app.llm_gemini import card_cost_estimate
    from app.settings import claude_model, gemini_model

    def per_card(to_model, default_cost) -> dict[str, float]:
        out = {}
        for mode, (first, check) in _extract.EXTRACT_MODES.items():
            m1 = to_model(MODELS[first])  # 설정 창에서 고른 저렴·고급 모델 (기록에도 그 이름이 남는다)
            m2 = to_model(MODELS[check]) if check else None
            past = seen.get(m1, [])
            out[mode] = (sum(past) / len(past) if len(past) >= MIN_HISTORY else
                         default_cost(m1) + (RECHECK_SHARE * default_cost(m2) if m2 else 0.0))
        return out

    # 엔진마다 모델 이름이 달라 기록이 섞이지 않는다 (Gemini 쪽 기록의 model은 실제로 읽은 Gemini 모델)
    engines = {"api": per_card(claude_model, _default_cost), "gemini": per_card(gemini_model, card_cost_estimate)}
    return {"files": pages, "per_card": engines["api"], "engines": engines}


def translate_estimate(project_dir: Path | str, files: list | None = None,
                       engine: str | None = None) -> dict[str, float]:
    """{번역 방식(sonnet·opus): 예상액}. 아직 번역하지 않은 원문의 글자 수로 어림하고,
    이 프로젝트의 실제 기록이 있으면 그것으로 맞춘다 (app.translate.estimate_usd).
    engine: "api" | "gemini" (None이면 설정의 번역 엔진. 그 밖의 엔진은 API 키 단가로 센다)."""
    engine = engine or _settings.translate_engine()
    from app import glossary, workspace
    from app.translate import _stale, estimate_usd, load_cache, unique_sources

    info = workspace.load_project_info(project_dir)
    terms = glossary.load_glossary(info).get("terms", [])
    sources = glossary.collect_sources(info)
    if files is not None:
        keys = {workspace.file_key(fd) for fd in _extract.scoped_file_dirs(info, None, files)}
        sources = [s for s in sources if s.key.split("#", 1)[0] in keys]
    cache = load_cache(info.dir)
    fixed = {w for t in terms if t.get("ko") for w in (t["source"], *t.get("variants", []))}
    todo = [t for t, _r, _k in unique_sources(sources)
            if t not in fixed and (t not in cache or _stale(cache[t], t, terms))]
    return {name: estimate_usd(info.dir, model, todo, engine)
            for name, model in _translate_erase.TRANSLATE_MODELS.items()}


__all__ = [
    "api_cost",
    "extract_estimate",
    "is_budget_stop",
    "set_api_budget",
    "translate_estimate",
    "uses_api",
]

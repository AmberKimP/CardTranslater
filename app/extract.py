"""3단계 텍스트 추출 (PRD 5.2): Claude 비전으로 영역별 원문을 읽는다.

카드 한 장 = 요청 한 번. 영역마다 원본 PDF를 잘라 이미지로 보내고(180도 영역은 바로 세워서),
영역별 원문을 JSON(구조화 출력)으로 받는다.

이어 하기 (토큰·크레딧·속도 제한에 걸려도):
- 결과는 카드마다 projects/<p>/extract/pages/page-NNN.json 에 바로 쓴다. 다시 실행하면 이미 읽은
  카드는 건너뛴다.
- 속도 제한(429)·과부하(529)·서버 오류·연결 오류·크레딧 부족·예산 도달이면 그 자리에서 멈추고
  state.json에 '일시 정지'와 이유를 적는다. 같은 명령을 다시 실행하면 남은 카드부터 이어 간다.
- 일괄 처리(--batch, 50% 할인): 보낸 일괄 작업 ID를 state.json에 저장한다. 앱을 껐다 켜도 그 작업의
  결과를 받아 오고, 실패·만료된 카드만 다시 보낸다.

요청·응답 처리는 client 객체로만 한다 (테스트는 가짜 client를 넣는다).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import unicodedata
from dataclasses import dataclass, field
import re
from difflib import SequenceMatcher
from pathlib import Path

from app import costs, eventlog, formats
from app.jsonio import write_json
from app.progress import Cancelled, active_cancel
from app.regions import text_only
from app.settings import claude_model

log = logging.getLogger("cardtranslater.extract")

MODELS = {  # 옵션 이름 -> 모델 ID
    "opus": "claude-opus-5-5",  # 가장 정확 (기본)
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",  # 가장 저렴
}
MODEL = MODELS["opus"]
PRICE_PER_MTOK = {  # (입력, 출력) $/100만 토큰. 일괄 처리는 절반
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),  # 요청 10만 토큰 이하 (카드 한 장은 훨씬 작다)
}
# 거절된 요청을 서버가 넘길 수 있는 모델의 단가 (비용 계산에만 쓴다. 2026-12-19 공식 가격표)
FALLBACK_PRICE_PER_MTOK = {
    "claude-opus-5": (5.0, 25.0), "claude-opus-4-8": (5.0, 25.0), "claude-opus-4-7": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0), "claude-opus-4-5": (5.0, 25.0), "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-4-6": (3.0, 15.0), "claude-haiku-4-5": (1.0, 5.0),
}
CACHE_READ_RATE = {  # 캐시 읽기 단가 = 입력 단가의 몇 배 (모델마다 다르다. 2026-12-19 공식 문서)
    "claude-opus-5-5": 0.05, "claude-sonnet-5-5": 0.05,
}
CACHE_READ_RATE_OTHER = 0.1
BILLED_REFUSALS = {"bio", "frontier_llm", "reasoning_extraction"}  # 아무것도 내지 않고 거절해도 청구되는 분류
# 거절 시 서버 쪽 대체 모델(fallbacks: "default")을 쓸 수 있는 모델. Haiku는 지원하지 않는다
SERVER_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}


def resolve_model(name: str | None) -> str:
    """'opus'·'sonnet'·'haiku' 또는 모델 ID -> 모델 ID."""
    if not name:
        return MODEL
    if name in MODELS:
        return MODELS[name]
    if name in PRICE_PER_MTOK:
        return name
    raise ValueError(f"모르는 모델: {name} (opus, sonnet, haiku 중 하나)")
CROP_DPI = 400
MAX_CROP_PX = 1500  # 긴 변 상한 (API는 큰 이미지를 줄여서 본다)
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """You transcribe printed text from cropped regions of scanned board-game cards.
The source language is given in the request. Each image is one named region of the same card,
already rotated upright.

Rules:
- Copy exactly the characters printed. Do not translate, correct, normalize or complete text.
- Keep the card's line breaks: one output line per printed line, joined with \\n.
- Keep punctuation as printed (full-width 、。！？「」（）, brackets such as [4階層] or [炎], dashes such as ——).
- Region kind "tag_pills": colored rounded labels with short words. Output one label per line, left to right.
- A small picture inside a sentence (an icon standing for a word) is written [[?]] at its position.
  Never drop an icon: every picture between words must appear as [[?]] (e.g. "ごとに[[?]]を得る", not "ごとにを得る").
  A number printed on the icon itself (a coin showing 3, a tile showing 2) belongs to the icon: write only [[?]].
  A line inside the region made only of icons, signs and numbers (e.g. a coin icon followed by +2, written
  [[?]] +2) IS text: keep it as its own line. Skip only decorative art, big stat numbers printed outside the
  region's text (card corners, badges), and small icons above a title.
  Size does not matter: a row made only of icons is kept as its own line even when the icons are much bigger
  than the letters (e.g. a row of a crate with 4 beside it and a potion, above the text: 4 [[?]] [[?]]).
  Icons on different printed rows are separate icons: write one [[?]] for each, on the line of its own row.
  Never join an icon with the one above or below it into a single [[?]]. An icon beside the text, even one as
  tall as two lines, is [[?]] at the start of the line it begins on. Decorative art to skip means the card's
  illustration or background drawing, not game icons.
- An arrow or triangle printed between phrases (▶ ▸ ➤ →) is copied as that character, never as the ASCII >.
- Formatting: wrap text that looks different from the region's ordinary text:
  <b>..</b> bolder, <i>..</i> slanted, <c1>..</c1> a different color (<c2> for a second different color, in
  order of first appearance on the card).
  Tag words inside a line that differ from the rest of that line, and also tag a whole line that differs
  from the other lines of the region (e.g. a bold heading line above regular lines: "<b>During this round
  only...</b>", an italic flavor line). Tag each line separately (open and close the tag on the same line).
  Do not tag when the whole region looks the same. If nothing differs, use no tags.
- If the region has no text, return an empty string.
- Set uncertain=true when any character is hard to read or you are guessing, and say which in note.
  Write note in Korean (한국어), one short sentence; quote the printed characters as they are.
  Otherwise uncertain=false and note is an empty string."""


# ---------------------------------------------------------------- 결과·상태
@dataclass
class ExtractState:
    status: str = "idle"  # idle | running | paused | waiting_batch | done
    reason: str = ""  # 멈춘 이유 (사람이 읽는 말)
    retry_after: str | None = None  # 이 시각 뒤에 다시 실행 (ISO)
    spent_usd: float = 0.0  # API로 실제 쓴 비용
    equiv_usd: float = 0.0  # Claude Code 요금제로 읽은 분량을 API 정가로 환산 (청구되지 않음)
    batch: dict | None = None  # {"id", "pages", "submitted_at"}
    failed: dict = field(default_factory=dict)  # 쪽 -> 이유 (다시 보내지 않음; --retry-failed로 다시)

    @classmethod
    def load(cls, path: Path) -> "ExtractState":
        if path.exists():
            d = json.loads(path.read_text(encoding="utf-8"))
            d["failed"] = {int(k): v for k, v in d.get("failed", {}).items()}
            return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        return cls()

    def save(self, path: Path) -> None:
        write_json(path, self.__dict__)


class Paused(Exception):
    """API 쪽 한도(속도·크레딧)나 예산 때문에 멈춘다. 다시 실행하면 이어 간다."""

    expected_stop = True  # 이벤트 로그: 오류가 아니라 ‘멈춤’(stopped)으로 센다
    spent_usd = equiv_usd = 0.0  # 멈추기 전에 쓴 비용 (부르는 쪽이 채운다. 결과를 돌려주지 못해도 비용은 알 수 있게)

    def __init__(self, reason: str, retry_after_s: float | None = None):
        super().__init__(reason)
        self.reason = reason
        self.retry_after_s = retry_after_s


class DailyLimit(Paused):
    """이 모델의 하루 한도를 다 썼거나 한도가 아예 없다(never): 잠깐 기다려서는 풀리지 않는다."""

    never = False


class TooSlow(Paused):
    """AI 서버가 정한 시간 안에 답하지 않았다. 두 번째 확인은 그 카드만 건너뛰고 이어 간다 (run_recheck).
    model_slow: 모델이 늦은 것 (한도·네트워크 때문에 시간이 다 됐으면 False)."""

    model_slow = True


def price_of(model: str | None, default: str = MODEL) -> tuple[float, float]:
    """모델의 (입력, 출력) 단가. 날짜가 붙은 ID도 안다. 모르는 모델이면 default의 단가."""
    table = {**FALLBACK_PRICE_PER_MTOK, **PRICE_PER_MTOK}
    known = [m for m in table if (model or "").startswith(m)]
    return table[max(known, key=len)] if known else table.get(default, table[MODEL])


def message_cost(msg, model: str, batch: bool = False) -> float:
    """답 하나에 청구되는 비용. model: 요청한 모델 (답에 모델 이름이 없을 때).
    거절되어 대체 모델이 답했으면 usage에는 마지막 시도만 있다: usage.iterations의 시도마다 그 모델의 단가로 더한다.
    아무것도 내지 않고 거절한 시도는 BILLED_REFUSALS만 청구된다."""
    usage = getattr(msg, "usage", None)
    if usage is None:
        return 0.0
    tries = [t for t in getattr(usage, "iterations", None) or []
             if getattr(t, "type", "") in ("message", "fallback_message")]
    if not any(t.type == "fallback_message" for t in tries):
        tries = [usage]
    why = [getattr(getattr(b, "trigger", None), "category", None) for b in getattr(msg, "content", None) or []
           if getattr(b, "type", "") == "fallback"]  # 앞에서 거절한 시도의 까닭 (순서대로)
    total = 0.0
    for i, t in enumerate(tries):
        last = i == len(tries) - 1
        if last:
            refused = getattr(msg, "stop_reason", None) == "refusal"
            category = getattr(getattr(msg, "stop_details", None), "category", None)
        else:
            refused, category = True, why[i] if i < len(why) else None
        if refused and not getattr(t, "output_tokens", 0) and category not in BILLED_REFUSALS:
            continue
        used = getattr(t, "model", None) or (getattr(msg, "model", None) if last else None) or model
        total += cost_usd(t, used, batch, default=model)
    return total


def cost_usd(usage, model: str = MODEL, batch: bool = False, default: str = MODEL) -> float:
    pin, pout = price_of(model, default)
    # 단가와 같은 모델의 배율: 모르는 모델이면 price_of처럼 default의 것
    used = model if any((model or "").startswith(m) for m in (*PRICE_PER_MTOK, *FALLBACK_PRICE_PER_MTOK)) else default
    read_rate = next((r for m, r in CACHE_READ_RATE.items() if (used or "").startswith(m)), CACHE_READ_RATE_OTHER)
    inp = (getattr(usage, "input_tokens", 0) or 0)
    inp += (getattr(usage, "cache_creation_input_tokens", 0) or 0) * 1.25
    inp += (getattr(usage, "cache_read_input_tokens", 0) or 0) * read_rate
    out = getattr(usage, "output_tokens", 0) or 0
    c = (inp * pin + out * pout) / 1_000_000
    return c * 0.5 if batch else c


# ---------------------------------------------------------------- 요청 만들기
def ocr_excludes(template, page_no: int) -> list:
    """그 쪽의 ‘글자 읽기에서 빼기’ 보호 영역."""
    try:
        prot = template.protect_for(page_no)
    except Exception:  # noqa: BLE001
        prot = getattr(template, "protect", [])
    # icon_masks: 칸 하나를 다시 읽을 때만 가리는, 사람이 감싼 아이콘 자리 (service._cells_icons)
    return [p for p in prot if (p.extract or {}).get("ocr_exclude")] + list(getattr(template, "icon_masks", ()))


def region_crop_png(page, region, max_px: int = MAX_CROP_PX, exclude=None) -> bytes:
    """원본 쪽에서 영역을 잘라 PNG로 (180도 영역은 바로 세워서).
    exclude: 가릴 영역(보호 영역 중 ‘글자 읽기에서 빼기’). 그 자리는 그림의 바탕색으로 덮어 모델이 읽지 않게 한다."""
    import pymupdf

    from app.regions import ratio_to_pt

    rect = pymupdf.Rect(ratio_to_pt(region.rect, tuple(page.rect))) & page.rect
    dpi = CROP_DPI
    long_pt = max(rect.width, rect.height)
    if long_pt * dpi / 72 > max_px:
        dpi = int(max_px * 72 / long_pt)
    rot = int((region.style or {}).get("rotate", 0)) % 360
    mat = pymupdf.Matrix(dpi / 72, dpi / 72).prerotate(rot)
    pix = page.get_pixmap(matrix=mat, clip=rect, alpha=False)
    boxes = []
    for ex in exclude or []:
        r = pymupdf.Rect(ratio_to_pt(ex.rect, tuple(page.rect))) & rect
        if r.is_empty:
            continue
        s = dpi / 72
        x0, y0, x1, y1 = (r.x0 - rect.x0) * s, (r.y0 - rect.y0) * s, (r.x1 - rect.x0) * s, (r.y1 - rect.y0) * s
        if rot == 180:
            x0, x1 = pix.width - x1, pix.width - x0
            y0, y1 = pix.height - y1, pix.height - y0
        boxes.append((int(x0), int(y0), int(x1 + 0.999), int(y1 + 0.999)))
    if not boxes:
        return pix.tobytes("png")
    import io

    import numpy as np
    from PIL import Image

    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()
    bgc = np.median(a.reshape(-1, 3), axis=0).astype(np.uint8)  # 그림 바탕색
    for x0, y0, x1, y1 in boxes:
        a[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = bgc
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, format="PNG")
    return buf.getvalue()


def region_hint(reg) -> str:
    hint = (reg.notes or "").split(".")[0][:120]
    words = [v["text"] for v in (reg.extract or {}).get("tag_colors", [])]
    if words:
        hint += " Known label words in this game: " + ", ".join(words) + "."
    if text_only(reg):  # 영역 지정 창의 ‘아이콘: 글자만’ (기본 영역의 요청은 예전과 같다)
        hint += NO_ICON_HINT
    return hint


NO_ICON_HINT = (" This region contains text only, no inline icons: never write [[?]] here;"
                " write every printed character, including symbols, as text.")
_ICON_Q = re.compile(r"[ 　]?\[\[\?\]\][ 　]?")


def no_icon_names(project, page_no: int) -> set[str]:
    """그 카드에서 ‘글자만’으로 정한 영역 이름 (카드별 영역·따로 영역도 그 카드의 설정을 따른다)."""
    try:
        return {r.name for r in project.template.regions_for(page_no) if text_only(r)}
    except Exception:  # noqa: BLE001 — 영역 정보가 없는 가짜 프로젝트 등: 기본 동작
        return set()


def drop_unknown_icons(rec: dict) -> dict:
    """글자만 영역에 모델이 그래도 [[?]]를 적었으면 그 토큰만 뺀다 (글자는 그대로, 이름 붙은 [[이름]]은 둔다).
    뺀 개수는 note에 적어 사람이 원문 확인에서 볼 수 있게 한다. 태그 목록·빈 원문은 그대로."""
    src = rec.get("source")
    if not isinstance(src, str) or "[[?]]" not in src:
        return rec
    n = src.count("[[?]]")

    def one(m: re.Match) -> str:  # 앞뒤 빈칸이 둘 다 있으면 하나만 남긴다 ("A [[?]] B" -> "A B")
        t = m.group(0)
        return " " if t[:1] in " 　" and t[-1:] in " 　" else ""
    lines = [_ICON_Q.sub(one, ln).rstrip() for ln in src.split("\n")]
    note = (rec.get("note") or "").strip()
    extra = f"글자만 영역이라 [[?]] {n}개를 뺌"
    return {**rec, "source": "\n".join(lines), "note": f"{note}; {extra}" if note else extra}


NO_REGIONS = "영역 없음 (카드마다 영역을 정하는 그룹: 이 카드의 영역을 지정하세요)"


def build_params(project, page_no: int, src_doc, model: str = MODEL, regions=None) -> dict:
    """카드 한 장의 Messages API 요청 본문 (fallbacks·betas 제외). regions: 읽을 영역 (기본: 전부)."""
    page = src_doc[page_no - 1]
    regions = project.template.regions_for(page_no) if regions is None else regions
    lang = {"ja": "Japanese", "en": "English"}.get(project.template.source_language, project.template.source_language)
    content: list = [{"type": "text", "text": f"Source language: {lang}. Card page {page_no}. Regions follow."}]
    for reg in regions:
        content.append({"type": "text", "text": f"Region name: {reg.name} (kind: {reg.kind}). {region_hint(reg)}"})
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/png",
            "data": base64.standard_b64encode(
                region_crop_png(page, reg, exclude=ocr_excludes(project.template, page_no))).decode("ascii"),
        }})
    content.append({"type": "text", "text": "Return one entry per region, in the order given."})
    return {
        "model": claude_model(model),  # 저렴·고급 자리 -> 설정의 모델
        "max_tokens": 16000,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": content}],
        "output_config": {"format": {"type": "json_schema", "schema": output_schema(regions)}},
    }


# ---------------------------------------------------------------- 태그: 라벨 색 -> 글자 사전
TAG_COLOR_TOL = 45.0  # RGB 거리. 같은 종류 라벨의 실측 차이 ≈ 10, 다른 종류끼리 ≥ 60


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def match_tag_color(color: str, vocab: list[dict], tol: float = TAG_COLOR_TOL) -> str | None:
    """라벨 색과 가장 가까운 사전 항목의 글자 (tol 밖이면 None)."""
    c = _hex_to_rgb(color)
    best, bd = None, tol
    for v in vocab:
        d = sum((a - b) ** 2 for a, b in zip(c, _hex_to_rgb(v["color"]))) ** 0.5
        if d <= bd:
            best, bd = v["text"], d
    return best


def tags_from_colors(project, page_no: int, src_doc) -> dict:
    """색 사전이 있는 태그 영역을 색만으로 읽는다. {영역: {"source", "uncertain", "note"}} (모두 맞춘 영역만).

    스캔·ClearScan 과정에서 라벨 안 작은 흰 글자는 뭉개져 비전으로도 읽을 수 없다(2026-11-04 실측).
    대신 같은 게임에서 라벨 색과 글자는 1:1이므로 색으로 정한다. 비용이 들지 않는다.
    """
    from app.erase import detect_tag_labels

    out = {}
    page = src_doc[page_no - 1]
    for reg in project.template.regions_for(page_no):
        vocab = (reg.extract or {}).get("tag_colors")
        if reg.kind != "tag_pills" or not vocab:
            continue
        labels = detect_tag_labels(page, project.template.for_page(page_no), reg)
        words = [match_tag_color(l["color"], vocab) for l in labels]
        if labels and all(words):
            out[reg.name] = {"source": words, "uncertain": False,
                             "note": "라벨 색으로 정함: " + ", ".join(l["color"] for l in labels)}
    return out


def output_schema(regions) -> dict:
    return {
        "type": "object",
        "properties": {
            "regions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "enum": [r.name for r in regions]},
                        "text": {"type": "string"},
                        "uncertain": {"type": "boolean"},
                        "note": {"type": "string"},
                    },
                    "required": ["name", "text", "uncertain", "note"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["regions"],
        "additionalProperties": False,
    }


def parse_response(msg, region_kinds: dict, no_icons=()) -> dict:
    """응답 -> {영역: {"source", "uncertain", "note"}}. 태그 영역은 줄마다 하나씩 목록으로."""
    if getattr(msg, "stop_reason", None) == "refusal":
        raise ValueError("모델이 응답을 거절함")
    if getattr(msg, "stop_reason", None) in ("max_tokens", "model_context_window_exceeded"):
        raise ValueError(f"응답이 잘림 ({msg.stop_reason})")
    text = next(b.text for b in msg.content if getattr(b, "type", "") == "text")
    return regions_from_json(json.loads(text), region_kinds, no_icons)


def regions_from_json(data: dict, region_kinds: dict, no_icons=()) -> dict:
    """no_icons: 글자만 영역 이름 — 그 영역의 [[?]]는 뺀다 (drop_unknown_icons)."""
    out = {}
    for r in data["regions"]:
        src = r["text"]
        if region_kinds.get(r["name"]) == "tag_pills":
            src = [t.strip() for t in src.split("\n") if t.strip()]
        out[r["name"]] = {"source": src, "uncertain": bool(r["uncertain"]), "note": r["note"]}
        if r["name"] in no_icons:
            out[r["name"]] = drop_unknown_icons(out[r["name"]])
    return out


# ---------------------------------------------------------------- 저장
def extract_dir(project_root: Path) -> Path:
    return Path(project_root) / "extract"


def page_file(base: Path, page_no: int) -> Path:
    """base = 추출 폴더 (프로젝트 extract/ 또는 시험 폴더)."""
    return Path(base) / "pages" / f"page-{page_no:03d}.json"


def load_extracted(project_root: Path, base: Path | None = None) -> dict:
    """{쪽: {영역: {"source", "uncertain", "note"}}} (추출한 쪽만). base가 없으면 프로젝트 extract/."""
    out = {}
    d = Path(base or extract_dir(project_root)) / "pages"
    for f in sorted(d.glob("page-*.json")) if d.exists() else []:
        rec = formats.read_page(f)
        regions = {}
        for name, r in rec["regions"].items():  # 칸마다 1차로 읽은 모델을 붙인다 (엑셀 '원문 확인' 열)
            regions[name] = {**r, "read_by": r.get("read_by") or rec.get("model"), "engine": rec.get("engine")}
        out[int(rec["page"])] = regions
    return out


MODEL_LABEL = {"claude-sonnet-5-5": "Sonnet", "claude-opus-5-5": "Opus", "claude-haiku-5-5": "Haiku"}


def model_readings(r: dict) -> list[dict]:
    """두 번 읽기가 남긴 읽은 결과만 (칸 상태·엑셀·닮은 한자 확인에 쓴다). ‘이 칸 다시 읽기’ 결과(reread)는 뺀다.
    1.12.0은 다시 읽은 결과를 readings에 넣으면서 처음 읽은 결과 하나를 앞에 넣었다 — 두 번 읽기는 늘 둘을
    남기므로, 다시 읽기가 아닌 결과가 하나뿐이고 다시 읽기가 함께 있으면 그 하나도 뺀다."""
    rds = r.get("readings") or []
    base = [x for x in rds if not x.get("reread")]
    if len(base) == 1 and len(base) < len(rds):
        return []
    return base


def cell_rereads(r: dict) -> list[dict]:
    """‘이 칸 다시 읽기’ 결과 (예전 1.12.0이 readings 안에 넣은 것 + rereads)."""
    return [x for x in r.get("readings") or [] if x.get("reread")] + list(r.get("rereads") or [])


# ② 원문 확인에서 아이콘 자리가 바뀐 칸: 보통·정밀 읽기로 다시 읽어 결론을 못 냈거나 아직 다시 읽지 못함.
# 사람은 아이콘을 고치기 전의 원문을 본 적이 없어, 보통의 ‘결론 못 냄’(다시 봐야 함)과 나눠 보인다.
ICON_REVIEW_LABEL = "아이콘 고침 · 확인 필요"
# 아이콘이 바뀐 칸을 보통·정밀 읽기로 다시 읽어 둘이 같고 지금 원문과도 (아이콘 자리·수까지) 같아 확인이 끝남 (칸의
# icon_settled). 알림만 — 확인할 칸이 아니다 (1.24 B5)
ICON_SETTLED_LABEL = "아이콘 고침"


def verification_label(r: dict | None) -> str:
    """엑셀 '원문 확인' 열 값. r = load_extracted의 칸 하나 (없으면 손 입력)."""
    if r is None:
        return "손 입력"
    if r.get("icon_changed"):  # 사람이 원문 확인에서 저장하거나, 두 번 읽어 같으면 풀린다
        return ICON_REVIEW_LABEL
    if r.get("icon_settled"):  # 아이콘을 고친 뒤 두 번 읽어 같음 (확인 끝. 그 뒤 사람이 원문 확인에서 저장하면 풀린다)
        return ICON_SETTLED_LABEL
    if r.get("edited_by"):  # 화면에서 사람이 고친 칸
        return "사람이 고침"
    if r.get("checked_by"):  # 사람이 보고 읽은 그대로 맞다고 저장한 칸
        return "사람이 확인"
    if model_readings(r):  # 두 번째 모델로 다시 읽은 칸 (‘이 칸 다시 읽기’ 결과는 상태를 바꾸지 않는다)
        return "결론 못 냄" if r.get("uncertain") else "두 번 확인"
    if (r.get("note") or "").startswith("라벨 색"):
        return "라벨 색"
    name = MODEL_LABEL.get(r.get("read_by") or "", r.get("read_by") or "모델")
    return f"{name} 1회" + (" (확인 필요)" if r.get("uncertain") else "")


# ---------------------------------------------------------------- ‘원본 그대로’: 칸 전체 / 아이콘이 있는 문단만
# 칸의 일부 문단만 원본 그대로 둘 때 칸에 적는 값: {"lines": [남길 원문 줄 번호], "n": 정할 때 원문 줄 수}.
# 줄 번호는 source.split("\n") 기준(빈 줄 포함, 0부터)이다. ② 원문 확인에서 확정하면 [[?]]가 [[이름]]으로 바뀌거나
# 빠지지만 줄바꿈은 그대로라 번호가 맞는다. 원문 확인에서 줄 수가 바뀌면 맞출 수 없어 칸 전체를 원본 그대로 둔다
# (아이콘을 지워 버리는 것보다 안전하다).
KEEP_PARAGRAPHS = "keep_paragraphs"


def keep_row_print(row: str) -> str:
    """남길 원문 줄의 지문: 아이콘 토큰·공백·숫자를 뺀 글. ② 원문 확인에서 확정해 [[?]]가 이름으로 바뀌거나 빠지고
    아이콘에 넣은 숫자가 빠져도 같다. 원문 확인에서 줄을 고쳐 다른 문단의 줄이 이 번호로 밀려 오면 달라진다."""
    import re

    from app.icons import TOKEN_RE

    return re.sub(r"[\s0-9０-９]+", "", TOKEN_RE.sub("", row or ""))


# ‘문단마다 다른 글꼴’ 영역에서 사람이 ② 원문 확인의 [====]로 정한 문단 나눔 (1.24). 칸에 적는 값:
# 새 문단이 시작하는 원문 줄 번호 목록 (빈 줄을 뺀 줄 번호, 0부터, 정렬; 0은 적지 않음. 빈 목록 = 칸 전체가 한 문단).
# 없으면(키가 없음) typeset_layout.paragraph_spans의 기본 규칙(빈 줄·머리 줄·‘——이름’)으로 나눈다.
# 번호는 칸의 원문(source) 기준이다. 번역문·아이콘 문단만 원본 그대로인 칸의 번역 원문 등 다른 글에 쓸 때는 breaks_for_text.
PARAGRAPH_BREAKS = "paragraph_breaks"


def breaks_for_text(r: dict | None, text) -> list[int] | None:
    """칸 r의 문단 나눔(paragraph_breaks)을 글 text(그 칸의 원문·번역 원문·번역문)의 줄 번호로. 없거나 맞출 수 없으면 None
    (그러면 기본 규칙). 줄 수(빈 줄 뺌)가 원문과 같으면 그대로, 아이콘 문단만 원본 그대로인 칸의 번역 원문(남긴 줄을 뺀 글)과
    같으면 남긴 줄을 빼고 번호를 당긴다 (남긴 줄에서 시작하던 문단은 다음 남은 줄에서 시작)."""
    from app.typeset_layout import nonblank_count

    r = r or {}
    br = r.get(PARAGRAPH_BREAKS)
    src = r.get("source")
    if not isinstance(br, list) or not isinstance(src, str) or text is None:
        return None
    n_text = nonblank_count(text)
    rows = src.split("\n")
    full = [i for i, t in enumerate(rows) if t.strip()]  # 빈 줄 뺀 번호 -> 원문 줄 번호
    br = sorted({int(i) for i in br if isinstance(i, int) and 0 < int(i) < len(full)})
    if n_text == len(full):
        return br
    mode, kept = keep_state(r)
    if mode != "partial":
        return None
    kept = set(kept)
    left = [k for k, i in enumerate(full) if i not in kept]  # 남은 줄 (빈 줄 뺀 번호)
    if n_text != len(left):
        return None
    out = set()
    for b in br:
        j = next((m for m, k in enumerate(left) if k >= b), None)
        if j:
            out.add(j)
    return sorted(out)


def with_paragraph_breaks(cards: dict, extracted: dict) -> dict:
    """한글 넣기용 카드({쪽: {영역: {"ko", "source", …}}})에 칸의 문단 나눔을 붙인 새 dict (원래 dict는 그대로):
    "paragraph_breaks" = 번역문(ko) 줄 번호, "source_paragraph_breaks" = 그 칸 번역 원문(source) 줄 번호.
    번역문 나눔의 차례: 결과 보기에서 정한 것(이미 붙어 있음, card_edits) → 원문 쪽 나눔을 맞춘 것 → 없음(기본 규칙).
    맞출 수 없거나 나눔을 정하지 않은 칸은 붙이지 않는다 (기본 규칙). extracted = load_extracted."""
    out = {}
    for pno, regs in (cards or {}).items():
        row = dict(regs or {})
        cells = extracted.get(int(pno)) or {}
        for name, e in list(row.items()):
            r = cells.get(name)
            if not isinstance(e, dict) or not r or not isinstance(r.get(PARAGRAPH_BREAKS), list):
                continue
            add = {}
            ko = e.get("ko")
            if isinstance(ko, str) and not isinstance(e.get("paragraph_breaks"), list):
                # (결과 보기에서 번역문 쪽으로 정한 나눔(card_edits.apply가 붙임)이 있으면 그것을 쓴다)
                b = breaks_for_text(r, ko)
                if b is not None:
                    add["paragraph_breaks"] = b
            if isinstance(e.get("source"), str):
                b = breaks_for_text(r, e["source"])
                if b is not None:
                    add["source_paragraph_breaks"] = b
            if add:
                row[name] = {**e, **add}
        out[pno] = row
    return out


def keep_paragraph_lines(source: str | None, breaks: list[int] | None = None) -> list[int]:
    """원문에서 아이콘([[…]])이 든 문단의 줄 번호 (source.split("\n") 기준, 0부터).
    문단은 ‘문단마다 다른 글꼴’과 같은 규칙(typeset_layout.paragraph_spans, breaks = 칸의 paragraph_breaks)으로 나누되,
    아이콘·숫자·기호만 있는 줄은 따로 한 문단으로 본다 (‘いずれかを選択し実行’ 아래 아이콘 줄처럼 문장 끝 없이 이어진 아이콘
    줄이 앞 글 줄과 한 문단이 되어 글 줄까지 번역되지 않는 일이 없게). 지우기·한글 넣기는 줄 단위라 아이콘 문단이 걸친 줄은
    통째로 남긴다."""
    from app.erase_text import is_icon_line
    from app.icons import TOKEN_RE
    from app.typeset_layout import paragraph_spans

    src = source or ""
    rows, pos = [], 0
    for ln in src.split("\n"):
        rows.append((pos, pos + len(ln)))
        pos += len(ln) + 1
    units: list[list[int]] = []
    for a, b in paragraph_spans(src, breaks):
        cur: list[int] = []
        for i, (la, lb) in enumerate(rows):
            if max(a, la) >= min(b, lb):
                continue
            if is_icon_line(src[la:lb]):  # 아이콘 줄은 혼자 한 문단
                if cur:
                    units.append(cur)
                    cur = []
                units.append([i])
            else:
                cur.append(i)
        if cur:
            units.append(cur)
    out: set[int] = set()
    for u in units:
        if any(TOKEN_RE.search(src[rows[i][0]:rows[i][1]]) for i in u):
            out.update(u)
    return sorted(out)


def keep_state(r: dict | None) -> tuple[str, list[int]]:
    """칸의 ‘원본 그대로’ 상태: ("", []) 한글화함 | ("whole", []) 칸 전체 | ("partial", [남길 원문 줄 번호]) 아이콘 문단만 |
    ("broken", []) 아이콘 문단만으로 정했는데 그 뒤 원문 줄 수나 남길 줄의 글(keep_row_print)이 바뀌어 맞출 수 없음
    (칸 전체처럼 원본 그대로).
    아이콘 문단만으로 정했어도 글 줄이 모두 남길 줄이면 칸 전체와 같다 ("whole")."""
    r = r or {}
    if r.get("keep_original"):
        return "whole", []
    kp = r.get(KEEP_PARAGRAPHS)
    if not kp:
        return "", []
    src = r.get("source")
    rows = src.split("\n") if isinstance(src, str) else []
    lines = sorted({i for i in kp.get("lines") or [] if isinstance(i, int)})
    if not rows or len(rows) != kp.get("n") or not lines or lines[0] < 0 or lines[-1] >= len(rows):
        return "broken", []
    prints = kp.get("rows")
    if isinstance(prints, list) and prints != [keep_row_print(rows[i]) for i in lines]:
        # 줄 수는 같지만 남길 줄의 글이 바뀌었다 (한 문단에 줄을 더하고 다른 문단에서 뺐다): 번호가 다른 줄을 가리킨다
        return "broken", []
    if all(i in lines or not t.strip() for i, t in enumerate(rows)):
        return "whole", []
    return "partial", lines


def keep_whole(r: dict | None) -> bool:
    """칸 전체를 원본 그대로 두는가 (사람이 칸 전체로 정함, 또는 아이콘 문단만으로 정했지만 맞출 수 없거나 전부 남김)."""
    return keep_state(r)[0] in ("whole", "broken")


def translate_source(r: dict | None):
    """번역·용어집·검수 엑셀·한글 넣기에 쓸 원문. 아이콘 문단만 원본 그대로인 칸은 그 줄을 뺀 글 (번역 캐시도 이 글로 찾는다).
    칸 전체 원본 그대로인 칸도 원문 그대로 돌려준다 (빼는 것은 부르는 쪽이 keep_whole로)."""
    src = (r or {}).get("source")
    mode, lines = keep_state(r)
    if mode != "partial":
        return src
    drop = set(lines)
    return "\n".join(t for i, t in enumerate(src.split("\n")) if i not in drop).strip("\n")


def _write_page(base: Path, page_no: int, regions: dict, msg, batch: bool) -> float:
    usage = getattr(msg, "usage", None)
    c = message_cost(msg, getattr(msg, "model", MODEL), batch)
    rec = {
        "page": page_no,
        "model": getattr(msg, "model", MODEL),
        "batch": batch,
        "regions": regions,
        "usage": {k: getattr(usage, k, None) for k in ("input_tokens", "output_tokens")} if usage else None,
        "cost_usd": round(c, 6),
        "extracted_at": time.strftime("%Y-%m-%d %H:%M:%S"), formats.KEY: formats.PAGE,
    }
    f = page_file(base, page_no)
    formats.write_page(f, rec)
    return c


# ---------------------------------------------------------------- API 오류 분류
def _sent_size(params: dict) -> dict:
    """이벤트 로그: 보낸 글자 수와 그림 수 (글은 남기지 않는다)."""
    if not eventlog.enabled():
        return {}
    chars = images = 0
    todo = [params.get("system"), *(m.get("content") for m in params.get("messages") or [] if isinstance(m, dict))]
    for x in todo:
        for b in x if isinstance(x, list) else [x]:
            if isinstance(b, str):
                chars += len(b)
            elif isinstance(b, dict):
                chars += len(b.get("text") or "")
                images += b.get("type") == "image"
    return {"in_chars": chars, "images": images or None}


def _answer_size(msg) -> int | None:
    blocks = getattr(msg, "content", None)
    if not isinstance(blocks, list):
        return None
    return sum(len(t) for b in blocks if isinstance(t := getattr(b, "text", None), str))


def _sdk_retries(response) -> int | None:
    """SDK가 스스로 다시 보낸 횟수 (한도·과부하면 말없이 쉬고 다시 보낸다). 0이거나 모르면 None."""
    try:
        return int(response.request.headers.get("x-stainless-retry-count") or 0) or None
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return None


def send_message(client, params: dict, fallback: bool = False):
    """Messages API 요청 한 번. 응답이 길 수 있어(max_tokens가 크면 SDK가 스트리밍을 요구함) 스트리밍으로 받아
    완성된 메시지를 돌려준다. fallback이면 거절 시 서버가 대체 모델로 다시 하는 베타를 쓴다.
    stream이 없는 클라이언트(테스트의 가짜 등)는 create로.
    취소하면(active_cancel) 다음 응답 조각이 올 때 연결을 닫고 Cancelled: 첫 조각을 기다리는 동안은 바로 끊지 못한다."""
    # 부르는 쪽은 자리(설정 전) 모델로 정한다: 설정에서 대체를 못 쓰는 모델(Haiku 등)을 골랐으면 끈다
    fallback = fallback and params.get("model") in SERVER_FALLBACK_MODELS
    api = client.beta.messages if fallback else client.messages
    kw = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if fallback else {}
    stream = getattr(api, "stream", None)
    cancel = active_cancel()
    with eventlog.op("ai", engine="api", model=params.get("model"), **_sent_size(params)) as op:
        def log_usage(m):
            usage = getattr(m, "usage", None)
            if usage is None:
                return
            usd = message_cost(m, params.get("model", MODEL))
            costs.add(client, usd)
            if eventlog.enabled():
                op.add(**eventlog.token_counts(usage), cost_usd=round(usd, 6), out_chars=_answer_size(m))

        if cancel:
            cancel.check()  # 이미 취소함: 보내지 않는다
        costs.check(client)
        if stream is None:
            msg = api.create(**params, **kw)
        else:
            with stream(**params, **kw) as s:
                op.add(retries=_sdk_retries(getattr(s, "response", None)))
                started = False  # 첫 조각(message_start)을 받아야 그때까지의 사용량을 알 수 있다
                try:
                    for event in s:
                        kind = getattr(event, "type", "")
                        if kind == "message_start" and not started:
                            started = True
                            eventlog.mark("first_reply_ms")  # 서버가 답을 시작할 때까지
                        if cancel and cancel.cancelled and kind != "message_stop":  # 다 받았으면 버리지 않는다
                            raise Cancelled()  # with를 나가며 연결을 닫는다
                    msg = s.get_final_message()
                except Exception:  # 취소·받다가 끊김
                    if started:  # 청구될 몫의 하한: 입력은 다, 출력은 받은 만큼보다 적게 적혀 있다
                        log_usage(s.current_message_snapshot)
                    raise
        log_usage(msg)
        op.add(stop_reason=getattr(msg, "stop_reason", None))
        if cancel and cancel.cancelled:
            op.add(cancel_requested=True)  # 기다리는 사이 취소함: 요청은 잘 끝났고, 답은 대개 버려진다
        return msg


STREAM_ERROR_STATUS = {  # 응답을 받는 중에 온 오류의 종류(error.type) -> 같은 뜻의 상태 번호
    "invalid_request_error": 400, "authentication_error": 401, "billing_error": 402, "permission_error": 403,
    "not_found_error": 404, "request_too_large": 413, "rate_limit_error": 429, "api_error": 500,
    "timeout_error": 504, "overloaded_error": 529,
}


def _batch_error_type(result) -> str:
    """일괄 결과(errored)의 오류 종류. SDK는 ErrorResponse(type="error") 안의 error.type에 둔다
    (예전에는 바깥 type만 봐서 늘 "error"였고, 잘못된 요청의 카드를 실패로 두지 않아 다시 실행할 때마다 또 보냈다)."""
    outer = getattr(result, "error", None)
    inner = getattr(outer, "error", None)
    return str(getattr(inner, "type", None) or getattr(outer, "type", "") or "")


def classify_error(e: Exception) -> Paused | None:
    """멈추고 나중에 이어 할 오류면 Paused, 그 카드만 실패로 볼 오류면 None. 모델·주소를 찾지 못하면 NotAvailable을,
    그 밖은 그대로 던진다.

    응답을 받기 시작한 뒤(HTTP 200)에 난 오류는 SDK가 상태 번호 200인 APIStatusError로 던지므로 본문의 error.type
    (e.type)으로 가른다. 받는 중에 끊기면 SDK가 감싸지 않은 httpx2 오류가 그대로 온다."""
    import anthropic
    import httpx2

    def retry_after(err) -> float | None:
        try:
            v = err.response.headers.get("retry-after")
            return float(v) if v else None
        except Exception:  # noqa: BLE001
            return None

    if isinstance(e, (anthropic.APIConnectionError, httpx2.TransportError)):  # 시간 초과도 여기에 든다
        return Paused("네트워크 연결 오류", 60)
    if not isinstance(e, anthropic.APIStatusError):
        raise e
    code = e.status_code
    if code < 400:  # 받는 중에 난 오류: 종류를 모르면 서버 오류로 본다
        code = STREAM_ERROR_STATUS.get(getattr(e, "type", None) or "", 500)
    if eventlog.out_of_credit(e):
        return Paused("API 크레딧·사용 한도 부족 (충전하거나 한도를 올린 뒤 다시 실행)")
    if code == 429:
        return Paused("API 속도 제한(429)에 걸림", retry_after(e) or 60)
    if code == 408 or code >= 500:
        return Paused(f"API 서버가 바쁨·오류({code})", retry_after(e) or 120)
    if code == 404:
        from app.extract_cc import NotAvailable

        raise NotAvailable(f"이 API 키로 쓸 수 없는 모델이거나 주소가 틀렸습니다(404): {e.message}") from e
    if code == 403:  # 키에 권한이 없음 (크레딧 부족은 위에서 갈랐다): 카드마다 실패로 쌓지 않고 멈춘다
        from app.extract_cc import NotAvailable

        raise NotAvailable(f"이 API 키로는 이 요청을 할 권한이 없습니다(403): {e.message}") from e
    if code in (400, 413, 422):
        return None  # 이 카드의 요청 문제(너무 큼 등): 그 카드만 실패로 표시하고 계속
    raise e  # 키 문제(401) 등: 기다려도 안 풀린다


# 동시에 보내는 요청 수: 카드마다 Claude 응답을 기다리는 시간이 대부분이라 여러 장을 함께 보낸다.
# Claude Code(요금제)는 사용 한도·CLI 시작 비용 때문에 적게. 환경 변수 CARDTRANSLATER_EXTRACT_WORKERS로 바꾼다
# 로컬 서버는 GPU 하나로 돌므로 한 번에 하나만
# Gemini는 한도를 프로젝트 단위로 세고 무료 등급의 분당 요청 수가 낮아 둘만
EXTRACT_WORKERS = {"api": 4, "claude-code": 2, "local": 1, "gemini": 2}
# 카드 한 장씩 client.prepare_card·run_card로 읽는 엔진 (Anthropic API는 build_params·send_message)
CARD_BY_CARD_ENGINES = ("claude-code", "gemini")
ENGINE_NAMES = {"claude-code": "Claude Code", "gemini": "Gemini", "api": "Claude",
                "local": "로컬 서버"}  # 진행 글·시간 기록에 쓰는 이름


def engine_name(client) -> str:
    return ENGINE_NAMES.get(getattr(client, "engine", "api"), "Claude")


def actual_model(client, model: str) -> str:
    """client가 실제로 쓸 모델 (Gemini는 Claude 모델 ID를 자기 모델로 바꾼다: app.llm_gemini.GeminiClient.model_for.
    Claude는 저렴·고급 자리를 설정의 모델로: app.settings.claude_model)."""
    f =getattr(client, "model_for", None)
    return f(model) if callable(f) else claude_model(model)


def extract_workers(engine: str) -> int:
    v = os.environ.get("CARDTRANSLATER_EXTRACT_WORKERS", "").strip()
    if v.isdigit() and int(v) > 0:
        return int(v)
    return EXTRACT_WORKERS.get(engine, 1)


def _pipelined(todo: list, prepare, finish, workers: int, cancel=None, before=None) -> None:
    """todo의 항목을 차례로 prepare(item)(주 스레드: PDF 자르기 등)한 뒤, 돌려준 함수를 최대 workers개 스레드에서
    동시에 실행하고, 끝난 것부터 finish(item, 결과, 예외)(주 스레드: 저장·상태)를 부른다.

    - prepare가 None을 돌려주면 그 항목은 이미 처리된 것 (요청 없음).
    - before(i, item)는 보내기 전에 부른다 (예산 확인·진행 표시). 예외를 던지면 새로 보내지 않는다.
    - 작업 함수의 예외는 finish에 넘긴다. finish가 예외를 던지면(Paused 등) 새로 보내지 않고, 이미 보낸 요청은
      끝까지 받아 저장한 뒤(돈을 낸 결과를 버리지 않게) 처음 예외를 던진다.
    - cancel.check()가 던지면 기다리지 않고 바로 던진다 (보낸 요청의 결과는 버린다. claude 프로세스는 스스로
      취소를 보고 끝난다: app.progress.cancelling).
    """
    from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

    from app.progress import cancelling

    def cancellable(job):
        def run():
            with cancelling(cancel):
                return job()
        return run

    workers = max(1, workers)
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="extract")
    running: dict[Future, object] = {}
    stop: BaseException | None = None
    it = iter(enumerate(todo))
    wait_pool = True

    def settle(fut: Future) -> None:
        nonlocal stop
        item = running.pop(fut)
        exc = fut.exception()
        try:
            finish(item, None if exc else fut.result(), exc)
        except BaseException as e:  # noqa: BLE001
            if stop is None:
                stop = e

    try:
        while True:
            while stop is None and len(running) < workers:
                if cancel:
                    cancel.check()
                nxt = next(it, None)
                if nxt is None:
                    break
                i, item = nxt
                try:
                    if before:
                        before(i, item)
                    job = prepare(item)
                except BaseException as e:  # noqa: BLE001
                    stop = e
                    break
                if job is not None:
                    running[pool.submit(eventlog.bind(cancellable(job)))] = item  # 요청에도 같은 작업 id가 붙게
            if not running:
                break
            finished, _ = wait(list(running), timeout=0.2, return_when=FIRST_COMPLETED)
            if cancel and stop is None:
                cancel.check()
            for fut in finished:
                settle(fut)
        if stop is not None:
            raise stop
    except BaseException as e:
        wait_pool = e is stop  # 취소 등 밖에서 온 예외: 보낸 요청을 기다리지 않는다
        raise
    finally:
        pool.shutdown(wait=wait_pool, cancel_futures=True)


def _iso_after(seconds: float | None) -> str | None:
    if not seconds:
        return None
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + seconds))


# ---------------------------------------------------------------- 실행
@dataclass
class ExtractRunResult:
    state: str  # done | paused | waiting_batch
    done_pages: list[int]
    remaining_pages: list[int]
    failed: dict
    spent_usd: float
    reason: str = ""
    retry_after: str | None = None
    batch_id: str | None = None
    model: str = MODEL
    out_dir: Path | None = None
    engine: str = "api"
    equiv_usd: float = 0.0


@eventlog.traced("file", lambda project, pages, client, *, batch=False, model=MODEL, **k: {
    "step": "extract", **eventlog.where(project.root), "pages": len(pages), "batch": batch,
    "model": client.model_for(model) if hasattr(client, "model_for") else model,
    "engine": getattr(client, "engine", "api")})
def run_extract(project, pages: list[int], client, *, batch: bool = False, budget_usd: float | None = None,
                retry_failed: bool = False, model: str = MODEL, out_dir: Path | None = None,
                progress=None, cancel=None) -> ExtractRunResult:
    import pymupdf

    from app.progress import ProgressEvent

    engine = getattr(client, "engine", "api")
    base = Path(out_dir or extract_dir(project.root))
    spath = base / "state.json"
    st = ExtractState.load(spath)
    if retry_failed:
        st.failed = {}
    # 영역이 없어 건너뛴 카드는 그 사이 영역을 정했으면 다시 읽는다
    st.failed = {p: r for p, r in st.failed.items() if not (r == NO_REGIONS and project.template.has_regions(p))}
    kinds = {r.name: r.kind for r in project.template.regions}
    done = set(load_extracted(project.root, base))
    src_doc = pymupdf.open(stream=project.source_pdf.read_bytes(), filetype="pdf")
    from app.applog import Timings

    tm = Timings(f"① 글자 추출 [{project.root.name}]")
    done0, failed0, spent0, equiv0 = set(done), dict(st.failed), st.spent_usd, st.equiv_usd

    def remaining() -> list[int]:
        busy = set((st.batch or {}).get("pages", []))
        return [p for p in pages if p not in done and p not in st.failed and p not in busy]

    def result(state: str) -> ExtractRunResult:
        st.status = state
        st.save(spath)
        from app.applog import safe

        safe(_log_run, tm, state, st, failed0, len(done - done0), len(remaining()), engine,
             actual_model(client, model), batch, spent0, equiv0, project)
        return ExtractRunResult(state, sorted(p for p in pages if p in done), remaining(), dict(st.failed),
                                round(st.spent_usd, 4), st.reason, st.retry_after, (st.batch or {}).get("id"),
                                model, base, engine, round(st.equiv_usd, 4))

    st.status, st.reason, st.retry_after = "running", "", None
    st.save(spath)
    try:
        if engine in CARD_BY_CARD_ENGINES and not (batch and engine == "gemini"):
            return _run_claude_code(project, pages, client, st, spath, done, kinds, src_doc, remaining, result,
                                    progress, cancel, model, base, tm)
        if batch:
            return _run_batch(project, pages, client, st, spath, done, kinds, src_doc, budget_usd, remaining, result,
                              progress, cancel, model, base)
        todo = remaining()
        tags_of: dict[int, dict] = {}

        def before(i, pno):
            # 예산은 보내기 전에 본다 (이미 동시에 보낸 요청 몫만큼은 넘을 수 있다)
            if budget_usd is not None and st.spent_usd >= budget_usd:
                raise Paused(f"정한 예산(${budget_usd:.2f})에 도달")
            if progress:
                progress(ProgressEvent("extract", i, len(todo), f"{pno}쪽 글자 읽는 중", pno))

        def prepare(pno):  # 주 스레드: PDF를 잘라 요청을 만든다 (PyMuPDF는 여러 스레드에서 함께 쓰면 안 된다)
            if not project.template.has_regions(pno):  # 카드별 그룹에서 아직 영역을 정하지 않은 카드
                st.failed[pno] = NO_REGIONS
                st.save(spath)
                return None
            with tm.part("원본 자르기"):
                color_tags = tags_from_colors(project, pno, src_doc)
                to_read = [r for r in project.template.regions_for(pno) if r.name not in color_tags]
                if not to_read:
                    _write_plain(base, pno, color_tags, model, "colors")
                    done.add(pno)
                    st.save(spath)
                    return None
                tags_of[pno] = color_tags
                params = build_params(project, pno, src_doc, model, to_read)
            # 거절되면 서버가 대체 모델로 다시 읽는다 (SERVER_FALLBACK_MODELS)
            return tm.timed("Claude 요청", eventlog.labelled(
                lambda: send_message(client, params, model in SERVER_FALLBACK_MODELS),
                purpose="extract", page=pno, cells=len(to_read)))

        def finish(pno, msg, exc):  # 주 스레드: 결과 저장·상태
            color_tags = tags_of.pop(pno, {})
            if exc is not None:
                if not isinstance(exc, Exception):
                    raise exc
                p = classify_error(exc)
                if p is None:
                    st.failed[pno] = f"요청 오류: {getattr(exc, 'message', exc)}"
                    log.warning("%d쪽 요청 오류 %s", pno, api_error_detail(exc))
                    st.save(spath)
                    return
                log.warning("%d쪽에서 멈춤: %s %s", pno, p.reason, api_error_detail(exc))
                raise p
            try:
                regions = {**parse_response(msg, kinds, no_icon_names(project, pno)), **color_tags}
            except (ValueError, KeyError, StopIteration, json.JSONDecodeError) as e:
                st.failed[pno] = f"응답 오류: {e}"
                st.spent_usd += message_cost(msg, claude_model(model))
                st.save(spath)
                return
            with tm.part("저장"):
                st.spent_usd += _write_page(base, pno, regions, msg, batch=False)
                done.add(pno)
                st.save(spath)

        _pipelined(todo, prepare, finish, extract_workers("api"), cancel, before)
        return result("done")
    except Paused as p:
        st.reason, st.retry_after = p.reason, _iso_after(p.retry_after_s)
        return result("paused")
    except Cancelled:  # 고장이 아니다: 읽은 카드는 저장했고 다시 실행하면 남은 카드부터
        st.status, st.reason = "paused", "취소함"
        st.save(spath)
        raise
    except Exception as e:  # noqa: BLE001
        from app.extract_cc import NotAvailable

        if not isinstance(e, NotAvailable):
            st.status = "paused"
            st.reason = f"예상하지 못한 오류: {e}"
            st.save(spath)
            log.error("글자 추출 중 예상하지 못한 오류 [%s] (읽은 카드 %d장, 남은 카드 %s)", project.root.name,
                      len(done - done0), remaining()[:10], exc_info=True)
            raise
        st.reason = str(e)
        return result("blocked")
    finally:
        src_doc.close()


def _write_reply(base: Path, pno: int, regions: dict, reply, engine: str, batch: bool) -> None:
    """한 장씩 읽는 엔진(Claude Code·Gemini)의 답을 쪽 기록으로."""
    formats.write_page(page_file(base, pno), {
        "page": pno, "engine": engine, "model": reply.model, "batch": batch, "regions": regions,
        "usage": reply.usage, "cost_usd": round(float(getattr(reply, "spent_usd", 0.0) or 0.0), 6),
        "cost_equiv_usd": round(reply.cost_equiv_usd, 6),
        "extracted_at": time.strftime("%Y-%m-%d %H:%M:%S"), formats.KEY: formats.PAGE,
    })


def _run_batch(project, pages, client, st, spath, done, kinds, src_doc, budget_usd, remaining, result,
               progress, cancel, model, base):
    """일괄 처리. 진행 중인 작업이 있으면 결과를 받아 오고, 남은 카드는 새 작업으로 보낸다."""
    from app.progress import ProgressEvent

    if getattr(client, "engine", "api") == "gemini":
        return _run_batch_gemini(project, client, st, spath, done, kinds, src_doc, budget_usd, remaining, result,
                                 progress, cancel, model, base)

    if st.batch:
        try:
            with eventlog.op("ai", engine="api", model=model, call="batch.retrieve", purpose="extract"):
                b = client.messages.batches.retrieve(st.batch["id"])
        except Exception as e:  # noqa: BLE001
            if getattr(e, "status_code", None) == 404:  # 다른 키로 보냈거나 오래되어 지워짐: 붙들고 있으면 늘 여기서 멈춘다
                gone, st.batch = st.batch["id"], None
                raise Paused(f"보낸 일괄 작업 {gone}이 이 API 키에 없음. 다시 실행하면 그 카드를 새로 보낸다") from e
            p = classify_error(e)
            raise p if p else e
        if b.processing_status != "ended":
            st.reason = f"일괄 작업 {st.batch['id']} 처리 중 (보통 1시간 안, 최대 24시간). 나중에 다시 실행하면 결과를 받아 온다"
            return result("waiting_batch")
        spent0 = st.spent_usd
        used: dict[str, int] = {}  # 이벤트 로그: 모든 카드의 토큰 합
        ends: dict[str, int] = {}  # 이벤트 로그: 답이 끝난 까닭마다 카드 수
        read = 0  # 읽은 카드 수
        with eventlog.op("ai", engine="api", model=model, call="batch.results", purpose="extract") as op:
            for r in client.messages.batches.results(st.batch["id"]):
                pno = int(r.custom_id.split("-")[1])
                kind = r.result.type
                why = (getattr(r.result.message, "stop_reason", None) or "?") if kind == "succeeded" else kind
                ends[why] = ends.get(why, 0) + 1
                if kind == "succeeded":
                    for k, n in eventlog.token_counts(getattr(r.result.message, "usage", None)).items():
                        used[k] = used.get(k, 0) + (n or 0)
                    try:
                        regions = parse_response(r.result.message, kinds, no_icon_names(project, pno))
                        ct = base / "color_tags" / f"page-{pno:03d}.json"
                        if ct.exists():
                            regions.update(json.loads(ct.read_text(encoding="utf-8")))
                    except (ValueError, KeyError, StopIteration, json.JSONDecodeError) as e:
                        st.failed[pno] = f"응답 오류: {e}"
                        st.spent_usd += message_cost(r.result.message, claude_model(model), batch=True)
                        continue
                    st.spent_usd += _write_page(base, pno, regions, r.result.message, batch=True)
                    done.add(pno)
                    read += 1
                elif kind == "errored" and _batch_error_type(r.result) in (
                        "invalid_request_error", "invalid_request", "request_too_large"):  # 다시 보내도 같다
                    st.failed[pno] = "요청 오류(일괄)"
                # 그 밖(서버 오류·취소·만료)은 남은 카드로 두어 다시 보낸다
            op.add(cards=len(st.batch["pages"]), answered=read, failed=len(st.batch["pages"]) - read, stop_reasons=ends,
                   cost_usd=round(st.spent_usd - spent0, 6), **used)
        st.batch = None
        st.save(spath)
        costs.add(client, st.spent_usd - spent0)

    todo = remaining()
    if not todo:
        return result("done")
    costs.check(client)  # 일괄 처리는 send_message를 지나지 않는다
    if budget_usd is not None:
        sent = claude_model(model)  # 기록에는 설정의 모델 이름이 남는다
        est = _avg_cost(base, sent) or _default_cost(sent) * 0.5
        can = int(max(0.0, budget_usd - st.spent_usd) // est)
        if can <= 0:
            raise Paused(f"정한 예산(${budget_usd:.2f})에 도달")
        todo = todo[:can]
    reqs = []
    for i, pno in enumerate(todo):
        if cancel:
            cancel.check()
        if progress:
            progress(ProgressEvent("extract", i, len(todo), f"{pno}쪽 일괄 요청 준비", pno))
        if not project.template.has_regions(pno):
            st.failed[pno] = NO_REGIONS
            continue
        color_tags = tags_from_colors(project, pno, src_doc)
        if color_tags:
            (base / "color_tags").mkdir(parents=True, exist_ok=True)
            (base / "color_tags" / f"page-{pno:03d}.json").write_text(
                json.dumps(color_tags, ensure_ascii=False), encoding="utf-8")
        to_read = [r for r in project.template.regions_for(pno) if r.name not in color_tags]
        reqs.append({"custom_id": f"page-{pno}", "params": build_params(project, pno, src_doc, model, to_read)})
    try:
        with eventlog.op("ai", engine="api", model=model, call="batch.create", purpose="extract", cards=len(reqs)):
            b = client.messages.batches.create(requests=reqs)
    except Exception as e:  # noqa: BLE001
        p = classify_error(e)
        raise p if p else e
    st.batch = {"id": b.id, "pages": todo, "submitted_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    st.reason = f"일괄 작업 {b.id}로 {len(todo)}장을 보냄. 나중에 다시 실행하면 결과를 받아 온다"
    return result("waiting_batch")


BATCH_FIND_GRACE_S = 300  # 만든 작업이 목록에 보이기까지 기다려 주는 초 (그 전에는 다시 보내지 않는다)
GEMINI_BATCH_LIFE_S = 48 * 3600  # 이때까지 끝나지 않은 작업은 만료된다 (공식 문서)
_GEMINI_BATCH_ENDED = {"FAILED": "실패함", "CANCELLED": "취소됨", "EXPIRED": "48시간 안에 끝나지 않아 만료됨"}


def _run_batch_gemini(project, client, st, spath, done, kinds, src_doc, budget_usd, remaining, result,
                      progress, cancel, model, base):
    """Gemini 일괄 처리 (조사 문서 6장). 흐름은 Anthropic과 같다: 진행 중인 작업이 있으면 결과를 받아 오고, 남은 카드는
    새 작업으로 보낸다. 만들기는 멱등이 아니므로 보내기 전에 st.batch(id 없이 token만)를 저장하고, 답을 못 받았으면
    다음 실행에서 token으로 찾아본 뒤에야 다시 보낸다. 두 번째 확인은 일괄로 하지 않는다 (run_recheck가 한 장씩)."""
    import uuid

    from app.extract_cc import CardError, NotAvailable
    from app.llm_gemini import BATCH_DISCOUNT, BATCH_MAX_BYTES, BatchGone, card_cost_estimate, finish_reason
    from app.progress import ProgressEvent

    gmodel = client.model_for(model)

    def to_read_of(pno: int, color_tags: dict):
        return [r for r in project.template.regions_for(pno) if r.name not in color_tags]

    def saved_tags(pno: int) -> dict:
        ct = base / "color_tags" / f"page-{pno:03d}.json"
        return json.loads(ct.read_text(encoding="utf-8")) if ct.exists() else {}

    # 작업은 만든 키(프로젝트)에서만 보인다: 키 순서를 바꿨으면 그 키를 찾아 쓴다. 뺐으면 다시 보내지 않는다 (같은 카드를
    # 두 번 청구하지 않게). 작업이 만료될 때가 지나면 잊고 새로 보낸다
    if st.batch and st.batch.get("key_id") and not client.use_batch_key(st.batch["key_id"]):
        if time.time() - st.batch.get("submitted_ts", 0) < GEMINI_BATCH_LIFE_S:
            raise Paused("일괄 작업을 보낸 Gemini API 키가 없음. 그 키를 다시 넣으면 결과를 받아 온다 "
                         "(보낸 지 48시간이 지나면 그 카드를 새로 보낸다)")
        st.batch = None
        st.save(spath)
    if st.batch and not st.batch.get("id"):  # 지난번 만들기의 답을 못 받음: 만들어졌나 먼저 본다
        with eventlog.op("ai", engine="gemini", model=gmodel, call="batch.find", purpose="extract"):
            found = client.batch_find(st.batch["token"])
        if found:
            st.batch["id"] = found
        elif time.time() - st.batch.get("submitted_ts", 0) < BATCH_FIND_GRACE_S:  # 목록에 늦게 보일 수 있다
            raise Paused("보낸 일괄 작업을 아직 찾지 못함. 몇 분 뒤 다시 실행하면 다시 찾아본다", BATCH_FIND_GRACE_S)
        else:
            st.batch = None
        st.save(spath)
    if st.batch:
        sent = st.batch.get("model") or gmodel
        try:
            with eventlog.op("ai", engine="gemini", model=sent, call="batch.get", purpose="extract"):
                get = client.batch_get if st.batch.get("key_id") else client.batch_get_any
                state, items = get(st.batch["id"])
        except BatchGone as e:  # 다른 키(프로젝트)로 보냈거나 오래되어 지워짐
            gone, st.batch = st.batch["id"], None
            raise Paused(f"보낸 일괄 작업 {gone}이 이 Gemini 키에 없음. 다시 실행하면 그 카드를 새로 보낸다") from e
        if state in _GEMINI_BATCH_ENDED:
            gone, st.batch = st.batch["id"], None
            raise Paused(f"일괄 작업 {gone}이 {_GEMINI_BATCH_ENDED[state]}. 다시 실행하면 그 카드를 새로 보낸다")
        if items is None:
            st.reason = f"일괄 작업 {st.batch['id']} 처리 중 (보통 하루 안). 나중에 다시 실행하면 결과를 받아 온다"
            return result("waiting_batch")
        spent0, sent_pages = st.spent_usd, list(st.batch["pages"])
        used: dict[str, int] = {}
        ends: dict[str, int] = {}  # 이벤트 로그: 답이 끝난 까닭마다 카드 수
        read = 0  # 읽은 카드 수
        with eventlog.op("ai", engine="gemini", model=sent, call="batch.results", purpose="extract") as op:
            by_order = len(items) == len(sent_pages) and not any(k for k, _r, _e in items)  # 키가 없을 때만 순서로
            for i, (key, resp, err) in enumerate(items):
                try:
                    pno = int(key.split("-")[1]) if key else (sent_pages[i] if by_order else None)
                except (ValueError, IndexError):
                    continue
                if pno not in sent_pages:
                    continue
                why = finish_reason(resp) or "?" if resp is not None else "errored"
                ends[why] = ends.get(why, 0) + 1
                if resp is None:
                    if err.split(" ", 1)[0] in ("400", "403", "404", "413"):  # 요청이 잘못됨: 다시 보내도 같다 (한 장씩 읽기로 다시 하면 스키마 없이도 묻는다)
                        st.failed[pno] = f"요청 오류(일괄): {err}"
                    continue  # 그 밖(서버 오류·답 없음)은 남은 카드로 두어 다시 보낸다
                tags = saved_tags(pno)
                try:
                    reply = client.batch_reply(resp, output_schema(to_read_of(pno, tags)), sent)
                except CardError as e:
                    st.failed[pno] = str(e)
                    st.spent_usd += e.spent_usd
                    continue
                for k, n in reply.usage.items():
                    if isinstance(n, int):
                        used[k] = used.get(k, 0) + n
                try:
                    regions = {**regions_from_json(reply.regions_json, kinds, no_icon_names(project, pno)), **tags}
                except (KeyError, TypeError, ValueError) as e:
                    st.failed[pno] = f"응답 오류: {e}"
                    st.spent_usd += reply.spent_usd
                    continue
                _write_reply(base, pno, regions, reply, "gemini", batch=True)
                st.spent_usd += reply.spent_usd
                done.add(pno)
                read += 1
            op.add(cards=len(sent_pages), answered=read, failed=len(sent_pages) - read, stop_reasons=ends,
                   cost_usd=round(st.spent_usd - spent0, 6),
                   tokens_in=used.get("promptTokenCount"),
                   tokens_out=(used.get("candidatesTokenCount") or 0) + (used.get("thoughtsTokenCount") or 0))
        st.batch = None
        st.save(spath)
        costs.add(client, st.spent_usd - spent0)

    todo = remaining()
    if not todo:
        return result("done")
    costs.check(client)  # 일괄 처리는 GeminiClient._ask를 지나지 않는다
    if budget_usd is not None:
        est = _avg_cost(base, gmodel) or card_cost_estimate(gmodel) * BATCH_DISCOUNT
        can = int(max(0.0, budget_usd - st.spent_usd) // est)
        if can <= 0:
            raise Paused(f"정한 예산(${budget_usd:.2f})에 도달")
        todo = todo[:can]
    items, pages_sent, size = [], [], 0
    for i, pno in enumerate(todo):
        if cancel:
            cancel.check()
        if progress:
            progress(ProgressEvent("extract", i, len(todo), f"{pno}쪽 일괄 요청 준비", pno))
        if not project.template.has_regions(pno):
            st.failed[pno] = NO_REGIONS
            continue
        color_tags = tags_from_colors(project, pno, src_doc)
        to_read = to_read_of(pno, color_tags)
        if not to_read:
            _write_plain(base, pno, color_tags, model, "colors")
            done.add(pno)
            continue
        body = client.batch_body(client.prepare_card(project, pno, src_doc, model, base, output_schema(to_read),
                                                     to_read))
        n = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
        if n > BATCH_MAX_BYTES:  # 한 장만으로 한도를 넘음: 늘 거절되어 막히지 않게
            st.failed[pno] = "일괄 요청이 너무 큼: 일괄 처리 없이 읽으세요"
            continue
        if size + n > BATCH_MAX_BYTES:  # 바로 넣기 한도: 나머지는 이 작업이 끝난 뒤 보낸다
            break
        if color_tags:
            (base / "color_tags").mkdir(parents=True, exist_ok=True)
            (base / "color_tags" / f"page-{pno:03d}.json").write_text(
                json.dumps(color_tags, ensure_ascii=False), encoding="utf-8")
        items.append((f"page-{pno}", body))
        pages_sent.append(pno)
        size += n
    if not items:
        st.save(spath)
        return result("done")
    token = uuid.uuid4().hex[:16]
    client.use_batch_key(None)  # 새 작업은 첫 키로
    st.batch = {"id": None, "token": token, "key_id": client.batch_key_id, "engine": "gemini", "model": gmodel,
                "pages": pages_sent,
                "submitted_at": time.strftime("%Y-%m-%d %H:%M:%S"), "submitted_ts": time.time()}
    st.save(spath)  # 보내기 전에: 답을 못 받아도 다음 실행이 token으로 찾는다 (두 번 청구되지 않게)
    try:
        with eventlog.op("ai", engine="gemini", model=gmodel, call="batch.create", purpose="extract",
                         cards=len(items)):
            name = client.batch_create(gmodel, items, token)
    except NotAvailable:  # 키·권한·모델 문제: 만들어지지 않았다
        st.batch = None
        st.save(spath)
        raise
    except CardError as e:
        if "거절" in str(e):  # 요청 모양을 받지 않음(400): 만들어지지 않았다
            st.batch = None
        # 그 밖(읽을 수 없는 답·이름 없는 답)은 만들어졌을 수 있다: token을 남겨 다음 실행이 먼저 찾아본다
        st.save(spath)
        raise Paused(f"일괄 작업을 만들지 못함: {e}. 일괄 처리 없이 읽으면 한 장씩 보낸다") from e
    st.batch["id"] = name
    left = len(remaining())
    st.reason = (f"일괄 작업 {name}로 {len(items)}장을 보냄. 나중에 다시 실행하면 결과를 받아 온다"
                 + (f" (남은 {left}장은 그 뒤에 보낸다)" if left else ""))
    return result("waiting_batch")


def _run_claude_code(project, pages, client, st, spath, done, kinds, src_doc, remaining, result,
                     progress, cancel, model, base, tm=None):
    """한 장씩 client.prepare_card·run_card로 읽는 엔진: Claude Code 요금제(`claude -p`)와 Gemini API 키.
    Gemini는 답(GeminiReply)에 실제로 쓴 비용(spent_usd)이 있다 (Claude Code는 요금제 환산 cost_equiv_usd만)."""
    from app.extract_cc import CardError
    from app.progress import ProgressEvent

    from app.applog import Timings

    tm = tm or Timings("① 글자 추출")
    todo = remaining()
    tags_of: dict[int, dict] = {}
    can_split = hasattr(client, "prepare_card") and hasattr(client, "run_card")
    engine = getattr(client, "engine", "claude-code")
    who = ENGINE_NAMES.get(engine, engine)

    # 지금 답을 기다리는 쪽들: 여러 장을 함께 읽을 때 마지막 쪽만 보이면 그 쪽에서 멈춘 것처럼 보인다
    reading: list[int] = []

    def before(i, pno):
        reading.append(pno)
        if progress:
            pages_txt = "·".join(map(str, sorted(reading)))
            progress(ProgressEvent("extract", i, len(todo), f"{pages_txt}쪽 글자 읽는 중 ({who})", pno))

    def prepare(pno):  # 주 스레드: 영역 이미지 만들기 (PyMuPDF)
        if not project.template.has_regions(pno):
            reading.remove(pno)  # 보내지 않는 쪽: finish가 불리지 않는다
            st.failed[pno] = NO_REGIONS
            st.save(spath)
            return None
        color_tags = tags_from_colors(project, pno, src_doc)
        to_read = [r for r in project.template.regions_for(pno) if r.name not in color_tags]
        if not to_read:
            reading.remove(pno)
            _write_plain(base, pno, color_tags, model, "colors")
            done.add(pno)
            st.save(spath)
            return None
        tags_of[pno] = color_tags
        args = (project, pno, src_doc, model, base, output_schema(to_read), to_read)
        if can_split:
            with tm.part("영역 이미지 만들기"):
                prepared = client.prepare_card(*args)
            return tm.timed(f"{who} 요청", eventlog.labelled(
                lambda: client.run_card(prepared), purpose="extract", page=pno, cells=len(to_read)))
        try:  # 나눠 부를 수 없는 클라이언트: 여기(주 스레드)서 읽는다
            with tm.part(f"{who} 요청"):
                reply = client.read_card(*args)
        except CardError as e:
            def fail(e=e):
                raise e
            return fail
        return lambda: reply

    def finish(pno, reply, exc):  # 주 스레드: 결과 저장·상태
        color_tags = tags_of.pop(pno, {})
        if pno in reading:
            reading.remove(pno)
        if exc is not None:
            if isinstance(exc, CardError):
                st.failed[pno] = str(exc)
                st.equiv_usd += exc.equiv_usd
                st.spent_usd += exc.spent_usd  # Gemini: 답이 깨져도 청구된다
                st.save(spath)
                return
            if isinstance(exc, Paused):
                log.warning("%d쪽에서 멈춤: %s", pno, exc.reason)
            raise exc  # Paused·NotAvailable 등: 멈춘다
        spent = float(getattr(reply, "spent_usd", 0.0) or 0.0)
        try:
            regions = {**regions_from_json(reply.regions_json, kinds, no_icon_names(project, pno)), **color_tags}
        except (KeyError, TypeError, ValueError) as e:
            st.failed[pno] = f"응답 오류: {e}"
            st.equiv_usd += reply.cost_equiv_usd
            st.spent_usd += spent
            st.save(spath)
            return
        _write_reply(base, pno, regions, reply, engine, batch=False)
        st.equiv_usd += reply.cost_equiv_usd
        st.spent_usd += spent
        done.add(pno)
        st.save(spath)

    _pipelined(todo, prepare, finish, extract_workers(engine), cancel, before)
    return result("done")


def api_error_detail(e: Exception) -> str:
    """API 오류를 고칠 수 있게: 종류·상태 코드·요청 ID·메시지 (요청 ID로 Anthropic에 물어볼 수 있다)."""
    bits = [type(e).__name__]
    code = getattr(e, "status_code", None)
    if code:
        bits.append(f"status={code}")
    rid = getattr(e, "request_id", None)
    if rid:
        bits.append(f"request_id={rid}")
    msg = str(getattr(e, "message", "") or e)
    return "(" + ", ".join(bits) + f") {msg[:300]}"


def _log_run(tm, state, st, failed0, n_read, n_left, engine, model, batch, spent0, equiv0, project) -> None:
    """글자 추출 한 번이 끝날 때: 새로 실패한 카드(쪽·이유), 멈춘 이유, 단계별 시간."""
    from app.applog import context

    new_failed = {p: r for p, r in st.failed.items() if failed0.get(p) != r}
    if new_failed:
        eventlog.add(failed_pages=sorted(new_failed), failed_why=sorted(set(new_failed.values()))[:5])
    with context(프로젝트=project.root.name):
        for p, r in sorted(new_failed.items()):
            log.warning("%d쪽 읽기 실패: %s", p, r)
        if state in ("paused", "blocked"):
            log.warning("글자 추출 %s: %s%s", "일시 정지" if state == "paused" else "할 수 없음", st.reason,
                        f" (다시 할 수 있는 시각 {st.retry_after})" if st.retry_after else "")
    cost = st.spent_usd - spent0
    if state == "waiting_batch" and not n_read and not new_failed:
        return  # 일괄 처리 결과를 아직 기다리는 중: 확인할 때마다 시간 줄을 쌓지 않는다
    tm.log(상태=state, 카드=f"{n_read}장 읽음", 실패=len(new_failed) or None, 남음=n_left or None,
           엔진=engine + (" 일괄" if batch else ""), 모델=model,
           동시=extract_workers(engine) if not batch else None,
           비용=f"${cost:.3f}" if cost else None,
           요금제환산=f"${st.equiv_usd - equiv0:.3f}" if st.equiv_usd - equiv0 else None)


def _write_plain(base: Path, page_no: int, regions: dict, model: str, engine: str) -> None:
    """모델을 부르지 않고 정한 결과(예: 태그만 있는 카드를 색으로) 저장."""
    rec = {"page": page_no, "engine": engine, "model": None, "batch": False, "regions": regions,
           "usage": None, "cost_usd": 0.0, "extracted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           formats.KEY: formats.PAGE}
    f = page_file(base, page_no)
    f.parent.mkdir(parents=True, exist_ok=True)
    formats.write_page(f, rec)


def learn_tag_colors(project, src_doc, known: dict, tol: float = TAG_COLOR_TOL) -> tuple[dict, list[str]]:
    """글자를 아는 카드(known: 쪽 -> {영역: [글자...]})에서 '라벨 색 -> 글자' 사전을 배운다.

    라벨 수와 글자 수가 같은 카드만 쓴다. 돌려주는 값: ({영역: [{"color", "text", "samples"}]}, 경고).
    같은 글자의 색은 평균을 낸다. 서로 다른 글자의 색이 tol 안으로 가까우면 경고한다(사전이 헷갈린다).
    """
    from app.erase import detect_tag_labels

    acc: dict = {}
    warns: list[str] = []
    for reg in project.template.regions:
        if reg.kind != "tag_pills":
            continue
        for pno, regs in sorted(known.items()):
            words = regs.get(reg.name)
            if not isinstance(words, list) or not words:
                continue
            preg = next((r for r in project.template.regions_for(pno) if r.name == reg.name), reg)  # 정렬·따로 영역
            labels = detect_tag_labels(src_doc[pno - 1], project.template.for_page(pno), preg)
            if len(labels) != len(words):
                warns.append(f"p{pno} {reg.name}: 라벨 {len(labels)}개 / 글자 {len(words)}개 -> 건너뜀")
                continue
            for lab, w in zip(labels, words):
                acc.setdefault(reg.name, {}).setdefault(w, []).append(_hex_to_rgb(lab["color"]))
    out: dict = {}
    for name, by_word in acc.items():
        items = []
        for w, cols in by_word.items():
            avg = tuple(round(sum(c[i] for c in cols) / len(cols)) for i in range(3))
            spread = max(sum((a - b) ** 2 for a, b in zip(c, avg)) ** 0.5 for c in cols)
            if spread > tol:
                warns.append(f"{name} '{w}': 색이 카드마다 많이 다름 (최대 차이 {spread:.0f})")
            items.append({"color": "#%02x%02x%02x" % avg, "text": w, "samples": len(cols)})
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                d = sum((x - y) ** 2 for x, y in zip(_hex_to_rgb(a["color"]), _hex_to_rgb(b["color"]))) ** 0.5
                if d <= tol:
                    warns.append(f"{name}: '{a['text']}'와 '{b['text']}'의 라벨 색이 비슷함 (차이 {d:.0f})")
        out[name] = sorted(items, key=lambda v: -v["samples"])
    return out, warns


def _default_cost(model: str) -> float:
    """카드 한 장 추정 비용 (입력 2,000 + 출력 600 토큰). 단가를 모르는 모델(설정 창에서 적은 ID)은 Opus 단가."""
    pin, pout = price_of(model)
    return (2000 * pin + 600 * pout) / 1_000_000


def _avg_cost(base: Path, model: str) -> float | None:
    """같은 모델로 읽은 카드의 평균 비용 (일괄 처리 가격으로 환산)."""
    costs = []
    d = Path(base) / "pages"
    for f in d.glob("page-*.json") if d.exists() else []:
        rec = formats.read_page(f)
        if rec.get("cost_usd") and rec.get("model") == model:
            costs.append(rec["cost_usd"] * (1 if rec.get("batch") else 0.5))
    return sum(costs) / len(costs) if costs else None


def api_key_source() -> tuple[str | None, str]:
    """(API 키, 어디서 찾았나). 순서: 환경 변수 -> 화면에서 저장한 키(암호화) -> .env. 키는 코드에 적지 않는다."""
    from app.credentials import load_api_key
    from app.settings import env_files

    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"], "환경 변수"
    k = load_api_key()
    if k:
        return k, "저장한 키"
    for env in env_files():
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("ANTHROPIC_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"'), ".env"
    return None, ""


def make_client(api_key: str | None = None):
    """Anthropic client. api_key가 없으면 api_key_source()에서, 그래도 없으면 `ant auth login` 프로필을 쓴다."""
    import anthropic

    key = api_key or api_key_source()[0]
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


# ---------------------------------------------------------------- 정확도 (손으로 옮긴 정답과 비교)
def _norm(s) -> str:
    if isinstance(s, list):
        s = "\n".join(s)
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("〜", "~").replace("～", "~")
    return "".join(s.split())


# 두 읽기가 문장 부호만 다를 때 고를 쪽: ‘、’와 ‘，’가 맞서면 ‘，’, ‘。’와 ‘．’가 맞서면 ‘．’ (1.24 B6).
# (NFKC는 ‘，’→‘,’·‘．’→‘.’로 바꾸지만 ‘、’·‘。’는 그대로라 _norm만으로는 다른 글로 보였다)
PUNCT_PREFER = {"、": "，", "。": "．"}
_PUNCT_SAME = {"、": ("，", ","), "。": ("．", ".")}  # 그 부호와 맞서는 것 (반각도 NFKC로 같은 글)


FORMAT_TAG_RE = re.compile(r"</?(?:b|i|c\d+)>")  # 읽기가 붙이는 서식 태그 (<b> <i> <c1>)


def _agree_norm(s) -> str:
    """두 읽기를 견줄 글: _norm에 더해 ‘、’=‘，’, ‘。’=‘．’로 보고 서식 태그는 빼고 본다 (그 차이만 있으면 같게 읽은 것).
    통째로 굵은 줄에도 태그를 붙이게 한 뒤(1.38.4) 두 모델이 태그만 다르게 붙여 ‘다르게 읽음’이 늘지 않게."""
    if isinstance(s, list):
        s = "\n".join(s)
    s = FORMAT_TAG_RE.sub("", s or "")  # 서식 태그만 다르면 같게 읽은 것 (글자는 같다. 서식은 첫 읽기를 따른다)
    for a, b in PUNCT_PREFER.items():
        s = s.replace(a, b)
    return _norm(s)


LINE_SAME = 0.6  # 두 읽기의 글 줄이 이만큼 닮으면 같은 줄로 본다 (숫자 전각/반각·글자 하나 다름은 같은 줄)


def keep_icon_lines(base, other):
    """base(정밀 읽기)가 통째로 건너뛴 아이콘 줄을 other(보통 읽기 또는 지금 원문)에서 되살린다. 되살릴 것이 없으면 base 그대로.
    아이콘만 있는 줄은 글자보다 커도 원문이다 (지시문에도 있다). 그래도 정밀 읽기가 ‘4 [[?]] [[?]]’ 줄을 빼면 원문에 [[?]]가 없어
    그 영역의 아이콘이 하나도 보이지 않았다. 글 줄이 하나씩 짝이 맞을 때만, base의 그 자리에 아이콘 줄이 없을 때만 넣는다.
    넣는 줄의 아이콘은 이름 없이 [[?]]로 (읽은 결과와 같은 모양)."""
    from app.erase_text import is_icon_line
    from app.icons import PLACEHOLDER, TOKEN_RE

    if not isinstance(base, str) or not isinstance(other, str):
        return base

    def split(text: str) -> tuple[list[str], dict[int, list[str]]]:
        """(글 줄들, {앞에 있는 글 줄 수: 그 자리의 아이콘 줄들})."""
        words, icons = [], {}
        for ln in text.split("\n"):
            if not ln.strip():
                continue
            if TOKEN_RE.search(ln) and is_icon_line(FORMAT_TAG_RE.sub("", ln)):
                icons.setdefault(len(words), []).append(
                    TOKEN_RE.sub(PLACEHOLDER, FORMAT_TAG_RE.sub("", ln)))  # 서식 태그는 줄을 넘어 짝이 어긋날 수 있다
            else:
                words.append(ln)
        return words, icons

    bw, bi = split(base)
    ow, oi = split(other)
    missing = {k: v for k, v in oi.items() if k not in bi}
    if not missing or not bw or len(bw) != len(ow):
        return base
    bare = lambda s: _agree_norm(TOKEN_RE.sub("", s))  # noqa: E731
    if any(SequenceMatcher(None, bare(x), bare(y), autojunk=False).ratio() < LINE_SAME for x, y in zip(bw, ow)):
        return base
    n_missing = sum(len(TOKEN_RE.findall(x)) for v in missing.values() for x in v)
    if len(TOKEN_RE.findall(base)) + n_missing > len(TOKEN_RE.findall(other)):
        return base  # base가 그 아이콘을 다른 곳(글 줄 속·다른 줄 사이)에 읽었다: 넣으면 두 번 들어간다
    out, seen = [], 0
    for ln in base.split("\n"):
        if ln.strip() and seen in missing:
            out += missing.pop(seen)
        out.append(ln)
        if ln.strip() and not (TOKEN_RE.search(ln) and is_icon_line(FORMAT_TAG_RE.sub("", ln))):
            seen += 1
    for k in sorted(missing):
        out += missing[k]
    return "\n".join(out)


# 문장 부호 둘레의 빈칸·전각/반각 괄호는 정밀 읽기(other)를 따른다 (두 읽기를 견줄 때는 이 차이를 보지 않는다)
SPACING_PUNCT = set("、，,。．.()（）")
FOLLOW_PRECISE = set("()（）[]［］:：")  # 전각/반각만 다르면 정밀 읽기를 따르는 부호
_PUNCT_KEY = {"、": ",", "，": ",", "。": ".", "．": ".", "（": "(", "）": ")", "［": "[", "］": "]", "：": ":"}


def compare_unit(u: str) -> str | None:
    """② 원문 확인의 빨간 글자(다른 곳)를 가를 때 글자 하나(또는 아이콘 토큰)를 무엇으로 보나: 빈칸·줄바꿈은 None(보지 않음),
    ‘、’=‘，’=‘,’ · ‘。’=‘．’=‘.’ · 괄호·콜론의 전각/반각(‘（’=‘(’ 등)은 같은 글. 숫자·글자의 전각/반각은 그대로 다른 글
    (보이게 둔다)."""
    if not u or u.isspace():
        return None
    return _PUNCT_KEY.get(u, u)


def prefer_punct(base, other):
    """base(원문으로 쓸 읽기)를 other(정밀 읽기)와 맞춰 문장 부호를 고른다 (두 읽기가 같다고 본 뒤에 부른다).
    - ‘、’와 ‘，’가 맞서면 ‘，’, ‘。’와 ‘．’가 맞서면 ‘．’ (그 부호가 있는 쪽을 따름).
    - 전각/반각만 다른 괄호 등(‘（’/‘(’, ‘：’/‘:’)은 other를 따른다.
    - 문장 부호(、，,。．.()（）) 바로 앞·뒤 빈칸이 다르면 other를 따른다 (줄바꿈이 낀 자리는 base 그대로).
    나머지 글·줄바꿈은 base 그대로. 태그 칸(목록)은 줄 수가 같을 때 줄마다."""
    if isinstance(base, list):
        if isinstance(other, list) and len(other) == len(base):
            return [prefer_punct(x, y) for x, y in zip(base, other)]
        return base
    if not isinstance(base, str) or not isinstance(other, str):
        return base
    bi = [i for i, ch in enumerate(base) if not ch.isspace()]  # 공백을 뺀 글자끼리 맞춘다
    oi = [j for j, ch in enumerate(other) if not ch.isspace()]
    if not bi or not oi:
        return base
    bs = [base[i] for i in bi]
    os_ = [other[j] for j in oi]
    chars = list(bs)
    gaps = {k: base[bi[k - 1] + 1:bi[k]] for k in range(1, len(bi))}  # k번째 글자 앞의 빈칸

    def ogap(m: int) -> str | None:
        return other[oi[m - 1] + 1:oi[m]] if 0 < m < len(oi) else None

    def follow_gap(k: int, m: int) -> None:
        if k not in gaps or ogap(m) is None:
            return
        g, h = gaps[k], ogap(m)
        if g != h and "\n" not in g and "\n" not in h:
            gaps[k] = h

    key = lambda u: unicodedata.normalize("NFKC", PUNCT_PREFER.get(u, u))  # noqa: E731 (_agree_norm과 같게 맞춤)
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, [key(c) for c in bs], [key(c) for c in os_],
                                               autojunk=False).get_opcodes():
        if tag != "equal":
            continue
        for d in range(i2 - i1):
            k, m = i1 + d, j1 + d
            ca, cb = bs[k], os_[m]
            if ca != cb:
                if ca in _PUNCT_SAME and cb in _PUNCT_SAME[ca]:
                    chars[k] = PUNCT_PREFER[ca]
                elif cb in _PUNCT_SAME and ca in _PUNCT_SAME[cb]:
                    chars[k] = PUNCT_PREFER[cb]
                elif ca in ",." and cb in PUNCT_PREFER.values():  # 반각 ‘,’·‘.’와 ‘，’·‘．’: 고른 ‘，’·‘．’
                    chars[k] = cb
                elif ca in FOLLOW_PRECISE and cb in FOLLOW_PRECISE:  # 괄호·콜론의 전각/반각: 정밀 읽기를 따름
                    chars[k] = cb
            if ca in SPACING_PUNCT or cb in SPACING_PUNCT:
                follow_gap(k, m)
                if k + 1 < len(bs) and m + 1 < len(os_):
                    follow_gap(k + 1, m + 1)
    out = [base[:bi[0]]]
    for k, ch in enumerate(chars):
        if k:
            out.append(gaps[k])
        out.append(ch)
    out.append(base[bi[-1] + 1:])
    return "".join(out)


def evaluate(extracted: dict, truth: dict) -> dict:
    """칸별 비교. truth는 samples.json의 cards (쪽 -> 카드). 공백·전각/반각 차이는 무시한다."""
    rows = []
    for pno, regs in sorted(extracted.items()):
        card = truth.get(pno) or {}
        for name, r in regs.items():
            if name not in card or card[name].get("source") is None:
                continue
            a, b = _norm(r["source"]), _norm(card[name]["source"])
            rows.append({"key": f"p{pno}#{name}", "exact": a == b,
                         "char_acc": round(SequenceMatcher(None, a, b).ratio(), 4),
                         "uncertain": r.get("uncertain", False), "got": r["source"], "truth": card[name]["source"]})
    n = len(rows)
    wrong = [r for r in rows if not r["exact"]]
    return {
        "cells": n,
        "exact_rate": round(sum(r["exact"] for r in rows) / n, 4) if n else None,
        "char_acc_mean": round(sum(r["char_acc"] for r in rows) / n, 4) if n else None,
        "wrong": len(wrong),
        "wrong_flagged_uncertain": sum(r["uncertain"] for r in wrong),
        "rows": rows,
    }


# ---------------------------------------------------------------- 두 번 확인 (불확실한 칸만 더 정확한 모델로)
def _set_pending(rec: dict, names: list[str]) -> None:
    """쪽 기록의 recheck_pending (두 번째 확인이 다시 읽을 칸). 비면 지운다."""
    if names:
        rec["recheck_pending"] = names
    else:
        rec.pop("recheck_pending", None)


RECHECK_SLOW_MAX = 2  # 두 번째 확인에서 답이 늦은 카드가 잇달아 이만큼이면 멈춘다


@dataclass
class RecheckResult:
    state: str  # done | paused | blocked
    checked_cells: int = 0
    agreed: int = 0  # 두 모델이 같게 읽어 '확인 필요'를 지운 칸
    disagreed: int = 0  # 다르게 읽어 '확인 필요'를 남긴 칸
    skipped_edited: int = 0  # 읽는 동안 사람이 고쳐 그대로 둔 칸
    daily_limit: bool = False  # 모델의 하루 한도로 멈춤 (오늘은 다시 해도 같다)
    slow_cells: int = 0  # 답이 너무 늦어 '확인 필요'로 두고 건너뛴 칸 (다시 실행하면 다시 읽는다)
    reason: str = ""
    retry_after: str | None = None
    spent_usd: float = 0.0
    equiv_usd: float = 0.0


def _read_regions_once(client, project, pno, src_doc, model, base, regions) -> tuple[dict, float, float]:
    """영역 일부만 한 번 읽는다. (영역 결과, API 비용, 요금제 환산). 이 카드만의 문제면 CardError."""
    return _prepare_read(client, project, pno, src_doc, model, base, regions)()


def _prepare_read(client, project, pno, src_doc, model, base, regions):
    """영역 일부를 읽을 요청을 만든다 (PDF를 다루므로 주 스레드에서). 돌려준 함수는 다른 스레드에서 불러도 되고,
    (영역 결과, API 비용, 요금제 환산)을 돌려준다. 이 카드만의 문제면 CardError."""
    from app.extract_cc import CardError

    kinds = {r.name: r.kind for r in project.template.regions}
    no_icons = {r.name for r in regions if text_only(r)}
    if getattr(client, "engine", "api") in CARD_BY_CARD_ENGINES:
        args = (project, pno, src_doc, model, base, output_schema(regions), regions)
        # 두 번째 확인·칸 다시 읽기: 고른 모델이 막혀도 다른 모델로 넘기지 않는다 (1차와 같은 모델로 다시 읽어
        # ‘같음’이 되면 확인한 것처럼 남고, 기록의 모델 이름도 틀린다). Gemini만 넘기기가 있다
        kw = {"fallback": False} if getattr(client, "engine", "") == "gemini" else {}
        if hasattr(client, "prepare_card") and hasattr(client, "run_card"):
            prepared = client.prepare_card(*args, **kw)
            call = lambda: client.run_card(prepared)  # noqa: E731
        else:
            reply0 = client.read_card(*args, **kw)  # 나눠 부를 수 없는 클라이언트: 여기서 읽는다
            call = lambda: reply0  # noqa: E731

        def run_cc():
            reply = call()
            spent = float(getattr(reply, "spent_usd", 0.0) or 0.0)  # Gemini만 (Claude Code는 요금제 환산뿐)
            try:
                return regions_from_json(reply.regions_json, kinds, no_icons), spent, reply.cost_equiv_usd
            except (KeyError, TypeError, ValueError) as e:
                raise CardError(f"응답 오류: {e}", spent_usd=spent, equiv_usd=reply.cost_equiv_usd) from e
        return run_cc
    params = build_params(project, pno, src_doc, model, regions)

    def run_api():
        try:
            msg = send_message(client, params, model in SERVER_FALLBACK_MODELS)
        except Exception as e:  # noqa: BLE001
            p = classify_error(e)
            if p is None:
                raise CardError(f"요청 오류: {getattr(e, 'message', e)}") from e
            raise p from e
        c = message_cost(msg, claude_model(model))
        try:
            return parse_response(msg, kinds, no_icons), c, 0.0
        except (ValueError, KeyError, StopIteration, json.JSONDecodeError) as e:
            raise CardError(f"응답 오류: {e}", spent_usd=c) from e
    return run_api


# ---------------------------------------------------------------- 닮은 한자로 잘못 읽은 것 찾기
LOOKALIKE_SIM = 0.9  # 두 한자를 그려 겹쳐 본 닮은 정도 (復·後 0.95, 未·末 0.97 / 霊·鋭 0.85, 始·拓 0.83)
LOOKALIKE_MIN_COMMON = 3  # 다른 카드에서 이만큼 나온 한자 낱말과
_KANJI = "[一-鿿々]"
_JA_FONTS = ("C:/Windows/Fonts/msgothic.ttc", "C:/Windows/Fonts/YuGothM.ttc", "C:/Windows/Fonts/meiryo.ttc")


def _kanji_font():
    from PIL import ImageFont

    if not hasattr(_kanji_font, "font"):
        _kanji_font.font = None
        for f in _JA_FONTS:  # 일본어 한자(新字体)가 모두 있는 글꼴 (한국어 글꼴에는 없는 글자가 있다)
            try:
                _kanji_font.font = ImageFont.truetype(f, 64)
                break
            except OSError:
                continue
    return _kanji_font.font


def _glyph(ch: str):
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw

    cache = _glyph.__dict__.setdefault("cache", {})
    if ch not in cache:
        im = Image.new("L", (80, 80), 0)
        ImageDraw.Draw(im).text((8, 8), ch, font=_kanji_font(), fill=255)
        ink = np.asarray(im) > 128
        cache[ch] = (ink, cv2.dilate(ink.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0)
    return cache[ch]


def look_alike(a: str, b: str) -> bool:
    """두 한자가 닮았나 (그려서 서로의 획이 상대 획 근처에 얼마나 들어오는지). 글꼴이 없으면 False."""
    if a == b or _kanji_font() is None:
        return False
    ia, da = _glyph(a)
    ib, db = _glyph(b)
    if not ia.any() or not ib.any():
        return False
    return min((ia & db).sum() / ia.sum(), (ib & da).sum() / ib.sum()) >= LOOKALIKE_SIM


def suspicious_readings(cells: dict) -> dict:
    """cells {(쪽, 영역): 원문}. 한 번만 나온 한자 두 글자 낱말이, 다른 카드에서 LOOKALIKE_MIN_COMMON번 넘게 나온
    낱말과 닮은 한 글자만 다르면 잘못 읽었을 수 있다 (예: 回後 ← 回復). {(쪽, 영역): [(읽은 것, 아마 맞는 것, 횟수)]}."""
    import re
    from collections import Counter

    pat = re.compile(f"(?=({_KANJI}{_KANJI}))")
    found = {k: [m.group(1) for m in pat.finditer(t or "")] for k, t in cells.items()}
    count = Counter(w for ws in found.values() for w in ws)
    common = [w for w, c in count.items() if c >= LOOKALIKE_MIN_COMMON]
    out: dict = {}
    for key, ws in found.items():
        for w in ws:
            if count[w] != 1:
                continue
            for o in common:
                diff = [(x, y) for x, y in zip(w, o) if x != y]
                if len(diff) == 1 and look_alike(*diff[0]):
                    out.setdefault(key, []).append((w, o, count[o]))
                    break
    return out


def _page_records(base: Path) -> dict[int, tuple[Path, dict]]:
    """추출 결과의 모든 쪽 {쪽: (파일, 내용)}. 읽지 못한 쪽은 뺀다."""
    recs = {}
    for f in sorted((Path(base) / "pages").glob("page-*.json")):
        try:
            rec = formats.read_page(f)
        except (OSError, ValueError):
            continue
        recs[int(rec["page"])] = (f, rec)
    return recs


def _mark_uncertain(rec: dict, name: str, why: str) -> None:
    """그 칸을 ‘확인 필요’로 바꾸고 이유를 앞에 적는다 (두 번째 확인이 다시 읽는다)."""
    r = rec["regions"][name]
    r["uncertain"] = True
    r["note"] = (why + " " + (r.get("note") or "")).strip()
    if rec.get("recheck"):  # 이미 두 번 읽은 카드: 이 칸만 다시 읽게 (다른 칸의 두 모델 기록은 그대로)
        pending = rec.setdefault("recheck_pending", [])
        if name not in pending:
            pending.append(name)


_FRESH_KEYS = {"source", "uncertain", "note", "lookalike", "label_missing"}  # 1차 읽기와 여기 검사들이 적는 것


def _untouched(r: dict) -> bool:
    """1차 읽기가 적은 그대로인 칸인가. 아이콘 확정·원본 그대로·사람이 고침이나 확인·두 번째 읽기는 칸에 다른 값을 남긴다.
    그런 칸을 ‘확인 필요’로 바꾸면 두 번째 확인이 칸을 통째로 새로 써서 사람이 정한 것이 사라진다 (추출을 다시 눌렀을 때)."""
    return set(r) <= _FRESH_KEYS and not re.search(r"\[\[(?!\?\]\])", str(r.get("source") or ""))


LABEL_MIN_CELLS = 5  # 이만큼의 카드가 같은 첫 줄로 시작해야 공통 라벨로 본다
LABEL_SHARE = 0.8  # 그 영역 칸 가운데 이 비율 이상
LABEL_MAX_CHARS = 20  # 라벨은 짧다 (긴 문장은 공통 첫 줄로 보지 않는다)


def missing_labels(cells: dict) -> dict:
    """cells {(쪽, 영역): 원문}. 같은 영역의 거의 모든 카드가 같은 짧은 첫 줄(색 띠 라벨: ‘プレイ時効果’)로 시작하는데 그 줄이
    없는 칸 {(쪽, 영역): (라벨, 그 줄로 시작하는 칸 수)}. 읽기가 라벨 줄을 빠뜨리고도 ‘확실함’으로 적으면 지우기·번역도 그 줄을
    모르고 지나가 라벨이 원문 그대로 남았다."""
    from collections import Counter

    by_region: dict[str, dict] = {}
    for (pno, name), text in cells.items():
        if (text or "").strip():
            by_region.setdefault(name, {})[(pno, name)] = text.strip()
    out: dict = {}
    for group in by_region.values():
        # 아래에 글이 더 있는 첫 줄만 라벨이다 (한 줄짜리 영역은 첫 줄이 값 자체라 카드마다 달라도 맞다)
        first = {k: t.split("\n", 1)[0] for k, t in group.items() if "\n" in t}
        if not first:
            continue
        label, n = Counter(_agree_norm(ln) for ln in first.values()).most_common(1)[0]
        if n < LABEL_MIN_CELLS or n < LABEL_SHARE * len(group) or not 0 < len(label) <= LABEL_MAX_CHARS \
                or "[[" in label:  # 아이콘 줄은 카드마다 다르다
            continue
        shown = FORMAT_TAG_RE.sub("", next(ln for ln in first.values() if _agree_norm(ln) == label)).strip()
        for k, t in group.items():
            # 본문 속 같은 낱말은 라벨이 아니다: 라벨로 시작하는 줄이 있는지 본다
            if not any(_agree_norm(ln).startswith(label) for ln in t.split("\n")):
                out[k] = (shown, n)
    return out


def flag_missing_labels(base: Path, pages: list[int] | None = None) -> int:
    """추출 결과(base)에서 다른 카드에 모두 있는 라벨 줄이 빠진 칸을 ‘확인 필요’로 바꾼다. 한 칸은 한 번만 ("label_missing" 기록),
    사람이 손댄 칸·두 모델이 읽은 칸은 그대로 둔다 (_untouched). 바꾼 칸 수."""
    recs = _page_records(base)
    cells = {(pno, name): r["source"] for pno, (_f, rec) in recs.items()
             for name, r in (rec.get("regions") or {}).items() if isinstance(r.get("source"), str)}
    n = 0
    for (pno, name), (label, seen) in missing_labels(cells).items():
        if pages is not None and pno not in pages:
            continue
        f, rec = recs[pno]
        r = rec["regions"][name]
        if r.get("label_missing") or not _untouched(r):
            continue
        r["label_missing"] = True
        _mark_uncertain(rec, name, f"라벨 줄이 빠졌을 수 있음: 다른 카드 {seen}장은 «{label}»로 시작함.")
        formats.write_page(f, rec, mkdir=False)
        n += 1
    if n:
        log.info("라벨 줄이 빠진 듯한 칸 %d개를 확인 필요로 표시", n)
    return n


def flag_lookalikes(base: Path, pages: list[int] | None = None) -> int:
    """추출 결과(base)에서 닮은 한자로 잘못 읽었을 법한 칸을 ‘확인 필요’로 바꾸고 이유를 남긴다 (두 번 읽기가
    다시 읽게). 한 칸은 한 번만 본다 ("lookalike" 기록). 바꾼 칸 수."""
    recs = _page_records(base)
    cells = {}
    for pno, (_f, rec) in recs.items():
        for name, r in (rec.get("regions") or {}).items():
            src = r.get("source")
            cells[(pno, name)] = "\n".join(src) if isinstance(src, list) else (src or "")
    n = 0
    for (pno, name), hits in suspicious_readings(cells).items():
        if pages is not None and pno not in pages:
            continue
        f, rec = recs[pno]
        r = rec["regions"][name]
        if r.get("lookalike") is not None or not _untouched(r):
            continue  # 이미 봤거나 사람이 손댔거나 두 모델이 읽은 칸
        r["lookalike"] = [{"read": w, "likely": o, "seen": c} for w, o, c in hits]
        why = ", ".join(f"«{w}»(다른 카드에서는 «{o}» {c}번)" for w, o, c in hits)
        _mark_uncertain(rec, name, f"닮은 한자로 잘못 읽었을 수 있음: {why}.")
        formats.write_page(f, rec, mkdir=False)
        n += 1
    if n:
        log.info("닮은 한자 의심 칸 %d개를 확인 필요로 표시", n)
    return n


@eventlog.traced("file", lambda project, pages, client, *, check_model, **k: {
    "step": "recheck", **eventlog.where(project.root), "pages": len(pages), "model": actual_model(client, check_model),
    "engine": getattr(client, "engine", "api")})
def run_recheck(project, pages: list[int], client, *, base: Path, check_model: str,
                progress=None, cancel=None) -> RecheckResult:
    """base의 추출 결과에서 '확인 필요' 칸만 check_model로 다시 읽는다. 끊겨도 다시 부르면 이어 간다.

    - 같게 읽으면(공백·전각/반각 무시) 확인 필요를 지운다.
    - 다르게 읽으면 check_model의 결과를 원문으로 쓰고, 두 결과를 note·readings에 남기고 확인 필요를 유지한다.
    - 다시 읽은 카드는 page 파일의 "recheck"에 기록해 두 번 하지 않는다.
    - 답이 너무 늦으면(TooSlow) 그 칸은 확인 필요로 두고 다음 카드로 간다. 잇달아 RECHECK_SLOW_MAX번이면 서버가
      막힌 것으로 보고 멈춘다 (카드마다 시간을 다 쓰며 기다리지 않게).
    """
    import pymupdf

    from app.extract_cc import CardError, NotAvailable
    from app.progress import ProgressEvent

    out = RecheckResult("done")
    todo = []
    for pno in pages:
        f = page_file(base, pno)
        if not f.exists():
            continue
        rec = formats.read_page(f)
        if rec.get("recheck"):  # 이미 다시 읽은 카드: 나중에 ‘닮은 한자’로 표시된 칸만
            names = [n for n in rec.get("recheck_pending") or [] if n in rec["regions"]]
        else:
            names = [n for n, r in rec["regions"].items() if r.get("uncertain")]
        if names:
            todo.append((pno, f, rec, names))
    if not todo:
        return out
    by_name_all = {r.name: r for r in project.template.regions}
    src_doc = pymupdf.open(stream=project.source_pdf.read_bytes(), filetype="pdf")
    from app.applog import Timings

    used = actual_model(client, check_model)  # 기록에 남길 이름 (Gemini는 Claude ID를 자기 모델로 바꿔 읽는다)
    tm = Timings(f"두 번째 확인 [{project.root.name}] {used}")

    def before(i, item):
        pno, _f, _rec, names = item
        if progress:
            progress(ProgressEvent("recheck", i, len(todo), f"{pno}쪽 불확실한 {len(names)}칸 다시 읽는 중", pno))

    def prepare(item):  # 주 스레드: PDF 자르기
        pno, _f, _rec, names = item
        by_name = {**by_name_all, **{r.name: r for r in project.template.regions_for(pno)}}
        regs = [by_name[n] for n in names if n in by_name]
        try:
            with tm.part("원본 자르기·요청 준비"):  # 나눠 부를 수 없는 클라이언트는 여기서 읽기까지 한다
                job = _prepare_read(client, project, pno, src_doc, check_model, base, regs)
            return tm.timed(f"{engine_name(client)} 요청", eventlog.labelled(job, purpose="recheck", page=pno, cells=len(regs)))
        except CardError as e:
            def fail(e=e):
                raise e
            return fail

    slow_run = 0  # 잇달아 늦은 카드 수

    def finish(item, got, exc):  # 주 스레드: 비교·저장
        nonlocal slow_run
        pno, f, snap, names = item
        if isinstance(exc, TooSlow):  # 쪽 파일은 그대로: 확인 필요로 남고 다음 실행이 다시 읽는다
            slow_run += 1
            out.slow_cells += len(names)
            log.warning("%d쪽 다시 읽기 건너뜀 (%s): %s", pno, ", ".join(names), exc.reason)
            if slow_run >= RECHECK_SLOW_MAX:
                raise exc
            return
        slow_run = 0
        from app.workspace import EXTRACT_LOCK

        # 쓴 비용부터 더한다 (답이 깨졌거나 그 사이 쪽이 지워졌어도 청구된다)
        second, c, eq = got if exc is None else ({}, getattr(exc, "spent_usd", 0.0), getattr(exc, "equiv_usd", 0.0))
        out.spent_usd += c
        out.equiv_usd += eq
        # Claude가 읽는 동안 ② 원문 확인 등에서 같은 쪽을 고쳤을 수 있다: 잠근 뒤 다시 읽고, 처음 읽은 뒤 바뀌지 않은
        # 칸만 고친다 (처음 읽은 내용으로 통째로 덮어쓰면 그 사이 고친 칸이 사라진다)
        with EXTRACT_LOCK:
            try:
                rec = formats.read_page(f)
            except FileNotFoundError:  # 그 사이 파일·그룹을 지움
                return
            if isinstance(exc, CardError):
                log.warning("%d쪽 다시 읽기 실패 (%s): %s", pno, ", ".join(names), exc)
                rec["recheck"] = {"model": used, "error": str(exc), "cost_usd": round(c, 6),
                                  "cost_equiv_usd": round(eq, 6), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                _set_pending(rec, [n for n in rec.get("recheck_pending") or [] if n not in names])
                formats.write_page(f, rec, mkdir=False)
                return
            if exc is not None:
                raise exc
            first_model = rec.get("model") or "1차"
            done = []
            for n in names:
                if n not in second:
                    continue
                a = rec["regions"].get(n)
                if a is None or a != snap["regions"].get(n):  # 그 사이 사람이 고친 칸: 사람 것을 둔다
                    out.skipped_edited += 1
                    continue
                b = second[n]
                done.append(n)
                out.checked_cells += 1
                readings = [{"model": first_model, "source": a["source"]},
                            {"model": used, "source": b["source"]}]
                # 문장 부호(、/，·。/．)만 다르면 같게 읽은 것으로 보고, 원문은 ‘，’·‘．’ 쪽을 쓴다 (B6)
                same = _agree_norm(a["source"]) == _agree_norm(b["source"])
                if same and not b.get("uncertain"):
                    rec["regions"][n] = {**a, "source": prefer_punct(a["source"], b["source"]), "uncertain": False,
                                         "note": f"{used}로 다시 읽어 같음", "readings": readings}
                    out.agreed += 1
                else:
                    head = ("두 모델이 같게 읽었지만 다시 읽은 모델도 확실하지 않음" if same
                            else "두 모델이 다르게 읽음")
                    # 정밀 읽기가 건너뛴 큰 아이콘 줄은 보통 읽기에서 되살린다 (확인 필요는 그대로: 사람이 본다)
                    rec["regions"][n] = {"source": keep_icon_lines(b["source"], a["source"]), "uncertain": True,
                                         "note": f"{head} ({first_model}: {a['source']} / "
                                                 f"{used}: {b['source']}). {b.get('note', '')}".strip(),
                                         "readings": readings,
                                         # 원문이 된 글을 읽은 모델 (쪽의 model은 1차). 같게 읽었으면 1차 그대로
                                         **({"read_by": used} if not same
                                            else {"read_by": a["read_by"]} if a.get("read_by") else {}),
                                         **({"rereads": a["rereads"]} if a.get("rereads") else {})}
                    out.disagreed += 1
            # 다시 읽을 칸 목록에서는 이번에 고친 칸만 뺀다: 건너뛴 칸이 아직 확인 필요이거나 읽는 동안 ‘닮은 한자’로
            # 새로 표시된 칸은 남겨 다음 두 번째 확인이 읽게 한다
            left = [n for n in rec.get("recheck_pending") or [] if n not in done]
            left += [n for n in names if n not in done and n not in left
                     and ((rec["regions"].get(n) or {}).get("uncertain"))]
            _set_pending(rec, left)
            rec["recheck"] = {"model": used, "regions": done, "cost_usd": round(c, 6),
                              "cost_equiv_usd": round(eq, 6), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            formats.write_page(f, rec, mkdir=False)

    try:
        _pipelined(todo, prepare, finish, extract_workers(getattr(client, "engine", "api")), cancel, before)
        return out
    except Paused as p:
        out.state, out.reason, out.retry_after = "paused", p.reason, _iso_after(p.retry_after_s)
        out.daily_limit = isinstance(p, DailyLimit)
        log.warning("두 번째 확인 일시 정지: %s", p.reason)
        return out
    except NotAvailable as e:
        out.state, out.reason = "blocked", str(e)
        log.warning("두 번째 확인 할 수 없음: %s", e)
        return out
    except Cancelled:
        out.state = "cancelled"  # 아래 시간 줄에 ‘done’으로 남지 않게
        raise
    finally:
        src_doc.close()
        tm.log(상태=out.state, 카드=f"{len(todo)}장", 칸=out.checked_cells, 같음=out.agreed, 다름=out.disagreed,
               늦어서건너뜀=out.slow_cells or None,
               비용=f"${out.spent_usd:.3f}" if out.spent_usd else None)

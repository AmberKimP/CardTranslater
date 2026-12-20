"""로컬 모델이 카드 그림의 글자를 얼마나 잘 읽나 (docs/로컬-추출-분석.md의 시험을 다시 하기).

    .venv/Scripts/python scripts/local_read.py                                # 설정의 로컬 모델, 파일마다 1장
    .venv/Scripts/python scripts/local_read.py --models gemma4:12b qwen3.5:9b --cards 3
    .venv/Scripts/python scripts/local_read.py --dir "<파일 폴더>"            # 한 파일만

이미 읽은 카드를 앱과 같은 지시문·영역 그림·출력 스키마로 다시 읽혀 저장된 원문과 비교한다. 프로젝트는 읽기만 하고
Claude는 부르지 않는다. 그림은 설정의 로컬 서버 주소로만 보낸다 (다른 컴퓨터의 주소면 그 컴퓨터로 간다).
카드 한 장에 모델마다 5~10초쯤 걸리고, 처음 한 장은 모델을 올리느라 더 걸린다.

- 글자는 공백·전각/반각·서식 태그·아이콘을 빼고 비교한다. 아이콘과 태그는 개수만 본다.
- 기준은 저장된 원문(대부분 Claude가 읽고 일부만 사람이 고침)이라 정답이 아니다. 모델끼리 견주는 데 쓴다.
- 칸마다의 글은 화면에 내지 않고 test_runs/local-read/<시각>.json에만 남긴다 (git에 올리지 않는 폴더).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ICON = re.compile(r"\[\[.*?\]\]")
TAG = re.compile(r"<(?:b|i|c\d+)>")
ANY_TAG = re.compile(r"</?(?:b|i|c\d+)>")


def split(source) -> tuple[str, int, int]:
    """원문(글 또는 태그 라벨 목록) -> (비교할 글자, 아이콘 수, 서식 태그 수)."""
    s = "\n".join(source) if isinstance(source, list) else source or ""
    text = unicodedata.normalize("NFKC", ANY_TAG.sub("", ICON.sub("", s)))
    return re.sub(r"\s", "", text), len(ICON.findall(s)), len(TAG.findall(s))


def compare(want, got: dict | None) -> dict:
    """저장된 원문과 모델의 답({"text", "uncertain"}, 없으면 None)을 칸 하나로 비교한다."""
    a, icons_a, tags_a = split(want)
    b, icons_b, tags_b = split(got["text"] if got else "")
    return {"missing": got is None, "exact": got is not None and a == b,
            "similar": SequenceMatcher(None, a, b, autojunk=False).ratio() if got else 0.0,
            "icons": [icons_a, icons_b], "tags": [tags_a, tags_b],
            "uncertain": bool(got and got["uncertain"]), "want": want, "got": got and got["text"]}


def spread(pages: list[int], n: int) -> list[int]:
    """앞에서 뒤까지 고르게 n장 (늘 같은 카드라 모델·버전을 견줄 수 있다)."""
    if n >= len(pages):
        return list(pages)
    return [pages[(2 * i + 1) * len(pages) // (2 * n)] for i in range(n)]


def summary(rows: list[dict]) -> dict:
    """한 모델의 칸들 -> 합계. [맞은 수, 전체]로 적는다."""
    wrong = [r for r in rows if not r["exact"]]
    icons = [r for r in rows if r["icons"][0]]
    tags = [r for r in rows if r["tags"][0]]
    cards = {(r["file"], r["page"]): r["sec"] for r in rows}
    return {"글자가 같은 칸": [len(rows) - len(wrong), len(rows)],
            "글자 유사도 평균": round(sum(r["similar"] for r in rows) / len(rows), 3),
            "아이콘 수가 맞은 칸": [sum(r["icons"][0] == r["icons"][1] for r in icons), len(icons)],
            "없는 아이콘을 넣은 칸": sum(not r["icons"][0] and r["icons"][1] > 0 for r in rows),
            "태그 수가 맞은 칸": [sum(r["tags"][0] == r["tags"][1] for r in tags), len(tags)],
            "틀린 칸 중 ‘불확실’": [sum(r["uncertain"] for r in wrong), len(wrong)],
            "답이 없는 칸": sum(r["missing"] for r in rows),
            "카드당 초": round(sum(cards.values()) / len(cards), 1)}


def agreement(a: list[dict], b: list[dict]) -> dict:
    """두 모델의 답(글자)이 같은 칸과, 그중 저장된 원문과도 같은 칸."""
    other = {(r["file"], r["page"], r["region"]): r for r in b}
    pairs = [(r, other[k]) for r in a if (k := (r["file"], r["page"], r["region"])) in other]
    same = [r for r, o in pairs if not r["missing"] and not o["missing"] and split(r["got"])[0] == split(o["got"])[0]]
    return {"답이 같은 칸": [len(same), len(pairs)], "그중 원문과 같은 칸": [sum(r["exact"] for r in same), len(same)]}


def ask(client, model: str, params: dict) -> dict:
    """앱의 추출 요청(build_params)을 OpenAI 호환 모양으로 바꿔 보낸다 -> {영역: {"text", "uncertain", …}}."""
    from app.extract_cc import CardError
    from app.llm_local import schema_error

    content = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + c["source"]["data"]}}
               if c["type"] == "image" else c for c in params["messages"][0]["content"]]
    schema = params["output_config"]["format"]["schema"]
    d = client._call("/chat/completions", {
        "model": model, "stream": False, "reasoning_effort": "none", "temperature": 0, "max_tokens": 4000,
        "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}},
        "messages": [{"role": "system", "content": params["system"]}, {"role": "user", "content": content}],
    }, client.timeout_s)
    try:
        data = json.loads(d["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, ValueError):
        raise CardError("답이 JSON이 아닙니다") from None
    if why := schema_error(data, schema):
        raise CardError(f"답이 정한 모양이 아닙니다 ({why})")
    return {r["name"]: r for r in data["regions"]}


def extracted_dirs(data_dir: Path) -> list[Path]:
    """글자를 읽어 둔 파일 폴더 (휴지통 빼고)."""
    return sorted({f.parents[2] for f in data_dir.glob("projects/*/groups/*/files/*/extract/pages/page-*.json")})


def main(argv: list[str] | None = None) -> int:
    from app import settings
    from app.extract import Paused, build_params, load_extracted
    from app.extract_cc import CardError, NotAvailable
    from app.llm_local import _Rejected, LocalClient
    from app.project import load_project

    import pymupdf

    sys.stdout.reconfigure(encoding="utf-8")
    s = settings.load()
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--models", nargs="+", default=[s.local_model] if s.local_model else None,
                    help="시험할 모델 이름들 (기본: 설정의 로컬 모델)")
    ap.add_argument("--cards", type=int, default=1, help="파일마다 읽을 카드 수 (기본 1)")
    ap.add_argument("--dir", type=Path, action="append", help="파일 폴더 (여러 번 가능, 기본: 데이터 폴더의 모든 파일)")
    a = ap.parse_args(argv)
    if not a.models:
        ap.error("설정에 로컬 모델이 없습니다. --models로 정하세요")
    if a.cards < 1:
        ap.error("--cards는 1 이상이어야 합니다")
    cards = []
    for i, fd in enumerate(a.dir or extracted_dirs(Path(s.data_dir))):
        done = load_extracted(fd)
        proj = load_project(fd) if done else None
        for page in spread(sorted(done), a.cards):
            regions = [r for r in proj.template.regions_for(page) if r.name in done[page]]
            if regions:
                with pymupdf.open(proj.source_pdf) as doc:
                    cards.append((i, page, done[page], regions, build_params(proj, page, doc, "", regions)))
    if not cards:
        print("글자를 읽어 둔 카드가 없습니다")
        return 1

    rows, failed = [], 0
    try:
        client = LocalClient(s.local_base_url, s.local_timeout_s)
        for model in a.models:  # 한 모델로 모두 읽고 다음 모델로 (GPU에 함께 올라가지 않을 수 있다)
            for i, page, saved, regions, params in cards:
                t, why, got = time.monotonic(), "", {}
                try:
                    got = ask(client, model, params)
                except (CardError, _Rejected) as e:
                    failed, why = failed + 1, str(e)
                sec = round(time.monotonic() - t, 1)
                rows += [{"model": model, "file": i, "page": page, "region": r.name, "sec": sec,
                          **compare(saved[r.name]["source"], got.get(r.name))} for r in regions]
                print(f"{model} 파일 {i + 1} {page}쪽 {sec}초{'  실패: ' + why if why else ''}", flush=True)
    except (NotAvailable, Paused) as e:
        print(f"멈춤: {e}")
        return 1
    out = ROOT / "test_runs" / "local-read" / time.strftime("%Y%m%d-%H%M%S.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    by = {m: [r for r in rows if r["model"] == m] for m in dict.fromkeys(a.models)}
    show = lambda v: f"{v[0]}/{v[1]}" if isinstance(v, list) else v  # noqa: E731
    for title, d in [*((m, summary(r)) for m, r in by.items()),
                     *((f"{x} · {y}", agreement(by[x], by[y])) for x, y in combinations(by, 2))]:
        print(f"\n[{title}]")
        for k, v in d.items():
            print(f"  {k}: {show(v)}")
    print(f"\n카드 {len(cards)}장, 실패한 요청 {failed}번. 칸마다의 글: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

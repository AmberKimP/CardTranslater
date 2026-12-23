"""프로젝트마다 API로 쓴 비용과 예산 (프로젝트 폴더의 api_cost.json).

attach(client, 폴더)로 client에 프로젝트를 달아 두면, 요청이 모두 지나는 app.extract.send_message가 보내기 전에
check(예산에 닿았으면 Paused), 받은 뒤에 add를 부른다. 스레드·작업 종류와 상관없이 한 곳에서 센다.
Claude Code·로컬 엔진은 send_message를 지나지 않으므로 세지 않는다 (따로 청구되지 않는다).
Gemini 엔진(app.llm_gemini)은 send_message를 지나지 않지만 모든 요청이 지나는 GeminiClient._ask에서 같게 센다.

파일을 잠깐 읽거나 쓰지 못해도 누적·예산을 0으로 덮어쓰지 않는다: 못 적은 몫은 _pending에 두었다가 다음에 함께 적는다.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from app.jsonio import write_json

log = logging.getLogger("cardtranslater.costs")

FILE = "api_cost.json"
BUDGET_REASON = "프로젝트 예산"  # 멈춘 이유의 머리 글 (화면이 이것으로 예산 때문에 멈춘 것을 안다)
_ATTR = "_ct_cost_dir"
_lock = threading.RLock()  # 읽기도 잡는다: Windows에서는 파일을 바꿔 쓰는 순간 읽기가 거절된다
_last: dict[Path, dict] = {}  # 마지막으로 제대로 읽거나 쓴 값
_pending: dict[Path, float] = {}  # 아직 파일에 적지 못한 비용


def project_root(where: Path | str) -> Path | None:
    """프로젝트 폴더나 그 안의 파일 폴더 -> 프로젝트 폴더 (project.json이 있는 곳). 없으면 None."""
    p = Path(where)
    return next((d for d in (p, *p.parents) if (d / "project.json").exists()), None)


def attach(client, where: Path | str):
    """이 client로 쓰는 비용을 where가 든 프로젝트에 적는다. client를 그대로 돌려준다."""
    try:
        setattr(client, _ATTR, project_root(where))
    except AttributeError:  # 속성을 받지 않는 client: 세지 않는다
        pass
    return client


def _load(root: Path) -> dict:
    """파일의 값. 없으면 빈 값, 읽지 못하면 OSError, 깨졌으면 ValueError."""
    for i in range(10):
        try:
            d = json.loads((root / FILE).read_text(encoding="utf-8"))
            break
        except FileNotFoundError:
            return {"spent_usd": 0.0, "budget_usd": None}
        except PermissionError:  # 다른 프로그램(백신·명령줄)이 잠깐 잡고 있음
            if i == 9:
                raise
            time.sleep(0.02)
    if not isinstance(d, dict):
        raise ValueError("사전이 아님")
    try:
        return {"spent_usd": float(d.get("spent_usd") or 0.0),
                "budget_usd": float(d["budget_usd"]) if d.get("budget_usd") else None}
    except TypeError as e:
        raise ValueError(str(e)) from e


def _known(root: Path) -> dict:
    return dict(_last.get(root) or {"spent_usd": 0.0, "budget_usd": None})


def read(root: Path | str) -> dict:
    """{"spent_usd": 지금까지 쓴 비용, "budget_usd": 예산 또는 None}. 읽지 못하면 마지막으로 안 값."""
    root = Path(root)
    with _lock:
        try:
            d = _load(root)
            _last[root] = dict(d)
        except (OSError, ValueError):
            log.warning("API 비용 기록을 읽지 못함: %s", root, exc_info=True)
            d = _known(root)
        d["spent_usd"] += _pending.get(root, 0.0)
        return d


def _update(root: Path, **change) -> dict:
    """파일을 읽어 못 적은 몫까지 더하고 change를 넣어 쓴다. 읽거나 쓰지 못하면 OSError (파일은 그대로)."""
    try:
        d = _load(root)
    except ValueError:  # 깨진 파일: 옆에 남기고 마지막으로 안 값에서 잇는다
        log.warning("API 비용 기록이 깨져 새로 씀: %s", root, exc_info=True)
        (root / FILE).replace(root / (FILE + ".broken"))
        d = _known(root)
    d["spent_usd"] = round(d["spent_usd"] + _pending.get(root, 0.0), 6)
    d.update(change)
    write_json(root / FILE, d, mkdir=False)
    _pending.pop(root, None)
    _last[root] = dict(d)
    return d


def set_budget(root: Path | str, usd: float | None) -> dict:
    """예산을 정한다 (None·0 이하면 없음). 지금 값(read)을 돌려준다. 저장하지 못하면 OSError."""
    with _lock:
        return _update(Path(root), budget_usd=float(usd) if usd and usd > 0 else None)


def check(client) -> None:
    """예산에 닿았으면 Paused. 이미 보낸 요청의 몫만큼은 넘을 수 있다."""
    root = getattr(client, _ATTR, None)
    if root is None:
        return
    d = read(root)
    if d["budget_usd"] is not None and d["spent_usd"] >= d["budget_usd"]:
        from app.extract import Paused

        raise Paused(f"{BUDGET_REASON} ${d['budget_usd']:.2f}에 닿음 (지금까지 ${d['spent_usd']:.2f})")


def add(client, usd: float) -> None:
    """쓴 비용을 더한다. 적지 못해도 받은 답은 쓰게 예외를 내지 않는다 (다음에 함께 적는다)."""
    root = getattr(client, _ATTR, None)
    if root is None or not usd:
        return
    with _lock:
        _pending[root] = _pending.get(root, 0.0) + usd
        try:
            _update(root)
        except OSError:
            log.warning("API 비용 $%.4f를 아직 적지 못함: %s", usd, root, exc_info=True)

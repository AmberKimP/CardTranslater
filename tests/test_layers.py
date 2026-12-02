"""모듈 층 규칙 (PRD 6장): 화면·명령줄 → app.service → 엔진. 거꾸로 부르지 않는다."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _app_imports(path: Path) -> list[tuple[int, str]]:
    """파일 안(함수 안 포함)의 app 모듈 import: [(줄, 모듈 이름)]. `from app import x`는 app.x로 센다."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name) for a in node.names if a.name == "app" or a.name.startswith("app.")]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "app":
                out += [(node.lineno, f"app.{a.name}") for a in node.names]
            elif node.module.startswith("app."):
                base = node.module
                out += [(node.lineno, f"{base}.{a.name}" if base == "app.service" else base) for a in node.names]
    return out


def _public_service(mod: str) -> bool:
    """app.service와 그것이 내보내는 이름만 (하위 모듈 app.service._x나 그 안의 _이름은 안 됨)."""
    if mod == "app.service":
        return True
    if not mod.startswith("app.service."):
        return False
    return not any(part.startswith("_") for part in mod.split(".")[2:])


def _front_files() -> list[Path]:
    return sorted((ROOT / "app" / "qt").glob("*.py")) + [ROOT / "app" / "cli.py"]


def test_screens_and_cli_only_use_public_service():
    """화면(app/qt)과 명령줄(app/cli.py)은 app.service의 공개 이름(과 화면 모듈)만 부른다."""
    bad = []
    for f in _front_files():
        for line, mod in _app_imports(f):
            ok = _public_service(mod) or (f.parent.name == "qt" and (mod == "app.qt" or mod.startswith("app.qt.")))
            if not ok:
                bad.append(f"{f.relative_to(ROOT)}:{line} {mod}")
    assert not bad, "화면·명령줄이 service를 거치지 않고 부름:\n" + "\n".join(bad)


def test_engine_does_not_import_service():
    """엔진(app/*.py, cli 제외)은 app.service를 부르지 않는다 (진행률·취소는 app.progress)."""
    bad = []
    for f in sorted((ROOT / "app").glob("*.py")):
        if f.name == "cli.py":
            continue
        for line, mod in _app_imports(f):
            if mod == "app.service" or mod.startswith("app.service."):
                bad.append(f"{f.relative_to(ROOT)}:{line} {mod}")
    assert not bad, "엔진이 service를 부름:\n" + "\n".join(bad)


def test_layer_checker_catches_bypasses(tmp_path):
    """검사기 자체: `import app.x`, `from app import x`, `app.service._x`를 모두 잡는다."""
    f = tmp_path / "m.py"
    f.write_text("import app.images\nfrom app import workspace\nfrom app.service import _base, add_files\n"
                 "from app.service._fonts import font_choices\n\ndef g():\n    from app.service import ProgressEvent\n",
                 encoding="utf-8")
    mods = {m for _, m in _app_imports(f)}
    assert mods == {"app.images", "app.workspace", "app.service._base", "app.service.add_files",
                    "app.service._fonts", "app.service.ProgressEvent"}
    assert {m for m in mods if not _public_service(m)} == {"app.images", "app.workspace", "app.service._base",
                                                           "app.service._fonts"}


def test_service_progress_is_engine_progress():
    """service가 내보내는 진행률·취소는 app.progress의 같은 객체다 (isinstance·except가 그대로 맞는다)."""
    from app import progress, service

    assert service.ProgressEvent is progress.ProgressEvent
    assert service.Cancelled is progress.Cancelled
    assert service.CancelToken is progress.CancelToken
    t = service.CancelToken()
    t.cancel()
    try:
        t.check()
    except progress.Cancelled:
        pass
    else:
        raise AssertionError("Cancelled가 나야 한다")

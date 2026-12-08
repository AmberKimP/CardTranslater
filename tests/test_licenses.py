"""라이브러리 라이선스 지킴이: 새 런타임 라이브러리나 라이선스가 바뀐 업그레이드는 확인하기 전에는 통과하지 않는다."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packaging"))

import license_check  # noqa: E402 - packaging/를 sys.path에 넣고 읽음  # pyright: ignore[reportMissingImports]


def test_runtime_libraries_have_approved_licenses():
    problems = license_check.check()
    assert not problems, "라이선스를 확인하세요:\n" + "\n".join(problems)


def test_app_does_not_import_unlicensed_pymupdf_extras():
    """라이선스 표기가 없는 PyMuPDF 부속(pymupdf_layout·pymupdf4llm)을 앱이 쓰면 설치 파일에 들어간다: 막는다."""
    names = "|".join(license_check.NOT_BUNDLED.values())
    pat = re.compile(rf"^\s*(import|from)\s+({names})\b|import_module\(['\"]({names})", re.M)
    used = [str(p.relative_to(ROOT)) for p in (ROOT / "app").rglob("*.py") if pat.search(p.read_text(encoding="utf-8"))]
    assert not used, f"라이선스 확인 전에는 쓰지 마세요: {used}"


def test_app_third_party_imports_are_runtime_distributions():
    """app/이 import하는 제3자 모듈은 모두 build.RUNTIME_ROOTS와 그 의존성(라이선스를 점검하는 범위)에 들어 있다.
    다른 패키지에 딸려 설치된 것을 직접 쓰면(예: psutil) 그 패키지가 빠질 때 조용히 사라지고 라이선스 점검도 놓친다."""
    import ast
    from importlib.metadata import packages_distributions

    from build import _norm, runtime_distributions

    own = {"app"} | set(sys.stdlib_module_names)
    dists = packages_distributions()
    allowed = runtime_distributions()
    missing: dict[str, str] = {}
    for p in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                tops = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                tops = [node.module.split(".")[0]]
            else:
                continue
            for top in tops:
                if top in own or top.startswith("_"):
                    continue
                names = {_norm(d) for d in dists.get(top, [])}
                if not names & allowed:
                    missing.setdefault(top, str(p.relative_to(ROOT)))
    assert not missing, (f"RUNTIME_ROOTS 의존 범위 밖의 import: {missing} — requirements.txt·build.RUNTIME_ROOTS에 "
                         "넣고 라이선스를 확인하세요")


def test_requirements_runtime_roots_match_build():
    """requirements.txt의 실행용 패키지가 build.RUNTIME_ROOTS(라이선스 모으기·점검 대상)에 모두 있다."""
    from build import RUNTIME_ROOTS, _norm

    reqs = [_norm(re.split(r"[=<>~!\[; ]", ln.strip())[0]) for ln in (ROOT / "requirements.txt").read_text(
        encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    dev_only = {"pytest", "pytest-timeout", "pyflakes", "pyinstaller"}
    missing = [r for r in reqs if r not in dev_only and r not in {_norm(x) for x in RUNTIME_ROOTS}]
    assert not missing, f"requirements.txt에 새 실행용 패키지: {missing} — build.RUNTIME_ROOTS에 넣고 라이선스를 확인하세요"

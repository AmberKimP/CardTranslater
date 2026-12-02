"""app.service가 하위 모듈에서 다시 내보내는 이름이 서로 덮어쓰지 않는지 (1.41.1).

1.28.0부터 STATUS_LABEL이 _overview(프로젝트 상태)와 _source_check(영역 상태) 두 곳에서 import되어
나중 것이 이겼고, 홈 화면 프로젝트 목록에 'translating' 같은 영어 키가 그대로 나왔다.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

from app import service
from app.service import _overview, _source_check

INIT = Path(service.__file__)


def _imported_names() -> dict[str, list[str]]:
    """__init__.py가 모듈 수준에서 묶는 이름 -> 그 이름을 만든 곳들 (import한 모듈, 또는 이 파일의 def·class·대입).
    try·if 안의 import도 센다. 함수·클래스 안은 지역 이름이므로 세지 않는다."""
    tree = ast.parse(INIT.read_text(encoding="utf-8"))
    seen: dict[str, list[str]] = defaultdict(list)

    def visit(stmts):
        for node in stmts:
            if isinstance(node, ast.ImportFrom):
                for a in node.names:
                    seen[a.asname or a.name].append(node.module or "")
            elif isinstance(node, ast.Import):
                for a in node.names:
                    seen[a.asname or a.name.split(".")[0]].append(a.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                seen[node.name].append(f"<{type(node).__name__}>")
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:  # 이름 자체나 (a, b) = …만. x.y = …·x[i] = …는 이름을 새로 묶지 않는다
                    for n in (t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t]):
                        if isinstance(n, ast.Name):
                            seen[n.id].append("<대입>")
            for field in ("body", "orelse", "finalbody", "handlers"):  # try·if·with 안
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    visit(getattr(node, field, []) or [])

    visit(tree.body)
    return seen


def test_no_name_is_reexported_twice():
    dup = {n: mods for n, mods in _imported_names().items() if len(mods) > 1}
    assert not dup, f"app/service/__init__.py에서 같은 이름을 두 번 import함 (나중 것이 이김): {dup}"


def test_status_labels_point_at_their_own_tables():
    assert service.PROJECT_STATUS_LABEL is _overview.PROJECT_STATUS_LABEL
    assert service.REGION_STATUS_LABEL is _source_check.REGION_STATUS_LABEL
    assert not hasattr(service, "STATUS_LABEL")


def test_project_status_labels_are_korean():
    from app import workspace

    for key in workspace.STATUSES:  # 프로젝트가 가질 수 있는 상태는 모두 한글 라벨이 있다
        label = service.PROJECT_STATUS_LABEL[key]
        assert label != key and any("가" <= ch <= "힣" for ch in label)


def test_region_status_labels_cover_status_order():
    assert set(service.STATUS_ORDER) == set(service.REGION_STATUS_LABEL)


def test_submodules_export_only_public_names_that_exist():
    """하위 모듈의 __all__: `_` 이름 없음, 모두 실제로 있음, 패키지 이름과 같은 객체 (1.43.0)."""
    for mod in service._SUBMODULES:
        assert mod.__all__, mod.__name__
        for name in mod.__all__:
            assert not name.startswith("_"), (mod.__name__, name)
            assert getattr(service, name) is getattr(mod, name), (mod.__name__, name)


def test_service_has_no_private_reexports():
    """app.service에 보이는 `_` 이름은 하위 모듈과 패키지 자체의 도구뿐이다 (시험은 하위 모듈을 직접 부른다)."""
    import types

    allowed = {"_gather", "_ServiceModule", "_MISSING", "_SUBMODULES"}
    extra = [n for n, v in vars(service).items()
             if n.startswith("_") and not n.startswith("__") and n not in allowed and not isinstance(v, types.ModuleType)]
    assert not extra, extra

"""화면과 상관없는 작업 흐름 (명령줄·웹·PySide6가 모두 이것을 부른다).

규칙 (PRD 6장 '화면과 엔진 나누기'):
- 이 모듈과 app/의 다른 모듈은 화면 라이브러리(PySide6, FastAPI 등)를 import하지 않고, print하지 않는다.
- 긴 작업은 progress 콜백으로 진행률을 알리고, cancel 토큰을 쪽마다 확인한다.
  콜백은 작업 스레드에서 불린다. 화면 쪽이 자기 스레드로 넘긴다
  (PySide6: Signal.emit, 웹: 큐/SSE). 콜백 안에서 화면을 직접 건드리지 않는다.
- 결과는 dataclass로 돌려준다 (경로, 경고, 상태). 화면은 이것만 보고 그린다.
- 사용자에게 물어야 하는 것(엑셀 확인 항목 등)은 예외가 아니라 결과 상태로 돌려준다.
  화면은 물어본 뒤 accept_issues=True로 다시 부른다.

    erase(project_dir, pages="1-30")                  -> EraseResult   (7단계, cleared/)
    export_excel(project_dir)                          -> Path
    compose(project_dir, excel=..., accept_issues=...) -> ComposeResult (8단계, translated/)

이 패키지는 화면이 부르는 이름을 모두 여기서 내보낸다. 실제 코드는 주제별 하위 모듈(_extract, _glossary …)에 있다.
하위 모듈끼리는 `모듈.이름`으로 서로 부른다. `service.이름 = 값`(시험의 monkeypatch)은 아래 _ServiceModule이
같은 것을 가진 하위 모듈에도 넣으므로, 공개 이름은 service에서 바꿔 끼우면 된다. `_` 이름은 service에 없으니
하위 모듈(예: service._review)에서 바꿔 끼운다. 공개 이름은 하위 모듈의 __all__을 _gather가 모은다.
"""

from __future__ import annotations

import sys
import types

import numpy as np  # noqa: F401

from app.version import VERSION  # noqa: F401 (화면이 버전을 service로 읽는다)
# 예전 service.py가 불러 두던 엔진 이름들 (service.find_claude처럼 쓰거나 시험에서 바꿔 끼운다)
from app import applog, eventlog, report  # noqa: F401
from app.claude_setup import find_claude  # noqa: F401
from app.erase import erase_page, find_background_image, load_image_rgb, render_on_image_grid  # noqa: F401
from app.formats import NewerFormatError  # noqa: F401 (새 버전이 만든 프로젝트·파일)
from app.images import is_image  # noqa: F401 (명령줄: 이미지와 PDF 나누기)
from app.extract import compare_unit  # noqa: F401 (② 원문 확인의 다른 곳 표시: 두 읽기 견주기와 같은 규칙)
from app.project import ensure_not_source, load_project, parse_page_spec, sha256_file  # noqa: F401
from app.typeset_compose import safe_name  # noqa: F401
from app.service import _base  # noqa: F401
from app.service import _erase_compose  # noqa: F401
from app.service import _extract  # noqa: F401
from app.service import _glossary  # noqa: F401
from app.service import _translate_erase  # noqa: F401
from app.service import _overview  # noqa: F401
from app.service import _fonts  # noqa: F401
from app.service import _regions  # noqa: F401
from app.service import _settings  # noqa: F401
from app.service import _cells_icons  # noqa: F401
from app.service import _review  # noqa: F401
from app.service import _test_runs  # noqa: F401
from app.service import _manage  # noqa: F401
from app.service import _source_check  # noqa: F401
from app.service import _costs  # noqa: F401
from app.service import _print  # noqa: F401


def _gather() -> None:
    """하위 모듈의 __all__을 이 패키지 이름으로 내보낸다. 같은 이름을 두 곳이 내보내면 import할 때 바로 실패한다
    (예전에 STATUS_LABEL이 두 곳에서 와 나중 것이 이겼다: 1.41.1)."""
    g = globals()
    for mod in _SUBMODULES:
        for name in mod.__all__:
            if name.startswith("_"):
                raise ImportError(f"{mod.__name__}.__all__에 _ 이름: {name}")
            if name in g:
                raise ImportError(f"app.service.{name}을 두 곳이 내보냄: {mod.__name__}과 앞의 것")
            g[name] = getattr(mod, name)


_SUBMODULES = (_base, _erase_compose, _extract, _glossary, _translate_erase, _overview, _fonts, _regions, _settings,
               _cells_icons, _review, _test_runs, _manage, _source_check, _costs, _print)
_gather()


class _ServiceModule(types.ModuleType):
    """`service.이름 = 값`(시험의 monkeypatch 등)을 그 이름을 가진 하위 모듈에도 똑같이 넣는다.
    하위 모듈은 서로 `모듈.이름`이나 자기 이름으로 부르므로, 이렇게 해야 바꿔 끼운 것이 어디서 부르든 쓰인다."""

    def __setattr__(self, name, value):
        old = self.__dict__.get(name, _MISSING)
        if old is not _MISSING and not isinstance(old, types.ModuleType):
            for mod in _SUBMODULES:
                if mod.__dict__.get(name, _MISSING) is old:
                    setattr(mod, name, value)
        super().__setattr__(name, value)


_MISSING = object()
sys.modules[__name__].__class__ = _ServiceModule

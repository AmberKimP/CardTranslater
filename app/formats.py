"""저장 파일 형식 번호와 변환 (project.json · file.json · 추출 쪽 파일 extract/pages/page-NNN.json).

파일마다 `"format": n`을 적는다. 읽을 때는 migrate_*가 옛 형식을 지금 형식까지 한 단계씩 바꾸고, 쓸 때도 같은
변환을 거친 뒤 지금 번호를 적는다. 그래서 다른 코드는 지금 형식만 알면 된다.

- `"format"`이 없는 파일 = 0 (형식 번호를 적기 전, 1.42.0 이전 버전이 만든 파일).
- 앱이 아는 것보다 큰 번호면 NewerFormatError: 더 새 버전이 만든 파일이라 읽지도 덮어쓰지도 않는다
  (덮어쓰면 새 버전이 넣은 내용이 사라진다).

형식을 바꿀 때: 아래 상수를 1 올리고 `_PAGE_STEPS` 같은 표에 `옛 번호: 바꾸는 함수`를 하나 더한다.
바꾸는 함수는 dict를 그 자리에서 고치고, 이미 바뀐 것에 다시 써도 같은 결과여야 한다.
FILE·PAGE를 올리면 PROJECT도 함께 올린다: 프로젝트를 열 때 project.json을 지금 형식으로 고쳐 쓰므로(workspace.
load_project_info), 형식 번호를 아는 옛 버전(1.42.0 이후)은 프로젝트를 열 때 한 번에 막히고 안쪽 파일을 반쯤 읽다가
멈추지 않는다. 1.41 이하는 형식 번호를 보지 않으므로 막지 못한다.
새로 만드는 기록에는 지금 번호를 넣어 둔다 (번호가 없으면 0으로 보고 변환을 거친다).

형식 번호가 없는 게임 폴더 파일(용어집·검수 엑셀)은 게임의 모든 프로젝트가 함께 쓴다. 그래서 같은 게임에 새 형식
프로젝트가 있으면 게임 단위 작업(workspace.game_projects)도 NewerFormatError로 멈춘다 (옛 버전이 덮어쓰지 않게).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from app.jsonio import write_json

PROJECT = 1  # project.json
FILE = 1  # <파일 폴더>/file.json
PAGE = 1  # <파일 폴더>/extract/pages/page-NNN.json (시험 폴더의 추출 결과도)

KEY = "format"


class NewerFormatError(ValueError):
    """앱보다 새 버전이 만든 파일."""

    def __init__(self, what: str, found: int, known: int, path: Path | str | None = None):
        self.what, self.found, self.known, self.path = what, found, known, path
        where = f" ({path})" if path else ""
        super().__init__(f"더 새 버전의 CardTranslater가 만든 {what}입니다{where}: 형식 {found}, 이 버전이 아는 형식 {known}. "
                         "프로그램을 새 버전으로 바꾼 뒤 여세요.")


# ---------------------------------------------------------------- 단계별 변환 (옛 번호 -> 그다음 번호)
def _page_0_to_1(rec: dict) -> None:
    """1.12.0은 ‘이 칸 다시 읽기’ 결과를 readings 안에(reread: true) 넣으면서 처음 읽은 결과 하나를 앞에 넣었다.
    다시 읽은 결과는 rereads로 옮기고, 두 번 읽기가 아닌 그 하나는 뺀다 (두 번 읽기는 늘 둘을 남긴다)."""
    for r in (rec.get("regions") or {}).values():
        if not isinstance(r, dict):
            continue
        rds = r.get("readings")
        if not isinstance(rds, list) or not any(isinstance(x, dict) and x.get("reread") for x in rds):
            continue
        again = [x for x in rds if isinstance(x, dict) and x.get("reread")]
        base = [x for x in rds if not (isinstance(x, dict) and x.get("reread"))]
        r["rereads"] = again + list(r.get("rereads") or [])
        r["readings"] = [] if len(base) == 1 else base


_PROJECT_STEPS: dict[int, Callable[[dict], None]] = {0: lambda d: None}
_FILE_STEPS: dict[int, Callable[[dict], None]] = {0: lambda d: None}
_PAGE_STEPS: dict[int, Callable[[dict], None]] = {0: _page_0_to_1}


def _migrate(data: dict, known: int, steps: dict, what: str, path=None) -> dict:
    n = data.get(KEY, 0)
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise ValueError(f"{what}의 형식 번호가 이상합니다{f' ({path})' if path else ''}: {n!r}")
    if n > known:
        raise NewerFormatError(what, n, known, path)
    while n < known:
        steps[n](data)
        n += 1
    data[KEY] = known
    return data


def migrate_project(data: dict, path=None) -> dict:
    """project.json 내용을 지금 형식으로 (그 자리에서 고치고 돌려준다)."""
    return _migrate(data, PROJECT, _PROJECT_STEPS, "프로젝트 파일(project.json)", path)


def migrate_file(data: dict, path=None) -> dict:
    """file.json 내용을 지금 형식으로."""
    return _migrate(data, FILE, _FILE_STEPS, "파일 설정(file.json)", path)


def migrate_page(data: dict, path=None) -> dict:
    """추출 쪽 파일 내용을 지금 형식으로."""
    return _migrate(data, PAGE, _PAGE_STEPS, "추출 결과 파일", path)


# ---------------------------------------------------------------- 읽기·쓰기
def _load(p: Path | str) -> dict:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def read_project(p: Path | str) -> dict:
    return migrate_project(_load(p), p)


def read_file(p: Path | str) -> dict:
    return migrate_file(_load(p), p)


def read_page(p: Path | str) -> dict:
    return migrate_page(_load(p), p)


def _refuse_newer_on_disk(p: Path | str, known: int, what: str) -> None:
    """덮어쓸 파일이 이미 더 새 형식이면 NewerFormatError (메모리의 dict를 새로 만들었어도 디스크의 새 파일은 지킨다)."""
    try:
        n = _load(p).get(KEY, 0)
    except (OSError, ValueError, AttributeError):  # 없음·깨짐·dict 아님: 지킬 새 형식 파일이 아니다
        return
    if isinstance(n, int) and not isinstance(n, bool) and n > known:
        raise NewerFormatError(what, n, known, p)


def write_project(p: Path | str, data: dict, *, mkdir: bool = True) -> None:
    """옛 형식이면 바꾸고, 새 형식이면(쓸 dict든 디스크의 파일이든) 덮어쓰지 않는다 (NewerFormatError)."""
    _refuse_newer_on_disk(p, PROJECT, "프로젝트 파일(project.json)")
    write_json(p, migrate_project(data, p), mkdir=mkdir)


def write_file(p: Path | str, data: dict, *, mkdir: bool = True) -> None:
    _refuse_newer_on_disk(p, FILE, "파일 설정(file.json)")
    write_json(p, migrate_file(data, p), mkdir=mkdir)


def write_page(p: Path | str, data: dict, *, mkdir: bool = True) -> None:
    _refuse_newer_on_disk(p, PAGE, "추출 결과 파일")
    write_json(p, migrate_page(data, p), mkdir=mkdir)

"""프로젝트 단계 되돌리기: 파일을 더하거나 지우거나 게임을 지우면 남은 프로젝트가 어느 단계로 돌아가는가.

옛 버전 번호 파일에서 옮겨 왔다 (각 테스트의 ‘(1.xx.x)’ 표시는 그대로):
- test_batch_1170.py: 1.17.0 묶음: 초기화·삭제 뒤 진행 상태, 아이콘 정의 변경 → 원문 확인, 카드 보기의 모든 아이콘 표시.
"""

from __future__ import annotations

from app import service, workspace

from tests.test_icons import _project


# ---------------------------------------------------------------- A. 진행 상태가 데이터와 맞게
def test_adding_files_returns_project_to_extracting(tmp_path):
    """번역까지 끝난 프로젝트에 새 카드를 넣으면 ‘추출 중’으로 돌아간다 (아이콘 정의~전체 번역이 끝난 것처럼 보이지 않게)."""
    info, fd = _project(tmp_path, "st", pages=1)
    workspace.set_status(info, "translated", glossary_version=3)
    pdf = next((fd / "source").glob("*.pdf"))
    r = service.add_files(info.dir, [pdf], "새 그룹", new_group=True)
    assert r["added"]
    again = workspace.load_project_info(info.dir)
    assert again.status == "extracting" and "glossary_version" not in again.extra


def test_deleting_last_file_returns_project_to_extracting(tmp_path):
    info, fd = _project(tmp_path, "del", pages=1)
    workspace.set_status(info, "glossary_confirmed", glossary_version=1)
    service.delete_file(fd)
    assert workspace.load_project_info(info.dir).status == "extracting"


def test_deleting_one_of_two_files_keeps_status(tmp_path):
    info, fd = _project(tmp_path, "keep", pages=1)
    pdf = next((fd / "source").glob("*.pdf"))
    service.add_files(info.dir, [pdf], "둘째", new_group=True)
    workspace.set_status(info, "translated")
    service.delete_file(workspace.file_dirs(info)[-1])
    assert workspace.load_project_info(info.dir).status == "translated"


def test_deleting_game_resets_its_remaining_projects(tmp_path):
    """게임(용어집·아이콘 사전)만 지우고 프로젝트를 남기면 그 프로젝트는 ‘추출 중’으로."""
    info, _fd = _project(tmp_path, "game", pages=1)
    workspace.set_status(info, "translated", glossary_version=2)
    service.delete_game(info.game, root=tmp_path)
    assert workspace.load_project_info(info.dir).status == "extracting"

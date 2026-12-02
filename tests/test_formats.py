"""저장 파일 형식 번호와 변환 (app.formats): project.json · file.json · 추출 쪽 파일."""

from __future__ import annotations

import json

import pytest

from app import extract, formats, service, workspace


def _read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def _project(tmp_path):
    info, _ = workspace.create_project("p", "G", root=tmp_path)
    return info


# ---------------------------------------------------------------- 변환 함수
def test_missing_format_counts_as_zero_and_is_stamped():
    assert formats.migrate_project({"name": "p"}) == {"name": "p", "format": formats.PROJECT}
    assert formats.migrate_file({})["format"] == formats.FILE
    assert formats.migrate_page({"page": 1, "regions": {}})["format"] == formats.PAGE


def test_migration_is_idempotent():
    rec = {"page": 1, "regions": {"이름": {"readings": [{"source": "a"}, {"source": "b", "reread": True}]}}}
    once = formats.migrate_page(json.loads(json.dumps(rec)))
    twice = formats.migrate_page(json.loads(json.dumps(once)))
    assert once == twice


def test_newer_format_is_refused():
    with pytest.raises(formats.NewerFormatError) as e:
        formats.migrate_page({"format": formats.PAGE + 1})
    assert e.value.found == formats.PAGE + 1 and "새 버전" in str(e.value)


@pytest.mark.parametrize("bad", [-1, "1", 1.5, True, None])
def test_bad_format_number_is_an_error(bad):
    with pytest.raises(ValueError):
        formats.migrate_file({"format": bad})


def test_page_0_to_1_moves_1120_rereads_out_of_readings():
    """1.12.0: 다시 읽은 결과를 readings에 넣고 처음 읽은 결과 하나를 앞에 넣었다 -> rereads로 옮기고 그 하나는 뺀다."""
    first, again = {"source": "처음"}, {"source": "다시", "reread": True}
    later = {"source": "나중"}
    rec = {"page": 3, "regions": {"이름": {"source": "x", "readings": [first, again], "rereads": [later]}}}
    before = rec["regions"]["이름"]
    want_readings, want_rereads = extract.model_readings(before), extract.cell_rereads(before)
    formats.migrate_page(rec)
    r = rec["regions"]["이름"]
    assert r["readings"] == want_readings == []
    assert r["rereads"] == want_rereads == [again, later]
    # 바뀐 뒤에도 읽는 함수의 결과는 같다
    assert extract.model_readings(r) == want_readings and extract.cell_rereads(r) == want_rereads


def test_page_0_to_1_keeps_double_reading_untouched():
    two = [{"source": "a", "model": "s"}, {"source": "a", "model": "o"}]
    rec = {"page": 1, "regions": {"이름": {"readings": list(two)}, "빈칸": None}}
    formats.migrate_page(rec)
    assert rec["regions"]["이름"] == {"readings": two} and rec["regions"]["빈칸"] is None


def test_page_0_to_1_keeps_two_base_readings_with_reread():
    a, b, c = {"source": "a"}, {"source": "b"}, {"source": "c", "reread": True}
    rec = {"page": 1, "regions": {"이름": {"readings": [a, b, c]}}}
    formats.migrate_page(rec)
    assert rec["regions"]["이름"] == {"readings": [a, b], "rereads": [c]}


# ---------------------------------------------------------------- 파일에 적기
def test_new_project_and_file_settings_carry_format(tmp_path):
    info = _project(tmp_path)
    assert _read(info.dir / "project.json")["format"] == formats.PROJECT
    fd = tmp_path / "fd"
    workspace.set_excluded_pages(fd, [2], "규칙")
    assert _read(fd / "file.json") == {"exclude_pages": [2], "exclude_reason": "규칙", "format": formats.FILE}
    assert "format" not in workspace.load_project_info(info.dir).extra  # 형식 번호는 프로젝트 정보가 아니다


def test_old_project_json_is_upgraded_when_opened(tmp_path):
    info = _project(tmp_path)
    f = info.dir / "project.json"
    data = _read(f)
    data.pop("format")
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    again = workspace.load_project_info(info.dir)
    assert again.name == "p" and _read(f)["format"] == formats.PROJECT


def test_newer_project_is_listed_but_not_opened(tmp_path):
    info = _project(tmp_path)
    f = info.dir / "project.json"
    data = _read(f)
    data["format"] = formats.PROJECT + 1
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    listed = workspace.list_projects(tmp_path)
    assert [p["status"] for p in listed] == ["newer_format"]
    assert service.PROJECT_STATUS_LABEL["newer_format"]
    with pytest.raises(service.NewerFormatError):
        workspace.load_project_info(info.dir)
    assert _read(f)["format"] == formats.PROJECT + 1  # 덮어쓰지 않았다


def test_newer_file_settings_are_not_overwritten(tmp_path):
    fd = tmp_path / "fd"
    fd.mkdir()
    (fd / "file.json").write_text(json.dumps({"format": formats.FILE + 1, "new_thing": 1}), encoding="utf-8")
    with pytest.raises(formats.NewerFormatError):
        workspace.set_excluded_pages(fd, [1])
    assert _read(fd / "file.json") == {"format": formats.FILE + 1, "new_thing": 1}


def test_page_files_are_read_and_written_in_current_format(tmp_path):
    base = tmp_path / "extract"
    f = extract.page_file(base, 1)
    f.parent.mkdir(parents=True)
    old = {"page": 1, "model": "m", "regions": {"이름": {"source": "x", "readings": [{"source": "p"},
                                                                              {"source": "q", "reread": True}]}}}
    f.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    got = extract.load_extracted(tmp_path, base)
    assert got[1]["이름"]["rereads"] == [{"source": "q", "reread": True}] and got[1]["이름"]["readings"] == []
    rec = formats.read_page(f)
    formats.write_page(f, rec)
    assert _read(f)["format"] == formats.PAGE


def test_writing_a_raw_old_page_record_migrates_it(tmp_path):
    """옛 파일을 json으로 바로 읽어 고친 뒤 써도, 쓸 때 변환을 거쳐 ‘형식 1인데 옛 모양’인 파일이 생기지 않는다."""
    f = tmp_path / "page-001.json"
    raw = {"page": 1, "regions": {"이름": {"readings": [{"source": "p"}, {"source": "q", "reread": True}]}}}
    formats.write_page(f, raw)
    assert _read(f)["regions"]["이름"] == {"readings": [], "rereads": [{"source": "q", "reread": True}]}


def test_newer_page_file_is_not_overwritten(tmp_path):
    f = tmp_path / "page-001.json"
    f.write_text(json.dumps({"format": formats.PAGE + 1, "page": 1, "regions": {}}), encoding="utf-8")
    with pytest.raises(formats.NewerFormatError):
        formats.write_page(f, formats._load(f))
    assert _read(f)["format"] == formats.PAGE + 1


def test_hand_entered_page_gets_format(tmp_path):
    """아직 읽지 않은 쪽에 손으로 원문을 넣으면 새 쪽 파일도 형식 번호를 갖는다."""
    import pymupdf

    pdf = tmp_path / "in" / "cards.pdf"
    pdf.parent.mkdir()
    with pymupdf.open() as doc:
        doc.new_page(width=250, height=180)
        doc.save(pdf)
    info = _project(tmp_path)
    service.add_files(info.dir, [pdf], "카드", new_group=True)
    fd = workspace.file_dirs(info)[0]
    service.save_source(fd, 1, "이름", "テスト")
    assert _read(extract.page_file(fd / "extract", 1))["format"] == formats.PAGE


def test_fresh_record_does_not_overwrite_newer_file_on_disk(tmp_path):
    """새로 만든 dict(형식 번호 지금 것)라도 디스크의 파일이 더 새 형식이면 덮어쓰지 않는다."""
    f = tmp_path / "page-001.json"
    f.write_text(json.dumps({"format": formats.PAGE + 1, "page": 1, "regions": {"새것": {}}}), encoding="utf-8")
    with pytest.raises(formats.NewerFormatError):
        formats.write_page(f, {"format": formats.PAGE, "page": 1, "regions": {}})
    assert _read(f)["regions"] == {"새것": {}}


def test_odd_format_number_in_project_list_does_not_break_home(tmp_path):
    info = _project(tmp_path)
    f = info.dir / "project.json"
    data = _read(f)
    data["format"] = "2"
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert [p["status"] for p in workspace.list_projects(tmp_path)] == ["newer_format"]


def test_upgrade_on_open_does_not_recreate_deleted_project(tmp_path, monkeypatch):
    """열 때 형식 고쳐 쓰기는 폴더를 새로 만들지 않는다 (지우는 중인 프로젝트를 되살리지 않게)."""
    import shutil

    info = _project(tmp_path)
    f = info.dir / "project.json"
    data = _read(f)
    data.pop("format")
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    real = workspace.read_json

    def read_then_delete(p):
        out = real(p)
        if p == f:
            shutil.rmtree(info.dir)  # 읽은 직후 다른 스레드가 프로젝트를 지움
        return out

    monkeypatch.setattr(workspace, "read_json", read_then_delete)
    workspace.load_project_info(info.dir)  # 오류 없이 읽고
    assert not info.dir.exists()  # 폴더를 되살리지 않는다


def test_set_status_keeps_format(tmp_path):
    info = _project(tmp_path)
    workspace.set_status(info, "translating")
    assert _read(info.dir / "project.json")["format"] == formats.PROJECT


def test_cli_reports_newer_project_without_traceback(tmp_path, capsys):
    from app import cli

    info = _project(tmp_path)
    f = info.dir / "project.json"
    data = _read(f)
    data["format"] = formats.PROJECT + 1
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert cli.main(["set-pages", "--project", str(info.dir), "--file", "x/y", "--exclude", "1"]) == 1
    assert "새 버전" in capsys.readouterr().err

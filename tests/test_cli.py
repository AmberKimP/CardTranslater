"""명령줄(app/cli.py): 인자 읽기, 종료 코드, 오류 경로(없는 프로젝트·파일, 새 버전 형식), log-times.

service 호출이 오래 걸리는 명령은 service 함수를 가짜 결과로 바꿔 ‘결과 -> 출력·종료 코드’만 본다
(실제 Claude·API 호출 없음). 프로젝트는 모두 tmp_path 안에 만든다 (실제 projects/·games/를 건드리지 않는다)."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from app import cli, formats, service, workspace
from tests.test_glossary import _pdf_and_regions
from tests.test_project_steps import _project


@pytest.fixture()
def root(tmp_path, monkeypatch):
    """new-project가 쓰는 기본 폴더를 tmp_path로: 실제 저장소의 projects/·games/에 아무것도 만들지 않는다."""
    monkeypatch.setattr(workspace, "DEFAULT_ROOT", tmp_path)
    return tmp_path


def _run(capsys, *argv):
    rc = cli.main(list(argv))
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def _fails(*argv):
    """오류로 끝나는가: 0이 아닌 종료 코드를 돌려주거나 예외로 멈추면 True (둘 다 ‘성공하지 않음’)."""
    try:
        return cli.main(list(argv)) != 0
    except Exception:  # noqa: BLE001
        return True


# ---------------------------------------------------------------- 인자 읽기
def test_no_command_or_missing_required_argument_exits_with_usage_error(capsys):
    """명령이 없거나 --project가 없으면 argparse가 종료 코드 2로 멈춘다 (명령 함수는 불리지 않는다)."""
    with pytest.raises(SystemExit) as e:
        cli.main([])
    assert e.value.code == 2
    with pytest.raises(SystemExit) as e:
        cli.main(["erase", "--pages", "1"])
    assert e.value.code == 2 and "--project" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        cli.main(["extract", "--project", "p", "--engine", "없는엔진"])
    assert e.value.code == 2


def test_parsed_defaults_and_aliases_reach_the_command(monkeypatch):
    """기본값(엔진·모드·시험 폴더)과 별칭(--erase-run, --from)이 명령 함수에 그대로 들어간다."""
    seen = {}
    monkeypatch.setattr(cli, "cmd_extract", lambda a: seen.setdefault("extract", a) and 0)
    monkeypatch.setattr(cli, "cmd_compose", lambda a: seen.setdefault("compose", a) and 0)
    monkeypatch.setattr(cli, "cmd_extract_eval", lambda a: seen.setdefault("eval", a) and 0)
    monkeypatch.setattr(cli, "cmd_translate", lambda a: seen.setdefault("translate", a) and 0)
    cli.main(["extract", "--project", "p"])
    a = seen["extract"]
    assert (a.engine, a.mode, a.pages, a.batch, a.budget, a.retry_failed, a.test, a.out_root) == \
        ("claude-code", "double-check", None, False, None, False, False, "test_runs")
    cli.main(["compose", "--project", "p", "--erase-run", "x/y", "--yes"])
    assert seen["compose"].cleared == "x/y" and seen["compose"].yes is True and seen["compose"].excel is None
    cli.main(["extract-eval", "--project", "p", "--from", "d"])
    assert seen["eval"].from_dir == "d"
    cli.main(["translate", "--project", "p"])
    assert (seen["translate"].model, seen["translate"].engine) == ("sonnet", "claude-code")


def test_progress_printer_shows_only_known_stages(capsys):
    """진행 출력은 지우기·넣기·추출·재확인·번역 단계만, ‘n/전체’(1부터)로 한 줄씩 찍는다."""
    cb = cli._print_progress("erase")
    cb(service.ProgressEvent("erase", 0, 3, "1쪽"))
    cb(service.ProgressEvent("verify", 1, 3, "검사"))
    cb(service.ProgressEvent("translate", 2, 3, "번역"))
    assert capsys.readouterr().out.splitlines() == ["[erase] 1/3 1쪽", "[erase] 3/3 번역"]


# ---------------------------------------------------------------- new-project
def test_new_project_creates_then_refuses_duplicate_name(root, capsys):
    """같은 게임에 같은 이름의 프로젝트를 또 만들면 종료 코드 1과 안내. 새 게임·기존 게임을 구분해 알린다."""
    rc, out, _ = _run(capsys, "new-project", "--name", "던전", "--game", "G")
    assert rc == 0 and "새 게임" in out and (root / "projects" / "던전" / "project.json").exists()
    rc, out, _ = _run(capsys, "new-project", "--name", "던전2", "--game", "G")
    assert rc == 0 and "기존 게임" in out
    rc, _out, err = _run(capsys, "new-project", "--name", "던전", "--game", "G")
    assert rc == 1 and "이미 있습니다" in err


def test_new_project_without_game_asks_and_fails_when_nothing_chosen(root, capsys, monkeypatch):
    """--game이 없으면 게임을 고르게 하고, 고르지 못하면(입력 없음) 1과 ‘--game’ 안내(있는 게임 이름 포함)."""
    _run(capsys, "new-project", "--name", "a", "--game", "엘프")
    monkeypatch.setattr(cli, "_ask", lambda prompt, choices: None)
    rc, out, err = _run(capsys, "new-project", "--name", "b")
    assert rc == 1 and "--game" in err and "엘프" in err and "게임을 고르세요" in out
    assert not (root / "projects" / "b").exists()
    monkeypatch.setattr(cli, "_ask", lambda prompt, choices: choices[0])  # 목록의 첫 게임을 고름
    rc, out, _ = _run(capsys, "new-project", "--name", "b")
    assert rc == 0 and "기존 게임 '엘프'" in out


def test_ask_returns_none_when_not_interactive(monkeypatch):
    """대화형이 아니면 입력을 기다리지 않고 None (스크립트·테스트가 멈추지 않는다). 번호·이름·빈 입력을 해석한다."""
    monkeypatch.setattr(cli.sys, "stdin", NS(isatty=lambda: False))
    assert cli._ask("? ", ["a", "b"]) is None
    monkeypatch.setattr(cli.sys, "stdin", NS(isatty=lambda: True))
    for typed, want in (("2", "b"), ("새이름", "새이름"), ("  ", None), ("9", "9")):
        monkeypatch.setattr("builtins.input", lambda _p, t=typed: t)
        assert cli._ask("? ", ["a", "b"]) == want

    def eof(_p):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    assert cli._ask("? ", ["a"]) is None


# ---------------------------------------------------------------- add-files
def test_add_files_error_paths_and_new_group(tmp_path, capsys, monkeypatch):
    """그룹을 못 정하면 1, 없는 그룹이면 1(--new-group 안내), 있는 그룹에 --new-group이면 1, 새 그룹은 만들고 알린다."""
    info, _fd = _project(tmp_path)
    pdf, regions = _pdf_and_regions(tmp_path / "src")
    monkeypatch.setattr(cli, "_ask", lambda prompt, choices: None)
    rc, out, err = _run(capsys, "add-files", "--project", str(info.dir), "--files", str(pdf))
    assert rc == 1 and "--group" in err and "카드" in out  # 기존 그룹 목록을 먼저 보여 준다
    rc, _o, err = _run(capsys, "add-files", "--project", str(info.dir), "--files", str(pdf), "--group", "없는그룹")
    assert rc == 1 and "--new-group" in err
    rc, _o, err = _run(capsys, "add-files", "--project", str(info.dir), "--files", str(pdf), "--group", "카드",
                       "--new-group")
    assert rc == 1 and "이미 있습니다" in err
    rc, out, _e = _run(capsys, "add-files", "--project", str(info.dir), "--files", str(pdf), "--group", "새그룹",
                       "--new-group")
    assert rc == 0 and "(새 그룹)" in out and "영역 템플릿이 없습니다" in out
    rc, out, _e = _run(capsys, "add-files", "--project", str(info.dir), "--files", str(pdf), "--group", "새그룹")
    assert rc == 0 and "[건너뜀]" in out and "이미 들어 있음" in out  # 같은 파일을 또 넣으면 건너뛴다


def test_add_files_skips_non_pdf_and_reports_regions_template(tmp_path, capsys):
    """PDF·이미지가 아닌 파일은 건너뛰고 이유를 보이며, --regions-from을 주면 ‘영역 템플릿 없음’ 경고가 없다."""
    info, _fd = _project(tmp_path)
    pdf, regions = _pdf_and_regions(tmp_path / "src")
    note = tmp_path / "메모.txt"
    note.write_text("x", encoding="utf-8")
    rc, out, _e = _run(capsys, "add-files", "--project", str(info.dir), "--files", str(pdf), str(note),
                       "--group", "다른", "--new-group", "--regions-from", str(regions))
    assert rc == 0 and "메모.txt: PDF만 지원" in out and "영역 템플릿이 없습니다" not in out
    assert "에 1개 넣음" in out


# ---------------------------------------------------------------- set-pages
def test_set_pages_unknown_file_lists_existing_files(tmp_path, capsys):
    """없는 파일 이름이면 1과 함께 ‘있는 파일’ 목록을 알리고, 아무것도 바꾸지 않는다."""
    info, fd = _project(tmp_path)
    rc, _o, err = _run(capsys, "set-pages", "--project", str(info.dir), "--file", "카드/없음", "--exclude", "1")
    assert rc == 1 and "파일이 없습니다: 카드/없음" in err and "카드/cards" in err
    assert workspace.included_pages(fd) == [1, 2]


def test_set_pages_excludes_and_restores_pages(tmp_path, capsys):
    """뺄 쪽을 정하면 처리할 쪽이 줄고, --exclude를 비우면 모두 돌아온다. 범위 밖 쪽은 성공하지 않고 아무것도 안 바꾼다."""
    info, fd = _project(tmp_path)
    rc, out, _e = _run(capsys, "set-pages", "--project", str(info.dir), "--file", "카드/cards", "--exclude", "1",
                       "--reason", "규칙 카드")
    assert rc == 0 and "뺀 쪽 1, 처리할 쪽 1장 (2)" in out and workspace.included_pages(fd) == [2]
    assert _fails("set-pages", "--project", str(info.dir), "--file", "카드/cards", "--exclude", "9")
    capsys.readouterr()
    assert workspace.included_pages(fd) == [2]  # 실패한 명령이 앞선 설정을 지우지 않았다
    rc, out, _e = _run(capsys, "set-pages", "--project", str(info.dir), "--file", "카드/cards")
    assert rc == 0 and "뺀 쪽 없음, 처리할 쪽 2장" in out and workspace.included_pages(fd) == [1, 2]


# ---------------------------------------------------------------- 없는 프로젝트·새 버전 형식
@pytest.mark.parametrize("argv", [
    ["set-pages", "--file", "a/b"],
    ["add-files", "--files", "x.pdf", "--group", "g"],
    ["erase-project"],
    ["translate"],
    ["export-excel"],
])
def test_missing_project_does_not_succeed_and_creates_nothing(tmp_path, capsys, argv):
    """없는 프로젝트 폴더를 주면 성공(0)하지 않고, 그 자리에 폴더나 파일을 만들지 않는다."""
    missing = tmp_path / "없는프로젝트"
    assert _fails(*argv[:1], "--project", str(missing), *argv[1:])
    capsys.readouterr()
    assert not missing.exists() and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("argv", [
    ["set-pages", "--file", "카드/cards", "--exclude", "1"],
    ["add-files", "--files", "x.pdf", "--group", "카드"],
    ["erase-project"],
    ["compose-project"],
    ["export-excel"],
])
def test_newer_format_project_is_reported_without_traceback(tmp_path, capsys, argv):
    """새 버전이 만든 프로젝트는 어느 명령에서든 traceback 대신 ‘새 버전’ 안내와 종료 코드 1."""
    info, _fd = _project(tmp_path)
    f = info.dir / "project.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    data["format"] = formats.PROJECT + 1
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    rc, _o, err = _run(capsys, argv[0], "--project", str(info.dir), *argv[1:])
    assert rc == 1 and err.startswith("[cardtranslater]") and "새 버전" in err
    assert "Traceback" not in err


def test_newer_format_error_raised_inside_any_command_is_caught(monkeypatch, capsys):
    """명령 안쪽(service 호출 중)에서 NewerFormatError가 나도 main이 잡아 1로 끝낸다."""
    def boom(*_a, **_k):
        raise service.NewerFormatError("번역 파일", 9, 1)

    monkeypatch.setattr(service, "translate_project", boom)
    rc, _o, err = _run(capsys, "translate", "--project", "아무거나")
    assert rc == 1 and err.startswith("[cardtranslater] 더 새 버전의 CardTranslater가 만든 번역 파일") and "형식 9" in err


# ---------------------------------------------------------------- export-excel
def test_export_excel_refuses_to_overwrite_without_force(tmp_path, capsys):
    """이미 있는 검수 엑셀은 덮어쓰지 않고 1(--force 안내). --force를 붙이면 다시 만든다."""
    info, _fd = _project(tmp_path)
    rc, out, _e = _run(capsys, "export-excel", "--project", str(info.dir))
    assert rc == 0 and out.startswith("[export-excel]")
    xlsx = tmp_path / "games" / "G" / "번역_검수.xlsx"
    assert xlsx.exists()
    before = xlsx.read_bytes()
    xlsx.write_bytes(before + b"\x00")  # 사람이 손댄 것처럼 바꿔 둔다: 덮어쓰면 이 표시가 사라진다
    marked = xlsx.read_bytes()
    rc, _o, err = _run(capsys, "export-excel", "--project", str(info.dir))
    assert rc == 1 and "--force" in err and xlsx.read_bytes() == marked
    rc, _o, _e = _run(capsys, "export-excel", "--project", str(info.dir), "--force")
    assert rc == 0 and xlsx.read_bytes() != marked


# ---------------------------------------------------------------- log-times
_LOG = ("2026-11-11 10:00:00,000 INFO    [Dummy-1] cardtranslater.time: [시간] ⑥ 글자 지우기 [엘프] 16.0초 | 쪽 20\n"
        "2026-11-11 10:00:01,000 INFO    [Dummy-1] cardtranslater.time: [시간] 작업 ⑥ 글자 지우기 (erase_project) 16.2초 끝\n"
        "2026-11-11 10:00:02,000 INFO    [Dummy-1] cardtranslater.time: [시간] 작업 ⑥ 한글 넣기 (compose_project) 3.0초 done\n")


def test_log_times_last_limits_to_recent_lines(tmp_path, capsys):
    """--last N은 로그의 최근 N줄에서만 시간표를 만든다 (오래된 시간 줄은 빠진다)."""
    f = tmp_path / "sent.log"
    f.write_text(_LOG, encoding="utf-8")
    rc, out, _e = _run(capsys, "log-times", "--file", str(f))
    assert rc == 0 and "16.0초" in out and "compose_project" in out
    rc, out, _e = _run(capsys, "log-times", "--file", str(f), "--last", "1")
    assert rc == 0 and "compose_project" in out and "16.0초" not in out and "erase_project" not in out


def test_log_times_with_empty_or_missing_file(tmp_path, capsys):
    """시간 줄이 없는 로그는 0으로 끝나고 표 없이 안내만. 없는 파일은 성공하지 않는다."""
    empty = tmp_path / "empty.log"
    empty.write_text("", encoding="utf-8")
    rc, out, _e = _run(capsys, "log-times", "--file", str(empty))
    assert rc == 0 and "erase_project" not in out
    assert _fails("log-times", "--file", str(tmp_path / "없음.log"))


def test_log_times_without_file_reads_the_isolated_log_dir(capsys):
    """--file이 없으면 이 PC의 로그 폴더(테스트에서는 임시 폴더)를 읽고, 비어 있어도 0으로 끝난다."""
    rc, out, _e = _run(capsys, "log-times", "--last", "5")
    assert rc == 0 and "단계별 시간" in out


# ---------------------------------------------------------------- 결과 -> 종료 코드 (가짜 service)
def _stub(monkeypatch, name, result):
    def fn(*_a, **_k):
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(service, name, fn)


def _ext(**kw):
    base = dict(state="done", model="m1", engine="claude-code", mode="double-check", output_dir="out", equiv_usd=0.5,
                spent_usd=0.1, done_pages=[1, 2], remaining_pages=[], failed={}, recheck_cells=0, recheck_agreed=0,
                recheck_disagreed=0, reason="", retry_after=None)
    base.update(kw)
    return NS(**base)


@pytest.mark.parametrize("res,code,where,needle", [
    (_ext(), 0, "out", "[extract] 완료"),
    (_ext(state="waiting_batch", reason="일괄 처리 기다림"), 0, "out", "일괄 처리 기다림"),
    (_ext(state="blocked", reason="로그인 안 됨"), 1, "err", "/login"),
    (_ext(state="blocked", engine="api", reason="키 없음"), 1, "err", "ANTHROPIC_API_KEY"),
    (_ext(state="paused", reason="한도", retry_after="내일"), 3, "err", "한도"),
    (_ext(failed={3: "읽기 실패"}, recheck_cells=2, recheck_agreed=1, recheck_disagreed=1), 0, "out", "[실패] p3: 읽기 실패"),
    (KeyboardInterrupt(), 130, "err", "멈춤"),
])
def test_extract_result_to_exit_code(monkeypatch, capsys, res, code, where, needle):
    """extract: 완료 0, 일괄 대기 0, 막힘 1(엔진별 안내), 일시 정지 3, Ctrl+C 130. 실패 쪽은 다시 하는 방법과 함께 보인다."""
    _stub(monkeypatch, "extract", res)
    rc, out, err = _run(capsys, "extract", "--project", "p")
    assert rc == code and needle in (out if where == "out" else err)


def test_extract_cost_line_depends_on_engine(monkeypatch, capsys):
    """claude-code는 ‘요금제 사용(환산)’, api는 ‘쓴 비용’으로 알린다."""
    _stub(monkeypatch, "extract", _ext())
    _rc, out, _e = _run(capsys, "extract", "--project", "p")
    assert "요금제 사용" in out and "읽음 2장" in out
    _stub(monkeypatch, "extract", _ext(engine="api"))
    _rc, out, _e = _run(capsys, "extract", "--project", "p", "--engine", "api")
    assert "쓴 비용 약 $0.100" in out


def _erase(**kw):
    base = dict(ok=True, error="", output_dir="out", warnings={})
    base.update(kw)
    return NS(**base)


def test_erase_result_to_exit_code(monkeypatch, capsys):
    """erase: 성공 0(쪽별 경고 출력), 실패 2(예전 결과는 그대로라고 안내), Ctrl+C 130."""
    _stub(monkeypatch, "erase", _erase(warnings={2: ["글자가 남음"]}))
    rc, out, _e = _run(capsys, "erase", "--project", "p", "--pages", "1-2")
    assert rc == 0 and "p2: 글자가 남음" in out
    _stub(monkeypatch, "erase", _erase(ok=False, error="PDF 오류"))
    rc, _o, err = _run(capsys, "erase", "--project", "p", "--pages", "1")
    assert rc == 2 and "PDF 오류" in err and "그대로" in err
    _stub(monkeypatch, "erase", KeyboardInterrupt())
    assert _run(capsys, "erase", "--project", "p", "--pages", "1")[0] == 130


def _comp(**kw):
    base = dict(state="done", rows=0, blocking=[], issues=[], status_summary={}, error="", output_dir="out")
    base.update(kw)
    return NS(**base)


@pytest.mark.parametrize("res,args,code,where,needle", [
    (_comp(state="blocked", blocking=["엑셀 없음"]), [], 1, "err", "[멈춤] 엑셀 없음"),
    (_comp(state="needs_confirmation", issues=["확인할 칸"]), [], 1, "err", "--yes"),
    (_comp(state="failed", error="그리기 실패"), [], 2, "err", "그리기 실패"),
    (_comp(status_summary={"ok": ["a", "b"]}), ["--excel", "x.xlsx"], 0, "out", "ok: 2"),
    (KeyboardInterrupt(), [], 130, "err", "멈춤"),
])
def test_compose_result_to_exit_code(monkeypatch, capsys, res, args, code, where, needle):
    """compose: 막힘 1, 확인 필요 1(--yes 안내), 실패 2, 성공 0(엑셀 줄 수·상태 요약), Ctrl+C 130."""
    _stub(monkeypatch, "compose", res)
    rc, out, err = _run(capsys, "compose", "--project", "p", *args)
    assert rc == code and needle in (out if where == "out" else err)


def _tr(**kw):
    base = dict(state="done", reason="", retry_after=None, cells=5, translated=3, from_glossary=1, cached=1,
                term_mismatch=[], icon_mismatch=[], leftover=[], josa_wrong=[], josa_fixed=[])
    base.update(kw)
    return NS(**base)


def test_translate_result_to_exit_code_and_warnings(monkeypatch, capsys):
    """translate: 막힘 1, 일시 정지 3, Ctrl+C 130, 성공 0. 용어·아이콘 불일치와 일본어 남음을 칸 수로 알린다."""
    _stub(monkeypatch, "translate_project", _tr(term_mismatch=["a", "b"], icon_mismatch=["c"], leftover=["d"]))
    rc, out, _e = _run(capsys, "translate", "--project", "p")
    assert rc == 0 and "용어 불일치 2칸" in out and "아이콘 불일치 1칸" in out and "일본어가 남은 번역 1칸" in out
    _stub(monkeypatch, "translate_project", _tr(state="blocked", reason="용어집 미확정"))
    rc, _o, err = _run(capsys, "translate", "--project", "p")
    assert rc == 1 and "용어집 미확정" in err
    _stub(monkeypatch, "translate_project", _tr(state="paused", reason="한도", retry_after="내일"))
    rc, _o, err = _run(capsys, "translate", "--project", "p")
    assert rc == 3 and "한도" in err
    _stub(monkeypatch, "translate_project", KeyboardInterrupt())
    assert _run(capsys, "translate", "--project", "p")[0] == 130


def _fe(**kw):
    base = dict(state="done", reason="", retry_after=None, issues=[], new_terms=2, confirmed_terms=1, review_xlsx="r.xlsx")
    base.update(kw)
    return NS(**base)


@pytest.mark.parametrize("res,code,where,needle", [
    (_fe(state="needs_confirmation", issues=["남은 카드"]), 1, "err", "--yes"),
    (_fe(state="blocked", reason="엔진 없음"), 1, "err", "엔진 없음"),
    (_fe(state="paused", reason="한도", retry_after="내일"), 3, "err", "내일 이후"),
    (_fe(state="icons_review", reason="이름 없는 아이콘 3개"), 2, "out", "아이콘 이름을 정해야"),
    (_fe(), 0, "out", "새 용어 후보 2개"),
])
def test_finish_extraction_result_to_exit_code(monkeypatch, capsys, res, code, where, needle):
    """finish-extraction: 확인 필요 1, 막힘 1, 일시 정지 3, 아이콘 이름 먼저 2, 성공 0."""
    _stub(monkeypatch, "finish_extraction", res)
    rc, out, err = _run(capsys, "finish-extraction", "--project", "p")
    assert rc == code and needle in (out if where == "out" else err)


def test_extract_project_codes_and_limit(monkeypatch, capsys):
    """extract-project: 완료 0, 일시 정지 3, 그 밖의 멈춤 1, Ctrl+C 130. --limit은 시험 모드 문구(0이면 끔)를 보인다."""
    files = [{"file": "카드/a", "state": "done", "done": 2, "remaining": 0, "failed": 0, "recheck": (1, 0)}]
    res = NS(state="done", files=files, reason="", retry_after=None)
    _stub(monkeypatch, "extract_project", res)
    monkeypatch.setattr(service, "set_card_limit", lambda p, n: n)
    rc, out, _e = _run(capsys, "extract-project", "--project", "p", "--limit", "3")
    assert rc == 0 and "앞 3장만" in out and "카드/a: done, 읽음 2장" in out
    rc, out, _e = _run(capsys, "extract-project", "--project", "p", "--limit", "0")
    assert "시험 모드 끔" in out
    _stub(monkeypatch, "extract_project", NS(state="paused", files=[], reason="한도", retry_after=None))
    assert _run(capsys, "extract-project", "--project", "p")[0] == 3
    blocked = NS(state="blocked", files=[{"file": "카드/a", "state": "blocked", "reason": "영역 템플릿 없음"}],
                 reason="영역 지정 필요", retry_after=None)
    _stub(monkeypatch, "extract_project", blocked)
    rc, out, err = _run(capsys, "extract-project", "--project", "p")
    assert rc == 1 and "(영역 템플릿 없음)" in out and "영역 지정 필요" in err
    _stub(monkeypatch, "extract_project", KeyboardInterrupt())
    assert _run(capsys, "extract-project", "--project", "p")[0] == 130


def test_find_icons_import_icons_and_import_glossary_codes(monkeypatch, capsys):
    """find-icons: 정할 것이 없으면 0, 있으면 2(엑셀 위치 안내). import-*: 막힘·확인 필요 1, 성공 0."""
    _stub(monkeypatch, "find_icons", NS(state="done", auto={"coin": 2}, groups=0, occurrences=0, not_found=0,
                                        reason="", review_xlsx=None))
    rc, out, _e = _run(capsys, "find-icons", "--project", "p", "--no-suggest")
    assert rc == 0 and "[[coin]] 2곳" in out and "정할 아이콘이 없습니다" in out
    _stub(monkeypatch, "find_icons", NS(state="icons_review", auto={}, groups=3, occurrences=7, not_found=1,
                                        reason="일부 못 찾음", review_xlsx="i.xlsx"))
    rc, out, _e = _run(capsys, "find-icons", "--project", "p")
    assert rc == 2 and "묶음 3개 (7곳), 위치 못 찾음 1곳" in out and "i.xlsx" in out

    _stub(monkeypatch, "import_icons", NS(state="blocked", blocking=["이름 겹침"], added=[], reused=[], replaced=0, removed=0))
    rc, _o, err = _run(capsys, "import-icons", "--project", "p", "--excel", "x.xlsx")
    assert rc == 1 and "[멈춤] 이름 겹침" in err
    _stub(monkeypatch, "import_icons", NS(state="done", blocking=[], added=["coin"], reused=["gem"], replaced=4, removed=1))
    rc, out, _e = _run(capsys, "import-icons", "--project", "p", "--excel", "x.xlsx")
    assert rc == 0 and "새로 넣음: coin" in out and "[[?]] 4곳" in out

    base = dict(blocking=[], issues=[], version=2, terms=9, changed=[])
    _stub(monkeypatch, "import_glossary", NS(state="blocked", **{**base, "blocking": ["빈 번역"]}))
    assert _run(capsys, "import-glossary", "--project", "p", "--excel", "x")[0] == 1
    _stub(monkeypatch, "import_glossary", NS(state="needs_confirmation", **{**base, "issues": ["확인"]}))
    rc, _o, err = _run(capsys, "import-glossary", "--project", "p", "--excel", "x")
    assert rc == 1 and "--yes" in err
    _stub(monkeypatch, "import_glossary", NS(state="done", **{**base, "changed": ["判定"]}))
    rc, out, _e = _run(capsys, "import-glossary", "--project", "p", "--excel", "x", "--yes")
    assert rc == 0 and "버전 2, 용어 9개" in out and "判定" in out


def test_project_step_commands_print_each_file_and_return_codes(monkeypatch, capsys):
    """erase-project·compose-project: 파일마다 상태 줄(막힘은 stderr), 완료 0, 아니면 1. 확인 필요면 --yes 안내."""
    files = [{"file": "카드/a", "state": "done", "pages": 2, "dir": "x", "issues": [], "blocking": []},
             {"file": "카드/b", "state": "blocked", "issues": ["확인 항목"], "blocking": ["멈춤 이유"]}]
    _stub(monkeypatch, "erase_project", NS(state="blocked", reason="한 파일 막힘", files=files))
    rc, out, err = _run(capsys, "erase-project", "--project", "p", "--redo")
    assert rc == 1 and "카드/a: done (pages=2)" in out and "[확인] 확인 항목" in out
    assert "[멈춤] 멈춤 이유" in err and "[erase-project] blocked: 한 파일 막힘" in err
    _stub(monkeypatch, "compose_project", NS(state="needs_confirmation", reason="확인 필요", files=[]))
    rc, _o, err = _run(capsys, "compose-project", "--project", "p", "--draft")
    assert rc == 1 and "--yes" in err
    _stub(monkeypatch, "compose_project", NS(state="done", reason="", files=[]))
    rc, out, _e = _run(capsys, "compose-project", "--project", "p", "--yes")
    assert rc == 0 and "[compose-project] 완료" in out


def test_extract_eval_and_learn_tag_colors_report_nothing_to_do(monkeypatch, capsys):
    """비교할 칸이 없으면 extract-eval은 1, 배울 카드가 없으면 learn-tag-colors는 1 (stderr 안내)."""
    _stub(monkeypatch, "evaluate_extract", {"cells": 0})
    rc, out, _e = _run(capsys, "extract-eval", "--project", "p")
    assert rc == 1 and "비교할 칸이 없습니다" in out
    _stub(monkeypatch, "evaluate_extract", {"cells": 2, "exact_rate": 0.5, "char_acc_mean": 0.9, "wrong": 1,
                                            "wrong_flagged_uncertain": 1,
                                            "rows": [{"exact": False, "uncertain": True, "key": "p1#이름", "char_acc": 0.5,
                                                      "got": "あ", "truth": "い"}]})
    rc, out, _e = _run(capsys, "extract-eval", "--project", "p")
    assert rc == 0 and "완전 일치 50.0%" in out and "확인필요 p1#이름" in out
    _stub(monkeypatch, "learn_tag_colors", ({}, ["경고"]))
    rc, out, err = _run(capsys, "learn-tag-colors", "--project", "p")
    assert rc == 1 and "[확인] 경고" in out and "배울 카드가 없습니다" in err
    _stub(monkeypatch, "learn_tag_colors", ({"태그": [{"text": "공격", "color": "#f00", "samples": 3}]}, []))
    rc, out, _e = _run(capsys, "learn-tag-colors", "--project", "p", "--save")
    assert rc == 0 and "공격=#f00(3)" in out and "regions.json에 저장함" in out



def test_missing_project_and_bad_pages_end_with_message_not_traceback(tmp_path, capsys):
    """없는 프로젝트 폴더·범위 밖 쪽은 traceback 대신 알리고 1로 끝난다."""
    from app import cli

    assert cli.main(["set-pages", "--project", str(tmp_path / "없음"), "--file", "a/b", "--exclude", "1"]) == 1
    err = capsys.readouterr().err
    assert "없음" in err and "Traceback" not in err
    assert cli.main(["log-times", "--file", str(tmp_path / "없는.log")]) == 1


def test_broken_json_is_not_hidden_as_user_error(tmp_path):
    """깨진 project.json은 사람이 준 값의 잘못이 아니다: 원인 위치가 보이게 예외를 그대로 올린다."""
    import json as _json

    import pytest

    from app import cli, workspace

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    (info.dir / "project.json").write_text("{깨짐", encoding="utf-8")
    with pytest.raises(_json.JSONDecodeError):
        cli.main(["set-pages", "--project", str(info.dir), "--file", "a/b", "--exclude", "1"])


def test_debug_env_reraises(tmp_path, monkeypatch):
    import pytest

    from app import cli

    monkeypatch.setenv("CARDTRANSLATER_DEBUG", "1")
    with pytest.raises(FileNotFoundError):
        cli.main(["set-pages", "--project", str(tmp_path / "없음"), "--file", "a/b", "--exclude", "1"])


def test_add_missing_pdf_leaves_no_empty_file_folder(tmp_path):
    from app import workspace

    info, _ = workspace.create_project("p", "G", root=tmp_path)
    r = workspace.add_files(info, [tmp_path / "없는.pdf"], "카드", new_group=True)
    assert r["added"] == [] and "파일이 없습니다" in r["skipped"][0]
    assert not list((workspace.groups_dir(info) / "카드").glob("files/*"))

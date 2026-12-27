"""바뀐 코드에 맞는 테스트 묶음만 돌린다. 빌드·릴리스 전에는 전체 (packaging/release.py가 스스로 전체를 돌린다).

    .venv/Scripts/python scripts/run_tests.py              # 커밋하지 않은 변경에 맞는 묶음
    .venv/Scripts/python scripts/run_tests.py --since v1.60.12   # 그 커밋 뒤의 변경까지
    .venv/Scripts/python scripts/run_tests.py icons erase  # 묶음을 골라서
    .venv/Scripts/python scripts/run_tests.py --all        # 전체 (네 묶음으로 나눠 동시에)
    .venv/Scripts/python scripts/run_tests.py --list       # 묶음과 파일, 무엇을 돌릴지만 보기

여러 곳이 함께 쓰는 파일(workspace·formats·conftest 등)이나 표에 없는 앱 파일이 바뀌면 전체를 돌린다.
새 테스트 파일은 GROUPS에 걸려야 한다 (tests/test_run_tests_script.py가 지킨다).
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALL = "all"
PARTS = 4  # 전체를 돌릴 때 동시에 띄우는 pytest 수

# 묶음 -> 테스트 파일 이름(test_ 와 .py 뺀 것)의 모양. 한 파일이 여러 묶음에 들어도 된다.
GROUPS: dict[str, list[str]] = {
    "base": ["layers", "service_exports", "licenses", "version"],  # 1초 남짓이라 늘 함께 돈다
    "extract": ["extract", "api_*", "cancel_claude", "reread_settle", "region_text_only", "local_read_script", "llm_local", "llm_gemini",
                "ai_models",
                "source_check*", "big_icon_lines", "icon_art_lines", "safe_results", "icon_reread_*", "claude_setup"],
    "icons": ["icon*", "source_check*", "big_icon_lines", "card_*", "fill_icon_names_rows", "keep_paragraphs",
              "compose_*icon*", "reread_settle", "erase_speed", "erase_neighbours"],
    "translate": ["translate", "glossary", "josa", "excel_io", "term_changes", "project_steps", "game_scope", "review_dialog_qt",
                  "llm_local", "llm_gemini", "api_cost", "api_errors"],
    "erase": ["erase_*", "cut_line_unread", "visible_defects", "compose_*", "layout_compose", "upscale", "parallel", "service", "project_steps",
              "region_text_only", "typeset_even", "keep_paragraphs", "icon_only_regions", "icons_inline", "icon_art_lines"],
    "typeset": ["typeset*", "cut_line_unread", "compose_*", "layout_compose", "partial_bold", "paragraph_breaks", "keep_paragraphs", "visible_defects",
                "fonts*", "font_*", "stale_composed", "parallel", "service", "project_steps", "result_viewer_qt",
                "icon_ink_size", "icons_inline", "erase_vector", "erase_pdf"],
    "files": ["images", "unknown_dpi", "import_first_sheet", "card_size_cut", "recut", "align", "regions", "upscale", "trash_restore",
              "reset_*", "formats", "safe_results", "game_scope", "test_runs", "project_steps", "regress", "jsonio",
              "print_sheet"],
    "screen": ["qt", "unknown_dpi", "*_qt", "qt_worker", "ui_codes", "ui_log", "card_*", "source_check*", "done_sound", "maximize",
               "exit_process", "region_scene_exit", "results_bad_pages_text", "issue_grouping", "font_mode_default",
               "fonts*", "font_pack", "import_first_sheet", "big_icon_lines", "term_changes", "trash_restore",
               "paragraph_breaks", "applog_more", "log_insights", "icon_names", "icon_review", "api_cost", "recut",
               "reset_pause", "test_runs", "glossary", "upscale", "region_text_only", "llm_local", "llm_gemini", "fill_icon_names_rows",
               "print_sheet"],
    "log": ["applog*", "eventlog", "log_gaps", "log_insights", "ui_log", "ui_usage_script", "qt_worker", "cancel_claude", "cli"],
    "cli": ["cli", "llm_local", "llm_gemini", "eventlog", "formats"],
    "tools": ["hook_*", "regress", "release_notes", "release_checks", "ui_usage_script", "local_read_script", "log_insights", "eventlog",
              "run_tests_script", "font_pack"],
}

# 바뀐 파일 -> 묶음. 위에서부터 처음 맞는 줄을 쓴다. 맞는 줄이 없는 앱 파일은 전체.
RULES: list[tuple[str, list[str]]] = [
    ("app/qt/worker.py", ["screen", "log"]),
    ("app/qt/ui_log.py", ["screen", "log"]),
    ("app/qt/*", ["screen"]),
    ("app/icons*.py", ["icons", "extract", "erase", "typeset", "translate"]),
    ("app/extract*.py", ["extract", "icons", "translate", "typeset"]),
    ("app/llm*.py", ["extract", "translate", "icons"]),
    ("app/costs.py", ["extract", "translate"]),
    ("app/credentials.py", ["extract", "screen"]),
    ("app/claude_setup.py", ["extract"]),
    ("app/erase*.py", ["erase", "typeset"]),
    ("app/upscale.py", ["erase", "files"]),
    ("app/typeset*.py", ["typeset", "erase", "icons"]),
    ("app/compose_check.py", ["typeset", "erase"]),
    ("app/font_*.py", ["typeset", "tools"]),
    ("app/card_edits.py", ["typeset", "translate", "screen"]),
    ("app/review_marks.py", ["translate", "screen"]),
    ("app/translate.py", ["translate", "extract", "icons"]),
    ("app/glossary.py", ["translate", "icons"]),
    ("app/josa.py", ["translate", "typeset"]),
    ("app/excel_io.py", ["translate", "icons", "extract"]),
    ("app/images.py", ["files", "screen"]),
    ("app/align.py", ["files", "erase"]),
    ("app/print_sheet.py", ["files"]),
    ("app/applog.py", ["log"]),
    ("app/eventlog.py", ["log", "extract", "tools"]),
    ("app/runlog.py", ["log", "erase"]),
    ("app/report.py", ["erase", "typeset"]),
    ("app/release_notes.py", ["tools", "screen"]),
    ("app/cli.py", ["cli"]),
    ("app/version.py", ["tools"]),
    ("app/service/_cells_icons.py", ["icons", "extract", "screen"]),
    ("app/service/_source_check.py", ["icons", "extract", "screen"]),
    ("app/service/_costs.py", ["extract", "translate"]),
    ("app/service/_extract.py", ["extract", "icons", "translate", "screen"]),
    ("app/service/_glossary.py", ["translate", "icons", "screen"]),
    ("app/service/_review.py", ["translate", "screen"]),
    ("app/service/_fonts.py", ["typeset", "screen"]),
    ("app/service/_erase_compose.py", ["erase", "typeset", "files", "screen"]),
    ("app/service/_translate_erase.py", ["erase", "typeset", "translate", "screen"]),
    ("app/service/_test_runs.py", ["files", "screen"]),
    ("app/service/_overview.py", ["files", "translate", "typeset", "extract", "screen"]),
    ("app/service/_regions.py", ["files", "extract", "screen"]),
    ("app/service/_print.py", ["files", "screen"]),
    ("app/service/_manage.py", ["files", "translate", "screen"]),
    ("app/service/__init__.py", ["screen", "cli"]),  # 내보내기만 한다: 빠진 이름은 base의 service_exports·layers가 잡는다
    ("app/settings.py", ["screen", "translate", "extract", "files", "log"]),
    ("app/*", [ALL]),
    ("tests/conftest.py", [ALL]),
    ("tests/test_*.py", []),  # 바뀐 테스트 파일 자신만 (selected가 넣는다)
    ("pytest.ini", [ALL]),
    ("requirements.txt", [ALL]),
    ("fonts/*", ["typeset"]),
    ("scripts/*", ["tools"]),
    ("packaging/*", ["tools"]),
    (".claude/hooks/*", ["tools"]),
    (".claude/settings.json", ["tools"]),
    ("CHANGELOG.md", ["tools"]),
    ("LICENSE", ["tools"]),
    ("THIRD_PARTY_NOTICES.md", ["tools"]),
]


def test_files() -> list[str]:
    return sorted(p.name for p in (ROOT / "tests").glob("test_*.py"))


def files_of(group: str, names: list[str] | None = None) -> list[str]:
    names = test_files() if names is None else names
    return [n for n in names if any(fnmatch.fnmatchcase(n[5:-3], pat) for pat in GROUPS[group])]


def groups_for(path: str) -> list[str]:
    """바뀐 파일 하나에 맞는 묶음. 문서처럼 테스트와 상관없는 파일은 빈 목록."""
    return next((groups for pat, groups in RULES if fnmatch.fnmatchcase(path, pat)), [])


def selected(changed: list[str], names: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(묶음, 돌릴 테스트 파일). 전체를 돌려야 하면 묶음은 [ALL]."""
    names = test_files() if names is None else names
    groups = sorted({g for p in changed for g in groups_for(p)})
    if ALL in groups:
        return [ALL], names
    own = {p.split("/")[-1] for p in changed if fnmatch.fnmatchcase(p, "tests/test_*.py")}
    if not groups and not own:
        return [], []
    groups = sorted({*groups, "base"})
    want = own.union(*(files_of(g, names) for g in groups))
    return groups, [n for n in names if n in want]


def changed_files(since: str | None) -> list[str]:
    def git(*args: str) -> list[str]:
        r = subprocess.run(["git", *args, "-z"], cwd=ROOT, capture_output=True, check=True)
        return [x for x in r.stdout.decode("utf-8").split("\0") if x]

    return sorted({*git("diff", "--name-only", "--no-renames", since or "HEAD"),
                   *git("ls-files", "--others", "--exclude-standard")})


def split(names: list[str], parts: int) -> list[list[str]]:
    """순서를 지킨 채 시험 글자 수가 비슷하게 나눈다 (순서가 바뀌면 깨지는 화면 테스트가 있다)."""
    sizes = [(ROOT / "tests" / n).stat().st_size for n in names]
    total, seen, out = sum(sizes) or 1, 0, [[] for _ in range(parts)]
    for n, size in zip(names, sizes):
        out[min(parts - 1, (seen + size // 2) * parts // total)].append(n)
        seen += size
    return [p for p in out if p]


def run(names: list[str], parts: int, extra: list[str]) -> int:
    """묶음마다 pytest를 하나씩 띄운다. 하나라도 실패하면(끝날 때 죽은 것도) 1."""
    import tempfile

    t0, jobs = time.monotonic(), []
    for part in split(names, parts):
        log = tempfile.TemporaryFile()
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra, *(f"tests/{n}" for n in part)]
        jobs.append((subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT), log))
    failed = 0
    for p, log in jobs:
        code = p.wait()
        log.seek(0)
        text = log.read().decode("utf-8", "replace")
        log.close()
        if code:
            failed += 1
            print(text)
        print(f"[종료 코드 {code}] " + (text.strip().splitlines() or ["(출력 없음)"])[-1], flush=True)
    print(f"{'실패' if failed else '통과'}: 테스트 파일 {len(names)}개, {time.monotonic() - t0:.0f}초")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="바뀐 코드에 맞는 테스트 묶음만 돌린다.")
    ap.add_argument("groups", nargs="*", metavar="묶음", help=", ".join(GROUPS))
    ap.add_argument("--all", action="store_true", help="전체")
    ap.add_argument("--since", help="이 커밋·태그 뒤의 변경까지 본다 (기본: 커밋하지 않은 변경)")
    ap.add_argument("--list", action="store_true", help="돌리지 않고 고른 것만 보여 준다")
    ap.add_argument("--parts", type=int, default=PARTS, help=f"동시에 띄울 pytest 수 (기본 {PARTS})")
    a, extra = ap.parse_known_args(argv)
    unknown = [g for g in a.groups if g not in GROUPS]
    if unknown:
        ap.error(f"없는 묶음: {', '.join(unknown)} (있는 묶음: {', '.join(GROUPS)})")
    if a.all:
        groups, names = [ALL], test_files()
    elif a.groups:
        groups = sorted({*a.groups, "base"})
        want = {n for g in groups for n in files_of(g)}
        names = [n for n in test_files() if n in want]
    else:
        groups, names = selected(changed_files(a.since))
    if not names:
        print("바뀐 코드가 없어 돌릴 테스트가 없습니다 (전체: --all)")
        return 0
    print(f"묶음: {', '.join(groups)} — 테스트 파일 {len(names)}/{len(test_files())}개", flush=True)
    if a.list:
        print("\n".join(names))
        return 0
    return run(names, max(1, a.parts), extra)


if __name__ == "__main__":
    sys.exit(main())

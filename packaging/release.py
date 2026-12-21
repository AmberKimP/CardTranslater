"""릴리스 준비: 검사 → 전체 테스트 → exe 빌드 → 설치 파일을 ‘하나씩 차례로’ 한다.

    .venv/Scripts/python packaging/release.py            # 전부
    .venv/Scripts/python packaging/release.py --check    # 검사만 (테스트·빌드 없이)

되풀이된 실수를 막으려고 만들었다 (.omc/notepads/autopilot/problems.md):
- 테스트와 빌드를 동시에 돌려 메모리 부족으로 둘 다 죽음 → 여기서는 항상 차례로.
- autopilot 상태가 남아 있으면 git push가 막힘 → 상태 파일이 있으면 먼저 알린다 (/oh-my-claudecode:cancel).
- CHANGELOG 설치 파일 이름의 <날짜>를 채우지 않고 커밋함 → 설치 파일을 만든 뒤 그 이름으로 채운다.
- 이미 태그가 있는 버전에 덧붙임 → 태그가 있으면 멈춘다.
- Samples/(사용자 스캔)가 커밋에 들어감 → 스테이지에 있으면 멈춘다.

커밋·태그·push는 하지 않는다 (사람이 확인한 뒤에).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def version() -> str:
    m = re.search(r'VERSION\s*=\s*"([^"]+)"', (ROOT / "app" / "version.py").read_text(encoding="utf-8"))
    return m.group(1) if m else ""


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout


def _active(state: Path) -> bool:
    """끝난(`active: false`) 상태 파일은 다른 세션이 남긴 것이라 막지 않는다 (1.61.3·1.63.1에서 여기서 멈춤).
    읽지 못하면 막는 쪽으로."""
    try:
        return json.loads(state.read_text(encoding="utf-8")).get("active", True) is not False
    except (OSError, ValueError, AttributeError):
        return True


def checks() -> list[str]:
    """멈춰야 할 문제 목록 (비면 통과)."""
    v, bad = version(), []
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if not v:
        bad.append("app/version.py에서 VERSION을 찾지 못함")
    elif f"## {v} " not in changelog:
        bad.append(f"CHANGELOG.md에 ‘## {v} — 날짜’ 항목이 없음")
    if v and git("tag", "--list", f"v{v}").strip():
        bad.append(f"태그 v{v}가 이미 있음: 버전을 올리세요 (태그 붙은 버전에는 덧붙이지 않는다)")
    if any(line[3:].startswith("Samples/") for line in git("status", "--porcelain").splitlines() if line[0] not in " ?"):
        bad.append("Samples/(사용자 스캔)가 스테이지에 있음: git restore --staged Samples")
    states = [p for p in (ROOT / ".omc" / "state").glob("**/autopilot-state.json") if _active(p)]
    if states:
        # cancel만 하면 그 실행에서 배운 것이 사라진다 (12-03·12-08 세 번 closeout 없이 끝남)
        bad.append("autopilot 상태가 남아 있어 git push가 막힘: 먼저 .omc/notepads/autopilot/problems.md에 이번 실행에서 "
                   "되풀이된 문제를 한 줄씩 적고(closeout), 그다음 /oh-my-claudecode:cancel ("
                   + ", ".join(str(p.relative_to(ROOT)) for p in states) + ")")
    return bad


# 실제 카드 회귀(scripts/regress.py)가 보는 코드: 단위 테스트는 통과해도 실제 카드에서만 깨진 일이 되풀이됐다
# (11-22 아이콘 높이 규칙, 12-02 보호 구역 줄 빠짐 — problems.md)
REGRESS_CODE = ("app/erase*.py", "app/typeset*.py", "app/icons.py", "app/images.py", "app/upscale.py")
REGRESS_DIR = ROOT / "test_runs" / "regress"


def _commit_time(rev: str) -> float:
    out = git("log", "-1", "--format=%ct", rev).strip()
    return float(out) if out else 0.0


def regress_warnings() -> list[str]:
    """멈추지는 않지만 알릴 것: 지우기·한글 넣기 코드가 바뀌었는데 회귀 비교를 안 돌렸거나 기준이 낡음."""
    tag = git("describe", "--tags", "--abbrev=0").strip()
    if not tag:
        return []
    committed = [ln for ln in git("log", "--format=%ct", f"{tag}..HEAD", "--", *REGRESS_CODE).split() if ln]
    dirty = git("status", "--porcelain", "--", *REGRESS_CODE).strip()
    if not committed and not dirty:
        return []
    changed_at = max([float(t) for t in committed] or [_commit_time(tag)])
    runs = sorted((REGRESS_DIR / "runs").glob("*")) if (REGRESS_DIR / "runs").is_dir() else []
    last_run = max((p.stat().st_mtime for p in runs), default=0.0)
    out = []
    if dirty or last_run < changed_at:
        out.append(f"{tag} 뒤 지우기·한글 넣기 코드가 바뀌었는데 그 뒤 회귀 비교를 안 돌림: "
                   ".venv/Scripts/python scripts/regress.py check")
    base = REGRESS_DIR / "baseline"
    if base.is_dir() and base.stat().st_mtime < _commit_time(tag):
        out.append(f"회귀 기준(test_runs/regress/baseline)이 {tag}보다 오래됨: 이 릴리스 뒤 scripts/regress.py save")
    return out


def run(step: str, args: list[str]) -> None:
    print(f"\n== {step}: {' '.join(args)}", flush=True)
    r = subprocess.run(args, cwd=ROOT)
    if r.returncode:
        sys.exit(f"{step} 실패 (종료 코드 {r.returncode})")


def run_tests() -> None:
    """전체 테스트. 끝날 때 프로세스가 죽어도(종료 코드가 0~5 밖) 실패로 본다: 다 통과해도 Qt 객체를 잘못 다루면
    끝날 때 힙이 깨져 죽는다 (1.19.0까지 영역 지정 창의 parentItem() 호출이 그랬다 — tests/test_region_scene_exit.py)."""
    run("전체 테스트", [PY, "-m", "pytest", "-q"])


def fill_changelog_date() -> str | None:
    """dist/에 방금 만든 설치 파일 이름으로 CHANGELOG의 <날짜>를 채운다."""
    v = version()
    built = sorted((ROOT / "dist").glob(f"CardTranslater-Setup-{v}-*.exe"), key=lambda p: p.stat().st_mtime)
    if not built:
        return None
    p = ROOT / "CHANGELOG.md"
    s = p.read_text(encoding="utf-8")
    placeholder = f"CardTranslater-Setup-{v}-<날짜>.exe"
    if placeholder in s:
        p.write_text(s.replace(placeholder, built[-1].name), encoding="utf-8")
    return built[-1].name


def main(argv: list[str]) -> int:
    # 출력을 파일로 돌리면 Windows 기본(cp949)이 되어 '—' 같은 글자에서 죽는다 (빌드는 끝났는데 종료 코드 1)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    bad = checks()
    for b in bad:
        print("멈춤:", b)
    if bad:
        return 1
    for w in regress_warnings():
        print("확인:", w)
    print(f"검사 통과: {version()}")
    if "--check" in argv:
        return 0
    run_tests()  # 빌드와 동시에 돌리지 않는다 (메모리)
    run("exe 빌드", [PY, "packaging/build.py"])
    run("설치 파일", [PY, "packaging/make_installer.py"])
    name = fill_changelog_date()
    print(f"\n완료: {name or '(설치 파일을 찾지 못함)'} — 이제 커밋·태그 v{version()}·push")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

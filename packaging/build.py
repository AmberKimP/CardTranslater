"""Windows exe 빌드 (PyInstaller 폴더 방식, PRD 6장).

    .venv/Scripts/python packaging/build.py            # dist/CardTranslater/CardTranslater.exe
    .venv/Scripts/python packaging/build.py --no-test  # 빌드만 (자가 점검 생략)

- 글꼴은 기본 글꼴(catalog.json의 "bundled": true, 본고딕)만 넣는다: 정적 파일(*.ttf/*.otf)·라이선스(OFL.txt)와
  catalog.json (가변 글꼴 원본 [wght]는 뺀다). 나머지 글꼴은 글꼴 설치 파일로 따로 (packaging/make_font_pack.py).
- 빌드 뒤 exe를 --selftest로 실행해 글꼴·라이브러리·한글 그리기·화면 생성을 점검한다.
- .env(API 키)와 projects/·games/는 넣지 않는다. exe는 데이터 폴더(기본 문서/CardTranslater)를 쓴다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.version import VERSION  # noqa: E402
NAME = "CardTranslater"
EXCLUDE = ["tkinter", "pytest", "_pytest", "matplotlib", "IPython", "PyQt5", "PyQt6",
           "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick",
           "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization"]


def font_families(bundled: bool) -> set[str]:
    """catalog.json의 계열 폴더 이름: bundled=True면 프로그램에 넣는 것, False면 글꼴 설치 파일에 넣는 것."""
    cat = json.loads((ROOT / "fonts" / "catalog.json").read_text(encoding="utf-8"))
    return {f["dir"] for f in cat["families"] if bool(f.get("bundled")) == bundled}


def stage_fonts(dst: Path, families: set[str] | None = None) -> int:
    """families(계열 폴더 이름)의 글꼴과 catalog.json을 dst에 모은다. None이면 프로그램에 넣는 기본 글꼴."""
    if dst.exists():
        shutil.rmtree(dst)
    if families is None:
        families = font_families(bundled=True)
    n = 0
    for f in (ROOT / "fonts").rglob("*"):
        if f.is_dir():
            continue
        rel = f.relative_to(ROOT / "fonts")
        in_family = len(rel.parts) > 1 and rel.parts[0] in families
        font_file = f.suffix.lower() in (".ttf", ".otf") and "[" not in f.name
        keep = (in_family and (font_file or f.name == "OFL.txt")) or str(rel) == "catalog.json"
        if keep:
            out = dst / f.relative_to(ROOT / "fonts")
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, out)
            n += 1
    return n


def worktree_tree(work: Path) -> str | None:
    """작업 트리(커밋하지 않은 수정·새 파일 포함, .gitignore 제외)의 git 트리 해시 (앞 12자). 실패하면 None.
    commit이 ‘+수정’으로 남아도, 나중에 `git rev-parse <커밋>^{tree}`와 같으면 그 커밋과 같은 코드로 만든 것이다.
    진짜 인덱스는 건드리지 않게 임시 인덱스 파일에 담아 계산한다."""
    index = work / "build_tree.index"
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}
    try:
        index.unlink(missing_ok=True)
        for cmd in (["git", "read-tree", "HEAD"], ["git", "add", "-A"]):
            subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, check=True)
        out = subprocess.run(["git", "write-tree"], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
        return out.stdout.strip()[:12] or None
    except (OSError, subprocess.CalledProcessError):
        return None
    finally:
        index.unlink(missing_ok=True)


def build() -> Path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import license_check  # 같은 폴더 (packaging/)

    problems = license_check.check()
    if problems:  # 확인하지 않은 라이선스가 설치 파일에 들어가지 않게 빌드 전에 멈춘다
        raise SystemExit("[build] 라이선스를 확인하세요:\n" + "\n".join(problems))
    work = ROOT / "build"
    fonts = work / "fonts_stage"
    n = stage_fonts(fonts)
    print(f"[build] 글꼴 {n}개 파일")
    models = ROOT / "models"
    missing = [m for m in ("waifu2x/swin_unet_photo_noise1_scale2x.onnx", "waifu2x/LICENSE.txt")
               if not (models / m).is_file()]
    if missing:  # 해상도 키우기의 waifu2x 모델 (app/upscale.py): 빠지면 설정에서 고를 수 없다
        raise SystemExit(f"[build] 모델 파일이 없습니다: {missing} — .venv/Scripts/python scripts/fetch_models.py")
    info = work / "build_info.json"  # 로그에 남길 버전 (app/applog.build_info)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    info.write_text(json.dumps({"version": VERSION, "built": time.strftime("%Y-%m-%d %H:%M"),
                                "commit": commit.stdout.strip() + ("+수정" if dirty else ""),
                                "tree": worktree_tree(work)}, ensure_ascii=False),
                    encoding="utf-8")
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
            "--distpath", str(work / "dist"), "--workpath", str(work / "pyi"), "--specpath", str(work),
            "--paths", str(ROOT), "--add-data", f"{fonts}{os.pathsep}fonts",
            "--add-data", f"{ROOT / 'assets'}{os.pathsep}assets",  # 로그인 화면 그림
            "--add-data", f"{models / 'waifu2x'}{os.pathsep}models/waifu2x",  # 해상도 키우기 모델 (MIT, LICENSE.txt 함께)
            "--add-data", f"{info}{os.pathsep}.",
            "--add-data", f"{ROOT / 'CHANGELOG.md'}{os.pathsep}.",  # 도움말 > 릴리스 노트
            "--add-data", f"{ROOT / 'LICENSE'}{os.pathsep}.",  # 도움말 > 라이선스
            "--add-data", f"{ROOT / 'THIRD_PARTY_NOTICES.md'}{os.pathsep}."]
    for m in EXCLUDE:
        args += ["--exclude-module", m]
    args.append(str(ROOT / "packaging" / "launch.py"))
    subprocess.run(args, check=True, cwd=ROOT)
    # build/dist에 만든 뒤 dist/<NAME>로 옮긴다. 폴더 자체는 지우지 않고 안만 비우므로, 그 폴더를 터미널·탐색기가
    # 열고 있어도 된다. 실행 중인 exe가 있으면 파일이 잠겨 여기서 실패한다 (먼저 끈다).
    out = ROOT / "dist" / NAME
    out.mkdir(parents=True, exist_ok=True)
    for child in out.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    shutil.copytree(work / "dist" / NAME, out, dirs_exist_ok=True)
    from app.release_notes import INSTALL_NAMES, install_copy

    # 설치 폴더에서도 바로 열어 볼 수 있게 (앱 화면과 같은 내용: 개발용 안내는 뺀다). 고객용(새 기능만)과 전체 두 개
    for kind, name in INSTALL_NAMES.items():
        (out / name).write_text(install_copy(ROOT / "CHANGELOG.md", kind), encoding="utf-8")
    n = copy_licenses(out)
    print(f"[build] 라이선스: LICENSE, THIRD_PARTY_NOTICES.md, licenses/ (패키지 원문 {n}개)")
    exe = out / f"{NAME}.exe"
    print(f"[build] {exe}")
    return exe


LICENSE_NAMES = ("license", "licence", "copying", "notice", "authors")
RUNTIME_ROOTS = ("pymupdf", "numpy", "opencv-python-headless", "pillow", "fonttools", "openpyxl", "anthropic",
                 "PySide6", "psutil", "onnxruntime")  # 앱이 실행할 때 쓰는 패키지 (requirements.txt에서 pytest·pyinstaller 뺀 것)


def _norm(name: str) -> str:
    import re

    return re.sub(r"[-_.]+", "-", name).lower()


def runtime_distributions() -> set[str]:
    """RUNTIME_ROOTS와 그 의존성(설치된 것, extra 제외) 이름. 순수 Python 패키지는 _internal에 폴더로 안 보이므로 여기서 찾는다."""
    from importlib.metadata import PackageNotFoundError, distribution

    from packaging.requirements import Requirement

    seen: set[str] = set()
    todo = list(RUNTIME_ROOTS)
    while todo:
        name = _norm(todo.pop())
        if name in seen:
            continue
        try:
            d = distribution(name)
        except PackageNotFoundError:
            continue
        seen.add(name)
        for r in d.requires or []:
            req = Requirement(r)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            todo.append(req.name)
    return seen


def copy_licenses(out: Path) -> int:
    """설치 폴더에 라이선스를 둔다: LICENSE·THIRD_PARTY_NOTICES.md, licenses/*.txt(AGPL·LGPL·GPL·Apache 전문),
    licenses/packages/<패키지>/ (설치 파일에 실제로 들어간 Python 패키지의 라이선스 원문). 패키지 원문 수."""
    from importlib.metadata import distributions

    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, out / name)
    lic = out / "licenses"
    if lic.exists():
        shutil.rmtree(lic)
    shutil.copytree(ROOT / "licenses", lic)
    bundled = {p.name.split(".")[0].lower() for p in (out / "_internal").iterdir()}
    pk = lic / "packages"
    n = 0
    py_lic = Path(sys.base_prefix) / "LICENSE.txt"
    if py_lic.exists():
        (pk / "python").mkdir(parents=True, exist_ok=True)
        shutil.copy2(py_lic, pk / "python" / "LICENSE.txt")
        n += 1
    runtime = runtime_distributions()
    for d in distributions():
        files = list(d.files or [])
        tops = {str(f).replace("\\", "/").split("/")[0].split(".")[0].lower() for f in files
                if not str(f).split("/")[0].endswith((".dist-info", ".data"))}
        if not (tops & bundled) and _norm(d.metadata["Name"]) not in runtime:
            continue
        name = d.metadata["Name"]
        found = 0
        for f in files:
            if any(k in Path(str(f)).name.lower() for k in LICENSE_NAMES) and ".dist-info" in str(f):
                src = Path(d.locate_file(f))
                if src.is_file():
                    dst = pk / name / Path(str(f)).name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    found += 1
        if not found:  # dist-info에 원문이 없는 휠(onnxruntime 등): 패키지 폴더 바로 아래의 LICENSE·NOTICE 파일
            for f in files:
                parts = str(f).replace("\\", "/").split("/")
                if len(parts) == 2 and any(k in parts[1].lower() for k in LICENSE_NAMES + ("thirdpartynotices",)):
                    src = Path(d.locate_file(f))
                    if src.is_file():
                        dst = pk / name / parts[1]
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
                        found += 1
        n += found
    return n


def selftest(exe: Path) -> bool:
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "selftest.json"
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        r = subprocess.run([str(exe), "--selftest", str(out)], env=env, timeout=180)
        res = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"ok": False, "error": "결과 없음"}
    print("[selftest]", json.dumps(res, ensure_ascii=False, indent=2))
    return r.returncode == 0 and res.get("ok")


def size_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1e6


if __name__ == "__main__":
    exe = build()
    print(f"[build] 크기: {size_mb(exe.parent):.0f} MB")
    if "--no-test" not in sys.argv:
        ok = selftest(exe)
        print("[selftest]", "통과" if ok else "실패")
        sys.exit(0 if ok else 1)

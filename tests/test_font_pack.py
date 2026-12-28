"""글꼴 설치 파일 분리: 프로그램에는 기본 글꼴만, 나머지는 따로 설치한 글꼴 묶음에서 찾는다."""

import json
import sys
from pathlib import Path

from app import font_files, service
from tests.test_fonts import qapp  # noqa: F401 (화면 테스트용 QApplication)

REPO = Path(__file__).resolve().parent.parent
NEWER = 9999  # 프로그램이 아는 것보다 새 글꼴 묶음 버전


def _pack(tmp_path, monkeypatch, families=(), version=1):
    pack = tmp_path / "pack"
    pack.mkdir()
    monkeypatch.setenv(font_files.PACK_ENV, str(pack))
    (pack / "pack.json").write_text(json.dumps({"pack_version": version}), encoding="utf-8")
    if families:
        (pack / "catalog.json").write_text(json.dumps({"families": list(families)}), encoding="utf-8")
    return pack


def test_resolve_prefers_program_folder_then_font_pack(tmp_path, monkeypatch):
    pack = _pack(tmp_path, monkeypatch)
    sans = "fonts/notosanskr/NotoSansKR-Regular.ttf"
    assert font_files.resolve(sans) == font_files.ROOT / sans  # 프로그램에 들어 있는 기본 글꼴
    (pack / "zzpack").mkdir()
    (pack / "zzpack" / "Z-Regular.ttf").write_bytes(b"x")
    assert font_files.resolve("fonts/zzpack/Z-Regular.ttf") == pack / "zzpack" / "Z-Regular.ttf"
    assert font_files.resolve("fonts/zzpack/none.ttf") == font_files.ROOT / "fonts/zzpack/none.ttf"  # 어디에도 없음
    assert font_files.resolve(str(tmp_path / "abs.ttf")) == tmp_path / "abs.ttf"


def test_font_choices_and_status_include_pack_only_family(tmp_path, monkeypatch):
    src = REPO / "fonts" / "notosanskr" / "NotoSansKR-Regular.ttf"
    fam = {"name": "Zz Pack", "ko_name": "묶음", "dir": "zzpack", "source_files": ["ZzPack-Regular.ttf", "ZzPack-Bold.ttf"],
           "style": "sans"}
    pack = _pack(tmp_path, monkeypatch, [fam], version=NEWER)
    (pack / "zzpack").mkdir()
    (pack / "zzpack" / "ZzPack-Regular.ttf").write_bytes(src.read_bytes())
    files = [c["file"] for c in service.font_choices()]
    assert "fonts/zzpack/ZzPack-Regular.ttf" in files  # 프로그램 목록에 없는 새 묶음 계열도 쓴다
    st = service.font_pack_status()
    assert st["installed"] == NEWER and st["missing"] >= 1 and not st["ok"]  # Bold가 없다


def test_family_only_in_old_pack_is_not_listed_but_still_resolves(tmp_path, monkeypatch):
    """목록에서 뺀 글꼴이 옛 글꼴 묶음 때문에 되살아나지 않는다 (안내하는 설치 파일 이름의 글꼴 수도 맞다)."""
    name = font_files.pack_file_name(json.loads((REPO / "fonts" / "catalog.json").read_text(encoding="utf-8")))
    fam = {"name": "Zz Old", "ko_name": "뺀 글꼴", "dir": "zzold", "source_files": ["ZzOld.ttf"], "style": "display"}
    pack = _pack(tmp_path, monkeypatch, [fam], version=1)
    (pack / "zzold").mkdir()
    (pack / "zzold" / "ZzOld.ttf").write_bytes(b"x")
    assert all("zzold" not in c["file"] for c in service.font_choices())
    assert font_files.pack_file_name() == name
    assert font_files.resolve("fonts/zzold/ZzOld.ttf") == pack / "zzold" / "ZzOld.ttf"  # 이미 고른 프로젝트는 그대로


def test_family_dropped_from_newer_pack_is_not_missing(tmp_path, monkeypatch):
    """프로그램보다 새 글꼴 묶음에서 뺀 글꼴을 '설치되어 있지 않음'으로 경고하지 않는다."""
    root = tmp_path / "program"
    (root / "fonts" / "base").mkdir(parents=True)
    (root / "fonts" / "base" / "Base.ttf").write_bytes(b"x")
    base = {"name": "Base", "dir": "base", "source_files": ["Base.ttf"], "bundled": True}
    kept = {"name": "Kept", "dir": "kept", "source_files": ["Kept.ttf"]}
    dropped = {"name": "Dropped", "dir": "dropped", "source_files": ["Dropped.ttf"]}
    (root / "fonts" / "catalog.json").write_text(
        json.dumps({"pack_version": 2, "families": [base, kept, dropped]}), encoding="utf-8")
    monkeypatch.setattr(font_files, "ROOT", root)
    pack = _pack(tmp_path, monkeypatch, [base, kept], version=3)
    (pack / "kept").mkdir()
    (pack / "kept" / "Kept.ttf").write_bytes(b"x")
    st = font_files.pack_status()
    assert st["ok"] and st["missing"] == 0 and st["file_name"] == "CardTranslater-Fonts-3-1fonts.exe"
    (pack / "kept" / "Kept.ttf").unlink()  # 정말 빠진 글꼴은 계속 알린다
    assert font_files.pack_status()["missing"] == 1
    (pack / "catalog.json").unlink()  # 묶음의 목록이 없으면 프로그램 목록대로
    assert font_files.pack_status()["missing"] == 2


def test_program_build_stages_only_bundled_fonts(tmp_path):
    sys.path.insert(0, str(REPO / "packaging"))
    from build import font_families, stage_fonts

    bundled = font_families(bundled=True)
    assert bundled == {"notosanskr"} and "gaegu" in font_families(bundled=False)
    stage_fonts(tmp_path / "s")
    tops = {p.relative_to(tmp_path / "s").parts[0] for p in (tmp_path / "s").rglob("*") if p.is_file()}
    assert tops == {"catalog.json", "notosanskr"}


def test_font_dialog_warns_when_font_pack_missing(qapp, monkeypatch):
    from app.qt import fonts_dialog
    from tests.test_fonts import _plan

    monkeypatch.setattr(service, "font_pack_status", lambda: {"wanted": 1, "installed": None, "missing": 50, "ok": False})
    dlg = fonts_dialog.FontPlanDialog(_plan())
    assert not dlg.pack_note.isHidden() and "CardTranslater-Fonts-" in dlg.pack_note.text()
    monkeypatch.setattr(service, "font_pack_status", lambda: {"wanted": 1, "installed": 1, "missing": 0, "ok": True})
    assert fonts_dialog.FontPlanDialog(_plan()).pack_note.isHidden()


def test_pack_file_name_has_font_count():
    """글꼴 설치 파일 이름에 든 글꼴 수가 들어간다 (catalog.json 기준 = 실제로 받은 글꼴 파일 수)."""
    files = font_files.pack_files()
    assert files and not any(f.startswith("notosanskr/") for f in files)  # 프로그램에 든 기본 글꼴은 빼고
    cat = font_files.catalog()
    assert font_files.pack_file_name() == f"CardTranslater-Fonts-{cat['pack_version']}-{len(files)}fonts.exe"
    present = [f for f in files if (REPO / "fonts" / f).exists()]
    assert len(present) == len(files)  # 개발 폴더에 다 있다 (scripts/fetch_fonts.py)


def test_font_pack_hash_ignores_catalog_and_sees_font_changes(tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packaging"))
    from make_font_pack import fonts_hash  # packaging/를 sys.path에 넣고 읽음  # pyright: ignore[reportMissingImports]

    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "A-Regular.ttf").write_bytes(b"font")
    (tmp_path / "catalog.json").write_text("{}", encoding="utf-8")
    h = fonts_hash(tmp_path)
    (tmp_path / "catalog.json").write_text('{"pack_version": 2}', encoding="utf-8")  # 이름표만 바뀜: 그대로
    (tmp_path / "pack.json").write_text("{}", encoding="utf-8")
    assert fonts_hash(tmp_path) == h
    (tmp_path / "a" / "A-Regular.ttf").write_bytes(b"font2")  # 글꼴이 바뀜
    assert fonts_hash(tmp_path) != h


def test_font_names_are_listed_once_and_follow_a_new_pack(tmp_path, monkeypatch):
    """이름을 물을 때마다 글꼴 폴더를 훑지 않는다. 글꼴 묶음을 새로 설치하면(목록 파일이 바뀜) 다시 만든다."""
    from app import font_plan

    pack = _pack(tmp_path, monkeypatch, version=NEWER)
    calls, real = [], font_plan.catalog
    monkeypatch.setattr(font_plan, "catalog", lambda: calls.append(1) or real())
    for c in service.font_choices():
        assert service.font_label(c["file"]) == c["label"]
    assert len(calls) == 1
    (pack / "zzpack").mkdir()
    (pack / "zzpack" / "ZzPack-Regular.ttf").write_bytes(b"x")
    (pack / "catalog.json").write_text(json.dumps({"families": [
        {"dir": "zzpack", "name": "ZzPack", "ko_name": "묶음 글꼴"}]}), encoding="utf-8")
    assert service.font_label("fonts/zzpack/ZzPack-Regular.ttf") == "ZzPack — 묶음 글꼴" and len(calls) == 2

"""릴리스 노트 글 (app.release_notes): 개발용 안내 빼기, 읽기 실패에 견디기, 설치 폴더 사본."""

from __future__ import annotations

from pathlib import Path

from app import release_notes as rn

ROOT = Path(__file__).resolve().parent.parent


def test_user_notes_starts_at_first_version_heading():
    text = "# 릴리스 노트\n\n버전은 app/version.py ...\n\n---\n\n## 1.2.0 — 날짜\n\n- 새 기능\n\n## 1.1.0\n- 예전\n"
    out = rn.user_notes(text)
    assert out.startswith("## 1.2.0") and "app/version.py" not in out and "## 1.1.0" in out
    assert rn.user_notes("## 1.0.0\n- 처음\n").startswith("## 1.0.0")  # 맨 앞이 바로 버전 제목이어도
    assert rn.user_notes("# 제목만\n안내\n") == ""
    # 안내 속 ‘### ’ 소제목은 버전 제목이 아니다
    assert rn.user_notes("# 노트\n### 규칙\n- x\n## 2.0.0\n- y\n").startswith("## 2.0.0")


def test_load_survives_missing_or_unreadable_file(tmp_path):
    assert rn.load(tmp_path / "없음.md") == ""
    bad = tmp_path / "CHANGELOG.md"
    bad.write_bytes("## 1.0.0\n- 한글".encode("cp949"))  # UTF-8이 아님
    assert rn.load(bad) == ""
    bad.write_text("# 노트\n안내\n## 1.0.0\n- 한글\n", encoding="utf-8")
    assert rn.load(bad) == "## 1.0.0\n- 한글\n"


def test_install_copy_matches_app_text(tmp_path):
    f = tmp_path / "CHANGELOG.md"
    f.write_text("# 노트\n버전 규칙·태그 안내\n---\n## 1.0.0\n- 기능\n", encoding="utf-8")
    out = rn.install_copy(f)
    assert out.startswith(rn.TITLE) and "태그 안내" not in out and out.endswith(rn.load(f))


SAMPLE = """# 릴리스 노트

버전 규칙·태그 안내. 항목은 **새 기능 / 바뀐 점 / 고친 점 / 알아 둘 점**.

---

## 1.3.1 — 2026-12-03

설치 파일: `Setup-1.3.1.exe`

**고친 점**
- 고친 것만 있는 버전

## 1.3.0 — 2026-12-02

설치 파일: `Setup-1.3.0.exe`

### 새 기능
- **휴지통**: 지운 것을 되살린다.
  두 줄째 설명.

### 바뀐 점
- 바뀐 것

### 알아 둘 점
- 코드를 나눴다

---

## 1.0.0 — 2026-11-08

처음 릴리스.

### 작업 흐름
| 단계 | 하는 일 |

### 새 기능

**입력**
- PDF를 넣는다.

**기타**
- 소리 알림.

### 알아 둘 점
- 다시 누른다.
"""


def test_features_notes_keeps_only_new_features():
    out = rn.features_notes(SAMPLE)
    assert out.startswith("## 1.3.0 — 2026-12-02\n")
    assert "1.3.1" not in out  # 새 기능이 없는 버전은 뺀다
    for gone in ("설치 파일", "고친 것", "바뀐 것", "코드를 나눴다", "처음 릴리스", "작업 흐름", "단계", "다시 누른다",
                 "규칙·태그", "### ", "---"):
        assert gone not in out, gone
    assert "- **휴지통**: 지운 것을 되살린다.\n  두 줄째 설명." in out
    # 새 기능 안의 굵은 소제목(**입력**)은 항목 제목이 아니라 내용이다
    assert "## 1.0.0 — 2026-11-08\n\n**입력**\n- PDF를 넣는다.\n\n**기타**\n- 소리 알림.\n" in out
    assert rn.features_notes("# 노트\n## 1.0.0\n### 고친 점\n- x\n") == ""
    assert rn.notes(SAMPLE, rn.FULL) == rn.user_notes(SAMPLE)


def test_load_kinds_and_bad_kind(tmp_path):
    import pytest

    f = tmp_path / "CHANGELOG.md"
    f.write_text(SAMPLE, encoding="utf-8")
    assert rn.load(f) == rn.load(f, kind=rn.FULL) == rn.user_notes(SAMPLE)
    assert rn.load(f, kind=rn.FEATURES) == rn.features_notes(SAMPLE)
    assert rn.load(tmp_path / "없음.md", kind=rn.FEATURES) == ""
    with pytest.raises(ValueError):
        rn.load(f, kind="customer")


def test_install_copies_for_both_kinds(tmp_path):
    f = tmp_path / "CHANGELOG.md"
    f.write_text(SAMPLE, encoding="utf-8")
    feat = rn.install_copy(f, rn.FEATURES)
    assert feat.startswith(rn.FEATURES_TITLE) and feat.endswith(rn.load(f, kind=rn.FEATURES))
    assert rn.install_copy(f).startswith(rn.TITLE)
    assert rn.INSTALL_NAMES[rn.FEATURES] == "릴리스 노트.md" and set(rn.INSTALL_NAMES) == set(rn.KINDS)


def test_real_changelog_features_cover_every_new_feature_section():
    """실제 CHANGELOG: ‘새 기능’ 항목이 있는 버전 수만큼 고객용 노트에 버전이 있고, 개발용 항목은 없다."""
    import re

    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    out = rn.features_notes(text)
    versions = re.split(r"^## ", text, flags=re.M)[1:]
    with_features = [v.split("\n", 1)[0] for v in versions if re.search(r"^(### 새 기능|\*\*새 기능\*\*)", v, re.M)]
    assert [ln[3:] for ln in out.splitlines() if ln.startswith("## ")] == with_features
    assert "### " not in out and "설치 파일:" not in out


def test_license_text_has_beerware_agpl_and_source_link():
    """도움말 > 라이선스: Beerware(AmberKimP) + 제3자 고지(AGPL 소스 받는 곳)."""
    from app import service

    t = service.license_text()
    assert "BEER-WARE" in t and "AmberKimP" in t
    assert "AGPL-3.0" in t and "https://github.com/AmberKimP/CardTranslater" in t and "LGPL-3.0" in t
    for name in ("agpl-3.0.txt", "lgpl-3.0.txt", "gpl-3.0.txt", "lgpl-2.1.txt", "apache-2.0.txt"):
        assert (ROOT / "licenses" / name).stat().st_size > 5000, name


def test_build_copies_licenses_for_bundled_packages(tmp_path):
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    from build import copy_licenses

    out = tmp_path / "CardTranslater"
    (out / "_internal" / "pymupdf").mkdir(parents=True)  # 설치 파일에 들어간 패키지 흉내
    (out / "_internal" / "numpy").mkdir()
    n = copy_licenses(out)
    assert (out / "LICENSE").exists() and (out / "THIRD_PARTY_NOTICES.md").exists()
    assert (out / "licenses" / "agpl-3.0.txt").exists() and n >= 2
    pk = {p.name.lower() for p in (out / "licenses" / "packages").iterdir()}
    assert {"pymupdf", "numpy", "python", "openpyxl", "anthropic"} <= pk and "pytest" not in pk  # 실행에 쓰는 것만

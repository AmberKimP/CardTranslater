"""릴리스 노트(CHANGELOG.md)를 사용자에게 보여 줄 글로. 화면 라이브러리를 쓰지 않는다 (빌드 스크립트도 쓴다)."""

from __future__ import annotations

from pathlib import Path

FILE_NAME = "CHANGELOG.md"
TITLE = "# CardTranslater 릴리스 노트"
FEATURES_TITLE = "# CardTranslater 새 기능"

# 릴리스 노트의 종류: 고객용(버전마다 ‘새 기능’만) / 전체(바뀐 점·고친 점·개발 사항까지)
FEATURES = "features"
FULL = "full"
KINDS = (FEATURES, FULL)

# 한 버전 안의 항목 제목 (‘### 새 기능’ 또는 한 줄짜리 ‘**새 기능**’). 새 기능 안의 ‘**입력**’ 같은 굵은 소제목은 항목이 아니다
SECTIONS = ("새 기능", "바뀐 점", "고친 점", "알아 둘 점")


def user_notes(text: str) -> str:
    """CHANGELOG 글에서 맨 위 개발용 안내(버전 규칙·태그)를 빼고, 첫 버전 제목(‘## ’로 시작하는 줄)부터."""
    lines = text.splitlines()
    first = next((i for i, ln in enumerate(lines) if ln.startswith("## ")), None)
    if first is None:
        return ""
    return "\n".join(lines[first:]).strip() + "\n"


def _section_name(line: str) -> str | None:
    """항목 제목 줄이면 그 이름(‘새 기능’ 등, ‘### ’ 제목은 무엇이든), 아니면 None."""
    s = line.strip()
    if s.startswith("### "):
        return s[4:].strip()
    if s.startswith("**") and s.endswith("**") and len(s) > 4:
        name = s[2:-2].strip()
        if name.startswith(SECTIONS):
            return name
    return None


def features_notes(text: str) -> str:
    """고객용: 버전마다 ‘새 기능’ 항목만 (설치 파일 이름·바뀐 점·고친 점·알아 둘 점은 뺀다). 새 기능이 없는 버전은 뺀다."""
    out: list[str] = []
    version: str | None = None  # 지금 읽는 버전 제목
    body: list[str] = []  # 그 버전의 새 기능 줄
    keep = False  # 지금 줄이 새 기능 항목 안인지

    def flush():
        if version is not None and any(ln.strip() for ln in body):
            out.extend([version, "", *_trim(body), ""])

    for line in user_notes(text).splitlines():
        if line.startswith("## "):
            flush()
            version, body, keep = line, [], False
            continue
        if line.strip() == "---":
            keep = False
            continue
        name = _section_name(line)
        if name is not None:
            keep = name.startswith("새 기능")
            continue
        if keep:
            body.append(line)
    flush()
    return "\n".join(out).strip() + "\n" if out else ""


def _trim(lines: list[str]) -> list[str]:
    """앞뒤 빈 줄을 뺀다."""
    i, j = 0, len(lines)
    while i < j and not lines[i].strip():
        i += 1
    while j > i and not lines[j - 1].strip():
        j -= 1
    return lines[i:j]


def notes(text: str, kind: str = FULL) -> str:
    """CHANGELOG 글을 그 종류의 사용자용 글로."""
    if kind not in KINDS:
        raise ValueError(f"릴리스 노트 종류가 아님: {kind}")
    return features_notes(text) if kind == FEATURES else user_notes(text)


def load(path: Path | None = None, kind: str = FULL) -> str:
    """앱과 함께 묶은 CHANGELOG.md를 읽어 사용자용 글로 (kind: FEATURES 새 기능만 / FULL 전체). 없거나 읽지 못하면 ''."""
    if kind not in KINDS:
        raise ValueError(f"릴리스 노트 종류가 아님: {kind}")
    if path is None:
        from app.settings import resource_root

        path = resource_root() / FILE_NAME
    try:
        return notes(Path(path).read_text(encoding="utf-8"), kind)
    except (OSError, UnicodeDecodeError):
        return ""


def license_text(root: Path | None = None) -> str:
    """도움말 > 라이선스에 보일 글: 이 프로그램의 라이선스(LICENSE) + 제3자 구성 요소 고지. 없으면 ''."""
    if root is None:
        from app.settings import resource_root

        root = resource_root()
    parts = []
    try:
        parts.append("# CardTranslater 라이선스\n\n```\n" + (Path(root) / "LICENSE").read_text(encoding="utf-8").strip()
                     + "\n```\n")
    except (OSError, UnicodeDecodeError):
        return ""
    try:
        parts.append((Path(root) / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        pass
    return "\n".join(parts)


def install_copy(changelog: Path, kind: str = FULL) -> str:
    """설치 폴더에 넣을 릴리스 노트 글 (앱 화면의 같은 종류와 같은 내용)."""
    title = FEATURES_TITLE if kind == FEATURES else TITLE
    return f"{title}\n\n" + notes(Path(changelog).read_text(encoding="utf-8"), kind)


# 설치 폴더에 넣는 파일 이름: 고객용이 기본 이름
INSTALL_NAMES = {FEATURES: "릴리스 노트.md", FULL: "릴리스 노트 (전체).md"}

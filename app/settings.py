"""앱 설정 (데이터 폴더·기본 엔진). 화면 라이브러리를 쓰지 않는다.

- 설정 파일: ``%APPDATA%/CardTranslater/settings.json`` (다른 OS는 ``~/.cardtranslater/settings.json``).
  ``CARDTRANSLATER_SETTINGS`` 환경 변수로 바꿀 수 있다 (테스트).
- 데이터 폴더(``games/``·``projects/``가 들어가는 곳): 설정에 있으면 그것, 없으면
  exe로 실행할 때는 ``문서/CardTranslater``, 개발 중에는 저장소 폴더.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from app.jsonio import write_json

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINES = ("claude-code", "api")


@dataclass
class Settings:
    data_dir: str = ""
    engine: str = "claude-code"
    last_project: str = ""
    done_sound_on: bool = True  # 5초 넘게 걸린 작업이 끝나면 소리
    done_sound: str = ""  # 소리 파일 (mp3·wav). 비우면 Windows 기본 알림 소리
    # 작업이 끝나면 다음 창을 자동으로 연다 (단계마다 따로, 기본 켬)
    auto_open_source_check: bool = True  # ① 추출 끝 → ② 원문 확인
    auto_open_review: bool = True  # ④ 번역 끝 → ⑤ 번역 검수
    auto_open_regions: bool = True  # 파일 넣기 끝 → 영역 지정
    auto_open_fonts: bool = True  # ⑤ 검수 끝 → ⑥ 한글 글꼴·한글 넣기
    auto_open_results: bool = True  # ⑥ 한글 넣기 끝 → 결과 보기
    # 한글 넣기 전 해상도 키우기 (app.upscale): 지운 카드의 배경 그림이 300dpi보다 낮으면 키운다 (기본 끔)
    upscale_on: bool = False
    upscale_method: str = "lanczos"  # lanczos | waifu2x
    upscale_descreen: bool = True  # 키우기 전에 인쇄 망점 줄이기


def settings_path() -> Path:
    env = os.environ.get("CARDTRANSLATER_SETTINGS")
    if env:
        return Path(env)
    base = os.environ.get("APPDATA")
    return (Path(base) / "CardTranslater" if base else Path.home() / ".cardtranslater") / "settings.json"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """앱과 함께 묶은 파일(build_info.json·CHANGELOG.md 등)이 있는 곳: exe는 묶음 폴더, 개발 중에는 저장소."""
    return Path(getattr(sys, "_MEIPASS", REPO_ROOT))


def default_data_dir() -> Path:
    if is_frozen():
        return Path.home() / "Documents" / "CardTranslater"
    return REPO_ROOT


def load() -> Settings:
    p = settings_path()
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return Settings(**{k: v for k, v in d.items() if k in Settings.__dataclass_fields__})
        except (OSError, ValueError, TypeError):
            pass
    return Settings()


def save(s: Settings) -> Path:
    if s.engine not in ENGINES:
        raise ValueError(f"모르는 엔진: {s.engine}")
    p = settings_path()
    write_json(p, asdict(s))
    return p


def data_dir(s: Settings | None = None) -> Path:
    s = s or load()
    return Path(s.data_dir) if s.data_dir else default_data_dir()


def env_files() -> list[Path]:
    """API 키를 찾을 .env 후보: 데이터 폴더, 저장소(개발) 폴더. 키 값은 이 모듈에서 읽지 않는다."""
    out = []
    for p in (data_dir() / ".env", REPO_ROOT / ".env"):
        if p not in out:
            out.append(p)
    return out

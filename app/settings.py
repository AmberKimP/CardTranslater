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
# 그림을 보는 요청(글자 추출·아이콘 이름·다시 읽기·글꼴 추천)을 할 수 있는 엔진 = 로그인 방식
# gemini: Google Gemini API 키 (사용한 만큼 요금. 보통 읽기는 설정의 모델, 정밀 읽기는 Pro 미리 보기)
EXTRACT_ENGINES = ("claude-code", "api", "gemini")
TEXT_ONLY_ENGINES = ("local",)  # 글자 요청만 (③ 용어 후보·④ 번역): 내 PC의 OpenAI 호환 서버
# 번역을 설정의 모델 하나로 하는 엔진 (Claude 모델 고르기 없음). 번역 엔진으로 골라도 아이콘 이름 제안은 로그인 방식으로
SETTINGS_MODEL_ENGINES = ("local", "gemini")
ENGINES = (*EXTRACT_ENGINES, *TEXT_ONLY_ENGINES)


@dataclass
class Settings:
    data_dir: str = ""
    engine: str = "claude-code"  # 추출 엔진 (로그인 방식)
    translate_engine: str = ""  # 번역 엔진 (③ 용어 후보·④ 번역). 비우면 engine과 같음
    local_base_url: str = "http://localhost:11434/v1"  # 로컬 서버 주소 (Ollama 기본값)
    local_model: str = ""
    local_timeout_s: int = 300  # 한 요청을 기다리는 시간
    gemini_model: str = "gemini-3.5-flash-lite"  # Gemini 저렴 모델: 보통 읽기·번역 등 (app.llm_gemini.DEFAULT_MODEL)
    # 저렴 모델·고급 모델 (설정 창). 코드는 CHEAP_SLOT·STRONG_SLOT을 넘기고 보낼 때 이 모델로 바꾼다 (claude_model)
    gemini_strong_model: str = "gemini-3.1-pro-preview"  # 정밀 읽기·두 번째 확인·용어 후보 (llm_gemini.STRONG_MODEL)
    claude_cheap_model: str = "claude-sonnet-5-5"
    claude_strong_model: str = "claude-opus-5-5"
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
    icon_ai_names: bool = True  # 새 아이콘의 이름을 AI에게 묻는다. 끄면 구분용 번호 이름 icon_1, icon_2 … (app.icons_review.number_names)
    print_crosshair: bool = False  # A4에 모을 때 카드 모서리마다 십자선 (app.print_sheet)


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


# 코드 안에서 ‘저렴 모델·고급 모델 자리’를 가리키는 ID (예전부터 쓰던 Claude 모델 ID). 보낼 때 claude_model로 바꾼다
CHEAP_SLOT, STRONG_SLOT = "claude-sonnet-5-5", "claude-opus-5-5"
_models_cache: tuple | None = None  # (설정 파일 경로, 바뀐 시각, 모델 dict): 칸마다 부르는 곳이 있어 파일을 매번 읽지 않는다


def ai_models() -> dict[str, str]:
    """설정의 저렴·고급 모델: {"claude_cheap", "claude_strong", "gemini_cheap", "gemini_strong"} (비면 기본값)."""
    global _models_cache
    p = settings_path()
    try:
        stamp = p.stat().st_mtime_ns
    except OSError:
        stamp = None
    if _models_cache and _models_cache[:2] == (p, stamp):
        return _models_cache[2]
    s, d = load(), Settings()
    out = {"claude_cheap": str(s.claude_cheap_model or "").strip() or d.claude_cheap_model,  # 파일의 null도 기본값
           "claude_strong": str(s.claude_strong_model or "").strip() or d.claude_strong_model,
           "gemini_cheap": str(s.gemini_model or "").strip() or d.gemini_model,
           "gemini_strong": str(s.gemini_strong_model or "").strip() or d.gemini_strong_model}
    _models_cache = (p, stamp, out)
    return out


def claude_model(model: str) -> str:
    """보낼 Claude 모델: 고급 자리 -> 설정의 고급 모델, 저렴 자리 -> 설정의 저렴 모델, 그 밖(Haiku 등)은 그대로."""
    m = ai_models()
    return m["claude_strong"] if model == STRONG_SLOT else m["claude_cheap"] if model == CHEAP_SLOT else model


def gemini_model(model: str) -> str:
    """Gemini로 보낼 모델: Opus 이름(고급 자리) -> 설정의 Gemini 고급 모델, 그 밖 -> 저렴 모델, gemini로 시작하면 그대로.
    app.llm_gemini.GeminiClient.model_for와 같은 규칙이다 (예상 사용료처럼 클라이언트 없이 셀 때 쓴다)."""
    m = (model or "").strip()
    if m.startswith("gemini"):
        return m
    g = ai_models()
    return g["gemini_strong"] if "opus" in m else g["gemini_cheap"]


def model_slot(model: str) -> str:
    """모델 이름이 설정의 고급 모델이면 "strong", 저렴 모델이면 "cheap", 모르면 "" (읽은 방식 이름 붙이기)."""
    m, low = ai_models(), (model or "").strip().lower()
    # 화면용 이름(app.extract.MODEL_LABEL의 Opus·Sonnet·Haiku)은 그 모델 ID로 되돌려 견준다
    low = {"opus": STRONG_SLOT, "sonnet": CHEAP_SLOT, "haiku": "claude-haiku-5-5"}.get(low, low)
    if low and low in (m["claude_strong"].lower(), m["gemini_strong"].lower()):
        return "strong"
    if low and low in (m["claude_cheap"].lower(), m["gemini_cheap"].lower()):
        return "cheap"
    return ""


# 로그에 값까지 남기는 설정 (모델·엔진·켬/끔). 폴더·주소·파일 이름은 바뀐 것만 남긴다
_LOGGED_VALUES = ("engine", "translate_engine", "local_model", "local_timeout_s", "gemini_model", "gemini_strong_model",
                  "claude_cheap_model", "claude_strong_model", "upscale_method")


def logged_values(d: dict) -> dict:
    """로그에 남겨도 되는 설정 값."""
    from app.eventlog import model_label

    return {k: model_label(v) for k, v in d.items() if k in _LOGGED_VALUES or isinstance(v, bool)}


def _log_changes(old: dict | None, new: dict) -> None:
    """바뀐 설정을 사람용 로그와 이벤트 로그(settings.changed)에: 전후 비교에서 설정이 바뀐 때를 알 수 있게."""
    if old is None:
        return
    try:
        import logging

        from app import eventlog

        names = [k for k in new if new[k] != old.get(k) and k != "last_project"]  # 프로젝트를 열 때마다 바뀐다
        if not names:
            return
        a, b = logged_values(old), logged_values(new)
        changed = {k: [a.get(k), b[k]] if k in b else None for k in names}
        logging.getLogger("cardtranslater.settings").info("설정 바꿈: %s", ", ".join(
            f"{k} {v[0]} → {v[1]}" if v else k for k, v in changed.items()))
        eventlog.emit("settings.changed", changed=changed)
    except Exception:  # noqa: BLE001 - 기록 때문에 저장이 실패하면 안 된다
        pass


def save(s: Settings) -> Path:
    if s.engine not in EXTRACT_ENGINES:
        raise ValueError(f"모르는 엔진: {s.engine}")  # local은 그림을 볼 수 없어 로그인 방식이 될 수 없다
    if s.translate_engine and s.translate_engine not in ENGINES:
        raise ValueError(f"모르는 번역 엔진: {s.translate_engine}")
    if not (isinstance(s.local_timeout_s, (int, float)) and s.local_timeout_s > 0):
        raise ValueError(f"로컬 서버를 기다리는 시간은 0보다 커야 합니다: {s.local_timeout_s}")
    global _models_cache
    p = settings_path()
    try:
        before = asdict(load())
    except Exception:  # noqa: BLE001 - 깨진 설정 파일: 로그만 건너뛰고 새로 저장한다
        before = None
    write_json(p, asdict(s))
    _log_changes(before, asdict(s))
    _models_cache = None  # 같은 시각에 두 번 저장해도 새 모델을 읽게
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

"""설정·로그인 방식 상태·완료 소리·데이터 폴더."""

from __future__ import annotations

from pathlib import Path

from app.claude_setup import find_claude


def engine_status() -> dict:
    """쓸 수 있는 엔진: {"claude-code": bool, "api": bool, "message"}. 키 값은 돌려주지 않는다."""
    from app.extract import api_key_source

    cc = bool(find_claude())
    api = bool(api_key_source()[0])
    eng = get_settings().engine
    if eng == "api":
        msg = "API 키로 실행 (사용한 만큼 요금)" if api else "API 키가 없습니다 — 파일 > 로그인 방식에서 키를 넣으세요"
    else:
        msg = ("Claude 구독으로 실행 (Claude Code)" if cc else
               "Claude Code가 없습니다 — 파일 > 로그인 방식에서 ‘Claude Code 설치’를 누르거나 API 키 방식을 쓰세요")
    return {"claude-code": cc, "api": api, "message": msg}


def get_settings():
    """앱 설정 (app.settings.Settings)."""
    from app import settings

    return settings.load()


def save_settings(data_dir: str | Path, engine: str = "claude-code") -> Path:
    from app import settings

    s = settings.load()
    s.data_dir, s.engine = str(data_dir), engine
    return settings.save(s)


DONE_SOUND_MIN_S = 5.0  # 이만큼 넘게 걸린 작업이 끝나면 소리를 낸다


def save_done_sound(enabled: bool, path: str = "") -> Path:
    """작업 끝 소리 설정 (path가 비면 Windows 기본 알림 소리)."""
    from app import settings

    s = settings.load()
    s.done_sound_on, s.done_sound = bool(enabled), str(path or "")
    return settings.save(s)


AUTO_OPEN_KEYS = ("auto_open_source_check", "auto_open_review", "auto_open_regions", "auto_open_fonts",
                  "auto_open_results")  # 작업이 끝나면 다음 창을 자동으로 여는 단계 (설정 이름)


def auto_open_enabled(key: str) -> bool:
    """그 단계가 끝나면 다음 창을 자동으로 열지 (설정 ``auto_open_*``, 기본 켬)."""
    if key not in AUTO_OPEN_KEYS:
        raise KeyError(key)
    return bool(getattr(get_settings(), key, True))


def save_auto_open(values: dict[str, bool]) -> Path:
    """‘작업이 끝나면 다음 창 열기’ 설정을 저장한다 (values: 설정 이름 → 켬/끔; 모르는 이름은 무시)."""
    from app import settings

    s = settings.load()
    for k, v in values.items():
        if k in AUTO_OPEN_KEYS:
            setattr(s, k, bool(v))
    return settings.save(s)


# 파일 넣기에서 이보다 낮은 해상도 파일이 있으면 키우기를 켤지 묻는다
from app.upscale import ASK_BELOW_DPI as UPSCALE_ASK_BELOW_DPI  # noqa: E402
from app.upscale import TARGET_DPI as UPSCALE_TARGET_DPI  # noqa: E402


def upscale_applies(dpi: float | None) -> bool:
    """이 해상도의 카드를 ‘한글 넣기 전 해상도 키우기’가 키우나 (설정을 켰을 때)."""
    from app import upscale

    return upscale.needs_upscale(dpi)


def save_upscale(enabled: bool, method: str = "lanczos", descreen: bool = True) -> Path:
    """한글 넣기 전 해상도 키우기 설정 (app.upscale). 모르는 방법이면 ValueError."""
    from app import settings, upscale

    if method not in upscale.METHODS:
        raise ValueError(f"모르는 키우기 방법: {method}")
    s = settings.load()
    s.upscale_on, s.upscale_method, s.upscale_descreen = bool(enabled), method, bool(descreen)
    return settings.save(s)


def upscale_methods() -> dict[str, str]:
    """키우기 방법 -> 화면에 보일 이름 (설정 창의 고르기 상자)."""
    from app import upscale

    return dict(upscale.METHOD_LABELS)


def upscale_model_available() -> bool:
    """waifu2x 모델 파일이 있나 (없으면 설정 창에서 waifu2x를 고를 수 없다)."""
    from app import upscale

    return upscale.model_available()


def done_sound_file() -> Path | None:
    """작업이 끝날 때 낼 소리 파일. 꺼 두었으면 None. 고른 파일이 없으면 Windows 기본 알림 소리."""
    s = get_settings()
    if not s.done_sound_on:
        return None
    if s.done_sound and Path(s.done_sound).exists():
        return Path(s.done_sound)
    return default_done_sound()


def default_done_sound() -> Path | None:
    """Windows 기본 알림 소리 파일 (없으면 None)."""
    import os

    win = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Media"
    for name in ("Windows Notify System Generic.wav", "Windows Notify.wav", "tada.wav"):
        if (win / name).exists():
            return win / name
    return None


def data_dir() -> Path:
    """games/·projects/가 들어가는 데이터 폴더."""
    from app import settings

    return settings.data_dir()


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
__all__ = [
    "engine_status",
    "get_settings",
    "save_settings",
    "DONE_SOUND_MIN_S",
    "save_done_sound",
    "AUTO_OPEN_KEYS",
    "auto_open_enabled",
    "save_auto_open",
    "save_upscale",
    "upscale_methods",
    "upscale_model_available",
    "UPSCALE_ASK_BELOW_DPI",
    "UPSCALE_TARGET_DPI",
    "upscale_applies",
    "done_sound_file",
    "default_done_sound",
    "data_dir",
]

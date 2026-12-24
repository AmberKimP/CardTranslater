"""설정·로그인 방식 상태·완료 소리·데이터 폴더."""

from __future__ import annotations

from pathlib import Path

from app.claude_setup import find_claude


def engine_status() -> dict:
    """쓸 수 있는 엔진: {"claude-code": bool, "api": bool, "gemini": bool, "message"}. 키 값은 돌려주지 않는다."""
    from app.extract import api_key_source

    cc = bool(find_claude())
    api = bool(api_key_source()[0])
    gem = bool(gemini_key_source()[0])
    eng = get_settings().engine
    if eng == "api":
        msg = "Claude API 키로 실행 (사용한 만큼 요금)" if api else "Claude API 키가 없습니다 — 파일 > 로그인 방식에서 키를 넣으세요"
    elif eng == "gemini":
        msg = ("Gemini API 키로 실행 (사용한 만큼 요금)" if gem else
               "Gemini API 키가 없습니다 — 파일 > 로그인 방식에서 키를 넣으세요")
    else:
        msg = ("Claude 구독으로 실행 (Claude Code)" if cc else
               "Claude Code가 없습니다 — 파일 > 로그인 방식에서 ‘Claude Code 설치’를 누르거나 Claude API 키 방식을 쓰세요")
    return {"claude-code": cc, "api": api, "gemini": gem, "message": msg}


def ai_client(engine: str | None = None):
    """그림을 보는 요청(글자 추출·다시 읽기·아이콘 이름·글꼴 추천)의 client. engine이 없으면 설정의 로그인 방식.
    Gemini는 설정의 Gemini 모델로 보통 읽기, Pro 미리 보기로 정밀 읽기를 한다. 쓸 수 없으면 예외 (메시지가 이유)."""
    eng = engine or get_settings().engine
    if eng == "gemini":
        from app.llm_gemini import GeminiClient

        s = get_settings()
        return GeminiClient(gemini_key_source()[0] or "", model=s.gemini_model, strong_model=s.gemini_strong_model)
    if eng == "claude-code":
        from app.extract_cc import ClaudeCodeClient

        return ClaudeCodeClient()
    from app.extract import make_client

    return make_client()


def get_settings():
    """앱 설정 (app.settings.Settings)."""
    from app import settings

    return settings.load()


def save_settings(data_dir: str | Path, engine: str = "claude-code") -> Path:
    from app import settings

    s = settings.load()
    s.data_dir, s.engine = str(data_dir), engine
    return settings.save(s)


LOCAL_NO_MODEL = "로컬 모델 이름을 설정에서 정하세요"


def translate_engine() -> str:
    """③ 용어 후보·④ 번역에 쓸 엔진 (설정 translate_engine, 비었으면 추출 엔진과 같음)."""
    s = get_settings()
    return s.translate_engine or s.engine


def text_client(engine: str, model: str):
    """글자 요청(③·④)의 (client, 모델 이름, 기록용 이름). model: Claude 엔진일 때 쓸 모델.
    local이면 설정의 로컬 모델을 쓰고 기록용 이름은 "local:<모델>". 쓸 수 없으면 예외 (메시지가 이유)."""
    from app.extract import make_client
    from app.extract_cc import ClaudeCodeClient, NotAvailable

    if engine == "gemini":
        from app.llm_gemini import DEFAULT_MODEL, GeminiClient

        # Claude와 같은 자리로: 고급 자리(용어 후보·Opus 번역) -> Gemini 고급 모델, 저렴 자리 -> 저렴 모델
        s = get_settings()
        c = GeminiClient(gemini_key_source()[0] or "", model=s.gemini_model.strip() or DEFAULT_MODEL,
                         strong_model=s.gemini_strong_model)
        return c, model, f"gemini:{c.model_for(model)}"
    if engine != "local":
        from app.settings import claude_model

        # 보낼 때 저렴·고급 자리를 설정의 모델로 바꾼다: 기록에는 그 모델 이름을 남긴다
        return (ClaudeCodeClient() if engine == "claude-code" else make_client()), model, claude_model(model)
    from app.llm_local import LocalClient

    s = get_settings()
    name = s.local_model.strip()
    if not name:
        raise NotAvailable(LOCAL_NO_MODEL)
    return LocalClient(s.local_base_url, s.local_timeout_s), name, f"local:{name}"


def translate_engine_status() -> dict:
    """번역 엔진을 지금 쓸 수 있나 (서버에 묻지는 않는다): {"engine", "ok", "message", "label"(화면의 한 줄)}."""
    s, eng = get_settings(), translate_engine()
    if eng == "local":
        ok = bool(s.local_model.strip())
        return {"engine": eng, "ok": ok, "message": "" if ok else LOCAL_NO_MODEL,
                "label": f"로컬 서버 · {s.local_model.strip() or '모델 이름 없음'} ({s.local_base_url})"}
    if eng == "gemini":
        from app.llm_gemini import DEFAULT_MODEL

        ok = bool(gemini_key_source()[0])
        return {"engine": eng, "ok": ok, "message": "" if ok else GEMINI_NO_KEY,
                "label": f"Gemini API 키 · {s.gemini_model.strip() or DEFAULT_MODEL}"}
    st = engine_status()
    return {"engine": eng, "ok": bool(st[eng]), "message": st["message"],
            "label": "Claude 구독 (Claude Code)" if eng == "claude-code" else "Claude API 키"}


def save_translate_engine(engine: str, base_url: str, model: str, gemini_model: str | None = None) -> Path:
    """번역 엔진 설정 ("" = 추출과 같음 | "local" | "gemini"). 주소가 http(s)가 아니면 ValueError.
    gemini_model: None이면 그대로 둔다."""
    from app import settings
    from app.llm_local import check_base_url

    s = settings.load()
    s.translate_engine, s.local_model = engine, model.strip()
    if gemini_model is not None:
        s.gemini_model = gemini_model.strip() or settings.Settings.gemini_model
    try:
        s.local_base_url = check_base_url(base_url or settings.Settings.local_base_url)
    except ValueError:
        if engine == "local":
            raise  # 로컬을 쓰지 않으면 예전 주소를 그대로 두고 나머지 설정은 저장한다
    return settings.save(s)


def save_ai_models(claude_cheap: str, claude_strong: str, gemini_cheap: str, gemini_strong: str) -> Path:
    """설정 창의 저렴 모델·고급 모델 (Claude·Gemini). 빈 칸은 기본값(지금 쓰는 모델)으로."""
    from app import settings

    s, d = settings.load(), settings.Settings()
    s.claude_cheap_model = claude_cheap.strip() or d.claude_cheap_model
    s.claude_strong_model = claude_strong.strip() or d.claude_strong_model
    s.gemini_model = gemini_cheap.strip() or d.gemini_model
    s.gemini_strong_model = gemini_strong.strip() or d.gemini_strong_model
    return settings.save(s)


def model_slot(model: str) -> str:
    """모델 이름이 설정의 고급 모델이면 "strong", 저렴 모델이면 "cheap", 아니면 "" (app.settings.model_slot)."""
    from app import settings

    return settings.model_slot(model)


def claude_model_choices() -> list[str]:
    """설정 창의 Claude 모델 목록 (단가를 아는 모델. 칸에 다른 ID를 적어도 된다)."""
    from app.extract import PRICE_PER_MTOK

    return list(PRICE_PER_MTOK)


def gemini_model_choices() -> list[str]:
    """설정 창의 Gemini 모델 목록 (단가를 아는 모델). ‘연결 시험’을 누르면 그 키로 쓸 수 있는 목록으로 바뀐다."""
    from app.llm_gemini import PRICE_PER_MTOK

    # gemini-helium은 쓸 수 있는 모델인지 확인하지 못했다: 연결 시험 목록에 나올 때만 고르게 한다
    return [m for m in PRICE_PER_MTOK if m != "gemini-helium"]


def local_models(base_url: str) -> list[str]:
    """연결 시험: 로컬 서버의 모델 이름들. 연결할 수 없으면 예외 (메시지가 이유)."""
    from app.llm_local import LocalClient

    return LocalClient(base_url).models()


GEMINI_NO_KEY = "Gemini API 키가 없습니다 — 파일 > 로그인 방식이나 설정의 ‘번역 엔진’에서 키를 넣으세요"


def gemini_key_source() -> tuple[str | None, str]:
    """(Gemini API 키, 어디서 찾았나). 순서: 환경 변수 GEMINI_API_KEY -> 화면에서 저장한 키(암호화) -> .env.
    키 값은 화면·로그에 내보내지 않는다 (gemini_key_status는 가린 값만)."""
    import os

    from app.credentials import load_api_key
    from app.settings import env_files

    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"], "환경 변수"
    k = load_api_key("gemini")
    if k:
        return k, "저장한 키"
    for env in env_files():
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("GEMINI_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"'), ".env"
    return None, ""


def gemini_key_status() -> dict:
    """{"present": bool, "where": 찾은 곳, "masked": 앞뒤 몇 글자만}. 키 값 자체는 돌려주지 않는다."""
    from app.credentials import masked

    from app.llm_gemini import split_keys

    k, where = gemini_key_source()
    keys = split_keys(k)
    shown = masked(keys[0]) if keys else masked(k)
    return {"present": bool(keys), "where": where, "count": len(keys),
            "masked": shown + (f" 외 {len(keys) - 1}개" if len(keys) > 1 else "")}


def save_gemini_key(key: str) -> Path:
    """Gemini API 키를 이 PC의 이 사용자만 풀 수 있게 암호화해 저장한다. 비었으면 ValueError."""
    from app.credentials import save_api_key
    from app.llm_gemini import split_keys

    return save_api_key("\n".join(split_keys(key)), "gemini")  # 키 여러 개는 한 줄에 하나


def set_gemini_key(key: str, *, validate: bool = True) -> tuple[bool, str]:
    """Gemini API 키를 확인(모델 목록 받기: 요금 없음)한 뒤 암호화해 저장한다. (성공, 메시지).
    키 여러 개(쉼표·줄바꿈으로 나눔)는 하나씩 확인하고, 하나라도 안 되면 저장하지 않는다 (몇 번째인지 알린다)."""
    from app.llm_gemini import split_keys

    keys = split_keys(key)
    if not keys:
        return False, "키를 붙여 넣으세요"
    if validate:
        for i, k in enumerate(keys, 1):
            which = f"{i}번째 키" if len(keys) > 1 else "키"
            try:
                names = gemini_models(k)
            except Exception as e:  # noqa: BLE001
                return False, f"{which}를 확인하지 못했습니다: {getattr(e, 'reason', e)}"
            if not names:
                return False, f"{which}로 쓸 수 있는 Gemini 모델이 없습니다"
    save_gemini_key("\n".join(keys))
    if len(keys) > 1:
        return True, (f"Gemini API 키 {len(keys)}개를 확인하고 저장했습니다. 한도는 구글 클라우드 프로젝트 단위라 "
                      "같은 프로젝트의 키는 함께 막히며, 한도를 피하려고 무료 프로젝트를 여러 개 쓰면 "
                      "구글 약관 위반으로 계정이 정지될 수 있습니다")
    return True, "Gemini API 키를 확인하고 저장했습니다"


def gemini_key_list() -> dict:
    """키 관리 창: {"keys": [가린 키, …], "where": 찾은 곳, "editable": 더할 수 있나, "removable": 뺄 수 있나}.
    환경 변수의 키는 저장한 키보다 먼저 쓰여 고쳐도 소용없으므로 둘 다 False. .env의 키는 저장한 키가 없을 때만 쓰여
    더할 수는 있다 (그러면 저장한 키가 대신 쓰인다). 파일 안의 키라 여기서 빼지는 못한다."""
    from app.credentials import load_api_key, masked
    from app.llm_gemini import split_keys

    k, where = gemini_key_source()
    if where in ("환경 변수", ".env"):
        return {"keys": [masked(x) for x in split_keys(k)], "where": where, "editable": where == ".env",
                "removable": False}
    return {"keys": [masked(x) for x in split_keys(load_api_key("gemini"))], "where": "저장한 키", "editable": True,
            "removable": True}


def add_gemini_key(key: str) -> tuple[bool, str]:
    """저장한 키 목록 끝에 키 하나를 더한다 (연결해 확인한 뒤). 이미 있으면 더하지 않는다."""
    from app.credentials import load_api_key
    from app.llm_gemini import split_keys

    new = split_keys(key)
    if len(new) != 1:
        return False, "키를 하나만 붙여 넣으세요"
    keys = split_keys(load_api_key("gemini"))
    if new[0] in keys:
        return False, "이미 등록된 키입니다"
    try:
        if not gemini_models(new[0]):
            return False, "이 키로 쓸 수 있는 Gemini 모델이 없습니다"
    except Exception as e:  # noqa: BLE001
        return False, f"키를 확인하지 못했습니다: {getattr(e, 'reason', e)}"
    save_gemini_key("\n".join([*keys, new[0]]))
    return True, f"키를 더했습니다 (모두 {len(keys) + 1}개)"


def remove_gemini_key(index: int) -> None:
    """저장한 키 목록에서 index번째(0부터)를 뺀다. 마지막 키를 빼면 저장한 키를 지운다."""
    from app.credentials import load_api_key
    from app.llm_gemini import split_keys

    keys = split_keys(load_api_key("gemini"))
    if not 0 <= index < len(keys):
        raise IndexError(index)
    del keys[index]
    if keys:
        save_gemini_key("\n".join(keys))
    else:
        delete_gemini_key()


def check_gemini_keys() -> list[dict]:
    """지금 쓰는 키마다 연결 시험(모델 목록 받기: 요금 없음) -> [{"key": 가린 키, "ok": bool, "note": 글}].
    한도가 남았는지는 구글이 알려 주지 않는다: 앱을 켠 뒤 하루 한도에 닿은 적이 있는 모델만 함께 적는다."""
    from app.credentials import masked
    from app.llm_gemini import daily_out, split_keys

    out = []
    for k in split_keys(gemini_key_source()[0]):
        try:
            n = len(gemini_models(k))
            used_up = daily_out(k)
            out.append({"key": masked(k), "ok": n > 0, "note": "쓸 수 있는 모델 없음" if not n else
                        f"쓸 수 있음 · 모델 {n}개" + (f" · 오늘 한도에 닿음: {', '.join(used_up)}" if used_up else "")})
        except Exception as e:  # noqa: BLE001
            out.append({"key": masked(k), "ok": False, "note": str(getattr(e, "reason", e))[:200]})
    return out


def delete_gemini_key() -> None:
    from app.credentials import delete_api_key

    delete_api_key("gemini")


def gemini_models(key: str = "") -> list[str]:
    """연결 시험: 이 키로 쓸 수 있는 Gemini 모델 이름들 (key가 비면 저장한 키). 안 되면 예외 (메시지가 이유)."""
    from app.llm_gemini import GeminiClient

    return GeminiClient(key.strip() or gemini_key_source()[0] or "").models()


DONE_SOUND_MIN_S = 5.0 # 이만큼 넘게 걸린 작업이 끝나면 소리를 낸다


def save_done_sound(enabled: bool, path: str = "") -> Path:
    """작업 끝 소리 설정 (path가 비면 Windows 기본 알림 소리)."""
    from app import settings

    s = settings.load()
    s.done_sound_on, s.done_sound = bool(enabled), str(path or "")
    return settings.save(s)


def save_icon_ai_names(on: bool) -> Path:
    """새 아이콘의 이름을 AI에게 물을지 (끄면 번호 이름 icon_1 …)."""
    from app import settings

    s = settings.load()
    s.icon_ai_names = bool(on)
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
    "ai_client",
    "get_settings",
    "save_settings",
    "translate_engine",
    "translate_engine_status",
    "save_translate_engine",
    "save_ai_models",
    "claude_model_choices",
    "gemini_model_choices",
    "model_slot",
    "local_models",
    "gemini_key_status",
    "gemini_key_list",
    "add_gemini_key",
    "remove_gemini_key",
    "check_gemini_keys",
    "save_gemini_key",
    "set_gemini_key",
    "delete_gemini_key",
    "gemini_models",
    "DONE_SOUND_MIN_S",
    "save_done_sound",
    "AUTO_OPEN_KEYS",
    "auto_open_enabled",
    "save_auto_open",
    "save_icon_ai_names",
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

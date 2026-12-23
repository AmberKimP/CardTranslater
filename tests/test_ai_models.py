"""설정 창의 저렴 모델·고급 모델 (Claude·Gemini): 코드가 넘기는 자리 ID를 보낼 때 설정의 모델로 바꾼다."""

from __future__ import annotations

import json

import pytest

from app import service, settings
from app.extract import actual_model, load_extracted
from app.extract_cc import ClaudeCodeClient
from app.settings import CHEAP_SLOT, STRONG_SLOT, claude_model, model_slot
from tests.test_extract import FakeClient
from tests.test_service import make_project


def test_defaults_are_the_models_used_until_now():
    m = settings.ai_models()
    assert m == {"claude_cheap": "claude-sonnet-5-5", "claude_strong": "claude-opus-5-5",
                 "gemini_cheap": "gemini-3.5-flash-lite", "gemini_strong": "gemini-3.1-pro-preview"}
    assert claude_model(STRONG_SLOT) == STRONG_SLOT and claude_model(CHEAP_SLOT) == CHEAP_SLOT
    assert claude_model("claude-haiku-5-5") == "claude-haiku-5-5"  # 자리가 아닌 모델은 그대로


def test_saved_models_are_used_and_blank_keeps_default():
    service.save_ai_models(" claude-haiku-5-5 ", "claude-opus-9-0", "", "gemini-3.6-flash")
    s = settings.load()
    assert (s.claude_cheap_model, s.claude_strong_model) == ("claude-haiku-5-5", "claude-opus-9-0")
    assert (s.gemini_model, s.gemini_strong_model) == ("gemini-3.5-flash-lite", "gemini-3.6-flash")
    assert claude_model(CHEAP_SLOT) == "claude-haiku-5-5" and claude_model(STRONG_SLOT) == "claude-opus-9-0"
    assert actual_model(object(), STRONG_SLOT) == "claude-opus-9-0"
    assert model_slot("claude-opus-9-0") == "strong" and model_slot("GEMINI-3.6-FLASH") == "strong"
    assert model_slot("claude-haiku-5-5") == "cheap" and model_slot("x") == ""
    assert "claude-opus-5-5" in service.claude_model_choices()


def test_api_extract_sends_and_records_configured_model(tmp_path):
    service.save_ai_models("claude-haiku-5-5", "claude-opus-5-5", "", "")
    proj = make_project(tmp_path, pages=1)
    c = FakeClient()
    r = service.extract(proj, client=c, model="sonnet", engine="api")
    assert r.state == "done"
    [kw] = c.calls
    assert kw["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in kw  # Haiku는 서버 대체 모델을 쓰지 못한다: 끈다


def test_claude_code_gets_configured_model(tmp_path):
    service.save_ai_models("claude-haiku-5-5", "claude-fable-5-2", "", "")
    seen = []
    out = json.dumps({"type": "result", "is_error": False, "structured_output": {"ok": True},
                      "total_cost_usd": 0.01, "usage": {}})
    c = ClaudeCodeClient(exe="claude", runner=lambda args, cwd, t, **k: (seen.append(args), (0, out, ""))[1])
    reply = c.ask_json("p", {"type": "object"}, STRONG_SLOT, "s", tmp_path)
    assert seen[0][seen[0].index("--model") + 1] == "claude-fable-5-2"
    assert reply.model == "claude-fable-5-2"
    c.ask_json("p", {"type": "object"}, CHEAP_SLOT, "s", tmp_path)
    assert seen[1][seen[1].index("--model") + 1] == "haiku"  # 아는 모델은 claude -p의 별명으로


def test_gemini_client_takes_strong_model_from_settings(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    service.save_ai_models("", "", "gemini-3.5-flash-lite", "gemini-3.8-flash")
    s = settings.load()
    s.engine = "gemini"
    settings.save(s)
    c = service.ai_client()
    assert c.model_for(CHEAP_SLOT) == "gemini-3.5-flash-lite" and c.model_for(STRONG_SLOT) == "gemini-3.8-flash"
    from app.service._settings import text_client

    tc, name, label = text_client("gemini", CHEAP_SLOT)  # 자리 ID를 그대로 넘기고 client가 바꾼다
    assert name == CHEAP_SLOT and label == "gemini:gemini-3.5-flash-lite"
    _tc, name, label = text_client("gemini", STRONG_SLOT)  # 용어 후보·Opus 번역 -> 고급 모델
    assert name == STRONG_SLOT and label == "gemini:gemini-3.8-flash"


def test_reader_kind_knows_configured_models():
    from app.service._cells_icons import _reader_kind

    service.save_ai_models("claude-haiku-5-5", "claude-fable-5-2", "", "")
    assert _reader_kind("claude-fable-5-2") == "opus" and _reader_kind("claude-haiku-5-5") == "sonnet"
    assert _reader_kind("gemini-3.1-pro-preview") == "opus"  # 기본 Gemini 고급 모델
    assert _reader_kind("claude-opus-5-5") == "opus"  # 예전 기록은 이름으로


def test_screen_labels_follow_settings():
    from app.service._cells_icons import _reader_kind

    service.save_ai_models("claude-opus-5-5", "claude-fable-5-2", "", "")
    # 화면용 이름 ‘Opus’는 그 모델 ID(claude-opus-5-5)로 되돌려 본다: 여기서는 저렴 모델이라 보통 읽기
    assert _reader_kind("Opus") == "sonnet" and _reader_kind("claude-opus-5-5") == "sonnet"
    service.save_ai_models("claude-haiku-5-5", "", "", "")
    assert _reader_kind("Haiku") == "sonnet" and _reader_kind("Opus") == "opus"


def test_unknown_model_ids_do_not_break_estimates(tmp_path):
    from app.extract import _default_cost, price_of
    from app.service._costs import extract_estimate

    service.save_ai_models("claude-mystery-1", "claude-mystery-2", "", "")
    assert _default_cost("claude-mystery-2") == _default_cost("claude-opus-5-5")  # 모르면 Opus 단가
    assert price_of("claude-mystery-1") == price_of("claude-opus-5-5")
    from tests.test_api_cost import _project

    info, _fd = _project(tmp_path)
    per_card = extract_estimate(info.dir)["per_card"]  # ② 글자 추출 창을 열 때마다 부른다
    assert all(v > 0 for v in per_card.values())


def test_null_model_in_settings_file_uses_default():
    p = settings.settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"claude_strong_model": None, "gemini_strong_model": None}), encoding="utf-8")
    assert claude_model(STRONG_SLOT) == "claude-opus-5-5"
    assert settings.ai_models()["gemini_strong"] == "gemini-3.1-pro-preview"


@pytest.mark.parametrize("engine", ["api"])
def test_recheck_records_configured_strong_model(tmp_path, engine):
    service.save_ai_models("", "claude-opus-9-0", "", "")
    proj = make_project(tmp_path, pages=1)
    c = FakeClient()
    c.beta.messages.create = c.messages.create = _uncertain_first(c)
    r = service.extract(proj, client=c, engine=engine)
    assert r.state == "done"
    assert [kw["model"] for kw in c.calls] == ["claude-sonnet-5-5", "claude-opus-9-0"]
    cell = load_extracted(proj)[1]["이름"]
    assert cell["readings"][1]["model"] == "claude-opus-9-0"


def _uncertain_first(c):
    from tests.test_extract import _msg

    def create(**kw):
        c.calls.append(kw)
        return _msg(1, "HELLO", uncertain=len(c.calls) == 1)
    return create

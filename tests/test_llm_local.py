"""로컬 번역 엔진 (app.llm_local): 테스트 안에서 띄운 가짜 OpenAI 호환 서버로 확인한다 (실제 모델 호출 없음)."""

from __future__ import annotations

import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from app import service, settings
from app.extract import Paused, extract_workers
from app.extract_cc import CardError, NotAvailable
from app.llm import complete_json
from app.llm_local import LocalClient, schema_error
from app.translate import load_cache
from tests.test_translate import _project

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"], "additionalProperties": False}


class FakeServer:
    """answer(body) -> (HTTP 번호, 답 글 또는 dict). 받은 요청은 bodies에 모은다."""

    def __init__(self, answer):
        self.bodies, outer = [], self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def _send(self, code, data):
                raw = json.dumps(data).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass  # 시간 초과로 먼저 끊은 연결

            def do_GET(self):
                self._send(200, {"object": "list", "data": [{"id": "m2"}, {"id": "m1"}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.bodies.append(body)
                code, out = answer(body)
                if code != 200:
                    self._send(code, {"error": {"message": out}})
                elif isinstance(out, dict):
                    self._send(200, out)
                else:
                    self._send(200, {"choices": [{"finish_reason": "stop", "message": {"content": out}}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


@pytest.fixture
def serve():
    made = []

    def make(answer):
        made.append(FakeServer(answer))
        return made[-1]
    yield make
    for s in made:
        s.httpd.shutdown()
        s.httpd.server_close()


def _use(url, model="m1", timeout=20):
    s = settings.load()
    s.translate_engine, s.local_base_url, s.local_model, s.local_timeout_s = "local", url, model, timeout
    settings.save(s)


def _cells(body) -> list[dict]:
    return [json.loads(x) for x in body["messages"][1]["content"].splitlines() if x.startswith('{"id"')]


def _translate(fn):
    """원문마다 fn(원문)으로 답하는 번역 서버."""
    return lambda body: (200, json.dumps({"items": [{"id": c["id"], "ko": fn(c["source"])} for c in _cells(body)]},
                                         ensure_ascii=False))


def _dead_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}/v1"


# ---------------------------------------------------------------- 번역
def test_local_batch_goes_into_cache(tmp_path, serve):
    info, _ = _project(tmp_path, ["[炎]の判定"])
    srv = serve(_translate(lambda s: "[불꽃]의 판정"))
    _use(srv.url)
    r = service.translate_project(info.dir, engine="local")
    e = load_cache(info.dir)["[炎]の判定"]
    assert r.state == "done" and r.translated == 1 and r.spent_usd == r.equiv_usd == 0
    assert e["ko"] == "[불꽃]의 판정" and e["by"] == "local:m1" and e["status"] == []
    [b] = srv.bodies
    assert b["model"] == "m1" and b["response_format"]["type"] == "json_schema" and b["reasoning_effort"] == "none"


def test_local_mismatch_is_asked_once_more(tmp_path, serve):
    info, _ = _project(tmp_path, ["[炎]の判定"])
    srv = serve(lambda b: _translate(lambda s: "[불꽃]의 판정" if "Previous attempt" in b["messages"][1]["content"]
                                     else "[화염]의 판정")(b))
    _use(srv.url)
    r = service.translate_project(info.dir, engine="local")
    assert r.state == "done" and len(srv.bodies) == 2 and not r.term_mismatch
    assert load_cache(info.dir)["[炎]の判定"]["retried"]


def test_broken_json_fails_only_that_batch(tmp_path, serve, monkeypatch):
    monkeypatch.setattr("app.translate.BATCH_CELLS_LOCAL", 1)
    info, _ = _project(tmp_path, ["一の判定", "[炎]の判定"])
    broken = {"on": True}

    def answer(body):
        if broken["on"] and _cells(body)[0]["source"] == "一の判定":
            return 200, '{"items": [{"id": "0", "ko": "끊'
        return _translate(lambda s: "[불꽃]의 판정" if "炎" in s else "하나의 판정")(body)
    srv = serve(answer)
    _use(srv.url)
    r = service.translate_project(info.dir, engine="local")
    assert r.state == "blocked" and r.failed == 1 and "1칸을 번역하지 못했습니다" in r.reason and "JSON" in r.reason
    assert list(load_cache(info.dir)) == ["[炎]の判定"]  # 뒤 묶음은 계속했다
    broken["on"] = False
    n = len(srv.bodies)
    r = service.translate_project(info.dir, engine="local")  # 남은 칸만
    assert r.state == "done" and len(srv.bodies) == n + 1 and len(load_cache(info.dir)) == 2


def test_local_batches_are_ten_cells_one_at_a_time(tmp_path, serve, monkeypatch):
    from app import translate

    monkeypatch.delenv("CARDTRANSLATER_EXTRACT_WORKERS")
    assert extract_workers("local") == 1 and translate.BATCH_CELLS_LOCAL == 10
    srv = serve(_translate(lambda s: "글"))
    src = [SimpleNamespace(text=f"x{i}", region="본문", kind="text") for i in range(23)]
    r = translate.run_translate(tmp_path, src, [], LocalClient(srv.url), "m1", game="G", work_dir=tmp_path)
    assert r.translated == 23 and [len(_cells(b)) for b in srv.bodies] == [10, 10, 3]


def test_no_server_is_blocked_and_slow_server_is_paused(tmp_path, serve):
    info, _ = _project(tmp_path, ["[炎]の判定"])
    url = _dead_url()
    _use(url)
    r = service.translate_project(info.dir, engine="local")
    assert r.state == "blocked" and r.reason == f"로컬 서버에 연결할 수 없습니다: {url}"

    def slow(_b):
        time.sleep(1)
        return 200, "{}"
    _use(serve(slow).url, timeout=0.2)
    r = service.translate_project(info.dir, engine="local")
    assert r.state == "paused" and "0.2초 안에" in r.reason


def test_missing_model_name_is_blocked(tmp_path):
    info, _ = _project(tmp_path, ["[炎]の判定"])
    _use("http://localhost:1/v1", model="")
    for r in (service.translate_project(info.dir, engine="local"),
              service.finish_extraction(info.dir, engine="local", accept_issues=True)):
        assert r.state == "blocked" and r.reason == "로컬 모델 이름을 설정에서 정하세요"


# ---------------------------------------------------------------- 요청 모양·오류
def test_falls_back_to_json_object_when_schema_is_rejected(serve):
    def answer(b):
        if b["response_format"]["type"] == "json_schema":
            return 400, "response_format json_schema is not supported"
        return 200, '```json\n{"a": "ok"}\n```'
    srv = serve(answer)
    c = LocalClient(srv.url)
    assert complete_json(c, "m", "sys", "p", SCHEMA, None) == ({"a": "ok"}, 0.0, 0.0)
    assert '"required": ["a"]' in srv.bodies[1]["messages"][0]["content"]  # 스키마를 글로 설명
    c.ask_json("p", SCHEMA, "m", "sys")
    assert [b["response_format"]["type"] for b in srv.bodies] == ["json_schema", "json_object", "json_object"]


def test_reasoning_option_is_dropped_when_unknown(serve):
    srv = serve(lambda b: (400, "unknown field reasoning_effort") if "reasoning_effort" in b
                else (200, '<think>음…</think>{"a": "ok"}'))
    assert LocalClient(srv.url).ask_json("p", SCHEMA, "m", "s") == {"a": "ok"}
    assert srv.bodies[1]["response_format"]["type"] == "json_schema" and len(srv.bodies) == 2


@pytest.mark.parametrize("answer, exc, text", [
    ((400, "bad"), CardError, "거절"),
    ((404, "model 'm' not found"), NotAvailable, "not found"),
    ((503, "loading"), Paused, "503"),
    ((502, "boom"), CardError, "boom"),
    ((200, '{"b": 1}'), CardError, "정한 모양"),
    ((200, ""), CardError, "빈 답"),
    ((200, {"choices": []}), CardError, "글이 없습니다"),
    ((200, {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]}), CardError, "잘렸습니다"),
])
def test_errors_are_mapped(serve, answer, exc, text):
    with pytest.raises(exc, match=re.escape(text)):
        LocalClient(serve(lambda _b: answer).url).ask_json("p", SCHEMA, "m", "s")


def test_images_are_refused_and_schema_check(serve, tmp_path):
    with pytest.raises(CardError):
        complete_json(LocalClient("http://localhost:1/v1"), "m", "s", "p", SCHEMA, None, images=[tmp_path / "a.png"])
    s = {"type": "array", "items": {"type": "string", "enum": ["x"]}}
    assert schema_error(["x"], s) is None and schema_error(["y"], s) and schema_error([1], s) and schema_error({}, s)
    assert schema_error(True, {"type": "integer"}) and schema_error({"a": "1", "z": 2}, SCHEMA)


# ---------------------------------------------------------------- 용어 후보
def test_glossary_candidates_are_asked_in_parts(tmp_path, serve, monkeypatch):
    monkeypatch.setattr("app.glossary.LOCAL_LINES", 1)
    info, _ = _project(tmp_path, ["勇者の剣", "[炎]の判定"], status="extracting", terms=[])

    def answer(b):
        text = b["messages"][1]["content"]
        if "Card texts" not in text:
            return 200, '{"items": []}'
        w, ko = ("勇者", "용사") if "勇者の剣" in text.split("Card texts")[1] else ("判定", "판정")
        return 200, json.dumps({"terms": [{"term": w, "category": "기타", "suggested_ko": ko, "reason": ""}]})
    srv = serve(answer)
    _use(srv.url)
    r = service.finish_extraction(info.dir, engine="local", accept_issues=True)
    assert r.state == "review_ready" and r.spent_usd == r.equiv_usd == 0
    assert sum("Card texts (1 unique" in b["messages"][1]["content"] for b in srv.bodies) == 2
    got = {x["원문 용어"] for x in service.glossary_review_rows(info.dir)}
    assert {"勇者", "判定"} <= got


def test_icon_names_still_use_the_extract_engine(tmp_path, monkeypatch):
    """③에서 이름 없는 아이콘이 있으면 그 그림 요청은 로컬이 아니라 추출 엔진으로 간다."""
    info, _ = _project(tmp_path, ["[[?]]を得る"], status="extracting", terms=[])
    _use("http://localhost:1/v1")
    seen = []

    def find(_dir, *, engine, client=None, **_k):
        seen.append(engine)
        return SimpleNamespace(state="icons_review", review_xlsx=None, not_found=0, reason="")
    monkeypatch.setattr(service._extract, "find_icons", find)
    assert service.finish_extraction(info.dir, engine="local", accept_issues=True).state == "icons_review"
    assert seen == ["claude-code"]


# ---------------------------------------------------------------- 설정·화면·명령줄
def test_settings_validation():
    assert service.translate_engine() == "claude-code"  # 비우면 추출 엔진과 같음
    service.save_translate_engine("local", "http://127.0.0.1:8080/v1/", " m ")
    s = service.get_settings()
    assert (s.engine, s.translate_engine, s.local_base_url, s.local_model, s.local_timeout_s) == (
        "claude-code", "local", "http://127.0.0.1:8080/v1", "m", 300)
    assert service.translate_engine() == "local" and "m" in service.translate_engine_status()["label"]
    for bad in (dict(engine="local"), dict(translate_engine="x"), dict(local_timeout_s=0)):
        with pytest.raises(ValueError):
            settings.save(settings.Settings(**bad))
    for url in ("localhost:11434", "file:///c:/x", "ftp://a/v1"):
        with pytest.raises(ValueError):
            service.save_translate_engine("local", url, "m")


def test_extract_refuses_local_engine(tmp_path):
    info, fd = _project(tmp_path, ["[炎]の判定"])
    _use("http://localhost:1/v1")
    assert service.get_settings().engine == "claude-code"
    r = service.extract(fd, engine="local")
    assert r.state == "blocked" and "모르는 엔진" in r.reason


def test_models_list(serve):
    assert service.local_models(serve(lambda b: (200, "")).url) == ["m1", "m2"]
    with pytest.raises(NotAvailable):
        service.local_models(_dead_url())


def test_cli_accepts_local(monkeypatch, tmp_path):
    from app import cli
    from app.translate import TranslateResult

    seen = {}
    monkeypatch.setattr(service, "translate_project",
                        lambda p, **k: seen.update(k) or TranslateResult("done"))
    assert cli.main(["translate", "--project", str(tmp_path), "--engine", "local"]) == 0 and seen["engine"] == "local"


def test_settings_and_translate_windows(tmp_path, serve):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from app.qt import ui_codes
    from app.qt.dialogs import SettingsDialog
    from app.qt.translate_options import TranslateOptionsDialog

    app = QApplication.instance() or QApplication([])
    d = SettingsDialog()
    n = int(ui_codes.button_code(d.b_local).rsplit("-", 1)[1])
    assert ui_codes.button_code(d.b_local).startswith("0H-")
    assert all(int(ui_codes.button_code(b).rsplit("-", 1)[1]) < n for b in (d.b_log, d.b_sound, d.up_on, d.up_descreen))
    assert not d.local_url.isEnabled()
    d.tr_engine.setCurrentIndex(1)
    d.local_url.setText("http://127.0.0.1:9/v1")
    d._local_models(["qwen", "gemma"])
    assert d.local_url.isEnabled() and "모델 2개" in d.local_note.text() and d.local_model.currentText() == "qwen"
    d.dir.setText(str(tmp_path / "data"))
    d.accept()
    assert service.get_settings().local_model == "qwen" and service.translate_engine() == "local"
    t = TranslateOptionsDialog()
    assert "로컬 서버 · qwen" in t.engine_label.text() and t.mode.parent() is None
    service.save_translate_engine("", "", "qwen")
    assert "Claude" in TranslateOptionsDialog().engine_label.text()
    app.processEvents()


# ---------------------------------------------------------------- 리뷰에서 찾은 것
def test_missing_items_are_reported_not_called_done(tmp_path, serve):
    info, _ = _project(tmp_path, ["一の判定", "[炎]の判定"])

    def answer(body):
        items = [{"id": c["id"], "ko": "[불꽃]의 판정"} for c in _cells(body) if "炎" in c["source"]]
        return 200, json.dumps({"items": items}, ensure_ascii=False)
    _use(serve(answer).url)
    r = service.translate_project(info.dir, engine="local")
    assert (r.state, r.translated, r.failed) == ("blocked", 1, 1) and "빠진 칸" in r.reason


def test_leftover_cell_is_asked_again_after_a_failed_batch(tmp_path, serve):
    from app.translate import cache_path

    info, _ = _project(tmp_path, ["[炎]の判定"])
    ok = {"on": True, "ko": "[불꽃]の 판정"}
    srv = serve(lambda b: _translate(lambda s: ok["ko"])(b) if ok["on"] else (200, "깨짐"))
    _use(srv.url)
    service.translate_project(info.dir, engine="local")
    data = json.loads(cache_path(info.dir).read_text(encoding="utf-8"))
    text = json.dumps(data, ensure_ascii=False).replace('"retried_leftover": true', '"retried_leftover": false')
    cache_path(info.dir).write_text(text, encoding="utf-8")
    ok["on"] = False
    assert service.translate_project(info.dir, engine="local").state == "blocked"
    ok.update(on=True, ko="[불꽃]의 판정")
    assert service.translate_project(info.dir, engine="local").state == "done"
    assert load_cache(info.dir)["[炎]の判定"]["ko"] == "[불꽃]의 판정"


def test_glossary_parts_resume_after_a_stop(tmp_path, serve, monkeypatch):
    monkeypatch.setattr("app.glossary.LOCAL_LINES", 1)
    info, _ = _project(tmp_path, ["勇者の剣", "[炎]の判定"], status="extracting", terms=[])
    down = {"on": True}

    def answer(b):
        text = b["messages"][1]["content"]
        if "Card texts" not in text:
            return 200, '{"items": []}'
        if down["on"] and "判定" in text.split("Card texts")[1]:
            return 503, "busy"
        return 200, '{"terms": []}'
    srv = serve(answer)
    _use(srv.url)
    assert service.finish_extraction(info.dir, engine="local", accept_issues=True).state == "paused"
    down["on"] = False
    n = len(srv.bodies)
    assert service.finish_extraction(info.dir, engine="local", accept_issues=True).state == "review_ready"
    asked = [b["messages"][1]["content"] for b in srv.bodies[n:]]
    assert sum("Card texts" in t for t in asked) == 1  # 앞 묶음은 저장한 답을 쓴다
    assert not list(info.game_dir.rglob("local_part_*"))


def test_partial_failure_still_refreshes_the_review_excel(tmp_path, serve, monkeypatch):
    from app.service import _translate_erase

    monkeypatch.setattr("app.translate.BATCH_CELLS_LOCAL", 1)
    info, _ = _project(tmp_path, ["一の判定", "[炎]の判定"])
    (info.game_dir / "번역_검수.xlsx").write_bytes(b"x")
    made = []
    monkeypatch.setattr(_translate_erase, "export_project_excel", lambda d, force=False: made.append(force))
    _use(serve(lambda b: _translate(lambda s: "[불꽃]의 판정")(b) if "炎" in _cells(b)[0]["source"] else (200, "깨짐")).url)
    assert service.translate_project(info.dir, engine="local").state == "blocked" and made == [True]


def test_bad_address_does_not_block_saving_when_not_local():
    service.save_translate_engine("local", "http://127.0.0.1:8080/v1", "m")
    service.save_translate_engine("", "엉뚱한 주소", "m")
    s = service.get_settings()
    assert s.translate_engine == "" and s.local_base_url == "http://127.0.0.1:8080/v1"

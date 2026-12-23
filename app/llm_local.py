"""내 PC에서 도는 OpenAI 호환 서버(Ollama, llama.cpp server, LM Studio)로 보내는 글자 요청.

    client = LocalClient("http://localhost:11434/v1", timeout_s=300)
    client.models() -> ["qwen3.5:9b", ...]
    client.ask_json(prompt, schema, model, system) -> dict

- 표준 라이브러리만 쓴다 (openai 패키지를 넣지 않는다: CLAUDE.md 라이선스 규칙).
- JSON은 response_format json_schema로 요청하고, 서버가 거절하면 json_object와 지시문의 스키마 설명으로 다시 묻는다.
- 모델의 ‘생각’(reasoning)은 끈다: 작은 모델이 세 문장에 5천 토큰을 생각하느라 25배 느렸다. 모르는 서버면 빼고 다시 묻는다.
- 서버 없음·주소 틀림·모델 없음 -> NotAvailable, 시간 초과·503 -> Paused, 깨진 JSON·스키마 불일치 -> CardError.
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from app import eventlog
from app.extract import Paused
from app.extract_cc import CardError, NotAvailable

ENGINE = "local"
MODELS_TIMEOUT_S = 10  # 연결 시험(/models)은 모델을 돌리지 않으므로 짧게
_REJECTED = (400, 415, 422, 500, 501)  # 요청 모양을 받지 않을 때 서버마다 쓰는 번호
_THINK = re.compile(r"<think>.*?</think>", re.S)
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.S)
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}


class _Rejected(Exception):
    """서버가 요청의 모양(response_format·reasoning_effort 등)을 받지 않음."""


def check_base_url(url: str) -> str:
    """서버 주소를 다듬는다 (끝의 /를 뺌). http(s) 주소가 아니면 ValueError."""
    u = (url or "").strip().rstrip("/")
    p = urllib.parse.urlsplit(u)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError(f"서버 주소는 http://…/v1 모양이어야 합니다: {url!r}")
    return u


def schema_error(value, schema: dict, where: str = "답") -> str | None:
    """값이 JSON 스키마와 다르면 이유 (이 앱이 쓰는 type·properties·required·additionalProperties·items·enum만 본다)."""
    t = schema.get("type")
    if t in _TYPES and (not isinstance(value, _TYPES[t]) or (isinstance(value, bool) and t in ("integer", "number"))):
        return f"{where}: {t}이(가) 아님"
    if "enum" in schema and value not in schema["enum"]:
        return f"{where}: 정해진 값이 아님 ({len(str(value))}자)"  # 모델이 쓴 글은 넣지 않는다 (카드 글일 수 있다)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                return f"{where}: {k} 없음"
        for k, v in value.items():
            if k in props:
                e = schema_error(v, props[k], f"{where}.{k}")
                if e:
                    return e
            elif schema.get("additionalProperties") is False:
                return f"{where}: 모르는 항목 ({len(str(k))}자)"
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            e = schema_error(v, schema["items"], f"{where}[{i}]")
            if e:
                return e
    return None


class LocalClient:
    engine = ENGINE

    def __init__(self, base_url: str, timeout_s: float = 300):
        try:
            self.base_url = check_base_url(base_url)
        except ValueError as e:
            raise NotAvailable(str(e)) from None
        self.timeout_s = timeout_s
        self._schema_ok = True  # json_schema를 받는 서버인가 (한 번 거절된 모양은 다시 보내지 않는다)
        self._effort_ok = True  # reasoning_effort를 받는 서버인가
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # 내 PC 서버: 프록시를 거치지 않는다

    def models(self) -> list[str]:
        """서버에 있는 모델 이름들 (연결 시험)."""
        d = self._call("/models", None, MODELS_TIMEOUT_S)
        items = d.get("data") if isinstance(d, dict) else None
        if not isinstance(items, list):
            raise NotAvailable(f"OpenAI 호환 서버가 아닙니다: {self.base_url}")
        return sorted(str(m["id"]) for m in items if isinstance(m, dict) and m.get("id"))

    @eventlog.traced("ai", lambda self, prompt, schema, model, system: {
        "engine": ENGINE, "model": model, "in_chars": len(prompt) + len(system)})
    def ask_json(self, prompt: str, schema: dict, model: str, system: str) -> dict:
        use_schema, use_effort = self._schema_ok, self._effort_ok
        n = 0
        while True:
            try:
                text = self._chat(prompt, schema, model, system, use_schema, use_effort)
                break
            except _Rejected as e:
                about_effort = re.search(r"reason|think", str(e), re.I)
                n += 1
                eventlog.add(retries=n)  # 요청 모양을 바꿔 다시 보냄
                if use_effort and (about_effort or not use_schema):
                    use_effort = False
                elif use_schema:
                    use_schema = False
                else:
                    raise CardError(f"로컬 서버가 요청을 거절했습니다: {e}") from None
        self._schema_ok, self._effort_ok = use_schema, use_effort
        text = _THINK.sub("", text).strip()
        fenced = _FENCE.match(text)
        try:
            data = json.loads(fenced.group(1) if fenced else text)
        except json.JSONDecodeError as e:
            raise CardError(f"로컬 모델의 답이 JSON이 아닙니다: {e}") from None
        wrong = schema_error(data, schema)
        if wrong:
            raise CardError(f"로컬 모델의 답이 정한 모양이 아닙니다 ({wrong})")
        return data

    def _chat(self, prompt: str, schema: dict, model: str, system: str, use_schema: bool, use_effort: bool) -> str:
        if use_schema:
            fmt = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        else:
            fmt = {"type": "json_object"}
            system += ("\n\nAnswer with one JSON object only, matching this JSON schema exactly:\n"
                       + json.dumps(schema, ensure_ascii=False))
        body = {"model": model, "stream": False, "response_format": fmt,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        if use_effort:
            body["reasoning_effort"] = "none"
        d = self._call("/chat/completions", body, self.timeout_s)
        usage = d.get("usage") if isinstance(d, dict) else None
        if isinstance(usage, dict):
            eventlog.add(tokens_in=usage.get("prompt_tokens"), tokens_out=usage.get("completion_tokens"))
        try:
            choice = d["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise CardError("로컬 서버의 답에 글이 없습니다") from None
        eventlog.add(stop_reason=choice.get("finish_reason"), out_chars=len(text) if isinstance(text, str) else None)
        if choice.get("finish_reason") == "length":
            raise CardError("로컬 모델의 답이 중간에 잘렸습니다 (서버의 문맥 길이를 늘리세요)")
        if not isinstance(text, str) or not text.strip():
            raise CardError("로컬 모델이 빈 답을 보냈습니다")
        return text

    def _call(self, path: str, body: dict | None, timeout: float):
        req = urllib.request.Request(self.base_url + path,
                                     None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     {"Content-Type": "application/json"})
        slow = Paused(f"로컬 서버가 {timeout:g}초 안에 답하지 않았습니다: {self.base_url}. 더 작은 모델을 쓰거나 "
                      "설정 파일의 local_timeout_s를 늘리세요")
        try:
            with self._open(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            why = _error_text(e)
            if e.code == 503:
                raise Paused(f"로컬 서버가 바쁩니다 (503): {why}") from None
            if e.code in (401, 403, 404):
                raise NotAvailable(f"로컬 서버가 요청을 받지 않습니다 ({e.code}): {why}. 서버 주소와 모델 이름을 "
                                   "설정에서 확인하세요") from None
            if body is not None and e.code in _REJECTED:
                raise _Rejected(why) from None
            raise CardError(f"로컬 서버 오류 ({e.code}): {why}") from None
        except TimeoutError:
            raise slow from None
        except (OSError, http.client.HTTPException) as e:  # URLError 포함
            if isinstance(getattr(e, "reason", None), TimeoutError):
                raise slow from None
            raise NotAvailable(f"로컬 서버에 연결할 수 없습니다: {self.base_url}") from None
        try:
            return json.loads(raw)
        except ValueError:
            if body is None:
                raise NotAvailable(f"OpenAI 호환 서버가 아닙니다: {self.base_url}") from None
            raise CardError("로컬 서버의 답을 읽을 수 없습니다") from None


def _error_text(e: urllib.error.HTTPError) -> str:
    """_server_text를 이벤트 로그에는 길이만 남게 (서버가 보낸 지시문을 되풀이하기도 한다)."""
    return eventlog.outside_text(_server_text(e))


def _server_text(e: urllib.error.HTTPError) -> str:
    """오류 응답의 설명 ({"error": {"message"}} · {"error": "…"} · 글)."""
    try:
        raw = e.read().decode("utf-8", "replace")
    except OSError:
        return str(e.reason)
    try:
        err = json.loads(raw).get("error")
        return str(err.get("message") if isinstance(err, dict) else err or raw)[:300]
    except (ValueError, AttributeError):
        return raw[:300] or str(e.reason)

"""진행률 알림·취소 토큰: 엔진과 service가 함께 쓴다 (app의 다른 모듈에 의존하지 않는다).

service는 이것을 다시 내보내기만 한다(`app.service.ProgressEvent` 등은 이 모듈의 같은 객체)."""

from __future__ import annotations

import contextlib
import contextvars
import threading
from dataclasses import dataclass
from typing import Callable


@dataclass
class ProgressEvent:
    stage: str  # "erase" | "verify" | "compose" | "render" | "done"
    done: int  # 끝난 수
    total: int
    message: str = ""
    page: int | None = None


ProgressFn = Callable[[ProgressEvent], None]


class Cancelled(Exception):
    """사용자가 취소했다. 작업 폴더는 지우고, 최종 폴더(cleared/·translated/)는 그대로 둔다."""


class CancelToken:
    """다른 스레드(화면)에서 cancel()하면 작업 스레드가 다음 확인 지점에서 멈춘다."""

    def __init__(self) -> None:
        self._ev = threading.Event()

    def cancel(self) -> None:
        self._ev.set()

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()

    def check(self) -> None:
        if self._ev.is_set():
            raise Cancelled()


_active: contextvars.ContextVar["CancelToken | None"] = contextvars.ContextVar("cardtranslater_cancel", default=None)


@contextlib.contextmanager
def cancelling(token: "CancelToken | None"):
    """이 안에서 부르는 오래 걸리는 바깥 일(claude 실행)이 token을 보고 스스로 끝낸다 (active_cancel).
    인자로 넘기지 않는 까닭: 요청까지 여러 층(추출·번역·용어)을 지나고, 테스트의 가짜 runner도 그대로 쓰게."""
    old = _active.set(token)
    try:
        yield
    finally:
        _active.reset(old)


def active_cancel() -> "CancelToken | None":
    return _active.get()


CANCEL_GRACE_S = 3.0  # 취소한 뒤 바깥 일이 스스로 정리하고(프로세스 끄기 등) 끝나기를 기다리는 초


def call_or_leave(fn: Callable, token: CancelToken):
    """fn()을 다른 스레드에서 부르고 기다린다. 취소하면 CANCEL_GRACE_S까지만 더 기다린 뒤 그 일을 버리고 Cancelled:
    취소를 바로 보지 못하는 요청(답의 첫 조각을 기다리는 Claude API)에 화면이 붙잡히지 않게. 버린 일은 뒤에서 끝나고
    결과는 쓰지 않으므로, fn은 저장을 하지 않아야 한다. 끝난 순간에 취소했어도 Cancelled다."""
    box: dict = {}
    ctx = contextvars.copy_context()  # 취소 토큰·이벤트 로그의 동작·이름표를 그대로 잇는다

    def run():
        try:
            box["out"] = ctx.run(fn)
        except BaseException as e:  # noqa: BLE001 - 기다리는 쪽에서 다시 낸다
            box["err"] = e

    t = threading.Thread(target=run, name="cancellable-call", daemon=True)
    t.start()
    while t.is_alive() and not token.cancelled:
        t.join(0.1)
    if token.cancelled:
        t.join(CANCEL_GRACE_S)
        raise Cancelled()
    if "err" in box:
        raise box["err"]
    return box["out"]


def noop(_: ProgressEvent) -> None:
    """진행률을 받을 곳이 없을 때."""

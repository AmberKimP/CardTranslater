"""작업 흐름 공용: 진행률 알림·취소 토큰 (다른 하위 모듈이 불러오는 동안 바로 쓰이므로 의존하는 것이 없다).

진행률·취소는 엔진도 쓰므로 app.progress에 있고, 여기서는 다시 내보내기만 한다."""

from __future__ import annotations

from app.progress import Cancelled, CancelToken, ProgressEvent, ProgressFn, cancelling  # noqa: F401
from app.progress import noop as _noop  # noqa: F401

SCHEMA = "cardtranslater.erase-page/2"  # 2: 원본 이미지 유지 + patches


# app.service가 다시 내보내는 이름 (화면·명령줄이 쓰는 공개 창구). `_` 이름은 넣지 않는다.
__all__ = [
    "SCHEMA",
    "ProgressEvent",
    "ProgressFn",
    "Cancelled",
    "CancelToken",
]

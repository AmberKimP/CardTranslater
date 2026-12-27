"""한글 넣은 칸을 지우기 메타와 견줘 눈에 보이는 결함을 찾는다 (결과 보기가 ‘문제 쪽’으로 보인다).

좌표와 기록만 본다: 그림을 다시 그리거나 재지 않는다. 글자 모양만 지운 영역(text_layout이 있는 칸)만 본다.
"""

from __future__ import annotations

from app.erase_text import is_icon_line
from app.icons import TOKEN_RE

STATUS_OUT_OF_LABEL = "라벨 밖으로 나감"
STATUS_ICON_TWICE = "아이콘 겹침"  # 다른 자리에 남은 원본 아이콘을 라벨 글자 속에 또 그림
STATUS_STROKE_LEFT = "지운 자리에 획 남음"
STATUS_FRAME = "네모 테두리 확인"  # 낱말을 감싼 테두리가 카드에 남아 한글과 겹침
STATUS_MISPLACED = "줄 자리 어긋남"  # 카드 번호 줄을 본문 줄로 짝지어 한글이 밀림
STATUS_NOT_ERASED = "원래 글자를 못 찾음"  # 글자를 거의 못 찾아 지우지 못한 자리에 한글이 겹침
STATUS_UNREAD = "읽지 않은 글 남음"  # 원문에서 빠진 이름표, 또는 영역 아래 끝이 글 줄을 자른 칸
STATUSES = (STATUS_OUT_OF_LABEL, STATUS_ICON_TWICE, STATUS_STROKE_LEFT, STATUS_FRAME, STATUS_MISPLACED,
            STATUS_NOT_ERASED, STATUS_UNREAD)
SLACK_PT = 0.5  # 라벨 밖으로 이만큼까지는 넘친 것으로 보지 않는다


def _rows_meet(a, b) -> bool:
    """세로로 한 줄에 있나 (겹친 높이가 낮은 쪽의 절반 넘게)."""
    return min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1])


def issues(reg: dict, rec: dict) -> list[str]:
    """reg: 지우기 메타의 영역, rec: 그 칸의 한글 넣기 기록 -> 결함 이름들."""
    out = []
    layout = reg.get("text_layout") or {}
    mask = (reg.get("erase") or {}).get("text_mask") or {}
    if mask.get("leftover"):
        out.append(STATUS_STROKE_LEFT)
    if mask.get("misplaced"):
        out.append(STATUS_MISPLACED)
    if (mask.get("few_text") or mask.get("missing_lines")) and rec.get("drawn"):  # 한글을 넣지 않은 칸은 원래 글자가 남아도 겹치지 않는다
        out.append(STATUS_NOT_ERASED)
    if mask.get("unread"):
        out.append(STATUS_UNREAD)
    if not layout or not rec.get("drawn"):
        return out
    boxes = rec.get("line_boxes_pt") or []
    bands = [ln["band_pt"] for ln in layout.get("lines") or [] if ln.get("band_pt")]
    if any(_rows_meet(b, g) and (b[0] < g[0] - SLACK_PT or b[2] > g[2] + SLACK_PT)
           and min(b[2], g[2]) > max(b[0], g[0]) for g in bands for b in boxes):
        out.append(STATUS_OUT_OF_LABEL)
    left = [i["name"] for i in layout.get("icons") or []]
    for line, box in zip(rec.get("lines") or [], boxes):
        if is_icon_line(line):
            continue
        # 라벨 띠 위의 줄만 본다: 다른 글 줄의 아이콘은 찾지 못해도 글자와 함께 지워져, 다시 그리는 것이 맞을 때가 많다
        on_band = any(_rows_meet(box, g) for g in bands)
        for name in TOKEN_RE.findall(line):
            if name in left:
                left.remove(name)
            elif on_band and STATUS_ICON_TWICE not in out:
                out.append(STATUS_ICON_TWICE)
    # 테두리의 왼쪽·오른쪽 선이 한글 줄을 가로지르면 겹친 것 (줄이 테두리 안에 다 들거나 아예 밖이면 괜찮다)
    if any(_rows_meet(b, f) and any(b[0] + SLACK_PT < x < b[2] - SLACK_PT for x in (f[0], f[2]))
           for f in layout.get("frames_pt") or [] for b in boxes):
        out.append(STATUS_FRAME)
    return out

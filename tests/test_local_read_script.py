"""scripts/local_read.py: 저장된 원문과 로컬 모델의 답 비교 (서버는 부르지 않는다)."""
import importlib.util
import json
from pathlib import Path

import pytest

from app.extract import output_schema
from app.extract_cc import CardError


@pytest.fixture(scope="module")
def lr():
    p = Path(__file__).resolve().parents[1] / "scripts" / "local_read.py"
    spec = importlib.util.spec_from_file_location("local_read", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _row(lr, want, got, region="a", sec=4.0):
    ans = None if got is None else {"text": got, "uncertain": False}
    return {"file": 0, "page": 1, "region": region, "sec": sec, **lr.compare(want, ans)}


def test_compare_ignores_width_spaces_tags_and_icon_names(lr):
    r = _row(lr, "<b>Draw</b> １\n[[coin]]", "Draw 1 [[?]]")
    assert r["exact"] and r["icons"] == [1, 1] and r["tags"] == [1, 0]
    assert _row(lr, ["fire", "ice"], "fire\nice")["exact"]


def test_missing_answer_is_not_a_match_even_for_empty_text(lr):
    r = _row(lr, "", None)
    assert r["missing"] and not r["exact"] and r["similar"] == 0.0


def test_spread_is_even_and_repeatable(lr):
    assert lr.spread(list(range(1, 10)), 3) == [2, 5, 8]
    assert lr.spread([4, 7], 3) == [4, 7]


def test_summary_and_agreement(lr):
    a = [_row(lr, "one", "one"), _row(lr, "two", "tvo", "b"), _row(lr, "six", "[[?]] six", "c")]
    b = [_row(lr, "one", "one"), _row(lr, "two", "tvo", "b"), _row(lr, "six", None, "c")]
    s = lr.summary(a)
    assert s["글자가 같은 칸"] == [2, 3] and s["틀린 칸 중 ‘불확실’"] == [0, 1]
    assert s["없는 아이콘을 넣은 칸"] == 1 and s["카드당 초"] == 4.0  # 시간은 칸이 아니라 카드마다 한 번
    assert lr.agreement(a, b) == {"답이 같은 칸": [2, 3], "그중 원문과 같은 칸": [1, 2]}


class _Region:
    name = "a"


class _Client:
    timeout_s = 1

    def __init__(self, text):
        self.text = text

    def _call(self, path, body, timeout):
        self.body = body
        return {"choices": [{"message": {"content": self.text}}]}


PARAMS = {"system": "s", "output_config": {"format": {"schema": output_schema([_Region])}},
          "messages": [{"content": [{"type": "text", "text": "t"}, {"type": "image", "source": {"data": "QUJD"}}]}]}


def test_ask_sends_the_picture_and_returns_regions(lr):
    c = _Client(json.dumps({"regions": [{"name": "a", "text": "x", "uncertain": False, "note": ""}]}))
    assert lr.ask(c, "m", PARAMS)["a"]["text"] == "x"
    assert c.body["messages"][1]["content"][1]["image_url"]["url"] == "data:image/png;base64,QUJD"


@pytest.mark.parametrize("text", ["not json", '{"regions": [{"name": "zzz"}]}'])
def test_ask_rejects_a_broken_answer(lr, text):
    with pytest.raises(CardError):
        lr.ask(_Client(text), "m", PARAMS)

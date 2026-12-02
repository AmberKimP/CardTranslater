"""카드 보기(2B)의 영역 목록·이동 (app.qt.card_nav.CardNav): Qt 없이."""

from __future__ import annotations

import ast
from pathlib import Path

from app.qt.card_nav import CardNav, is_problem, nk

FD = "C:/proj/groups/카드/files/cards"


def _card(page: int, *regions: tuple[str, str]) -> dict:
    return {"key": (FD, page), "regions": [{"key": (FD, page, n), "region": n, "status": st} for n, st in regions]}


def _nav(*cards, reading=()) -> CardNav:
    nav = CardNav()
    nav.set_rows(list(cards), reading)
    return nav


def _std() -> CardNav:
    # 1쪽: 이름(확정) 본문(고칠 것) · 2쪽: 이름(확정 전) · 3쪽: 이름(볼 것) 본문(확정)
    return _nav(_card(1, ("이름", "ok"), ("본문", "fix")), _card(2, ("이름", "todo")),
                _card(3, ("이름", "check"), ("본문", "ok")))


def test_module_has_no_qt():
    """화면 없이 시험할 수 있게 Qt를 import하지 않는다."""
    src = Path(__file__).resolve().parents[1] / "app" / "qt" / "card_nav.py"
    mods = [n.module or "" for n in ast.walk(ast.parse(src.read_text(encoding="utf-8")))
            if isinstance(n, ast.ImportFrom)] + [a.name for n in ast.walk(ast.parse(src.read_text(encoding="utf-8")))
                                                 if isinstance(n, ast.Import) for a in n.names]
    assert not [m for m in mods if "PySide" in m or "Qt" in m]


def test_nk_ignores_path_spelling():
    assert nk(("C:/proj/a", 1)) == nk(("c:\\proj\\a", 1))


def test_problem_means_fix_or_check():
    assert is_problem({"status": "fix"}) and is_problem({"status": "check"})
    assert not is_problem({"status": "todo"}) and not is_problem({"status": "ok"})


def test_lookup_and_status():
    nav = _nav(_card(1, ("이름", "ok")), reading=[(FD.replace("/", "\\"), 1, "이름")])
    r = nav.region((FD, 1, "이름"))
    assert r["region"] == "이름" and nav.card((FD, 1, "이름"))["key"] == (FD, 1)
    assert nav.eff_status(r) == "reading"  # 경로 표기가 달라도 다시 읽는 중으로 본다
    assert nav.region(None) is None and nav.region((FD, 9, "x")) is None
    assert nav.index((FD, 1, "이름")) == 0 and nav.order() == [(FD, 1, "이름")]


def test_initial_key():
    nav = _std()
    assert nav.initial_key((FD, 1)) == (FD, 1, "본문")  # 그 카드의 첫 문제 영역
    assert nav.initial_key((FD, 2)) == (FD, 2, "이름")  # 문제가 없으면 첫 영역
    assert nav.initial_key((FD, 3, "본문")) == (FD, 3, "본문")  # 영역을 주면 그것
    assert nav.initial_key((FD, 9)) == (FD, 1, "이름")  # 목록에 없는 카드: 목록의 첫 영역
    assert CardNav().initial_key((FD, 1)) is None


def test_prev_next_wrap_around():
    nav = _std()
    assert nav.target((FD, 1, "이름"), "prev") == (FD, 3, "본문")
    assert nav.target((FD, 3, "본문"), "next") == (FD, 1, "이름")
    assert nav.target((FD, 1, "본문"), "prev_bad") is None  # 문제 영역 뒤로는 돌지 않는다
    assert nav.target((FD, 3, "이름"), "prev_bad") == (FD, 1, "본문")
    assert nav.target(None, "next") is None


def test_next_card_goes_to_first_problem_of_next_card():
    nav = _std()
    assert nav.target((FD, 1, "이름"), "next_card") == (FD, 2, "이름")  # 문제가 없으면 첫 영역
    assert nav.target((FD, 2, "이름"), "next_card") == (FD, 3, "이름")
    assert nav.target((FD, 3, "본문"), "next_card") is None


def test_problem_cards_skip_cards_without_problems():
    nav = _std()
    assert nav.target((FD, 1, "이름"), "next_card_bad") == (FD, 3, "이름")
    assert nav.target((FD, 3, "본문"), "prev_card_bad") == (FD, 1, "본문")
    assert nav.target((FD, 1, "이름"), "prev_card_bad") is None


def test_after_confirm_moves_to_next_problem_in_old_order():
    nav = _std()
    order = nav.order()
    # 1쪽 본문을 확정해 목록에서 빠짐(‘문제만’ 목록): 예전 순서에서 다음 문제 영역으로
    nav.set_rows([_card(2, ("이름", "todo")), _card(3, ("이름", "check"), ("본문", "ok"))])
    assert nav.after_confirm((FD, 1, "본문"), order, +1, wrap=True) == (FD, 3, "이름")


def test_after_confirm_without_problems_stays_or_goes_to_nearest():
    nav = _nav(_card(1, ("이름", "ok"), ("본문", "ok")))
    order = nav.order()
    assert nav.after_confirm((FD, 1, "이름"), order, +1, wrap=True) == (FD, 1, "이름")  # 머문다
    nav.set_rows([_card(1, ("본문", "ok"))])  # 확정한 영역이 목록에서 빠짐
    assert nav.after_confirm((FD, 1, "이름"), order, +1, wrap=True) == (FD, 1, "본문")


def test_after_confirm_backwards_without_wrap():
    nav = _std()
    assert nav.after_confirm((FD, 3, "이름"), nav.order(), -1, wrap=False) == (FD, 1, "본문")
    assert nav.after_confirm((FD, 1, "본문"), nav.order(), -1, wrap=False) == (FD, 1, "본문")

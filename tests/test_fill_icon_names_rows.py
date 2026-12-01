"""fill_icon_names: 아이콘 수가 같아도 줄 나눔이 다르면 순서대로 짝짓지 않는다 (SEV_07 1쪽 본문)."""

from app.qt.step_common import fill_icon_names


def test_same_count_but_different_line_grouping_does_not_pair_by_order():
    reading = "[[?]] [[?]][[?]]\n[[?]] The Heroes collectively discard\n2 more Trust > Identify a Famous"
    source = ("[[steampunk_man]][[fist_lightning_x2]]\n The Heroes collectively discard\n"
              "2 more Trust [[top_hat_man_checkmark]] Identi[[arrow]]fy a Famous")
    out = fill_icon_names(reading, source)
    assert "[[arrow]] The Heroes" not in out  # 예전: 줄 앞 작은 아이콘이 arrow로
    assert "[[top_hat_man_checkmark]]\n" not in out  # 예전: 셋째 그림 칸이 top_hat으로


def test_same_count_same_lines_still_pairs_by_order():
    assert fill_icon_names("2 [[?]] 얻기\n[[?]]工房 / ", "2[[crate]] 얻기\n[[workshop]]/") == "2 [[crate]] 얻기\n[[workshop]]工房 / "


def test_leading_blank_line_difference_still_pairs():
    assert fill_icon_names("\n[[?]] A [[?]]\nB", "[[x]] A [[y]]\nB") == "\n[[x]] A [[y]]\nB"


def test_rewrapped_reading_with_different_line_count_still_pairs_by_order():
    """사람이 원문 줄바꿈을 고쳐 줄 수가 다르면 줄 나눔을 따지지 않고 예전처럼 순서대로."""
    assert fill_icon_names("2 [[?]] get\nand [[?]] more", "2[[crate]] get and [[gem]] more") == "2 [[crate]] get\nand [[gem]] more"

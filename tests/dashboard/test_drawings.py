"""The small drawings: right marks, right places, readable without colour."""

import re
import xml.etree.ElementTree as ET

import pytest

import drawings


def parse(markup: str) -> ET.Element:
    return ET.fromstring(markup)  # raises if the markup is malformed


def marks(root, what: str) -> list[dict]:
    """The style of every element marked `what`, as a dict of CSS properties."""
    found = []
    for element in root.iter():
        if element.get("data-what") == what:
            pairs = (p.split(":", 1) for p in element.get("style").split(";") if p)
            found.append({key.strip(): value.strip() for key, value in pairs})
    return found


def left(mark: dict) -> float:
    return float(mark["left"].removesuffix("%"))


def words(root) -> str:
    return " ".join(t.strip() for t in root.itertext() if t.strip())


ALL = {
    "dot_strip": drawings.dot_strip([0.1, -0.2]),
    "luck_band": drawings.luck_band(5, 4, 7),
    "promise_gap": drawings.promise_gap(0.01, 0.02),
    "progress": drawings.progress(1, 10),
    "year_bars": drawings.year_bars([(2024, 0.01), (2025, -0.02)]),
}


@pytest.mark.parametrize("markup", ALL.values(), ids=ALL.keys())
def test_only_plain_html_survives_streamlit(markup):
    # st.html removes everything outside plain HTML without a word: an SVG
    # simply does not appear on the page.
    tags = {element.tag for element in parse(markup).iter()}
    assert tags <= {"div", "span"}


@pytest.mark.parametrize("markup", ALL.values(), ids=ALL.keys())
def test_no_fixed_text_colour_so_it_reads_in_dark_mode(markup):
    assert not re.search(r"[;\"]\s*color:", markup)


def test_one_dot_per_trade_coloured_by_outcome():
    root = parse(drawings.dot_strip([0.10, -0.05, -0.02, 0.0]))
    assert [m["background"] for m in marks(root, "win")] == [drawings.WIN]
    # A flat trade is not a win.
    assert [m["background"] for m in marks(root, "loss")] == [drawings.LOSS] * 3


def test_losses_lie_left_of_zero_and_wins_right():
    # Colour is never the only sign of the outcome.
    root = parse(drawings.dot_strip([0.004, -0.004, 0.3, -0.3]))
    [zero] = marks(root, "zero")
    assert all(left(m) > left(zero) for m in marks(root, "win"))
    assert all(left(m) < left(zero) for m in marks(root, "loss"))


def test_extreme_trades_stay_inside_the_drawing():
    root = parse(drawings.dot_strip([5.0, -0.99]))
    assert all(0 < left(m) < 100 for m in marks(root, "win") + marks(root, "loss"))
    # The scale says that its ends also hold everything beyond them.
    assert "-40% or less" in words(root) and "+60% or more" in words(root)


def test_many_equal_trades_do_not_make_a_tower():
    root = parse(drawings.dot_strip([-0.02] * 200))
    heights = [float(m["bottom"].removesuffix("px")) for m in marks(root, "loss")]
    assert len(heights) == 200 and max(heights) <= 115


def test_dot_strip_is_described_for_screen_readers():
    label = parse(drawings.dot_strip([0.10, -0.05, -0.02])).get("aria-label")
    assert label == "3 trades: 1 won, 2 did not. Typical -2.0%."


def test_the_zero_gives_way_to_a_triangle_next_to_it():
    assert "0" not in words(parse(drawings.dot_strip([-0.01]))).split()
    assert "0" in words(parse(drawings.dot_strip([-0.20]))).split()


def test_no_trades_draw_nothing():
    assert drawings.dot_strip([]) == ""
    assert drawings.dot_strip([None, float("nan")]) == ""


def band_and_dot(markup):
    root = parse(markup)
    [band], [dot] = marks(root, "band"), marks(root, "result")
    return left(band), left(band) + float(band["width"].removesuffix("%")), left(dot)


def test_luck_band_places_the_result_beside_the_range():
    markup = drawings.luck_band(206, 140, 185)
    _, high, dot = band_and_dot(markup)
    assert dot > high
    assert "206 stocks" in words(parse(markup))
    assert "luck: 140 to 185" in words(parse(markup))


def test_luck_band_inside():
    low, high, dot = band_and_dot(drawings.luck_band(5, 4, 7))
    assert low < dot < high


@pytest.mark.parametrize("live, promised", [(-0.02, 0.05), (0.05, 0.05), (0.9, -0.1)])
def test_promise_gap_shows_both_numbers_in_order(live, promised):
    root = parse(drawings.promise_gap(live, promised))
    [at_live], [at_promised] = marks(root, "live"), marks(root, "promised")
    assert (left(at_live) < left(at_promised)) == (live < promised)
    text = words(root)
    assert f"live {live:+.1%}" in text and f"promised {promised:+.1%}" in text


@pytest.mark.parametrize("done, width", [(5, "25.0%"), (30, "100.0%"), (0, "0.0%")])
def test_progress_never_overflows(done, width):
    [bar] = marks(parse(drawings.progress(done, 20)), "done")
    assert bar["width"] == width


def test_year_bars_point_left_for_a_loss_and_right_for_a_gain():
    root = parse(drawings.year_bars([(2023, -0.01), (2024, 0.08), (2025, 0.04)]))
    [zero] = marks(root, "zero")
    [loss], wins = marks(root, "loss"), marks(root, "win")

    def width(mark):
        return float(mark["width"].removesuffix("%"))

    assert left(loss) + width(loss) == pytest.approx(left(zero), abs=0.02)
    assert all(left(w) == pytest.approx(left(zero), abs=0.02) for w in wins)
    # Lengths are to scale: 8% is twice as long as 4%.
    assert width(wins[0]) == pytest.approx(2 * width(wins[1]), abs=0.02)


def test_year_bars_name_every_year_and_value():
    root = parse(drawings.year_bars([(2023, -0.009), (2024, 0.076)]))
    assert words(root).split() == ["2023", "-0.9%", "2024", "+7.6%"]
    assert root.get("aria-label") == "Average per trade: 2023 -0.9%, 2024 +7.6%."


def test_year_bars_survive_only_zeros_and_no_years():
    assert parse(drawings.year_bars([(2024, 0.0)])) is not None
    assert drawings.year_bars([]) == ""

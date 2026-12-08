"""Row-range contract for create_graph's parameter preflight.

``validate_create_graph_params`` is the pure check that ``create_graph`` and the
batch preflight run before touching Origin. These tests pin the row-range rules:

* ``start_row``/``end_row`` are a 1-based closed interval, so a single-row range
  is legal, and both ends must be supplied together;
* ``bool`` is rejected even though it subclasses ``int``; floats and numeric
  strings are rejected as well;
* histogram and box plots do not take a row range at all.

Plain function calls, no Origin automation and no mocks except the one guard
that proves validation never reaches ``get_origin``.
"""
import unittest
from unittest.mock import patch

from origin_pro_mcp.tools import graph
from origin_pro_mcp.tools.graph import validate_create_graph_params

GRAPH, BOOK, SHEET, X_COL, Y_COL = "Graph1", "Book1", "Sheet1", 1, 2
RANGE_PLOT_TYPES = ("scatter", "line", "line+symbol", "column")
NO_RANGE_PLOT_TYPES = ("histogram", "box")


def validate(plot_type="line", **bounds):
    return validate_create_graph_params(
        GRAPH, BOOK, SHEET, X_COL, Y_COL, plot_type=plot_type, **bounds)


class BoundedRowRangeTests(unittest.TestCase):
    """A valid interval round-trips; an omitted one leaves both keys None."""

    def test_explicit_range_is_returned(self):
        result = validate(start_row=2, end_row=4)
        self.assertEqual(result["start_row"], 2)
        self.assertEqual(result["end_row"], 4)

    def test_omitted_range_returns_none_for_both_keys(self):
        result = validate()
        self.assertIn("start_row", result)
        self.assertIn("end_row", result)
        self.assertIsNone(result["start_row"])
        self.assertIsNone(result["end_row"])

    def test_single_row_range_is_valid(self):
        for row in (1, 2, 99):
            with self.subTest(row=row):
                result = validate(start_row=row, end_row=row)
                self.assertEqual((result["start_row"], result["end_row"]),
                                 (row, row))

    def test_supported_plot_types_accept_the_range(self):
        for plot_type in RANGE_PLOT_TYPES:
            with self.subTest(plot_type=plot_type), \
                    patch.object(graph, "get_origin",
                                 side_effect=AssertionError("Origin reached")) as origin:
                result = validate(plot_type, start_row=2, end_row=4)
            self.assertEqual((result["start_row"], result["end_row"]), (2, 4))
            origin.assert_not_called()


class InvalidRowRangeTests(unittest.TestCase):
    """Half, non-integer, inverted and unsupported-type ranges are rejected."""

    def test_one_sided_range_is_rejected(self):
        cases = ({"start_row": 2}, {"end_row": 4},
                 {"start_row": None, "end_row": 4},
                 {"start_row": 2, "end_row": None})
        for bounds in cases:
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                validate(**bounds)

    def test_non_positive_or_non_integer_bounds_are_rejected(self):
        bad_pairs = ((0, 4), (-1, 4), (True, 4), (False, 4), (1.0, 4),
                     (2.5, 4), ("2", 4), (1, 0), (1, -3), (1, 4.0), (1, True))
        for start, end in bad_pairs:
            with self.subTest(start=start, end=end), \
                    self.assertRaises(ValueError):
                validate(start_row=start, end_row=end)

    def test_end_before_start_is_rejected(self):
        for start, end in ((4, 3), (2, 1), (100, 1)):
            with self.subTest(start=start, end=end), \
                    self.assertRaises(ValueError):
                validate(start_row=start, end_row=end)

    def test_histogram_and_box_reject_a_range_but_accept_its_absence(self):
        for plot_type in NO_RANGE_PLOT_TYPES:
            with self.subTest(plot_type=plot_type):
                self.assertIsNone(validate(plot_type)["start_row"])
            for bounds in ({"start_row": 2, "end_row": 4},
                           {"start_row": 1, "end_row": 1}):
                with self.subTest(plot_type=plot_type, bounds=bounds), \
                        self.assertRaises(ValueError) as ctx:
                    validate(plot_type, **bounds)
                message = str(ctx.exception).lower()
                self.assertTrue("row" in message or "行" in message, message)


if __name__ == "__main__":
    unittest.main()

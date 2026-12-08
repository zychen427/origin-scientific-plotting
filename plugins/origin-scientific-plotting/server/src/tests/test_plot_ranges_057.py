"""Native plot queries count real data and keep error bars out of the calculation."""
from unittest import TestCase
from unittest.mock import patch

from origin_pro_mcp.tools import plot_bindings, style_helpers


class NativePlotRangeTests(TestCase):
    def test_legend_counts_use_data_plot_indices_and_combine_them(self):
        plots = [{"is_error": False}, {"is_error": True}, {"is_error": False}]
        with patch.object(plot_bindings, "get_plot_info", return_value=plots), \
             patch.object(plot_bindings, "_binding_reader"), \
             patch.object(plot_bindings, "execute_labtalk", return_value=True) as execute, \
             patch.object(plot_bindings, "get_lt_str", side_effect=["1|0|2|3", "0|4|1|2"]):
            result = plot_bindings.legend_overlap_counts("Graph1", (0, 1, 9, 10, 9, 10, 0, 1))
        self.assertEqual(result, [1, 4, 3, 5])
        calls = [args.args[0] for args in execute.call_args_list]
        self.assertEqual(len(calls), 2)
        self.assertIn('"Graph1",0,', calls[0])
        self.assertIn('"Graph1",2,', calls[1])

    def test_log_extent_combines_nonempty_ranges_and_ignores_empty_series(self):
        with patch.object(plot_bindings, "_plot_queries", return_value=iter(["2|3", "empty", "1|8"])) as queries:
            self.assertEqual(plot_bindings.plotted_axis_limits("Graph1", "y", True), (1, 8))
        queries.assert_called_once_with("Graph1", "opmAxisExtent", (1, 1))

    def test_unknown_plot_counts_and_axes_are_unverified(self):
        with patch.object(plot_bindings, "_plot_queries", side_effect=lambda *_args: iter(["unavailable"])):
            self.assertIsNone(plot_bindings.plotted_axis_limits("Graph1", "x", False))
            self.assertIsNone(plot_bindings.legend_overlap_counts("Graph1", (0,) * 8))

    def test_legend_keeps_the_requested_corner_when_native_counts_are_unavailable(self):
        geometry = {"x_from": 0, "x_to": 10, "y_from": 0, "y_to": 10, "dx": 2, "dy": 2}
        with patch.object(style_helpers, "_read_legend_geometry", return_value=geometry), \
             patch.object(plot_bindings, "legend_overlap_counts", return_value=None):
            self.assertEqual(style_helpers.choose_legend_corner_overlap("Graph1", "bottom-left"),
                             ("bottom-left", 0))

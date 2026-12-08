"""Publication style should only build a legend when it is used."""
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from origin_pro_mcp.tools import style


class PublicationLegendTests(TestCase):
    def test_hidden_legend_never_rebuilds_or_scans_for_overlap(self):
        with ExitStack() as resources:
            def mock(name, **kwargs):
                return resources.enter_context(patch.object(style, name, **kwargs))

            mock("require_graph")
            mock("activate_window")
            mock("get_plot_info", return_value=[{"name": "Book1_B", "is_error": False}])
            mock("graph_layer_execute", return_value=True)
            mock("_plot_has_symbols", return_value=False)
            mock("_bold_text_object")
            avoid = mock("place_legend_avoiding_data", return_value="top-right")
            execute = mock("execute_labtalk")
            legend = mock("set_legend")
            resources.enter_context(patch("time.sleep"))

            result = style._apply_publication_style("Graph1", show_legend=False)
            self.assertIn("legend hidden", result)
            legend.assert_called_once_with("Graph1", visible=False)
            avoid.assert_not_called()
            execute.assert_not_called()

            result = style.apply_publication_style("Graph1")
            self.assertIn("borderless legend (top-right)", result)
            avoid.assert_called_once_with("Graph1", "top-right")
            self.assertTrue(any("legend -r" in call.args[0] for call in execute.call_args_list))

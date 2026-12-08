"""Check analysis input validation before authoring a results worksheet."""
from unittest import TestCase
from unittest.mock import patch

from origin_pro_mcp.tools import analysis


class PeakAndFftPreflightTests(TestCase):
    def test_fft_refuses_irregular_x_before_creating_outputs(self):
        with patch.object(analysis, "require_worksheet", return_value="[B]S"), \
             patch.object(analysis, "get_origin"), \
             patch.object(analysis, "read_worksheet_column", side_effect=[[0,1,3],[1,2,3]]), \
             patch.object(analysis, "_create_result_sheet") as create:
            with self.assertRaisesRegex(ValueError, "equally spaced"):
                analysis.transform("B", "S", 1, 2, "fft")
            create.assert_not_called()

    def test_fft_refuses_gaps_before_creating_outputs(self):
        with patch.object(analysis, "require_worksheet", return_value="[B]S"), \
             patch.object(analysis, "get_origin"), \
             patch.object(analysis, "read_worksheet_column", side_effect=[[0,1,2],[1,None,3]]), \
             patch.object(analysis, "_create_result_sheet") as create:
            with self.assertRaisesRegex(ValueError, "without gaps"):
                analysis.transform("B", "S", 1, 2, "fft")
            create.assert_not_called()

    def test_peak_search_respects_missing_y_positions_before_creating_outputs(self):
        with patch.object(analysis, "require_worksheet", return_value="[B]S"), \
             patch.object(analysis, "get_origin"), \
             patch.object(analysis, "read_worksheet_column", side_effect=[[0,1,2],[1,None,3]]), \
             patch.object(analysis, "_create_result_sheet") as create:
            with self.assertRaisesRegex(ValueError, "three finite X/Y pairs"):
                analysis.transform("B", "S", 1, 2, "find_peaks")
            create.assert_not_called()

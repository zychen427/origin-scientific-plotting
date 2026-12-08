"""Frequency results use new worksheets and checked native totals."""
import json
from unittest import TestCase
from unittest.mock import patch

from origin_pro_mcp.tools import analysis, worksheet


class FrequencySafetyTests(TestCase):
    def test_occupied_output_is_skipped_case_insensitively_and_totals_are_verified(self):
        result_columns = [[0.5, 1.5], [1, 2], [1, 2], [1, 3]]
        with patch.object(analysis, "require_worksheet", return_value="[Book]Data"), \
             patch.object(analysis, "sheet_names", return_value=["Data", "freqcount", "FreqCount2"]), \
             patch.object(analysis, "_read_column", return_value=[0.5, 1.0, 1.5]), \
             patch.object(analysis, "get_origin"), \
             patch.object(analysis, "execute_labtalk", return_value=True) as execute, \
             patch.object(analysis, "read_worksheet_column", side_effect=result_columns), \
             patch.object(worksheet, "create_worksheet", return_value='{"name":"Book","sheet":"FreqCount3"}') as create:
            got = json.loads(analysis.stats("Book", "Data", "frequency", 1, bin_min=0, bin_max=2, bin_size=1))
        create.assert_called_once_with("Book", "FreqCount3")
        execute.assert_called_once()
        script = execute.call_args.args[0]
        self.assertIn("irng:=[Book]Data!col(1)", script)
        self.assertIn("rd:=[Book]FreqCount3!", script)
        self.assertEqual(got["bins"][-1]["cumulative"], 3)

    def test_nonfinite_bin_bounds_are_rejected_before_origin(self):
        with patch.object(analysis, "require_worksheet") as worksheet_lookup:
            with self.assertRaisesRegex(ValueError, "finite"):
                analysis.stats("Book", "Data", "frequency", 1, bin_min=0, bin_max=float("inf"), bin_size=1)
        worksheet_lookup.assert_not_called()

    def test_empty_input_does_not_create_a_results_sheet(self):
        with patch.object(analysis, "require_worksheet", return_value="[Book]Data"), \
             patch.object(analysis, "_read_column", return_value=[]), \
             patch.object(worksheet, "create_worksheet") as create:
            with self.assertRaisesRegex(ValueError, "no finite observations"):
                analysis.stats("Book", "Data", "frequency", 1, bin_min=0, bin_max=2, bin_size=1)
        create.assert_not_called()

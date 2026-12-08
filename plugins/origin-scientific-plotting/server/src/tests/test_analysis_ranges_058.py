"""Regression cases for bounded fits and numeric worksheet sources."""
from unittest import TestCase
from unittest.mock import Mock, patch

from origin_pro_mcp.originpro_native import NativeOrigin
from origin_pro_mcp.tools import fitting
from origin_pro_mcp.worksheet_block import read_worksheet_column


class AnalysisRangeTests(TestCase):
    def test_read_one_native_column_ignores_allocated_empty_rows(self):
        origin = Mock(spec=NativeOrigin)
        sheet = Mock(Rows=32, Cols=4)
        origin.FindWorksheet = Mock(return_value=sheet)
        column = sheet.Columns.Item.return_value
        column.GetData.return_value = [4.0, float("nan"), 7.0]
        self.assertEqual(read_worksheet_column(origin, "[B]S", 3), [4.0, None, 7.0])
        column.GetData.assert_called_once_with(9999, 0, -1)

    def test_read_one_com_column_preserves_row_order(self):
        origin = Mock()
        sheet = Mock(Rows=32, Cols=4)
        origin.FindWorksheet.return_value = sheet
        column = sheet.Columns.Item.return_value
        column.GetData.return_value = (1, 2, 3)
        self.assertEqual(read_worksheet_column(origin, "[B]S", 3), [1, 2, 3])
        column.GetData.assert_called_once_with(9999, 0, -1)

    @patch.object(fitting, "get_origin")
    @patch.object(fitting, "read_worksheet_column", return_value=[98, 100, 101, None, 103, 104])
    def test_fit_window_preserves_row_positions_of_missing_cells(self, read, get_origin):
        self.assertEqual(fitting._rows_in_x_range("B", "S", 3, 101, 103), (3, 5))
        read.assert_called_once_with(get_origin.return_value, "[B]S", 3)

    @patch.object(fitting, "get_origin")
    @patch.object(fitting, "read_worksheet_column", return_value=[100, 900, 101, 102])
    def test_fit_window_rejects_disjoint_data_runs(self, *_args):
        with self.assertRaisesRegex(ValueError, "disjoint"):
            fitting._rows_in_x_range("B", "S", 3, 100, 102)

    @patch.object(fitting, "execute_labtalk", return_value=True)
    def test_invalid_native_statistic_is_not_treated_as_a_value(self, _execute):
        for value in (float("nan"), float("inf"), "-nan", None):
            with self.subTest(value=value), patch.object(fitting, "get_lt_var", return_value=value):
                self.assertIsNone(fitting._read_tree_value("cod"))

"""Worksheet blocks retain source row and column order on both automation backends."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from origin_pro_mcp.originpro_native import NativeOrigin
from origin_pro_mcp.tools import worksheet


class WorksheetBlockTests(TestCase):
    def mock_origin(self, native, rows):
        origin = Mock(spec=NativeOrigin) if native else Mock()
        origin.FindWorksheet = Mock(return_value=Mock(Rows=4, Cols=4))
        origin.GetWorksheet = Mock(side_effect=rows)
        return origin

    def test_mixed_worksheet_write_verifies_all_numeric_and_missing_cells(self):
        origin = self.mock_origin(True, [])
        origin.PutWorksheet = Mock(return_value=True)
        origin.GetWorksheet.side_effect = None
        origin.GetWorksheet.return_value = [[1.0, float("nan"), 3.0, float("nan")]]
        with patch.object(worksheet, "get_origin", return_value=origin), \
             patch.object(worksheet, "require_worksheet", return_value="[B]S"):
            self.assertIn("readback verified",
                          worksheet.set_worksheet_data("B", "S", "[[1,null,3,null]]"))
            origin.GetWorksheet.return_value = [[1.0, float("nan"), 999.0, float("nan")]]
            with self.assertRaisesRegex(RuntimeError, "column 1, row 3"):
                worksheet.set_worksheet_data("B", "S", "[[1,null,3,null]]")

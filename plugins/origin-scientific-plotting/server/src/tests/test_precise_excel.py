"""Check the precise Excel tool's typed column path and its verification."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from unittest import TestCase
from unittest.mock import patch

from origin_pro_mcp.tools import precise_excel as excel


class PreciseExcelTransferTests(TestCase):
    def invoke(self, observed):
        values = [[0, 1.25], [2, None]]
        with patch.object(excel, "_read_excel", return_value=values), \
             patch.object(excel, "workbook_names", return_value=[]), \
             patch.object(excel, "create_worksheet", return_value='{"name":"TestBook","sheet":"ActualSheet"}'), \
             patch.object(excel, "_write_worksheet_columns") as write, \
             patch.object(excel, "get_origin"), \
             patch.object(excel, "read_worksheet_block", return_value=observed) as read:
            result = json.loads(excel.import_excel_range("G:/synthetic.xlsx", "Data", "A1:B2", "TestBook"))
            self.assertIs(write.call_args.args[2], values)
            self.assertEqual(write.call_args.args[1], "ActualSheet")
            self.assertEqual(read.call_args.args[1], "[TestBook]ActualSheet")
            return result

    def test_numeric_and_blank_cells_are_transferred_as_columns(self):
        result = self.invoke([[0.0, 1.25], [2.0, None]])
        self.assertTrue(result["verified"])

    def test_value_returning_as_a_blank_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "row 2, column 1"):
            self.invoke([[0, None], [2, None]])


class PreciseExcelDimensionsTests(TestCase):
    def test_omitted_dimensions_are_derived_from_data(self):
        from openpyxl import Workbook

        with TemporaryDirectory() as directory:
            file = Path(directory) / "Stream.xlsx"
            book = Workbook(write_only=True)
            sheet = book.create_sheet("Data")
            sheet.append([1, 2, 3])
            sheet.append([4, None, 6])
            book.save(file)
            self.assertEqual(excel._read_excel(str(file), "Data", "A1:C2"), [[1,4],[2,None],[3,6]])
            with self.assertRaisesRegex(ValueError, "used range"):
                excel._read_excel(str(file), "Data", "A1:C3")

    def test_underreported_a1_dimension_does_not_hide_the_other_rows(self):
        from openpyxl import Workbook

        with TemporaryDirectory() as directory:
            original = Path(directory) / "Original.xlsx"
            file = Path(directory) / "Underreported.xlsx"
            book = Workbook()
            book.active.append([1, 2])
            book.active.append([3, 4])
            book.save(original)
            with ZipFile(original, "r") as source, ZipFile(file, "w") as revised:
                for name in source.namelist():
                    value = source.read(name)
                    if name == "xl/worksheets/sheet1.xml":
                        value = value.replace(b'dimension ref="A1:B2"', b'dimension ref="A1:A1"')
                    revised.writestr(name, value)
            self.assertEqual(excel._read_excel(str(file), "Sheet", "A1:B2"), [[1,3],[2,4]])

    def test_empty_unsized_sheet_rejects_out_of_range_selection(self):
        from openpyxl import Workbook

        with TemporaryDirectory() as directory:
            file = Path(directory) / "Empty.xlsx"
            book = Workbook(write_only=True)
            book.create_sheet("Empty")
            book.save(file)
            with self.assertRaisesRegex(ValueError, "used range"):
                excel._read_excel(str(file), "Empty", "A1:B2")

    def test_existing_workbook_is_matched_case_insensitively(self):
        with patch.object(excel, "_read_excel", return_value=[[1, 2]]), \
             patch.object(excel, "workbook_names", return_value=["Book1"]), \
             patch.object(excel, "create_worksheet") as create:
            with self.assertRaisesRegex(ValueError, "already exists"):
                excel.import_excel_range("G:/synthetic.xlsx", "Data", "A1:A2", "book1")
            create.assert_not_called()

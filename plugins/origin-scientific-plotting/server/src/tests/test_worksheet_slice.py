"""Regression tests for worksheet_slice backend orientation (no Origin needed)."""
import json
import unittest
from unittest.mock import Mock, patch

from origin_pro_mcp.missing import ORIGIN_MISSING
from origin_pro_mcp.originpro_native import NativeOrigin
from origin_pro_mcp.tools import research_workflows

# Row-major synthetic sheet.  Column 2 row 2 is Origin's missing sentinel so
# the expected output also exercises null conversion.
ROWS = (
    (10, 21, 31, 41),
    (11, ORIGIN_MISSING, 32, 42),
    (12, 23, 33, 43),
    (13, 24, 34, 44),
)
TARGET = '[Book]Sheet'


class _Worksheet:
    Rows = len(ROWS)
    Cols = len(ROWS[0])


class _ClassicCom:
    """Classic COM backend: GetWorksheet returns rows as the outer sequence."""

    def __init__(self):
        self.bounds = []

    def FindWorksheet(self, target):
        return _Worksheet()

    def GetWorksheet(self, target, row1, col1, row2, col2):
        self.bounds.append((target, row1, col1, row2, col2))
        return [list(ROWS[row][col1:col2 + 1]) for row in range(row1, row2 + 1)]


def _native_origin():
    """NativeOrigin-marked backend: GetWorksheet returns columns outer.

    Built without __init__ so the test never imports originpro or touches
    Origin; isinstance(origin, NativeOrigin) remains the real backend marker.
    """
    origin = NativeOrigin.__new__(NativeOrigin)
    origin.bounds = []
    origin.FindWorksheet = lambda target: _Worksheet()

    def get_worksheet(target, row1, col1, row2, col2):
        origin.bounds.append((target, row1, col1, row2, col2))
        return [[ROWS[row][col] for row in range(row1, row2 + 1)]
                for col in range(col1, col2 + 1)]

    origin.GetWorksheet = get_worksheet
    return origin


class WorksheetSliceTests(unittest.TestCase):
    def _slice(self, origin, columns, start_row, end_row):
        with patch.object(research_workflows, 'get_origin', return_value=origin):
            return json.loads(research_workflows.worksheet_slice(
                'Book', 'Sheet', columns, start_row, end_row))

    def test_both_backends_keep_requested_column_order_and_null(self):
        for label, factory in (('classic_com', _ClassicCom),
                               ('origin_ext', _native_origin)):
            with self.subTest(backend=label):
                origin = factory()
                result = self._slice(origin, [4, 2], 2, 4)
                self.assertEqual(result['columns'], [4, 2])
                self.assertEqual(result['data'], [[42, 43, 44], [None, 23, 24]])
                self.assertEqual(result['transfer'], 'origin_bounded')
                self.assertEqual(result['start_row'], 2)
                self.assertEqual(result['end_row'], 4)
                # Non-contiguous columns stay separate bounded calls, sorted,
                # with 0-based inclusive bounds handed to Origin.
                self.assertEqual(origin.bounds,
                                 [(TARGET, 1, 1, 3, 1), (TARGET, 1, 3, 3, 3)])
                self.assertEqual(len(origin.bounds), 2)

    def test_both_backends_square_selection_is_not_transposed(self):
        for label, factory in (('classic_com', _ClassicCom),
                               ('origin_ext', _native_origin)):
            with self.subTest(backend=label):
                origin = factory()
                # 2x2 selection: the raw nested block looks identical in both
                # orientations, so only the backend marker can disambiguate.
                result = self._slice(origin, [3, 2], 2, 3)
                self.assertEqual(result['data'], [[32, 33], [None, 23]])
                # Contiguous columns are merged into one call.
                self.assertEqual(origin.bounds, [(TARGET, 1, 1, 2, 2)])
                self.assertEqual(len(origin.bounds), 1)

    def test_both_backends_cell_and_non_square_selection(self):
        for label, factory in (('classic_com', _ClassicCom),
                               ('origin_ext', _native_origin)):
            with self.subTest(backend=label):
                origin = factory()
                single = self._slice(origin, [3], 3, 3)
                self.assertEqual(single['data'], [[33]])
                self.assertEqual(origin.bounds, [(TARGET, 2, 2, 2, 2)])

                origin = factory()
                rectangular = self._slice(origin, [1, 3], 1, 2)
                self.assertEqual(rectangular['data'], [[10, 11], [31, 32]])
                self.assertEqual(origin.bounds,
                                 [(TARGET, 0, 0, 1, 0), (TARGET, 0, 2, 1, 2)])

    def test_both_backends_convert_origin_missing_to_null(self):
        for label, factory in (('classic_com', _ClassicCom),
                               ('origin_ext', _native_origin)):
            with self.subTest(backend=label):
                result = self._slice(factory(), [2], 2, 2)
                self.assertEqual(result['data'], [[None]])

    def test_invalid_ranges_are_rejected_before_reading(self):
        cases = (
            ([], 1, 1),
            ([1, 1], 1, 1),
            ([0], 1, 1),
            ([5], 1, 1),
            ([1], 0, 1),
            ([1], 2, 1),
            ([1], 1, 5),
            ([1], 1, 10001),
            ([True], 1, 1),
            ([1.0], 1, 1),
        )
        for label, factory in (('classic_com', _ClassicCom),
                               ('origin_ext', _native_origin)):
            for columns, start_row, end_row in cases:
                with self.subTest(backend=label, columns=columns,
                                  start_row=start_row, end_row=end_row):
                    origin = factory()
                    with self.assertRaises(ValueError):
                        self._slice(origin, columns, start_row, end_row)
                    self.assertEqual(origin.bounds, [])

    def test_both_backends_report_unexpected_block_shape(self):
        for label, factory in (('classic_com', _ClassicCom),
                               ('origin_ext', _native_origin)):
            with self.subTest(backend=label):
                origin = factory()
                origin.GetWorksheet = lambda *args: [[1, 2, 3]]
                broken = _Worksheet()
                broken.Columns = Mock()
                broken.Columns.Item.return_value.GetData.return_value = -1
                origin.FindWorksheet = lambda _target: broken
                with self.assertRaisesRegex(RuntimeError, 'could not read'):
                    self._slice(origin, [2, 3], 2, 4)


if __name__ == '__main__':
    unittest.main()

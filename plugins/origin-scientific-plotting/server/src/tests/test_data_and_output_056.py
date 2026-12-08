"""Regression cases for native data and publishing output files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from origin_pro_mcp.missing import ORIGIN_MISSING
from origin_pro_mcp.output_file import new_output_file
from origin_pro_mcp.tools import matrix, project


class NewOutputTests(TestCase):
    def test_a_destination_created_after_preflight_is_preserved(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "shared.csv"
            with self.assertRaisesRegex(ValueError, "already exists"):
                with new_output_file(target) as candidate:
                    Path(candidate).write_bytes(b"ours")
                    target.write_bytes(b"other writer")
            self.assertEqual(target.read_bytes(), b"other writer")
            self.assertEqual(list(Path(directory).iterdir()), [target])

    def test_failed_writer_leaves_no_partial_file(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "broken.csv"
            with self.assertRaisesRegex(RuntimeError, "writer failed"):
                with new_output_file(target) as candidate:
                    Path(candidate).write_bytes(b"partial")
                    raise RuntimeError("writer failed")
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_success_preserves_the_meaningful_filename(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "科学记录.csv"
            with new_output_file(target) as candidate:
                self.assertEqual(Path(candidate).name, target.name)
                Path(candidate).write_bytes(b"complete")
            self.assertEqual(target.read_bytes(), b"complete")

    def test_existing_origin_template_cannot_be_replaced(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Layout.otpu"
            path.write_bytes(b"the existing template")
            with patch.object(project, "require_graph"), patch.object(project, "activate_window"), \
                 patch.object(project, "execute_labtalk") as execute:
                with self.assertRaisesRegex(ValueError, "already exists"):
                    project.save_graph_template("Graph1", str(path))
                execute.assert_not_called()
            self.assertEqual(path.read_bytes(), b"the existing template")


class MatrixNumericTests(TestCase):
    def test_large_measurements_are_preserved_and_only_exact_missing_maps_to_null(self):
        raw = [[0.0, 1e120, -1e308, float("nan"), ORIGIN_MISSING, -1.234568e-300]]
        with patch.object(matrix, "require_matrix", return_value="[M]MSheet1"), \
             patch.object(matrix, "get_origin") as origin:
            origin.return_value.GetMatrix.return_value = raw
            got = json.loads(matrix.get_matrix_data("M"))
        self.assertEqual(got["rows"], [[0.0, 1e120, -1e308, None, None, -1.234568e-300]])

    def test_invalid_numbers_do_not_write_any_matrix_cells(self):
        with patch.object(matrix, "require_matrix", return_value="[M]MSheet1"), \
             patch.object(matrix, "get_origin") as origin:
            for invalid in (True, "text", 1e999, -1e999, ORIGIN_MISSING, 10 ** 999):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "row 2, column 2"):
                    matrix.set_matrix_data("M", json.dumps([[1.0, 2.0], [3.0, invalid]]))
            origin.return_value.PutMatrix.assert_not_called()


    def test_native_matrix_converts_columns_at_both_edges(self):
        native = Mock(spec=matrix.NativeOrigin)
        native.GetMatrix = Mock(return_value=[[1.0, 4.0], [2.0, 5.0], [3.0, 6.0]])
        native.PutMatrix = Mock(return_value=True)
        with patch.object(matrix, "require_matrix", return_value="[M]MSheet1"), \
             patch.object(matrix, "get_origin", return_value=native):
            raw = [[1, 2, 3], [4, 5, 6]]
            matrix.set_matrix_data("M", json.dumps(raw))
            native.PutMatrix.assert_called_once_with("[M]MSheet1", native.GetMatrix.return_value)
            self.assertEqual(json.loads(matrix.get_matrix_data("M"))["rows"], raw)

    def test_traditional_com_matrix_writes_rows_and_verifies_values(self):
        origin = Mock()
        origin.GetMatrix.return_value = [[2.0, 1e120], [ORIGIN_MISSING, 3.0]]
        with patch.object(matrix, "require_matrix", return_value="[M]MSheet1"), \
             patch.object(matrix, "get_origin", return_value=origin):
            data = [[2, 1e120], [None, 3]]
            self.assertIn("readback verified", matrix.set_matrix_data("M", json.dumps(data)))
            self.assertEqual(origin.PutMatrix.call_args.args[1][0], [2, 1e120])
            origin.GetMatrix.return_value[0][1] = 999
            with self.assertRaisesRegex(RuntimeError, "row 1, column 2"):
                matrix.set_matrix_data("M", json.dumps(data))


class ProjectIdentityTests(TestCase):
    def test_failed_load_does_not_retain_previous_recovery_path(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "next.opju"
            path.write_bytes(b"demo")
            origin = Mock()
            origin.Load.return_value = False
            with patch.object(project, "get_origin", return_value=origin), \
                 patch.object(project, "forget_created_graphs"), \
                 patch.object(project, "remember_project_path") as remember:
                with self.assertRaisesRegex(ValueError, "could not open"):
                    project.load_project(str(path), replace_current=True)
                remember.assert_called_once_with(None)

    def test_load_success_requires_requested_project_identity(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "next.opju"
            path.write_bytes(b"demo")
            origin = Mock()
            origin.LTStr.side_effect = { "%G": "Previous", "%X": directory }.__getitem__
            with patch.object(project, "get_origin", return_value=origin), \
                 patch.object(project, "forget_created_graphs"), \
                 patch.object(project, "remember_project_path") as remember:
                with self.assertRaisesRegex(RuntimeError, "location could not be verified"):
                    project.load_project(str(path), replace_current=True)
                remember.assert_called_once_with(None)

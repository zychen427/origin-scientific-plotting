"""Deterministic batch export failures do not publish earlier files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from origin_pro_mcp.tools import batch_workflows, project


class ExportPreflightTests(TestCase):
    def test_case_insensitive_duplicate_graphs_do_not_start(self):
        with TemporaryDirectory() as directory, \
             patch.object(batch_workflows, "_export_via_expgraph") as export:
            with self.assertRaisesRegex(ValueError, "duplicate"):
                batch_workflows.batch_export_checked(["G", "g"], directory, ["png"])
            export.assert_not_called()

    def test_later_existing_file_prevents_the_whole_export(self):
        with TemporaryDirectory() as directory, \
             patch.object(batch_workflows, "_export_via_expgraph") as export, \
             patch.object(project, "graph_names", return_value=["G1", "G2"]):
            output = Path(directory) / "G2.png"
            output.write_bytes(b"prior output")
            with self.assertRaisesRegex(ValueError, "G2.png"):
                batch_workflows.batch_export_checked(["G1", "G2"], directory, ["png"])
            with self.assertRaisesRegex(ValueError, "G2.png"):
                project.export_all_graphs(directory)
            export.assert_not_called()
            self.assertEqual(output.read_bytes(), b"prior output")
            self.assertFalse((Path(directory) / "G1.png").exists())

    def test_invalid_graph_prevents_other_valid_graphs_from_exporting(self):
        with TemporaryDirectory() as directory, \
             patch.object(batch_workflows, "_export_via_expgraph") as export, \
             patch.object(batch_workflows, "graph_names", return_value=["G1"]):
            with self.assertRaisesRegex(ValueError, "Missing"):
                batch_workflows.batch_export_checked(["G1", "Missing"], directory, ["png"])
            export.assert_not_called()

    def test_true_runtime_failure_still_reports_the_completed_files(self):
        with TemporaryDirectory() as directory, \
             patch.object(batch_workflows, "graph_names", return_value=["G1", "G2"]):
            def export(name, path, **kwargs):
                if name == "G2":
                    raise RuntimeError("native export failed")
                Path(path).write_bytes(b"temporary vector fixture")
                return path

            with patch.object(batch_workflows, "_export_via_expgraph", side_effect=export):
                report = json.loads(batch_workflows.batch_export_checked(["G1", "G2"], directory, ["pdf"]))
            self.assertEqual(report["status"], "partial_failure")
            self.assertEqual(report["succeeded"], 1)
            self.assertTrue((Path(directory) / "G1.pdf").exists())

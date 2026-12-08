import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from origin_pro_mcp.tools import worksheet


class TestBatchImportReporting(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.files = {name: str(self.folder / f"{name}.csv") for name in ("a", "b", "c")}
        for name in ("c", "a", "b"):
            Path(self.files[name]).write_text("X,Y\n1,2\n", encoding="ascii")

    def run_batch(self, *, fail_on=None, cap=20):
        def import_one(file_path, *, format, book_name, delimiter, sparklines):
            if book_name == fail_on:
                raise ValueError(f"cannot import {book_name}")
            return json.dumps({"name": book_name})

        with (
            patch.object(worksheet, "windows_path", side_effect=lambda path, _: path),
            patch.object(worksheet, "import_data", side_effect=import_one) as importer,
            patch.object(worksheet, "_BATCH_CAP", cap),
        ):
            result = json.loads(worksheet._import_batch_impl(str(self.folder), "auto", ",", False))
        self.assertIs(result["batch"], True)
        self.assertEqual(result["matched"], 3)
        attempted = [call.args[0] for call in importer.call_args_list]
        self.assertEqual(attempted, [row["file"] for row in result["results"]])
        return result

    def test_second_failure_is_reported_and_third_is_unattempted(self):
        result = self.run_batch(fail_on="b")
        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["results"], [
            {"file": self.files["a"], "name": "a", "ok": True},
            {"file": self.files["b"], "error_type": "ValueError", "error": "cannot import b", "ok": False},
        ])
        self.assertEqual(result["unattempted"], [
            {"file": self.files["c"], "reason": "prior_failure"},
        ])

    def test_first_failure_stops_before_any_success(self):
        result = self.run_batch(fail_on="a")
        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["imported"], 0)
        self.assertEqual([entry["file"] for entry in result["results"]], [self.files["a"]])
        self.assertEqual(result["unattempted"], [
            {"file": self.files["b"], "reason": "prior_failure"},
            {"file": self.files["c"], "reason": "prior_failure"},
        ])

    def test_success_keeps_names_in_order_and_has_no_unattempted_files(self):
        result = self.run_batch()
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["imported"], 3)
        self.assertEqual([entry["name"] for entry in result["results"]], ["a", "b", "c"])
        self.assertEqual(result["unattempted"], [])

    def test_batch_limit_explains_files_outside_the_cap(self):
        result = self.run_batch(cap=2)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["unattempted"], [
            {"file": self.files["c"], "reason": "batch_limit"},
        ])
        self.assertIn("first 2 were eligible", result["note"])

    def test_failure_and_batch_limit_are_reported_separately(self):
        result = self.run_batch(fail_on="a", cap=2)
        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["unattempted"], [
            {"file": self.files["b"], "reason": "prior_failure"},
            {"file": self.files["c"], "reason": "batch_limit"},
        ])
        self.assertIn("first 2 were eligible", result["note"])

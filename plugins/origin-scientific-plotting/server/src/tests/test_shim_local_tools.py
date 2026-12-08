"""The shim must run file/array-only tools locally, never through the client.

``preview_excel_range``, ``read_workflow_template``, ``prepare_spectrum_peaks``
and ``plan_spectrum_batch`` need no Origin session. Registering the real
function on the shim keeps the MCP schema, signature and result byte-identical
while avoiding a daemon round-trip; every other tool must still forward.
"""
import asyncio
import inspect
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from origin_pro_mcp import shim as shim_module
from origin_pro_mcp.app import mcp as real_mcp
from origin_pro_mcp.skills import SKILL_TOOL_NAMES
from origin_pro_mcp.tools import (
    precise_excel, spectrum_batch, spectrum_workflows, workflow_templates,
)

LOCAL = {
    "plan_spectrum_batch",
    "preview_excel_range",
    "read_workflow_template",
    "prepare_spectrum_peaks",
}
REAL_REGISTRY = {name: tool.fn for name, tool in real_mcp._tool_manager._tools.items()}


class _RaisingClient:
    """Any forward is a test failure: these tools must be local."""

    def __init__(self):
        self.calls = []

    def call(self, name, kwargs):
        self.calls.append((name, kwargs))
        raise AssertionError(f"local tool was forwarded to the daemon: {name}")


class _RecordingClient:
    def __init__(self, result='{"forwarded":true}'):
        self.result = result
        self.calls = []

    def call(self, name, kwargs):
        self.calls.append((name, dict(kwargs)))
        return self.result


def _shim_text(server, name, arguments):
    blocks = asyncio.run(server.call_tool(name, arguments))
    if isinstance(blocks, tuple):  # (content blocks, structured content)
        blocks = blocks[0]
    if isinstance(blocks, list):
        return "\n".join(getattr(block, "text", str(block)) for block in blocks)
    raise AssertionError(f"unexpected shim result type: {type(blocks)!r}")


def _shim_failure(server, name, arguments):
    try:
        asyncio.run(server.call_tool(name, arguments))
    except Exception as exc:  # FastMCP wraps the tool error
        return exc
    raise AssertionError(f"{name} did not fail")


def _direct_failure(fn, arguments):
    try:
        fn(**arguments)
    except Exception as exc:
        return exc
    raise AssertionError(f"{fn.__name__} did not fail")


class LocalToolCallTests(unittest.TestCase):
    """Successful and failing calls equal the source function results."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = TemporaryDirectory()
        cls.work = Path(cls._tmp.name)
        cls.source = cls.work / "data.csv"
        cls.source.write_text("X,Y\n100,0\n101,9\n102,1\n", encoding="utf-8")
        cls.manifest = cls.work / "manifest.json"
        cls.manifest.write_text(json.dumps({
            "source": "data.csv", "start_row": 2, "output_dir": "run",
            "plot": "sticks",
            "groups": [{"label": "A", "mz_col": 1, "intensity_col": 2}],
        }), encoding="utf-8")
        cls.template = cls.work / "template.json"
        workflow_templates.save_workflow_template(
            str(cls.template), "demo",
            [{"graph_name": "G1", "data_book": "B", "data_sheet": "S",
              "x_col": 1, "y_col": 2}], None)
        cls.xlsx = cls.work / "numbers.xlsx"
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Data"
        for row in ((1, 2), (3, 4), (None, 6)):
            sheet.append(row)
        workbook.save(cls.xlsx)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.client = _RaisingClient()
        self.shim = shim_module.build_shim_server(self.client)

    def _assert_local_success(self, name, arguments):
        expected = REAL_REGISTRY[name](**arguments)
        self.assertEqual(_shim_text(self.shim, name, arguments), expected)
        self.assertEqual(self.client.calls, [])

    def test_preview_excel_range_runs_locally(self):
        arguments = {"file_path": str(self.xlsx), "sheet": "Data",
                     "cell_range": "A1:B3"}
        self._assert_local_success("preview_excel_range", arguments)
        self.assertIn('"rows": 3', _shim_text(self.shim, "preview_excel_range", arguments))

    def test_read_workflow_template_runs_locally(self):
        self._assert_local_success("read_workflow_template",
                                   {"file_path": str(self.template)})

    def test_prepare_spectrum_peaks_runs_locally(self):
        self._assert_local_success("prepare_spectrum_peaks",
                                   {"mz": [1.0, 2.0, 3.0],
                                    "intensity": [2.0, 4.0, 0.0],
                                    "normalization": "max"})

    def test_plan_spectrum_batch_runs_locally(self):
        # plan() only validates and summarizes; it writes no output directory.
        self._assert_local_success("plan_spectrum_batch",
                                   {"manifest_path": str(self.manifest)})
        self.assertFalse((self.work / "run").exists())

    def test_failures_keep_the_source_message_and_type(self):
        cases = [
            ("preview_excel_range",
             {"file_path": str(self.work / "missing.xlsx"), "sheet": "Data",
              "cell_range": "A1:B3"}),
            ("read_workflow_template",
             {"file_path": str(self.work / "missing.json")}),
            ("prepare_spectrum_peaks",
             {"mz": [1.0], "intensity": []}),
            ("plan_spectrum_batch",
             {"manifest_path": str(self.work / "missing-manifest.json")}),
        ]
        for name, arguments in cases:
            with self.subTest(tool=name):
                expected = _direct_failure(REAL_REGISTRY[name], arguments)
                actual = _shim_failure(self.shim, name, arguments)
                cause = actual.__cause__
                self.assertIs(type(cause), type(expected), str(actual))
                self.assertEqual(str(cause), str(expected))
                # The wrapper still names the tool and carries the reason.
                self.assertIn(name, str(actual))
                self.assertIn(str(expected), str(actual))
                self.assertEqual(self.client.calls, [])

    def test_spectrum_peak_row_number_is_preserved(self):
        arguments = {"mz": [1.0, 2.0, 3.0], "intensity": [1.0, 2.0, -4.0]}
        self.assertIn("Row 3", str(_direct_failure(REAL_REGISTRY["prepare_spectrum_peaks"],
                                                  arguments)))
        self.assertIn("Row 3", str(_shim_failure(self.shim, "prepare_spectrum_peaks",
                                                arguments)))


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.client = _RaisingClient()
        self.shim = shim_module.build_shim_server(self.client)
        self.shim_tools = {tool.name: tool for tool in asyncio.run(self.shim.list_tools())}
        self.real_tools = {tool.name: tool for tool in asyncio.run(real_mcp.list_tools())}

    def test_local_set_is_explicit_and_separate_from_read_only(self):
        self.assertEqual(shim_module.LOCAL_EXECUTION_TOOLS, LOCAL)
        self.assertIsNot(shim_module.LOCAL_EXECUTION_TOOLS, shim_module.READ_ONLY_TOOLS)
        # READ_ONLY_TOOLS keeps gating an unverified daemon version; several of
        # its entries still require an Origin session.
        self.assertIn("preview_excel_range", shim_module.READ_ONLY_TOOLS)
        self.assertIn("prepare_spectrum_peaks", shim_module.READ_ONLY_TOOLS)
        self.assertIn("read_workflow_template", shim_module.READ_ONLY_TOOLS)
        self.assertNotIn("plan_spectrum_batch", shim_module.READ_ONLY_TOOLS)
        self.assertTrue(LOCAL.isdisjoint(SKILL_TOOL_NAMES))

    def test_names_signatures_and_schema_are_unchanged(self):
        self.assertEqual(len(self.shim_tools), len(self.real_tools) + 3)
        self.assertTrue(set(self.real_tools) <= set(self.shim_tools))
        for name in sorted(LOCAL):
            with self.subTest(tool=name):
                self.assertIn(name, self.shim_tools)
                self.assertEqual(self.shim_tools[name].inputSchema,
                                 self.real_tools[name].inputSchema)
                self.assertEqual(self.shim_tools[name].description,
                                 self.real_tools[name].description)
                registered = self.shim._tool_manager._tools[name].fn
                self.assertIs(registered, REAL_REGISTRY[name])
                self.assertEqual(inspect.signature(registered),
                                 inspect.signature(REAL_REGISTRY[name]))

    def test_shim_only_lifecycle_tools_are_still_declared(self):
        self.assertEqual(set(self.shim_tools) - set(self.real_tools),
                         {"release_origin_session", "list_open_origin_windows",
                          "connect_existing_origin"})

    def test_other_tools_still_forward(self):
        client = _RecordingClient()
        server = shim_module.build_shim_server(client)
        text = _shim_text(server, "get_worksheet_data",
                          {"book_name": "Book1", "sheet_name": "Sheet1"})
        self.assertEqual(text, '{"forwarded":true}')
        self.assertEqual(client.calls,
                         [("get_worksheet_data",
                           {"book_name": "Book1", "sheet_name": "Sheet1"})])


if __name__ == "__main__":
    unittest.main()

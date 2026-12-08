"""Pre-write validation for the three batch graph entry points.

The batch tool, workflow templates and the resumable journal share the graph
task fields. These tests pin two behaviours:

* every non-``None`` style that is not a dict (``[]``, ``False``, ``''`` ...) is
  rejected before the first Origin write, while ``None`` skips styling and
  ``{}`` applies the default publication style;
* the shared task shape is validated for the whole list first, so an invalid
  second item means the first graph was never created.
"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from origin_pro_mcp.tools import (
    batch_workflows,
    graph,
    graph_tasks,
    resumable,
    workflow_templates,
)

TASK = {"graph_name": "G1", "data_book": "B", "data_sheet": "S", "x_col": 1, "y_col": 2}
NON_DICT_STYLES = ([], "", False, 0, (), set(), ["x_label"], b"{}")


class CommonStyleTests(unittest.TestCase):
    """batch_create_graphs: style shape, and no Origin write on invalid input."""

    def _call(self, style, tasks=(TASK,)):
        with patch.object(batch_workflows, "get_origin"), \
                patch.object(batch_workflows, "_check_graph_source"), \
                patch.object(batch_workflows, "create_graph") as create, \
                patch.object(batch_workflows, "apply_publication_style") as apply_style, \
                patch.object(batch_workflows, "get_plot_info",
                             return_value=[{"type": "line"}]):
            create.side_effect = lambda **kwargs: json.dumps({"name": kwargs["graph_name"]})
            apply_style.return_value = "styled"
            result = batch_workflows.batch_create_graphs(list(tasks), style)
        return json.loads(result), create, apply_style

    def test_none_skips_styling(self):
        result, create, apply_style = self._call(None)
        self.assertEqual(result["status"], "success")
        self.assertEqual(create.call_count, 1)
        apply_style.assert_not_called()
        self.assertNotIn("style_result", result["results"][0])

    def test_empty_dict_applies_default_publication_style(self):
        result, create, apply_style = self._call({})
        self.assertEqual(result["status"], "success")
        apply_style.assert_called_once_with("G1")
        self.assertEqual(result["results"][0]["style_result"], "styled")

    def test_non_dict_style_is_rejected_before_any_origin_write(self):
        for style in NON_DICT_STYLES:
            with self.subTest(style=repr(style)):
                with patch.object(batch_workflows, "create_graph") as create, \
                        patch.object(batch_workflows,
                                     "apply_publication_style") as apply_style:
                    with self.assertRaises(ValueError) as ctx:
                        batch_workflows.batch_create_graphs([TASK], style)
                self.assertIn("style", str(ctx.exception).lower())
                self.assertEqual(create.call_count, 0)
                self.assertEqual(apply_style.call_count, 0)

    def test_style_keys_stay_whitelisted(self):
        with self.assertRaises(ValueError):
            self._call({"x_label": "m/z", "not_a_style": 1})
        with self.assertRaises(ValueError):
            self._call({1: "text"})


class FullListValidationTests(unittest.TestCase):
    """An invalid item anywhere in the list is reported before any creation."""

    BAD_SECOND_ITEMS = (
        {"graph_name": "G2", "data_book": "B", "data_sheet": "S", "x_col": 1},  # missing y_col
        {"graph_name": "G2", "data_book": "B", "data_sheet": "S", "x_col": 1, "y_col": 2,
         "unknown_field": 1},
        "G2",  # not a dict
        ["G2"],
    )

    def test_batch_creates_nothing_when_the_second_task_is_invalid(self):
        for second in self.BAD_SECOND_ITEMS:
            with self.subTest(second=repr(second)):
                with patch.object(batch_workflows, "create_graph") as create, \
                        patch.object(batch_workflows, "apply_publication_style"):
                    with self.assertRaises(ValueError):
                        batch_workflows.batch_create_graphs([TASK, second])
                    self.assertEqual(create.call_count, 0)

    def test_batch_rejects_empty_and_oversized_lists(self):
        for tasks in ([], [TASK] * 101, {}, "G1"):
            with self.subTest(tasks=type(tasks).__name__):
                with patch.object(batch_workflows, "create_graph") as create:
                    with self.assertRaises(ValueError):
                        batch_workflows.batch_create_graphs(tasks)
                    self.assertEqual(create.call_count, 0)


class SharedTaskShapeTests(unittest.TestCase):
    """Batch, template and resumable expose the same field/list-shape contract."""

    BAD_LISTS = (
        [],
        "G1",
        {"tasks": []},
        [TASK, {"graph_name": "G2", "data_book": "B", "data_sheet": "S", "x_col": 1}],
        [TASK, dict(TASK, extra=1)],
        [TASK, "G2"],
        [{key: value for key, value in TASK.items() if key != "graph_name"}],
        [TASK] * 101,
    )

    def test_all_entry_points_reject_the_same_shapes(self):
        for tasks in self.BAD_LISTS:
            with self.subTest(tasks=repr(tasks)[:80]):
                with patch.object(batch_workflows, "create_graph") as create, \
                        patch.object(workflow_templates, "batch_create_graphs"):
                    with self.assertRaises(ValueError):
                        batch_workflows.batch_create_graphs(tasks)
                    self.assertEqual(create.call_count, 0)

                with TemporaryDirectory() as tmp:
                    path = Path(tmp) / "template.json"
                    with self.assertRaises(ValueError):
                        workflow_templates.save_workflow_template(
                            str(path), "d", tasks, None)
                    self.assertFalse(path.exists())

                with TemporaryDirectory() as tmp:
                    journal = Path(tmp) / "journal.json"
                    with patch.object(resumable, "get_remembered_project_path",
                                      return_value=str(Path(tmp) / "project.opju")), \
                            patch.object(resumable, "create_graph") as create:
                        with self.assertRaises(ValueError):
                            resumable.batch_graphs_resumable(tasks, str(journal))
                        self.assertEqual(create.call_count, 0)
                    self.assertFalse(journal.exists())
                    self.assertFalse(Path(str(journal) + ".lock").exists())

    def test_template_rejects_non_dict_style_before_writing(self):
        for style in NON_DICT_STYLES:
            with self.subTest(style=repr(style)):
                with TemporaryDirectory() as tmp:
                    path = Path(tmp) / "template.json"
                    with self.assertRaises(ValueError):
                        workflow_templates.save_workflow_template(
                            str(path), "d", [TASK], style)
                    self.assertFalse(path.exists())

    def test_template_accepts_none_and_empty_style(self):
        with TemporaryDirectory() as tmp:
            for index, style in enumerate((None, {})):
                path = Path(tmp) / f"template-{index}.json"
                saved = json.loads(workflow_templates.save_workflow_template(
                    str(path), "description", [TASK], style))
                self.assertEqual(saved["task_count"], 1)
                loaded = json.loads(workflow_templates.read_workflow_template(str(path)))
                self.assertEqual(loaded["plan"]["tasks"], [TASK])
                self.assertEqual(loaded["plan"]["style"], style)

    def test_invalid_template_file_is_rejected_without_plotting(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "template.json"
            path.write_text(json.dumps({
                "schema": 1, "description": "d",
                "tasks": [TASK, {"graph_name": "G2", "data_book": "B",
                                 "data_sheet": "S", "x_col": 1}],
                "style": None,
            }), encoding="utf-8")
            with patch.object(batch_workflows, "create_graph") as create:
                with self.assertRaises(ValueError):
                    workflow_templates.read_workflow_template(str(path))
                with self.assertRaises(ValueError):
                    workflow_templates.run_workflow_template(str(path))
                self.assertEqual(create.call_count, 0)

    def test_template_specific_fields_stay_in_the_template(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "template.json"
            with self.assertRaises(ValueError):
                workflow_templates.save_workflow_template(str(path), 42, [TASK], None)
            self.assertFalse(path.exists())
            # A template needs schema/description even when the shared task shape
            # is valid; the journal has no schema/description at all.
            invalid = Path(tmp) / "missing-description.json"
            invalid.write_text(json.dumps({"schema": 1, "tasks": [TASK], "style": None}),
                               encoding="utf-8")
            with self.assertRaises(ValueError):
                workflow_templates.read_workflow_template(str(invalid))


class NativeParameterPreflightTests(unittest.TestCase):
    """create_graph's own native checks run for the whole list before a write.

    The batch preflight reuses graph.validate_create_graph_params, so a column,
    name, plot_type, style or z_col error in a LATER task is reported while the
    first task has still not created anything.
    """

    BAD_SECOND_ITEMS = (
        dict(TASK, graph_name="G2", x_col=0),
        dict(TASK, graph_name="G2", y_col=0),
        dict(TASK, graph_name="2bad"),
        dict(TASK, graph_name="bad name"),
        dict(TASK, graph_name="G2", plot_type="surface"),
        dict(TASK, graph_name="G2", plot_type="contour"),  # z_col missing
        dict(TASK, graph_name="G2", plot_type="3d_scatter", z_col=0),
        dict(TASK, graph_name="G2", y_error_col="3"),
        dict(TASK, graph_name="G2", template=5),
        dict(TASK, graph_name="G2", plot_type="3d_scatter", z_col=3,
             template="C:/x.otp"),
    )

    def test_native_parameter_error_in_a_later_task_creates_nothing(self):
        for second in self.BAD_SECOND_ITEMS:
            with self.subTest(second=repr(second)):
                with patch.object(batch_workflows, "create_graph") as create, \
                        patch.object(batch_workflows,
                                     "apply_publication_style") as apply_style:
                    with self.assertRaises(ValueError) as ctx:
                        batch_workflows.batch_create_graphs([TASK, second])
                self.assertIn("Task 2", str(ctx.exception))
                self.assertEqual(create.call_count, 0)
                self.assertEqual(apply_style.call_count, 0)

    def test_valid_native_parameters_still_create_graphs(self):
        good = (
            TASK,
            dict(TASK, plot_type="histogram"),
            dict(TASK, plot_type="box"),
            dict(TASK, plot_type="contour", z_col=3),
            dict(TASK, plot_type="3d_scatter", z_col=3),
            dict(TASK, plot_type="line+symbol", y_error_col=3, title="t"),
        )
        with patch.object(batch_workflows, "get_origin"), \
                patch.object(batch_workflows, "_check_graph_source"), \
                patch.object(batch_workflows, "create_graph") as create, \
                patch.object(batch_workflows, "apply_publication_style"), \
                patch.object(batch_workflows, "get_plot_info",
                             return_value=[{"type": "line"}]):
            create.side_effect = lambda **kwargs: json.dumps(
                {"name": kwargs["graph_name"]})
            result = json.loads(batch_workflows.batch_create_graphs(list(good)))
        self.assertEqual(result["status"], "success")
        self.assertEqual(create.call_count, len(good))
        requested_types = [c.kwargs.get("plot_type", "scatter")
                           for c in create.call_args_list]
        self.assertIn("contour", requested_types)
        self.assertIn("histogram", requested_types)
        contour_call = next(c for c in create.call_args_list
                            if c.kwargs.get("plot_type") == "contour")
        self.assertEqual(contour_call.kwargs["z_col"], 3)

    def test_preflight_never_opens_origin(self):
        with patch.object(graph, "get_origin") as origin:
            graph_tasks.validate_graph_tasks(
                [TASK, dict(TASK, plot_type="contour", z_col=3)])
            graph_tasks.validate_graph_style({"x_min": 0, "legend_position": "top-left"})
        origin.assert_not_called()

    def test_create_graph_shares_the_same_pre_origin_check(self):
        with patch.object(graph, "get_origin",
                          side_effect=AssertionError("Origin reached")) as origin:
            for kwargs in ({"x_col": 0}, {"graph_name": "2bad"},
                           {"plot_type": "surface"},
                           {"plot_type": "contour"}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    graph.create_graph(**dict(TASK, **kwargs))
        origin.assert_not_called()

    def test_real_execution_failure_still_reports_partial_failure(self):
        with patch.object(batch_workflows, "get_origin"), \
                patch.object(batch_workflows, "_check_graph_source"), \
                patch.object(batch_workflows, "create_graph",
                          side_effect=RuntimeError("failed after creation")) as create:
            result = json.loads(batch_workflows.batch_create_graphs([TASK, TASK]))
        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(create.call_count, 1)

    def test_later_source_problems_stop_the_batch_before_graph_creation(self):
        from types import SimpleNamespace

        cases = (
            ({"data_book": "MissingBook"}, "not found"),
            ({"y_col": 4}, "y_col"),
            ({"y_error_col": 4}, "y_error_col"),
            ({"start_row": 1, "end_row": 11}, "end_row"),
            ({"template": r"C:\no_fixture.otpu"}, "Template not found"),
        )
        for change, message in cases:
            with (
                self.subTest(change=change),
                patch.object(batch_workflows, "get_origin") as origin,
                patch.object(graph.os.path, "isfile", return_value=False),
                patch.object(batch_workflows, "create_graph") as create,
            ):
                origin.return_value.FindWorksheet.side_effect = (
                    lambda target: None if target.startswith("[MissingBook]")
                    else SimpleNamespace(Cols=3, Rows=10)
                )
                second = dict(TASK, graph_name="G2", **change)
                with self.assertRaisesRegex(ValueError, f"task 2.*{message}"):
                    batch_workflows.batch_create_graphs([TASK, second])
                create.assert_not_called()


class CommonStylePreflightTests(unittest.TestCase):
    """The common style dict is checked before the first Origin write."""

    BAD_STYLES = (
        {"x_min": "abc"},
        {"x_max": float("nan")},
        {"y_min": float("inf")},
        {"y_max": float("-inf")},
        {"x_min": True},
        {"legend_position": "middle"},
        {"legend_position": None},
        {"x_label": 5},
        {"x_label": 'bad "quote"'},
        {"y_label": "two\nlines"},
        {"y_label": "a\\q(1)2"},
    )

    def test_bad_style_value_in_the_common_dict_creates_nothing(self):
        for style in self.BAD_STYLES:
            with self.subTest(style=repr(style)):
                with patch.object(batch_workflows, "create_graph") as create, \
                        patch.object(batch_workflows,
                                     "apply_publication_style") as apply_style:
                    with self.assertRaises(ValueError) as ctx:
                        batch_workflows.batch_create_graphs([TASK, TASK], style)
                self.assertIn("style", str(ctx.exception).lower())
                self.assertEqual(create.call_count, 0)
                self.assertEqual(apply_style.call_count, 0)

    def test_valid_style_values_still_apply(self):
        style = {"x_label": "m/z", "y_label": "Intensity",
                 "x_min": 0, "x_max": 1.5, "y_min": -2.0,
                 "legend_position": "bottom-right"}
        with patch.object(batch_workflows, "get_origin"), \
                patch.object(batch_workflows, "_check_graph_source"), \
                patch.object(batch_workflows, "create_graph") as create, \
                patch.object(batch_workflows, "apply_publication_style") as apply_style, \
                patch.object(batch_workflows, "get_plot_info",
                             return_value=[{"type": "line"}]):
            create.side_effect = lambda **kwargs: json.dumps(
                {"name": kwargs["graph_name"]})
            apply_style.return_value = "styled"
            result = json.loads(batch_workflows.batch_create_graphs([TASK], style))
        self.assertEqual(result["status"], "success")
        apply_style.assert_called_once_with("G1", **style)


class NativeParameterSharedEntryPointTests(unittest.TestCase):
    """Template and journal entry points reject native errors before writing."""

    def test_template_and_journal_reject_a_native_error_before_any_write(self):
        bad = dict(TASK, graph_name="G2", x_col=0)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "template.json"
            with self.assertRaises(ValueError):
                workflow_templates.save_workflow_template(
                    str(path), "d", [TASK, bad], None)
            self.assertFalse(path.exists())
        with TemporaryDirectory() as tmp:
            journal = Path(tmp) / "journal.json"
            with patch.object(resumable, "get_remembered_project_path",
                              return_value=str(Path(tmp) / "project.opju")), \
                    patch.object(resumable, "create_graph") as create:
                with self.assertRaises(ValueError):
                    resumable.batch_graphs_resumable([TASK, bad], str(journal))
                self.assertEqual(create.call_count, 0)
            self.assertFalse(journal.exists())
            self.assertFalse(Path(str(journal) + ".lock").exists())


if __name__ == "__main__":
    unittest.main()

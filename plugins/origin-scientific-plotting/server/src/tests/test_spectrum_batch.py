"""Focused regression coverage for the 0.5.3 Origin workflows."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from origin_pro_mcp.spectrum_plan import plan
from origin_pro_mcp.tools.spectrum_batch import _columns
from origin_pro_mcp.tools.style_helpers import split_dataset_name
from origin_pro_mcp.tools.text_annotations import annotation_text, _equivalent


class SticksColumnsTests(TestCase):
    """_columns(sticks=True) builds the two stick columns directly.

    Every input point still becomes baseline / peak / baseline, the m/z values
    stay in input order (duplicates and unsorted masses included) and the
    non-stick (Raw/Processed) contract keeps m/z, intensity, source row.
    """

    POINTS = [(0, 100.5, 3.0), (1, 99.0, 1.5), (2, 100.5, 4.25), (3, 98.25, 0.0)]

    def test_repeated_and_out_of_order_masses_keep_three_rows_per_point(self):
        xs, ys = _columns(self.POINTS, sticks=True)
        self.assertEqual(len(xs), len(ys))
        self.assertEqual(len(xs), 3 * len(self.POINTS))
        # Duplicate m/z values are not merged and the input order is kept.
        self.assertEqual(xs, [100.5, 100.5, 100.5, 99.0, 99.0, 99.0,
                              100.5, 100.5, 100.5, 98.25, 98.25, 98.25])
        self.assertEqual(ys, [0.0, 3.0, 0.0, 0.0, 1.5, 0.0,
                              0.0, 4.25, 0.0, 0.0, 0.0, 0.0])

    def test_negative_and_zero_intensities_keep_their_sign(self):
        points = [(0, 12.5, 0.0), (1, 13.0, -7.25), (2, 14.0, -0.0)]
        xs, ys = _columns(points, sticks=True)
        self.assertEqual(xs, [12.5] * 3 + [13.0] * 3 + [14.0] * 3)
        self.assertEqual(ys, [0.0, 0.0, 0.0, 0.0, -7.25, 0.0, 0.0, 0.0, 0.0])
        # The baseline is a positive zero even for a negative-intensity peak.
        self.assertEqual(math.copysign(1.0, ys[3]), 1.0)

    def test_single_point_becomes_one_three_row_spike(self):
        self.assertEqual(_columns([(0, 50.0, 2.5)], sticks=True),
                         [[50.0, 50.0, 50.0], [0.0, 2.5, 0.0]])

    def test_empty_input_keeps_the_empty_list_contract(self):
        self.assertEqual(_columns([], sticks=True), [])
        self.assertEqual(_columns([]), [[], [], []])

    def test_non_stick_columns_keep_mz_intensity_and_source_row(self):
        self.assertEqual(_columns(self.POINTS),
                         [[100.5, 99.0, 100.5, 98.25],
                          [3.0, 1.5, 4.25, 0.0],
                          [0, 1, 2, 3]])

    def test_matches_reference_pairing_for_unsorted_input(self):
        points = [(3, 7.0, -1.0), (0, 7.0, 9.0), (2, 6.0, 0.5), (1, 8.0, 4.0)]
        reference = [[], []]
        for _, mz, y in points:
            reference[0].extend((mz, mz, mz))
            reference[1].extend((0.0, y, 0.0))
        self.assertEqual(_columns(points, sticks=True), reference)


class CurveBindingTests(TestCase):
    def test_nonfirst_sheet_uses_origin_index(self):
        self.assertEqual(split_dataset_name("Data01_B@2"), ("Data01", "B", 2))
        self.assertEqual(split_dataset_name("Experiment_A1_C"), ("Experiment_A1", "C", 1))
        self.assertIsNone(split_dataset_name("Data01_B@0"))


class TextBoxTests(TestCase):
    def test_mixed_font_with_literal_parentheses(self):
        expected = r"\f:Times New Roman(\f:SimSun(并行测量) NO3 \(40)A\(41))"
        self.assertEqual(annotation_text("并行测量 NO3 (A)"), expected)
        self.assertEqual(_equivalent(expected.replace("SimSun", "默认: 宋体")), _equivalent(expected))

    def test_explicit_font_override_is_preserved(self):
        explicit = r"\f:Arial(Label)"
        self.assertEqual(annotation_text(explicit), explicit)


    def test_mixed_explicit_fonts_and_formatting_are_idempotent(self):
        text = r"Sample \f:Arial(ISO) 测量 \b(对照 (A) NO\-(3)) 42 \g(a)"
        expected = (r"\f:Times New Roman(Sample \f:Arial(ISO) \f:SimSun(测量) "
                    r"\b(\f:SimSun(对照) \(40)A\(41) NO\-(3)) 42 \g(a))")
        self.assertEqual(annotation_text(text), expected)
        self.assertEqual(annotation_text(expected), expected)

    def test_malformed_annotation_formatting_is_rejected(self):
        for value in (r"\b(unclosed", r"\f:Arial(open", r"\q(x)"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                annotation_text(value)

    def test_font_alias_normalization_leaves_visible_text_intact(self):
        self.assertEqual(_equivalent(r"\f:默认: 宋体(宋体)"), r"\f:SimSun(宋体)")


class SpectrumPlanTests(TestCase):
    def test_background_and_normalization_are_independent(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work/"data.csv").write_text("X,Y,BX,BY\n100,0,100,2\n101,9,102,4\n102,1,,\n",encoding="utf-8")
            manifest = work/"batch.json"
            job = {"source":"data.csv","start_row":2,"output_dir":"run","plot":"sticks",
                   "groups":[{"label":"A","mz_col":1,"intensity_col":2}],
                   "background":{"mz_col":3,"intensity_col":4,"negative":"keep"}}
            manifest.write_text(json.dumps(job),encoding="utf-8")
            report, entries, reference, out = plan(manifest)
            self.assertEqual([p[2] for p in entries[0][2]],[-2.0,6.0,-3.0])
            self.assertIsNone(report["groups"][0]["normalization_denominator"])
            self.assertFalse(out.exists())
            job["normalization"]="max"
            job["background"]["negative"]="zero"
            manifest.write_text(json.dumps(job),encoding="utf-8")
            report, entries, _, _ = plan(manifest)
            self.assertEqual([p[2] for p in entries[0][2]],[0.0,1.0,0.0])
            self.assertEqual(report["groups"][0]["normalization_denominator"],6.0)


    def test_union_grid_marks_sample_interpolation(self):
        from origin_pro_mcp.spectrum_plan import remove_background
        values = [(1, 100, 4), (2, 102, 10)]
        reference = [(1, 100, 2), (2, 101, 3), (3, 102, 4)]
        self.assertEqual(remove_background(values, reference, "keep", "union"),
                         [(1, 100, 2), (0, 101, 4), (2, 102, 6)])

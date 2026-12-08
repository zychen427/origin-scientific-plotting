"""Reproduce a bounded linear fit and transform on an explicitly selected non-default X column."""
import argparse
import asyncio
import json
import math
from pathlib import Path

from verify_055 import connection, write_json


DATA = [[1,2,3,4,5,6,7], [10,40,205,207,209,50,70], [98,100,101,102,103,104,105]]


async def main(plugin, out, backend, expect):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}
    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            await call("create_worksheet", book_name="FitInput", sheet_name="Values")
            await call("set_worksheet_data", book_name="FitInput", sheet_name="Values",
                       columns=json.dumps(DATA))
            arguments = {"data_book":"FitInput", "data_sheet":"Values", "x_col":3, "y_col":2}
            for key, tool, extra in (
                ("range_fit", "curve_fit", {"x_min":101, "x_max":103}),
                ("interpolation", "transform", {"method":"interpolate", "num_points":8}),
            ):
                try:
                    report[key] = await call(tool, **arguments, **extra)
                except RuntimeError as exc:
                    report[key] = {"error":str(exc)}
            await call("create_worksheet", book_name="FitInput", sheet_name="FullLine")
            x = [101, 103, 107, 114, 118]
            y = [2 * value + 3 for value in x]
            await call("set_worksheet_data", book_name="FitInput", sheet_name="FullLine",
                       columns=json.dumps([[0,1,2,3,4], y, x]))
            try:
                report["full_line"] = await call("curve_fit",data_book="FitInput",data_sheet="FullLine",
                                                 x_col=3,y_col=2)
            except RuntimeError as exc:
                report["full_line"] = {"error":str(exc)}
            if expect:
                full_line = report["full_line"]
                assert "parameters" in full_line, full_line
                assert math.isclose(full_line["parameters"]["slope"]["value"], 2, abs_tol=1e-8), full_line
                assert math.isclose(full_line["parameters"]["intercept"]["value"], 3, abs_tol=1e-8), full_line
                fit = report["range_fit"]
                assert "parameters" in fit, fit
                assert math.isclose(fit["parameters"]["slope"]["value"], 2, abs_tol=1e-8), fit
                assert math.isclose(fit["parameters"]["intercept"]["value"], 3, abs_tol=1e-8), fit
                assert math.isclose(fit["statistics"]["r_squared"], 1), fit
                interp = report["interpolation"]
                expected = [[98,99,100,101,102,103,104,105], [10,25,40,205,207,209,50,70]]
                for col, values in zip(("x", "y"), expected):
                    assert len(interp[col]) == len(values), interp
                    assert all(math.isclose(a,b,rel_tol=1e-10) for a,b in zip(interp[col],values)), interp
                response = await call("get_worksheet_data", book_name="FitInput", sheet_name="Values")
                assert response["columns"] == DATA, response
                await call("create_worksheet", book_name="FitInput", sheet_name="Disjoint")
                await call("set_worksheet_data", book_name="FitInput", sheet_name="Disjoint",
                           columns=json.dumps([[100,999,101,102],[203,1,205,207]]))
                try:
                    await call("curve_fit", data_book="FitInput", data_sheet="Disjoint",
                               x_col=1, y_col=2, x_min=100, x_max=102)
                except RuntimeError as exc:
                    assert "disjoint" in str(exc), str(exc)
                else:
                    raise AssertionError("Disjoint X range was accepted.")
                report["status"] = "passed"
            await call("save_project_checkpoint", file_path=str(out / "analysis.opju"))
            report["release"] = await call("release_origin_session")
    finally:
        write_json(out / "probe.json", report)


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("plugin",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--backend", default="originpro")
    p.add_argument("--expect", action="store_true")
    a=p.parse_args()
    asyncio.run(main(a.plugin.resolve(),a.out.resolve(),a.backend,a.expect))

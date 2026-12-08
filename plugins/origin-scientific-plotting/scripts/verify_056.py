"""Verify ordinary worksheets, graph templates, file exports and matrix/OPJU round trips."""
import argparse
import asyncio
import csv
import hashlib
import json
from pathlib import Path

from PIL import Image
from verify_055 import connection, write_json


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


async def denied(call, message, tool, **kwargs):
    try:
        await call(tool, **kwargs)
    except RuntimeError as exc:
        assert message in str(exc), str(exc)
    else:
        raise AssertionError(f"{tool} unexpectedly succeeded")


async def main(plugin, out, backend, verify_preflight):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}
    series = [[100, 101, 102, 103], [1, 3, 2, 6]]
    grid = [[0, 1e120, -1e121, None], [1e150, 1e308, -1e308, 2]]
    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            source = await call("create_worksheet", book_name="Basics", sheet_name="Data")
            source_book, source_sheet = source["name"], source["sheet"]
            await call("set_worksheet_data", book_name=source_book, sheet_name=source_sheet,
                       columns=json.dumps(series), column_names="温度,响应")
            other = await call("create_worksheet", book_name=source_book, sheet_name="Other")
            await call("set_worksheet_data", book_name=source_book, sheet_name=other["sheet"],
                       columns=json.dumps([[20, 21], [None, 3]]), column_names="另一列,含空白")
            csv_path = out / "合成数据.csv"
            await call("export_worksheet", book_name=source_book, sheet_name=source_sheet, file_path=str(csv_path))
            assert csv_path.read_bytes().startswith(b"\xEF\xBB\xBF")
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                exported = list(csv.reader(stream))
            assert exported[0] == ["温度", "响应"], exported
            assert [[float(value) for value in row] for row in exported[1:]] == list(map(list, zip(*series)))
            blank = out / "空白值.csv"
            await call("export_worksheet", book_name=source_book, sheet_name=other["sheet"], file_path=str(blank))
            with blank.open(encoding="utf-8-sig", newline="") as stream:
                blanks = list(csv.reader(stream))
            assert blanks[0] == ["另一列", "含空白"] and blanks[1][1] == ""
            before = identity(csv_path)
            await denied(call, "already exists", "export_worksheet", book_name=source_book,
                         sheet_name=other["sheet"], file_path=str(csv_path))
            assert identity(csv_path) == before

            task = {"graph_name": "BasicGraph", "data_book": source_book, "data_sheet": source_sheet,
                    "x_col": 1, "y_col": 2, "plot_type": "scatter"}
            if verify_preflight:
                await denied(call, "x_col", "batch_create_graphs",
                             tasks=[task, {**task, "graph_name": "InvalidGraph", "x_col": 0}])
                state = await call("list_worksheets")
                assert state["graphs"] == [], state
            actual = await call("create_graph", **task)
            graph = actual["name"]
            template = out / "通用样式.otpu"
            await call("save_graph_template", graph_name=graph, file_path=str(template))
            template_before = identity(template)
            await denied(call, "already exists", "save_graph_template", graph_name=graph, file_path=str(template))
            assert identity(template) == template_before
            templated = await call("create_graph", **{**task, "graph_name": "UsingTemplate", "template": str(template)})
            assert templated["name"] != graph
            png = out / "基础散点.png"
            await call("export_graph", graph_name=graph, file_path=str(png), width=900)
            with Image.open(png) as image:
                assert image.width == 900
                image.verify()
            before = identity(png)
            await denied(call, "already exists", "export_graph", graph_name=templated["name"], file_path=str(png))
            assert identity(png) == before
            await call("export_graph", graph_name=graph, file_path=str(out / "基础散点.pdf"), format="pdf")

            matrix = await call("create_matrix", book_name="Grid", rows=2, cols=4)
            name = matrix["name"]
            empty = await call("get_matrix_data", book_name=name)
            assert empty["rows"] == [[None] * 4, [None] * 4], empty
            await call("set_matrix_data", book_name=name, data=json.dumps(grid))
            dims = (await call("run_labtalk", window=name, script="opmR=wks.nrows; opmC=wks.ncols;",
                               capture=["opmR", "opmC"]))["values"]
            assert dims == {"opmR": 2, "opmC": 4}, dims
            assert (await call("get_matrix_data", book_name=name))["rows"] == grid
            await denied(call, "row 2, column 2", "set_matrix_data", book_name=name, data="[[1,2],[3,true]]")
            assert (await call("get_matrix_data", book_name=name))["rows"] == grid

            project = out / "基础功能验证.opju"
            await call("save_project", file_path=str(project))
            await call("save_project")  # saves to the verified remembered file
            await call("new_project", replace_current=True)
            await call("load_project", file_path=str(project), replace_current=True)
            assert (await call("get_matrix_data", book_name=name))["rows"] == grid
            assert (await call("get_worksheet_data", book_name=source_book, sheet_name=source_sheet))["columns"] == series
            report["project"] = str(project)
            release = await call("release_origin_session")
            assert release["origin_exited"], release
        report["status"] = "passed"
    except BaseException as exc:
        report["status"] = "failed"
        report["error"] = repr(exc)
        raise
    finally:
        write_json(out / "verification.json", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--plugin", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--backend", choices=["originpro", "com"], default="originpro")
    p.add_argument("--verify-preflight", action="store_true")
    a = p.parse_args()
    asyncio.run(main(a.plugin.resolve(), a.out.resolve(), a.backend, a.verify_preflight))

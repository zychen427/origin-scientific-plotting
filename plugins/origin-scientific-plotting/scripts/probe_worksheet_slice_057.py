"""Test bounded worksheet reads and legend sources on the current installed version."""
import argparse
import asyncio
import json
from pathlib import Path

from verify_055 import connection, write_json


async def main(plugin, out, backend, expect):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend, "probes": {}}
    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            await call("create_worksheet", book_name="Probe", sheet_name="Data")
            await call("set_worksheet_data", book_name="Probe", sheet_name="Data",
                       columns=json.dumps([[11,12,13,14], [21,None,23,24], [31,32,33,34], [41,42,43,44]]))
            for name, cols, start, stop in (("sparse", [4, 2], 2, 4), ("square", [3, 2], 2, 3),
                                            ("rectangular", [2, 3], 1, 4), ("one_cell", [2], 2, 2)):
                try:
                    result = await call("worksheet_slice", book_name="Probe", sheet_name="Data",
                                        columns=cols, start_row=start, end_row=stop)
                    report["probes"][name] = result
                except RuntimeError as exc:
                    report["probes"][name] = str(exc)
            await call("create_worksheet", book_name="Probe", sheet_name="Mixed")
            multiple_holes = [[1, None, 3, None, 5], [11, 12, 13, 14, 15]]
            try:
                await call("set_worksheet_data", book_name="Probe", sheet_name="Mixed",
                           columns=json.dumps(multiple_holes))
                report["multiple_holes_write"] = "passed"
            except RuntimeError as exc:
                report["multiple_holes_write"] = str(exc)
            report["multiple_holes_readback"] = (await call(
                "get_worksheet_data", book_name="Probe", sheet_name="Mixed"))["columns"]
            await call("create_graph", graph_name="ProbeGraph", data_book="Probe", data_sheet="Data",
                       x_col=3,y_col=1,plot_type="scatter")
            report["binding"] = await call("inspect_graph_layers", graph_name="ProbeGraph")
            if expect:
                correct = {
                    "sparse": [[42,43,44],[None,23,24]],
                    "square": [[32,33],[None,23]],
                    "rectangular": [[21,None,23,24],[31,32,33,34]],
                    "one_cell": [[None]],
                }
                for key, values in correct.items():
                    assert report["probes"][key]["data"] == values, report["probes"][key]
                assert report["multiple_holes_write"] == "passed", report["multiple_holes_write"]
                assert report["multiple_holes_readback"] == multiple_holes
                report["status"] = "passed"
            await call("save_project_checkpoint", file_path=str(out / "probe.opju"))
            report["release"] = await call("release_origin_session")
    finally:
        write_json(out / "result.json", report)


if __name__ == "__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("plugin",type=Path)
    ap.add_argument("output",type=Path)
    ap.add_argument("--backend", default="originpro")
    ap.add_argument("--expect",action="store_true")
    a=ap.parse_args()
    asyncio.run(main(a.plugin.resolve(),a.output.resolve(),a.backend,a.expect))

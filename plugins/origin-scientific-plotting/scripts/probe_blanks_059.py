"""Check worksheet access beyond the last populated row and blank-only columns."""
import argparse
import asyncio
from pathlib import Path

from verify_055 import connection, write_json
from verify_056 import denied


async def main(plugin, out, backend, expect):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}

    async def record(call, key, tool, **kwargs):
        try:
            report[key] = await call(tool, **kwargs)
        except RuntimeError as exc:
            report[key] = {"error": str(exc)}

    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            created = await call("create_worksheet", book_name="BlankProbe", sheet_name="Data")
            common = {"book_name": created["name"], "sheet_name": created["sheet"]}
            await record(call, "new_empty_selection", "worksheet_slice", **common, columns=[2,1], start_row=1, end_row=3)
            await record(call, "write_only_missing", "set_worksheet_data", **common, columns="[[null,null,null]]")
            await record(call, "write_mixed", "set_worksheet_data", **common, columns="[[1,2,3],[5,null,null]]")
            await record(call, "empty_tail", "worksheet_slice", **common, columns=[2,1], start_row=2, end_row=6)
            if expect:
                assert report["new_empty_selection"]["data"] == [[None]*3,[None]*3], report
                assert "readback verified" in report["write_only_missing"], report
                assert "readback verified" in report["write_mixed"], report
                assert report["empty_tail"]["data"] == [[None]*5,[2,3,None,None,None]], report
                await call("create_worksheet", book_name="ExportData", sheet_name="Data")
                await call("set_worksheet_data", book_name="ExportData", sheet_name="Data",
                           columns="[[1,2,3],[2,4,6]]")
                for graph in ("First", "Second"):
                    await call("create_graph", graph_name=graph, data_book="ExportData", data_sheet="Data",
                               x_col=1, y_col=2)
                folder = out / "conflict"
                folder.mkdir()
                conflict = folder / "Second.png"
                conflict.write_bytes(b"keep this file")
                await denied(call, "Second.png", "batch_export_checked", graphs=["First","Second"],
                             output_dir=str(folder), formats=["png"])
                await denied(call, "Second.png", "export_all_graphs", output_dir=str(folder))
                assert conflict.read_bytes() == b"keep this file" and not (folder / "First.png").exists()
                await denied(call, "Missing", "batch_export_checked", graphs=["First","Missing"],
                             output_dir=str(out / "absent"), formats=["png"])
                await denied(call, "duplicate", "batch_export_checked", graphs=["First","first"],
                             output_dir=str(out / "duplicate"), formats=["png"])
                batch = await call("batch_export_checked", graphs=["First","Second"],
                                   output_dir=str(out / "exports"), formats=["png","pdf"], width=900)
                assert batch["status"] == "success" and batch["succeeded"] == 4, batch
                report["batch_exports"] = batch["succeeded"]
                report["status"] = "passed"
            await call("save_project_checkpoint", file_path=str(out / "blanks.opju"))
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

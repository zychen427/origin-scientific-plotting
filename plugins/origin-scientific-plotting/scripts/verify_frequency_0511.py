"""Confirm frequency counts preserve existing worksheets and return verified bin totals."""
import argparse
import asyncio
from pathlib import Path

from verify_055 import connection, write_json
from verify_056 import denied


async def main(plugin, out, backend):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}
    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            await call("create_worksheet", book_name="CountData", sheet_name="Data")
            await call("set_worksheet_data", book_name="CountData", sheet_name="Data",
                       columns="[[0.5,1,1.5,2,null,3,4.5]]")
            await call("create_worksheet", book_name="CountData", sheet_name="FreqCount")
            marker = [[999, -999], [1, 2]]
            await call("set_worksheet_data", book_name="CountData", sheet_name="FreqCount",
                       columns="[[999,-999],[1,2]]")
            kwargs = {"data_book":"CountData", "data_sheet":"Data", "op":"frequency",
                      "col":1, "bin_min":1, "bin_max":4, "bin_size":1}
            await denied(call, "greater", "stats", **{**kwargs, "bin_max":0})
            first = await call("stats", **kwargs)
            second = await call("stats", **kwargs)
            assert first["sheet"] != second["sheet"] and first["sheet"] != "[CountData]FreqCount"
            assert first["bins"] == second["bins"], (first, second)
            assert first["bins"][-1]["cumulative"] == sum(item["count"] for item in first["bins"]) == 6, first
            existing = await call("get_worksheet_data", book_name="CountData", sheet_name="FreqCount")
            assert existing["columns"] == marker, existing
            project = out / "频数统计验证.opju"
            await call("save_project", file_path=str(project))
            await call("load_project", file_path=str(project), replace_current=True)
            assert (await call("get_worksheet_data", book_name="CountData", sheet_name="FreqCount")) == existing
            report["frequency_sheets"] = [first["sheet"], second["sheet"]]
            report["bins"] = first["bins"]
            report["release"] = await call("release_origin_session")
            assert report["release"]["origin_exited"]
        report["status"] = "passed"
    except BaseException as exc:
        report["status"]="failed"
        report["error"]=repr(exc)
        raise
    finally:
        write_json(out/"verification.json",report)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("out",type=Path)
    p.add_argument("--plugin",type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument("--backend",default="originpro")
    a=p.parse_args()
    asyncio.run(main(a.plugin.resolve(),a.out.resolve(),a.backend))

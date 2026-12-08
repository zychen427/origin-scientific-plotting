"""Check native peak detection while preserving all source columns and labels."""
import argparse
import asyncio
import json
from pathlib import Path

from verify_055 import connection, write_json


async def main(plugin, out, backend):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}
    source = [list(range(11)), [0,1,2,4,7,10,7,4,2,1,0], [999]*11, [-999]*11, [777]*11]
    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            book, sheet = "PeaksData", "Input"
            await call("create_worksheet", book_name=book, sheet_name=sheet)
            await call("set_worksheet_data", book_name=book, sheet_name=sheet, columns=json.dumps(source),
                       column_names="X,Y,Peak X,Peak Y,Center Peaks Indices QC")
            await call("create_worksheet", book_name=book, sheet_name="Peaks")
            await call("set_worksheet_data", book_name=book, sheet_name="Peaks", columns="[[88,99]]")
            results = [await call("transform", data_book=book, data_sheet=sheet, x_col=1, y_col=2,
                                  method="find_peaks", local_points=2) for _ in range(2)]
            assert results[0]["sheet"] != results[1]["sheet"], results
            assert all(result["peaks"] == [{"x":5,"y":10}] for result in results), results
            current = await call("get_worksheet_data", book_name=book, sheet_name=sheet)
            assert current["columns"] == source, current
            reserved = await call("get_worksheet_data", book_name=book, sheet_name="Peaks")
            assert reserved["columns"][0] == [88,99], reserved
            path = out / "寻峰验证.opju"
            await call("save_project", file_path=str(path))
            await call("load_project", file_path=str(path), replace_current=True)
            assert (await call("get_worksheet_data", book_name=book, sheet_name=sheet)) == current
            labels = (await call("run_labtalk", window=book,
                script=('page.active$="Input"; opmLabel3$=wks.col3.lname$; '
                        'opmLabel4$=wks.col4.lname$; opmLabel5$=wks.col5.lname$;'),
                capture=["opmLabel3$","opmLabel4$","opmLabel5$"]))["values"]
            assert list(labels.values()) == ["Peak X","Peak Y","Center Peaks Indices QC"], labels
            report["results"] = results
            report["labels"] = labels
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

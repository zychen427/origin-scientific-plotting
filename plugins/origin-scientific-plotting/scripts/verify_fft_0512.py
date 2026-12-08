"""Verify the selected sampling clock and preservation of an existing FFT result sheet."""
import argparse
import asyncio
import json
import math
from pathlib import Path

from verify_055 import connection, write_json
from verify_056 import denied


async def main(plugin, out, backend):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}
    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            x = [i * 0.5 for i in range(64)]
            y = [math.sin(2 * math.pi * 0.25 * v) for v in x]
            curves = [list(range(64)), y, x]
            book = "Sampled"
            await call("create_worksheet", book_name=book, sheet_name="Data")
            await call("set_worksheet_data", book_name=book, sheet_name="Data", columns=json.dumps(curves))
            await call("create_worksheet", book_name=book, sheet_name="FFTResult")
            await call("set_worksheet_data", book_name=book, sheet_name="FFTResult", columns="[[999,998]]")
            try:
                result = await call("transform", data_book=book, data_sheet="Data", x_col=3, y_col=2, method="fft")
            except RuntimeError:
                report["sheets"] = await call("list_worksheets")
                keys = [f"opmFFTLabel{i}$" for i in range(1, 12)]
                script = 'page.active$="FFTResult2"; ' + " ".join(
                    f"{key}=wks.col{i}.lname$;" for i, key in enumerate(keys, 1))
                report["labels"] = await call("run_labtalk", window=book, script=script, capture=keys)
                raise
            assert result["spectrum_sheet"] == "[Sampled]FFTResult2", result
            assert math.isclose(result["dominant_frequency"], 0.25, rel_tol=1e-12), result
            assert (await call("get_worksheet_data", book_name=book, sheet_name="FFTResult"))["columns"][0] == [999,998]
            unchanged = await call("get_worksheet_data", book_name=book, sheet_name="Data")
            assert unchanged["columns"] == curves, unchanged
            await call("create_worksheet", book_name=book, sheet_name="Irregular")
            await call("set_worksheet_data", book_name=book, sheet_name="Irregular",
                       columns="[[0,0.5,1.1,1.5],[0,1,0,-1]]")
            await denied(call, "equally spaced", "transform", data_book=book, data_sheet="Irregular",
                         x_col=1, y_col=2, method="fft")
            await call("save_project_checkpoint", file_path=str(out / "fft.opju"))
            report["result"] = result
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

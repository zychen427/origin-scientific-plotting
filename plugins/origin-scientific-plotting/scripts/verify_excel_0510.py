"""Verify exact preview and native import for a dimensionless streaming XLSX."""
import argparse
import asyncio
from pathlib import Path

from openpyxl import Workbook
from verify_055 import connection, digest, write_json
from verify_056 import denied


async def main(plugin, out, backend):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}
    data = out / "流式来源.xlsx"
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Data")
    sheet.append([1, 2, 3])
    sheet.append([4, None, 6])
    book.save(data)
    original = digest(data)
    formula = out / "公式.xlsx"
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Data")
    sheet.append(["=1+1"])
    book.save(formula)
    lock = out / "daemon/daemon.json"
    try:
        async with connection(plugin, lock, report, backend=backend) as call:
            source = {"file_path": str(data), "sheet": "Data", "cell_range": "A1:C2"}
            preview = await call("preview_excel_range", **source)
            assert preview["rows"] == 2 and preview["missing_per_column"] == [0, 1, 0]
            assert preview["first_rows"] == [[1, 2, 3], [4, None, 6]]
            await denied(call, "used range", "preview_excel_range", **{**source, "cell_range":"A1:C3"})
            await denied(call, "formulas and text", "preview_excel_range", file_path=str(formula),
                         sheet="Data", cell_range="A1:A1")
            assert not lock.exists()
            imported = await call("import_excel_range", **source, book_name="StreamData")
            assert imported["verified"]
            read = await call("get_worksheet_data", book_name=imported["name"], sheet_name=imported["sheet"])
            assert read["columns"] == [[1,4],[2,None],[3,6]]
            await denied(call, "already exists", "import_excel_range", **source,
                         book_name=imported["name"].lower())
            target = out / "流式 Excel 数据.opju"
            await call("save_project", file_path=str(target))
            await call("load_project", file_path=str(target), replace_current=True)
            checked = await call("get_worksheet_data", book_name=imported["name"], sheet_name=imported["sheet"])
            assert checked == read
            report["release"] = await call("release_origin_session")
            assert report["release"]["origin_exited"] and digest(data) == original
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
    p.add_argument("--backend", default="originpro")
    a = p.parse_args()
    asyncio.run(main(a.plugin.resolve(), a.out.resolve(), a.backend))

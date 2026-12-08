"""Isolated native Excel import timing with separately measured JSON overhead."""
import argparse
import asyncio
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
import tracemalloc

from verify_055 import connection, write_json


def measure_json(columns):
    def write_roundtrip():
        prepared = json.loads(json.dumps(columns, allow_nan=False))
        del prepared

    def read_roundtrip():
        returned = json.loads(json.dumps({"columns": columns}))
        del returned

    observations = []
    for _ in range(5):
        started = perf_counter()
        write_roundtrip()
        read_roundtrip()
        observations.append(perf_counter() - started)
    tracemalloc.start()
    write_roundtrip()
    read_roundtrip()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {"seconds": observations, "median_s": median(observations), "peak_mib": peak / 2**20}


async def main(output, plugin):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    output.mkdir(parents=True)
    sys.path.insert(0, str(plugin / "server/src"))
    from origin_pro_mcp.tools.precise_excel import _read_excel
    report = {"calls": [], "measurements": []}
    try:
        async with connection(plugin, output / "daemon/daemon.json", report) as call:
            await call("diagnose_origin_runtime")
            for count in (100_000, 1_000_000):
                cols = 10
                rows = count // cols
                file = output / f"data-{count}.xlsx"
                workbook = Workbook()
                sheet = workbook.active
                sheet.title = "Data"
                for i in range(rows):
                    sheet.append([i + (col + 1) / 11 for col in range(cols)])
                workbook.save(file)
                workbook.close()
                del workbook, sheet
                cell_range = f"A1:{get_column_letter(cols)}{rows}"
                start = perf_counter()
                selection = _read_excel(str(file), "Data", cell_range)
                excel_s = perf_counter() - start
                conversion = measure_json(selection)
                del selection
                import_s = []
                for repeat in range(3):
                    start = perf_counter()
                    response = await call("import_excel_range", file_path=str(file), sheet="Data",
                                          cell_range=cell_range, book_name=f"Data{count}R{repeat}")
                    import_s.append(perf_counter() - start)
                    assert response["verified"]
                report["measurements"].append({
                    "cells": count, "excel_parse_s": excel_s,
                    "json_roundtrip": conversion, "native_import_s": import_s,
                    "native_import_median_s": median(import_s),
                })
                write_json(output / "timing.json", report)
                print(count, report["measurements"][-1], flush=True)
            await call("save_project_checkpoint", file_path=str(output / "verified-excel.opju"))
            release = await call("release_origin_session")
            assert release["origin_exited"], release
            report["status"] = "passed"
    finally:
        write_json(output / "timing.json", report)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("output", type=Path)
    ap.add_argument("--plugin", type=Path, required=True)
    args = ap.parse_args()
    asyncio.run(main(args.output.resolve(), args.plugin.resolve()))

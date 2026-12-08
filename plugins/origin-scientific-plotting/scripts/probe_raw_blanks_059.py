"""Record the raw backend shapes of valid empty worksheet requests."""
import argparse
import json
from pathlib import Path
import sys
import time

import pythoncom


def main(plugin, out, com):
    sys.path.insert(0, str(plugin / "server/src"))
    from origin_pro_mcp.daemon import _origin_process_pids, _real_origin_factory, _real_origin_get_pid
    from origin_pro_mcp.existing_origin import _process_identity
    from origin_pro_mcp.originpro_native import create_owned_origin

    out.mkdir(parents=True)
    report = {}
    pythoncom.CoInitialize()
    origin = identity = None
    try:
        origin = _real_origin_factory() if com else create_owned_origin()
        pid = _real_origin_get_pid(origin)
        identity = _process_identity(pid)
        if com:
            name = origin.CreatePage(2, "BlankRaw", "Origin")
            target = f"[{name}]Sheet1"
        else:
            sheet = origin.api.new_sheet("w", "BlankRaw")
            target = f"[{sheet.get_book().name}]{sheet.name}"
        worksheet = origin.FindWorksheet(target)
        def column_values(index, first, last):
            column = worksheet.Columns.Item(index)
            return repr(column.GetData(9999, first, last))
        report["blank_column_range"] = column_values(0, 0, 2)
        report["blank_column_all"] = column_values(0, 0, -1)
        report["blank_two_columns"] = repr(origin.GetWorksheet(target, 0, 0, 2, 1))
        report["blank_one_column"] = repr(origin.GetWorksheet(target, 0, 0, 2, 0))
        assert origin.PutWorksheet(target, [1.0, 2.0, 3.0], 0, 0)
        assert origin.PutWorksheet(target, [5.0], 0, 1)
        report["partially_blank_tail"] = repr(origin.GetWorksheet(target, 1, 0, 5, 1))
        report["column_1_after_full"] = column_values(0, 0, -1)
        report["column_1_tail"] = column_values(0, 1, 5)
        report["column_2_after_full"] = column_values(1, 0, -1)
        report["column_2_tail"] = column_values(1, 1, 5)
        report["entirely_blank_tail"] = repr(origin.GetWorksheet(target, 4, 0, 5, 1))
        report["sparse_column_empty_at_start"] = repr(origin.GetWorksheet(target, 1, 1, 5, 1))
        assert origin.Save(str(out / "raw-blank.opju"))
    finally:
        if identity and _process_identity(pid) == identity:
            origin.Exit() if com else origin.api.exit()
            for _ in range(40):
                if pid not in _origin_process_pids():
                    report["origin_exited"] = True
                    break
                time.sleep(0.25)
        pythoncom.CoUninitialize()
        (out / "raw.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps(report,indent=2))


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("plugin",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--com",action="store_true")
    a=p.parse_args()
    main(a.plugin.resolve(),a.out.resolve(),a.com)

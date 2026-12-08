"""Inspect raw Origin matrix values using a newly verified Origin process."""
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
    from origin_pro_mcp.origin_connection import clear_session_origin, set_session_origin
    from origin_pro_mcp.originpro_native import create_owned_origin
    from origin_pro_mcp.tools import matrix
    out.mkdir(parents=True)
    report = {}
    pythoncom.CoInitialize()
    app = identity = None
    try:
        app = _real_origin_factory() if com else create_owned_origin()
        pid = _real_origin_get_pid(app)
        identity = _process_identity(pid)
        set_session_origin(app)
        reported = json.loads(matrix.create_matrix("TestNumeric", 2, 4))
        name = reported["name"]
        target = f"[{name}]MSheet1"
        def native_shape():
            result = {key: app.LTVar(key) for key in ["wks.nrows", "wks.ncols"]}
            if com:
                sheet = app.FindMatrixSheet(target)
                result["matrix_object_shape"] = [sheet.Rows, sheet.Cols]
            else:
                sheet = app.api.find_sheet("m", target)
                if sheet is not None:
                    values = sheet.obj.MatrixObjects(0).GetData()
                    result["matrix_object_data"] = repr(values)
            return result

        report["fresh_shape"] = native_shape()
        report["fresh_raw"] = repr(app.GetMatrix(target))
        data = [[0.0, 1e120, -1e121, None], [1e150, 1e308, -1e308, 2.0]]
        matrix.set_matrix_data(name, json.dumps(data))
        report["shape_after_write"] = native_shape()
        report["raw"] = repr(app.GetMatrix(target))
        report["tool"] = json.loads(matrix.get_matrix_data(name))
        saved = out / "matrix 基础 probe.opju"
        assert app.Save(str(saved))
        report["saved_name_and_folder"] = [app.LTStr("%G"), app.LTStr("%X")]
        app.NewProject()
        report["new_name_and_folder"] = [app.LTStr("%G"), app.LTStr("%X")]
        assert app.Load(str(saved))
        report["loaded_name_and_folder"] = [app.LTStr("%G"), app.LTStr("%X")]
    finally:
        if identity and _process_identity(pid) == identity:
            app.Exit() if com else app.api.exit()
            for _ in range(40):
                if pid not in _origin_process_pids():
                    report["origin_exited"] = True
                    break
                time.sleep(0.25)
        clear_session_origin()
        pythoncom.CoUninitialize()
        (out / "result.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps(report,indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("plugin",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--com", action="store_true")
    a = p.parse_args()
    main(a.plugin.resolve(),a.out.resolve(),a.com)

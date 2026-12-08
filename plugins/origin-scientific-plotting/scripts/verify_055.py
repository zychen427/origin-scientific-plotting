"""Native regression checks for spectrum checkpointing, plots, fonts and worksheets."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
from time import perf_counter

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


@asynccontextmanager
async def connection(plugin, lock, report, backend=None):
    config = next(iter(json.loads((plugin / "mcp.json").read_text(encoding="utf-8"))["mcpServers"].values()))
    env = {**os.environ, **config["env"], "ORIGIN_PRO_MCP_LOCKFILE": str(lock)}
    if backend:
        env["ORIGIN_PRO_MCP_BACKEND"] = backend
    params = StdioServerParameters(command=sys.executable, args=["-B", str(plugin / "server/launch.py")],
                                   cwd=str(plugin), env=env)
    lock.parent.mkdir(parents=True, exist_ok=True)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=360)) as session:
            initialized = await session.initialize()
            report["server_version"] = initialized.serverInfo.version

            async def call(tool, **args):
                started = perf_counter()
                result = await session.call_tool(tool, args)
                msg = "\n".join(part.text for part in result.content if getattr(part, "type", "") == "text")
                report["calls"].append({"tool": tool, "error": result.isError,
                                        "seconds": round(perf_counter() - started, 4), "result": msg})
                if result.isError:
                    raise RuntimeError(f"{tool}: {msg}")
                try:
                    return json.JSONDecoder().raw_decode(msg.lstrip())[0]
                except ValueError:
                    return msg

            try:
                yield call
            except Exception:
                if lock.exists():
                    try:
                        await call("save_project_checkpoint", file_path=str(lock.parent / "failed-fixture.opju"))
                        await call("release_origin_session")
                    except Exception as cleanup_error:
                        report["cleanup_error"] = str(cleanup_error)
                raise


async def option_check(call, graph, script, fields):
    values = (await call("run_labtalk", window=graph, script=script, capture=fields))["values"]
    assert all(isinstance(values[name], (int, float)) for name in fields), values
    return values


async def main(plugin, out, template, skip_pure):
    out.mkdir(parents=True, exist_ok=False)
    report = {"calls": [], "plugin": str(plugin)}
    source = out / "data.csv"
    source.write_text("m/z,I,m/z,I\n100,1,100,1\n101,3,101,4\n102,2,102,3\n103,9,103,6\n",
                      encoding="utf-8")
    source_digest = digest(source)
    manifest = out / "manifest.json"
    job = {"source": str(source), "start_row": 2,
           "groups": [{"mz_col": 1, "intensity_col": 2, "label": "样品 A"},
                      {"mz_col": 3, "intensity_col": 4, "label": "样品 B"}],
           "plot": "sticks", "formats": ["png"], "width": 1100,
           "panel": {"rows": 1, "columns": 2, "share_x": True, "share_y": True},
           "output_dir": "unthemed"}
    write_json(manifest, job)
    lock = out / "daemon/daemon.json"
    try:
        async with connection(plugin, lock, report) as call:
            if not skip_pure:
                plan = await call("plan_spectrum_batch", manifest_path=str(manifest))
                assert plan["status"] == "validated"
                expected = await call("prepare_spectrum_peaks", mz=[100, 101], intensity=[1, 2])
                assert len(expected["peaks"]) == 2, expected
                workflow = out / "workflow.json"
                write_json(workflow, {"schema": 1, "description": "Synthetic output", "style": None, "tasks": [
                    {"graph_name": "Synthetic", "data_book": "Book1", "data_sheet": "Sheet1",
                     "x_col": 1, "y_col": 2},
                ]})
                await call("read_workflow_template", file_path=str(workflow))
                from openpyxl import Workbook
                file = out / "excel.xlsx"
                book = Workbook()
                book.active.append([1, 2])
                book.active.append([3, 4])
                book.save(file)
                summary = await call("preview_excel_range", file_path=str(file), sheet="Sheet", cell_range="A1:B2")
                assert summary["rows"] == 2 and not lock.exists()
                report["pure_tools_did_not_start_daemon"] = True

                imported = await call("import_excel_range", file_path=str(file), sheet="Sheet",
                                      cell_range="A1:B2", book_name="ExcelNumeric")
                assert imported["verified"]
                book.active["B2"] = None
                book.save(file)
                imported = await call("import_excel_range", file_path=str(file), sheet="Sheet",
                                      cell_range="A1:B2", book_name="ExcelWithBlank")
                assert imported["verified"]
                readback = await call("get_worksheet_data", book_name=imported["name"], sheet_name=imported["sheet"])
                assert readback["columns"] == [[1, 3], [2, None]], readback
                await call("new_project", replace_current=True)

            result = await call("run_spectrum_batch", manifest_path=str(manifest))
            assert result["reopened_and_verified"]
            state_file = out / "unthemed/batch.json"
            state = json.loads(state_file.read_text(encoding="utf-8"))
            assert state["status"] == "complete" and len(state["groups"]) == 2
            panel = state["panel"]["graph"]
            g = state["groups"][0]["graph"]
            vals = await option_check(call, g, "opmLegend=legend.show;", ["opmLegend"])
            assert vals["opmLegend"] == 0, vals
            sample = await call("inspect_text_annotation", graph_name=g, name="mcpSample")
            assert set(sample["fonts"]) == {"SimSun", "Times New Roman"}
            binding = await call("inspect_plot_bindings", graph_name=panel)
            assert binding["all_verified"] and len(binding["layers"]) == 2
            await call("run_labtalk", window=panel, script=(
                r'page.active=2; label -p 8 10 -n Mixed placeholder; '
                r'Mixed.text$="Sample \f:Arial(ISO) 测量 42 NO\-(3)"; Mixed.fsize=16;'
            ))
            measure = "page.active=2; opmX=Mixed.left; opmY=Mixed.top;"
            original = await option_check(call, panel, measure, ["opmX", "opmY"])
            annotation = await call("style_text_annotation", graph_name=panel, name="Mixed", layer=2)
            second = await call("style_text_annotation", graph_name=panel, name="Mixed", layer=2)
            assert annotation == second
            assert set(annotation["fonts"]) == {"SimSun", "Times New Roman", "Arial"}, annotation
            assert annotation["font_size"] == 16 and r"NO\-(3)" in annotation["text"], annotation
            assert original == await option_check(call, panel, measure, ["opmX", "opmY"])
            native = out / "mixed-annotation.opju"
            await call("save_project_checkpoint", file_path=str(native))
            await call("load_project", file_path=str(native), replace_current=True)
            after = await call("inspect_text_annotation", graph_name=panel, name="Mixed", layer=2)
            assert after["text"] == annotation["text"] and after["font_size"] == 16
            assert await option_check(call, panel, measure, ["opmX", "opmY"]) == original
            await call("export_graph", graph_name=panel, file_path=str(out / "mixed-annotation.png"))
            await call("create_worksheet", book_name="Synthetic", sheet_name="Check")
            await call("set_worksheet_data", book_name="Synthetic", sheet_name="Check",
                       columns=json.dumps([[0, 1, -2], [1, 2, 3]]))
            await call("set_worksheet_data", book_name="Synthetic", sheet_name="Check",
                       columns=json.dumps([[0, 1, -2], [1, None, 3]]))
            values = await call("get_worksheet_data", book_name="Synthetic", sheet_name="Check")
            assert values["columns"] == [[0, 1, -2], [1, None, 3]], values
            ordinary = await call("create_graph", graph_name="Ordinary", data_book="Synthetic",
                                  data_sheet="Check", x_col=1, y_col=2)
            styled = await call("apply_publication_style", graph_name=ordinary["name"], x_label="X", y_label="Y")
            assert "borderless legend" in styled, styled
            await call("save_project_checkpoint", file_path=str(out / "worksheet-and-legend.opju"))
            report["annotation"] = after
            report["released_first"] = await call("release_origin_session")

        # Recreate the on-disk state of an interrupted final commit using actual Origin output.
        original_file = out / "unthemed/spectra.opju"
        report["pending_sha256"] = digest(original_file)
        before = original_file.stat().st_mtime_ns
        state["pending_project"] = {"file": "candidate-0123456789abcdef0123456789abcdef.opju",
                                    "sha256": report["pending_sha256"], "final": True,
                                    "groups": state["groups"], "panel": state["panel"]}
        state.update(groups=[], panel=None, project=None, final_project=False, status="stopped")
        write_json(state_file, state)
        kept = out / "unthemed" / f"{state['pending_project']['groups'][0]['graph']}.png"
        missing = out / "unthemed" / f"{state['pending_project']['groups'][1]['graph']}.png"
        kept_before = digest(kept), kept.stat().st_mtime_ns
        missing.rename(out / "original-export-kept.png")
        async with connection(plugin, lock, report) as call:
            result = await call("run_spectrum_batch", manifest_path=str(manifest), resume=True)
            assert result["reopened_and_verified"] and missing.is_file()
            assert (digest(kept), kept.stat().st_mtime_ns) == kept_before
            assert digest(original_file) == report["pending_sha256"] and original_file.stat().st_mtime_ns == before
            committed = json.loads(state_file.read_text(encoding="utf-8"))
            assert committed["status"] == "complete" and "pending_project" not in committed
            report["selective_resume"] = True
            if template:
                templated = out / "template.json"
                write_json(templated, {**job, "template": str(template), "output_dir": "themed"})
                result = await call("run_spectrum_batch", manifest_path=str(templated), replace_current=True)
                assert result["reopened_and_verified"]
                phase = await option_check(call, result["graphs"][0],
                                           "opmLegend=legend.show;", ["opmLegend"])
                assert phase["opmLegend"] == 0
            report["released_second"] = await call("release_origin_session")
        for key in ("released_first", "released_second"):
            assert report[key]["origin_exited"], report[key]
        for image_path in [out / "mixed-annotation.png", kept, missing]:
            with Image.open(image_path) as image:
                image.verify()
        assert digest(source) == source_digest
        report["status"] = "passed"
    except BaseException as exc:
        report["status"] = "failed"
        report["error"] = repr(exc)
        raise
    finally:
        write_json(out / "verification.json", report)


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("output", type=Path)
    arg.add_argument("--plugin", type=Path, default=Path(__file__).resolve().parents[1])
    arg.add_argument("--template", type=Path)
    arg.add_argument("--skip-pure", action="store_true")
    args = arg.parse_args()
    asyncio.run(main(args.plugin.resolve(), args.output.resolve(), args.template, args.skip_pure))

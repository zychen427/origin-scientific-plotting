"""Check legend point counting against a real Origin plot and its explicitly bound X column."""
import argparse
import asyncio
import json
from pathlib import Path

from verify_055 import connection, write_json


async def main(plugin, out, backend):
    out.mkdir(parents=True)
    report = {"calls": [], "backend": backend}
    try:
        async with connection(plugin, out / "daemon/daemon.json", report, backend=backend) as call:
            await call("create_worksheet", book_name="Ordinary", sheet_name="Values")
            await call("set_worksheet_data", book_name="Ordinary", sheet_name="Values",
                       columns=json.dumps([[100, 101, 102, 103, 104], [8.5, 8.5, 1.5, 1.5, 5.0],
                                           [8.5, 1.5, 8.5, 5.0, 1.5], [1, 1, 1, 1, 1]]))
            created = await call("create_graph", graph_name="RealXY", data_book="Ordinary",
                                 data_sheet="Values", x_col=3, y_col=2, y_error_col=4, plot_type="scatter")
            name = created["name"]
            code_file = plugin / "server/src/origin_pro_mcp/tools/plot_bindings.c"
            load = await call("run_labtalk", window=name, confirm=True,
                              script=f'debugLoad=run.LoadOC("{code_file}",0);', capture=["debugLoad"])
            assert load["values"]["debugLoad"] == 0, load
            report["native_count"] = (await call(
                "run_labtalk", window=name, confirm=True,
                script=f'opmLegendPoints$=""; run -oc opmLegendPoints("{name}",0,0,3,7,10,7,10,0,3);',
                capture=["opmLegendPoints$"]
            ))["values"]["opmLegendPoints$"]
            assert report["native_count"] == "1|1|1|0", report["native_count"]
            if backend == "originpro":
                observed = await call("inspect_plot_bindings", graph_name=name)
                assert observed["all_verified"] and observed["layers"][0]["plots"][0]["x"]["column"] == 3
            chosen = await call("set_legend", graph_name=name, position="bottom-left")
            assert "bottom-left" in chosen, chosen
            raw = await call("run_labtalk", window=name, confirm=True, script=(
                f'opmAxisExtent$=""; run -oc opmAxisExtent("{name}",0,0,1);'
            ), capture=["opmAxisExtent$"])
            assert [float(v) for v in raw["values"]["opmAxisExtent$"].split("|")] == [1.5, 8.5], raw
            scaled = await call("axis", graph_name=name, op="scale", axis="x", scale="log10", rescale=True)
            ranged = await call("run_labtalk", window=name,
                                script="opmFrom=layer.x.from; opmTo=layer.x.to;",
                                capture=["opmFrom", "opmTo"])
            assert ranged["values"] == {"opmFrom": 1.5, "opmTo": 8.5}, (scaled, ranged)
            await call("save_project_checkpoint", file_path=str(out / "legend.opju"))
            await call("export_graph", graph_name=name, file_path=str(out / "legend.png"), width=900)
            report["release"] = await call("release_origin_session")
            assert report["release"]["origin_exited"]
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
    p.add_argument("--backend", default="originpro")
    p.add_argument("--plugin", type=Path, default=Path(__file__).resolve().parents[1])
    a = p.parse_args()
    asyncio.run(main(a.plugin.resolve(), a.out.resolve(), a.backend))

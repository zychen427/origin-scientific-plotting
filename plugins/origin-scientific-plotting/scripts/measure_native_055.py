"""Measure isolated Origin batch calls on repeatable synthetic inputs."""
import argparse
import asyncio
import csv
from contextlib import AsyncExitStack
from pathlib import Path
from statistics import median
from time import perf_counter

from verify_055 import connection, write_json


def fixture(out, mode, points):
    count = 1 if mode == "cold" else 10
    source = out / "synthetic.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([name for i in range(count) for name in (f"mz{i}", f"intensity{i}")])
        for row in range(points):
            writer.writerow([value for i in range(count) for value in (100 + row / 100, (row + i) % 31)])
    return {
        "source": str(source), "start_row": 2, "plot": "sticks", "width": 1100, "formats": ["png"],
        "groups": [{"label": f"合成样品 {i + 1}", "mz_col": 2 * i + 1, "intensity_col": 2 * i + 2}
                   for i in range(count)],
    }


async def main(args):
    out = args.output.resolve()
    out.mkdir(parents=True)
    job = fixture(out, args.mode, args.points)
    if args.source is not None:
        job["source"] = str(args.source.resolve(strict=True))
    # For warm measurements compare two settings on the same installed build.
    # Cold measurements compare two builds at the same setting.
    warm = args.mode == "warm"
    scenarios = (("interval1", args.candidate, 1), ("interval5", args.candidate, 5)) if warm else (
        ("baseline", args.baseline, 1), ("candidate", args.candidate, 1))
    observations = {name: [] for name, _, _ in scenarios}
    report = {"mode": args.mode, "points_each": args.points, "groups": len(job["groups"]),
              "runs": observations, "protocol": "MCP stdio"}
    try:
        async with AsyncExitStack() as clients:
            if warm:
                diag = {"calls": []}
                call = await clients.enter_async_context(connection(
                    args.candidate, out / "daemon-warm/daemon.json", diag))
                await call("diagnose_origin_runtime")
                report["version"] = diag["server_version"]
            for repeat in range(args.trials):
                for name, plugin, cadence in scenarios[::(-1 if repeat % 2 else 1)]:
                    name_run = f"{name}-{repeat + 1:02d}"
                    manifest = out / f"{name_run}.json"
                    write_json(manifest, {**job, "output_dir": name_run, "checkpoint_every": cadence})
                    if warm:
                        start = perf_counter()
                        result = await call("run_spectrum_batch", manifest_path=str(manifest),
                                            replace_current=True, timeout=300)
                        seconds = perf_counter() - start
                    else:
                        diag = {"calls": []}
                        start = perf_counter()
                        async with connection(plugin, out / f"daemon-{name_run}/daemon.json", diag) as cold:
                            result = await cold("run_spectrum_batch", manifest_path=str(manifest), timeout=300)
                            seconds = perf_counter() - start
                            release = await cold("release_origin_session")
                            assert release["origin_exited"], release
                        report.setdefault("versions", {})[name] = diag["server_version"]
                    assert result["status"] == "complete" and result["reopened_and_verified"]
                    observations[name].append(round(seconds, 3))
                    write_json(out / "timing.json", report)
                    print(name_run, round(seconds, 3), flush=True)
            if warm:
                release = await call("release_origin_session")
                assert release["origin_exited"], release
            report["summary"] = {name: {"median": median(values), "min": min(values), "max": max(values)}
                                 for name, values in observations.items()}
            report["status"] = "passed"
    finally:
        write_json(out / "timing.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["cold", "warm"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--candidate", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--source", type=Path, help="Reuse the existing synthetic single-group CSV.")
    parser.add_argument("--points", type=int, default=10000)
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    if args.mode == "cold" and args.baseline is None:
        parser.error("--baseline is required for cold comparison")
    if args.source is not None and args.mode != "cold":
        parser.error("--source requires cold comparison mode")
    asyncio.run(main(args))

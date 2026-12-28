#!/usr/bin/env python3
"""Compare two completed netbench runs on a shared simulation timeline."""

import argparse
import json
from pathlib import Path
import sys
import tempfile

import netbench


def check_settings(before, after):
    for field in ("profile", "seed", "mode", "frame_ms", "frames", "warmup", "scenario",
                  "keyboard", "render", "via_host"):
        if before[field] != after[field]:
            raise ValueError(f"{field} differs: {before[field]} vs {after[field]}")
    if before.get("sweep_keys", False) != after.get("sweep_keys", False):
        raise ValueError("sweep_keys differs between runs")
    if before.get("uplink") != after.get("uplink"):
        raise ValueError("uplink differs between runs")
    if before.get("route_links", {}) != after.get("route_links", {}):
        raise ValueError("route_links differ between runs")
    if before["profile"] == "burst" and before.get("burst_ms", 6) != after.get("burst_ms", 6):
        raise ValueError("burst_ms differs between runs")
    if before["profile"] == "leave-input":
        def final_turn(run):
            return run.get("fault_control") == netbench.departure_tick(run["warmup"] + run["frames"], run["rate"])
        if final_turn(before) != final_turn(after):
            raise ValueError("departure timing differs, repeat the older run")
    if (before["profile"] in netbench.HOST_FAULTS and (before["via_host"] or before.get("direct_after"))
            and before.get("host_fault_clock") != after.get("host_fault_clock")):
        raise ValueError("forwarded fault timing differs, repeat the older run")
    for field in ("direct_after", "tcp_fallback", "server"):
        if before.get(field, 0) != after.get(field, 0):
            raise ValueError(f"{field} differs between runs")
    if before["peers"].keys() != after["peers"].keys():
        raise ValueError("the two runs have different peers")


def compare(before, after, out):
    runs = [json.loads((folder / "summary.json").read_text()) for folder in (before, after)]
    check_settings(*runs)
    roles = netbench.ROLES[:len(runs[0]["peers"])]
    if set(roles) != set(runs[0]["peers"]):
        raise ValueError("expected two game runs, got unexpected peer names")
    result = dict(runs[1], peers={}, uploads={}, comparison=[])
    first, last = result["warmup"], result["warmup"] + result["frames"]
    timelines = {}
    for folder, run, label in zip((before, after), runs, ("Before", "After")):
        traces = [netbench.read_trace((folder / (role + ".log")).read_text(errors="replace"))
                  for role in roles]
        starts = netbench.check_peers(traces, first, last, run.get("server", False))
        for role, trace in zip(roles, traces):
            name = f"{label} {role}"
            timelines[name] = []
            result["peers"][name] = netbench.summarize(trace, first, last, timelines[name], traces, starts)
            if run.get("uplink"):
                result["uploads"][name] = run["uploads"][role]
        result["comparison"].append(dict(label=label, rate=run["rate"], smoothing=run.get("smoothing"),
                                         packets=run["packets"], dropped=run["dropped"],
                                         departure_gap_ms=run.get("departure_gap_ms")))
    netbench.write_report(out, result, timelines)
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--out", type=Path, help="new directory for the comparison")
    args = parser.parse_args()
    try:
        if args.out:
            out = args.out.resolve()
            out.mkdir(parents=True)
        else:
            out = Path(tempfile.mkdtemp(prefix="lc-compare-")).resolve()
        result = compare(args.before, args.after, out)
    except (OSError, ValueError, KeyError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    print(out / "report.html")
    for role, stats in result["peers"].items():
        print(f"{role:15s}  P99 {stats['p99_ms']:6.2f} ms  max {stats['max_ms']:7.2f} ms  "
              f"hitches {stats['hitches']:4d}  P95 input {stats['input_p95_ms']} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())

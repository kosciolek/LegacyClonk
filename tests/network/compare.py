#!/usr/bin/env python3
"""Compare two netbench timelines or summarize several matched pairs of runs."""

import argparse
import json
from pathlib import Path
from statistics import mean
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
    if before.get("startup_loss") != after.get("startup_loss"):
        raise ValueError("startup_loss differs between runs")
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


def read_pair(before, after):
    runs = [json.loads((folder / "summary.json").read_text()) for folder in (before, after)]
    check_settings(*runs)
    roles = netbench.ROLES[:len(runs[0]["peers"])]
    if len(roles) < (3 if runs[0].get("server") else 2) or set(roles) != set(runs[0]["peers"]):
        raise ValueError("expected two game runs, got unexpected peer names")
    return runs


def match_metrics(run):
    # Keep server stalls visible without counting them as player stalls.
    peers = run["peers"].copy()
    server = peers.pop("Host") if run.get("server") else None
    timing = ("hitches", "hitch_excess_ms", "p99_ms", "max_ms", "step_lag_p95_ms")
    inputs = ("input_p95_ms", "input_remote_p95_ms", "input_draw_p95_ms", "input_move_p95_ms",
              "motion_gap_max_ms", "motion_jitter_p95_ms")
    result = {}
    for key in timing + inputs:
        values = [p.get(key) for p in peers.values()]
        if None not in values:
            result[key] = max(values)
    if server:
        result.update(("server_" + k, server[k]) for k in timing if server.get(k) is not None)
    for key in ("input_moves", "input_presses"):
        if all(p.get(key) is not None for p in peers.values()):
            result[key] = sum(p[key] for p in peers.values())
    for key in ("departure_gap_ms", "packets", "udp_payload_bytes"):
        if run.get(key) is not None:
            result[key] = run[key]
    if run.get("uploads"):
        result["queue_drops"] = sum(q["dropped"] for q in run["uploads"].values())
        if all("recovery_drops" in q for q in run["uploads"].values()):
            result["recovery_drops"] = sum(q["recovery_drops"] for q in run["uploads"].values())
    return result


def compare_pairs(pairs):
    # A different control rate between builds is fine. Keep each side
    # consistent across seeds and only compare metrics present throughout.
    seeds, rows, seen = [], [], set()
    for folders in pairs:
        runs = read_pair(*folders)
        if not rows:
            baseline = runs
        else:
            for first, run in zip(baseline, runs):
                check_settings(dict(first, seed=run["seed"]), run)
                for key in ("rate", "smoothing", "timing_log"):
                    if first.get(key) != run.get(key):
                        raise ValueError(f"{key} differs between repeats")
        for folder in folders:
            if folder.resolve() in seen:
                raise ValueError(f"duplicate run {folder}")
            seen.add(folder.resolve())
        seeds.append(runs[0]["seed"])
        rows.append([match_metrics(run) for run in runs])
    metrics = {}
    result = dict(seeds=seeds, metrics=metrics,
                  runs=[dict(before=before, after=after) for before, after in rows])
    common = set.intersection(*(set(row) for pair in rows for row in pair))
    counts = ("input_moves", "input_presses")
    if common.issuperset(counts):
        result["moves"] = [[sum(p[i][k] for p in rows) for k in counts] for i in range(2)]
    for key in rows[0][0]:
        if key in common and key not in counts:
            changes = [after[key] - before[key] for before, after in rows]
            metrics[key] = dict(before=mean(p[0][key] for p in rows), after=mean(p[1][key] for p in rows),
                                minimum=min(changes), maximum=max(changes),
                                lower=sum(x < 0 for x in changes), higher=sum(x > 0 for x in changes))
    return result


def compare(before, after, out):
    runs = read_pair(before, after)
    roles = netbench.ROLES[:len(runs[0]["peers"])]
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
    parser.add_argument("--repeat", nargs=2, type=Path, action="append", metavar=("BEFORE", "AFTER"),
                        help="include another pair and compare saved summaries across runs without plotting")
    parser.add_argument("--out", type=Path, help="new directory for the comparison")
    args = parser.parse_args()
    try:
        if args.out:
            out = args.out.resolve()
            out.mkdir(parents=True)
        else:
            out = Path(tempfile.mkdtemp(prefix="lc-compare-")).resolve()
        if args.repeat:
            result = compare_pairs([(args.before, args.after), *args.repeat])
            summary = out / "summary.json"
            summary.write_text(json.dumps(result, indent=2) + "\n")
            print(summary)
            print(f"{len(result['seeds'])} pairs, means and range of paired changes (after minus before)")
            print(f"{'Metric':28} {'Before':>10} {'After':>10} {'Min':>10} {'Max':>10}  Lower  Higher")
            for key, m in result["metrics"].items():
                print(f"{key:28} {m['before']:10.2f} {m['after']:10.2f} {m['minimum']:10.2f} "
                      f"{m['maximum']:10.2f} {m['lower']:6} {m['higher']:7}")
            if "moves" in result:
                print("Walking starts per press", " -> ".join(f"{n}/{t}" for n, t in result["moves"]))
            return 0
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

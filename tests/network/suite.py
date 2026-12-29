#!/usr/bin/env python3
"""Run the real multiplayer regression cases sequentially on a local game installation."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import compare

# Network options, P95 queued input budget, P95 SDL key-to-draw budget (ms).
DEFAULT_CASES = {
    "near": ("--link 50 6 0", 70, 84),
    "wan": ("--profile wan", 72, 98),
    "server": ("--server --profile wan", 76, 100),
    "server-relay": ("--server --profile wan --via-host", 135, 165),
    "jitter": ("--profile jitter", 125, 150),
    "loss": ("--profile loss", 125, 150),
    "direct": ("--profile wan --players 3", 76, 100),
    "relay": ("--profile wan --players 4 --via-host", 135, 165),
}
CASES = {
    **DEFAULT_CASES,
    "server-join": ("--server --link 70 0 0 --route Host Client2 260 0 0 --route Client Client2 25 0 0", 220, 235),
    "distant-server": ("--server --link 150 15 0 --route Client Client2 25 3 0 --max-input-remote-ms 110", 90, 100),
    "server-outage": ("--server --profile peer-outage", 150, 180),
    "group-outage": ("--players 4 --profile peer-outage", 150, 180),
    "two-outages": ("--server --players 4 --profile two-outages", 180, 210),
    "unequal-outage": ("--server --players 4 --profile peer-outage --route Host Client 210 14 0 "
                       "--route Host Client2 180 13 0 --route Client Client2 25 3 0", 330, 365),
    "server-upload": ("--server --profile peer-outage --uplink 128 100 --max-queue-drops 0", 180, 210),
    "startup-upload": ("--server --profile peer-outage --uplink 96 100 --startup-loss early "
                       "--max-recovery-drops 5", 225, 250),
    "group-upload": ("--server --players 4 --profile peer-outage --uplink 512 100 --max-queue-drops 0", 180, 210),
    "eight-upload": ("--server --players 8 --profile peer-outage --uplink 512 100 --max-recovery-drops 0", 210, 250),
    "distant-upload": ("--server --profile peer-outage --route Host Client 150 15 0 --route Host Client2 150 15 0 "
                       "--route Client Client2 25 3 0 --uplink 128 100 --max-queue-drops 0", 310, 340),
    "server-exit": ("--server --profile leave-input", 76, 100),
    "group-exit": ("--server --players 3 --profile leave", 76, 100),
}


def select_cases(names):
    return list(dict.fromkeys(names or DEFAULT_CASES))


def arguments(name, seed, sweep_keys, host_launcher=None):
    options, queued, drawn = CASES[name]
    # A single freeze can pass P99, hitch count and input latency.
    p99, gap, hitches = 38, 200, 2
    if name == "loss":
        p99, gap, hitches = 45, 500, 10
    elif name == "unequal-outage":
        # A stall on the short direct connection should not cost
        # two long round trips before even asking the server.
        p99, gap, hitches = 60, 550, 12
    elif "--profile peer-outage" in options or name == "two-outages":
        p99, gap, hitches = 50, 750, 8
    # A rejected direct callback can recover a few seconds into play.
    # Include the early turns that had to go through the distant host.
    frames, warmup = 530, 60
    if name == "server-join":
        frames, warmup = 200, 10
    elif name == "distant-server":
        # Give both players time to verify the server's early turns.
        warmup = 180
    elif name in ("distant-upload", "eight-upload", "two-outages", "unequal-outage", "startup-upload"):
        # Let the initial burst drain before testing the outage.
        frames, warmup = 720, 180
    args = ["--scenario", "track", "--frames", str(frames), "--warmup", str(warmup), "--seed", str(seed),
            "--max-p99-ms", str(p99), "--max-gap-ms", str(gap), "--max-hitches", str(hitches),
            *options.split()]
    if host_launcher and "--server" in args:
        args.extend(["--host-launcher", str(host_launcher)])
    if sweep_keys:
        return [*args, "--sweep-keys", "--max-input-draw-ms", str(drawn), "--min-motion-fps", "55",
                "--max-motion-gap-ms", str(gap)]
    return [*args, "--max-input-ms", str(queued)]


def worst(peers, server=False):
    result = {}
    for key in ("fps", "p99_ms", "max_ms", "hitches", "hitch_excess_ms", "input_p95_ms", "input_draw_p95_ms",
                "motion_gap_max_ms", "motion_jitter_p95_ms", "input_move_p95_ms", "input_remote_p95_ms",
                "step_lag_p95_ms"):
        values = [p[key] for role, p in peers.items()
                  if not (server and role == "Host" and key.startswith(("input_", "motion_")))]
        result[key] = None if None in values else (min if key == "fps" else max)(values)
    return result


def check_baseline(folder, seed, sweep_keys, cases=DEFAULT_CASES):
    for name in cases:
        try:
            baseline = json.loads((folder / name / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"--before requires a complete earlier suite ({name}, {exc})") from exc
        if baseline.get("seed") != seed:
            raise ValueError(f"{name} has a different --seed")
        if baseline.get("sweep_keys") != sweep_keys:
            raise ValueError(f"{name} has a different --sweep-keys setting")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="new directory for the suite and all individual reports")
    parser.add_argument("--before", type=Path, help="previous suite to compare with the current build")
    parser.add_argument("--seed", type=int, default=23)
    parser.add_argument("--sweep-keys", action="store_true", help="open game windows and measure SDL key latency")
    parser.add_argument("--launcher", type=Path, help="game launcher to pass to netbench")
    parser.add_argument("--host-launcher", type=Path, help="override the non-playing server binary")
    parser.add_argument("--case", choices=CASES, action="append",
                        help="run only this case, repeat to select several (default: eight gameplay cases)")
    args = parser.parse_args()
    cases = select_cases(args.case)
    for launcher in (args.launcher, args.host_launcher):
        if launcher and not launcher.is_file():
            parser.error(f"could not find launcher {launcher}")
    if args.before:
        try:
            check_baseline(args.before, args.seed, args.sweep_keys, cases)
        except ValueError as exc:
            parser.error(str(exc))
    if args.out:
        out = args.out.resolve()
        try:
            out.mkdir(parents=True)
        except OSError as exc:
            parser.error(str(exc))
    else:
        out = Path(tempfile.mkdtemp(prefix="lc-network-suite-"))
    print(f"Network regression reports in {out}", flush=True)
    results = {}
    for name in cases:
        folder = out / name
        command = [sys.executable, "-B", str(Path(__file__).with_name("netbench.py")), "--out", str(folder),
                   *arguments(name, args.seed, args.sweep_keys, args.host_launcher)]
        if args.launcher:
            command.extend(["--launcher", str(args.launcher)])
        process = subprocess.run(command, stdout=subprocess.DEVNULL)
        result = results[name] = {"passed": process.returncode == 0}
        try:
            report = json.loads((folder / "summary.json").read_text())
            result.update(worst(report["peers"], report["server"]))
            if "departure_gap_ms" in report:
                result["departure_gap_ms"] = report["departure_gap_ms"]
            if args.before:
                comparison = folder / "comparison"
                comparison.mkdir()
                compare.compare(args.before / name, folder, comparison)
            print(f"{name:12s}  {'PASS' if result['passed'] else 'FAIL'}  "
                  f"P99 step {result['p99_ms']} ms  max {result['max_ms']} ms  "
                  f"hitches {result['hitches']} ({result['hitch_excess_ms']} ms extra)  "
                  f"P95 step lag {result['step_lag_p95_ms']} ms  "
                  f"P95 input {result['input_p95_ms']} ms  remote {result['input_remote_p95_ms']} ms"
                  + (f"  P95 first draw {result['input_draw_p95_ms']} ms" if args.sweep_keys else "")
                  + (f"  P95 first pixel {result['input_move_p95_ms']} ms" if result["input_move_p95_ms"] is not None else "")
                  + (f"  max motion gap {result['motion_gap_max_ms']} ms" if args.sweep_keys else "")
                  + (f"  P95 motion jitter {result['motion_jitter_p95_ms']} ms" if args.sweep_keys else "")
                  + (f"  departure {result['departure_gap_ms']} ms" if "departure_gap_ms" in result else ""),
                  flush=True)
        except (OSError, KeyError, ValueError) as exc:
            result.update(passed=False, error=str(exc))
            print(f"{name} failed to produce a usable report ({exc})", file=sys.stderr)
        (out / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return int(any(not row["passed"] for row in results.values()))


if __name__ == "__main__":
    sys.exit(main())

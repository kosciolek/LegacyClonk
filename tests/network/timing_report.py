#!/usr/bin/env python3
"""Summarize local NetworkTiming logs without game data or a running game."""

import argparse
from collections import Counter, defaultdict, deque, namedtuple
import json
from pathlib import Path


ROUTES = {"u": "udp", "t": "tcp", "f": "forwarded", "p": "pending"}
Frame = namedtuple("Frame", "period gap work draws draw_gap rate mode lead tick waited ready resume "
                            "transit last assisted queue input_ms")
Step = namedtuple("Step", "ms frame row previous_work snapshots requests")


def distribution(counts):
    total = sum(counts.values())
    result = {"samples": total, "p50": None, "p95": None, "p99": None, "max": max(counts, default=None)}
    seen = 0
    for value in sorted(counts):
        seen += counts[value]
        for p in (50, 95, 99):
            if result[f"p{p}"] is None and 100 * seen >= total * p:
                result[f"p{p}"] = value
    return result


class Link:
    def __init__(self):
        self.routes = Counter()
        self.ping = Counter()
        self.requests = self.in_rate = self.out_rate = -1

    def add(self, route, ping, requests, incoming, outgoing):
        self.routes[route] += 1
        if ping >= 0:
            self.ping[ping] += 1
        self.requests = max(self.requests, requests)
        self.in_rate = max(self.in_rate, incoming)
        self.out_rate = max(self.out_rate, outgoing)

    def report(self, peer):
        return dict(peer=peer, routes=self.routes, ping_ms=distribution(self.ping),
                    max_requests=self.requests if self.requests >= 0 else None,
                    max_in_bytes_s=self.in_rate if self.in_rate >= 0 else None,
                    max_out_bytes_s=self.out_rate if self.out_rate >= 0 else None)


def step_report(step):
    row = step.row
    routes = []
    for snapshot in step.snapshots:
        for ms, peer, route, ping, requests, incoming, outgoing in snapshot:
            if abs(ms - step.ms) <= 1500:
                routes.append(dict(offset_ms=ms - step.ms, peer=peer, route=route,
                                   ping_ms=ping if ping >= 0 else None, requests=requests if requests >= 0 else None,
                                   in_bytes_s=incoming if incoming >= 0 else None,
                                   out_bytes_s=outgoing if outgoing >= 0 else None))
    return dict(frame=step.frame, elapsed_ms=step.ms, gap_ms=row.gap, waited=bool(row.waited),
                ready_ms=row.ready if row.tick >= 0 else None, resume_ms=row.resume,
                tick=row.tick if row.tick >= 0 else None, draws=row.draws,
                queue_ms=row.queue if row.queue >= 0 else None,
                input_ms=row.input_ms if row.input_ms >= 0 else None,
                previous_work_ms=step.previous_work, work_ms=row.work, draw_gap_ms=row.draw_gap,
                last_peer=row.last, assisted=bool(row.assisted), transit_ms=row.transit,
                lead=row.lead, mode=row.mode, rate=row.rate, period_ms=row.period, routes=routes,
                replay_requests=step.requests)


class Session:
    def __init__(self, top, inspect):
        self.top = top
        self.inspect, self.inspected = inspect, []
        self.anchor, self.anchor_ms = min(inspect, default=None), None
        self.spans = []
        self.steps = self.missing = self.waits = self.assisted = 0
        self.hitches = self.with_wait = self.extra = self.overruns = self.pending = 0
        self.last_frame = self.work = None
        self.previous_draws = self.draws = self.draw_ms = 0
        self.recent = deque(maxlen=500)
        self.worst = []
        self.marks = []
        self.first_pending_mark = 0
        self.requests = 0
        self.pending_requests = []
        self.links = defaultdict(Link)
        self.snapshots = ([], [])
        self.snapshot_ms = None
        self.hist = {k: Counter() for k in ("gap_ms", "work_ms", "draw_gap_ms", "input_ms",
                                           "queue_ms", "lead_frames", "late_ms", "resume_ms", "paired_draw_delta_ms")}

    def add_frame(self, ms, frame, row):
        pending_requests, self.pending_requests = self.pending_requests, []
        pending = range(self.first_pending_mark, len(self.marks))
        self.first_pending_mark = len(self.marks)
        previous_work = None
        if self.last_frame is not None and row.gap >= 0:
            self.missing += max(0, frame - self.last_frame - 1)
            if frame == self.last_frame + 1:
                previous_work = self.work
                # The step is logged just after drawing. With exactly
                # two draws, their gaps sum to the time between step
                # ends. Exclude waits and incomplete pairs.
                if self.previous_draws and row.draws == 2 and not row.waited:
                    shorter = row.gap + row.work - previous_work - row.draw_gap
                    if 0 <= shorter <= row.draw_gap:
                        self.hist["paired_draw_delta_ms"][row.draw_gap - shorter] += 1
        # A reset or a missing step can hide a pause in the match.
        if previous_work is None:
            self.anchor_ms = None
        self.last_frame, self.work = frame, row.work
        self.previous_draws = row.draws
        self.steps += 1
        self.waits += row.waited
        self.assisted += row.assisted
        self.hist["lead_frames"][row.lead] += 1
        self.hist["work_ms"][row.work] += 1
        if row.draw_gap > 0:
            self.hist["draw_gap_ms"][row.draw_gap] += 1
        if row.input_ms >= 0:
            self.hist["input_ms"][row.input_ms] += 1
            self.hist["queue_ms"][row.queue] += 1
        if row.tick >= 0 and row.ready > 0:
            self.hist["late_ms"][row.ready] += 1
            self.hist["resume_ms"][row.resume] += 1
        if row.gap < 0:
            self.recent.clear()
            return
        self.hist["gap_ms"][row.gap] += 1
        self.draws += row.draws
        self.draw_ms += row.gap
        requests = [dict(offset_ms=r["elapsed_ms"] - ms, peer=r["peer"]) for r in pending_requests
                    if r["tick"] == row.tick and r["frame"] + 1 == frame and ms - row.gap <= r["elapsed_ms"] <= ms]
        step = Step(ms, frame, row, previous_work, self.snapshots, requests)
        if frame in self.inspect:
            self.inspected.append(step)
            # Compare durations from the same frame on each machine,
            # even if the recordings started at different times.
            if frame == self.anchor:
                self.anchor_ms = ms
            elif self.anchor_ms is not None and ms >= self.anchor_ms:
                self.spans.append(dict(first=self.anchor, last=frame, duration_ms=ms - self.anchor_ms))
        if row.gap * 2 > row.period * 3:
            self.hitches += 1
            self.with_wait += row.waited
            self.extra += row.gap - row.period
            # A user can mark a stall before the blocked step finishes.
            # Include it only if it was already a hitch at mark time.
            for i in pending:
                previous, when, worst = self.marks[i]
                elapsed = when - (ms - row.gap)
                if (frame == previous + 1 and when <= ms and elapsed * 2 > row.period * 3
                        and (worst is None or row.gap >= worst.row.gap)):
                    self.marks[i] = previous, when, step
        self.recent.append(step)
        if len(self.worst) < self.top or row.gap > self.worst[-1].row.gap:
            self.worst.append(step)
            self.worst.sort(key=lambda s: -s.row.gap)
            del self.worst[self.top:]

    def add(self, tag, ms, frame, data):
        if tag == "F1":
            self.add_frame(ms, frame, Frame(*data))
        elif tag == "L1":
            self.links[data[0]].add(*data[1:])
            # Each retained step shares its previous link snapshot and
            # a list filled by the next one, even across a file rotation.
            # The engine uses one timestamp for all links in a sample.
            if self.snapshot_ms != ms:
                self.snapshot_ms = ms
                self.snapshots = self.snapshots[1], []
            self.snapshots[0].append((ms, *data))
        elif tag == "P1":
            running, waiting, age, lost = data
            self.overruns = max(self.overruns, lost)
            if running and waiting:
                self.pending = max(self.pending, age)
        elif tag == "R1":
            self.requests += 1
            self.pending_requests.append(dict(frame=frame, tick=data[0], peer=data[1], elapsed_ms=ms))
        elif tag == "M1":
            # A user will generally mark a pause just after noticing it.
            recent = (step for step in self.recent if 0 <= ms - step.ms <= 10_000)
            worst = max(recent, key=lambda s: (s.row.gap, s.frame), default=None)
            self.marks.append((frame, ms, worst))

    def report(self, session, peer):
        marks = [dict(frame=f, elapsed_ms=ms, worst_frame=step.frame if step else None,
                      gap_ms=step.row.gap if step else None, worst_step=step_report(step) if step else None)
                 for f, ms, step in self.marks]
        return dict(session=session, peer=peer, steps=self.steps, intervals=sum(self.hist["gap_ms"].values()),
                    draws_per_second=round(1000 * self.draws / self.draw_ms, 2) if self.draws and self.draw_ms else None,
                    missing_frames=self.missing, waits=self.waits, assisted=self.assisted,
                    hitches=self.hitches, with_wait=self.with_wait, extra_ms=self.extra,
                    longest_pending_ms=self.pending, overruns=self.overruns, marks=marks,
                    replay_requests=self.requests, pending_requests=self.pending_requests,
                    inspected=[step_report(step) for step in self.inspected], spans=self.spans,
                    unavailable=sorted(self.inspect.difference(step.frame for step in self.inspected)),
                    links=[link.report(i) for i, link in sorted(self.links.items())],
                    worst=[step_report(step) for step in self.worst],
                    **{key: distribution(hist) for key, hist in self.hist.items()})


def files(paths):
    # A folder includes the whole rotation. Explicit files select just those files.
    found = {}
    for path in paths:
        candidates = ([path / f"NetworkTiming.{i}.log" for i in range(4, 0, -1)] + [path / "NetworkTiming.log"]
                      if path.is_dir() else [path])
        matches = [file for file in candidates if file.is_file()]
        if not matches:
            raise ValueError(f"No timing log found at {path}")
        for file in matches:
            found[file.resolve()] = None
    return found


def read(paths, first=0, last=None, top=5, inspect=()):
    logs = files(paths)
    inspect = frozenset(inspect)
    if any(n < 0 for n in inspect):
        raise ValueError("Frame numbers for --inspect must be nonnegative")
    if not logs or top < 1:
        raise ValueError("Supply at least one timing log and a positive --top")
    sessions = {}
    skipped = 0
    for path in logs:
        with path.open("rb") as stream:
            for raw in stream:
                # A crash can leave a partial row. Never echo unknown content.
                try:
                    tag, *parts = raw.decode("ascii").strip().split(",")
                    if len(parts) != {"F1": 21, "L1": 10, "P1": 8, "M1": 4, "R1": 6}[tag]:
                        raise ValueError
                    if tag == "L1":
                        route = ROUTES[parts[5]]
                        parts[5] = "0"
                    session, peer, ms, frame, *data = map(int, parts)
                    if tag == "L1":
                        data[1] = route
                except (KeyError, UnicodeError, ValueError):
                    skipped += 1
                    continue
                if frame < first or (last is not None and frame > last):
                    continue
                key = session, peer
                if key not in sessions:
                    sessions[key] = Session(top, inspect)
                sessions[key].add(tag, ms, frame, data)
    if not sessions:
        raise ValueError("No network timing records in the selected range")
    return dict(files=len(logs), skipped_rows=skipped, sessions=[s.report(*k) for k, s in sessions.items()])


def describe(result):
    def duration(ms):
        return f"{ms} ms" if ms is not None else "n/a"

    def show_step(row):
        resume = row["resume_ms"] if row["ready_ms"] is not None else None
        print(f"  Frame {row['frame']}  gap {row['gap_ms']} ms, waited {row['waited']}, "
              f"ready {duration(row['ready_ms'])}, last peer {row['last_peer']}, "
              f"resume {duration(resume)}, previous work {duration(row['previous_work_ms'])}, "
              f"draw gap {duration(row['draw_gap_ms'] or None)}, assisted {row['assisted']}")
        # A forwarded contributor has no RTT of its own. Show the
        # server link and any link with repairs in either snapshot.
        relevant = {row["last_peer"]}
        for request in row["replay_requests"]:
            relevant.update((0, request["peer"]))
            print(f"    {request['offset_ms']:+d} ms  asked host for tick {row['tick']}, missing peer {request['peer']}")
        for r in row["routes"]:
            if r["requests"]:
                relevant.add(r["peer"])
            if r["peer"] == row["last_peer"] and r["route"] == "forwarded":
                relevant.add(0)
        for r in row["routes"]:
            if r["peer"] in relevant:
                requests = r["requests"] if r["requests"] is not None else "n/a"
                print(f"    {r['offset_ms']:+d} ms  peer {r['peer']} {r['route']}, "
                      f"RTT {duration(r['ping_ms'])}, requests {requests}")

    print(f"Files read {result['files']}, rows skipped {result['skipped_rows']}")
    for s in result["sessions"]:
        print(f"Peer {s['peer']}, session {s['session']}, {s['steps']} steps, "
              f"{s['missing_frames']} missing, {s['overruns']} log overruns")
        print(f"  {s['hitches']} hitches, {s['with_wait']} with a wait, {s['extra_ms']} ms extra, "
              f"{s['assisted']} assisted steps, longest pending sample {s['longest_pending_ms']} ms")
        if s["replay_requests"]:
            print(f"  {s['replay_requests']} requests for the host to replay a turn")
        for r in s["pending_requests"]:
            print(f"  No following step for frame {r['frame']}, asked host for tick {r['tick']}, missing peer {r['peer']}")
        if s["draws_per_second"] is not None:
            print(f"  {s['draws_per_second']} draws/s")
        for key in ("gap_ms", "input_ms", "queue_ms", "draw_gap_ms", "paired_draw_delta_ms",
                    "work_ms", "late_ms", "resume_ms", "lead_frames"):
            dist = s[key]
            if dist["samples"]:
                print(f"  {key:20s} P50 {dist['p50']}  P95 {dist['p95']}  P99 {dist['p99']}  "
                      f"max {dist['max']}  n={dist['samples']}")
        for link in s["links"]:
            routes = ", ".join(f"{route} x {count}" for route, count in link["routes"].items())
            requests = link["max_requests"]
            print(f"  To peer {link['peer']}  {routes}, ping P95 {duration(link['ping_ms']['p95'])}, "
                  f"peak requested fragments {requests if requests is not None else 'n/a'}")
        shown = set()
        for mark in s["marks"]:
            step = mark["worst_step"]
            ongoing = step and step["elapsed_ms"] > mark["elapsed_ms"]
            print(f"  Mark at frame {mark['frame']}, longest recent gap {duration(mark['gap_ms'])}"
                  + (f" at frame {mark['worst_frame']}" if mark["worst_frame"] is not None else "")
                  + (" (in progress at mark)" if ongoing else ""))
            if step and (step["frame"], step["elapsed_ms"]) not in shown:
                show_step(step)
                shown.add((step["frame"], step["elapsed_ms"]))
        for frame in s["unavailable"]:
            print(f"  No interval for frame {frame}")
        for span in s["spans"]:
            print(f"  Frames {span['first']} to {span['last']} took {span['duration_ms']} ms")
        for row in s["inspected"] + s["worst"]:
            if (row["frame"], row["elapsed_ms"]) not in shown:
                show_step(row)
                shown.add((row["frame"], row["elapsed_ms"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+", help="profile folders or individual log files, oldest first")
    parser.add_argument("--first", type=int, default=0, help="first resulting frame to include")
    parser.add_argument("--last", type=int, help="last resulting frame to include")
    parser.add_argument("--top", type=int, default=5, help="show this many longest steps per session")
    parser.add_argument("--inspect", type=int, action="append", default=[], metavar="FRAME",
                        help="show this frame in each recording, repeat to time from the earliest frame")
    parser.add_argument("--json", action="store_true", help="print a machine-readable report")
    args = parser.parse_args()
    try:
        result = read(args.paths, args.first, args.last, args.top, args.inspect)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        describe(result)


if __name__ == "__main__":
    main()

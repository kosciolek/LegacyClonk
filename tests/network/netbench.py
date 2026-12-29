#!/usr/bin/env python3
"""Run real multiplayer games through a seeded, IPv6 loopback-only UDP relay."""

import argparse
import bisect
import collections
import contextlib
import csv
import dataclasses
import heapq
import http.client
import itertools
import json
import math
import os
from pathlib import Path
import random
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]
LOOPBACK = "::1"
PLAYER_COLORS = (0x0000ff, 0xff0000, 0x00aa00, 0xff8800, 0x9900ee, 0x00cccc, 0xeeee00, 0xdd4488)
ROLES = ("Host", "Client", *(f"Client{i}" for i in range(2, len(PLAYER_COLORS) + 1)))
HOST_FAULTS = ("recovery", "stale", "burst", "step")
# The second pair should lose contact just as the first pair run
# out of queued turns. Count controls separately on each connection.
OUTAGES = {"peer-outage": {(1, 2): 0}, "two-outages": {(1, 2): 0, (3, 4): 3}}
TIMED_FAULTS = (*HOST_FAULTS, *OUTAGES)
# Offsets from the first datagram after the first fragmented host control.
STARTUP_LOSS = {"early": (-1, 0, 3, 4), "late": (-1, 0, 5, 6, 8)}
DEPARTURE_PROFILES = ("leave", "leave-input")
GUEST_DRAIN_FRAMES = 32
# A busy guest can have up to C4ControlTiming::MaxPreSend (15) steps
# queued at the host. Let it reach its exit before the host shuts down.
HOST_DRAIN_FRAMES = GUEST_DRAIN_FRAMES + 16
# One-way delay, uniform +/- jitter (ms), probability of dropping a datagram.
PROFILES = {
    "lan": (0, 0, 0),
    "wan": (35, 7, 0),
    "asymmetric": (35, 5, 0),
    "jitter": (48, 20, 0),
    "loss": (35, 7, 0.02),
    "control-loss": (35, 7, 0),
    "reorder": (35, 7, 0),
    "recovery": (35, 7, 0),
    "leave": (35, 7, 0),
    "leave-input": (35, 7, 0),
    "peer-outage": (35, 7, 0),
    "stale": (35, 7, 0),
    "burst": (35, 7, 0),
    "step": (35, 7, 0),
    "distant": (95, 18, 0),
}


def custom_profile(rtt, jitter, loss_percent):
    if not math.isfinite(rtt) or not 0 <= jitter <= rtt / 2:
        raise ValueError("use a finite RTT and one-way jitter between zero and half the RTT (ms)")
    if not 0 <= loss_percent < 100:
        raise ValueError("use a loss percentage from zero to less than 100")

    # Keep every parameter in the comparison key. Avoid rounding
    # fractional jitter or loss to the same name as a different link.
    def label(value):
        return str(float(value)).removesuffix(".0") if value else "0"

    name = f"rtt-{label(rtt)}-jitter-{label(jitter)}"
    if loss_percent:
        name += f"-loss-{label(loss_percent)}"
    return name, (rtt / 2, jitter, loss_percent / 100)


def route_settings(rows, roles):
    settings = {}
    for a, b, *values in rows:
        if a == b or a not in roles or b not in roles:
            raise ValueError(f"--route needs two distinct peers from {', '.join(roles)}")
        key = "-".join(sorted((a, b), key=roles.index))
        if key in settings:
            raise ValueError(f"duplicate --route for {key}")
        settings[key] = [float(v) for v in values]
        custom_profile(*settings[key])  # validate as strictly as --link
    return settings


def route_profile(profile, a, b, last_guest=1):
    if profile == "leave-input":
        return "leave-input" if (a, b) == (1, last_guest) else "wan"
    if profile in OUTAGES:
        return "peer-outage" if (a, b) in OUTAGES[profile] else "wan"
    if profile == "leave":
        return "leave" if (a, b) == (0, last_guest) else "wan"
    if profile == "mixed":
        return "wan" if 1 in (a, b) else "lan"
    if profile in TIMED_FAULTS and (a, b) != (0, 1):
        return "wan"
    return profile


def packed_tick(tick):
    # StdIntPackAdapt<int32_t> sign extends each seven-bit digit before
    # flipping the high bit for a continuation. Ticks are nonnegative.
    result = bytearray()
    while tick >= 64:
        digit = tick & 127
        result.append(digit if digit >= 64 else digit | 128)
        tick >>= 7
    result.append(tick)
    return bytes(result)


def requests(data):
    # C4NetIOUDP::CheckPacketHdr is packed and uses native byte order.
    if len(data) >= 21 and data[0] == 5:
        ack, _, count, _ = struct.unpack_from("=4I", data, 5)
        if 21 + 4 * count <= len(data):
            return ack, struct.unpack_from(f"={count}I", data, 21)
    return 0, ()


def forwarded_control(packet, from_host):
    # Guests send PID_FwdReq with an exclusion list. The host normally
    # sends the inner control directly, but for more than two recipients
    # it sends PID_Fwd with an inclusion list. The count, client IDs and
    # inner size each fit in one byte for the benchmark's small controls.
    prefix = b"\x05\x00" if from_host else b"\x04\x01"
    if len(packet) < 5 or packet[:2] != prefix or packet[2] > len(ROLES):
        return False
    size_at = 3 + packet[2]
    return (len(packet) > size_at + 1 and packet[size_at] == len(packet) - size_at - 1
            and packet[size_at + 1] == 0x40)


def fault_control(warmup, rate):
    # Control 1 covers frame 0. Keep even a full 15-frame send window
    # clear of the warmup interval.
    return math.ceil((warmup + 16) / rate) + 1


def departure_tick(last, rate):
    # A guest can quit while the next control is still waiting for a
    # late key. Its final advance only requires the preceding turn.
    return (last + GUEST_DRAIN_FRAMES - 1) // rate


class UploadQueue:
    """One finite outgoing queue per machine, shared by all its UDP routes."""

    def __init__(self, kbps, limit_ms):
        self.kbps = kbps
        self.limit_ms = limit_ms
        self.free_at = None
        self.waits = []
        self.drop_times = []
        self.wire_bytes = 0

    def enqueue(self, size, now, control):
        if self.free_at is None:
            if not control:
                return 0  # leave lobby and initial game downloads alone
            self.free_at = now
        wait_ms = max(0, (self.free_at - now) * 1000)
        if wait_ms > self.limit_ms:
            self.drop_times.append(now)
            return None
        size += 40 + 8  # IPv6 and UDP headers
        self.waits.append(wait_ms)
        self.wire_bytes += size
        delay_ms = wait_ms + 8 * size / self.kbps
        self.free_at = now + delay_ms / 1000
        return delay_ms

    def stats(self, outage_start=None):
        result = dict(wire_bytes=self.wire_bytes, dropped=len(self.drop_times),
                      p95_wait_ms=percentile(self.waits, .95), max_wait_ms=percentile(self.waits, 1))
        if outage_start is not None:
            result["recovery_drops"] = sum(t >= outage_start for t in self.drop_times)
        return result


class Link:
    def __init__(self, profile, seed, trigger=55, direct_after=0, uploads=None, burst_ms=6, route=None,
                 startup_loss=None):
        self.profile = profile
        self.startup_pending = set(STARTUP_LOSS[startup_loss]) if startup_loss else None
        self.after_startup = None
        self.uploads = uploads
        self.trigger = trigger
        if profile == "leave-input":
            self.exit_tick = packed_tick(trigger)
            self.impaired_exit = False
        self.delay, self.jitter, self.loss = PROFILES[profile] if route is None else custom_profile(*route)[1]
        if profile == "asymmetric" and self.delay - self.jitter < 25:
            raise ValueError("--route with asymmetric needs at least 25 ms minimum one-way delay")
        self.rng = random.Random(seed)
        if profile == "control-loss":
            # Separate streams keep the loss schedule independent of
            # send order, background traffic and the number of copies.
            self.control_rng = [random.Random(f"{seed}/{i}") for i in range(2)]
        self.dropped = self.controls = self.repeated = self.bytes = 0
        self.seen = set()
        self.missing = None
        self.impaired_request = False
        self.burst_from_host = profile != "leave"
        self.burst_ms = burst_ms
        self.burst_end = 0
        self.outage_start = None
        self.types = collections.Counter()
        self.direct_after = direct_after
        self.started = self.first_direct_s = None
        self.blocked = 0
        self.direct_senders = set()

    def delay_ms(self, data, from_host, now=0):
        self.bytes += len(data)
        if self.direct_after:
            if self.started is None:
                self.started = now
            if now - self.started < self.direct_after:
                self.blocked += 1
                return None
        control = False
        repeat = False
        drop_control = False
        if len(data) >= 14 and data[0] == 4:
            nr, start = struct.unpack_from("=II", data, 1)
            control = start == nr and (data[13] == 0x40 or forwarded_control(data[13:], from_host))
            repeat = (from_host, nr) in self.seen
            if repeat:
                self.repeated += 1
            elif start == nr:
                self.types[hex(data[13])] += 1
                # PID_ConnRe also occurs during login. Only impair a
                # guest's goodbye after gameplay has started.
                if self.profile == "leave" and not from_host and self.controls and data[13] == 3 and not self.burst_end:
                    self.burst_end = now + .015
                if control and self.profile == "control-loss":
                    drop_control = self.control_rng[from_host].random() < .02
                # The host can forward several guests' PID_Control packets
                # per turn. Only its own ID or a complete central control
                # advances the schedule for a fault on the host link.
                if from_host and data[13] == 0x40 and (
                        self.profile not in HOST_FAULTS or len(data) > 14 and data[14] in (0, 0xff)):
                    self.controls += 1
                    if self.profile in ("recovery", "stale") and self.controls == self.trigger:
                        self.missing = nr
                    if self.profile == "peer-outage" and self.controls == self.trigger:
                        if len(self.direct_senders) != 2:
                            raise ValueError("need direct controls in both directions before the outage")
                        self.direct_senders.clear()
                        self.outage_start = now
                        self.burst_end = now + 4
                    if self.profile == "burst" and self.controls >= self.trigger and (self.controls - self.trigger) % 32 == 0:
                        self.burst_end = now + self.burst_ms / 1000
            if self.startup_pending and from_host and not repeat:
                # First lose the last fragment and its immediate successor.
                # Later losses can affect a new turn or a ping. Do not lose
                # their repairs to the same rule.
                if self.after_startup is None and control and data[0] == 4:
                    size = struct.unpack_from("=I", data, 9)[0]
                    payload_size = len(data) - 13
                    if size > payload_size:
                        self.after_startup = nr + math.ceil(size / payload_size)
                if self.after_startup is not None and nr - self.after_startup in self.startup_pending:
                    self.startup_pending.remove(nr - self.after_startup)
                    drop_control = True
            self.seen.add((from_host, nr))
            # C4GameControlPacket starts with a one-byte guest ID in this
            # harness, then the tick. Drop every copy on just this route.
            if (self.profile == "leave-input" and not from_host and start == nr
                    and data[13] == 0x40 and data.startswith(self.exit_tick, 15)):
                self.impaired_exit = drop_control = True
            if from_host and nr == self.missing and not self.impaired_request:
                drop_control = True
        # A packet lost beyond the sender still consumed upload capacity.
        upload_ms = self.uploads[0 if from_host else 1].enqueue(len(data), now, control) if self.uploads else 0
        if upload_ms is None or drop_control:
            self.dropped += 1
            return None
        if self.missing is not None and not from_host and not self.impaired_request:
            if self.missing in requests(data)[1]:
                self.impaired_request = True
                if self.profile == "stale":
                    return 1500
                self.dropped += 1
                return None
        blocked = self.profile == "peer-outage" or from_host == self.burst_from_host
        if (blocked and now < self.burst_end) or self.rng.random() < self.loss:
            self.dropped += 1
            return None
        if control and not (self.profile == "peer-outage" and repeat):
            # A working host route can otherwise hide an unused peer link.
            # Usually a successful repair counts. After a peer outage
            # only fresh controls can prove the route is back.
            self.direct_senders.add(from_host)
            if self.direct_after and self.first_direct_s is None:
                self.first_direct_s = round(now - self.started, 3)
        if self.profile == "step" and self.trigger <= self.controls < self.trigger + 100:
            return upload_ms + 95 + self.rng.uniform(-18, 18)
        delay = upload_ms + self.delay
        if self.profile == "asymmetric":
            delay += 25 if from_host else -25
        return delay + self.rng.uniform(-self.jitter, self.jitter)

    def validate(self, measured_controls=None, require_direct=False):
        if self.startup_pending:
            raise ValueError("the fragmented startup control and following datagrams were not observed")
        if (self.direct_after or require_direct) and len(self.direct_senders) != 2:
            raise ValueError("expected direct controls in both directions, try more frames")
        if self.profile in TIMED_FAULTS and measured_controls is not None:
            end = self.trigger + (100 if self.profile == "step" else 0)
            if end > measured_controls:
                raise ValueError("the fault falls outside the measured frames, try more frames")
        if self.profile in ("recovery", "stale") and not self.impaired_request:
            raise ValueError("did not observe the selected repair request, try more frames")
        if self.profile == "burst" and not self.dropped:
            raise ValueError("no burst triggered, try more frames")
        if self.profile == "leave" and not self.burst_end:
            raise ValueError("no guest goodbye observed")
        if self.profile == "leave-input" and not self.impaired_exit:
            raise ValueError("no input from the departing guest at the target tick, check --rate")
        if self.profile == "peer-outage" and not self.burst_end:
            raise ValueError("no direct peer interruption, try more frames")
        if self.profile == "step" and self.controls < self.trigger + 100:
            raise ValueError("did not complete the route change, try more frames")


class Tick(collections.namedtuple("Tick", "start end frame control lead ready active players rng objects crew drawn")):
    def state(self):
        return self.control, self.players, self.rng, self.objects, self.crew


@dataclasses.dataclass
class Trace:
    ticks: list
    inputs: list
    executed: list
    settings: tuple = ()
    deadlines: list = dataclasses.field(default_factory=list)
    presents: list = dataclasses.field(default_factory=list)
    cursor: dict = dataclasses.field(default_factory=dict)
    states: dict = dataclasses.field(default_factory=dict)
    requested_fragments: int = 0
    input_samples: list = dataclasses.field(default_factory=list)
    tcp_controls: list = dataclasses.field(default_factory=list)
    assisted: Optional[set] = None


def read_trace(text):
    trace = Trace([], [], [])
    lengths = dict(tick=len(Tick._fields), input=4, key=4, exec=4, settings=3, deadline=4, present=4,
                   state=6, repair=1, sample=3, tcp=1, relay=2, cursor=3)
    for line in text.splitlines():
        if "FATAL ERROR" in line or "Synchronization loss" in line:
            raise ValueError(line)
        if not line.startswith("NET,"):
            continue
        _, event, *fields = line.split(",")
        if event in lengths and len(fields) != lengths[event] and not (event == "present" and len(fields) == 5):
            raise ValueError(f"malformed {event} record: {line}")
        values = tuple(map(int, fields))
        if event == "tick":
            trace.ticks.append(Tick(*values))
        elif event in ("input", "key"):
            trace.inputs.append(values)
        elif event == "exec":
            trace.executed.append(values)
        elif event == "settings":
            trace.settings = values
        elif event == "deadline":
            trace.deadlines.append(values)
        elif event == "present":
            # Older traces have draw timestamps but no object displacement.
            trace.presents.append(values if len(values) == 5 else (*values, None))
        elif event == "cursor":
            trace.cursor[values[0]] = values[1:]
        elif event == "state":
            trace.states[values[0]] = values[1:]
        elif event == "repair":
            trace.requested_fragments += values[0]
        elif event == "sample":
            trace.input_samples.append(values)
        elif event == "tcp":
            trace.tcp_controls.append(values[0])
        elif event == "relay":
            if trace.assisted is None:
                trace.assisted = set()
            if values[1]:
                trace.assisted.add(values[0])
    return trace


def check_inputs(trace, first, last):
    # A failed SDL timer would otherwise silently remove a latency sample.
    frames = [frame for _, frame, _, _ in trace.inputs if first <= frame < last]
    if frames != list(range(first + (-first % 11), last, 11)):
        raise ValueError("missing or duplicate scheduled local input")


def check_peers(traces, first, last, server=False):
    players = len(traces) - int(server)
    if server and traces[0].inputs:
        raise ValueError("the non-playing server queued local player input")
    for role, trace in zip(ROLES, traces):
        if players != 2 or (server and role == "Host") or trace.settings[:2] != (1, 0):
            if any(first <= frame < last for frame, _, _ in trace.input_samples):
                raise ValueError(f"{role} used the two-player input deadline outside its intended mode")
    # All local processes use the same monotonic clock. For each frame
    # keep the earliest successful advance in the match. A peer can
    # report the same frame repeatedly while waiting for the next one.
    peers, starts = [], {}
    for trace in traces:
        peer = {}
        for t in trace.ticks:
            if first <= t.frame <= last:
                peer[t.frame] = t
                starts[t.frame] = min(t.start, starts.get(t.frame, t.start))
        peers.append(peer)
    has_states = any(trace.states for trace in traces)
    for frame in range(first, last + 1):
        for i, peer in enumerate(peers):
            tick = peer.get(frame)
            if tick is None:
                raise ValueError(f"{ROLES[i]} missing simulation frame {frame}")
            if tick.players != players or not tick.active:
                raise ValueError(f"expected {players} players with active controls at frame {frame}")
            if tick.state() != peers[0][frame].state():
                raise ValueError(f"{ROLES[i]} state diverged at {frame}: "
                                 f"{tick.state()} vs {peers[0][frame].state()}")
            if has_states:
                state = traces[i].states.get(frame)
                if state is None:
                    raise ValueError(f"{ROLES[i]} missing state for frame {frame}")
                if state != traces[0].states[frame]:
                    raise ValueError(f"{ROLES[i]} state diverged at {frame}: {state} vs {traces[0].states[frame]}")

    def commands(trace):
        return [v[1:] for v in trace.executed if first <= v[1] < last]
    expected = commands(traces[0])
    for i, trace in enumerate(traces[1:], 1):
        if commands(trace) != expected:
            raise ValueError(f"{ROLES[i]} executed controls diverged")
    return starts


def percentile(samples, q):
    return round(sorted(samples)[math.ceil(len(samples) * q) - 1], 2) if samples else None


@dataclasses.dataclass
class Sample:
    frame: int
    gap_ms: float
    work_ms: float
    lead: int
    waits: int
    input_ms: Optional[float] = None
    draw_gap_ms: Optional[float] = None
    ready_ms: Optional[int] = None
    resume_ms: Optional[int] = None
    transit_ms: Optional[int] = None
    longest_present_ms: Optional[float] = None
    max_motion_px: Optional[int] = None
    interpolated_objects: int = 0
    input_draw_ms: Optional[float] = None
    input_full_draw_ms: Optional[float] = None
    sample_ms: Optional[float] = None
    assisted: Optional[int] = None
    motion_gap_ms: Optional[float] = None
    input_move_ms: Optional[float] = None
    input_remote_ms: Optional[float] = None
    step_lag_ms: Optional[float] = None
    motion_jitter_ms: Optional[float] = None


def first_move(times, cursor, sent, direction, next_input):
    # Match the first horizontal pixel from rest. Keep the same visible
    # character throughout and never attribute motion across two keys.
    i = bisect.bisect_left(times, sent)
    if i < 2:
        return None
    before = cursor.get(times[i - 1])
    if not before or before != cursor.get(times[i - 2]):
        return None
    for j in range(i, len(times)):
        if next_input is not None and times[j] >= next_input:
            break
        current = cursor.get(times[j])
        if not current or current[0] != before[0]:
            break
        if current[1] != before[1]:
            if (current[1] - before[1]) * direction > 0:
                return (times[j] - sent) / 1000
            break
    return None


def summarize(trace, first, last, timeline=None, peers=(), starts=None):
    frames, waits = [], collections.Counter()
    for t in trace.ticks:
        if not first <= t.frame <= last:
            continue
        if frames and frames[-1].frame == t.frame:
            if t.frame < last:
                waits[t.frame] += 1
        else:
            frames.append(t)
    if len(frames) < 2:
        raise ValueError("too few frames to measure")
    # Row n covers the interval after reaching n through advancing to n+1.
    # Repeated attempts to advance do not count as simulation frames.
    samples = {a.frame: Sample(a.frame, (b.start - a.start) / 1000, (b.end - b.start) / 1000,
                               a.lead, waits[a.frame]) for a, b in zip(frames, frames[1:])}
    if starts is not None:
        for a, b in zip(frames, frames[1:]):
            samples[a.frame].step_lag_ms = (b.start - starts[b.frame]) / 1000
    draws = [f for f in frames if f.drawn]
    for a, b in zip(draws, draws[1:]):
        samples[b.frame - 1].draw_gap_ms = (b.end - a.end) / 1000
    presents = [p for p in trace.presents if first <= p[1] <= last]
    present_gaps, movements, motion_gaps = [], [], []
    motion_changes = []
    last_motion = last_gap_us = None
    for (start, frame, _, blended, previous), (end, _, _, _, motion) in zip(presents, presents[1:]):
        if frame >= last:
            break
        gap = (end - start) / 1000
        present_gaps.append(gap)
        row = samples[frame]
        row.longest_present_ms = max(row.longest_present_ms or 0, gap)
        row.interpolated_objects += blended
        if motion is not None:
            row.max_motion_px = max(row.max_motion_px or 0, motion)
            movements.append(motion)
        # A blocked game can keep drawing the same positions. Include
        # those draws in the gap between two visible movements.
        if previous is None:
            last_motion = last_gap_us = None
        elif previous:
            last_motion = start
        if motion and last_motion is not None:
            gap_us = end - last_motion
            elapsed = gap_us / 1000
            # Alternating long and short gaps can feel uneven even at
            # a steady average draw rate and with no simulation stalls.
            if last_gap_us is not None:
                change = abs(gap_us - last_gap_us) / 1000
                motion_changes.append(change)
                row.motion_jitter_ms = max(row.motion_jitter_ms or 0, change)
            last_gap_us = gap_us
            motion_gaps.append(elapsed)
            row.motion_gap_ms = max(row.motion_gap_ms or 0, elapsed)
    for frame, offset, resume, transit in trace.deadlines:
        if first <= frame < last:
            samples[frame].ready_ms = offset
            samples[frame].resume_ms = resume if offset > 0 else None
            samples[frame].transit_ms = transit if transit >= 0 else None
    deferred_inputs = 0
    if trace.assisted is not None:
        for frame, sample in samples.items():
            sample.assisted = int(frame in trace.assisted)
    for frame, delay, captured in trace.input_samples:
        if first <= frame < last:
            samples[frame].sample_ms = delay / 1000
            deferred_inputs += captured
    # Match the local player's commands in order. Other players' inputs
    # appear in the execution log as well.
    # Include draws beyond the measurement cutoff so late inputs can drain.
    # Phase 1 draws an intermediate state. Phases 0 and 2 use current positions.
    draw_times = [p[0] for p in trace.presents]
    full_draw_times = [p[0] for p in trace.presents if p[2] != 1]

    def draw_after(times, execution, sent):
        i = bisect.bisect_left(times, execution)
        return (times[i] - sent) / 1000 if i < len(times) else None

    pending = collections.deque(trace.inputs)
    presses = 0
    local_player = pending[0][2] if pending else None
    # All processes run on the same machine and record steady_clock.
    # Follow the same command on every other playing machine. Exclude
    # a dedicated host even if it executes later than the players.
    remote = [(event for event in peer.executed if event[2] == local_player)
              for peer in peers if peer is not trace and peer.inputs]
    for start, frame, player, command in trace.executed:
        if player == local_player:
            if not pending or pending[0][2:] != (player, command):
                raise ValueError(f"unexpected local command {command} for player {player} at frame {frame}")
            sent, queued, *_ = pending.popleft()
            if sent > start:
                raise ValueError("execution predates local input")
            others = [next(events, None) for events in remote]
            if first <= queued < last:
                row = samples[queued]
                row.input_ms = (start - sent) / 1000
                if others:
                    if any(not event or event[1:] != (frame, player, command) for event in others):
                        raise ValueError(f"missing or mismatched remote execution of input from frame {queued}")
                    if any(event[0] < sent for event in others):
                        raise ValueError("remote execution predates input, check for a shared monotonic clock")
                    row.input_remote_ms = (max(event[0] for event in others) - sent) / 1000
                row.input_draw_ms = draw_after(draw_times, start, sent)
                row.input_full_draw_ms = draw_after(full_draw_times, start, sent)
                if trace.cursor and command in (1, 2):  # COM_Left, COM_Right
                    presses += 1
                    row.input_move_ms = first_move(draw_times, trace.cursor, sent, -1 if command == 1 else 1,
                                                  pending[0][0] if pending else None)
    if pending and pending[0][1] < last:
        raise ValueError(f"local input from frame {pending[0][1]} never executed")
    if timeline is not None:
        timeline.extend(samples.values())
    intervals = [s.gap_ms for s in samples.values()]
    lag = [s.step_lag_ms for s in samples.values() if s.step_lag_ms is not None]
    late = [s.resume_ms for s in samples.values() if s.resume_ms is not None]
    delays = [s.input_ms for s in samples.values() if s.input_ms is not None]
    remote_delays = [s.input_remote_ms for s in samples.values() if s.input_remote_ms is not None]
    draw_delays = [s.input_draw_ms for s in samples.values() if s.input_draw_ms is not None]
    full_delays = [s.input_full_draw_ms for s in samples.values() if s.input_full_draw_ms is not None]
    move_delays = [s.input_move_ms for s in samples.values() if s.input_move_ms is not None]
    step_ms = trace.settings[2] if trace.settings else 28
    threshold = 1.5 * step_ms
    return dict(
        fps=round(len(intervals) * 1000 / sum(intervals), 2),
        p50_ms=percentile(intervals, .50), p95_ms=percentile(intervals, .95),
        p99_ms=percentile(intervals, .99), max_ms=round(max(intervals), 2),
        step_lag_p50_ms=percentile(lag, .50), step_lag_p95_ms=percentile(lag, .95),
        step_lag_max_ms=round(max(lag), 2) if lag else None,
        hitches=sum(d > threshold for d in intervals), waits=len(waits),
        hitches_with_wait=sum(s.gap_ms > threshold and s.waits > 0 for s in samples.values()),
        hitch_excess_ms=round(sum(d - step_ms for d in intervals if d > threshold), 2),
        wait_retries=sum(waits.values()), inputs=len(delays),
        deferred_sends=sum(s.sample_ms is not None for s in samples.values()),
        deferred_inputs=deferred_inputs,
        assisted_steps=sum(s.assisted for s in samples.values()) if trace.assisted is not None else None,
        tcp_controls=sum(frames[0].control <= tick < frames[-1].control for tick in trace.tcp_controls),
        requested_fragments=trace.requested_fragments,
        late_controls=len(late), resume_p95_ms=percentile(late, .95),
        input_p50_ms=percentile(delays, .50), input_p95_ms=percentile(delays, .95),
        input_remote_p95_ms=percentile(remote_delays, .95),
        input_draw_p95_ms=percentile(draw_delays, .95), input_full_draw_p95_ms=percentile(full_delays, .95),
        input_move_p95_ms=percentile(move_delays, .95), input_moves=len(move_delays) if trace.cursor else None,
        input_presses=presses if trace.cursor else None,
        lead_frames=dict(collections.Counter(s.lead for s in samples.values())),
        drawn_p99_ms=percentile([s.draw_gap_ms for s in samples.values() if s.draw_gap_ms is not None], .99),
        present_fps=round(1000 * len(present_gaps) / sum(present_gaps), 2) if present_gaps else None,
        present_p99_ms=percentile(present_gaps, .99),
        motion_fps=round(1000 * sum(m > 0 for m in movements) / sum(present_gaps), 2)
            if movements and len(movements) == len(present_gaps) else None,
        motion_p95_px=percentile(movements, .95),
        motion_gap_p99_ms=percentile(motion_gaps, .99),
        motion_jitter_p95_ms=percentile(motion_changes, .95),
        motion_gap_max_ms=round(max(motion_gaps), 2) if motion_gaps else None,
        interpolated_draws=sum(s.interpolated_objects > 0 for s in samples.values()),
        work_p95_ms=percentile([s.work_ms for s in samples.values()], .95),
    )


def write_report(out, result, timelines):
    # Store each field name once per peer. Long matches still retain
    # every value for the slider and the frame-aligned CSV.
    fields = [f.name for f in dataclasses.fields(Sample)]
    traces = {}
    with (out / "timeline.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["peer", *fields])
        for role, samples in timelines.items():
            traces[role] = {key: [getattr(row, key) for row in samples] for key in fields}
            writer.writerows((role, *values) for values in zip(*traces[role].values()))
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    payload = json.dumps([result, traces], separators=(",", ":")).replace("<", "\\u003c")
    (out / "report.html").write_text(template.replace("__TRACE_DATA__", payload), encoding="utf-8")


def reserve(kind):
    sock = socket.socket(socket.AF_INET6, kind)
    sock.bind((LOOPBACK, 0))
    return sock


def has_reference(port, relay_port):
    # The reference is published on a one-second timer after the lobby opens.
    conn = http.client.HTTPConnection(LOOPBACK, port, timeout=1)
    try:
        conn.request("GET", "/")
        body = conn.getresponse().read()
        if b"[Reference]" not in body:
            return False
        if f'[::1]:{relay_port}'.encode() not in body:
            raise ValueError("host does not advertise the loopback relay, rebuild the game")
        return b"State=Lobby" in body
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def launch(role, out, udp_port, ref_port, relay_port, args, tcp_port=0):
    folder = out / role
    folder.mkdir()
    host = role == "Host"
    playing = not (host and args.server)
    render = playing and args.render
    config = folder / "test.cfg"
    launcher = args.host_launcher if host and args.host_launcher else args.launcher
    cmd = [str(launcher) if launcher else "./run.sh", f"/config:{config}"]
    if playing:
        player = folder / (role + ".c4p")
        player.mkdir()
        color = PLAYER_COLORS[ROLES.index(role) - int(args.server)]
        keys = "Control=0\nAutoStopControl=1\nMouse=0\n" if args.keyboard else ""
        (player / "Player.txt").write_text(f"[Player]\nName={role}\n[Preferences]\nColorDw={color}\n{keys}")
        cmd.append(str(player))
    rate = f"ControlRate={args.rate}" if args.rate else ""
    timing_log = "LogNetworkTiming=true" if args.timing_log else ""
    smooth = "SmoothNetworkMotion=false" if args.no_smoothing or (args.smooth_host and not host) else ""
    config.write_text(f"""[General]
LanguageEx="US,DE"
UserPath="{folder}"
[Graphics]
ResolutionX=800
ResolutionY=600
Engine={0 if render else 3}
DisplayMode=Window
{smooth}
[Sound]
Sound=false
Music=false
MenuMusic=false
MenuSound=false
[Network]
{rate}
{timing_log}
WorkPath="{folder}/Network"
PortTCP={tcp_port}
PortUDP={udp_port}
PortDiscovery=0
PortRefServer={ref_port}
ControlMode={args.mode}
LocalName="{role}"
MasterServerSignUp=false
LeagueServerSignUp=false
EnableAutomaticUpdate=false
PuncherAddress=""
EnableUPnP=false
""")
    # Run a few extra frames so inputs at the end of the sample can drain.
    stop = args.frames + args.warmup + (HOST_DRAIN_FRAMES if host else GUEST_DRAIN_FRAMES)
    if args.profile in DEPARTURE_PROFILES and role != ROLES[args.players + int(args.server) - 1]:
        stop += 120  # let the remaining players continue after the last guest exits
    env = dict(os.environ, LC_NET_TEST=f"{relay_port},{stop}",
               SDL_AUDIODRIVER="dummy", NO_PROXY="*", no_proxy="*")
    if playing and args.keyboard:
        env["LC_NET_TEST_KEYS"] = "sweep" if args.sweep_keys else "1"
    else:
        env.pop("LC_NET_TEST_KEYS", None)
    cmd.extend(["/nosignup", "/noruntimejoin"])
    if not render:
        env["SDL_VIDEODRIVER"] = "dummy"
        cmd.append("/console")
    if host:
        scenario = args.scenario
        if scenario == "track":
            scenario = str(shutil.copytree(Path(__file__).with_name("Track.c4s"), folder / "Track.c4s"))
        cmd.extend([scenario, "/network", "/lobby:5"])
    else:
        cmd.append(f"/join:[{LOOPBACK}]:{ref_port}")
    with (out / (role + ".log")).open("wb") as stream:
        # A dedicated console server polls stdin for commands. Keep its
        # pipe open even if the driver itself runs without a terminal.
        return subprocess.Popen(cmd, cwd=launcher.parent if launcher else ROOT,
                                env=env, stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT)


def play(args, out, roles, links):
    # Each player advertises a different relay port. Deliver packets *from*
    # the sender's relay port, so every engine sees distinct UDP peers.
    processes = []
    queue = []
    received = stale_requests = blocked = 0
    last_delivery = collections.defaultdict(float)
    last_ack = collections.defaultdict(int)
    timeout = time.monotonic() + 30 + .10 * (args.frames + args.warmup)
    if args.profile in DEPARTURE_PROFILES:
        timeout += 15  # retain a report even if the departing guest triggers a ping timeout
    with contextlib.ExitStack() as stack:
        def sockets():
            return [stack.enter_context(reserve(socket.SOCK_DGRAM)) for _ in roles]

        relays, games = sockets(), sockets()
        tcp = [stack.enter_context(reserve(socket.SOCK_STREAM)) for _ in roles] if args.tcp_fallback else []
        ports = [s.getsockname()[1] for s in games]
        relay_ports = [s.getsockname()[1] for s in relays]
        ref = stack.enter_context(reserve(socket.SOCK_STREAM))
        ref_port = ref.getsockname()[1]
        ref.close()
        try:
            for i, role in enumerate(roles):
                games[i].close()
                tcp_port = 0
                if tcp:
                    tcp_port = tcp[i].getsockname()[1]
                    tcp[i].close()
                processes.append(launch(role, out, ports[i], ref_port, relay_ports[i], args, tcp_port))
                if i == 0:
                    while not has_reference(ref_port, relay_ports[i]):
                        if processes[0].poll() is not None or time.monotonic() > timeout:
                            raise ValueError("host did not reach lobby")
                        time.sleep(.025)
            running = set(range(len(processes)))
            while running:
                now = time.monotonic()
                for i in list(running):
                    code = processes[i].poll()
                    if code is None:
                        continue
                    running.remove(i)
                    role = roles[i]
                    log = (out / (role + ".log")).read_text(errors="replace")
                    if code or "NET,tick," not in log or "FATAL ERROR" in log:
                        reason = next((line for line in log.splitlines() if "FATAL ERROR" in line),
                                      f"exit code {code}" if code else "exited before the first tick")
                        raise ValueError(f"{role}: {reason}")
                if not running:
                    break
                if now > timeout:
                    raise ValueError("timed out waiting for the games")
                while queue and queue[0][0] <= now:
                    _, _, data, src, dest = heapq.heappop(queue)
                    # Count real resend requests overtaken by a newer ACK.
                    ack, asks = requests(data)
                    stale_requests += sum(nr < last_ack[src, dest] for nr in asks)
                    last_ack[src, dest] = max(last_ack[src, dest], ack)
                    relays[src].sendto(data, (LOOPBACK, ports[dest]))
                wait = min(.05, max(0, queue[0][0] - now)) if queue else .05
                for relay in select.select(relays, [], [], wait)[0]:
                    data, (addr, port, *_) = relay.recvfrom(65535)
                    if addr != LOOPBACK or port not in ports:
                        continue
                    src, dest = ports.index(port), relays.index(relay)
                    if src == dest:
                        continue
                    if args.via_host and src and dest:
                        blocked += 1
                        continue
                    received += 1
                    link = links[min(src, dest), max(src, dest)]
                    now = time.monotonic()
                    delay = link.delay_ms(data, src < dest, now)
                    if delay is None:
                        continue
                    due = now + delay / 1000
                    if link.profile != "reorder" and not (link.profile == "stale" and delay == 1500):
                        due = max(due, last_delivery[src, dest])
                        last_delivery[src, dest] = due
                    heapq.heappush(queue, (due, received, data, src, dest))
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdin.close()
    return received, stale_requests, blocked


def check_transport(stats, tcp_fallback):
    for role, peer in stats.items():
        if tcp_fallback and not peer["tcp_controls"]:
            raise ValueError(f"{role} saw no TCP controls during measurement, try a longer block")
        if not tcp_fallback and peer["tcp_controls"]:
            raise ValueError(f"{role} bypassed the UDP relay via TCP")


def check_timing_log(folder, playing):
    import timing_report
    result = timing_report.read([folder], top=1)
    if result["skipped_rows"] or not any(s["steps"] for s in result["sessions"]):
        raise ValueError(f"{folder.name} has an incomplete timing log")
    if any(s["overruns"] for s in result["sessions"]):
        raise ValueError(f"{folder.name} timing log overrun")
    if playing and not any(s["input_ms"]["samples"] for s in result["sessions"]):
        raise ValueError(f"{folder.name} timing log has no local input timings")


def run(args, out):
    roles = ROLES[:args.players + int(args.server)]
    playing = roles[1:] if args.server else roles
    trigger = fault_control(args.warmup, args.rate or 1)
    if args.profile == "leave-input":
        trigger = departure_tick(args.frames + args.warmup, args.rate or 1)
    uploads = [UploadQueue(*args.uplink) for _ in roles] if args.uplink else []
    offsets = OUTAGES.get(args.profile, {})
    links = {(a, b): Link(route_profile(args.profile, a, b, len(roles) - 1), args.seed + i,
                          trigger + offsets.get((a, b), 0),
                          direct_after=args.tcp_fallback or (args.direct_after if a else 0),
                          uploads=(uploads[a], uploads[b]) if uploads else None, burst_ms=args.burst_ms,
                          route=args.route_links.get(f"{roles[a]}-{roles[b]}"),
                          startup_loss=args.startup_loss if a == 0 else None)
             for i, (a, b) in enumerate(itertools.combinations(range(len(roles)), 2))}
    received, stale_requests, blocked = play(args, out, roles, links)
    if args.profile == "stale" and not stale_requests:
        raise ValueError("the delayed request did not arrive after the ACK, try more frames")
    types = collections.Counter()
    routes = {}
    for (a, b), link in links.items():
        if a == 0 and not link.controls:
            raise ValueError(f"no host controls relayed to {roles[b]}")
        types.update(link.types)
        blocked += link.blocked
        routes[f"{roles[a]}-{roles[b]}"] = dict(profile=link.profile, data=len(link.seen),
                blocked=link.blocked, first_direct_s=link.first_direct_s,
                dropped=link.dropped, repeated=link.repeated, bytes=link.bytes)
    traces = {}
    for role in roles:
        log = (out / (role + ".log")).read_text(errors="replace")
        if args.timing_log:
            check_timing_log(out / role, role in playing)
        if args.keyboard and role in playing and "NET,key," not in log:
            raise ValueError(f"{role} did not send SDL key events")
        traces[role] = read_trace(log)
    first, last = args.warmup, args.frames + args.warmup
    starts = check_peers(list(traces.values()), first, last, args.server)
    for role in playing:
        check_inputs(traces[role], first, last)
    if args.profile in ("recovery", "stale") and not traces["Client"].requested_fragments:
        raise ValueError("client did not report the observed repair request")
    if not traces["Host"].states:
        raise ValueError("missing object checksums, rebuild the game")
    if not traces["Host"].settings or len({t.settings for t in traces.values()}) != 1:
        raise ValueError("missing or inconsistent game settings, rebuild the game")
    rate, mode, frame_ms = traces["Host"].settings
    if (args.rate and args.rate != rate) or args.mode != mode:
        raise ValueError(f"unexpected control rate {rate} or mode {mode}")
    if args.profile in TIMED_FAULTS and (trigger - 1) * rate < first:
        raise ValueError("fault occurred before measurement, specify the host rate")
    for (a, b), link in links.items():
        try:
            direct = mode == 0 and (a == 0 or not args.via_host)
            link.validate(math.ceil(last / rate), require_direct=direct)
        except ValueError as exc:
            raise ValueError(f"{roles[a]}-{roles[b]}: {exc}") from exc
    timelines = {role: [] for role in roles}
    stats = {role: summarize(t, first, last, timelines[role], traces.values(), starts) for role, t in traces.items()}
    check_transport(stats, args.tcp_fallback)
    if not all(stats[r]["inputs"] for r in playing) or len({traces[r].inputs[0][2] for r in playing}) != args.players:
        raise ValueError("expected local movement inputs from every player")
    if args.render and not all(stats[r]["present_fps"] for r in playing):
        raise ValueError("no rendered frame timings")
    # Use the same cutoff for every sender, even the host which did
    # not lose its direct connection to either guest.
    outage = min((links[key].outage_start for key in offsets), default=None)
    result = dict(profile=args.profile, link=args.link, seed=args.seed, rate=rate, mode=mode, frame_ms=frame_ms,
                  route_links=args.route_links, uplink=args.uplink, startup_loss=args.startup_loss,
                  uploads={role: q.stats(outage) for role, q in zip(roles, uploads)},
                  frames=args.frames, warmup=args.warmup, render=args.render, keyboard=args.keyboard,
                  sweep_keys=args.sweep_keys, server=args.server, timing_log=args.timing_log,
                  scenario=args.scenario, packets=received, udp_payload_bytes=sum(link.bytes for link in links.values()),
                  repeated_data=sum(link.repeated for link in links.values()), packet_types=dict(types),
                  fault_control=trigger if args.profile in TIMED_FAULTS or args.profile == "leave-input" else None,
                  burst_ms=args.burst_ms,
                  host_fault_clock=args.profile in HOST_FAULTS,
                  smoothing="off" if args.no_smoothing else "host" if args.smooth_host else "default",
                  dropped=sum(link.dropped for link in links.values()), stale_requests=stale_requests,
                  via_host=args.via_host, direct_after=args.direct_after, tcp_fallback=args.tcp_fallback,
                  blocked=blocked, routes=routes, peers=stats)
    if args.profile in DEPARTURE_PROFILES:
        # Preserve the normal same-length timelines. Measure the transition
        # separately and require another 60 synchronized steps afterwards.
        remaining = list(traces.values())[:-1]
        check_peers(remaining, last + 72, last + 132, args.server)
        for trace in remaining[int(args.server):]:
            check_inputs(trace, last + 72, last + 132)
        result["departure_gap_ms"] = max(summarize(t, last, last + 132)["max_ms"] for t in remaining)
    write_report(out, result, timelines)
    return result


def failures(peers, limits, server=False):
    return [f"{role} {name} {stats[name]} exceeds {limit}"
            for role, stats in peers.items() for name, limit in limits.items()
            if not (server and role == "Host" and name.startswith(("input_", "present_", "motion_")))
            if limit is not None and (stats[name] is None or stats[name] > limit)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile", choices=[*PROFILES, "mixed", "two-outages"], help="network preset (default wan)")
    profile.add_argument("--burst-ms", type=int, metavar="MS",
                         help="use the burst profile with a custom outage duration (default 6 ms)")
    profile.add_argument("--link", type=float, nargs=3, metavar=("RTT_MS", "JITTER_MS", "LOSS_PCT"),
                         help="custom round trip, uniform one-way jitter (+/- ms) and percent packet loss")
    parser.add_argument("--route", action="append", nargs=5, default=[],
                        metavar=("FROM", "TO", "RTT_MS", "JITTER_MS", "LOSS_PCT"),
                        help="replace base link settings between two peers, e.g. Client Client2 150 8 0")
    parser.add_argument("--uplink", type=int, nargs=2, metavar=("KBPS", "QUEUE_MS"),
                        help="limit each machine's total UDP upload during play and drop excess traffic")
    parser.add_argument("--players", type=int, choices=range(2, len(PLAYER_COLORS) + 1), default=2)
    parser.add_argument("--startup-loss", choices=STARTUP_LOSS,
                        help="drop the last fragment and selected later host datagrams on each guest link")
    parser.add_argument("--server", action="store_true", help="add a headless host with no local player")
    routing = parser.add_mutually_exclusive_group()
    routing.add_argument("--via-host", action="store_true", help="block direct connections between clients")
    routing.add_argument("--direct-after", type=int, default=0, metavar="SECONDS",
                         help="initially block direct client connections, then require controls in both directions")
    routing.add_argument("--tcp-fallback", type=int, default=0, metavar="SECONDS",
                         help="start on unshaped loopback TCP, then open UDP and require direct controls")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--frames", type=int, default=500)
    parser.add_argument("--warmup", type=int, default=80)
    parser.add_argument("--rate", type=int, choices=range(1, 21), help="override the default control rate")
    parser.add_argument("--mode", type=int, choices=(0, 1, 2), default=0)
    parser.add_argument("--render", action="store_true")
    smoothing = parser.add_mutually_exclusive_group()
    smoothing.add_argument("--no-smoothing", action="store_true", help="disable network motion smoothing")
    smoothing.add_argument("--smooth-host", action="store_true", help="disable smoothing on clients only")
    parser.add_argument("--keyboard", action="store_true", help="send SDL key events in the windowed game")
    parser.add_argument("--sweep-keys", action="store_true", help="vary SDL event timing across a simulation step")
    parser.add_argument("--timing-log", action="store_true", help="also save the in-game diagnostic files for each peer")
    parser.add_argument("--scenario", default="Worlds.c4f/Lavacaves.c4s",
                        help="scenario path or 'track' for long runs on flat terrain")
    parser.add_argument("--out", type=Path, help="new directory for both logs and JSON")
    parser.add_argument("--launcher", type=Path, help="game launcher or executable in a prepared game directory")
    parser.add_argument("--host-launcher", type=Path, help="override the launcher for the host only")
    parser.add_argument("--max-p99-ms", type=float)
    parser.add_argument("--max-input-ms", type=float)
    parser.add_argument("--max-input-remote-ms", type=float, help="P95 from local input to execution by the last other player")
    parser.add_argument("--max-input-draw-ms", type=float, help="P95 from local input to first completed draw")
    parser.add_argument("--max-p99-present-ms", type=float, help="P99 interval between completed draws")
    parser.add_argument("--max-motion-gap-ms", type=float, help="longest gap between draws with visible movement")
    parser.add_argument("--max-motion-jitter-ms", type=float, help="limit P95 change between consecutive motion gaps")
    parser.add_argument("--max-input-move-ms", type=float, help="P95 from a left or right press to the first pixel of movement")
    parser.add_argument("--max-gap-ms", type=float)
    parser.add_argument("--max-step-lag-ms", type=float, help="maximum delay behind the first peer to advance each step")
    parser.add_argument("--max-hitches", type=int)
    parser.add_argument("--max-queue-drops", type=int, help="maximum packets dropped by each sender's upload queue")
    parser.add_argument("--max-recovery-drops", type=int,
                        help="maximum upload queue drops per sender from the first peer outage to shutdown")
    parser.add_argument("--min-present-fps", type=float)
    parser.add_argument("--min-motion-fps", type=float, help="minimum draws per second with visible object movement")
    args = parser.parse_args()
    if args.burst_ms is not None:
        if args.burst_ms <= 0:
            parser.error("--burst-ms needs a positive duration in ms")
        args.profile = "burst"
    elif args.profile == "burst":
        args.burst_ms = 6
    try:
        args.route_links = route_settings(args.route, ROLES[:args.players + int(args.server)])
    except ValueError as exc:
        parser.error(str(exc))
    if args.uplink and min(args.uplink) <= 0:
        parser.error("--uplink needs a positive rate in kbit/s and a positive queue limit in ms")
    if args.max_queue_drops is not None and (not args.uplink or args.max_queue_drops < 0):
        parser.error("--max-queue-drops needs --uplink and a nonnegative limit")
    if args.max_recovery_drops is not None and (
            not args.uplink or args.profile not in OUTAGES or args.max_recovery_drops < 0):
        parser.error("--max-recovery-drops needs a peer outage, --uplink and a nonnegative limit")
    for key in ("launcher", "host_launcher"):
        launcher = getattr(args, key)
        if launcher:
            if not launcher.is_file():
                parser.error(f"could not find game launcher {launcher}")
            setattr(args, key, launcher.resolve())
    if args.link:
        try:
            args.profile, settings = custom_profile(*args.link)
        except ValueError as exc:
            parser.error(str(exc))
        PROFILES[args.profile] = settings
    elif not args.profile:
        args.profile = "wan"
    if args.sweep_keys:
        args.keyboard = True
    if args.profile in OUTAGES or args.profile == "leave-input":
        guests = 4 if args.profile == "two-outages" else 2
        if (args.players + args.server <= guests or args.via_host or args.direct_after or args.tcp_fallback
                or args.mode != 0):
            parser.error(f"{args.profile} needs {guests} directly connected guests in decentralized mode")
    if (args.via_host or args.direct_after) and not args.server and args.players < 3:
        parser.error("host forwarding requires at least two clients (use --server or at least three players)")
    if args.server and args.smooth_host:
        parser.error("the non-playing server does not render")
    if min(args.direct_after, args.tcp_fallback) < 0 or ((args.direct_after or args.tcp_fallback) and args.mode != 0):
        parser.error("temporary blocks need positive seconds and decentralized controls")
    if (args.keyboard or args.no_smoothing or args.smooth_host or args.min_present_fps is not None
            or args.min_motion_fps is not None or args.max_motion_gap_ms is not None
            or args.max_motion_jitter_ms is not None
            or args.max_input_move_ms is not None or args.max_input_draw_ms is not None or args.max_p99_present_ms is not None):
        args.render = True
    if args.frames < 40 or args.warmup < 10:
        parser.error("need at least 40 frames and 10 warmup frames")
    if args.out:
        out = args.out.resolve()
        out.mkdir(parents=True)
    else:
        out = Path(tempfile.mkdtemp(prefix="lc-network-")).resolve()
    print(f"Network benchmark in {out}", file=sys.stderr, flush=True)
    try:
        result = run(args, out)
    except (ValueError, OSError) as exc:
        print(f"FAILED: {exc} (see {out}/*.log)", file=sys.stderr)
        return 1
    summary = json.dumps(result, indent=2)
    print(summary)
    (out / "summary.json").write_text(summary + "\n")
    errors = failures(result["peers"], dict(p99_ms=args.max_p99_ms, step_lag_max_ms=args.max_step_lag_ms,
                      input_p95_ms=args.max_input_ms, max_ms=args.max_gap_ms,
                      input_remote_p95_ms=args.max_input_remote_ms,
                      input_draw_p95_ms=args.max_input_draw_ms, present_p99_ms=args.max_p99_present_ms,
                      motion_gap_max_ms=args.max_motion_gap_ms,
                      motion_jitter_p95_ms=args.max_motion_jitter_ms,
                      input_move_p95_ms=args.max_input_move_ms,
                      hitches=args.max_hitches), server=args.server)
    queue_limits = dict(dropped=args.max_queue_drops, recovery_drops=args.max_recovery_drops)
    for failure in failures(result["uploads"], queue_limits):
        errors.append("upload queue " + failure)
    for role, stats in result["peers"].items():
        if args.server and role == "Host":
            continue
        for field, minimum in (("present_fps", args.min_present_fps), ("motion_fps", args.min_motion_fps)):
            if minimum is not None and (stats[field] is None or stats[field] < minimum):
                errors.append(f"{role} {field} {stats[field]} below {minimum}")
    if result.get("departure_gap_ms", 0) > 1000:
        errors.append(f"departure interrupted play for {result['departure_gap_ms']} ms")
    for error in errors:
        print(f"FAILED: {error}", file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Read the same compact timing rows written by C4NetworkTimingLog."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

import timing_report


def frame(number, gap=28, waited=False, session=101, assisted=None, ms=None, peer=2, work=3, draws=2, draw_gap=14):
    if assisted is None:
        assisted = waited
    if ms is None:
        ms = number * 28
    return (f"F1,{session},{peer},{ms},{number},28,{gap},{work},{draws},{draw_gap},1,0,2,{number-1},"
            f"{int(waited)},{37 if waited else -18},0,35,1,{int(assisted)},4,60\n")


class TimingLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, data):
        file = self.root / name
        file.write_text(data, encoding="ascii")
        return file

    def test_follow_rotation_and_keep_sessions_separate(self):
        self.write("NetworkTiming.4.log", frame(1, -1) + frame(2))
        old = self.write("NetworkTiming.1.log", frame(3, 42) + frame(4, 80, True))
        current = self.write("NetworkTiming.log", "M1,101,2,130,4\n" + frame(5, 43) + frame(1, -1, session=102))
        self.write("Clonk.log", "Unrelated game output\n")
        report = timing_report.read([self.root, current, old])
        self.assertEqual(report["files"], 3)
        self.assertEqual(report["skipped_rows"], 0)
        first, second = report["sessions"]
        self.assertEqual((first["peer"], first["session"], second["session"]), (2, 101, 102))
        self.assertEqual((first["steps"], first["intervals"], first["missing_frames"]), (5, 4, 0))
        self.assertEqual((first["hitches"], first["with_wait"], first["extra_ms"]), (2, 1, 67))
        self.assertEqual(first["assisted"], 1)
        self.assertEqual(first["gap_ms"]["p99"], 80)
        self.assertEqual(first["input_ms"]["p95"], 60)
        self.assertEqual(first["queue_ms"]["p95"], 4)
        self.assertEqual(first["marks"][0]["worst_frame"], 4)
        self.assertEqual(first["worst"][0]["frame"], 4)
        self.assertEqual(first["worst"][0]["previous_work_ms"], 3)
        self.assertEqual(first["worst"][0]["last_peer"], 1)
        self.assertEqual(second["intervals"], 0)
        self.assertIsNone(second["gap_ms"]["p95"])

    def test_draw_rate_and_paired_draw_spacing_survive_rotation(self):
        self.write("NetworkTiming.1.log", frame(1, -1))
        # Two draws in 28 + 5 - 3 = 30 ms. The longest gap is 19,
        # so the shorter one is 11, and the difference is 8.
        pair = frame(2, work=5, draw_gap=19)
        # This pair took 26 ms. The two gaps were equal.
        steady = frame(3, draw_gap=13)
        self.write("NetworkTiming.log", pair + steady)
        report = timing_report.read([self.root])
        s, = report["sessions"]
        self.assertEqual(s["draws_per_second"], 71.43)
        self.assertEqual(s["paired_draw_delta_ms"]["samples"], 2)
        self.assertEqual(s["paired_draw_delta_ms"]["p50"], 0)
        self.assertEqual(s["paired_draw_delta_ms"]["p95"], 8)
        with redirect_stdout(io.StringIO()) as output:
            timing_report.describe(report)
        self.assertIn("71.43 draws/s", output.getvalue())
        self.assertIn("paired_draw_delta_ms", output.getvalue())
        clipped, = timing_report.read([self.root], first=2)["sessions"]
        self.assertEqual(clipped["paired_draw_delta_ms"]["samples"], 1)

    def test_skip_waits_and_incomplete_pairs_when_measuring_draw_spacing(self):
        silent = frame(1, -1, draws=0, draw_gap=0)
        waited = frame(3, 60, True, draw_gap=40)
        impossible = frame(4, draw_gap=13)
        self.write("NetworkTiming.log", silent + frame(2) + waited + impossible + frame(6) + frame(7, -1) +
                   frame(1, -1, session=102, draws=0, draw_gap=0) +
                   frame(2, session=102, draws=0, draw_gap=0))
        match, server = timing_report.read([self.root])["sessions"]
        self.assertEqual(match["paired_draw_delta_ms"]["samples"], 0)
        self.assertIsNone(server["draws_per_second"])
        self.assertIsNone(server["paired_draw_delta_ms"]["p95"])

    def test_requests_name_the_missing_peer_even_when_the_host_finished_the_turn(self):
        self.write("NetworkTiming.1.log", frame(7, ms=196) + "R1,101,2,360,7,7,3\n")
        self.write("NetworkTiming.log",
                   "R1,101,2,517,7,7,1\nM1,101,2,518,7\n" +
                   frame(8, 400, True, ms=596).replace(",35,1,1,", ",35,0,1,") +
                   "R1,101,2,600,8,7,4\n" + frame(9, ms=624) +
                   "R1,101,2,801,9,9,5\n")
        report = timing_report.read([self.root], inspect=[8, 9])
        self.assertEqual(report["skipped_rows"], 0)
        session, = report["sessions"]
        self.assertEqual(session["replay_requests"], 4)
        step, next_step = session["inspected"]
        self.assertEqual(step["last_peer"], 0)
        self.assertEqual(step["replay_requests"], [{"offset_ms": -236, "peer": 3},
                                                   {"offset_ms": -79, "peer": 1}])
        self.assertEqual(session["marks"][0]["worst_step"], step)
        self.assertEqual(next_step["replay_requests"], [])
        self.assertEqual(session["pending_requests"], [{"frame": 9, "tick": 9, "peer": 5, "elapsed_ms": 801}])
        with redirect_stdout(io.StringIO()) as output:
            timing_report.describe(report)
        self.assertIn("-236 ms  asked host for tick 7, missing peer 3", output.getvalue())
        self.assertIn("frame 9, asked host for tick 9, missing peer 5", output.getvalue())

    def test_mark_keeps_nearby_link_samples_when_top_gap_changes(self):
        self.write("NetworkTiming.1.log",
                   "L1,101,2,500,17,1,u,71,0,1800,1200\n"
                   "L1,101,2,500,17,0,u,64,1,1600,1300\n"
                   "P1,101,2,500,17,1,0,12,0\n" +
                   frame(18) + frame(21, 100, True) + "M1,101,2,600,21\n")
        self.write("NetworkTiming.log",
                   "L1,101,2,1500,52,1,f,-1,-1,-1,-1\n"
                   "L1,101,2,1500,52,0,u,72,5,1700,1300\n"
                   "L1,102,2,1500,52,0,t,171,0,1600,1300\n"
                   "P1,101,2,1500,52,1,0,15,0\n"
                   "L1,101,2,2500,88,0,u,75,7,1600,1300\n" +
                   frame(90, 150))
        session = timing_report.read([self.root], top=1)["sessions"][0]
        mark, = session["marks"]
        event = mark["worst_step"]
        self.assertEqual((mark["worst_frame"], event["frame"], event["last_peer"]), (21, 21, 1))
        self.assertTrue(event["waited"])
        self.assertEqual([(r["peer"], r["offset_ms"], r["route"], r["ping_ms"], r["requests"])
                          for r in event["routes"]],
                         [(1, -88, "udp", 71, 0), (0, -88, "udp", 64, 1),
                          (1, 912, "forwarded", None, None), (0, 912, "udp", 72, 5)])
        self.assertEqual(session["worst"][0]["frame"], 90)
        route, = session["worst"][0]["routes"]
        self.assertEqual((route["peer"], route["offset_ms"], route["requests"]), (0, -20, 7))
        with redirect_stdout(io.StringIO()) as output:
            timing_report.describe(dict(files=2, skipped_rows=0, sessions=[session]))
        text = output.getvalue()
        self.assertIn("Frame 21  gap 100 ms", text)
        self.assertIn("-88 ms  peer 1 udp, RTT 71 ms, requests 0", text)
        self.assertIn("+912 ms  peer 1 forwarded", text)
        self.assertIn("+912 ms  peer 0 udp, RTT 72 ms, requests 5", text)
        self.assertNotIn("171 ms", text)

    def test_do_not_attribute_stale_link_samples_or_a_pre_reset_pause(self):
        path = self.write("Client.log",
                          "L1,101,2,100,1,1,u,77,18,1500,1300\n" +
                          frame(80, 140, True) + frame(81, -1) +
                          "M1,101,2,2300,81\n"
                          "L1,101,2,5000,90,1,u,80,0,1900,1100\n")
        session, = timing_report.read([path])["sessions"]
        self.assertIsNone(session["marks"][0]["worst_step"])
        self.assertEqual(session["worst"][0]["routes"], [])

    def test_mark_while_waiting_includes_an_already_long_gap_across_rotation(self):
        self.write("NetworkTiming.1.log", frame(10) +
                   "M1,101,2,300,10\n"  # only 20 ms into the next step
                   "M1,101,2,350,10\n"
                   "M1,101,2,430,10\n")
        self.write("NetworkTiming.log",
                   frame(11, 240, True, ms=520) +
                   "L1,101,2,680,16,1,u,77,2,2000,3100\n" + frame(40, 300, True))
        report = timing_report.read([self.root], top=1)
        session, = report["sessions"]
        self.assertEqual(session["worst"][0]["frame"], 40)
        early, first, second = session["marks"]
        self.assertEqual(early["worst_frame"], 10)
        for mark in (first, second):
            self.assertEqual((mark["worst_frame"], mark["gap_ms"]), (11, 240))
            self.assertEqual(mark["worst_step"]["routes"][0]["requests"], 2)
        with redirect_stdout(io.StringIO()) as output:
            timing_report.describe(report)
        self.assertEqual(output.getvalue().count("in progress at mark"), 2)
        self.assertEqual(output.getvalue().count("Frame 11  gap 240 ms"), 1)

    def test_mark_does_not_follow_a_reset_or_a_missing_frame(self):
        path = self.write("Client.log",
                          frame(10) + "M1,101,2,360,10\n" + frame(11, -1, ms=380) +
                          frame(12, 280, ms=660) + "M1,101,2,750,12\n" + frame(22, 400, ms=1312))
        session, = timing_report.read([path])["sessions"]
        self.assertEqual([m["worst_frame"] for m in session["marks"]], [10, 12])

    def test_link_change_incomplete_wait_and_damaged_tail(self):
        file = self.write("Client.log", frame(10) + frame(13) +
                          "L1,101,2,1200,13,1,u,75,3,2000,3100\n"
                          "L1,101,2,2200,13,1,f,-1,-1,-1,-1\n"
                          "P1,101,2,2200,13,1,1,1820,5\n"
                          "P1,101,2,4200,13,0,0,3820,6\n"
                          "L1,101,2,2200,13,1,other,-1,-1,-1,-1\n"
                          "not a row\nF1,101,2,2200")
        report = timing_report.read([file])
        self.assertEqual(report["skipped_rows"], 3)
        session, = report["sessions"]
        self.assertEqual(session["missing_frames"], 2)
        self.assertEqual(session["longest_pending_ms"], 1820)
        self.assertEqual(session["overruns"], 6)
        peer, = session["links"]
        self.assertEqual(peer["routes"], {"udp": 1, "forwarded": 1})
        self.assertEqual(peer["ping_ms"]["p95"], 75)
        self.assertEqual(peer["max_requests"], 3)
        self.assertNotIn("other", json.dumps(report))

    def test_distinct_clients_and_window_around_mark(self):
        a = self.write("a.log", frame(30, 128, True) + frame(31, 31) + frame(32, 54))
        b = self.write("b.log", "P1,105,3,2200,31,1,1,2100,0\n")
        first, second = timing_report.read([a, b], first=31, top=1)["sessions"]
        self.assertEqual(first["hitches"], 1)
        self.assertEqual([w["frame"] for w in first["worst"]], [32])
        self.assertEqual(second["steps"], 0)
        self.assertEqual(second["longest_pending_ms"], 2100)
        self.assertEqual(timing_report.read([a], last=31)["sessions"][0]["steps"], 2)

    def test_compare_durations_with_unrelated_clocks_and_file_rotation(self):
        self.write("NetworkTiming.1.log", frame(10, ms=1530) + frame(11, ms=1558))
        self.write("NetworkTiming.log", frame(12, 105, ms=1663))
        other = self.write("guest.log", "".join(frame(i, ms=9000 + i * 28, peer=3) for i in range(10, 13)))
        result = timing_report.read([self.root, other], inspect=[12, 10, 11, 12])
        a, b = result["sessions"]
        self.assertEqual(a["spans"], [dict(first=10, last=11, duration_ms=28),
                                      dict(first=10, last=12, duration_ms=133)])
        self.assertEqual(b["spans"][-1], dict(first=10, last=12, duration_ms=56))
        with redirect_stdout(io.StringIO()) as output:
            timing_report.describe(result)
        self.assertIn("Frames 10 to 12 took 133 ms", output.getvalue())

    def test_do_not_time_across_resets_missing_steps_or_a_missing_start(self):
        for middle in ["", frame(3, -1), frame(3, session=202)]:
            with self.subTest(middle=middle):
                path = self.write("guest.log", frame(2) + middle + frame(4) + frame(5))
                for s in timing_report.read([path], inspect=[2, 4, 5])["sessions"]:
                    self.assertEqual(s["spans"], [])
        path = self.write("guest.log", frame(2) + frame(3))
        self.assertEqual(timing_report.read([path], inspect=[1, 2, 3])["sessions"][0]["spans"], [])

    def test_inspect_the_same_step_on_other_machines_with_link_and_work_context(self):
        a = self.write("a.log",
                       "L1,101,2,236,8,1,u,77,0,2000,3100\n" + frame(9) + frame(10) +
                       "L1,101,2,1236,42,1,u,80,2,2000,3100\n" + frame(50, 93))
        # A different clock and different local recording ID. Match by frame.
        b = self.write("b.log", frame(10, 170, True, session=202, ms=9876, peer=1))
        result = timing_report.read([a, b], top=1, inspect=[10, 10, 50])
        first, second = result["sessions"]
        self.assertEqual([r["frame"] for r in first["inspected"]], [10, 50])
        self.assertEqual(first["worst"][0]["frame"], 50)
        event = first["inspected"][0]
        self.assertEqual((event["gap_ms"], event["previous_work_ms"], event["tick"]), (28, 3, 9))
        self.assertEqual((event["input_ms"], event["queue_ms"]), (60, 4))
        self.assertEqual([r["offset_ms"] for r in event["routes"]], [-44, 956])
        self.assertEqual(second["inspected"][0]["gap_ms"], 170)
        self.assertEqual(second["unavailable"], [50])
        with redirect_stdout(io.StringIO()) as output:
            timing_report.describe(result)
        self.assertIn("No interval for frame 50", output.getvalue())
        self.assertEqual(output.getvalue().count("Frame 10  gap"), 2)
        self.assertEqual(output.getvalue().count("Frame 50  gap"), 1)

    def test_inspect_requires_completed_intervals_in_the_selected_range(self):
        path = self.write("a.log", frame(1, -1) + frame(2) + frame(3))
        session, = timing_report.read([path], last=2, inspect=[1, 2, 3])["sessions"]
        self.assertEqual(session["unavailable"], [1, 3])
        self.assertEqual([r["frame"] for r in session["inspected"]], [2])
        with self.assertRaisesRegex(ValueError, "nonnegative"):
            timing_report.read([path], inspect=[-1])

    def test_single_file_does_not_read_siblings_or_disclose_invalid_rows(self):
        self.write("NetworkTiming.1.log", frame(7))
        path = self.write("NetworkTiming.log", frame(8) + "name or chat\n")
        result = timing_report.read([path])
        self.assertEqual(result["files"], 1)
        self.assertEqual(result["sessions"][0]["steps"], 1)
        self.assertNotIn("name or chat", json.dumps(result))

    def test_bad_directory_and_non_timing_file(self):
        with self.assertRaises(ValueError):
            timing_report.read([self.root])
        with self.assertRaises(ValueError):
            timing_report.read([self.write("bad.log", "ordinary game log\n")])

    def test_forwarded_control_names_the_server_connection_even_without_repairs(self):
        path = self.write("Client.log",
                          "L1,101,2,500,17,1,f,-1,-1,-1,-1\n"
                          "L1,101,2,500,17,0,u,128,0,1800,1200\n" +
                          frame(20, 107, True, assisted=False) +
                          "M1,101,2,565,20\n")
        with redirect_stdout(io.StringIO()) as output:
            timing_report.describe(timing_report.read([path]))
        text = output.getvalue()
        self.assertIn("peer 1 forwarded", text)
        self.assertIn("peer 0 udp, RTT 128 ms, requests 0", text)
        self.assertEqual(text.count("Frame 20  gap 107 ms"), 1)

    def test_forwarded_route_has_no_direct_measurements(self):
        path = self.write("forwarded.log", frame(1) + "L1,101,2,1000,1,7,f,-1,-1,-1,-1\n")
        result = timing_report.read([path])
        link, = result["sessions"][0]["links"]
        self.assertIsNone(link["max_requests"])
        self.assertIsNone(link["max_in_bytes_s"])
        self.assertIsNone(link["max_out_bytes_s"])
        with self.assertRaises(ValueError):
            timing_report.read([path, self.root / "missing.log"])


if __name__ == "__main__":
    unittest.main()

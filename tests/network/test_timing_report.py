#!/usr/bin/env python3
"""Read the same compact timing rows written by C4NetworkTimingLog."""

import json
from pathlib import Path
import tempfile
import unittest

import timing_report


def frame(number, gap=28, waited=False, session=101):
    return (f"F1,{session},2,{number*28},{number},28,{gap},3,2,14,1,0,2,{number-1},"
            f"{int(waited)},{37 if waited else -18},0,35,1,{int(waited)},4,60\n")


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

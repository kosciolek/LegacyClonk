import json
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import netbench
import compare
import suite


class SuiteTests(unittest.TestCase):
    def test_selected_cases_can_reuse_a_partial_baseline(self):
        names = suite.select_cases(["wan", "server-outage", "wan"])
        self.assertEqual(names, ["wan", "server-outage"])
        self.assertEqual(len(suite.select_cases(None)), 8)
        self.assertNotIn("server-outage", suite.select_cases(None))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in names:
                (root / name).mkdir()
                (root / name / "summary.json").write_text(json.dumps({"seed": 19, "sweep_keys": False}))
            suite.check_baseline(root, 19, False, names)
            with self.assertRaisesRegex(ValueError, "complete"):
                suite.check_baseline(root, 19, False, ["server-outage", "relay"])

    def test_guest_join_checks_latency_before_a_six_second_retry_can_hide_it(self):
        args = suite.arguments("server-join", 19, False)
        self.assertIn("--server", args)
        self.assertNotIn("server-join", suite.select_cases(None))
        self.assertLessEqual(int(args[args.index("--warmup") + 1]), 10)
        self.assertLessEqual(int(args[args.index("--frames") + 1]), 200)
        self.assertIn("--route Host Client2 260 0 0", " ".join(args))
        self.assertIn("--route Client Client2 25 0 0", " ".join(args))
        budget = float(args[args.index("--max-input-ms") + 1])
        self.assertLess(170, budget)
        self.assertLess(budget, 280)

    def test_distant_server_limits_both_players_after_warmup(self):
        self.assertNotIn("distant-server", suite.select_cases(None))
        for sweep in (False, True):
            args = suite.arguments("distant-server", 23, sweep)
            self.assertIn("--server", args)
            self.assertIn("--link 150 15 0", " ".join(args))
            self.assertIn("--route Client Client2 25 3 0", " ".join(args))
            self.assertGreaterEqual(int(args[args.index("--warmup") + 1]), 150)
            self.assertIn("--max-input-remote-ms", args)
            self.assertLess(float(args[args.index("--max-input-remote-ms") + 1]), 140)
            local = "--max-input-draw-ms" if sweep else "--max-input-ms"
            self.assertLess(float(args[args.index(local) + 1]), 110)

    def test_recovery_cases_exercise_departures_and_live_links(self):
        for name, profile in [("server-outage", "peer-outage"), ("group-outage", "peer-outage"),
                              ("server-exit", "leave-input"), ("group-exit", "leave")]:
            args = suite.arguments(name, 19, False)
            self.assertEqual(args[args.index("--profile") + 1], profile)
            if name.startswith("server"):
                self.assertIn("--server", args)
            if profile == "peer-outage":
                self.assertEqual(args[args.index("--max-gap-ms") + 1], "750")

    def test_outage_cases_bound_queue_drops_on_every_upload(self):
        for case, kbps in [("server-upload", 128), ("group-upload", 512)]:
            args = suite.arguments(case, 23, False)
            self.assertIn("--server", args)
            self.assertEqual(args[args.index("--profile") + 1], "peer-outage")
            self.assertEqual(args[args.index("--uplink") + 1], str(kbps))
            self.assertEqual(args[args.index("--max-queue-drops") + 1], "0")
            self.assertNotIn(case, suite.select_cases(None))
        queues = {"Host": {"dropped": 1}, "Client": {"dropped": 0}, "Client2": {"dropped": 2}}
        self.assertEqual(netbench.failures(queues, {"dropped": 0}),
                         ["Host dropped 1 exceeds 0", "Client2 dropped 2 exceeds 0"])
        self.assertEqual(netbench.failures(queues, {"dropped": None}), [])

    def test_distant_outage_checks_the_server_upload_after_shortening_guest_queues(self):
        self.assertNotIn("distant-upload", suite.select_cases(None))
        for sweep in (True, False):
            args = suite.arguments("distant-upload", 23, sweep)
            self.assertIn("--server", args)
            self.assertIn("--profile peer-outage", " ".join(args))
            for peer in ("Client", "Client2"):
                self.assertIn(f"--route Host {peer} 150 15 0", " ".join(args))
            self.assertIn("--route Client Client2 25 3 0", " ".join(args))
            self.assertIn("--uplink 128 100", " ".join(args))
            self.assertGreaterEqual(int(args[args.index("--warmup") + 1]), 150)
            self.assertEqual(args[args.index("--max-queue-drops") + 1], "0")

    def test_startup_loss_precedes_the_outage_on_the_guest_link(self):
        self.assertNotIn("startup-upload", suite.select_cases(None))
        for sweep in (True, False):
            args = suite.arguments("startup-upload", 23, sweep)
            self.assertIn("--server --profile peer-outage", " ".join(args))
            self.assertIn("--startup-loss early", " ".join(args))
            self.assertIn("--uplink 96 100", " ".join(args))
            self.assertGreaterEqual(int(args[args.index("--warmup") + 1]), 150)
            self.assertIn("--max-recovery-drops", args)

    def test_large_group_checks_each_queue_from_the_outage_onward(self):
        self.assertNotIn("eight-upload", suite.select_cases(None))
        for sweep in (True, False):
            args = suite.arguments("eight-upload", 23, sweep)
            self.assertIn("--server", args)
            self.assertIn("--players 8", " ".join(args))
            self.assertIn("--profile peer-outage", " ".join(args))
            self.assertIn("--uplink 512 100", " ".join(args))
            self.assertIn("--max-recovery-drops 0", " ".join(args))
            self.assertNotIn("--max-queue-drops", args)

    def test_outage_between_nearby_guests_with_a_distant_server(self):
        self.assertNotIn("unequal-outage", suite.select_cases(None))
        for sweep in (False, True):
            args = suite.arguments("unequal-outage", 19, sweep)
            self.assertIn("--server --players 4 --profile peer-outage", " ".join(args))
            self.assertIn("--route Client Client2 25 3 0", " ".join(args))
            self.assertEqual(args[args.index("--max-gap-ms") + 1], "550")
            self.assertEqual(args[args.index("--warmup") + 1], "180")
            if sweep:
                self.assertEqual(args[args.index("--max-motion-gap-ms") + 1], "550")

    def test_two_outages_require_four_guests_with_direct_routes(self):
        for args in (["--players", "4"], ["--server", "--players", "3"], ["--players", "5", "--via-host"]):
            with self.subTest(args=args), patch("sys.stderr"), \
                    patch("sys.argv", ["netbench", "--profile", "two-outages", *args]), patch("netbench.play") as play:
                with self.assertRaises(SystemExit):
                    netbench.main()
                play.assert_not_called()

    def test_two_outages_cut_separate_pairs_a_few_turns_apart(self):
        self.assertNotIn("two-outages", suite.select_cases(None))
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["netbench", *suite.arguments("two-outages", 23, False), "--out", str(Path(tmp) / "game")]
            self.assertEqual(argv[argv.index("--max-gap-ms") + 1], "750")
            with patch("sys.argv", argv), patch("builtins.print"), \
                    patch("netbench.play", side_effect=RuntimeError("captured")) as play:
                with self.assertRaisesRegex(RuntimeError, "captured"):
                    netbench.main()
            args, _, roles, links = play.call_args.args
            self.assertEqual(roles, netbench.ROLES[:5])
            self.assertTrue(args.server)
            faults = {key: link.trigger for key, link in links.items() if link.profile == "peer-outage"}
            first = netbench.fault_control(args.warmup, 1)
            self.assertEqual(faults, {(1, 2): first, (3, 4): first + 3})

    def test_console_launcher_only_overrides_nonplaying_hosts(self):
        executable = Path("server build") / "run.sh"
        for case in suite.CASES:
            args = suite.arguments(case, 7, True, executable)
            if "--server" in args:
                self.assertEqual(args[args.index("--host-launcher") + 1], str(executable))
            else:
                self.assertNotIn("--host-launcher", args)

    def test_server_contributes_pacing_but_has_no_keyboard_or_draw(self):
        client = dict(fps=35, p99_ms=30, max_ms=43, hitches=1, hitch_excess_ms=15,
                      input_p95_ms=83, input_remote_p95_ms=94, input_draw_p95_ms=86,
                      input_move_p95_ms=113, motion_gap_max_ms=45, motion_jitter_p95_ms=7, step_lag_p95_ms=7)
        server = dict(client, fps=34, p99_ms=32, input_p95_ms=None, input_draw_p95_ms=None,
                      input_remote_p95_ms=None, input_move_p95_ms=None, motion_gap_max_ms=None,
                      motion_jitter_p95_ms=None, step_lag_p95_ms=95)
        peers = {"Host": server, "Client": client, "Client2": client}
        self.assertEqual(suite.worst(peers, server=True), dict(client, fps=34, p99_ms=32, step_lag_p95_ms=95))
        self.assertEqual(netbench.failures(peers, {"p99_ms": 31, "input_p95_ms": 90}, server=True),
                         ["Host p99_ms 32 exceeds 31"])
        self.assertEqual(netbench.failures(peers, {"input_remote_p95_ms": 93}, server=True),
                         ["Client input_remote_p95_ms 94 exceeds 93", "Client2 input_remote_p95_ms 94 exceeds 93"])

    def test_comparison_fails_fast_on_incompatible_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in suite.CASES:
                (root / name).mkdir()
                (root / name / "summary.json").write_text(json.dumps({"seed": 23, "sweep_keys": True}))
            suite.check_baseline(root, 23, True)
            with self.assertRaisesRegex(ValueError, "seed"):
                suite.check_baseline(root, 7, True)
            with self.assertRaisesRegex(ValueError, "sweep-keys"):
                suite.check_baseline(root, 23, False)
            with self.assertRaisesRegex(ValueError, "complete"):
                suite.check_baseline(root / "incomplete", 23, True)

    def test_scenario_matrix_covers_solo_links_and_group_routes(self):
        sizes = set()
        for case in suite.CASES:
            headless = suite.arguments(case, 19, False)
            windowed = suite.arguments(case, 19, True)
            sizes.add(int(headless[headless.index("--players") + 1]) if "--players" in headless else 2)
            self.assertIn("--max-input-ms", headless)
            self.assertNotIn("--sweep-keys", headless)
            self.assertIn("--sweep-keys", windowed)
            self.assertIn("--max-input-draw-ms", windowed)
            self.assertNotIn("--max-motion-gap-ms", headless)
            self.assertEqual(windowed[windowed.index("--max-motion-gap-ms") + 1],
                             windowed[windowed.index("--max-gap-ms") + 1])
            self.assertEqual(windowed[windowed.index("--seed") + 1], "19")
        self.assertEqual(sizes, {2, 3, 4, 8})
        self.assertIn("--via-host", suite.arguments("relay", 19, False))
        server_routes = {"--via-host" in suite.arguments(case, 19, True)
                         for case in suite.CASES if "--server" in suite.arguments(case, 19, True)}
        self.assertEqual(server_routes, {False, True})

    def test_suite_catches_an_isolated_freeze_even_when_percentiles_pass(self):
        # A four-second peer interruption affected only two of 530
        # steps. All the previous budgets still passed.
        bad = dict(p99_ms=30.96, hitches=2, input_p95_ms=58.69, max_ms=4177.88)
        for case in suite.CASES:
            for windowed in (False, True):
                args = suite.arguments(case, 23, windowed)
                self.assertIn("--max-gap-ms", args)
                limit = float(args[args.index("--max-gap-ms") + 1])
                self.assertTrue(netbench.failures({"Host": bad}, {"max_ms": limit}, server=True))
                self.assertFalse(netbench.failures({"Host": dict(bad, max_ms=65)}, {"max_ms": limit}))

    def test_suite_reports_worst_peer_per_metric(self):
        host = dict(fps=35, p99_ms=30, max_ms=43, hitches=1, hitch_excess_ms=15,
                    input_p95_ms=83, input_remote_p95_ms=91, input_draw_p95_ms=None,
                    input_move_p95_ms=None, motion_gap_max_ms=None, motion_jitter_p95_ms=None, step_lag_p95_ms=25)
        client = dict(host, fps=34, p99_ms=32, max_ms=41, hitches=0, hitch_excess_ms=0, input_p95_ms=55)
        result = suite.worst({"Host": host, "Client": client})
        self.assertEqual(result, dict(fps=34, p99_ms=32, max_ms=43, hitches=1, hitch_excess_ms=15,
                                      input_p95_ms=83, input_remote_p95_ms=91, input_draw_p95_ms=None,
                                      input_move_p95_ms=None, motion_gap_max_ms=None,
                                      motion_jitter_p95_ms=None, step_lag_p95_ms=25))


class LauncherTests(unittest.TestCase):
    def test_timing_log_must_capture_local_inputs_on_playing_machines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "NetworkTiming.log"
            row = "F1,185,1,1000,30,28,28,2,2,14,1,0,2,29,0,-12,0,35,0,0,"
            path.write_text(row + "-1,-1\n")
            netbench.check_timing_log(root, playing=False)
            with self.assertRaisesRegex(ValueError, "input"):
                netbench.check_timing_log(root, playing=True)
            path.write_text(row + "10,66\n")
            netbench.check_timing_log(root, playing=True)
            path.write_text(row + "10,66\n" + "P1,185,1,1030,30,1,0,30,2\n")
            with self.assertRaisesRegex(ValueError, "overrun"):
                netbench.check_timing_log(root, playing=True)

    def test_headless_host_only_uses_the_server_binary(self):
        with tempfile.TemporaryDirectory() as tmp, patch("netbench.subprocess.Popen") as popen:
            root = Path(tmp)
            args = SimpleNamespace(launcher=root / "client" / "run.sh",
                                   host_launcher=root / "server" / "run.sh",
                                   server=True, keyboard=True, sweep_keys=True, render=True, timing_log=False,
                                   rate=None, mode=0, no_smoothing=False, smooth_host=False,
                                   frames=500, warmup=60, scenario="game.c4s", profile="leave", players=3)
            netbench.launch("Host", root, 101, 102, 103, args)
            host = popen.call_args
            self.assertNotIn("LogNetworkTiming", (root / "Host" / "test.cfg").read_text())
            self.assertEqual(host.args[0][0], str(args.host_launcher))
            self.assertEqual(host.kwargs["cwd"], args.host_launcher.parent)
            self.assertEqual(host.kwargs["stdin"], subprocess.PIPE)
            self.assertIn("/console", host.args[0])
            self.assertNotIn("LC_NET_TEST_KEYS", host.kwargs["env"])
            self.assertFalse(any(arg.endswith(".c4p") for arg in host.args[0]))
            args.timing_log = True
            netbench.launch("Client", root, 104, 102, 105, args)
            self.assertIn("LogNetworkTiming=true", (root / "Client" / "test.cfg").read_text())
            client = popen.call_args
            self.assertEqual(client.args[0][0], str(args.launcher))
            self.assertEqual(client.kwargs["cwd"], args.launcher.parent)
            self.assertNotIn("/console", client.args[0])
            self.assertEqual(client.kwargs["env"]["LC_NET_TEST_KEYS"], "sweep")
            self.assertTrue(any(arg.endswith(".c4p") for arg in client.args[0]))
            netbench.launch("Client3", root, 106, 102, 107, args)
            self.assertEqual(popen.call_args.kwargs["env"]["LC_NET_TEST"], "107,592")
            self.assertEqual(client.kwargs["env"]["LC_NET_TEST"], "105,712")
            self.assertEqual(host.kwargs["env"]["LC_NET_TEST"], "103,728")
            out = root / "final"
            out.mkdir()
            args.profile = "leave-input"
            netbench.launch("Client", out, 104, 102, 105, args)
            self.assertEqual(popen.call_args.kwargs["env"]["LC_NET_TEST"], "105,712")
            netbench.launch("Client3", out, 106, 102, 107, args)
            self.assertEqual(popen.call_args.kwargs["env"]["LC_NET_TEST"], "107,592")

            out = root / "regular"
            out.mkdir()
            args.profile = "wan"
            netbench.launch("Host", out, 101, 102, 103, args)
            self.assertEqual(popen.call_args.kwargs["env"]["LC_NET_TEST"], "103,608")
            netbench.launch("Client3", out, 106, 102, 107, args)
            self.assertEqual(popen.call_args.kwargs["env"]["LC_NET_TEST"], "107,592")


class LinkTests(unittest.TestCase):
    def test_upload_limit_starts_with_gameplay_and_counts_udp_and_ip_headers(self):
        source = netbench.UploadQueue(80, 14)
        # Upload 100 bytes at 80 kbit/s including 48 bytes of headers.
        self.assertEqual(source.enqueue(52, 1, False), 0)
        self.assertEqual(source.enqueue(52, 1, True), 10)
        self.assertAlmostEqual(source.enqueue(52, 1, False), 20)
        self.assertIsNone(source.enqueue(52, 1, False))
        self.assertAlmostEqual(source.enqueue(52, 1.015, False), 15)
        self.assertEqual(source.enqueue(52, 5, False), 10)
        self.assertEqual(source.stats()["dropped"], 1)
        self.assertEqual(source.stats()["p95_wait_ms"], 10)
        self.assertEqual(source.stats()["wire_bytes"], 400)

    def test_outage_queue_budget_separates_startup_from_the_repair(self):
        source = netbench.UploadQueue(80, 4)
        for now in (1, 2, 5, 6.5):
            source.enqueue(52, now, True)
            self.assertIsNone(source.enqueue(52, now, True))
        link = netbench.Link("peer-outage", 1, trigger=2)
        self.assertIsNone(link.outage_start)
        def packet(nr):
            return struct.pack("=BIIIB", 4, nr, nr, 1, 0x40)
        link.delay_ms(packet(1), True, 1)
        link.delay_ms(packet(1), False, 1.1)
        link.delay_ms(packet(2), True, 2)
        self.assertEqual(link.outage_start, 2)
        self.assertNotIn("recovery_drops", source.stats())
        stats = source.stats(link.outage_start)
        self.assertEqual(stats["dropped"], 4)
        self.assertEqual(stats["recovery_drops"], 3)
        self.assertEqual(netbench.failures({"Host": stats}, {"dropped": 4, "recovery_drops": 0}),
                         ["Host recovery_drops 3 exceeds 0"])
        match = dict(peers={"Host": {}, "Client": {}}, uploads={"Host": stats, "Client": stats})
        self.assertEqual(compare.match_metrics(match)["recovery_drops"], 6)
        match["uploads"]["Client"] = source.stats()
        self.assertNotIn("recovery_drops", compare.match_metrics(match))

    def test_uploads_share_one_queue_per_sender_across_all_routes(self):
        host, a, b = [netbench.UploadQueue(80, 4) for _ in range(3)]
        first = netbench.Link("lan", 1, uploads=(host, a))
        second = netbench.Link("lan", 2, uploads=(host, b))
        control = struct.pack("=BIIIB", 4, 1, 1, 1, 0x40)
        self.assertAlmostEqual(first.delay_ms(control, True, 1), 6.2)
        self.assertIsNone(second.delay_ms(control, True, 1))
        self.assertEqual(second.dropped, 1)
        self.assertAlmostEqual(second.delay_ms(control, False, 1), 6.2)
        with self.assertRaisesRegex(ValueError, "direct"):
            second.validate(require_direct=True)
        self.assertAlmostEqual(second.delay_ms(control, True, 1.030), 6.2)
        self.assertEqual(second.repeated, 1)
        second.validate(require_direct=True)

    def test_startup_loss_uses_the_last_fragment_and_spares_retries(self):
        def packet(nr, start, size, content):
            return struct.pack("=BIII", 4, nr, start, size) + content
        for pattern, targets in (("early", {22, 23, 26, 27}), ("late", {22, 23, 28, 29, 31})):
            link = netbench.Link("wan", 7, startup_loss=pattern)
            # A full datagram alone does not imply fragmentation.
            full = b"\x40" + bytes(498)
            self.assertIsNotNone(link.delay_ms(packet(10, 10, 499, full), True))
            with self.assertRaisesRegex(ValueError, "startup"):
                link.validate()
            for nr in range(20, 33):
                data = (packet(nr, 20, 1000, full if nr < 22 else b"xy") if nr <= 22
                        else packet(nr, nr, 1, b"\x40"))
                self.assertIsNotNone(link.delay_ms(data, False))
                self.assertEqual(link.delay_ms(data, True) is None, nr in targets)
                self.assertIsNotNone(link.delay_ms(data, True))
            link.validate()
            self.assertEqual(link.dropped, len(targets))

    def test_control_loss_ignores_backups_acks_and_opposite_traffic(self):
        def drops(seed, noisy):
            link = netbench.Link("control-loss", seed)
            lost = []
            for i in range(1, 601):
                # Direct control one way, guest's forward request the other.
                body = bytes.fromhex("04 01 00 04 40 01 00 ff")
                packet = struct.pack("=BIII", 4, i, i, len(body)) + body
                if noisy:
                    link.delay_ms(struct.pack("=BIIIB", 4, i, i, 1, 0x40), True)
                    self.assertIsNotNone(link.delay_ms(bytes([5]) + bytes(20), False))
                if link.delay_ms(packet, False) is None:
                    lost.append(i)
                if noisy:
                    self.assertIsNotNone(link.delay_ms(packet, False))
            return lost

        selected = drops(23, False)
        self.assertTrue(selected)
        self.assertEqual(selected, drops(23, True))
        self.assertNotEqual(selected, drops(19, True))

    def test_server_forwarding_to_three_other_guests_counts_as_control_traffic(self):
        # A standalone server relays to more than two clients using
        # PID_Fwd with an explicit recipient list and an inner control.
        forwarded = bytes.fromhex("05 00 03 02 03 04 04 40 01 00 ff")

        def drops(body, from_host=True):
            link = netbench.Link("control-loss", 23)
            lost = []
            for i in range(1, 601):
                packet = struct.pack("=BIII", 4, i, i, len(body)) + body
                if link.delay_ms(packet, from_host) is None:
                    lost.append(i)
                    self.assertIsNotNone(link.delay_ms(packet, from_host))
            return lost

        expected = drops(bytes.fromhex("40 01 00 ff"))
        self.assertTrue(expected)
        self.assertEqual(drops(forwarded), expected)
        self.assertEqual(drops(forwarded[:-1]), [])
        self.assertEqual(drops(forwarded.replace(b"\x40", b"\x41")), [])
        self.assertEqual(drops(forwarded, False), [])
        self.assertEqual(drops(bytes.fromhex("04 01 00 04 40 01 00 ff")), [])

    def test_direct_group_run_needs_controls_in_both_directions(self):
        link = netbench.Link("wan", 9)
        control = struct.pack("=BIIIB", 4, 1, 1, 1, 0x40)
        link.delay_ms(control, True)
        # A connection or forwarded game can still work without this path.
        link.delay_ms(b"handshake", False)
        link.validate()
        with self.assertRaisesRegex(ValueError, "direct"):
            link.validate(require_direct=True)
        link.loss = 1
        self.assertIsNone(link.delay_ms(control, False))
        with self.assertRaisesRegex(ValueError, "direct"):
            link.validate(require_direct=True)
        link.loss = 0
        link.delay_ms(control, False)
        link.validate(require_direct=True)

    def test_eight_guests_and_separate_host_have_distinct_slots(self):
        self.assertEqual(netbench.ROLES[:5], ("Host", "Client", "Client2", "Client3", "Client4"))
        self.assertEqual(len(set(netbench.ROLES[:9])), 9)
        self.assertEqual(len(set(netbench.PLAYER_COLORS[:8])), 8)
        # A player sent this control to the server for seven other guests.
        packet = bytes.fromhex("05 00 07 02 03 04 05 06 07 08 04 40 01 00 ff")
        self.assertTrue(netbench.forwarded_control(packet, True))
        self.assertFalse(netbench.forwarded_control(packet[:-1], True))
        self.assertFalse(netbench.forwarded_control(packet, False))

    def test_guest_sends_its_control_to_host_inside_a_forward_request(self):
        # A three-player packet excluding the already connected second guest.
        guest = bytes.fromhex("04 01 01 02 04 40 01 00 ff")
        for body in (guest, bytes.fromhex("04 01 00 04 40 01 00 ff")):
            link = netbench.Link("lan", 1, direct_after=5)
            host = struct.pack("=BIIIB", 4, 1, 1, 1, 0x40)
            link.delay_ms(host, True, 0)
            link.delay_ms(host, True, 6)
            link.delay_ms(struct.pack("=BIII", 4, 2, 2, 1) + body[:-1], False, 6)
            link.delay_ms(struct.pack("=BIII", 4, 3, 3, 1) + body.replace(b"\x40", b"\x41"), False, 6)
            with self.assertRaisesRegex(ValueError, "direct"):
                link.validate()
            link.delay_ms(struct.pack("=BIII", 4, 4, 4, 1) + body, False, 6)
            link.validate()

    def test_routes_override_both_directions_and_keep_the_scheduled_fault(self):
        routes = netbench.route_settings([["Client2", "Client", "170", "3", "0"],
                                          ["Host", "Client2", "80", "10", ".5"]], netbench.ROLES[:3])
        self.assertEqual(routes, {"Client-Client2": [170, 3, 0], "Host-Client2": [80, 10, .5]})
        peer = netbench.Link("peer-outage", 23, trigger=2, route=routes["Client-Client2"])
        control = struct.pack("=BIIIBB", 4, 1, 1, 2, 0x40, 1)
        for side in (True, False):
            self.assertTrue(82 <= peer.delay_ms(control, side, 1) <= 88)
        self.assertIsNone(peer.delay_ms(struct.pack("=BIIIBB", 4, 2, 2, 2, 0x40, 1), True, 2))
        normal = netbench.Link("wan", 23, route=routes.get("Host-Client"))
        self.assertTrue(28 <= normal.delay_ms(b"", True, 2) <= 42)
        with self.assertRaisesRegex(ValueError, "asymmetric"):
            netbench.Link("asymmetric", 23, route=[50, 1, 0])

    def test_route_overrides_require_distinct_present_peers_and_valid_values(self):
        valid = ["Host", "Client", "90", "5", "0"]
        for rows in [[valid, ["Client", "Host", "70", "3", "1"]],
                     [["Client", "Client", "5", "0", "0"]],
                     [["Host", "Client2", "5", "0", "0"]],
                     [["Host", "Client", "70", "38", "1"]],
                     [["Host", "Client", "NaN", "0", "0"]],
                     [["Host", "Client", "a", "0", "0"]]]:
            with self.assertRaises(ValueError):
                netbench.route_settings(rows, netbench.ROLES[:2])

    def test_custom_profile_matches_round_trip_and_per_direction_jitter(self):
        name, settings = netbench.custom_profile(50, 6, 0)
        self.assertEqual(name, "rtt-50-jitter-6")
        self.assertEqual(settings, (25, 6, 0))
        lossy, settings = netbench.custom_profile(51, 4, .75)
        self.assertEqual(settings, (25.5, 4, .0075))
        self.assertNotEqual(lossy, netbench.custom_profile(51, 4, 0)[0])
        self.assertNotEqual(lossy, netbench.custom_profile(51, 4, .7500001)[0])

    def test_custom_profile_rejects_impossible_links(self):
        for values in [(-1, 0, 0), (12, -1, 0), (12, 7, 0), (12, 1, 100),
                       (12, 1, -.1), (12, 1, float("nan")), (float("inf"), 1, 0)]:
            with self.assertRaises(ValueError):
                netbench.custom_profile(*values)

    def test_temporary_block_requires_direct_controls_after_route_reopens(self):
        link = netbench.Link("wan", 9, direct_after=25)
        control = struct.pack("=BIIIB", 4, 1, 1, 1, 0x40)
        self.assertIsNone(link.delay_ms(control, True, 10))
        self.assertIsNone(link.delay_ms(control, False, 34.99))
        self.assertEqual(link.blocked, 2)
        self.assertEqual(link.dropped, 0)
        self.assertIsNotNone(link.delay_ms(b"handshake", True, 35))
        with self.assertRaisesRegex(ValueError, "direct"):
            link.validate()
        self.assertIsNotNone(link.delay_ms(control, True, 37))
        self.assertIsNotNone(link.delay_ms(control, False, 37.5))
        self.assertEqual(link.first_direct_s, 27)
        link.validate()

    def test_asymmetric_link_does_not_change_the_average_round_trip(self):
        link = netbench.Link("asymmetric", 11)
        for _ in range(50):
            outbound = link.delay_ms(b"", True)
            inbound = link.delay_ms(b"", False)
            self.assertTrue(55 <= outbound <= 65)
            self.assertTrue(5 <= inbound <= 15)

    def test_scheduled_fault_occurs_in_the_measured_window(self):
        for rate in (1, 2, 8, 20):
            for warmup in (35, 80, 200):
                trigger = netbench.fault_control(warmup, rate)
                frame = (trigger - 1) * rate
                self.assertGreaterEqual(frame, warmup + 16)
                self.assertLess(frame, warmup + 16 + rate)
                link = netbench.Link("recovery", 7, trigger)
                for nr in range(1, trigger + 1):
                    payload = struct.pack("=BIIIBB", 4, nr, nr, 2, 0x40, 0)
                    self.assertEqual(link.delay_ms(payload, True) is None, nr == trigger)

    def test_route_change_has_to_finish_before_cooldown(self):
        link = netbench.Link("step", 7, 81)
        link.controls = 190
        with self.assertRaisesRegex(ValueError, "measured"):
            link.validate(120)
        link.validate(182)

    def test_forwarded_controls_do_not_move_a_fault_into_warmup(self):
        def packet(nr, source):
            return struct.pack("=BIIIBB", 4, nr, nr, 2, 0x40, source)

        for profile in ("recovery", "stale", "step", "burst"):
            for sender in (0, 0xff):  # host or a complete central control
                link = netbench.Link(profile, 23, trigger=3)
                for nr, source in enumerate((sender, 1, 2, sender, 2, 1)):
                    self.assertLess(link.delay_ms(packet(nr, source), True, nr), 70)
                self.assertEqual(link.controls, 2)
                delay = link.delay_ms(packet(6, sender), True, 6)
                if profile == "step":
                    self.assertGreater(delay, 70)
                else:
                    self.assertIsNone(delay)
                self.assertEqual(link.controls, 3)

    def test_mixed_network_keeps_one_distant_player(self):
        self.assertEqual(netbench.route_profile("mixed", 0, 1), "wan")
        self.assertEqual(netbench.route_profile("mixed", 1, 2), "wan")
        self.assertEqual(netbench.route_profile("mixed", 0, 2), "lan")
        self.assertEqual(netbench.route_profile("recovery", 1, 2), "wan")

    def test_loss_of_the_first_repair_request(self):
        link = netbench.Link("recovery", 7)
        for nr in range(1, 56):
            payload = struct.pack("=BIIIBB", 4, nr, nr, 2, 0x40, 0)
            self.assertEqual(link.delay_ms(payload, True) is None, nr == 55)
        request = struct.pack("=B6I", 5, 23, 55, 0, 1, 0, 55)
        self.assertIsNone(link.delay_ms(request, False))
        self.assertIsNotNone(link.delay_ms(request, False))
        self.assertIsNotNone(link.delay_ms(payload, True))
        self.assertEqual(link.dropped, 2)
        link.validate()

    def test_recovery_must_actually_be_exercised(self):
        with self.assertRaisesRegex(ValueError, "repair"):
            netbench.Link("recovery", 4).validate()

    def test_an_old_request_can_arrive_after_its_retry(self):
        link = netbench.Link("stale", 7)
        for nr in range(1, 56):
            payload = struct.pack("=BIIIBB", 4, nr, nr, 2, 0x40, 0)
            link.delay_ms(payload, True)
        request = struct.pack("=B6I", 5, 23, 55, 0, 1, 0, 55)
        self.assertGreater(link.delay_ms(request, False), 1200)
        self.assertLess(link.delay_ms(request, False), 50)
        self.assertEqual(link.dropped, 1)

    def test_departure_loses_the_guests_first_goodbye_and_any_immediate_close(self):
        self.assertEqual(netbench.route_profile("leave", 0, 3, 3), "leave")
        self.assertEqual(netbench.route_profile("leave", 0, 2, 3), "wan")
        self.assertEqual(netbench.route_profile("leave", 1, 3, 3), "wan")
        link = netbench.Link("leave", 7)
        reply = struct.pack("=BIIIB", 4, 1, 1, 1, 3)
        control = struct.pack("=BIIIB", 4, 2, 2, 1, 0x40)
        self.assertIsNotNone(link.delay_ms(reply, False, 1))  # login
        self.assertIsNotNone(link.delay_ms(control, True, 2))
        with self.assertRaisesRegex(ValueError, "goodbye"):
            link.validate()
        self.assertIsNone(link.delay_ms(struct.pack("=BIIIB", 4, 3, 3, 1, 3), False, 3))
        self.assertIsNone(link.delay_ms(b"\x06", False, 3.010))
        self.assertIsNotNone(link.delay_ms(b"\x06", True, 3.010))
        self.assertIsNotNone(link.delay_ms(b"\x06", False, 3.032))
        link.validate()
        self.assertEqual(link.dropped, 2)

    def test_signed_control_tick_encoding(self):
        for tick, wire in ((63, "3f"), (64, "40 00"), (127, "7f 00"), (128, "80 01"),
                           (213, "55 01"), (8192, "80 40 00")):
            self.assertEqual(netbench.packed_tick(tick), bytes.fromhex(wire))

    def test_departure_targets_the_last_executed_control_even_with_one_step_of_lead(self):
        # A deferred packet for tick 812 can still be unsent at quit.
        self.assertEqual(netbench.departure_tick(780, 1), 811)
        self.assertEqual(netbench.departure_tick(780, 2), 405)
        self.assertEqual(netbench.departure_tick(781, 2), 406)

    def test_departure_loses_one_guests_input_only_on_the_direct_route(self):
        self.assertEqual(netbench.route_profile("leave-input", 1, 3, 3), "leave-input")
        for pair in ((0, 3), (0, 1), (1, 2), (2, 3)):
            self.assertEqual(netbench.route_profile("leave-input", *pair, 3), "wan")

        def packet(nr, tick, kind=0x40):
            return struct.pack("=BIIIBB", 4, nr, nr, 5, kind, 3) + bytes.fromhex(tick) + b"\x00"

        link = netbench.Link("leave-input", 7, trigger=213)
        final = packet(257, "55 01")
        self.assertIsNotNone(link.delay_ms(final, True))
        self.assertIsNotNone(link.delay_ms(packet(255, "55 01", 0x43), False))
        self.assertIsNotNone(link.delay_ms(packet(256, "54 01"), False))
        with self.assertRaisesRegex(ValueError, "departing guest"):
            link.validate()
        self.assertIsNone(link.delay_ms(final, False))
        self.assertIsNone(link.delay_ms(final, False))  # repair
        self.assertIsNotNone(link.delay_ms(packet(258, "56 01"), False))
        self.assertEqual(link.dropped, 2)
        link.validate(require_direct=True)

    def test_peer_outage_cuts_only_an_established_guest_pair(self):
        self.assertEqual(netbench.route_profile("peer-outage", 1, 2), "peer-outage")
        for pair in ((0, 1), (0, 2), (1, 3), (2, 3)):
            self.assertEqual(netbench.route_profile("peer-outage", *pair), "wan")

        def packet(nr):
            return struct.pack("=BIIIB", 4, nr, nr, 1, 0x40)

        link = netbench.Link("peer-outage", 7, trigger=2)
        link.delay_ms(packet(1), True, 1)
        with self.assertRaisesRegex(ValueError, "both directions"):
            link.delay_ms(packet(2), True, 2)

        link = netbench.Link("peer-outage", 7, trigger=2)
        link.delay_ms(packet(1), True, 1)
        link.delay_ms(packet(1), False, 1)
        self.assertIsNone(link.delay_ms(packet(2), True, 2))
        self.assertIsNone(link.delay_ms(packet(2), False, 5.999))
        self.assertIsNone(link.delay_ms(b"\x05", False, 4))
        self.assertIsNotNone(link.delay_ms(packet(2), True, 6))
        self.assertIsNotNone(link.delay_ms(packet(3), False, 6))
        with self.assertRaisesRegex(ValueError, "both directions"):
            link.validate(require_direct=True)
        self.assertIsNotNone(link.delay_ms(packet(3), True, 6.1))
        link.validate(require_direct=True)
        self.assertEqual(link.dropped, 3)

    def test_short_burst_blocks_back_to_back_copies(self):
        link = netbench.Link("burst", 7)
        for nr in range(1, 56):
            payload = struct.pack("=BIIIBB", 4, nr, nr, 2, 0x40, 0)
            link.delay_ms(payload, True, 10)
        self.assertIsNone(link.delay_ms(payload, True, 10.001))
        self.assertIsNotNone(link.delay_ms(payload, False, 10.001))
        self.assertIsNotNone(link.delay_ms(payload, True, 10.020))
        self.assertEqual(link.dropped, 2)

    def test_longer_burst_covers_copies_but_does_not_restart_on_them(self):
        link = netbench.Link("burst", 7, trigger=1, burst_ms=16)
        first = struct.pack("=BIIIBB", 4, 1, 1, 2, 0x40, 0)
        self.assertIsNone(link.delay_ms(first, True, 1))
        self.assertIsNone(link.delay_ms(first, True, 1.010))
        self.assertIsNone(link.delay_ms(b"other traffic", True, 1.015))
        self.assertIsNotNone(link.delay_ms(first, False, 1.015))
        self.assertIsNotNone(link.delay_ms(first, True, 1.017))
        self.assertEqual(link.controls, 1)

    def test_route_changes_in_both_directions(self):
        link = netbench.Link("step", 7)
        for nr in range(1, 180):
            payload = struct.pack("=BIIIBB", 4, nr, nr, 2, 0x40, 0)
            for host in (True, False):
                self.assertEqual(link.delay_ms(payload, host) > 70, 55 <= nr < 155)

    def test_tail_budget_applies_to_both_peers(self):
        stats = {"Host": {"max_ms": 33}, "Client": {"max_ms": 1050}}
        self.assertEqual(netbench.failures(stats, {"max_ms": 300}),
                         ["Client max_ms 1050 exceeds 300"])


class ComparisonTests(unittest.TestCase):
    def test_paired_runs_separate_server_cost_from_the_worst_player(self):
        def game(seed, a, b, host, rate):
            def peer(n):
                return dict(hitches=n, p99_ms=30, max_ms=55 + n, input_p95_ms=70 + n,
                            input_moves=39, input_presses=40)
            return dict(profile="wan", seed=seed, rate=rate, mode=0, frame_ms=28, frames=880, warmup=60,
                        keyboard=True, render=True, via_host=False, scenario="track", server=True,
                        peers={"Host": peer(host), "Client": peer(a), "Client2": peer(b)})

        with tempfile.TemporaryDirectory() as tmp:
            folders = [Path(tmp) / str(i) for i in range(4)]
            for f in folders:
                f.mkdir()
            pairs = [folders[:2], folders[2:]]
            first = game(7, 0, 3, 10, 2)
            next_game = game(23, 3, 2, 20, 2)

            def save(f, run):
                (f / "summary.json").write_text(json.dumps(run))

            for f, run in zip(folders, [first, game(7, 1, 0, 10, 1), next_game, game(23, 1, 4, 22, 1)]):
                save(f, run)
            result = compare.compare_pairs(pairs)
            self.assertEqual(result["seeds"], [7, 23])
            self.assertEqual(result["metrics"]["hitches"], dict(before=3, after=2.5, minimum=-2,
                                                               maximum=1, lower=1, higher=1))
            self.assertEqual(result["metrics"]["server_hitches"]["after"], 16)
            self.assertEqual(result["metrics"]["input_p95_ms"]["before"], 73)
            self.assertNotIn("input_move_p95_ms", result["metrics"])
            self.assertEqual(result["moves"], [[156, 160], [156, 160]])
            self.assertEqual(result["runs"][1]["after"]["hitches"], 4)
            self.assertEqual(result["runs"][0]["before"]["server_hitches"], 10)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                compare.compare_pairs([pairs[0], pairs[0]])
            save(folders[2], dict(next_game, smoothing="off"))
            with self.assertRaisesRegex(ValueError, "smoothing"):
                compare.compare_pairs(pairs)
            for field, value in (("seed", 7), ("rate", 1), ("frames", 200), ("profile", "loss")):
                save(folders[2], dict(next_game, **{field: value}))
                with self.assertRaisesRegex(ValueError, field):
                    compare.compare_pairs(pairs)
            # Two matched loss runs cannot be pooled with a clean pair.
            save(folders[2], dict(next_game, profile="loss"))
            save(folders[3], dict(game(23, 1, 4, 22, 1), profile="loss"))
            with self.assertRaisesRegex(ValueError, "profile"):
                compare.compare_pairs(pairs)

    def test_playing_host_counts_towards_worst_player_results(self):
        host, guest = dict(hitches=3, input_p95_ms=None), dict(hitches=0, input_p95_ms=88)
        row = compare.match_metrics(dict(peers={"Host": host, "Client": guest}))
        self.assertEqual(row["hitches"], 3)
        self.assertNotIn("server_hitches", row)
        self.assertNotIn("input_p95_ms", row)

    def test_compare_overlays_each_peer_without_replacing_inputs(self):
        baseline = dict(profile="wan", seed=7, rate=2, mode=0, frame_ms=28, frames=1, warmup=1,
                        keyboard=False, render=False, via_host=False, scenario="game.c4s",
                        peers={"Host": {}, "Client": {}}, packets=100, dropped=0)
        with tempfile.TemporaryDirectory() as temp:
            before, after, out = [Path(temp) / name for name in ("before", "after", "result")]
            out.mkdir()
            for folder, rate, us in ((before, 2, 50000), (after, 1, 28000)):
                folder.mkdir()
                queues = {role: dict(wire_bytes=rate * 100, dropped=rate, max_wait_ms=40, p95_wait_ms=10)
                          for role in baseline["peers"]}
                (folder / "summary.json").write_text(json.dumps(dict(baseline, rate=rate,
                                                                     uplink=[256, 100], uploads=queues)))
                for role in baseline["peers"]:
                    (folder / (role + ".log")).write_text(
                        "NET,tick,0,500,1,1,2,1,1,2,7,9,10,0\n"
                        f"NET,tick,{us},{us + 500},2,2,2,1,1,2,7,9,10,0\n")
            original = (before / "summary.json").read_bytes()
            comparison = compare.compare(before, after, out)
            self.assertEqual(comparison["uploads"]["Before Client"]["dropped"], 2)
            self.assertEqual(comparison["uploads"]["After Host"]["dropped"], 1)
            self.assertEqual(comparison["peers"]["Before Client"]["hitches"], 1)
            self.assertEqual(comparison["peers"]["After Host"]["hitches"], 0)
            self.assertEqual([s["rate"] for s in comparison["comparison"]], [2, 1])
            self.assertIn("Before Client", (out / "report.html").read_text(encoding="utf-8"))
            self.assertEqual((before / "summary.json").read_bytes(), original)

    def test_comparison_rejects_mismatched_network_conditions(self):
        baseline = dict(profile="wan", seed=7, rate=1, mode=0, frame_ms=28, frames=600, warmup=60,
                        keyboard=False, render=False, via_host=False, scenario="game.c4s", peers={"Host": {}})
        compare.check_settings(baseline, dict(baseline, rate=2))
        compare.check_settings(baseline, dict(baseline, startup_loss=None))
        with self.assertRaisesRegex(ValueError, "startup_loss"):
            compare.check_settings(baseline, dict(baseline, startup_loss="late"))
        for field, value in (("seed", 3), ("mode", 1), ("frames", 599), ("profile", "lan"),
                             ("keyboard", True), ("via_host", True), ("peers", {"Client": {}})):
            with self.assertRaisesRegex(ValueError, field):
                compare.check_settings(baseline, dict(baseline, **{field: value}))
        with self.assertRaisesRegex(ValueError, "sweep"):
            compare.check_settings(baseline, dict(baseline, sweep_keys=True))
        with self.assertRaisesRegex(ValueError, "direct_after"):
            compare.check_settings(baseline, dict(baseline, direct_after=25))
        with self.assertRaisesRegex(ValueError, "tcp_fallback"):
            compare.check_settings(baseline, dict(baseline, tcp_fallback=25))
        with self.assertRaisesRegex(ValueError, "server"):
            compare.check_settings(baseline, dict(baseline, server=True))
        with self.assertRaisesRegex(ValueError, "uplink"):
            compare.check_settings(baseline, dict(baseline, uplink=[256, 100]))
        compare.check_settings(baseline, dict(baseline, route_links={}))
        with self.assertRaisesRegex(ValueError, "route_links"):
            compare.check_settings(baseline, dict(baseline, route_links={"Host-Client": [70, 4, .5]}))
        burst = dict(baseline, profile="burst")
        compare.check_settings(burst, dict(burst, burst_ms=6))
        with self.assertRaisesRegex(ValueError, "burst_ms"):
            compare.check_settings(burst, dict(burst, burst_ms=16))
        forwarded = dict(baseline, profile="recovery", via_host=True, server=True)
        with self.assertRaisesRegex(ValueError, "fault timing"):
            compare.check_settings(forwarded, dict(forwarded, host_fault_clock=True))
        compare.check_settings(dict(forwarded, via_host=False), dict(forwarded, via_host=False, host_fault_clock=True))
        departure = dict(baseline, profile="leave-input", fault_control=691)
        compare.check_settings(departure, dict(departure, rate=2, fault_control=345))
        with self.assertRaisesRegex(ValueError, "departure"):
            compare.check_settings(departure, dict(departure, fault_control=692))


class TraceTests(unittest.TestCase):
    def test_nonplaying_host_checks_all_states_and_never_queues_input(self):
        log = ("NET,settings,1,0,28\nNET,tick,0,500,1,1,2,1,1,2,7,9,10,0\n"
               "NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,0\n")
        idle = netbench.read_trace(log)
        playing = netbench.read_trace(log + "NET,input,4,1,0,1\n")
        netbench.check_peers([idle, playing, playing], 1, 2, server=True)
        with self.assertRaisesRegex(ValueError, "server"):
            netbench.check_peers([playing, idle, idle], 1, 2, server=True)
        with self.assertRaisesRegex(ValueError, "diverged"):
            changed = netbench.read_trace(log.replace(",7,9,", ",8,9,"))
            netbench.check_peers([changed, playing, playing], 1, 2, server=True)
        with self.assertRaisesRegex(ValueError, "3 players"):
            netbench.check_peers([idle, playing, playing], 1, 2)

    def test_tcp_fallback_requires_real_control_packets_in_the_sample(self):
        data = netbench.read_trace("""NET,tick,0,500,40,20,2,1,1,2,7,9,10,1
NET,tcp,19
NET,tcp,20
NET,tick,28000,29000,41,20,2,1,1,2,7,9,10,1
NET,tcp,21
NET,tick,56000,56500,42,21,2,1,1,2,7,9,10,1
""")
        stats = netbench.summarize(data, 40, 42)
        self.assertEqual(stats["tcp_controls"], 1)
        netbench.check_transport({"Host": stats}, 25)
        with self.assertRaisesRegex(ValueError, "TCP"):
            netbench.check_transport({"Host": stats}, 0)
        with self.assertRaisesRegex(ValueError, "Client"):
            netbench.check_transport({"Host": stats, "Client": {"tcp_controls": 0}}, 25)

    def test_two_player_input_deadlines_must_not_change_other_modes(self):
        for players, rate, mode in [(3, 1, 0), (4, 1, 0), (2, 1, 1), (2, 1, 2), (2, 2, 0)]:
            data = netbench.read_trace(
                f"NET,settings,{rate},{mode},28\nNET,tick,0,500,1,1,2,1,1,{players},7,9,10,1\n"
                "NET,sample,1,14000,1\n"
                f"NET,tick,28000,29000,2,2,2,1,1,{players},7,9,10,1\n")
            with self.assertRaisesRegex(ValueError, "input deadline"):
                netbench.check_peers([data] * players, 1, 2)

    def test_only_the_two_clients_can_sample_input_on_a_server(self):
        def trace(players, sampling=False):
            return netbench.read_trace(
                f"NET,settings,1,0,28\nNET,tick,0,500,1,1,2,1,1,{players},7,9,10,1\n" +
                ("NET,sample,1,14000,1\n" if sampling else "") +
                f"NET,tick,28000,29000,2,2,2,1,1,{players},7,9,10,1\n")
        idle = trace(2)
        player = trace(2, True)
        netbench.check_peers([idle, player, player], 1, 2, server=True)
        with self.assertRaisesRegex(ValueError, "Host.*input deadline"):
            netbench.check_peers([player, player, player], 1, 2, server=True)
        with self.assertRaisesRegex(ValueError, "Client.*input deadline"):
            netbench.check_peers([trace(3)] + [trace(3, True)] * 3, 1, 2, server=True)

    def test_input_sampling_counts_only_measured_steps(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,sample,0,14000,1
NET,sample,1,12000,0
NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,1
NET,sample,2,14500,1
NET,tick,56000,56500,3,3,2,1,1,2,7,9,10,1
""")
        timeline = []
        stats = netbench.summarize(data, 1, 3, timeline)
        self.assertEqual(stats["deferred_sends"], 2)
        self.assertEqual(stats["deferred_inputs"], 1)
        self.assertEqual([s.sample_ms for s in timeline], [12, 14.5])

    def test_fragment_requests_are_counted_across_statistics_intervals(self):
        data = netbench.read_trace("NET,repair,1\nNET,repair,2\n")
        self.assertEqual(data.requested_fragments, 3)

    def test_extra_local_execution_fails_even_if_every_peer_agrees(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,key,12000,1,0,2
NET,exec,27000,1,1,2
NET,exec,27000,1,0,2
NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,1
""")
        # A matching command from another player is fine. A duplicate
        # of our own command can arrive after the queue has drained.
        self.assertEqual(netbench.summarize(data, 1, 2)["inputs"], 1)
        data.executed.append((29000, 2, 0, 2))
        with self.assertRaisesRegex(ValueError, "unexpected local command"):
            netbench.summarize(data, 1, 2)
        data.executed.pop()
        data.executed.insert(0, (20000, 1, 0, 3))
        with self.assertRaisesRegex(ValueError, "unexpected local command"):
            netbench.summarize(data, 1, 2)

    def test_missing_scheduled_key_invalidates_the_latency_sample(self):
        data = netbench.read_trace("NET,key,12000,66,0,2\nNET,key,50000,88,0,3\n")
        with self.assertRaisesRegex(ValueError, "input"):
            netbench.check_inputs(data, 60, 90)
        netbench.check_inputs(data, 60, 77)

    def test_local_step_tracks_only_the_selected_clonk_after_a_press(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,present,500,1,1,3,3
NET,cursor,500,17,100
NET,present,14500,1,2,0,3
NET,cursor,14500,17,100
NET,key,18500,1,1,2
NET,exec,27000,1,1,2
NET,tick,28000,28500,2,2,2,1,1,2,7,9,10,1
NET,present,28500,2,1,3,3
NET,cursor,28500,17,100
NET,present,42500,2,2,0,3
NET,cursor,42500,17,100
NET,tick,56000,56500,3,3,2,1,1,2,7,9,10,1
NET,present,56500,3,1,3,3
NET,cursor,56500,17,101
NET,key,60500,3,1,18
NET,exec,83000,3,1,18
NET,tick,84000,84500,4,4,2,1,1,2,7,9,10,1
""")
        timeline = []
        stats = netbench.summarize(data, 1, 4, timeline)
        self.assertEqual(stats["input_move_p95_ms"], 38)
        self.assertEqual((stats["input_moves"], stats["input_presses"]), (1, 1))
        self.assertEqual(timeline[0].input_draw_ms, 10)
        self.assertEqual([s.input_move_ms for s in timeline], [38, None, None])
        # A late response remains measurable after the last sampled tick.
        self.assertEqual(netbench.summarize(data, 1, 2)["input_move_p95_ms"], 38)
        # Opposite direction, cursor change, already moving and occlusion
        # do not count as a response to a press from rest.
        for ts, val in [(42500, (17, 99)), (42500, (18, 100)), (500, (17, 99)), (28500, None)]:
            with patch.dict(data.cursor, {ts: val}):
                self.assertEqual(netbench.summarize(data, 1, 4)["input_moves"], 0)
        data.inputs[1] = (48500, 3, 1, 18)
        self.assertIsNone(netbench.summarize(data, 1, 4)["input_move_p95_ms"])
        data.inputs, data.executed = [(18500, 1, 1, 1)], [(27000, 1, 1, 1)]
        data.cursor[56500] = (17, 99)
        self.assertEqual(netbench.summarize(data, 1, 4)["input_move_p95_ms"], 38)
        data.cursor.clear()
        self.assertIsNone(netbench.summarize(data, 1, 4)["input_moves"])

    def test_motion_gap_includes_identical_draws_while_waiting(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,present,500,1,1,3,3
NET,present,14500,1,2,0,3
NET,present,28500,1,0,0,0
NET,present,42500,1,0,0,0
NET,present,56500,1,0,0,0
NET,tick,70000,70500,2,2,2,1,1,2,7,9,10,1
NET,present,70500,2,1,3,3
NET,present,84500,2,2,0,3
NET,tick,98000,98500,3,3,2,1,1,2,7,9,10,1
NET,present,98500,3,1,3,3
""")
        timeline = []
        stats = netbench.summarize(data, 1, 3, timeline)
        self.assertEqual(stats["present_p99_ms"], 14)
        self.assertEqual(stats["motion_gap_p99_ms"], 56)
        self.assertEqual(stats["motion_gap_max_ms"], 56)
        self.assertEqual(stats["motion_jitter_p95_ms"], 42)
        self.assertEqual([s.motion_jitter_ms for s in timeline], [42, 42])
        self.assertEqual(netbench.summarize(data, 2, 3)["motion_jitter_p95_ms"], 0)
        self.assertEqual([s.motion_gap_ms for s in timeline], [56, 14])
        self.assertEqual(netbench.summarize(data, 2, 3)["motion_gap_max_ms"], 14)
        data.presents = [(*p[:4], 0) for p in data.presents]
        self.assertIsNone(netbench.summarize(data, 1, 3)["motion_gap_max_ms"])
        self.assertIsNone(netbench.summarize(data, 1, 3)["motion_jitter_p95_ms"])

    def test_motion_jitter_detects_uneven_intervals_at_the_same_rate(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,tick,28000,28500,2,2,2,1,1,2,7,9,10,1
NET,tick,56000,56500,3,3,2,1,1,2,7,9,10,1
""")
        # Five visible positions at alternating intervals of 18 and 10 ms.
        data.presents = [(t * 1000, 1 + t // 28, 1, 1, 3) for t in (0, 18, 28, 46, 56)]
        stats = netbench.summarize(data, 1, 3)
        self.assertEqual(stats["motion_fps"], 71.43)
        self.assertEqual(stats["motion_jitter_p95_ms"], 8)
        self.assertEqual(compare.match_metrics({"peers": {"Client": stats}})["motion_jitter_p95_ms"], 8)
        # Two gaps separated by a missing motion sample are not consecutive.
        data.presents[2] = (28000, 2, 1, 1, None)
        separated = []
        self.assertIsNone(netbench.summarize(data, 1, 3, separated)["motion_jitter_p95_ms"])
        self.assertEqual([s.motion_jitter_ms for s in separated], [None, None])

    def test_motion_limits_apply_to_every_player_but_skip_the_console_server(self):
        peers = {"Host": {"motion_gap_max_ms": None}, "Client": {"motion_gap_max_ms": 14},
                 "Client2": {"motion_gap_max_ms": 60}}
        self.assertEqual(netbench.failures(peers, {"motion_gap_max_ms": 42}, server=True),
                         ["Client2 motion_gap_max_ms 60 exceeds 42"])

    def test_motion_rate_counts_only_draws_that_move_visible_objects(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,present,500,1,1,3,200
NET,present,14500,1,2,0,0
NET,tick,28000,28500,2,2,2,1,1,2,7,9,10,1
NET,present,28500,2,1,1,6
NET,present,42500,2,2,0,3
NET,tick,56000,56500,3,3,2,1,1,2,7,9,10,1
NET,present,56500,3,0,0,3
""")
        timeline = []
        stats = netbench.summarize(data, 1, 3, timeline)
        self.assertEqual(stats["present_fps"], 71.43)
        self.assertEqual(stats["motion_fps"], 53.57)
        self.assertEqual(stats["motion_p95_px"], 6)
        self.assertEqual([s.max_motion_px for s in timeline], [6, 3])

    def test_simulation_lag_uses_first_successful_step_and_includes_server(self):
        def trace(times):
            return netbench.read_trace("".join(
                f"NET,tick,{t},{t + 500},{f},{f},1,1,1,2,7,9,10,0\n" for f, t in times))

        # The host reaches frame 2 before its retry at 110 ms. The
        # retry is part of the wait for frame 3, not another advance.
        host = trace([(1, 20000), (2, 80000), (2, 110000), (3, 125000)])
        a = trace([(1, 5000), (2, 34000), (3, 64000)])
        b = trace([(1, 8000), (2, 38000), (3, 61000)])
        starts = netbench.check_peers([host, a, b], 1, 3, server=True)
        timeline = []
        stats = netbench.summarize(host, 1, 3, timeline, starts=starts)
        self.assertEqual([s.step_lag_ms for s in timeline], [46, 64])
        self.assertEqual(stats["step_lag_p50_ms"], 46)
        self.assertEqual(stats["step_lag_p95_ms"], 64)
        self.assertEqual(stats["step_lag_max_ms"], 64)
        self.assertEqual(netbench.summarize(a, 1, 3, starts=starts)["step_lag_max_ms"], 3)
        self.assertEqual(netbench.summarize(b, 1, 3, starts=starts)["step_lag_max_ms"], 4)
        self.assertIsNone(netbench.summarize(host, 1, 3)["step_lag_max_ms"])
        self.assertTrue(netbench.failures({"Host": stats}, {"step_lag_max_ms": 63}, server=True))

    def test_remote_input_uses_the_last_other_player_and_source_frame(self):
        source = netbench.read_trace("""NET,tick,0,500,11,11,3,1,1,3,7,9,10,0
NET,key,12000,11,1,2
NET,tick,28000,29000,12,12,3,1,1,3,7,9,10,0
NET,exec,98000,14,1,2
""")
        # A non-playing server never queues local input. A remote
        # command executed after the measurement window still counts.
        host = netbench.read_trace("NET,exec,143000,14,1,2\n")
        near = netbench.read_trace("NET,input,4,0,2,1\nNET,exec,52000,14,1,2\n")
        far = netbench.read_trace("NET,input,7,0,3,1\nNET,exec,101000,14,1,2\n")
        timeline = []
        stats = netbench.summarize(source, 11, 12, timeline, [host, source, near, far])
        self.assertEqual(stats["input_p95_ms"], 86)
        self.assertEqual(stats["input_remote_p95_ms"], 89)
        self.assertEqual(timeline[0].input_remote_ms, 89)
        pair = netbench.summarize(source, 11, 12, peers=[host, near, source])
        self.assertEqual(pair["input_remote_p95_ms"], 40)
        self.assertIsNone(netbench.summarize(source, 11, 12)["input_remote_p95_ms"])

    def test_remote_input_matches_across_warmup_and_checks_the_clock(self):
        source = netbench.read_trace("""NET,input,1000,0,0,1
NET,exec,10000,0,0,1
NET,tick,20000,21000,11,11,1,1,1,2,7,9,10,0
NET,input,24000,11,0,2
NET,exec,43000,11,0,2
NET,tick,48000,49000,12,12,1,1,1,2,7,9,10,0
""")
        peer = netbench.read_trace("NET,input,2000,0,1,1\nNET,exec,15000,0,0,1\n")
        with self.assertRaisesRegex(ValueError, "remote execution"):
            netbench.summarize(source, 11, 12, peers=[peer])
        peer.executed.append((41000, 12, 0, 2))
        with self.assertRaisesRegex(ValueError, "remote execution"):
            netbench.summarize(source, 11, 12, peers=[peer])
        peer.executed[-1] = (12000, 11, 0, 2)
        with self.assertRaisesRegex(ValueError, "clock"):
            netbench.summarize(source, 11, 12, peers=[peer])
        peer.executed[-1] = (41000, 11, 0, 2)
        self.assertEqual(netbench.summarize(source, 11, 12, peers=[peer])["input_remote_p95_ms"], 17)

    def test_presentation_latency_includes_half_step(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,key,12000,1,0,2
NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,1
NET,exec,84000,2,0,2
NET,present,86500,3,1,3
NET,tick,84000,86500,3,3,2,1,1,2,7,9,10,1
NET,present,100200,3,2,0
""")
        timeline = []
        stats = netbench.summarize(data, 1, 3, timeline)
        self.assertEqual(stats["input_p95_ms"], 72)
        self.assertEqual(stats["input_draw_p95_ms"], 74.5)
        self.assertEqual(stats["input_full_draw_p95_ms"], 88.2)
        self.assertEqual(timeline[0].input_draw_ms, 74.5)
        self.assertEqual(timeline[0].input_full_draw_ms, 88.2)

    def test_normal_draw_uses_the_current_state(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,key,12000,1,0,2
NET,exec,28000,1,0,2
NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,1
NET,present,29000,2,0,0
""")
        stats = netbench.summarize(data, 1, 2)
        self.assertEqual(stats["input_draw_p95_ms"], 17)
        self.assertEqual(stats["input_full_draw_p95_ms"], 17)

    def test_motion_disagreement_fails_even_when_crew_totals_match(self):
        tick = "NET,tick,1000,1100,1,1,1,0,1,2,7,9,10,1\n"
        data = netbench.read_trace(tick + "NET,state,1,123,4,0,8,9\n")
        other = netbench.read_trace(tick + "NET,state,1,456,4,0,8,9\n")
        with self.assertRaisesRegex(ValueError, "state diverged"):
            netbench.check_peers([data, other], 1, 1)
        with self.assertRaisesRegex(ValueError, "missing state"):
            netbench.check_peers([data, netbench.read_trace(tick)], 1, 1)

    def test_partial_trace_records_are_reported(self):
        with self.assertRaisesRegex(ValueError, "malformed tick"):
            netbench.read_trace("NET,tick,1000,1100,1,1")

    def test_presentations_are_independent_of_simulation_steps(self):
        data = netbench.read_trace("""NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,present,500,1,1,3
NET,present,14500,1,2,0
NET,tick,28000,28500,2,2,2,1,1,2,7,9,10,1
NET,present,28500,2,1,1
NET,present,42500,2,2,0
NET,tick,56000,56500,3,3,2,1,1,2,7,9,10,1
NET,present,56500,3,0,0
""")
        stats = netbench.summarize(data, 1, 3)
        self.assertEqual(stats["fps"], 35.71)
        self.assertEqual(stats["present_fps"], 71.43)
        self.assertEqual(stats["present_p99_ms"], 14)
        self.assertIsNone(stats["motion_fps"])
        self.assertIsNone(stats["motion_gap_max_ms"])
        self.assertEqual(stats["interpolated_draws"], 2)

    def test_all_players_must_match(self):
        trace = "NET,tick,1000,1100,1,1,1,0,1,3,7,9,10,1\n"
        data = netbench.read_trace(trace)
        netbench.check_peers([data, data, data], 1, 1)
        other = netbench.read_trace(trace.replace(",7,9,", ",7,8,"))
        with self.assertRaisesRegex(ValueError, "diverged"):
            netbench.check_peers([data, data, other], 1, 1)

    def test_old_traces_do_not_claim_to_have_measured_host_assistance(self):
        ticks = """NET,tick,0,100,1,1,2,1,1,2,7,9,10,1
NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,1
"""
        timeline = []
        old = netbench.summarize(netbench.read_trace(ticks), 1, 2, timeline)
        self.assertIsNone(old["assisted_steps"])
        self.assertIsNone(timeline[0].assisted)
        current = netbench.summarize(netbench.read_trace("NET,relay,0,0\n" + ticks), 1, 2)
        self.assertEqual(current["assisted_steps"], 0)

    def test_deadlines_and_actual_settings(self):
        data = netbench.read_trace("""NET,settings,1,0,28
NET,relay,0,0
NET,relay,1,0
NET,tick,0,100,1,1,2,1,1,2,7,9,10,1
NET,deadline,1,-17,0,35
NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,1
NET,relay,2,1
NET,deadline,2,8,2,35
NET,tick,66000,67000,3,3,2,1,1,2,7,9,10,1
NET,relay,3,1
""")
        self.assertEqual(data.settings, (1, 0, 28))
        timeline = []
        stats = netbench.summarize(data, 1, 3, timeline)
        self.assertEqual(stats["late_controls"], 1)
        self.assertEqual(stats["resume_p95_ms"], 2)
        self.assertEqual(timeline[0].ready_ms, -17)
        self.assertEqual(timeline[1].ready_ms, 8)
        self.assertEqual(stats["assisted_steps"], 1)
        self.assertEqual([row.assisted for row in timeline], [0, 1])
        self.assertEqual(timeline[1].gap_ms, 38)
        self.assertEqual(timeline[1].work_ms, 1)
        self.assertEqual(timeline[0].draw_gap_ms, 28.9)
        self.assertEqual(stats["work_p95_ms"], 1)
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            netbench.write_report(out, {"scenario": "</script>"}, {"Host": timeline})
            html = (out / "report.html").read_text(encoding="utf-8")
            self.assertIn("LegacyClonk · Network test", html)
            self.assertNotIn('"</script>"', html)
            self.assertIn('gap_ms', html)
            self.assertEqual(len((out / "timeline.csv").read_text().splitlines()), 3)

    def test_report_keeps_every_frame_without_repeating_column_names(self):
        samples = [netbench.Sample(70 + i, 28, .4, 2, 0) for i in range(500)]
        samples[222].gap_ms = 128.31
        samples[222].waits = 2
        samples[222].ready_ms = -1
        samples[334].input_ms = 61.2
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            netbench.write_report(out, {"scenario": "</script>"}, {"Host": samples})
            html = (out / "report.html").read_text(encoding="utf-8")
            # At roughly 36 frames per second a one-hour match records
            # over 120,000 samples per peer. Keep payloads compact.
            self.assertLess(html.count('"gap_ms"'), 10)
            data = html.split('<script id="data" type="application/json">')[1].split('</script>')[0]
            summary, traces = json.loads(data)
            self.assertEqual(summary["scenario"], "</script>")
            self.assertLess(len(data), 6 * len(samples) * len(vars(samples[0])))
            for key in vars(samples[0]):
                self.assertEqual(traces["Host"][key], [getattr(row, key) for row in samples])
            self.assertEqual(len((out / "timeline.csv").read_text().splitlines()), 501)

    def test_keyboard_latency_starts_when_sdl_event_is_queued(self):
        trace = """NET,tick,0,500,1,1,2,1,1,2,7,9,10,1
NET,key,12000,1,0,2
NET,tick,28000,29000,2,2,2,1,1,2,7,9,10,1
NET,exec,84000,2,0,2
NET,tick,84000,85000,3,2,2,1,1,2,7,9,10,1
"""
        stats = netbench.summarize(netbench.read_trace(trace), 1, 3)
        self.assertEqual(stats["input_p95_ms"], 72)

    def test_waits_are_not_frames_or_inputs(self):
        # One repeated frame across an 18ms wait. A 28,46,28 sequence is
        # 29.4 updates/sec even though the game loop ran a fourth time.
        trace = """NET,tick,0,1000,1,1,1,0,1,2,7,9,10,1
NET,input,17000,1,0,1
NET,tick,28000,29000,2,2,1,0,1,2,7,9,10,1
NET,tick,56000,57000,2,2,1,0,1,2,7,9,10,1
NET,exec,74000,2,0,1
NET,tick,74000,75000,3,2,1,0,1,2,7,9,10,1
NET,tick,102000,103000,4,3,1,0,1,2,7,9,10,1
"""
        data = netbench.read_trace(trace)
        stats = netbench.summarize(data, 1, 4)
        self.assertEqual(stats["p99_ms"], 46)
        self.assertEqual(stats["waits"], 1)
        self.assertEqual(stats["hitches"], 1)
        self.assertEqual(stats["hitches_with_wait"], 1)
        self.assertEqual(stats["hitch_excess_ms"], 18)
        self.assertEqual(stats["input_p95_ms"], 57)
        self.assertAlmostEqual(stats["fps"], 29.41, places=2)

    def test_only_hitches_on_a_waiting_step_count_as_both(self):
        data = netbench.read_trace("""NET,settings,1,0,20
NET,tick,0,200,1,1,1,0,1,2,7,9,10,1
NET,tick,20000,21000,1,1,1,0,1,2,7,9,10,1
NET,tick,30000,31000,2,2,1,0,1,2,7,9,10,1
NET,tick,61000,62000,3,3,1,0,1,2,7,9,10,1
""")
        stats = netbench.summarize(data, 1, 3)
        self.assertEqual(stats["waits"], 1)
        self.assertEqual(stats["hitches"], 1)
        self.assertEqual(stats["hitches_with_wait"], 0)
        # A 30 ms step at the threshold adds nothing. The 31 ms
        # hitch cost 11 ms beyond the normal 20 ms step.
        self.assertEqual(stats["hitch_excess_ms"], 11)

    def test_hitch_time_counts_each_slow_step_once(self):
        data = netbench.read_trace("""NET,settings,1,0,28
NET,tick,0,200,1,1,1,0,1,2,7,9,10,1
NET,tick,42000,43000,2,2,1,0,1,2,7,9,10,1
NET,tick,70000,71000,2,2,1,0,1,2,7,9,10,1
NET,tick,85000,86000,3,3,1,0,1,2,7,9,10,1
NET,tick,375250,375500,4,4,1,0,1,2,7,9,10,1
""")
        self.assertEqual(netbench.summarize(data, 1, 2)["hitch_excess_ms"], 0)
        stats = netbench.summarize(data, 1, 4)
        self.assertEqual(stats["hitches"], 2)
        self.assertEqual(stats["hitch_excess_ms"], 15 + 262.25)

    def test_no_success_from_disconnected_or_desynced_clients(self):
        trace = "NET,tick,1000,1100,1,1,1,0,1,2,7,9,10,1\n"
        data = netbench.read_trace(trace)
        different = netbench.read_trace(trace.replace(",7,9,", ",8,9,"))
        with self.assertRaisesRegex(ValueError, "diverged"):
            netbench.check_peers([data, different], 1, 1)
        with self.assertRaisesRegex(ValueError, "missing"):
            netbench.check_peers([data, data], 1, 2)
        with self.assertRaisesRegex(ValueError, "Synchronization loss"):
            netbench.read_trace(trace + "[critical] FATAL ERROR: Network: Synchronization loss!")

    def test_single_player_is_not_a_valid_network_run(self):
        trace = "NET,tick,1000,1100,1,1,1,0,1,1,7,9,10,1\n"
        data = netbench.read_trace(trace)
        with self.assertRaisesRegex(ValueError, "2 players"):
            netbench.check_peers([data, data], 1, 1)


if __name__ == "__main__":
    unittest.main()

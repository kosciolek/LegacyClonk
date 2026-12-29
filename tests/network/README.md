# LegacyClonk network performance

LegacyClonk runs the same game on each machine. In the default decentralized mode, every active player must supply a control packet for the next control tick, even when nobody presses a key. At the standard 28 ms step, the target is **35.7 simulation updates per second**. A peer can have good average ping and still regularly miss these deadlines.

## What to try when playing

* Use the decentralized mode with direct UDP connections where possible. If two clients cannot connect to each other, the host can forward their messages.
* **Control rate 1** sends input each simulation frame. This is the new default for hosts without an explicit setting. An existing host can select it in the lobby. Rate 2 batches two steps and may be useful when packet rate is constrained. All players follow the host's rate.
* With two players on separate machines and rate 1, an empty UDP packet can pick up a key pressed a little later in the same step. This works with a playing host or a separate server, including when that server forwards the controls. Groups, spectators and central or asynchronous games keep their usual send schedule.
* **SmoothNetworkMotion** in the Graphics section enables a second draw when there is time. Set it to false to compare presentation costs on slower machines. This is local to each player.
* Type `/chart timing` in the in-game chat to see recent step and draw rates, P99 and maximum step gaps, hitch count, steps that waited on controls, control rate and input lead. This local command reports up to 180 completed intervals, about five seconds. The usual `/chart` still opens the graphs.
* The route line in `/chart timing` counts current control connections from your machine. In a decentralized game with a separate server, **2 direct UDP** means a guest has UDP connections to the server and the other player. **1 direct UDP, 1 via host** means your controls go to the other player through the server. Check on a guest, since the server can reach both guests in either case. **Direct TCP** counts message connections using TCP, excluding connections used only for downloads. **Pending** means no usable route is known yet. A central or asynchronous guest sends controls only to the host.
* A direct connection can stay open while its packets stop arriving. When the host supplies missing direct inputs, an extra line counts the recent steps that used this help. The number can remain above zero for a few seconds after the route recovers.
* The connection display's `l` counter reports UDP fragments requested in the last statistics interval, about one second. A retry can count the same fragment twice. A successful backup can hide a drop from the receiver entirely.
* A client running an older engine still makes its own timing decisions. For the full effect use updated builds throughout the session. The packet format and synchronized game rules are unchanged.
* A server without a player still participates in control timing. For a two-player game on a separate server, check the control rate on the server. In decentralized mode the players can exchange controls directly. If they cannot reach one another the host forwards the controls, adding an extra network hop.

## Recording a real match

On each machine, turn on **Options → Network → Log network timing**. This option is off by default. Update the game's `System.c4g` along with the binary to get the option text. For a server without a menu, set `LogNetworkTiming=true` under `[Network]` before launching it. Each machine records its own view. If possible, collect files from both guests and the server. A single guest's file is useful too.

| Local chat or server command | Effect |
| --- | --- |
| `/netlog on` | Start recording for this match. |
| `/netlog mark` | Mark the current frame. Use this just after a noticeable pause. |
| `/netlog off` | Stop and finish writing pending rows. |
| `/netlog status` | Check whether this machine is recording. |

These commands stay on the local machine and leave the saved option unchanged. Wait until recording has stopped or the game has ended before copying the files. The newest data is in **NetworkTiming.log**. Older files run from **NetworkTiming.1.log** to **NetworkTiming.4.log**, newest to oldest. Send only these files and keep each machine's files in a separate folder. Ignore the empty lock file. The ordinary game log can contain chat and connection information.

| System | Default user folder |
| --- | --- |
| macOS | `~/Library/Application Support/LegacyClonk/` |
| Windows | `%APPDATA%\LegacyClonk\` |
| Linux | `~/.legacyclonk/` |

Custom profiles use `UserPath` under `[General]`. A launcher can also set a private home folder. Only one instance can record in the same profile at a time. The local macOS `./run.sh` used for these tests writes under `mac-local/profile/Library/Application Support/LegacyClonk/`.

The five files use up to 10,000,000 bytes each, **50 MB total**. A background thread writes the rows and flushes about once a second, at marks and when requesting a replay. If the disk falls behind, the queue can discard older rows. A crash can lose the tail. A file error stops logging. Turning the option off leaves existing files on disk.

The log contains a random number for each recording, numerical peer IDs, relative times, frame and control numbers, timing and route statistics. It records when a local control batch reached its turn. It excludes names, addresses, chat text, key values, game content and absolute timestamps. Files stay local until you share them.

On macOS, 12 windowed Track runs with two guests and a separate server had no hitches with or without logging. These used 70 ms RTT, 60 warmup steps, 530 measured steps and varying key timings. Averaging the slower guest's P95 key-to-draw time over seeds 7, 19 and 83 gave 83 ms with logging off and 82 ms on for direct play. With forwarding it was 129 and 132 ms respectively. The three files together averaged 134 kB per run. In a separate fast write test of 870,000 synthetic steps, the last five files held 499,933 steps without a gap or queue overrun. Actual retention depends on the number of connections and game speed.

### Reading a recording

Use Python 3.9 or later. Each folder argument reads the standard files from oldest to newest. You can also pass individual files in chronological order. A truncated row at the end of a recording counts as a skipped row.

```sh
python3 -B tests/network/timing_report.py recordings/guest1 recordings/guest2 recordings/server
python3 -B tests/network/timing_report.py NetworkTiming.log --first 1500 --last 1800 --top 10 --json
```

Look for a mark and compare the same frame on each machine. Each mark reports the largest gap in the previous ten seconds, up to 500 intervals. It can also include the gap in progress when you entered `/netlog mark`. The ongoing gap must already be longer than one and a half normal steps when marked. The next frame records its full duration once play resumes. A pause or reset clears the interval. If the recording ends before that frame, check `longest_pending_ms`.

In three local matches the standalone server received `/netlog mark` while it was waiting on frame 79. The reports showed a gap of 269, 265 or 257 ms ending at frame 80. A mark submitted only 30 ms into the 269 ms interval kept the previous result. The gap was still below the 42 ms threshold when the command arrived.

A positive `ready_ms` means the controls arrived after the first attempt to advance. A high `resume_ms` means more time passed before the game consumed them. If they were ready early, check work on the previous step, draw gaps and other peers. A long step can have several causes.

Use `--inspect FRAME` to check a marked step and a few of its neighbors on every machine. Each recording retains its separate session ID and relative clock. Choose logs from the same match. The same interruption can reach different players a few steps apart.

```sh
python3 -B tests/network/timing_report.py recordings/guest1 recordings/guest2 recordings/server \
  --inspect 77 --inspect 78 --inspect 80 --top 1
```

In one [direct route interruption](#losing-the-direct-route-during-play), all three machines waited for controls, each on a different step. A filter keeping only frame 78 would miss the pauses on the other two. The gaps below are in milliseconds.

| Frame | Guest 1 | Guest 2 | Server |
| ---: | ---: | ---: | ---: |
| 77 | 26 | 263 | 28 |
| 78 | 280 | 28 | 28 |
| 80 | 37 | 28 | 252 |

`--inspect` leaves the whole recording available for comparison with the longest steps, previous work and nearby link samples. The JSON report lists the requested intervals in `inspected` and any missing frame numbers in `unavailable`. The first step after a reset has no completed interval. `--first` and `--last` still limit which rows are read.

For each marked pause and each of the longest steps, `timing_report.py` shows the nearest link samples before and after the advance, up to 1.5 seconds away. The signed offsets are relative to the end of the gap. It shows the last contributor, the server for a forwarded contributor, and any link with repair requests. The `--json` report keeps both snapshots for all peers under `worst[].routes` and `marks[].worst_step.routes`, including traffic rates. Missing samples stay absent. Requests count fragments during a statistics interval and may include other messages. A nearby repair alone cannot identify the cause of the pause.

* **F1** records a completed step. It includes the resulting frame, target step duration, gap since the last advance, work through graphics, draws and longest draw interval, control rate, mode, lead, control tick, waits, readiness, resume delay, transit estimate, last contributing peer, host assistance and input times. Work excludes sound. The first step after a reset has no gap. Steps between control ticks have no deadline. The latest contributor can include the local machine and can be ambiguous within one millisecond. A complete turn from the host identifies the host.
* **L1** samples each control route about once a second. It gives the remote peer, UDP, TCP, forwarding or pending status, last round trip, requested fragments including retries and approximate bytes per second in and out. A forwarded peer has no separate connection statistics. Check the host route as well. A request count is a snapshot of a completed interval. It cannot give an exact packet loss percentage.
* **P1** reports progress once a second, even while waiting. The report shows the longest sampled time since an advance while a control was missing. A gap without an ending frame has no completed step to measure. Check overruns and missing frames before drawing conclusions. Pausing or resynchronizing resets the interval.
* **M1** marks a frame manually.
* **R1** records a guest's request for the host to replay a turn during live play. It includes the tick and the first missing directly connected peer that qualified for the request. There can be several missing inputs. This does not identify which direction, connection or machine caused a delay. A renewal of ongoing assistance does not count as a new missing turn.

All row types start with the recording ID, local client number, elapsed milliseconds and frame. Recording IDs are local. Match frames across machines in the same game.

In a four-guest test, frame 201 on peer 4 had a gap of 271 ms. Peer 0, the host, supplied the complete turn. The report now shows that 74 ms before the step finished, peer 4 was still missing peer 3's input for tick 200. The preceding step shows another useful distinction. When the same guest requested tick 199, it was missing peer 2, which was waiting on a different connection. A missing input can be a consequence of a pause somewhere else.

In six matches with 25 recordings on macOS, the relay saw all 19 logged requests for the corresponding turns. For every request the host's own message had already arrived and the named player's direct message had yet to arrive in the simulation. The final contributor was the host in 12 of these steps. The other seven steps showed another player as the last source. Across 22 matches including different link delays, limited uploads and departures, all 116 recorded requests from 108 files matched the corresponding packets and completed steps.

`queue_ms` measures from the oldest local player control in a batch to submission. `input_ms` measures from that same point until the game consumes the corresponding turn. It excludes time before input entered the game queue. A control can have no visible effect or be skipped in asynchronous mode. For visible motion use the [windowed movement test](#time-to-the-first-pixel-of-a-walk).

To check the recording against the more detailed test trace, add `--timing-log` to a benchmark. This also checks for input timings on every playing machine and rejects malformed rows and queue overruns. Its timeline labels an interval by its starting frame. For example, compare timeline frame 77 with recording frame 78.

```sh
python3 -B tests/network/netbench.py --server --scenario track --profile peer-outage --timing-log \
  --warmup 60 --frames 530 --seed 23 --out /tmp/lc-timing
python3 -B tests/network/timing_report.py /tmp/lc-timing/Client /tmp/lc-timing/Client2 --first 61 --last 590
```

### Checking uneven drawing in an existing recording

Even with zero simulation hitches, alternating short and long draw intervals can look uneven. Check `draws_per_second`, `draw_gap_ms` and `paired_draw_delta_ms` together. The rate counts completed draws, including repeated positions during a wait. The gap distribution uses the longest draw interval reported at each step. The last measure estimates how unequal the two draw intervals are in a step with two draws and no control wait. Check the sample count before drawing conclusions.

For example, one recording had **71.03 draws/s and zero hitches**. The two gaps differed by 3 ms at the median and 10 ms at P95. The game records the longer gap. Subtract it from the time between the ends of two consecutive steps to estimate the shorter gap. If the total is 28 ms and the longer gap is 19 ms, the shorter gap is about 9 ms. The difference is 10 ms. Missing frames, resets, a previous step without a draw or an inconsistent result exclude the pair.

This works with existing logs. Across six of the two-guest Track games above, the report recovered 6,211 pairs from 12 recordings. The P95 difference for each recording was within 0.44 ms of the same pairs measured at draw completion by the benchmark. One individual estimate was off by 2.74 ms. The calculation uses millisecond step times and includes the small delay between finishing the draw and logging the step. It cannot measure physical display refresh or tell whether anything moved.

### Measuring how far a player fell behind

Repeat `--inspect` to measure the time between the earliest selected frame and each later one. Choose a starting frame before the interruption. The report skips spans that cross a reset or a missing step. Look for `spans` in the session JSON.

```sh
python3 -B tests/network/timing_report.py recordings/guest1 recordings/guest3 \
  --inspect 190 --inspect 295 --inspect 860 --top 1
```

In one eight-guest test, a direct link failed after frame 190. Guest 1 took 3,471 ms to reach frame 295. Guest 3 took 3,285 ms. Guest 1 lost **186 ms relative to guest 3**. By frame 860 the durations were 19,264 and 19,186 ms, leaving 78 ms of that difference. This measures a change in timing. It cannot say which machine was ahead at frame 190.

The start times of the recordings cancel out. Use short spans to limit clock drift between machines. Across 1,600 comparisons between pairs in 20 local matches, the largest difference from the benchmark's shared clock was 1.65 ms or less. These used frames 190, 295, 430, 700 and 860 in 128 recordings.

## Approaches ranked by expected return on effort

The ranking favors a reduction in visible pauses and input delay with low risk to saved games, replays and multiplayer synchronization. Each approach needs a test that can distinguish better pacing from a deeper input queue.

| Rank | Approach | Return and cost | Decision |
| --- | --- | --- | --- |
| 1 | Wake on the missing tick, send controls ahead using the actual route, sample keys before sending | High return for occasional and sustained jitter at modest engineering cost. Every extra buffered frame costs 28 ms. | Implemented and measured first. |
| 2 | Reduce ordered background traffic, tolerate reordering, retry loss promptly, send limited backup copies | High return on lossy links. Requires careful duplicate handling, bandwidth limits and tests under loss. | Implemented using existing UDP sequence numbers. |
| 3 | Draw motion between simulation updates | Helps display cadence even on good links. Costs GPU time and can delay the displayed end of a movement by half a step. | Implemented with a time budget and a local switch. |
| 4 | Predict selected local actions | Useful on high-latency routes. Requires reconciliation for movement, digging, attachments and script effects. | A possible next step if responsiveness is still limited after measuring actual play. |
| 5 | Restore and replay the whole simulation when a prediction is wrong | Largest potential latency reduction and highest cost. Terrain, scripts, physics, RNG, object lifetimes, audio and network side effects all need explicit treatment. | Deferred. The benchmark can test synchronization, but restoring recent state and replaying several ticks inside one step has yet to be demonstrated. |

[Deterministic Lockstep](https://gafferongames.com/post/deterministic_lockstep/) describes buffering inputs indexed by tick and redundant delivery over UDP. Riot's [Gameplay Consistency Update](https://playvalorant.com/en-us/news/game-updates/valorant-gameplay-consistency-update/) discusses recovering from jitter without keeping excess delay. [RFC 3550 §6.4.1](https://www.rfc-editor.org/rfc/rfc3550.html#section-6.4.1) describes tracking variation in packet spacing. Here the reference interval comes from the game tick and control rate, so no remote clock synchronization is needed.

[QUIC loss detection](https://www.rfc-editor.org/rfc/rfc9002.html#section-6) illustrates why reordering and lost recovery traffic need separate treatment. The engine retains its own protocol and uses a short reordering window and bounded exponential backoff. [Fix Your Timestep!](https://gafferongames.com/post/fix_your_timestep/) explains interpolation between known states. [Factorio's latency hiding](https://www.factorio.com/blog/post/fff-302) and [GGPO](https://www.ggpo.net/) describe the additional prediction and state-management work in the last two options.

## Would QUIC help?

The [connection manager](../../src/C4Network2IO.cpp) prefers UDP for messages, including player controls, and TCP for bulk data such as [resource chunks](../../src/C4Network2Res.cpp). Either connection can serve both roles. The engine's [reliable UDP receiver](../../src/C4NetIO.cpp) delivers packets in order. A lost background message can hold up a later control. A missing control can also stop the simulation even if later controls have already arrived.

[QUIC streams](https://www.rfc-editor.org/rfc/rfc9000.html#section-2) could isolate unrelated traffic if the protocol used separate streams. Each ordered stream would still have to recover its own losses. [QUIC DATAGRAM](https://www.rfc-editor.org/rfc/rfc9221.html#section-5.2) leaves retransmission to the application, so the game would still need a way to supply every required input. [QUIC also uses UDP](https://www.rfc-editor.org/rfc/rfc9308.html#section-2), which leaves a role for TCP on networks that block UDP.

The first tests reproduced the stalls with TCP disabled. A transport rewrite has low expected return for that case. If future traces show frequent waits behind resource transfers, first measure how often a complete control is stuck behind an unrelated missing packet and compare a separate control channel.

## Measured results

These are individual local runs on Apple Silicon with two real macOS engine processes, Lava Caves, decentralized controls, seed 7, 60 warmup frames and 600 measured steps. The baseline uses the original scheduling with test instrumentation. The middle row in each group keeps the original control rate and was measured before the last refinements to UDP retries and backup duration. The last row uses the new default. This comparison predates the two-player input sampling change below. Each column gives the worse of the two peers. Times are milliseconds. A hitch is an interval longer than 42 ms.

| Network | Build and rate | Steps/s | P99 gap | Max gap | Hitches | P95 queued input |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 70 ms RTT | Baseline, 2 | 28.02 | 84.36 | 113.16 | 135 | 112.58 |
| 70 ms RTT | Updated, 2 | 35.71 | 30.43 | 35.21 | 0 | 86.45 |
| 70 ms RTT | Updated, 1 | 35.72 | 30.15 | 30.23 | 0 | 58.21 |
| 96 ms RTT, higher jitter | Baseline, 2 | 24.91 | 112.61 | 141.25 | 161 | 168.04 |
| 96 ms RTT, higher jitter | Updated, 2 | 35.70 | 30.47 | 37.35 | 0 | 113.52 |
| 96 ms RTT, higher jitter | Updated, 1 | 35.71 | 30.14 | 34.76 | 0 | 85.82 |
| 70 ms RTT, 2% loss | Baseline, 2 | 28.01 | 139.94 | 1093.16 | 90 | 195.62 |
| 70 ms RTT, 2% loss | Updated, 2 | 35.24 | 31.82 | 148.89 | 2 | 86.05 |
| 70 ms RTT, 2% loss | Updated, 1 | 35.37 | 30.88 | 122.12 | 3 | 85.36 |

These headless results measure queuing to execution. Use the windowed keyboard test below to include event handling and drawing. The relay counted 1,265 datagrams on the original clean WAN run and 909 at the same rate after the update. The new default sent 1,616. With protection active on the lossy path, the new default sent 3,012 datagrams, including 1,392 repeats. The seed fixes a sequence of random decisions, so changing traffic changes which messages are lost. The three loss runs dropped 29, 35 and 69 datagrams respectively. These measurements include startup and shutdown traffic. Expect variation between runs and on the public Internet.

The targeted recovery test dropped a control and the first request for its replacement. In a separate pair of 290-step runs, the worst gap went from 243.78 ms with a 120 ms initial retry to 154.09 ms with the short retry. The client reported two requested fragments, counting both attempts to recover the same packet.

On the updated build, a 70 ms RTT windowed comparison with SDL input kept both players at 35.7 steps/s with zero hitches. Smoothing raised the slower player's draw rate from 35.7 to 71.0 draws/s and reduced the worse P99 draw gap from 33.85 to 21.54 ms. With smoothing on, P95 was 71.65 ms to execute a key, 75.72 ms to finish the first draw and 92.25 ms to finish a draw at the current position. Those keys were scheduled 12 ms into a step.

A second comparison used the Track scenario, 750 measured steps, 70 ms RTT and key events at varying offsets within each step. The reported pixel distance is the largest change along either axis among objects visible in two consecutive draws. Both peers stayed synchronized with zero simulation hitches. These measurements stop at the game's drawing code.

| Smoothing | Draws/s with movement | P95 distance (px) | P99 draw gap (ms) | P95 key to execution (ms) | P95 key to first draw (ms) | P95 key to full draw (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Off | 35.71 | 6 | 34.58 | 83.04 | 86.24 | 86.24 |
| On | 71.38 | 3 | 19.53 | 82.69 | 85.63 | 100.30 |

### Collecting newer input in two-player games

These runs isolate the change to input sampling, before adding a safety check for slow rendering. Both builds already use pacing, UDP repair, rate 1 and motion smoothing. The two players ran Track with 60 warmup frames, 530 measured steps and SDL key events at varying offsets (`--sweep-keys`, seed 23). Delay varied independently in each direction with zero configured loss. The table shows the worse player per column, in milliseconds. There were no simulation gaps over 42 ms or peer disagreements in either set of ten runs.

| RTT | One-way jitter | P95 key to first draw before | After | P99 step before | After |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 20 | ±3 | 58.47 | 51.93 | 30.36 | 30.37 |
| 40 | ±5 | 86.21 | 68.86 | 30.45 | 30.49 |
| 50 | ±6 | 87.13 | 69.18 | 30.49 | 30.38 |
| 56 | ±6 | 84.74 | 72.67 | 30.57 | 30.34 |
| 70 | ±7 | 86.64 | 84.92 | 30.21 | 32.13 |
| 90 | ±8 | 113.86 | 99.77 | 30.51 | 30.53 |
| 100 | ±10 | 113.09 | 99.44 | 30.58 | 30.49 |
| 110 | ±7 | 113.59 | 98.14 | 30.44 | 34.42 |
| 140 | ±12 | 141.76 | 126.25 | 30.41 | 30.42 |
| 190 | ±18 | 167.66 | 157.52 | 30.74 | 30.27 |

An input just after the old send time can save a full 28 ms step. The benefit varies with the fraction of a step available after allowing for transit and jitter. At 70 ms RTT the worst player's waits rose from one to seven in 530 steps for a relatively small gain. The 110 ms run also had a larger P99 gap. Check both latency and pacing across several seeds before tuning the margin.

With the slow-frame safeguard, the same 50 ms test returned 69.33 ms P95 to first draw and a 30.46 ms P99 step. Two 720-step repeats at 70 and 110 ms with seeds 7 and 87 had P99 steps between 30.30 and 30.76 ms. In one 70 ms run both processes had a single 43–45 ms step at frame 452 while controls were already 30–32 ms early. For a repeatable case like this, trace main-thread scheduling and buffer swaps before increasing the network lead.

Keep the half-step limit when experimenting with the sampling deadline. A 21 ms limit instead of 14 ms sometimes reduced average delay, but a key that just misses the deadline has to wait for the next turn. With a standalone server and two players on LAN, P95 time to first draw rose from 42 to 54 ms and P95 to the first pixel of a walk rose from 68 to 80 ms. At 50 ms RTT and ±6 ms jitter with a playing host those numbers went from 74 to 83 ms and 100 to 108 ms. These were individual 750-step Track runs after a 60-step warmup, with `--sweep-keys --seed 23` and no loss.

### Collecting keys before the midpoint draw

When a stable two-player match has at least two steps of lead, a send in the first quarter of a step can leave 3 ms for the event loop. This is well before the scheduled midpoint draw at 14 ms. Later sends and one-step leads retain the 5 ms margin. The maximum delay is still half a step. Moving the deadline by 2 ms can let a key make an earlier turn, saving a full step. It can also allow sampling on a step that previously had less than the 4 ms minimum available.

These are averages of four windowed Track runs per build at 70 ms RTT, ±7 ms jitter each way and no loss. Use `--sweep-keys --frames 750 --warmup 60` with seeds 7, 19, 23 and 83. Each match had 34 walking starts per player, all matched. The mean includes both players. Other columns take the worse player per match before averaging.

| Direct route | Mean key to first pixel | P95 key to first pixel | P99 step | Steps with a wait |
| --- | ---: | ---: | ---: | ---: |
| Two players including the host | 89.3 → 84.6 ms | 112.9 → 110.1 ms | 30.68 → 30.53 ms | 5.5 → 8.25 |
| Two guests and a standalone server | 85.6 → 82.6 ms | 110.2 → 108.6 ms | 30.50 → 30.52 ms | 1.5 → 2.25 |

All eight updated direct matches had zero hitches. The four forwarded matches at the same RTT also had zero, but their deferred sends were near the middle of the step. Do not expect this adjustment to help on every link. A changing lead can have a larger effect. In one 90 ms run both guests used two steps before the change and mostly three after it, with P95 first draw rising from 88 to 98 ms. Neither run sampled in the early window.

### Two players on a separate server

The host runs the game in console mode with no player and no renderer. Both players run windowed clients. The server supplies controls and simulates every step. These results use Track, 70 ms RTT on each active link, seed 23, SDL key events at varying offsets, 60 warmup frames and 530 measured steps. The baseline uses the original engine with the same test hooks and headless graphics support. The updated measurements precede any special input scheduling for a non-playing server.

Each column reports the worse **playing client**. The first draw can contain an intermediate position. The full draw column waits for the current position. Both exclude display scanout.

| Route | Build and host control rate | Steps/s | P99 gap (ms) | Hitches | P95 key to first draw (ms) | P95 key to full draw (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Direct | Original, 2 | 25.39 | 85.61 | 184 | 197.61 | 197.61 |
| Direct | Updated, 2 | 35.71 | 30.45 | 0 | 112.67 | 127.86 |
| Direct | Updated, 1 | 35.71 | 30.39 | 0 | 85.79 | 101.78 |
| Through server | Original, 2 | 27.43 | 141.42 | 93 | 225.89 | 225.89 |
| Through server | Updated, 2 | 35.71 | 30.28 | 0 | 169.71 | 184.05 |
| Through server | Updated, 1 | 35.70 | 30.67 | 0 | 141.57 | 157.21 |

The scheduler can also leave an empty control open on the two playing clients when the third participant is a non-playing host. This requires measured UDP connections to the server and, when connected directly, to the other player. The server continues sending on its regular schedule. A missing direct route uses the existing estimate for the two forwarding legs.

The next comparison isolates that extra input time at rate 1. Both players and the server were updated together. The 50 ms link had 6 ms of jitter each way and the 70 ms link had 7 ms. There were no hitches on any of the three machines in these runs.

| Route | P95 key to first draw before (ms) | After (ms) | P99 step after (ms) |
| --- | ---: | ---: | ---: |
| Direct, 50 ms RTT | 86.41 | 68.37 | 30.55 |
| Through server, 50 ms RTT | 114.75 | 100.52 | 30.37 |
| Direct, 70 ms RTT | 85.79 | 82.83 | 30.56 |
| Through server, 70 ms RTT | 141.57 | 124.92 | 30.44 |

These are individual local runs. Allowing time for later input can lead to more short waits, even with no gap over 42 ms. In the 70 ms direct case the worse player had three waits after the change and none before.

### Time to the first pixel of a walk

The first draw after an input can show the same character position as before. Walking starts with a fraction of a pixel of horizontal movement per step. In 13 windowed Track matches the test matched all 1,200 left and right presses. The median time between the first draw after the command and the first visible change in horizontal position was 26 ms.

These are separate, longer runs of the original engine with only benchmark instrumentation and the updated build. Both use the same keyboard sweep and position tracking. Each pair used Track, seed 23, 60 warmup steps and 880 measured steps, giving 40 presses per player. Each column gives the worse playing client for that metric. The host used the desktop executable in console mode when it had no player. The original host ran at control rate 2 and the updated host at rate 1. RTT is 70 ms with ±7 ms jitter each way unless specified.

| Match | P95 key to first pixel | Longest pause in motion | Hitches |
| --- | ---: | ---: | ---: |
| Two guests, direct | 186 → 113 ms | 114 → 31 ms | 229 → 0 |
| Two guests, forwarded | 214 → 152 ms | 172 → 34 ms | 97 → 0 |
| Two guests, direct at 50 ms RTT and ±6 ms jitter | 192 → 97 ms | 91 → 32 ms | 267 → 0 |
| Two players including the host | 190 → 111 ms | 116 → 33 ms | 174 → 0 |
| Four players including the host | 178 → 114 ms | 91 → 33 ms | 212 → 0 |

With the standalone server and the updated guests the worse P95 was 114 ms direct and 153 ms forwarded, with no hitches. All ten comparison games and both standalone tests matched every press. To repeat the direct standalone case, add `--host-launcher` with the server path to this command.

```sh
python3 -B tests/network/netbench.py --server --scenario track --profile wan \
  --sweep-keys --frames 880 --warmup 60 --seed 23 --max-input-move-ms 150
```

### Standalone server

The same tests also ran with a macOS `USE_CONSOLE` executable serving two windowed clients. The server and both clients ran the same revision of the networking code. These results include the changes to backup traffic for busy hosts below. The server had no hitches in the four clean runs and never deferred a control for input.

| Route | P99 step (ms) | Hitches | P95 key to first draw (ms) | P95 key to full draw (ms) |
| --- | ---: | ---: | ---: | ---: |
| Direct, 50 ms RTT | 30.39 | 0 | 68.76 | 84.40 |
| Through server, 50 ms RTT | 30.37 | 0 | 97.55 | 113.60 |
| Direct, 70 ms RTT | 30.45 | 0 | 82.76 | 98.28 |
| Through server, 70 ms RTT | 30.43 | 0 | 127.59 | 142.68 |
| Direct, 70 ms RTT, 2% loss | 46.65 | 7 | 142.80 | 156.86 |
| Through server, 70 ms RTT, 2% loss | 42.12 | 6 | 160.95 | 180.50 |

With the direct connection blocked for the first 25 seconds, the first direct control passed at 25.22 seconds. The worse client's P95 key-to-first-draw time fell from 126.94 ms over the first 300 measured steps to 84.15 ms over the final 500. In 1,800 measured steps the worst client had two gaps of 43–44 ms, one with the controls already available.

### Sending the non-playing server's turns early

When all guests send each other controls directly, a separate server can give its own packets more time to recover. Each guest's regular forwarding request tells the server whether another recipient needs a copy. The server checks every active guest before increasing its lead. Emergency replay on an established direct route can still share this connection. Forwarding shares an ordered connection with those packets, so an early server control could still block a later player input.

The server allows one way to deliver the packet, a round trip to request and deliver a repair, and two steps to notice a gap and handle reordering. The original allowance below adds one step per 125 ms up to four extra steps or 15 total. Two directly connected guests can now use a larger allowance as described in the next section. This uses the existing protocol. The steady packet rate stays the same. A server command in the normal control queue can take up to 112 ms longer at the usual step length. Player input keeps its own timing. If a route or role changes, the usual lead reduction rules shed spare steps.

This applies to a host without a local player, at least two players, decentralized rate 1 at the default speed and an estimated transit time above half a step. In the 70 ms tests, the host typically sent six steps ahead with direct controls and two while forwarding. Check the lead in the server's timeline. On direct connections the players usually stayed two steps ahead.

Here each column gives the worse playing guest per run, averaged over seeds 7, 23, 83 and 145. Use `--server --scenario track --warmup 60 --frames 720` and the profile below. These were real macOS clients with the standalone server, 70 ms RTT and ±7 ms jitter. The two windowed rows used `--sweep-keys`. Their input delay measures time to the first pixel of a walk. The headless rows measure time from queuing to execution.

| Direct match | Profile | Hitches | Extra time in hitches | Longest step | P95 input |
| --- | --- | ---: | ---: | ---: | ---: |
| Two guests, windowed | `wan` | 0.25 → 0 | 6 → 0 ms | 38 → 36 ms | 108 → 109 ms |
| Two guests | `recovery` | 1 → 0.75 | 134 → 12 ms | 162 → 42 ms | 58 → 58 ms |
| Two guests | `control-loss` | 3 → 1.25 | 238 → 111 ms | 135 → 123 ms | 72 → 71 ms |
| Two guests, windowed | `loss` | 3.5 → 1 | 263 → 93 ms | 129 → 98 ms | 142 → 118 ms |
| Four guests | `wan` | 0 → 0 | 0 → 0 ms | 36 → 35 ms | 58 → 58 ms |
| Four guests | `control-loss` | 7.25 → 6.25 | 316 → 265 ms | 136 → 135 ms | 109 → 103 ms |

The strongest result is for a lost server turn and a lost request to resend it. Ordinary player packets can still arrive late. Random loss can affect different packets across builds. On a constrained 64 kbit/s upload with 2% control loss and seed 23, backup traffic filled the queue in both runs. The worst machine's extra time in hitches rose from 10.0 to 12.9 seconds. Test upload pressure separately.

### When the players are closer to each other than to the server

Two players can exchange controls in much less time than it takes to reach the server. They used to queue input for the slower journey too. A non-playing server can instead consume their controls later while still supplying its own turns well ahead. All three machines still execute every turn in order. This applies only to decentralized rate 1 at standard speed with two players on distinct guests and measured UDP connections.

A guest first needs at least a step of difference in estimated travel time and three steps of spare time on incoming server controls. Every half second of that headroom can shorten the transit budget by another step, up to three. The direct player connection sets the lower bound. If a server turn is less than a step early or the player route changes, the guest stops using this allowance. The ordinary timing filter absorbs a single late server sample.

For this pair the server can add up to eight steps to its own lead over the first second, still capped at 15 total. This can delay a queued administrative command by up to 224 ms over a normal player queue, 112 ms more than the previous limit. On macOS and Linux the server can bring the next step forward by 1 ms when all controls are at least two steps early. The guest with a longer route to the server can also start several steps behind the other guest. While shortening the queue it can gain 1 ms per step, up to 84 ms in total at normal speed. It needs all inputs at least a step and a half early and more than a single step of lead. Windows keeps its periodic timer.

Group games retain the four-step limit. Forwarded player traffic keeps its regular timing.

```sh
python3 -B tests/network/netbench.py --scenario track --sweep-keys --server \
  --link 150 15 0 --route Client Client2 25 3 0 \
  --seed 7 --frames 1050 --warmup 60 --out /tmp/lc-distant
```

The table averages three Track matches per build on macOS with a standalone host. Use seeds 7, 19 and 83 and the links shown below. Times are milliseconds. Each link gives the RTT and the amount of jitter in either direction. Player columns use the higher result of the two guests in each match. Walking measures a press to the first pixel of local motion. Remote input ends at execution on the other player. Step lag measures the delay behind the earliest machine.

| Server links | Player link | P95 walk | P95 remote input | Player hitches | P95 player lag | P95 server lag | Server hitches |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 150 ±15 | 25 ±3 | 150 → 89 | 126 → 60 | 0 → 0 | 6 → 4 | 21 → 75 | 0 → 0 |
| 110 ±9 | 50 ±6 | 126 → 99 | 106 → 70 | 0 → 0 | 10 → 4 | 13 → 35 | 0 → 0 |
| 190 ±18 | 35 ±4 | 167 → 99 | 148 → 70 | 0 → 0 | 11 → 5 | 26 → 94 | 0 → 0 |
| 100 ±8 and 170 ±15 | 75 ±7 | 156 → 125 | 130 → 94 | 0.3 → 0 | 36 → 13 | 43 → 64 | 0.3 → 0 |
| 70 ±7 | 70 ±7 | 109 → 109 | 81 → 80 | 0 → 0 | 5 → 4 | 4 → 4 | 0 → 0 |
| 70 ±7 | Via server | 152 → 161 | 126 → 133 | 0 → 0 | 44 → 42 | 0 → 0 | 0 → 0 |

The apparent slowdown on the forwarded route did not repeat. In a separate set of nine matches per build at 70 ms through the server, average P95 walking response changed from 154.8 to 153.3 ms. Remote execution changed from 126.4 to 127.9 ms. There were no hitches. These used seeds 7, 19, 83, 23, 47, 105, 5, 79 and 177, alternating which build ran first. Both versions use the full two-leg estimate on this route.

In nine matches per build using the same seeds, 150 and 25 ms links and a longer 180-step warmup, we dropped 2% of packets at random on all three links. Mean P95 walking response changed from 161 to 112 ms. The average hitch count on the worse guest was 3.1 before and 2.4 after. Extra time in these pauses per 1,050 steps went from 202 to 148 ms on the worse guest and from 145 to 414 ms on the non-playing server. P95 execution on the other player improved from 181 to 84 ms.

With the same nine seeds, dropping only 2% of original controls using `--profile control-loss` changed P95 walking response from 158 to 91 ms and extra time in the worse guest's pauses from 115 to 91 ms. The host spent 73 and 119 ms extra respectively. For that profile use `--route Host Client 150 15 0 --route Host Client2 150 15 0` in place of `--link` and retain the player route. With 0.5% random loss on the server links alone, three matches per build gave 157 and 94 ms for P95 walking response.

Use `python3 -B tests/network/suite.py --case distant-server` for the stable part of this match with no loss. It measures 530 steps after 180 warmup steps. The P95 limits are 90 ms for input execution or 100 ms for the first draw with `--sweep-keys`. Both variants also check the other player's execution against a 110 ms limit.

### Keeping the relay supplied during an interruption

When the nearby players send just one turn ahead, a broken direct link can cause two pauses. They wait for the host to replay the missing turn. Then the host has to wait for them to send the next one over the slower connection. While waiting for that first reply, each guest can now send one more future turn per retry through the usual input queue. The increase is limited by the host ping, the steps saved on the direct route plus two, and the 15-step maximum. This only applies when the guest was using spare time from the server.

Repeat the distant-server test with `--warmup 180 --frames 1050 --profile peer-outage`, replacing `--link 150 15 0` with `--route Host Client 150 15 0 --route Host Client2 150 15 0`. Keep the 25 ms player link. During the four-second outage, the slower guest's extra time in hitches averaged 570 ms originally, 485 ms with the shorter input queue, and 327 ms with the extra sends. Its average longest gap was 512, 360 and 355 ms. The host had eight hitches across three runs instead of seven. Its average extra time fell from 350 to 183 ms. The next few keys can spend longer in the queue. With a restricted upload the replay burst can still overwhelm the server. At 96 kbit/s with a 100 ms queue, one 720-step match with seed 23 saw 383 queue drops instead of 259. Extra time in the worse guest's pauses rose from 2.85 to 3.38 seconds.

### Replaying completed turns without sending future controls twice

A server can be many turns ahead in the controls it sends. When the two players lost contact and both requested help, the server sent the missing turns and then repeated its individual packets from later turns to each player. In one run each reply contained 13 extra packets. A new copy in the reliable stream occupies a second spot in the queue, even when the recipient already has the original.

When the server is already forwarding complete turns to a player, it now replays every completed turn from the requested one onward and stops at the first incomplete one. The stream delivers that one as soon as the server has all the inputs. Joining, synchronizing a stop and recovery without a live stream retain the full replay.

The following tests used Track for 720 steps after 180 warmup steps. A four-second outage affected just the first two guests. The upload capacity was shared by all connections from each machine with a 100 ms queue. Each row gives the mean over seeds 7, 19 and 83. Drops include startup on every machine. Excess is the time beyond 28 ms in gaps longer than 42 ms for the worse player in each match. Remote input is the worse player's P95 from queuing to execution on another player's machine. Each cell compares the earlier build (`44eeae78`), the shorter player queues with help during an interruption, then the same code with the smaller replay. The group scheduling rules are identical across the three builds.

Use `--server --profile peer-outage --scenario track --warmup 180 --frames 720` with `--uplink KBPS 100` on limited links. A distant server uses the routes above. For mixed distances, use those same three overrides and add `--players 4`. All other routes use 70 ms RTT with ±7 ms jitter. Omit `--server` for a playing host.

| Players and upload per sender (kbit/s) | Queue drops | Excess (ms) | Longest step (ms) | P95 remote input (ms) |
| --- | ---: | ---: | ---: | ---: |
| 2 guests, distant server, 96 | 219 → 280 → 3 | 2779 → 2856 → 392 | 751 → 576 → 369 | 599 → 638 → 247 |
| 2 guests, distant server, 128 | 21 → 108 → 0 | 1013 → 1678 → 374 | 590 → 521 → 375 | 254 → 430 → 221 |
| 2 guests, 96 | 142 → 229 → 3 | 1602 → 2070 → 361 | 381 → 512 → 338 | 363 → 384 → 162 |
| 4 guests, 192 | 55 → 16 → 11 | 694 → 440 → 370 | 348 → 346 → 337 | 256 → 181 → 143 |
| 4 guests, mixed distances, 192 | 109 → 25 → 13 | 1376 → 857 → 672 | 642 → 598 → 585 | 363 → 259 → 234 |
| 4 including host, 192 | 7 → 7 → 6 | 316 → 325 → 315 | 312 → 320 → 317 | 124 → 129 → 129 |
| 2 guests, distant server, unlimited | — | 571 → 342 → 347 | 517 → 355 → 358 | 204 → 212 → 193 |
| 4 guests, unlimited | — | 279 → 259 → 270 | 277 → 275 → 280 | 109 → 112 → 118 |
| 8 guests, 512 | 110 → 122 → 123 | 486 → 562 → 660 | 331 → 335 → 323 | 143 → 147 → 154 |

On the distant 96 kbit/s link the remaining three drops all happened at startup. The replay itself no longer overflowed the queue. At 128 kbit/s the server also absorbed the opening burst. With unlimited upload the main benefit came from filling the shorter queue during the wait. Remote input on the four-guest link was 9 ms slower than the earliest build in these three matches.

Eight guests exposed a separate problem. Once the first two had stopped sending, the six others could also run out of turns. If the server was still waiting for a player, it could send all available inputs for many future turns to each of those six. The queue lost an average of 62 packets after the outage began. Extra time in hitches rose to 660 ms even though the longest pause was a little shorter.

### When other players also ask for help

Suppose guests 1 and 2 have lost contact. They ask the host to send completed turns while their direct connection recovers. The other guests keep running until they use up the inputs sent by guests 1 and 2 before the break. Then everyone can ask for more input at once.

A host that lacks an input cannot supply it by replaying later turns. It now sends the inputs it has for the requested turn and stops there. This applies when an active guest has already sent its own input for that turn during live play. It works even when the first request comes from a guest with a healthy connection to everyone. Joining, synchronizing a stop and the stream of complete turns to a guest receiving help keep their existing behavior. A second, unrelated connection failure can still require another request.

In one eight-guest game, six requests triggered 36 packets apiece. In a repeat after the change the server sent eight to each requester. The table shows means over three pairs of Track games per setup, seeds 7, 19 and 83, with the same four-second interruption and 720 measured steps as above. Drops are from the start of the interruption through shutdown on the server. They exclude the initial transfer. The times show the worse player's total excess time in hitches, longest gap and P95 time to execution on a remote player.

| Players and upload per sender (kbit/s) | Server drops | Excess (ms) | Longest step (ms) | P95 remote input (ms) |
| --- | ---: | ---: | ---: | ---: |
| 8 guests, 512 | 37 → 0 | 586 → 310 | 317 → 329 | 151 → 130 |
| 8 guests, 768 | 0 → 0 | 357 → 303 | 292 → 306 | 139 → 128 |
| 8 including host, 512 | 3 → 0 | 381 → 283 | 309 → 307 | 138 → 134 |
| 6 guests, 384 | 7 → 0 | 351 → 315 | 309 → 321 | 134 → 150 |
| 4 guests, 192 | 0 → 0 | 338 → 315 | 321 → 343 | 140 → 146 |
| 8 guests, unlimited | — | 259 → 271 | 270 → 275 | 109 → 112 |
| 5 guests, mixed delays, 256 | 30 → 0 | 1109 → 996 | 755 → 703 | 342 → 326 |
| 8 guests, mixed delays, 512 | 102 → 0 | 1051 → 1105 | 689 → 706 | 369 → 298 |

The largest gain on the standard 70 ms links was with eight guests and 512 kbit/s uploads. Extra time in pauses fell in all three pairs. The initial transfer still exceeded this budget, with 65 server drops on average before the outage. With spare capacity the difference was small and sometimes unfavorable. The P95 remote input result also varied, rising by 16 ms for six guests even though the total time in hitches fell. In two of those three runs, the guest setting the new maximum already had a four-step input lead at step 180, before the outage at turn 196. The send window during startup can affect the comparison.

For the mixed delays add `--route Host Client 200 30 0.1 --route Host Client2 150 22 0.3 --route Client Client2 85 12 0.25`. The two players with the broken link can take longer to request help than their neighbors. Clearing the upload queue did not fix that delay. In the eight-guest test it saved 71 ms on P95 remote input, but the worse player spent 54 ms longer in hitches on average. These runs include random losses. Changing the number of packets changes which turns the losses hit.

Startup can also change the result. In an extra four-guest test at 192 kbit/s with 150 ms RTT to the first two players, 25 ms between them and seed 23, a second burst of losses during startup triggered backup copies on all four server connections. Copies were still running when the direct link failed. The server dropped 69 packets during recovery. The three runs with seeds 7, 19 and 83 had zero recovery drops.

### When two connections fail together

In a four-guest game, interrupt the first pair for four seconds. Three turns later interrupt the second pair too. When the second pair asks for help, the host may lack input from the first pair. It can supply only part of the current turn. Even if that lets the requester advance once, the following turn can still be missing.

An affected guest used to wait one second before asking again. The host includes its own individual input in a partial reply. A guest already had that input before asking for help, so a repeat for the exact requested turn lets it retry once after the normal repair delay. At 70 ms RTT this takes at least 150 ms. A guest still waiting for its first reply keeps the normal timeout. No new packet type is needed.

In two console runs of `--case two-outages` on macOS, with seeds 7 and 23, the longest gap across the four players and the dedicated host fell from 1000–1028 to 281–282 ms. Adding seeds 19 and 83 and repeating all four with SDL key presses gave 275–284 ms across all eight updated matches. In the windowed matches the longest pause in movement was 258–263 ms. 512 of 512 key presses produced a measured walking start.

Two shorter pauses can still be noticeable. In the console runs at seeds 7 and 23 the largest total time lost to hitches per machine fell from 1.26–1.28 seconds to 0.54–0.56 seconds. A separate trial with RTTs of 120 and 230 ms to the server for guests 1 and 4 had a 712 ms gap. The time before asking for help still depended on the slowest connection.

### Timing the request for help on the missing connection

A high ping to the host can coexist with a fast link between players. When the client already has the host's input, it can use the missing player's round trip to decide how long to allow for a repair. Give the direct connection about two round trips, up to the existing delay based on smoothed transit time. The delay still stays between 150 ms and one second. A peer with no measurement uses the original estimate. This only changes requests during a stall.

Run `python3 -B tests/network/suite.py --case unequal-outage`. The two players whose link breaks have 25 ms RTT to one another and 210 and 180 ms to the server. Two more guests each have 70 ms RTT. With 180 warmup steps and 720 measured steps, seeds 7, 19, 23 and 83, the longest gaps on the five machines went from 654–702 to 401–428 ms. The maximum gap and the largest total time lost to hitches, averaged over matches, were 682 → 412 ms and 803 → 496 ms respectively. With SDL input the updated matches had 395–419 ms maximum gaps in movement, and 489 of 512 presses showed a walking start. All 1,040 measured commands executed on each machine. The movement check excluded 17 presses because the character was already moving, four because another key arrived first and two because the first visible motion was in the opposite direction.

In a separate recording at seed 23, a 691 ms gap included one 28 ms step, about 450 ms before asking for help and 213 ms before continuing. The latest link sample to the missing player was 26 ms. The same test with the change took 408 ms, with 170 ms before the request and 210 ms after it. Use [the recording tool](#reading-a-recording) to see these requests during play.

These additional tests used `--timing-log` and the same four seeds. Each value is the average of the worst player's result in milliseconds. Input measures P95 to local or remote execution. The rows marked mixed use the pings and loss rates in [the group replay test](#when-other-players-also-ask-for-help). Upload limits are 512 kbit/s with eight guests, 256 with five and 192 with four. The two-guest test used unlimited uploads. For that row set the RTT and jitter in ms on Host–Client, Host–Client2 and Client–Client2 to 70 ±7, 210 ±20 and 50 ±6 respectively. For the four-guest upload test use 150 ±15 on each server link to the affected pair and 25 ±3 between them. The jitter applies in each direction.

| Connections | Longest step | Extra time in hitches | P95 local input | P95 remote input |
| --- | ---: | ---: | ---: | ---: |
| 8 guests, 210 and 180 ms to the host, 25 ms between players | 723 → 415 | 821 → 526 | 266 → 282 | 284 → 278 |
| 8 guests, mixed delays and loss | 710 → 465 | 1114 → 832 | 281 → 297 | 335 → 345 |
| 5 guests, mixed delays and loss | 708 → 475 | 1034 → 842 | 294 → 295 | 325 → 311 |
| 4 guests, 150 ms to the host, 25 ms between players | 563 → 371 | 617 → 426 | 226 → 211 | 237 → 237 |
| 2 guests, 70 and 210 ms to the host, 50 ms between players | 412 → 416 | 475 → 473 | 269 → 256 | 212 → 217 |

The longest pause fell in all 16 group comparisons. During help the players can still pause again when the host runs out of their inputs. P95 local input rose by 16 ms in both eight-guest setups. In the mixed case at seed 19, startup losses had already triggered copies on every server connection. When everyone requested help the host dropped 117 packets from its upload queue. None of the other 39 matches had server queue drops during recovery. In the two-guest setup an uneven path can leave one of the players at the 150 ms minimum already. The new wait made little difference there.

### Supplying the host during a long round trip

While waiting for a replay, a guest can stop sending its next turns. Other players use up the last few inputs, then have to wait for a packet to travel from the host to the guest and back again. Even a player whose connection still works can see a second pause.

When the host RTT exceeds three simulation steps (two for a [pair on measured UDP](#supplying-the-host-with-just-two-guests)), the guest can send one additional turn per check until the first reply arrives. The game uses the shorter of one measured host round trip and twice the current one-way estimate, with a 5 ms dispatch margin. Players [already using a shorter direct route](#keeping-the-relay-supplied-during-an-interruption) keep their existing limit. When a reply confirms the longer route, the game keeps enough time for turns already on the way, up to twice the previous transit estimate. If the measured trip is shorter, it takes precedence. If a direct input arrives first, the extra turns drain while new inputs return to the ordinary schedule. The destinations and order of each player's controls stay the same.

These tests compare the previous [request timing](#timing-the-request-for-help-on-the-missing-connection) alone with the same build plus this change. They used Track with `--profile peer-outage --timing-log --frames 720 --warmup 180` and seeds 7, 19, 23 and 83. Use the same unequal pings and mixed routes as above. For four players with unequal pings, leave upload unlimited. Use the same three routes when the host plays too. For equal 150 or 210 ms links set `--route` on all host links and between the two affected players, with one-way jitter of ±15 or ±21 ms respectively and no added loss. Other links keep the profile defaults. Each entry gives the average of the worst player's result in ms, except the last column which reports the host separately.

| Setup | Extra time in hitches | Longest step | P95 local input | P95 remote input | Host extra time |
| --- | ---: | ---: | ---: | ---: | ---: |
| 8 guests, unequal pings | 526 → 396 | 415 → 415 | 282 → 261 | 278 → 287 | 415 → 294 |
| 8 guests, mixed delays and loss | 832 → 740 | 465 → 432 | 297 → 277 | 345 → 321 | 637 → 589 |
| 5 guests, mixed delays and loss | 842 → 805 | 475 → 490 | 295 → 300 | 311 → 319 | 672 → 650 |
| 4 guests, unequal pings | 491 → 382 | 404 → 407 | 264 → 254 | 275 → 278 | 410 → 297 |
| 4 guests, 150 ms to the server for the affected pair | 426 → 369 | 371 → 370 | 211 → 225 | 237 → 235 | 336 → 286 |
| 4 players including the host, unequal pings | 522 → 389 | 409 → 414 | 264 → 254 | 278 → 267 | 441 → 292 |
| 4 guests, 150 ms to the server for everyone | 545 → 506 | 505 → 524 | 206 → 199 | 254 → 253 | 473 → 436 |
| 2 guests, 150 ms | 571 → 494 | 528 → 519 | 203 → 203 | 205 → 207 | 495 → 411 |
| 2 guests, 210 ms | 864 → 734 | 720 → 692 | 278 → 279 | 276 → 281 | 787 → 626 |

Total extra time for the worst player fell in 33 of 36 pairs. When the direct link fails, the first pause still includes a round trip to the host. Sending earlier can increase the delay before an input takes effect. Averaged across pairs, P95 input delay went from 256 to 250 ms locally and from 273 to 272 ms for the last other player to execute the input. Individual matches moved in both directions.

For the 28 group pairs, we also checked the players outside the broken link at frames 185–275. We took the highest value per metric among these players for each match. Their longest gap fell from 361 to 185 ms on average, while their count of gaps over 100 ms rose from 1.21 to 1.93. Their total time lost to hitches in this interval fell from 421 to 286 ms. None of the updated hosts dropped packets from their upload queue during recovery. A constrained upload can still overflow at startup.

### Supplying the host with just two guests

For two players on a separate server with measured UDP connections, the threshold is two steps. At 70 ms RTT, the usual two turns cover 56 ms. The next turn can already be on its way when the reply arrives. In a separate trial, applying this rule to groups split a roughly 260 ms wait for the other players into adjacent waits of about 180 and 80 ms. We used the nine four-guest seeds with no upload limit from the [group tests](#checking-recovery-across-group-sizes). P95 remote input rose from 106 to 117 ms on average. Groups retain the three-step threshold.

Use `--server --scenario track --profile peer-outage --sweep-keys --timing-log --frames 720 --warmup 180` and seeds 7, 19 and 23 with build `1cc5a69a` and the change to the threshold. For 60 or 80 ms RTT, set `--route` on all three links with ±6 or ±8 ms jitter each way and no added loss. The unequal links use 80 and 40 ms to Host in guest order with ±8 and ±4 ms jitter, and 25 ms between guests with ±3 ms jitter. Where shown, add `--uplink KBPS 100` and [startup loss](#when-startup-losses-also-affect-the-next-turns). Take the higher result of the two players per metric in each match, then average the three runs. All times are in ms. Server results are separate.

| Links and upload | Extra time in hitches | Longest step | P95 key to draw | P95 key to walk | P95 remote input | Server extra time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 70 ms | 263 → 250 | 283 → 273 | 124 → 119 | 147 → 139 | 119 → 115 | 229 → 193 |
| 70 ms, 96 kbit/s | 357 → 352 | 339 → 345 | 170 → 179 | 194 → 206 | 172 → 175 | 273 → 300 |
| 70 ms, 128 kbit/s | 299 → 293 | 307 → 314 | 144 → 139 | 174 → 169 | 143 → 139 | 238 → 217 |
| 60 ms | 244 → 236 | 262 → 264 | 109 → 106 | 131 → 135 | 107 → 105 | 209 → 182 |
| 80 ms | 304 → 273 | 303 → 301 | 131 → 140 | 166 → 162 | 129 → 142 | 263 → 225 |
| 80, 40 and 25 ms | 252 → 258 | 280 → 286 | 127 → 129 | 150 → 152 | 109 → 109 | 181 → 192 |
| 70 ms, 96 kbit/s, early loss | 395 → 355 | 349 → 347 | 182 → 177 | 200 → 208 | 185 → 174 | 346 → 313 |
| 70 ms, 96 kbit/s, late loss | 367 → 356 | 329 → 338 | 178 → 172 | 207 → 201 | 177 → 171 | 317 → 301 |

The worst player's total extra time fell in 15 of 24 pairs, averaging 310 → 297 ms. Both builds had a long first pause in all 24 matches. In the next few steps (timeline rows 199–205), at least one player paused again in 13 matches before the change and 5 after. Across the full match the higher player hitch count averaged 2.83 → 2.33. On the non-playing server it went from 2.63 to 2.96. The average longest player step was 306 → 309 ms. P95 key to first pixel averaged 171 ms on both builds with all 1,536 walking starts measured in each. At 96 kbit/s without startup loss this response was 12 ms slower on average.

### Checking recovery across group sizes

Run the same current benchmark with each pair of archived launchers. These comparisons use a separate server, Track, `--profile peer-outage --warmup 180 --frames 720` and a four-second interruption between the first two guests. For each match, take the highest value per metric among the players, then average the results. Times are in ms. The last column measures the server separately. Recovery drops count packets discarded by all upload queues from the interruption until shutdown.

For the first comparison, use builds `44eeae78` and `3bacf501` with seeds 11, 29, 53, 71, 97, 113, 193, 227 and 283. This checks the combined changes since the [earlier group comparison](#when-other-players-also-ask-for-help). Every link starts at 70 ms RTT with ±7 ms jitter each way. Where shown, set `--uplink KBPS 100` on all machines.

| Guests and kbit/s | Recovery drops | Extra time in hitches | Longest step | P95 local input | P95 remote input | Server extra time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 guests, unlimited | — | 264 → 270 | 276 → 276 | 107 → 98 | 112 → 106 | 229 → 228 |
| 6 guests, 384 | 6.9 → 0 | 384 → 269 | 320 → 284 | 121 → 120 | 154 → 138 | 325 → 220 |
| 8 guests, 512 | 48.8 → 0 | 574 → 285 | 345 → 285 | 127 → 121 | 144 → 141 | 523 → 239 |

All 18 pairs with a limit had less extra time in hitches on the updated build. Four guests without a limit saw 6 ms more on average. The median change was +4 ms. Most matches on both builds had a second short pause about three steps after losing contact. At seed 71, two pauses of 50 and 43 ms appeared in the updated run after the initial gap. The host can receive a request for help before it has the next turns from that guest.

For the second comparison, use builds `37837e4b` and `3bacf501` with `--sweep-keys --timing-log` and seeds 37 and 67. The changes include [request timing](#timing-the-request-for-help-on-the-missing-connection), [sending turns during the wait](#supplying-the-host-during-a-long-round-trip) and [startup loss handling](#when-startup-losses-also-affect-the-next-turns). Use the same routes as the long round trip tests above. The nearby players have 25 ±3 ms RTT to one another and 150 ±15 ms to the server, with 192 kbit/s uploads. Only the first two players have those special routes.

| Setup | Extra time in hitches | Longest step | P95 key to draw | P95 key to walk | P95 remote input | Server extra time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 guests, unequal pings | 813 → 400 | 707 → 416 | 291 → 281 | 281 → 292 | 310 → 304 | 702 → 284 |
| 8 guests, mixed delays and loss | 923 → 595 | 681 → 474 | 319 → 302 | 312 → 271 | 323 → 307 | 850 → 418 |
| 5 guests, mixed delays and loss | 937 → 722 | 707 → 484 | 331 → 299 | 314 → 280 | 333 → 324 | 834 → 518 |
| 4 guests, nearby players and distant server | 626 → 379 | 567 → 361 | 246 → 239 | 265 → 266 | 252 → 262 | 525 → 304 |
| 4 guests, 150 ms to the server for everyone | 572 → 513 | 523 → 518 | 224 → 232 | 263 → 263 | 272 → 273 | 476 → 452 |
| 2 guests, 150 ms | 576 → 511 | 532 → 519 | 218 → 225 | 251 → 248 | 218 → 224 | 491 → 426 |
| 2 guests, 210 ms | 823 → 681 | 719 → 709 | 296 → 281 | 295 → 291 | 294 → 281 | 751 → 567 |

The worst player's extra time in hitches fell in all 14 pairs, averaging 753 → 543 ms. P95 key to first draw improved in seven and rose in seven. Walking times include only starts from rest that moved before the next key. The benchmark matched 2,023 of 2,112 presses before the changes and 2,019 afterwards. With two guests at 210 ms it matched 102 of 128 and 100 of 128 respectively. Those percentiles omit many presses.

### Connecting guests with different pings

The first guest can try to connect while the second is still joining. If that handshake fails, the second guest can call back before the next cleanup pass. The lookup used to find the failed attempt and reject the new connection. Failed UDP handshakes now release the address immediately. A fresh attempt still goes through the normal acceptance checks. TCP, connections with packets to recover and the retry schedule are unchanged.

```sh
python3 -B tests/network/netbench.py --scenario track --server --link 70 0 0 \
  --route Host Client2 260 0 0 --route Client Client2 25 0 0 \
  --seed 23 --frames 200 --warmup 60 --out /tmp/lc-join
```

In `Client.log`, look for `client Client2 connected` over UDP before the first simulation step. The first attempt can fail when the guests overlap. The exact timing depends on process startup. A connection established during the final few turns can pass the usual check for direct controls. To catch the initial delay, run `python3 -B tests/network/suite.py --case server-join`. It measures 200 steps after a 10-step warmup with a 220 ms P95 queued input limit or 235 ms to the first draw with `--sweep-keys`.

For six runs per build, we supplied the standalone server with `--host-launcher` and varied the RTTs. We tested 70/260/25, 70/300/25, 100/285/35, 70/230/25, 110/300/50 and 55/310/25 ms (server to each guest, then guest to guest). Four of the six earlier runs needed 5.74–5.86 seconds from the first direct attempt until a guest sent the first positive reply. All six updated runs sent that reply in under 410 ms and connected before play.

For each of the 200-step runs, we took the higher P95 across the two players for each metric. Average P95 time from queuing a command to executing it fell from 258.1 to 170.1 ms locally and from 200.0 to 167.5 ms on the other client. Players had no hitches in either build. A permanently blocked path still requires forwarding.

The `server-join` check caught the problem in separate headless and windowed runs. P95 queued input was 310 ms before and 170 ms after in the headless check. P95 key to first draw was 303 ms before and 193 ms after in the windowed check. With eight guests and 70 ms RTT on every link, all 36 connections were up before play in both builds. Login overlapped on 18 links in the updated run, requiring 108 handshake packets versus 72. Both runs had 59 ms P95 queued input.

### Recovering a direct route in group games

The Track test blocked direct client connections for 25 seconds on the 70 ms RTT profile, with seed 23, 60 warmup frames and 1,800 measured steps. The old three-player build continued to forward through the host for the rest of the run. The updated clients resumed direct traffic in both directions. The table compares the slowest client's P95 key-to-first-draw time during the first 300 and last 500 measured steps. The host already had direct connections.

| Players | First direct control on each pair | Early P95 | Late P95 | Hitches across all players |
| --- | --- | ---: | ---: | ---: |
| 3 | 26.1 s | 141.8 ms | 85.5 ms | 1 |
| 4 | 25.1–25.2 s | 141.4 ms | 85.9 ms | 0 |

The three-player host had one 46.5 ms step when a client reduced its lead from three frames to two. Removing a whole frame from the send queue can briefly stretch the gap between controls. If this happens often on changing routes, test spreading the adjustment over several steps.

### Forwarding on lossy links

A four-player host can send three controls per step to one guest, over 100 small datagrams per second. Limiting protection to 40 packets per second left most of these exposed. Even a healthy receiver could also go a full second between acknowledgments, exceeding the sender's safety limit of 64 outstanding fragments. When duplicates arrive, the receiver now acknowledges progress after 24 new fragments and at least 200 ms. The sender charges copies by size, including headers.

These are paired Track runs with host forwarding, 2% independent loss, 70 ms RTT, 60 warmup frames and 720 measured steps. The earlier build already had adaptive timing and the original backup policy. Each column gives the worst player. The change costs bandwidth on affected links. In the four-player run at rate 1 with seed 23 the relay counted 16,005 datagrams before and 20,648 after, with 334 and 419 kB of UDP payload respectively, including setup.

| Players | Rate | Seed | Hitches before | After | P99 gap before (ms) | After (ms) | P95 queued input before (ms) | After (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3 | 1 | 23 | 15 | 3 | 82.01 | 35.59 | 202.16 | 120.80 |
| 4 | 1 | 23 | 48 | 9 | 107.83 | 56.28 | 219.68 | 172.19 |
| 4 | 1 | 19 | 34 | 5 | 110.39 | 37.96 | 226.49 | 140.77 |
| 4 | 2 | 23 | 16 | 8 | 82.10 | 45.50 | 221.59 | 186.70 |

These runs measure busy forwarding links. Direct links carry fewer messages and can still lose the first packet before protection starts. In one four-player direct comparison with seed 23, the worst player had 10 hitches before and 14 after. When packet counts change, even the same seed drops different controls. Repeat across seeds and check the number of unprotected losses.

### Smaller controls for group forwarding

The host already chooses each destination separately. A control contains its sender and turn, so the host can send it directly to each selected guest. Previously it wrapped the control in another packet with the entire recipient list when there were at least three recipients. Sending to one or two recipients already used the plain control. This change uses the same packet types and leaves other messages alone.

On Track with `--via-host --server --profile wan --frames 530 --warmup 60 --seed 23`, four guests with `--sweep-keys` reduced server upload from 778 to 725 kB. Eight headless guests reduced it from 3,190 to 2,809 kB. The relay counted IPv6 and UDP headers, startup and shutdown. None of those four games had a hitch.

These are headless `--profile control-loss` runs with the same scenario and frame counts. Values are means across seeds 7, 19, 23 and 83 of the worst playing machine in each run. Upload includes the whole host process. The limited case uses `--uplink 560 100`.

| Players and host | Upload (kB) | Hitches | Extra time in hitches (ms) | P95 queued input (ms) |
| --- | ---: | ---: | ---: | ---: |
| 4 plus server | 1,343 → 1,282 | 21 → 18.5 | 857 → 711 | 193 → 180 |
| 4 plus server, limited | 1,367 → 1,283 | 25.25 → 15.75 | 1,356 → 713 | 244 → 212 |
| 8 including host | 3,527 → 3,260 | 45.75 → 45 | 1,745 → 1,779 | 251 → 241 |
| 8 plus server | 4,410 → 4,010 | 41.25 → 39.75 | 1,760 → 1,704 | 243 → 245 |

With four guests and the upload limit, average P95 queue delay fell from 38 to 16 ms. Smaller packets let the byte budget cover more controls. This can increase the datagram count on lossy links. With eight players, the clear gain is bandwidth. The number and duration of pauses varied by run, including three seeds with more pauses on a playing host. A short queue can still fill during startup.

### Protecting both directions after a loss

The first request for a single missing fragment can activate protection in the return direction too. It must survive the 12 ms reorder window, have at most three outstanding incoming fragments and be eligible for a quick retry. Larger gaps, repeated requests and a gap immediately after a fragmented packet cannot activate the reverse path. Both directions use the same local loss history. In a trial with separate eight-second windows, the second wave of uncovered losses raised P95 input delay on several direct connections.

These are paired `--profile control-loss --scenario track --warmup 60 --frames 720` runs. The earlier build includes the byte budget and earlier acknowledgments. Each pair dropped the same number of original controls. All backups and repair requests could pass. The table shows the highest hitch count on any process and the worst P95 time from queuing to execution on a playing client. Traffic includes startup and shutdown.

| Route | Seed | Dropped | Hitches before → after | P95 input before → after (ms) | Datagrams before → after |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2 players, playing host | 23 | 28 | 3 → 1 | 86.25 → 58.99 | 3,446 → 3,589 |
| 2 guests, direct | 23 | 96 | 8 → 4 | 88.62 → 88.08 | 10,185 → 10,742 |
| 2 guests, direct | 19 | 90 | 9 → 3 | 95.23 → 58.20 | 10,192 → 10,695 |
| 2 guests, forwarded | 23 | 91 | 7 → 0 | 152.27 → 114.05 | 10,197 → 10,618 |
| 2 guests, forwarded | 19 | 85 | 5 → 3 | 122.48 → 114.61 | 10,279 → 10,493 |
| 4 players, direct | 23 | 193 | 14 → 5 | 113.85 → 104.66 | 20,696 → 21,337 |
| 4 players, forwarded | 23 | 201 | 10 → 2 | 179.70 → 118.23 | 20,186 → 20,864 |

This trades extra traffic for fewer stalls. If the loss is entirely one-way, copies in the healthy direction can be unnecessary. The same size, rate and outstanding-data limits apply. Use the ordinary `loss` profile as a separate test of lost backups, acknowledgments and repairs.

### Recovering UDP while TCP stays connected

The TCP fallback test uncovered two additional cases. Simultaneous TCP connections could fill both the message and data slots. Checking the protocols allows a missing UDP connection to be tried. Also, a failed UDP handshake could leave its address marked as closed for several seconds, long enough to reject the other peer's next retry. The cleanup pass now removes failed UDP handshakes, and [new attempts can use those addresses even sooner](#connecting-guests-with-different-pings). Established connections retain the packet log recovery period.

On loopback, with UDP blocked for 25 seconds, the first two-player UDP control arrived at 25.67 seconds after the fix, down from 41.58 seconds on the same seed. Both runs had zero hitches. In a separate four-player test all six pairs resumed UDP within 26.02 seconds of each pair's first attempt. No player waited for a control in the 2,000 measured steps. Three processes had one 48–51 ms gap on the same frame while their controls were already available.

An additional stress test used `--profile wan --tcp-fallback 25 --scenario track --sweep-keys --frames 1800 --warmup 60 --seed 23`. This introduces a sudden jump from local TCP to 70 ms RTT on UDP. When a measured path changes to one without a ping, the scheduler now holds its lead, suspends late sampling and allows one extra step after the first miss. The first ping on the new path updates the estimate immediately, with a two-step cap on increases. In this run the two players went from two and three hitches to one each. The largest gap fell from 59.1 to 43.7 ms. Two repeats with an eight-second block and different seeds also had at most one hitch per player.

The first control on a new path can still arrive late. With four players, paths can change several seconds apart and one player had three 43–47 ms gaps. If this happens frequently in real matches, measure the auto-accepted UDP handshake round trip and test using it to estimate transit before the first control goes out. Exclude handshakes that wait for a login decision or a retransmission.

### Losing the direct route during play

Start a normal direct match and interrupt only the link between the first two guests. Both can still reach the host. This differs from `--via-host`, which blocks the direct connection from the start.

```sh
python3 -B tests/network/netbench.py --server --scenario track --profile peer-outage \
  --seed 23 --frames 530 --warmup 60 --max-gap-ms 750
```

The relay waits for fresh direct controls in both directions and then drops all UDP between those guests for four seconds. It requires fresh controls in both directions again after the interruption. Replayed packets alone cannot pass that check. Try `--players 4` with or without `--server` to include unaffected guests. The maximum gap budget matters because a single freeze may barely affect P99.

The two guests still send direct traffic during the outage. After waiting at least 150 ms for a direct peer, a guest with both its own input and the host's asks the host for the missing turn. Slow routes allow about two round trips for normal repair, up to one second. This uses the existing replay request. [GameNetworkingSockets](https://github.com/ValveSoftware/GameNetworkingSockets/blob/master/src/steamnetworkingsockets/clientlib/steamnetworkingsockets_p2p.cpp#L1036-L1084) also checks connectivity when selecting routes. Here only the affected guest needs an extra copy.

The host can send complete controls to that guest for 2.5 seconds when it already has the requested turn. This also lets other players continue. A guest that still lacks the direct input for the current tick and six ticks earlier can renew after 1.5 seconds. Both routes use the same tick numbers and the simulation executes each turn once. The normal connection timeout and reconnection logic continue in parallel.

These are the longest steps across all processes in the Track test above. The two guests lost their direct connection for four seconds in every match.

| Setup | Previous behavior | Temporary replay via host |
| --- | ---: | ---: |
| Two guests, standalone server | 4,144 ms | 273 ms |
| Four players including the host | 4,520 ms | 278 ms |
| Four guests, standalone server | 4,572 ms | 353 ms |

The server also ran with four guests and just the link between the first two interrupted. The other guests kept receiving about 36 controls per second each. Helping a guest costs a second stream of controls until the route recovers and the replay expires. Host congestion or loss of the host connection can still stall the match.

In a separate windowed comparison with SDL input, the two-client server case went from a 4,429 ms maximum gap to 282 ms. The slower player saw 69 draws with movement per second instead of 55. P95 key to first draw rose from 95 to 123 ms while input took a longer route for part of the match. The earlier game stopped for four seconds, so its input percentile mostly measures play outside the outage. Total traffic across all three processes rose from 5,173 to 5,963 datagrams, including startup and recovery.

The four-player windowed run had four hitches instead of two. Across 530 steps the worst total time beyond the usual 28 ms in those hitches fell from 4,197 to 268 ms. Check both the number and length of pauses when changing recovery.

In a longer local test, the two guests on a standalone server lost both directions of their direct link for 38 seconds. The longest step took 277 ms and the match stayed synchronized. A 16-second one-way interruption gave a 276 ms maximum. At 190 ms RTT with a 12-second interruption, that rose to 656 ms.

### Controlling traffic when a route comes back

The host can run out of upload capacity when sending extra controls. The guests can also overwhelm their own queues as the link recovers. With many controls missing, each incoming packet could prompt another request for ten more. During one 128 kbit/s test a guest tried to send 714 kbit/s over a 100 ms interval.

Following the [UDP guidance on burst mitigation](https://www.rfc-editor.org/rfc/rfc8085.html#section-3.1.6), the receiver now spaces out requests for a backlog. More than 20 unicast fragments behind, it asks for up to five at once. After a full batch it allows 60 ms before requesting more. Retries for the oldest missing packet still take priority. A large batch or a gap just after a fragmented transfer can indicate a full queue. Neither starts a stream of optional copies. The sender still responds to every valid repair request.

These are individual Track runs with a separate server, a four-second interruption, 720 measured steps, 60 warmup steps, seed 23 and 100 ms upload queues. Both versions use temporary replay. The first column counts all players, excluding the server. Drops count packets rejected by all upload queues, including startup. The other columns give the worst process in milliseconds.

| Players | Upload per machine | Queue drops before → after | Longest step | Extra time in hitches | P95 queued input |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 96 kbit/s | 765 → 3 | 567 → 330 | 3,581 → 442 | 477 → 168 |
| 2 | 128 kbit/s | 472 → 0 | 316 → 322 | 800 → 392 | 223 → 115 |
| 4 | 192 kbit/s | 551 → 11 | 447 → 401 | 2,167 → 456 | 350 → 138 |
| 4 | 256 kbit/s | 329 → 10 | 381 → 300 | 637 → 326 | 141 → 114 |

All remaining queue drops occurred in warmup. With no temporary replay the 96 kbit/s test had three hitches and a 4,346 ms maximum. With replay and pacing there were eight hitches but the longest was 330 ms. Spreading out repairs can keep the host involved longer even on a fast connection. With no upload limit, requests for old packets continued for about two seconds after connectivity returned.

```sh
python3 -B tests/network/netbench.py --server --scenario track --profile peer-outage \
  --uplink 128 100 --frames 720 --warmup 60 --seed 23
```

### Avoiding a flood of copies during startup

A fragmented packet can fill an upload queue. The rest of the same burst can include controls and a ping. One guest asked for a fragment, the next control and a ping together. Even when the first two packets were excluded from loss detection, the ping could still start eight seconds of copies. A later request for just the ping had the same effect. The sender now remembers loss of the first packet after the transfer or a request for multiple packets in that burst. In either case it suppresses extra copies across at least the first three packet numbers after the transfer, even on a retry. Each requested repair still goes out. An isolated loss of the second or third packet can still start protection. A trial that ignored all three delayed protection and raised P99 step time from 40 to 75 ms in a four-player loss test.

In a targeted test the relay discarded the next three original unicast datagrams after the first 512-byte control fragment from the server to each of the first two guests. Both builds used paced repair and adjusted input timing on host takeover. These single runs used Track, seed 19, 530 measured steps and 60 warmup steps. Each sender had its own 100 ms upload queue. Queue drops exclude the additional injected losses.

| Guests | Upload | Later direct outage | Queue drops before → after | Worst hitch count | Worst P95 queued input |
| ---: | ---: | --- | ---: | ---: | ---: |
| 2 | 64 kbit/s | None | 462 → 8 | 40 → 0 | 486 → 88 ms |
| 2 | 96 kbit/s | 4 seconds | 427 → 2 | 33 → 6 | 529 → 153 ms |
| 4 | 192 kbit/s | 4 seconds | 12 → 15 | 1 → 2 | 120 → 142 ms |

Neither four-guest run started a stream of backups. The longest step varied from 402 to 67 ms. In the second, the host was already helping both affected guests during startup, so the first missing inputs reached them sooner. In a separate trial that help expired as the direct link failed. A guest had to ask for it again. See [remaining hitches](#remaining-hitches-and-possible-follow-up-work).

For comparison, eight more runs used the usual `--profile peer-outage` without forcing the startup loss. At seeds 7, 19, 23 and 83 with the same sample and queues, two guests at 96 kbit/s saw 4–7 hitches and four guests at 192 kbit/s saw 2–3. All upload drops happened in warmup. The relay still dropped traffic between the two guests during the outage.

### When startup losses also affect the next turns

In a five-guest game at 256 kbit/s the host dropped 29 packets from its queue while helping two guests reconnect. The trouble had started before that outage. Its first fragmented control filled the queue, then a later control went missing behind the repairs. In the first five seconds alone the host sent 763 repeat controls with no previous request for that packet number. Eight guests at 512 kbit/s had a similar episode with 117 queue drops after the outage began.

When a request names several packets including the first one after a fragmented message, the sender now treats the next ten packet numbers starting with that one as part of the same burst. This matches the maximum batch of repairs. It still sends every requested repair. These losses alone cannot start a stream of optional copies. An isolated loss of the first packet still covers three numbers. A new loss beyond the protected burst starts copies as usual.

We reproduced the pattern with an instrumented relay before adding it to the benchmark. On each host-to-guest link, let N be the first sequence number after the first fragmented control. The relay dropped original packets only, leaving retries alone.

* A (`--startup-loss early`) dropped N−1, N, N+3 and N+4.
* B (`--startup-loss late`) dropped N−1, N, N+5, N+6 and N+8, including packets that can carry the next ping.

Each row compares a pair of Track runs with a standalone server, seed 23, 720 measured steps and 180 warmup steps. Use `--uplink KBPS 100` on all senders and `--profile peer-outage` except for rows with no recovery count, which use `--profile wan`. The distant pair has 150 ±15 ms RTT to the host and 25 ±3 ms to each other. The mixed row uses [the group replay settings](#when-other-players-also-ask-for-help). The unequal row has 145 ±15 and 105 ±13 ms to the host. Jitter applies in each direction.

The original relay injected losses after calculating jitter. The benchmark now drops the same target numbers before sampling jitter, so the exact delays can differ at the same seed.

Copies count repeat host controls in the first five seconds from the start of the fragmented control, excluding any packet number the guest had already requested. Drops count upload queue losses on all senders, excluding additional drops by the relay. Recovery starts at the direct outage and includes all queues through shutdown. The final three columns use the worst player in ms.

| Pattern | Guests and kbit/s | Copies | Drops | Drops from recovery | Extra time in hitches | P95 local input | P95 remote input |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 4, distant pair at 192 | 648 → 0 | 190 → 11 | 179 → 0 | 1081 → 405 | 366 → 226 | 440 → 244 |
| A | 2 at 96 | 340 → 0 | 198 → 3 | 195 → 0 | 2213 → 371 | 419 → 141 | 545 → 145 |
| A | 2, distant at 96 | 334 → 0 | 236 → 4 | 233 → 1 | 3195 → 413 | 560 → 253 | 592 → 251 |
| A | 4 at 192 | 668 → 0 | 74 → 12 | 62 → 0 | 528 → 303 | 248 → 141 | 248 → 171 |
| A | 8 at 512 | 1477 → 0 | 116 → 78 | 47 → 0 | 525 → 281 | 196 → 113 | 310 → 153 |
| A | 2 at 64 | 165 → 0 | 24 → 4 | — | 0 → 22 | 114 → 86 | 122 → 111 |
| A | 4 at 192 | 668 → 0 | 11 → 11 | — | 0 → 0 | 87 → 85 | 94 → 94 |
| A | 2, unequal at 128 | 338 → 0 | 0 → 0 | — | 0 → 0 | 86 → 85 | 93 → 109 |
| B | 5, mixed at 256 | 764 → 82 | 72 → 19 | 46 → 0 | 769 → 864 | 398 → 281 | 411 → 320 |
| B | 4, distant pair at 192 | 617 → 0 | 49 → 17 | 38 → 0 | 758 → 338 | 294 → 201 | 301 → 238 |
| B | 2 at 96 | 318 → 0 | 203 → 3 | 200 → 0 | 1990 → 342 | 323 → 162 | 449 → 168 |
| B | 2, distant at 96 | 338 → 0 | 148 → 3 | 145 → 0 | 1763 → 484 | 439 → 242 | 610 → 250 |
| B | 8 at 512 | 1507 → 0 | 58 → 60 | 0 → 0 | 342 → 248 | 122 → 113 | 163 → 137 |
| B | 2 at 64 | 113 → 0 | 284 → 4 | — | 1878 → 0 | 468 → 112 | 455 → 119 |
| B | 4 at 192 | 638 → 0 | 11 → 11 | — | 0 → 0 | 86 → 86 | 90 → 99 |

The new `startup-upload` suite case paired a console run and a windowed run for each build and seed (7, 19, 23 and 83). Recovery drops across all three queues fell from 97–231 per match to 0. The mean extra time in hitches on the worse player fell from 1911 to 392 ms. The longest pause remained (391 → 342 ms averaged over matches, taking the worst of all three processes). For the four windowed pairs, P95 key to first draw averaged 461 → 179 ms over all measured keys. Counting just walking starts, P95 time to the first pixel of a walk averaged 427 → 209 ms.

Fewer copies help when the queue is full. A separate loss during those ten numbers can also miss protection. In the five-guest pair, the worst player spent 95 ms more in hitches despite lower input delays, and the 64 kbit/s test in A gained one hitch costing 22 ms. The mixed test includes random loss as well as forced losses. Run several seeds when comparing builds.

For another check on the five-guest result, use builds `49d7d025` and `3bacf501`, `--startup-loss late`, the same mixed routes and seeds 7, 19, 23, 37 and 83. These are averages with the [same counting rules](#checking-recovery-across-group-sizes).

| Guests and kbit/s | Recovery drops | Extra time in hitches | Longest step | P95 local input | P95 remote input | Server extra time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 guests at 256 | 8.6 → 0 | 774 → 697 | 491 → 450 | 333 → 280 | 374 → 299 | 573 → 579 |
| 8 guests at 512 | 0 → 0 | 666 → 664 | 418 → 450 | 296 → 296 | 326 → 311 | 570 → 535 |

The five-guest tests had lower P95 local input times in all five pairs. Three pairs had more extra time in hitches. For eight guests, the total changed little and the longest step increased by 32 ms on average. Neither eight-guest build dropped anything from the queue during recovery. In the first five seconds, host copies without a prior request fell from 1,413 to 150 on average. The new rule reduces traffic even when the queue has room. It can leave the next loss without a backup.

Even without forced losses, the timing of the first transfer can affect the outcome on a tight upload. With `--profile control-loss`, a separate server, two guests and `--uplink 64 100`, results varied widely. Across seeds 7, 19 and 23 the worst player's average extra time was 2.67 → 2.75 seconds. At seeds 7 and 19 neither build received a request that could have changed the new decision. At seed 23 the total fell from 2.51 to 1.66 seconds. With sustained loss the upload can still fill again.

### When extra copies fill the upload queue

A lost packet can start a series of optional backups. If the upload was already full, that traffic can cause more loss, more repairs and longer pauses. [RFC 8085 §3.3](https://www.rfc-editor.org/rfc/rfc8085.html#section-3.3) describes the general problem with extra traffic after loss. This guard limits optional copies per peer. It cannot reserve bandwidth for the game or control other applications.

The sender watches for two requests for the same packet after sending a backup. A quick request can overtake a successful copy. A very late one can come from an old backlog. Only a second request 190–1,000 ms after a copy counts, once per packet. If that happens to two packets 40–4,000 ms apart, the sender cancels pending backups and lets the queue drain for 500 ms. It then skips half of the eligible packets, rotating which positions it skips in a group. Further episodes leave a quarter protected and eventually stop backups. After 30 seconds without a cut the normal policy applies. The original packets and requested repairs go out as usual.

The test deliberately leaves very little upload bandwidth per machine. It uses `--scenario track --profile control-loss --warmup 60 --frames 720` and 100 ms queues. Results are means across seeds 19, 23 and 83. For each match, drops are summed across upload queues and timing takes the worst process in each column. The server has no local input.

| Players | Upload per machine | Queue drops | Hitches | Extra time in hitches (ms) | P95 queued input (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2 including host | 32 kbit/s | 639 → 55 | 50.3 → 22.3 | 7,991 → 2,170 | 886 → 303 |
| 2 plus server | 64 kbit/s | 1,839 → 210 | 83.3 → 36 | 10,787 → 2,776 | 988 → 392 |
| 4 including host | 96 kbit/s | 2,690 → 360 | 95.3 → 52 | 8,786 → 3,890 | 731 → 445 |
| 4 including host, forwarded | 256 kbit/s | 1,622 → 87 | 68.3 → 37.3 | 5,880 → 1,861 | 486 → 278 |
| 2 plus server, forwarded | 128 kbit/s | 577 → 56 | 48.3 → 25 | 3,885 → 1,489 | 439 → 328 |
| 4 including host | 120 kbit/s | 119 → 125 | 26 → 27 | 1,831 → 1,725 | 298 → 251 |

The guard helps most with sustained overload. Near the limit the result was mixed. At 120 kbit/s the four-player run had one more hitch on average, with lower input delay and slightly less total time in hitches. On a slow or bursty route, losing both copies several times can look like congestion even if the upload is clear. While protection is reduced, further losses can need another round trip.

```sh
python3 -B tests/network/netbench.py --scenario track --profile control-loss --server \
  --warmup 60 --frames 720 --seed 23 --uplink 64 100
```

A separate check dropped just one small control per guest one second after the first server control, using the WAN profile, Track, seed 23, 60 warmup and 530 measured steps. At 64 kbit/s with two guests, the worst process went from 45 hitches to 3. At 1,320 kbit/s with eight guests and forwarding it went from 47 to 36. If even a few copies overload the server, try rate 2. A possible follow-up is to reduce the byte budget along with the number of eligible packets on very busy links.

### Adjusting the input lead when the host takes over

The first request for help now tells the sender to remeasure the route. Previously a guest could keep the 43 ms estimate from its direct connection even when the path through the host took 85 ms. Several later controls would arrive late, then the scheduler could overcorrect and queue six steps of input. The first sample on the replacement route now sets the estimate, with the same two-step limit on increases as a switch from TCP to UDP. Renewals keep the existing history.

These are averages of the worst result per match in `--profile peer-outage`, Track, 530 measured steps and 60 warmup steps. Both builds already had temporary replay and paced recovery. Each match interrupted the direct link once for four seconds. The usual 70 ms RTT and 7 ms jitter applied to each link.

| Setup | Runs per build | Hitches before → after | P99 gap (ms) | Extra time in hitches (ms) | P95 input (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Two guests, standalone | 5 | 4.4 → 2 | 37.2 → 31.7 | 314 → 267 | 131 → 113 |
| Two guests, standalone, windowed | 3 | 4 → 2 | 35.6 → 31.4 | 305 → 270 | 128 → 132 |
| Four players including host | 4 | 4.25 → 2 | 39.5 → 31.6 | 300 → 269 | 114 → 113 |
| Four guests, standalone | 2 | 3 → 1.5 | 35.2 → 32.2 | 283 → 258 | 114 → 113 |

Use seeds 7, 13, 19, 23 and 83 for two guests, 19, 23 and 83 for the windowed run, 7, 19, 23 and 83 for four players, and 19 and 23 for four guests. The windowed run used `--sweep-keys` and measures to the first completed draw. The other rows measure from queuing to execution. The initial pause for two guests was still around 275 ms. The change mainly removes smaller pauses that followed it. Taking the longer route into account immediately can also make a few controls wait longer in the queue.

### Returning to direct controls

The direct connection can take a few seconds to deliver everything queued during a failure. The first ping replies can reflect that backlog even when fresh inputs are already reaching the game on time. In ten Track runs the first two seconds back on the direct connection included one-way estimates of 1,090–1,807 ms on 70 ms RTT links.

The game now tracks the last step that actually needed the host's help. After 150 ms without another replay it discounts unusually slow replies while meeting deadlines. For the next few seconds it smooths fresh estimates over 250 ms. After at least half a second of headroom it can release the last extra step when it has a third of a step to spare. Late inputs still count against this decision. Normal timing rules resume 3.5 seconds after the last replay.

Players using the host can also fall a step behind everyone else. Immediately shortening their input queues can make an unaffected player wait for them. On macOS and Linux, a wakeup for a late input restarts the simulation timer from that instant. At rate 1 the recovering clients can bring the next update forward by 1 ms when all controls are at least a step early. This is limited to the first 900 ms after assistance and leaves simulation time unchanged. The periodic Windows timer keeps its existing schedule.

These are averages from Track with `--profile peer-outage --frames 640 --warmup 60`. Both versions have temporary host replay and paced repairs. The first two rows use seeds 7, 19, 23 and 83. The last uses 7 and 23. Recovery starts at the last assisted step on either interrupted guest. Time to normal counts steps until both guests held a two-step lead or less for at least 18 steps, converted at 28 ms per step. Input averages cover commands on those guests in the first 180 steps of recovery.

| Match | Time to normal before → after | Mean input delay | What was timed |
| --- | ---: | ---: | --- |
| Two guests on a standalone server | 7.32 → 1.62 s | 103 → 76 ms | SDL event to first draw, `--sweep-keys` |
| Four players including the host | 6.85 → 1.23 s | 93 → 64 ms | Queue to execution |
| Four guests on a standalone server | 7.39 → 1.37 s | 93 → 64 ms | Queue to execution |

All ten updated matches had hitches on the initial failure but none after assistance ended. With the quicker estimator alone, the four-player tests still saw a short pause after the handover. These results apply to the tested links. If a route remains slow or erratic the lead can stay higher. In eleven more tests with different routes, upload limits or control rates, two still had short pauses on the way back. One rate 2 host had a 49 ms step and one of four guests at 192 kbit/s had a 46 ms step.

### Measuring the route in use

When a direct connection stalls just after sending a ping, the reply can be among the first packets repaired. Its round trip includes the whole outage. While a player still relies on replay for that particular peer, the estimate now uses the host route for that input. Other direct peers still count. As soon as the peer supplies the control directly, its ping counts again.

To isolate the timing, a local relay experiment started the four-second interruption just after the first guest ping following the usual fault trigger. In eleven matches per build, the peak estimate during assistance averaged 2,077 → 98 ms. The two windowed runs with a standalone server and 70 ms RTT used seeds 19 and 23. In the first 180 steps after assistance, average P95 key to first draw fell from 125 to 110 ms. The same seeds with four players including the host averaged 126 → 98 ms from queue to execution. In three tests at 96 or 192 kbit/s the average P95 queue to execution fell from 174 to 138 ms.

These are targeted tests. Across 21 ordinary `peer-outage` matches per build, average input delay during assistance barely changed. On an unusual route with 50 ms RTT to the host but 165 ms between guests, switching back to the slower direct connection still caused a 45 ms step.

### Leaving a match

A guest sends a final message on its ordered connection and closes UDP. When both packets left less than a millisecond apart, one short interruption could lose them together. The server would wait for its 30-second ping timeout, even if the guest had closed TCP cleanly. The departing guest now notifies both connections before closing either, allowing 32 ms between the message and the UDP close. This adds no packets. A host removing a player never sleeps for this.

These are three-player Track games with 70 ms RTT, seed 23 and one guest leaving at step 170. The relay blocked that guest's traffic to the host for 15 ms starting at the first UDP goodbye. The table shows the largest gap on any remaining process. The surviving players stayed synchronized after the departure.

| Route | Before | After |
| --- | ---: | ---: |
| Standalone server, direct links | 30,155 ms | 167 ms |
| Standalone server, UDP plus a local TCP connection | 30,575 ms | 142 ms |
| Standalone server, forwarding | 30,605 ms | 112 ms |
| Playing host, direct links | 30,463 ms | 140 ms |

With no outage, the standalone direct runs took 140 and 112 ms. The host still has to synchronize player removal. A crashed process or an interruption that loses both notices can still produce a long pause. Cutting the general timeout would also remove players during temporary outages.

To reproduce the exit at step 170, use the following command and repeat with `--via-host`.

```sh
python3 -B tests/network/netbench.py --scenario track --profile leave --server \
  --players 3 --frames 78 --warmup 60 --seed 23
```

The last guest leaves 32 steps after the measured window, allowing pending inputs to execute. The HTML report and `departure_gap_ms` in the summary show the longest step during this extra period. The driver fails on a gap over one second or if the remaining peers cannot complete another 60 synchronized steps with scripted input. Keep the ordinary step budgets for play before the departure.

The host can run up to 16 steps longer than the last remaining guest, allowing for the maximum 15 steps of queued controls. Otherwise the host can quit while a guest still needs a repair to finish the test. This applies to regular runs too. These steps do not enter the timing sample. Total traffic counters include shutdown and can differ slightly from older tests that allowed only eight steps.

To test a missing input separately from the goodbye, use two guests on a server or at least three players including the host.

```sh
python3 -B tests/network/netbench.py --scenario track --profile leave-input --server \
  --frames 120 --warmup 60 --seed 23
```

The last guest can reach the host. On the link from that guest to Client, the relay drops the last input the departing guest executes and every copy of it. It reads the tick from the packet because direct connections can start at different times. Both the targeted loss and continued play must be observed. Use `--rate 2` when testing a build that defaults to sending every other frame.

The target tick is `(warmup + frames + 32 - 1) // rate`. With one step of lead, a departing client can still be waiting for late key presses when it quits. In a 720-step test after 60 warmup steps at rate 1, the last packet on the wire was for tick 811. The earlier test aimed at tick 812 and missed the fault entirely. Repeat older tests with the same driver before comparing them if the target has changed.

If a direct input is missing when the host sets the stop tick, the affected guest now asks the host for the missing controls immediately. The host can also drain buffered controls between that announcement and the command that actually removes the player. A guest short of the removal tick asks again if necessary. Otherwise it could wait for an input from the departed player before executing the command to remove them. In one four-player run the host and a guest were still exchanging pings after 85 seconds without advancing.

The table gives the longest step among the remaining processes in the original `leave-input` test with the loss at tick 212. The regular sample had no hitches in any of these runs.

| Players and host | Previous recovery | Request at synchronization |
| --- | ---: | ---: |
| Two guests, standalone server | 2,128 ms | 224 ms |
| Four players including the host | 2,185 ms | 253 ms |
| Four guests, standalone server | 2,187 ms | 261 ms |

The same fix in isolation gave 197, 253 and 253 ms in a second set of runs. A separate timing test shortened the return path just before departure so the host could buffer more inputs. The host announced tick 212 and scheduled removal at 213. The guest requested tick 212 after receiving the removal command and continued after a 209 ms gap. The previous build sent no request in this situation.

This uses the existing recovery message and can replay several controls. It relies on the host having the missing input. The guest still executes the same controls in the same order.

## Where the stalls came from

* The old host estimate included a zero-time route to itself. For two players with 70 ms RTT this budgeted about 17.5 ms for a 35 ms journey. Averaging over 150 samples from zero also delayed adaptation after joining.
* A ready control could set a flag while the Unix main loop was blocked in `poll`. Missing a deadline by a few milliseconds could cost an entire frame. The main thread now arms a wakeup for the specific missing tick under the control lock. Completion posts a main-thread event and checks that the same tick is still blocked. SDL input arriving during the wait is collected before the next update.
* [The input scheduler](../../src/C4ControlTiming.h) considers the slowest active direct peer, the full host round trip for a central client and a conservative estimate for forwarding. A first measured ping primes the estimate. Variation in control readiness and repeated misses can increase the lead. A stable lower delay allows the lead to shrink, with faster recovery from large overshoots. Racing to catch up with an intentional buffer would undo its benefit.
* [Late input polling](https://www.libretro.com/index.php/category/automatic-frame-delay/) can make better use of time before a deadline. Here the deadline is the send time of a future network control. After half a second of stable play, the two-player scheduler reserves the transit estimate, 1.5 times the observed variation in packet spacing and 5 ms for scheduling. With at least 4 ms left it can hold the last empty packet for up to half a step. The current simulation step must already be ready. Only player controls can use this window. A batch that also contains synchronized game events stays queued in its original order. The window closes for dialogs, late controls, a change in input lead or a local overrun beyond the scheduling allowance.
* The reliable UDP stream delivers packets in sequence. A lost file-status reply can therefore delay movement. Polling for all file statuses now runs on demand for downloads or a visible progress display. Status changes and new connections still trigger updates.
* A client can reach another player through the host or use TCP when direct UDP is unavailable. The engine used to stop trying a direct address after the initial attempts. A path that opened later could go unused for the rest of the game. With a working fallback, the client now keeps trying its known UDP addresses, backing off to one attempt per peer every 48 seconds. The existing connection remains usable throughout.
* A newer cumulative acknowledgment can overtake an older request for the same fragment. The sender now ignores already acknowledged requests. For an outstanding gap the receiver allows 12 ms for reordering and requests any missing fragments. It retries a single small gap once after 32 ms in case the request itself was lost. Further retries start at 120 ms and back off to the one-second heartbeat. If unacknowledged traffic goes quiet for 90 ms the sender announces its sequence number once. This can reveal a lost final packet even when there is no later data.
* [Backup copies](../../src/C4DatagramTiming.h) start after a retransmission request. They reuse the original sequence number after 10 ms. The receiver's existing deduplication keeps each command single. Protection lasts eight seconds after an isolated incident. Further incidents during protection or within eight seconds of expiry extend it to 60 seconds. It covers payloads up to 128 bytes, with a sustained budget of 7,560 bytes per second per peer including IPv6, UDP and fragment headers. This allows 40 full-size copies per second or more smaller controls. Up to 75 ms of credit can accumulate and at most six copies can be queued. Protection stops above 64 outstanding fragments. A first loss or a longer outage can still stall lockstep.
* [Motion smoothing](../../src/C4Presentation.h) uses the last completed movement and camera adjustment. It draws halfway between known positions on the simulation tick, then the current position half a step later. It rounds to whole pixels and skips large jumps above 12 pixels per axis, parallax layers, contained objects and static backgrounds. It never advances game logic or predicts actions. The cost is up to half a step of visual delay for interpolated motion. The extra draw yields to simulation and network events, skips late deadlines and backs off on repeated slow draws. Menus, fast-forward, single-player and replay retain normal pacing.

## Remaining hitches and possible follow-up work

The current stopping point favors responsive controls on typical connections. An occasional late tick alone is a poor reason to add another 28 ms to every input. Revisit these cases if they occur frequently during actual play.

| What the player sees | How to check it | Possible next step |
| --- | --- | --- |
| An isolated pause after a clean period or when both copies are lost | Run `--profile loss --scenario track --frames 2000 --seed 19` and repeat with seed 83. Inspect the longest gap, control readiness and requested fragments. | If losses cluster, experiment with spacing backup copies using measured jitter. Compare packet counts and P95 input delay as well as hitch count. Longer bursts can take both copies regardless of spacing. |
| One long pause when a repair request also gets lost | Run `--profile recovery`. It drops a host control and the first request to resend it. | If the short retry is insufficient, measure time to repair per route and try an RTT-based retry deadline with a cap. Avoid multiplying requests during a sustained outage. |
| Several losses during the same repair | One four-player loss run had a 521 ms pause when a packet, two requests and a repair were lost. Inspect repeats and requests on that link. | If this recurs, compare one extra early retry for a single small gap against congestion and packet counts before changing the backoff. |
| A few uneven steps after a sudden route change | Run `--profile step --frames 900` and look for the input lead to rise and fall again. | Compare a short rolling percentile of late arrivals with the current jitter estimate. Include the delay after recovery in the comparison. |
| A second pause when a direct route fails just as temporary help expires | Check whether the host was already sending full controls shortly before the outage. In one four-guest run another stall used up the time left to renew after only three missing direct inputs. | Try a shorter history of missed direct inputs near expiry. Check extra traffic under jitter before shortening the usual six-step check. |
| Draw gaps while controls were ready early | Compare `--scenario track --sweep-keys` with and without `--no-smoothing`. Inspect work time, presentation intervals and the motion plot. | Profile rendering and display synchronization on the affected hardware. The benchmark cannot measure physical display timing. |
| A distant player sees steady motion but still feels input lag | Run `--profile distant --scenario track --sweep-keys`. Compare key-to-execution delay with key-to-draw delay. | Prototype visual prediction for unobstructed local walking only. Cancel on contacts, digging, attachments or script-driven motion. Measure correction distances and verify state with prediction enabled on only one peer before expanding its scope. |

Full rollback would first need an inexpensive snapshot that restores terrain, objects, scripts and randomness, followed by deterministic replay without duplicate sound, UI or network effects. Prove that replay fits inside one step on a busy map before considering it for online play.

## Reproduce a network game locally

These commands use the macOS workspace's `./build.sh` and `./run.sh` launchers, the installed Lava Caves scenario and Python 3.9 or newer. From the repository root, run the fast tests and a two-player game.

```sh
./build.sh
python3 -B -m unittest discover -s tests/network
c++ -std=c++20 -Wall -Wextra -Werror -Isrc tests/network/test_timing.cpp -o /tmp/lc-test-timing
/tmp/lc-test-timing
python3 -B tests/network/netbench.py --profile wan --frames 600 --warmup 60 \
  --max-p99-ms 36 --max-input-ms 65
```

After the first build, you can also run the C++ and Python tests with CTest. They work without a display or network access. The Python tests are registered when Python 3.9 or later is available.

```sh
cmake -S . -B mac-local/build/engine -DUSE_TESTS=ON
./build.sh
ctest --test-dir mac-local/build/engine --output-on-failure
```

Each process gets a temporary player, configuration, log, extraction directory, network workspace and loopback UDP address. The lobby is local. The driver disables discovery, public registration, UPnP and the puncher. `LC_NET_TEST` enables the fixed scenario seed, scripted inputs, loopback bindings, trace and automatic shutdown only in those processes.

The default launcher is `./run.sh`. The two macOS shell scripts are local to this workspace. On another installation, build the engine with the repository's [build instructions](../../README.md) and prepare the game data. Pass `--launcher /path/to/launcher` to either test driver. This can be the game executable in a prepared game directory or a script that starts the game there and forwards all arguments. The driver starts it in the launcher's own directory.

This follows the approach of [Unreal's network emulation](https://dev.epicgames.com/documentation/en-us/unreal-engine/using-network-emulation-in-unreal-engine) and the [GameNetworkingSockets simulation options](https://github.com/ValveSoftware/GameNetworkingSockets/blob/master/include/steam/steamnetworkingtypes.h). Real engine processes run locally with packet impairment between them. The relay needs permission to bind IPv6 loopback sockets. No system-wide network settings are changed.

Every run prints a new temporary directory. To retain a named result, pass `--out` with a **new** directory. Logs can contain local paths and game identifiers. Keep them out of source control.

### Run a regression suite

Run the first command for a quick check without windows. To measure responsiveness, use the other two commands before and after a change with a rebuild in between. They need a working display. Leave the machine idle during measurement.

```sh
python3 -B tests/network/suite.py
python3 -B tests/network/suite.py --sweep-keys --out /tmp/lc-before
python3 -B tests/network/suite.py --sweep-keys --before /tmp/lc-before --out /tmp/lc-after
```

By default the [suite](suite.py) runs eight Track games sequentially. Four use two players with 50 ms RTT, 70 ms RTT, higher jitter and 2% loss. Two more add a non-playing server, with direct player traffic or forwarding. The group cases cover direct three-player connections and a four-player game forwarded through the host. Each case measures 530 steps after 60 warmup steps. Use the same `--seed` (default 23) and key mode for comparisons.

The console and top-level `summary.json` show the worst peer for each metric. Start with a failing case's `report.html` or open `comparison/report.html` inside the case to align the two runs by game frame. Each case has an input latency budget. The P99 step budget is 38 ms with at most two hitches per peer, or 45 ms and ten hitches under loss. Even a single gap over 200 ms fails a run, with a higher limit of 500 ms in the loss case. The windowed suite also requires at least 55 draws with movement per second on every playing machine. The command exits unsuccessfully if any case fails, even when it still produced a report. A comparison is for inspection and does not change the budgets.

Use `--case` to rerun a single failure or to check a particular setup. You can compare against any earlier suite containing the selected cases. Repeating a case name runs it once. The optional [server-join test](#connecting-guests-with-different-pings) checks the first seconds of play with unequal pings to the server. The [distant-server test](#when-the-players-are-closer-to-each-other-than-to-the-server) checks local and remote input after the players have settled on a shorter direct route.

```sh
python3 -B tests/network/suite.py --case server --case server-relay --sweep-keys
python3 -B tests/network/suite.py --case server-outage --case group-outage \
  --case server-exit --case group-exit
```

The second command runs four optional recovery tests. The two outages interrupt an established guest link for four seconds with a separate server or four players including the host. Allow up to 750 ms for the longest gap, 50 ms at P99 and eight hitches per peer. The exits lose a final input between two guests or the first goodbye from one of three guests. The suite reports the longest step during departure separately and fails above one second.

Use `python3 -B tests/network/suite.py --case two-outages` to break two separate connections. Guests 1 and 2 lose contact at tick 196 (control 197 in the report). Guests 3 and 4 lose contact three turns later. Each break lasts four seconds. The host can still talk to all four. The test checks both pairs before and after each break, and applies the same 750 ms gap limit on all five processes.

The optional [unequal-outage test](#timing-the-request-for-help-on-the-missing-connection) uses four guests and a separate host. It checks that losing a short connection between two players costs at most 550 ms per step, even with 210 ms RTT to the host.

Run `python3 -B tests/network/suite.py --case server-upload --case group-upload` to repeat the link interruption with limited upload capacity. Both use a separate host. The suite limits each sender to 128 kbit/s with two guests or 512 kbit/s with four guests and allows 100 ms of queuing. In addition to the pacing checks it requires zero upload drops. Traffic lost on the deliberately broken link is expected.

The optional [distant-upload case](#replaying-completed-turns-without-sending-future-controls-twice) combines the faster player route with the upload limit. Run `python3 -B tests/network/suite.py --case distant-upload`. After 180 warmup steps it checks 720 steps with a four-second interruption. The two guests have 25 ms RTT to one another and 150 ms RTT to their server. The 128 kbit/s queue must absorb both requests for help without dropping any packets.

Use `python3 -B tests/network/suite.py --case eight-upload` to test eight guests on a separate server with 512 kbit/s uploads. The initial transfers can exceed this budget. The [group recovery test](#when-other-players-also-ask-for-help) requires no queue drops on any of the nine machines from the start of the outage through shutdown. Add `--sweep-keys` for eight windows with SDL input.

Run `python3 -B tests/network/suite.py --case startup-upload` to lose the last fragment of a large control and several later packets on each host link. Two guests each have 96 kbit/s of upload, as does their server. After 180 warmup steps, the test interrupts the direct connection between the players for four seconds. The recovery budget allows 5 queue drops per machine from that interruption onward. A startup loss alone can keep optional copies active long enough to compete with the server's replies.

The limits on total drops cover startup as well as play. In a windowed four-guest test at 448 kbit/s the initial server burst filled 99 ms of the 100 ms queue. At 512 kbit/s there is more room for normal startup traffic. These settings still caught unpaced recovery in the earlier build, with 551 queue drops on two guests and 104 on four, summed across all machines in one run each.

### Run two clients and a separate server

```sh
python3 -B tests/network/netbench.py --server --scenario track --profile wan \
  --sweep-keys --frames 530 --warmup 60 --seed 23
python3 -B tests/network/netbench.py --server --via-host --scenario track --profile wan \
  --sweep-keys --frames 530 --warmup 60 --seed 23
```

`--players` counts actual players, defaulting to two. With `--server` the driver adds one headless process without a player file. The report calls it Host. It must stay synchronized and meet simulation budgets, and it must never queue a local player's input. Only the playing clients have input and drawing budgets. The relay checks all three links in the first example. In the second it blocks the link between the two players. The simulation mode stays decentralized in both examples. To test central control instead, add `--mode 1`.

For a larger group, use `--scenario track --players 8 --server`. This starts eight guests plus a headless server. A direct run must exchange controls over all 36 connections. With `--via-host` the eight connections to the host carry all traffic. Start headless to avoid competing for the GPU. Track has four starting positions, so players five through eight share starting locations with the first four. Other scenarios can have lower player limits.

On macOS, two 530-step headless Track runs at 70 ms RTT and ±7 ms jitter with eight guests and a standalone server had zero hitches on all playing guests in both topologies. The server had one 44 ms gap in the forwarded run. With `--profile control-loss` the worst hitch count including the server was 12 direct and 49 forwarded. These are individual runs with seed 23 and 60 warmup steps. A server forwarding many streams on a lossy link is an important separate test.

Use `--host-launcher /path/to/other/run.sh` to change only the server build. The host and clients need compatible versions and test hooks. The host supplies the control rate. Specify `--rate 2` to check a host that still batches two simulation steps per control.

The default server is a desktop build running with `/console`. To test the standalone server, build a second copy with `-DUSE_CONSOLE=ON` and pass its launcher with `--host-launcher`. On macOS, launch it from the directory containing `System.c4g` and the other game data. The driver keeps the server's command input open for the duration of the match, including when it has no terminal.

The regression suite also accepts `--host-launcher`. It applies the override only to the non-playing hosts in the two server cases. All playing hosts and clients use the regular launcher.

```sh
python3 -B tests/network/suite.py --sweep-keys --launcher ./run.sh \
  --host-launcher /path/to/standalone/run.sh
```

### Select a network profile

| Profile | Simulated conditions |
| --- | --- |
| `lan` | No added delay |
| `wan` | 35 ± 7 ms each way, about 70 ms RTT |
| `asymmetric` | 60 ± 5 ms outbound from the host, 10 ± 5 ms back |
| `jitter` | 48 ± 20 ms each way |
| `distant` | 95 ± 18 ms each way |
| `loss` | WAN with 2% independent datagram loss |
| `control-loss` | WAN with a 2% chance of dropping the first transmission of each recognized control, independently in each direction |
| `reorder` | WAN with independent delivery order |
| `recovery` | Drop one host control and its first repair request |
| `leave` | Block the last guest's outgoing UDP to the host for 15 ms at departure and check that play resumes |
| `leave-input` | Drop one departing guest's input to another guest while the host receives it. Requires direct decentralized play |
| `peer-outage` | Drop all direct UDP between the first two guests for four seconds during play. Requires two guests and decentralized controls |
| `two-outages` | Interrupt guests 1–2 and 3–4 three turns apart. Requires four directly connected guests |
| `stale` | Drop one host control and delay its first repair request until a later acknowledgment overtakes it |
| `burst` | Block traffic from the host to the first guest for 6 ms every 32 host controls. Use `--burst-ms MS` to change the duration. |
| `step` | Switch from WAN to distant for 100 controls, then back |
| `mixed` | One remote player on WAN, everyone else on LAN |

Delays are uniform within the indicated range. The relay preserves packet order per direction except in `reorder` and for the delayed request in `stale`. The seed fixes the random choices per link. OS scheduling, message order, loading time and timer coalescing can still change individual samples.

The `recovery`, `stale`, `burst` and `step` tests affect the host and first guest. They count the host's own turns or complete central controls, excluding forwarded player packets. The first fault targets the first turn covering a frame at least 16 steps after warmup. The summary's `fault_control` counts from one. With 60 warmup frames and rate 1, control 77 corresponds to tick 76. The guest interruption and departure tests have separate triggers described above.

To see whether backup copies survive a longer interruption, use `--burst-ms` in place of `--profile burst`. It selects the same test and sets the duration of each interruption. The reverse route stays open. Repeat with 6, 12, 16 and 29 ms and compare hitch counts, total extra time, input delay and packet counts. Each before and after pair must use the same duration.

```sh
python3 -B tests/network/netbench.py --server --scenario track --burst-ms 16 \
  --warmup 60 --frames 720 --seed 23 --out /tmp/clonk-burst-16
```

Repeat earlier forwarded runs of these four profiles before comparing results. A forwarding host can send multiple players' packets each turn. Counting them toward the trigger moved a test loss to tick 37 with two guests and tick 25 with four players including the host. Both fell in warmup. The comparison tool checks `host_fault_clock` to catch this mismatch.

Use `control-loss` to compare recovery policies. The relay counts original control packets in each direction on each link. This includes the small guest forwarding requests and, for earlier builds, the server's broadcast envelope around a control. With the same seed it drops the same control numbers even when one build sends more acknowledgments or extra copies. The numbers refer to transmission order. A forwarding host can send several players' controls in one step and the order can change. Background traffic, backups and repairs all get through unless an upload limit drops them. Also test `loss`, where any datagram can disappear.

Use `--players 4 --server --via-host` to exercise [forwarding to multiple guests](../../src/C4Network2IO.cpp). It requires five processes. The `packet_types` counts in `summary.json` include the guest requests (`0x4`), server broadcasts (`0x5`) and ordinary controls (`0x40`). The server now sends the inner control directly to each selected connection even with three or more recipients. Other messages can still use the broadcast envelope.

For a custom connection, use `--link RTT_MS JITTER_MS LOSS_PCT` in place of a preset. The relay halves the round trip, varies each direction independently by up to the jitter value and drops packets at the requested percentage. A jitter value larger than half the round trip would give negative delays. This example reproduces the 50 ms row of the two-player table with 19–31 ms each way and no loss.

```sh
python3 -B tests/network/netbench.py --link 50 6 0 --scenario track --sweep-keys \
  --seed 23 --frames 530 --warmup 60 --max-p99-ms 36 --max-input-draw-ms 82
```

### Testing different speeds on each connection

Real matches can have a fast route to the server and a slow link between players. Use `--route FROM TO RTT_MS JITTER_MS LOSS_PCT` to replace the base conditions in both directions for one pair. Repeat it for more pairs. Peer names follow the logs, starting with `Host`, `Client`, `Client2`. Other connections keep the base settings. Scheduled events such as `peer-outage` still occur.

```sh
python3 -B tests/network/netbench.py --server --scenario track --sweep-keys \
  --link 25 3 0 --route Host Client2 150 15 0 --route Client Client2 135 12 0 \
  --frames 1050 --warmup 60 --seed 23
```

In this example the first player is near the server. The second player has 150 ms RTT to the server and 135 ms to the first player. Both key latency and pauses can differ by player. Check the individual reports or inspect the `peers` and `route_links` fields in `summary.json`. A blocked link carries no gameplay traffic until it reopens.

These are single windowed runs with a standalone server, two guests and the sample above. The two numbers in each result are P95 milliseconds from key to first draw for each guest, in order. All four runs had zero hitches. The forwarded tests used `--via-host`, which blocks the direct connection in the relay.

| RTT to server | RTT between guests | Direct | Forwarded |
| --- | --- | --- | --- |
| 25 and 150 ms | 135 ms | 116 and 129 | 79 and 214 |
| 25 and 25 ms | 180 ms | 142 and 145 | 72 and 70 |

Use `--link 25 3 0 --route Client Client2 180 15 0` for the second row. The [Steam Datagram Relay documentation](https://partner.steamgames.com/doc/features/multiplayer/steamdatagramrelay) also describes how a relay can beat a direct route. A useful comparison needs the actual paths and separate latency results for each player. A fast connection to the server on just one side can be misleading.

### Other useful runs

```sh
python3 -B tests/network/netbench.py --profile jitter --rate 2 --seed 19
python3 -B tests/network/netbench.py --profile mixed --players 3
python3 -B tests/network/netbench.py --profile wan --players 3 --via-host
python3 -B tests/network/netbench.py --profile wan --players 3 --direct-after 25 \
  --scenario track --sweep-keys --frames 1800
python3 -B tests/network/netbench.py --profile lan --tcp-fallback 25 \
  --scenario track --frames 1800
python3 -B tests/network/netbench.py --profile wan --players 4 --mode 1
python3 -B tests/network/netbench.py --profile wan --players 4 --scenario track --frames 2000
python3 -B tests/network/netbench.py --profile asymmetric
python3 -B tests/network/netbench.py --profile reorder
python3 -B tests/network/netbench.py --profile recovery --max-gap-ms 320
python3 -B tests/network/netbench.py --profile loss --frames 1200
python3 -B tests/network/netbench.py --profile step --frames 900
python3 -B tests/network/netbench.py --profile wan --keyboard --no-smoothing
python3 -B tests/network/netbench.py --profile wan --keyboard --smooth-host
python3 -B tests/network/netbench.py --profile wan --scenario track --sweep-keys --frames 750 \
  --min-motion-fps 55
python3 -B tests/network/netbench.py --profile wan --keyboard --min-present-fps 55 \
  --max-p99-present-ms 30 --max-input-draw-ms 90
```

Use `--mode 0` for decentralized, `--mode 1` for central and `--mode 2` for experimental asynchronous controls. `--via-host` blocks direct client-to-client traffic. A relative `--scenario` is resolved in the game data directory. Choose a scenario that can start the requested number of players automatically. Use enough frames for the fault to occur, particularly at higher control rates.

In decentralized games the relay checks that at least one control passes in each direction on every expected direct link. For `--via-host` these are the links between each client and the host. A handshake or a dropped control does not count. This catches a silent switch to host forwarding during a direct group test.

With at least two guests, `--direct-after 25` blocks each client pair's direct path for 25 seconds from its first attempt. The game can keep using the host. The test requires direct control packets in both directions after each path reopens. Look at `routes` in the summary for the blocked count and elapsed time to the first direct control (`first_direct_s`). Allow enough time for a connection attempt after the block.

By default the driver disables TCP and rejects any control received over TCP. `--tcp-fallback 25` enables loopback TCP and blocks **all** UDP paths, including those to the host, for 25 seconds from their first attempts. Each peer must receive TCP controls during the sample (`tcp_controls`), and each pair must subsequently send controls over UDP in both directions. The configured delay, jitter and loss only apply to UDP. Use this test to check connectivity and synchronization during handover. The direct loopback TCP path has no simulated WAN delay and cannot establish a performance advantage for either transport.

The default Lava Caves scenario includes hazards and can eliminate players. For longer tests, `--scenario track` copies [a controlled scenario](Track.c4s/) into the host's test directory. It uses the installed object definitions, flat ground and 80 objects moving continuously above the players. The clients receive it over the test connection. Set `--keyboard` to see the motion in each game window. The scenario and movement sequence are fixed. `--seed` changes the network impairment.

### Test a busy upload

Use `--uplink KBPS QUEUE_MS` with a preset or custom link. Add `--max-queue-drops N` to fail a run if any sender drops more than N packets in its queue, including warmup. Start with the WAN profile, repeat with `control-loss` and compare against a run with more capacity. With two guests on a separate server the following command forces the server to forward controls over a shared 128 kbit/s upload.

```sh
python3 -B tests/network/netbench.py --server --via-host --uplink 128 100 \
  --scenario track --profile control-loss --seed 23 --frames 530 --warmup 60
```

Each process gets one outgoing queue shared by all its UDP connections. It starts at the sender's first control, after the initial lobby transfers. Each datagram takes time to transmit at the configured rate, including 48 bytes for IPv6 and UDP headers. A packet that would wait longer than the queue limit is dropped. A packet lost later on the network still consumed that capacity. This follows the [rate and packet overhead model in netem](https://man7.org/linux/man-pages/man8/tc-netem.8.html) and the [UDP guidance on aggregate traffic](https://www.rfc-editor.org/rfc/rfc8085.html#section-3.1).

Inspect the upload table in `report.html` or the per-sender `uploads` in `summary.json`. Wait time excludes the current packet's own transmission time. Queue drops are included in the overall drop count. This approximates a busy connection with fixed available capacity. It does not model Wi-Fi contention, changing cross traffic, link-layer retries or TCP bandwidth.

A large match can fill the queue at startup, before any direct connection fails. Use `--max-recovery-drops 0` with either `--profile peer-outage` or `--profile two-outages` and `--uplink` to check the queue from the first interrupted control through shutdown. The same cutoff applies to every sender. `recovery_drops` in the summary and **Drops since outage** in the HTML report leave the initial burst out. `--max-queue-drops` still limits the whole run. Both limits count only drops in the simulated upload queue. The intentional loss beyond the sender is separate.

For custom runs use `--startup-loss early` or `--startup-loss late`. Each host connection has its own sequence numbers. Let N be the first number after its first fragmented control. Both patterns lose N−1 and N. The early pattern also loses N+3 and N+4. The late pattern loses N+5, N+6 and N+8. Each deliberate loss applies once. Repairs still face the configured upload limit and normal link conditions. The test fails if the relay does not observe all target numbers. An upload queue can already have discarded a target packet, so avoid adding queue drops and pattern sizes together.

```sh
python3 -B tests/network/netbench.py --server --scenario track --profile peer-outage \
  --startup-loss late --uplink 96 100 --warmup 180 --frames 720 --seed 23
```

### Compare changes

Save two runs to different directories. This example compares control rates with the same build. To compare builds, use identical arguments and rebuild between runs. The comparison reads the saved logs, checks synchronization again, and overlays the per-player traces at matching frame numbers. It rejects different scenarios, player counts, network conditions, seeds or sample windows. A rate or smoothing difference is shown in the report.

```sh
python3 -B tests/network/netbench.py --profile wan --rate 2 --out /tmp/lc-before
python3 -B tests/network/netbench.py --profile wan --rate 1 --out /tmp/lc-after
python3 -B tests/network/compare.py /tmp/lc-before /tmp/lc-after
```

For code changes, first run CTest or both fast suites. Follow with WAN, jitter and LAN runs. Check `reorder`, `recovery` and `stale` after transport changes. Use `--keyboard --smooth-host` after rendering changes to verify that peers with different drawing settings stay synchronized. Use another seed and a longer run for random loss. Do not compare tests that lost a player, even if the remaining game looks smooth.

### Compare repeated games

Use several seeds and alternate which build goes first. Keep both runs of each pair on the same seed. This example compares two control rates using the current executable in console mode for the non-playing host.

```sh
runs=$(mktemp -d)
for run in 7-2 7-1 19-1 19-2 83-2 83-1
do
  python3 -B tests/network/netbench.py --server --scenario track --profile wan \
    --rate "${run#*-}" --seed "${run%-*}" --frames 530 --warmup 60 \
    --out "$runs/$run" || break
done
python3 -B tests/network/compare.py "$runs/7-2" "$runs/7-1" \
  --repeat "$runs/19-2" "$runs/19-1" --repeat "$runs/83-2" "$runs/83-1"
```

With `--repeat`, the tool reads each saved `summary.json` and prints the mean across runs. For each timing metric it first takes the worst player in each match. The `server_` rows cover the non-playing host. For example, `input_move_p95_ms` is the mean of the worse player's P95 in each match. Check walking starts against presses for coverage.

**Min** and **Max** show the range of paired changes, after minus before. **Lower** and **Higher** count pairs and omit ties. In the 150 ms server test with a 25 ms player connection, all three matches had faster walking response by 59–64 ms. In all three the host fell farther behind, by 51–57 ms.

The aggregate JSON includes the individual results in command line order. The table skips metrics missing in any run. For a fresh synchronization check and an interactive report of an individual pair, run the same comparison on just that pair without `--repeat`.

### Inspect results

* **report.html** is a standalone interactive timeline. It opens at the longest interval. Move the pointer or use the slider and Next hitch to inspect the same simulation frame on every machine.
* Use **All peers** to pick one machine when several traces overlap. The frame table, plots, Next hitch and both Longest buttons then use only that machine. In a comparison the two builds stay together. The summary still covers the full match. Switching peers keeps the selected frame and zoom.
* For long matches the plots show the minimum and maximum of each group of frames that fits in about one pixel. This keeps individual spikes visible and limits drawing work. Focus the slider and use the arrow keys to inspect adjacent frames at full resolution. The CSV always contains all the samples.
* Use **Longest step** to find the biggest simulation pause or **Longest motion gap** to find the longest pause between draws with movement. The two can differ by a frame or more. **Zoom to 180 steps** expands the region around the current frame. The slider still covers the entire match. Jumping beyond the current region moves all plots together. Select **Show all steps** to restore the full timeline.
* **summary.json** contains peer percentiles, input counts, lead distribution, waits, traffic, drops and retransmissions. The peer field `requested_fragments` sums requests reported by the game's completed statistics intervals, including retries. The relay counts actual drops independently. **timeline.csv** holds per-step samples. **Host.log**, **Client.log** and any additional client logs contain the engine output and raw trace.
* Each step spans two successive advances of the simulation. A hitch is a gap above 1.5 times the configured step, normally 42 ms. For example, a 50 ms interval counts as one hitch. A 28 ms interval with a brief wait still meets the target. Averages alone can conceal a one-second freeze, so inspect the maximum as well as P99.
* `waits` counts steps with at least one blocked attempt to advance. `hitches_with_wait` counts only the hitches that included a wait. The same breakdown appears in `/chart timing`. A wait can account for only a small part of a long gap. Check control readiness, work time and the other peers at that step before changing the network settings.
* `assisted_steps` counts steps that used a host replay while a direct peer's input was missing. At rate 2 only every other step needs controls. The CSV's `assisted` field marks these replays, and the HTML report adds a Host assistance plot when at least one occurred. The count excludes normal forwarding through the host and spare copies arriving after the direct inputs. A comparison shows a dash for older traces without the measurement.
* `hitch_excess_ms` adds up the time beyond one normal step for each hitch. At 28 ms per step, two 50 ms gaps add 44 ms, while one 300 ms gap adds 272 ms. The total helps compare many short pauses to fewer long ones over the same number of steps. A faster step later never cancels a pause.
* `ready_ms` is the signed time when all required controls became available relative to the first attempt at the tick. A negative value means they were early. For a late control, `resume_ms` measures the time until consumption. Large gaps with early controls point to local scheduling or processing. Check `work_ms`, which includes drawing in a graphical run.
* Headless runs measure the time from queuing a player command to its actual execution. `--render` opens game windows. `--keyboard` schedules press and release events for each game's own SDL queue 12 ms after a step begins. `--sweep-keys` varies the requested delay from 1 to 27 ms over 27 inputs at the standard game speed. Both modes time from the actual SDL event, including any subsequent event handling. Hardware input, display scanout and real Internet routing are outside this test.
* `deferred_sends` counts packets left open for newer input and `deferred_inputs` counts how many picked up a player command. The timeline's `sample_ms` shows when the main thread actually sent those packets relative to tick start. OS and drawing delays can push this past the intended deadline. The driver fails if the non-playing server, a group with more than two players, a central or asynchronous game or a higher control rate run uses the two-player input window.
* `input_remote_ms` times each local input until the last **other player** executes it. A non-playing server is excluded. It can be shorter than the local delay when another machine reaches the same simulation frame first. The summary gives `input_remote_p95_ms` by sender. Use `--max-input-remote-ms` to enforce a limit. This comparison relies on the shared monotonic clock of processes on one computer. Logs from separate computers have different clocks.
* `step_lag_ms` compares the time each peer started the next successful step with the earliest start of that same step in the match. The fastest peer scores zero. The **Simulation lag** plot includes a non-playing server and keeps each build on its own time base in a comparison. The summary gives `step_lag_p50_ms`, `step_lag_p95_ms` and `step_lag_max_ms`. Use `--max-step-lag-ms` to cap the largest lag on any peer. A steady delay can coexist with smooth motion and identical game state. This measurement requires a shared clock, just like remote input.
* In windowed runs `input_draw_p95_ms` measures from each local event to the first completed draw after execution. `input_full_draw_p95_ms` waits for a draw without interpolation. An action can be blocked by terrain or game logic, so a completed draw does not guarantee a visible change.
* `input_move_p95_ms` measures [time to the first pixel of a walk](#time-to-the-first-pixel-of-a-walk). It tracks the selected Clonk's drawn world X, including interpolation. The last two draws before the press must show the same object at the same X. It must remain visible and first move in the requested direction before the next key. The CSV and plot put `input_move_ms` at the press. Check `input_moves` against `input_presses` for coverage. A blocked or already moving Clonk can lower the count. Outside Track, other forces can also move the Clonk. `--max-input-move-ms` fails if a playing client has no matches or exceeds the given P95. Older binaries lack the position trace.
* `motion_gap_p99_ms` and `motion_gap_max_ms` track the time between completed draws that moved an object. The CSV's `motion_gap_ms` gives the longest such interval ending at the next draw from this step. In a Track test with a four-second outage, the renderer completed a draw at least every 35 ms but the objects stood still for 4,414 ms. The same test with temporary host replay had a 263 ms maximum motion gap. Use `--max-motion-gap-ms` for continuous motion only. A stationary scene can have long gaps or no measurement. The windowed regression suite uses the same limit for motion gaps as simulation gaps.
* `motion_fps` counts draws per second in which at least one visible object's drawing position changed. `motion_p95_px` is the P95 of the largest change along either axis between consecutive draws. Both measurements use world coordinates after interpolation, excluding camera movement, newly visible objects, static backgrounds, parallax layers and contained objects. These measurements sample the engine's drawing coordinates. For a meaningful `--min-motion-fps` threshold, use a scenario with continuous motion such as Track.
* `motion_jitter_p95_ms` measures the P95 absolute difference between consecutive gaps in visible motion. Alternating 10 and 18 ms gives the same rate as a steady 14 ms, with 8 ms of jitter. The **Motion jitter** plot and the frame inspector show the largest change for each step. Compare similar scenes and check motion FPS and the longest gap too. This measures the game drawing the scene. The display has its own [frame pacing](https://developer.apple.com/videos/play/wwdc2021/10147/). Use `--max-motion-jitter-ms` to set a budget. A stationary scene or fewer than two consecutive gaps gives no measurement. In two Track runs at `d2012bc1` with a standalone server, 70 ms RTT, ±7 ms jitter, SDL keys, 880 measured steps, 120 warmup steps and seed 23, the slower guest's motion rate was 70.9 draws/s direct and 70.3 forwarded. The higher P95 change between consecutive motion gaps reached 9.3 and 10.3 ms respectively. Run `--server --scenario track --profile wan --sweep-keys --frames 880 --warmup 120 --seed 23 --timing-log`, adding `--via-host` for the forwarded run.
* The driver checks every sampled frame for active players, matching control ticks, RNG counts, object counts, aggregate crew position and an ordered checksum of object positions, velocities, actions and energy. It also checks particle counts, terrain movement and spatial index counters. It compares executed command sequences and requires each measured local input to execute once, in order. Even if every peer agrees, an unexpected local player command invalidates the run. Leave keyboard input to the driver. These checks cover selected simulation state. They cannot detect every possible divergence in terrain or script memory.

A failed engine, missing sample, divergence or missed threshold returns a nonzero exit status. Thresholds apply to **each** peer. Use `--max-p99-ms`, `--max-gap-ms`, `--max-hitches` and `--max-input-ms` (P95) for simulation. Set presentation budgets with `--min-present-fps`, `--max-p99-present-ms` and `--max-input-draw-ms` (P95). Compare the same scenario, mode, rate, seed, warmup and frame count, and run comparisons sequentially on a quiet machine. Always check input delay alongside smoothness.

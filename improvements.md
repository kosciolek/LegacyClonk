# Multiplayer improvements

## Two players and a separate server

Update all three binaries. Use decentralized controls and set **Control rate to 1 on the server**. An existing configuration can still specify 2. The server runs the simulation even when it has no player. The players can exchange controls directly over UDP or let the server forward them.

| Route | Hitches before → after | P99 time between steps | P95 key to first draw | P95 key to full draw |
| --- | ---: | ---: | ---: | ---: |
| Direct between players | 184 → 0 | 85.6 → 30.6 ms | 198 → 83 ms | 198 → 98 ms |
| Forwarded by server | 93 → 0 | 141.4 → 30.4 ms | 226 → 125 ms | 226 → 149 ms |

These are individual local tests with three real macOS processes, Track, 70 ms round-trip time per link, ±7 ms jitter each way and no added loss. Each column gives the worse playing client over 530 steps after 60 warmup steps. The original engine used rate 2 and the updated version used rate 1. Keeping rate 2 also eliminated hitches in this test, with P95 first draws of 113 ms direct and 170 ms forwarded.

The table uses the desktop executable in console mode for the server in both builds. A separate check with the updated **standalone server** gave 83 ms direct and 128 ms forwarded, with zero hitches on all three machines. Actual Internet performance varies. These measurements end at the game's drawing code and exclude keyboard hardware and physical display latency.

**A hitch** is a gap longer than 42 ms at the usual 28 ms simulation step. A key can take several steps to appear even when movement is smooth. The first draw can show an intermediate position. The full draw shows the latest simulated position.

## What changed in play

| Improvement | Observed gain | Cost or limitation |
| --- | --- | --- |
| Wake the game when the missing control arrives. Estimate how early to send from current routes, jitter and missed deadlines. | At the old rate, two-player Lava Caves at 70 ms went from 28.0 to 35.7 steps/s and 135 to 0 hitches in 600 steps. | Each extra step of input buffered for a slower route costs 28 ms. A change in latency can still surprise the estimator. |
| Collect input every step by default. | In the same two-player test, P95 time from queuing to execution went from 86 to 58 ms compared with the updated rate 2 run. | More packets. The relay counted 1,616 datagrams at rate 1 versus 909 at rate 2, including startup and shutdown. |
| Let the last empty packet pick up a newer key on stable two-player links. | At 50 ms RTT, P95 key to first draw fell from 87 to 69 ms with a playing host, 86 to 68 ms with a separate host and 115 to 101 ms with forwarding. | Uses up to half a step of spare time. Short waits can increase. Disabled on slow frames, unmeasured paths, other control modes and larger games. |
| Draw a second position between simulation updates when time permits. | In Track, draws with movement rose from 36 to 71 per second. P95 movement between draws fell from 6 to 3 pixels. | Extra GPU work and up to 14 ms until the final position. Slow draws trigger a cooldown. Disable locally with `SmoothNetworkMotion=false` under Graphics. |
| Stop polling for resources that have already finished loading. | Fewer background packets compete with controls on the ordered connection. At rate 2 the combined changes reduced clean WAN traffic from 1,265 to 909 packets. | Progress queries still trigger discovery. Downloads still use bandwidth. The traffic result includes other changes. |
| Allow reordering, ignore stale resend requests and retry a missing control sooner. | With a dropped control and dropped repair request, shortening the first retry cut the longest gap from 244 to 154 ms. | An extra request can be sent while a repair is already in transit. Sustained outages back off. |
| Send limited backup copies of small UDP packets after loss. | With 2% random loss, the two-player run went from 90 to 3 hitches in 600 steps with the combined changes. Repeated sequence numbers deliver each command once. | More traffic while active. A first loss or loss of both copies can still pause the game. |
| Budget backup traffic by bytes and acknowledge progress earlier on busy links with duplicates. | At 2% loss, four-player forwarding went from 48 to 9 hitches on one seed and 34 to 5 on another, versus the previous backup policy. | The first run used 419 kB of UDP payload versus 334 kB. Results on direct connections varied with the loss pattern. |
| Protect both directions when either side detects a small gap. | With [repeatable control losses](tests/network/README.md#protecting-both-directions-after-a-loss) the two-guest server runs went from 8–9 to 3–4 hitches direct and 5–7 to 0–3 forwarded. Four-player direct went from 14 to 5 and forwarded from 10 to 2. | 2–5.5% more datagrams in these seven tests. A one-way problem can trigger unnecessary copies in the healthy direction. These tests let repairs through. |
| Keep trying direct UDP when forwarding or TCP works. Relearn timing after a route change. | After a 25 s block, the two guests regained direct controls at 25.22 s. P95 key to first draw fell from 127 to 84 ms in that match. All six links in a four-player fallback test recovered. | Occasional probes on blocked connections, backing off to once per 48 s per peer. A first packet can arrive late on the replacement route. |
| Space out the two existing goodbye messages when a guest leaves. | A 15 ms outage during one guest's exit used to freeze the remaining players for 30.2–30.6 seconds. [Four repeat tests](tests/network/README.md#leaving-a-match) took 112–167 ms. | The departing guest waits about 32 ms before closing its sockets. A crash or a longer outage can still require the regular timeout. |
| Ask the host for missing inputs while synchronizing a departure. | With one lost final input the longest step fell from [2.13–2.19 seconds to 224–261 ms](tests/network/README.md#leaving-a-match) in two- and four-player matches. Also covers a case where removal waited indefinitely for the departing player. | An affected guest can request a replay at the stop and again at removal. The host must have received the input. |
| Start the standalone macOS server in its supplied game directory. | The dedicated binary can find `System.c4g` and host matches outside an app bundle. | Launch from the prepared game directory. Desktop startup is unchanged. |

## Checking the results

| Tool | What it shows | Limits |
| --- | --- | --- |
| `/chart timing` in chat | Recent step and draw rates, P99 and longest gap, hitches that included a control wait, control rate and lead. Also shows current direct UDP, TCP, forwarded and pending control routes. | Timing covers the last 180 steps, about five seconds. Routes are a local snapshot. A wait can explain only part of a gap. |
| [Local multiplayer benchmark](tests/network/netbench.py) | Runs real clients with a playing host or a separate server. Reproduces delay, jitter, loss and route failures. Checks controls and selected game state every step. | Needs game data. Local simulation cannot reproduce every Internet path, machine or desync. |
| [Upload limit](tests/network/README.md#test-a-busy-upload) | Reveals when traffic to several peers fills the same outgoing queue. Reports delay, drops and bytes including IPv6 and UDP headers for each sender. | Uses a fixed amount of available upload capacity. It cannot reproduce the behavior of a particular router or Wi-Fi network. |
| [Guest departure tests](tests/network/README.md#leaving-a-match) | Reproduce a lost goodbye to the host or a missing final input to a guest. Catch a freeze even if the match up to that point was smooth. | Measure departure separately after the regular sample. The input test requires two directly connected guests. |
| [Mid-game interruption test](tests/network/README.md#losing-the-direct-route-during-play) | Catches freezes when two players lose their direct connection but can still reach the host. Checks that direct traffic resumes. | Simulates one four-second interruption between two guests. A host outage needs a different test. |
| Repeatable control loss for four guests on a separate server | The test now includes controls the server forwards to three guests at once. The previous test missed those packets. | Repeat older five-process forwarding tests before comparing results. This affects the simulated loss pattern only. |
| Compact long-match reports | A three-process report with 18,000 frames per process shrank from 15.5 MB to 3.95 MB. Chromium loaded it in 87 ms versus 416 ms in a local check with repeated samples. | Wide time ranges show the shortest and longest values in each group of frames. The frame inspector and CSV retain every sample. |
| Check the longest pause in every regression test | A four-second freeze with just two hitches in 530 steps could pass the old limits. The suite now fails any gap over 200 ms, or 500 ms with random loss. | A heavy background task can trigger this check. Inspect the affected step and repeat on a quiet machine. |
| [Regression suite](tests/network/suite.py) and [comparison tool](tests/network/compare.py) | Eight two-player and group cases with per-peer budgets. Opens saved runs as an interactive, frame-aligned HTML report with JSON and CSV for agents. | Windowed key tests need a display. Keep the machine quiet. Different packet counts can change which controls are dropped. Use `--profile control-loss` to hold original control losses steady, then repeat with random loss. |

The [test guide](tests/network/README.md) contains exact commands, the [approaches ranked by return on effort](tests/network/README.md#approaches-ranked-by-expected-return-on-effort), and [possible fixes for rare hitches](tests/network/README.md#remaining-hitches-and-possible-follow-up-work). The engine already prefers UDP for controls. A switch to QUIC alone would still leave the simulation waiting for missing player inputs.

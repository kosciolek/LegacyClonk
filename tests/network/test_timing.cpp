/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#include "C4ControlTiming.h"
#include "C4DatagramTiming.h"
#include "C4NetworkFrameStats.h"
#include "C4Presentation.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <cassert>
#include <cstdint>
#include <limits>

int main()
{
	// A host with one 70 ms peer needs 35 ms of travel time. A faster
	// third player must not dilute that budget. A relay needs two legs.
	C4ControlPaths paths;
	assert(paths.Transit(false) == -1);
	paths.Add(70);
	assert(paths.Transit(false) == 35);
	paths.Add(10);
	paths.Add(-1);
	assert(paths.Transit(false) == 35);
	paths.hostPing = 63;
	assert(paths.Transit(true) == 63);
	paths.tunneled = true;
	assert(paths.Transit(false) == 63);

	// Late direct pongs can be seconds old during replay. Only measure
	// the route supplying each player's input, keeping other direct
	// players in the budget.
	C4ControlPaths active;
	active.hostPing = 82;
	active.Add(4120, true);
	assert(active.Transit(false) == 82);
	active.Add(203);
	assert(active.Transit(false) == 102);
	assert(active.Transit(true) == 82);

	// A faraway server can receive our keys later only while its
	// own controls arrive well ahead of us. Keep the player budget.
	C4ControlTiming guests;
	for (int i = 0; i < 17; ++i)
		assert(guests.GuestTransit(75, 13, 140, 28) == 75);
	assert(guests.GuestTransit(75, 13, 140, 28) == 47);
	for (int i = 0; i < 18; ++i)
		assert(guests.GuestTransit(75, 13, 56, 28) == 47);
	for (int i = 0; i < 36; ++i)
		guests.GuestTransit(75, 13, 120, 28);
	assert(guests.GuestTransit(75, 13, 75, 28) == 13);
	assert(guests.GuestTransit(75, 32, 75, 28) == 32);
	assert(guests.GuestTransit(140, 13, 150, 28) == 56);
	assert(guests.GuestTransit(75, 13, 0, 28) == 75);
	assert(guests.GuestTransit(75, 13, 140, 28) == 75);
	for (int i = 0; i < 60; ++i)
		assert(guests.GuestTransit(75, -1, 150, 28) == 75);
	assert(guests.GuestTransit(75, 13, 140, 28) == 75);

	// Once both guests have ample room, drop the last spare frame
	// promptly. Minor ping variation must not throw away the history.
	C4ControlTiming nearby;
	for (int i = 0; i < 125; ++i)
		nearby.Update(nearby.GuestTransit(75, 13, 135, 28), 100 + i * 28, false, 28, 1);
	assert(nearby.PreSend() == 1); // GuestTransit has settled on the player route
	assert(nearby.GuestTransit(38, 13, 110, 28) == 13);
	assert(nearby.GuestTransit(75, -1, 150, 28) == 75);
	nearby.Update(75, 3750, false, 28, 1);
	assert(nearby.PreSend() >= 3);
	assert(nearby.InputDelayMs(28) == 0);

	// With a long connection to the server one guest may be several
	// turns behind the other at startup. Smooth the adjustment before
	// a shorter input queue can block the other machines.
	C4ControlTiming behind;
	behind.Update(132, 0, false, 28, 1);
	assert(!behind.TakeCatchUp(28, 100));
	for (int step = 1; step <= 3; ++step)
	{
		for (int i = 0; i < 18; ++i)
			behind.GuestTransit(132, 13, 135, 28);
		assert(!behind.TakeCatchUp(28, 41));
		for (int i = 0; i < 28; ++i)
			assert(behind.TakeCatchUp(28, 42));
		assert(!behind.TakeCatchUp(28, 100));
	}
	for (int i = 0; i < 100; ++i)
		behind.GuestTransit(132, 13, 135, 28);
	assert(!behind.TakeCatchUp(28, 100));
	behind.GuestTransit(132, 13, 0, 28);
	for (int i = 0; i < 18; ++i)
		behind.GuestTransit(132, 13, 135, 28);
	assert(behind.TakeCatchUp(28, 42));
	behind.GuestTransit(132, -1, 0, 28);
	assert(!behind.TakeCatchUp(28, 100));

	// A temporary relay takes two legs to the server. Restore the
	// steps borrowed from its early controls before the usual cap
	// on a change of route. Still reject extreme late pongs.
	for (const int after : {150, 5000})
	{
		C4ControlTiming takeover;
		for (int i = 0; i < 250; ++i)
			takeover.Update(takeover.GuestTransit(75, 13, 135, 28), 100 + i * 28, false, 28, 1);
		assert(takeover.PreSend() == 1);
		takeover.ChangeRoute();
		// During the wait for replay, expand at most one step per
		// retry. Even an inflated pong cannot fill the whole queue.
		auto filling = takeover;
		filling.PrepareRelay(-1, 28);
		assert(filling.PreSend() == 1);
		for (int step = 2; step <= 8; ++step)
		{
			filling.PrepareRelay(after, 28);
			assert(filling.PreSend() == std::min(step, 6));
		}
		takeover.Update(takeover.GuestTransit(after, -1, 0, 28), 7500, true, 28, 1);
		assert(takeover.PreSend() == 6);
	}
	C4ControlTiming normalRelay;
	normalRelay.Update(35, 100, false, 28, 1);
	normalRelay.ChangeRoute();
	// A third turn can reach the server before its first reply.
	// A pair has no other players who would pause again on the
	// following turn. Keep the three-step threshold for groups.
	auto pairRelay = normalRelay;
	pairRelay.PrepareRelay(56, 28, true);
	assert(pairRelay.PreSend() == 2);
	pairRelay.PrepareRelay(70, 28, true);
	assert(pairRelay.PreSend() == 3);
	auto replayed = pairRelay;
	replayed.HostReplay();
	replayed.Update(70, 350, true, 28, 1);
	assert(replayed.PreSend() == 3);
	pairRelay.Update(35, 350, true, 28, 1);
	assert(pairRelay.PreSend() == 2);
	normalRelay.PrepareRelay(70, 28);
	assert(normalRelay.PreSend() == 2);
	normalRelay.PrepareRelay(84, 28);
	assert(normalRelay.PreSend() == 2);

	// If another guest is much closer than the host, the latter
	// can run out of controls while taking over the broken link.
	C4ControlTiming distantRelay;
	distantRelay.Update(105, 100, false, 28, 1);
	assert(distantRelay.PreSend() == 4);
	distantRelay.PrepareRelay(210, 28);
	assert(distantRelay.PreSend() == 4);
	distantRelay.ChangeRoute();
	auto earlyReply = distantRelay;
	earlyReply.PrepareRelay(210, 28);
	earlyReply.Update(105, 240, false, 28, 1);
	earlyReply.PrepareRelay(210, 28);
	assert(earlyReply.PreSend() == 4);
	for (int step = 5; step <= 8; ++step)
	{
		distantRelay.PrepareRelay(210, 28);
		assert(distantRelay.PreSend() == step);
	}
	distantRelay.PrepareRelay(2000, 28);
	assert(distantRelay.PreSend() == 8);
	// If a direct repair wins, resume the original schedule.
	auto directWins = distantRelay;
	directWins.Update(105, 510, true, 28, 1);
	assert(directWins.PreSend() == 4);
	directWins.PrepareRelay(210, 28);
	assert(directWins.PreSend() == 4);
	// A new measurement can still increase the normal window.
	auto changed = distantRelay;
	changed.Update(134, 510, true, 28, 1);
	assert(changed.PreSend() == 5);

	// A large window left over from an older route does not
	// confirm a new one. Keep the usual two-step cap.
	C4ControlTiming oldWindow;
	oldWindow.Update(350, 100, false, 28, 1);
	oldWindow.ChangeRoute();
	oldWindow.Update(223, 128, true, 28, 1);
	assert(oldWindow.PreSend() == 13);
	oldWindow.ChangeRoute();
	oldWindow.PrepareRelay(350, 28);
	oldWindow.HostReplay();
	oldWindow.Update(350, 156, true, 28, 1);
	assert(oldWindow.AverageUs() == 279000);

	// Once the reply confirms the longer route, keep enough time
	// for the turns already sent. No additional unmeasured steps.
	auto notNeeded = distantRelay;
	notNeeded.Update(210, 510, true, 28, 1);
	assert(notNeeded.AverageUs() == 161000);
	auto rateTwo = distantRelay;
	rateTwo.HostReplay();
	rateTwo.Update(210, 510, true, 28, 2);
	assert(rateTwo.AverageUs() == 161000);
	distantRelay.HostReplay();
	distantRelay.Update(210, 510, true, 28, 1);
	assert(distantRelay.AverageUs() == 196000);
	for (int i = 1; i < 19; ++i)
	{
		distantRelay.HostReplay();
		distantRelay.Update(210, 510 + i * 28, false, 28, 1);
		assert(distantRelay.PreSend() == 8);
	}

	// A single repaired server turn can also hold up the pong.
	// Return to the usual budget through the normal jitter filter
	// without treating this as a change of route. Repeated late
	// server controls must still get additional lead promptly.
	C4ControlTiming repaired;
	for (int i = 0; i < 250; ++i)
		repaired.Update(repaired.GuestTransit(75, 13, 135, 28), 100 + i * 28, false, 28, 1);
	assert(repaired.PreSend() == 1);
	repaired.Update(repaired.GuestTransit(167, 13, -17, 28), 7117, true, 28, 1);
	assert(repaired.PreSend() <= 2);
	repaired.Update(repaired.GuestTransit(75, 13, -17, 28), 7145, true, 28, 1);
	assert(repaired.PreSend() >= 3);

	// A stalled direct peer can be bypassed via the host. Ordinary
	// repairs get the first chance. One outage must not cause a request
	// per frame or permanently turn on the extra stream of controls.
	C4ControlRelay assist;
	const auto wrap = std::numeric_limits<std::uint32_t>::max() - 150;
	assert(!assist.Active(wrap));
	assert(!assist.CanRequest(wrap, 149, 35));
	assert(assist.CanRequest(wrap, 150, 35));
	// On a slow route wait for a normal repair before burdening the host.
	assert(!assist.CanRequest(wrap, 399, 100));
	assert(assist.CanRequest(wrap, 400, 100));
	assert(assist.CanRequest(wrap, 1000, 900));
	// The host and the other peers already delivered. A short
	// direct path should get two of its own round trips to recover.
	assert(!assist.CanRequest(wrap, 149, 100, -1, 25));
	assert(assist.CanRequest(wrap, 150, 100, -1, 25));
	assert(!assist.CanRequest(wrap, 169, 100, -1, 85));
	assert(assist.CanRequest(wrap, 170, 100, -1, 85));
	assert(!assist.CanRequest(wrap, 399, 100, -1, -1));
	assert(assist.CanRequest(wrap, 400, 100, -1, 900));
	assert(!assist.ShouldRenew(wrap));
	assist.Start(wrap);
	assert(!assist.CanRequest(wrap + 999, 1100, 35));
	assert(!assist.CanRequest(wrap + 1000, 1, 35));
	assert(assist.CanRequest(wrap + 1000, 1100, 35));
	assert(!assist.ShouldRenew(wrap + 1499));
	assert(assist.ShouldRenew(wrap + 1500));
	assist.Start(wrap + 1500);
	assert(!assist.ShouldRenew(wrap + 2500));
	assert(assist.Active(wrap + 3999));
	assert(!assist.ShouldRenew(wrap + 4000));
	assert(!assist.Active(wrap + 4000));
	assert(!assist.Active(wrap));

	// If another route fails at the same time, a partial reply may
	// only help for one turn. Allow one early retry after that reply.
	C4ControlRelay overlap;
	overlap.Start(wrap, 77);
	assert(!overlap.CanRequest(wrap + 500, 500, 35));
	assert(!overlap.CanRequest(wrap + 500, 500, 35, 76));
	assert(!overlap.CanRequest(wrap + 149, 500, 35, 77));
	assert(!overlap.CanRequest(wrap + 150, 149, 35, 77));
	assert(overlap.CanRequest(wrap + 150, 150, 35, 77));
	assert(!overlap.CanRequest(wrap + 399, 500, 100, 77));
	assert(overlap.CanRequest(wrap + 400, 500, 100, 77));
	overlap.Start(wrap + 400);
	assert(!overlap.CanRequest(wrap + 1399, 1300, 35, 77));
	assert(!overlap.CanRequest(wrap + 1399, 1300, 35, 78));
	assert(overlap.CanRequest(wrap + 1400, 1300, 35, 78));

	// A stalled sender can delay healthy peers too. The host cannot
	// help if it doesn't have the original tick either. A renewal can
	// name a still-incomplete future tick to avoid replaying a backlog.
	C4ControlRelay forwarding;
	// Only a guaranteed stream of complete controls can replace
	// the ordinary replay of individual, still-incomplete turns.
	assert(!forwarding.OnRequest(wrap, false));
	assert(!forwarding.Active(wrap));
	assert(forwarding.OnRequest(wrap, true));
	assert(forwarding.Active(wrap + 1499));
	assert(forwarding.OnRequest(wrap + 1500, false));
	assert(forwarding.Active(wrap + 3999));
	assert(!forwarding.OnRequest(wrap + 4000, false));
	assert(!forwarding.Active(wrap + 4000));

	// A direct link that starts delivering again after a host replay
	// may return old pongs before its first useful measurement. Once
	// the shorter path is stable, release the extra step promptly.
	C4ControlTiming recovered, ordinary, stillRelayed;
	for (int i = 0; i < 100; ++i)
	{
		recovered.HostReplay();
		recovered.Update(72, i * 28, false, 28, 1);
		ordinary.Update(72, i * 28, false, 28, 1);
		stillRelayed.HostReplay();
		stillRelayed.Update(72, i * 28, false, 28, 1);
	}
	assert(recovered.PreSend() == 3 && ordinary.PreSend() == 3);
	for (int i = 100; i < 135; ++i)
	{
		recovered.Update(1250, i * 28, false, 28, 1);
		assert(recovered.PreSend() == 3);
	}
	for (int i = 135; i < 190; ++i)
	{
		recovered.Update(36, i * 28, false, 28, 1);
		ordinary.Update(36, (i - 35) * 28, false, 28, 1);
		stillRelayed.HostReplay();
		stillRelayed.Update(36, (i - 35) * 28, false, 28, 1);
	}
	assert(recovered.PreSend() == 2);
	assert(ordinary.PreSend() == 3 && stillRelayed.PreSend() == 3);
	// A genuinely slower replacement still has to raise the lead.
	for (int i = 190; i < 198; ++i) recovered.Update(130, i * 28, true, 28, 1);
	assert(recovered.PreSend() >= 4);

	// A guest using the relay can end up a step behind the host.
	// Only catch up during the first few direct ticks with spare time.
	C4ControlTiming phase;
	for (int i = 0; i < 80; ++i) phase.Update(70, i * 28, false, 28, 1);
	assert(!phase.TakeCatchUp(28, 56));
	phase.HostReplay();
	assert(!phase.TakeCatchUp(28, 56));
	for (int i = 80; i < 86; ++i) phase.Update(70, i * 28, false, 28, 1);
	assert(!phase.TakeCatchUp(28, 27));
	assert(!phase.TakeCatchUp(28, -10));
	assert(phase.TakeCatchUp(28, 28));
	for (int i = 86; i < 114; ++i) phase.Update(70, i * 28, false, 28, 1);
	assert(!phase.TakeCatchUp(28, 56));

	// A server with no local player can send its own controls early,
	// leaving a round trip for a repair before other peers need them.
	using Server = C4ControlTiming::Server;
	C4ControlTiming player, server, localServer, farServer;
	player.Update(35, 100, false, 28, 1);
	server.Update(35, 100, false, 28, 1, 0, Server::Direct);
	localServer.Update(2, 100, false, 28, 1, 0, Server::DirectPair);
	farServer.Update(400, 100, false, 28, 1, 0, Server::DirectPair);
	assert(player.PreSend() == 2);
	// Do not send all extra controls in the startup burst.
	assert(server.PreSend() == 2);
	for (int i = 1; i <= 30; ++i)
	{
		const int before = server.PreSend();
		server.Update(35, 100 + 28 * i, false, 28, 1, 0, Server::Direct);
		assert(server.PreSend() <= before + 1);
	}
	assert(server.PreSend() == 6);
	// A distant non-playing host needs more time once the two
	// direct guests can run ahead of it. Keep group limits intact.
	C4ControlTiming pairServer, usualServer;
	for (int i = 0; i < 80; ++i)
	{
		const int before = pairServer.PreSend();
		pairServer.Update(75, 100 + 28 * i, false, 28, 1, 0, Server::DirectPair);
		usualServer.Update(75, 100 + 28 * i, false, 28, 1, 0, Server::Direct);
		if (i) assert(pairServer.PreSend() <= before + 1);
		if (i < 20) assert(pairServer.PreSend() == usualServer.PreSend());
	}
	assert(pairServer.PreSend() == 11);
	assert(usualServer.PreSend() == 7);
	// A third player joins. Transition back to the group limit.
	for (int i = 80; i < 300; ++i)
		pairServer.Update(75, 100 + 28 * i, false, 28, 1, 0, Server::Direct);
	assert(pairServer.PreSend() == usualServer.PreSend());

	// Both players are several steps ahead of a non-playing host.
	// Recover its clock only while it has controls to spare.
	assert(!server.TakeCatchUp(28, 56));
	assert(!server.TakeCatchUp(28, 56, Server::Direct));
	assert(!player.TakeCatchUp(28, 56, Server::DirectPair));
	assert(!server.TakeCatchUp(28, 55, Server::DirectPair));
	assert(server.TakeCatchUp(28, 56, Server::DirectPair));
	assert(server.AverageUs() == player.AverageUs());
	C4ControlTiming batched, custom;
	for (int i = 0; i < 64; ++i)
	{
		batched.Update(35, 100 + 56 * i, false, 28, 2, 0, Server::DirectPair);
		custom.Update(35, 100 + 28 * i, false, 28, 1, 40, Server::DirectPair);
	}
	assert(batched.PreSend() == 2);
	assert(custom.PreSend() == 2);
	assert(localServer.PreSend() == 1);
	assert(farServer.PreSend() == C4ControlTiming::MaxPreSend);
	// Stop using the spare capacity if the host starts playing.
	for (int i = 31; i <= 230; ++i) server.Update(35, 100 + 28 * i, false, 28, 1);
	assert(server.PreSend() == player.PreSend());

	C4ControlTiming t;
	std::uint32_t now = 0;
	auto tick = [&](int transit, int delta = 56, bool late = false)
	{
		now += delta;
		t.Update(transit, now, late, 28, 2);
		return t.PreSend();
	};

	// Start at a full measured sample, even with no previous history.
	assert(tick(-1) == 1);
	assert(tick(35) == 2);
	assert(t.AverageUs() == 35000);
	for (int i = 0; i < 80; ++i) assert(tick(35, i % 2 ? 63 : 49) == 2);

	// A burst of controls immediately after loading should not leave a
	// third frame of latency on an otherwise stable path.
	C4ControlTiming startup;
	startup.Update(43, 0, true, 28, 2);
	startup.Update(43, 111, true, 28, 2);
	startup.Update(43, 131, false, 28, 2);
	assert(startup.PreSend() == 2);
	for (int i = 1; i < 100; ++i)
	{
		startup.Update(35, 131 + 56 * i, false, 28, 2);
		assert(startup.PreSend() == 2);
	}

	// Persistent variation or repeated deadline misses require protection,
	// but one loss or a burst cannot grow the buffer without bound.
	for (int i = 0; i < 32; ++i) tick(45, i % 2 ? 74 : 38);
	assert(t.PreSend() == 3);
	for (int i = 0; i < 12; ++i) assert(tick(15) == 3);
	for (int i = 0; i < 320; ++i) tick(10);
	assert(t.PreSend() == 1);
	assert(tick(10, 1060, true) == 1);
	for (int i = 0; i < 6; ++i) tick(10, 56, true);
	assert(t.PreSend() == 2);
	for (int i = 0; i < 100; ++i) tick(10, 56, true);
	assert(t.PreSend() == 2);

	// Pings use the same reliable stream as controls. A single delayed
	// pong is reported repeatedly until the next ping (one second later).
	t = {};
	for (int i = 0; i < 100; ++i) tick(35);
	for (int i = 0; i < 18; ++i) assert(tick(620) <= 3);
	for (int i = 0; i < 120; ++i) tick(35);
	assert(t.PreSend() == 2);

	// A real recovery trace. A lost control and lost request delayed
	// a pong. The next control was 8 ms late, then the path was fine.
	t = {};
	for (int i = 0; i < 75; ++i) t.Update(30, now += 28, false, 28, 1);
	t.Update(148, now += 246, true, 28, 1);
	t.Update(148, now += 36, true, 28, 1);
	for (int i = 0; i < 25; ++i)
	{
		t.Update(148, now += 28, false, 28, 1);
		assert(t.PreSend() == 2);
	}

	// With the direct path down, the first host replay needs the
	// two-leg budget. The previous 43 ms estimate left the next
	// controls two steps short when the new path took 85 ms.
	t = {};
	for (int i = 0; i < 75; ++i) t.Update(43, now += 28, false, 28, 1);
	assert(t.PreSend() == 2);
	t.ChangeRoute();
	t.Update(85, now += 260, true, 28, 1);
	assert(t.AverageUs() == 85000);
	assert(t.PreSend() == 4);
	assert(t.InputDelayMs(28) == 0);
	t.ChangeRoute();
	t.Update(850, now += 28, false, 28, 1);
	assert(t.AverageUs() == 141000); // keep the two-step cap

	// A stalled first reply is also possible while loading a scenario.
	// Quickly shed excess delay when the route has clearly recovered.
	t = {};
	for (int i = 0; i < 16; ++i) tick(330);
	for (int i = 0; i < 105; ++i) tick(35);
	assert(t.PreSend() <= 3);

	// A central path close to a frame boundary may have a few ms of
	// variation without ever making the client wait for controls.
	t = {};
	for (int i = 0; i < 200; ++i) assert(tick(76, i % 2 ? 48 : 64) == 3);

	// When both the deadlines and the new ping confirm a slower route,
	// react quickly to the change.
	t = {};
	for (int i = 0; i < 60; ++i) tick(35);
	for (int i = 0; i < 4; ++i) tick(95, 80, true);
	assert(t.PreSend() >= 4);

	// A transit estimate can be nearly a second old after a route
	// change. Repeated large stalls in a short interval should help
	// both ends recover before the next ping. One stall is insufficient.
	t = {};
	for (int i = 0; i < 60; ++i) t.Update(35, now += 28, false, 28, 1);
	t.Update(35, now += 94, true, 28, 1);
	assert(t.PreSend() == 2);
	for (int i = 0; i < 6; ++i) t.Update(35, now += 28, false, 28, 1);
	t.Update(35, now += 87, true, 28, 1);
	assert(t.PreSend() == 4);
	for (int i = 0; i < 250; ++i) t.Update(35, now += 28, false, 28, 1);
	assert(t.PreSend() == 2);

	// Consistently low LAN pings including sub-millisecond replies.
	t = {};
	for (int i = 0; i < 200; ++i) assert(tick(i % 2) == 1);

	// A UDP connection replacing a fast TCP fallback has no ping for
	// up to a second. Once a control is late, don't keep sending with
	// the stale LAN budget. The first ping belongs to the new route.
	t = {};
	for (int i = 0; i < 80; ++i) t.Update(0, now += 28, false, 28, 1);
	t.Update(-1, now += 28, false, 28, 1);
	assert(t.InputDelayMs(28) == 0);
	assert(t.PreSend() == 1);
	t.Update(-1, now += 63, true, 28, 1);
	assert(t.PreSend() == 2);
	for (int i = 0; i < 32; ++i) t.Update(-1, now += 28, i < 4, 28, 1);
	assert(t.PreSend() == 2);
	t.Update(35, now += 28, false, 28, 1);
	assert(t.AverageUs() == 35000);
	assert(t.PreSend() == 2);
	// A single stalled first reply is not enough to add many steps.
	t.Update(-1, now += 28, false, 28, 1);
	t.Update(630, now += 28, false, 28, 1);
	assert(t.PreSend() <= 4);

	// Millisecond timer rollover and maximum latency cannot wrap the estimate.
	t = {};
	now = std::numeric_limits<std::uint32_t>::max() - 112;
	for (int i = 0; i < 4; ++i) assert(tick(35) == 2);
	t = {};
	assert(tick(std::numeric_limits<int>::max()) == 15);

	// Control rate counts simulation steps per input, never milliseconds.
	t = {};
	t.Update(35, 100, false, 16, 3);
	assert(t.PreSend() == 3);
	t.Update(35, 148, false, 16, 3);
	assert(t.PreSend() == 3);
	// A deliberately filled send window cannot itself trigger fast-forward.
	assert(!t.Overflow(2, 1));
	t = {};
	t.Update(100, 100, false, 16, 1);
	assert(!t.Overflow(6, 1));
	assert(t.Overflow(8, 1));
	assert(!t.Overflow(3, 2));
	assert(t.Overflow(5, 2));

	// Use a part of an otherwise empty control's travel budget to
	// collect newer keys. Don't spend it before a stable run or when
	// jitter, missing samples or a missed deadline make it unsafe.
	t = {};
	now = 0;
	assert(t.InputDelayMs(28) == 0);
	for (int i = 0; i < 80; ++i) t.Update(-1, now += 28, false, 28, 1);
	assert(t.InputDelayMs(28) == 0);
	t.Update(28, now += 28, false, 28, 1);
	assert(t.InputDelayMs(28) == 0);
	for (int i = 0; i < 60; ++i) t.Update(28, now += 28, false, 28, 1);
	assert(t.PreSend() == 2);
	assert(t.InputDelayMs(28) == 14);
	t.Update(28, now += 36, true, 28, 1);
	assert(t.InputDelayMs(28) == 0);
	for (int i = 0; i < 60; ++i) t.Update(28, now += (i % 2 ? 43 : 13), false, 28, 1);
	assert(t.InputDelayMs(28) == 0);
	for (int i = 0; i < 60; ++i) t.Update(28, now += 28, false, 28, 1);
	assert(t.InputDelayMs(28) == 14);
	t.Update(-1, now += 28, false, 28, 1);
	assert(t.InputDelayMs(28) == 0);
	for (int i = 0; i < 60; ++i) t.Update(28, now += 56, false, 28, 2);
	assert(t.InputDelayMs(28) == 0);
	t = {};
	for (int i = 0; i < 100; ++i) t.Update(36, now += (i % 2 ? 34 : 22), false, 28, 1);
	assert(t.InputDelayMs(28) == 7);
	// A send well before the second draw can use the shorter dispatch
	// margin, including when a two-step budget has little room left.
	C4ControlTiming early;
	for (int i = 0; i < 100; ++i) early.Update(39, now += (i % 2 ? 34 : 22), false, 28, 1);
	assert(early.InputDelayMs(28) == 5);
	// Keep the full safety margin for a single step.
	C4ControlTiming local;
	for (int i = 0; i < 100; ++i) local.Update(11, now += (i % 2 ? 34 : 22), false, 28, 1);
	assert(local.InputDelayMs(28) == 0);
	assert(t.InputDelayMs(16) == 0);

	// Input and presentation share the message loop. An early timer
	// cannot consume an input twice, even across timer rollover.
	const auto start = std::numeric_limits<std::uint32_t>::max() - 3;
	const auto delay = t.InputDelayMs(28);
	assert(t.InputWait(start) == -1);
	assert(!t.ArmInput(start, start + delay, 28));
	assert(t.ArmInput(start, start + 1, 28));
	assert(t.InputWait(start + 2) == delay - 2);
	assert(!t.ConsumeInput(start + 2));
	assert(t.InputWait(start + delay) == 0);
	assert(t.ConsumeInput(start + delay));
	assert(!t.ConsumeInput(start + delay));
	// A slow draw or a nested loop should suppress further deferral
	// until the local machine has had time to recover.
	assert(t.ArmInput(100, 100, 28));
	assert(t.ConsumeInput(122));
	assert(!t.ArmInput(128, 128, 28));
	for (int i = 0; i < 30; ++i) t.Update(36, now += 28, false, 28, 1);
	assert(t.ArmInput(1000, 1000, 28));
	t.CancelInput();
	assert(!t.ConsumeInput(1028));
	assert(!t.ArmInput(1028, 1028, 28));

	// Each new send postpones the idle probe. Only the first send has
	// to wake a sleeping scheduler. Even a wrapped deadline remains armed.
	C4DatagramTimer probe;
	assert(probe.Arm(100, 90));
	assert(!probe.Arm(150, 90));
	assert(!probe.Due(190));
	assert(probe.Due(240));
	probe.Cancel();
	assert(!probe.Due(300));
	assert(probe.Arm(std::numeric_limits<std::uint32_t>::max() - 89, 90));
	assert(probe.Due(1));

	// No backup traffic on clean links, for large packets, or if the
	// receive window has fallen far behind. A ping, pong and control
	// can all arrive in one short burst. Leave room for all three.
	C4DatagramBackup afterBurst;
	afterBurst.OnRepair(100, 0, 1, 1);
	assert(afterBurst.Schedule(100, 1, 8, 2));
	afterBurst.MarkBurstEnd(3);
	afterBurst.OnRepair(17000, 3, 1, 1);
	assert(!afterBurst.Schedule(17000, 4, 8, 3));
	afterBurst.OnRepair(17100, 2, 1, 2);
	assert(!afterBurst.Schedule(17100, 5, 8, 3));
	afterBurst.OnRepair(17200, 30, 5, 1);
	assert(!afterBurst.Schedule(17200, 35, 8, 6));
	// One loss took a fragment and the following control and ping.
	// A later request for just the ping belongs to the same burst.
	afterBurst.MarkBurstEnd(45);
	afterBurst.OnRepair(17300, 44, 3, 2);
	afterBurst.OnRepair(17300, 45, 3, 1);
	afterBurst.OnRepair(17300, 46, 3, 1);
	assert(!afterBurst.Schedule(17300, 47, 8, 3));
	afterBurst.OnRepair(17400, 46, 1, 1);
	afterBurst.OnRepair(17400, 47, 1, 1);
	assert(!afterBurst.Schedule(17400, 48, 8, 3));
	// With the first control among several losses, the same full
	// upload queue can also drop the first batch after the pause.
	afterBurst.OnRepair(17500, 48, 2, 1);
	afterBurst.OnRepair(17500, 49, 2, 1);
	afterBurst.OnRepair(17600, 51, 1, 1);
	assert(!afterBurst.Schedule(17600, 52, 8, 3));
	afterBurst.OnRepair(17650, 53, 1, 1);
	assert(!afterBurst.Schedule(17650, 54, 8, 3));
	afterBurst.OnRepair(17680, 45, 1, 1);
	afterBurst.OnRepair(17690, 54, 1, 1);
	assert(!afterBurst.Schedule(17690, 55, 8, 3));
	afterBurst.OnRepair(17700, 55, 1, 1);
	assert(afterBurst.Schedule(17700, 56, 8, 3));

	// If the transfer and its next packet made it, an isolated
	// control loss should start protection right away.
	C4DatagramBackup cleanBurst;
	cleanBurst.MarkBurstEnd(45);
	cleanBurst.OnRepair(17300, 46, 1, 1);
	assert(cleanBurst.Schedule(17300, 47, 8, 3));
	C4DatagramBackup splitBurst;
	splitBurst.MarkBurstEnd(45);
	splitBurst.OnRepair(17300, 45, 1, 1);
	splitBurst.OnRepair(17400, 46, 1, 1);
	assert(!splitBurst.Schedule(17400, 47, 8, 3));
	// A loss of the first control alone only covers three packets.
	splitBurst.OnRepair(17500, 48, 1, 1);
	assert(splitBurst.Schedule(17500, 49, 8, 3));
	splitBurst.MarkBurstEnd(80);
	splitBurst.OnRepair(35000, 82, 1, 1);
	assert(splitBurst.Schedule(35000, 83, 8, 3));

	// A repair may race a scheduled copy. Two requests for two
	// different copied packets can indicate that copies add to loss.
	using Delivery = C4DatagramBackup::Delivery;
	C4DatagramBackup pressed;
	pressed.OnLoss(20);
	Delivery never{}, a{820}, b{940};
	for (int i = 0; i < 10; ++i) pressed.OnRequest(40 + i * 60, never);
	pressed.OnRequest(1000, a);
	pressed.OnRequest(1070, b);
	pressed.OnRequest(1100, a);
	pressed.OnRequest(1240, a);
	assert(pressed.Schedule(1250, 4, 12, 4));
	pressed.OnRequest(1251, b);
	assert(!pressed.Due(1260));
	assert(!pressed.Schedule(1320, 6, 12, 3));
	int allowed = 0;
	for (int i = 0; i < 32; ++i)
		if (pressed.Schedule(1800 + i * 28, i, 12, 3))
		{
			++allowed;
			assert(pressed.Take() == static_cast<unsigned>(i));
		}
	assert(allowed == 16);
	// Requests that raced the copy, or refer to a long outage, should
	// not penalize the next packet. Separate slow losses should.
	for (const auto age : {90u, 300u, 3500u})
	{
		C4DatagramBackup guarded;
		guarded.OnLoss(5000);
		for (auto when : {5100u, 6400u})
		{
			Delivery copy{when - age};
			guarded.OnRequest(when - 32, copy);
			guarded.OnRequest(when, copy);
			guarded.OnRequest(when + 64, copy);
		}
		assert(guarded.Schedule(6500, 3, 12, 4) == (age != 300));
	}
	// One burst and a later isolated loss do not cut protection.
	C4DatagramBackup separate;
	separate.OnLoss(0);
	for (auto when : {500u, 502u, 5000u})
	{
		Delivery copy{when - 250};
		separate.OnRequest(when, copy);
		separate.OnRequest(when + 32, copy);
		assert(separate.Schedule(when + 34, 4, 12, 3));
		assert(separate.Take() == 4);
	}
	// Repeat pressure progressively suppresses all the optional copies.
	for (int cut = 2; cut <= 3; ++cut)
	{
		const auto start = 2000u * cut;
		pressed.OnLoss(start);
		for (auto offset : {0, 100})
		{
			Delivery copy{start + offset - 240};
			pressed.OnRequest(start + offset, copy);
			pressed.OnRequest(start + offset + 32, copy);
		}
		allowed = 0;
		for (int i = 0; i < 16; ++i)
			if (pressed.Schedule(start + 700 + i * 28, i, 12, 3))
			{
				++allowed;
				pressed.Take();
			}
		assert(allowed == (3 - cut) * 4);
	}
	pressed.OnLoss(39000);
	for (int i = 0; i < 16; ++i)
	{
		assert(pressed.Schedule(39000 + i * 28, i, 12, 3));
		pressed.Take();
	}

	C4DatagramBackup backup;
	assert(!backup.Schedule(100, 1, 24, 4));
	backup.OnLoss(100);
	assert(!backup.Schedule(100, 1, 200, 4));
	assert(!backup.Schedule(100, 2, 24, 100));
	assert(backup.Schedule(100, 3, 128, 4));
	assert(backup.Schedule(101, 4, 128, 4));
	assert(backup.Schedule(102, 5, 128, 4));
	assert(!backup.Schedule(103, 6, 128, 4));
	assert(!backup.Due(108));
	assert(backup.Due(110));
	assert(backup.Take() == 3);
	assert(!backup.Due(110));
	assert(backup.Due(111));
	assert(backup.Take() == 4);
	assert(backup.Due(112));
	assert(backup.Take() == 5);
	assert(!backup.Due(113));
	assert(!backup.Schedule(115, 5, 128, 4));
	assert(backup.Schedule(125, 6, 128, 4));
	assert(backup.Due(140));
	assert(backup.Take() == 6);
	assert(!backup.Schedule(8200, 7, 24, 4));
	// Recurring loss within a short interval warrants longer protection.
	backup.OnLoss(9000);
	assert(backup.Schedule(20100, 8, 24, 4));
	assert(backup.Take() == 8);
	assert(backup.Schedule(60000, 9, 24, 4));
	assert(backup.Take() == 9);
	assert(!backup.Schedule(70000, 10, 24, 4));
	// If another packet goes missing as soon as the copies stop, the
	// loss may have continued throughout the protected interval.
	backup.OnLoss(71000);
	assert(backup.Schedule(130000, 10, 24, 4));
	assert(backup.Take() == 10);
	assert(!backup.Schedule(132000, 11, 24, 4));
	// A genuinely quiet period resets the next episode to eight seconds.
	backup.OnLoss(150000);
	assert(backup.Schedule(157000, 12, 24, 4));
	assert(backup.Take() == 12);
	assert(!backup.Schedule(159000, 13, 24, 4));

	// If we request a missing control and the peer requests one too,
	// count them as a single brief outage. A later request on either
	// side still has the history needed to extend protection.
	C4DatagramBackup reverse;
	reverse.OnLoss(1000);
	assert(reverse.Schedule(1001, 1, 24, 5));
	assert(reverse.Take() == 1);
	reverse.OnLoss(1100);
	assert(!reverse.Schedule(9100, 2, 24, 5));
	reverse.OnLoss(9200);
	assert(reverse.Schedule(20600, 3, 24, 5));
	assert(reverse.Take() == 3);
	assert(!reverse.Schedule(69200, 4, 24, 5));

	// A four-player host can send its own and two forwarded controls
	// to one peer every step. These tiny packets should all fit, even
	// with a ping and pong in the same burst.
	C4DatagramBackup relay;
	relay.OnLoss(1000);
	for (int step = 0; step < 200; ++step)
	{
		const auto startMs = 1000 + 28 * step;
		const int copies = step % 36 == 0 ? 5 : 3;
		for (int i = 0; i < copies; ++i)
			assert(relay.Schedule(startMs, i, i >= 3 ? 9 : 6, 30));
		for (int i = 0; i < copies; ++i)
		{
			assert(relay.Due(startMs + 10));
			assert(relay.Take() == static_cast<unsigned>(i));
		}
		assert(!relay.Due(startMs + 10));
	}

	// Keep the sustained cap, even with packets arriving every millisecond.
	C4DatagramBackup flood;
	flood.OnLoss(1000);
	int count = 0;
	for (std::uint32_t ms = 1000; ms < 6000; ++ms)
	{
		while (flood.Due(ms)) flood.Take();
		count += flood.Schedule(ms, ms, 128, 3);
	}
	assert(count == 202);
	// A flood of small packets cannot evade the same wire-byte budget.
	C4DatagramBackup small;
	small.OnLoss(1000);
	int bytes = 0;
	for (std::uint32_t ms = 1000; ms < 6000; ++ms)
	{
		while (small.Due(ms)) small.Take();
		if (small.Schedule(ms, ms, 5, 3)) bytes += 5 + 13 + 8 + 40;
		assert(bytes * 1000 <= static_cast<int>(ms - 1000 + 75) * 7560);
	}
	assert(bytes >= 5 * 7500);

	// A relay can send more than 100 controls between heartbeats. Keep
	// the 64-fragment safety cutoff even with one lost ACK and an RTT
	// of 100 ms. A burst of copies must not cause an ACK storm.
	// After a long gap, the two peers' repair requests can prompt a
	// new batch on every incoming fragment. Bound that feedback.
	C4DatagramRepair repair;
	assert(repair.Limit(20, 2) == 10);
	assert(repair.Limit(20, 200) == 5);
	repair.Sent(20, 1, 200);
	assert(repair.Limit(22, 200) == 5); // sparse loss
	repair.Sent(23, 5, 200);
	assert(repair.Limit(23, 195) == 0);
	assert(repair.Limit(35, 185) == 0);
	assert(repair.Limit(35, 4) == 10); // never delay a new small gap
	assert(repair.Limit(82, 200) == 0);
	assert(repair.Limit(83, 200) == 5);
	repair.Sent(UINT32_MAX - 20, 5, 180);
	assert(repair.Limit(37, 175) == 0);
	assert(repair.Limit(39, 175) == 5);
	repair = {};
	assert(repair.Limit(4, 70) == 5);
	repair.Sent(4, 5, 70);
	assert(repair.CanProtectReturn());
	repair.Delivered(3);
	assert(!repair.CanProtectReturn());
	repair.Retry();
	assert(repair.Limit(6, 70) == 5);
	assert(!repair.CanProtectReturn());
	repair.Delivered(1);
	assert(repair.CanProtectReturn());
	repair.Delivered(2);
	repair = {};
	assert(repair.CanProtectReturn());

	C4DatagramAck ack;
	ack.Sent(1000, 300);
	assert(!ack.DueOnDuplicate(1199, 350));
	assert(!ack.DueOnDuplicate(1400, 323));
	assert(ack.DueOnDuplicate(1400, 324));
	ack.Sent(1400, 324);
	assert(!ack.DueOnDuplicate(1400, 324));
	assert(!ack.DueOnDuplicate(2400, 324));
	int ackCount = 0;
	ack.Sent(1000, 0);
	for (unsigned i = 1; i <= 108; ++i)
	{
		const auto at = 1000 + ((i - 1) / 3 + 1) * 28;
		if (!ack.DueOnDuplicate(at, i)) continue;
		ack.Sent(at, i);
		assert(i % 24 == 0);
		if (++ackCount == 2) assert(i + 4 * 3 < 64);
	}
	assert(ackCount == 4);
	ack.Sent(std::numeric_limits<std::uint32_t>::max() - 150, 100);
	assert(!ack.DueOnDuplicate(40, 124));
	assert(ack.DueOnDuplicate(50, 124));

	// A deadline near the 32-bit timer rollover also works.
	now = std::numeric_limits<std::uint32_t>::max() - 3;
	backup.OnLoss(now);
	assert(backup.Schedule(now, 0, 24, 1));
	assert(!backup.Due(now));
	assert(backup.Due(8));
	assert(backup.Take() == 0);

	// A second presentation may use idle time. It cannot displace the
	// next simulation tick or stack up when the renderer is slow.
	C4PresentationClock display;
	display.Observe(3, 28);
	assert(display.Arm(100, 101, 28));
	assert(display.Wait(104) == 10);
	assert(display.Wait(115) == 0);
	assert(display.Consume(115));
	assert(display.Wait(116) == -1);
	assert(!display.Consume(117));
	assert(display.Arm(128, 128, 28));
	assert(!display.Consume(151));
	assert(display.Arm(156, 156, 28));
	display.Observe(16, 28);
	assert(!display.Consume(171));
	assert(!display.Arm(184, 184, 28));
	// One transient delay skips a draw. Repeatedly exceeding the budget
	// backs off for longer to keep the game responsive.
	display.Observe(4, 28);
	assert(display.Arm(212, 212, 28));
	display.Observe(15, 28);
	for (int i = 0; i < 10; ++i) display.Observe(4, 28);
	assert(!display.Arm(500, 500, 28));
	for (int i = 0; i < 40; ++i) display.Observe(4, 28);
	assert(display.Arm(now, now + 1, 28));
	assert(display.Wait(now + 3) == 11);
	assert(display.Consume(now + 14));
	assert(!display.Arm(200, 214, 28));

	// Integer pixel artwork stays on the pixel grid. Preserve one-pixel
	// motion and snap large jumps without smearing teleports across terrain.
	assert(C4PresentationClock::HalfMotion(1) == 0);
	assert(C4PresentationClock::HalfMotion(-3) == -1);
	assert(C4PresentationClock::HalfMotion(4) == 2);
	assert(C4PresentationClock::HalfMotion(200) == 0);
	const auto [dx, dy] = C4PresentationClock::MotionOffset(6, -4, 201, 201);
	assert(dx == -3 && dy == 2);
	// A resting object can wake to check gravity ten frames after it
	// stopped. Its previous displacement must no longer move the sprite.
	const auto [oldX, oldY] = C4PresentationClock::MotionOffset(6, -4, 201, 210);
	assert(oldX == 0 && oldY == 0);
	// Never interpolate the world into an area outside the landscape
	// when the camera crosses a border.
	assert(C4PresentationClock::CameraPosition(10, 16, 20) == 13);
	assert(C4PresentationClock::CameraPosition(-6, 2, 20) == 2);
	assert(C4PresentationClock::CameraPosition(23, 18, 20) == 18);
	assert(C4PresentationClock::CameraPosition(18, 22, 20) == 22);

	// Report advancing simulation steps and completed draws separately.
	// Repeated waits for the same step count only once.
	C4NetworkFrameStats live;
	assert(live.Measure(28).steps == 0);
	now = std::numeric_limits<std::uint32_t>::max() - 150;
	live.Advance(now);
	for (int i = 0; i < 180; ++i)
	{
		live.Draw();
		live.Draw();
		if (!i) { live.Wait(); live.Wait(); }
		if (!i) { live.Assist(); live.Assist(); }
		live.Advance(now += i ? 28 : 91);
	}
	const auto window = live.Measure(28);
	assert(window.steps == 180 && window.maxMs == 91 && window.p99Ms == 28);
	assert(window.waits == 1 && window.hitches == 1 && window.hitchesWithWait == 1);
	assert(window.hitchExcessMs == 91 - 28);
	assert(window.assisted == 1);
	assert(window.stepsPerSecond > 35 && window.stepsPerSecond < 35.5);
	assert(window.drawsPerSecond == 2 * window.stepsPerSecond);
	live.Advance(now += 28);
	assert(live.Measure(28).maxMs == 28 && live.Measure(28).hitches == 0);
	assert(live.Measure(28).waits == 0 && live.Measure(16).hitches == 180);
	assert(live.Measure(16).hitchesWithWait == 0);
	assert(live.Measure(28).hitchExcessMs == 0);
	assert(live.Measure(28).assisted == 0);
	assert(live.Measure(16).hitchExcessMs == 180 * (28 - 16));
	// Exactly 1.5 steps is still within budget. A longer step can have
	// no control wait at all, even if a different step was blocked.
	live.Wait();
	live.Advance(now += 42);
	live.Advance(now += 43);
	const auto mixed = live.Measure(28);
	assert(mixed.waits == 1 && mixed.hitches == 1 && mixed.hitchesWithWait == 0);
	assert(mixed.hitchExcessMs == 43 - 28);
}

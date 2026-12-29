/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#pragma once

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <optional>

// A decentralized tick waits for every active peer. Include only real
// connections. A tunneled control is forwarded via the host.
struct C4ControlPaths
{
	int slowestPing{-1}, hostPing{-1};
	bool tunneled{false};

	void Add(int ping, bool viaHost = false)
	{
		// During a replay, pongs on the unused direct connection can
		// still be queued behind several seconds of missing input.
		if (viaHost) tunneled = true;
		else slowestPing = std::max(slowestPing, ping);
	}
	int Transit(bool centralClient) const
	{
		if (centralClient) return hostPing;
		const int direct = slowestPing < 0 ? -1 : slowestPing / 2 + slowestPing % 2;
		return tunneled ? std::max(direct, hostPing) : direct;
	}
};

// Give the direct UDP connection time to repair an ordinary loss.
// Bound both emergency requests and how long a host sends extra controls.
class C4ControlRelay
{
public:
	bool CanRequest(std::uint32_t now, std::uint32_t waited, int transitMs, std::int32_t echoedTick = -1,
	                int peerPingMs = -1) const
	{
		// Allow two round trips to repair the missing input. The
		// slowest link in the match may have delivered its own input.
		int roundTrip = 2 * transitMs;
		if (peerPingMs >= 0) roundTrip = std::min(roundTrip, peerPingMs);
		const auto delay = static_cast<std::uint32_t>(std::clamp(2 * roundTrip, 150, 1000));
		// If the first reply could only supply part of a turn, allow
		// one earlier retry. A complete reply may still be in flight
		// on a slow server connection if we have heard nothing.
		const bool partial = echoedTick >= 0 && echoedTick == firstRequest;
		return waited >= delay && (!start || now - *start >= (partial ? delay : 1000));
	}

	bool ShouldRenew(std::uint32_t now) const
	{
		return start && now - *start >= Duration - 1000 && now - *start < Duration;
	}

	// The initial replay can only fill a gap if the host has this tick.
	// Later renewals name a recent send, possibly ahead of the host.
	bool OnRequest(std::uint32_t now, bool complete)
	{
		if (!complete && !Active(now)) return false;
		Start(now);
		return true;
	}

	void Start(std::uint32_t now, std::int32_t requestedTick = -1)
	{
		start = now;
		firstRequest = requestedTick;
	}
	bool Active(std::uint32_t now)
	{
		if (start && now - *start >= Duration) start.reset();
		return start.has_value();
	}

private:
	static constexpr std::uint32_t Duration = 2500;
	std::optional<std::uint32_t> start;
	std::int32_t firstRequest{-1};
};

// Local input scheduling only. All peers still execute the entire, ordered
// control for a tick. The clock never enters the deterministic simulation.
class C4ControlTiming
{
public:
	static constexpr int MaxPreSend = 15;
	static constexpr int OverflowLimit = 3;
	// Non-playing servers can queue their own turns early when the
	// players exchange controls directly. Never extend a shared relay.
	enum class Server { None, Direct, DirectPair };

	int PreSend() const { return preSend; }
	int AverageUs() const { return std::max(0, averageUs); }

	// The non-playing server can run a little behind both players if
	// its own controls arrive early. Spend at most one more step of
	// that headroom per half second. Restore the full budget when the
	// server needs us to catch up or the player route changes.
	int GuestTransit(int transit, int player, int serverEarlyMs, int frameMs)
	{
		if (player < 0 || player + frameMs / 2 > transit || serverEarlyMs < frameMs)
		{
			// A late server packet can hold up the pong on the same
			// route. Leave that sample to the normal jitter filter.
			if (serverSteps && player < 0)
			{
				// Restore the borrowed steps before capping the rise on
				// a switch to the two-leg route through the server.
				if (averageUs >= 0)
					averageUs = std::min(MaxTransitMs * 1000, averageUs + serverSteps * frameMs * 1000);
				ChangeRoute();
			}
			serverSteps = serverStableMs = guestAdvanceMs = 0;
		}
		else if (player + frameMs > transit || serverEarlyMs < 3 * frameMs)
			serverStableMs = 0;
		else if ((serverStableMs += frameMs) >= 500)
		{
			serverSteps = std::min(serverSteps + 1, 3);
			serverStableMs = 0;
		}
		return std::max(player, transit - serverSteps * frameMs);
	}

	// Only spend slack from a stable, known path. Leave room for
	// jitter and timer overhead. Never schedule a send later than
	// the middle of the step.
	int InputDelayMs(int frameMs) const
	{
		if (cleanMs < 500 || lastInterval != frameMs) return 0;
		// With uniform one-way jitter of +/- J, the expected absolute
		// spacing error of consecutive controls is 2J/3.
		const int travelMs = (AverageUs() + 3 * jitterUs / 2 + 999) / 1000;
		const int slack = preSend * frameMs - travelMs;
		int available = slack - DispatchMs;
		// The first quarter of a step is clear of the scheduled
		// midpoint draw. Keep three ms for the event loop, and the
		// full margin for single-step sends and later deadlines.
		if (preSend > 1)
			available = std::max(available, std::min(frameMs / 4, slack - 3));
		return available >= 4 ? std::min(frameMs / 2, available) : 0;
	}

	bool ArmInput(std::uint32_t start, std::uint32_t now, int frameMs)
	{
		const auto delay = static_cast<std::uint32_t>(InputDelayMs(frameMs));
		if (now - start >= delay) return false;
		inputDeadline = start + delay;
		return true;
	}

	int InputWait(std::uint32_t now) const
	{
		return inputDeadline ? std::max(0, static_cast<std::int32_t>(*inputDeadline - now)) : -1;
	}

	bool ConsumeInput(std::uint32_t now)
	{
		if (InputWait(now) != 0) return false;
		if (now - *inputDeadline > DispatchMs) cleanMs = 0;
		inputDeadline.reset();
		return true;
	}

	void CancelInput()
	{
		if (inputDeadline) cleanMs = 0;
		inputDeadline.reset();
	}

	bool Overflow(int readyAhead, int controlRate) const
	{
		return readyAhead >= OverflowLimit && readyAhead > preSend / controlRate;
	}

	void ChangeRoute()
	{
		// Prime the next sample without treating the handover itself
		// as ordinary jitter. Keep the cap on increases below.
		cleanMs = stableMs = lastInterval = 0;
	}

	// The host can run out of inputs while a reply is in flight.
	// Send at most one more turn each time we check for a reply.
	void PrepareRelay(int ping, int frameMs, bool pair = false)
	{
		if (ping < 0 || preSend >= MaxPreSend) return;
		// A full relay trip can take twice the direct transit time.
		// A two-step send window can run out before the reply.
		// In a group, sending earlier can split one wait into two
		// for the other players. Keep the longer threshold there.
		if (!serverSteps && (lastInterval || ping <= (pair ? 2 : 3) * frameMs)) return;
		const int direct = AverageUs() / 1000;
		const int cap = serverSteps ? direct + (serverSteps + 2) * frameMs : 2 * direct;
		if (std::min(ping, cap) + DispatchMs > preSend * frameMs)
		{
			if (!serverSteps && !directLead) directLead = preSend;
			++preSend;
		}
	}

	// A host replay can outlast the outage while ordered UDP drains
	// old controls. Start measuring recovery from the last use of help.
	void HostReplay() { sinceReplayMs = 0; }

	bool TakeCatchUp(int frameMs, int earlyMs, Server server = Server::None)
	{
		// The longer path to the host can leave one guest several
		// steps behind. Recover at most the time we are taking out
		// of its input queue, one millisecond at a time. Stop while
		// there is still a full step and a half to spare.
		if (guestAdvanceMs < serverSteps * frameMs && preSend > 1 && earlyMs >= frameMs + frameMs / 2)
		{
			++guestAdvanceMs;
			return true;
		}
		// After a delayed repair, both guests may be feeding a
		// non-playing host many steps ahead. Recover slowly until
		// their packets are less than two steps early again.
		if (server == Server::DirectPair && serverMs >= 500 && earlyMs >= 2 * frameMs) return true;
		return sinceReplayMs >= DirectMs && sinceReplayMs < 900 && preSend > 1 && earlyMs >= frameMs;
	}

	void Update(int transitMs, std::uint32_t readyAt, bool late, int frameMs, int controlRate,
	            int targetFPS = 0, Server server = Server::None)
	{
		const int intervalMs = frameMs * controlRate;
		const bool replay = directLead && sinceReplayMs == 0 && !targetFPS && controlRate == 1;
		// Other guests can wait on the same player without losing
		// their connection. If the direct input wins, let the extra
		// turns drain and keep scheduling keys on the shorter path.
		if (directLead && !replay) preSend = directLead;
		directLead = 0;
		const bool returning = sinceReplayMs >= DirectMs && sinceReplayMs < RecoveryMs;
		sinceReplayMs = std::min(RecoveryMs, sinceReplayMs + intervalMs);
		const int previousLead = preSend;
		// Once measured, a connection always has a ping. Losing that
		// sample means a different path is taking over. Keep the existing
		// lead and allow one extra step on a miss until its first reply.
		if (transitMs < 0 && averageUs >= 0)
		{
			if (late && !routeCushion)
			{
				preSend = std::min(preSend + 1, MaxPreSend);
				routeCushion = true;
			}
			ChangeRoute();
			return;
		}
		// Prime immediately, then smooth over roughly two seconds of game
		// time. A missing ping (-1) and a valid zero-ms LAN reply differ.
		if (transitMs >= 0)
		{
			const int sample = std::min(transitMs, MaxTransitMs) * 1000;
			if (averageUs < 0)
				averageUs = sample;
			else if (!lastInterval)
			{
				// Normally cap the rise at two steps. A replay can
				// confirm a longer trip with turns already in flight.
				// Dropping those too soon can stall the host again.
				const int inFlight = replay ? std::min(2 * averageUs, (preSend - 1) * frameMs * 1000) : 0;
				averageUs = std::min(sample, std::max(averageUs + 2 * frameMs * 1000, inFlight));
				routeCushion = false;
			}
			else
			{
				// A pong stuck behind a lost packet can be hundreds of ms
				// late. Limit how far one such sample can push the estimate.
				// Old pongs can take seconds to drain when a direct
				// route returns. Keep responding to real deadline misses.
				const bool stale = returning && !late && sample > averageUs + frameMs * 1000;
				const int delta = stale ? 0 : std::min(sample - averageUs, frameMs * 1000);
				const bool faster = returning || (serverSteps && delta < -frameMs * 250);
				const int smoothingMs = faster ? 250 : delta < -frameMs * 1000 ? 500 : 2000;
				averageUs += static_cast<int>(std::int64_t{delta} * intervalMs / (smoothingMs + intervalMs));
			}
		}

		// Estimate jitter from controls (far more frequent than pings).
		// Bound a single disruption's influence, including retransmissions.
		bool pairedStalls = false;
		if (lastInterval == intervalMs)
		{
			const auto spacing = readyAt - lastReady;
			const auto error = std::abs(std::int64_t{spacing} - intervalMs);
			jitterUs += (static_cast<int>(std::min<std::int64_t>(error, frameMs)) * 1000 - jitterUs) / 16;
			// A long pause often holds up the ping on the very same stream.
			// Require more evidence before treating this as a route change.
			const int penalty = error > 3 * frameMs ? 1 : 5;
			missScore = std::clamp(missScore + (late ? penalty : -1), 0, 20);
			// A step up in transit time can make several controls arrive
			// more than one frame late before the next ping comes back.
			if (late && spacing > static_cast<std::uint32_t>(intervalMs + frameMs) && error <= 3 * frameMs)
			{
				pairedStalls = stallMemoryMs > 0;
				stallMemoryMs = pairedStalls ? 0 : 350;
			}
			else
				stallMemoryMs = std::max(0, stallMemoryMs - intervalMs);
		}
		else
			missScore = jitterUs = stallMemoryMs = 0;
		lastReady = readyAt;
		lastInterval = intervalMs;

		// If deadlines and ping agree on a step change in the route, we
		// can move faster than the normal smoothing allows.
		if (missScore >= 10 && transitMs > AverageUs() / 1000 + frameMs)
		{
			averageUs = std::min(std::min(transitMs, MaxTransitMs) * 1000, AverageUs() + 2 * frameMs * 1000);
			missScore = 0;
			pairedStalls = false;
		}

		// A repeated miss may also mean an asymmetric route or a phase
		// difference between the games. Keep a single extra frame for
		// small misses, two for repeated stalls, without adding jitter twice.
		const int frameUs = targetFPS > 0 ? std::max(1, 1000000 / targetFPS) : frameMs * 1000;
		const int correction = pairedStalls ? 2 * frameUs : missScore >= 10 ? frameUs : 2000;
		const int marginUs = std::max(jitterUs - 1000, correction);
		const int budgetUs = AverageUs() + marginUs;
		int target = std::clamp((budgetUs + frameUs - 1) / frameUs, 1, MaxPreSend);
		if (server != Server::None && !targetFPS && controlRate == 1 && AverageUs() > frameUs / 2)
		{
			// A non-playing host has no player input to hold back. Give
			// its own stream time for the next control to expose a loss,
			// reordering and a round-trip repair. Bound the extra delay
			// for administrative commands that also use this queue.
			const int repairUs = 3 * AverageUs() + 2 * frameUs;
			// Ramp up gradually. Two guests running ahead of the
			// host can consume several steps of this repair budget.
			const int maxExtraSteps = server == Server::DirectPair ? 8 : 4;
			serverMs = std::min(maxExtraSteps * 125, serverMs + intervalMs);
			const int limit = std::min(target + serverMs / 125, MaxPreSend);
			target = std::clamp((repairUs + frameUs - 1) / frameUs, target, limit);
		}
		else
			serverMs = 0;
		if (target > preSend)
		{
			preSend = target;
			missScore = stableMs = 0;
		}
		else if (target < preSend && !late && budgetUs + 2000 <= (preSend - 1) * frameUs)
		{
			// Dropping a frame delays the next send. Shed excess quickly,
			// but require sustained room before removing the final cushion.
			stableMs += intervalMs;
			const bool spare = budgetUs + frameUs / 3 <= (preSend - 1) * frameUs;
			const int settleMs = preSend > target + 1 ? 300 : (returning || serverSteps) && spare ? 500 : 4000;
			if (stableMs >= settleMs)
			{
				--preSend;
				stableMs = 0;
			}
		}
		else
			stableMs = 0;

		if (late || transitMs < 0 || controlRate != 1 || previousLead != preSend)
			cleanMs = 0;
		else
			cleanMs = std::min(cleanMs + intervalMs, 500);
	}

private:
	static constexpr int MaxTransitMs = 15000;
	static constexpr int DispatchMs = 5;
	static constexpr int DirectMs = 150, RecoveryMs = 3500;
	int sinceReplayMs{RecoveryMs};
	std::optional<std::uint32_t> inputDeadline;
	int preSend{1}, averageUs{-1}, jitterUs{0};
	int cleanMs{0};
	int serverSteps{0}, serverStableMs{0}, guestAdvanceMs{0};
	int serverMs{0};
	int directLead{0};
	bool routeCushion{false};
	int lastInterval{0}, missScore{0}, stableMs{0}, stallMemoryMs{0};
	std::uint32_t lastReady{0};
};

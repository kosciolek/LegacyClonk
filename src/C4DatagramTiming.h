/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <optional>

// Timers are armed while sending and observed by the socket scheduler.
// Time is in wrapping milliseconds, with zero reserved for "disarmed".
class C4DatagramTimer
{
public:
	bool Arm(std::uint32_t now, std::uint32_t delay)
	{
		const auto when = now + delay;
		return deadline.exchange(when ? when : 1) == 0;
	}

	void Cancel() { deadline = 0; }
	std::uint32_t Deadline() const { return deadline.load(); }
	bool Due(std::uint32_t now) const
	{
		const auto when = Deadline();
		return when && static_cast<std::int32_t>(when - now) <= 0;
	}

private:
	std::atomic<std::uint32_t> deadline{0};
};

// After a long outage, the first requests can trigger a chain of
// replies and more requests in both directions. Keep room for live
// controls while catching up. Do not pace isolated holes or retries.
class C4DatagramRepair
{
public:
	static constexpr unsigned MaxAsk = 10;
	static constexpr unsigned SmallGap = 3;

	void Retry() { last.reset(); }
	void Delivered(std::size_t fragments) { afterBurst = fragments > 1; }
	bool CanProtectReturn() const { return !afterBurst; }

	unsigned Limit(std::uint32_t now, std::uint32_t behind) const
	{
		if (behind <= 2 * MaxAsk) return MaxAsk;
		return last && now - *last < 60 ? 0 : Batch;
	}

	void Sent(std::uint32_t now, unsigned count, std::uint32_t behind)
	{
		if (behind > 2 * MaxAsk && count == Batch) last = now;
	}

private:
	static constexpr unsigned Batch = 5;
	std::optional<std::uint32_t> last;
	bool afterBurst{false};
};

// Only acknowledge early when repeated packets are arriving. At three
// controls per step two batches plus a 100 ms round trip still fit below
// the sender's 64-fragment cutoff, even if an ACK was lost.
class C4DatagramAck
{
public:
	void Sent(std::uint32_t now, std::uint32_t next)
	{
		lastSent = now;
		acknowledged = next;
	}

	bool DueOnDuplicate(std::uint32_t now, std::uint32_t next) const
	{
		return next - acknowledged >= 24 && now - lastSent >= 200;
	}

private:
	std::uint32_t lastSent{0}, acknowledged{0};
};

// After a confirmed gap, protect small, ordered UDP packets against another
// short loss. A second copy has the original sequence number and therefore
// cannot deliver the command twice. No allocations or new packet formats.
class C4DatagramBackup
{
public:
	// All mutations are under the peer's outgoing lock. Only the deadline
	// needs to be visible to the socket scheduler without taking that lock.

	struct Delivery
	{
		std::optional<std::uint32_t> sent;
		bool requested{false};
	};

	void OnRequest(std::uint32_t now, Delivery &copy)
	{
		// A request can beat a healthy copy on a busy forwarding host.
		// Count only a second request, at most once per copied packet.
		if (!copy.sent) return;
		if (!copy.requested)
		{
			copy.requested = true;
			return;
		}
		// Exclude quick rechecks and the backlog after a long outage.
		const auto age = now - *copy.sent;
		copy.sent.reset();
		if (age < 190 || age > 1000 || (reduction && now - lastCut < 500)) return;
		// Two separate incidents suggest that copies are competing
		// with originals. Start by halving optional traffic.
		if (!firstRetry || now - *firstRetry > 4000) firstRetry = now;
		else if (now - *firstRetry >= 40)
		{
			firstRetry.reset();
			lastCut = now;
			reduction = reduction ? std::min(reduction + 1, 4u) : 2;
			count = 0;
			timer.Cancel();
		}
	}

	// A burst of fragments can also lose a control and a ping in the
	// same queue. Remember that gap across separate repair requests.
	// Always send the repairs, but avoid starting a stream of copies.
	void MarkBurstEnd(std::uint32_t next)
	{
		afterBurst = next;
		burstGuard = 0;
	}
	void OnRepair(std::uint32_t now, std::uint32_t number, unsigned requested, std::size_t fragments)
	{
		if (afterBurst)
		{
			const auto offset = number - *afterBurst;
			constexpr auto gap = C4DatagramRepair::SmallGap;
			// Several losses including the very next packet suggest
			// a full queue. The next turns and a ping can be lost
			// behind the same repairs. Cover one request's worth
			// of packets and keep retries from shortening the guard.
			if (offset == 0 && requested > 1) burstGuard = C4DatagramRepair::MaxAsk;
			else if (!burstGuard && offset < gap && (offset == 0 || requested > 1)) burstGuard = gap;
			if (offset < burstGuard) return;
		}
		if (requested <= C4DatagramRepair::SmallGap && fragments == 1) OnLoss(now);
	}

	void OnLoss(std::uint32_t now)
	{
		// Successful copies hide loss from the sender. A request just
		// after they stop is evidence the link still needs protection.
		// Group requests during one short outage into a single episode.
		if (!window || now - lastLoss >= window + History)
			window = Initial;
		else if (now - lastLoss >= 500)
			window = 60000;
		lastLoss = now;
	}

	bool Schedule(std::uint32_t now, std::uint32_t number, std::size_t size, std::uint32_t outstanding)
	{
		if (!window) return false;
		if (now - lastLoss >= window + History) window = 0;
		if (now - lastLoss >= window || size > MaxPayload || outstanding > 64 || count == queue.size())
			return false;
		if (reduction)
		{
			// Drain first, then rotate skipped slots across senders on
			// a relay. Never reduce originals or requested repairs.
			if (now - lastCut >= 30000) reduction = 0;
			else if (now - lastCut < 500 || (number + number / 4) % 4 < reduction) return false;
		}
		// A host forwarding controls sends several tiny packets per step.
		// Charge for bytes on the wire, keeping the previous budget of
		// 40 maximum-sized copies per second. Credit is in 1/1000 bytes.
		credit = std::min(MaxCredit, credit + std::min(BurstMs, now - lastRefill) * BytesPerSecond);
		lastRefill = now;
		const auto cost = (static_cast<std::uint32_t>(size) + Overhead) * 1000;
		if (credit < cost) return false;
		credit -= cost;
		queue[count++] = {number, now};
		if (count == 1) timer.Arm(now, Delay);
		return true;
	}

	std::uint32_t Deadline() const { return timer.Deadline(); }
	bool Due(std::uint32_t now) const { return timer.Due(now); }

	std::uint32_t Take()
	{
		const auto first = queue[0].number;
		for (unsigned i = 1; i < count; ++i) queue[i - 1] = queue[i];
		if (--count) timer.Arm(queue[0].sent, Delay);
		else timer.Cancel();
		return first;
	}

private:
	static constexpr std::uint32_t Initial = 8000, History = 8000;
	static constexpr std::uint32_t MaxPayload = 128, Overhead = 40 + 8 + 13; // IPv6, UDP, DataPacketHdr
	static constexpr std::uint32_t BytesPerSecond = 40 * (MaxPayload + Overhead);
	static constexpr std::uint32_t BurstMs = 75, MaxCredit = BurstMs * BytesPerSecond, Delay = 10;
	std::uint32_t window{0}, lastLoss{0}, lastRefill{0}, credit{MaxCredit};
	std::optional<std::uint32_t> afterBurst;
	unsigned burstGuard{0};
	std::optional<std::uint32_t> firstRetry;
	std::uint32_t lastCut{0};
	unsigned reduction{0};
	struct Copy { std::uint32_t number, sent; };
	std::array<Copy, 6> queue{};
	unsigned count{0};
	C4DatagramTimer timer;
};

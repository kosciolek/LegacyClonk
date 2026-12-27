/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#pragma once

#include <algorithm>
#include <cstdint>
#include <utility>

enum class C4RenderPhase { Normal, Midpoint, Final };

// One optional presentation during idle time between simulation ticks. The
// OS timer used for the simulation keeps its normal cadence throughout.
class C4PresentationClock
{
public:
	bool Arm(std::uint32_t start, std::uint32_t now, std::uint32_t frameMs)
	{
		Cancel();
		if (cooldown || frameMs < 20 || now - start > frameMs / 4) return false;
		tickStart = start;
		period = frameMs;
		return true;
	}

	void Cancel() { period = 0; }

	int Wait(std::uint32_t now) const
	{
		if (!period) return -1;
		const auto elapsed = now - tickStart;
		return elapsed >= period / 2 ? 0 : static_cast<int>(period / 2 - elapsed);
	}

	bool Consume(std::uint32_t now)
	{
		const auto frameMs = std::exchange(period, 0u);
		const auto elapsed = now - tickStart;
		return frameMs && elapsed >= frameMs / 2 && elapsed <= 2 * frameMs / 3;
	}

	void Observe(std::uint32_t costMs, std::uint32_t frameMs)
	{
		// One expensive frame may be transient. If it happens again
		// within the next few draws, leave the GPU alone for a second.
		if (costMs > frameMs / 3)
		{
			Cancel();
			cooldown = recentOverrun ? 1000 / std::max(1u, frameMs) : 1;
			recentOverrun = 8;
		}
		else
		{
			if (cooldown) --cooldown;
			if (recentOverrun) --recentOverrun;
		}
	}

	static int HalfMotion(int delta)
	{
		return delta >= -12 && delta <= 12 ? delta / 2 : 0;
	}

	static std::pair<int, int> MotionOffset(int dx, int dy, int movementFrame, int currentFrame)
	{
		if (movementFrame != currentFrame) return {};
		return {-HalfMotion(dx), -HalfMotion(dy)};
	}

	static int CameraPosition(int previous, int current, int lastOrigin)
	{
		// Border clipping belongs to the current viewport. Do not pan
		// into a border that used to be visible on the previous tick.
		if (previous < 0 || current < 0 || previous > lastOrigin || current > lastOrigin) return current;
		return current - HalfMotion(current - previous);
	}

private:
	std::uint32_t tickStart{0}, period{0}, cooldown{1}, recentOverrun{0};
};

/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#pragma once

#include <algorithm>
#include <array>
#include <cstdint>

// Main-thread diagnostics for /chart timing. Keeping these samples separate
// from the input scheduler prevents a slow draw from inflating input delay.
class C4NetworkFrameStats
{
public:
	struct Summary
	{
		unsigned steps{}, waits{}, hitches{}, hitchesWithWait{}, assisted{};
		std::uint32_t p99Ms{}, maxMs{};
		std::uint64_t hitchExcessMs{};
		double stepsPerSecond{}, drawsPerSecond{};
	};

	void Wait() { pending.waited = true; }
	void Assist() { pending.assisted = true; }
	void Draw() { ++pending.draws; }

	void Advance(std::uint32_t now)
	{
		if (started)
		{
			pending.gap = now - last;
			history[next] = pending;
			next = (next + 1) % Capacity;
			if (count < Capacity) ++count;
		}
		pending = {};
		started = true;
		last = now;
	}

	Summary Measure(unsigned frameMs) const
	{
		Summary result;
		if (!count) return result;
		std::array<std::uint32_t, Capacity> gaps;
		std::uint64_t total = 0, draws = 0;
		result.steps = count;
		for (unsigned i = 0; i < count; ++i)
		{
			const auto &step = history[i];
			gaps[i] = step.gap;
			total += step.gap;
			draws += step.draws;
			result.waits += step.waited;
			result.assisted += step.assisted;
			if (2ull * step.gap > 3ull * frameMs)
			{
				++result.hitches;
				result.hitchesWithWait += step.waited;
				result.hitchExcessMs += step.gap - frameMs;
			}
		}
		if (total)
		{
			result.stepsPerSecond = count * 1000.0 / total;
			result.drawsPerSecond = draws * 1000.0 / total;
		}
		// Sort only on demand.
		std::sort(gaps.begin(), gaps.begin() + count);
		result.p99Ms = gaps[(count * 99 - 1) / 100];
		result.maxMs = gaps[count - 1];
		return result;
	}

private:
	static constexpr unsigned Capacity = 180;
	struct Step
	{
		std::uint32_t gap{};
		unsigned draws{};
		bool waited{}, assisted{};
	};
	std::array<Step, Capacity> history{};
	Step pending;
	unsigned next{}, count{};
	std::uint32_t last{};
	bool started{};
};

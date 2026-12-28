/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#pragma once

#include "C4ControlTiming.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>

// Main-thread observations only. Keep the interface numerical so the file
// never needs a name, network address, control payload or chat message.
class C4NetworkTimingLog
{
public:
	static constexpr auto FileName = "NetworkTiming.log";
	C4NetworkTimingLog(const std::string &path, std::uint32_t now, int localID, std::size_t fileBytes = 10'000'000);
	~C4NetworkTimingLog();
	bool Failed() const;

	void Reset();
	void Wait() { pending.waited = true; }
	void Draw(std::uint32_t now);
	void Queued(std::uint32_t now);
	void Sent(std::uint32_t now, int tick);
	void Ready(int tick, std::uint32_t expected, std::uint32_t ready, std::uint32_t now,
	           int transit, int lastClient, bool assisted);
	void Step(std::uint32_t start, std::uint32_t end, int frame, unsigned period, int rate, int mode, int lead);
	void Link(std::uint32_t now, int frame, int peer, char route, int ping, int requests, int in, int out);
	void Pulse(std::uint32_t now, int frame, bool running);
	void Mark(std::uint32_t now, int frame);
	void Request(std::uint32_t now, int frame, int tick, int missingPeer);

private:
	struct Output;
	std::unique_ptr<Output> output;
	const std::uint32_t session, origin;
	const int local;

	struct Input
	{
		int tick{-1};
		std::uint32_t queued{}, sent{};
	};
	std::array<Input, C4ControlTiming::MaxPreSend + 1> inputs{};
	std::optional<std::uint32_t> queued, lastStep, lastDraw;
	struct StepInfo
	{
		unsigned draws{};
		std::uint32_t drawGap{}, resume{};
		int tick{-1}, offset{}, transit{-1}, last{-1}, queueMs{-1}, inputMs{-1};
		bool waited{}, assisted{};
	} pending;
};

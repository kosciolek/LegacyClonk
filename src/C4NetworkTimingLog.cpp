/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#include "C4NetworkTimingLog.h"

#include <spdlog/async.h>
#include <spdlog/sinks/rotating_file_sink.h>

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <random>
#include <stdexcept>

#ifdef _WIN32
#include <share.h>
#else
#include <sys/file.h>
#endif

struct C4NetworkTimingLog::Output
{
	// Hold a separate lock across renames. Two games sharing one profile
	// must not race each other when rotating the same five files.
	std::unique_ptr<std::FILE, decltype(&std::fclose)> lock{nullptr, &std::fclose};
	std::atomic<bool> failed{false};
	// Destruction drains the queue before releasing the error flag and lock.
	std::shared_ptr<spdlog::details::thread_pool> pool;
	std::shared_ptr<spdlog::async_logger> log;

	Output(const std::string &path, std::size_t fileBytes)
	{
		const auto lockName = path + ".lock";
#ifdef _WIN32
		lock.reset(_fsopen(lockName.c_str(), "ab", _SH_DENYWR));
		if (!lock)
#else
		lock.reset(std::fopen(lockName.c_str(), "ab"));
		if (!lock || flock(fileno(lock.get()), LOCK_EX | LOCK_NB) != 0)
#endif
			throw std::runtime_error("Cannot lock network timing log");

		auto sink = std::make_shared<spdlog::sinks::rotating_file_sink_mt>(path, fileBytes, 4);
		pool = std::make_shared<spdlog::details::thread_pool>(1024, 1);
		log = std::make_shared<spdlog::async_logger>("timing", sink, pool, spdlog::async_overflow_policy::overrun_oldest);
		log->set_error_handler([this](const std::string &) { failed = true; });
		log->set_pattern("%v");
		log->set_level(spdlog::level::debug);
		// Flush on the worker once per second, at marks and when asking for help.
		// Calling flush() directly can block the simulation.
		log->flush_on(spdlog::level::info);
	}
};

C4NetworkTimingLog::C4NetworkTimingLog(const std::string &path, std::uint32_t now, int localID, std::size_t fileBytes)
	: output{std::make_unique<Output>(path, fileBytes)}, session{std::random_device{}()}, origin{now}, local{localID}
{
}

C4NetworkTimingLog::~C4NetworkTimingLog() = default;

bool C4NetworkTimingLog::Failed() const
{
	return output->failed.load();
}

void C4NetworkTimingLog::Reset()
{
	// Exclude time spent paused or synchronizing from the next interval.
	lastStep.reset();
	lastDraw.reset();
	queued.reset();
	inputs = {};
	pending = {};
}

void C4NetworkTimingLog::Draw(std::uint32_t now)
{
	if (lastDraw) pending.drawGap = std::max(pending.drawGap, now - *lastDraw);
	lastDraw = now;
	++pending.draws;
}

void C4NetworkTimingLog::Queued(std::uint32_t now)
{
	// Record only the oldest local input in each batch.
	if (!queued) queued = now;
}

void C4NetworkTimingLog::Sent(std::uint32_t now, int tick)
{
	if (!queued) return;
	inputs[static_cast<unsigned>(tick) % inputs.size()] = {tick, *queued, now};
	queued.reset();
}

void C4NetworkTimingLog::Ready(int tick, std::uint32_t expected, std::uint32_t ready, std::uint32_t now,
                               int transit, int lastClient, bool assisted)
{
	pending.tick = tick;
	pending.offset = static_cast<std::int32_t>(ready - expected);
	pending.resume = pending.offset > 0 ? now - ready : 0;
	pending.transit = transit;
	pending.last = lastClient;
	pending.assisted = assisted;
	auto &input = inputs[static_cast<unsigned>(tick) % inputs.size()];
	if (input.tick == tick)
	{
		pending.queueMs = static_cast<int>(input.sent - input.queued);
		pending.inputMs = static_cast<int>(now - input.queued);
		input = {};
	}
}

void C4NetworkTimingLog::Step(std::uint32_t start, std::uint32_t end, int frame, unsigned period, int rate, int mode, int lead)
{
	const auto gap = lastStep ? static_cast<std::int64_t>(start - *lastStep) : -1;
	lastStep = start;
	output->log->debug("F1,{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}",
		session, local, start - origin, frame, period, gap, end - start, pending.draws, pending.drawGap,
		rate, mode, lead, pending.tick, int(pending.waited), pending.offset, pending.resume,
		pending.transit, pending.last, int(pending.assisted), pending.queueMs, pending.inputMs);
	pending = {};
}

void C4NetworkTimingLog::Link(std::uint32_t now, int frame, int peer, char route, int ping, int requests, int in, int out)
{
	output->log->debug("L1,{},{},{},{},{},{},{},{},{},{}", session, local, now - origin, frame, peer, route, ping, requests, in, out);
}

void C4NetworkTimingLog::Pulse(std::uint32_t now, int frame, bool running)
{
	output->log->info("P1,{},{},{},{},{},{},{},{}", session, local, now - origin, frame, int(running), int(pending.waited),
		lastStep ? now - *lastStep : 0, output->pool->overrun_counter());
}

void C4NetworkTimingLog::Mark(std::uint32_t now, int frame)
{
	output->log->info("M1,{},{},{},{}", session, local, now - origin, frame);
}

void C4NetworkTimingLog::Request(std::uint32_t now, int frame, int tick, int missingPeer)
{
	output->log->info("R1,{},{},{},{},{},{}", session, local, now - origin, frame, tick, missingPeer);
}

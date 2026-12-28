/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#include "C4NetworkTimingLog.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <cassert>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <limits>
#include <string>
#include <vector>

namespace fs = std::filesystem;

static std::vector<std::string> Rows(const fs::path &path)
{
	std::ifstream input(path);
	std::vector<std::string> result;
	for (std::string line; std::getline(input, line);)
		result.push_back(line);
	return result;
}

int main()
{
	const auto dir = fs::temp_directory_path() / ("lc-timing-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
	assert(fs::create_directory(dir));
	const auto file = dir / "NetworkTiming.log";
	{
		const auto start = std::numeric_limits<std::uint32_t>::max() - 10;
		C4NetworkTimingLog log(file.string(), start, 2);
		// A second process using this profile must not rotate a live file.
		bool refused = false;
		try { C4NetworkTimingLog other(file.string(), start, 3); }
		catch (const std::exception &) { refused = true; }
		assert(refused);

		log.Step(start, start + 3, 10, 28, 1, 0, 2);
		log.Draw(start + 3);
		log.Draw(start + 17);
		log.Queued(start + 9);
		log.Queued(start + 13);
		log.Sent(start + 21, 12);
		log.Wait();
		log.Ready(11, start + 28, start + 49, start + 51, 35, 1, true);
		log.Step(start + 51, start + 57, 11, 28, 1, 0, 2);
		log.Ready(12, start + 79, start + 57, start + 79, 35, 0, false);
		log.Step(start + 79, start + 81, 12, 28, 1, 0, 2);
		log.Wait();
		log.Link(start + 1000, 12, 1, 'u', 70, 2, 5000, 7000);
		log.Pulse(start + 1000, 12, true);
		log.Mark(start + 1001, 12);
		log.Request(start + 1002, 12, 13, 3);
		log.Reset();
		log.Step(start + 7000, start + 7002, 13, 28, 2, 1, 4);
		assert(!log.Failed());
	}
	const auto rows = Rows(file);
	assert(rows.size() == 8);
	assert(rows[0].starts_with("F1,") && rows[0].ends_with(",2,0,10,28,-1,3,0,0,1,0,2,-1,0,0,0,-1,-1,0,-1,-1"));
	assert(rows[1].ends_with(",2,51,11,28,51,6,2,14,1,0,2,11,1,21,2,35,1,1,-1,-1"));
	assert(rows[2].ends_with(",2,79,12,28,28,2,0,0,1,0,2,12,0,-22,0,35,0,0,12,70"));
	assert(rows[3].starts_with("L1,") && rows[3].ends_with(",2,1000,12,1,u,70,2,5000,7000"));
	assert(rows[4].starts_with("P1,") && rows[4].ends_with(",2,1000,12,1,1,921,0"));
	assert(rows[5].starts_with("M1,") && rows[5].ends_with(",2,1001,12"));
	assert(rows[6].starts_with("R1,") && rows[6].ends_with(",2,1002,12,13,3"));
	assert(rows[7].ends_with(",2,7000,13,28,-1,2,0,0,2,1,4,-1,0,0,0,-1,-1,0,-1,-1"));

	// Exercise real file rotation and a restart at a small byte limit.
	const auto rotated = dir / "Rotate.log";
	for (int game = 0; game < 2; ++game)
	{
		C4NetworkTimingLog log(rotated.string(), 0, game, 256);
		for (int i = 0; i < 250; ++i) log.Mark(i, i);
	}
	int files = 0;
	for (const auto &entry : fs::directory_iterator(dir))
		if (entry.path().extension() == ".log" && entry.path() != file)
		{
			++files;
			assert(entry.file_size() <= 256);
		}
	assert(files == 5);
	assert(!Rows(dir / "Rotate.4.log").empty());
	const auto tail = Rows(rotated);
	assert(!tail.empty() && tail.back().ends_with(",1,249,249"));
	fs::remove_all(dir);
}

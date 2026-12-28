/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#pragma once

#include <cstdint>

// Opt-in multiplayer benchmark. Only tests/network/netbench.py sets LC_NET_TEST.
namespace C4NetworkTest
{
	extern const std::uint16_t RelayPort;

	void BeginTick();
	void EndTick(bool drawn);
	void OnReady(std::uint32_t ready, std::int32_t expected, int transit, bool assisted);
	void OnInputSample(bool captured);
	void OnControl(int player, int command);
	void OnTcpControl(int tick);
	void OnRepair(int fragments);
	void OnPresent(int phase);
	void OnObjectDraw(int number, int x, int y, bool blended);
}

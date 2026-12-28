/*
 * LegacyClonk
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 */

#include "C4NetworkTest.h"

#include "C4Application.h"
#include "C4Game.h"
#include "C4Object.h"
#include "C4Player.h"
#include "C4Random.h"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <string_view>
#include <unordered_map>

namespace C4NetworkTest
{
	namespace
	{
		int frameLimit{0};
		int lastInputFrame{-1};
		long long tickStart{0};
		int interpolated{0}, drawNumber{0}, maxMotion{0};
		struct Position { int draw{-2}, x{}, y{}; };
		auto &DrawPositions()
		{
			static std::unordered_map<int, Position> positions;
			return positions;
		}
		constexpr int commands[]{COM_Right, COM_Right_R, COM_Left, COM_Left_R};

		long long Now()
		{
			using namespace std::chrono;
			return duration_cast<microseconds>(steady_clock::now().time_since_epoch()).count();
		}

		// Compare actual fixed-point motion and actions in object order.
		// Exclude local viewport, sound and draw state from this checksum.
		void TraceState()
		{
			std::uint64_t objects = 14695981039346656037ull;
			for (auto link = Game.Objects.First; link; link = link->Next)
			{
				const auto &obj = *link->Obj;
				for (const auto value : {obj.Number, obj.Status, obj.Owner, obj.Energy,
					obj.fix_x.val, obj.fix_y.val, obj.fix_r.val, obj.xdir.val, obj.ydir.val,
					obj.rdir.val, obj.Action.Act, obj.Action.ComDir, obj.Action.Phase})
					objects = (objects ^ static_cast<std::uint32_t>(value)) * 1099511628211ull;
			}
			std::printf("NET,state,%d,%llu,%d,%d,%d,%d\n", Game.FrameCounter,
				static_cast<unsigned long long>(objects), Game.PXS.Count, Game.MassMover.CreatePtr,
				Game.ObjectEnumerationIndex, Game.Objects.Sectors.getShapeSum());
		}

#ifdef USE_SDL_MAINLOOP
		struct KeyInput { int frame, player, index; };

		// SDL timers run on another thread. Only submit to this process's
		// event queue here, leaving all game access to the main thread.
		Uint32 SDLCALL SendKey(Uint32, void *data)
		{
			std::unique_ptr<KeyInput> input{static_cast<KeyInput *>(data)};
			SDL_Event event{};
			const bool down = input->index % 2 == 0;
			event.type = down ? SDL_KEYDOWN : SDL_KEYUP;
			event.key.state = down ? SDL_PRESSED : SDL_RELEASED;
			event.key.keysym.scancode = input->index < 2 ? SDL_SCANCODE_C : SDL_SCANCODE_Z;
			std::printf("NET,key,%lld,%d,%d,%d\n", Now(), input->frame, input->player, commands[input->index]);
			SDL_PushEvent(&event);
			return 0;
		}
#endif
	}

	const std::uint16_t RelayPort = []() -> std::uint16_t
	{
		const auto env = std::getenv("LC_NET_TEST");
		if (!env) return 0;
		const auto end = env + std::string_view{env}.size();
		std::uint16_t port{};
		const auto [next, ec] = std::from_chars(env, end, port);
		if (ec != std::errc{} || next == end || *next != ',') return 0;
		const auto [stop, error] = std::from_chars(next + 1, end, frameLimit);
		if (error != std::errc{} || stop != end || frameLimit <= 0) return 0;
		return port;
	}();

	void BeginTick()
	{
		tickStart = Now();
		// Sample both control and non-control frames.
		const int frame = Game.FrameCounter;
		if (frame == lastInputFrame || frame % 11 != 0 || !Game.Control.isNetwork()) return;
		// A non-playing server still participates in control scheduling.
		if (lastInputFrame < 0)
			std::printf("NET,settings,%d,%d,%u\n", Game.Control.ControlRate,
				Game.Control.Network.GetCtrlMode(), Application.iGameTickDelay);
		lastInputFrame = frame;
		if (const auto player = Game.Players.GetLocalByIndex(0))
		{
			const int index = (frame / 11) % 4;
#ifdef USE_SDL_MAINLOOP
			if (const auto keys = std::getenv("LC_NET_TEST_KEYS"))
			{
				// Stride by five to cover all 27 offsets of a normal 28 ms step.
				const auto period = Application.iGameTickDelay;
				const auto delay = std::string_view{keys} == "sweep" && period > 1
					? 1u + 5u * (frame / 11) % (period - 1) : 12u;
				auto key = new KeyInput{frame, player->Number, index};
				if (!SDL_AddTimer(delay, SendKey, key)) delete key;
				return;
			}
#endif
			const int command = commands[index];
			std::printf("NET,input,%lld,%d,%d,%d\n", tickStart, frame, player->Number, command);
			Game.LocalPlayerControl(player->Number, command);
		}
	}

	void OnReady(std::uint32_t ready, std::int32_t expected, int transit, bool assisted)
	{
		if (expected == -1) return;
		// Record availability once, then only actual uses. An older
		// trace cannot tell us whether the host supplied missing turns.
		if (!Game.FrameCounter || assisted) std::printf("NET,relay,%d,%d\n", Game.FrameCounter, assisted);
		const auto offset = static_cast<std::int32_t>(ready - expected);
		const auto resume = offset > 0 ? static_cast<std::uint32_t>(timeGetTime() - ready) : 0;
		std::printf("NET,deadline,%d,%d,%u,%d\n", Game.FrameCounter, offset, resume, transit);
	}

	void OnInputSample(bool captured)
	{
		// The simulation has advanced once since the start of this tick.
		std::printf("NET,sample,%d,%lld,%d\n", Game.FrameCounter - 1, Now() - tickStart, captured);
	}

	void OnControl(int player, int command)
	{
		std::printf("NET,exec,%lld,%d,%d,%d\n", Now(), Game.FrameCounter, player, command);
	}

	void OnTcpControl(int tick)
	{
		std::printf("NET,tcp,%d\n", tick);
	}

	void OnRepair(int fragments)
	{
		std::printf("NET,repair,%d\n", fragments);
	}

	void OnObjectDraw(int number, int x, int y, bool blended)
	{
		// Compare world-space drawing origins only for objects visible in
		// both draws. Scrolling and new objects should not count as motion.
		auto &last = DrawPositions()[number];
		if (last.draw == drawNumber) return;
		if (last.draw == drawNumber - 1)
			maxMotion = std::max({maxMotion, std::abs(x - last.x), std::abs(y - last.y)});
		last = {drawNumber, x, y};
		if (blended) ++interpolated;
	}

	void OnPresent(int phase)
	{
		const auto time = Now();
		std::printf("NET,present,%lld,%d,%d,%d,%d\n", time, Game.FrameCounter, phase, interpolated, maxMotion);
		// Record exactly what was drawn, including any intermediate
		// position. Unrelated motion can continue while input is delayed.
		if (const auto player = Game.Players.GetLocalByIndex(0); player && player->Cursor)
		{
			const auto &positions = DrawPositions();
			const auto it = positions.find(player->Cursor->Number);
			if (it != positions.end() && it->second.draw == drawNumber)
				std::printf("NET,cursor,%lld,%d,%d\n", time, it->first, it->second.x);
		}
		interpolated = maxMotion = 0;
		++drawNumber;
	}

	void EndTick(bool drawn)
	{
		const auto end = Now(); // exclude checksumming and trace output from frame work
		const auto &net = Game.Control.Network;
		static int lastStateFrame = -1;
		if (Game.FrameCounter != lastStateFrame)
		{
			TraceState();
			lastStateFrame = Game.FrameCounter;
			// Exercise the real chat command after the measured sample.
			if (lastStateFrame == frameLimit - 24)
				Game.MessageInput.ProcessCommand("/chart timing");
		}
		int crewX = 0;
		for (auto player = Game.Players.First; player; player = player->Next)
			for (auto link = player->Crew.First; link; link = link->Next)
				crewX += fixtoi(link->Obj->fix_x, 100);
		std::printf("NET,tick,%lld,%lld,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n",
			tickStart, end, Game.FrameCounter, Game.Control.ControlTick, net.getControlPreSend(),
			net.GetBehind(Game.Control.ControlTick), net.IsRunning() && net.IsActivated(),
			Game.Players.GetCount(), RandomCount, Game.Objects.ObjectCount(), crewX, drawn);
		if (Game.FrameCounter >= frameLimit || !Game.Control.isNetwork())
			Application.Quit();
	}
}

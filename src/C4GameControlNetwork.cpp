/*
 * LegacyClonk
 *
 * Copyright (c) RedWolf Design
 * Copyright (c) 2017-2024, The LegacyClonk Team and contributors
 *
 * Distributed under the terms of the ISC license; see accompanying file
 * "COPYING" for details.
 *
 * "Clonk" is a registered trademark of Matthes Bender, used with permission.
 * See accompanying file "TRADEMARK" for details.
 *
 * To redistribute this file separately, substitute the full license texts
 * for the above references.
 */

/* control managament: network part */

#include <C4Application.h>
#include <C4GameControlNetwork.h>
#include <C4GameControl.h>
#include <C4Game.h>
#include <C4Gui.h>
#include <C4Log.h>
#include <C4Network2Stats.h>
#include <C4NetworkTest.h>
#include <C4Player.h>

// *** C4GameControlNetwork

C4GameControlNetwork::C4GameControlNetwork(C4GameControl *pnParent)
	: fEnabled(false), fRunning(false), iClientID(C4ClientIDUnknown),
	fActivated(false), iTargetTick(-1),
	iWaitStart(-1), iTargetFPS(DefaultTargetFPS),
	iControlSent(0), iControlReady(0),
	pCtrlStack(nullptr),
	iNextControlReqeust(0),
	pParent(pnParent)
{
	assert(pParent);
}

C4GameControlNetwork::~C4GameControlNetwork()
{
	Clear();
}

bool C4GameControlNetwork::Init(int32_t inClientID, bool fnHost, int32_t iStartTick, bool fnActivated, C4Network2 *pnNetwork) // by main thread
{
	if (IsEnabled()) Clear();
	// init
	iClientID = inClientID; fHost = fnHost;
	currentTick = Game.Control.ControlTick = iStartTick;
	iControlSent = iControlReady = Game.Control.getNextControlTick() - 1;
	fActivated = fnActivated;
	pNetwork = pnNetwork;
	// check
	CheckCompleteCtrl(false);
	// make sure no control has been lost
	pNetwork->Clients.BroadcastMsgToConnClients(MkC4NetIOPacket(PID_ControlReq, C4PacketControlReq(iControlReady + 1)));
	// ok
	iTargetFPS = DefaultTargetFPS; iNextControlReqeust = timeGetTime() + C4ControlRequestInterval;
	fRunning = false; fEnabled = true;
	return true;
}

void C4GameControlNetwork::Clear() // by main thread
{
	CStdLock CtrlLock(&CtrlCSec);
	fEnabled = false; fRunning = false;
	timing = {};
	iWaitStart = -1;
	ClearCtrl(); ClearClients();
	// clear sync control
	SyncControl.Clear();
	while (pSyncCtrlQueue)
	{
		C4GameControlPacket *pPkt = pSyncCtrlQueue;
		pSyncCtrlQueue = pPkt->pNext;
		delete pPkt;
	}
}

void C4GameControlNetwork::Execute() // by main thread
{
	// If a slow draw or a nested loop ran past the deadline, the normal
	// input loop below sends any outstanding control before the new one.
	timing.CancelInput();
	// Control ticks only
	if (Game.FrameCounter % Game.Control.ControlRate)
		return;

	// Publish the deadline once, including when a tick has to wait for
	// several timer events. Keep simulation reads on the main thread.
	{
		CStdLock CtrlLock(&CtrlCSec);
		currentTick = pParent->ControlTick;
		if (iWaitStart == -1)
		{
			iWaitStart = timeGetTime();
			if (eMode == CNM_Async)
				asyncWaitMs = pParent->ControlRate * (Config.Network.AsyncMaxWait * 1000) / iTargetFPS;
		}
	}

	// Execute any queued sync control
	ExecQueuedSyncCtrl();
}

bool C4GameControlNetwork::CtrlReady(int32_t iTick) // by main thread
{
	// Arm the wakeup under the same lock as completion. A packet that
	// arrives between the readiness check and sleeping must not be missed.
	CStdLock CtrlLock(&CtrlCSec);
	CheckCompleteCtrl(false);
	const bool ready = iControlReady >= iTick;
	waitingForTick = ready ? -1 : iTick;
	if (!ready && Game.pNetworkStatistics)
	{
		Game.pNetworkStatistics->frames.Wait();
		if (Game.pNetworkStatistics->timing) Game.pNetworkStatistics->timing->Wait();
	}
	if (!ready && !fHost && fRunning && fActivated && eMode == CNM_Decentral &&
	    iWaitStart != -1 && iTargetTick < 0 && !pSyncCtrlQueue && iControlReady + 1 == iTick)
	{
		// If we have both local and host input, the host may also have
		// the peer's packet. Use its existing request and replay path.
		const auto now = timeGetTime();
		if (const auto missing = StalledDirectPeer(iTick, now))
		{
			CtrlLock.Clear();
			if (pNetwork->Clients.SendMsgToHost(MkC4NetIOPacket(PID_ControlReq, C4PacketControlReq(iTick))))
			{
				if (Game.pNetworkStatistics && Game.pNetworkStatistics->timing)
					Game.pNetworkStatistics->timing->Request(now, Game.FrameCounter, iTick, *missing);
				const bool initial = !hostRelay.Active(now);
				if (initial) timing.ChangeRoute();
				hostRelay.Start(now, initial ? iTick : -1);
			}
		}
		if (hostRelay.Active(now) && iTargetFPS == DefaultTargetFPS && pParent->ControlRate == 1)
			if (auto host = pNetwork->Clients.GetHost(); host && host->getMsgConn())
				timing.PrepareRelay(host->getMsgConn()->getPingTime(), Application.iGameTickDelay, HasTwoPlayerUDP());
	}
	return ready;
}

std::optional<int32_t> C4GameControlNetwork::StalledDirectPeer(int32_t tick, std::uint32_t now)
{
	// Skip the search until even the fastest link could qualify.
	const auto waited = now - iWaitStart;
	if (!hostRelay.CanRequest(now, waited, 0, echoedTick)) return std::nullopt;
	// CtrlReady holds CtrlCSec. Resource loading or a missing control
	// from the host itself cannot be helped by another copy via the host.
	if (getCtrl(C4ClientIDAll, tick) || !getCtrl(iClientID, tick) || !getCtrl(C4ClientIDHost, tick)) return std::nullopt;
	CStdLock ClientLock(&ClientsCSec);
	for (auto client = pClients; client; client = client->pNext)
	{
		const auto id = client->getClientID();
		if (getCtrl(id, tick)) continue;
		if (const auto peer = pNetwork->Clients.GetClientByID(id); peer && peer->getMsgConn())
			if (hostRelay.CanRequest(now, waited, timing.AverageUs() / 1000, echoedTick, peer->getMsgConn()->getPingTime()))
				return id;
	}
	return std::nullopt;
}

bool C4GameControlNetwork::CtrlOverflow(int32_t iTick) const
{
	if (!fRunning) return false;
	const int ahead = iControlReady - iTick;
	// An intentional send window is not a backlog. Spectators and clients
	// chasing a target still need to fast-forward to catch up.
	if (!fActivated || iTargetTick >= 0) return ahead >= C4ControlTiming::OverflowLimit;
	return timing.Overflow(ahead, pParent->ControlRate);
}

bool C4GameControlNetwork::GetControl(C4Control *pCtrl, int32_t iTick) // by main thread
{
	// lock
	CStdLock CtrlLock(&CtrlCSec);
	// look for control
	C4GameControlPacket *pPkt = getCtrl(C4ClientIDAll, iTick);
	if (!pPkt)
		return false;
	// set
	pCtrl->Clear();
	pCtrl->Append(pPkt->getControl());
	// calc performance
	CalcPerformance(*pPkt);
	iWaitStart = -1;
	// ok
	return true;
}

bool C4GameControlNetwork::ClientReady(int32_t iClientID, int32_t iTick) // by main thread
{
	if (eMode == CNM_Central && !fHost) return true;
	return !!getCtrl(iClientID, iTick);
}

int32_t C4GameControlNetwork::ClientPerfStat(int32_t iClientID) // by main thread
{
	if (eMode == CNM_Central && !fHost) return true;
	// get client
	CStdLock ClientsLock(&ClientsCSec);
	C4GameControlClient *pClient = getClient(iClientID);
	// return performance
	return pClient ? pClient->getPerfStat() : 0;
}

int32_t C4GameControlNetwork::ClientNextControl(int32_t iClientID) // by main thread
{
	// get client
	CStdLock ClientsLock(&ClientsCSec);
	C4GameControlClient *pClient = getClient(iClientID);
	// return performance
	return pClient ? pClient->getNextControl() : 0;
}

bool C4GameControlNetwork::CtrlNeeded(int32_t iFrame) const // by main thread
{
	if (!IsEnabled() || !fActivated) return false;
	// check: should we send something at the moment?
	int32_t iSendFor = pParent->getCtrlTick(iFrame + timing.PreSend());
	// target tick set? do special check
	if (iTargetTick >= 0 && iControlSent >= iTargetTick) return false;
	// control sent for this ctrl tick?
	return iSendFor > iControlSent;
}

bool C4GameControlNetwork::CanSamplePlayerInput() const
{
	return !Game.FullSpeed && !Game.HaltCount && Game.FrameSkip == 1 && !C4GUI::IsActive() && HasTwoPlayerUDP();
}

bool C4GameControlNetwork::HasTwoPlayerUDP() const
{
	if (!fRunning || eMode != CNM_Decentral || iTargetTick >= 0 || pParent->ControlRate != 1 ||
		iTargetFPS != DefaultTargetFPS)
		return false;
	const int clients = Game.Clients.getClientCnt();
	if ((clients != 2 && clients != 3) || Game.Players.GetCount() != 2 ||
		!Game.Players.GetLocalByIndex(0) || Game.Players.GetLocalByIndex(1))
		return false;
	const auto remote = Game.Players.GetAtRemoteClient();
	const auto peer = remote ? pNetwork->Clients.GetClientByID(remote->AtClient) : nullptr;
	if (!peer || !peer->isActivated()) return false;
	const auto measuredUDP = [](const C4Network2IOConnection *connection)
	{
		return connection && connection->getProtocol() == P_UDP && connection->getPingTime() >= 0;
	};
	if (clients == 2) return measuredUDP(peer->getMsgConn());

	// Two players can use a separate host. Both must be guests, so a
	// third player or an observer cannot enable this path. When there
	// is no direct peer connection, CalcPerformance budgets both legs.
	if (fHost || peer->isHost()) return false;
	const auto host = pNetwork->Clients.GetHost();
	return host && host->isActivated() && measuredUDP(host->getMsgConn()) &&
		(!peer->getMsgConn() || measuredUDP(peer->getMsgConn()));
}

bool C4GameControlNetwork::DeferEmptyInput()
{
	// Only the last, empty, future packet can wait. Never hold up the
	// current tick, a pending command or a catch-up send.
	if (iWaitStart == -1 || iControlReady < currentTick ||
		iControlSent + 1 != currentTick + timing.PreSend() || !CanSamplePlayerInput())
		return false;
	return timing.ArmInput(iWaitStart, timeGetTime(), Application.iGameTickDelay);
}

void C4GameControlNetwork::FlushInput()
{
	if (!timing.ConsumeInput(timeGetTime())) return;
	// Simulation and synchronization packets added while executing the
	// last tick must stay in the regular queue. Never reorder a mixed batch.
	auto &input = pParent->Input;
	bool capture = input.firstPkt() && CanSamplePlayerInput();
	for (auto pkt = input.firstPkt(); capture && pkt; pkt = input.nextPkt(pkt))
		capture = pkt->getPktType() == CID_PlrControl;
	if (C4NetworkTest::RelayPort) C4NetworkTest::OnInputSample(capture);
	if (capture)
	{
		DoInput(input);
		input.Clear();
	}
	else
		DoInput(C4Control{});
}

void C4GameControlNetwork::DoInput(const C4Control &Input) // by main thread
{
	if (!fEnabled) return;
	// pack
	C4GameControlPacket *pCtrl = new C4GameControlPacket();
	pCtrl->Set(iClientID, iControlSent + 1, Input);
	if (Game.pNetworkStatistics && Game.pNetworkStatistics->timing && Input.firstPkt())
		Game.pNetworkStatistics->timing->Sent(timeGetTime(), iControlSent + 1);
	// client in central or async mode: send to host (will resend it to the other clients)
	C4NetIOPacket CtrlPkt = MkC4NetIOPacket(PID_Control, *pCtrl);
	if (eMode != CNM_Decentral)
	{
		if (!fHost)
			if (!pNetwork->Clients.SendMsgToHost(CtrlPkt))
				pParent->GetLogger()->error("Failed to send control to host!");
	}
	// decentral mode: always broadcast to everybody
	else if (!pNetwork->Clients.BroadcastMsgToClients(CtrlPkt))
		pParent->GetLogger()->error("Failed to broadcast control!");
	// add to list
	AddCtrl(pCtrl);
	// ok, control is sent for this control tick
	iControlSent++;
	// ctrl complete?
	CheckCompleteCtrl(false);
}

void C4GameControlNetwork::DoInput(C4PacketType eCtrlType, C4ControlPacket *pCtrl, C4ControlDeliveryType eDelivery) // by main thread
{
	if (!fEnabled) return;

	// Create packet
	C4PacketControlPkt CtrlPkt(eDelivery, C4IDPacket(eCtrlType, pCtrl, false));

	switch (eDelivery)
	{
	// Sync control
	case CDT_Sync:
	{
		if (!fHost)
		{
			// Client: send to host
			if (!Game.Network.Clients.SendMsgToHost(MkC4NetIOPacket(PID_ControlPkt, CtrlPkt)))
			{
				LogFatalNTr("Network: could not send direct control packet!"); break;
			}
			delete pCtrl;
		}
		else
		{
			// Host: send to all clients
			Game.Network.Clients.BroadcastMsgToClients(MkC4NetIOPacket(PID_ControlPkt, CtrlPkt));
			// Execute at once, if possible
			if (Game.Network.isFrozen())
			{
				pParent->ExecControlPacket(eCtrlType, pCtrl);
				delete pCtrl;
				C4PacketExecSyncCtrl Pkt(pParent->ControlTick);
				Game.Network.Clients.BroadcastMsgToClients(MkC4NetIOPacket(PID_ExecSyncCtrl, Pkt));
			}
			else
			{
				// Safe back otherwise
				SyncControl.Add(eCtrlType, pCtrl);
				// And sync
				Game.Network.Sync();
			}
		}
	}
	break;

	// Direct/private control:
	case CDT_Direct:
	case CDT_Private:
	{
		// Send to all clients
		if (!Game.Network.Clients.BroadcastMsgToClients(MkC4NetIOPacket(PID_ControlPkt, CtrlPkt)))
		{
			LogFatalNTr("Network: could not send direct control packet!"); break;
		}
		// Exec at once
		pParent->ExecControlPacket(eCtrlType, pCtrl);
		delete pCtrl;
	}
	break;

	// Only some delivery types support single packets (queue control must be tick-stamped)
	default:
		assert(false);
	}
}

C4ControlDeliveryType C4GameControlNetwork::DecideControlDelivery() const
{
	// This doesn't make sense for clients
	if (!fHost)
		return CDT_Queue;
	// Decide the fastest control delivery type atm. Note this is a guess.
	// Control sent with the returned delivery type may in theory be delayed infinitely.
	if (Game.Network.isFrozen())
		return CDT_Sync;
	if (!Game.Clients.getLocal()->isActivated())
		return CDT_Sync;
	return CDT_Queue;
}

void C4GameControlNetwork::ExecSyncControl() // by main thread
{
	assert(fHost);

	// This is a callback from C4Network informing that a point where accumulated sync control
	// can be executed has been reached (it's "momentarily" safe to execute)

	// Nothing to do? Save some sweat.
	if (!SyncControl.firstPkt())
		return;

	// So let's spread the word, so clients will call ExecSyncControl, too.
	C4PacketExecSyncCtrl Pkt(pParent->ControlTick);
	Game.Network.Clients.BroadcastMsgToClients(MkC4NetIOPacket(PID_ExecSyncCtrl, Pkt));

	// Execute it
	ExecSyncControl(Pkt.getControlTick());
}

void C4GameControlNetwork::ExecSyncControl(int32_t iControlTick) // by main thread
{
	// Nothing to do?
	if (!SyncControl.firstPkt())
		return;

	// Copy control and clear
	C4Control Control = SyncControl;
	SyncControl.Clear();

	// Given control tick reached?
	if (pParent->ControlTick == iControlTick)
		pParent->ExecControl(Control);
	else if (pParent->ControlTick > iControlTick)
		// The host should make sure this doesn't happen.
		pParent->GetLogger()->error("Fatal: got sync control to execute for ctrl tick {}, but already in ctrl tick {}!", iControlTick, pParent->ControlTick);
	else
	{
		AddSyncCtrlToQueue(Control, iControlTick);
		// The host can drain controls beyond the announced stop tick.
		// A missing input can then block the very command that removes
		// its sender. The host already executed through tick - 1.
		RequestMissingBefore(iControlTick);
	}
}

void C4GameControlNetwork::RequestMissingBefore(int32_t tick)
{
	const auto next = iControlReady + 1;
	if (fHost || !fActivated || eMode != CNM_Decentral || next >= tick ||
	    iControlSent < next || getCtrl(C4ClientIDAll, next)) return;
	pNetwork->Clients.SendMsgToHost(MkC4NetIOPacket(PID_ControlReq, C4PacketControlReq(next)));
}

void C4GameControlNetwork::AddClient(int32_t iClientID, const char *szName) // by main thread
{
	// security
	if (!fEnabled || getClient(iClientID)) return;
	// create new
	C4GameControlClient *pClient = new C4GameControlClient();
	pClient->Set(iClientID, szName);
	pClient->SetNextControl(Game.Control.ControlTick);
	// add client
	AddClient(pClient);
}

void C4GameControlNetwork::ClearClients()
{
	CStdLock ClientsLock(&ClientsCSec);
	while (pClients) { C4GameControlClient *pClient = pClients; RemoveClient(pClient); delete pClient; }
}

void C4GameControlNetwork::CopyClientList(const C4ClientList &rClients)
{
	CStdLock ClientLock(&ClientsCSec);
	// create local copy of activated client list
	ClearClients();
	C4Client *pClient = nullptr;
	while ((pClient = rClients.getClient(pClient)))
		if (pClient->isActivated())
			AddClient(pClient->getID(), pClient->getName());
}

void C4GameControlNetwork::SetRunning(bool fnRunning, int32_t inTargetTick) // by main thread
{
	assert(fEnabled);
	// check for redundant update, stop if running (safety)
	if (fRunning == fnRunning && iTargetTick == inTargetTick) return;
	if (auto stats = Game.pNetworkStatistics)
	{
		stats->frames = {};
		if (stats->timing) stats->timing->Reset();
	}
	CStdLock CtrlLock(&CtrlCSec);
	waitingForTick = -1;
	timing.CancelInput();
	hostRelay = {};
	echoedTick = -1;
	iWaitStart = -1;
	fRunning = false;
	// set
	iTargetTick = inTargetTick;
	fRunning = fnRunning;
	// run?
	if (fRunning)
	{
		// refresh client list
		CopyClientList(Game.Clients);
		// check for complete ctrl
		CheckCompleteCtrl(false);
		// A departing peer can no longer repair a lost direct packet.
		// Ask once on the transition, before the usual catch-up retry.
		CtrlLock.Clear();
		RequestMissingBefore(inTargetTick);
	}
}

void C4GameControlNetwork::SetActivated(bool fnActivated) // by main thread
{
	assert(fEnabled);
	CStdLock CtrlLock(&CtrlCSec);
	// no change? ignore
	if (fActivated == fnActivated) return;
	timing.CancelInput();
	// set
	fActivated = fnActivated;
	// Activated? Start to send control at next tick
	if (fActivated)
		iControlSent = Game.Control.getNextControlTick() - 1;
}

void C4GameControlNetwork::SetCtrlMode(C4GameControlNetworkMode enMode) // by main thread
{
	assert(fEnabled);
	CStdLock CtrlLock(&CtrlCSec);
	// no change?
	if (eMode == enMode) return;
	timing.CancelInput();
	hostRelay = {};
	echoedTick = -1;
	{
		CStdLock ClientLock(&ClientsCSec);
		for (auto client = pClients; client; client = client->pNext) client->relay = {};
	}
	// set mode
	eMode = enMode;
	// changed to decentral? rebroadcast all own control
	if (enMode == CNM_Decentral)
	{
		C4GameControlPacket *pPkt;
		for (int32_t iCtrlTick = Game.Control.ControlTick; (pPkt = getCtrl(iClientID, iCtrlTick)); iCtrlTick++)
			Game.Network.Clients.BroadcastMsgToClients(MkC4NetIOPacket(PID_Control, *pPkt));
	}
	else if (enMode == CNM_Central && fHost)
	{
		C4GameControlPacket *pPkt;
		for (int32_t iCtrlTick = Game.Control.ControlTick; (pPkt = getCtrl(C4ClientIDAll, iCtrlTick)); iCtrlTick++)
			Game.Network.Clients.BroadcastMsgToClients(MkC4NetIOPacket(PID_Control, *pPkt));
	}
}

void C4GameControlNetwork::CalcPerformance(const C4GameControlPacket &complete)
{
	// GetControl holds CtrlCSec. Only look at active clients.
	CStdLock ClientLock(&ClientsCSec);
	C4ControlPaths paths;
	const auto now = timeGetTime();
	const bool assisted = hostRelay.Active(now);
	bool usedRelay = false, renew = false;
	const bool centralClient = eMode != CNM_Decentral && !fHost;
	bool hasRemote = centralClient;
	int serverEarlyMs = 0, playerTransit = -1;
	bool directHost = fHost, allUDP = fHost;
	const auto log = Game.pNetworkStatistics ? Game.pNetworkStatistics->timing.get() : nullptr;
	int lastClient = -1;
	std::uint32_t newestAge = UINT32_MAX;
	for (auto client = pClients; client; client = client->pNext)
	{
		const auto id = client->getClientID();
		const auto ctrl = getCtrl(id, complete.getCtrlTick());
		if (ctrl)
		{
			client->AddPerf(ctrl->getTime() - iWaitStart);
			// A late step can have a fast route now. Keep the last
			// contributor to this particular tick for the timing log.
			if (log && now - ctrl->getTime() < newestAge)
			{
				newestAge = now - ctrl->getTime();
				lastClient = id;
			}
		}

		if (id == iClientID) continue;
		hasRemote = true;
		const auto remote = pNetwork->Clients.GetClientByID(id);
		if (remote && remote->getMsgConn())
		{
			directHost = directHost && remote->getMsgConn()->hasDirectControls();
			allUDP = allUDP && remote->getMsgConn()->getProtocol() == P_UDP;
			const bool viaHost = assisted && !ctrl && id != C4ClientIDHost;
			const int ping = remote->getMsgConn()->getPingTime();
			paths.Add(ping, viaHost);
			if (id == C4ClientIDHost)
			{
				if (ctrl && iWaitStart != -1)
					serverEarlyMs = static_cast<std::int32_t>(static_cast<std::uint32_t>(iWaitStart) - ctrl->getTime());
			}
			else if (ping >= 0)
				playerTransit = std::max(playerTransit, ping / 2 + ping % 2);
			if (viaHost)
			{
				usedRelay = true;
				// A direct packet can trail the host's copy by a step.
				// Only renew if the peer is still several ticks behind.
				if (hostRelay.ShouldRenew(now) && !getCtrl(id, complete.getCtrlTick() - 6))
					renew = true;
			}
		}
		else
			paths.tunneled = true;
	}
	if (!hasRemote || !fActivated)
	{
		timing = {};
		return;
	}
	// Our most recent send already went to the host on the same ordered
	// connection. Request that tick to avoid replaying a whole backlog.
	if (renew && iTargetTick < 0 && !pSyncCtrlQueue &&
	    pNetwork->Clients.SendMsgToHost(MkC4NetIOPacket(PID_ControlReq, C4PacketControlReq(iControlSent))))
		hostRelay.Start(now);

	// The host can forward packets even when it has no active player.
	if (!fHost)
		if (const auto host = pNetwork->Clients.GetHost(); host && host->getMsgConn())
			paths.hostPing = host->getMsgConn()->getPingTime();

	const auto ready = static_cast<std::uint32_t>(complete.getTime());
	// Ignore small timer/scheduler discrepancies when counting missed deadlines.
	const bool late = iWaitStart != -1 && static_cast<std::int32_t>(ready - iWaitStart) > 3;
	// Opening a menu stops late key sampling but does not change the route.
	const bool directGuests = !fHost && !paths.tunneled && !assisted &&
	                          Game.Clients.getClientCnt() == 3 && HasTwoPlayerUDP();
	const int transit = timing.GuestTransit(paths.Transit(centralClient), directGuests ? playerTransit : -1,
	                                        serverEarlyMs, Application.iGameTickDelay);
	if (usedRelay) timing.HostReplay();
	// A packet forwarded on this same ordered stream still has to wait
	// behind a missing host control. Only extend a dedicated stream.
	using Server = C4ControlTiming::Server;
	auto server = Server::None;
	if (directHost && !paths.tunneled && eMode == CNM_Decentral && iTargetTick < 0 &&
	    Game.Players.GetCount() >= 2 && !Game.Players.GetLocalByIndex(0))
	{
		const bool pair = allUDP && Game.Clients.getClientCnt() == 3 && Game.Players.GetCount() == 2 &&
		                  Game.Players.GetByIndex(0)->AtClient != Game.Players.GetByIndex(1)->AtClient;
		server = pair ? Server::DirectPair : Server::Direct;
	}
	// Recover a little skew after a late repair or host replay.
	// A step at once could make another participant wait for us.
	if (iWaitStart != -1 && iTargetFPS == DefaultTargetFPS && pParent->ControlRate == 1 &&
	    timing.TakeCatchUp(Application.iGameTickDelay, static_cast<std::int32_t>(iWaitStart - ready), server))
		Application.CatchUpOneMillisecond();
	timing.Update(transit, ready, late,
		Application.iGameTickDelay, pParent->ControlRate, iTargetFPS == DefaultTargetFPS ? 0 : iTargetFPS,
		server);
	if (usedRelay && Game.pNetworkStatistics) Game.pNetworkStatistics->frames.Assist();
	if (log && iWaitStart != -1)
		log->Ready(complete.getCtrlTick(), iWaitStart, ready, now, transit,
			centralClient || usedRelay ? C4ClientIDHost : lastClient, usedRelay);
	if (C4NetworkTest::RelayPort) C4NetworkTest::OnReady(ready, iWaitStart, transit, usedRelay);
}

void C4GameControlNetwork::HandlePacket(char cStatus, const C4PacketBase *pPacket, C4Network2IOConnection *pConn)
{
	// security
	if (!pConn)
		return;

#define GETPKT(type, name) \
	assert(pPacket); \
	const type &name = static_cast<const type &>(*pPacket);

	switch (cStatus)
	{
	case PID_Control: // control
	{
		GETPKT(C4GameControlPacket, rPkt);
		if (C4NetworkTest::RelayPort && pConn->getProtocol() == P_TCP)
			C4NetworkTest::OnTcpControl(rPkt.getCtrlTick());
		HandleControl(pConn->getClientID(), rPkt);
	}
	break;

	case PID_ControlReq: // control request
	{
		if (!IsEnabled()) break;
		if (pConn->isClosed() || !pConn->isAccepted()) break;
		GETPKT(C4PacketControlReq, rPkt);
		HandleControlReq(rPkt, pConn);
	}
	break;

	case PID_ControlPkt: // single control packet (main thread!)
	{
		GETPKT(C4PacketControlPkt, rPkt);
		// security
		if (!fEnabled) break;
		if (rPkt.getCtrl().getPktType() < CID_First) break;
		// create copy (HandleControlPkt will store or delete)
		C4IDPacket Copy(rPkt.getCtrl());
		// some sanity checks
		C4ControlPacket *pCtrlPkt = static_cast<C4ControlPacket *>(Copy.getPkt());
		if (!pConn->isHost() && pConn->getClientID() != pCtrlPkt->getByClient())
			break;
		// handle
		HandleControlPkt(Copy.getPktType(), pCtrlPkt, rPkt.getDelivery());
		Copy.Default();
	}
	break;

	case PID_ExecSyncCtrl:
	{
		GETPKT(C4PacketExecSyncCtrl, rPkt);
		// security
		if (!fEnabled) break;
		// handle
		ExecSyncControl(rPkt.getControlTick());
	}
	break;
	}

#undef GETPKT
}

void C4GameControlNetwork::OnResComplete(C4Network2Res *pRes)
{
	// player?
	if (pRes->getType() == NRT_Player)
		// check for ctrl ready
		CheckCompleteCtrl(true);
}

void C4GameControlNetwork::HandleControl(int32_t iByClientID, const C4GameControlPacket &rPkt)
{
	CStdLock CtrlLock(&CtrlCSec);
	if (getCtrl(rPkt.getClientID(), rPkt.getCtrlTick()))
	{
		// We already had the host's own input before asking for
		// help. A partial reply repeats that individual packet.
		if (iByClientID == C4ClientIDHost && rPkt.getClientID() == C4ClientIDHost)
			echoedTick = rPkt.getCtrlTick();
		return;
	}
	// create copy, add to list
	C4GameControlPacket *pCopy = new C4GameControlPacket(rPkt);
	AddCtrl(pCopy);
	// check: control complete?
	if (IsEnabled())
		CheckCompleteCtrl(true);
	// note that C4GameControlNetwork will save incoming control even before
	// Init() was called.
}

void C4GameControlNetwork::HandleControlReq(const C4PacketControlReq &rPkt, C4Network2IOConnection *pConn)
{
	CStdLock CtrlLock(&CtrlCSec);
	// A guest which already supplied this tick can be missing another
	// guest's direct controls. Cover subsequent ticks while that route
	// recovers. Joining clients and ordinary catch-up use just the replay.
	bool forwarding = false, currentOnly = false;
	if (fHost && fRunning && eMode == CNM_Decentral && iTargetTick < 0 &&
	    getCtrl(pConn->getClientID(), rPkt.getCtrlTick()))
	{
		CStdLock ClientLock(&ClientsCSec);
		// CopyClientList initializes the first expected tick on each
		// restart. A pre-departure replay must not turn on forwarding.
		if (auto client = getClient(pConn->getClientID()); client && rPkt.getCtrlTick() >= client->getNextControl())
		{
			forwarding = client->relay.OnRequest(timeGetTime(), getCtrl(C4ClientIDAll, rPkt.getCtrlTick()) != nullptr);
			// Several guests can exhaust their queued input before
			// the stalled player asks for help. Send each the available
			// parts of this turn without replaying future turns.
			currentOnly = !forwarding && !pSyncCtrlQueue;
		}
	}
	for (int iTick = rPkt.getCtrlTick(); ; iTick++)
	{
		// search complete control
		C4GameControlPacket *pCtrl = getCtrl(C4ClientIDAll, iTick);
		if (pCtrl)
		{
			// send
			pConn->Send(MkC4NetIOPacket(PID_Control, *pCtrl));
			continue;
		}
		// PackCompleteCtrl will forward each new turn as soon as it
		// is ready. Replaying all the partial future turns now can
		// fill the host's upload queue before the next player asks.
		// Keep the full replay when synchronizing a stop.
		if (forwarding && !pSyncCtrlQueue) break;
		// send everything we have for this tick (this is an emergency case, so efficiency
		// isn't that important for now).
		bool fFound = false;
		for (pCtrl = pCtrlStack; pCtrl; pCtrl = pCtrl->pNext)
			if (pCtrl->getCtrlTick() == iTick)
			{
				pConn->Send(MkC4NetIOPacket(PID_Control, *pCtrl));
				fFound = true;
			}
		// nothing found for this tick?
		if (!fFound || currentOnly) break;
	}
}

void C4GameControlNetwork::HandleControlPkt(C4PacketType eCtrlType, C4ControlPacket *pCtrl, C4ControlDeliveryType eType) // main thread
{
	// direct control? execute at once
	if (eType == CDT_Direct || eType == CDT_Private)
	{
		pParent->ExecControlPacket(eCtrlType, pCtrl);
		delete pCtrl;
		return;
	}

	// sync ctrl from client? resend
	if (fHost && eType == CDT_Sync)
	{
		DoInput(eCtrlType, pCtrl, eType);
		return;
	}

	// Execute queued control first
	ExecQueuedSyncCtrl();

	// Execute at once, if possible
	if (Game.Network.isFrozen())
	{
		pParent->ExecControlPacket(eCtrlType, pCtrl);
		delete pCtrl;
	}
	else
	{
		// Safe back otherwise
		SyncControl.Add(eCtrlType, pCtrl);
	}
}

C4GameControlClient *C4GameControlNetwork::getClient(int32_t iID) // by both
{
	CStdLock ClientsLock(&ClientsCSec);
	for (C4GameControlClient *pClient = pClients; pClient; pClient = pClient->pNext)
		if (pClient->getClientID() == iID)
			return pClient;
	return nullptr;
}

void C4GameControlNetwork::AddClient(C4GameControlClient *pClient) // by main thread
{
	if (!pClient) return;
	// lock
	CStdLock ClientsLock(&ClientsCSec);
	// add (ordered)
	C4GameControlClient *pPrev = nullptr, *pPos = pClients;
	for (; pPos; pPrev = pPos, pPos = pPos->pNext)
		if (pPos->getClientID() > pClient->getClientID())
			break;
	// insert
	(pPrev ? pPrev->pNext : pClients) = pClient;
	pClient->pNext = pPos;
}

void C4GameControlNetwork::RemoveClient(C4GameControlClient *pClient) // by main thread
{
	// obtain lock
	CStdLock ClientsLock(&ClientsCSec);
	// first client?
	if (pClient == pClients)
		pClients = pClient->pNext;
	else
	{
		C4GameControlClient *pPrev;
		for (pPrev = pClients; pPrev && pPrev->pNext; pPrev = pPrev->pNext)
			if (pPrev->pNext == pClient)
				break;
		if (pPrev && pPrev->pNext == pClient)
			pPrev->pNext = pClient->pNext;
	}
}

C4GameControlPacket *C4GameControlNetwork::getCtrl(int32_t iClientID, int32_t iCtrlTick) // by both
{
	// lock
	CStdLock CtrlLock(&CtrlCSec);
	// search
	for (C4GameControlPacket *pCtrl = pCtrlStack; pCtrl; pCtrl = pCtrl->pNext)
		if (pCtrl->getClientID() == iClientID && pCtrl->getCtrlTick() == iCtrlTick)
			return pCtrl;
	return nullptr;
}

void C4GameControlNetwork::AddCtrl(C4GameControlPacket *pCtrl) // by both
{
	// lock
	CStdLock CtrlLock(&CtrlCSec);
	// add to list
	pCtrl->pNext = pCtrlStack;
	pCtrlStack = pCtrl;
}

void C4GameControlNetwork::ClearCtrl(int32_t iBeforeTick) // by main thread
{
	// lock
	CStdLock CtrlLock(&CtrlCSec);
	if (iBeforeTick == -1) waitingForTick = -1;
	// clear all old control
	C4GameControlPacket *pCtrl = pCtrlStack, *pLast = nullptr;
	while (pCtrl)
	{
		// old?
		if (iBeforeTick == -1 || pCtrl->getCtrlTick() < iBeforeTick)
		{
			// unlink
			C4GameControlPacket *pDelete = pCtrl;
			pCtrl = pCtrl->pNext;
			(pLast ? pLast->pNext : pCtrlStack) = pCtrl;
			// delete
			delete pDelete;
		}
		else
		{
			pLast = pCtrl;
			pCtrl = pCtrl->pNext;
		}
	}
}

void C4GameControlNetwork::CheckCompleteCtrl(bool fSetEvent) // by both
{
	CStdLock CtrlLock(&CtrlCSec);
	// only when running (client list may be invalid)
	if (!fRunning || !fEnabled) return;

	CStdLock ClientLock(&ClientsCSec);

	for (;;)
	{
		// control available?
		C4GameControlPacket *pComplete = getCtrl(C4ClientIDAll, iControlReady + 1);
		// get stop tick
		int32_t iStopTick = iTargetTick;
		if (pSyncCtrlQueue)
			if (iStopTick < 0 || iStopTick > pSyncCtrlQueue->getCtrlTick())
				iStopTick = pSyncCtrlQueue->getCtrlTick();
		// pack control?
		if (!pComplete)
		{
			// own control not ready?
			if (fActivated && iControlSent <= iControlReady) break;
			// no clients? no need to pack more than one tick into the future
			if (!pClients && currentTick <= iControlReady) break;
			// stop packing?
			if (iStopTick >= 0 && iControlReady + 1 >= iStopTick) break;
			// central mode and not host?
			if (eMode != CNM_Decentral && !fHost) break;
			// (try to) pack
			if (!(pComplete = PackCompleteCtrl(iControlReady + 1)))
				break;
		}
		// preexecute to check if it's ready for execute
		if (!pComplete->getControl().PreExecute(pParent->GetLogger()))
			break;
		// ok, control for this tick is ready
		iControlReady++;
		// Wake the event loop only for a tick it actually blocked on. On Unix
		// NextTick alone cannot interrupt poll(). Recheck on the main thread
		// in case the regular timer already advanced the game.
		if (fSetEvent && waitingForTick >= 0 && iControlReady >= waitingForTick)
		{
			Application.InteractiveThread.ExecuteInMainThread([tick = waitingForTick]
			{
				if (Game.IsRunning && Game.GameGo && Game.Control.isNetwork() &&
					Game.Control.Network.IsRunning() && Game.Control.ControlTick == tick)
					Application.NextTick(false);
			});
			waitingForTick = -1;
		}
	}
	// clear old ctrl
	if (currentTick >= C4ControlBacklog)
		ClearCtrl(currentTick - C4ControlBacklog);
	// target ctrl tick to reach?
	if (iControlReady < iTargetTick &&
		(!fActivated || iControlSent > iControlReady) &&
		timeGetTime() >= iNextControlReqeust)
	{
		pParent->GetLogger()->info("Recovering: Requesting control for tick {}...", iControlReady + 1);
		// make request
		C4NetIOPacket Pkt = MkC4NetIOPacket(PID_ControlReq, C4PacketControlReq(iControlReady + 1));
		// send control requests
		if (eMode == CNM_Central)
			Game.Network.Clients.SendMsgToHost(Pkt);
		else
			Game.Network.Clients.BroadcastMsgToConnClients(Pkt);
		// set time for next request
		iNextControlReqeust = timeGetTime() + C4ControlRequestInterval;
	}
}

C4GameControlPacket *C4GameControlNetwork::PackCompleteCtrl(int32_t iTick)
{
	CStdLock CtrlLock(&CtrlCSec);
	CStdLock ClientLock(&ClientsCSec);

	// check if ctrl by all clients is ready
	C4GameControlClient *pClient;
	for (pClient = pClients; pClient; pClient = pClient->pNext)
		if (!getCtrl(pClient->getClientID(), iTick))
			break;
	if (pClient)
	{
		// async mode: wait n extra frames for slow clients
		if (eMode != CNM_Async || iWaitStart == -1 || static_cast<std::uint32_t>(timeGetTime() - iWaitStart) <= asyncWaitMs)
			return nullptr;
	}

	// create packet
	C4GameControlPacket *pComplete = new C4GameControlPacket();
	pComplete->Set(C4ClientIDAll, iTick);

	// pack everything in ID order (client list is ordered this way)
	for (pClient = pClients; pClient; pClient = pClient->pNext)
	{
		if (const auto pCtrl = getCtrl(pClient->getClientID(), iTick))
		{
			pComplete->Add(*pCtrl);
		}
	}

	// add to list
	AddCtrl(pComplete);

	// host: send to clients (central and async mode)
	if (eMode != CNM_Decentral)
		Game.Network.Clients.BroadcastMsgToConnClients(MkC4NetIOPacket(PID_Control, *pComplete));
	else if (fHost && iTargetTick < 0)
	{
		// As in HandleControlReq, replay the whole control in client ID
		// order. A copy arriving after local completion is ignored.
		for (auto client = pClients; client; client = client->pNext)
			if (client->relay.Active(pComplete->getTime()))
				if (auto conn = pNetwork->NetIO.GetMsgConnection(client->getClientID()))
				{
					conn->Send(MkC4NetIOPacket(PID_Control, *pComplete));
					conn->DelRef();
				}
	}

	// advance control request time
	iNextControlReqeust = std::max<uint32_t>(iNextControlReqeust, timeGetTime() + C4ControlRequestInterval);

	// return
	return pComplete;
}

void C4GameControlNetwork::AddSyncCtrlToQueue(const C4Control &Ctrl, int32_t iTick) // by main thread
{
	CStdLock CtrlLock(&CtrlCSec);
	// search place in queue. It's vitally important that new packets are placed
	// behind packets for the same tick, so they will be executed in the right order.
	C4GameControlPacket *pAfter = nullptr, *pBefore = pSyncCtrlQueue;
	while (pBefore && pBefore->getCtrlTick() <= iTick)
	{
		pAfter = pBefore; pBefore = pBefore->pNext;
	}
	// create
	C4GameControlPacket *pnPkt = new C4GameControlPacket();
	pnPkt->Set(C4ClientIDUnknown, iTick, Ctrl);
	// insert
	(pAfter ? pAfter->pNext : pSyncCtrlQueue) = pnPkt;
	pnPkt->pNext = pBefore;
}

void C4GameControlNetwork::ExecQueuedSyncCtrl() // by main thread
{
	// CheckCompleteCtrl reads the head under CtrlCSec. Protect mutations
	// without holding the network lock while executing game code.
	const auto pop = [this]
	{
		CStdLock CtrlLock(&CtrlCSec);
		auto packet = pSyncCtrlQueue;
		pSyncCtrlQueue = packet->pNext;
		delete packet;
	};
	// security
	while (pSyncCtrlQueue && pSyncCtrlQueue->getCtrlTick() < pParent->ControlTick)
	{
		pParent->GetLogger()->error("Fatal: got sync control to execute for ctrl tick {}, but already in ctrl tick {}!", pSyncCtrlQueue->getCtrlTick(), pParent->ControlTick);
		pop();
	}
	// nothing to do?
	if (!pSyncCtrlQueue || pSyncCtrlQueue->getCtrlTick() > pParent->ControlTick)
		return;
	// this should hold by now
	assert(pSyncCtrlQueue && pSyncCtrlQueue->getCtrlTick() == pParent->ControlTick);
	do
	{
		// execute it
		pParent->ExecControl(pSyncCtrlQueue->getControl());
		pop();
	} while (pSyncCtrlQueue && pSyncCtrlQueue->getCtrlTick() == pParent->ControlTick);
	// refresh copy of client list
	CopyClientList(Game.Clients);
}

// *** C4GameControlPacket

C4GameControlPacket::C4GameControlPacket()
	: iClientID(C4ClientIDUnknown),
	iCtrlTick(-1),
	iTime(timeGetTime()),
	pNext(nullptr) {}

C4GameControlPacket::C4GameControlPacket(const C4GameControlPacket &Pkt2)
	: C4PacketBase(Pkt2), iClientID(Pkt2.getClientID()),
	iCtrlTick(Pkt2.getCtrlTick()),
	iTime(timeGetTime()),
	pNext(nullptr)
{
	Ctrl.Copy(Pkt2.getControl());
}

void C4GameControlPacket::Set(int32_t inClientID, int32_t inCtrlTick)
{
	iClientID = inClientID;
	iCtrlTick = inCtrlTick;
}

void C4GameControlPacket::Set(int32_t inClientID, int32_t inCtrlTick, const C4Control &nCtrl)
{
	iClientID = inClientID;
	iCtrlTick = inCtrlTick;
	Ctrl.Copy(nCtrl);
}

void C4GameControlPacket::Add(const C4GameControlPacket &Ctrl2)
{
	Ctrl.Append(Ctrl2.getControl());
}

void C4GameControlPacket::CompileFunc(StdCompiler *pComp)
{
	pComp->Value(mkNamingAdapt(mkIntPackAdapt(iClientID), "ClientID", C4ClientIDUnknown));
	pComp->Value(mkNamingAdapt(mkIntPackAdapt(iCtrlTick), "CtrlTick", -1));
	pComp->Value(mkNamingAdapt(Ctrl,                      "Ctrl"));
}

// *** C4GameControlClient

C4GameControlClient::C4GameControlClient()
	: iClientID(C4ClientIDUnknown), iNextControl(0), iPerformance(0)
{
	szName[0] = '\0';
}

int32_t C4GameControlClient::getPerfStat() const
{
	return iPerformance / 100;
}

void C4GameControlClient::Set(int32_t inClientID, const char *sznName)
{
	iClientID = inClientID;
	SCopy(sznName, szName, sizeof(szName) - 1);
}

void C4GameControlClient::AddPerf(int32_t iTime)
{
	iPerformance += (iTime * 100 - iPerformance) / 100;
}

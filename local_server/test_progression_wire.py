"""209018 progress notifications, including fanout to simultaneous local clients."""

import asyncio
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from protocol import Protocol
from server import SceneProgress
from test_scene_rpc import push_body


class ProgressionWireTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.wire = Protocol(Path(__file__).resolve().parents[1] / "MuMu-209018", gameplay=True)

    def setUp(self):
        self.before = dict(playerId=5, level=49, baseLevel=49, careerLevel=0, experience=5,
                           attributes={1: 1000, 3: 192, 63: 50}, life=990, maxLife=1000, mag=50, maxMag=50)
        self.play = dict(self.before, level=51, baseLevel=51, experience=25, life=1480,
                         maxLife=1500, mag=55, maxMag=55, attributes={1: 1500, 3: 194, 63: 55})
        self.events = [dict(exp=25, addExp=100000, rate=0, updateCode=356, level=51, baseLevel=51)]

    def test_native_progress_packet_order_and_values(self):
        packets = list(map(push_body, self.wire.progress_messages(self.before, self.play, self.events)))
        self.assertEqual([p[:2] for p in packets],
                         [(12010, 20102), (12015, 20201), (12014, 20107), (21108, 21132),
                          (10012, 10011), (12014, 20107), (21136, 12078)])
        types = ["Message_Public_SSeqAttributeUpdate", "Message_Public_SClientAttribute",
                 "Message_Public_SSeqSAttributeUpdateEx", "Message_Public_SExpUpdate",
                 "Message_BroadCast_SLifeUpdateBroadcast", "Message_Public_SSeqSAttributeUpdateEx",
                 "Message_Game_SSingleLong"]
        assign, attrs, hp_max, exp, hp, mp_max, mp = [
            self.wire.read_field(p[2], kind) for p, kind in zip(packets, types)]
        self.assertTrue(all(not p[2].read() for p in packets))
        self.assertEqual([(a["attribute"], a["value"]) for a in assign["updates"]], [(15, 51), (20, 51)])
        self.assertEqual(attrs, dict(isLogin=False, buffType=0, attrMap=self.play["attributes"]))
        self.assertEqual(exp, dict(exp=25, addExp=100000, rate=0, updateCode=356))
        self.assertEqual(hp_max["updates"], [dict(attribute=32, value=1500)])
        self.assertEqual(mp_max["updates"], [dict(attribute=57, value=55)])
        self.assertEqual((hp["currentLife"], mp["val"]), (1480, 55))
        self.assertEqual(list(self.wire.progress_messages(self.play, self.play, [])), [])

    def test_other_process_awards_plus_own_events_reported_once(self):
        before = dict(self.before, experienceAwarded=700000)
        after = dict(self.play, experienceAwarded=1000000)
        for events in ([], self.events):
            with self.subTest(own_events=len(events)):
                frames = map(push_body, self.wire.progress_messages(before, after, events))
                frame, = [reader for cmd, _, reader in frames if cmd == 21108]
                xp = self.wire.read_field(frame, "Message_Public_SExpUpdate")
                self.assertEqual(xp, dict(exp=25, addExp=300000, rate=0, updateCode=356))
                self.assertEqual(list(self.wire.progress_messages(after, after, [])), [])

    async def test_timer_and_http_share_one_settlement_across_clients(self):
        class Peer:
            closed = False
            def __init__(self):
                self.send_bytes = AsyncMock()

        seen = []
        def advance(account, player):
            seen.append((account, player))
            return self.play, self.events if len(seen) == 1 else []

        feeds = SceneProgress(SimpleNamespace(progress=advance), self.wire)
        a, b, closed = Peer(), Peer(), Peer()
        closed.closed = True
        for peer in (a, b, closed):
            feeds.peers[peer] = (("owner", 5), time.monotonic() + 10, self.before)
        # No incoming WebSocket request: the online timer must advance both views.
        task = asyncio.create_task(feeds.tick())
        try:
            async with asyncio.timeout(3):
                while not b.send_bytes.await_count:
                    await asyncio.sleep(.03)
            await feeds.advance("owner", 5)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(seen, [("owner", 5)] * 2)
        self.assertEqual(a.send_bytes.await_args_list, b.send_bytes.await_args_list)
        commands = [push_body(args.args[0])[0] for args in a.send_bytes.await_args_list]
        self.assertEqual(commands.count(21108), 1)
        self.assertFalse(closed.send_bytes.await_count)

    async def test_one_invalid_character_does_not_stop_other_online_roles(self):
        ready = asyncio.Event()
        feeds = SceneProgress(None, self.wire)
        for player in (1, 2):
            class Peer:
                closed = False
            feeds.peers[Peer()] = (("owner", player), time.monotonic() + 10, {})
        async def advance(account, player):
            if player == 1:
                raise ValueError("invalid role")
            ready.set()
        feeds.advance = advance
        with self.assertLogs("server", level="ERROR"):
            task = asyncio.create_task(feeds.tick())
            try:
                await asyncio.wait_for(ready.wait(), 3)
                self.assertFalse(task.done())
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

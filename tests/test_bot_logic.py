"""Unit tests for ConfigStore and CallManager."""

from __future__ import annotations

import tempfile
import unittest
import base64
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import importlib.util

from call_state import CallManager
from config_store import ConfigStore


class TestConfigStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.tmpdir.name) / "guild_settings.json"
        self.store = ConfigStore(self.cfg_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_defaults(self) -> None:
        cfg = self.store.get_guild_config(123)
        self.assertTrue(cfg["enabled"])
        self.assertIsNone(cfg["notify_channel_id"])
        self.assertEqual(cfg["mention_mode"], "none")
        self.assertIsNone(cfg["mention_role_id"])
        self.assertEqual(cfg["excluded_vc_ids"], [])
        self.assertEqual(cfg["cooldown_seconds"], 60)

    def test_update_and_persistence_reload(self) -> None:
        self.store.update_guild_config(
            123,
            enabled=False,
            notify_channel_id=999,
            mention_mode="role",
            mention_role_id=555,
            cooldown_seconds=120,
        )
        reloaded = ConfigStore(self.cfg_path)
        cfg = reloaded.get_guild_config(123)
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["notify_channel_id"], 999)
        self.assertEqual(cfg["mention_mode"], "role")
        self.assertEqual(cfg["mention_role_id"], 555)
        self.assertEqual(cfg["cooldown_seconds"], 120)

    def test_cooldown_clamping(self) -> None:
        self.store.update_guild_config(1, cooldown_seconds=-50)
        self.assertEqual(self.store.get_guild_config(1)["cooldown_seconds"], 0)
        self.store.update_guild_config(1, cooldown_seconds=9999)
        self.assertEqual(self.store.get_guild_config(1)["cooldown_seconds"], 3600)

    def test_toggle_excluded_vc(self) -> None:
        added = self.store.toggle_excluded_vc(1, 1001)
        self.assertTrue(added)
        self.assertIn(1001, self.store.get_guild_config(1)["excluded_vc_ids"])

        removed = self.store.toggle_excluded_vc(1, 1001)
        self.assertFalse(removed)
        self.assertNotIn(1001, self.store.get_guild_config(1)["excluded_vc_ids"])

    def test_format_mention(self) -> None:
        self.assertEqual(ConfigStore.format_mention({"mention_mode": "none"}), "")
        self.assertEqual(ConfigStore.format_mention({"mention_mode": "here"}), "@here")
        self.assertEqual(ConfigStore.format_mention({"mention_mode": "everyone"}), "@everyone")
        self.assertEqual(
            ConfigStore.format_mention({"mention_mode": "role", "mention_role_id": 42}),
            "<@&42>",
        )
        self.assertEqual(
            ConfigStore.format_mention({"mention_mode": "role", "mention_role_id": None}),
            "",
        )

    def test_invalid_mention_mode_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.store.update_guild_config(1, mention_mode="invalid")

    def test_github_settings_survive_new_store(self) -> None:
        remote = {"sha": "initial-sha", "content": base64.b64encode(b"{}").decode()}

        def request(store, method, payload=None):
            if method == "GET":
                return remote.copy()
            data = base64.b64decode(payload["content"])
            self.assertEqual(payload["branch"], "bot-config")
            if remote and payload.get("sha") != remote["sha"]:
                raise ValueError("stale sha")
            remote.update(sha="next-sha", content=base64.b64encode(data).decode())
            return {"content": {"sha": remote["sha"]}}

        with patch.dict("os.environ", {"CONFIG_GITHUB_REPO": "owner/config", "CONFIG_GITHUB_TOKEN": "test-token"}):
            with patch.object(ConfigStore, "_github_request", request):
                first = ConfigStore(self.cfg_path)
                first.update_guild_config(123, notify_channel_id=999, mention_mode="here")
                second = ConfigStore(self.cfg_path)
                self.assertEqual(second.get_guild_config(123)["notify_channel_id"], 999)
                self.assertEqual(second.get_guild_config(123)["mention_mode"], "here")

    def test_missing_github_settings_fails_on_startup(self) -> None:
        from urllib.error import HTTPError

        with patch.dict("os.environ", {"CONFIG_GITHUB_REPO": "owner/config", "CONFIG_GITHUB_TOKEN": "test-token"}):
            with patch.object(ConfigStore, "_github_request", side_effect=HTTPError("", 404, "Not Found", {}, None)):
                with self.assertRaises(HTTPError):
                    ConfigStore(self.cfg_path)


@unittest.skipUnless(importlib.util.find_spec("discord"), "discord.py is not installed")
class TestNotifyChannel(unittest.TestCase):
    def test_large_voice_channel_stays_within_embed_limits(self) -> None:
        from bot import make_active_embed, make_ended_embed

        session = self._large_session()
        members = [SimpleNamespace(display_name="参加者" + str(i) * 8) for i in range(250)]
        active = make_active_embed(session, None, members)
        ended = make_ended_embed(session, "VC", 60)
        for embed in (active, ended):
            self.assertTrue(all(len(field.value) <= 1024 for field in embed.fields))
            self.assertLessEqual(len(embed), 6000)

    @staticmethod
    def _large_session():
        from call_state import CallSession

        session = CallSession(1, 10, 20, 30, "starter", 1000.0)
        for voters in session.votes.values():
            voters.update(f"<@{i}>" for i in range(250))
        return session

    def test_configured_channel_never_falls_back(self) -> None:
        from bot import resolve_notify_channel
        configured = Mock()
        configured.id = 10
        configured.permissions_for.return_value = SimpleNamespace(send_messages=False, embed_links=True)
        fallback = Mock()
        fallback.permissions_for.return_value = SimpleNamespace(send_messages=True, embed_links=True)
        guild = Mock(me=object(), text_channels=[fallback])
        guild.get_channel.return_value = configured
        with patch("bot.discord.TextChannel", type(configured)):
            self.assertIsNone(resolve_notify_channel(guild, {"notify_channel_id": 10}))
        guild.get_channel.return_value = None
        self.assertIsNone(resolve_notify_channel(guild, {"notify_channel_id": 10}))

    def test_voice_events_for_same_channel_are_serialized(self) -> None:
        from bot import VCNotifyBot

        class FakeBot:
            _voice_locks = {}

            def __init__(self):
                self.entered = asyncio.Event()
                self.release = asyncio.Event()
                self.order = []

            async def _handle_voice_state_update(self, member, before, after):
                self.order.append("start")
                if len(self.order) == 1:
                    self.entered.set()
                    await self.release.wait()
                self.order.append("end")

        async def scenario():
            fake = FakeBot()
            voice = SimpleNamespace(id=10)
            member = SimpleNamespace(bot=False, guild=SimpleNamespace(id=1))
            before = SimpleNamespace(channel=None)
            after = SimpleNamespace(channel=voice)
            first = asyncio.create_task(VCNotifyBot.on_voice_state_update(fake, member, before, after))
            await fake.entered.wait()
            second = asyncio.create_task(VCNotifyBot.on_voice_state_update(fake, member, before, after))
            await asyncio.sleep(0)
            self.assertEqual(fake.order, ["start"])
            fake.release.set()
            await asyncio.gather(first, second)
            self.assertEqual(fake.order, ["start", "end", "start", "end"])

        asyncio.run(scenario())


class TestCallManager(unittest.TestCase):
    def setUp(self) -> None:
        self.manager = CallManager()

    def test_multi_guild_and_multi_vc_isolation(self) -> None:
        s_a1 = self.manager.start_session(1, 10, 100, 1001, "Alice", started_at=1000.0)
        s_a2 = self.manager.start_session(1, 20, 100, 1002, "Bob", started_at=1005.0)
        s_b1 = self.manager.start_session(2, 10, 200, 2001, "Carol", started_at=1010.0)

        self.manager.register_vote(s_a1.message_id, "<@1>", "now")
        self.manager.register_vote(s_a2.message_id, "<@2>", "later")
        self.manager.register_vote(s_b1.message_id, "<@3>", "much_later")

        self.assertEqual(s_a1.votes["now"], {"<@1>"})
        self.assertEqual(s_a1.votes["later"], set())
        self.assertEqual(s_a2.votes["later"], {"<@2>"})
        self.assertEqual(s_b1.votes["much_later"], {"<@3>"})

        # Ending guild 2 session must not touch guild 1 sessions
        self.manager.end_session(2, 10)
        self.assertIsNotNone(self.manager.get_active_session(1, 10))
        self.assertIsNotNone(self.manager.get_active_session(1, 20))
        self.assertIsNone(self.manager.get_active_session(2, 10))

    def test_vote_switching_and_cancel(self) -> None:
        s = self.manager.start_session(1, 10, 100, 500, "Alice", started_at=1000.0)
        self.manager.register_vote(s.message_id, "<@1>", "now")
        self.assertEqual(s.votes["now"], {"<@1>"})

        self.manager.register_vote(s.message_id, "<@1>", "later")
        self.assertEqual(s.votes["now"], set())
        self.assertEqual(s.votes["later"], {"<@1>"})

        self.manager.cancel_vote(s.message_id, "<@1>")
        for voters in s.votes.values():
            self.assertEqual(voters, set())

    def test_end_session_blocks_further_votes(self) -> None:
        s = self.manager.start_session(1, 10, 100, 777, "Alice", started_at=1000.0)
        ended = self.manager.end_session(1, 10)
        self.assertIs(ended, s)
        self.assertTrue(s.ended)
        self.assertIsNone(self.manager.register_vote(777, "<@1>", "now"))
        self.assertIsNone(self.manager.cancel_vote(777, "<@1>"))

    def test_cooldown_enforcement_and_expiry(self) -> None:
        self.assertFalse(self.manager.is_on_cooldown(1, 10, 60, now=100.0))
        self.manager.mark_notified(1, 10, now=100.0)
        self.assertTrue(self.manager.is_on_cooldown(1, 10, 60, now=159.9))
        self.assertFalse(self.manager.is_on_cooldown(1, 10, 60, now=160.0))
        # Different VC is independent
        self.assertFalse(self.manager.is_on_cooldown(1, 20, 60, now=120.0))
        # Cooldown 0 disables check
        self.assertFalse(self.manager.is_on_cooldown(1, 10, 0, now=100.1))


if __name__ == "__main__":
    unittest.main()


"""Unit tests for ConfigStore and CallManager."""

from __future__ import annotations

import tempfile
import unittest
import base64
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import importlib.util

from call_state import CallManager
from config_store import ConfigStore


class TestConfigStore(unittest.TestCase):
    def setUp(self) -> None:
        env = patch.dict("os.environ", CONFIG_GITHUB_REPO="", CONFIG_GITHUB_TOKEN="", CONFIG_GITHUB_BRANCH="bot-config")
        env.start()
        self.addCleanup(env.stop)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.tmpdir.name) / "guild_settings.json"
        self.store = ConfigStore(self.cfg_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_failed_write_never_exposes_uncommitted_mentions(self):
        self.store.update_guild_config(1, mention_mode="here")

        def fail(pending):
            self.assertEqual(pending["1"]["mention_mode"], "everyone")
            self.assertEqual(self.store.get_guild_config(1)["mention_mode"], "here")
            raise OSError("write failed")

        with patch.object(self.store, "_save", fail), self.assertRaises(OSError):
            self.store.update_guild_config(1, mention_mode="everyone")
        self.assertEqual(self.store.get_guild_config(1)["mention_mode"], "here")
        self.assertEqual(ConfigStore(self.cfg_path).get_guild_config(1)["mention_mode"], "here")

    def test_corrupt_file_is_not_silently_reset(self):
        for data in ("{", "[]", '{"1": null}'):
            self.cfg_path.write_text(data)
            with self.assertRaises(ValueError):
                ConfigStore(self.cfg_path)

    def test_github_conflict_reloads_other_server_before_next_save(self):
        from urllib.error import HTTPError
        error = HTTPError("", 409, "Conflict", {}, None)
        self.addCleanup(error.close)
        initial = dict(sha="first", content=base64.b64encode(b"{}").decode())
        other = dict(sha="second", content=base64.b64encode(b'{"2":{"enabled":false}}').decode())
        responses = [initial, error, other, {"content": {"sha": "third"}}]
        with patch.dict("os.environ", CONFIG_GITHUB_REPO="owner/config", CONFIG_GITHUB_TOKEN="test"):
            with patch.object(ConfigStore, "_github_request", side_effect=responses) as api:
                store = ConfigStore()
                with self.assertRaises(HTTPError):
                    store.toggle_enabled(1)
                self.assertTrue(store.get_guild_config(1)["enabled"])
                self.assertFalse(store.toggle_enabled(1))
                saved = api.call_args.args[1]
                self.assertEqual(saved["sha"], "second")
                import json
                self.assertFalse(json.loads(base64.b64decode(saved["content"]))["2"]["enabled"])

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
            error = HTTPError("", 404, "Not Found", {}, None)
            self.addCleanup(error.close)
            with patch.object(ConfigStore, "_github_request", side_effect=error):
                with self.assertRaises(HTTPError):
                    ConfigStore(self.cfg_path)


@unittest.skipUnless(importlib.util.find_spec("discord"), "discord.py is not installed")
class TestNotifyChannel(unittest.TestCase):
    def test_no_implicit_channel_even_with_everyone(self):
        from bot import resolve_notify_channel
        guild = Mock(text_channels=[Mock()])
        self.assertIsNone(resolve_notify_channel(guild, {"mention_mode": "everyone"}))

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


@unittest.skipUnless(importlib.util.find_spec("discord"), "discord.py is not installed")
class TestDiscordEvents(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import bot
        with patch.dict("os.environ", CONFIG_GITHUB_REPO="", CONFIG_GITHUB_TOKEN=""):
            folder = self.enterContext(tempfile.TemporaryDirectory())
            self.store = ConfigStore(Path(folder) / "settings.json")
            with patch("bot.ConfigStore", return_value=self.store):
                self.bot = bot.VCNotifyBot()
            self.store.update_guild_config(1, notify_channel_id=20)
        self.addAsyncCleanup(self.bot.close)
        self.msg = SimpleNamespace(id=30, edit=AsyncMock())
        self.channel = Mock(spec=bot.discord.TextChannel, id=20)
        self.channel.send = AsyncMock(return_value=self.msg)
        self.channel.get_partial_message.return_value = self.msg
        self.channel.permissions_for.return_value = SimpleNamespace(send_messages=True, embed_links=True)
        self.guild = SimpleNamespace(id=1, me=object(), afk_channel=None)
        self.member = SimpleNamespace(id=5, bot=False, guild=self.guild, display_name="Alice")
        self.voice = Mock(spec=bot.discord.VoiceChannel, id=10, members=[self.member])
        self.voice.name = "VC"
        self.voice.mention = "<#10>"
        self.guild.get_channel = {10: self.voice, 20: self.channel}.get
        self.inside = SimpleNamespace(channel=self.voice)
        self.outside = SimpleNamespace(channel=None)

    async def test_exit_while_sending_finishes_one_message(self):
        sending = asyncio.Event()
        release = asyncio.Event()

        async def slow_send(**kwargs):
            sending.set()
            await release.wait()
            return self.msg

        self.channel.send.side_effect = slow_send
        change = self.bot.on_voice_state_update
        join = asyncio.create_task(change(self.member, self.outside, self.inside))
        await asyncio.wait_for(sending.wait(), 2)
        self.voice.members = []
        leave = asyncio.create_task(change(self.member, self.inside, self.outside))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(join, leave)
        self.assertFalse(self.bot.calls.active_calls)
        self.assertFalse(self.bot.calls.sessions_by_message)
        self.msg.edit.assert_awaited_once()
        self.assertTrue(all(b.disabled for b in self.msg.edit.call_args.kwargs["view"].children))

    async def test_vote_waiting_for_closed_call_cannot_reopen_it(self):
        from bot import VoteView
        await self.bot.on_voice_state_update(self.member, self.outside, self.inside)
        interaction = SimpleNamespace(message=self.msg, guild_id=1, response=AsyncMock(),
                                      followup=AsyncMock(), edit_original_response=AsyncMock())
        lock = self.bot._voice_locks.setdefault((1, 10), asyncio.Lock())
        async with lock:
            vote = asyncio.create_task(VoteView(self.bot)._handle_vote(interaction, "now"))
            await asyncio.sleep(0)
            await self.bot._finalize_session(self.guild, self.voice)
        await vote
        interaction.followup.send.assert_awaited_once()
        interaction.edit_original_response.assert_not_awaited()

    async def test_vote_and_channel_deletion(self):
        from bot import VoteView
        await self.bot.on_voice_state_update(self.member, self.outside, self.inside)
        interaction = SimpleNamespace(message=self.msg, guild_id=1, guild=self.guild,
                                      user=SimpleNamespace(mention="<@5>"), response=AsyncMock(),
                                      edit_original_response=AsyncMock())
        await VoteView(self.bot)._handle_vote(interaction, "now")
        interaction.edit_original_response.assert_awaited_once()
        self.voice.guild = self.guild
        await self.bot.on_guild_channel_delete(self.voice)
        self.assertFalse(self.bot.calls.active_calls)
        self.assertIn("<@5>", [f.value for f in self.msg.edit.call_args.kwargs["embed"].fields])

    async def test_button_recovers_active_panel_after_restart(self):
        from bot import VoteView
        await self.bot.on_voice_state_update(self.member, self.outside, self.inside)
        self.msg.embeds = [self.channel.send.call_args.kwargs["embed"]]
        self.msg.author = SimpleNamespace(id=999)
        self.msg.channel = self.channel
        self.bot._connection.user = SimpleNamespace(id=999)
        self.bot.calls = CallManager()
        interaction = SimpleNamespace(
            message=self.msg, guild_id=1, guild=self.guild,
            user=SimpleNamespace(mention="<@5>"), response=AsyncMock(),
            followup=AsyncMock(), edit_original_response=AsyncMock(),
        )
        await VoteView(self.bot)._handle_vote(interaction, "now")
        interaction.edit_original_response.assert_awaited_once()
        self.assertIn("<@5>", self.bot.calls.get_session_by_message(self.msg.id).votes["now"])

    async def test_button_does_not_revive_empty_panel(self):
        from bot import VoteView
        await self.bot.on_voice_state_update(self.member, self.outside, self.inside)
        self.msg.embeds = [self.channel.send.call_args.kwargs["embed"]]
        self.msg.author = SimpleNamespace(id=999)
        self.msg.channel = self.channel
        self.bot._connection.user = SimpleNamespace(id=999)
        self.bot.calls = CallManager()
        self.voice.members = []
        interaction = SimpleNamespace(message=self.msg, guild_id=1, guild=self.guild,
                                      response=AsyncMock(), followup=AsyncMock(), edit_original_response=AsyncMock())
        await VoteView(self.bot)._handle_vote(interaction, "now")
        interaction.followup.send.assert_awaited_once()
        self.assertFalse(self.bot.calls.active_calls)

    async def test_two_joins_in_same_gateway_batch_notify_once(self):
        self.guild.voice_channels = [self.voice]
        self.guild.stage_channels = []
        self.voice.members = []
        await self.bot.on_guild_available(self.guild)
        second = SimpleNamespace(id=6, bot=False, guild=self.guild, display_name="Bob")
        self.voice.members = [self.member, second]
        for member in self.voice.members:
            await self.bot.on_voice_state_update(member, self.outside, self.inside)
        self.channel.send.assert_awaited_once()
        self.assertEqual(self.bot.calls.get_active_session(1, 10).started_by_name, "Alice")
        self.voice.members = []
        await self.bot.on_guild_available(self.guild)
        self.assertFalse(self.bot.calls.active_calls)

    async def test_no_notification_for_already_occupied_vc(self):
        self.guild.voice_channels = [self.voice]
        self.guild.stage_channels = []
        await self.bot.on_guild_available(self.guild)
        second = SimpleNamespace(id=6, bot=False, guild=self.guild, display_name="Bob")
        self.voice.members.append(second)
        await self.bot.on_voice_state_update(second, self.outside, self.inside)
        self.channel.send.assert_not_awaited()

    async def test_simultaneous_toggles_cancel_out(self):
        from bot import VCNotifyGroup
        group = VCNotifyGroup(self.bot)
        async def toggle():
            interaction = SimpleNamespace(guild=self.guild, response=AsyncMock(), followup=AsyncMock())
            await group.toggle_enabled.callback(group, interaction)
        await asyncio.gather(toggle(), toggle())
        self.assertTrue(self.store.get_guild_config(1)["enabled"])

    async def test_readiness_tracks_disconnect_and_resume(self):
        from keep_alive import app, discord_ready
        self.addCleanup(discord_ready.clear)
        client = app.test_client()
        await self.bot.on_disconnect()
        self.assertEqual(client.get("/ready").status_code, 503)
        await self.bot.on_resumed()
        self.assertEqual(client.get("/ready").status_code, 200)

    async def test_invalid_target_preserves_channel(self):
        from bot import VCNotifyGroup
        interaction = SimpleNamespace(guild=self.guild, response=AsyncMock())
        group = VCNotifyGroup(self.bot)
        await group.set_channel.callback(group, interaction, SimpleNamespace(id=99))
        interaction.response.send_message.assert_awaited_once()
        self.assertEqual(self.store.get_guild_config(1)["notify_channel_id"], 20)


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

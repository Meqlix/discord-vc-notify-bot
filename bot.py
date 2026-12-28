"""Multi-server Discord VC notification bot with live participant tracking and voting."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

from call_state import CHOICES, CallManager, CallSession
from config_store import ConfigStore
from keep_alive import keep_alive

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("vc-notify-bot")

CHOICE_LABELS: dict[str, str] = dict(CHOICES)


def format_duration(seconds: float) -> str:
    """Format elapsed seconds into a human-readable Japanese duration string."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}時間{minutes}分"
    if minutes > 0:
        return f"{minutes}分"
    return f"{secs}秒"


def _human_members(channel: discord.VoiceChannel | discord.StageChannel | None) -> list[discord.Member]:
    if channel is None:
        return []
    return [m for m in channel.members if not m.bot]


def _embed_name_list(names: list[str], limit: int = 900) -> str:
    if not names:
        return "なし"
    shown: list[str] = []
    length = 0
    for name in names:
        separator = 1 if shown else 0
        if length + separator + len(name) > limit:
            break
        shown.append(name)
        length += separator + len(name)
    remaining = len(names) - len(shown)
    if remaining:
        suffix = f"、ほか{remaining}人"
        while shown and length + len(suffix) > limit:
            removed = shown.pop()
            length -= len(removed) + (1 if shown else 0)
            remaining += 1
            suffix = f"、ほか{remaining}人"
        return ("、".join(shown) + suffix) if shown else f"ほか{remaining}人"
    return "、".join(shown)


def make_active_embed(
    session: CallSession,
    vc: discord.VoiceChannel | discord.StageChannel | None,
    members: list[discord.Member],
) -> discord.Embed:
    vc_display = vc.mention if vc is not None else "不明なVC"
    started_ts = int(session.started_at)
    embed = discord.Embed(
        title="📞 通話はじまったよ！",
        description=f"{vc_display} に **{session.started_by_name}** さんが入室しました。\nいつ来れそうですか？",
        color=0x00FFCC,
    )

    if members:
        member_text = _embed_name_list([m.display_name for m in members])
        embed.add_field(
            name=f"👥 現在の参加者 ({len(members)}人)",
            value=member_text,
            inline=False,
        )
    else:
        embed.add_field(
            name="👥 現在の参加者 (0人)",
            value="なし",
            inline=False,
        )

    embed.add_field(
        name="🕒 開始時刻",
        value=f"<t:{started_ts}:T>（<t:{started_ts}:R>）",
        inline=False,
    )

    for key, label in CHOICES:
        voters = sorted(session.votes.get(key, set()))
        value = _embed_name_list(voters)
        embed.add_field(name=label, value=value, inline=False)

    return embed


def make_ended_embed(
    session: CallSession,
    vc_name: str,
    duration_seconds: float,
) -> discord.Embed:
    embed = discord.Embed(
        title="📴 通話が終了しました",
        description=f"**{vc_name}** の通話は終了しました。",
        color=0x808080,
    )
    embed.add_field(
        name="⏱ 通話時間",
        value=format_duration(duration_seconds),
        inline=True,
    )
    embed.add_field(
        name="🙋 最初の入室者",
        value=session.started_by_name,
        inline=True,
    )
    for key, label in CHOICES:
        voters = sorted(session.votes.get(key, set()))
        if voters:
            embed.add_field(name=label, value=_embed_name_list(voters), inline=False)
    return embed


def make_allowed_mentions(config: dict) -> discord.AllowedMentions:
    mode = config.get("mention_mode", "none")
    if mode in ("everyone", "here"):
        return discord.AllowedMentions(everyone=True, roles=False, users=True)
    if mode == "role":
        role_id = config.get("mention_role_id")
        if role_id:
            return discord.AllowedMentions(
                everyone=False,
                roles=[discord.Object(id=int(role_id))],
                users=True,
            )
    return discord.AllowedMentions(everyone=False, roles=False, users=True)


def resolve_notify_channel(
    guild: discord.Guild,
    config: dict,
) -> discord.TextChannel | None:
    me = guild.me
    if me is None:
        return None

    configured_id = config.get("notify_channel_id")
    if configured_id:
        ch = guild.get_channel(int(configured_id))
        if isinstance(ch, discord.TextChannel):
            perms = ch.permissions_for(me)
            if perms.send_messages and perms.embed_links:
                return ch
        return None

    for ch in guild.text_channels:
        perms = ch.permissions_for(me)
        if perms.send_messages and perms.embed_links:
            return ch
    return None


class VoteView(discord.ui.View):
    """Persistent vote button view shared across servers."""

    def __init__(self, bot: VCNotifyBot, disabled: bool = False) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        if disabled:
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True

    async def _handle_vote(self, interaction: discord.Interaction, choice_key: str | None) -> None:
        if interaction.message is None:
            return

        if choice_key is None:
            session = self.bot.calls.cancel_vote(
                interaction.message.id,
                interaction.user.mention,
            )
        else:
            session = self.bot.calls.register_vote(
                interaction.message.id,
                interaction.user.mention,
                choice_key,
            )

        if session is None:
            await interaction.response.send_message(
                "この通話通知はすでに終了しているか、Bot再起動によりリセットされました。",
                ephemeral=True,
            )
            return

        vc = interaction.guild.get_channel(session.vc_id) if interaction.guild else None
        vc_channel = vc if isinstance(vc, (discord.VoiceChannel, discord.StageChannel)) else None
        members = _human_members(vc_channel)

        await interaction.response.edit_message(
            embed=make_active_embed(session, vc_channel, members),
            view=VoteView(self.bot),
        )

    @discord.ui.button(
        label="① 今すぐ(15分以内)",
        style=discord.ButtonStyle.green,
        custom_id="vc_vote:now",
        row=0,
    )
    async def btn_now(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._handle_vote(interaction, "now")

    @discord.ui.button(
        label="② 15分〜1時間後",
        style=discord.ButtonStyle.blurple,
        custom_id="vc_vote:later",
        row=0,
    )
    async def btn_later(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._handle_vote(interaction, "later")

    @discord.ui.button(
        label="③ 1〜3時間後",
        style=discord.ButtonStyle.gray,
        custom_id="vc_vote:much_later",
        row=0,
    )
    async def btn_much_later(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._handle_vote(interaction, "much_later")

    @discord.ui.button(
        label="④ 3時間以上後",
        style=discord.ButtonStyle.red,
        custom_id="vc_vote:long_later",
        row=0,
    )
    async def btn_long_later(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._handle_vote(interaction, "long_later")

    @discord.ui.button(
        label="✖ 取消",
        style=discord.ButtonStyle.secondary,
        custom_id="vc_vote:cancel",
        row=1,
    )
    async def btn_cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._handle_vote(interaction, None)


class VCNotifyGroup(app_commands.Group):
    """Slash command group for configuring VC notifications per server."""

    def __init__(self, bot: VCNotifyBot) -> None:
        super().__init__(name="vcnotify", description="VC通知Botの設定")
        self.bot = bot

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            msg = "このコマンドを実行するには「サーバー管理」権限が必要です。"
        else:
            logger.exception("Command error: %s", error)
            msg = "コマンドの実行中にエラーが発生しました。"

        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="channel", description="VC通知を送るテキストチャンネルを設定します")
    @app_commands.describe(channel="通知先のテキストチャンネル（省略時はコマンドを実行したチャンネル）")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def set_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        assert interaction.guild is not None
        if channel is None:
            if not isinstance(interaction.channel, discord.TextChannel):
                await interaction.response.send_message(
                    "このチャンネルはテキストチャンネルではないため設定できません。通知先のチャンネルを指定してください。",
                    ephemeral=True,
                )
                return
            target = interaction.channel
        else:
            target = channel

        await interaction.response.defer(ephemeral=True)
        await self.bot.update_guild_config(
            interaction.guild.id,
            notify_channel_id=target.id,
        )
        await interaction.followup.send(
            f"通知チャンネルを {target.mention} に設定しました。",
            ephemeral=True,
        )

    @app_commands.command(name="mention", description="通知時のメンション設定を変更します")
    @app_commands.describe(
        mode="メンションの種類",
        role="mode が role のときにメンションするロール",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def set_mention(
        self,
        interaction: discord.Interaction,
        mode: Literal["none", "here", "everyone", "role"],
        role: discord.Role | None = None,
    ) -> None:
        assert interaction.guild is not None
        if mode == "role" and role is None:
            await interaction.response.send_message(
                "`mode` を `role` にする場合は、`role` オプションでロールを指定してください。",
                ephemeral=True,
            )
            return

        role_id = role.id if (mode == "role" and role is not None) else None
        await interaction.response.defer(ephemeral=True)
        cfg = await self.bot.update_guild_config(
            interaction.guild.id,
            mention_mode=mode,
            mention_role_id=role_id,
        )
        mention_preview = ConfigStore.format_mention(cfg) or "なし"
        await interaction.followup.send(
            f"メンション設定を `{mode}`（{mention_preview}）に更新しました。",
            ephemeral=True,
        )

    @app_commands.command(name="exclude", description="指定したVCを通知対象から除外/解除します")
    @app_commands.describe(voice_channel="除外または解除するボイスチャンネル")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def toggle_exclude(
        self,
        interaction: discord.Interaction,
        voice_channel: discord.VoiceChannel,
    ) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)
        added = await self.bot.toggle_excluded_vc(
            interaction.guild.id,
            voice_channel.id,
        )
        if added:
            msg = f"{voice_channel.mention} を通知の**除外リストに追加**しました。"
        else:
            msg = f"{voice_channel.mention} を通知の**除外リストから解除**しました。"
        await interaction.followup.send(msg, ephemeral=True)

    @app_commands.command(name="cooldown", description="同じVCで連続通知しないクールダウン秒数を設定します")
    @app_commands.describe(seconds="クールダウン秒数 (0〜3600)")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def set_cooldown(
        self,
        interaction: discord.Interaction,
        seconds: app_commands.Range[int, 0, 3600],
    ) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)
        await self.bot.update_guild_config(
            interaction.guild.id,
            cooldown_seconds=seconds,
        )
        await interaction.followup.send(
            f"クールダウンを **{seconds}秒** に設定しました。",
            ephemeral=True,
        )

    @app_commands.command(name="toggle", description="このサーバーのVC通知を有効/無効に切り替えます")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def toggle_enabled(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        cfg = self.bot.config_store.get_guild_config(interaction.guild.id)
        new_state = not cfg["enabled"]
        await interaction.response.defer(ephemeral=True)
        await self.bot.update_guild_config(
            interaction.guild.id,
            enabled=new_state,
        )
        label = "有効" if new_state else "無効"
        await interaction.followup.send(
            f"このサーバーのVC通知を **{label}** にしました。",
            ephemeral=True,
        )

    @app_commands.command(name="test", description="設定中の通知チャンネルへテスト通知を送信します")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def send_test(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        cfg = self.bot.config_store.get_guild_config(interaction.guild.id)
        channel = resolve_notify_channel(interaction.guild, cfg)
        if channel is None:
            await interaction.response.send_message(
                "設定した通知チャンネルに送信できません。チャンネルの存在とBotの権限を確認してください。",
                ephemeral=True,
            )
            return

        test_session = CallSession(
            guild_id=interaction.guild.id,
            vc_id=0,
            text_channel_id=channel.id,
            message_id=0,
            started_by_name=interaction.user.display_name,
            started_at=time.time(),
        )

        embed = make_active_embed(test_session, None, [])
        embed.title = "🧪 テスト通知（通話はじまったよ！）"
        embed.set_footer(text="これは /vcnotify test によるテストメッセージです。")

        mention = ConfigStore.format_mention(cfg)
        await interaction.response.defer(ephemeral=True)
        try:
            await channel.send(
                content=mention or None,
                embed=embed,
                view=VoteView(self.bot, disabled=True),
                allowed_mentions=make_allowed_mentions(cfg),
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            await interaction.followup.send(
                f"{channel.mention} への送信に失敗しました: {exc}",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"{channel.mention} にテスト通知を送信しました。",
            ephemeral=True,
        )

    @app_commands.command(name="status", description="このサーバーの現在のVC通知設定を表示します")
    @app_commands.guild_only()
    async def show_status(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        cfg = self.bot.config_store.get_guild_config(interaction.guild.id)

        notify_ch = (
            interaction.guild.get_channel(int(cfg["notify_channel_id"]))
            if cfg["notify_channel_id"]
            else None
        )
        notify_text = (
            notify_ch.mention if notify_ch else
            f"設定済み（ID: {cfg['notify_channel_id']}、チャンネルを取得できません）"
            if cfg["notify_channel_id"] else "自動選択（最初に送信可能なチャンネル）"
        )

        mention_mode = cfg["mention_mode"]
        mention_preview = ConfigStore.format_mention(cfg)
        mention_text = f"`{mention_mode}`（{mention_preview}）" if mention_preview else f"`{mention_mode}`（メンションなし）"

        excluded_mentions = []
        for vc_id in cfg["excluded_vc_ids"]:
            vc = interaction.guild.get_channel(int(vc_id))
            excluded_mentions.append(vc.mention if vc else f"`{vc_id}`")
        excluded_text = "、".join(excluded_mentions) if excluded_mentions else "なし"

        embed = discord.Embed(
            title="⚙️ VC通知Bot 現在の設定",
            color=0x5865F2 if cfg["enabled"] else 0x808080,
        )
        embed.add_field(name="通知機能", value="✅ 有効" if cfg["enabled"] else "⛔ 無効", inline=True)
        embed.add_field(name="クールダウン", value=f"{cfg['cooldown_seconds']}秒", inline=True)
        embed.add_field(name="メンション", value=mention_text, inline=True)
        embed.add_field(name="通知チャンネル", value=notify_text, inline=False)
        embed.add_field(name="除外VC", value=excluded_text, inline=False)
        embed.add_field(
            name="設定コマンド",
            value="`/vcnotify channel`, `mention`, `exclude`, `cooldown`, `toggle`, `test`",
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


class VCNotifyBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.voice_states = True
        intents.guilds = True
        intents.members = True
        super().__init__(command_prefix="!", intents=intents)

        self.config_store = ConfigStore()
        self.calls = CallManager()
        self._config_lock = asyncio.Lock()
        self._voice_locks: dict[tuple[int, int], asyncio.Lock] = {}

    async def update_guild_config(self, guild_id: int, **kwargs: object) -> dict:
        async with self._config_lock:
            return await asyncio.to_thread(self.config_store.update_guild_config, guild_id, **kwargs)

    async def toggle_excluded_vc(self, guild_id: int, vc_id: int) -> bool:
        async with self._config_lock:
            return await asyncio.to_thread(self.config_store.toggle_excluded_vc, guild_id, vc_id)

    async def setup_hook(self) -> None:
        self.add_view(VoteView(self))
        self.tree.add_command(VCNotifyGroup(self))
        synced = await self.tree.sync()
        logger.info("Synced %d slash command(s).", len(synced))

    async def on_ready(self) -> None:
        logger.info("Logged in as %s (guilds: %d)", self.user, len(self.guilds))

    async def _fetch_session_message(
        self,
        guild: discord.Guild,
        session: CallSession,
    ) -> discord.Message | None:
        channel = guild.get_channel(session.text_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return None
        try:
            return await channel.fetch_message(session.message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None

    async def _update_session_embed(
        self,
        guild: discord.Guild,
        session: CallSession,
        vc: discord.VoiceChannel | discord.StageChannel,
        members: list[discord.Member],
    ) -> None:
        message = await self._fetch_session_message(guild, session)
        if message is None:
            return
        try:
            await message.edit(
                embed=make_active_embed(session, vc, members),
                view=VoteView(self),
            )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            logger.warning("Failed to update active call message in guild %s: %s", guild.id, exc)

    async def _finalize_session(
        self,
        guild: discord.Guild,
        vc: discord.VoiceChannel | discord.StageChannel,
    ) -> None:
        session = self.calls.end_session(guild.id, vc.id)
        if session is None:
            return
        message = await self._fetch_session_message(guild, session)
        if message is None:
            return
        duration = time.time() - session.started_at
        try:
            await message.edit(
                embed=make_ended_embed(session, vc.name, duration),
                view=VoteView(self, disabled=True),
            )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            logger.warning("Failed to finalize call message in guild %s: %s", guild.id, exc)

    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        if before.channel == after.channel:
            return

        keys = sorted({(member.guild.id, channel.id) for channel in (before.channel, after.channel) if channel is not None})
        locks = [self._voice_locks.setdefault(key, asyncio.Lock()) for key in keys]
        acquired: list[asyncio.Lock] = []
        try:
            for lock in locks:
                await lock.acquire()
                acquired.append(lock)
            await self._handle_voice_state_update(member, before, after)
        finally:
            for lock in reversed(acquired):
                lock.release()

    async def _handle_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:

        guild = member.guild

        # Handle leaving / moving out of previous VC
        if before.channel is not None:
            session = self.calls.get_active_session(guild.id, before.channel.id)
            if session is not None:
                remaining = _human_members(before.channel)
                if not remaining:
                    await self._finalize_session(guild, before.channel)
                else:
                    await self._update_session_embed(guild, session, before.channel, remaining)

        # Handle joining / moving into next VC
        if after.channel is not None:
            humans = _human_members(after.channel)
            session = self.calls.get_active_session(guild.id, after.channel.id)
            if session is not None:
                await self._update_session_embed(guild, session, after.channel, humans)
                return

            if len(humans) != 1:
                return

            cfg = self.config_store.get_guild_config(guild.id)
            if not cfg["enabled"]:
                return
            if guild.afk_channel is not None and after.channel.id == guild.afk_channel.id:
                return
            if after.channel.id in cfg["excluded_vc_ids"]:
                return
            if self.calls.is_on_cooldown(guild.id, after.channel.id, cfg["cooldown_seconds"]):
                return

            channel = resolve_notify_channel(guild, cfg)
            if channel is None:
                logger.warning("No sendable text channel found in guild %s", guild.id)
                return

            started_at = time.time()
            temp_session = CallSession(
                guild_id=guild.id,
                vc_id=after.channel.id,
                text_channel_id=channel.id,
                message_id=0,
                started_by_name=member.display_name,
                started_at=started_at,
            )
            mention = ConfigStore.format_mention(cfg)

            try:
                msg = await channel.send(
                    content=mention or None,
                    embed=make_active_embed(temp_session, after.channel, humans),
                    view=VoteView(self),
                    allowed_mentions=make_allowed_mentions(cfg),
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning(
                    "Failed to send VC notification in guild %s channel %s: %s",
                    guild.id,
                    channel.id,
                    exc,
                )
                return

            self.calls.start_session(
                guild_id=guild.id,
                vc_id=after.channel.id,
                text_channel_id=channel.id,
                message_id=msg.id,
                started_by_name=member.display_name,
                started_at=started_at,
            )
            self.calls.mark_notified(guild.id, after.channel.id, now=started_at)


def main() -> None:
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        print(
            "エラー: 環境変数 DISCORD_TOKEN が設定されていません。"
            " .env ファイルまたは実行環境に設定してから再起動してください。",
            file=sys.stderr,
        )
        sys.exit(1)

    keep_alive()
    bot = VCNotifyBot()
    bot.run(token)


if __name__ == "__main__":
    main()


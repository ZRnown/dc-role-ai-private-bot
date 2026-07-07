import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv
from openai import AsyncOpenAI


load_dotenv()

DB_PATH = os.getenv("DB_PATH", "discord_bot.db")
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

ENV_GUILD_ID = int(os.getenv("GUILD_ID", "0") or "0")
ENV_REVIEW_CHANNEL_ID = int(os.getenv("REVIEW_CHANNEL_ID", "0") or "0")
ENV_PRIVATE_CATEGORY_ID = int(os.getenv("PRIVATE_CATEGORY_ID", "0") or "0")
ENV_ADMIN_ROLE_ID = int(os.getenv("ADMIN_ROLE_ID", "0") or "0")
ENV_DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
ENV_DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
ENV_DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
ENV_AI_SYSTEM_PROMPT = os.getenv(
    "AI_SYSTEM_PROMPT",
    "你是 Discord 服务器里的中文 AI 助手。回答要简洁、友好、直接。",
)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return now_utc().isoformat()


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def init_db() -> None:
    with connect_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id INTEGER PRIMARY KEY,
                review_channel_id INTEGER,
                private_category_id INTEGER,
                admin_role_id INTEGER,
                deepseek_api_key TEXT,
                deepseek_base_url TEXT,
                deepseek_model TEXT,
                ai_system_prompt TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS role_configs (
                role_id INTEGER PRIMARY KEY,
                role_name TEXT NOT NULL,
                duration_days INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS role_claims (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                claimed_at TEXT NOT NULL,
                expires_at TEXT,
                UNIQUE(user_id, role_id)
            );

            CREATE TABLE IF NOT EXISTS private_channel_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reason TEXT,
                channel_id INTEGER,
                created_at TEXT NOT NULL,
                reviewed_at TEXT,
                reviewer_id INTEGER,
                review_note TEXT
            );
            """
        )
        ensure_column(conn, "role_configs", "guild_id", "guild_id INTEGER DEFAULT 0")
        ensure_column(conn, "role_claims", "guild_id", "guild_id INTEGER DEFAULT 0")


@dataclass
class GuildSettings:
    guild_id: int
    review_channel_id: int
    private_category_id: int
    admin_role_id: int
    deepseek_api_key: str
    deepseek_base_url: str
    deepseek_model: str
    ai_system_prompt: str


@dataclass
class RoleConfig:
    role_id: int
    role_name: str
    duration_days: Optional[int]


def default_settings(guild_id: int = 0) -> GuildSettings:
    return GuildSettings(
        guild_id=guild_id,
        review_channel_id=ENV_REVIEW_CHANNEL_ID,
        private_category_id=ENV_PRIVATE_CATEGORY_ID,
        admin_role_id=ENV_ADMIN_ROLE_ID,
        deepseek_api_key=ENV_DEEPSEEK_API_KEY,
        deepseek_base_url=ENV_DEEPSEEK_BASE_URL,
        deepseek_model=ENV_DEEPSEEK_MODEL,
        ai_system_prompt=ENV_AI_SYSTEM_PROMPT,
    )


def get_settings(guild_id: Optional[int]) -> GuildSettings:
    if not guild_id:
        return default_settings(0)
    with connect_db() as conn:
        row = conn.execute("SELECT * FROM guild_settings WHERE guild_id = ?", (guild_id,)).fetchone()
    base = default_settings(guild_id)
    if not row:
        return base
    return GuildSettings(
        guild_id=guild_id,
        review_channel_id=row["review_channel_id"] or base.review_channel_id,
        private_category_id=row["private_category_id"] or base.private_category_id,
        admin_role_id=row["admin_role_id"] or base.admin_role_id,
        deepseek_api_key=row["deepseek_api_key"] or base.deepseek_api_key,
        deepseek_base_url=row["deepseek_base_url"] or base.deepseek_base_url,
        deepseek_model=row["deepseek_model"] or base.deepseek_model,
        ai_system_prompt=row["ai_system_prompt"] or base.ai_system_prompt,
    )


def upsert_settings(guild_id: int, **values: object) -> None:
    if not values:
        return
    allowed = {
        "review_channel_id",
        "private_category_id",
        "admin_role_id",
        "deepseek_api_key",
        "deepseek_base_url",
        "deepseek_model",
        "ai_system_prompt",
    }
    filtered = {key: value for key, value in values.items() if key in allowed}
    if not filtered:
        return

    now = iso_now()
    columns = ["guild_id", *filtered.keys(), "created_at", "updated_at"]
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(f"{key} = excluded.{key}" for key in filtered)
    params = [guild_id, *filtered.values(), now, now]
    with connect_db() as conn:
        conn.execute(
            f"""
            INSERT INTO guild_settings ({", ".join(columns)})
            VALUES ({placeholders})
            ON CONFLICT(guild_id) DO UPDATE SET
                {updates},
                updated_at = excluded.updated_at
            """,
            params,
        )


def upsert_role_config(guild_id: int, role: discord.Role, duration_days: Optional[int]) -> None:
    with connect_db() as conn:
        conn.execute(
            """
            INSERT INTO role_configs (guild_id, role_id, role_name, duration_days, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(role_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                role_name = excluded.role_name,
                duration_days = excluded.duration_days,
                updated_at = excluded.updated_at
            """,
            (guild_id, role.id, role.name, duration_days, iso_now(), iso_now()),
        )


def delete_role_config(role_id: int) -> None:
    with connect_db() as conn:
        conn.execute("DELETE FROM role_configs WHERE role_id = ?", (role_id,))


def list_role_configs(guild_id: int) -> list[RoleConfig]:
    with connect_db() as conn:
        rows = conn.execute(
            """
            SELECT role_id, role_name, duration_days
            FROM role_configs
            WHERE guild_id IN (?, 0)
            ORDER BY rowid
            """,
            (guild_id,),
        ).fetchall()
    return [RoleConfig(row["role_id"], row["role_name"], row["duration_days"]) for row in rows]


def get_role_config(role_id: int) -> Optional[RoleConfig]:
    with connect_db() as conn:
        row = conn.execute(
            "SELECT role_id, role_name, duration_days FROM role_configs WHERE role_id = ?",
            (role_id,),
        ).fetchone()
    if not row:
        return None
    return RoleConfig(row["role_id"], row["role_name"], row["duration_days"])


def record_role_claim(
    guild_id: int,
    user_id: int,
    role_id: int,
    duration_days: Optional[int],
) -> Optional[datetime]:
    expires_at = now_utc() + timedelta(days=duration_days) if duration_days is not None else None
    with connect_db() as conn:
        conn.execute(
            """
            INSERT INTO role_claims (guild_id, user_id, role_id, claimed_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, role_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                claimed_at = excluded.claimed_at,
                expires_at = excluded.expires_at
            """,
            (guild_id, user_id, role_id, iso_now(), expires_at.isoformat() if expires_at else None),
        )
    return expires_at


def remove_role_claim(user_id: int, role_id: int) -> None:
    with connect_db() as conn:
        conn.execute("DELETE FROM role_claims WHERE user_id = ? AND role_id = ?", (user_id, role_id))


def list_expired_claims() -> list[sqlite3.Row]:
    with connect_db() as conn:
        return conn.execute(
            """
            SELECT guild_id, user_id, role_id
            FROM role_claims
            WHERE expires_at IS NOT NULL AND expires_at <= ?
            """,
            (iso_now(),),
        ).fetchall()


def create_private_request(user_id: int, guild_id: int, reason: Optional[str]) -> int:
    with connect_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO private_channel_requests (user_id, guild_id, reason, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, guild_id, reason, iso_now()),
        )
        return int(cursor.lastrowid)


def get_private_request(request_id: int) -> Optional[sqlite3.Row]:
    with connect_db() as conn:
        return conn.execute("SELECT * FROM private_channel_requests WHERE id = ?", (request_id,)).fetchone()


def latest_pending_private_request(user_id: int, guild_id: int) -> Optional[sqlite3.Row]:
    with connect_db() as conn:
        return conn.execute(
            """
            SELECT * FROM private_channel_requests
            WHERE user_id = ? AND guild_id = ? AND status = 'pending'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id, guild_id),
        ).fetchone()


def list_pending_private_request_ids() -> list[int]:
    with connect_db() as conn:
        rows = conn.execute("SELECT id FROM private_channel_requests WHERE status = 'pending'").fetchall()
    return [int(row["id"]) for row in rows]


def mark_private_request(
    request_id: int,
    status: str,
    reviewer_id: int,
    channel_id: Optional[int] = None,
    note: Optional[str] = None,
) -> None:
    with connect_db() as conn:
        conn.execute(
            """
            UPDATE private_channel_requests
            SET status = ?, reviewer_id = ?, channel_id = ?, review_note = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (status, reviewer_id, channel_id, note, iso_now(), request_id),
        )


intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)
views_registered = False
LEGACY_PANEL_COMMANDS = [
    "config_panel",
    "config_channels",
    "config_admin",
    "config_ai",
    "config_prompt",
    "addrole",
    "removerole",
    "listroles",
    "setup_roles",
    "setup_private",
]


def require_guild(interaction: discord.Interaction) -> Optional[discord.Guild]:
    return interaction.guild


def is_reviewer(member: discord.Member) -> bool:
    settings = get_settings(member.guild.id)
    if member.guild.owner_id == member.id or member.guild_permissions.administrator:
        return True
    return bool(settings.admin_role_id and any(role.id == settings.admin_role_id for role in member.roles))


async def send_interaction_error(interaction: discord.Interaction, message: str) -> None:
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


class RoleClaimButton(discord.ui.Button):
    def __init__(self, config: RoleConfig):
        if config.duration_days is None:
            label = f"{config.role_name}（不限时）"
        else:
            label = f"{config.role_name}（{config.duration_days}天）"
        super().__init__(
            label=label[:80],
            style=discord.ButtonStyle.primary,
            custom_id=f"claim_role:{config.role_id}",
        )
        self.role_id = config.role_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await send_interaction_error(interaction, "这个按钮只能在服务器里使用。")
            return

        config = get_role_config(self.role_id)
        role = interaction.guild.get_role(self.role_id)
        if not config or not role:
            await send_interaction_error(interaction, "这个身份组配置已失效，请联系管理员重新发布面板。")
            return

        try:
            await interaction.user.add_roles(role, reason="用户点击按钮领取身份组")
        except discord.Forbidden:
            await send_interaction_error(interaction, "机器人没有权限发放这个身份组，请把机器人身份组移动到目标身份组上方。")
            return

        expires_at = record_role_claim(interaction.guild.id, interaction.user.id, role.id, config.duration_days)
        if expires_at:
            expire_text = expires_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
            await interaction.response.send_message(f"已领取 {role.mention}，到期时间：{expire_text}", ephemeral=True)
        else:
            await interaction.response.send_message(f"已领取 {role.mention}，该身份组不限时。", ephemeral=True)


class RoleClaimView(discord.ui.View):
    def __init__(self, configs: list[RoleConfig]):
        super().__init__(timeout=None)
        for config in configs[:25]:
            self.add_item(RoleClaimButton(config))


class PrivateRequestButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="申请私密频道",
            style=discord.ButtonStyle.success,
            custom_id="private_channel:request",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个按钮只能在服务器里使用。")
            return

        existing = latest_pending_private_request(interaction.user.id, interaction.guild.id)
        if existing:
            await send_interaction_error(interaction, f"你已经有一个待审核申请：#{existing['id']}。")
            return

        request_id = create_private_request(interaction.user.id, interaction.guild.id, None)
        await interaction.response.send_message(f"已提交私密频道申请 #{request_id}，请等待管理员审核。", ephemeral=True)
        await notify_reviewers(interaction.guild, interaction.user, request_id)


class PrivateRequestView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(PrivateRequestButton())


class ReviewButton(discord.ui.Button):
    def __init__(self, request_id: int, approve: bool):
        super().__init__(
            label="同意" if approve else "拒绝",
            style=discord.ButtonStyle.success if approve else discord.ButtonStyle.danger,
            custom_id=f"private_channel:{'approve' if approve else 'reject'}:{request_id}",
        )
        self.request_id = request_id
        self.approve = approve

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await send_interaction_error(interaction, "审核只能在服务器里操作。")
            return
        if not is_reviewer(interaction.user):
            await send_interaction_error(interaction, "你没有审核权限。")
            return

        request = get_private_request(self.request_id)
        if not request or request["status"] != "pending":
            await send_interaction_error(interaction, "这个申请不存在或已经被处理。")
            return

        requester = interaction.guild.get_member(request["user_id"])
        if not requester:
            try:
                requester = await interaction.guild.fetch_member(request["user_id"])
            except discord.NotFound:
                requester = None

        if not self.approve:
            mark_private_request(self.request_id, "rejected", interaction.user.id)
            await interaction.response.edit_message(
                content=f"申请 #{self.request_id} 已被 {interaction.user.mention} 拒绝。",
                embed=None,
                view=None,
            )
            if requester:
                await requester.send(f"你的私密频道申请 #{self.request_id} 已被拒绝。")
            return

        if requester is None:
            await send_interaction_error(interaction, "申请人已不在服务器，无法创建频道。")
            return

        try:
            channel = await create_private_channel(interaction.guild, requester, self.request_id)
        except discord.Forbidden:
            await send_interaction_error(interaction, "机器人没有创建或管理频道权限。")
            return

        mark_private_request(self.request_id, "approved", interaction.user.id, channel.id)
        await interaction.response.edit_message(
            content=f"申请 #{self.request_id} 已同意，频道已创建：{channel.mention}",
            embed=None,
            view=None,
        )
        await channel.send(f"{requester.mention} 你的私密频道已开通。")


class ReviewView(discord.ui.View):
    def __init__(self, request_id: int):
        super().__init__(timeout=None)
        self.add_item(ReviewButton(request_id, True))
        self.add_item(ReviewButton(request_id, False))


def build_control_panel_embed(guild: discord.Guild) -> discord.Embed:
    settings = get_settings(guild.id)
    review_channel = guild.get_channel(settings.review_channel_id) if settings.review_channel_id else None
    category = guild.get_channel(settings.private_category_id) if settings.private_category_id else None
    admin_role = guild.get_role(settings.admin_role_id) if settings.admin_role_id else None
    role_configs = list_role_configs(guild.id)

    embed = discord.Embed(title="机器人控制面板", color=discord.Color.blurple())
    embed.add_field(name="审核频道", value=review_channel.mention if review_channel else "未设置", inline=False)
    embed.add_field(name="私密频道分类", value=category.name if category else "未设置", inline=False)
    embed.add_field(name="审核身份组", value=admin_role.mention if admin_role else "未设置", inline=False)
    embed.add_field(name="DeepSeek", value="已配置" if settings.deepseek_api_key else "未配置", inline=True)
    embed.add_field(name="AI 模型", value=settings.deepseek_model, inline=True)
    embed.add_field(name="身份组按钮", value=f"{len(role_configs)} 个", inline=True)
    embed.set_footer(text="所有配置都会保存到 SQLite，除 DISCORD_TOKEN 外不用修改配置文件。")
    return embed


class ChannelConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="选择审核频道",
        channel_types=[discord.ChannelType.text],
        min_values=1,
        max_values=1,
    )
    async def review_channel_select(
        self,
        interaction: discord.Interaction,
        select: discord.ui.ChannelSelect,
    ) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        channel = select.values[0]
        upsert_settings(interaction.guild.id, review_channel_id=channel.id)
        await interaction.response.edit_message(
            content=f"已设置审核频道：{channel.mention}",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        placeholder="选择私密频道分类",
        channel_types=[discord.ChannelType.category],
        min_values=1,
        max_values=1,
    )
    async def private_category_select(
        self,
        interaction: discord.Interaction,
        select: discord.ui.ChannelSelect,
    ) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        category = select.values[0]
        upsert_settings(interaction.guild.id, private_category_id=category.id)
        await interaction.response.edit_message(
            content=f"已设置私密频道分类：{category.name}",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )


class AdminRoleConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="选择可审核私密频道申请的身份组",
        min_values=1,
        max_values=1,
    )
    async def admin_role_select(
        self,
        interaction: discord.Interaction,
        select: discord.ui.RoleSelect,
    ) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        role = select.values[0]
        upsert_settings(interaction.guild.id, admin_role_id=role.id)
        await interaction.response.edit_message(
            content=f"已设置审核身份组：{role.mention}",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )


class DeepSeekConfigModal(discord.ui.Modal, title="配置 DeepSeek"):
    api_key = discord.ui.TextInput(label="DeepSeek API Key", required=True, max_length=300)
    model = discord.ui.TextInput(label="模型", default="deepseek-chat", required=True, max_length=80)
    base_url = discord.ui.TextInput(
        label="Base URL",
        default="https://api.deepseek.com",
        required=True,
        max_length=200,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        upsert_settings(
            interaction.guild.id,
            deepseek_api_key=str(self.api_key),
            deepseek_model=str(self.model),
            deepseek_base_url=str(self.base_url),
        )
        await interaction.response.edit_message(
            content="已保存 DeepSeek 配置。",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )


class PromptConfigModal(discord.ui.Modal, title="配置 AI 提示词"):
    prompt = discord.ui.TextInput(
        label="系统提示词",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1500,
        default="你是 Discord 服务器里的中文 AI 助手。回答要简洁、友好、直接。",
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        upsert_settings(interaction.guild.id, ai_system_prompt=str(self.prompt))
        await interaction.response.edit_message(
            content="已保存 AI 系统提示词。",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )


class RoleDurationModal(discord.ui.Modal, title="设置身份组有效期"):
    days = discord.ui.TextInput(label="有效天数，填 0 表示不限时", default="0", required=True, max_length=6)

    def __init__(self, role_id: int):
        super().__init__()
        self.role_id = role_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        role = interaction.guild.get_role(self.role_id)
        if not role:
            await send_interaction_error(interaction, "找不到刚才选择的身份组。")
            return
        try:
            days_value = int(str(self.days).strip())
        except ValueError:
            await send_interaction_error(interaction, "有效天数必须是整数。")
            return
        if days_value < 0:
            await send_interaction_error(interaction, "有效天数不能小于 0。")
            return
        upsert_role_config(interaction.guild.id, role, None if days_value == 0 else days_value)
        text = "不限时" if days_value == 0 else f"{days_value} 天"
        await interaction.response.edit_message(
            content=f"已保存身份组：{role.mention}，有效期：{text}。",
            embed=build_role_config_embed(interaction.guild),
            view=RoleConfigView(),
        )


def build_role_config_embed(guild: discord.Guild) -> discord.Embed:
    configs = list_role_configs(guild.id)
    embed = discord.Embed(title="身份组领取配置", color=discord.Color.green())
    if not configs:
        embed.description = "还没有配置身份组。"
        return embed
    lines = []
    for config in configs:
        role = guild.get_role(config.role_id)
        duration = "不限时" if config.duration_days is None else f"{config.duration_days} 天"
        lines.append(f"- {(role.mention if role else config.role_name)}：{duration}")
    embed.description = "\n".join(lines)
    return embed


class RoleConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        self.selected_role_id: Optional[int] = None

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="选择要配置领取按钮的身份组",
        min_values=1,
        max_values=1,
    )
    async def role_select(self, interaction: discord.Interaction, select: discord.ui.RoleSelect) -> None:
        role = select.values[0]
        self.selected_role_id = role.id
        await interaction.response.edit_message(
            content=f"已选择 {role.mention}，请选择有效期或删除配置。",
            embed=build_role_config_embed(interaction.guild),
            view=self,
        )

    @discord.ui.button(label="不限时", style=discord.ButtonStyle.success)
    async def unlimited(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.save_duration(interaction, None)

    @discord.ui.button(label="7天", style=discord.ButtonStyle.primary)
    async def seven_days(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.save_duration(interaction, 7)

    @discord.ui.button(label="30天", style=discord.ButtonStyle.primary)
    async def thirty_days(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.save_duration(interaction, 30)

    @discord.ui.button(label="自定义天数", style=discord.ButtonStyle.secondary)
    async def custom_days(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not self.selected_role_id:
            await send_interaction_error(interaction, "请先选择一个身份组。")
            return
        await interaction.response.send_modal(RoleDurationModal(self.selected_role_id))

    @discord.ui.button(label="删除配置", style=discord.ButtonStyle.danger)
    async def remove_config(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        if not self.selected_role_id:
            await send_interaction_error(interaction, "请先选择一个身份组。")
            return
        role = interaction.guild.get_role(self.selected_role_id)
        delete_role_config(self.selected_role_id)
        await interaction.response.edit_message(
            content=f"已删除 {(role.mention if role else '该身份组')} 的领取配置。",
            embed=build_role_config_embed(interaction.guild),
            view=RoleConfigView(),
        )

    async def save_duration(self, interaction: discord.Interaction, days: Optional[int]) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        if not self.selected_role_id:
            await send_interaction_error(interaction, "请先选择一个身份组。")
            return
        role = interaction.guild.get_role(self.selected_role_id)
        if not role:
            await send_interaction_error(interaction, "找不到刚才选择的身份组。")
            return
        upsert_role_config(interaction.guild.id, role, days)
        text = "不限时" if days is None else f"{days} 天"
        await interaction.response.edit_message(
            content=f"已保存身份组：{role.mention}，有效期：{text}。",
            embed=build_role_config_embed(interaction.guild),
            view=RoleConfigView(),
        )


class ControlPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="频道/分类", style=discord.ButtonStyle.primary)
    async def channels(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            content="请选择审核频道和私密频道分类。",
            embed=None,
            view=ChannelConfigView(),
        )

    @discord.ui.button(label="审核角色", style=discord.ButtonStyle.primary)
    async def admin_role(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="请选择可审核申请的身份组。", embed=None, view=AdminRoleConfigView())

    @discord.ui.button(label="DeepSeek", style=discord.ButtonStyle.secondary)
    async def deepseek(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(DeepSeekConfigModal())

    @discord.ui.button(label="AI提示词", style=discord.ButtonStyle.secondary)
    async def prompt(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(PromptConfigModal())

    @discord.ui.button(label="身份组按钮", style=discord.ButtonStyle.success)
    async def roles(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        await interaction.response.edit_message(
            content="选择身份组后设置有效期；0 或“不限时”表示不会自动移除。",
            embed=build_role_config_embed(interaction.guild),
            view=RoleConfigView(),
        )

    @discord.ui.button(label="发布身份组面板", style=discord.ButtonStyle.success, row=1)
    async def publish_roles(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        configs = list_role_configs(interaction.guild.id)
        if not configs:
            await send_interaction_error(interaction, "还没有配置身份组。")
            return
        embed = discord.Embed(title="身份组领取", description="点击下方按钮领取对应身份组。", color=discord.Color.green())
        await interaction.channel.send(embed=embed, view=RoleClaimView(configs))
        await interaction.response.edit_message(
            content="已在当前频道发布身份组领取面板。",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )

    @discord.ui.button(label="发布私密申请面板", style=discord.ButtonStyle.success, row=1)
    async def publish_private(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.channel:
            await send_interaction_error(interaction, "找不到当前频道。")
            return
        embed = discord.Embed(
            title="私密频道申请",
            description="点击按钮提交申请，管理员或服务器主审核通过后会自动创建仅你可见的频道。",
            color=discord.Color.blurple(),
        )
        await interaction.channel.send(embed=embed, view=PrivateRequestView())
        await interaction.response.edit_message(
            content="已在当前频道发布私密频道申请面板。",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )

    @discord.ui.button(label="刷新", style=discord.ButtonStyle.secondary, row=1)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not interaction.guild:
            await send_interaction_error(interaction, "这个面板只能在服务器里使用。")
            return
        await interaction.response.edit_message(
            content="控制面板已刷新。",
            embed=build_control_panel_embed(interaction.guild),
            view=ControlPanelView(),
        )


async def create_private_channel(
    guild: discord.Guild,
    requester: discord.Member,
    request_id: int,
) -> discord.TextChannel:
    settings = get_settings(guild.id)
    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        requester: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
    }

    for role in guild.roles:
        if role.permissions.administrator:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )

    category = guild.get_channel(settings.private_category_id) if settings.private_category_id else None
    safe_name = requester.display_name.lower().replace(" ", "-")[:32]
    return await guild.create_text_channel(
        name=f"private-{safe_name}-{request_id}",
        overwrites=overwrites,
        category=category if isinstance(category, discord.CategoryChannel) else None,
        reason=f"私密频道申请 #{request_id} 已审核通过",
    )


async def notify_reviewers(guild: discord.Guild, user: discord.abc.User, request_id: int) -> None:
    settings = get_settings(guild.id)
    channel = guild.get_channel(settings.review_channel_id) if settings.review_channel_id else None
    if channel is None:
        channel = guild.system_channel
    if channel is None or not isinstance(channel, discord.abc.Messageable):
        try:
            owner = guild.owner or await guild.fetch_member(guild.owner_id)
            await owner.send(f"{user.mention} 提交了私密频道申请 #{request_id}，但服务器没有可用审核频道。")
        except Exception:
            pass
        return

    mention = ""
    if settings.admin_role_id:
        role = guild.get_role(settings.admin_role_id)
        mention = role.mention if role else ""
    owner_mention = f"<@{guild.owner_id}>" if guild.owner_id else ""
    embed = discord.Embed(
        title="私密频道申请",
        description=f"申请人：{user.mention}\n申请编号：#{request_id}",
        color=discord.Color.blurple(),
        timestamp=now_utc(),
    )
    await channel.send(
        content=" ".join(part for part in [mention, owner_mention] if part),
        embed=embed,
        view=ReviewView(request_id),
        allowed_mentions=discord.AllowedMentions(roles=True, users=True),
    )


async def ask_ai(prompt: str, user_name: str, guild_id: Optional[int]) -> str:
    settings = get_settings(guild_id)
    if not settings.deepseek_api_key:
        return "还没有配置 DeepSeek API Key。管理员可用 `/config_ai` 配置。"

    client = AsyncOpenAI(api_key=settings.deepseek_api_key, base_url=settings.deepseek_base_url)
    response = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=[
            {"role": "system", "content": settings.ai_system_prompt},
            {"role": "user", "content": f"{user_name}: {prompt}"},
        ],
        temperature=0.7,
        max_tokens=900,
    )
    content = response.choices[0].message.content
    return content or "我没有生成有效回复。"


async def send_long_message(target: discord.abc.Messageable, content: str) -> None:
    chunks = [content[i : i + 1900] for i in range(0, len(content), 1900)] or ["（空回复）"]
    for chunk in chunks:
        await target.send(chunk)


@bot.event
async def on_ready() -> None:
    global views_registered
    init_db()
    for command_name in LEGACY_PANEL_COMMANDS:
        bot.tree.remove_command(command_name)
    if not views_registered:
        bot.add_view(PrivateRequestView())
        for guild in bot.guilds:
            configs = list_role_configs(guild.id)
            if configs:
                bot.add_view(RoleClaimView(configs))
        for request_id in list_pending_private_request_ids():
            bot.add_view(ReviewView(request_id))
        views_registered = True
    if ENV_GUILD_ID:
        guild = discord.Object(id=ENV_GUILD_ID)
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
    else:
        await bot.tree.sync()
    if not expire_role_claims.is_running():
        expire_role_claims.start()
    print(f"Logged in as {bot.user} ({bot.user.id if bot.user else 'unknown'})")


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author.bot:
        return

    should_reply = isinstance(message.channel, discord.DMChannel)
    if bot.user and bot.user.mentioned_in(message):
        should_reply = True

    await bot.process_commands(message)
    if not should_reply:
        return

    prompt = message.content
    if bot.user:
        prompt = prompt.replace(bot.user.mention, "").strip()
    if not prompt:
        prompt = "你好"

    guild_id = message.guild.id if message.guild else None
    async with message.channel.typing():
        try:
            reply = await ask_ai(prompt, message.author.display_name, guild_id)
        except Exception as exc:
            reply = f"AI 接口调用失败：{exc}"
    await send_long_message(message.channel, reply)


@tasks.loop(minutes=1)
async def expire_role_claims() -> None:
    for claim in list_expired_claims():
        guild_id = claim["guild_id"] or ENV_GUILD_ID
        guild = bot.get_guild(guild_id)
        if not guild:
            continue
        member = guild.get_member(claim["user_id"])
        role = guild.get_role(claim["role_id"])
        if not role:
            remove_role_claim(claim["user_id"], claim["role_id"])
            continue
        if not member:
            continue
        if role in member.roles:
            try:
                await member.remove_roles(role, reason="限时身份组到期")
            except discord.Forbidden:
                continue
        remove_role_claim(claim["user_id"], claim["role_id"])


@expire_role_claims.before_loop
async def before_expire_role_claims() -> None:
    await bot.wait_until_ready()


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    if isinstance(error, app_commands.MissingPermissions):
        await send_interaction_error(interaction, "你没有权限使用这个命令。")
    else:
        await send_interaction_error(interaction, f"命令执行失败：{error}")


@bot.tree.command(name="config_panel", description="查看当前机器人控制面板配置")
@app_commands.checks.has_permissions(administrator=True)
async def config_panel(interaction: discord.Interaction) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    settings = get_settings(guild.id)
    review_channel = guild.get_channel(settings.review_channel_id) if settings.review_channel_id else None
    category = guild.get_channel(settings.private_category_id) if settings.private_category_id else None
    admin_role = guild.get_role(settings.admin_role_id) if settings.admin_role_id else None
    embed = discord.Embed(title="机器人控制面板", color=discord.Color.blurple())
    embed.add_field(name="审核频道", value=review_channel.mention if review_channel else "未设置", inline=False)
    embed.add_field(name="私密频道分类", value=category.name if category else "未设置", inline=False)
    embed.add_field(name="审核身份组", value=admin_role.mention if admin_role else "未设置", inline=False)
    embed.add_field(name="DeepSeek", value="已配置" if settings.deepseek_api_key else "未配置", inline=False)
    embed.add_field(name="AI 模型", value=settings.deepseek_model, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="config_channels", description="配置审核频道和私密频道分类")
@app_commands.checks.has_permissions(administrator=True)
async def config_channels(
    interaction: discord.Interaction,
    review_channel: discord.TextChannel,
    private_category: Optional[discord.CategoryChannel] = None,
) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    upsert_settings(
        guild.id,
        review_channel_id=review_channel.id,
        private_category_id=private_category.id if private_category else None,
    )
    category_text = private_category.name if private_category else "未设置"
    await interaction.response.send_message(
        f"已保存：审核频道 {review_channel.mention}，私密频道分类 {category_text}。",
        ephemeral=True,
    )


@bot.tree.command(name="config_admin", description="配置可审核私密频道申请的管理员身份组")
@app_commands.checks.has_permissions(administrator=True)
async def config_admin(interaction: discord.Interaction, role: discord.Role) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    upsert_settings(guild.id, admin_role_id=role.id)
    await interaction.response.send_message(f"已保存审核身份组：{role.mention}。", ephemeral=True)


@bot.tree.command(name="config_ai", description="配置 DeepSeek API")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    api_key="DeepSeek API Key",
    model="模型名，默认 deepseek-chat",
    base_url="DeepSeek OpenAI-compatible API 地址",
)
async def config_ai(
    interaction: discord.Interaction,
    api_key: str,
    model: Optional[str] = "deepseek-chat",
    base_url: Optional[str] = "https://api.deepseek.com",
) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    upsert_settings(
        guild.id,
        deepseek_api_key=api_key,
        deepseek_model=model or "deepseek-chat",
        deepseek_base_url=base_url or "https://api.deepseek.com",
    )
    await interaction.response.send_message("已保存 DeepSeek 配置。", ephemeral=True)


@bot.tree.command(name="config_prompt", description="配置 AI 系统提示词")
@app_commands.checks.has_permissions(administrator=True)
async def config_prompt(interaction: discord.Interaction, prompt: str) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    upsert_settings(guild.id, ai_system_prompt=prompt)
    await interaction.response.send_message("已保存 AI 系统提示词。", ephemeral=True)


@bot.tree.command(name="addrole", description="添加可点击领取的身份组")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(role="要发放的身份组", duration_days="有效天数；不填或填 0 表示不限时")
async def add_role(
    interaction: discord.Interaction,
    role: discord.Role,
    duration_days: Optional[int] = 0,
) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    if duration_days is not None and duration_days < 0:
        await interaction.response.send_message("有效天数不能小于 0。", ephemeral=True)
        return
    upsert_role_config(guild.id, role, None if not duration_days else duration_days)
    text = "不限时" if not duration_days else f"{duration_days} 天"
    await interaction.response.send_message(f"已添加 {role.mention}，有效期：{text}。", ephemeral=True)


@bot.tree.command(name="removerole", description="删除可领取身份组配置")
@app_commands.checks.has_permissions(administrator=True)
async def remove_role(interaction: discord.Interaction, role: discord.Role) -> None:
    delete_role_config(role.id)
    await interaction.response.send_message(f"已删除 {role.mention} 的领取配置。", ephemeral=True)


@bot.tree.command(name="listroles", description="查看可领取身份组配置")
@app_commands.checks.has_permissions(administrator=True)
async def list_roles(interaction: discord.Interaction) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    configs = list_role_configs(guild.id)
    if not configs:
        await interaction.response.send_message("还没有配置身份组。", ephemeral=True)
        return
    lines = []
    for config in configs:
        role = guild.get_role(config.role_id)
        duration = "不限时" if config.duration_days is None else f"{config.duration_days} 天"
        lines.append(f"- {(role.mention if role else config.role_name)}：{duration}")
    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@bot.tree.command(name="setup_roles", description="发送身份组领取按钮面板")
@app_commands.checks.has_permissions(administrator=True)
async def setup_roles(interaction: discord.Interaction) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    configs = list_role_configs(guild.id)
    if not configs:
        await interaction.response.send_message("还没有配置身份组，请先使用 /addrole。", ephemeral=True)
        return
    embed = discord.Embed(title="身份组领取", description="点击下方按钮领取对应身份组。", color=discord.Color.green())
    await interaction.response.send_message(embed=embed, view=RoleClaimView(configs))


@bot.tree.command(name="setup_private", description="发送私密频道申请按钮面板")
@app_commands.checks.has_permissions(administrator=True)
async def setup_private(interaction: discord.Interaction) -> None:
    embed = discord.Embed(
        title="私密频道申请",
        description="点击按钮提交申请，管理员或服务器主审核通过后会自动创建仅你可见的频道。",
        color=discord.Color.blurple(),
    )
    await interaction.response.send_message(embed=embed, view=PrivateRequestView())


@bot.tree.command(name="ask", description="直接向 AI 提问")
@app_commands.describe(question="要发送给 AI 的问题")
async def ask(interaction: discord.Interaction, question: str) -> None:
    await interaction.response.defer(thinking=True)
    guild_id = interaction.guild.id if interaction.guild else None
    try:
        reply = await ask_ai(question, interaction.user.display_name, guild_id)
    except Exception as exc:
        reply = f"AI 接口调用失败：{exc}"
    await interaction.followup.send(reply[:2000])


@bot.tree.command(name="control_panel", description="打开机器人交互控制面板")
@app_commands.checks.has_permissions(administrator=True)
async def control_panel(interaction: discord.Interaction) -> None:
    guild = require_guild(interaction)
    if not guild:
        await send_interaction_error(interaction, "这个命令只能在服务器里使用。")
        return
    await interaction.response.send_message(
        content="请选择要配置的项目。",
        embed=build_control_panel_embed(guild),
        view=ControlPanelView(),
        ephemeral=True,
    )


async def ask_ai(prompt: str, user_name: str, guild_id: Optional[int]) -> str:
    settings = get_settings(guild_id)
    if not settings.deepseek_api_key:
        return "还没有配置 DeepSeek API Key。管理员可用 `/control_panel` 配置。"

    client = AsyncOpenAI(api_key=settings.deepseek_api_key, base_url=settings.deepseek_base_url)
    response = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=[
            {"role": "system", "content": settings.ai_system_prompt},
            {"role": "user", "content": f"{user_name}: {prompt}"},
        ],
        temperature=0.7,
        max_tokens=900,
    )
    content = response.choices[0].message.content
    return content or "我没有生成有效回复。"


if __name__ == "__main__":
    init_db()
    if not DISCORD_TOKEN:
        raise SystemExit("请在部署环境或 .env 中设置 DISCORD_TOKEN。机器人上线后，其余配置可在 Discord 控制面板里设置。")
    bot.run(DISCORD_TOKEN)

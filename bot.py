"""
Testing Panel Discord Bot
--------------------------
Fixed gamemodes: UHC, Sword, Axe, Mace, Diamond SMP, SMP, Diamond Pot, NethOp, Cart,
Vanilla, Spear-Mace.

Each gamemode has its own waitlist and its own permanent panel embed, posted in
whichever channel a tester runs /setup in for that gamemode. The panel shows
Status (Online/Closed) and Players Waiting, and has a "Join Queue" button so people
don't need to type a command. The panel auto-updates whenever the queue's state
changes (someone joins, a tester goes online/offline, a ticket closes, etc).

Slash commands:
  /setup gamemode        - (Tester/Admin) Run inside a channel to post/repost that
                            gamemode's permanent panel there.
  /online gamemode       - (Tester/Admin) Marks that gamemode online, @here-pings the
                            panel channel, and opens a ticket for the next person.
  /offline gamemode      - (Tester/Admin) Marks that gamemode offline.
  /join gamemode         - Joins that gamemode's waitlist (the panel button does this too).
  /leave gamemode        - Leaves that gamemode's waitlist.
  /queue gamemode        - Shows who's waiting / being tested for that gamemode.
  /close                 - Run inside a ticket channel to close it and pull in the next person.
  /clearqueue gamemode   - (Tester/Admin) Wipes that gamemode's waitlist.

Data is persisted to queue_data.json so state survives a bot restart.
"""

import discord
from discord import app_commands
from discord.ext import commands
import json
import os
import re
from pathlib import Path

DATA_FILE = Path("queue_data.json")
TESTER_ROLE_NAME = os.getenv("TESTER_ROLE_NAME", "Tester")
TICKET_CATEGORY_NAME = os.getenv("TICKET_CATEGORY_NAME", "🎫 Testing Tickets")
TOKEN = os.getenv("DISCORD_BOT_TOKEN")

GAMEMODES = [
    "UHC", "Sword", "Axe", "Mace", "Diamond SMP", "SMP",
    "Diamond Pot", "NethOp", "Cart", "Vanilla", "Spear-Mace",
]
GAMEMODE_CHOICES = [app_commands.Choice(name=gm, value=gm) for gm in GAMEMODES]


# ---------- persistence ----------

def load_data():
    if DATA_FILE.exists():
        with open(DATA_FILE, "r") as f:
            return json.load(f)
    return {}


def save_data(data):
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)


data = load_data()


def get_guild_data(guild_id):
    gid = str(guild_id)
    if gid not in data:
        data[gid] = {"gamemodes": {}}
    data[gid].setdefault("gamemodes", {})
    return data[gid]


def get_gm_data(gdata, gamemode):
    if gamemode not in gdata["gamemodes"]:
        gdata["gamemodes"][gamemode] = {
            "online": False,
            "waitlist": [],
            "active_ticket": None,  # {"channel_id": int, "user_id": int}
            "panel_channel_id": None,
            "panel_message_id": None,
        }
    gm = gdata["gamemodes"][gamemode]
    gm.setdefault("active_ticket", None)
    gm.setdefault("panel_channel_id", None)
    gm.setdefault("panel_message_id", None)
    return gm


def find_ticket_gamemode(gdata, channel_id):
    for gamemode, gm in gdata["gamemodes"].items():
        if gm.get("active_ticket") and gm["active_ticket"]["channel_id"] == channel_id:
            return gamemode
    return None


# ---------- bot setup ----------

intents = discord.Intents.default()
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)


def is_tester():
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.user.guild_permissions.administrator:
            return True
        role = discord.utils.get(interaction.guild.roles, name=TESTER_ROLE_NAME)
        return role is not None and role in interaction.user.roles
    return app_commands.check(predicate)


def get_tester_role(guild: discord.Guild):
    return discord.utils.get(guild.roles, name=TESTER_ROLE_NAME)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9\-]", "", text.lower().replace(" ", "-"))


# ---------- panel embed ----------

def build_panel_embed(gamemode: str, gm: dict) -> discord.Embed:
    online = gm["online"]
    embed = discord.Embed(
        title=f"{gamemode} Tier Testing",
        color=discord.Color.green() if online else discord.Color.red(),
    )
    if online:
        embed.add_field(
            name="Status",
            value="🟢 Online\nA tester is online and testing right now!",
            inline=False,
        )
    else:
        embed.add_field(
            name="Status",
            value="🔴 Closed\nA verified tester will reopen this queue when they're ready to test.",
            inline=False,
        )
    embed.add_field(name="Players Waiting", value=str(len(gm["waitlist"])), inline=False)
    embed.set_footer(text="Click Join Queue below to get in line.")
    return embed


class JoinQueueView(discord.ui.View):
    def __init__(self, gamemode: str):
        super().__init__(timeout=None)
        self.gamemode = gamemode
        button = discord.ui.Button(
            label="Join Queue",
            style=discord.ButtonStyle.success,
            custom_id=f"join_queue::{gamemode}",
        )
        button.callback = self.on_click
        self.add_item(button)

    async def on_click(self, interaction: discord.Interaction):
        msg = await add_to_waitlist(interaction.guild, interaction.user.id, self.gamemode)
        await interaction.response.send_message(msg, ephemeral=True)


async def update_panel_message(guild: discord.Guild, gamemode: str):
    gdata = get_guild_data(guild.id)
    gm = get_gm_data(gdata, gamemode)
    if not gm["panel_channel_id"] or not gm["panel_message_id"]:
        return
    channel = guild.get_channel(gm["panel_channel_id"])
    if channel is None:
        return
    try:
        message = await channel.fetch_message(gm["panel_message_id"])
        await message.edit(embed=build_panel_embed(gamemode, gm), view=JoinQueueView(gamemode))
    except (discord.NotFound, discord.Forbidden):
        pass


# ---------- waitlist / ticket logic ----------

async def add_to_waitlist(guild: discord.Guild, uid: int, gamemode: str) -> str:
    gdata = get_guild_data(guild.id)
    gm = get_gm_data(gdata, gamemode)

    if gm.get("active_ticket") and gm["active_ticket"]["user_id"] == uid:
        return f"You're already being tested for **{gamemode}** right now!"
    if uid in gm["waitlist"]:
        return f"You're already in the **{gamemode}** waitlist!"

    gm["waitlist"].append(uid)
    save_data(data)
    await update_panel_message(guild, gamemode)
    position = len(gm["waitlist"])
    return f"✅ Joined the **{gamemode}** waitlist! You're **#{position}** in line."


async def get_or_create_ticket_category(guild: discord.Guild) -> discord.CategoryChannel:
    category = discord.utils.get(guild.categories, name=TICKET_CATEGORY_NAME)
    if category is None:
        category = await guild.create_category(TICKET_CATEGORY_NAME, reason="Testing ticket category")
    return category


async def open_next_ticket(guild: discord.Guild, gamemode: str):
    gdata = get_guild_data(guild.id)
    gm = get_gm_data(gdata, gamemode)

    if not gm["waitlist"]:
        gm["active_ticket"] = None
        save_data(data)
        await update_panel_message(guild, gamemode)
        return None

    uid = gm["waitlist"].pop(0)
    member = guild.get_member(uid)
    if member is None:
        try:
            member = await guild.fetch_member(uid)
        except discord.NotFound:
            save_data(data)
            return await open_next_ticket(guild, gamemode)

    category = await get_or_create_ticket_category(guild)
    tester_role = get_tester_role(guild)

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
    }
    if tester_role is not None:
        overwrites[tester_role] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True
        )

    safe_name = slugify(member.display_name) or "ticket"
    channel = await guild.create_text_channel(
        name=f"ticket-{slugify(gamemode)}-{safe_name}",
        category=category,
        overwrites=overwrites,
        reason="Testing ticket opened",
    )

    gm["active_ticket"] = {"channel_id": channel.id, "user_id": uid}
    save_data(data)
    await update_panel_message(guild, gamemode)

    tester_mention = tester_role.mention if tester_role else "a tester"
    await channel.send(
        f"{member.mention} you're up for **{gamemode}**! {tester_mention} will be with you here shortly.\n"
        f"When you're finished, either of you can run `/close` in this channel."
    )
    return channel


async def announce_to_panel(guild: discord.Guild, gamemode: str, message: str):
    gdata = get_guild_data(guild.id)
    gm = get_gm_data(gdata, gamemode)
    channel = guild.get_channel(gm["panel_channel_id"]) if gm["panel_channel_id"] else None
    if channel is not None:
        try:
            await channel.send(message, allowed_mentions=discord.AllowedMentions(everyone=True, users=True))
        except discord.Forbidden:
            pass


# ---------- events ----------

@bot.event
async def on_ready():
    for gm_name in GAMEMODES:
        bot.add_view(JoinQueueView(gm_name))
    await bot.tree.sync()
    print(f"Logged in as {bot.user} (id: {bot.user.id})")


# ---------- commands ----------

@bot.tree.command(name="setup", description="Post/repost this gamemode's permanent panel in the current channel")
@app_commands.choices(gamemode=GAMEMODE_CHOICES)
@is_tester()
async def setup(interaction: discord.Interaction, gamemode: app_commands.Choice[str]):
    gm_name = gamemode.value
    gdata = get_guild_data(interaction.guild.id)
    gm = get_gm_data(gdata, gm_name)

    await interaction.response.send_message(f"Setting up the **{gm_name}** panel here…", ephemeral=True)
    message = await interaction.channel.send(embed=build_panel_embed(gm_name, gm), view=JoinQueueView(gm_name))

    gm["panel_channel_id"] = interaction.channel.id
    gm["panel_message_id"] = message.id
    save_data(data)


@bot.tree.command(name="online", description="Mark a gamemode online and open a ticket for the next person")
@app_commands.choices(gamemode=GAMEMODE_CHOICES)
@is_tester()
async def online(interaction: discord.Interaction, gamemode: app_commands.Choice[str]):
    gm_name = gamemode.value
    gdata = get_guild_data(interaction.guild.id)
    gm = get_gm_data(gdata, gm_name)

    if not gm["panel_channel_id"]:
        await interaction.response.send_message(
            f"No panel has been set up for **{gm_name}** yet. Run `/setup gamemode:{gm_name}` in the right channel first.",
            ephemeral=True,
        )
        return

    gm["online"] = True
    save_data(data)

    if gm.get("active_ticket"):
        await update_panel_message(interaction.guild, gm_name)
        await interaction.response.send_message(
            f"🟢 **{gm_name}** is online. A ticket is already active — it'll move to the next person once `/close` is run.",
            ephemeral=True,
        )
        return

    channel = await open_next_ticket(interaction.guild, gm_name)
    panel_channel = interaction.guild.get_channel(gm["panel_channel_id"])
    remaining = len(gm["waitlist"])

    if channel:
        ping_msg = (
            f"@here 🟢 **{gm_name}** testing is now online!\n"
            f"Opened a ticket for the next person in line: {channel.mention}\n"
            f"**{remaining}** more waiting — not in line yet? Click **Join Queue** above to get on the list!"
        )
    else:
        ping_msg = (
            f"@here 🟢 **{gm_name}** testing is now online! "
            f"The queue is empty right now — click **Join Queue** above to get in line!"
        )

    if panel_channel:
        await panel_channel.send(ping_msg, allowed_mentions=discord.AllowedMentions(everyone=True))
    await interaction.response.send_message(f"Marked **{gm_name}** online.", ephemeral=True)


@bot.tree.command(name="offline", description="Mark a gamemode's queue as offline")
@app_commands.choices(gamemode=GAMEMODE_CHOICES)
@is_tester()
async def offline(interaction: discord.Interaction, gamemode: app_commands.Choice[str]):
    gm_name = gamemode.value
    gdata = get_guild_data(interaction.guild.id)
    gm = get_gm_data(gdata, gm_name)
    gm["online"] = False
    save_data(data)
    await update_panel_message(interaction.guild, gm_name)
    await interaction.response.send_message(f"🔴 **{gm_name}** is now offline.", ephemeral=True)


@bot.tree.command(name="join", description="Join a gamemode's waitlist")
@app_commands.choices(gamemode=GAMEMODE_CHOICES)
async def join(interaction: discord.Interaction, gamemode: app_commands.Choice[str]):
    msg = await add_to_waitlist(interaction.guild, interaction.user.id, gamemode.value)
    await interaction.response.send_message(msg, ephemeral=True)


@bot.tree.command(name="leave", description="Leave a gamemode's waitlist")
@app_commands.choices(gamemode=GAMEMODE_CHOICES)
async def leave(interaction: discord.Interaction, gamemode: app_commands.Choice[str]):
    gm_name = gamemode.value
    gdata = get_guild_data(interaction.guild.id)
    gm = get_gm_data(gdata, gm_name)
    uid = interaction.user.id
    if uid not in gm["waitlist"]:
        await interaction.response.send_message(f"You're not in the **{gm_name}** waitlist.", ephemeral=True)
        return
    gm["waitlist"].remove(uid)
    save_data(data)
    await update_panel_message(interaction.guild, gm_name)
    await interaction.response.send_message(f"Left the **{gm_name}** waitlist.", ephemeral=True)


@bot.tree.command(name="queue", description="View a gamemode's current waitlist")
@app_commands.choices(gamemode=GAMEMODE_CHOICES)
async def queue(interaction: discord.Interaction, gamemode: app_commands.Choice[str]):
    gm_name = gamemode.value
    gdata = get_guild_data(interaction.guild.id)
    gm = get_gm_data(gdata, gm_name)

    lines = [f"**{gm_name}**"]
    if gm.get("active_ticket"):
        uid = gm["active_ticket"]["user_id"]
        chan_id = gm["active_ticket"]["channel_id"]
        lines.append(f"Now testing: <@{uid}> in <#{chan_id}>")
    if gm["waitlist"]:
        lines.append("Waiting:")
        lines += [f"{i + 1}. <@{uid}>" for i, uid in enumerate(gm["waitlist"])]
    elif not gm.get("active_ticket"):
        lines.append("The waitlist is currently empty.")
    await interaction.response.send_message("\n".join(lines))


@bot.tree.command(name="close", description="Close the current ticket and move to the next person in line")
async def close(interaction: discord.Interaction):
    gdata = get_guild_data(interaction.guild.id)
    gm_name = find_ticket_gamemode(gdata, interaction.channel.id)

    if gm_name is None:
        await interaction.response.send_message("This isn't an active ticket channel.", ephemeral=True)
        return

    gm = get_gm_data(gdata, gm_name)
    active = gm["active_ticket"]

    is_ticket_owner = interaction.user.id == active["user_id"]
    tester_role = get_tester_role(interaction.guild)
    is_admin_or_tester = interaction.user.guild_permissions.administrator or (
        tester_role in interaction.user.roles if tester_role else False
    )
    if not (is_ticket_owner or is_admin_or_tester):
        await interaction.response.send_message(
            "Only the person in this ticket or a tester can close it.", ephemeral=True
        )
        return

    old_channel = interaction.channel
    await interaction.response.send_message("Closing this ticket and pulling in the next person…")

    new_channel = await open_next_ticket(interaction.guild, gm_name)

    if new_channel:
        await announce_to_panel(interaction.guild, gm_name, f"🔔 Ticket closed. Next up: {new_channel.mention}")
    else:
        await announce_to_panel(interaction.guild, gm_name, f"✅ {gm_name} ticket closed. The waitlist is now empty.")

    await old_channel.delete(reason="Ticket closed")


@bot.tree.command(name="clearqueue", description="Clear a gamemode's waitlist (tester/admin only)")
@app_commands.choices(gamemode=GAMEMODE_CHOICES)
@is_tester()
async def clearqueue(interaction: discord.Interaction, gamemode: app_commands.Choice[str]):
    gm_name = gamemode.value
    gdata = get_guild_data(interaction.guild.id)
    gm = get_gm_data(gdata, gm_name)
    gm["waitlist"] = []
    save_data(data)
    await update_panel_message(interaction.guild, gm_name)
    await interaction.response.send_message(f"Cleared the **{gm_name}** waitlist.", ephemeral=True)


@setup.error
@online.error
@offline.error
@clearqueue.error
async def tester_command_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.CheckFailure):
        await interaction.response.send_message(
            f"You need the **{TESTER_ROLE_NAME}** role (or Administrator) to use this command.",
            ephemeral=True,
        )
    else:
        raise error


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Set the DISCORD_BOT_TOKEN environment variable before running the bot.")
    bot.run(TOKEN)

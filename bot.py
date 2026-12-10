#!/usr/bin/env python3
"""
Forge Marketing Discord Bot v2 — Full-featured server management.
Handles: reaction roles, welcome DMs, auto-mod, logging, tickets,
anti-raid, anti-spam, warnings, and common auto-responses.
"""
import asyncio
import aiohttp
import json
import time
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

sys.stdout.reconfigure(line_buffering=True)

import os

import community_refresh

TOKEN = os.environ["DISCORD_BOT_TOKEN"]
GUILD_ID = os.environ.get("DISCORD_GUILD_ID", "1474405047679848643")
BOT_ID = os.environ.get("DISCORD_BOT_ID", "1482017269092716645")
BASE = "https://discord.com/api/v10"
GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"

TARGET_GUILD_EVENTS = {
    "GUILD_BAN_ADD",
    "GUILD_BAN_REMOVE",
    "GUILD_MEMBER_ADD",
    "GUILD_MEMBER_REMOVE",
    "INTERACTION_CREATE",
    "MESSAGE_CREATE",
    "MESSAGE_DELETE",
    "MESSAGE_REACTION_ADD",
    "MESSAGE_REACTION_REMOVE",
    "MESSAGE_UPDATE",
}
TICKET_CLOSE_COMMANDS = {"!close", "!closeticket", "!done"}
TICKET_ATTACHMENT_HOSTS = {"cdn.discordapp.com", "media.discordapp.net"}
TICKET_ATTACHMENT_MAX_COUNT = 10
TICKET_ATTACHMENT_MAX_TOTAL_BYTES = 25 * 1024 * 1024
TICKET_ATTACHMENT_TIMEOUT_SECONDS = 15
ADMINISTRATOR_PERMISSION = 1 << 3
GUILD_AUTHORITY_EVENTS = {
    "GUILD_CREATE", "GUILD_UPDATE", "GUILD_DELETE",
    "GUILD_ROLE_CREATE", "GUILD_ROLE_UPDATE", "GUILD_ROLE_DELETE",
}


def is_target_guild_event(data):
    """Return True only for events from the configured Forge guild."""
    return data.get("guild_id") == GUILD_ID

# ============================================================
# CONFIGURATION
# ============================================================

ROLES = {
    "founder": "1482020646622990356",
    "mod": "1482020649433038981",
    "qualified": "1482020652318720021",
    "challenger": "1482020655338750043",
    "member": "1482020669452451850",
    "es_trader": "1482020672396853299",
    "nq_trader": "1482020675186196613",
    "eu_session": "1482020677941727294",
    "us_session": "1482020680731070657",
}

CHANNELS = {
    "welcome": "1482020870204559373",
    "get_roles": "1482020874101199099",
    "announcements": "1482020877146263594",
    "links": "1482020880723873853",
    "verified_staff": "1482020884108804198",
    "general_chat": "1482020891008307343",
    "introductions": "1482100275488489734",
    "wins": "1482020897714999377",
    "payout_proofs": "1482020900852207798",
    "eval_passes": "1482020903947735070",
    "trade_ideas": "1482020906917429311",
    "questions": "1482020910524272691",
    "es_chat": "1482020917738733679",
    "nq_chat": "1482020920645390438",
    "market_watch": "1482020924298362912",
    "trade_of_the_week": "1482020927901536368",
    "resources": "1482020935199490059",
    "challenge_chat": "1482020948902150227",
    "qualified_lounge": "1482020952672964779",
    "rules_explained": "1482020956309295328",
    "promotions": "1482020959627251815",
    "faq": "1482020980564955217",
    "open_ticket": "1482020983362682903",
    "platform_status": "1482020987221446818",
    "bug_reports": "1482020989930967152",
    "mod_logs": "1482021016820777201",
    "mod_chat": "1482021013163348139",
    "rules": "1474405959806881863",
    "daily_highlights": "1482427993140760636",
}

CATEGORIES = {
    "support": "1482020976754448524",
}

STAFF_ROLES = {ROLES["founder"], ROLES["mod"]}

# Anti-spam settings
SPAM_THRESHOLD = 5        # messages in window = spam
SPAM_WINDOW = 5           # seconds
SPAM_MUTE_DURATION = 300  # 5 min mute

# Anti-raid settings
RAID_JOIN_THRESHOLD = 8   # joins in window = raid
RAID_JOIN_WINDOW = 10     # seconds

# Blocked patterns
BLOCKED_PATTERNS = [
    r'discord\.gg/\S+',                    # Discord invite links
    r'discord\.com/invite/\S+',            # Discord invite links alt
    r'free\s*nitro',                        # Nitro scams
    r'@everyone',                           # @everyone abuse
    r'@here',                               # @here abuse
    r'(?:https?://)?(?:bit\.ly|t\.co|tinyurl)\S+',  # URL shorteners (often scams)
]

# Allowed invite - our own server
ALLOWED_INVITES = ['FnNjuy2Uj']

# Auto-responses for common questions
AUTO_RESPONSES = {
    "how do i get started": "Read <#{welcome}> for the basics and choose your roles in <#{get_roles}>. Evaluation plans are at https://forge-futures.com/plans",
    "what are the rules": "Full server rules are in <#{rules}>. Challenge trading rules are in <#{rules_explained}>. You can also check https://forge-futures.com/rules",
    "how do payouts work": "Pass the evaluation, complete the required checks and meet the qualified-account payout rules. Traders receive 90% of an approved payout request. Full details are in <#{rules_explained}>.",
    "how do i open a ticket": "Head to <#{open_ticket}> and click Open ticket to create a private support ticket.",
    "when does the market open": "CME Futures: Sunday 6:00 PM – Friday 5:00 PM ET, with a daily halt 5:00-6:00 PM ET.",
    "what can i trade": "Forge supports ES, NQ, MES and MNQ on simulated accounts.",
    "is this a scam": "Forge Futures staff will **NEVER** DM you first. Check <#{verified_staff}> for official team members. If someone DMs you claiming to be staff, report them immediately.",
}

# Format auto-responses with channel IDs
for key in AUTO_RESPONSES:
    AUTO_RESPONSES[key] = AUTO_RESPONSES[key].format(**CHANNELS)

# Word blacklist
BLACKLISTED_WORDS = [
    'nigger', 'nigga', 'faggot', 'retard', 'kys',
]

# ============================================================
# BOT CLASS
# ============================================================

class ForgeBot:
    def __init__(self):
        self.session = None
        self.ws = None
        self.heartbeat_interval = None
        self.sequence = None
        self.running = True
        self.session_id = None
        self.reaction_roles = {}
        self.ticket_message_id = None
        self.education_refresh_started = False
        self.guild_owner_id = None
        self.administrator_role_ids = set()
        
        # Anti-spam tracking
        self.message_timestamps = defaultdict(list)  # user_id -> [timestamps]
        self.warned_users = defaultdict(int)          # user_id -> warning count
        self.muted_users = {}                          # user_id -> mute_until
        
        # Ticket cooldown (prevent double-creation)
        self.ticket_cooldown = {}                      # user_id -> timestamp
        
        # Anti-raid tracking
        self.join_timestamps = []
        self.raid_mode = False

    async def run_education_upgrade(self):
        """Verify the current release; never replay obsolete content migrations."""
        try:
            await asyncio.to_thread(community_refresh.verify)
            print("  Forge community release verified")
        except Exception as exc:
            print(f"  Community verification requires attention: {type(exc).__name__}: {exc}")
        
    # ============================================================
    # API HELPERS
    # ============================================================
    
    async def api(self, method, path, data=None):
        headers = {"Authorization": f"Bot {TOKEN}", "Content-Type": "application/json"}
        url = f"{BASE}{path}"
        try:
            async with self.session.request(method, url, headers=headers, json=data) as resp:
                if resp.status == 429:
                    retry = (await resp.json()).get('retry_after', 1)
                    await asyncio.sleep(retry + 0.5)
                    return await self.api(method, path, data)
                if resp.status in [200, 201, 204]:
                    return await resp.json() if resp.status != 204 else {}
                else:
                    text = await resp.text()
                    safe_path = '/interaction-response/[redacted]' if path.startswith(('/interactions/', '/webhooks/')) else path
                    print(f"API {resp.status}: {method} {safe_path}")
                    return None
        except Exception as e:
            print(f"API Error: {type(e).__name__}")
            return None

    async def api_multipart(self, path, payload, files):
        """Post a Discord message with copied attachments."""
        headers = {"Authorization": f"Bot {TOKEN}"}
        url = f"{BASE}{path}"
        form = aiohttp.FormData()
        form.add_field("payload_json", json.dumps(payload), content_type="application/json")
        for index, file in enumerate(files):
            form.add_field(
                f"files[{index}]",
                file["content"],
                filename=file["filename"],
                content_type=file["content_type"],
            )

        try:
            async with self.session.post(url, headers=headers, data=form) as resp:
                if resp.status == 429:
                    retry = (await resp.json()).get("retry_after", 1)
                    await asyncio.sleep(retry + 0.5)
                    return await self.api_multipart(path, payload, files)
                if resp.status in [200, 201]:
                    return await resp.json()

                text = await resp.text()
                print(f"API {resp.status}: POST {path} -> {text[:150]}")
                return None
        except Exception as e:
            print(f"API multipart error: {e}")
            return None

    async def download_ticket_attachments(self, attachments):
        """Copy trusted Discord attachments before deleting the staff message."""
        if len(attachments) > TICKET_ATTACHMENT_MAX_COUNT:
            return None

        try:
            expected_total = sum(int(item.get("size", 0)) for item in attachments)
        except (TypeError, ValueError):
            return None
        if expected_total > TICKET_ATTACHMENT_MAX_TOTAL_BYTES:
            return None

        files = []
        actual_total = 0
        for index, attachment in enumerate(attachments):
            url = attachment.get("url", "")
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.hostname not in TICKET_ATTACHMENT_HOSTS:
                return None

            try:
                timeout = aiohttp.ClientTimeout(total=TICKET_ATTACHMENT_TIMEOUT_SECONDS)
                async with self.session.get(url, timeout=timeout) as resp:
                    if resp.status != 200:
                        return None
                    content = await resp.read()
            except Exception:
                return None

            actual_total += len(content)
            if actual_total > TICKET_ATTACHMENT_MAX_TOTAL_BYTES:
                return None

            filename = os.path.basename(attachment.get("filename", "")) or f"attachment-{index + 1}"
            files.append({
                "content": content,
                "content_type": attachment.get("content_type") or "application/octet-stream",
                "filename": filename,
            })

        return files

    async def relay_ticket_staff_message(self, data):
        """Relay a staff reply without losing content, attachments or audit attribution."""
        channel_id = data.get("channel_id")
        message_id = data.get("id")
        author = data.get("author", {})
        attachments = data.get("attachments", []) or []
        files = await self.download_ticket_attachments(attachments) if attachments else []

        if files is None:
            await self.log(
                "Ticket Relay Preserved Original",
                f"Could not safely copy attachments from **{author.get('username', 'Unknown')}** (`{author.get('id')}`) in <#{channel_id}>. The original message was left untouched.",
                0xE67E22,
            )
            return False

        payload = {
            "embeds": [{
                "description": data.get("content") or "*Attachment from the Forge Team*",
                "color": 0xFE602F,
                "author": {"name": "Forge Team"},
            }],
            "allowed_mentions": {"parse": []},
        }
        if files:
            payload["attachments"] = [
                {"id": index, "filename": file["filename"]}
                for index, file in enumerate(files)
            ]
            relay = await self.api_multipart(f"/channels/{channel_id}/messages", payload, files)
        else:
            relay = await self.api("POST", f"/channels/{channel_id}/messages", payload)

        if relay is None:
            await self.log(
                "Ticket Relay Preserved Original",
                f"Relay failed for **{author.get('username', 'Unknown')}** (`{author.get('id')}`) in <#{channel_id}>. The original message was left untouched.",
                0xE67E22,
            )
            return False

        deleted = await self.api("DELETE", f"/channels/{channel_id}/messages/{message_id}")
        if deleted is None:
            relay_id = relay.get("id")
            if relay_id:
                await self.api("DELETE", f"/channels/{channel_id}/messages/{relay_id}")
            await self.log(
                "Ticket Relay Preserved Original",
                f"Original deletion failed for **{author.get('username', 'Unknown')}** (`{author.get('id')}`) in <#{channel_id}>. The relayed copy was rolled back where possible.",
                0xE67E22,
            )
            return False

        await self.log(
            "Ticket Staff Reply",
            f"**{author.get('username', 'Unknown')}** (`{author.get('id')}`) replied in <#{channel_id}> via relay `{relay.get('id', 'unknown')}` with {len(files)} attachment(s).",
            0x3498DB,
        )
        return True

    async def log(self, title, description, color=0x95A5A6):
        """Send a log entry to #mod-logs."""
        await self.api("POST", f"/channels/{CHANNELS['mod_logs']}/messages", {
            "embeds": [{"title": title, "description": description, "color": color,
                       "timestamp": datetime.now(timezone.utc).isoformat()}]
        })

    async def set_member_channel_visibility(self):
        """Maintain information-channel locks without copying writable category ACLs."""
        target_names = {'faq', 'open-ticket', 'platform-status', 'bug-reports', 'daily-highlights'}

        channels = await self.api("GET", f"/guilds/{GUILD_ID}/channels")
        if not channels or isinstance(channels, dict):
            return [('FETCH_CHANNELS', 'guild', False)]

        roles = await self.api("GET", f"/guilds/{GUILD_ID}/roles")
        if not isinstance(roles, list):
            return [('FETCH_ROLES', 'guild', False)]
        targets = []
        for ch in channels:
            if community_refresh.api.channel_key(ch.get('name', '')) in target_names:
                targets.append(ch)

        updated = []
        for ch in targets:
            channel_id = ch['id']
            channel_name = ch.get('name', channel_id)
            overwrites = community_refresh.locked_overwrites(
                ch, roles, ticket=channel_id == CHANNELS['open_ticket'])
            payload = {'permission_overwrites': overwrites}
            result = await self.api("PATCH", f"/channels/{channel_id}", payload)
            updated.append((channel_name, channel_id, bool(result is not None)))

        return updated

    # ============================================================
    # REACTION ROLES
    # ============================================================
    
    async def setup_reaction_roles(self):
        self.reaction_roles = {}
        self.ticket_message_id = None
        msgs = await self.api("GET", f"/channels/{CHANNELS['get_roles']}/messages?limit=10")
        for msg in msgs or []:
            if str(msg.get('author', {}).get('id')) != BOT_ID:
                continue
            embeds = msg.get('embeds', [])
            if not embeds:
                continue
            title = embeds[0].get('title', '')
            mid = msg['id']
            
            if 'What Do You Trade' in title:
                self.reaction_roles[mid] = {'🟢': ROLES['es_trader'], '🔵': ROLES['nq_trader']}
            elif 'When Do You Trade' in title:
                self.reaction_roles[mid] = {'🌍': ROLES['eu_session'], '🇺🇸': ROLES['us_session']}
            elif 'Your Forge Futures Status' in title:
                self.reaction_roles[mid] = {'🔥': ROLES['challenger']}
        
        # Also find the ticket message
        ticket_msgs = await self.api("GET", f"/channels/{CHANNELS['open_ticket']}/messages?limit=5")
        if ticket_msgs:
            for msg in ticket_msgs:
                if str(msg.get('author', {}).get('id')) != BOT_ID:
                    continue
                embeds = msg.get('embeds', [])
                if embeds and 'Open a Support Ticket' in embeds[0].get('title', ''):
                    self.ticket_message_id = msg['id']
                    break
        
        print(f"Reaction roles: {len(self.reaction_roles)} messages mapped")
        print(f"Ticket message: {self.ticket_message_id}")

    async def handle_reaction_add(self, data):
        msg_id = data.get('message_id')
        user_id = data.get('user_id')
        emoji = data.get('emoji', {}).get('name', '')
        member = data.get('member', {})
        user = member.get('user', {})
        
        if user.get('bot'):
            return
        
        username = user.get('username', 'Unknown')
        
        # Reaction roles
        if msg_id in self.reaction_roles:
            role_id = self.reaction_roles[msg_id].get(emoji)
            if role_id:
                await self.api("PUT", f"/guilds/{GUILD_ID}/members/{user_id}/roles/{role_id}")
                print(f"  ✅ Role assigned: {username} got {emoji}")
        
        # Ticket creation
        if msg_id == self.ticket_message_id and emoji == '🎫':
            await self.create_ticket(user_id, username)
            # Remove the reaction so they can click again later
            await self.api("DELETE", f"/channels/{CHANNELS['open_ticket']}/messages/{msg_id}/reactions/🎫/{user_id}")

    async def handle_reaction_remove(self, data):
        msg_id = data.get('message_id')
        user_id = data.get('user_id')
        emoji = data.get('emoji', {}).get('name', '')
        
        if msg_id in self.reaction_roles:
            role_id = self.reaction_roles[msg_id].get(emoji)
            if role_id:
                await self.api("DELETE", f"/guilds/{GUILD_ID}/members/{user_id}/roles/{role_id}")
                print(f"  ❌ Role removed: {user_id} lost {emoji}")

    # ============================================================
    # TICKET SYSTEM
    # ============================================================
    
    async def create_ticket(self, user_id, username, *, bug=False):
        """Create an invited-only thread; report failure instead of a dead 'creating' toast."""
        if not user_id:
            return {"error": "Unable to identify your Discord account."}
        now = time.time()
        if now - self.ticket_cooldown.get(user_id, 0) < 30:
            return {"error": "Please wait a few seconds before opening another ticket."}
        self.ticket_cooldown[user_id] = now
        prefix = "bug" if bug else "ticket"
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "-", username)[:40]
        thread = await self.api("POST", f"/channels/{CHANNELS['open_ticket']}/threads", {
            "name": f"{prefix}-{safe_name}-{user_id}",
            "type": 12, "auto_archive_duration": 1440, "invitable": False,
        })
        if not thread or not thread.get("id"):
            self.ticket_cooldown.pop(user_id, None)
            return {"error": "The ticket could not be created. Please try again or use https://forge-futures.com/support"}
        thread_id = thread["id"]
        added = await self.api("PUT", f"/channels/{thread_id}/thread-members/{user_id}")
        if added is None:
            await self.api("PATCH", f"/channels/{thread_id}", {"archived": True, "locked": True})
            self.ticket_cooldown.pop(user_id, None)
            return {"error": "We could not add you to the private ticket. Please use https://forge-futures.com/support"}
        after = ""
        while True:
            members = await self.api("GET", f"/guilds/{GUILD_ID}/members?limit=1000" + (f"&after={after}" if after else ""))
            if not isinstance(members, list):
                await self.log("Ticket staffing check failed", f"Please inspect <#{thread_id}>.", 0xE67E22)
                break
            for member in members:
                if set(member.get("roles", [])) & STAFF_ROLES and not member.get("user", {}).get("bot"):
                    staff_id = member["user"]["id"]
                    if staff_id != user_id:
                        await self.api("PUT", f"/channels/{thread_id}/thread-members/{staff_id}")
            if len(members) < 1000:
                break
            after = members[-1]["user"]["id"]
        details = (
            "**Steps to reproduce:**\n**Expected result:**\n**Actual result:**\n**Device / browser:**\n**Time and time zone:**"
            if bug else
            "**What happened?**\n**Affected account / order reference:**\n**Time and time zone:**\n**What did you expect?**"
        )
        message = await self.api("POST", f"/channels/{thread_id}/messages", {
            "allowed_mentions": {"parse": []},
            "embeds": [{
                "title": "BUG REPORT · PRIVATE" if bug else "SUPPORT · PRIVATE",
                "description": f"<@{user_id}>, your private ticket is ready.\n\n{details}\n\n"
                    "Redact screenshots. Never send passwords, MFA/recovery codes, full card details, private keys or identity documents here.",
                "color": 0xFF6B00,
            }],
            "components": [{"type": 1, "components": [{
                "type": 2, "style": 2, "label": "Close ticket",
                "custom_id": f"close_ticket_{thread_id}",
            }]}],
        })
        if not message or not message.get("id"):
            await self.log("Ticket welcome failed", f"Private thread exists at <#{thread_id}>; staff attention required.", 0xE67E22)
            return {"id": thread_id, "warning": "Your thread is open but its welcome panel could not load. Describe the issue there."}
        await self.log("Bug ticket opened" if bug else "Support ticket opened", f"<@{user_id}> opened <#{thread_id}>.", 0xFF6B00)
        return {"id": thread_id}

    # ============================================================
    # WELCOME / MEMBER EVENTS
    # ============================================================
    
    async def handle_member_join(self, data):
        user = data.get('user', {})
        user_id = user.get('id')
        username = user.get('username', 'Unknown')
        
        if user.get('bot'):
            return
        
        now = time.time()
        print(f"  👋 Join: {username}")
        
        # Anti-raid check
        self.join_timestamps = [t for t in self.join_timestamps if now - t < RAID_JOIN_WINDOW]
        self.join_timestamps.append(now)
        
        if len(self.join_timestamps) >= RAID_JOIN_THRESHOLD and not self.raid_mode:
            self.raid_mode = True
            print("  🚨 RAID DETECTED — activating raid mode")
            await self.log("🚨 RAID DETECTED", 
                f"**{len(self.join_timestamps)} joins in {RAID_JOIN_WINDOW}s!**\nRaid mode activated. New joins will be kicked.",
                0xFF0000)
            # Set verification to highest
            await self.api("PATCH", f"/guilds/{GUILD_ID}", {"verification_level": 4})
            # Auto-disable after 5 minutes
            asyncio.create_task(self.disable_raid_mode())
        
        if self.raid_mode:
            # Kick during raid mode
            await self.api("DELETE", f"/guilds/{GUILD_ID}/members/{user_id}")
            print(f"  🚫 Kicked {username} (raid mode)")
            return
        
        # Assign roles
        await self.api("PUT", f"/guilds/{GUILD_ID}/members/{user_id}/roles/{ROLES['member']}")
        
        # Welcome DM
        try:
            dm = await self.api("POST", "/users/@me/channels", {"recipient_id": user_id})
            if dm and 'id' in dm:
                await self.api("POST", f"/channels/{dm['id']}/messages", {
                    "embeds": [{
                        "title": "🔥 Welcome to Forge Futures!",
                        "description": (
                            "You just joined the home of elite futures traders.\n\n"
                            "**Get Started:**\n"
                            f"1️⃣ Grab your roles in <#{CHANNELS['get_roles']}>\n"
                            f"2️⃣ Introduce yourself in <#{CHANNELS['introductions']}>\n"
                            f"3️⃣ Jump into <#{CHANNELS['general_chat']}>\n"
                            "4️⃣ Check plans: [forge-futures.com/plans](https://forge-futures.com/plans)\n\n"
                            f"Questions? → <#{CHANNELS['questions']}>\n"
                            f"Support? → <#{CHANNELS['open_ticket']}>\n\n"
                            "⚠️ **Staff will NEVER DM you first.** If anyone claims otherwise — it's a scam."
                        ),
                        "color": 0xFE602F,
                        "footer": {"text": "Where Elite Traders Are Forged"}
                    }]
                })
                print(f"  📨 Welcome DM sent to {username}")
        except Exception as e:
            print(f"  ⚠️ Could not DM {username}: {e}")
        
        # Keep #welcome clean — do not post a new public welcome message for every join.
        
        # Log
        account_age = user.get('created_at', 'Unknown')
        await self.log("👋 Member Joined", 
            f"**{username}** (<@{user_id}>)\nID: `{user_id}`\nRoles: @Member, @OG Member",
            0x2ECC71)

    async def handle_member_leave(self, data):
        user = data.get('user', {})
        username = user.get('username', 'Unknown')
        user_id = user.get('id')
        
        if user.get('bot'):
            return
        
        print(f"  👋 Leave: {username}")
        await self.log("👋 Member Left", f"**{username}** (`{user_id}`) left the server.", 0xE74C3C)

    async def disable_raid_mode(self):
        await asyncio.sleep(300)  # 5 minutes
        self.raid_mode = False
        await self.api("PATCH", f"/guilds/{GUILD_ID}", {"verification_level": 2})
        print("  ✅ Raid mode disabled")
        await self.log("✅ Raid Mode Disabled", "Verification level restored to Medium.", 0x2ECC71)

    # ============================================================
    # INTERACTION HANDLER (buttons)
    # ============================================================
    
    async def handle_interaction(self, data):
        if not is_target_guild_event(data) or data.get("type") != 3:
            return
        custom_id = data.get("data", {}).get("custom_id", "")
        user = data.get("member", {}).get("user", {})
        user_id = user.get("id")
        channel_id = data.get("channel_id")
        if not user_id:
            return
        callback = f"/interactions/{data['id']}/{data['token']}/callback"
        reply_path = f"/webhooks/{data.get('application_id', BOT_ID)}/{data['token']}/messages/@original"
        # Acknowledge before any Discord API work; every branch gets a final result.
        await self.api("POST", callback, {"type": 5, "data": {"flags": 64}})

        async def reply(content):
            await self.api("PATCH", reply_path, {"content": content, "allowed_mentions": {"parse": []}})

        if custom_id in {"open_ticket", "bug_ticket"}:
            expected = CHANNELS["open_ticket"] if custom_id == "open_ticket" else CHANNELS["bug_reports"]
            if channel_id != expected:
                await reply("Use the official support or bug-report panel.")
                return
            result = await self.create_ticket(user_id, user.get("username", "trader"), bug=custom_id == "bug_ticket")
            if result.get("id"):
                await reply(f"Your private ticket: <#{result['id']}>. " + result.get("warning", "Reply inside that thread."))
            else:
                await reply(result["error"])
            return

        if custom_id.startswith("close_ticket_"):
            expected_id = custom_id.removeprefix("close_ticket_")
            thread = await self.api("GET", f"/channels/{channel_id}")
            if (expected_id != channel_id or not thread or thread.get("type") != 12
                    or thread.get("parent_id") != CHANNELS["open_ticket"]):
                await reply("This control can only close its own private Forge support ticket.")
                return
            staff = bool(set(data.get("member", {}).get("roles", [])) & STAFF_ROLES)
            membership = await self.api("GET", f"/channels/{channel_id}/thread-members/{user_id}") if not staff else {}
            if membership is None:
                await reply("You are not a member of this ticket.")
                return
            result = await self.api("PATCH", f"/channels/{channel_id}", {"archived": True, "locked": True})
            await reply("Ticket closed. You can open a new ticket whenever you need help." if result is not None else "The ticket could not be closed. Please try again.")
            if result is not None:
                await self.log("Ticket closed", f"<@{user_id}> closed <#{channel_id}>.", 0xFF6B00)
            return

        role_map = {
            "role_es_trader": (ROLES["es_trader"], "ES / MES"),
            "role_nq_trader": (ROLES["nq_trader"], "NQ / MNQ"),
            "role_eu_session": (ROLES["eu_session"], "London / Europe"),
            "role_us_session": (ROLES["us_session"], "New York / US"),
            "role_challenger": (ROLES["challenger"], "In The Forge"),
        }
        if custom_id in role_map and channel_id == CHANNELS["get_roles"]:
            role_id, label = role_map[custom_id]
            remove = role_id in data.get("member", {}).get("roles", [])
            result = await self.api("DELETE" if remove else "PUT", f"/guilds/{GUILD_ID}/members/{user_id}/roles/{role_id}")
            if result is None:
                await reply("That role could not be updated. Please try again or open a support ticket.")
            else:
                await reply(f"{'Removed' if remove else 'Added'} {label}.")
            return
        await reply("This control is not available. Please use the latest Forge panel.")

    # ============================================================
    # AUTO-MODERATION
    # ============================================================
    
    def update_administrator_role(self, role):
        role_id = role.get("id")
        permissions = str(role.get("permissions", ""))
        if not role_id:
            return
        if permissions.isascii() and permissions.isdecimal() and int(permissions) & ADMINISTRATOR_PERMISSION:
            self.administrator_role_ids.add(role_id)
        else:
            self.administrator_role_ids.discard(role_id)

    def update_guild_authority(self, event, data):
        if event in {"GUILD_CREATE", "GUILD_UPDATE", "GUILD_DELETE"}:
            if data.get("id") != GUILD_ID:
                return
            if event == "GUILD_DELETE" or data.get("unavailable"):
                self.guild_owner_id = None
                self.administrator_role_ids.clear()
                return
            self.guild_owner_id = data.get("owner_id", self.guild_owner_id)
            if "roles" in data:
                self.administrator_role_ids.clear()
                for role in data["roles"]:
                    self.update_administrator_role(role)
            if event == "GUILD_CREATE" and self.guild_owner_id and "roles" in data:
                print("  Discord moderation authority loaded")
            return

        if not is_target_guild_event(data):
            return
        if event == "GUILD_ROLE_DELETE":
            self.administrator_role_ids.discard(data.get("role_id"))
        elif event in {"GUILD_ROLE_CREATE", "GUILD_ROLE_UPDATE"}:
            self.update_administrator_role(data.get("role", {}))

    def is_guild_administrator(self, user_id, member_roles):
        # Discord's permission bit applies regardless of the role's display name.
        return bool(user_id and (
            user_id == self.guild_owner_id
            or self.administrator_role_ids.intersection(member_roles | {GUILD_ID})
        ))

    async def moderate_message(self, data):
        author = data.get('author', {})
        user_id = author.get('id')
        username = author.get('username', 'Unknown')
        content = data.get('content', '')
        channel_id = data.get('channel_id')
        message_id = data.get('id')
        content_lower = content.lower().strip()
        
        # --- BLACKLISTED WORDS ---
        for word in BLACKLISTED_WORDS:
            if word in content_lower:
                await self.api("DELETE", f"/channels/{channel_id}/messages/{message_id}")
                await self.warn_user(user_id, username, channel_id, "Blacklisted language")
                return True
        
        # --- BLOCKED PATTERNS (scam links, invite links, etc) ---
        for pattern in BLOCKED_PATTERNS:
            match = re.search(pattern, content, re.IGNORECASE)
            if match:
                matched_text = match.group(0)
                # Check if it's our own invite
                is_allowed = any(inv in matched_text for inv in ALLOWED_INVITES)
                if not is_allowed:
                    mass_mention = matched_text.lower() in {"@everyone", "@here"}
                    warning = (
                        "Mass mentions are reserved for server Administrators."
                        if mass_mention else "Links/invites are not allowed without staff permission."
                    )
                    await self.api("DELETE", f"/channels/{channel_id}/messages/{message_id}")
                    await self.api("POST", f"/channels/{channel_id}/messages", {
                        "content": f"<@{user_id}> {warning}",
                    })
                    await self.log("📣 Mass Mention Blocked" if mass_mention else "🔗 Link Blocked",
                        f"**{username}** in <#{channel_id}>:\n`{content[:200]}`", 0xE67E22)
                    return True
        
        # --- SPAM DETECTION ---
        now = time.time()
        self.message_timestamps[user_id] = [
            t for t in self.message_timestamps[user_id] if now - t < SPAM_WINDOW
        ]
        self.message_timestamps[user_id].append(now)
        
        if len(self.message_timestamps[user_id]) >= SPAM_THRESHOLD:
            await self.mute_user(user_id, username, channel_id, SPAM_MUTE_DURATION, "Spam detected")
            self.message_timestamps[user_id] = []
            return True
        
        # --- CAPS LOCK DETECTION (>80% caps, >20 chars) ---
        if len(content) > 20:
            alpha_chars = [c for c in content if c.isalpha()]
            if alpha_chars and sum(1 for c in alpha_chars if c.isupper()) / len(alpha_chars) > 0.8:
                await self.api("POST", f"/channels/{channel_id}/messages", {
                    "content": f"<@{user_id}> Easy on the caps lock 😅"
                })
        return False

    async def handle_message(self, data):
        if not is_target_guild_event(data):
            return

        author = data.get('author', {})
        if author.get('bot'):
            return

        user_id = author.get('id')
        username = author.get('username', 'Unknown')
        content_lower = data.get('content', '').lower().strip()
        channel_id = data.get('channel_id')
        member_roles = set(data.get('member', {}).get('roles', []))
        if not self.is_guild_administrator(user_id, member_roles) and await self.moderate_message(data):
            return

        # --- TICKET STAFF RELAY (hide admin identity) ---
        if member_roles & STAFF_ROLES and content_lower not in TICKET_CLOSE_COMMANDS:
            # Check if this is a ticket thread
            channel_data = await self.api("GET", f"/channels/{channel_id}")
            if channel_data and channel_data.get('parent_id') == CHANNELS['open_ticket']:
                # Delete only after a confirmed replacement has been posted.
                await self.relay_ticket_staff_message(data)
                return

        # --- TICKET CLOSE COMMAND ---
        if content_lower in TICKET_CLOSE_COMMANDS:
            # Check if this is a ticket thread
            channel_data = await self.api("GET", f"/channels/{channel_id}")
            if channel_data and channel_data.get('parent_id') == CHANNELS['open_ticket']:
                # It's a ticket thread — close it
                username = author.get('username', 'Unknown')
                await self.api("POST", f"/channels/{channel_id}/messages", {
                    "embeds": [{
                        "title": "🔒 Ticket Closed",
                        "description": f"This ticket was closed by **{username}**.\n\nIf you need further help, open a new ticket in <#{CHANNELS['open_ticket']}>.",
                        "color": 0xE74C3C,
                    }]
                })
                # Archive and lock the thread
                await self.api("PATCH", f"/channels/{channel_id}", {
                    "archived": True,
                    "locked": True
                })
                await self.log("🔒 Ticket Closed", f"Ticket in <#{channel_id}> closed by **{username}**.", 0xE74C3C)
                print(f"  🔒 Ticket closed by {username}")
                return
        
        # --- ADMIN COMMAND: FIX PUBLIC CHANNEL VISIBILITY ---
        if content_lower == '!fixpublicchannels' and member_roles & STAFF_ROLES:
            results = await self.set_member_channel_visibility()
            ok = [f"{name} ({cid})" for name, cid, success in results if success and name != 'FETCH_CHANNELS']
            fail = [f"{name} ({cid})" for name, cid, success in results if not success and name != 'FETCH_CHANNELS']
            if results and results[0][0] == 'FETCH_CHANNELS':
                msg = f"❌ Could not fetch guild channels: {results[0][2]}"
            else:
                msg = f"✅ Updated member visibility on {len(ok)} target(s)."
                if ok:
                    msg += " Updated: " + ", ".join(ok[:10])
                if fail:
                    msg += " Failed: " + ", ".join(fail[:10])
            await self.api("POST", f"/channels/{channel_id}/messages", {"content": msg[:1900]})
            await self.log("🛠️ Public channel visibility updated", msg[:1900], 0x2ECC71)
            return

        # --- AUTO-RESPONSES ---
        for trigger, response in AUTO_RESPONSES.items():
            if trigger in content_lower:
                await self.api("POST", f"/channels/{channel_id}/messages", {
                    "content": response
                })
                return  # Only one auto-response per message

    # ============================================================
    # MODERATION ACTIONS
    # ============================================================
    
    async def warn_user(self, user_id, username, channel_id, reason):
        self.warned_users[user_id] += 1
        count = self.warned_users[user_id]
        
        if count >= 3:
            # Auto-mute after 3 warnings
            await self.mute_user(user_id, username, channel_id, 3600, f"3 warnings reached ({reason})")
        else:
            await self.api("POST", f"/channels/{channel_id}/messages", {
                "content": f"⚠️ <@{user_id}> Warning {count}/3: {reason}. Next warning may result in a mute."
            })
            await self.log("⚠️ Warning", 
                f"**{username}** — Warning {count}/3\nReason: {reason}\nChannel: <#{channel_id}>",
                0xF1C40F)
    
    async def mute_user(self, user_id, username, channel_id, duration, reason):
        # Use Discord's timeout feature
        timeout_until = datetime.fromtimestamp(
            time.time() + duration, tz=timezone.utc
        ).isoformat()
        
        await self.api("PATCH", f"/guilds/{GUILD_ID}/members/{user_id}", {
            "communication_disabled_until": timeout_until
        })
        
        minutes = duration // 60
        await self.api("POST", f"/channels/{channel_id}/messages", {
            "content": f"🔇 <@{user_id}> has been muted for {minutes} minutes. Reason: {reason}"
        })
        
        await self.log("🔇 User Muted", 
            f"**{username}** (`{user_id}`)\nDuration: {minutes} minutes\nReason: {reason}",
            0xE74C3C)
        
        print(f"  🔇 Muted {username} for {minutes}min: {reason}")

    # ============================================================
    # MESSAGE EDIT/DELETE LOGGING
    # ============================================================
    
    async def handle_message_update(self, data):
        if not is_target_guild_event(data):
            return

        author = data.get('author', {})
        if author.get('bot'):
            return
        
        content = data.get('content', '')
        channel_id = data.get('channel_id')
        username = author.get('username', 'Unknown')
        
        if content:  # Only log if we have the new content
            await self.log("✏️ Message Edited",
                f"**{username}** in <#{channel_id}>:\n{content[:500]}",
                0x3498DB)
    
    async def handle_message_delete(self, data):
        if not is_target_guild_event(data):
            return

        channel_id = data.get('channel_id')
        msg_id = data.get('id')
        # We don't have the content of deleted messages without caching
        # Just log the event
        await self.log("🗑️ Message Deleted",
            f"Message `{msg_id}` deleted in <#{channel_id}>",
            0x95A5A6)

    # ============================================================
    # BAN / UNBAN LOGGING
    # ============================================================
    
    async def handle_ban(self, data):
        user = data.get('user', {})
        username = user.get('username', 'Unknown')
        user_id = user.get('id')
        await self.log("🔨 User Banned",
            f"**{username}** (`{user_id}`) was banned.",
            0xFF0000)
    
    async def handle_unban(self, data):
        user = data.get('user', {})
        username = user.get('username', 'Unknown')
        user_id = user.get('id')
        await self.log("🔓 User Unbanned",
            f"**{username}** (`{user_id}`) was unbanned.",
            0x2ECC71)

    # ============================================================
    # GATEWAY CONNECTION
    # ============================================================
    
    async def heartbeat(self):
        while self.running:
            await asyncio.sleep(self.heartbeat_interval / 1000)
            if self.ws and not self.ws.closed:
                await self.ws.send_json({"op": 1, "d": self.sequence})

    async def connect(self):
        self.session = aiohttp.ClientSession()
        
        while self.running:
            try:
                async with self.session.ws_connect(GATEWAY_URL) as ws:
                    self.ws = ws
                    self.guild_owner_id = None
                    self.administrator_role_ids.clear()
                    
                    msg = await ws.receive_json()
                    self.heartbeat_interval = msg['d']['heartbeat_interval']
                    
                    heartbeat_task = asyncio.create_task(self.heartbeat())
                    
                    # Identify with all needed intents
                    # GUILDS(1) | GUILD_MEMBERS(2) | GUILD_MODERATION(4) | 
                    # GUILD_MESSAGE_REACTIONS(1024) | GUILD_MESSAGES(512) |
                    # MESSAGE_CONTENT(32768). Direct-message events are intentionally excluded.
                    intents = 1 | 2 | 4 | 512 | 1024 | 32768
                    
                    await ws.send_json({
                        "op": 2,
                        "d": {
                            "token": TOKEN,
                            "intents": intents,
                            "properties": {"os": "linux", "browser": "forge-marketing", "device": "forge-marketing"}
                        }
                    })
                    
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            self.sequence = data.get('s')
                            
                            if data['op'] == 0:
                                event = data['t']
                                d = data['d']
                                
                                if event == 'READY':
                                    self.session_id = d['session_id']
                                    print(f"🔥 Forge Marketing Bot v2 ONLINE")
                                    print(f"  Session: {self.session_id}")
                                    print(f"  Guilds: {len(d['guilds'])}")
                                    await self.setup_reaction_roles()
                                    await self.log("🤖 Bot Online", 
                                        "Forge Marketing bot connected and monitoring.", 0x2ECC71)
                                    if not self.education_refresh_started:
                                        self.education_refresh_started = True
                                        asyncio.create_task(self.run_education_upgrade())
                                    print("  ✅ Ready!")
                                elif event in GUILD_AUTHORITY_EVENTS:
                                    self.update_guild_authority(event, d)
                                elif event in TARGET_GUILD_EVENTS and not is_target_guild_event(d):
                                    continue
                                elif event == 'MESSAGE_REACTION_ADD':
                                    await self.handle_reaction_add(d)
                                elif event == 'MESSAGE_REACTION_REMOVE':
                                    await self.handle_reaction_remove(d)
                                elif event == 'GUILD_MEMBER_ADD':
                                    await self.handle_member_join(d)
                                elif event == 'GUILD_MEMBER_REMOVE':
                                    await self.handle_member_leave(d)
                                elif event == 'INTERACTION_CREATE':
                                    await self.handle_interaction(d)
                                elif event == 'MESSAGE_CREATE':
                                    await self.handle_message(d)
                                elif event == 'MESSAGE_UPDATE':
                                    await self.handle_message_update(d)
                                elif event == 'MESSAGE_DELETE':
                                    await self.handle_message_delete(d)
                                elif event == 'GUILD_BAN_ADD':
                                    await self.handle_ban(d)
                                elif event == 'GUILD_BAN_REMOVE':
                                    await self.handle_unban(d)
                                    
                            elif data['op'] == 7:
                                print("  🔄 Reconnect requested")
                                break
                            elif data['op'] == 9:
                                print("  ❌ Invalid session")
                                await asyncio.sleep(5)
                                break
                    
                    heartbeat_task.cancel()
                    
            except Exception as e:
                print(f"  ❌ Connection error: {e}")
                await asyncio.sleep(5)
        
        await self.session.close()

    def stop(self):
        self.running = False

async def main():
    bot = ForgeBot()
    await bot.connect()

if __name__ == "__main__":
    asyncio.run(main())

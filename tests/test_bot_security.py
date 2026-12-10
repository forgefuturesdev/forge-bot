import os
from types import SimpleNamespace
import sys
import types
import unittest
from unittest.mock import AsyncMock

os.environ.setdefault("DISCORD_BOT_TOKEN", "test-token")
os.environ.setdefault("DISCORD_GUILD_ID", "forge-guild")

aiohttp_stub = types.ModuleType("aiohttp")
aiohttp_stub.ClientSession = object
aiohttp_stub.WSMsgType = SimpleNamespace(TEXT="TEXT")
sys.modules.setdefault("aiohttp", aiohttp_stub)

requests_stub = types.ModuleType("requests")
requests_stub.RequestException = Exception
requests_stub.Response = SimpleNamespace
requests_stub.request = lambda *args, **kwargs: None
requests_stub.get = lambda *args, **kwargs: None
requests_stub.post = lambda *args, **kwargs: None
sys.modules.setdefault("requests", requests_stub)

import bot


def staff_message(**overrides):
    message = {
        "attachments": [],
        "author": {"bot": False, "id": "staff-1", "username": "Joe"},
        "channel_id": "ticket-thread",
        "content": "We can help with that.",
        "guild_id": bot.GUILD_ID,
        "id": "original-message",
        "member": {"roles": [bot.ROLES["founder"]]},
    }
    message.update(overrides)
    return message


class BotSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_guild_owner_and_administrator_skip_automatic_message_blocks(self):
        forge_bot = bot.ForgeBot()
        forge_bot.api = AsyncMock()
        forge_bot.update_guild_authority("GUILD_CREATE", {
            "id": bot.GUILD_ID,
            "owner_id": "owner",
            "roles": [{"id": "operations", "name": "Operations", "permissions": "8"}],
        })

        for user_id, role_ids in [("owner", []), ("administrator", ["operations"])]:
            for content in ("@everyone Guide is live", "@here Guide is live", "free nitro",
                            "discord.gg/example", "CHECK THIS GUIDE AND SEND ME A MESSAGE"):
                await forge_bot.handle_message(staff_message(
                    content=content,
                    author={"id": user_id},
                    member={"roles": role_ids},
                ))

        forge_bot.api.assert_not_awaited()
        self.assertFalse(forge_bot.message_timestamps)
        self.assertFalse(forge_bot.warned_users)

    async def test_role_name_and_events_from_other_servers_do_not_bypass_moderation(self):
        forge_bot = bot.ForgeBot()
        forge_bot.api = AsyncMock()
        forge_bot.log = AsyncMock()
        forge_bot.update_guild_authority("GUILD_CREATE", {
            "id": bot.GUILD_ID,
            "owner_id": "owner",
            "roles": [{"id": "name-only", "name": "Administrator", "permissions": "16"}],
        })
        forge_bot.update_guild_authority("GUILD_ROLE_UPDATE", {
            "guild_id": "another-guild",
            "role": {"id": "name-only", "permissions": "8"},
        })
        forge_bot.update_guild_authority("GUILD_CREATE", {
            "id": "another-guild", "owner_id": "staff-1", "roles": [],
        })

        await forge_bot.handle_message(staff_message(
            content="@everyone Guide is live",
            member={"roles": ["name-only"]},
        ))

        calls = forge_bot.api.await_args_list
        self.assertEqual(calls[0].args, ("DELETE", "/channels/ticket-thread/messages/original-message"))
        self.assertIn("Mass mentions are reserved", calls[1].args[2]["content"])
        self.assertIn("Mass Mention Blocked", forge_bot.log.await_args.args[0])

    async def test_members_still_have_spam_and_link_checks(self):
        forge_bot = bot.ForgeBot()
        forge_bot.api = AsyncMock()
        forge_bot.log = AsyncMock()
        forge_bot.mute_user = AsyncMock()
        member = {"roles": []}
        await forge_bot.handle_message(staff_message(content="discord.gg/example", member=member))
        self.assertIn("Links/invites", forge_bot.api.await_args_list[-1].args[2]["content"])

        for _ in range(bot.SPAM_THRESHOLD):
            await forge_bot.handle_message(staff_message(content="Regular message", member=member))
        forge_bot.mute_user.assert_awaited_once_with(
            "staff-1", "Joe", "ticket-thread", bot.SPAM_MUTE_DURATION, "Spam detected",
        )

    def test_live_guild_role_updates_and_deletion_revoke_the_exemption(self):
        forge_bot = bot.ForgeBot()
        forge_bot.update_guild_authority("GUILD_CREATE", {"id": bot.GUILD_ID, "owner_id": "owner", "roles": []})
        new_role = {"guild_id": bot.GUILD_ID, "role": {"id": "admin-role", "permissions": "24"}}
        self.assertFalse(forge_bot.is_guild_administrator("member", {"admin-role"}))
        forge_bot.update_guild_authority("GUILD_ROLE_CREATE", new_role)
        self.assertTrue(forge_bot.is_guild_administrator("member", {"admin-role"}))
        forge_bot.update_guild_authority("GUILD_ROLE_UPDATE", {
            "guild_id": bot.GUILD_ID, "role": {"id": "admin-role", "permissions": "16"},
        })
        self.assertFalse(forge_bot.is_guild_administrator("member", {"admin-role"}))
        forge_bot.update_guild_authority("GUILD_ROLE_UPDATE", new_role)
        forge_bot.update_guild_authority("GUILD_ROLE_DELETE", {"guild_id": bot.GUILD_ID, "role_id": "admin-role"})
        self.assertFalse(forge_bot.is_guild_administrator("member", {"admin-role"}))
        forge_bot.update_guild_authority("GUILD_UPDATE", {"id": bot.GUILD_ID, "owner_id": "new-owner"})
        self.assertFalse(forge_bot.is_guild_administrator("owner", set()))
        self.assertTrue(forge_bot.is_guild_administrator("new-owner", set()))
        forge_bot.update_guild_authority("GUILD_DELETE", {"id": bot.GUILD_ID, "unavailable": True})
        self.assertFalse(forge_bot.is_guild_administrator("new-owner", set()))

    async def test_direct_message_is_ignored_before_moderation(self):
        forge_bot = bot.ForgeBot()
        forge_bot.api = AsyncMock()

        await forge_bot.handle_message(staff_message(guild_id=None, content="free nitro"))

        forge_bot.api.assert_not_awaited()

    async def test_other_guild_is_ignored(self):
        forge_bot = bot.ForgeBot()
        forge_bot.api = AsyncMock()

        await forge_bot.handle_message(staff_message(guild_id="another-guild"))

        forge_bot.api.assert_not_awaited()

    async def test_ticket_relay_posts_before_deleting_original(self):
        forge_bot = bot.ForgeBot()
        calls = []

        async def fake_api(method, path, data=None):
            calls.append((method, path, data))
            if method == "GET":
                return {"parent_id": bot.CHANNELS["open_ticket"]}
            if method == "POST" and path == "/channels/ticket-thread/messages":
                return {"id": "relay-message"}
            return {}

        forge_bot.api = fake_api

        await forge_bot.handle_message(staff_message())

        relay_index = next(
            index for index, call in enumerate(calls)
            if call[0] == "POST" and call[1] == "/channels/ticket-thread/messages"
        )
        delete_index = next(
            index for index, call in enumerate(calls)
            if call[0] == "DELETE" and call[1].endswith("/original-message")
        )
        self.assertLess(relay_index, delete_index)

        relay_payload = calls[relay_index][2]
        self.assertEqual(relay_payload["allowed_mentions"], {"parse": []})
        self.assertEqual(relay_payload["embeds"][0]["author"]["name"], "Forge Team")

        ticket_posts = [
            call for call in calls
            if call[0] == "POST" and call[1] == "/channels/ticket-thread/messages"
        ]
        self.assertEqual(len(ticket_posts), 1)

        audit_payloads = [
            call[2] for call in calls
            if call[0] == "POST" and call[1] == f"/channels/{bot.CHANNELS['mod_logs']}/messages"
        ]
        self.assertEqual(len(audit_payloads), 1)
        audit_description = audit_payloads[0]["embeds"][0]["description"]
        self.assertIn("staff-1", audit_description)
        self.assertNotIn("We can help with that.", audit_description)

    async def test_failed_ticket_relay_preserves_original(self):
        forge_bot = bot.ForgeBot()
        calls = []

        async def fake_api(method, path, data=None):
            calls.append((method, path, data))
            if method == "GET":
                return {"parent_id": bot.CHANNELS["open_ticket"]}
            if method == "POST" and path == "/channels/ticket-thread/messages":
                return None
            return {}

        forge_bot.api = fake_api

        await forge_bot.handle_message(staff_message())

        original_deletes = [
            call for call in calls
            if call[0] == "DELETE" and call[1].endswith("/original-message")
        ]
        self.assertEqual(original_deletes, [])

    async def test_attachment_relay_uses_copied_file_and_audit(self):
        forge_bot = bot.ForgeBot()
        forge_bot.download_ticket_attachments = AsyncMock(return_value=[{
            "content": b"image-bytes",
            "content_type": "image/png",
            "filename": "chart.png",
        }])
        forge_bot.api_multipart = AsyncMock(return_value={"id": "relay-message"})
        forge_bot.api = AsyncMock(return_value={})
        forge_bot.log = AsyncMock()

        relayed = await forge_bot.relay_ticket_staff_message(staff_message(
            attachments=[{
                "content_type": "image/png",
                "filename": "chart.png",
                "size": 11,
                "url": "https://cdn.discordapp.com/attachments/1/2/chart.png",
            }],
        ))

        self.assertTrue(relayed)
        payload = forge_bot.api_multipart.await_args.args[1]
        self.assertEqual(payload["attachments"], [{"id": 0, "filename": "chart.png"}])
        forge_bot.api.assert_awaited_once_with(
            "DELETE",
            "/channels/ticket-thread/messages/original-message",
        )
        forge_bot.log.assert_awaited_once()

    async def test_untrusted_attachment_host_is_rejected(self):
        forge_bot = bot.ForgeBot()

        files = await forge_bot.download_ticket_attachments([{
            "filename": "file.png",
            "size": 10,
            "url": "https://example.com/file.png",
        }])

        self.assertIsNone(files)


if __name__ == "__main__":
    unittest.main()

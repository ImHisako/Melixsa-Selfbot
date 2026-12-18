import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from pyrogram import raw
from pyrogram.connection import MTProxy
from pyrogram.crypto import rsa
from pyrogram.session import Auth

from Cogs.core import config_tools, mtproxy_tools, runtime
from MelixsaUI.backend import bridge


SECRET = "0123456789abcdef" * 2
PROXY = {"enabled": True, "host": "proxy.example.org", "port": 443, "secret": SECRET}


def reply_to_probe(connection, *, wrong_nonce=False, unknown_key=False):
    request = connection.send.await_args.args[0]
    nonce = int.from_bytes(request[24:40], "little", signed=True)
    if request[20:] != raw.functions.ReqPqMulti(nonce=nonce).write():
        raise AssertionError("Unexpected probe")
    response = raw.types.ResPQ(
        nonce=nonce ^ int(wrong_nonce), server_nonce=123, pq=b"test",
        server_public_key_fingerprints=[0 if unknown_key else next(iter(rsa.server_public_keys))],
    )
    return Auth.pack(response, server_time=123) + b"padding"


class MTProxyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / ".env"
        self.path.write_text("# local\nOTHER=keep\n", encoding="utf-8")
        for mock in (patch.dict(os.environ), patch.object(bridge, "ROOT", self.root),
                     patch.object(runtime, "DATA_DIR", self.root),
                     patch.object(runtime, "STATE_FILE", self.root / "state.json"),
                     patch.object(runtime, "state", runtime.MonitorState())):
            mock.start()
            self.addCleanup(mock.stop)
        for key in config_tools.MTPROXY_KEYS:
            os.environ.pop(key, None)

    def test_direct_by_default_and_proxy_unchanged_by_credentials(self):
        self.assertIsNone(mtproxy_tools.load(self.path).proxy())
        mtproxy_tools.save(self.path, PROXY)
        env = {"TELEGRAM_API_ID": "123", "TELEGRAM_API_HASH": "a" * 32}
        config_tools.load_credentials(self.path, env)
        self.assertFalse(set(config_tools.MTPROXY_KEYS) & env.keys())
        self.assertIn("# local\nOTHER=keep\n", self.path.read_text(encoding="utf-8"))
        with patch.object(runtime.console_tools, "setup") as setup, patch.dict(os.environ, env):
            app = runtime.telegram_client(self.path)
        self.assertIn(SECRET, setup.call_args.kwargs["secrets"])
        self.assertIsInstance(app.proxy, MTProxy)
        self.assertEqual((app.proxy.hostname, app.proxy.port), ("proxy.example.org", 443))
        self.assertEqual(app.proxy.secret, bytes.fromhex(SECRET))

    def test_native_formats_and_ipv6(self):
        for secret in (SECRET, "dd" + SECRET, "ee" + SECRET + b"example.org".hex()):
            mtproxy_tools.save(self.path, {**PROXY, "host": "[2001:db8::1]", "secret": secret})
            proxy = mtproxy_tools.load(self.path).proxy()
            self.assertEqual(proxy.hostname, "2001:db8::1")
            self.assertEqual(proxy.sni_hostname, "example.org" if secret.startswith("ee") else None)

    async def test_kurigram_opens_the_configured_proxy_on_loopback(self):
        reached = asyncio.Event()

        async def receive(reader, writer):
            try:
                if await reader.read(1024):
                    reached.set()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(receive, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            mtproxy_tools.save(self.path, {**PROXY, "host": "127.0.0.1", "port": port})
            with patch.object(config_tools, "load_credentials", return_value=(123, "a" * 32)), \
                    patch.object(runtime.console_tools, "setup"):
                client = runtime.telegram_client(self.path)
            # La destinazione diretta è inutilizzabile. Solo il proxy locale può rispondere.
            connection = client.connection_factory(dc_id=2, server_address="127.0.0.1", port=0,
                                                   test_mode=True, proxy=client.proxy)
            try:
                await asyncio.wait_for(connection.connect(), 3)
                await asyncio.wait_for(reached.wait(), 2)
            finally:
                await connection.close()

    def test_invalid_input_never_writes_or_echoes_secret(self):
        original = self.path.read_bytes()
        for changes in ({"enabled": 1}, {"port": True}, {"port": 0}, {"port": 65536},
                        {"host": "bad host"}, {"host": "proxy.org\nOTHER=injected"},
                        {"secret": "not-a-valid-key"}, {"secret": SECRET + "\nOTHER=value"},
                        {"secret": ""}, {"unexpected": True}):
            with self.assertRaises(ValueError) as error:
                mtproxy_tools.save(self.path, {**PROXY, **changes})
            self.assertNotIn(SECRET, str(error.exception))
            self.assertNotIn("not-a-valid-key", str(error.exception))
            self.assertEqual(original, self.path.read_bytes())

    def test_environment_takes_priority_without_writing_to_disk(self):
        mtproxy_tools.save(self.path, PROXY)
        original = self.path.read_bytes()
        os.environ["MTPROXY_PORT"] = "8443"
        self.assertEqual(mtproxy_tools.load(self.path).proxy().port, 8443)
        self.assertTrue(mtproxy_tools.snapshot(self.path)["managed"])
        os.environ["MTPROXY_ENABLED"] = "0"
        self.assertIsNone(mtproxy_tools.load(self.path).proxy())
        with self.assertRaises(ValueError):
            mtproxy_tools.save(self.path, PROXY)
        self.assertEqual(original, self.path.read_bytes())

    async def test_invalid_env_blocks_login_without_disclosing_secret(self):
        desktop = bridge.DesktopBridge()
        self.addAsyncCleanup(desktop.close)
        for bad in ("MTPROXY_ENABLED=maybe", "MTPROXY_ENABLED=1", "MTPROXY_PORT=70000",
                    "MTPROXY_HOST=proxy.org\nMTPROXY_SECRET=invalid-private-key"):
            self.path.write_text("MTPROXY_ENABLED=1\n" + bad, encoding="utf-8")
            with patch.object(config_tools, "load_credentials", return_value=(123, "a" * 32)), \
                    patch("pyrogram.Client") as client, self.assertRaises(ValueError) as error:
                await desktop.connect()
            client.assert_not_called()
            self.assertIsNone(desktop.login_lock)
            self.assertTrue(desktop.snapshot()["mtproxy"]["invalid"])
            self.assertNotIn("invalid-private-key", str(error.exception) + json.dumps(desktop.snapshot()))

    async def test_ui_keeps_secret_private_and_login_uses_saved_proxy(self):
        desktop = bridge.DesktopBridge()
        self.addAsyncCleanup(desktop.close)

        async def save(values):
            result = await desktop.dispatch("update_settings", {"mtproxy": values})
            self.assertNotIn(SECRET, json.dumps(result))
            self.assertFalse(runtime.STATE_FILE.exists())
            return result["mtproxy"]

        status = await save(PROXY)
        self.assertTrue(status["has_secret"])
        self.assertEqual(status["host"], PROXY["host"])
        await save({**PROXY, "port": 8443, "secret": ""})
        with patch.object(config_tools, "load_credentials", return_value=(123, "a" * 32)), \
                patch.object(runtime.console_tools, "setup"), \
                patch("pyrogram.Client.connect", new=AsyncMock(return_value=False)):
            await desktop.connect()
        self.assertEqual(desktop.login_client.proxy.port, 8443)
        self.assertEqual(desktop.login_client.proxy.secret, bytes.fromhex(SECRET))
        with self.assertRaises(ValueError):
            await save({"enabled": False})
        await desktop.disconnect()
        self.assertFalse((await save({"enabled": False}))["enabled"])
        self.assertIsNone(mtproxy_tools.load(self.path).proxy())
        await save({**PROXY, "secret": ""})
        self.assertEqual(mtproxy_tools.load(self.path).proxy().secret, bytes.fromhex(SECRET))

    async def test_live_and_mixed_settings_do_not_change_env(self):
        desktop = bridge.DesktopBridge()
        self.addAsyncCleanup(desktop.close)
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            await desktop.update_settings({"mtproxy": PROXY, "prefix": "!"})
        desktop.connection = "connected"
        with self.assertRaises(ValueError):
            await desktop.update_settings({"mtproxy": PROXY})
        self.assertEqual(original, self.path.read_bytes())

    async def test_probe_uses_unsaved_form_without_login_or_persistence(self):
        desktop = bridge.DesktopBridge()
        self.addAsyncCleanup(desktop.close)
        original = self.path.read_bytes()
        connection = AsyncMock()
        connection.recv.side_effect = lambda: reply_to_probe(connection)
        with patch.object(mtproxy_tools, "Connection", return_value=connection) as factory, \
                patch.object(mtproxy_tools.time, "perf_counter", side_effect=[11, 11.042]), \
                patch.object(runtime, "telegram_client") as login:
            result = await desktop.dispatch("test_mtproxy", PROXY)
        self.assertEqual(result, {"latency_ms": 42})
        self.assertEqual(desktop.connection, "offline")
        login.assert_not_called()
        self.assertEqual(factory.call_args.kwargs["proxy"].hostname, PROXY["host"])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse((self.root / "melixsa.session").exists())
        connection.close.assert_awaited_once()

    async def test_probe_accepts_saved_secret_and_system_settings(self):
        mtproxy_tools.save(self.path, PROXY)
        connection = AsyncMock()
        connection.recv.side_effect = lambda: reply_to_probe(connection)
        with patch.object(mtproxy_tools, "Connection", return_value=connection) as factory:
            await mtproxy_tools.test_proxy(self.path, {**PROXY, "secret": "", "port": 8443})
            proxy = factory.call_args.kwargs["proxy"]
            self.assertEqual((proxy.port, proxy.secret), (8443, bytes.fromhex(SECRET)))
            os.environ["MTPROXY_HOST"] = "managed.example.org"
            await mtproxy_tools.test_proxy(self.path, {})
            self.assertEqual(factory.call_args.kwargs["proxy"].hostname, "managed.example.org")
            with self.assertRaises(ValueError):
                await mtproxy_tools.test_proxy(self.path, PROXY)
            self.assertEqual(factory.call_count, 2)

    async def test_probe_rejects_unrelated_or_missing_responses(self):
        for reply in (lambda c: None, lambda c: b"bad packet",
                      lambda c: reply_to_probe(c, wrong_nonce=True),
                      lambda c: reply_to_probe(c, unknown_key=True)):
            connection = AsyncMock()
            connection.recv.side_effect = lambda: reply(connection)
            with patch.object(mtproxy_tools, "Connection", return_value=connection), \
                    self.assertRaisesRegex(ValueError, "Risposta MTProxy non valida"):
                await mtproxy_tools.test_proxy(self.path, PROXY)
            connection.close.assert_awaited_once()

    async def test_open_tcp_port_without_mtproto_reply_is_not_a_working_proxy(self):
        reached = asyncio.Event()

        async def receive(reader, writer):
            try:
                # Attendi anche la richiesta dopo il saluto iniziale del proxy.
                await reader.readexactly(65)
                reached.set()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(receive, "127.0.0.1", 0)
        async with server:
            values = {**PROXY, "host": "127.0.0.1", "port": server.sockets[0].getsockname()[1]}
            with self.assertRaisesRegex(ValueError, "Risposta MTProxy non valida"):
                await mtproxy_tools.test_proxy(self.path, values)
            self.assertTrue(reached.is_set())

    async def test_probe_failure_and_timeout_close_connection_and_hide_details(self):
        connection = AsyncMock()
        connection.connect.side_effect = OSError(SECRET)
        with patch.object(mtproxy_tools, "Connection", return_value=connection), \
                self.assertRaisesRegex(ValueError, "non raggiungibile") as error:
            await mtproxy_tools.test_proxy(self.path, PROXY)
        self.assertNotIn(SECRET, str(error.exception))
        connection.close.assert_awaited_once()

        connection = AsyncMock()
        connection.recv.side_effect = asyncio.Event().wait
        with patch.object(mtproxy_tools, "Connection", return_value=connection), \
                patch.object(mtproxy_tools, "PROBE_TIMEOUT", 0.05), \
                self.assertRaisesRegex(ValueError, "Test scaduto"):
            await mtproxy_tools.test_proxy(self.path, PROXY)
        connection.close.assert_awaited_once()

    async def test_probe_never_connects_directly_or_during_login(self):
        desktop = bridge.DesktopBridge()
        self.addAsyncCleanup(desktop.close)
        with patch.object(mtproxy_tools, "Connection") as factory:
            for values in ({}, {"enabled": False}, {**PROXY, "port": 0}, {**PROXY, "secret": "bad"}):
                with self.assertRaises(ValueError):
                    await desktop.dispatch("test_mtproxy", values)
            for state in ("connected", "login_code", "connecting"):
                desktop.connection = state
                with self.assertRaises(ValueError):
                    await desktop.dispatch("test_mtproxy", PROXY)
            factory.assert_not_called()

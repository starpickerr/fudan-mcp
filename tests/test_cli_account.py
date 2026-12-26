import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from elearning_mcp.server import create_server
from elearning_mcp.store import ElearningStore, PASSWORD_MASK


class CliAccountTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / 'data'
        self.env = Path(temp.name) / '.env'
        self.env.write_text("ELEARNING_USERNAME=student\nELEARNING_PASSWORD='private-${HOME}'\n")

    def open_store(self):
        return ElearningStore(self.data, cli_env=self.env)

    def test_password_stays_in_cli_file_and_changes_are_picked_up(self):
        store = self.open_store()
        self.assertEqual(store.load_settings()['password'], 'private-${HOME}')
        store.save_settings({'password': PASSWORD_MASK, 'courses': ['2']})
        store.save_file_sync_settings(str(self.data))
        self.assertNotIn('private-', store.settings_path.read_text())
        self.assertNotIn('private-', str(store.public_settings()))
        self.env.write_text("ELEARNING_USERNAME=student\nELEARNING_PASSWORD=changed\n")
        self.assertEqual(store.load_settings()['password'], 'changed')
        with self.assertRaises(ValueError):
            ElearningStore(self.data).load_settings()

    def test_no_credential_forwarding_or_automatic_rebinding(self):
        store = self.open_store()
        for payload in [{'base_url': 'https://another.example'}, {'username': 'other'}]:
            with self.assertRaises(ValueError):
                store.resolve_settings(payload)
        self.env.write_text('ELEARNING_USERNAME=other\nELEARNING_PASSWORD=another\n')
        with self.assertRaises(ValueError):
            store.load_settings()
        self.env.unlink()
        with self.assertRaises(ValueError):
            store.load_settings()
        store.delete_settings()
        self.assertFalse(self.open_store().load_settings()['username'])

    def test_explicit_settings_replace_cli_reference(self):
        store = self.open_store()
        store.save_settings({'token': 'explicit'})
        cfg = self.open_store().load_settings()
        self.assertFalse(cfg['password'])
        self.assertNotIn('cli_account', cfg)
        self.assertEqual(cfg['token'], 'explicit')

    def test_host_modes_are_separate(self):
        for options in ({'dsh_credentials': True}, {'hosted_connector': True}, {'legacy_dir': self.data}):
            with self.assertRaises(ValueError):
                create_server(self.data, cli_env=self.env, **options)

    async def test_full_stdio_contract_and_delete(self):
        root = Path(__file__).resolve().parents[1]
        spec = json.loads((root / 'elearning_mcp/methods.json').read_text())
        args = [str(root / 'mcp_server.py'), '--data-dir', str(self.data), '--cli-env', str(self.env)]
        server = StdioServerParameters(command=sys.executable, args=args, cwd=str(self.data.parent))
        async with stdio_client(server) as pipes, ClientSession(*pipes) as client:
            await client.initialize()
            self.assertEqual({t.name for t in (await client.list_tools()).tools}, set(spec))
            settings = await client.call_tool('get_settings', {})
            self.assertTrue(settings.structuredContent['value']['password_set'])
            self.assertNotIn('private-', str(settings))
            result = await client.call_tool('delete_settings', {})
            self.assertFalse(result.isError)
        self.assertFalse(self.open_store().load_settings()['username'])
        self.assertIn('private-', self.env.read_text())

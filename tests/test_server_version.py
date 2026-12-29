"""The wire version identifies this service distribution, not its MCP SDK."""
import asyncio
from base64 import b64decode
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ServerVersionTest(unittest.IsolatedAsyncioTestCase):
    def test_package_and_frozen_service_share_the_project_version(self):
        import elearning_mcp
        import fudan_mcp

        root = Path(__file__).resolve().parents[1]
        project = tomllib.loads((root / 'pyproject.toml').read_text())['project']
        service = json.loads((root / 'plugin' / 'source-lock.json').read_text())
        self.assertEqual(fudan_mcp.__version__, project['version'])
        self.assertEqual(elearning_mcp.__version__, project['version'])
        self.assertEqual(service['version'], project['version'])
        for command in ('fudan-mcp', 'elearning-mcp'):
            self.assertEqual(project['scripts'][command], 'fudan_mcp.server:cli')

    async def test_initialize_reports_service_distribution_version(self):
        root = Path(__file__).resolve().parents[1]
        expected = tomllib.loads((root / 'pyproject.toml').read_text())['project']['version']
        with tempfile.TemporaryDirectory() as data:
            parameters = StdioServerParameters(
                command=sys.executable,
                args=[str(root / 'mcp_server.py'), '--data-dir', data],
                env={'HOME': data, 'PYTHONDONTWRITEBYTECODE': '1'},
            )
            async with stdio_client(parameters) as (read, write):
                async with ClientSession(read, write) as session:
                    result = await asyncio.wait_for(session.initialize(), timeout=10)
        self.assertEqual(result.serverInfo.name, 'fudan-mcp')
        self.assertEqual(result.serverInfo.version, expected)
        (icon,) = result.serverInfo.icons
        self.assertEqual(icon.mimeType, "image/png")
        self.assertEqual(icon.sizes, ["128x128"])
        header, encoded = icon.src.split(",", 1)
        self.assertEqual(header, "data:image/png;base64")
        png = b64decode(encoded, validate=True)
        self.assertEqual(png, (root / "fudan_mcp/emblem.png").read_bytes())
        self.assertEqual(sha256(png).hexdigest(), "21906b70816b9e83808caed54c13ccf75dc79f72b6d11de1ed9e0cf17e56b0e6")

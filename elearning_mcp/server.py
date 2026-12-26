"""Compatibility entry point for previous eLearning MCP installations."""
from fudan_mcp.server import cli, create_server, main
from .service import ElearningService

__all__ = ["cli", "create_server", "main", "ElearningService"]

if __name__ == "__main__":
    cli()

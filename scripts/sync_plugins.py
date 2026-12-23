"""Rewrite or check the plugin directories checked in at the repository root.

    plugins/zulipchat/  Claude Code, Codex and Copilot CLI, listed in
                        .claude-plugin/marketplace.json and
                        .agents/plugins/marketplace.json
    pancode/            PanCode, listed in PanHub

Both come from the exporter and the packaged skill, which are canonical.

    uv run python scripts/sync_plugins.py [--check]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from zulipchat_mcp import __version__
from zulipchat_mcp.integrations.agent_package import (
    claude_plugin_files,
    pancode_plugin_files,
    portable_plugin_files,
)
from zulipchat_mcp.integrations.registry import _build_base_config

ROOT = Path(__file__).resolve().parents[1]


def expected() -> dict[str, dict[str, str]]:
    """Directory to file contents. The server finds ~/.zuliprc by itself."""
    portable = portable_plugin_files(
        {"command": "uvx", "args": [f"zulipchat-mcp@{__version__}"]}
    )
    return {
        "plugins/zulipchat": portable | claude_plugin_files(portable),
        "pancode": pancode_plugin_files(
            _build_base_config("~/.zuliprc", None, False, "full")
        ),
    }


def problems(root: Path = ROOT) -> list[tuple[str, Path]]:
    """(stale, missing or extra; path) for each file that differs."""
    found = []
    for directory, files in expected().items():
        base = root / directory
        present = {p for p in base.rglob("*") if p.is_file() or p.is_symlink()}
        found += [("extra", p) for p in sorted(present - {base / f for f in files})]
        for relative, content in sorted(files.items()):
            path = base / relative
            if path not in present:
                found.append(("missing", path))
            elif path.is_symlink() or path.read_bytes() != content.encode():
                found.append(("stale", path))
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    found = problems()
    files = {
        ROOT / directory / relative: content
        for directory, contents in expected().items()
        for relative, content in contents.items()
    }
    for problem, path in found:
        print(f"{problem}: {path.relative_to(ROOT)}")
        if not check:
            path.unlink(missing_ok=True)
            if path in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(files[path].encode())
    sys.exit(1 if check and found else 0)


if __name__ == "__main__":
    main()

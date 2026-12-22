"""Interactive setup wizard for ZulipChat MCP.

Scans system for zuliprc files, validates credentials, and generates
MCP client configuration for major clients.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from zulip import Client

from . import __version__
from .config import load_zuliprc_credentials
from .integrations.registry import _build_base_config, _render_for_client

# Client id in the integration registry, and what to call it. The last entry is
# the fallback for an unknown choice.
CLIENTS = [
    ("claude-code", "Claude Code (CLI)"),
    ("claude-desktop", "Claude Desktop"),
    ("gemini", "Gemini CLI"),
    ("codex", "Codex"),
    ("cursor", "Cursor"),
    ("windsurf", "Windsurf"),
    ("vscode", "VS Code / GitHub Copilot"),
    ("opencode", "OpenCode"),
    ("antigravity", "Antigravity"),
    ("copilot", "Copilot CLI"),
    ("pancode", "PanCode"),
    ("generic", "Another client (print JSON)"),
]

# ANSI colors for terminal output
BLUE = "\033[94m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse setup wizard CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Interactive setup wizard for ZulipChat MCP."
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser.parse_args(argv)


def print_header() -> None:
    """Print the wizard header."""
    print(f"\n{BLUE}{BOLD}ZulipChat MCP Setup Wizard{RESET}")
    print("=" * 48)
    print("This wizard will:")
    print("  1. Find zuliprc files on your system")
    print("  2. Validate your Zulip credentials")
    print("  3. Choose the core or the full tool set")
    print("  4. Generate MCP client configuration")
    print("=" * 48 + "\n")


def prompt(question: str, default: str | None = None) -> str:
    """Prompt user for input."""
    if default:
        user_input = input(f"{question} [{default}]: ").strip()
        return user_input if user_input else default
    return input(f"{question}: ").strip()


def _plain(text: object) -> str:
    """Text from a file or a server, safe to print: no terminal escapes."""
    return "".join(ch for ch in str(text) if ch.isprintable() or ch == " ")


def scan_for_zuliprc_files() -> list[Path]:
    """Find candidate zuliprc files, the ones you placed deliberately first.

    The first entry is the default choice. A file that merely arrived (a
    download, a zuliprc shipped in the directory the wizard runs from) is
    listed last, so pressing Enter never selects it over your own.
    """
    home = Path.home()

    def matches(patterns: list[tuple[Path, str]]) -> list[Path]:
        found: list[Path] = []
        for base_dir, pattern in patterns:
            if not base_dir.exists():
                continue
            try:
                candidates = list(base_dir.glob(pattern))
            except (OSError, PermissionError):
                continue
            for match in candidates:
                try:
                    if match.is_file() and match not in found:
                        if "[api]" in match.read_text(errors="ignore")[:500].lower():
                            found.append(match)
                except (OSError, PermissionError):
                    continue
        # Newest first within a group.
        found.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        return found

    standard = [
        path
        for path in (home / ".zuliprc", home / ".config" / "zulip" / "zuliprc")
        if path.is_file()
    ]
    named = matches(
        [
            (home, ".zuliprc-*"),
            (home, "*zuliprc*"),
            (home / ".config", "**/zuliprc*"),
            (home / ".config" / "zulip", "*"),
        ]
    )
    arrived = matches([(home / "Downloads", "*zuliprc*"), (Path.cwd(), "zuliprc")])
    ordered: list[Path] = []
    for path in (*standard, *named, *arrived):
        if path not in ordered:
            ordered.append(path)
    return ordered


def validate_zuliprc(path: Path, silent: bool = False) -> dict[str, Any] | None:
    """Validate a zuliprc file by attempting to connect."""
    if not path.exists():
        if not silent:
            print(f"{RED}File not found: {path}{RESET}")
        return None

    if not silent:
        print(f"{DIM}Testing {path}...{RESET}", end=" ", flush=True)

    try:
        credentials = load_zuliprc_credentials(str(path))
        client = Client(
            email=credentials["email"],
            api_key=credentials["api_key"],
            site=credentials["site"],
            config_file=credentials["config_file"],
            retry_on_errors=False,
        )
        result = client.get_profile()

        if result.get("result") == "success":
            user_name = result.get("full_name", "Unknown")
            user_email = result.get("email", "unknown")
            is_bot = result.get("is_bot", False)

            if not silent:
                identity = "Bot" if is_bot else "User"
                print(f"{GREEN}OK{RESET} - {identity}: {_plain(user_name)}")

            return {
                "path": str(path.resolve()),
                "email": user_email,
                "name": user_name,
                "is_bot": is_bot,
            }

        if not silent:
            print(f"{RED}Failed{RESET} - {_plain(result.get('msg', 'Unknown error'))}")
        return None

    except Exception as e:
        if not silent:
            print(f"{RED}Error{RESET} - {_plain(e)}")
        return None


def display_found_files(files: list[Path]) -> None:
    """Display found zuliprc files with indices."""
    print(f"\n{BOLD}Found {len(files)} zuliprc file(s):{RESET}\n")
    for i, path in enumerate(files, 1):
        display_path: Path = path
        try:
            display_path = Path("~") / path.relative_to(Path.home())
        except ValueError:
            pass
        print(f"  {BOLD}{i}.{RESET} {display_path}")


def _is_bot_like_zuliprc(path: Path) -> bool:
    """Heuristic: detect if a zuliprc appears bot-oriented."""
    if "bot" in path.name.lower():
        return True

    try:
        content = path.read_text(errors="ignore")
    except (OSError, PermissionError):
        return False

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if line.lower().startswith("email="):
            email = line.split("=", 1)[1].strip().lower()
            return "bot" in email

    return False


def _identity_rank(path: Path, identity_type: str) -> int:
    """Lower rank is preferred for default selection."""
    bot_like = _is_bot_like_zuliprc(path)
    if identity_type.lower() == "user":
        return 0 if not bot_like else 1
    if identity_type.lower() == "bot":
        return 0 if bot_like else 1
    return 0


def select_identity(
    files: list[Path], identity_type: str, exclude: Path | None = None
) -> dict[str, Any] | None:
    """Let user select and validate a zuliprc for the given identity type."""
    available = [f for f in files if f != exclude]
    available.sort(key=lambda p: _identity_rank(p, identity_type))

    if not available:
        print(
            f"\n{YELLOW}No additional zuliprc files available for {identity_type}.{RESET}"
        )
        manual = prompt(
            f"Enter path to {identity_type} zuliprc (or press Enter to skip)"
        )
        if manual:
            path = Path(manual).expanduser()
            return validate_zuliprc(path)
        return None

    print(f"\n{BOLD}Select {identity_type} identity:{RESET}")
    for i, path in enumerate(available, 1):
        try:
            display = Path("~") / path.relative_to(Path.home())
        except ValueError:
            display = path
        print(f"  {i}. {display}")
    print(f"  {len(available) + 1}. Enter path manually")
    print(f"  {len(available) + 2}. Skip")

    while True:
        choice = prompt("Choice", default="1")
        try:
            idx = int(choice)
            if 1 <= idx <= len(available):
                result = validate_zuliprc(available[idx - 1])
                if result:
                    return result
                retry = prompt("Try another? [y/N]", default="n")
                if retry.lower() != "y":
                    return None
            elif idx == len(available) + 1:
                manual = prompt(f"Path to {identity_type} zuliprc")
                if manual:
                    return validate_zuliprc(Path(manual).expanduser())
                return None
            elif idx == len(available) + 2:
                return None
            else:
                print("Invalid choice")
        except ValueError:
            print("Please enter a number")


def get_mcp_client_config_path(client_type: str) -> Path | None:
    """Get configuration file path for the given MCP client."""
    home = Path.home()

    if client_type == "claude-desktop":
        if sys.platform == "darwin":
            return (
                home
                / "Library"
                / "Application Support"
                / "Claude"
                / "claude_desktop_config.json"
            )
        if sys.platform == "win32":
            return (
                home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
            )
        return home / ".config" / "Claude" / "claude_desktop_config.json"

    if client_type == "gemini":
        paths = [
            home / ".gemini" / "settings.json",
            home / ".config" / "google-gemini-cli" / "settings.json",
        ]
        for p in paths:
            if p.exists():
                return p
        return home / ".gemini" / "settings.json"

    if client_type == "codex":
        return home / ".codex" / "config.toml"

    if client_type == "cursor":
        return home / ".cursor" / "mcp.json"

    if client_type == "windsurf":
        return home / ".codeium" / "windsurf" / "mcp_config.json"

    if client_type == "vscode":
        return Path.cwd() / ".vscode" / "mcp.json"

    if client_type == "opencode":
        paths = [
            home / ".config" / "opencode" / "opencode.json",
            home / ".opencode" / "opencode.json",
        ]
        for p in paths:
            if p.exists():
                return p
        return home / ".config" / "opencode" / "opencode.json"

    if client_type == "antigravity":
        return home / ".gemini" / "antigravity" / "mcp_config.json"

    return None


def write_config_to_file(
    config_path: Path,
    server_key: str,
    mcp_config: dict[str, Any],
    root_key: str = "mcpServers",
) -> bool:
    """Write MCP config to client configuration file."""
    try:
        mode = None
        if config_path.exists():
            # Never overwrite an earlier backup: the first one is the original.
            backup = config_path.with_name(config_path.name + ".bak")
            if backup.exists():
                backup = config_path.with_name(
                    f"{config_path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
                )
            shutil.copy2(config_path, backup)
            print(f"{DIM}Backup created: {backup}{RESET}")
            mode = config_path.stat().st_mode & 0o777
            with open(config_path) as f:
                settings = json.load(f)
        else:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            settings = {}

        if root_key not in settings:
            settings[root_key] = {}

        settings[root_key][server_key] = mcp_config

        # Write beside the file and swap it in, so a failure midway leaves the
        # client's configuration as it was.
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{config_path.name}.", dir=config_path.parent
        )
        try:
            with os.fdopen(descriptor, "w") as f:
                json.dump(settings, f, indent=2)
            if mode is not None:
                os.chmod(temporary, mode)
            os.replace(temporary, config_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

        print(f"{GREEN}Configuration written to {config_path}{RESET}")
        return True

    except Exception as e:
        print(f"{RED}Failed to write config: {e}{RESET}")
        return False


def configure_client(client: str, label: str, base: dict[str, Any]) -> None:
    """Print one client's configuration and offer to write it where that is safe."""
    if client != "claude-code":
        # Desktop applications often start without the shell's PATH.
        base = {**base, "command": shutil.which("uvx") or base["command"]}
    rendered = _render_for_client(client, base, user_scope=True)
    if client == "claude-code":
        print(f"\n{BOLD}Run this command to add the MCP server:{RESET}\n")
        print(rendered)
        return
    print(f"\n{BOLD}{label} configuration{RESET}")
    print(rendered)
    config_path = get_mcp_client_config_path(client)
    if config_path is None:
        return
    if config_path.suffix != ".json":
        print(f"Add this to {config_path}")
        return
    if prompt(f"\nWrite to {config_path}? [y/N]", default="n").lower() == "y":
        ((root_key, servers),) = json.loads(rendered).items()
        write_config_to_file(config_path, "zulipchat", servers["zulipchat"], root_key)


def _select_tool_mode() -> bool:
    """Prompt for core vs extended tool mode."""
    print(f"\n{BOLD}Step 4: Tool Mode{RESET}")
    print("  1. Core tools (default)")
    print("  2. All tools")
    choice = prompt("Choice", default="1")
    return choice.strip() == "2"


def main(argv: list[str] | None = None) -> None:
    """Run the setup wizard."""
    _parse_args(argv)
    print_header()

    # Step 1: Scan for zuliprc files
    print(f"{BOLD}Step 1: Scanning for zuliprc files...{RESET}")
    found_files = scan_for_zuliprc_files()

    if found_files:
        display_found_files(found_files)
    else:
        print(f"{YELLOW}No zuliprc files found automatically.{RESET}")
        print("\nDownload your zuliprc from:")
        print("  Zulip -> Settings -> Personal settings -> Account & privacy")
        print("  -> API key -> Download zuliprc")

    # Step 2: Select User identity
    print(f"\n{BOLD}Step 2: Configure User Identity{RESET}")
    print("The User identity is used for reading messages and search.")

    user_config = select_identity(found_files, "User")
    if not user_config:
        manual = prompt("\nEnter path to your zuliprc file")
        if manual:
            user_config = validate_zuliprc(Path(manual).expanduser())
        if not user_config:
            print(f"\n{RED}Cannot continue without User credentials.{RESET}")
            return

    # Step 3: Optionally select Bot identity
    print(f"\n{BOLD}Step 3: Configure Bot Identity (Optional){RESET}")
    print("A Bot identity allows the AI to send messages on behalf of a bot account.")
    setup_bot = prompt("Configure a Bot identity? [y/N]", default="n")

    bot_config = None
    if setup_bot.lower() == "y":
        bot_config = select_identity(
            found_files, "Bot", exclude=Path(user_config["path"])
        )

    # Step 4: Core vs extended
    extended_tools = _select_tool_mode()

    # Step 5: Generate configuration
    print(f"\n{BOLD}Step 5: Generate Configuration{RESET}")
    print("Which MCP client are you configuring?")
    for number, (_, label) in enumerate(CLIENTS, 1):
        print(f"  {number}. {label}")
    choice = prompt("Choice", default="1")
    valid = choice.isdigit() and 1 <= int(choice) <= len(CLIENTS)
    client, label = CLIENTS[int(choice) - 1] if valid else CLIENTS[-1]
    configure_client(
        client,
        label,
        _build_base_config(
            user_config["path"],
            bot_config["path"] if bot_config else None,
            extended_tools,
        ),
    )

    print(f"\n{GREEN}{BOLD}Setup Complete!{RESET}")
    print(f"\nUser: {user_config['name']} ({user_config['email']})")
    if bot_config:
        print(f"Bot:  {bot_config['name']} ({bot_config['email']})")
    print(f"Tools: {'all' if extended_tools else 'core'}")
    print("\nRestart your MCP client to apply changes.")


if __name__ == "__main__":
    try:
        main()
    except EOFError:
        print("\n\nSetup wizard requires an interactive terminal.")
        print("Run it directly, not through piped stdin.")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n\nSetup cancelled.")
        sys.exit(1)

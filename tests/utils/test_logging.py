"""Logs must never reach stdout, which carries the MCP protocol."""

import subprocess
import sys


def test_logs_are_json_lines_on_stderr():
    code = (
        "from zulipchat_mcp.utils.logging import get_logger, setup_structured_logging;"
        "setup_structured_logging('INFO');"
        "get_logger('a').info('kept', n=1); get_logger('a').debug('dropped')"
    )
    run = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert run.stdout == ""
    assert '"event": "kept"' in run.stderr and "dropped" not in run.stderr

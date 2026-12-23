"""Read a tool result the way a program must: from its text block."""

import json


def payload(result) -> dict:
    """The result dict: tool fields plus the fenced chat fields.

    Takes a client CallToolResult or the raw JSON-RPC result object.
    """
    if isinstance(result, dict):
        assert "structuredContent" not in result
        (block,) = result["content"]
        text = block["text"]
    else:
        assert result.structured_content is None
        (block,) = result.content
        text = block.text
    data = {}
    for line in text.splitlines():
        if line.startswith("{"):
            data.update(json.loads(line))
    return data

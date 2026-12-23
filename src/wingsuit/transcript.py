"""Shows a picture to the model of a Freehand session, the way Freehand describes: as an item in its transcript."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def picture_item(provider: str, jpeg: str, caption: str) -> dict[str, Any]:
    """*jpeg* is base64. Each API has its own shape for the same thing."""
    url = f"data:image/jpeg;base64,{jpeg}"
    if provider == "anthropic":
        source = {"type": "base64", "media_type": "image/jpeg", "data": jpeg}
        return {"role": "user", "content": [{"type": "text", "text": caption}, {"type": "image", "source": source}]}
    if provider == "openai-responses":
        return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": caption},
                                                               {"type": "input_image", "image_url": url}]}
    return {"role": "user", "content": [{"type": "text", "text": caption},
                                        {"type": "image_url", "image_url": {"url": url}}]}


def add_picture(session: Path, jpeg: str, caption: str) -> None:
    path = session / "transcript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    provider = json.loads((session / "config.json").read_text(encoding="utf-8")).get("provider") or "openai-responses"
    (data["items"] if isinstance(data, dict) else data).append(picture_item(provider, jpeg, caption))
    temporary = path.with_name(f"transcript.wingsuit-{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)

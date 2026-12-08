from typing import Any

import json
from collections.abc import Iterator


def iter_json_objects(body: bytes) -> Iterator[dict[str, Any]]:
    text = body.decode("utf-8")
    decoder = json.JSONDecoder()

    position = 0

    while position < len(text):
        while position < len(text) and text[position].isspace():
            position += 1

        if position == len(text):
            break

        value, position = decoder.raw_decode(text, position)
        items = value if isinstance(value, list) else [value]

        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Expected JSON object")

            yield item


__all__ = ["iter_json_objects"]

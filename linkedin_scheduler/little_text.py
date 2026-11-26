"""LinkedIn "little text" helpers for the Posts API `commentary` field.

In little text, these characters are syntax and must be backslash-escaped when
they are meant literally; unescaped, the Posts API answers 422:

    \\ | { } @ [ ] ( ) < > # * _ ~

Escaping is done in a single regex pass, so the backslashes we insert are never
themselves re-escaped.
"""

from __future__ import annotations

import re

from .config import MAX_POST_CHARS

RESERVED_CHARS = "\\|{}@[]()<>#*_~"
_RESERVED_RE = re.compile("([" + re.escape(RESERVED_CHARS) + "])")


class PostValidationError(ValueError):
    """The post can't be queued as written."""


def escape_little_text(text: str) -> str:
    """Backslash-escape every little-text reserved character in `text`."""
    return _RESERVED_RE.sub(r"\\\1", text)


def linkedin_length(text: str) -> int:
    """Length as LinkedIn's JS/Java stack counts it: UTF-16 code units.

    An emoji outside the Basic Multilingual Plane counts as 2. That is the
    stricter of the plausible counts, so a post we accept won't be rejected
    for length later. Measured on the text as written, before escaping.
    """
    return len(text.encode("utf-16-le")) // 2


def validate_post_text(text: str) -> str:
    if not text or not text.strip():
        raise PostValidationError("Post text is empty.")
    length = linkedin_length(text)
    if length > MAX_POST_CHARS:
        raise PostValidationError(
            f"Post is {length} characters; LinkedIn's limit is {MAX_POST_CHARS} "
            f"({length - MAX_POST_CHARS} over). Emoji count as 2."
        )
    return text

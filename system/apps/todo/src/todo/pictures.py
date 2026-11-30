"""Pictures sent from outside (screenshots of etch's designs): read from base64, kept small, always PNG.

The whiteboard keeps pictures dropped on it at most ``MAX_PICTURE_SIDE`` on their longest side and
``MAX_PICTURE_BYTES`` in size (tldraw's own limits, set in the board's frontend); a picture sent here is held to the
same, shrunk when it is bigger.
"""

import base64
import binascii
import io
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from PIL import Image, UnidentifiedImageError

MAX_PICTURE_SIDE: Final[int] = 2000
MAX_PICTURE_BYTES: Final[int] = 3 * 1024 * 1024
# What may arrive before shrinking: a phone-sized screenshot at 3x is well under this.
MAX_SENT_BYTES: Final[int] = 12 * 1024 * 1024
PNG_SIGNATURE: Final[bytes] = b"\x89PNG\r\n\x1a\n"


class UnreadablePictureError(Exception):
    """A picture that is not a PNG (or is too big even shrunk); the message says why, in words for the caller."""


class Picture(FrozenModel):
    """A PNG as kept: its bytes and its size in pixels."""

    data: bytes
    width: int
    height: int


def read_png(png_base64: str) -> Picture:
    """A PNG from base64 (a ``data:image/png;base64,`` prefix is fine), shrunk to fit MAX_PICTURE_SIDE."""
    text = png_base64.strip()
    if text.startswith("data:"):
        _, _, text = text.partition(",")
    if len(text) > MAX_SENT_BYTES * 4 // 3 + 4:
        raise UnreadablePictureError(f"A picture is over {MAX_SENT_BYTES // (1024 * 1024)} MB.")
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as error:
        raise UnreadablePictureError(f"A picture is not base64: {error}") from error
    if not data.startswith(PNG_SIGNATURE):
        raise UnreadablePictureError("A picture is not a PNG.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            width, height = image.size
            if max(width, height) > MAX_PICTURE_SIDE or len(data) > MAX_PICTURE_BYTES:
                scale = min(1.0, MAX_PICTURE_SIDE / max(width, height))
                shrunk = image.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.Resampling.LANCZOS)
                out = io.BytesIO()
                shrunk.save(out, format="PNG", optimize=True)
                data = out.getvalue()
                width, height = shrunk.size
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise UnreadablePictureError(f"A picture could not be read: {error}") from error
    if len(data) > MAX_PICTURE_BYTES:
        raise UnreadablePictureError(f"A picture is over {MAX_PICTURE_BYTES // (1024 * 1024)} MB even made smaller.")
    return Picture(data=data, width=width, height=height)

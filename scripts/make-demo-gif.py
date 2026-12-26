"""Render docs/media/demo.gif: the FREE, BUSY and FOCUS screens drawn by the
real renderer, shown as LED dots. Run from the repo root:

    .venv/bin/python scripts/make-demo-gif.py
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from ipixel_busy_light.config import DisplayConfig
from ipixel_busy_light.render import render_status
from ipixel_busy_light.status import Status, StatusKind

PANEL = (64, 16)
CELL = 10  # output pixels per LED
BORDER = 12
BACKGROUND = (12, 12, 12)
UNLIT = (32, 32, 32)
FRAME_MS = 1800
OUT = Path("docs/media/demo.gif")

TZ = ZoneInfo("America/New_York")
DISPLAY = DisplayConfig(
    busy_text="BUSY",
    focus_text="FOCUS",
    free_text="FREE",
    busy_color=(255, 0, 0),
    focus_color=(128, 0, 255),
    free_color=(0, 192, 0),
    time_format="12h",
    timezone=TZ,
    rotation=0,
)
SEQUENCE = [
    Status(StatusKind.FREE, None),
    Status(StatusKind.BUSY, datetime(2026, 1, 5, 10, 30, tzinfo=TZ)),
    Status(StatusKind.FOCUS, None),
]


def as_leds(panel_image: Image.Image) -> Image.Image:
    """Draw each panel pixel as a round LED on a dark board."""
    width, height = panel_image.size
    board = Image.new("RGB", (width * CELL + 2 * BORDER, height * CELL + 2 * BORDER), BACKGROUND)
    draw = ImageDraw.Draw(board)
    for y in range(height):
        for x in range(width):
            color = panel_image.getpixel((x, y))
            left, top = BORDER + x * CELL + 1, BORDER + y * CELL + 1
            draw.ellipse(
                (left, top, left + CELL - 3, top + CELL - 3),
                fill=color if color != (0, 0, 0) else UNLIT,
            )
    return board


def main() -> None:
    frames = []
    for status in SEQUENCE:
        rendered = render_status(status, DISPLAY, *PANEL)
        frames.append(as_leds(Image.open(io.BytesIO(rendered.data)).convert("RGB")))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        OUT, save_all=True, append_images=frames[1:], duration=FRAME_MS, loop=0, optimize=True
    )
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()

from __future__ import annotations

import io
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from PIL import Image, ImageSequence

from ipixel_busy_light.config import DisplayConfig
from ipixel_busy_light.render import (
    MAX_ANIMATION_BYTES,
    MessageTooLong,
    RenderedImage,
    _text_mask,
    _to_panel,
    format_until,
    message_fits,
    render_message,
    render_status,
)
from ipixel_busy_light.status import Status, StatusKind

LA = ZoneInfo("America/Los_Angeles")
RED, PURPLE, GREEN = (255, 0, 0), (128, 0, 255), (0, 192, 0)


def display(**overrides: object) -> DisplayConfig:
    values: dict[str, object] = {
        "busy_text": "BUSY",
        "focus_text": "FOCUS",
        "free_text": "FREE",
        "busy_color": RED,
        "focus_color": PURPLE,
        "free_color": GREEN,
        "message_color": (255, 255, 255),
        "time_format": "12h",
        "timezone": LA,
        "rotation": 0,
    }
    values.update(overrides)
    return DisplayConfig(**values)  # type: ignore[arg-type]


def colours(img: Image.Image) -> set[tuple[int, int, int]]:
    rgb = img.convert("RGB")
    return {c for _, c in rgb.getcolors(maxcolors=4096)}  # type: ignore[union-attr]


def test_format_until_12h() -> None:
    until = datetime(2026, 12, 23, 20, 0, tzinfo=LA)
    assert format_until(until, LA, "12h") == "til 8:00"


def test_format_until_24h() -> None:
    until = datetime(2026, 12, 23, 20, 0, tzinfo=LA)
    assert format_until(until, LA, "24h") == "til 20:00"


def test_format_until_converts_timezone() -> None:
    until = datetime(2026, 12, 23, 17, 30, tzinfo=timezone.utc)
    assert format_until(until, LA, "12h") == "til 9:30"


def test_format_until_across_dst() -> None:
    until = datetime(2026, 3, 8, 10, 30, tzinfo=timezone.utc)
    assert format_until(until, LA, "12h") == "til 3:30"


def test_format_until_noon_and_midnight_12h() -> None:
    assert format_until(datetime(2026, 12, 23, 12, 0, tzinfo=LA), LA, "12h") == "til 12:00"
    assert format_until(datetime(2026, 12, 24, 0, 15, tzinfo=LA), LA, "12h") == "til 12:15"


@pytest.mark.parametrize("size", [(64, 16), (32, 32)])
def test_free_renders_static_png_of_panel_size(size: tuple[int, int]) -> None:
    image = render_status(Status(StatusKind.FREE, None), display(), *size)
    assert image.extension == ".png"
    img = Image.open(io.BytesIO(image.data))
    assert img.size == size


def test_free_text_uses_configured_colour() -> None:
    image = render_status(Status(StatusKind.FREE, None), display(), 64, 16)
    assert colours(Image.open(io.BytesIO(image.data))) == {(0, 0, 0), GREEN}


def test_focus_renders_in_focus_colour() -> None:
    image = render_status(Status(StatusKind.FOCUS, None), display(), 64, 16)
    assert image.extension == ".png"
    assert colours(Image.open(io.BytesIO(image.data))) == {(0, 0, 0), PURPLE}


def test_busy_renders_static_png_without_pulse() -> None:
    until = datetime(2026, 12, 23, 20, 0, tzinfo=LA)
    image = render_status(Status(StatusKind.BUSY, until), display(), 64, 16)
    assert image.extension == ".png"
    img = Image.open(io.BytesIO(image.data))
    assert img.size == (64, 16)
    assert getattr(img, "n_frames", 1) == 1
    assert colours(img) == {(0, 0, 0), RED}


def ink_box(image_data: bytes) -> tuple[int, int, int, int]:
    rgb = Image.open(io.BytesIO(image_data)).convert("RGB")
    box = rgb.getbbox()
    assert box is not None
    return box


def test_single_line_text_is_scaled_up_to_fill_panel() -> None:
    image = render_status(Status(StatusKind.FREE, None), display(), 64, 16)
    left, top, right, bottom = ink_box(image.data)
    assert bottom - top >= 12
    assert right - left <= 64


def test_focus_text_scaled_but_fits_width() -> None:
    image = render_status(Status(StatusKind.FOCUS, None), display(), 64, 16)
    left, top, right, bottom = ink_box(image.data)
    assert bottom - top >= 12
    assert left >= 0 and right <= 64


def test_busy_shows_until_line_on_16_rows() -> None:
    until = datetime(2026, 12, 23, 20, 0, tzinfo=LA)
    img = Image.open(
        io.BytesIO(render_status(Status(StatusKind.BUSY, until), display(), 64, 16).data)
    )
    rgb = img.convert("RGB")
    top = any(rgb.getpixel((x, y)) != (0, 0, 0) for x in range(64) for y in range(0, 8))
    bottom = any(rgb.getpixel((x, y)) != (0, 0, 0) for x in range(64) for y in range(8, 16))
    assert top and bottom


def test_text_wider_than_panel_is_clipped_not_raised() -> None:
    cfg = display(free_text="AVAILABLE FOR A CHAT NOW")
    img = Image.open(io.BytesIO(render_status(Status(StatusKind.FREE, None), cfg, 64, 16).data))
    assert img.size == (64, 16)


def ink_column_runs(image_data: bytes) -> int:
    """Number of separate horizontal runs of columns that contain ink."""
    rgb = Image.open(io.BytesIO(image_data)).convert("RGB")
    inked = [
        any(rgb.getpixel((x, y)) != (0, 0, 0) for y in range(rgb.height)) for x in range(rgb.width)
    ]
    return sum(1 for x, on in enumerate(inked) if on and (x == 0 or not inked[x - 1]))


@pytest.mark.parametrize(("text", "letters"), [("FREE", 4), ("FOCUS", 5), ("BUSY", 4)])
def test_letters_are_separated_by_blank_columns(text: str, letters: int) -> None:
    status = Status(StatusKind.FREE, None)
    image = render_status(status, display(free_text=text), 64, 16)
    assert ink_column_runs(image.data) == letters


def test_space_between_words_is_kept() -> None:
    image = render_status(Status(StatusKind.FREE, None), display(free_text="A B"), 64, 16)
    rgb = Image.open(io.BytesIO(image.data)).convert("RGB")
    inked = [any(rgb.getpixel((x, y)) != (0, 0, 0) for y in range(16)) for x in range(64)]
    first, last = inked.index(True), 63 - inked[::-1].index(True)
    gaps = [x for x in range(first, last) if not inked[x]]
    assert len(gaps) >= 6


UNDO = {
    0: None,
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}


def viewer(image_data: bytes, rotation: int) -> Image.Image:
    """Open a rendered PNG and undo the panel turn, giving what a viewer sees."""
    img = Image.open(io.BytesIO(image_data)).convert("RGB")
    undo = UNDO[rotation]
    return img if undo is None else img.transpose(undo)


def ink_row_runs(img: Image.Image) -> int:
    """Number of separate vertical runs of rows that contain ink."""
    inked = [
        any(img.getpixel((x, y)) != (0, 0, 0) for x in range(img.width)) for y in range(img.height)
    ]
    return sum(1 for y, on in enumerate(inked) if on and (y == 0 or not inked[y - 1]))


def status_of(kind: StatusKind) -> Status:
    until = datetime(2026, 12, 23, 20, 0, tzinfo=LA) if kind == StatusKind.BUSY else None
    return Status(kind, until)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_output_is_always_panel_size(rotation: int) -> None:
    image = render_status(status_of(StatusKind.BUSY), display(rotation=rotation), 64, 16)
    assert Image.open(io.BytesIO(image.data)).size == (64, 16)


@pytest.mark.parametrize(("rotation", "corner"), [(90, (0, 15)), (180, (63, 15)), (270, (63, 0))])
def test_to_panel_direction(rotation: int, corner: tuple[int, int]) -> None:
    size = (16, 64) if rotation in (90, 270) else (64, 16)
    marker = Image.new("1", size)
    marker.putpixel((0, 0), 1)
    turned = _to_panel(marker, rotation)
    assert turned.size == (64, 16)
    assert turned.getpixel(corner)


def test_180_is_normal_layout_turned_upside_down() -> None:
    status = status_of(StatusKind.BUSY)
    normal = Image.open(io.BytesIO(render_status(status, display(rotation=0), 64, 16).data))
    flipped = Image.open(io.BytesIO(render_status(status, display(rotation=180), 64, 16).data))
    expected = normal.convert("RGB").transpose(Image.Transpose.ROTATE_180)
    assert flipped.convert("RGB").tobytes() == expected.tobytes()


@pytest.mark.parametrize("rotation", [90, 270])
@pytest.mark.parametrize(
    ("kind", "letters", "ink_height"),
    [(StatusKind.BUSY, 4, 54), (StatusKind.FOCUS, 5, 64), (StatusKind.FREE, 4, 54)],
)
def test_stacked_letters_double_size(
    rotation: int, kind: StatusKind, letters: int, ink_height: int
) -> None:
    img = viewer(render_status(status_of(kind), display(rotation=rotation), 64, 16).data, rotation)
    assert img.size == (16, 64)
    box = img.getbbox()
    assert box is not None
    left, top, right, bottom = box
    assert ink_row_runs(img) == letters
    assert bottom - top == ink_height
    assert right - left <= 12 and left >= 2


def test_stacked_mixed_case_renders() -> None:
    cfg = display(rotation=90, busy_text="Busy")
    img = viewer(render_status(status_of(StatusKind.BUSY), cfg, 64, 16).data, 90)
    assert ink_row_runs(img) >= 4


def test_stacked_long_text_is_clipped_not_raised() -> None:
    cfg = display(rotation=270, free_text="IN A MEETING")
    image = render_status(status_of(StatusKind.FREE), cfg, 64, 16)
    assert Image.open(io.BytesIO(image.data)).size == (64, 16)


ORANGE = (255, 136, 0)
LONG = "Hello there friend"


def frames(image: RenderedImage) -> list[Image.Image]:
    gif = Image.open(io.BytesIO(image.data))
    return [frame.convert("RGB") for frame in ImageSequence.Iterator(gif)]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_short_message_is_a_still_png_in_its_colour(rotation: int) -> None:
    image = render_message("Hi", ORANGE, display(rotation=rotation), 64, 16)
    assert image.extension == ".png"
    img = Image.open(io.BytesIO(image.data))
    assert img.size == (64, 16)
    assert colours(img) == {(0, 0, 0), ORANGE}


def test_still_message_is_enlarged_and_centred() -> None:
    left, top, right, bottom = ink_box(render_message("Hi", ORANGE, display(), 64, 16).data)
    assert bottom - top >= 12
    assert abs(left - (64 - right)) <= 1


def test_long_message_scrolls_as_looping_gif() -> None:
    image = render_message(LONG, ORANGE, display(), 64, 16)
    assert image.extension == ".gif"
    gif = Image.open(io.BytesIO(image.data))
    assert gif.size == (64, 16)
    assert gif.info["duration"] == 130
    assert gif.info["loop"] == 0
    assert len(frames(image)) == (_text_mask(LONG).width + 64 + 1) // 2


def test_scroll_enters_right_moves_two_pixels_left_and_leaves() -> None:
    shown = frames(render_message(LONG, ORANGE, display(), 64, 16))
    assert shown[0].getbbox() is None
    entering = [frame.getbbox() for frame in shown[1:4]]
    assert [box[0] for box in entering if box] == [62, 60, 58]
    assert shown[10].crop((2, 0, 64, 16)).tobytes() == shown[11].crop((0, 0, 62, 16)).tobytes()
    last = shown[-1].getbbox()
    assert last is None or last[2] <= 2


def test_scroll_frames_turned_for_rotation_180() -> None:
    upright = frames(render_message(LONG, RED, display(), 64, 16))
    turned = frames(render_message(LONG, RED, display(rotation=180), 64, 16))
    assert len(upright) == len(turned)
    for before, after in zip(upright, turned, strict=True):
        assert after.tobytes() == before.transpose(Image.Transpose.ROTATE_180).tobytes()


@pytest.mark.parametrize("rotation", [90, 270])
def test_stacked_mount_scrolls_upward(rotation: int) -> None:
    image = render_message("Hello there", RED, display(rotation=rotation), 64, 16)
    assert image.extension == ".gif"
    undo = UNDO[rotation]
    assert undo is not None
    shown = [frame.transpose(undo) for frame in frames(image)]
    assert shown[0].size == (16, 64)
    assert shown[0].getbbox() is None
    entering = shown[1].getbbox()
    assert entering is not None and entering[1] >= 62  # from the bottom edge
    assert shown[20].crop((0, 2, 16, 64)).tobytes() == shown[21].crop((0, 0, 16, 62)).tobytes()


def test_message_fits_rules() -> None:
    assert message_fits("Back at 2", display(), 64, 16)
    assert not message_fits("Back at 2 - in the garden", display(), 64, 16)
    assert message_fits("Lunch", display(rotation=90), 64, 16)
    assert not message_fits("Back at 12", display(rotation=90), 64, 16)


def test_still_or_scroll_switches_exactly_at_the_panel_width() -> None:
    width = _text_mask("Hi there").width
    assert render_message("Hi there", RED, display(), width, 16).extension == ".png"
    assert render_message("Hi there", RED, display(), width - 1, 16).extension == ".gif"


def test_scrolling_message_of_28_characters_is_accepted() -> None:
    text = "Back at 2 - in the garden, k"
    assert len(render_message(text, GREEN, display(), 64, 16).data) <= MAX_ANIMATION_BYTES


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_message_over_the_size_limit_is_refused(rotation: int) -> None:
    with pytest.raises(MessageTooLong):
        render_message(
            "Back at 2 - in the garden, knock loudly", GREEN, display(rotation=rotation), 64, 16
        )

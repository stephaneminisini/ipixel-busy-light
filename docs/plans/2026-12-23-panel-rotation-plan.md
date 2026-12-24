# Panel Rotation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a required `PANEL_ROTATION` setting (0, 90, 180, 270) so the panel
can be mounted upside down or on its side, with stacked letters when on its side.

**Architecture:** The rotation lives on `DisplayConfig`, so the service call
site (`render_status(status, display, width, height)`) does not change.
`render_status` draws the image in the viewer's frame (the panel size with
width and height swapped at 90 and 270, stacked letters there), then turns
it into the panel's frame with an exact Pillow transpose.

**Tech Stack:** Python 3.11+, Pillow, pytest, ruff.

**Spec:** `docs/design/2026-12-23-panel-rotation-design.md`

## Global Constraints

- `PANEL_ROTATION` is required, with no default. Allowed values are exactly `0`, `90`, `180` and `270`. Anything else is a `ConfigError` naming `PANEL_ROTATION`, reported together with any other problems.
- The value is how far the panel is turned clockwise from its normal position, seen from the front.
- At 90 and 270, letters are stacked top to bottom and upright, with no "til" line.
- Turning the image must be exact, with no resampling: use `Image.transpose`.
- No non-ASCII characters in code, comments or docs.
- Correction to the spec: the README has no settings table. Settings are documented in `.env.example`, and the README gets a short "Mounting" section instead.

## Review Focus

1. Lowercase or mixed-case custom text when stacked (e.g. `BUSY_TEXT=Busy`): it must still render, with no crash, and with letters aligned to each other. Covered in Task 2: `test_stacked_mixed_case_renders`.
2. Long custom text when stacked (e.g. `IN A MEETING`): it must be drawn smaller or cut off, never raise. Covered in Task 2: `test_stacked_long_text_is_clipped_not_raised`.
3. Near-miss values such as `-90`, `360` or `upside`: these must be config errors, not a silent fallback. Surrounding spaces are trimmed, as for every setting. Covered in Task 1: `test_rotation_rejects_near_misses`.
4. Direction: 90 and 270 swapped would put the text upside down on the real panel. Covered in Task 2 by single-pixel corner tests, plus the live check in Task 3.
5. Upgrading an existing install without adding the variable: the service refuses to start with a clear message, and the README tells upgraders. Covered by the missing-variable test in Task 1 and the README note in Task 3.

---

### Task 1: `PANEL_ROTATION` config

**Files:**
- Modify: `src/ipixel_busy_light/config.py` (constants near `TIME_FORMATS`, `DisplayConfig`, `load_config`)
- Modify: `.env.example` (after `PANEL_BRIGHTNESS`)
- Modify: `tests/test_config.py`, `tests/conftest.py`, `tests/test_render.py` (`display()` helper)

**Interfaces:**
- Produces: `ROTATIONS: tuple[str, ...] = ("0", "90", "180", "270")` and `DisplayConfig.rotation: int`, one of 0, 90, 180 or 270, added as the last field.

- [ ] **Step 1: Write the failing tests**

In `tests/test_config.py`, add `"PANEL_ROTATION"` to `COMMON_VARS` and `"PANEL_ROTATION": "180"` to `base_env()`. The existing missing-variable tests then cover a missing value. Add:

```python
@pytest.mark.parametrize("value", ["0", "90", "180", "270"])
def test_rotation_accepted(value: str) -> None:
    env = base_env()
    env["PANEL_ROTATION"] = value
    assert load_config(env).display.rotation == int(value)


@pytest.mark.parametrize("value", ["45", "360", "-90", "+90", "090", "upside", ""])
def test_rotation_rejects_near_misses(value: str) -> None:
    env = base_env()
    env["PANEL_ROTATION"] = value
    assert any("PANEL_ROTATION" in p for p in problems_of(env))
```

Add `"PANEL_ROTATION": "45"` to the `env.update` in `test_invalid_values_reported_together`, and `"PANEL_ROTATION"` to its list of names. Add `rotation=0` to the `DisplayConfig` in `tests/conftest.py`, and `"rotation": 0` to the defaults of `display()` in `tests/test_render.py`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_config.py -q`
Expected: FAIL, because `DisplayConfig` has no `rotation` field.

- [ ] **Step 3: Implement**

Add `ROTATIONS`. Parse it with `r.parse("PANEL_ROTATION", lambda v: int(_choice(ROTATIONS)(v)), "0, 90, 180 or 270 (degrees clockwise)")`, and pass `rotation=` into `DisplayConfig`. Add a `# rotation: degrees clockwise` comment on the field. In `.env.example`, add:

```
# How far the panel is turned clockwise from normal, seen from the front:
# 0, 90, 180 or 270. At 90 and 270 the letters are stacked top to bottom.
PANEL_ROTATION=0
```

- [ ] **Step 4: Run the whole suite and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .`
Expected: all tests pass, no lint findings.

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: add required PANEL_ROTATION setting"
```

### Task 2: Rotated and stacked rendering

**Files:**
- Modify: `src/ipixel_busy_light/render.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `DisplayConfig.rotation` (Task 1).
- Produces: `render_status(status, display, width, height)`, unchanged signature. `width` and `height` are still the size the panel reports, and the output PNG is always `width x height`. Internal helpers: `_stacked_mask(text: str, width: int, height: int) -> Image.Image` (viewer frame), and `_to_panel(image: Image.Image, rotation: int) -> Image.Image`.

**Rotation mapping (pins direction):** `_to_panel` uses `Image.transpose` with `ROTATE_90` for 90, `ROTATE_180` for 180 and `ROTATE_270` for 270. Pillow's constants turn counterclockwise, which undoes the panel's clockwise turn. A lit pixel at the viewer's top-left (0, 0) lands at panel pixel (0, h-1) for 90, (w-1, h-1) for 180, and (w-1, 0) for 270, where w x h is the panel size.

**Stacked layout algorithm** (only used at 90 and 270; viewer frame is `height x width`):
1. Draw each character with the existing `_glyph`. A space becomes a blank slot `SPACE_WIDTH` rows tall.
2. Crop every glyph to the text's shared ink rows: the union of the rows inked by any character. Mixed case then stays aligned, and capitals are 6 rows tall.
3. For factor f from largest to 1, try gaps `(LETTER_GAP * f, 1)` in that order. Pick the first (f, gap) where `max glyph width * f <= viewer width` and `sum(glyph heights) * f + gap * (n - 1) <= viewer height`. If none fits, use f = 1 and gap = 1.
4. Centre each glyph horizontally and the whole stack vertically, and clip any overflow. This is the same centring as `_layout_mask`.
5. Only the status word is drawn: BUSY gets no "til" line when stacked.

- [ ] **Step 1: Write the failing tests**

Add a helper `viewer(image_data: bytes, rotation: int) -> Image.Image`. It opens the PNG and undoes the turn with the inverse transpose (90 to `ROTATE_270`, 180 to `ROTATE_180`, 270 to `ROTATE_90`), so stacked assertions are written in the viewer's frame. Also add `ink_row_runs(img) -> int`, the row twin of `ink_column_runs`.

```python
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_output_is_always_panel_size(rotation: int) -> None:
    img = Image.open(
        io.BytesIO(render_status(Status(StatusKind.FREE), display(rotation=rotation), 64, 16).data)
    )
    assert img.size == (64, 16)


@pytest.mark.parametrize(("rotation", "corner"), [(90, (0, 15)), (180, (63, 15)), (270, (63, 0))])
def test_to_panel_direction(rotation: int, corner: tuple[int, int]) -> None:
    size = (16, 64) if rotation in (90, 270) else (64, 16)
    marker = Image.new("1", size)
    marker.putpixel((0, 0), 1)
    assert _to_panel(marker, rotation).getpixel(corner)


def test_180_is_normal_layout_turned_upside_down() -> None:
    normal = render_status(busy_status, display(rotation=0), 64, 16)
    flipped = render_status(busy_status, display(rotation=180), 64, 16)
    assert (
        Image.open(io.BytesIO(flipped.data)).tobytes()
        == Image.open(io.BytesIO(normal.data)).transpose(Image.Transpose.ROTATE_180).tobytes()
    )


@pytest.mark.parametrize("rotation", [90, 270])
@pytest.mark.parametrize(
    ("kind", "letters", "ink_height"),
    [(StatusKind.BUSY, 4, 54), (StatusKind.FOCUS, 5, 64), (StatusKind.FREE, 4, 54)],
)
def test_stacked_letters_double_size(rotation, kind, letters, ink_height) -> None:
    # Status for BUSY carries an until time; it must not add a line.
    img = viewer(render_status(status_of(kind), display(rotation=rotation), 64, 16).data, rotation)
    assert img.size == (16, 64)
    left, top, right, bottom = img.getbbox()
    assert ink_row_runs(img) == letters
    assert bottom - top == ink_height
    assert right - left <= 12 and left >= 2  # double size, centred in 16


def test_stacked_mixed_case_renders() -> None:
    img = viewer(
        render_status(
            status_of(StatusKind.BUSY), display(rotation=90, busy_text="Busy"), 64, 16
        ).data,
        90,
    )
    assert ink_row_runs(img) >= 4


def test_stacked_long_text_is_clipped_not_raised() -> None:
    render_status(Status(StatusKind.FREE), display(rotation=270, free_text="IN A MEETING"), 64, 16)
```

`status_of(kind)` gives BUSY an `until`. Use the module's existing BUSY fixture or values. Import `_to_panel` from `ipixel_busy_light.render`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_render.py -q`
Expected: FAIL, with an import error for `_to_panel` and size or ink mismatches.

- [ ] **Step 3: Implement**

In `render_status`: if `display.rotation in (90, 270)`, build the mask with `_stacked_mask(word, height, width)`, where the arguments are the viewer width and height. Otherwise use today's `_lines` and `_layout_mask(lines, width, height)`. Colourize, apply `_to_panel(image, display.rotation)`, then save the PNG. Update the `render_status` docstring to mention rotation.

- [ ] **Step 4: Run the whole suite and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .`
Expected: all tests pass, no lint findings.

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: rotate the panel image and stack letters when mounted on its side"
```

### Task 3: README, live check, ship

**Files:**
- Modify: `README.md` (new `### Mounting` under `## Configure`)

- [ ] **Step 1: Write the README section**

Explain `PANEL_ROTATION`: what it means, that it is stacked at 90 and 270 with no end time, and that a change needs a service restart. Include the spec's table (cable right, bottom, left, top for 0, 90, 180, 270 on the tested panel). Add the upgrade note: existing installs must add `PANEL_ROTATION` to `.env` before updating, or the service refuses to start.

- [ ] **Step 2: Publish check and commit**

Run: `scripts/check-publishable.sh`
Expected: `OK: nothing personal or secret found`.

```bash
git add -A && git commit -m "docs: document PANEL_ROTATION and mounting"
```

- [ ] **Step 3: Live check on the panel (owner watching, iPixel app closed)**

Stop the installed service (`systemctl --user stop ipixel-busy-light`). From the worktree, with the live `.env` plus `PANEL_ROTATION` set per run, send BUSY, then FOCUS at 180, 90 and 270, holding each for about 8 s. Then restart the service. The owner confirms that at 180 the text reads correctly with the cable on the left, and that at 90 and 270 the letters are upright and read top to bottom.

- [ ] **Step 4: Finish the branch**

Use superpowers:finishing-a-development-branch. Before the installed service runs the new code, add `PANEL_ROTATION=0` to `~/dev/ipixel-busy-light/.env` and restart the service. Confirm it is active and shows the current status.

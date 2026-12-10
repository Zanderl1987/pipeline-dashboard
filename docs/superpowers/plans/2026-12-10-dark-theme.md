# Dark Theme Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restyle the dashboard with a calm dark theme borrowed from the resume site.

**Architecture:** Colors live in `src/pipedash/app/theme.py` (one palette module); Streamlit's own theme in
`.streamlit/config.toml`; page CSS and charts read the palette constants instead of hex literals.

**Tech Stack:** Streamlit 1.68 theme config, plotly, pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-dark-theme-design.md`

## Global Constraints

- Background `#0b1220`, panel `#111b2e`, line `#1f2d47`, text `#dbe4f3`, accent `#3ee6c4`.
- Status: OK `#8a96ab`, Partial `#ffb02e`, Failed/Missed `#ff6b5e`, Unknown `#9aa6f5`; INK `#dbe4f3`, MUTED `#9fb3d1`.
- Teal never marks a status. No red/green pair. Gray is normal.
- Body font Inter; page titles (h1) Archivo Black; subheadings stay Inter.

## Review Focus

1. Any text color left from the light theme that becomes unreadable on navy (dark gray on navy) — contrast test on every palette color.
2. Heatmap cell labels on the dark "all good" end — checked by screenshot.
3. Plotly charts keeping a white background — checked by screenshot.
4. Archivo Black leaking into subheadings — checked by screenshot.
5. Alert cards and table rule lines still showing near-white — page CSS reads palette constants only.

---

### Task 1: Palette

**Files:** Modify `src/pipedash/app/theme.py`; Create `tests/test_theme.py`; Modify the hex literals in
`tests/test_app_health.py:42,44`, `tests/test_app_pages.py:37,40,94`.

**Interfaces — Produces:** `BG`, `PANEL`, `LINE`, `HEAT_OK` constants and the new `STATUS_COLOR`, `INK`, `MUTED` values in `theme.py`; `contrast(a: str, b: str) -> float` in `tests/test_theme.py`.

- [ ] Write `test_text_colors_readable_on_dark`: every `STATUS_COLOR` value, `INK`, `MUTED` has WCAG contrast ≥ 4.5 against `BG` and `PANEL`; `test_palette_values` pins the Global Constraints hexes.
- [ ] Run `pytest tests/test_theme.py` → FAIL (old palette / missing names).
- [ ] Update `theme.py`; update the old literals in the two app tests to the new values.
- [ ] Run `pytest` → all pass.

### Task 2: Theme config, page CSS, charts

**Files:** Modify `.streamlit/config.toml`, `src/pipedash/app/theme.py` (add `GLOBAL_CSS`),
`src/pipedash/app/main.py` (inject `GLOBAL_CSS` once per page), `src/pipedash/app/pages/health.py` (CSS),
`pages/reliability.py` (`SCALE` top → `HEAT_OK`), `pages/limits.py` (bar color → `STATUS_COLOR["ok"]`).

- [ ] config.toml: `base="dark"`, the colors above, `borderColor`/`dataframeBorderColor` = LINE, `font` Inter (Google Fonts URL), `headingFont` Archivo Black (Google Fonts URL) with Inter fallback.
- [ ] `GLOBAL_CSS`: `h2, h3` back to Inter so only page titles use Archivo Black.
- [ ] Run `pytest` and `ruff check .` → pass.
- [ ] Run the app with fixture data, screenshot all five pages in headless Playwright; check Review Focus 2–5.

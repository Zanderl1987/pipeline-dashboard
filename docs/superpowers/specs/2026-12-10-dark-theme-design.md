# Dark theme (2026-12-10)

## Why
The white background is hard on the eyes and the page looks bland (Zander). A dark theme borrowed from the
resume site (zanderl1987.github.io) fixes both and makes the dashboard feel like part of the portfolio.

## Goals, non-goals, anti-goals
- Goal: a calm dark theme with the resume site's colors and fonts, on every page (Health, Data, Models,
  Reliability, Limits), including charts.
- Non-goal: changing layout, content, or what the pages show. No light-mode toggle (option C, not picked).
- Anti-goal: a theme that makes problems harder to spot. "Gray is normal, color only marks a problem" and
  "no red/green pair" (design.md) still hold. Teal never appears on a status.

## Approaches
- **A. Calm dark, borrowed from the resume site (picked).** Site colors and fonts; teal only for navigation
  and links; status colors retuned for dark.
- B. Full resume-site look (glow, uppercase display type, `//` markers, mono numbers). Rejected: the glow
  competes with the problem colors, and the heavier custom CSS is fragile across Streamlit upgrades.
- C. A plus a softened light mode. Rejected for now: double the color checking for a mode nobody asked for.

## The design
- `.streamlit/config.toml` (Streamlit 1.68 theme keys): base dark; background `#0b1220`; secondary
  background `#111b2e`; text `#dbe4f3`; primary (accent) `#3ee6c4`; borders `#1f2d47`. Body font Inter,
  page titles Archivo Black (loaded from Google Fonts).
- `theme.py` status colors (contrast on the background, all above the 4.5:1 reading minimum):
  OK `#8a96ab` (6.3), Partial `#ffb02e` (10.3), Failed/Missed `#ff6b5e` (6.7), Unknown `#9aa6f5` (8.2).
  INK `#dbe4f3`, MUTED `#9fb3d1` (8.8).
- Page CSS in `pages/health.py` (shared by Data): alert cards on `#111b2e` instead of `#fafafa`; table
  row lines `#1f2d47` instead of `#eee`.
- Charts: the Reliability heatmap's "all good" end becomes a dark slate (`#2b3d5e`) instead of light gray,
  so failures stand out; the gray bars on Reliability and Limits use the new OK gray. Plotly charts keep
  Streamlit's theme so their background and text follow the dark theme.

## Added during the build (builder's calls)
- `chartCategoricalColors` in config.toml: Streamlit's default dark chart colors include red, which read as
  "failed" on the Limits disk chart. Replaced with teal, periwinkle, sky, gray, lilac.
- Data-page table cells may wrap long paths (`overflow-wrap:anywhere` on `td`): Inter is wider than the old
  font and pushed the last column past the page edge.

## Left to the builder
- How fonts are loaded (config font faces or a small CSS import), and exact heading sizes.
- Any leftover light-only color found while checking each page.
- Check: every page screenshotted in a headless browser after the change; tests still pass.

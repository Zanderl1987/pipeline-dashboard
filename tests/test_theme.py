"""The dark palette: pinned values, and every text color readable on the background."""

import pytest

from pipedash.app import theme


def _lum(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a: str, b: str) -> float:
    lo, hi = sorted([_lum(a), _lum(b)])
    return (hi + 0.05) / (lo + 0.05)


def test_contrast_helper():
    assert contrast("#000000", "#ffffff") == pytest.approx(21.0)


def test_palette_values():
    assert (theme.BG, theme.PANEL, theme.LINE) == ("#0b1220", "#111b2e", "#1f2d47")
    assert theme.STATUS_COLOR == {"ok": "#8a96ab", "partial": "#ffb02e", "failed": "#ff6b5e",
                                  "missed": "#ff6b5e", "unknown": "#9aa6f5"}
    assert (theme.INK, theme.MUTED) == ("#dbe4f3", "#9fb3d1")


@pytest.mark.parametrize("color", [*theme.STATUS_COLOR.values(), theme.INK, theme.MUTED])
@pytest.mark.parametrize("ground", ["BG", "PANEL"])
def test_text_colors_readable_on_dark(color, ground):
    assert contrast(color, getattr(theme, ground)) >= 4.5

"""Colors and labels. Gray is normal; color only marks problems. No red/green pair (colorblind-safe)."""

# Dark palette, borrowed from the resume site. Teal (the accent in .streamlit/config.toml) never marks a status.
BG = "#0b1220"
PANEL = "#111b2e"
LINE = "#1f2d47"
HEAT_OK = "#2b3d5e"  # the "all runs OK" end of the reliability heatmap: quiet, so failures stand out
STATUS_COLOR = {"ok": "#8a96ab", "partial": "#ffb02e", "failed": "#ff6b5e", "missed": "#ff6b5e",
                "unknown": "#9aa6f5"}
STATUS_LABEL = {"ok": "OK", "partial": "Partial", "failed": "Failed", "missed": "Missed", "unknown": "Unknown"}
SEVERITY = {"failed": 0, "missed": 0, "partial": 1, "unknown": 2, "ok": 3}
CAUSE_LABEL = {"SCHWAB_AUTH": "Schwab login expired", "QUOTA": "API quota used up", "NETWORK": "No network",
               "TIMEOUT": "Ran past its time limit", "PC_OFF": "PC was off or shut down",
               "NOT_STARTED": "Didn't start on schedule", "WARNINGS": "More validation warnings than accepted",
               "OTHER": "Unrecognized failure"}
QUOTA_LABEL = {"alpha_vantage": "Alpha Vantage"}
CRED_LABEL = {"schwab": "Schwab token"}
INK = "#dbe4f3"
MUTED = "#9fb3d1"
# Page titles use Archivo Black (headingFont in config.toml); smaller headings go back to the body font.
GLOBAL_CSS = "<style>h2, h3, h4 {font-family: Inter, sans-serif !important; font-weight: 600 !important}</style>"


def chip(status: str) -> str:
    c = STATUS_COLOR[status]
    weight = "400" if status == "ok" else "600"
    return (f'<span style="color:{c};font-weight:{weight}">&#9679; {STATUS_LABEL[status]}</span>')


def age(td) -> str:
    """'3 min', '5 h', '11 days' for a timedelta."""
    s = td.total_seconds()
    if s < 3600:
        return f"{max(0, int(s // 60))} min"
    if s < 48 * 3600:
        return f"{int(s // 3600)} h"
    return f"{int(s // 86400)} days"

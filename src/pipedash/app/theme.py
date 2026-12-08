"""Colors and labels. Gray is normal; color only marks problems. No red/green pair (colorblind-safe)."""

STATUS_COLOR = {"ok": "#9e9e9e", "partial": "#f2a900", "failed": "#c0392b", "missed": "#c0392b",
                "unknown": "#5b6bbf"}
STATUS_LABEL = {"ok": "OK", "partial": "Partial", "failed": "Failed", "missed": "Missed", "unknown": "Unknown"}
SEVERITY = {"failed": 0, "missed": 0, "partial": 1, "unknown": 2, "ok": 3}
CAUSE_LABEL = {"SCHWAB_AUTH": "Schwab login expired", "QUOTA": "API quota used up", "NETWORK": "No network",
               "TIMEOUT": "Ran past its time limit", "PC_OFF": "PC was off", "OTHER": "Unrecognized failure"}
QUOTA_LABEL = {"alpha_vantage": "Alpha Vantage"}
CRED_LABEL = {"schwab": "Schwab token"}
INK = "#222222"
MUTED = "#6b6b6b"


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

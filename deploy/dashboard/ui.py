"""Small display helpers shared by every dashboard page (Jinja filters):

    {{ ts|ago }}        "2 min ago", the full time in the clinics' zone on hover. ts: epoch seconds, or a
                        "YYYY-MM-DD HH:MM[:SS]" string written by the server (its own clock, UTC on Render)
    {{ v|money }}       C$1.0M / C$12.3K / C$950, the exact amount on hover
    {{ v|num }}         12,345 (123K above 100,000), the exact number on hover

The values come from the sync's own files; everything returned is escaped before it's marked safe.
"""
import os
import time
from datetime import datetime, timezone

from markupsafe import Markup, escape


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.environ.get("DASHBOARD_TIMEZONE") or os.environ.get("GHL_TIMEZONE") or "America/Toronto")
    except Exception:
        return timezone.utc


def to_epoch(v):
    """Epoch seconds from a number or a server-written "YYYY-MM-DD HH:MM[:SS]" (read as the server's own clock)."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("T", " ").rstrip("Z")
    for fmt, n in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(s[:n], fmt).timestamp()
        except ValueError:
            continue
    return None


def relative(ts, now=None):
    """'just now', '2 min ago', '3 h ago', 'yesterday', '5 days ago', or the date for older ones."""
    now = time.time() if now is None else now
    d = now - ts
    if d < 0:
        d = 0
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 2 * 86400:
        return "yesterday"
    if d < 30 * 86400:
        return f"{int(d // 86400)} days ago"
    return datetime.fromtimestamp(ts, _tz()).strftime("%b %d, %Y")


def ago(v, empty="–"):
    ts = to_epoch(v)
    if ts is None:
        return Markup(escape(v if v not in (None, "") else empty))
    full = datetime.fromtimestamp(ts, _tz()).strftime("%Y-%m-%d %H:%M")
    return Markup(f'<time title="{escape(full)}" datetime="{escape(full)}">{escape(relative(ts))}</time>')


def short_money(v):
    v = float(v or 0)
    a = abs(v)
    if a >= 1_000_000:
        s = f"{v / 1_000_000:.1f}M"
    elif a >= 10_000:
        s = f"{v / 1_000:.1f}K"
    else:
        s = f"{v:,.0f}"
    return "C$" + s


def money(v, empty="–"):
    if v is None:
        return Markup(escape(empty))
    return Markup(f'<span title="C${float(v):,.2f}">{escape(short_money(v))}</span>')


def num(v, empty="–"):
    if v is None:
        return Markup(escape(empty))
    n = int(v)
    if abs(n) >= 100_000:
        return Markup(f'<span title="{n:,}">{n / 1000:.0f}K</span>')
    return Markup(f"{n:,}")


def register(bp):
    for name, fn in (("ago", ago), ("money", money), ("num", num)):
        bp.add_app_template_filter(fn, name)

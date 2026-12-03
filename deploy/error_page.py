"""A plain, proper error page for people opening a link in a browser (Dec 3): a booking link for a clinic that isn't
set up, a clinic restarting, an address that leads nowhere. Self-contained (no script, no outside file), light and
dark. Machines (GHL, Open Dental, the booking form's own calls) keep getting JSON: see wants_html()."""
from html import escape


def wants_html(request):
    """True for a person opening the address in a browser (a GET that asks for a web page); False for webhooks and
    the booking form's own calls, which get JSON."""
    try:
        return (request.method == "GET"
                and request.accept_mimetypes.best_match(["application/json", "text/html"]) == "text/html")
    except Exception:
        return False


TITLES = {
    400: ("That didn't work", "The link or form sent something this page couldn't read. Go back and try again."),
    404: ("This page isn't available", "The link may be mistyped or no longer in use. Please check it, or contact "
                                       "the clinic."),
    405: ("That didn't work", "This page can't be used that way. Go back and try again."),
    500: ("Something went wrong", "We ran into a problem showing this page. Please try again in a moment."),
    503: ("Back in a moment", "This page is starting up. Please try again in a minute."),
}


def html(code, title=None, text=None):
    """The page for an error `code`, with an optional title and text (else the usual ones)."""
    t, x = TITLES.get(code, TITLES[500])
    title, text = escape(title or t, quote=False), escape(text or x, quote=False)   # page text: < > & escaped
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>{title}</title>
<style>
:root{{--bg:#eef1f5;--card:#fff;--ink:#18202b;--mut:#667085;--line:#e4e8ee;--acc:#1f3a68;--soft:#e8eef7}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0e171e;--card:#16232d;--ink:#e6edf2;--mut:#93a3b0;--line:#26343f;--acc:#74c2ea;--soft:#1d3240}}}}
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;background:var(--bg);color:var(--ink);
font-family:"Segoe UI",system-ui,-apple-system,Roboto,"Helvetica Neue",Arial,sans-serif;-webkit-font-smoothing:antialiased}}
.c{{width:100%;max-width:460px;background:var(--card);border:1px solid var(--line);border-radius:20px;padding:36px 30px;
text-align:center;box-shadow:0 12px 32px rgba(16,24,40,.08)}}
.i{{width:56px;height:56px;border-radius:50%;background:var(--soft);color:var(--acc);display:grid;place-items:center;margin:0 auto 18px}}
h1{{font-size:21px;margin:0 0 10px;font-weight:650;letter-spacing:-.01em}}
p{{margin:0;color:var(--mut);line-height:1.55;font-size:15px}}
.k{{margin-top:22px;font-size:12.5px;color:var(--mut)}}
</style></head>
<body><main class="c" role="main">
<div class="i" aria-hidden="true"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor"
stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.5v.01"/></svg></div>
<h1>{title}</h1><p>{text}</p><div class="k">Error {int(code)}</div>
</main></body></html>"""

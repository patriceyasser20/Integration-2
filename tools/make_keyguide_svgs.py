"""Draws the 10 simplified Open Dental windows for the customer key guide (not screenshots: our own drawings)."""
import os, sys
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
BLUE = "#3B82F6"
FONT = 'font-family="Segoe UI,Arial,sans-serif"'


def esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, t, size=13, color="#1f2937", weight="400", anchor="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}" {FONT}>{esc(t)}</text>'


def win(x, y, w, h, title):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#ffffff" stroke="#9ca3af"/>'
            f'<rect x="{x}" y="{y}" width="{w}" height="26" rx="6" fill="#e5e7eb"/><rect x="{x}" y="{y+20}" width="{w}" height="6" fill="#e5e7eb"/>'
            + text(x + 10, y + 18, title, 12, "#374151", "600")
            + f'<text x="{x+w-14}" y="{y+18}" font-size="12" fill="#6b7280" {FONT}>✕</text>')


def button(x, y, w, label, hi=False):
    fill = "#f3f4f6"
    s = f'<rect x="{x}" y="{y}" width="{w}" height="26" rx="4" fill="{fill}" stroke="#9ca3af"/>' + text(x + w / 2, y + 17, label, 12, anchor="middle")
    return s


def hl(x, y, w, h, n=None):
    s = f'<rect x="{x-4}" y="{y-4}" width="{w+8}" height="{h+8}" rx="6" fill="none" stroke="{BLUE}" stroke-width="3"/>'
    if n is not None:
        cx, cy = x + w + 10, y - 6
        s += f'<circle cx="{cx}" cy="{cy}" r="11" fill="{BLUE}"/>' + text(cx, cy + 4, str(n), 12, "#fff", "700", "middle")
    return s


def menubar(items, x=20, y=36):
    s, pos = f'<rect x="{x}" y="{y}" width="600" height="24" fill="#f9fafb" stroke="#e5e7eb"/>', {}
    cx = x + 10
    for it in items:
        s += text(cx, y + 16, it, 12)
        pos[it] = cx
        cx += len(it) * 7 + 18
    return s, pos


def menu(x, y, items, w=170):
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{len(items)*24+8}" fill="#fff" stroke="#9ca3af"/>'
    for i, it in enumerate(items):
        s += text(x + 12, y + 22 + i * 24, it, 12)
    return s


def svg(name, body, h=300):
    data = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 {h}" role="img" aria-label="{esc(name)}">' \
           f'<rect width="640" height="{h}" fill="#eef2f7"/>{body}</svg>'
    open(os.path.join(OUT, name), "w").write(data)


MENU = ["File", "Edit", "Setup", "Reports", "Lists", "Tools", "eServices", "Help"]

# 01 Setup > Advanced Setup > API
b = win(10, 10, 620, 280, "Open Dental")
m, p = menubar(MENU)
b += m + hl(p["Setup"] - 4, 40, 44, 16, 1)
b += menu(p["Setup"] - 4, 62, ["Appointments", "Chart", "Family / Insurance", "Account", "Advanced Setup  ▸", "Definitions"])
b += hl(p["Setup"] + 4, 62 + 4 * 24 + 10, 130, 16, 2)
b += menu(p["Setup"] + 170, 62 + 4 * 24 + 4, ["API", "HL7", "Replication"], 130)
b += hl(p["Setup"] + 178, 62 + 4 * 24 + 14, 40, 16, 3)
svg("01-setup-menu.svg", b)

# 02 API window: tick Enabled
b = win(60, 20, 520, 260, "API Setup")
b += f'<rect x="84" y="62" width="14" height="14" fill="#fff" stroke="#374151"/><path d="M86 69 l4 4 l7 -9" stroke="{BLUE}" stroke-width="2.5" fill="none"/>' + text(106, 74, "Enabled", 13)
b += hl(80, 58, 84, 22, 1)
b += f'<rect x="84" y="94" width="472" height="120" fill="#fff" stroke="#d1d5db"/>' + text(94, 112, "Key", 12, "#6b7280", "600") + text(330, 112, "Developer", 12, "#6b7280", "600")
b += button(84, 236, 90, "Add Key") + button(400, 236, 70, "Save") + button(480, 236, 70, "Close")
svg("02-enabled.svg", b)

# 03 Add Key: paste the key, OK
b = win(30, 20, 400, 260, "API Setup")
b += button(54, 236, 90, "Add Key") + hl(54, 236, 90, 26, 1)
b += win(250, 70, 370, 150, "Assign API Key")
b += text(270, 120, "Customer key:", 12) + f'<rect x="270" y="128" width="330" height="28" fill="#fff" stroke="#374151"/>' + text(280, 147, "your key (paste it here)", 12, "#2563eb")
b += hl(270, 128, 330, 28, 2) + button(450, 176, 70, "OK") + hl(450, 176, 70, 26, 3) + button(530, 176, 70, "Cancel")
svg("03-add-key.svg", b)

# 04 License: Accept, then Save
b = win(30, 20, 400, 260, "API Setup")
b += button(54, 236, 90, "Add Key") + button(250, 236, 70, "Save") + hl(250, 236, 70, 26, 2) + button(330, 236, 70, "Close")
b += win(260, 40, 360, 170, "API License Agreement")
for i in range(5):
    b += f'<rect x="280" y="{84+i*14}" width="{300 - (i%2)*60}" height="6" fill="#d1d5db"/>'
b += button(440, 166, 70, "Accept") + hl(440, 166, 70, 26, 1) + button(520, 166, 80, "Decline")
svg("04-license.svg", b)

# 05 eServices > eConnector Service
b = win(10, 10, 620, 280, "Open Dental")
m, p = menubar(MENU)
b += m + hl(p["eServices"] - 4, 40, 64, 16, 1)
b += menu(p["eServices"] - 60, 62, ["Signup Portal", "eConnector Service", "Mobile Web", "Patient Portal", "Web Sched"], 180)
b += hl(p["eServices"] - 52, 94, 150, 16, 2)   # the 2nd item: eConnector Service
svg("05-eservices-menu.svg", b)


def econnector(status, color, buttons, highlights, name):
    b = win(40, 20, 560, 260, "eServices Setup: eConnector Service")
    b += text(64, 70, "Current eConnector Service Status:", 13, "#374151", "600")
    b += f'<rect x="300" y="54" width="150" height="24" rx="4" fill="{color}22" stroke="{color}"/>' + text(375, 71, status, 13, color, "700", "middle")
    b += text(64, 110, "eConnector History", 12, "#6b7280", "600") + f'<rect x="64" y="118" width="512" height="96" fill="#fff" stroke="#d1d5db"/>'
    for i in range(3):
        b += f'<rect x="74" y="{130+i*22}" width="{380-i*50}" height="6" fill="#e5e7eb"/>'
    x = 64
    for i, lbl in enumerate(buttons):
        b += button(x, 232, 80, lbl)
        if lbl in highlights:
            b += hl(x, 232, 80, 26, highlights[lbl])
        x += 92
    svg(name, b)


econnector("Working", "#16a34a", ["Install", "Start", "Ack", "Refresh"], {}, "06-working.svg")
econnector("Stopped", "#dc2626", ["Install", "Start", "Ack", "Refresh"], {"Start": 1}, "07-stopped.svg")
econnector("Critical / Error", "#dc2626", ["Install", "Start", "Ack", "Refresh"], {"Ack": 1, "Refresh": 2}, "08-error.svg")
econnector("None", "#6b7280", ["Install", "Start", "Ack", "Refresh"], {"Install": 1}, "10-install.svg")

# 09 Tools > Misc Tools > Service Manager, then Start
b = win(10, 10, 300, 280, "Open Dental")
b += f'<rect x="20" y="36" width="280" height="24" fill="#f9fafb" stroke="#e5e7eb"/>' + text(30, 52, "Tools", 12) + hl(26, 40, 34, 16, 1)
b += menu(26, 62, ["Misc Tools  ▸", "Reports"], 120) + hl(34, 72, 90, 16, 2)
b += menu(150, 66, ["Service Manager", "Audit Trail"], 140) + hl(158, 76, 110, 16, 3)
b += win(320, 30, 310, 250, "Service Manager")
b += f'<rect x="334" y="66" width="282" height="120" fill="#fff" stroke="#d1d5db"/>'
b += f'<rect x="336" y="78" width="278" height="22" fill="#dbeafe"/>' + text(344, 93, "OpenDentalEConnector  ·  Stopped", 12)
b += text(344, 120, "OpenDentalService  ·  Running", 12, "#6b7280") + text(344, 144, "OpenDentalAPIService  ·  Running", 12, "#6b7280")
b += hl(336, 78, 278, 22, 4) + button(334, 200, 80, "Start") + hl(334, 200, 80, 26, 5) + button(424, 200, 80, "Stop") + button(514, 200, 100, "Close")
svg("09-service-manager.svg", b)
print("ok", sorted(os.listdir(OUT)))

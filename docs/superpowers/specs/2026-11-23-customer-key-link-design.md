# Customer key link for new Open Dental clinics: design

## Why
Today Profound texts each new clinic its Open Dental customer key with written steps. The text stays on a phone
forever, and the clinic has to work out the Open Dental screens alone. A link with a picture guide is easier to
follow, and it stops showing the key after a while.

## What it does
1. On a clinic's **Setup** page (step 1, "Practice system"), once an Open Dental customer key is saved, a Profound
   admin sees **Make a link for the clinic**. No key saved means no button. Oryx clinics don't get one.
2. Clicking it makes a link like `https://…/dashboard/key/<long random code>`. It works for **48 hours**. The admin
   can copy it and **Cancel link**. Making a new link cancels the old one. One link per clinic at a time.
3. The clinic opens it without signing in and sees:
   - the clinic's name, and how long the link still works;
   - their customer key, with a **Copy** button;
   - 4 steps, each with a picture:
     1. In Open Dental: **Setup → Advanced Setup → API**;
     2. tick **Enabled**;
     3. **Add Key** (lower left), paste the key, **OK**;
     4. accept the licence, then **Save**;
   - a note that the office's eConnector must be running;
   - **Test my key**: asks Open Dental, using Profound's developer key and this customer key, for one small thing.
     It shows "✓ Connected" or a plain reason ("Open Dental doesn't know this key yet: check steps 3–4" /
     "the eConnector isn't answering").
   - **a second part: "Keep the eConnector running"** (added Nov 23 at Patrice's request), with pictures:
     - **What it is:** the eConnector is the Open Dental program that links the office to Open Dental's servers.
       Profound's connection goes through it. It runs on one computer, usually the server, which must stay on and
       never sleep or hibernate.
     - **How to check:** Open Dental, then **eServices → eConnector Service**. The status should say **Working**.
     - **What to do for each status:**
       - **Stopped:** click **Start**.
       - **An error or Failed:** click **Ack**, then **Refresh**.
       - **Still not working:** on the eConnector computer, **Tools → Misc Tools → Service Manager**, open the
         eConnector and click **Start**. If that fails, restart that computer and wait a few minutes. If it still
         fails, call Open Dental support.
       - **None (not installed):** run Open Dental as administrator, then **eServices → eConnector Service →
         Install**. They may need their IT person, and it has to be on the server.
     - **Other causes:** all computers must show the same time; a wrong clock makes it look down.
     - **What happens while it's down:**
       - new or changed appointments don't reach GHL;
       - the website booking form can't read the schedule;
       - Profound's dashboard shows the clinic with problems.
       The clinic should fix it, then tell Profound so missed changes can be checked.
     - **The link back:** **Test my key** says "the eConnector isn't answering" when that's the cause.
4. On the Setup page, the admin sees whether the link was opened and when it was last tested, with the result.
5. After 48 hours, or once cancelled, the page only says: "This link has expired. Ask Profound for a new one." It
   never shows the key.

## Safety
- **The code:** 32 random bytes. Only its hash is stored (in the dashboard's own folder), with the clinic, the
  expiry time and the opened / tested times. The key itself stays in the encrypted store and is read only when the
  page is shown.
- **The page:**
  - is never cached, never indexed (`noindex`), and has no links out;
  - has its own small rate limit for **Test my key** (5 per minute per link);
  - follows the same strict content rules as the dashboard, so all scripts live in static files.
- **The audit log** records: "made a key link", "cancelled a key link", "key link opened", "key tested".
- **Activity log:** never shows the key.

## The pictures
One drawing per step, in both parts of the guide.

**The key steps:**
1. Open Dental's **Setup** menu → Advanced Setup → API.
2. The API window with **Enabled** ticked.
3. **Add Key** with the key pasted, then **OK**.
4. The licence with **Accept**, then **Save**.

**The eConnector part:**
5. The **eServices** menu → eConnector Service.
6. The eConnector window with the status **Working**.
7. The same window showing **Stopped**, with **Start** highlighted.
8. An error in the status, with **Ack** and then **Refresh** highlighted.
9. **Tools → Misc Tools → Service Manager**, with the eConnector selected and **Start** highlighted.
10. **Install** in the eConnector window, for when the status is None.

Simple drawings of each Open Dental window, made by us. These are not Open Dental's screenshots, which belong to
Open Dental and which Profound can't take itself. Each drawing highlights only the button to click. They are kept
as SVG files in `dashboard/static/keyguide/`.

## Not included
- Oryx clinics.
- Render-set clinics (Welland, Aroma): their key isn't in the dashboard's store.
- Sending the link by email or text: the admin copies it.
- Changing the key from this page.

## Approaches considered
- **A: one link with the key, 48 h, cancellable.** Chosen: simplest for the clinic, and safer than a text.
- **B: link plus a 6-digit code sent separately.** Safer if forwarded, but an extra step. Not chosen.
- **C: guide only, key texted separately.** Doesn't show the key as asked. Not chosen.

## Left to the builder
The exact drawings, the Open Dental call used by **Test my key** (the smallest read the API allows), and the wording.

## Tests
- No key means no button.
- A link shows the key; an expired or cancelled link doesn't.
- A wrong code gets a 404 page that looks the same as expired.
- A new link cancels the old one.
- The Setup page shows the link state.
- **Test my key** returns OK or the reasons above (with Open Dental stood in), and respects the limit.
- Clinic accounts can't make links.
- Audit entries are written.

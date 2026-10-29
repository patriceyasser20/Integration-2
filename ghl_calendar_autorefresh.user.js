// ==UserScript==
// @name         GHL calendar auto-refresh (Open Dental sync)
// @namespace    open-dental-sync
// @version      1.0
// @description  Refreshes the GoHighLevel calendar page by itself when the sync server adds, moves or removes a slot.
// @match        https://app.gohighlevel.com/v2/location/*/calendars*
// @grant        GM_xmlhttpRequest
// @connect      *
// ==/UserScript==

// 1) Install the Tampermonkey (or Violentmonkey) browser extension.
// 2) Add this file as a new script.
// 3) Fill in the two lines below. SECRET is the same WEBHOOK_SECRET your server uses.
// 4) If your GHL address is not app.gohighlevel.com, change the @match line above to your domain.

const SERVER = "https://YOUR-TUNNEL-OR-DOMAIN";   // no trailing slash, e.g. https://sync.myclinic.com
const SECRET = "YOUR_WEBHOOK_SECRET";
const POLL_MS = 10000;       // ask the server this often (it only returns a short change number)
const QUIET_MS = 6000;       // wait until you have not typed/clicked for this long

let last = null;             // last change number we saw
let waiting = false;         // a change arrived and the page has not been refreshed yet
let lastActivity = Date.now();

["keydown", "mousedown", "wheel", "touchstart"].forEach(ev =>
  window.addEventListener(ev, () => { lastActivity = Date.now(); }, true));

function busyEditing() {
  const a = document.activeElement;
  if (a && (a.tagName === "INPUT" || a.tagName === "TEXTAREA" || a.isContentEditable)) return true;
  if (document.querySelector('[role="dialog"]')) return true;   // a booking / edit window is open
  return Date.now() - lastActivity < QUIET_MS;
}

function poll() {
  if (document.hidden) return;   // nobody is looking at this tab: don't ask
  GM_xmlhttpRequest({
    method: "GET",
    url: SERVER + "/calendar-version?secret=" + encodeURIComponent(SECRET),
    timeout: 8000,
    onload: r => {
      let v;
      try { v = JSON.parse(r.responseText).v; } catch (e) { return; }
      if (last === null) { last = v; return; }     // first answer: just remember it
      if (v !== last) { last = v; waiting = true; }
    },
  });
}

function tick() {
  if (waiting && !busyEditing()) {
    waiting = false;
    console.log("[Open Dental sync] calendar changed -> refreshing");
    location.reload();
  }
}

setInterval(poll, POLL_MS);
setInterval(tick, 1000);
poll();

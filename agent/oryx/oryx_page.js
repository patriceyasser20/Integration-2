/* The page part of the Profound Oryx window (ProfoundOryx.cs puts it into Oryx's own page, before Oryx's scripts run).

It asks Oryx the same way Oryx's own page does, so it needs no key and no password: the person signed in there.
READING ONLY for now: every question is a GET, and only to the addresses in ALLOWED. Those are all addresses Oryx's own page
asks: never Oryx's reporting API (/api/dso, /api/auth/dso), not even with a person's sign-in (Dec 29).
Oryx's lists hold far more than the sync needs, also medical history, medicines, notes and alerts. The page part takes out only
what is written in cut() below, and nothing else ever leaves the page. What it says in the report (line:) holds no names at all.

    profound.auth()             -> auth:in | auth:out | auth:unknown (Oryx didn't answer properly)
    profound.session()          how long Oryx keeps a sign-in
    profound.day("2026-12-29")  one day's appointments, counted
    profound.watch("2027-11-25")  looks at that day again and says what changed since the last look (times, chair, status)
    profound.give("7", "day", "2026-12-29")   one day's appointments for the clinic program -> answer:7 200 [...]
    profound.give("8", "patient", "18474")    one patient's appointments, the same way
    profound.give("9", "chairs", "")          the chairs       (not 200: Oryx's own number, 599 for an answer that isn't
                                              the list it should be, 400 for something it isn't asked for)
    profound.remember()         while somebody signs in in the box: tells the program what was typed in Oryx's sign-in form
                                (typed:<username>&<password>), so it can sign in by itself next time. The program keeps it
                                only once Oryx accepted it, encrypted by Windows, on this computer only
    profound.signin(user, pass) types the saved sign-in into Oryx's own form and sends it, ONCE -> signin:sent | signin:noform
    profound.asks()             what Oryx shows now -> signin:form (its sign-in form) | signin:other
The answers come back as text through window.chrome.webview.postMessage: "profound:auth:..." or "profound:line:...". */
(function () {
  "use strict";
  if (window.top !== window || location.hostname !== "%OFFICE%" || window.profound) { return; }

  var ALLOWED = [/^\/api\/auth\/isAuthenticated$/, /^\/api\/admin\/session\/expiration$/, /^\/api\/kois\/operatory\/all$/,
                 /^\/api\/kois\/appointment\/all\/\d{4}-\d\d-\d\d$/, /^\/api\/kois\/appointment\/patientId\/\d+$/];
  // the statuses of Oryx's own list: anything else is counted as "other", so nothing typed by a person is repeated
  var STATUSES = ["Unconfirmed", "Preconfirmed", "Confirmed", "Arrived", "ReadyToBeSeated", "Seated", "ReadyForDoctor",
                  "InTreatment", "ReadyForCheckout", "CheckedoutNotCompleted", "CheckedoutCompleted", "NoShow", "Call",
                  "CancelledShortNotice", "Cancelled", "Rescheduled", "LeftMessage", "RunningLate", "SentEmailOrText"];
  var realFetch = window.fetch.bind(window);
  var myId = crypto.randomUUID ? crypto.randomUUID() : "00000000-0000-4000-8000-" + String(Date.now()).slice(-12);

  function say(what, text) { window.chrome.webview.postMessage("profound:" + what + ":" + text); }
  function line(text) { say("line", text); }

  function ask(path) {
    if (!ALLOWED.some(function (a) { return a.test(path); })) { return Promise.reject(new Error("not an address we read")); }
    return realFetch(path, { method: "GET", credentials: "same-origin", cache: "no-store",
                             headers: { "Accept": "application/json, text/plain, */*", "X-Client-UUID": myId } });
  }
  function read(path) {
    return ask(path).then(function (r) {
      if (!r.ok) { throw new Error("Oryx answered " + r.status); }
      return r.json();
    });
  }
  function why(e) { return /^(Oryx answered \d+|not an address we read)$/.test(e.message) ? e.message : "no proper answer"; }

  function statusOf(a) {
    var n = String((a.status || {}).name || "");
    var hit = STATUSES.filter(function (s) { return s.toLowerCase() === n.replace(/\s/g, "").toLowerCase(); })[0];
    return hit || "other";
  }
  function isTime(t) { return !!t && typeof t.hour === "number" && typeof t.minute === "number"; }

  function auth() {
    ask("/api/auth/isAuthenticated").then(function (r) {
      if (r.status === 401 || r.status === 403 || r.status === 440) { return say("auth", "out"); }
      if (!r.ok) { return say("auth", "unknown"); }
      return r.json().then(function (d) { say("auth", d && d.success === true ? "in" : d && d.success === false ? "out" : "unknown"); });
    }).catch(function () { say("auth", "unknown"); });
  }

  function session() {
    read("/api/admin/session/expiration").then(function (d) {
      var h = Number(d && d.seconds) / 3600;
      line(h > 0 ? "Oryx keeps a sign-in for " + Math.round(h * 10) / 10 + " hours" : "Oryx doesn't say how long it keeps a sign-in");
    }).catch(function (e) { line("How long Oryx keeps a sign-in: " + why(e)); });
  }

  function day(date) {
    if (!/^\d{4}-\d\d-\d\d$/.test(date)) { return; }
    var began = performance.now();
    Promise.all([read("/api/kois/appointment/all/" + date), read("/api/kois/operatory/all")]).then(function (got) {
      var rows = got[0], chairs = got[1];
      if (!Array.isArray(rows) || rows.some(function (r) { return !r || !r.appointment; })) {
        return line(date + ": didn't understand Oryx's answer");
      }
      var by = {}, used = {}, bare = 0, nobody = 0, missing = 0;
      rows.forEach(function (r) {
        var a = r.appointment, i = a.apptInfo || {}, s = statusOf(a);
        by[s] = (by[s] || 0) + 1;
        if (i.operatoryId === undefined || i.operatoryId === null || !i.date || !isTime(i.startTime) || !isTime(i.endTime)) { missing += 1; }
        else { used[i.operatoryId] = 1; }
        if (!(r.procedures || []).length) { bare += 1; }
        if (!i.patientId) { nobody += 1; }
      });
      var list = Object.keys(by).sort(function (x, y) { return by[y] - by[x]; }).map(function (s) { return s + " " + by[s]; });
      line(date + ": " + rows.length + " appointments"
           + (rows.length ? " in " + Object.keys(used).length + " of " + (Array.isArray(chairs) ? chairs.length : "?") + " chairs ("
              + list.join(", ") + "); " + bare + " without a procedure, " + nobody + " without a patient; "
              + (missing ? missing + " WITHOUT a time or a chair" : "all with a time and a chair") : "")
           + "; read in " + Math.round(performance.now() - began) / 1000 + " s");
    }).catch(function (e) { line(date + ": " + why(e)); });
  }

  var before = {}, trouble = {};
  function two(n) { return ("0" + n).slice(-2); }
  function statuses(now) {
    var by = {};
    Object.keys(now).forEach(function (id) { by[now[id].status] = (by[now[id].status] || 0) + 1; });
    return Object.keys(by).map(function (s) { return s + " " + by[s]; }).join(", ");
  }
  function watch(date) {
    if (!/^\d{4}-\d\d-\d\d$/.test(date)) { return; }
    read("/api/kois/appointment/all/" + date).then(function (rows) {
      if (!Array.isArray(rows) || rows.some(function (r) { return !r || !r.appointment; })) { throw new Error("odd"); }
      if (trouble[date]) { trouble[date] = 0; line(date + ": read again"); }
      var now = {}, old = before[date];
      rows.forEach(function (r) {
        var a = r.appointment, i = a.apptInfo || {}, t = i.startTime;
        now[a.id] = { at: isTime(t) ? two(t.hour) + ":" + two(t.minute) : "no time", chair: i.operatoryId, status: statusOf(a) };
      });
      before[date] = now;
      if (!old) { return line(date + ": watching it, " + rows.length + " appointments" + (rows.length ? " (" + statuses(now) + ")" : "")); }
      Object.keys(now).forEach(function (id) {
        var n = now[id], o = old[id];
        if (!o) { return line("Changed on " + date + ": new, " + n.at + ", " + n.status); }
        if (n.at === o.at && n.chair === o.chair && n.status === o.status) { return; }
        line("Changed on " + date + ": " + (n.at === o.at ? n.at : o.at + " -> " + n.at) + (n.chair === o.chair ? "" : ", another chair")
             + (n.status === o.status ? "" : ", " + o.status + " -> " + n.status));
      });
      Object.keys(old).forEach(function (id) {
        if (!now[id]) { line("Changed on " + date + ": " + old[id].at + ", gone from this day"); }
      });
    }).catch(function (e) {                                       // no answer: what was known stays known
      if (!trouble[date]) { trouble[date] = 1; line(date + ": couldn't look (" + why(e) + ")"); }
    });
  }

  // ---- for the clinic program
  function text(v) { return typeof v === "string" ? v.slice(0, 100) : ""; }
  function number(v) { return typeof v === "number" ? v : null; }
  function dateOf(d) { return d && number(d.year) && number(d.month) && number(d.day) ? [d.year, d.month, d.day] : null; }
  function timeOf(t) { return isTime(t) ? [t.hour, t.minute] : null; }
  /* THE ONLY PLACE where something about a patient leaves the page: field by field, nothing copied whole */
  function cut(r) {
    var a = r.appointment, i = a.apptInfo || {}, p = r.patient, n = (p && p.patientInfo) || {};
    return {
      id: a.id, v: number(a.version), date: dateOf(i.date), start: timeOf(i.startTime), end: timeOf(i.endTime),
      chair: number(i.operatoryId), patient: number(i.patientId), status: statusOf(a),
      "new": a.newPatient === true, online: (a.onlineAppt || {}).online === true, background: a.background === true,
      providers: (r.apptProviders || []).map(function (x) { return number(x.providerId); }).filter(function (x) { return x !== null; }),
      procs: (r.procedures || []).filter(function (q) { return q && q.p; }).map(function (q) {
        return { id: q.p.id, code: text((q.adaCode || {}).code), category: text(q.p.category),
                 status: text(((q.p.status || {}).status || {}).name), fee: number(q.totalCharge) || 0 };
      }),
      who: !p || !number(p.id) ? null : {
        id: p.id, first: text(n.firstName), last: text(n.lastName), mobile: text(n.mobilePhone), home: text(n.homePhone), email: text(n.email),
        dob: dateOf(n.dob), created: text(p.created), inactive: p.inactive === true,
        source: (Array.isArray(n.referral) ? n.referral : []).map(function (x) { return text(x && x.name); }).filter(Boolean)
      }
    };
  }
  /* on the schedule: not deleted, not on Oryx's waiting lists */
  function onIt(r) { var a = r.appointment; return a.deleted !== true && a.pending !== true && a.shortList !== true; }

  function give(id, what, arg) {
    function answer(code, data) { say("answer", id + " " + code + (data === undefined ? "" : " " + JSON.stringify(data))); }
    var path = what === "day" && /^\d{4}-\d\d-\d\d$/.test(arg) ? "/api/kois/appointment/all/" + arg
             : what === "patient" && /^\d+$/.test(arg) ? "/api/kois/appointment/patientId/" + arg
             : what === "chairs" && arg === "" ? "/api/kois/operatory/all" : "";
    if (!path) { return answer(400); }
    ask(path).then(function (r) {
      if (!r.ok) { return answer(r.status); }
      return r.json().then(function (rows) {
        if (!Array.isArray(rows)) { return answer(599); }
        if (what === "chairs") {
          if (rows.some(function (c) { return !c || !c.operatory || !number(c.operatory.id); })) { return answer(599); }
          return answer(200, rows.map(function (c) {
            var o = c.operatory;
            return { id: o.id, name: text(o.name), order: number(o.order), deleted: o.deleted === true };
          }));
        }
        if (rows.some(function (x) { return !x || !x.appointment || !number(x.appointment.id); })) { return answer(599); }
        answer(200, rows.filter(onIt).map(cut));
      });
    }).catch(function () { answer(598); });              // no answer, or not JSON
  }

  // ---- signing in
  function seen(e) { return !!(e && e.getClientRects().length && getComputedStyle(e).visibility !== "hidden" && !e.disabled); }
  /* Oryx's sign-in form: a username box, then a password box, and a button. Anything else (a PIN, a code) isn't one */
  var secret = null;                                             // Oryx's eye button turns the password box into an ordinary one
  function form() {
    var all = [].slice.call(document.querySelectorAll("input")).filter(seen);
    var pass = all.filter(function (i) { return i.type === "password" || i === secret; });
    if (pass.length !== 1) { return null; }
    var user = all.slice(0, all.indexOf(pass[0])).filter(function (i) { return i.type === "text" || i.type === "email"; }).pop();
    if (!user) { return null; }
    secret = pass[0];
    var f = pass[0].form, buttons = [].slice.call((f || document).querySelectorAll("button, input[type=submit]")).filter(seen);
    var named = buttons.filter(function (b) { return /^\s*(sign ?in|log ?in|submit|se connecter|connexion)\s*$/i.test(b.value || b.textContent); });
    var button = named[0] || (f && buttons.filter(function (b) { return b.type === "submit"; })[0]);
    return button ? { user: user, pass: pass[0], button: button } : null;
  }
  function type(box, text) {                                     // the way a page's own code notices it
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(box, text);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    box.dispatchEvent(new Event("change", { bubbles: true }));
  }
  var mine = "", sentOn = 0, watching = false;                                // mine: what the program itself typed
  function signin(user, pass) {
    var f = form();
    if (!f) { return say("signin", "noform"); }
    if (mine === user + "&" + pass && Date.now() - sentOn < 8000) { return say("signin", "sent"); }    // never twice for one press
    mine = user + "&" + pass; sentOn = Date.now();
    type(f.user, decodeURIComponent(user));
    type(f.pass, decodeURIComponent(pass));
    say("signin", "sent");
    f.button.click();
  }
  /* after a sign-in was sent and didn't work (yet): is Oryx's form still there, or does it ask something else (a code)? */
  function asks() { say("signin", form() ? "form" : "other"); }
  /* Looks at the form a few times a second and says what is in it: however the person then signs in, the program has what
     was typed last. It keeps it only when Oryx accepts it */
  function unescape_(t) { return t.split("&").map(decodeURIComponent).join("&"); }
  function remember() {
    if (watching) { return; }
    watching = true;
    var last = "";
    function look() {
      var f = form();
      if (!f || !f.user.value || !f.pass.value) { return; }
      var now = encodeURIComponent(f.user.value) + "&" + encodeURIComponent(f.pass.value);
      if (now !== last && unescape_(now) !== unescape_(mine)) { last = now; say("typed", now); }
    }
    setInterval(look, 250);
    ["click", "keydown", "submit"].forEach(function (what) { document.addEventListener(what, look, true); });
  }

  Object.defineProperty(window, "profound", { value: Object.freeze({ auth: auth, session: session, day: day, watch: watch, remember: remember, signin: signin, asks: asks, give: give }) });
}());

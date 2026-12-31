/* The page part of the Profound Oryx window (ProfoundOryx.cs puts it into Oryx's own page, before Oryx's scripts run).

It asks Oryx the same way Oryx's own page does, so it needs no key and no password: the person signed in there.
Every question is a GET, and only to the addresses in ALLOWED. Something is written only by a job ("do", see "writing" below), only
to the addresses in WRITES, and for now only for the test patient. Those are all addresses Oryx's own page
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
    profound.give("10", "do", "%7B...%7D")    a job: writes into Oryx, see "writing" -> answer:10 200 {"ok": true, ...}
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
                 /^\/api\/kois\/appointment\/all\/\d{4}-\d\d-\d\d$/, /^\/api\/kois\/appointment\/patientId\/\d+$/,
                 /^\/api\/kois\/appointment\/appointmentId\/\d+$/, /^\/api\/kois\/patient\/info\/patientId\/\d+$/,
                 /^\/api\/kois\/patient\/contactPreferences\/patientId\/\d+$/, /^\/api\/kois\/patient\/search\/[^\/?#]{3,}$/,
                 /^\/api\/kois\/appointment\/scheduleCodes\/$/, /^\/api\/kois\/tplan\/selected\/patientId\/\d+$/,
                 /^\/api\/kois\/appointment\/get\/default\/provider\/patientId\/\d+\/powerCodeId\/\d+$/];
  var WRITES = ["/api/kois/appointment/add", "/api/kois/appointment/update", "/api/kois/appointment/update?removeCompleted=true",
                "/api/kois/patient/add", "/api/kois/appointment/addNote/"];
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
    if (what === "do") { return work(arg, answer); }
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

  /* ---- writing (Dec 30)
  A job arrives as percent-text of JSON:
    {"job": "patient", "first", "last", "phone", "email", "dob", "sex", "look"}   finds the patient (same first and last name, and
                                                                     the same phone or email) or creates them; look: only looks
    {"job": "book", "patient", "date", "start", "mins", "chair", "provider", "status", "new", "beside", "codes", "note"}
                                                                     codes: the treatment, by the codes on the clinic's own buttons
                                                                     in Oryx (Dec 31), see treatment(); note: see addNote()
    {"job": "move", "id", "date", "start", "mins", "chair", "was", "beside"}   was: {"date", "start", "chair"} where we last saw it
                                                                     beside: next to another appointment is all right
    {"job": "status", "id", "to", "reason"}                          to: Confirmed or Cancelled
  Answers with 200 are certain: {"ok": true, "what": booked | moved | confirmed | cancelled | found | created | already, ...} or
  {"ok": false, "why": ...}:
    taken     somebody else holds that time in that chair ("undone": ours was saved, seen to clash, and taken back)
    double    ... but ours couldn't be taken back: both are there now, a person has to look
    gone      Oryx doesn't have it, or it's cancelled       changed   the front desk moved it meanwhile: theirs stays
    started   the patient is there already, or it's over    refused   Oryx said no (its words may hold a name: not passed on)
    several   more than one such patient                    inactive  the patient is deactivated in Oryx
    notours   not the test patient (see MINE)
  A booking never fails because of its treatment: codes that didn't go in are said ("left": ["12345"]), the front desk adds them.
  Nor because of its note: "noted" says whether it's there.
  Any other number: not known, or not done. THE SAME JOB CAN ALWAYS BE SENT AGAIN: each looks first whether it's done already.
  Oryx itself accepts two appointments in one chair at one time without a word, so the day is read right before and right after.
  One job at a time; one that waited longer than JOB_WAIT isn't begun any more (whoever sent it has stopped waiting). */
  var JOB_WAIT = 45000, ASK_WAIT = 20000, TREATMENT_WAIT = 6000, NOTE_WAIT = 5000, OFF = ["Cancelled", "CancelledShortNotice", "Rescheduled"];
  var BEFORE = ["Unconfirmed", "Preconfirmed", "Confirmed", "Call", "LeftMessage", "SentEmailOrText"];      // the patient isn't there yet
  /* until Patrice says otherwise: only "Profound Test" and "Profound Run ..." */
  function MINE(info) { return !!info && plain(info.firstName) === "profound" && /^(test|run.*)$/.test(plain(info.lastName)); }

  function Stop(code, data) { this.code = code; this.data = data; }                    // ends a job with this answer
  function no(why, more) { return new Stop(200, Object.assign({ ok: false, why: why }, more || {})); }
  function plain(t) { return String(t || "").trim().replace(/\s+/g, " ").toLowerCase(); }
  function digits(t) { return String(t || "").replace(/\D/g, "").slice(-10); }
  function int(v, low, high) { return typeof v === "number" && v % 1 === 0 && v >= low && v <= high; }

  function inTime(send) {                                        // Oryx never answers: given up after a while
    var stop = new AbortController(), t = setTimeout(function () { stop.abort(); }, ASK_WAIT);
    return send(stop.signal).then(function (r) {
      return r.text().then(function (body) { clearTimeout(t); return { status: r.status, ok: r.ok, body: body }; });
    }).catch(function () { clearTimeout(t); return { status: 598, ok: false, body: "" }; });
  }
  function json(r) { try { return JSON.parse(r.body); } catch (e) { return null; } }
  async function get(path) {
    if (!ALLOWED.some(function (a) { return a.test(path); })) { throw new Stop(400); }
    var r = await inTime(function (signal) {
      return realFetch(path, { method: "GET", credentials: "same-origin", cache: "no-store", signal: signal,
                               headers: { "Accept": "application/json, text/plain, */*", "X-Client-UUID": myId } });
    });
    if (!r.ok) { throw new Stop(r.status); }
    var d = json(r);
    if (!d) { throw new Stop(599); }
    return d;
  }
  /* true: Oryx saved it. false: not known, look. Oryx's clear no ends the job */
  async function send(path, body, begun, told) {
    if (WRITES.indexOf(path) < 0) { throw new Stop(400); }
    if (Date.now() - begun > JOB_WAIT) { throw new Stop(598); }
    var r = await inTime(function (signal) {
      return realFetch(path, { method: "POST", credentials: "same-origin", cache: "no-store", signal: signal, body: JSON.stringify(body),
                               headers: { "Accept": "application/json, text/plain, */*", "Content-Type": "application/json;charset=UTF-8", "X-Client-UUID": myId } });
    });
    if (told) { told.status = r.status; }
    if (r.status === 401 || r.status === 440) { throw new Stop(401); }
    if (r.status >= 400 && r.status < 500) { throw no("refused"); }
    var d = r.ok ? json(r) : null;
    if (d && d.success === false) { throw no("refused"); }
    return d && d.success === true ? d : false;
  }
  /* after an unclear answer: looks; when that isn't possible either it's "not known", never "done" or "not done" */
  async function look(what) { try { return await what(); } catch (e) { throw new Stop(598); } }

  function clock(t) { var m = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(t); return m ? Number(m[1]) * 60 + Number(m[2]) : -1; }
  function hands(min) { return { hour: Math.floor(min / 60), minute: min % 60, second: 0, millis: 0 }; }
  function dayOf(t) {
    var m = /^(\d{4})-(\d\d)-(\d\d)$/.exec(t), d = m && new Date(Date.UTC(m[1], m[2] - 1, m[3]));
    return d && d.toISOString().slice(0, 10) === t ? { year: Number(m[1]), month: Number(m[2]), day: Number(m[3]) } : null;
  }
  function place(r) {                                            // where an appointment is: {date, from, to, chair}, in minutes
    var i = r.appointment.apptInfo || {}, d = i.date || {}, s = i.startTime, e = i.endTime;
    return { date: d.year + "-" + two(d.month) + "-" + two(d.day), chair: i.operatoryId,
             from: isTime(s) ? s.hour * 60 + s.minute : -1, to: isTime(e) ? e.hour * 60 + e.minute : -1 };
  }
  function same(a, b) { return a.date === b.date && a.from === b.from && a.to === b.to && a.chair === b.chair; }
  function active(r) { return onIt(r) && OFF.indexOf(statusOf(r.appointment)) < 0; }
  function rows(d) {
    if (!Array.isArray(d) || d.some(function (r) { return !r || !r.appointment || !number(r.appointment.id); })) { throw new Stop(599); }
    return d;
  }
  async function dayRows(date) { return rows(await get("/api/kois/appointment/all/" + date)).filter(active); }
  function clash(list, at, id) {                                 // somebody else in that chair at that time
    return list.some(function (r) {
      var p = place(r);
      return r.appointment.id !== id && p.chair === at.chair && p.from < at.to && Math.max(p.to, p.from + 1) > at.from;
    });
  }
  async function one(id) {                                       // the appointment as Oryx has it now, and only when it may be touched
    var r = rows(await get("/api/kois/appointment/appointmentId/" + id))[0];
    if (!r || r.appointment.id !== id || !onIt(r)) { throw no("gone"); }
    if (!MINE((r.patient || {}).patientInfo)) { throw no("notours"); }
    return r;
  }
  function done(what, r, more) { return Object.assign({ ok: true, what: what, appt: cut(r) }, more || {}); }

  /* The whole appointment goes back as it was just read, with only what changes. Oryx refuses an older version */
  function movedBody(r, at) {
    var a = JSON.parse(JSON.stringify(r.appointment));
    a.apptInfo.operatoryId = at.chair; a.apptInfo.date = dayOf(at.date);
    a.apptInfo.startTime = hands(at.from); a.apptInfo.endTime = hands(at.to);
    a.calledfrom = "DragAndDrop";
    return a;
  }
  async function setStatus(r, to, reason, begun) {
    var a = JSON.parse(JSON.stringify(r.appointment));
    a.status.name = to;
    if (reason) { a.apptInfo.cancellationReason = reason; }
    a.procedures = (r.procedures || []).filter(function (q) { return q && q.p; }).map(function (q) { return q.p.id; });
    a.baseProcedures = a.procedures.slice();
    a.providers = r.apptProviders || [];
    a.calledfrom = "AddApptModal";
    await send("/api/kois/appointment/update?removeCompleted=true", a, begun);
    var now = await look(function () { return one(r.appointment.id); });
    if (statusOf(now.appointment) !== to) { throw new Stop(598); }
    return now;
  }

  function within(ms, promise, otherwise) {
    return Promise.race([promise.catch(function () { return otherwise; }), new Promise(function (r) { setTimeout(function () { r(otherwise); }, ms); })]);
  }
  /* The clinic's own treatment buttons (no patients in it), kept for an hour. code -> how Oryx writes it. Only what a first visit can
     have: nothing that needs a tooth or another place in the mouth. The same code can be on several buttons (01204: "nc", no charge,
     on Post Op): the main one of a first visit comes first */
  var buttons = null, buttonsAt = 0;
  async function treatments() {
    if (buttons && Date.now() - buttonsAt < 3600000) { return buttons; }
    var d = await get("/api/kois/appointment/scheduleCodes/"), by = {}, none = function (v) { return !v || v === "none"; };
    (Array.isArray(d) ? d : []).forEach(function (r) {
      var b = ((r && r.pc) || {}).pc || {};
      if (b.inactive === true || !Array.isArray(r.pci)) { return; }
      r.pci.forEach(function (x) {
        var q = (x && x.pci) || {}, c = (x && x.code) || {}, name = text(c.code);
        if (!name || !number(c.id) || q.inactive === true || (c.status && c.status !== "active") || !none(q.site) || !none(c.site) || (c.cf || {}).hasSurface === true) { return; }
        var good = (q.primary === true ? 4 : 0) + (q.subCode ? 2 : 0) + (q.visit === 1 ? 1 : 0);
        if (!by[name] || good > by[name].good) { by[name] = { good: good, id: c.id, sub: text(q.subCode), main: q.primary === true, button: number(b.id) }; }
      });
    });
    buttons = by; buttonsAt = Date.now();
    return by;
  }
  /* What the treatment looks like in a booking, as Oryx's own page sends it (recorded Dec 28), each with the provider Oryx itself
     proposes. Asking for the treatment plan MAKES one when the patient has none: only for a patient we really book */
  async function treatment(codes, patient, provider) {
    var by = await treatments(), have = codes.filter(function (c) { return Object.prototype.hasOwnProperty.call(by, c); }), who = {};
    if (!have.length) { return []; }
    var asks = have.map(function (c) { return by[c].button; }).filter(function (b, i, all) { return b && all.indexOf(b) === i; }).map(function (b) {
      return get("/api/kois/appointment/get/default/provider/patientId/" + patient + "/powerCodeId/" + b).then(function (d) {
        (Array.isArray(d) ? d : []).forEach(function (x) { who[b + "/" + x.adaCodeId] = number((x.provider || {}).id); });
      }).catch(function () {});
    });
    var plan = await get("/api/kois/tplan/selected/patientId/" + patient);
    await Promise.all(asks);
    plan = number((plan.obj || {}).id);
    if (!plan) { return []; }
    return have.map(function (c) {
      var t = by[c];
      return { adaCode: c, provider: who[t.button + "/" + t.id] || provider, recareName: "recare", tPlanId: plan, surface: null, area: null, tooth: null,
               adaSubCode: t.sub, isPrimary: t.main, phase: 1, visit: 1 };
    });
  }

  /* Oryx ignores a note sent with the booking (seen Dec 31): its page saves one by itself, on the appointment. Never twice */
  async function addNote(r, note) {
    function has(x) { return (x.notes || []).some(function (n) { return n && n.note === note; }); }
    if (has(r)) { return true; }
    await send("/api/kois/appointment/addNote/", { appointmentId: r.appointment.id, note: note }, Date.now());
    return has(await one(r.appointment.id));
  }
  async function booked(what, r, note, left) {
    var more = left && left.length ? { left: left } : {};
    if (note) { more.noted = await within(NOTE_WAIT, addNote(r, note), false); }
    return done(what, r, more);
  }

  async function book(j, begun) {
    var codes = (j.codes || []).filter(function (c, i, all) { return all.indexOf(c) === i; });
    if (codes.length) { treatments().catch(function () {}); }    // on its way while the rest is looked at
    var both = await Promise.all([get("/api/kois/patient/info/patientId/" + j.patient), dayRows(j.date)]);       // at once: a patient waits for it
    var p = both[0], at = { date: j.date, from: clock(j.start), to: clock(j.start) + j.mins, chair: j.chair };
    p = p.success === true && (p.obj || {}).patient;
    if (!p || p.id !== j.patient) { throw no("gone"); }
    if (!MINE(p.patientInfo)) { throw no("notours"); }
    if (p.inactive === true) { throw no("inactive"); }
    function ours(list) {                                        // this patient at that time, in whatever chair: that's this booking
      return list.filter(function (r) { return r.appointment.apptInfo.patientId === j.patient && place(r).from === at.from; })[0];
    }
    var before = both[1], have = ours(before);
    if (have) { return booked("already", have, j.note); }
    if (!j.beside && clash(before, at, 0)) { throw no("taken"); }
    var list = codes.length ? await within(TREATMENT_WAIT, treatment(codes, j.patient, j.provider), []) : [], refused = null, told = {};
    function add() {
      return send("/api/kois/appointment/add", {
        patient: null, dentist: null, hygienist: null, background: false, visitType: "Treatment", visit: "", pending: false, note: "",
        apptInfo: { providerId: -1, date: dayOf(j.date), startTime: hands(at.from) },
        patientId: j.patient, operatoryId: j.chair, date: dayOf(j.date), startTime: hands(at.from), endTime: hands(at.to),
        tags: { tag1: j["new"] ? "new-patient" : null, tag2: null, tag3: null, tag4: null }, status: { name: j.status },
        providers: [{ appointmentId: 0, providerId: j.provider, mins: j.mins, order: 1 }], procedures: [], additionalProcs: list, lockedApptId: null
      }, begun, told);
    }
    try { await add(); } catch (e) {
      if (!list.length || !(e instanceof Stop) || (e.data || {}).why !== "refused") { throw e; }
      refused = e;
    }
    var after = await look(function () { return dayRows(j.date); }), mine = ours(after);
    if (!mine && list.length && (refused || told.status === 500)) {      // Oryx doesn't take the treatment: the patient still gets the time
      list = [];
      if (!j.beside && clash(after, at, 0)) { throw no("taken"); }
      await add();
      after = await look(function () { return dayRows(j.date); }); mine = ours(after);
    }
    if (!mine) { throw new Stop(598); }
    var left = codes.filter(function (c) { return !list.some(function (x) { return x.adaCode === c; }); });
    if (j.beside || !clash(after, place(mine), mine.appointment.id)) { return booked("booked", mine, j.note, left); }
    try { await setStatus(await one(mine.appointment.id), "Cancelled", "This time was already taken", Date.now()); }
    catch (e) { throw no("double", { appt: cut(mine) }); }
    throw no("taken", { undone: true, appt: cut(mine) });
  }

  async function move(j, begun) {
    var r = await one(j.id), from = place(r), at = { date: j.date, from: clock(j.start), to: clock(j.start) + j.mins, chair: j.chair }, s = statusOf(r.appointment);
    if (OFF.indexOf(s) >= 0) { throw no("gone"); }
    if (same(from, at)) { return done("already", r); }
    if (BEFORE.indexOf(s) < 0) { throw no("started"); }
    if (j.was && !(from.date === j.was.date && from.from === clock(j.was.start) && from.chair === j.was.chair)) { throw no("changed", { appt: cut(r) }); }
    if (!j.beside && clash(await dayRows(j.date), at, j.id)) { throw no("taken"); }
    await send("/api/kois/appointment/update", movedBody(r, at), begun);
    var now = await look(function () { return one(j.id); });
    if (!same(place(now), at)) { throw new Stop(598); }
    if (j.beside || !clash(await look(function () { return dayRows(j.date); }), at, j.id)) { return done("moved", now); }
    try {                                                        // back to where it was, if that's still free
      if (clash(await dayRows(from.date), from, j.id)) { throw new Stop(598); }
      await send("/api/kois/appointment/update", movedBody(now, from), Date.now());
      now = await one(j.id);
      if (!same(place(now), from)) { throw new Stop(598); }
    } catch (e) { throw no("double", { appt: cut(now) }); }
    throw no("taken", { undone: true, appt: cut(now) });
  }

  async function status(j, begun) {
    var r = await one(j.id), s = statusOf(r.appointment);
    if (s === j.to || (j.to === "Cancelled" && OFF.indexOf(s) >= 0)) { return done("already", r); }
    if (OFF.indexOf(s) >= 0) { throw no("gone"); }
    if (BEFORE.indexOf(s) < 0) {
      if (j.to === "Confirmed") { return done("already", r); }   // it's further than confirmed
      throw no("started");
    }
    return done(j.to === "Confirmed" ? "confirmed" : "cancelled", await setStatus(r, j.to, j.reason || "", begun));
  }

  async function patient(j, begun) {
    var info = { firstName: j.first.trim().replace(/\s+/g, " "), lastName: j.last.trim().replace(/\s+/g, " ") }, tel = digits(j.phone), mail = plain(j.email);
    if (!MINE(info)) { throw no("notours"); }
    async function find() {
      var by = {}, texts = [info.firstName + " " + info.lastName, info.lastName, tel, mail].filter(function (t) { return t.length >= 3; });
      (await Promise.all(texts.map(function (t) { return get("/api/kois/patient/search/" + encodeURIComponent(t)); }))).forEach(function (got) {
        if (!Array.isArray(got)) { throw new Stop(599); }
        got.forEach(function (p) { if (p && number(p.id)) { by[p.id] = p; } });
      });
      return Object.keys(by).map(function (k) { return by[k]; }).filter(function (p) {
        var i = p.patientInfo || {};
        return plain(i.firstName) === plain(info.firstName) && plain(i.lastName) === plain(info.lastName)
               && ((tel && (digits(i.mobilePhone) === tel || digits(i.homePhone) === tel)) || (mail && plain(i.email) === mail));
      });
    }
    async function pick(list) {                                  // the one it is, null when there's nobody
      var there = list.filter(function (p) { return p.inactive !== true; });
      if (there.length > 1) { throw no("several"); }
      if (!there.length) { if (list.length) { throw no("inactive"); } return null; }
      since = text(there[0].created);
      return there[0].id;
    }
    var since = "";                                              // when Oryx got a patient that was found
    async function answer(what, id) {                            // how Oryx may reach them: the reminders depend on it
      var c = {};
      if (j.look) { return { ok: true, what: what, patient: id, created: since, reach: null }; }
      try { c = (await get("/api/kois/patient/contactPreferences/patientId/" + id)).confidentialCommunication || {}; } catch (e) { return { ok: true, what: what, patient: id, created: since, reach: null }; }
      return { ok: true, what: what, patient: id, created: since, reach: { phone: c.contactPhone === true, email: c.contactEmail === true, sms: c.contactSMS === true } };
    }
    var id = await pick(await find());
    if (id) { return answer("found", id); }
    if (j.look) { throw no("gone"); }
    var dob = j.dob ? Object.assign(dayOf(j.dob), { hour: 0, minute: 0, second: 0, millis: 0 }) : null;
    function address(country) { return { country: country, streetAddress: "", additionalAddress: "", city: "", state: "", zipCode: "" }; }
    var made = await send("/api/kois/patient/add", {
      patient: { patientInfo: { firstName: info.firstName, middleName: "", lastName: info.lastName, preferredName: "", sex: j.sex || "", dob: dob,
                                mobilePhone: tel ? "+1" + tel : "", homePhone: "", email: j.email.trim(), maritalStatus: "", preferredLanguage: "E" },
                 workInfo: { occupation: "", employer: "", workPhone: "" },
                 spouseInfo: { spouseFirst: "", spouseMiddle: "", spouseLast: "", spouseOccupation: "", spouseEmployer: "", spouseWorkPhone: "", spouseEmail: "" },
                 additionalInfo: { genderIdentity: "" } },
      address: address("CA"), workAddress: address("CA"), spouseWorkAddress: address("CA"), newPatient: true
    }, begun);
    id = made && made.obj && number(made.obj.id) || await look(async function () { return pick(await find()); });
    if (!id) { throw new Stop(598); }
    return answer("created", id);
  }

  /* exactly the fields a job has, each of the right kind; anything else is refused before Oryx is asked */
  function words(low, high) { return function (v) { return typeof v === "string" && v.trim().length >= low && v.length <= high; }; }
  function whole(low, high) { return function (v) { return int(v, low, high); }; }
  function yes(v) { return typeof v === "boolean"; }
  function when(v) { return typeof v === "string" && !!dayOf(v); }
  function hour(v) { return typeof v === "string" && clock(v) >= 0; }
  function maybe(f) { return function (v) { return v === undefined || v === null || f(v); }; }
  function fits(o, kinds) {
    return !!o && typeof o === "object" && !Array.isArray(o) && Object.keys(o).every(function (k) { return Object.prototype.hasOwnProperty.call(kinds, k); })
           && Object.keys(kinds).every(function (k) { return kinds[k](o[k]); });
  }
  var ID = whole(1, 999999999999), MINS = whole(5, 720), JOBS = {
    book: [book, { patient: ID, date: when, start: hour, mins: MINS, chair: ID, provider: ID, "new": maybe(yes), beside: maybe(yes), note: maybe(words(0, 100)),
                   codes: maybe(function (v) { return Array.isArray(v) && v.length <= 10 && v.every(function (c) { return typeof c === "string" && /^[A-Za-z0-9.]{1,10}$/.test(c); }); }),
                   status: function (v) { return v === "Unconfirmed" || v === "Confirmed"; } }],
    move: [move, { id: ID, date: when, start: hour, mins: MINS, chair: ID, beside: maybe(yes),
                   was: maybe(function (v) { return fits(v, { date: when, start: hour, chair: ID }); }) }],
    status: [status, { id: ID, to: function (v) { return v === "Confirmed" || v === "Cancelled"; }, reason: maybe(words(0, 100)) }],
    patient: [patient, { first: words(1, 60), last: words(1, 60), dob: maybe(when), look: maybe(yes),
                         sex: maybe(function (v) { return v === "Male" || v === "Female"; }),
                         phone: function (v) { return v === "" || typeof v === "string" && digits(v).length === 10; },
                         email: function (v) { return v === "" || typeof v === "string" && /^[^\s@\/]+@[^\s@\/]+\.[^\s@\/]+$/.test(v) && v.length <= 100; } }]
  };
  var queue = Promise.resolve();
  function work(arg, answer) {
    var j = null, kind, begun = Date.now();
    try { j = JSON.parse(decodeURIComponent(arg)); } catch (e) { return answer(400); }
    kind = j && typeof j === "object" && Object.prototype.hasOwnProperty.call(JOBS, j.job) ? JOBS[j.job] : null;
    if (!kind) { return answer(400); }
    delete j.job;
    if (!fits(j, kind[1]) || (j.start !== undefined && clock(j.start) + j.mins >= 1440) || (kind[0] === patient && !j.phone && !j.email)) { return answer(400); }
    queue = queue.then(function () {
      if (Date.now() - begun > JOB_WAIT) { throw new Stop(598); }
      return kind[0](j, begun);
    }).then(function (r) { answer(200, r); }, function (e) { answer(e instanceof Stop ? e.code : 598, e instanceof Stop ? e.data : undefined); });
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

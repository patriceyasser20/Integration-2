/* Online booking widget. Embed it on any GHL page (Custom JS/HTML element):
 *   <div id="od-scheduler"></div>
 *   <script src="https://YOUR-SERVER/scheduler/widget.js"></script>
 * Everything (appointment types, clinic name/phone/email, colours) comes from the server's config.py,
 * so changing those never means editing the page. It lives in a shadow root, so the page's own CSS
 * can't break it and it can't break the page. */
(function () {
  "use strict";
  var script = document.currentScript;
  // The address the widget was loaded from, minus "/widget.js": "https://server/scheduler" for one clinic,
  // "https://server/c/<clinic>/scheduler" on a server shared by several clinics.
  var API = "/scheduler", FORM = "";
  if (script && script.src) {
    var u = new URL(script.src);
    API = u.origin + u.pathname.replace(/\/widget\.js$/, "");
    // widget.js?form=<id>: one of the clinic's booking forms (booking-only clinics can have several on one site)
    FORM = (u.searchParams.get("form") || "").toLowerCase().replace(/[^a-z0-9-]/g, "");
  }
  var host = (FORM && document.getElementById("od-scheduler-" + FORM)) || document.getElementById("od-scheduler");
  if (!host) return;
  if (host.shadowRoot) return;   // already showing (a React site can load this script twice): one form
  var root = host.attachShadow({ mode: "open" });

  var ICONS = {
    tooth: '<path d="M7 4c-2.5 0-4 2-4 4.5 0 2 1 3.5 1.5 6 .4 2.2.8 5.5 2.5 5.5 1.4 0 1.5-3 2-4.5.3-.9.7-1.5 1.5-1.5s1.2.6 1.5 1.5c.5 1.5.6 4.5 2 4.5 1.7 0 2.1-3.300 2.5-5.5.5-2.500 1.500-4 1.500-6C21 6 19.500 4 17 4c-1.800 0-2.500 1-5 1S8.800 4 7 4z"/>',
    alert: '<path d="M5 20v-6a7 7 0 0 1 14 0v6"/><path d="M3 20h18"/><path d="M12 3v2M4.5 6.500l1.400 1.400M19.500 6.500l-1.400 1.400"/>',
    clipboard: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2.500h6V4"/>',
    "user-plus": '<circle cx="10" cy="8" r="4"/><path d="M3 21c0-4 3-6.500 7-6.500s7 2.500 7 6.500"/><path d="M19 4v6M16 7h6"/>',
    checkup: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/><path d="M9 15.5l2 2 4-4"/>',
    brush: '<path d="M4 20l9-9"/><path d="M12.5 5.5l6 6-2.5 2.5-6-6z"/><path d="M14.5 7.5l-1.5 1.5M16.5 9.5l-1.5 1.5"/>',
    sparkle: '<path d="M11 3l1.8 5.2L18 10l-5.2 1.8L11 17l-1.8-5.2L4 10l5.2-1.8z"/><path d="M18.5 15l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
    child: '<circle cx="12" cy="5.5" r="2.5"/><path d="M12 9v6M7.5 11.5L12 10l4.5 1.5M9 21l3-6 3 6"/>',
    smile: '<circle cx="12" cy="12" r="9"/><path d="M8 14c1 1.5 2.4 2.2 4 2.2s3-.7 4-2.2"/><path d="M9 9.5h.01M15 9.5h.01"/>',
    xray: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 7v10M8 9.5h8M8.5 12.5h7M9.5 15.5h5"/>',
    implant: '<path d="M7 3h10l-1.5 5h-7z"/><path d="M10 8v11l2 2 2-2V8"/><path d="M10 11.5h4M10 14.5h4M10 17.5h4"/>',
    braces: '<path d="M3.5 9c2.2-2 5.2-3 8.5-3s6.3 1 8.5 3v4c-2.2 2-5.2 3-8.5 3s-6.3-1-8.5-3z"/><path d="M3.5 11h17"/><path d="M8 7.5v7M12 6v10M16 7.5v7"/>'
  };
  function icon(name, size) {
    return '<svg width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || ICONS.tooth) + "</svg>";
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  var S = {
    cfg: null, step: 0, type: null, days: null, loading: false, error: "", date: null, time: null,
    weekStart: null, monthOpen: false, month: null, busy: false, done: null, list: [],
    f: { first_name: "", last_name: "", birth_date: "", phone: "", email: "", gender: "", notes: "" }
  };

  var MAX_PATIENTS = 6;
  function blankF() { return { first_name: "", last_name: "", birth_date: "", phone: "", email: "", gender: "", notes: "" }; }
  function snap() { return { type: S.type, date: S.date, time: S.time, f: Object.assign({}, S.f) }; }
  function restore(p) { S.type = p.type; S.date = p.date; S.time = p.time; S.f = Object.assign({}, p.f); }
  function people() { return S.list.concat([snap()]); }

  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  var DAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
  var DAYS_LONG = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

  function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  function parse(s) { var p = s.split("-"); return new Date(+p[0], +p[1] - 1, +p[2]); }
  function addDays(d, n) { var x = new Date(d); x.setDate(x.getDate() + n); return x; }
  function sundayOf(d) { return addDays(d, -d.getDay()); }
  function t12(hm) { var p = hm.split(":"), h = +p[0]; return ((h + 11) % 12 + 1) + ":" + p[1] + " " + (h < 12 ? "AM" : "PM"); }
  function longDate(s) { var d = parse(s); return DAYS_LONG[d.getDay()] + ", " + MONTHS[d.getMonth()].slice(0, 3) + " " + d.getDate() + ", " + d.getFullYear(); }
  function has(s) { return S.days && S.days[s] && S.days[s].length > 0; }
  function firstDay() { return Object.keys(S.days || {}).sort()[0]; }
  function lastDay() { var k = Object.keys(S.days || {}).sort(); return k[k.length - 1]; }

  function css(main) {
    return "@import url('https://fonts.googleapis.com/css2?family=Nunito:wght@400;600;700&display=swap');" +
      ":host{display:block;--main:" + main + ";--main-d:color-mix(in srgb,var(--main) 80%,#000);--soft:color-mix(in srgb,var(--main) 8%,#fff);--ink:#4a4f57;--mut:#7d838c;--line:#e4e1e3}" +
      "*{box-sizing:border-box}.w{font-family:Nunito,system-ui,-apple-system,Segoe UI,sans-serif;color:var(--ink);max-width:830px;margin:0 auto;padding:0 16px 24px;font-size:16px;line-height:1.4}" +
      "button{font:inherit;cursor:pointer}button:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid var(--main);outline-offset:2px}" +
      ".logo{text-align:center;padding:18px 0 14px;border-bottom:1px solid var(--line);font-size:30px;font-weight:700;color:var(--main)}.logo img{max-height:64px;max-width:100%}" +
      ".steps{position:relative;max-width:600px;height:62px;margin:26px auto 22px}.trk{position:absolute;left:11%;right:11%;top:3px;height:10px;background:#e8e9ec;border-radius:10px}.trk b{display:block;height:100%;background:var(--main);border-radius:10px;transition:width .3s}" +
      ".st{position:absolute;top:0;transform:translateX(-50%);text-align:center;white-space:nowrap;font-size:17px;color:var(--ink)}.st:nth-child(2){left:11%}.st:nth-child(3){left:50%}.st:nth-child(4){left:89%}.st i{display:block;width:12px;height:12px;border-radius:50%;background:#fff;border:1px solid #cfd2d6;margin:2px auto 18px;position:relative}" +
      ".st.on{color:var(--main);font-weight:700}.st.on i,.st.past i{background:var(--main);border-color:var(--main)}" +
      ".card{border:1px solid var(--line);border-radius:22px;padding:20px}.q{text-align:center;font-weight:700;font-size:19px;margin:2px 0 20px}" +
      ".types{display:flex;flex-wrap:wrap;justify-content:center;gap:18px}.ty{flex:0 1 calc((100% - 36px) / 3);background:#fff;border:1px solid var(--main);border-radius:20px;padding:22px 10px;color:var(--main);text-align:center;min-height:150px;display:flex;flex-direction:column;align-items:center;gap:8px;font-size:17px}" +
      ".ty:hover{background:var(--soft)}.ty.on{background:var(--main-d);color:#fff}.ty small{font-size:inherit}" +
      "hr{border:0;border-top:1px solid var(--line);width:250px;margin:24px auto}h3{text-align:center;font-size:19px;margin:0 0 22px}" +
      ".mrow{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}.mrow b{font-size:23px;font-weight:600}" +
      ".strip{display:flex;align-items:center;justify-content:space-between;gap:6px}.arr{width:30px;height:30px;border-radius:50%;border:1px solid var(--main);background:#fff;color:var(--main);flex:none;display:grid;place-items:center}.arr:disabled{opacity:.35;cursor:default}" +
      ".day{flex:1;border:1px solid transparent;background:transparent;border-radius:10px;padding:10px 0;color:var(--ink);min-width:0;min-height:52px}.day span{display:block;font-size:17px}.day.no{color:#c3c6ca;cursor:default}" +
      ".day.ok{background:var(--soft);color:var(--main);font-weight:700;border-color:color-mix(in srgb,var(--main) 25%,#fff)}.day.ok:hover{border-color:var(--main)}.day.on,.day.ok.on{background:var(--main);color:#fff;border-color:var(--main)}.day.today{border-color:var(--line)}" +
      ".wkh{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}.wkh b{font-size:19px;font-weight:600;text-align:center}.wkh .arr,.mon .arr{width:38px;height:38px;font-size:20px}" +
      ".tools{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-top:12px}.lnk{background:none;border:0;color:var(--main);font-weight:700;padding:8px 4px;font-size:16px}.lnk:hover{text-decoration:underline}" +
      ".grp{color:var(--mut);font-size:15px;font-weight:600;margin:18px 0 0}.grp+.times{margin-top:10px}" +
      ".more{display:grid;place-items:center;margin:16px auto 0;width:30px;height:30px;border-radius:50%;border:1px solid var(--main);background:#fff;color:var(--main)}" +
      ".mon{margin-top:14px}.mon .strip{margin-bottom:6px}.grid{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;text-align:center}.grid .h{color:var(--mut);font-size:14px;padding:4px 0}.grid .day{padding:8px 0}" +
      ".dl{border-top:1px solid var(--line);margin-top:18px;padding-top:18px;font-size:23px;font-weight:600}.times{display:flex;flex-wrap:wrap;gap:14px;margin-top:16px}" +
      ".tm{border:1px solid var(--main);background:#fff;color:var(--main);border-radius:30px;padding:8px 30px}.tm:hover{background:var(--soft)}.tm.on{background:var(--main-d);color:#fff}" +
      ".none,.hint{color:var(--mut);margin:16px 0 0}.err{color:#b42318;background:#fef3f2;border-radius:10px;padding:10px 14px;margin:14px 0 0}" +
      ".nav{display:flex;justify-content:space-between;margin-top:22px}.btn{border-radius:30px;padding:9px 22px;border:1px solid var(--main);background:var(--main);color:#fff;font-weight:700}.btn:disabled{opacity:.5;cursor:default}.btn.alt{background:#fff;color:var(--main);font-weight:600}.nav .btn:only-child{margin-left:auto}" +
      ".g2{display:grid;grid-template-columns:1fr 1fr;gap:16px 24px}.fld label,.fld .lb{display:block;margin-bottom:8px;font-size:17px}.fld .rq{color:#d92d20}.full{grid-column:1/-1}" +
      "input[type=text],input[type=email],input[type=tel],input[type=date],textarea{width:100%;font:inherit;color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:11px 14px;background:#fff}textarea{min-height:100px;resize:vertical}" +
      ".rad{display:flex;gap:22px}.rad label{display:flex;align-items:center;gap:8px;margin:0}.rad input{width:20px;height:20px;accent-color:var(--main)}" +
      ".fld .rr{display:flex;align-items:center;flex-wrap:wrap;gap:12px;margin:0}.fld .rr .rad{gap:18px}" +
      ".note{background:#ffeed2;border:1px solid #f7dca4;color:#6e4300;border-radius:12px;padding:18px 20px;line-height:1.55;font-size:17px;margin-bottom:26px}" +
      ".sec{display:flex;align-items:center;gap:14px;color:var(--mut);margin:6px 0 22px}.sec span{flex:1;border-top:1px solid var(--line)}.sec b{display:flex;align-items:center;gap:10px;font-size:19px}" +
      ".ap{width:228px;max-width:100%;margin:0 auto 12px;border:1px solid var(--line);border-radius:22px;overflow:hidden;text-align:center;background:#fff}.apn{background:#cdebd0;padding:10px 8px;font-size:18px;color:var(--main);text-decoration:underline;word-break:break-word}" +
      ".apb{padding:12px 12px 16px}.apt{font-weight:700;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--mut)}.apd{color:#0a9a28;font-weight:700;font-size:20px;line-height:1.5;margin:14px 0 12px}.apw{font-size:14px;color:var(--mut)}" +
      ".aps{display:flex;flex-wrap:wrap;justify-content:center;gap:18px;margin-bottom:6px}.aps .ap{margin:0}.ap.bad .apn{background:#fbd9d5;color:#b42318}.apx{color:#b42318;font-size:14px;margin:16px 0 10px;line-height:1.4}" +
      ".ap{position:relative}.x{position:absolute;top:7px;right:9px;width:26px;height:26px;border-radius:50%;border:0;background:rgba(255,255,255,.75);color:#5b6068;font-size:20px;line-height:1;display:grid;place-items:center;padding:0;cursor:pointer}.x:hover{background:#fff;color:#b42318}" +
      ".addp{text-align:center;margin:18px 0 4px}.addp .btn{font-weight:500;color:var(--mut);border-color:var(--mut)}.addp .btn span{font-size:20px;margin-right:6px;vertical-align:-1px}" +
      ".hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}" +
      "dl.rv{margin:0;display:grid;grid-template-columns:max-content 1fr;gap:12px 28px}dl.rv dt{color:var(--mut)}dl.rv dd{margin:0;font-weight:600;word-break:break-word}" +
      ".ok{text-align:center;padding:30px 10px}.ok .ck{width:64px;height:64px;border-radius:50%;background:var(--soft);color:var(--main);display:grid;place-items:center;margin:0 auto 14px}.ok h2{margin:0 0 8px}" +
      ".help{background:#f6f2f4;border-radius:18px;margin:34px 20px 0;padding:26px 16px;text-align:center;font-size:14px}.help b{display:block;font-size:19px;margin:14px 0 12px}.addr{display:block;margin-top:10px;color:inherit;font-size:14px}.pill{display:inline-flex;align-items:center;gap:8px;border:1px solid var(--main);border-radius:30px;padding:6px 14px;margin:4px;color:var(--main);text-decoration:none;font-size:17px}" +
      "@media(max-width:640px){.types{gap:12px}.g2{grid-template-columns:1fr}.st{font-size:14px}.ty{flex-basis:calc((100% - 12px) / 2);min-height:130px;font-size:15px;padding:16px 8px}.day span{font-size:15px}.tm{padding:8px 22px}}";
  }

  function onlyType() { return S.cfg && S.cfg.types && S.cfg.types.length === 1 ? S.cfg.types[0] : null; }

  function render() {
    var c = S.cfg, cl = c.clinic || {}, main = (c.colors && c.colors.main) || "#1f3a68";
    if (S.step === 0 && !S.type && onlyType()) {   // one appointment type only: nothing to choose, show its times
      S.type = onlyType();
      S.date = null; S.time = null; S.days = null; S.error = ""; S.notice = ""; S.ver = null; S.loading = true; S.monthOpen = false;
      var one = S.type;
      setTimeout(function () { if (PRE[one.id] && !S.list.length) PRE[one.id].then(function (j) { if (S.type === one) shown(j); }, function () { load(); }); else load(); }, 0);
    }
    var h = '<style>' + css(main) + '</style><div class="w">';
    h += '<div class="logo">' + (cl.logo ? '<img src="' + esc(cl.logo) + '" alt="' + esc(cl.name || "") + '">' : esc(cl.name || "Book an appointment")) + '</div>';
    if (c.title) h += '<div style="text-align:center;font-size:20px;font-weight:600;color:' + esc(main) + ';margin:-4px 0 14px">' + esc(c.title) + '</div>';
    if (S.step < 3) {
      var names = ["Appointment", "Patient Info", "Review"];
      h += '<div class="steps"><div class="trk"><b style="width:' + (S.step * 50) + '%"></b></div>' + names.map(function (n, i) {
        return '<div class="st ' + (i === S.step ? "on" : i < S.step ? "past" : "") + '"><i></i>' + n + '</div>';
      }).join("") + '</div>';
    }
    h += S.step === 0 ? stepType() : S.step === 1 ? stepInfo() : S.step === 2 ? stepReview() : stepDone();
    h += '<div class="help">If you have any questions or can\'t find an appointment that works for you, please contact us.' +
      (cl.name ? '<b>' + esc(cl.name) + '</b>' : '<b></b>') +
      (cl.phone ? '<a class="pill" href="tel:' + esc(cl.phone.replace(/[^\d+]/g, "")) + '">' + esc(cl.phone) + '</a>' : '') +
      (cl.email ? '<a class="pill" href="mailto:' + esc(cl.email) + '">' + esc(cl.email) + '</a>' : '') +
      (cl.address ? '<a class="addr" target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query=' +
        encodeURIComponent(cl.address) + '">' + esc(cl.address) + '</a>' : '') + '</div></div>';   // the clinic's location, in the help box
    root.innerHTML = h;
    wire();
  }

  function stepType() {
    var one = onlyType(), h;
    if (one) {   // a single type: just say what is booked, no buttons to pick
      h = '<div class="card"><div class="q">' + icon(one.icon, 28) + ' ' + esc(one.name) + ' <small>(' + one.minutes + ' mins)</small></div>';
    } else {
      h = '<div class="card"><div class="q">What type of appointment would you like to book?</div><div class="types">' +
        S.cfg.types.map(function (t) {
          return '<button class="ty' + (S.type && S.type.id === t.id ? " on" : "") + '" data-type="' + esc(t.id) + '" aria-pressed="' + !!(S.type && S.type.id === t.id) + '">' +
            icon(t.icon, 34) + '<span>' + esc(t.name) + '</span><small>(' + t.minutes + ' mins)</small></button>';
        }).join("") + '</div>';
    }
    if (S.type) {
      h += (one ? '' : '<hr>') + '<h3>Available Appointments</h3>';
      if (S.loading) h += '<p class="hint" style="text-align:center">Loading available times…</p>';
      else if (S.error) h += '<div class="err" role="alert">' + esc(S.error) + '</div>';
      else if (S.notice) h += '<div class="err" role="status">' + esc(S.notice) + '</div>' + calendar();
      else h += calendar();
    }
    h += '</div><div class="nav">' + (S.list.length ? '<button class="btn alt" data-act="backrev">Back to review</button>' : '') +
      '<button class="btn" data-act="next0"' + (S.time ? "" : " disabled") + '>Next Step</button></div>';
    return h;
  }

  function dayBtn(s, today) {
    var d = parse(s), ok = has(s);
    return '<button class="day' + (ok ? " ok" : " no") + (S.date === s ? " on" : "") + (s === today ? " today" : "") + '" data-day="' + s + '"' + (ok ? "" : " disabled") +
      ' aria-label="' + longDate(s) + (ok ? "" : ", no times") + '"><span>' + DAYS[d.getDay()] + '</span><span>' + d.getDate() + '</span></button>';
  }

  function rangeLabel(a, b) {   // "Nov 22 – 28, 2026", "Nov 29 – Dec 5, 2026", "Dec 27, 2026 – Jan 2, 2027"
    var ma = MONTHS[a.getMonth()].slice(0, 3), mb = MONTHS[b.getMonth()].slice(0, 3);
    if (a.getFullYear() !== b.getFullYear()) return ma + " " + a.getDate() + ", " + a.getFullYear() + " \u2013 " + mb + " " + b.getDate() + ", " + b.getFullYear();
    return ma + " " + a.getDate() + " \u2013 " + (a.getMonth() === b.getMonth() ? "" : mb + " ") + b.getDate() + ", " + b.getFullYear();
  }
  function nextAvail(after) { return Object.keys(S.days || {}).sort().filter(function (s) { return s > after && has(s); })[0]; }

  function timesHtml(list) {   // grouped: Morning (before 12), Afternoon (12 to 5 pm), Evening
    var g = [["Morning", []], ["Afternoon", []], ["Evening", []]];
    list.forEach(function (t) { var hr = +t.split(":")[0]; g[hr < 12 ? 0 : hr < 17 ? 1 : 2][1].push(t); });
    return g.filter(function (x) { return x[1].length; }).map(function (x) {
      return '<div class="grp">' + x[0] + '</div><div class="times">' + x[1].map(function (t) {
        return '<button class="tm' + (S.time === t ? " on" : "") + '" data-time="' + t + '" aria-pressed="' + (S.time === t) + '">' + t12(t) + '</button>';
      }).join("") + '</div>';
    }).join("");
  }

  function calendar() {
    var keys = Object.keys(S.days || {}).sort();
    if (!keys.some(has)) return '<p class="none" style="text-align:center">There are no online times for this appointment right now. Please contact us and we\'ll find one for you.</p>';
    var today = keys[0], ws = S.weekStart, h = "";
    if (S.monthOpen) h += monthGrid(today);   // the month REPLACES the week strip
    else {
      h += '<div class="wkh"><button class="arr" data-act="prevw" aria-label="Previous week"' + (iso(ws) <= iso(sundayOf(parse(today))) ? " disabled" : "") + '>&#8249;</button>' +
        '<b>' + rangeLabel(ws, addDays(ws, 6)) + '</b><button class="arr" data-act="nextw" aria-label="Next week"' + (iso(addDays(ws, 7)) > lastDay() ? " disabled" : "") + '>&#8250;</button></div><div class="strip">';
      for (var i = 0; i < 7; i++) { var s = iso(addDays(ws, i)); h += S.days[s] ? dayBtn(s, today) : '<button class="day no" disabled><span>' + DAYS[i] + '</span><span>' + addDays(ws, i).getDate() + '</span></button>'; }
      h += '</div>';
    }
    var nx = nextAvail(S.date || iso(addDays(ws, -1)));
    h += '<div class="tools"><button class="lnk" data-act="month" aria-expanded="' + S.monthOpen + '">' + (S.monthOpen ? "Week view" : "Month view") + '</button>' +
      (nx ? '<button class="lnk" data-act="nexta">Next available &#8594;</button>' : '') + '</div>';
    if (S.date) h += '<div class="dl">' + longDate(S.date) + '</div>' + timesHtml(S.days[S.date]);
    else h += '<p class="hint" style="text-align:center">Choose a day to see the times.</p>';
    return h;
  }

  function monthGrid(today) {
    var m = S.month, first = new Date(m.getFullYear(), m.getMonth(), 1), h = '<div class="mon"><div class="strip"><button class="arr" data-act="prevm" aria-label="Previous month"' +
      (iso(first) <= iso(new Date(parse(today).getFullYear(), parse(today).getMonth(), 1)) ? " disabled" : "") + '>&#8249;</button><b>' + MONTHS[m.getMonth()] + ' ' + m.getFullYear() + '</b><button class="arr" data-act="nextm" aria-label="Next month"' +
      (iso(new Date(m.getFullYear(), m.getMonth() + 1, 1)) > lastDay() ? " disabled" : "") + '>&#8250;</button></div><div class="grid">';
    DAYS.forEach(function (d) { h += '<div class="h">' + d + '</div>'; });
    for (var i = 0; i < first.getDay(); i++) h += '<div></div>';
    var n = new Date(m.getFullYear(), m.getMonth() + 1, 0).getDate();
    for (var d = 1; d <= n; d++) {
      var s = iso(new Date(m.getFullYear(), m.getMonth(), d)), ok = has(s);
      h += '<button class="day' + (ok ? " ok" : " no") + (S.date === s ? " on" : "") + '" data-day="' + s + '"' + (ok ? "" : " disabled") + '><span>' + d + '</span></button>';
    }
    return h + '</div></div>';
  }

  function field(id, label, type, extra) {
    return '<div class="fld' + (extra && extra.full ? " full" : "") + '"><label for="' + id + '">' + label + ' <span class="rq">*</span></label><input id="' + id + '" name="' + id + '" type="' + type + '" value="' + esc(S.f[id]) + '"' + ((extra && extra.attrs) || "") + '></div>';
  }

  function track(cl) {   // GHL's External Tracking (the clinic's tracking ID): loaded once, unless the site has it
    var id = String((cl && cl.tracking_id) || "");
    if (!/^tk_[A-Za-z0-9]{8,64}$/.test(id) || track.done || document.querySelector('script[data-tracking-id]')) return;
    track.done = true;
    var sc = document.createElement("script");
    sc.src = "https://link.msgsndr.com/js/external-tracking.js";
    sc.setAttribute("data-tracking-id", id);
    document.body.appendChild(sc);
  }

  function ghlMirror(f) {   // GHL's tracker can't see inside this shadow DOM: hand it an off-screen copy of the contact
    if (!(window._lcTracking && window._lcTracking.tracker) && !document.querySelector('script[data-tracking-id]')) return false;
    ghlMirror.n = (ghlMirror.n || 0) + 1;   // only name, phone and email: never birth date, gender or notes
    var fm = document.createElement("form");
    fm.id = formName();
    fm.setAttribute("name", formName());
    fm.setAttribute("aria-hidden", "true");
    fm.style.cssText = "position:fixed;left:-10000px;top:0;width:1px;height:1px;overflow:hidden";
    [["first_name", "First name"], ["last_name", "Last name"], ["phone", "Phone"], ["email", "Email"]].forEach(function (p) {
      var lb = document.createElement("label"), inp = document.createElement("input");
      inp.type = p[0] === "email" ? "email" : p[0] === "phone" ? "tel" : "text"; inp.name = p[0]; inp.id = "lc-" + p[0] + "-" + ghlMirror.n; inp.value = String(f[p[0]] || "");
      inp.tabIndex = -1; lb.htmlFor = inp.id; lb.textContent = p[1];
      fm.appendChild(lb); fm.appendChild(inp);
    });
    var b = document.createElement("button");
    b.type = "submit"; b.tabIndex = -1;
    fm.appendChild(b);
    fm.addEventListener("submit", function (e) { e.preventDefault(); });   // never leaves the page
    document.body.appendChild(fm);
    setTimeout(function () {   // after GHL's watcher has seen the new form
      try { if (fm.requestSubmit) fm.requestSubmit(); else fm.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); } catch (e) {}
      setTimeout(function () { fm.remove(); }, 2000);
    }, 0);
    return true;
  }

  function formName() {   // the name GHL files the patient details under ("external form: <name>")
    var c = S.cfg || {};
    return "Online booking" + (c.title ? " - " + c.title : "");
  }

  function stepInfo() {
    var f = S.f;
    return '<form class="card" novalidate data-form name="' + esc(formName()) + '"><div class="q">Patient Information</div><div class="g2">' +
      field("first_name", "First name", "text", { attrs: ' autocomplete="given-name"' }) +
      field("last_name", "Last name", "text", { attrs: ' autocomplete="family-name"' }) +
      field("birth_date", "Birth Date", "date", { attrs: ' autocomplete="bday" min="' + iso(new Date(new Date().getFullYear() - 120, new Date().getMonth(), new Date().getDate())) + '" max="' + iso(addDays(new Date(), -1)) + '"' }) +
      field("phone", "Cell", "tel", { attrs: ' autocomplete="tel" inputmode="tel" maxlength="20" placeholder="1 (416) 555-0123"' }) +
      field("email", "Email", "email", { full: true, attrs: ' autocomplete="email"' }) +
      '<div class="fld full"><div class="lb rr" id="gnl">Gender: <span class="rq">*</span>' +
      '<span class="rad" role="radiogroup" aria-labelledby="gnl"><label><input type="radio" name="gender" value="Male"' + (f.gender === "Male" ? " checked" : "") + '> Male</label>' +
      '<label><input type="radio" name="gender" value="Female"' + (f.gender === "Female" ? " checked" : "") + '> Female</label></span></div></div>' +
      '<div class="fld full"><label for="notes">Notes</label><textarea id="notes" name="notes" maxlength="800" placeholder="Anything you would like us to know?">' + esc(f.notes) + '</textarea></div>' +
      '<div class="hp" aria-hidden="true"><label>Website <input type="text" name="website" tabindex="-1" autocomplete="off"></label></div></div>' +
      (S.error ? '<div class="err" role="alert">' + esc(S.error) + '</div>' : '') +
      '<div class="nav"><button type="button" class="btn alt" data-act="back1">Previous</button><button type="submit" class="btn">Next Step</button></div></form>';
  }

  function apCard(p, i, many, res) {
    var prov = S.cfg.provider || "", bad = res && !res.ok;
    return '<div class="ap' + (bad ? " bad" : "") + '"><div class="apn">' + esc(res ? res.name : (p.f.first_name + " " + p.f.last_name).trim()) + '</div><div class="apb">' +
      '<div class="apt" title="' + esc(res ? res.type : p.type.name) + '">' + esc(res ? res.type : p.type.name) + '</div>' +
      (bad ? '<div class="apx">' + esc(res.error || "Not booked. Please call us.") + '</div>' :
        '<div class="apd">' + (res ? esc(res.when).replace(/\b([A-Z][a-z]{2})[a-z]+\b/g, "$1").replace(" at ", "<br>") : esc(shortDate(p.date)) + '<br>' + t12(p.time)) + '</div>') +
      (prov && !bad ? '<div class="apw">with ' + esc(prov) + '</div>' : '') +
      '</div>' + (!res ? '<button type="button" class="x" data-rm="' + i + '" aria-label="Remove this appointment" title="Remove this appointment">\u00d7</button>' : '') + '</div>';
  }

  function stepReview() {
    var all = people();
    return '<div class="card"><div class="q">Appointment Review</div>' +
      '<div class="note">Please take a moment to review the details below, and click \'Reserve Appointment\' when you\'re ready. If any adjustments are needed for your appointment time, our team will contact you shortly.</div>' +
      '<div class="sec"><span></span><b><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/><circle cx="16" cy="16" r="1"/></svg> Appointment(s)</b><span></span></div>' +
      '<div class="aps">' + all.map(function (p, i) { return apCard(p, i, all.length > 1); }).join("") + '</div>' +
      (all.length < MAX_PATIENTS ? '<div class="addp"><button type="button" class="btn alt" data-act="addp"><span aria-hidden="true">+</span> Add Another Patient</button></div>' : '') +
      (S.error ? '<div class="err" role="alert">' + esc(S.error) + '</div>' : '') + '</div>' +
      '<div class="nav"><button class="btn alt" data-act="back2">Previous</button><button class="btn" data-act="book"' + (S.busy ? " disabled" : "") + '>' + (S.busy ? "Reserving…" : "Reserve Appointment") + '</button></div>';
  }

  function shortDate(d) { var x = parse(d); return ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][x.getDay()] + ", " + MONTHS[x.getMonth()].slice(0, 3) + " " + x.getDate() + ", " + x.getFullYear(); }

  function stepDone() {
    var rows = S.done.items, okN = rows.filter(function (r) { return r.ok; }).length, all = okN === rows.length;
    return '<div class="card ok" role="status"><div class="ck"><svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg></div>' +
      '<h2>' + (all ? (okN > 1 ? "Your appointments are booked!" : "You\'re booked!") : "Some appointments need attention") + '</h2>' +
      '<div class="aps">' + rows.map(function (r) { return apCard(null, 0, false, r); }).join("") + '</div>' +
      '<p class="hint">' + (all ? "We\'ve saved " + (okN > 1 ? "your appointments" : "your appointment") + ". You\'ll get a confirmation by email or text." : "The ones marked in red were not booked. Please call us and we\'ll sort it out.") + '</p></div>';
  }

  /* ── events ── */
  function $(sel) { return root.querySelector(sel); }
  function wire() {
    root.querySelectorAll("[data-type]").forEach(function (b) { b.onclick = function () { pickType(b.getAttribute("data-type")); }; });
    root.querySelectorAll("[data-day]").forEach(function (b) { b.onclick = function () { S.date = b.getAttribute("data-day"); S.time = null; S.weekStart = sundayOf(parse(S.date)); S.month = parse(S.date); render(); }; });
    root.querySelectorAll("[data-time]").forEach(function (b) { b.onclick = function () { S.time = b.getAttribute("data-time"); render(); }; });
    root.querySelectorAll("[data-act]").forEach(function (b) { b.onclick = function () { act(b.getAttribute("data-act")); }; });
    root.querySelectorAll("[data-rm]").forEach(function (b) {
      b.onclick = function () {
        var all = people();
        all.splice(+b.getAttribute("data-rm"), 1);
        if (all.length) { restore(all.pop()); S.list = all; }
        else {   // the only appointment was removed: start over
          S.list = []; S.type = null; S.date = null; S.time = null; S.days = null; S.error = ""; S.monthOpen = false; S.f = blankF(); S.step = 0;
        }
        render();
      };
    });
    var form = $("[data-form]");
    if (form) {
      form.addEventListener("input", function (e) {
        if (e.target.name === "phone") {   // never more than 11 digits
          var dg = e.target.value.replace(/\D/g, "");
          if (dg.length > 11) { var keep = 0, out = ""; for (var i = 0; i < e.target.value.length && keep < 11; i++) { var ch = e.target.value.charAt(i); out += ch; if (/\d/.test(ch)) keep++; } e.target.value = out; }
        }
        if (e.target.name in S.f) S.f[e.target.name] = e.target.value;
      });
      form.addEventListener("change", function (e) { if (e.target.name === "gender") S.f[e.target.name] = e.target.value; });
      form.onsubmit = function (e) { e.preventDefault(); S.hp = (form.querySelector('[name="website"]') || {}).value || ""; var m = check(); S.error = m; if (m) { render(); return; } S.step = 2; ghlMirror(S.f); render(); };
    }
  }

  /* The only rule: 10 digits (spaces, dashes, brackets and a leading +1 are ignored). */
  function phoneDigits(v) { return String(v || "").replace(/\D/g, ""); }
  function phoneProblem(v) { return phoneDigits(v).length === 11 ? "" : "Please enter exactly 11 digits for the cell phone number, e.g. 1 (416) 555-0123."; }
  function fmtPhone(v) { var d = phoneDigits(v); return d.charAt(0) + " (" + d.slice(1, 4) + ") " + d.slice(4, 7) + "-" + d.slice(7); }

  function check() {
    var f = S.f;
    if (!f.first_name.trim() || !f.last_name.trim()) return "Please enter your first and last name.";
    if (!f.birth_date) return "Please enter your birth date.";
    var bd = /^(\d{4})-(\d{2})-(\d{2})$/.exec(f.birth_date), now = new Date();
    var bdate = bd && new Date(+bd[1], +bd[2] - 1, +bd[3]);
    if (!bdate || bdate.getFullYear() !== +bd[1] || bdate.getMonth() !== +bd[2] - 1 || bdate.getDate() !== +bd[3]) return "Please enter a valid birth date.";
    if (bdate >= new Date(now.getFullYear(), now.getMonth(), now.getDate())) return "Your birth date can't be today or in the future.";
    if (bdate < new Date(now.getFullYear() - 120, now.getMonth(), now.getDate())) return "Please check your birth date: it is more than 120 years ago.";
    var pm = phoneProblem(f.phone); if (pm) return pm;
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(f.email.trim())) return "Please enter a valid email address.";
    if (!f.gender) return "Please select your gender.";
    return "";
  }

  function act(a) {
    if (a === "prevw") S.weekStart = addDays(S.weekStart, -7);
    else if (a === "nextw") S.weekStart = addDays(S.weekStart, 7);
    else if (a === "month") { S.monthOpen = !S.monthOpen; S.month = S.date ? parse(S.date) : S.weekStart; }
    else if (a === "nexta") { var nx = nextAvail(S.date || iso(addDays(S.weekStart, -1))); if (nx) { S.date = nx; S.time = null; S.weekStart = sundayOf(parse(nx)); S.month = parse(nx); } }
    else if (a === "prevm") S.month = new Date(S.month.getFullYear(), S.month.getMonth() - 1, 1);
    else if (a === "nextm") S.month = new Date(S.month.getFullYear(), S.month.getMonth() + 1, 1);
    else if (a === "next0" && S.time) { S.step = 1; S.error = ""; }
    else if (a === "back1") { S.step = 0; S.error = ""; }
    else if (a === "back2") { S.step = 1; S.error = ""; }
    else if (a === "book") return book();
    else if (a === "addp") {
      var prev = snap(); S.list.push(prev);
      S.type = null; S.date = null; S.time = null; S.days = null; S.error = ""; S.monthOpen = false;
      S.f = Object.assign(blankF(), { phone: prev.f.phone, email: prev.f.email });   // a family usually shares these
      S.step = 0;
    }
    else if (a === "backrev") { restore(S.list.pop()); S.step = 2; S.error = ""; }
    render();
    if (a === "next0" || a === "back1" || a === "back2" || a === "addp" || a === "backrev") host.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function pickType(id) {
    S.type = S.cfg.types.filter(function (t) { return t.id === id; })[0];
    S.date = null; S.time = null; S.days = null; S.error = ""; S.notice = ""; S.ver = null; S.loading = true; S.monthOpen = false;
    if (S.list.length || !PRE[id]) { render(); load(); return; }   // another patient's times are held: ask fresh
    var type = S.type;
    PRE[id].then(function (j) { if (S.type === type) shown(j); }, function () { if (S.type === type) load(); });
    setTimeout(function () { if (S.type === type && S.loading) render(); }, 0);   // "Loading…" only if still waiting
  }

  /* Pre-load: as soon as the form opens, every appointment type's times are asked for in the background, so picking
     a type shows them at once. The live check below (tick) still swaps in newer times within a few seconds. */
  var PRE = {};
  function times(type, hold) {
    return fetch(API + "/availability?type=" + encodeURIComponent(type.id) + (hold ? "&hold=" + encodeURIComponent(hold) : "") +
      (FORM ? "&form=" + encodeURIComponent(FORM) : ""))
      .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || "Couldn't load times."); return j; }); });
  }
  function preload() {
    (S.cfg.types || []).forEach(function (t) { PRE[t.id] = times(t, ""); PRE[t.id].catch(function () { delete PRE[t.id]; }); });
  }
  function shown(j) {   // a fresh list of times for the chosen type: on screen, first bookable day chosen
    S.ver = j.version; S.days = j.days; S.loading = false; S.error = ""; S.notice = "";
    var first = Object.keys(j.days).sort().filter(has)[0];
    if (first) { S.date = first; S.weekStart = sundayOf(parse(first)); S.month = parse(first); }
    else { S.weekStart = sundayOf(parse(firstDay())); S.month = parse(firstDay()); }
    render();
  }

  function load(silent) {
    var type = S.type;
    var hold = S.list.map(function (p) { return p.date + " " + p.time + "|" + p.type.minutes; }).join(";");
    var got = times(type, hold);
    if (!hold) PRE[type.id] = got;   // the newest list is the one a later pick uses
    return got
      .then(function (j) {
        if (S.type !== type) return;
        S.ver = j.version;
        if (silent) {   // a quiet refresh: keep the patient's day, drop their time only if it was just taken
          if (JSON.stringify(S.days) === JSON.stringify(j.days)) return;
          S.days = j.days;
          if (S.time && (S.days[S.date] || []).indexOf(S.time) < 0) { S.time = null; S.notice = "That time was just taken. Please pick another one."; }
          render(); return;
        }
        shown(j);
      })
      .catch(function (e) { if (silent) return; S.loading = false; S.error = e.message || "Couldn't load times. Please try again."; render(); });
  }

  /* Instant updates: the server bumps a number whenever Open Dental or the GHL calendar changes. While the times
     are on screen we check that number every few seconds (a tiny request) and reload the times when it moves. */
  function tick() {
    if (document.hidden || S.step !== 0 || !S.type || S.loading || S.ver == null) return;
    fetch(API + "/version", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (j) { if (j && j.v != null && j.v !== S.ver && S.step === 0 && !S.loading) load(true); })
      .catch(function () {});
  }
  setInterval(tick, 3000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) tick(); });

  function book() {
    if (S.busy) return;
    S.busy = true; S.error = ""; render();
    var all = people();
    var body = { website: S.hp || "", form: FORM, appointments: all.map(function (p) {
      return Object.assign({ type: p.type.id, date: p.date, time: p.time }, p.f, { phone: "+" + phoneDigits(p.f.phone) });
    }) };
    fetch(API + "/book_many", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        S.busy = false;
        if (x.ok && x.j.appointments) {
          S.done = { items: x.j.appointments }; S.step = 3; S.list = []; render();
          var url = S.cfg.thank_you_url; if (url) setTimeout(function () { window.location.href = url; }, 9000);
        } else if (x.ok) { S.done = { items: all.map(function (p) { return { ok: true, name: (p.f.first_name + " " + p.f.last_name).trim(), type: p.type.name, when: longDate(p.date) + " at " + t12(p.time) }; }) }; S.step = 3; S.list = []; render(); }
        else if (x.j && x.j.taken && x.j.index != null) {   // someone else got that slot: that patient picks another time
          var p = all.splice(x.j.index, 1)[0]; p.time = null; S.list = all; restore(p);
          S.step = 0; S.loading = true; S.error = ""; render(); load().then(function () { S.error = x.j.error; render(); });
        } else if (x.j && x.j.index != null) {   // a detail of one patient is wrong: send them to fix it
          var q = all.splice(x.j.index, 1)[0]; S.list = all; restore(q); S.step = 1; S.error = x.j.error; render();
        } else { S.error = (x.j && x.j.error) || "Something went wrong. Please try again."; render(); }
      })
      .catch(function () { S.busy = false; S.error = "We couldn't reach the booking service. Please try again, or call us."; render(); });
  }

  root.innerHTML = '<div style="font-family:system-ui;padding:20px;text-align:center;color:#777">Loading…</div>';
  fetch(API + "/config" + (FORM ? "?form=" + encodeURIComponent(FORM) : "")).then(function (r) { return r.json(); }).then(function (c) {
    if (c.error) { root.innerHTML = '<div style="font-family:system-ui;padding:20px;text-align:center;color:#777">' + esc(c.error) + '</div>'; return; }
    S.cfg = c; track(c.clinic || {}); preload(); render();
  })
    .catch(function () { root.innerHTML = '<div style="font-family:system-ui;padding:20px;text-align:center;color:#b42318">Online booking is unavailable right now. Please call the clinic.</div>'; });
})();
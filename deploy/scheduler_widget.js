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
    f: { existing: "", first_name: "", last_name: "", birth_date: "", phone: "", email: "", gender: "", notes: "" },
    ack: "", ackOn: false,   // (Dec 30) the service whose acknowledgement is ticked; its page is on screen (step 1, after the details)
    pv: {}   // (Dec 15) the cell number check, per number's digits: {state: sent|ok|skip, token, until, err, msg}
  };

  var MAX_PATIENTS = 6;
  var REDIRECT_SECONDS = 5;   // (Dec 10) after booking: "You'll be redirected in 5 seconds", then the thank-you page
  function blankF() { return { existing: "", first_name: "", last_name: "", birth_date: "", phone: "", email: "", gender: "", notes: "" }; }
  function snap() { return { type: S.type, date: S.date, time: S.time, f: Object.assign({}, S.f), ack: S.ack }; }
  function restore(p) { S.type = p.type; S.date = p.date; S.time = p.time; S.f = Object.assign({}, p.f); S.ack = p.ack || ""; }
  function asks(t) { var a = S.cfg && S.cfg.ack; return !!(a && t && a.types.indexOf(t.id) >= 0); }   // this service has something to confirm
  function acked() { return !!S.type && S.ack === S.type.id; }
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

  function css(main) {   // Dec 2 redesign: the clinic's colour is the one brand colour; system font (nothing to load)
    return [
      ":host{display:block;--main:" + main + ";--main-d:color-mix(in srgb,var(--main) 82%,#000);--tint:color-mix(in srgb,var(--main) 7%,#fff);",
      "--tint2:color-mix(in srgb,var(--main) 14%,#fff);--ink:#18202b;--mut:#667085;--line:#e4e8ee;--wash:#f5f7fa;--ok:#1e7f5c}",
      "*{box-sizing:border-box}",
      ".w{font-family:'Segoe UI',system-ui,-apple-system,Roboto,'Helvetica Neue',Arial,sans-serif;color:var(--ink);max-width:760px;margin:0 auto;",
      "background:#fff;border-radius:20px;box-shadow:0 1px 2px rgba(16,24,40,.06),0 12px 32px rgba(16,24,40,.08);font-size:15px;line-height:1.45;",
      "-webkit-font-smoothing:antialiased;position:relative}",
      "button{font:inherit;cursor:pointer}button:focus-visible,input:focus-visible,textarea:focus-visible,a:focus-visible{outline:2px solid var(--main);outline-offset:2px}",
      /* Dec 8, the combined design: the clinic's name large and centred, its round logo, its address and phone on one line */
      ".head{text-align:center;padding:calc(var(--lg) + 34px) 28px 16px;border-bottom:1px solid var(--line)}",
      /* Dec 13: the round logo stays at the top of the form, in the centre, and scrolls away with the page */
      ".lgw{display:flex;justify-content:center;height:0;position:relative;z-index:40}",
      ".logo{margin-top:24px;width:var(--lg);height:var(--lg);flex:none;border-radius:50%;border:3px solid var(--main);background:#fff;padding:8px;box-sizing:border-box;overflow:hidden;display:grid;place-items:center;color:var(--main)}",
      ".logo img{width:100%;height:100%;display:block;object-fit:contain}",
      ".head h1{margin:0;font-size:28px;line-height:1.2;font-weight:700;color:var(--main);letter-spacing:-.01em}",
      ".meta{margin:6px 0 0;font-size:13.5px;color:var(--mut)}.meta a{color:inherit;text-decoration:none}.meta a:hover{color:var(--main);text-decoration:underline}.meta a.ph{color:var(--main);font-weight:600}",
      ".meta .dot{margin:0 6px;color:#c5ccd6}",
      ".fname{margin:10px 0 0;font-size:19px;color:var(--main)}",
      /* steps */
      ".steps{display:grid;grid-template-columns:repeat(3,1fr);position:relative;max-width:600px;margin:0 auto;padding:22px 0 6px}",
      ".trk{position:absolute;left:16.66%;right:16.66%;top:29px;height:4px;border-radius:4px;background:var(--wash);overflow:hidden}",
      ".trk b{display:block;height:100%;background:var(--main);border-radius:4px;transition:width .5s cubic-bezier(.2,.8,.2,1)}",
      ".st{position:relative;z-index:1;text-align:center;font-size:14.5px;color:var(--mut);font-weight:500}",
      ".st em{display:block;width:18px;height:18px;margin:0 auto 12px;border-radius:50%;background:#fff;border:2px solid #d5dae3;transition:all .3s}",
      ".st.on{color:var(--main);font-weight:700}.st.on em,.st.past em{background:var(--main);border-color:var(--main)}",
      ".steps.four{grid-template-columns:repeat(4,1fr)}.steps.four .trk{left:12.5%;right:12.5%}",
      ".body{padding:18px 28px 8px}",
      ".box{border:1px solid var(--line);border-radius:18px;padding:22px 22px 26px}",
      ".svh{text-align:center;font-size:18px;font-weight:700;display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap}.svh svg{color:var(--main)}",
      ".svh small{font-size:13px;font-weight:600;color:var(--mut)}.avl{text-align:center;font-weight:700;font-size:17px;margin:14px 0 18px;color:#2f3647}",
      ".q{font-weight:650;font-size:17px;margin:4px 0 16px}",
      /* the services (several: pick one) */
      ".types{display:flex;flex-wrap:wrap;justify-content:center;gap:18px}",
      ".ty{flex:0 1 calc((100% - 36px) / 3);background:#fff;border:1px solid var(--line);border-radius:16px;padding:18px 12px;color:var(--ink);text-align:center;min-height:132px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;font-size:15px;font-weight:600;transition:border-color .15s,background .15s,transform .1s}",
      ".ty svg{color:var(--main);background:var(--tint);border-radius:12px;padding:7px;box-sizing:content-box}.ty small{font-size:13px;font-weight:500;color:var(--mut)}",
      ".ty:hover{border-color:var(--main);background:var(--tint)}.ty:active{transform:scale(.98)}.ty.on{border-color:var(--main);box-shadow:0 0 0 2px var(--main)}",
      /* the chosen service */
      ".svc{display:flex;align-items:center;gap:14px;padding:14px 16px;border:1px solid var(--line);border-radius:14px;background:var(--wash)}",
      ".svc .ic{width:42px;height:42px;border-radius:12px;background:#fff;border:1px solid var(--line);display:grid;place-items:center;color:var(--main);flex:none}",
      ".svc .t{flex:1;min-width:0}.svc .t b{display:block;font-size:16px;font-weight:650}.svc .t small{font-size:13px;color:var(--mut)}",
      ".lnk{background:none;border:0;color:var(--main);font-weight:600;padding:6px 2px;font-size:14px}.lnk:hover{text-decoration:underline}",
      /* days */
      ".sec{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:26px 0 12px;flex-wrap:wrap}.sec h2{font-size:15px;margin:0;font-weight:650}",
      ".wkh{display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:14px}.wkh b{font-size:18px;font-weight:500;text-align:center}",
      ".arr{width:38px;height:38px;border-radius:50%;border:1px solid var(--line);background:#fff;color:var(--ink);display:grid;place-items:center;flex:none;font-size:18px;line-height:1}",
      ".arr:hover:not(:disabled){border-color:var(--main)}.arr:disabled{opacity:.35;cursor:default}",
      ".strip{display:grid;grid-template-columns:repeat(7,1fr);gap:8px;position:relative}",
      ".pill{position:absolute;top:0;left:0;height:100%;border-radius:14px;background:var(--main);box-shadow:0 6px 16px color-mix(in srgb,var(--main) 35%,transparent);z-index:0;pointer-events:none}",
      ".pill.go{transition:transform .38s cubic-bezier(.2,.8,.2,1),width .38s}",
      ".day{position:relative;z-index:1;border:1px solid var(--line);background:#fff;border-radius:14px;padding:10px 0 11px;text-align:center;color:var(--ink);min-width:0;transition:color .25s,border-color .2s}",
      ".day small{display:block;font-size:12px;color:var(--mut);font-weight:500;transition:color .25s}.day b{display:block;font-size:19px;font-weight:650;margin-top:2px}",
      ".day i{display:block;width:5px;height:5px;border-radius:50%;background:var(--ok);margin:5px auto 0}.day.ok:hover{border-color:var(--main)}",
      ".strip .day.ok{background:var(--tint);border-color:var(--tint2);color:var(--main)}.strip .day.ok small{color:var(--main)}",
      ".day.no{background:transparent;border-color:transparent;color:#b4bcc8;cursor:default}.day.no small{color:#c5ccd6}.day.no i{background:transparent}",
      ".strip .day.on{color:#fff;border-color:transparent;background:transparent}.strip .day.on small{color:rgba(255,255,255,.75)}.strip .day.on i{background:#9fe3c6}",
      ".tools{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-top:12px;padding-bottom:16px;border-bottom:1px solid var(--line)}.tools .lnk{font-weight:700;font-size:15px}",
      ".mon .wkh{justify-content:space-between;margin-bottom:8px}.grid{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;text-align:center}.grid .h{color:var(--mut);font-size:13px;padding:4px 0}",
      ".grid .day{padding:9px 0;border-radius:10px}.grid .day span{font-size:15px}.grid .day.ok{background:var(--tint);border-color:transparent;font-weight:650;color:var(--main)}.grid .day.on{background:var(--main);color:#fff}",
      /* times */
      ".dl{font-size:22px;font-weight:500;margin:20px 0 2px;letter-spacing:-.01em}.cnt{font-size:13px;color:var(--mut);margin:0 0 4px}",
      ".grp{display:flex;align-items:center;gap:8px;font-size:14px;color:var(--mut);font-weight:500;margin:14px 0 8px}",
      ".times{display:grid;grid-template-columns:repeat(auto-fill,minmax(118px,1fr));gap:10px}",
      ".tm{font-size:14.5px;font-weight:500;padding:10px 0;border-radius:999px;border:1.5px solid var(--main);background:#fff;color:var(--ink);transition:border-color .15s,background .15s,transform .1s}",
      ".tm:hover{border-color:var(--main);background:var(--tint)}.tm:active{transform:scale(.97)}.tm.on{background:var(--main);border-color:var(--main);color:#fff;box-shadow:0 4px 12px color-mix(in srgb,var(--main) 30%,transparent)}",
      ".times.in .tm{animation:rise .42s cubic-bezier(.2,.8,.2,1) both;animation-delay:calc(var(--i) * 22ms)}",
      "@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}",
      ".none,.hint{color:var(--mut);margin:16px 0 0}.err{color:#b42318;background:#fef3f2;border-radius:10px;padding:10px 14px;margin:14px 0 0}",
      /* (Dec 15) the cell number check: Verify, the texted code, Verified */
      ".pv{margin-top:8px;display:flex;flex-direction:column;align-items:flex-start;gap:6px}.pv-note{margin:0;font-size:13px;color:var(--mut)}",
      ".pv-btn{font:inherit;font-size:14px;font-weight:600;padding:7px 16px;border-radius:999px;border:1px solid var(--main);background:#fff;color:var(--main);cursor:pointer;flex:none}.pv-btn:hover{background:var(--tint)}.pv-btn:disabled{opacity:.6;cursor:default}",
      ".pv-row{display:flex;gap:8px;width:100%}.pv-row input{flex:1;min-width:0;font-variant-numeric:tabular-nums}.pv-row input:not(:placeholder-shown){letter-spacing:.25em}",
      ".pv-ok{display:inline-flex;align-items:center;gap:6px;color:var(--ok);background:color-mix(in srgb,var(--ok) 10%,#fff);border-radius:999px;padding:5px 12px;font-size:13px;font-weight:650}.pv-ok svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2.6;stroke-linecap:round;stroke-linejoin:round}",
      ".pv-err{margin:0;font-size:13px;color:#b42318}.pv-link{font:inherit;font-size:13px;background:none;border:0;padding:0;color:var(--main);text-decoration:underline;cursor:pointer}.pv-link:disabled{color:var(--mut);text-decoration:none;cursor:default}",
      /* (Dec 15) the field to fix: red border, its message right under it */
      ".fld.bad input{border-color:#d92d20}.fld.bad input:focus{box-shadow:0 0 0 3px #fee4e2}.fld.bad .seg label,.fld.bad .rad label{border-color:#d92d20}.fld .err{margin:8px 0 0;padding:8px 12px;font-size:14px}",
      /* the bar at the bottom */
      ".bar{z-index:20;display:flex;align-items:center;gap:12px;padding:16px 28px;margin-top:22px;border-top:1px solid var(--line);background:rgba(255,255,255,.95);border-radius:0 0 20px 20px}",
      ".stand .bar{position:sticky;bottom:0;backdrop-filter:blur(8px)}",
      ".sum{flex:1;font-size:13.5px;color:var(--mut);min-width:0}.sum b{display:block;color:var(--ink);font-size:15px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}",
      ".btn{font-size:15px;font-weight:650;padding:12px 28px;border-radius:999px;border:1px solid var(--main);background:var(--main);color:#fff;display:inline-flex;align-items:center;gap:8px;transition:opacity .2s,transform .1s}",
      ".btn:disabled{opacity:.35;cursor:not-allowed}.btn:not(:disabled):active{transform:scale(.98)}.btn.alt{background:#fff;color:var(--ink);border-color:var(--line);font-weight:600}.btn.alt:hover{border-color:var(--main)}",
      ".btn svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2.2}.bar .sp{flex:1}",
      /* your details */
      ".g2{display:grid;grid-template-columns:1fr 1fr;gap:16px 20px}.fld label,.fld .lb{display:block;margin-bottom:6px;font-size:13.5px;font-weight:600}.fld .rq{color:#d92d20}.full{grid-column:1/-1}",
      "input[type=text],input[type=email],input[type=tel],input[type=date],textarea{width:100%;font:inherit;color:var(--ink);border:1px solid var(--line);border-radius:10px;padding:11px 13px;background:#fff;transition:border-color .15s,box-shadow .15s}",
      "input:focus,textarea:focus{outline:none;border-color:var(--main);box-shadow:0 0 0 3px var(--tint2)}textarea{min-height:96px;resize:vertical}",
      ".rad{display:flex;gap:10px}.rad label{display:flex;align-items:center;gap:8px;margin:0;border:1px solid var(--line);border-radius:10px;padding:9px 14px;font-weight:500;cursor:pointer}",
      ".rad label:has(input:checked){border-color:var(--main);background:var(--tint)}.rad input{width:18px;height:18px;accent-color:var(--main);margin:0}",
      ".fld .rr{display:flex;align-items:center;flex-wrap:wrap;gap:12px;margin:0}",
      /* "Are you an existing patient?" (Dec 15): two separate buttons; the picked one fills with the form's colour */
      ".seg{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:6px}",
      ".seg label{position:relative;display:flex;align-items:center;justify-content:center;gap:7px;margin:0;padding:12px 10px;border:1px solid var(--line);border-radius:12px;background:#fff;font-weight:600;color:var(--ink);cursor:pointer;text-align:center;transition:background-color .2s ease,border-color .2s ease,color .2s ease}",
      ".seg label:hover{border-color:var(--main);color:var(--main)}.seg input{position:absolute;opacity:0;width:1px;height:1px;margin:0;pointer-events:none}",
      ".seg.on-yes label.y,.seg.on-no label.n{background:var(--main);border-color:var(--main);color:#fff;box-shadow:0 4px 12px color-mix(in srgb,var(--main) 28%,transparent)}",
      ".seg label:has(input:focus-visible){outline:2px solid var(--main);outline-offset:2px}",
      ".seg .t{position:relative}.seg .ck{position:absolute;right:calc(100% + 7px);top:50%;margin-top:-8px;width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2.6;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:24;stroke-dashoffset:24;transition:stroke-dashoffset .35s ease .12s}",
      ".seg.on-yes label.y .ck,.seg.on-no label.n .ck{stroke-dashoffset:0}",
      "@media(prefers-reduced-motion:reduce){.seg label,.seg .ck{transition:none}}",
      /* (Dec 30) something to confirm before the review */
      ".ackb{border:1px solid var(--line);border-radius:18px;padding:22px}.ackt{font-size:16.5px;line-height:1.6}.ackt p{margin:0 0 14px;overflow-wrap:anywhere}",
      ".ackc{position:relative;display:flex;align-items:flex-start;gap:14px;margin:20px -8px -8px;padding:20px 8px 8px;border-top:1px solid var(--line);font-size:16.5px;line-height:1.5;font-weight:600;cursor:pointer}",
      ".ackc input{position:absolute;opacity:0;width:1px;height:1px;margin:0;pointer-events:none}.ackc i{flex:none;width:28px;height:28px;margin-top:-1px;border-radius:50%;border:2px solid #98a2b3;background:#fff;color:#fff;display:grid;place-items:center;transition:background .15s,border-color .15s}",
      ".ackc svg{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:3;stroke-linecap:round;stroke-linejoin:round}.ackc:hover i{border-color:var(--main)}.ackc input:checked+i{background:var(--main);border-color:var(--main)}.ackc input:focus-visible+i{outline:2px solid var(--main);outline-offset:3px}",
      /* confirm */
      ".note{background:var(--wash);border:1px solid var(--line);border-radius:12px;padding:14px 16px;line-height:1.55;font-size:14px;color:var(--mut);margin-bottom:22px}",
      ".rule{display:flex;align-items:center;gap:14px;color:var(--mut);margin:6px 0 18px}.rule span{flex:1;border-top:1px solid var(--line)}.rule b{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:600}",
      ".aps{display:flex;flex-wrap:wrap;justify-content:center;gap:14px;margin-bottom:6px}",
      ".ap{position:relative;width:230px;max-width:100%;border:1px solid var(--line);border-radius:16px;overflow:hidden;text-align:center;background:#fff}",
      ".apn{background:var(--tint);padding:10px 34px;font-size:15px;font-weight:650;color:var(--main);word-break:break-word}",
      ".apb{padding:12px 12px 16px}.apt{font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--mut)}",
      ".apd{color:var(--ink);font-weight:650;font-size:18px;line-height:1.45;margin:10px 0 6px}.apw{font-size:13px;color:var(--mut)}",
      ".ap.bad .apn{background:#fbd9d5;color:#b42318}.apx{color:#b42318;font-size:13.5px;margin:12px 0 6px;line-height:1.4}",
      ".x{position:absolute;top:6px;right:8px;width:26px;height:26px;border-radius:50%;border:0;background:rgba(255,255,255,.8);color:#5b6068;font-size:19px;line-height:1;display:grid;place-items:center;padding:0}.x:hover{background:#fff;color:#b42318}",
      ".addp{text-align:center;margin:18px 0 4px}.addp .btn{font-weight:500}",
      ".hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}",
      /* booked */
      ".okb{text-align:center;padding:26px 6px 34px}.okb .ck{width:64px;height:64px;border-radius:50%;background:var(--tint);color:var(--main);display:grid;place-items:center;margin:0 auto 14px;animation:pop .5s cubic-bezier(.2,1.4,.4,1) both}",
      ".okb h2{margin:0 0 16px;font-size:21px}@keyframes pop{from{transform:scale(.4);opacity:0}to{transform:none;opacity:1}}",
      ".rdr{margin:12px 0 0;color:var(--mut)}.rdr b{color:var(--ink,#101828);font-variant-numeric:tabular-nums}",
      "@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}",
      "@media(max-width:640px){.types{gap:12px}.ty{flex-basis:calc((100% - 12px) / 2);min-height:118px;font-size:14px;padding:14px 8px}",
      ".w{border-radius:0;box-shadow:none}.head{padding:calc(var(--lg) * .8 + 30px) 16px 14px}.logo{width:calc(var(--lg) * .8);height:calc(var(--lg) * .8);margin-top:20px}.head h1{font-size:23px}.fname{font-size:17px}",
      ".steps{padding:18px 0 4px}.st{font-size:13px}.steps.four .st{font-size:12px}.ackb{padding:18px 16px}.trk{top:25px}.body{padding:14px 14px 4px}.box{padding:16px 12px 20px}.wkh b{font-size:16px}",
      ".strip{gap:4px}.strip .day{padding:8px 0 9px;border-radius:12px}.day b{font-size:17px}.pill{border-radius:12px}",
      ".times{grid-template-columns:repeat(3,1fr)}.g2{grid-template-columns:1fr}.bar{padding:12px 18px;border-radius:0}}",
      "@media(max-width:359px){.steps.four .st{font-size:10.5px}}"           // the smallest phones: four names next to each other
    ].join("");
  }

  function onlyType() { return S.cfg && S.cfg.types && S.cfg.types.length === 1 ? S.cfg.types[0] : null; }

  var SVG = {
    pin: '<svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/></svg>',
    phone: '<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/></svg>',
    mail: '<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/></svg>',
    next: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>'
  };
  var STAND = host.hasAttribute("data-standalone");   // the form's own page (and so the iframe): band and bar stay put

  function render() {
    var c = S.cfg, cl = c.clinic || {}, main = (c.colors && c.colors.main) || "#1f3a68";
    if (S.step === 0 && !S.type && onlyType()) {   // one appointment type only: nothing to choose, show its times
      S.type = onlyType();
      S.date = null; S.time = null; S.days = null; S.error = ""; S.notice = ""; S.ver = null; S.loading = true; S.monthOpen = false;
      var one = S.type;
      setTimeout(function () { if (PRE[one.id] && !S.list.length) PRE[one.id].then(function (j) { if (S.type === one) shown(j); }, function () { load(); }); else load(); }, 0);
    }
    var h = '<style>' + css(main) + '</style><div class="w' + (STAND ? " stand" : "") + '" style="--lg:104px">';   // (Dec 15) the logo: 104px for every clinic
    var logo = cl.logo ? '<img src="' + esc(cl.logo) + '" alt="' + esc(cl.name || "") + '">' : icon("tooth", 30);   // no logo: a tooth
    h += '<div class="lgw"><div class="logo">' + logo + '</div></div>';   // at the top of the form; scrolls away with the page
    var meta = [];
    if (cl.address) meta.push('<a target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(cl.address) + '">' + esc(cl.address) + '</a>');   // a map link
    if (cl.phone) meta.push('<a class="ph" href="' + 'tel:' + esc(cl.phone.replace(/[^\d+]/g, "")) + '">' + esc(cl.phone) + '</a>');
    if (cl.email) meta.push('<a href="' + 'mailto:' + esc(cl.email) + '">' + esc(cl.email) + '</a>');
    h += '<header class="head">' + (cl.name ? '<h1>' + esc(cl.name) + '</h1>' : '') +
      (meta.length ? '<p class="meta">' + meta.join('<span class="dot" aria-hidden="true">·</span>') + '</p>' : '') +
      (c.title ? '<p class="fname">' + esc(c.title) + '</p>' : '') + '</header>';
    if (S.step < 3) {
      var four = asks(S.type), at = S.step + (four && (S.ackOn || S.step === 2) ? 1 : 0);   // (Dec 30) four dots when there's something to confirm
      var names = four ? ["Appointment", "Patient info", "Acknowledgement", "Review"] : ["Appointment", "Patient info", "Review"];   // Dec 8: dots on a line, the names under them
      h += '<div class="steps' + (four ? " four" : "") + '" aria-label="Steps"><div class="trk" aria-hidden="true"><b style="width:' + (at * 100 / (names.length - 1)) + '%"></b></div>' + names.map(function (n, i) {
        return '<div class="st ' + (i === at ? "on" : i < at ? "past" : "") + '"' + (i === at ? ' aria-current="step"' : '') + '><em></em>' + n + '</div>';
      }).join("") + '</div>';
    }
    h += S.step === 0 ? stepType() : S.step === 1 ? (S.ackOn ? stepAck() : stepInfo()) : S.step === 2 ? stepReview() : stepDone();
    h += '</div>';
    root.innerHTML = h;
    wire();
  }

  function stepType() {
    var one = onlyType(), h = '<div class="body">';
    if (S.type) {   // Dec 8: one box: the service and its length (Change: pick another), then its times
      h += '<div class="box"><div class="svh">' + icon(S.type.icon, 22) + esc(S.type.name) + ' <small>(' + S.type.minutes + ' mins)</small>' +
        (one ? '' : '<button class="lnk" data-act="chg">Change</button>') + '</div><div class="avl">Available appointments</div>';
      if (S.loading) h += '<p class="hint" style="text-align:center">Loading available times…</p>';
      else if (S.error) h += '<div class="err" role="alert">' + esc(S.error) + '</div>';
      else if (S.notice) h += '<div class="err" role="status">' + esc(S.notice) + '</div>' + calendar();
      else h += calendar();
      h += '</div>';
    } else {
      h += '<div class="q">What would you like to book?</div><div class="types">' +
        S.cfg.types.map(function (t) {
          return '<button class="ty" data-type="' + esc(t.id) + '" aria-pressed="false">' + icon(t.icon, 26) + '<span>' + esc(t.name) + '</span><small>' + t.minutes + ' minutes</small></button>';
        }).join("") + '</div>';
    }
    h += '</div><div class="bar">' + (S.list.length ? '<button class="btn alt" data-act="backrev">Back to review</button>' : '') +
      '<div class="sum">' + (S.time ? esc(longDate(S.date).replace(/, \d{4}$/, "")) + ' · ' + t12(S.time) + '<b>' + esc(S.type.name) + ' · ' + S.type.minutes + ' mins</b>'
        : S.type ? 'Pick a time<b>' + esc(S.type.name) + ' · ' + S.type.minutes + ' mins</b>' : 'Step 1 of 3<b>Pick a service</b>') + '</div>' +
      '<button class="btn" data-act="next0"' + (S.time ? "" : " disabled") + '>Continue ' + SVG.next + '</button></div>';
    return h;
  }

  function dayBtn(s, today) {
    var d = parse(s), ok = has(s);
    return '<button class="day' + (ok ? " ok" : " no") + (S.date === s ? " on" : "") + (s === today ? " today" : "") + '" data-day="' + s + '"' + (ok ? "" : " disabled") +
      ' aria-label="' + longDate(s) + (ok ? "" : ", no times") + '"' + (S.date === s ? ' aria-pressed="true"' : '') + '><small>' + DAYS[d.getDay()] + '</small><b>' + d.getDate() + '</b><i></i></button>';
  }

  function rangeLabel(a, b) {   // "Nov 22 – 28, 2026", "Nov 29 – Dec 5, 2026", "Dec 27, 2026 – Jan 2, 2027"
    var ma = MONTHS[a.getMonth()].slice(0, 3), mb = MONTHS[b.getMonth()].slice(0, 3);
    if (a.getFullYear() !== b.getFullYear()) return ma + " " + a.getDate() + ", " + a.getFullYear() + " \u2013 " + mb + " " + b.getDate() + ", " + b.getFullYear();
    return ma + " " + a.getDate() + " \u2013 " + (a.getMonth() === b.getMonth() ? "" : mb + " ") + b.getDate() + ", " + b.getFullYear();
  }
  function nextAvail(after) { return Object.keys(S.days || {}).sort().filter(function (s) { return s > after && has(s); })[0]; }

  function timesHtml(list) {   // grouped: Morning (before 12), Afternoon (12 to 5 pm), Evening; they cascade in when the day changes
    var g = [["Morning", []], ["Afternoon", []], ["Evening", []]], n = 0, cls = S.anim ? "times in" : "times";
    list.forEach(function (t) { var hr = +t.split(":")[0]; g[hr < 12 ? 0 : hr < 17 ? 1 : 2][1].push(t); });
    return g.filter(function (x) { return x[1].length; }).map(function (x) {
      return '<div class="grp">' + x[0] + '</div><div class="' + cls + '">' + x[1].map(function (t) {
        return '<button class="tm' + (S.time === t ? " on" : "") + '" style="--i:' + (n++) + '" data-time="' + t + '" aria-pressed="' + (S.time === t) + '">' + t12(t) + '</button>';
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
        '<b>' + rangeLabel(ws, addDays(ws, 6)) + '</b><button class="arr" data-act="nextw" aria-label="Next week"' + (iso(addDays(ws, 7)) > lastDay() ? " disabled" : "") + '>&#8250;</button></div>' +
        '<div class="strip"><span class="pill" aria-hidden="true"></span>';
      for (var i = 0; i < 7; i++) { var s = iso(addDays(ws, i)); h += S.days[s] ? dayBtn(s, today) : '<button class="day no" disabled><small>' + DAYS[i] + '</small><b>' + addDays(ws, i).getDate() + '</b><i></i></button>'; }
      h += '</div>';
    }
    var nx = nextAvail(S.date || iso(addDays(ws, -1)));
    h += '<div class="tools"><button class="lnk" data-act="month" aria-expanded="' + S.monthOpen + '">' + (S.monthOpen ? "Week view" : "Month view") + '</button>' +
      (nx ? '<button class="lnk" data-act="nexta">Next available &rarr;</button>' : '') + '</div>';
    if (S.date) {
      h += '<div class="dl">' + longDate(S.date) + '</div>' + timesHtml(S.days[S.date]);
    } else h += '<p class="hint" style="text-align:center">Choose a day to see the times.</p>';
    return h;
  }

  function monthGrid(today) {
    var m = S.month, first = new Date(m.getFullYear(), m.getMonth(), 1), h = '<div class="mon"><div class="wkh"><button class="arr" data-act="prevm" aria-label="Previous month"' +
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

  function fieldErr(id) {   // (Dec 15) the message under the field it's about
    return S.error && S.errField === id ? '<div class="err" role="alert" id="err-' + id + '">' + esc(S.error) + '</div>' : '';
  }
  function badCls(id) { return S.error && S.errField === id ? " bad" : ""; }
  function field(id, label, type, extra) {
    var b = badCls(id);
    return '<div class="fld' + (extra && extra.full ? " full" : "") + b + '"><label for="' + id + '">' + label + ' <span class="rq">*</span></label><input id="' + id + '" name="' + id + '" type="' + type + '" value="' + esc(S.f[id]) + '"' + ((extra && extra.attrs) || "") +
      (b ? ' aria-invalid="true" aria-describedby="err-' + id + '"' : '') + '>' + fieldErr(id) + ((extra && extra.after) || "") + '</div>';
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

  function ghlMirror(f, also, belongs) {   // GHL's tracker can't see inside this shadow DOM: hand it an off-screen copy of the contact
    if (!(window._lcTracking && window._lcTracking.tracker) && !document.querySelector('script[data-tracking-id]')) return false;
    var key = ["first_name", "last_name", "phone", "email"].map(function (k) { return String(f[k] || "").trim().toLowerCase(); }).join("|");
    ghlMirror.sent = ghlMirror.sent || {};
    if (ghlMirror.sent[key]) return true;   // (Dec 10) the same details once (e.g. Reserve pressed again after an error)
    ghlMirror.sent[key] = 1;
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
    [["also_booked", "Also booked", also && also.length ? also.join(", ") : ""],   // (Dec 12) the family booked
     ["shared_details", "Shared details", belongs || ""]].forEach(function (x) {     // with them; whose the details are
      if (!x[2]) return;
      var al = document.createElement("label"), ai = document.createElement("input");
      ai.type = "text"; ai.name = x[0]; ai.id = "lc-" + x[0] + "-" + ghlMirror.n; ai.tabIndex = -1;
      ai.value = x[2]; al.htmlFor = ai.id; al.textContent = x[1];
      fm.appendChild(al); fm.appendChild(ai);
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
    var opt = function (v, c, t) {
      return '<label class="' + c + '"><input type="radio" name="existing" value="' + v + '"' + (f.existing === v ? " checked" : "") + '>' +
        '<span class="t"><svg class="ck" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>' + t + '</span></label>';
    };
    return '<form class="card" novalidate data-form name="' + esc(formName()) + '"><div class="body"><div class="q">Your details</div><div class="g2">' +
      '<div class="fld full' + badCls("existing") + '"><div class="lb" id="exl">Are you an existing patient? <span class="rq">*</span></div>' +
      '<div class="seg' + (f.existing ? " on-" + f.existing : "") + '" role="radiogroup" aria-labelledby="exl">' +
      opt("yes", "y", "Yes") + opt("no", "n", "No, I&#39;m new") + '</div>' + fieldErr("existing") + '</div>' +
      field("first_name", "First name", "text", { attrs: ' autocomplete="given-name"' }) +
      field("last_name", "Last name", "text", { attrs: ' autocomplete="family-name"' }) +
      field("birth_date", "Birth Date", "date", { attrs: ' autocomplete="bday" min="' + iso(new Date(new Date().getFullYear() - 120, new Date().getMonth(), new Date().getDate())) + '" max="' + iso(addDays(new Date(), -1)) + '"' }) +
      field("phone", "Cell", "tel", { attrs: ' autocomplete="tel" inputmode="tel" maxlength="20" placeholder="1 (416) 555-0123"', after: '<div id="pvbox">' + pvHtml() + '</div>' }) +
      field("email", "Email", "email", { full: true, attrs: ' autocomplete="email"' }) +
      '<div class="fld full' + badCls("gender") + '"><div class="lb rr" id="gnl"><span>Gender <span class="rq">*</span></span>' +
      '<span class="rad" role="radiogroup" aria-labelledby="gnl"><label><input type="radio" name="gender" value="Male"' + (f.gender === "Male" ? " checked" : "") + '> Male</label>' +
      '<label><input type="radio" name="gender" value="Female"' + (f.gender === "Female" ? " checked" : "") + '> Female</label></span></div>' + fieldErr("gender") + '</div>' +
      '<div class="fld full"><label for="notes">Notes</label><textarea id="notes" name="notes" maxlength="800" placeholder="Anything you would like us to know?">' + esc(f.notes) + '</textarea></div>' +
      '<div class="hp" aria-hidden="true"><label>Website <input type="text" name="website" tabindex="-1" autocomplete="off"></label></div></div>' +
      (S.error && !S.errField ? '<div class="err" role="alert">' + esc(S.error) + '</div>' : '') + '</div>' +
      '<div class="bar"><button type="button" class="btn alt" data-act="back1">Previous</button><span class="sp"></span><button type="submit" class="btn">Continue ' + SVG.next + '</button></div></form>';
  }

  /* (Dec 30) The clinic's text to confirm (scheduler.py: ACKNOWLEDGE), for the services it's set for */
  function stepAck() {
    var a = S.cfg.ack;
    return '<div class="body"><div class="q">Please read and confirm</div><div class="ackb"><div class="ackt" id="ackt">' +
      a.text.split(/\n\s*\n/).map(function (p) { return '<p>' + esc(p).replace(/\n/g, "<br>") + '</p>'; }).join("") + '</div>' +
      '<label class="ackc"><input type="checkbox" name="ack" aria-describedby="ackt"' + (acked() ? " checked" : "") + '><i aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></i><span>' + esc(a.check) + '</span></label></div></div>' +
      '<div class="bar"><button type="button" class="btn alt" data-act="backack">Previous</button><span class="sp"></span><button type="button" class="btn" data-act="nextack"' + (acked() ? "" : " disabled") + '>Continue ' + SVG.next + '</button></div>';
  }

  function apCard(p, i, many, res, gone) {
    var prov = S.cfg.provider || "", bad = res && !res.ok;
    return '<div class="ap' + (bad || gone ? " bad" : "") + '"><div class="apn">' + esc(res ? res.name : (p.f.first_name + " " + p.f.last_name).trim()) + '</div><div class="apb">' +
      '<div class="apt" title="' + esc(res ? res.type : p.type.name) + '">' + esc(res ? res.type : p.type.name) + '</div>' +
      (bad ? '<div class="apx">' + esc(res.error || "Not booked. Please call us.") + '</div>' :
        '<div class="apd"' + (gone ? ' style="text-decoration:line-through;color:var(--mut)"' : '') + '>' + (res ? esc(res.when).replace(/\b([A-Z][a-z]{2})[a-z]+\b/g, "$1").replace(" at ", "<br>") : esc(shortDate(p.date)) + '<br>' + t12(p.time)) + '</div>') +
      (prov && !bad ? '<div class="apw">with ' + esc(prov) + '</div>' : '') +
      '</div>' + (!res ? '<button type="button" class="x" data-rm="' + i + '" aria-label="Remove this appointment" title="Remove this appointment">\u00d7</button>' : '') + '</div>';
  }

  function stepReview() {
    var all = people(), tk = S.taken;   // tk (Dec 22): this one's time was booked by someone else meanwhile
    return '<div class="body"><div class="q">' + (tk ? "Please choose another time" : "Confirm your appointment") + '</div>' +
      (tk ? '<div class="err" role="alert" style="margin:0 0 22px">' + esc(tk.msg) + '</div>' : '<div class="note">Please check the details below, then press \'Reserve appointment\'. If your time needs to change, our team will contact you.</div>') +
      '<div class="rule"><span></span><b><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/><circle cx="16" cy="16" r="1"/></svg> Appointment(s)</b><span></span></div>' +
      '<div class="aps">' + all.map(function (p, i) { return apCard(p, i, all.length > 1, null, tk && tk.i === i); }).join("") + '</div>' +
      (all.length < MAX_PATIENTS && !tk ? '<div class="addp"><button type="button" class="btn alt" data-act="addp"><span aria-hidden="true">+</span> Add another patient</button></div>' : '') +
      (S.error ? '<div class="err" role="alert">' + esc(S.error) + '</div>' : '') + '</div>' +
      '<div class="bar"><button class="btn alt" data-act="back2">Previous</button><span class="sp"></span>' +
      (tk ? '<button class="btn" data-act="repick" style="white-space:nowrap;padding-left:22px;padding-right:22px">Choose another time</button>' :
        '<button class="btn" data-act="book"' + (S.busy ? " disabled" : "") + '>' + (S.busy ? "Reserving\u2026" : "Reserve appointment") + '</button>') + '</div>';
  }

  function shortDate(d) { var x = parse(d); return ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][x.getDay()] + ", " + MONTHS[x.getMonth()].slice(0, 3) + " " + x.getDate() + ", " + x.getFullYear(); }

  function stepDone() {
    var rows = S.done.items, okN = rows.filter(function (r) { return r.ok; }).length, all = okN === rows.length;
    return '<div class="body okb" role="status"><div class="ck"><svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.500l4.500 4.500L19 7.500"/></svg></div>' +
      '<h2>' + (all ? (okN > 1 ? "Your appointments are booked!" : "You\'re booked!") : "Some appointments need attention") + '</h2>' +
      '<div class="aps">' + rows.map(function (r) { return apCard(null, 0, false, r); }).join("") + '</div>' +
      '<p class="hint">' + (all ? "We\'ve saved " + (okN > 1 ? "your appointments" : "your appointment") + ". You\'ll get a confirmation by email or text." : "The ones marked in red were not booked. Please call us and we\'ll sort it out.") + '</p>' +
      (all && S.redirect ? '<p class="rdr" aria-live="polite">You\'ll be redirected in <b class="rdl">' + S.redirect.left + '</b> seconds.</p>' : '') + '</div>';
  }

  /* (Dec 10) the form's thank-you page: only a web address, only when every appointment was booked */
  function okUrl(u) { u = String(u || "").trim(); return /^https?:\/\//i.test(u) ? u : ""; }
  function goTo(url) {   // the whole page, also when the form is in an iframe; else the frame itself
    try { if (window.top && window.top !== window) { window.top.location.href = url; return; } } catch (e) {}
    window.location.href = url;
  }
  function startRedirect() {
    var url = okUrl(S.cfg && S.cfg.thank_you_url), rows = (S.done && S.done.items) || [];
    if (!url || !rows.length || rows.some(function (r) { return !r.ok; })) return;
    S.redirect = { url: url, left: REDIRECT_SECONDS }; render();
    var t = setInterval(function () {
      S.redirect.left -= 1;
      var el = root.querySelector(".rdl"); if (el) el.textContent = String(Math.max(0, S.redirect.left));
      if (S.redirect.left <= 0) {
        clearInterval(t); goTo(url);
      }
    }, 1000);
  }

  /* ── events ── */
  function $(sel) { return root.querySelector(sel); }
  function pillBox() {   // where the day highlight is now (to slide from there to the new day)
    var on = root.querySelector(".strip .day.on");
    return on ? { x: on.offsetLeft, w: on.offsetWidth } : null;
  }
  function placePill() {   // the highlight sits behind the picked day: it slides there from the day picked before
    var pill = $(".pill"), on = root.querySelector(".strip .day.on");
    if (!pill) return;
    if (!on) { pill.style.display = "none"; S.pillFrom = null; return; }
    var from = S.pillFrom;
    S.pillFrom = null;
    if (from) { pill.style.width = from.w + "px"; pill.style.transform = "translateX(" + from.x + "px)"; void pill.offsetWidth; pill.classList.add("go"); }
    pill.style.width = on.offsetWidth + "px";
    pill.style.transform = "translateX(" + on.offsetLeft + "px)";
  }
  function wire() {
    placePill();
    S.anim = false;   // the times cascade in once, when the day changes (not when a time is picked)
    root.querySelectorAll("[data-type]").forEach(function (b) { b.onclick = function () { pickType(b.getAttribute("data-type")); }; });
    root.querySelectorAll("[data-day]").forEach(function (b) { b.onclick = function () { S.pillFrom = pillBox(); S.date = b.getAttribute("data-day"); S.time = null; S.weekStart = sundayOf(parse(S.date)); S.month = parse(S.date); S.anim = true; render(); }; });
    root.querySelectorAll("[data-time]").forEach(function (b) { b.onclick = function () { S.time = b.getAttribute("data-time"); render(); }; });
    root.querySelectorAll("[data-act]").forEach(function (b) { b.onclick = function () { act(b.getAttribute("data-act")); }; });
    root.querySelectorAll("[data-rm]").forEach(function (b) {
      b.onclick = function () {
        var all = people();
        var gone = +b.getAttribute("data-rm");
        all.splice(gone, 1);
        if (S.taken) S.taken = gone === S.taken.i ? null : { i: S.taken.i - (gone < S.taken.i ? 1 : 0), msg: S.taken.msg };
        if (all.length) { restore(all.pop()); S.list = all; }
        else {   // the only appointment was removed: start over
          S.list = []; S.type = null; S.date = null; S.time = null; S.days = null; S.error = ""; S.monthOpen = false; S.f = blankF(); S.ack = ""; S.step = 0;
        }
        render();
      };
    });
    var ab = root.querySelector("input[name=ack]");
    if (ab) ab.onchange = function () { S.ack = ab.checked ? S.type.id : ""; root.querySelector("[data-act=nextack]").disabled = !ab.checked; };
    var form = $("[data-form]");
    if (form) wirePv();
    if (form) {
      form.addEventListener("input", function (e) {
        if (e.target.name === "phone") {   // never more than 11 digits
          var dg = e.target.value.replace(/\D/g, "");
          if (dg.length > 11) { var keep = 0, out = ""; for (var i = 0; i < e.target.value.length && keep < 11; i++) { var ch = e.target.value.charAt(i); out += ch; if (/\d/.test(ch)) keep++; } e.target.value = out; }
        }
        if (e.target.name in S.f) S.f[e.target.name] = e.target.value;
        clearErr(e.target.name);
        if (e.target.name === "phone") refreshPv();
      });
      form.addEventListener("change", function (e) {
        if (e.target.name === "gender") S.f[e.target.name] = e.target.value;
        if (e.target.name === "gender" || e.target.name === "birth_date") clearErr(e.target.name);
        if (e.target.name === "existing") {   // (Dec 11) only the switch's class changes, so its highlight slides
          S.f.existing = e.target.value;
          var sg = form.querySelector(".seg"); if (sg) sg.className = "seg on-" + e.target.value;
          clearErr("existing");
        }
      });
      form.onsubmit = function (e) {
        e.preventDefault(); S.hp = (form.querySelector('[name="website"]') || {}).value || "";
        var m = check(); S.error = m;
        if (m) { render(); goToErr(); return; }
        if (asks(S.type)) { S.ackOn = true; render(); host.scrollIntoView({ behavior: "smooth", block: "start" }); return; }
        S.step = 2; render();
      };
    }
  }

  // ── (Dec 15) The cell number check: a code texted through the clinic's GHL (our server sends it) ──
  function pvOn() { return !!(S.cfg && S.cfg.phone_verify); }   // the server says this clinic checks numbers
  function pvHtml() {
    var d = phoneDigits(S.f.phone), e = S.pv[d];
    if (!pvOn() || d.length !== 11) return "";
    var err = e && e.err ? '<p class="pv-err" role="alert">' + esc(e.err) + '</p>' : "";
    if (e && e.state === "ok") return '<div class="pv"><span class="pv-ok"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>Verified</span></div>';
    if (e && e.state === "skip") return '<div class="pv"><p class="pv-note">' + esc(e.msg) + '</p></div>';
    if (e && e.state === "sent") {
      var left = Math.max(0, Math.ceil((e.until - Date.now()) / 1000));
      return '<div class="pv"><p class="pv-note">We texted a code to ' + esc(fmtPhone(S.f.phone)) + '.</p>' +
        '<div class="pv-row"><input id="pv_code" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="6-digit code" aria-label="The code we texted you"' + (e.code ? ' value="' + esc(e.code) + '"' : '') + '>' +
        '<button type="button" class="pv-btn" data-pv="confirm"' + (e.busy ? " disabled" : "") + '>Confirm</button></div>' + err +
        '<button type="button" class="pv-link" data-pv="resend"' + (left || e.busy ? " disabled" : "") + '>' + (left ? "Resend code in " + left + " s" : "Resend code") + '</button></div>';
    }
    return '<div class="pv"><button type="button" class="pv-btn" data-pv="send"' + (e && e.busy ? " disabled" : "") + '>Verify</button>' +
      '<p class="pv-note">We&#39;ll text you a code to make sure this number is right.</p>' + err + '</div>';
  }
  function refreshPv(focusCode) {
    var box = root.querySelector("#pvbox");
    if (!box) return;
    box.innerHTML = pvHtml();
    wirePv();
    if (focusCode) { var ci = root.querySelector("#pv_code"); if (ci) ci.focus(); }
  }
  function wirePv() {
    var box = root.querySelector("#pvbox");
    if (!box) return;
    var b;
    if ((b = box.querySelector("[data-pv=send]"))) b.onclick = function () { pvSend(); };
    if ((b = box.querySelector("[data-pv=resend]"))) b.onclick = function () { pvSend(); };
    if ((b = box.querySelector("[data-pv=confirm]"))) b.onclick = function () { pvConfirm(); };
    var ci = box.querySelector("#pv_code");
    if (ci) {
      ci.addEventListener("keydown", function (ev) { if (ev.key === "Enter") { ev.preventDefault(); pvConfirm(); } });
      ci.addEventListener("input", function (ev) {
        ev.stopPropagation();
        ci.value = ci.value.replace(/\D/g, "").slice(0, 6);
        var e = S.pv[phoneDigits(S.f.phone)]; if (e) e.code = ci.value;
      });
    }
    clearInterval(S.pvTimer);
    var e = S.pv[phoneDigits(S.f.phone)];
    if (e && e.state === "sent" && e.until > Date.now()) {
      S.pvTimer = setInterval(function () {
        var rb = root.querySelector("[data-pv=resend]"), cur = S.pv[phoneDigits(S.f.phone)];
        if (!rb || !cur || cur.state !== "sent") { clearInterval(S.pvTimer); return; }
        var left = Math.max(0, Math.ceil((cur.until - Date.now()) / 1000));
        rb.textContent = left ? "Resend code in " + left + " s" : "Resend code";
        rb.disabled = !!left;
        if (!left) clearInterval(S.pvTimer);
      }, 1000);
    }
  }
  function pvPost(path, body) {
    return fetch(API + "/verify/" + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j || {} }; }); })
      .catch(function () { return { ok: false, j: { error: "We couldn't reach the booking service. Please try again." } }; });
  }
  function pvSend() {
    var d = phoneDigits(S.f.phone), was = S.pv[d] || {};
    if (d.length !== 11) return;
    S.pv[d] = Object.assign({}, was, { busy: true, err: "" });
    clearErr("phone");
    refreshPv();
    pvPost("send", { phone: "+" + d, first_name: S.f.first_name, last_name: S.f.last_name, form: FORM }).then(function (x) {
      var e = { busy: false };
      if (x.ok && x.j.sent) e = { state: "sent", until: Date.now() + (x.j.wait || 30) * 1000 };
      else if (x.ok && x.j.token) e = { state: "skip", token: x.j.token, msg: x.j.error || "" };
      else e = Object.assign({}, was, { busy: false, err: x.j.error || "Something went wrong. Please try again." });
      S.pv[d] = e;
      if (phoneDigits(S.f.phone) === d) refreshPv(e.state === "sent");
    });
  }
  function pvConfirm() {
    var d = phoneDigits(S.f.phone), e = S.pv[d], ci = root.querySelector("#pv_code");
    if (!e || e.state !== "sent" || e.busy) return;
    var code = ci ? ci.value.replace(/\D/g, "") : "";
    if (code.length !== 6) { e.err = "Please type the 6 digits we texted you."; refreshPv(true); return; }
    e.busy = true; e.code = code; e.err = "";
    pvPost("check", { phone: "+" + d, code: code }).then(function (x) {
      e.busy = false;
      if (x.ok && x.j.token) S.pv[d] = { state: "ok", token: x.j.token };
      else { e.err = x.j.error || "Something went wrong. Please try again."; e.code = ""; }
      if (phoneDigits(S.f.phone) === d) { refreshPv(S.pv[d].state !== "ok"); if (S.pv[d].state === "ok") clearErr("phone"); }
    });
  }

  function goToErr() {   // (Dec 15) scroll to the field to fix and put the cursor in it
    var fld = root.querySelector(".fld.bad");
    if (!fld) return;
    var el = fld.querySelector("input:not([type=radio])") || fld.querySelector("input:checked") || fld.querySelector("input");
    fld.scrollIntoView({ behavior: "smooth", block: "center" });
    if (el) try { el.focus({ preventScroll: true }); } catch (e) { el.focus(); }
  }
  function clearErr(name) {   // the visitor changed the field the message was about: the message goes
    if (!S.error || S.errField !== name) return;
    S.error = ""; S.errField = "";
    var fld = root.querySelector(".fld.bad");
    if (!fld) return;
    fld.classList.remove("bad");
    var er = fld.querySelector(".err"); if (er) er.remove();
    [].forEach.call(fld.querySelectorAll("[aria-invalid]"), function (x) { x.removeAttribute("aria-invalid"); x.removeAttribute("aria-describedby"); });
  }

  /* The only rule: 10 digits (spaces, dashes, brackets and a leading +1 are ignored). */
  function phoneDigits(v) { return String(v || "").replace(/\D/g, ""); }
  function phoneProblem(v) { return phoneDigits(v).length === 11 ? "" : "Please enter exactly 11 digits for the cell phone number, e.g. 1 (416) 555-0123."; }
  function fmtPhone(v) { var d = phoneDigits(v); return d.charAt(0) + " (" + d.slice(1, 4) + ") " + d.slice(4, 7) + "-" + d.slice(7); }

  function check() {   // the first problem, and (Dec 15) which field it's in: S.errField
    var f = S.f, bad = function (fld, msg) { S.errField = fld; return msg; };
    S.errField = "";
    if (f.existing !== "yes" && f.existing !== "no") return bad("existing", "Please tell us whether you're an existing patient.");
    if (!f.first_name.trim()) return bad("first_name", "Please enter your first and last name.");
    if (!f.last_name.trim()) return bad("last_name", "Please enter your first and last name.");
    if (!f.birth_date) return bad("birth_date", "Please enter your birth date.");
    var bd = /^(\d{4})-(\d{2})-(\d{2})$/.exec(f.birth_date), now = new Date();
    var bdate = bd && new Date(+bd[1], +bd[2] - 1, +bd[3]);
    if (!bdate || bdate.getFullYear() !== +bd[1] || bdate.getMonth() !== +bd[2] - 1 || bdate.getDate() !== +bd[3]) return bad("birth_date", "Please enter a valid birth date.");
    if (bdate >= new Date(now.getFullYear(), now.getMonth(), now.getDate())) return bad("birth_date", "Your birth date can't be today or in the future.");
    if (bdate < new Date(now.getFullYear() - 120, now.getMonth(), now.getDate())) return bad("birth_date", "Please check your birth date: it is more than 120 years ago.");
    var pm = phoneProblem(f.phone); if (pm) return bad("phone", pm);
    var pe = S.pv[phoneDigits(f.phone)];
    if (pvOn() && (!pe || !pe.token)) return bad("phone", "Please verify your cell number: press Verify and type the code we text you.");
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(f.email.trim())) return bad("email", "Please enter a valid email address.");
    if (!f.gender) return bad("gender", "Please select your gender.");
    return "";
  }


  function act(a) {
    if (a === "chg") { S.type = null; S.date = null; S.time = null; S.days = null; S.error = ""; S.notice = ""; S.monthOpen = false; }
    else if (a === "prevw") S.weekStart = addDays(S.weekStart, -7);
    else if (a === "nextw") S.weekStart = addDays(S.weekStart, 7);
    else if (a === "month") { S.monthOpen = !S.monthOpen; S.month = S.date ? parse(S.date) : S.weekStart; }
    else if (a === "nexta") { var nx = nextAvail(S.date || iso(addDays(S.weekStart, -1))); if (nx) { S.pillFrom = sundayOf(parse(nx)).getTime() === S.weekStart.getTime() ? pillBox() : null; S.date = nx; S.time = null; S.weekStart = sundayOf(parse(nx)); S.month = parse(nx); S.anim = true; } }
    else if (a === "prevm") S.month = new Date(S.month.getFullYear(), S.month.getMonth() - 1, 1);
    else if (a === "nextm") S.month = new Date(S.month.getFullYear(), S.month.getMonth() + 1, 1);
    else if (a === "next0" && S.time) { S.step = 1; S.error = ""; }
    else if (a === "back1") { S.step = 0; S.error = ""; }
    else if (a === "back2") { S.step = 1; S.ackOn = asks(S.type); S.error = ""; }
    else if (a === "backack") S.ackOn = false;
    else if (a === "nextack") { if (!acked()) return; S.ackOn = false; S.step = 2; S.error = ""; }
    else if (a === "book") return book();
    else if (a === "repick") return repick();
    else if (a === "addp") {
      var prev = snap(); S.list.push(prev);
      S.type = null; S.date = null; S.time = null; S.days = null; S.error = ""; S.monthOpen = false; S.ack = "";
      S.f = Object.assign(blankF(), { phone: prev.f.phone, email: prev.f.email });   // a family usually shares these
      S.step = 0;
    }
    else if (a === "backrev") { restore(S.list.pop()); S.step = 2; S.error = ""; }
    render();
    if (a === "next0" || a === "back1" || a === "back2" || a === "addp" || a === "backrev" || a === "backack" || a === "nextack") host.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  /* (Dec 22) "Choose another time" on the last page: that patient goes back to the first page with fresh times, on the
     day they had when it still has some. Their details and the other patients' appointments stay. */
  function repick() {
    var all = people(), p = all.splice(S.taken.i, 1)[0], day = p.date;
    S.list = all; restore(p);
    S.taken = null; S.date = null; S.time = null; S.days = null; S.error = ""; S.notice = ""; S.ver = null; S.monthOpen = false;
    S.step = 0; S.loading = true; render();
    host.scrollIntoView({ behavior: "smooth", block: "start" });
    load().then(function () {
      if (S.step === 0 && S.type === p.type && !S.time && has(day)) { S.date = day; S.weekStart = sundayOf(parse(day)); S.month = parse(day); render(); }
    });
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
      .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || "Couldn't load times."); j.got = Date.now(); return j; }); });
  }

  /* (Dec 28) The minimum notice moves on while the form is open: a time offered at 5:58 can be too soon at 6:03. The
     server says the earliest time it offers; the minutes passed since then (never the patient's own clock, which can be
     another time zone) are added here, with nothing asked of the server. A time already picked stays: the server still
     takes it for a while. */
  function cutoff(j) {
    var m = /^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)$/.exec((j && j.earliest) || "");
    return m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) + Date.now() - j.got).toISOString().slice(0, 16).replace("T", " ") : "";
  }
  function inTime(j) {   // j's times without the ones that are too soon by now
    var cut = cutoff(j), out = {};
    Object.keys(j.days).forEach(function (d) {
      out[d] = j.days[d].filter(function (t) { return d + " " + t >= cut; });
      if (d === S.date && S.time && d + " " + S.time < cut && out[d].indexOf(S.time) < 0) out[d] = out[d].concat(S.time).sort();
    });
    return out;
  }
  function dropTooSoon() {
    if (!S.src || !S.days) return;
    var days = inTime(S.src);
    if (JSON.stringify(days) === JSON.stringify(S.days)) return;
    S.days = days;
    if (S.date && !has(S.date)) {   // that day's last time is gone: the next day that has some
      S.date = nextAvail(S.date) || null;
      if (S.date) { S.weekStart = sundayOf(parse(S.date)); S.month = parse(S.date); S.anim = true; }
    }
    render();
  }
  function preload() {
    (S.cfg.types || []).forEach(function (t) { PRE[t.id] = times(t, ""); PRE[t.id].catch(function () { delete PRE[t.id]; }); });
  }
  function shown(j) {   // a fresh list of times for the chosen type: on screen, first bookable day chosen
    S.ver = j.version; S.src = j; S.days = inTime(j); S.loading = false; S.error = ""; S.notice = "";
    var first = Object.keys(j.days).sort().filter(has)[0];
    if (first) { S.date = first; S.weekStart = sundayOf(parse(first)); S.month = parse(first); S.anim = true; }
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
          var days = inTime(j);
          S.src = j;
          if (JSON.stringify(S.days) === JSON.stringify(days)) return;
          S.days = days;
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
    dropTooSoon();
    fetch(API + "/version", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (j) { if (j && j.v != null && j.v !== S.ver && S.step === 0 && !S.loading) load(true); })
      .catch(function () {});
  }
  setInterval(tick, 3000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) tick(); });

  /* (Dec 11) GHL's tracker gets each patient's details once their appointment is booked (Reserve appointment, then
     the booking worked): the clinic's GHL workflow email then finds the booking's details on the contact. */
  function mirrorBooked(all, rows) {
    all.forEach(function (p, i) {
      var r = rows && rows[i];
      if (rows && !(r && r.ok)) return;
      var g = r && r.ghl;   // (Dec 11) only the phone / email the patient's OWN contact has (the server says which):
      if (!g) return ghlMirror(p.f);   // GHL then can't file a kid's booking on their mother's contact
      if (!g.email && !g.phone) return;   // none of their own: they're in the family's one email (or the server's).
      // (Dec 12) never a form with the name only: GHL made an empty second contact and ran the workflow on it
      ghlMirror(Object.assign({}, p.f, { email: g.email || "", phone: g.phone || "" }), r.also, r.belongs);
    });
  }

  function book() {
    if (S.busy) return;
    S.busy = true; S.error = ""; render();
    var all = people();
    var body = { website: S.hp || "", form: FORM, appointments: all.map(function (p) {
      return Object.assign({ type: p.type.id, date: p.date, time: p.time }, p.f, { phone: "+" + phoneDigits(p.f.phone),
        phone_token: (S.pv[phoneDigits(p.f.phone)] || {}).token || "" }, asks(p.type) ? { ack: p.ack === p.type.id } : {});
    }) };
    fetch(API + "/book_many", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        S.busy = false;
        if (x.ok && x.j.appointments) {
          mirrorBooked(all, x.j.appointments);
          S.done = { items: x.j.appointments }; S.step = 3; S.list = []; render(); startRedirect();
        } else if (x.ok) { mirrorBooked(all, null); S.done = { items: all.map(function (p) { return { ok: true, name: (p.f.first_name + " " + p.f.last_name).trim(), type: p.type.name, when: longDate(p.date) + " at " + t12(p.time) }; }) }; S.step = 3; S.list = []; render(); startRedirect(); }
        else if (x.j && x.j.taken && x.j.index != null) {   // someone else got that slot: that patient picks another time
          S.taken = { i: +x.j.index, msg: x.j.error }; render();   // (Dec 22) said here, on the last page; the button there goes back
          var er = root.querySelector(".err"); if (er) er.scrollIntoView({ behavior: "smooth", block: "center" });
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
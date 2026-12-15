// Small helpers for every dashboard page (a separate file: the dashboard's security rules don't run page scripts).
//  * [data-show] buttons next to a password field: show / hide what was typed
//  * [data-meter] password fields: a strength meter
//  * [data-match] fields: says whether they match the field they repeat
(function () {
  // [data-copy="<id>"]: copies that box's text (the key link, the customer key); selects it if copying is blocked
  document.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest("[data-copy]") : null;
    if (!b) return;
    e.preventDefault();
    var box = document.getElementById(b.getAttribute("data-copy"));
    if (!box) return;
    var text = box.value !== undefined ? box.value : box.textContent;
    var done = function () { var t = b.textContent; b.textContent = "Copied ✓"; setTimeout(function () { b.textContent = t; }, 1800); };
    var pick = function () {
      if (box.select) { box.select(); } else { var r = document.createRange(); r.selectNodeContents(box); var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r); }
      b.textContent = "Press Ctrl+C";
    };
    if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(text).then(done, pick); } else { pick(); }
  });

  document.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest("[data-show]") : null;
    if (!b) return;
    e.preventDefault();
    var input = b.parentNode.querySelector("input");
    if (!input) return;
    var hidden = input.type === "password";
    input.type = hidden ? "text" : "password";
    b.textContent = hidden ? "Hide" : "Show";
    b.setAttribute("aria-pressed", hidden ? "true" : "false");
    input.focus();
  });

  function strength(v, min) {
    if (!v) return 0;
    var s = 0;
    if (v.length >= min) s++;
    if (v.length >= min + 4) s++;
    if (/[a-z]/.test(v) && /[A-Z]/.test(v)) s++;
    if (/\d/.test(v)) s++;
    if (/[^A-Za-z0-9]/.test(v)) s++;
    if (v.length < min) s = Math.min(s, 1);
    return Math.min(s, 4);
  }
  var LABELS = ["", "Too weak", "Fair", "Good", "Strong"];
  var COLORS = ["", "var(--red)", "var(--amber)", "var(--green)", "var(--green)"];

  document.addEventListener("input", function (e) {
    var t = e.target;
    if (t.hasAttribute && t.hasAttribute("data-meter")) {
      var bar = document.getElementById(t.getAttribute("data-meter"));
      var txt = document.getElementById(t.getAttribute("data-meter") + "-text");
      var min = parseInt(t.getAttribute("data-min") || "12", 10);
      var s = strength(t.value, min);
      if (bar) { bar.style.width = (s * 25) + "%"; bar.style.background = COLORS[s]; }
      if (txt) txt.textContent = t.value ? LABELS[s] + (t.value.length < min ? " · at least " + min + " characters" : "") : "";
    }
    var m = document.querySelector("[data-match]");
    if (m) {
      var other = document.querySelector("input[name='" + m.getAttribute("data-match") + "']");
      var out = document.getElementById("pw-match");
      if (out && other) {
        if (!m.value) { out.textContent = ""; }
        else if (m.value === other.value) { out.textContent = "✓ Passwords match"; out.style.color = "var(--green)"; }
        else { out.textContent = "Passwords don't match yet"; out.style.color = "var(--amber)"; }
      }
    }
  });
})();

// ☰ on phones: opens / closes the menu drawer (the close button, the shade, Escape and a link also close it)
(function () {
  var btn = document.querySelector(".burger"), nav = document.getElementById("sidenav");
  if (!btn || !nav) return;
  function set(open) {
    document.body.classList.toggle("nav-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) { var first = nav.querySelector("a, button"); if (first) first.focus(); } else { btn.focus(); }
  }
  btn.addEventListener("click", function () { set(!document.body.classList.contains("nav-open")); });
  document.addEventListener("click", function (e) {
    if (!document.body.classList.contains("nav-open")) return;
    if (e.target.closest(".navclose") || e.target.closest(".navshade")) set(false);
  });
  nav.addEventListener("click", function (e) { if (e.target.closest("a")) document.body.classList.remove("nav-open"); });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && document.body.classList.contains("nav-open")) set(false);
  });
})();

// ☀/☾ (Dec 2): flips light / dark and remembers it in this browser (theme.js applies it on the next page)
(function () {
  var root = document.documentElement;
  function now() {
    var t = root.getAttribute("data-theme");
    if (t) return t;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  var btns = document.querySelectorAll("[data-theme-toggle]");
  function label() {
    for (var i = 0; i < btns.length; i++) btns[i].setAttribute("aria-label", now() === "dark" ? "Switch to light mode" : "Switch to dark mode");
  }
  for (var i = 0; i < btns.length; i++) {
    btns[i].addEventListener("click", function () {
      var next = now() === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("pc-theme", next); } catch (e) {}
      label();
    });
  }
  label();
})();

// The Overview tab's menu on touch screens (no hover, Dec 2): the first tap opens the menu, a tap elsewhere closes it
(function () {
  if (!(window.matchMedia && window.matchMedia("(hover: none)").matches)) return;
  var drops = document.querySelectorAll("main .tabdrop");   // (the side menu's is always open, Dec 4)
  for (var i = 0; i < drops.length; i++) {
    (function (d) {
      var head = d.querySelector(".tabhead");
      if (!head) return;
      head.addEventListener("click", function (e) {
        if (!d.classList.contains("open")) { e.preventDefault(); d.classList.add("open"); }
      });
    })(drops[i]);
  }
  document.addEventListener("click", function (e) {
    for (var i = 0; i < drops.length; i++) if (!drops[i].contains(e.target)) drops[i].classList.remove("open");
  });
})();

// The Overview menu's items jump to a section of the same page (Dec 2): a click closes the menu
document.addEventListener("click", function (e) {
  var item = e.target.closest ? e.target.closest(".tabmenu-list a") : null;
  if (!item || item.closest("nav.side")) return;            // (the side menu's stay shown, Dec 4)
  var d = item.closest(".tabdrop");
  if (d) { d.classList.remove("open"); d.classList.add("shut"); setTimeout(function () { d.classList.remove("shut"); }, 400); }
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
});

// The Setup tab's menu (Dec 8), opened from another tab at a part this Setup page doesn't have: its nearest part
// (Forms <-> Visit types; Booking alerts -> Forms, else Visit types; the practice login -> the setup steps)
(function () {
  if (!document.getElementById("setup-steps")) return;
  var h = location.hash.slice(1);
  if (!h || document.getElementById(h)) return;
  var alt = {forms: ["types"], types: ["forms"], alerts: ["forms", "types"], pmslogin: ["setup-steps"]}[h] || [];
  for (var i = 0; i < alt.length; i++) {
    var el = document.getElementById(alt[i]);
    if (el) { el.scrollIntoView(); return; }
  }
})();

// (Dec 15) The logo's size on the form: the round preview takes the slider's size as it moves
(function () {
  var range = document.querySelector("input[data-logo-size]");
  if (!range) return;
  var box = document.querySelector("[data-logo-prev]"), out = document.querySelector("[data-logo-size-out]");
  range.addEventListener("input", function () {
    var n = range.value + "px";
    if (box) { box.style.width = n; box.style.height = n; }
    if (out) out.textContent = range.value + " px";
  });
})();

// The clinic's logo (Online booking, Dec 2): the picked file shown before saving, with its name; too big says so
(function () {
  var input = document.querySelector("input[data-logo-file]");
  if (!input) return;
  var box = document.querySelector("[data-logo-prev]"), name = document.querySelector("[data-logo-name]");
  input.addEventListener("change", function () {
    var file = input.files && input.files[0];
    if (!file) return;
    if (file.size > 1024 * 1024) {
      if (name) { name.textContent = file.name + " is over 1 MB: pick a smaller picture."; name.style.color = "var(--red)"; }
      input.value = "";
      return;
    }
    if (name) { name.textContent = file.name + " (saved when you press Save)"; name.style.color = ""; }
    if (!box || !window.FileReader) return;
    var r = new FileReader();
    r.onload = function () {
      var img = document.createElement("img");
      img.src = r.result;
      img.alt = "The new logo";
      box.innerHTML = "";
      box.appendChild(img);
    };
    r.readAsDataURL(file);
  });
})();

// The top bar's Add a clinic menu opens on hover (Dec 2), on computers with a mouse; a click (or a tap on a phone)
// still opens and closes it. A short wait before closing, so moving down to the menu doesn't close it.
(function () {
  if (!(window.matchMedia && window.matchMedia("(hover: hover)").matches)) return;
  var d = document.querySelector("details.newclinic");
  if (!d) return;
  var timer = null;
  d.addEventListener("mouseenter", function () {
    clearTimeout(timer);
    d.setAttribute("open", "");
  });
  d.addEventListener("mouseleave", function () {
    clearTimeout(timer);
    timer = setTimeout(function () { d.removeAttribute("open"); }, 250);
  });
  var sum = d.querySelector("summary");   // already open from the hover: a mouse click keeps it open
  if (sum) sum.addEventListener("click", function (e) { if (e.detail > 0 && d.hasAttribute("open")) e.preventDefault(); });
})();

// A form's "Comment" panel (Online booking, Dec 3): closes on a click elsewhere or Escape; the box gets the focus
(function () {
  var panels = document.querySelectorAll("details.fcomment");
  if (!panels.length) return;
  for (var i = 0; i < panels.length; i++) {
    panels[i].addEventListener("toggle", function (e) {
      var d = e.target, box = d.querySelector("textarea");
      if (d.open && box) box.focus();
    });
  }
  document.addEventListener("click", function (e) {
    for (var i = 0; i < panels.length; i++) if (panels[i].open && !panels[i].contains(e.target)) panels[i].open = false;
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    for (var i = 0; i < panels.length; i++) if (panels[i].open) { panels[i].open = false; panels[i].querySelector("summary").focus(); }
  });
})();

// The Profound team's BCC pills (Dec 11): × removes one for this clinic (its hidden input off, so Save leaves it out);
// "Put back the Profound team" shows them all again.
document.addEventListener("click", function (e) {
  var t = e.target && e.target.closest ? e.target : null;
  if (!t) return;
  var rm = t.closest("[data-rmprof]"), back = t.closest("[data-putback]");
  if (rm) {
    var pill = rm.closest("[data-prof]");
    pill.hidden = true; pill.setAttribute("data-profrm", ""); pill.querySelector("input").disabled = true;
    var pb = document.querySelector("[data-putback]"); if (pb) pb.hidden = false;
  } else if (back) {
    document.querySelectorAll("[data-prof][hidden]").forEach(function (p) {
      p.hidden = false; p.removeAttribute("data-profrm"); p.querySelector("input").disabled = false;
    });
    back.hidden = true;
  }
});

// Booking alert emails, one per box (Dec 4): "+ Add email" adds a box (up to data-max), × removes one (the last one
// left is only emptied). The boxes share one name, so the server gets them all.
document.addEventListener("click", function (e) {
  var t = e.target && e.target.closest ? e.target : null;
  if (!t) return;
  var add = t.closest("[data-addmail]"), rm = t.closest("[data-rmmail]");
  if (!add && !rm) return;
  var box = (add || rm).closest("[data-mails]"), max = +(box.getAttribute("data-max") || 10);
  var rows = box.querySelectorAll(".mailrow"), btn = box.querySelector("[data-addmail]");
  if (add) {
    if (rows.length >= max) return;
    var row = rows[rows.length - 1].cloneNode(true), inp = row.querySelector("input");
    inp.value = "";
    box.insertBefore(row, add);
    inp.focus();
  } else {
    var gone = rm.closest(".mailrow"), prev = gone.previousElementSibling;
    if (rows.length > 1) {
      gone.parentNode.removeChild(gone);
      (prev && prev.querySelector ? prev.querySelector("input") : box.querySelector("input")).focus();
    } else {
      gone.querySelector("input").value = "";
      gone.querySelector("input").focus();
    }
  }
  if (btn) btn.hidden = box.querySelectorAll(".mailrow").length >= max;
});

// Opening hours (Dec 6): × next to an Exclude empties both of its times (saved as no exclude that day).
document.addEventListener("click", function (e) {
  var t = e.target && e.target.closest ? e.target : null;
  var btn = t && t.closest("[data-exclear]");
  if (!btn) return;
  var box = btn.closest(".exh");
  if (!box) return;
  var times = box.querySelectorAll("input[type=time]");
  for (var i = 0; i < times.length; i++) times[i].value = "";
  if (times[0] && times[0].focus) times[0].focus();
});

// One click (Dec 7): a form marked data-once is sent once; more clicks while the page loads are ignored and its
// button is greyed. Coming back with the browser's Back button makes it usable again.
document.addEventListener("submit", function (e) {
  var form = e.target;
  if (!form || !form.hasAttribute || !form.hasAttribute("data-once")) return;
  if (form.hasAttribute("data-sent")) { e.preventDefault(); return; }
  form.setAttribute("data-sent", "");
  var btns = form.querySelectorAll("button[type=submit], input[type=submit]");
  for (var i = 0; i < btns.length; i++) btns[i].disabled = true;
});
if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("pageshow", function (e) {
  if (!e.persisted) return;
  var forms = document.querySelectorAll("form[data-once]");
  for (var i = 0; i < forms.length; i++) {
    forms[i].removeAttribute("data-sent");
    var btns = forms[i].querySelectorAll("button[type=submit], input[type=submit]");
    for (var j = 0; j < btns.length; j++) btns[j].disabled = false;
  }
});

// Work · Exclude · Work (Dec 7): an opening-hours row keeps its three ranges in line. Typing an Exclude splits the day
// into two work periods around it; moving the end of the first period (or the start of the second) moves the
// Exclude with it; × next to the Exclude joins the two periods back into one.
document.addEventListener("change", function (e) {
  var t = e.target, m = t && t.name && /^(ex_from|ex_to|w1t|w2f)_(\d)$/.exec(t.name);
  var row = m && t.closest && t.closest("tr[data-row]");
  if (!row) return;
  var d = m[2], q = function (n) { return row.querySelector("input[name=" + n + "_" + d + "]"); };
  var w1t = q("w1t"), w2f = q("w2f"), w2t = q("w2t"), exf = q("ex_from"), ext = q("ex_to");
  if (!w1t || !w2f || !w2t || !exf || !ext) return;
  if (m[1] === "ex_from" && t.value) {
    if (!w2t.value) w2t.value = w1t.value;       // the day's end moves to the second period
    w1t.value = t.value;
    if (!w2f.value && ext.value) w2f.value = ext.value;
  } else if (m[1] === "ex_to" && t.value) {
    if (!w2t.value) w2t.value = w1t.value;
    w2f.value = t.value;
  } else if (m[1] === "w1t" && (w2f.value || exf.value)) {
    exf.value = t.value;
  } else if (m[1] === "w2f" && (w1t.value || ext.value)) {
    ext.value = t.value;
  }
});
document.addEventListener("click", function (e) {
  var t = e.target && e.target.closest ? e.target : null;
  var btn = t && t.closest("[data-exclear]");
  var row = btn && btn.closest && btn.closest("tr[data-row]");
  if (!row) return;
  var d = row.getAttribute("data-row"), q = function (n) { return row.querySelector("input[name=" + n + "_" + d + "]"); };
  var w1t = q("w1t"), w2f = q("w2f"), w2t = q("w2t"), exf = q("ex_from"), ext = q("ex_to");
  if (!w1t || !w2f || !w2t) return;
  if (w2t.value) w1t.value = w2t.value;          // one work period again, to the day's end
  w2f.value = ""; w2t.value = "";
  if (exf) exf.value = ""; if (ext) ext.value = "";
});

// Practice login (Dec 7): the eye shows a hidden value (password, customer key) in place, without reloading the page;
// it then becomes a crossed eye that hides it again. The value is asked from the server only when shown (logged).
var EYE = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
var EYE_OFF = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7c2 0 3.7.7 5.1 1.6M22 12s-3.5 7-10 7c-2 0-3.7-.7-5.1-1.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/><path d="M3 3l18 18"/></svg>';
document.addEventListener("click", function (e) {
  var t = e.target && e.target.closest ? e.target : null;
  var btn = t && t.closest("[data-reveal]");
  if (!btn) return;
  e.preventDefault();
  var name = btn.getAttribute("data-reveal"), span = document.querySelector('[data-secret="' + name + '"]');
  if (!span) return;
  var what = (btn.getAttribute("aria-label") || "").replace(/^(Show|Hide) /, "");
  if (btn.hasAttribute("data-shown")) {            // the crossed eye: hide it again (nothing asked from the server)
    span.textContent = "\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022";
    btn.removeAttribute("data-shown");
    btn.innerHTML = EYE;
    btn.setAttribute("aria-label", "Show " + what); btn.setAttribute("title", "Show " + what);
    return;
  }
  var tok = document.getElementById("pmscsrf");
  fetch(btn.getAttribute("data-url"), {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/x-www-form-urlencoded", "X-Requested-With": "fetch"},
    body: new URLSearchParams({csrf: tok ? tok.value : "", action: "show", field: name}).toString()})
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (j) {
      if (!j) return;
      span.textContent = j.value || "";
      btn.setAttribute("data-shown", "");
      btn.innerHTML = EYE_OFF;
      btn.setAttribute("aria-label", "Hide " + what); btn.setAttribute("title", "Hide " + what);
    })
    .catch(function () {});
});

// Clinic program page (Dec 15): the upload shows its progress and the time left, then the page opens again.
document.addEventListener("submit", function (e) {
  var f = e.target;
  if (!f || !f.hasAttribute || !f.hasAttribute("data-upload") || !window.XMLHttpRequest || !window.FormData) return;
  var input = f.querySelector('input[type="file"]');
  if (!input || !input.files || !input.files.length) return;     // nothing picked: the page says so itself
  e.preventDefault();
  var box = document.getElementById("upbox"), bar = document.getElementById("upbar"),
      text = document.getElementById("uptext"), err = document.getElementById("uperr"),
      btn = f.querySelector("button"), meter = box ? box.querySelector(".progress") : null;
  if (err) err.hidden = true;
  if (box) box.hidden = false;
  if (btn) btn.disabled = true;
  var start = Date.now(), xhr = new XMLHttpRequest();
  function mb(n) { return (n / 1048576).toFixed(1); }
  function left(sec) {
    if (!isFinite(sec) || sec <= 0) return "";
    if (sec < 60) return "about " + Math.max(1, Math.round(sec)) + " seconds left";
    var m = Math.round(sec / 60);
    return "about " + m + (m === 1 ? " minute" : " minutes") + " left";
  }
  function fail(msg) {
    if (box) box.hidden = true;
    if (btn) btn.disabled = false;
    if (err) { err.textContent = msg; err.hidden = false; }
  }
  xhr.upload.addEventListener("progress", function (ev) {
    if (!ev.lengthComputable) return;
    var pct = Math.floor(ev.loaded * 100 / ev.total), secs = (Date.now() - start) / 1000,
        rate = secs > 0 ? ev.loaded / secs : 0;
    if (bar) bar.style.width = pct + "%";
    if (meter) meter.setAttribute("aria-valuenow", String(pct));
    if (text) text.textContent = "Uploading: " + pct + "% (" + mb(ev.loaded) + " of " + mb(ev.total) + " MB)" +
      (pct < 100 && rate > 0 ? " \u00b7 " + left((ev.total - ev.loaded) / rate) : "");
  });
  xhr.upload.addEventListener("load", function () {
    if (bar) bar.style.width = "100%";
    if (text) text.textContent = "Uploaded. Checking the file\u2026";
  });
  xhr.addEventListener("load", function () {
    var j = null;
    try { j = JSON.parse(xhr.responseText); } catch (x) { j = null; }
    if (xhr.status === 200 && j && j.ok) { window.location.href = f.getAttribute("action") || window.location.pathname; return; }
    fail(j && j.error ? j.error : "Not uploaded: something went wrong. Try again.");
  });
  xhr.addEventListener("error", function () { fail("Not uploaded: the connection dropped. Try again."); });
  xhr.open("POST", f.getAttribute("action") || window.location.pathname);
  xhr.setRequestHeader("X-Requested-With", "fetch");
  xhr.send(new FormData(f));
});

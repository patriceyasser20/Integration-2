// Dec 17 (Patrice): the dashboard's loading line, button spinners, folding sections and the Closed dates card
// (its own file: the dashboard's security rules don't run page scripts).
// Dec 17 (Patrice): a thin line at the top while a page loads or saves: a link to another page, or a form sent
(function () {
  if (typeof document.getElementById !== "function") return;
  var bar = document.getElementById("loadbar");
  if (!bar) return;
  function start() { bar.classList.remove("done"); void bar.offsetWidth; bar.classList.add("on"); }
  function stop() { if (bar.classList.contains("on")) { bar.classList.add("done"); bar.classList.remove("on"); } }
  document.addEventListener("submit", function (e) { setTimeout(function () { if (!e.defaultPrevented) start(); }, 0); });
  document.addEventListener("click", function (e) {
    var a = e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    if (a.target && a.target !== "_self") return;
    if (a.hasAttribute("download")) return;
    var href = a.getAttribute("href") || "";
    if (href.charAt(0) === "#" || href.indexOf("javascript:") === 0 || href.indexOf("mailto:") === 0 || href.indexOf("tel:") === 0) return;
    if (a.host && a.host !== location.host) return;
    if (a.pathname === location.pathname && a.search === location.search && a.hash) return;   // a jump on this page
    start();
  });
  if (typeof window.addEventListener === "function") {
    window.addEventListener("pageshow", function () { bar.classList.remove("on"); bar.classList.remove("done"); });
    window.addEventListener("load", stop);
  }
})();

// Dec 17 (Patrice): a big section (data-fold="<name>") folds away under its title: the arrow, or a click on the title.
// Remembered in this browser per page and section; a section with an error or a just-saved note always opens.
(function () {
  if (typeof document.querySelectorAll !== "function") return;
  var cards = document.querySelectorAll("[data-fold]");
  if (!cards.length) return;
  var page = location.pathname;
  function key(c) { return "fold:" + page + ":" + c.getAttribute("data-fold"); }
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function put(k, v) { try { if (v) localStorage.setItem(k, "1"); else localStorage.removeItem(k); } catch (e) {} }
  Array.prototype.forEach.call(cards, function (c) {
    var head = c.querySelector(":scope > h2, :scope > h3, :scope > .shead");
    if (!head) return;
    head.classList.add("foldhead");
    var name = (head.textContent || "this section").trim().split("\n")[0].slice(0, 60);
    var b = document.createElement("button");
    b.type = "button"; b.className = "foldbtn";
    b.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';
    head.appendChild(b);
    function set(folded) {
      c.classList.toggle("folded", folded);
      b.setAttribute("aria-expanded", folded ? "false" : "true");
      b.setAttribute("aria-label", (folded ? "Show " : "Hide ") + name);
      b.title = folded ? "Show" : "Hide";
    }
    var urgent = c.querySelector(".err, .saved, :invalid") || (location.hash && c.id && location.hash === "#" + c.id);
    set(!urgent && get(key(c)) === "1");
    head.addEventListener("click", function (e) {
      if (e.target.closest("a, input, select, textarea, label, .info, details") && !e.target.closest(".foldbtn")) return;
      var now = !c.classList.contains("folded");
      set(now); put(key(c), now);
    });
  });
})();

// Dec 17: Closed dates. The holiday list follows the country / province picked; "Add" puts a date in as a chip, × takes
// one out (each chip carries a hidden closed_d input, so Save gets them all).
document.addEventListener("change", function (e) {
  var sel = e.target.closest ? e.target.closest("[data-hol-region]") : null;
  if (!sel) return;
  var box = sel.closest("[data-hol]");
  Array.prototype.forEach.call(box.querySelectorAll("[data-holset]"), function (x) {
    x.hidden = x.getAttribute("data-holset") !== sel.value;
  });
});
document.addEventListener("click", function (e) {
  var rm = e.target.closest ? e.target.closest("[data-rmdate]") : null;
  if (rm) { e.preventDefault(); var chip = rm.closest(".dchip"); var list = chip.parentNode; chip.remove(); if (!list.querySelector(".dchip")) { var em = list.querySelector("[data-noday]"); if (em) em.hidden = false; } return; }
  var add = e.target.closest ? e.target.closest("[data-adddate]") : null;
  if (!add) return;
  e.preventDefault();
  var wrap = add.closest("[data-cdates]");
  var inp = wrap.querySelector("[data-newdate]");
  var v = (inp.value || "").trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) { inp.focus(); return; }
  var list = wrap.querySelector("[data-datelist]");
  if (list.querySelector('input[value="' + v + '"]')) { inp.value = ""; return; }
  var d = new Date(v + "T12:00:00");
  var label = d.toLocaleDateString(undefined, {weekday: "short", month: "short", day: "numeric", year: "numeric"});
  var chip = document.createElement("span");
  chip.className = "dchip";
  chip.innerHTML = '<span></span><input type="hidden" name="closed_d"><button type="button" data-rmdate aria-label="Remove">×</button>';
  chip.firstChild.textContent = label;
  chip.querySelector("input").value = v;
  chip.querySelector("button").setAttribute("aria-label", "Remove " + label);
  var chips = list.querySelectorAll(".dchip"), before = null;
  for (var i = 0; i < chips.length; i++) { if (chips[i].querySelector("input").value > v) { before = chips[i]; break; } }
  list.insertBefore(chip, before || list.querySelector("[data-noday]"));
  var em = list.querySelector("[data-noday]"); if (em) em.hidden = true;
  inp.value = "";
});

// Dec 17 (Patrice: "anything that needs loading"): the button that sent a form shows a spinner until the next page
// comes (a dry run, a test, a check, a save...). The Back button of the browser gives it back as it was.
document.addEventListener("submit", function (e) {
  var btn = e.submitter || (e.target.querySelector && e.target.querySelector("button:not([type=button])"));
  setTimeout(function () {
    if (e.defaultPrevented || !btn) return;
    btn.classList.add("busy");
    btn.setAttribute("aria-busy", "true");
    if (btn.hasAttribute && btn.hasAttribute("data-download")) untilDownloaded(e.target, btn);
  }, 0);
});
// Dec 27 (Patrice: "it keeps loading even after installing the program"): a button that downloads a file (data-download)
// gets no new page to stop its spinner. The server answers the file with a small cookie holding the form's number.
document.addEventListener("submit", function (e) {
  var btn = e.submitter;
  if (!btn || !btn.hasAttribute || !btn.hasAttribute("data-download")) return;
  var i = e.target.querySelector("input[name=dl]") || e.target.appendChild(document.createElement("input"));
  i.type = "hidden"; i.name = "dl"; i.value = String(Date.now()) + Math.floor(Math.random() * 1000);
});
function untilDownloaded(form, btn) {
  var want = "dl=" + form.querySelector("input[name=dl]").value, n = 0;
  var t = setInterval(function () {
    if (("; " + document.cookie + ";").indexOf("; " + want + ";") < 0 && ++n < 480) return;   // (two minutes at most)
    clearInterval(t);
    document.cookie = "dl=; path=/; max-age=0";
    btn.classList.remove("busy"); btn.removeAttribute("aria-busy");
    var bar = document.getElementById("loadbar");
    if (bar) { bar.classList.add("done"); bar.classList.remove("on"); }
  }, 250);
}
if (typeof window.addEventListener === "function") window.addEventListener("pageshow", function () {
  if (typeof document.querySelectorAll !== "function") return;
  Array.prototype.forEach.call(document.querySelectorAll("button.busy"), function (b) { b.classList.remove("busy"); b.removeAttribute("aria-busy"); });
});

// Dec 17: Closed dates: the picked holidays shown as pills follow the ticks (and the country / province picked)
(function () {
  function refresh(box) {
    var sel = box.querySelector("[data-hol-region]"), pills = box.querySelector("[data-holpills]"), count = box.querySelector("[data-holcount]");
    if (!sel || !pills) return;
    var set = box.querySelector('[data-holset="' + sel.value + '"]');
    if (!set) return;
    pills.textContent = "";
    var n = 0;
    Array.prototype.forEach.call(set.querySelectorAll("label.hchip"), function (l) {
      if (!l.querySelector("input").checked) return;
      n++;
      var p = document.createElement("span"); p.className = "pill2";
      p.textContent = l.querySelector("b").textContent;
      var em = document.createElement("em"); em.textContent = l.querySelector("em").textContent.replace(/^[A-Za-z]+, /, "");
      p.appendChild(em); pills.appendChild(p);
    });
    if (!n) { var none = document.createElement("span"); none.className = "small muted"; none.textContent = "None picked"; pills.appendChild(none); }
    if (count) count.textContent = n + " picked · " + sel.options[sel.selectedIndex].text;
  }
  document.addEventListener("change", function (e) {
    var box = e.target.closest ? e.target.closest("[data-hol]") : null;
    if (box) refresh(box);
  });
  if (typeof document.querySelectorAll === "function") Array.prototype.forEach.call(document.querySelectorAll("[data-hol]"), refresh);
})();

// Dec 27 (Patrice: "when i click on preview the first start or any other button that will load something, bring me back
// to this section"): a button (or a filter link) that loads the page again leaves you at the section it's in, and the
// page's message is shown there instead of only at the top. The same when the page refreshes by itself while something
// runs. Kept for this tab only, used once; it holds numbers made from the titles (never a name or a message).
(function () {
  if (typeof document.querySelectorAll !== "function" || typeof location === "undefined" || typeof sessionStorage === "undefined"
      || typeof window.scrollTo !== "function") return;
  var KEY = "keep:place", CARDS = "main .card, main section[id], main [data-fold]", MSG = ".err, .saved, .flash";
  var each = function (list, f) { Array.prototype.forEach.call(list, f); };
  var going = false;
  function num(t) { var h = 5381, i; t = String(t || "").replace(/\s+/g, " ").trim(); for (i = 0; i < t.length; i++) h = (h * 33 + t.charCodeAt(i)) % 4294967296; return h; }
  function headNum(c) { var h = c.querySelector("h2, h3"); return h ? num(h.textContent) : 0; }
  function formNum(f) { return num(String(f.getAttribute("action") || "").split("#")[0].split("?")[0]); }
  function inSight() {   // the section being read: the first one that reaches below the top of the window
    var hit = null;
    each(document.querySelectorAll(CARDS), function (c) { var r = c.getBoundingClientRect(); if (!hit && r.height && r.bottom > 120 && r.top < window.innerHeight) hit = c; });
    return hit;
  }
  function save(card, form, kind) {
    var top = card ? card.getBoundingClientRect().top : 0;
    try {
      sessionStorage.setItem(KEY, JSON.stringify({at: Date.now(), kind: kind, path: location.pathname, title: num(document.title), hash: location.hash,
        y: window.pageYOffset, id: card && card.id || "", head: card ? headNum(card) : 0, top: top,
        form: form ? formNum(form) : 0, formTop: form ? form.getBoundingClientRect().top : 0}));
    } catch (e) {}
  }
  function forget() { try { sessionStorage.removeItem(KEY); } catch (e) {} }
  window.keepPlace = function () { going = true; save(inSight(), null, "refresh"); };

  document.addEventListener("submit", function (e) {
    var f = e.target, by = e.submitter || f;
    setTimeout(function () {
      if (e.defaultPrevented || (by.hasAttribute && by.hasAttribute("data-download"))) return;
      going = true;
      save(by.closest && by.closest(CARDS), f, "press");
    }, 0);
  });
  document.addEventListener("click", function (e) {
    var a = e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || (a.target && a.target !== "_self")) return;
    if (a.pathname === location.pathname && a.search === location.search && a.hash) return;   // a jump on this page
    going = true;
    if (a.closest("main") && a.host === location.host && a.pathname === location.pathname && a.search !== location.search && !a.hash) save(a.closest(CARDS), null, "press");
    else forget();
  });
  var opened = Date.now();
  window.addEventListener("pagehide", function () {   // the page's own refresh: nothing was pressed, and its time was up
    var m = document.querySelector('meta[http-equiv="refresh"]');
    if (!going && m && Date.now() - opened > (parseInt(m.getAttribute("content"), 10) - 2) * 1000) save(inSight(), null, "refresh");
  });
  window.addEventListener("pageshow", function (e) { going = false; if (e.persisted) forget(); });

  var was = null;
  try { was = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) {}
  forget();
  if (!was || Date.now() - was.at > (was.kind === "press" ? 180000 : 60000)) return;
  if (was.path !== location.pathname && was.title !== num(document.title)) return;       // another page came
  if (location.hash && !(was.kind === "refresh" && was.hash === location.hash)) return;   // the server chose the place

  var card = was.id ? document.getElementById(was.id) : null, form = null, msg = null;
  if (!card && was.head) each(document.querySelectorAll(CARDS), function (c) { if (!card && headNum(c) === was.head) card = c; });
  if (was.form) each((card || document).querySelectorAll("form"), function (f) { if (!form && formNum(f) === was.form) form = f; });
  if (was.kind === "press" && was.y > 0) {
    each(document.querySelectorAll("main .err, main .saved, main .flash"), function (m) {
      if (m.hidden || m.closest(".card") || (!form && !card)) return;   // (one inside a section is already in its place)
      if (card && !m.classList.contains("err") && card.querySelector(".runbox")) return;   // ("Working on it..." says it there)
      msg = m;
      if (form) form.parentNode.insertBefore(m, form);
      else if (card) { var h = card.querySelector(":scope > h2, :scope > h3, :scope > .shead"); card.insertBefore(m, h ? h.nextSibling : card.firstChild); }
    });
    if (!msg && card) msg = card.querySelector(MSG);
    if (msg && card && card.contains(msg)) { card.classList.remove("folded"); }
  }
  function go(y) { window.scrollTo({top: Math.max(0, y), behavior: "instant"}); }
  function place() {
    var spot = was.kind === "press" && form && form.getBoundingClientRect().height ? form : card;
    if (spot) go(window.pageYOffset + spot.getBoundingClientRect().top - (spot === form ? was.formTop : was.top));
    else go(was.y);
    if (!msg) return;
    var r = msg.getBoundingClientRect();
    if (r.height && (r.top < 80 || r.bottom > window.innerHeight - 20)) go(window.pageYOffset + r.top - 110);
  }
  var moved = false;
  ["wheel", "touchstart", "keydown", "mousedown"].forEach(function (t) { window.addEventListener(t, function () { moved = true; }, {passive: true}); });
  place();
  window.addEventListener("load", function () { if (!moved) setTimeout(function () { if (!moved) place(); }, 0); });   // the fonts may have moved things
})();

/* Dec 27: the Setup page's step 1 changes to connected by itself (as the Clinic computer page does, progress.js), but only its line changes: the page may hold things not saved yet. */
(function () {
  if (typeof document.getElementById !== 'function') return;
  var line = document.getElementById('pc-line');
  if (!line || !line.dataset.ask) return;
  var n = 0, timer = setInterval(function () {
    if (++n > 360) { clearInterval(timer); return; }
    if (document.hidden) return;
    fetch(line.dataset.ask, {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d || !d.online) return;
        clearInterval(timer);
        line.textContent = "The clinic's computer is connected" + (d.computer ? ' (' + d.computer + ')' : '') + '.';
        [line, line.parentNode.querySelector('h3')].forEach(function (x) {
          var dot = x && x.querySelector('.dot');
          if (!dot) { dot = document.createElement('span'); x.insertBefore(dot, x.firstChild); }
          dot.className = 'dot green';
        });
        var b = document.getElementById('pc-button');
        if (b) { b.textContent = "See the clinic's computer"; b.className = 'ghost'; }
      }).catch(function () {});
  }, 5000);
})();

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
  }, 0);
});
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

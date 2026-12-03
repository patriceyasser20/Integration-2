// The booking form editor (Dec 2). A file of its own: the dashboard's security rules run no script written in a page.
//  * "+ Add service": a new row copied from <template id="newsvc"> (rows new_name_0 ... new_name_9)
//  * the trash icon on a new row takes the row away (on a saved service it marks it, see the page's styles)
//  * the dots handle: drag a service up or down (mouse or finger), or focus it and use the arrow keys;
//    the order goes in the hidden field name=order (saved ids, new_<n> for added rows)
//  * the picture drop-down (details.icpick): shows the picked picture and closes
//  * Preview: once something is changed, a note says the preview shows the saved form
//  * "Create new calendar in GHL" (details.newcal): closes on a click elsewhere or Escape; Enter in it makes the calendar
(function () {
  var form = document.querySelector("form.bf");
  if (!form) return;
  var body = form.querySelector("[data-svcs]");
  var order = form.querySelector("input[name=order]");
  var tpl = document.getElementById("newsvc");
  var MAX_NEW = 10;

  function rows() { return body ? Array.prototype.slice.call(body.querySelectorAll("tr.svc-row")) : []; }
  function syncOrder() {
    if (order) order.value = rows().map(function (r) { return r.getAttribute("data-id"); }).join(",");
  }
  function dirty() {
    var a = form.querySelector(".actions");
    if (a) a.classList.add("dirty");
  }

  // + Add service
  form.addEventListener("click", function (e) {
    var add = e.target.closest ? e.target.closest("[data-add-svc]") : null;
    if (add && body && tpl) {
      e.preventDefault();
      var used = {};
      rows().forEach(function (r) { used[r.getAttribute("data-id")] = true; });
      var i = 0;
      while (i < MAX_NEW && used["new_" + i]) i++;
      if (i >= MAX_NEW) { add.disabled = true; add.textContent = "10 new services at most (save first)"; return; }
      var holder = document.createElement("tbody");
      holder.innerHTML = tpl.innerHTML.replace(/__i__/g, String(i));
      var row = holder.querySelector("tr");
      body.appendChild(row);
      var name = row.querySelector("input[type=text]");
      if (name) name.focus();
      syncOrder(); dirty();
      return;
    }
    var drop = e.target.closest ? e.target.closest("[data-drop-row]") : null;
    if (drop) {
      e.preventDefault();
      var r = drop.closest("tr");
      if (r) r.parentNode.removeChild(r);
      var b = form.querySelector("[data-add-svc]");
      if (b && b.disabled) { b.disabled = false; b.textContent = "+ Add service"; }
      syncOrder(); dirty();
    }
  });

  // the picture drop-down: show the picked picture, close
  form.addEventListener("change", function (e) {
    var t = e.target;
    var pick = t.closest ? t.closest(".icpick") : null;
    if (pick && t.type === "radio") {
      var sum = pick.querySelector("summary"), svg = t.parentNode.querySelector("svg"), label = t.parentNode.querySelector("em");
      var old = sum && sum.querySelector("svg");
      if (old && svg) sum.replaceChild(svg.cloneNode(true), old);
      if (sum && label) sum.setAttribute("aria-label", sum.getAttribute("aria-label").replace(/\(([^)]*)\)$/, "(" + label.textContent + ")"));
      pick.open = false;
      if (sum) sum.focus();
    }
    dirty();
  });
  form.addEventListener("input", dirty);
  document.addEventListener("click", function (e) {   // a click elsewhere closes an open drop-down / panel
    var open = document.querySelectorAll(".icpick[open], .newcal[open]");
    for (var i = 0; i < open.length; i++) if (!open[i].contains(e.target)) open[i].open = false;
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    var open = document.querySelector(".icpick[open], .newcal[open]");
    if (open) { open.open = false; var s = open.querySelector("summary"); if (s) s.focus(); }
  });
  // "Create new calendar in GHL": Enter in its name box makes the calendar (elsewhere, Enter saves the form)
  form.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || !e.target.closest || !e.target.closest(".ncpanel") || e.target.tagName !== "INPUT") return;
    e.preventDefault();
    var make = form.querySelector(".ncpanel button[name=action]");
    if (make) make.click();
  });

  // drag a service by its dots (pointer events: mouse, pen and finger alike)
  var drag = null;
  form.addEventListener("pointerdown", function (e) {
    var g = e.target.closest ? e.target.closest(".grip") : null;
    if (!g || !body) return;
    var row = g.closest("tr");
    if (!row) return;
    e.preventDefault();
    drag = { row: row, grip: g, id: e.pointerId };
    row.classList.add("dragging");
    if (g.setPointerCapture) { try { g.setPointerCapture(e.pointerId); } catch (x) {} }
  });
  form.addEventListener("pointermove", function (e) {
    if (!drag) return;
    var y = e.clientY, list = rows(), before = null;
    for (var i = 0; i < list.length; i++) {
      if (list[i] === drag.row) continue;
      var r = list[i].getBoundingClientRect();
      if (y < r.top + r.height / 2) { before = list[i]; break; }
    }
    if (before) { if (drag.row.nextSibling !== before) body.insertBefore(drag.row, before); }
    else if (body.lastElementChild !== drag.row) { body.appendChild(drag.row); }
  });
  function stop() {
    if (!drag) return;
    drag.row.classList.remove("dragging");
    drag = null;
    syncOrder(); dirty();
  }
  form.addEventListener("pointerup", stop);
  form.addEventListener("pointercancel", stop);

  // or with the keyboard: the dots focused, ArrowUp / ArrowDown
  form.addEventListener("keydown", function (e) {
    var g = e.target.closest ? e.target.closest(".grip") : null;
    if (!g || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    e.preventDefault();
    var row = g.closest("tr");
    if (e.key === "ArrowUp" && row.previousElementSibling) body.insertBefore(row, row.previousElementSibling);
    if (e.key === "ArrowDown" && row.nextElementSibling) body.insertBefore(row.nextElementSibling, row);
    g.focus();
    syncOrder(); dirty();
  });

  // Preview: a note once something changed (the preview shows the saved form)
  var pv = form.querySelector("[data-preview]");
  if (pv) pv.setAttribute("title", "Opens the saved form in a new tab");

  form.addEventListener("submit", syncOrder);
  syncOrder();
})();

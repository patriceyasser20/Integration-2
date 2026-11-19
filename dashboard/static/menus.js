// Closes an open ⋮ menu when clicking anywhere else or pressing Escape (a separate file: the dashboard's
// security rules don't run scripts written inside a page). The menus work without it too.
(function () {
  function closeAll(except) {
    var open = document.querySelectorAll("details.kebab[open]");
    for (var i = 0; i < open.length; i++) if (open[i] !== except) open[i].removeAttribute("open");
  }
  document.addEventListener("click", function (e) {
    var t = e.target;
    while (t && !(t.matches && t.matches("details.kebab"))) t = t.parentNode;
    closeAll(t || null);
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeAll(null); });
})();

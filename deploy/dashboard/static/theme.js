// Light or dark (Dec 2): the theme picked with the sun/moon button, applied before the page draws (no flash).
// Nothing picked: the page follows the computer's setting (prefers-color-scheme in the page's styles).
(function () {
  try {
    var t = localStorage.getItem("pc-theme");
    if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
  } catch (e) {}
})();

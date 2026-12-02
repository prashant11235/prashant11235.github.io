/* Shared by every embed. Load it synchronously in <head>.
   - Picks the theme before first paint (same rule as the site: saved choice, else system).
   - Follows the parent page when the reader switches theme (postMessage, same origin).
   - Optionally reports its height so the parent can size the iframe: set data-autoheight on <html>. */
(function () {
  "use strict";
  var root = document.documentElement;
  function resolve() {
    var t = null;
    try { t = localStorage.getItem("theme"); } catch (e) {}
    if (t !== "light" && t !== "dark") {
      t = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
    return t;
  }
  function set(t) {
    root.setAttribute("data-theme", t);
    window.dispatchEvent(new CustomEvent("embedtheme", { detail: t }));
  }
  set(resolve());
  window.__embedTheme = function () { return root.getAttribute("data-theme"); };
  window.addEventListener("message", function (e) {
    if (e.origin !== location.origin || !e.data || e.data.type !== "theme") return;
    if (e.data.theme === "light" || e.data.theme === "dark") set(e.data.theme);
  });

  var framed = window.parent && window.parent !== window;
  if (!framed) return;
  var post = function (msg) { try { window.parent.postMessage(msg, location.origin); } catch (e) {} };
  document.addEventListener("DOMContentLoaded", function () {
    post({ type: "embed-ready" });
    if (!root.hasAttribute("data-autoheight") || !window.ResizeObserver) return;
    var last = 0;
    var report = function () {
      var h = Math.ceil(document.body.getBoundingClientRect().height +
        parseFloat(getComputedStyle(document.body).marginTop || 0) +
        parseFloat(getComputedStyle(document.body).marginBottom || 0));
      if (Math.abs(h - last) > 1) { last = h; post({ type: "embed-height", height: h }); }
    };
    new ResizeObserver(report).observe(document.body);
    report();
  });
})();

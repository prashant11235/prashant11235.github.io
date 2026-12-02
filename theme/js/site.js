/* Theme switch, article navigation and small helpers. Vanilla JS, no dependencies.
   Everything here is an enhancement: the page reads fine without it. */
(function () {
  "use strict";
  var root = document.documentElement;
  var $ = function (s, c) { return (c || document).querySelector(s); };
  var $$ = function (s, c) { return Array.prototype.slice.call((c || document).querySelectorAll(s)); };

  /* ---------- Theme ---------- */
  var mqDark = window.matchMedia("(prefers-color-scheme: dark)");
  var toggle = $(".theme-toggle");

  function stored() {
    try { var t = localStorage.getItem("theme"); return t === "light" || t === "dark" ? t : null; }
    catch (e) { return null; }
  }
  function current() { return root.getAttribute("data-theme") === "dark" ? "dark" : "light"; }

  function sendTheme(frame) {
    try { frame.contentWindow.postMessage({ type: "theme", theme: current() }, location.origin); } catch (e) {}
  }

  function applyTheme(t, persist) {
    root.setAttribute("data-theme", t);
    if (persist) { try { localStorage.setItem("theme", t); } catch (e) {} }
    if (toggle) {
      toggle.setAttribute("aria-label", t === "dark" ? "Switch to light theme" : "Switch to dark theme");
    }
    $$("iframe[data-embed]").forEach(sendTheme);
    document.dispatchEvent(new CustomEvent("themechange", { detail: t }));
  }

  if (toggle) {
    applyTheme(current(), false);
    toggle.addEventListener("click", function () { applyTheme(current() === "dark" ? "light" : "dark", true); });
  }
  var onSystem = function (e) { if (!stored()) applyTheme(e.matches ? "dark" : "light", false); };
  if (mqDark.addEventListener) mqDark.addEventListener("change", onSystem); else if (mqDark.addListener) mqDark.addListener(onSystem);
  window.addEventListener("storage", function (e) {
    if (e.key === "theme") applyTheme(stored() || (mqDark.matches ? "dark" : "light"), false);
  });

  /* ---------- Embeds: theme handoff and height ---------- */
  $$("iframe[data-embed]").forEach(function (f) { f.addEventListener("load", function () { sendTheme(f); }); });
  window.addEventListener("message", function (e) {
    if (e.origin !== location.origin || !e.data || typeof e.data !== "object") return;
    var frame = $$("iframe[data-embed]").filter(function (f) { return f.contentWindow === e.source; })[0];
    if (!frame) return;
    if (e.data.type === "embed-ready") sendTheme(frame);
    if (e.data.type === "embed-height" && e.data.height > 0) frame.style.height = Math.ceil(e.data.height) + "px";
  });

  /* ---------- Math ---------- */
  window.__renderMath = function () {
    if (!window.renderMathInElement) return;
    window.renderMathInElement($(".post-body") || document.body, {
      delimiters: [
        { left: "$$", right: "$$", display: true },
        { left: "\\[", right: "\\]", display: true },
        { left: "$", right: "$", display: false },
        { left: "\\(", right: "\\)", display: false }
      ],
      throwOnError: false
    });
  };
  document.addEventListener("DOMContentLoaded", window.__renderMath);

  /* ---------- Code copy buttons ---------- */
  $$(".code-copy").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var pre = $("pre", btn.closest(".code-block"));
      var text = pre ? pre.innerText.replace(/\n$/, "") : "";
      var done = function () {
        btn.textContent = "Copied";
        setTimeout(function () { btn.textContent = "Copy"; }, 1600);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {});
      } else {
        var ta = document.createElement("textarea");
        ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
        document.body.appendChild(ta); ta.select();
        try { document.execCommand("copy"); done(); } catch (e) {}
        document.body.removeChild(ta);
      }
    });
  });

  /* ---------- Header: menu button and hide-on-scroll ---------- */
  var nav = $(".site-nav");
  var burger = $(".nav-burger");
  var lastY = window.scrollY || 0, navTick = false;
  function setNavOffset(visible) {
    root.style.setProperty("--nav-offset", visible ? "var(--nav-height)" : "0px");
  }
  if (nav && burger) {
    var setMenu = function (open) {
      nav.classList.toggle("nav-open", open);
      burger.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) { nav.classList.remove("nav-hidden"); setNavOffset(true); }
    };
    burger.addEventListener("click", function () { setMenu(!nav.classList.contains("nav-open")); });
    $$(".nav-panel a", nav).forEach(function (a) { a.addEventListener("click", function () { setMenu(false); }); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && nav.classList.contains("nav-open")) { setMenu(false); burger.focus(); }
    });
  }
  function headroom() {
    navTick = false;
    var y = window.scrollY || 0, d = y - lastY;
    if (!nav || nav.classList.contains("nav-open") || root.classList.contains("search-locked")) { lastY = y; return; }
    if (Math.abs(d) < 8) return;
    if (d > 0 && y > nav.offsetHeight * 2 && !nav.contains(document.activeElement)) {
      nav.classList.add("nav-hidden"); setNavOffset(false);
    } else if (d < 0 || y <= 0) {
      nav.classList.remove("nav-hidden"); setNavOffset(true);
    }
    lastY = y;
  }
  window.addEventListener("scroll", function () {
    if (!navTick) { navTick = true; requestAnimationFrame(headroom); }
  }, { passive: true });
  if (nav) nav.addEventListener("focusin", function () { nav.classList.remove("nav-hidden"); setNavOffset(true); });

  /* ---------- Article navigation ---------- */
  var toc = $(".toc");
  var body = $(".post-body");
  if (!body) return;

  var progress = $(".reading-progress span");
  var navH = ($(".site-nav") || { offsetHeight: 56 }).offsetHeight;
  var wide = window.matchMedia("(min-width: 1100px)");

  var tocLinks = toc ? $$(".toc-list a", toc) : [];
  var targets = tocLinks.map(function (a) { return document.getElementById(decodeURIComponent(a.getAttribute("href").slice(1))); });
  var details = toc ? $("details", toc) : null;
  var currentLabel = toc ? $(".toc-current", toc) : null;
  var activeIdx = -1;

  function syncDetails() {
    if (!details) return;
    details.open = wide.matches;
  }
  if (details) {
    syncDetails();
    if (wide.addEventListener) wide.addEventListener("change", syncDetails);
    tocLinks.forEach(function (a) { a.addEventListener("click", function () { if (!wide.matches) details.open = false; }); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !wide.matches && details.open) { details.open = false; var s = $("summary", details); if (s) s.focus(); } });
  }

  function reveal(container, el) {
    var c = container.getBoundingClientRect(), r = el.getBoundingClientRect();
    if (r.top < c.top + 24 || r.bottom > c.bottom - 24) container.scrollTop += r.top - c.top - c.height / 3;
  }

  function setActive(i) {
    if (i === activeIdx) return;
    if (activeIdx >= 0) { tocLinks[activeIdx].classList.remove("active"); tocLinks[activeIdx].removeAttribute("aria-current"); }
    activeIdx = i;
    if (i >= 0) {
      tocLinks[i].classList.add("active");
      tocLinks[i].setAttribute("aria-current", "location");
      if (currentLabel) currentLabel.textContent = tocLinks[i].textContent.replace(/^\s*[\d.]+\s*/, "");
      reveal(wide.matches ? toc : $(".toc-list", toc), tocLinks[i]);
    } else if (currentLabel) {
      currentLabel.textContent = "";
    }
  }

  var toTop = document.createElement("button");
  toTop.className = "to-top";
  toTop.type = "button";
  toTop.setAttribute("aria-label", "Back to top");
  toTop.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg>';
  toTop.addEventListener("click", function () {
    var calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: calm ? "auto" : "smooth" });
    var top = $("#top"); if (top) { history.replaceState(null, "", location.pathname + location.search); }
  });
  document.body.appendChild(toTop);

  var ticking = false;
  function update() {
    ticking = false;
    var y = window.scrollY || window.pageYOffset;
    if (progress) {
      var r = body.getBoundingClientRect();
      var span = r.height - window.innerHeight;
      var p = span > 0 ? Math.min(1, Math.max(0, -r.top / span)) : (r.top < 0 ? 1 : 0);
      progress.style.transform = "scaleX(" + p.toFixed(4) + ")";
    }
    toTop.classList.toggle("show", y > 900);
    if (tocLinks.length) {
      var line = navH + (wide.matches ? 24 : 72);
      var idx = -1;
      for (var i = 0; i < targets.length; i++) {
        if (targets[i] && targets[i].getBoundingClientRect().top <= line) idx = i; else if (targets[i]) break;
      }
      if (window.innerHeight + y >= document.documentElement.scrollHeight - 2) idx = targets.length - 1;
      setActive(idx);
    }
  }
  function schedule() { if (!ticking) { ticking = true; requestAnimationFrame(update); } }
  window.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", function () { navH = ($(".site-nav") || { offsetHeight: 56 }).offsetHeight; schedule(); });
  window.addEventListener("load", schedule);
  ["wheel", "touchstart", "keydown"].forEach(function (n) {
    window.addEventListener(n, function () { window.__userScrolled = true; }, { passive: true, once: true });
  });
  update();
})();

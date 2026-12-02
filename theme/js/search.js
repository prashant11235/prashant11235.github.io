/* Client-side search over search-index.json (built with the site). No libraries.
   Opens with "/" or Ctrl/Cmd+K, or from any [data-search-open] button. */
(function () {
  "use strict";
  var meta = document.querySelector('meta[name="ssg-base"]');
  var base = meta ? meta.getAttribute("content") || "" : "";
  var index = null, loading = null;
  var overlay = null, input = null, list = null, status = null, opener = null;
  var results = [], active = -1;

  function load() {
    if (index) return Promise.resolve(index);
    if (!loading) {
      loading = fetch(base + "/search-index.json", { credentials: "same-origin" })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (rows) {
          index = rows.map(function (d) {
            return {
              d: d,
              t: d.t.toLowerCase(), s: (d.s || "").toLowerCase(), g: d.g.join(" ").toLowerCase(),
              h: d.h.map(function (h) { return h[0].toLowerCase(); }), x: (d.x || "").toLowerCase()
            };
          });
          return index;
        });
    }
    return loading;
  }

  function esc(s) { return s.replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function words(q) { return q.toLowerCase().split(/[^a-z0-9_.\-+#]+/).filter(Boolean); }
  function hit(text, tok) {
    var i = text.indexOf(tok);
    if (i < 0) return 0;
    var start = i === 0 || /[^a-z0-9]/.test(text.charAt(i - 1));
    return start ? 1 : 0.4;
  }

  function search(q) {
    var toks = words(q);
    if (!toks.length) return [];
    var out = [];
    index.forEach(function (e) {
      var score = 0, headingIdx = -1;
      for (var k = 0; k < toks.length; k++) {
        var tok = toks[k], best = 0;
        var s;
        if ((s = hit(e.t, tok) * 10)) best = Math.max(best, s);
        if ((s = hit(e.g, tok) * 7)) best = Math.max(best, s);
        if ((s = hit(e.s, tok) * 4)) best = Math.max(best, s);
        for (var j = 0; j < e.h.length; j++) {
          if ((s = hit(e.h[j], tok) * 5)) { if (s > best) best = s; if (headingIdx < 0) headingIdx = j; }
        }
        if ((s = hit(e.x, tok) * 2)) best = Math.max(best, s);
        if (!best) return;           // every word must match somewhere
        score += best;
      }
      if (toks.length > 1 && e.t.indexOf(toks.join(" ")) >= 0) score += 8;
      out.push({ e: e, score: score, heading: headingIdx });
    });
    out.sort(function (a, b) { return b.score - a.score || (a.e.d.t < b.e.d.t ? -1 : 1); });
    return out.slice(0, 8).map(function (r) { r.toks = toks; return r; });
  }

  function mark(text, toks) {
    var safe = esc(text);
    toks.forEach(function (t) {
      var re = new RegExp("(" + esc(t).replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "ig");
      safe = safe.replace(re, "<mark>$1</mark>");
    });
    return safe;
  }

  function snippet(r) {
    var d = r.e.d, toks = r.toks;
    if (r.heading >= 0) return { label: "Section", text: d.h[r.heading][0] };
    var x = d.x || "", low = r.e.x, pos = -1;
    for (var i = 0; i < toks.length && pos < 0; i++) pos = low.indexOf(toks[i]);
    if (pos < 0) return { label: "", text: d.s || x.slice(0, 140) };
    var a = Math.max(0, pos - 60), b = Math.min(x.length, pos + 110);
    return { label: "", text: (a > 0 ? "… " : "") + x.slice(a, b) + (b < x.length ? " …" : "") };
  }

  function build() {
    overlay = document.createElement("div");
    overlay.className = "search-overlay";
    overlay.hidden = true;
    overlay.innerHTML =
      '<div class="search-dialog" role="dialog" aria-modal="true" aria-label="Search">' +
      '<div class="search-box">' +
      '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>' +
      '<input type="text" class="search-input" role="combobox" aria-expanded="false" aria-controls="search-results" aria-autocomplete="list" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Search posts, tags and headings" aria-label="Search">' +
      '<kbd>Esc</kbd></div>' +
      '<ul class="search-results" id="search-results" role="listbox" aria-label="Results"></ul>' +
      '<p class="search-status" role="status" aria-live="polite"></p>' +
      '<p class="search-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></p>' +
      '</div>';
    document.body.appendChild(overlay);
    input = overlay.querySelector(".search-input");
    list = overlay.querySelector(".search-results");
    status = overlay.querySelector(".search-status");
    overlay.addEventListener("mousedown", function (e) { if (e.target === overlay) close(); });
    input.addEventListener("input", run);
    list.addEventListener("mousemove", function (e) {
      var li = e.target.closest("li[data-i]");
      if (li) setActive(+li.getAttribute("data-i"), false);
    });
    overlay.addEventListener("keydown", onKey);
  }

  function setActive(i, scroll) {
    active = i;
    Array.prototype.forEach.call(list.children, function (li, n) {
      var on = n === i;
      li.classList.toggle("active", on);
      li.setAttribute("aria-selected", on ? "true" : "false");
      if (on) {
        input.setAttribute("aria-activedescendant", li.id);
        if (scroll !== false) li.scrollIntoView({ block: "nearest" });
      }
    });
    if (i < 0) input.removeAttribute("aria-activedescendant");
  }

  function render(q) {
    list.innerHTML = "";
    results = [];
    active = -1;
    input.setAttribute("aria-expanded", "false");
    if (!q.trim()) {
      status.textContent = index ? "Type to search " + index.length + " pages." : "Loading the index…";
      return;
    }
    results = search(q);
    if (!results.length) { status.textContent = "No results for “" + q + "”."; return; }
    status.textContent = results.length + (results.length === 1 ? " result" : " results");
    results.forEach(function (r, n) {
      var d = r.e.d, sn = snippet(r);
      var href = d.u + (r.heading >= 0 ? "#" + d.h[r.heading][1] : "");
      var li = document.createElement("li");
      li.id = "search-opt-" + n;
      li.setAttribute("role", "option");
      li.setAttribute("data-i", n);
      li.innerHTML =
        '<a href="' + esc(href) + '" tabindex="-1">' +
        '<span class="sr-title">' + mark(d.t, r.toks) + "</span>" +
        (sn.text ? '<span class="sr-snippet">' + (sn.label ? '<b>' + sn.label + ": </b>" : "") + mark(sn.text, r.toks) + "</span>" : "") +
        (d.g.length ? '<span class="sr-tags">' + d.g.map(function (t) { return "<span>" + mark(t, r.toks) + "</span>"; }).join("") + "</span>" : "") +
        "</a>";
      list.appendChild(li);
    });
    input.setAttribute("aria-expanded", "true");
    setActive(0, false);
  }

  function run() {
    var q = input.value;
    if (index) render(q);
    else { status.textContent = "Loading the index…"; load().then(function () { render(input.value); }, function () { status.textContent = "Search is unavailable: the index could not be loaded."; }); }
  }

  function onKey(e) {
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); if (results.length) setActive((active + 1) % results.length); }
    else if (e.key === "ArrowUp") { e.preventDefault(); if (results.length) setActive((active - 1 + results.length) % results.length); }
    else if (e.key === "Enter") {
      var a = list.children[active] && list.children[active].querySelector("a");
      if (a) { e.preventDefault(); window.location.href = a.getAttribute("href"); }
    } else if (e.key === "Tab") { e.preventDefault(); input.focus(); }
  }

  function open() {
    if (!overlay) build();
    if (!overlay.hidden) return;
    opener = document.activeElement;
    overlay.hidden = false;
    document.documentElement.classList.add("search-locked");
    input.value = "";
    render("");
    input.focus();
    load().then(function () { render(input.value); }, function () { status.textContent = "Search is unavailable: the index could not be loaded."; });
  }

  function close() {
    if (!overlay || overlay.hidden) return;
    overlay.hidden = true;
    document.documentElement.classList.remove("search-locked");
    if (opener && opener.focus) opener.focus();
  }

  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-search-open]");
    if (b) { e.preventDefault(); open(); }
  });
  document.addEventListener("keydown", function (e) {
    var t = e.target, typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
    if ((e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k")) {
      e.preventDefault();
      open();
    }
  });
  // Warm the index when the visitor shows intent.
  document.addEventListener("pointerover", function (e) { if (e.target.closest && e.target.closest("[data-search-open]")) load().catch(function () {}); }, { once: true });
})();

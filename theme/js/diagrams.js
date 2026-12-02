/* Renders Mermaid diagrams with the site palette and re-renders when the theme changes. */
const MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";

const nodes = Array.from(document.querySelectorAll("pre.mermaid"));
nodes.forEach((n) => { n.dataset.src = n.textContent; });

const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function config() {
  const text = css("--color-text");
  const bg = css("--color-bg");
  const surface = css("--color-surface");
  const surface2 = css("--color-surface-2");
  const line = css("--color-border-strong");
  const accent = css("--color-accent");
  const soft = css("--color-accent-soft");
  const font = css("--font-ui");
  return {
    startOnLoad: false,
    securityLevel: "strict",
    theme: "base",
    fontFamily: font,
    themeVariables: {
      fontFamily: font,
      fontSize: "14px",
      background: surface,
      primaryColor: bg,
      primaryTextColor: text,
      primaryBorderColor: line,
      secondaryColor: surface2,
      secondaryTextColor: text,
      secondaryBorderColor: line,
      tertiaryColor: surface2,
      tertiaryTextColor: text,
      tertiaryBorderColor: line,
      lineColor: css("--color-muted"),
      textColor: text,
      mainBkg: bg,
      nodeBorder: line,
      nodeTextColor: text,
      clusterBkg: surface2,
      clusterBorder: line,
      titleColor: text,
      edgeLabelBackground: surface,
      noteBkgColor: soft,
      noteTextColor: text,
      noteBorderColor: accent,
      actorBkg: bg,
      actorBorder: line,
      actorTextColor: text,
      actorLineColor: line,
      signalColor: text,
      signalTextColor: text,
      labelBoxBkgColor: surface2,
      labelBoxBorderColor: line,
      labelTextColor: text,
      loopTextColor: text,
      activationBkgColor: soft,
      activationBorderColor: accent,
      sequenceNumberColor: bg,
      stateBkg: bg,
      altBackground: surface2,
      compositeBackground: surface2,
      transitionColor: css("--color-muted"),
      transitionLabelColor: text,
      stateLabelColor: text,
      specialStateColor: css("--color-muted"),
    },
    flowchart: { useMaxWidth: true, htmlLabels: true, curve: "basis" },
    sequence: { useMaxWidth: true, mirrorActors: false },
    state: { useMaxWidth: true },
  };
}

// On narrow screens a shrunk diagram is unreadable, so let it keep a minimum width and scroll sideways.
function fit() {
  const narrow = window.innerWidth < 720;
  nodes.forEach((n) => {
    const svg = n.querySelector("svg");
    if (!svg) return;
    const vb = svg.viewBox && svg.viewBox.baseVal;
    if (narrow && vb && vb.width) {
      svg.style.maxWidth = "none";
      svg.style.minWidth = Math.round(Math.min(vb.width, 760) * 0.85) + "px";
    } else {
      svg.style.minWidth = "";
    }
  });
}

try {
  const { default: mermaid } = await import(MERMAID_URL);
  let busy = false;
  let again = false;
  async function render() {
    if (busy) { again = true; return; }
    busy = true;
    try {
      mermaid.initialize(config());
      nodes.forEach((n) => { n.removeAttribute("data-processed"); n.textContent = n.dataset.src; });
      await mermaid.run({ nodes });
      fit();
    } finally {
      busy = false;
    }
    document.dispatchEvent(new CustomEvent("diagramsrendered"));
    if (again) { again = false; render(); }
  }
  await render();
  document.addEventListener("themechange", render);
  // Diagrams change the page height after load. Keep a deep link in view if the reader has not moved yet.
  if (location.hash && !window.__userScrolled) {
    const el = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (el) el.scrollIntoView();
  }
} catch (err) {
  console.warn("Mermaid failed to load; diagram source is shown instead.", err);
  nodes.forEach((n) => n.setAttribute("data-processed", "failed"));
}

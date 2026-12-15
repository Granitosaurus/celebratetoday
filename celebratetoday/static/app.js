// Site-wide progressive enhancement. Everything works without it; the CSP
// forbids inline scripts and handlers, so behaviour hangs off data-* attributes.
(() => {
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";

  // light / dark toggle
  const toggle = document.querySelector("[data-theme-toggle]");
  if (toggle) {
    const dark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "celebratedark" : "celebrate")) === "celebratedark";
    toggle.checked = dark();
    toggle.addEventListener("change", () => {
      const t = toggle.checked ? "celebratedark" : "celebrate";
      document.documentElement.dataset.theme = t;
      try { localStorage.setItem("theme", t); } catch (e) {}
    });
  }

  // <form data-confirm="..."> asks first
  for (const f of document.querySelectorAll("form[data-confirm]")) {
    f.addEventListener("submit", e => { if (!confirm(f.dataset.confirm)) e.preventDefault(); });
  }
  // [data-open=id] opens a <dialog>, [data-close] closes the enclosing one
  for (const b of document.querySelectorAll("[data-open]")) {
    b.addEventListener("click", () => document.getElementById(b.dataset.open)?.showModal());
  }
  for (const b of document.querySelectorAll("[data-close]")) {
    b.addEventListener("click", () => b.closest("dialog")?.close());
  }
  for (const i of document.querySelectorAll("select[data-autosubmit]")) i.addEventListener("change", () => i.form.submit());
  for (const i of document.querySelectorAll("[data-select-on-focus]")) i.addEventListener("focus", () => i.select());
  for (const b of document.querySelectorAll("[data-copy]")) {
    b.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = "Copied"; } catch (e) {}
    });
  }

  // Like buttons: [data-like=<like url>] toggles via the API
  for (const b of document.querySelectorAll("[data-like]")) {
    b.addEventListener("click", async () => {
      const on = b.getAttribute("aria-pressed") === "true";
      b.disabled = true;
      try {
        const r = await fetch(b.dataset.like, {
          method: on ? "DELETE" : "POST",
          headers: {"x-csrftoken": csrf()},
          credentials: "same-origin",
        });
        const d = await r.json();
        if (r.ok) {
          b.setAttribute("aria-pressed", d.liked ? "true" : "false");
          b.querySelector("[data-like-heart]").textContent = d.liked ? "♥" : "♡";
          b.querySelector("[data-like-count]").textContent = d.count;
        }
      } finally { b.disabled = false; }
    });
  }

  // Emoji picker: a datalist of every emoji the Pebble can draw, searchable by name,
  // plus a live preview of what will be stored (the first emoji in the box).
  let emojiRows = null;
  for (const editor of document.querySelectorAll("[data-emoji-editor]")) {
    const input = editor.querySelector("[data-emoji-input]");
    const preview = editor.querySelector("[data-emoji-preview]");
    const list = editor.querySelector("datalist");
    const update = () => { const c = Array.from(input.value.trim()); if (preview) preview.textContent = c.length ? c[0] : "·"; };
    input.addEventListener("input", update);
    input.addEventListener("change", update);
    emojiRows = emojiRows || fetch("/static/emoji.json").then(r => r.json()).catch(() => []);
    emojiRows.then(rows => {
      const frag = document.createDocumentFragment();
      for (const row of rows) { const o = document.createElement("option"); o.value = row[0]; o.label = row[1]; frag.appendChild(o); }
      list.appendChild(frag);
    });
  }

  // "/" is the UTC day; nudge to the browser's local day when they differ.
  const key = document.body.dataset.todayKey;
  if (key) {
    const d = new Date();
    const local = String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    if (local !== key) location.replace("/" + local);
  }
})();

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

  // "/" is the UTC day; nudge to the browser's local day (/?d=mm-dd) when they differ.
  const key = document.body.dataset.todayKey;
  if (key) {
    const d = new Date();
    const local = String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    if (local !== key && !location.search) location.replace("/?d=" + local);
  }
  // /events?view=day without a day: UTC's today -> the browser's.
  const nudge = document.body.dataset.nudgeDay;
  if (nudge) {
    const d = new Date();
    const local = String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    if (local !== nudge) { const u = new URL(location.href); u.searchParams.set("day", local); location.replace(u); }
  }

  // Filter inputs with a datalist submit as soon as a suggestion is picked.
  for (const i of document.querySelectorAll("input[data-autosubmit]")) {
    i.addEventListener("change", () => { if (!i.list || [...i.list.options].some(o => o.value === i.value) || i.value === "") i.form.submit(); });
  }

  // Pebble settings page: hand the chosen calendars back to the phone app as JSON.
  const pebble = document.querySelector("form[data-pebble-config]");
  if (pebble) {
    const boxes = [...pebble.querySelectorAll("input[type=checkbox]")];
    const max = Number(pebble.dataset.max) || 5;
    const limit = () => {
      const full = boxes.filter(b => b.checked).length >= max;
      for (const b of boxes) b.disabled = full && !b.checked;
    };
    pebble.addEventListener("change", limit);
    limit();
    // "Add by number or link" reloads the page: carry over what is ticked so far.
    const adder = document.querySelector("form[data-pebble-add]");
    if (adder) {
      adder.addEventListener("submit", () => {
        adder.elements.selected.value = boxes.filter(b => b.checked).map(b => b.dataset.id).join(",");
      });
    }
    pebble.addEventListener("submit", e => {
      e.preventDefault();
      const cals = boxes.filter(b => b.checked).map(b => ({ id: Number(b.dataset.id), name: b.dataset.name }));
      location.href = pebble.dataset.pebbleConfig + encodeURIComponent(JSON.stringify({ cals }));
    });
  }

  // New-event form: default to the browser's today (the server only knows UTC's).
  const fresh = document.querySelector("form[data-prefill-today]");
  if (fresh) {
    const d = new Date();
    fresh.elements.month.value = d.getMonth() + 1;
    fresh.elements.day.value = d.getDate();
  }

  // Mass actions on /events: tick events (or "select all"), then add them to a calendar.
  const bulk = document.getElementById("bulk");
  if (bulk) {
    const boxes = () => [...document.querySelectorAll("input[data-sel]")];
    const all = bulk.querySelector("[data-select-all]");
    const count = bulk.querySelector("[data-selected-count]");
    const need = bulk.querySelector("[data-needs-selection]");
    const sync = () => {
      const n = boxes().filter(b => b.checked).length;
      count.textContent = n + " selected";
      need.disabled = n === 0;
      all.checked = n > 0 && n === boxes().length;
      all.indeterminate = n > 0 && n < boxes().length;
    };
    all.addEventListener("change", () => { for (const b of boxes()) b.checked = all.checked; sync(); });
    for (const b of boxes()) b.addEventListener("change", sync);
    sync();
  }

  // Tag picker: type to find a tag from the fixed vocabulary, Enter/click adds it as a chip.
  // The real value lives in a hidden `tags` field (space separated); without JS the box
  // itself is submitted as `tag_entry` and the server splits it.
  for (const picker of document.querySelectorAll("[data-tag-picker]")) {
    const hidden = picker.querySelector("input[type=hidden]");
    const entry = picker.querySelector("[data-tag-entry]");
    const chips = picker.querySelector("[data-tag-chips]");
    const allowed = new Set([...picker.querySelectorAll("datalist option")].map(o => o.value));
    const max = Number(picker.dataset.max || 5);
    const tags = () => hidden.value.split(/\s+/).filter(Boolean);
    const render = () => {
      chips.replaceChildren(...tags().map(t => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "tag-chip on"; b.textContent = t + " ×"; b.title = "Remove";
        b.addEventListener("click", () => { hidden.value = tags().filter(x => x !== t).join(" "); render(); });
        return b;
      }));
    };
    const add = () => {
      const v = entry.value.trim().toLowerCase().replace(/,$/, "");
      if (allowed.has(v) && !tags().includes(v) && tags().length < max) { hidden.value = [...tags(), v].join(" "); entry.value = ""; render(); }
      else if (v && !allowed.has(v)) entry.setCustomValidity("Pick a tag from the list");
    };
    entry.addEventListener("input", () => entry.setCustomValidity(""));
    entry.addEventListener("change", add);
    entry.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); } });
    render();
  }
})();

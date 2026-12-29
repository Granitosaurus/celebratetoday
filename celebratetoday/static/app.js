// Site-wide progressive enhancement. Everything works without it; the CSP
// forbids inline scripts and handlers, so behaviour hangs off data-* attributes.
(() => {
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";

  // A horizontal swipe on a phone: calls go(1) for right-to-left (next), go(-1) for back.
  // Vertical scrolling stays untouched (passive listeners, mostly-horizontal moves only).
  const onSwipe = (el, go) => {
    let x0 = null, y0 = 0;
    el.addEventListener("touchstart", e => {
      if (e.touches.length !== 1) { x0 = null; return; }
      x0 = e.touches[0].clientX; y0 = e.touches[0].clientY;
    }, { passive: true });
    el.addEventListener("touchend", e => {
      if (x0 === null) return;
      const t = e.changedTouches[0], dx = t.clientX - x0, dy = t.clientY - y0;
      x0 = null;
      if (Math.abs(dx) > 50 && Math.abs(dx) > 1.5 * Math.abs(dy)) go(dx < 0 ? 1 : -1);
    }, { passive: true });
  };

  // Front page name days: arrows step through the countries in place (they are links to
  // ?names=XX without JavaScript); the last country picked is remembered.
  const nameDays = document.querySelector("[data-name-days]");
  if (nameDays) {
    const sets = [...nameDays.querySelectorAll("[data-names-set]")];
    const show = (code, focus) => {
      const target = sets.find(s => s.dataset.namesSet === code);
      if (!target) return false;
      // the others stay in the layout (one shared grid cell), just invisible and inert
      for (const s of sets) { const off = s !== target; s.classList.toggle("names-off", off); s.inert = off; }
      if (focus) target.querySelector(`[data-names-go]:last-of-type`)?.focus();
      return true;
    };
    let saved = null;
    try { saved = localStorage.getItem("ct-names"); } catch (e) {}
    if (saved && !new URLSearchParams(location.search).has("names")) show(saved, false);
    onSwipe(nameDays, dir => {
      const arrows = nameDays.querySelectorAll("[data-names-set]:not(.names-off) [data-names-go]");
      arrows[dir > 0 ? arrows.length - 1 : 0]?.click();
    });
    nameDays.addEventListener("click", e => {
      const a = e.target.closest("[data-names-go]");
      if (!a) return;
      e.preventDefault();
      if (show(a.dataset.namesGo, true)) { try { localStorage.setItem("ct-names", a.dataset.namesGo); } catch (err) {} }
    });
  }

  // Front page three-up row: the same, one calendar at a time (links to ?row=<slug>). The
  // others are hidden, not stacked, so their pictures aren't fetched until shown.
  const row = document.querySelector("[data-row]");
  if (row) {
    const sets = [...row.querySelectorAll("[data-row-set]")];
    const show = (slug, focus) => {
      const target = sets.find(s => s.dataset.rowSet === slug);
      if (!target) return false;
      for (const s of sets) s.hidden = s !== target;
      if (focus) target.querySelector("[data-row-go]:last-of-type")?.focus();
      return true;
    };
    let saved = null;
    try { saved = localStorage.getItem("ct-row"); } catch (e) {}
    if (saved && !new URLSearchParams(location.search).has("row")) show(saved, false);
    onSwipe(row, dir => {
      const arrows = row.querySelectorAll("[data-row-set]:not([hidden]) [data-row-go]");
      arrows[dir > 0 ? arrows.length - 1 : 0]?.click();
    });
    row.addEventListener("click", e => {
      const a = e.target.closest("[data-row-go]");
      if (!a) return;
      e.preventDefault();
      if (show(a.dataset.rowGo, true)) { try { localStorage.setItem("ct-row", a.dataset.rowGo); } catch (err) {} }
    });
  }

  // Today's stories, the "of the day" cards and the carousel on /events and calendar pages:
  // arrows step through the events in place (links to ?story=<n> and ?feat=<slug>.<n> without
  // JavaScript), and so does a list of them if the card has one ([data-cycle-pick]). The new
  // one slides in from the side it came from.
  for (const card of document.querySelectorAll("[data-cycle]")) {
    const items = [...card.querySelectorAll("[data-cycle-item]")];
    const picks = [...card.querySelectorAll("[data-cycle-pick]")];
    const count = card.querySelector("[data-cycle-count]");
    let at = Math.max(0, items.findIndex(i => !i.hidden));
    // a long calendar sends only a window of its events: [first, first + items.length) of total
    const total = Number(card.dataset.cycleTotal) || items.length;
    const first = Number(card.dataset.cycleFirst) || 0;
    onSwipe(card, dir => card.querySelector(`[data-cycle-step="${dir}"]`)?.click());
    card.addEventListener("click", e => {
      const a = e.target.closest("[data-cycle-step], [data-cycle-pick]");
      if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      const picked = a.dataset.cyclePick !== undefined;
      const step = picked ? Number(a.dataset.cyclePick) - at : Number(a.dataset.cycleStep);
      if (!step) return;
      const to = at + step;
      if (total > items.length && (to < 0 || to >= items.length)) {  // past it: load the next one
        const u = new URL(a.href);
        u.searchParams.set("story", (first + to + total) % total);
        location.assign(u);
        return;
      }
      at = (to + items.length) % items.length;
      picks.forEach((p, i) => i === at ? p.setAttribute("aria-current", "true") : p.removeAttribute("aria-current"));
      items.forEach((it, i) => {
        it.hidden = i !== at;
        it.classList.remove("cycle-up", "cycle-down");
      });
      void items[at].offsetWidth;  // restart the animation
      items[at].classList.add(step > 0 ? "cycle-down" : "cycle-up");
      if (count) count.textContent = `${(first + at) % total + 1} / ${total}`;
      // picked from the list with the card scrolled away (a phone): bring it back
      if (picked && card.getBoundingClientRect().top < 0) card.scrollIntoView({ block: "start" });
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
      try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = b.dataset.copied || "Copied"; } catch (e) {}
    });
  }

  // Like buttons: [data-like=<like url>] toggles via the API. An event can be on the page twice
  // (the carousel and the list on /events), so every button for it follows.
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
          for (const s of document.querySelectorAll("[data-like]")) {
            if (s.dataset.like !== b.dataset.like) continue;
            s.setAttribute("aria-pressed", d.liked ? "true" : "false");
            s.querySelector("[data-like-heart]").textContent = d.liked ? "♥" : "♡";
            s.querySelector("[data-like-count]").textContent = d.count;
          }
        }
      } finally { b.disabled = false; }
    });
  }

  // Toasts: the server's messages and those made here. Good news closes by itself, unless the
  // pointer or the focus is on it; errors stay until closed.
  const toasts = document.querySelector("[data-toasts]");
  const TOAST_MS = 7000;
  const armToast = toast => {
    const close = document.createElement("button");
    close.type = "button"; close.className = "toast-close"; close.textContent = "✕";
    close.setAttribute("aria-label", toasts.dataset.dismiss);
    close.addEventListener("click", () => toast.remove());
    toast.append(close);
    if (["error", "warning"].includes(toast.dataset.toast)) return;
    let timer;
    const start = () => { clearTimeout(timer); timer = setTimeout(() => toast.remove(), TOAST_MS); };
    const hold = () => clearTimeout(timer);
    toast.addEventListener("mouseenter", hold);
    toast.addEventListener("focusin", hold);
    toast.addEventListener("mouseleave", start);
    toast.addEventListener("focusout", start);
    start();
  };
  for (const toast of toasts.querySelectorAll("[data-toast]")) armToast(toast);
  // `text` may hold {title}, which becomes a link to `calendar`. One clip toast at a time.
  const clipToast = (text, calendar, actions) => {
    toasts.querySelector("[data-toast-clip]")?.remove();
    const toast = document.createElement("div");
    toast.className = "toast alert alert-success";
    toast.dataset.toast = "success"; toast.dataset.toastClip = "";
    const link = document.createElement("a");
    link.className = "link"; link.href = calendar.url; link.textContent = calendar.title;
    const words = document.createElement("span");
    words.className = "toast-text";
    const [before, after = ""] = text.split("{title}");
    words.append(before, link, after);
    toast.append(words, ...actions);
    toasts.append(toast);
    armToast(toast);
  };

  // Clip buttons: forms to /clip; with JS they go to the API and flip in place, with a toast
  // to undo it. An event can be on the page twice, so every button for it follows.
  const clipForms = [...document.querySelectorAll("form[data-clip]")];
  const clipMenu = document.getElementById("clip-menu");  // only with several calendars
  const clipIn = f => f.dataset.in.split(" ").filter(Boolean);
  const showClip = (url, now) => {
    const on = now.length > 0;
    for (const f of clipForms) {
      if (f.dataset.clip !== url) continue;
      const b = f.querySelector("button.clip");
      f.dataset.in = now.join(" ");
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.querySelector("[data-clip-mark]").textContent = on ? "✓" : "✂";
      b.querySelector("[data-clip-label]").textContent = on ? b.dataset.on : b.dataset.off;
      f.elements.on.value = on ? "0" : "1";
      f.closest(".story, .event-card")?.classList.toggle("clipped", on);
    }
  };
  // `calendar` is an id (0: Clippings); without one it is the calendar last clipped into.
  const sendClip = async (f, on, calendar) => {
    const b = f.querySelector("button.clip");
    b.disabled = true;
    try {
      const r = await fetch(f.dataset.clip + (calendar === undefined ? "" : `?calendar=${calendar}`), {
        method: on ? "POST" : "DELETE",
        headers: {"x-csrftoken": csrf()},
        credentials: "same-origin",
      }).catch(() => null);
      // let the server explain: a full calendar, or logged out meanwhile (sent to the login page)
      if (!r?.ok || r.redirected) {
        if (calendar !== undefined) {
          const pick = document.createElement("input");
          pick.type = "hidden"; pick.name = "calendar_id"; pick.value = calendar;
          f.append(pick);
        }
        f.elements.on.value = on ? "1" : "0";
        f.submit();
        return;
      }
      const d = await r.json();
      showClip(f.dataset.clip, d.in);
      if (!d.calendar) return;
      const actions = [];
      const action = (text, run) => {
        const a = document.createElement("button");
        a.type = "button"; a.className = "toast-action"; a.textContent = text;
        a.addEventListener("click", run);
        actions.push(a);
      };
      if (on) {
        if (clipMenu) for (const c of clipForms) c.querySelector("button.clip").title = clipMenu.dataset.title.replace("{title}", () => d.calendar.title);
        action(toasts.dataset.undo, () => { b.focus({ preventScroll: true }); sendClip(f, false, d.calendar.id); });
        if (clipMenu) action(toasts.dataset.other, () => openClipMenu(f));
      }
      clipToast(on ? toasts.dataset.clipped : toasts.dataset.unclipped, d.calendar, actions);
    } finally { b.disabled = false; }
  };
  const closeClipMenu = refocus => {
    if (!clipMenu || clipMenu.hidden) return;
    clipMenu.hidden = true;
    if (refocus) clipMenu.closest("form")?.querySelector("button.clip").focus({ preventScroll: true });
  };
  const openClipMenu = f => {
    const now = clipIn(f);
    for (const c of clipMenu.querySelectorAll("[data-clip-calendar]")) {
      const on = now.includes(c.dataset.clipCalendar);
      c.setAttribute("aria-pressed", on ? "true" : "false");
      c.querySelector(".clip-tick").textContent = on ? "✓" : "";
    }
    f.append(clipMenu);
    clipMenu.hidden = false;
    clipMenu.style.left = "0";
    const over = clipMenu.getBoundingClientRect().right - (document.documentElement.clientWidth - 8);
    if (over > 0) clipMenu.style.left = `${-over}px`;
    clipMenu.querySelector("button").focus();
  };
  if (clipMenu) {
    clipMenu.addEventListener("click", e => {
      const c = e.target.closest("[data-clip-calendar]");
      if (!c) return;
      const f = clipMenu.closest("form");
      closeClipMenu(true);
      sendClip(f, c.getAttribute("aria-pressed") !== "true", c.dataset.clipCalendar);
    });
    document.addEventListener("pointerdown", e => {
      if (!clipMenu.contains(e.target) && !e.target.closest("[data-clip-more], .clip")) closeClipMenu(false);
    });
    document.addEventListener("keydown", e => { if (e.key === "Escape") closeClipMenu(true); });
    clipMenu.addEventListener("focusout", e => {
      if (e.relatedTarget && !clipMenu.closest("form").contains(e.relatedTarget)) closeClipMenu(false);
    });
  }
  for (const f of clipForms) {
    const toggleMenu = () => { if (!clipMenu.hidden && f.contains(clipMenu)) closeClipMenu(true); else openClipMenu(f); };
    f.addEventListener("submit", e => {
      e.preventDefault();
      const on = f.elements.on.value === "1";
      if (!on && clipMenu) toggleMenu(); else { closeClipMenu(false); sendClip(f, on); }
    });
    f.querySelector("[data-clip-more]")?.addEventListener("click", e => {
      if (!clipMenu || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      toggleMenu();
    });
  }
  // "Add events" on one's own calendar page: opens in place, searches as one types, and each
  // line's button adds the event here or takes it out. The days below are then fetched again.
  const adder = document.getElementById("add-events");
  if (adder) {
    const search = adder.querySelector("form[data-find]");
    const results = adder.querySelector("[data-find-results]");
    const toggle = document.querySelector("[data-add-toggle]");
    let asked = 0, typing, refreshing;
    const find = async (query, more) => {
      const mine = ++asked;  // a slow answer to an older search is dropped
      results.setAttribute("aria-busy", "true");
      const r = await fetch(`${search.dataset.find}?${query}`, { credentials: "same-origin" }).catch(() => null);
      if (mine !== asked) return;
      results.setAttribute("aria-busy", "false");
      if (!r?.ok || r.redirected) { search.submit(); return; }  // the page itself says what is wrong
      const html = await r.text();
      if (mine !== asked) return;
      if (more) { more.closest("li").remove(); results.insertAdjacentHTML("beforeend", html); }
      else results.innerHTML = html;
    };
    const searchNow = () => { clearTimeout(typing); find(new URLSearchParams(new FormData(search))); };
    search.addEventListener("submit", e => { e.preventDefault(); searchNow(); });
    search.elements.find.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(searchNow, 250); });
    search.elements.tag.addEventListener("change", searchNow);
    toggle.addEventListener("click", e => {
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      adder.hidden = !adder.hidden;
      toggle.setAttribute("aria-expanded", adder.hidden ? "false" : "true");
      if (adder.hidden) return;
      if (!results.children.length) searchNow();
      search.elements.find.focus({ preventScroll: true });
      adder.scrollIntoView({ block: "nearest" });
    });
    const refresh = async () => {
      const mine = ++refreshing;
      const u = new URL(location.href);
      for (const k of ["add", "find", "tag", "p", "story"]) u.searchParams.delete(k);
      const r = await fetch(u, { credentials: "same-origin" }).catch(() => null);
      if (!r?.ok || mine !== refreshing) return;
      const page = new DOMParser().parseFromString(await r.text(), "text/html");
      const days = page.getElementById("calendar-days");
      if (!days || mine !== refreshing) return;
      document.getElementById("calendar-days").replaceWith(days);
      const count = page.querySelector("[data-cal-count]").textContent;
      for (const c of document.querySelectorAll("[data-cal-count]")) c.textContent = count;
    };
    refreshing = 0;
    results.addEventListener("click", e => {
      const more = e.target.closest("[data-find-more]");
      if (!more || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      find(more.dataset.findMore, more);
    });
    // Put an event into this calendar or take it out: false if the server should explain instead.
    const send = async (url, calendar, on) => {
      const r = await fetch(`${url}?calendar=${calendar}`, {
        method: on ? "POST" : "DELETE",
        headers: {"x-csrftoken": csrf()},
        credentials: "same-origin",
      }).catch(() => null);
      if (!r?.ok || r.redirected) return false;
      const d = await r.json();
      for (const f of results.querySelectorAll("form[data-add-event]")) {
        if (f.dataset.addEvent !== url) continue;
        const b = f.querySelector("button");
        b.setAttribute("aria-pressed", on ? "true" : "false");
        b.textContent = on ? b.dataset.on : b.dataset.off;
        f.elements.on.value = on ? "0" : "1";
      }
      showClip(url, d.in);
      return d;
    };
    results.addEventListener("submit", async e => {
      const f = e.target.closest("form[data-add-event]");
      if (!f) return;
      e.preventDefault();
      const b = f.querySelector("button");
      if (b.getAttribute("aria-busy") === "true") return;  // not disabled: that would drop the focus
      b.setAttribute("aria-busy", "true");
      if (!await send(f.dataset.addEvent, f.elements.calendar_id.value, f.elements.on.value === "1")) { f.submit(); return; }
      b.removeAttribute("aria-busy");
      refresh();
    });
    // The ✕ on each line below. The lines are replaced by refresh(), so this listens above them.
    const removers = () => [...document.querySelectorAll("form[data-remove-event] button")];
    document.addEventListener("submit", async e => {
      const f = e.target.closest("form[data-remove-event]");
      if (!f) return;
      e.preventDefault();
      const b = f.querySelector("button"), at = removers().indexOf(b);
      if (b.getAttribute("aria-busy") === "true") return;
      b.setAttribute("aria-busy", "true");
      const url = f.dataset.removeEvent, calendar = f.elements.calendar_id.value;
      const d = await send(url, calendar, false);
      if (!d) { f.submit(); return; }
      const undo = document.createElement("button");
      undo.type = "button"; undo.className = "toast-action"; undo.textContent = toasts.dataset.undo;
      undo.addEventListener("click", async () => {
        undo.closest(".toast").remove();
        if (await send(url, calendar, true)) refresh(); else location.reload();
      });
      clipToast(toasts.dataset.unclipped, d.calendar, [undo]);
      const held = document.activeElement === b;
      f.closest("li").remove();
      await refresh();
      if (held) (removers()[at] || removers().at(-1))?.focus({ preventScroll: true });
    });
  }
  // Logged out: say what clipping is before the login page.
  const intro = document.getElementById("clip-intro");
  if (intro) {
    for (const a of document.querySelectorAll("a[data-clip-intro]")) {
      a.addEventListener("click", e => {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        intro.querySelector("[data-clip-name]").textContent = a.dataset.clipIntro;
        intro.querySelector("[data-clip-login]").href = a.href;
        intro.showModal();
      });
    }
  }

  // Follow buttons: forms to /mytoday/(un)subscribe; with JS they go to the API and flip in place.
  for (const f of document.querySelectorAll("form[data-follow]")) {
    f.addEventListener("submit", async e => {
      e.preventDefault();
      const b = f.querySelector("button");
      const on = b.getAttribute("aria-pressed") === "true";
      b.disabled = true;
      try {
        const r = await fetch(f.dataset.follow, {
          method: on ? "DELETE" : "POST",
          headers: {"x-csrftoken": csrf()},
          credentials: "same-origin",
        });
        if (!r.ok) { f.submit(); return; }  // let the server explain (a limit, a gone calendar)
        const d = await r.json();
        b.setAttribute("aria-pressed", d.following ? "true" : "false");
        b.querySelector("[data-follow-mark]").textContent = d.following ? "✓" : "+";
        b.querySelector("[data-follow-label]").textContent = d.following ? b.dataset.on : b.dataset.off;
        f.action = "/mytoday/" + (d.following ? "unsubscribe" : "subscribe");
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
    if (local !== key && !location.search) location.replace(location.pathname + "?d=" + local);  // keeps a /lt/ prefix
  }
  // /events?view=day without a day: UTC's today -> the browser's.
  const nudge = document.body.dataset.nudgeDay;
  if (nudge) {
    const d = new Date();
    const local = String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    if (local !== nudge) { const u = new URL(location.href); u.searchParams.set("day", local); location.replace(u); }
  }

  // Selects marked data-autosubmit (the footer language picker) submit on change; their
  // Save button is only for browsers without JS.
  for (const s of document.querySelectorAll("select[data-autosubmit]")) {
    s.addEventListener("change", () => s.form.submit());
    const button = s.form.querySelector("[data-autosubmit-button]");
    if (button) button.hidden = true;
  }

  // Filter inputs with a datalist submit as soon as a suggestion is picked.
  for (const i of document.querySelectorAll("input[data-autosubmit]")) {
    i.addEventListener("change", () => { if (!i.list || [...i.list.options].some(o => o.value === i.value) || i.value === "") i.form.submit(); });
  }

  // New-event form: default to the browser's today (the server only knows UTC's).
  const fresh = document.querySelector("form[data-prefill-today]");
  if (fresh) {
    const d = new Date();
    fresh.elements.month.value = d.getMonth() + 1;
    fresh.elements.day.value = d.getDate();
  }

  // Mass actions on /events: select events (or all of them), then add them to a calendar. A click
  // anywhere on a card but its links and buttons selects it. A mouse drag selects every card the
  // box between its start and the pointer touches, or deselects them if it began on a selected
  // one. Touch is left alone: there a drag scrolls.
  const bulk = document.getElementById("bulk");
  const list = document.querySelector("[data-pick-list]");
  if (bulk && list) {
    const boxes = [...list.querySelectorAll("input[data-sel]")];
    const all = bulk.querySelector("[data-select-all]");
    const count = bulk.querySelector("[data-selected-count]");
    const hint = bulk.querySelector("[data-select-hint]");
    const need = bulk.querySelector("[data-needs-selection]");
    const zero = count.textContent;  // "0 selected" in the page's language
    const sync = () => {
      const n = boxes.filter(b => b.checked).length;
      count.textContent = zero.replace("0", n);
      count.hidden = n === 0;
      hint.hidden = n > 0;
      need.disabled = n === 0;
      all.checked = n > 0 && n === boxes.length;
      all.indeterminate = n > 0 && n < boxes.length;
    };
    all.addEventListener("change", () => { for (const b of boxes) b.checked = all.checked; sync(); });
    for (const b of boxes) b.addEventListener("change", sync);
    list.classList.add("picking");
    sync();

    const own = "a, button, input, select, label, form";  // these keep their own click
    let drag = null, dragged = false;
    list.addEventListener("click", e => {
      const box = e.target.closest(".event-card")?.querySelector("[data-sel]");
      // not the end of a drag, nor of marking some text to copy
      if (!box || dragged || e.target.closest(own) || !getSelection().isCollapsed) return;
      box.checked = !box.checked;
      sync();
    });

    // Places are on the page, not the screen, so scrolling during a drag extends the box.
    const move = () => {
      const x = drag.x + scrollX, y = drag.y + scrollY;
      if (!drag.on) {
        // still within the card it began on: that marks text, or is just a click
        const c = drag.from;
        if (c ? x >= c.left && x <= c.right && y >= c.top && y <= c.bottom
              : Math.hypot(x - drag.x0, y - drag.y0) < 6) return;
        drag.on = dragged = true;
        list.classList.add("dragging");
        getSelection().removeAllRanges();
      }
      const left = Math.min(x, drag.x0), right = Math.max(x, drag.x0);
      const top = Math.min(y, drag.y0), bottom = Math.max(y, drag.y0);
      for (const c of drag.cards) {
        const hit = c.left <= right && c.right >= left && c.top <= bottom && c.bottom >= top;
        c.box.checked = hit ? drag.to : c.was;
      }
      sync();
    };
    const scroll = () => {  // near the top or bottom of the window
      if (!drag) return;
      const edge = 70, low = innerHeight - bulk.offsetHeight - edge;
      const by = drag.y < edge ? drag.y - edge : drag.y > low ? drag.y - low : 0;
      if (drag.on && by) scrollBy(0, Math.max(-18, Math.min(18, by / 4)));
      requestAnimationFrame(scroll);
    };
    const end = () => {
      drag = null;
      list.classList.remove("dragging");
    };
    list.addEventListener("pointerdown", e => {
      dragged = false;
      if (e.pointerType !== "mouse" || e.button !== 0 || e.target.closest(own)) return;
      const cards = boxes.map(box => {
        const r = box.closest(".event-card").getBoundingClientRect();
        return { box, was: box.checked, left: r.left + scrollX, right: r.right + scrollX, top: r.top + scrollY, bottom: r.bottom + scrollY };
      });
      const start = e.target.closest(".event-card")?.querySelector("[data-sel]");
      drag = {
        x: e.clientX, y: e.clientY, x0: e.clientX + scrollX, y0: e.clientY + scrollY,
        cards, from: cards.find(c => c.box === start), to: !start?.checked, on: false,
      };
      requestAnimationFrame(scroll);
    });
    addEventListener("pointermove", e => {
      if (!drag) return;
      if (!(e.buttons & 1)) { end(); return; }  // let go outside the window
      drag.x = e.clientX; drag.y = e.clientY;
      move();
    });
    addEventListener("scroll", () => { if (drag?.on) move(); }, { passive: true });
    addEventListener("pointerup", end);
    addEventListener("pointercancel", end);
    // pictures would start a drag of their own
    list.addEventListener("dragstart", e => { if (drag) e.preventDefault(); });
  }

  // Tag picker: type to find a tag from the fixed vocabulary, Enter/click adds it as a chip.
  // The real value lives in a hidden `tags` field (space separated); without JS the box
  // itself is submitted as `tag_entry` and the server splits it.
  // Fields that can be there several times (dates, countries, links): add a row, remove a row.
  for (const list of document.querySelectorAll("[data-rows]")) {
    const more = list.querySelector("[data-row-add]");
    const blank = list.querySelector("[data-row-blank]").content.firstElementChild;
    const rows = () => [...list.querySelectorAll("[data-row]")];
    const focus = row => row.querySelector("input, select").focus();
    const sync = () => {
      const all = rows();
      more.hidden = all.length >= Number(list.dataset.max);
      for (const r of all) r.querySelector("[data-row-remove]").hidden = all.length < 2;
    };
    more.addEventListener("click", () => {
      const row = blank.cloneNode(true);
      rows().at(-1).after(row);
      sync();
      focus(row);
    });
    list.addEventListener("click", e => {
      const gone = e.target.closest("[data-row-remove]");
      if (!gone) return;
      gone.closest("[data-row]").remove();
      sync();
      focus(rows().at(-1));
    });
    sync();
  }

  for (const picker of document.querySelectorAll("[data-tag-picker]")) {
    const hidden = picker.querySelector("input[type=hidden]");
    const entry = picker.querySelector("[data-tag-entry]");
    const chips = picker.querySelector("[data-tag-chips]");
    const options = [...picker.querySelectorAll("datalist option")];
    const allowed = new Set(options.map(o => o.value));
    // the tag's name in the page language (data-name) for chips; typing it works as well
    const names = new Map(options.map(o => [o.value, o.dataset.name || o.value]));
    const bySpoken = new Map(options.map(o => [(o.dataset.name || o.value).toLowerCase(), o.value]));
    const max = Number(picker.dataset.max || 5);
    const tags = () => hidden.value.split(/\s+/).filter(Boolean);
    const render = () => {
      chips.replaceChildren(...tags().map(t => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "tag-chip on"; b.textContent = (names.get(t) || t) + " ×"; b.title = picker.dataset.remove || "Remove";
        b.addEventListener("click", () => { hidden.value = tags().filter(x => x !== t).join(" "); render(); });
        return b;
      }));
    };
    const add = () => {
      let v = entry.value.trim().toLowerCase().replace(/,$/, "");
      v = bySpoken.get(v) || v;
      if (allowed.has(v) && !tags().includes(v) && tags().length < max) { hidden.value = [...tags(), v].join(" "); entry.value = ""; render(); }
      else if (v && !allowed.has(v)) entry.setCustomValidity(picker.dataset.invalid || "Pick a tag from the list");
    };
    entry.addEventListener("input", () => entry.setCustomValidity(""));
    entry.addEventListener("change", add);
    entry.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); } });
    render();
  }
})();

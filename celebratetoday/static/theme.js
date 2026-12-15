// Loaded synchronously in <head>: apply a saved light/dark choice before first paint.
// With nothing saved the stylesheet's prefers-color-scheme rule picks homes / homesdark.
try {
  var t = localStorage.getItem("theme");
  if (t === "celebrate" || t === "celebratedark") document.documentElement.dataset.theme = t;
} catch (e) {}

// Runs before first paint: apply a saved theme choice (no flash of the wrong theme).
try {
  var t = localStorage.getItem("fd-theme");
  if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
} catch (e) { /* storage blocked: follow the system setting */ }

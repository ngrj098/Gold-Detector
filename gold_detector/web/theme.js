/* Light / dark theme. Loaded in <head> (before the page paints) so there is no flash.
 * Dark is the default; the choice is remembered in this browser. */
"use strict";
(function () {
  const KEY = "gd.theme";
  const root = document.documentElement;
  const apply = (t) => {
    root.dataset.theme = t;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = t === "light" ? "#f5f6f8" : "#0b0c0f";
    document.querySelectorAll(".theme-toggle").forEach((b) => {
      const next = t === "light" ? "dark" : "light";
      b.setAttribute("aria-label", "Switch to " + next + " mode");
      b.title = "Switch to " + next + " mode";
    });
  };
  let theme = "dark";
  try { if (localStorage.getItem(KEY) === "light") theme = "light"; } catch (_) { /* private mode */ }
  apply(theme);
  document.addEventListener("DOMContentLoaded", () => {
    apply(theme);
    document.querySelectorAll(".theme-toggle").forEach((b) => b.addEventListener("click", () => {
      theme = theme === "light" ? "dark" : "light";
      try { localStorage.setItem(KEY, theme); } catch (_) { /* ignore */ }
      apply(theme);
    }));
  });
})();

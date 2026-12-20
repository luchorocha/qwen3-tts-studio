// Apply the preference before the first paint on both the studio and demo site.
(() => {
  const key = "qwen3-tts-theme";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const root = document.documentElement;

  function apply(value) {
    const mode = value === "light" || value === "dark" ? value : "auto";
    root.dataset.themeMode = mode;
    root.dataset.theme = mode === "auto" ? (system.matches ? "dark" : "light") : mode;
    const picker = document.querySelector("#theme-picker");
    if (picker) picker.value = mode;
    // Keep the browser chrome / installed-PWA status bar in sync.  The guard
    // keeps this file safe when copied to the static site (site/index.html),
    // which has no theme-color meta tag.
    const themeColor = document.querySelector('meta[name="theme-color"]');
    if (themeColor) {
      themeColor.setAttribute("content", root.dataset.theme === "light" ? "#f4f6fb" : "#0b1020");
    }
  }

  let saved;
  try {
    saved = localStorage.getItem(key);
  } catch {
    // Storage may be disabled.
  }
  apply(saved);
  system.addEventListener("change", () => apply(root.dataset.themeMode));
  document.addEventListener("DOMContentLoaded", () => apply(root.dataset.themeMode));
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) apply(event.newValue);
  });
  document.addEventListener("change", event => {
    if (event.target.id !== "theme-picker") return;
    const mode = event.target.value;
    apply(mode);
    try {
      if (mode === "auto") localStorage.removeItem(key);
      else localStorage.setItem(key, mode);
    } catch {
      // Keep the choice for this page even when storage is disabled.
    }
  });
})();

// The theme the reader chose, set before the page is drawn so it never
// flashes the other one: system (none set), light or dark.
(() => {
  try {
    const chosen = localStorage.getItem("airlock-theme");
    if (chosen === "light" || chosen === "dark") document.documentElement.dataset.theme = chosen;
  } catch {
    // Storage refused: the system's theme
  }
})();

const themeToggle = document.querySelector("[data-theme-toggle]");

if (themeToggle) {
  const setTheme = (theme) => {
    document.documentElement.dataset.theme = theme;
    const nextTheme = theme === "dark" ? "claro" : "oscuro";
    themeToggle.setAttribute("aria-label", `Cambiar a modo ${nextTheme}`);
    themeToggle.setAttribute("aria-pressed", String(theme === "dark"));
    themeToggle.title = `Cambiar a modo ${nextTheme}`;
    themeToggle.querySelector("span").textContent = theme === "dark" ? "☀" : "☾";
  };

  setTheme(document.documentElement.dataset.theme);
  themeToggle.addEventListener("click", () => {
    const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem("fundaprofaces-theme", theme);
    setTheme(theme);
  });
}

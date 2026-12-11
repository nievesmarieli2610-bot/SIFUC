document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-print]");
  if (!button) return;
  window.print();
});

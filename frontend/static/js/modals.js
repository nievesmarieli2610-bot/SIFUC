document.addEventListener("DOMContentLoaded", () => {
  document.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) return;
    const closeButton = event.target.closest("[data-dialog-close], [data-dialog-cancel]");
    closeButton?.closest("dialog")?.close();
    if (event.target instanceof HTMLDialogElement && event.target.classList.contains("modal")) {
      event.target.close();
    }
  });

  document.querySelectorAll("[data-open-dialog]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.openDialog);
      if (!dialog || typeof dialog.showModal !== "function") return;
      if (dialog.id === "product-dialog") {
        dialog.querySelector("form")?.reset();
        const title = dialog.querySelector("#product-dialog-title");
        if (title) title.textContent = "Nuevo producto";
      }
      dialog.showModal();
    });
  });

  document.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) return;
    const button = event.target.closest("[data-edit-product]");
    if (!button) return;
      const dialog = document.getElementById("product-dialog");
      if (!dialog) return;
      const title = dialog.querySelector("#product-dialog-title");
      const name = dialog.querySelector('[name="name"]');
      const originalCode = dialog.querySelector('[name="original_code"]');
      if (title) title.textContent = `Editar producto · ${button.dataset.editProduct}`;
      if (name) name.value = button.dataset.editProduct;
      if (originalCode) originalCode.value = button.dataset.editCode || "";
      ["code", "barcode", "category", "cost", "price", "stock", "minimum"].forEach((field) => {
        const input = dialog.querySelector(`[name="${field}"]`);
        if (input) input.value = button.dataset[`edit${field[0].toUpperCase()}${field.slice(1)}`] || "";
      });
      dialog.showModal();
  });

  document.querySelectorAll("[data-toast]").forEach((button) => {
    button.addEventListener("click", () => window.showToast(button.dataset.toast));
  });

  const menuToggle = document.querySelector("[data-menu-toggle]");
  const sidebar = document.getElementById("sidebar");
  menuToggle?.addEventListener("click", () => sidebar?.classList.toggle("open"));
  document.addEventListener("click", (event) => {
    if (window.innerWidth <= 800 && sidebar?.classList.contains("open") &&
        !sidebar.contains(event.target) && !menuToggle?.contains(event.target)) {
      sidebar.classList.remove("open");
    }
  });
});

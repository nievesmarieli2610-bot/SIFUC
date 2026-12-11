document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("purchase-form");
  if (!form) return;
  const dialog = form.closest("dialog");
  const tableBody = document.getElementById("purchases-table-body");
  const purchaseCount = document.getElementById("purchase-count");
  const formatMoney = (value) => Number(value).toLocaleString("es-VE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const showToast = (message, type = "success") => window.showToast(message, type);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const button = event.submitter || form.querySelector('[value="save"]');
    if (!button) return;
    button.disabled = true;
    try {
      const result = await window.apiRequest("/api/compras", {
        method: "POST",
        body: JSON.stringify({
          supplier: data.get("supplier"),
          code: data.get("code"),
          quantity: Number(data.get("quantity")),
          unit_cost: data.get("unit_cost"),
          method: data.get("method"),
        }),
      });

      const emptyRow = tableBody?.querySelector("tr td[colspan]")?.closest("tr");
      emptyRow?.remove();
      if (tableBody) {
        const row = document.createElement("tr");
        [
          result.number,
          result.date,
          result.supplier,
          String(result.count),
          `$ ${formatMoney(result.total)}`,
          `Bs. ${formatMoney(result.total_bs)}`,
          formatMoney(result.rate),
        ].forEach((value, index) => {
          const cell = document.createElement(index === 0 ? "th" : "td");
          if (index === 0) cell.scope = "row";
          cell.textContent = value;
          if (index === 0) cell.className = "table-link";
          if (index === 3 || index === 4 || index === 5) cell.classList.add("align-right");
          if (index === 4) cell.classList.add("amount");
          row.append(cell);
        });
        tableBody.prepend(row);
      }
      if (purchaseCount) {
        const count = Number(purchaseCount.dataset.count || 0) + 1;
        purchaseCount.dataset.count = String(count);
        purchaseCount.textContent = `${count} compras registradas`;
      }

      dialog?.close();
      form.reset();
      showToast(`Compra ${result.number} registrada; la existencia fue actualizada.`);
    } catch (error) {
      showToast(error.message || "No se pudo registrar la compra.", "error");
    } finally {
      button.disabled = false;
    }
  });
});

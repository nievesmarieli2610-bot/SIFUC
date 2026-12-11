document.addEventListener("DOMContentLoaded", () => {
  const dialog = document.getElementById("cancel-invoice-dialog");
  const form = document.getElementById("cancel-invoice-form");
  const openButton = document.querySelector("[data-open-cancel-dialog]");
  const closeButtons = document.querySelectorAll("[data-cancel-dialog]");
  const statusLabel = document.getElementById("ticket-state");
  const ticketStatus = document.getElementById("ticket-status");
  const showToast = (message, type = "success") => window.showToast(message, type);

  if (dialog && form) {
    openButton?.addEventListener("click", () => dialog.showModal());
    closeButtons.forEach((button) => button.addEventListener("click", () => dialog.close()));
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = form.querySelector('[type="submit"]');
      button.disabled = true;
      try {
        const result = await window.apiRequest(
          `/api/facturas/${encodeURIComponent(document.getElementById("ticket-number").textContent.trim())}/anular`,
          {
            method: "POST",
            body: JSON.stringify({ reason: new FormData(form).get("reason") }),
          },
        );

        statusLabel.textContent = "ESTADO: ANULADA";
        ticketStatus.hidden = false;
        ticketStatus.textContent = "COMPROBANTE ANULADO · INVENTARIO RESTITUIDO";
        openButton.disabled = true;
        openButton.textContent = "Comprobante anulado";
        form.reset();
        dialog.close();
        showToast(`Comprobante ${result.number} anulado. Los reembolsos quedan pendientes hasta registrar el pago real.`);
        window.setTimeout(() => window.location.reload(), 800);
      } catch (error) {
        showToast(error.message || "No se pudo anular el comprobante.", "error");
      } finally {
        button.disabled = false;
      }
    });
  }

  document.querySelectorAll(".refund-form").forEach((refundForm) => {
    refundForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = refundForm.querySelector('[type="submit"]');
      button.disabled = true;
      try {
        const values = new FormData(refundForm);
        await window.apiRequest(`/api/reembolsos/${encodeURIComponent(refundForm.dataset.refundId)}`, {
          method: "POST",
          body: JSON.stringify({
            refunded_at: values.get("refunded_at"),
            reference: values.get("reference"),
          }),
        });
        showToast("Reembolso registrado y contabilizado en caja.");
        window.location.reload();
      } catch (error) {
        showToast(error.message || "No se pudo registrar el reembolso.", "error");
        button.disabled = false;
      }
    });
  });
});

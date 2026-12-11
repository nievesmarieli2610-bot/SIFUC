document.addEventListener("DOMContentLoaded", () => {
  const formatRate = (value) => Number(value).toLocaleString("es-VE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  });
  const showToast = (message, type = "success") => window.showToast(message, type);
  const updateDisplayedRate = (rate, blocked = false) => {
    const currentRate = document.getElementById("current-rate-display");
    if (currentRate) {
      currentRate.textContent = blocked
        ? `Bloqueada · Bs. ${formatRate(rate)}`
        : `Bs. ${formatRate(rate)}`;
    }
  };

  const syncButton = document.getElementById("sync-rate-button");
  syncButton?.addEventListener("click", async () => {
    syncButton.disabled = true;
    syncButton.textContent = "Consultando…";
    try {
      const result = await window.apiRequest("/api/tasa/sincronizar", { method: "POST" });
      updateDisplayedRate(result.rate);
      showToast(`Tasa sincronizada: Bs. ${formatRate(result.rate)} por USD. Fuente: ${result.source}; dato del ${result.source_date}.`);
    } catch (error) {
      if (error.status === 409 && error.details?.rate) {
        updateDisplayedRate(error.details.rate, true);
        showToast(error.message, "warning");
      } else {
        showToast(error.message || "No se pudo sincronizar la tasa BCV.", "error");
      }
    } finally {
      syncButton.disabled = false;
      syncButton.textContent = "Sincronizar";
    }
  });

  const form = document.getElementById("rate-form");
  if (!form) return;
  const dialog = form.closest("dialog");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const button = event.submitter || form.querySelector('[value="save"]');
    if (!button) return;
    button.disabled = true;
    try {
      const result = await window.apiRequest("/api/tasa", {
        method: "POST",
        body: JSON.stringify({ date: data.get("date"), rate: data.get("rate") }),
      });

      const formattedRate = formatRate(result.rate);
      updateDisplayedRate(result.rate);

      const reportEnd = document.querySelector('[name="hasta"]')?.value;
      const ratesBody = document.getElementById("report-rates-body");
      if (ratesBody && reportEnd >= result.date) {
        ratesBody.querySelector("tr td[colspan]")?.closest("tr")?.remove();
        let row = [...ratesBody.rows].find((item) => item.cells[0]?.textContent === result.date);
        if (!row) {
          row = ratesBody.insertRow();
          row.insertCell();
          row.insertCell();
          row.insertCell();
        }
        row.cells[0].textContent = result.date;
        row.cells[1].textContent = `Bs. ${formattedRate}`;
        row.cells[2].textContent = "MANUAL_AUDITADO";
      }

      if (reportEnd === result.date) {
        const reportRate = document.querySelector(".report-kpis > div:last-child strong");
        if (reportRate) reportRate.textContent = `Bs. ${formattedRate}`;
      }

      dialog?.close();
      form.reset();
      showToast(`Tasa del día actualizada: Bs. ${formattedRate}.`);
    } catch (error) {
      showToast(error.message || "No se pudo registrar la tasa.", "error");
    } finally {
      button.disabled = false;
    }
  });
});

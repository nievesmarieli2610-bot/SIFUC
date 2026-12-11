document.addEventListener("DOMContentLoaded", () => {
  const panel = document.querySelector("[data-cash-rate]");
  if (!panel) return;
  const rows = [...panel.querySelectorAll("[data-cash-row]")];
  const rate = Number(panel.dataset.cashRate);
  const overall = document.getElementById("cash-difference");
  const note = document.getElementById("cash-difference-note");
  const parseCents = (value) => {
    const parsed = Number(String(value).replace(",", "."));
    return Number.isFinite(parsed) ? Math.round(parsed * 100) : 0;
  };
  const formatCents = (value, currency) => {
    const absolute = Math.abs(value);
    const sign = value < 0 ? "−" : "";
    return `${sign}${currency === "VES" ? "Bs. " : "$ "}${Math.floor(absolute / 100).toLocaleString("es-VE")},${String(absolute % 100).padStart(2, "0")}`;
  };
  const counts = () => Object.fromEntries(rows.map((row) => [
    row.dataset.method,
    row.querySelector("[data-counted]")?.value ?? row.dataset.expected,
  ]));
  const updateDifference = () => {
    let usdCents = 0;
    let hasDifference = false;
    for (const row of rows) {
      const input = row.querySelector("[data-counted]");
      const expected = parseCents(row.dataset.expected);
      // Counted is physical money: never below 0 in UI.
      let counted = input ? parseCents(input.value) : expected;
      if (counted < 0) {
        counted = 0;
        if (input) input.value = "0.00";
      }
      const difference = counted - expected;
      hasDifference ||= difference !== 0;
      const currency = row.dataset.currency;
      usdCents += currency === "VES" && rate > 0
        ? Math.round(difference * 100 / rate)
        : currency === "USD" ? difference : 0;
      const output = row.querySelector("[data-difference]");
      if (output) {
        output.textContent = formatCents(difference, currency);
        output.classList.toggle("negative", difference < 0);
        output.classList.toggle("positive", difference > 0);
      }
    }
    if (overall) overall.textContent = formatCents(usdCents, "USD");
    if (note) note.textContent = hasDifference
      ? "Hay diferencias; explica el motivo antes de confirmar."
      : "La caja está cuadrada.";
  };
  rows.forEach((row) => row.querySelector("[data-counted]")?.addEventListener("input", updateDifference));

  panel.querySelectorAll("[data-cash-action]").forEach((button) => {
    button.addEventListener("click", async () => {
      const action = button.dataset.cashAction;
      const observations = document.getElementById("cash-observations")?.value.trim() || "";
      const openingUsd = panel.querySelector('[name="opening_usd"]')?.value || "0";
      const openingBs = panel.querySelector('[name="opening_bs"]')?.value || "0";
      const payload = { observations, opening_usd: openingUsd, opening_bs: openingBs, counts: counts() };
      let endpoint = "/api/caja/borrador";
      if (action === "confirm") {
        endpoint = "/api/caja/cierre";
      }
      button.disabled = true;
      try {
        const result = await window.apiRequest(endpoint, {
          method: "POST",
          body: JSON.stringify(payload),
        });
        const message = action === "confirm"
          ? `Cierre ${result.number} confirmado; quedó inmutable.`
          : `Borrador ${result.number} guardado.`;
        window.showToast(message);
        if (action === "confirm") {
          panel.querySelectorAll("[data-cash-action]").forEach((control) => control.remove());
          const status = panel.querySelector(".card-heading .badge");
          if (status) status.textContent = "CONFIRMADO";
        }
      } catch (error) {
        window.showToast(error.message, "error");
      } finally {
        button.disabled = false;
      }
    });
  });
  updateDifference();
});

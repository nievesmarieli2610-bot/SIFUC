document.addEventListener("DOMContentLoaded", () => {
  const filters = document.getElementById("expenses-filters");
  const results = document.getElementById("expenses-results");
  if (!filters || !results) return;

  const tableHead = document.getElementById("expenses-table-head");
  const tableBody = document.getElementById("operations-table-body");
  const title = document.getElementById("expenses-results-title");
  const description = document.getElementById("expenses-results-description");
  const count = document.getElementById("expenses-results-count");
  const totalLabel = document.getElementById("expenses-total-label");
  const totalValue = document.getElementById("expenses-total-value");
  const pageSummary = document.getElementById("expenses-page-summary");
  const pageNumber = document.getElementById("expenses-page-number");
  const previousPage = document.getElementById("expenses-page-prev");
  const nextPage = document.getElementById("expenses-page-next");
  const pageSize = 20;
  let expenses = [];
  let shrinkages = [];
  let activeView = "expenses";
  let currentPage = 1;
  let requestController;

  const formatMoney = (value) => Number(value || 0).toLocaleString("es-VE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  const appendCell = (row, value, className = "") => {
    const cell = document.createElement("td");
    cell.textContent = value === null || value === undefined || value === "" ? "—" : value;
    if (className) cell.className = className;
    row.append(cell);
  };

  const appendHeaders = (labels) => {
    const row = document.createElement("tr");
    labels.forEach((label, index) => {
      const heading = document.createElement("th");
      heading.scope = "col";
      heading.textContent = label;
      if (index === labels.length - 1) heading.classList.add("align-right");
      row.append(heading);
    });
    tableHead.replaceChildren(row);
  };

  const currentRows = () => activeView === "expenses" ? expenses : shrinkages;

  const render = () => {
    const rows = currentRows();
    const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
    currentPage = Math.min(currentPage, totalPages);
    const offset = (currentPage - 1) * pageSize;
    const visibleRows = rows.slice(offset, offset + pageSize);
    const isExpenseView = activeView === "expenses";

    title.textContent = isExpenseView ? "Gastos operativos" : "Mermas de inventario";
    description.textContent = isExpenseView
      ? "Pagos que no corresponden a compras de inventario."
      : "Salidas justificadas del inventario registradas en el período.";
    results.setAttribute("aria-labelledby", isExpenseView ? "expenses-tab-operating" : "expenses-tab-shrinkage");
    count.textContent = `${rows.length} ${rows.length === 1 ? "registro" : "registros"}`;
    appendHeaders(isExpenseView
      ? ["FECHA", "CONCEPTO", "CATEGORÍA", "MÉTODO DE PAGO", "MONTO"]
      : ["FECHA", "PRODUCTO", "CANTIDAD", "MOTIVO", "REGISTRADO POR"]);
    tableBody.replaceChildren();

    visibleRows.forEach((item) => {
      const row = document.createElement("tr");
      if (isExpenseView) {
        appendCell(row, item.date);
        const concept = document.createElement("td");
        const strong = document.createElement("strong");
        strong.textContent = item.concept;
        concept.append(strong);
        row.append(concept);
        appendCell(row, item.category);
        appendCell(row, item.method);
        appendCell(row, `$ ${formatMoney(item.amount)}`, "align-right amount");
      } else {
        appendCell(row, item.date);
        appendCell(row, `${item.product} · ${item.product_code}`);
        appendCell(row, `−${item.quantity}`, "align-right negative");
        appendCell(row, item.reason);
        appendCell(row, item.user);
      }
      tableBody.append(row);
    });

    if (!rows.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.className = "equipment-empty";
      cell.colSpan = 5;
      cell.textContent = isExpenseView
        ? "No hay gastos registrados en este período."
        : "No hay mermas registradas en este período.";
      row.append(cell);
      tableBody.append(row);
    }

    const total = isExpenseView
      ? rows.reduce((sum, item) => sum + Number(item.amount || 0), 0)
      : rows.reduce((sum, item) => sum + Number(item.quantity || 0), 0);
    totalLabel.textContent = isExpenseView ? "Total de gastos del período" : "Unidades dadas de baja";
    totalValue.textContent = isExpenseView ? `$ ${formatMoney(total)}` : String(total);
    totalValue.classList.toggle("amount", isExpenseView);
    totalValue.classList.toggle("negative", !isExpenseView);

    pageSummary.textContent = rows.length
      ? `Mostrando ${offset + 1}–${Math.min(offset + pageSize, rows.length)} de ${rows.length}`
      : "Sin resultados";
    pageNumber.textContent = `${currentPage} / ${totalPages}`;
    previousPage.disabled = currentPage <= 1;
    nextPage.disabled = currentPage >= totalPages;
  };

  const loadData = async () => {
    requestController?.abort();
    requestController = new AbortController();
    const params = new URLSearchParams(new FormData(filters));
    for (const [key, value] of [...params.entries()]) {
      if (!value) params.delete(key);
    }
    description.textContent = "Actualizando registros…";
    try {
      const response = await fetch(`${filters.dataset.endpoint}?${params}`, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: requestController.signal,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "No fue posible consultar gastos y mermas.");
      expenses = data.expenses;
      shrinkages = data.shrinkages;
      document.getElementById("expenses-tab-count").textContent = expenses.length;
      document.getElementById("shrinkages-tab-count").textContent = shrinkages.length;
      currentPage = 1;
      render();
    } catch (error) {
      if (error.name === "AbortError") return;
      description.textContent = error.message;
      window.showToast(error.message, "error");
    }
  };

  filters.addEventListener("submit", (event) => {
    event.preventDefault();
    loadData();
  });
  filters.addEventListener("reset", () => window.setTimeout(loadData, 0));
  filters.querySelectorAll("input[type='date']").forEach((input) => {
    input.addEventListener("change", loadData);
  });
  document.addEventListener("expenses:updated", loadData);

  document.querySelectorAll("[data-expenses-view]").forEach((tab) => {
    tab.addEventListener("click", () => {
      activeView = tab.dataset.expensesView;
      currentPage = 1;
      document.querySelectorAll("[data-expenses-view]").forEach((candidate) => {
        const selected = candidate === tab;
        candidate.classList.toggle("selected", selected);
        candidate.setAttribute("aria-selected", String(selected));
      });
      render();
    });
  });
  previousPage.addEventListener("click", () => {
    if (currentPage > 1) {
      currentPage -= 1;
      render();
    }
  });
  nextPage.addEventListener("click", () => {
    currentPage += 1;
    render();
  });

  loadData();
});

document.addEventListener("DOMContentLoaded", () => {
  const filters = document.getElementById("equipment-filters");
  const tableHead = document.getElementById("equipment-table-head");
  const tableBody = document.getElementById("equipment-table-body");
  const results = document.getElementById("equipment-results");
  const summary = document.getElementById("equipment-results-summary");
  const count = document.getElementById("equipment-results-count");
  const pageSummary = document.getElementById("equipment-page-summary");
  const pageNumber = document.getElementById("equipment-page-number");
  const previousPage = document.getElementById("equipment-page-prev");
  const nextPage = document.getElementById("equipment-page-next");
  const resultTitle = document.getElementById("equipment-results-title");
  const equipmentCodeInput = document.getElementById("loan-equipment-code");
  const equipmentIdInput = document.getElementById("loan-equipment-id");
  const equipmentStatus = document.getElementById("loan-equipment-status");
  const canReturnLoans = results?.dataset.canReturn === "true";
  const pageSize = 20;
  const viewTitles = {
    all: "Inventario General",
    loaned: "Equipos Prestados",
    repair: "Mantenimiento / Reparación",
    retired: "Desincorporados / Bajas",
    history: "Historial de Entradas y Salidas",
  };
  let equipmentRows = [];
  let loanRows = [];
  let availableEquipment = [];
  let activeView = "all";
  let currentPage = 1;
  let requestController;

  const addCell = (row, value, className = "") => {
    const cell = document.createElement("td");
    if (className) cell.className = className;
    if (value instanceof Node) cell.append(value);
    else cell.textContent = value || "—";
    row.append(cell);
    return cell;
  };

  const addHeading = (labels) => {
    const row = document.createElement("tr");
    labels.forEach((label) => {
      const heading = document.createElement("th");
      heading.scope = "col";
      heading.textContent = label;
      row.append(heading);
    });
    tableHead.replaceChildren(row);
  };

  const badge = (text, kind) => {
    const element = document.createElement("span");
    element.className = `badge ${kind}`;
    element.textContent = text || "—";
    return element;
  };

  const makeLink = (text, href) => {
    const link = document.createElement("a");
    link.className = "btn btn-secondary btn-sm";
    link.href = href;
    link.textContent = text;
    return link;
  };

  const currentRows = () => {
    if (activeView === "loaned") return loanRows.filter((loan) => loan.status === "PRESTADO");
    if (activeView === "history") return loanRows;
    if (activeView === "repair") {
      return equipmentRows.filter((item) => ["Dañado", "Reparar"].includes(item.state) || item.availability === "EN REPARACIÓN");
    }
    if (activeView === "retired") {
      return equipmentRows.filter((item) => item.state === "Desincorporar" || item.availability === "DESINCORPORADO");
    }
    return equipmentRows;
  };

  const appendEquipmentRow = (item) => {
    const row = document.createElement("tr");
    addCell(row, `${item.code}\n${item.inventory_number || "Sin Nº de inventario"}`, "code-cell");
    const description = document.createElement("span");
    description.className = "equipment-cell-description";
    const name = document.createElement("strong");
    name.textContent = item.name;
    const details = document.createElement("small");
    details.textContent = [item.manufacturer, item.model, item.type].filter(Boolean).join(" · ") || "Sin detalles";
    description.append(name, details);
    addCell(row, description);
    addCell(row, `Serie: ${item.serial_number || "—"}\nUC: ${item.serial_uc || "—"}`);
    addCell(row, badge(item.state, ["Dañado", "Desincorporar"].includes(item.state) ? "badge-danger" : item.state === "Reparar" ? "badge-warn" : "badge-success"));
    addCell(row, item.location || "Sin ubicación");
    addCell(row, badge(item.availability, item.availability === "DISPONIBLE" ? "badge-success" : item.availability === "DESINCORPORADO" ? "badge-danger" : "badge-warn"));
    addCell(row, item.condition_notes || item.observations || "—");
    tableBody.append(row);
  };

  const appendLoanRow = (loan, history) => {
    const row = document.createElement("tr");
    const dateText = history
      ? `Salida: ${loan.loaned_at}\nDevolución: ${loan.returned_at || "Pendiente"}`
      : `${loan.number}\n${loan.loaned_at}`;
    addCell(row, dateText);
    addCell(row, `${loan.equipment_code} · ${loan.equipment_name}`);
    addCell(row, `${loan.recipient_name}\n${loan.recipient_identity} · ${loan.recipient_contact}`);
    if (history) {
      addCell(row, `Entrega: ${loan.condition_at_delivery || "—"}\nRegreso: ${loan.condition_at_return || "Pendiente"}`);
    } else {
      addCell(row, loan.delivered_by);
      addCell(row, loan.expected_return_date || "—");
    }
    addCell(row, badge(loan.status, loan.status === "PRESTADO" ? "badge-warn" : "badge-success"));
    const actions = document.createElement("div");
    actions.className = "loan-actions";
    actions.append(makeLink("Constancia", `/prestamos/${encodeURIComponent(loan.id)}/constancia`));
    if (canReturnLoans && loan.status === "PRESTADO") {
      const returnButton = document.createElement("button");
      returnButton.className = "btn btn-primary btn-sm";
      returnButton.type = "button";
      returnButton.dataset.returnLoan = loan.id;
      returnButton.textContent = "Registrar devolución";
      actions.append(returnButton);
    }
    addCell(row, actions);
    tableBody.append(row);
  };

  const render = () => {
    const rows = currentRows();
    const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
    currentPage = Math.min(currentPage, totalPages);
    const start = (currentPage - 1) * pageSize;
    const visibleRows = rows.slice(start, start + pageSize);
    resultTitle.textContent = viewTitles[activeView];
    results.setAttribute("aria-labelledby", `equipment-tab-${activeView === "all" ? "all" : activeView}`);
    summary.textContent = activeView === "history"
      ? "Trazabilidad de entregas y devoluciones."
      : activeView === "loaned"
        ? "Equipos con un préstamo activo y sus receptores."
        : "Resultados según los filtros seleccionados.";
    count.textContent = `${rows.length} ${rows.length === 1 ? "registro" : "registros"}`;
    tableBody.replaceChildren();

    if (activeView === "loaned" || activeView === "history") {
      addHeading(activeView === "history"
        ? ["SALIDA / DEVOLUCIÓN", "EQUIPO", "RECIBE", "CONDICIÓN", "ESTADO", "ACCIONES"]
        : ["PRÉSTAMO / FECHA", "EQUIPO", "RECIBE", "ENTREGA", "DEVOLUCIÓN PREVISTA", "ESTADO", "ACCIONES"]);
      visibleRows.forEach((loan) => appendLoanRow(loan, activeView === "history"));
    } else {
      addHeading(["CÓDIGO / INVENTARIO", "EQUIPO", "SERIES", "ESTADO FÍSICO", "UBICACIÓN", "DISPONIBILIDAD", "OBSERVACIONES"]);
      visibleRows.forEach(appendEquipmentRow);
    }

    if (!rows.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.className = "equipment-empty";
      cell.colSpan = activeView === "loaned" ? 7 : activeView === "history" ? 6 : 7;
      cell.textContent = "No se encontraron registros para los filtros seleccionados.";
      row.append(cell);
      tableBody.append(row);
    }
    const first = rows.length ? start + 1 : 0;
    const last = Math.min(start + pageSize, rows.length);
    pageSummary.textContent = rows.length ? `Mostrando ${first}–${last} de ${rows.length}` : "Sin resultados";
    pageNumber.textContent = `${currentPage} / ${totalPages}`;
    previousPage.disabled = currentPage <= 1;
    nextPage.disabled = currentPage >= totalPages;
  };

  const updateLoanEquipmentOptions = () => {
    const datalist = document.getElementById("available-equipment-codes");
    if (!datalist) return;
    datalist.replaceChildren();
    availableEquipment.forEach((item) => {
      const option = document.createElement("option");
      option.value = item.code;
      option.dataset.equipmentId = item.id;
      option.dataset.equipmentName = item.name;
      datalist.append(option);
    });
  };

  const loadData = async () => {
    requestController?.abort();
    requestController = new AbortController();
    const params = new URLSearchParams(new FormData(filters));
    for (const [key, value] of [...params.entries()]) {
      if (!value) params.delete(key);
    }
    summary.textContent = "Actualizando registros…";
    try {
      const response = await fetch(`/api/prestamos/inventario?${params}`, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: requestController.signal,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "No fue posible consultar el inventario.");
      equipmentRows = data.equipment;
      loanRows = data.loans;
      availableEquipment = data.available_equipment;
      updateLoanEquipmentOptions();
      currentPage = 1;
      render();
    } catch (error) {
      if (error.name === "AbortError") return;
      summary.textContent = error.message;
      window.showToast(error.message, "error");
    }
  };

  filters?.addEventListener("submit", (event) => {
    event.preventDefault();
    loadData();
  });
  filters?.addEventListener("reset", () => window.setTimeout(loadData, 0));
  filters?.querySelectorAll("select, input[type='date']").forEach((input) => {
    input.addEventListener("change", loadData);
  });
  let searchTimer;
  filters?.elements.q?.addEventListener("input", () => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(loadData, 250);
  });

  document.querySelectorAll("[data-equipment-view]").forEach((tab) => {
    tab.addEventListener("click", () => {
      activeView = tab.dataset.equipmentView;
      currentPage = 1;
      document.querySelectorAll("[data-equipment-view]").forEach((candidate) => {
        const selected = candidate === tab;
        candidate.classList.toggle("is-active", selected);
        candidate.setAttribute("aria-selected", String(selected));
      });
      render();
    });
  });
  previousPage?.addEventListener("click", () => {
    if (currentPage > 1) {
      currentPage -= 1;
      render();
    }
  });
  nextPage?.addEventListener("click", () => {
    currentPage += 1;
    render();
  });

  document.querySelectorAll("[data-open-dialog]").forEach((button) => {
    button.addEventListener("click", () => document.getElementById(button.dataset.openDialog)?.showModal());
  });
  document.querySelectorAll("[data-dialog-close], [data-dialog-cancel]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });

  const findAvailableEquipment = () => {
    const code = equipmentCodeInput?.value.trim().toUpperCase();
    const option = [...(document.getElementById("available-equipment-codes")?.options || [])]
      .find((item) => item.value.trim().toUpperCase() === code);
    if (!option) {
      if (equipmentIdInput) equipmentIdInput.value = "";
      if (equipmentStatus) equipmentStatus.textContent = code ? "No se encontró un equipo disponible con ese código." : "";
      return false;
    }
    equipmentIdInput.value = option.dataset.equipmentId;
    equipmentStatus.textContent = `${option.dataset.equipmentName} · ${option.value} seleccionado`;
    return true;
  };
  equipmentCodeInput?.addEventListener("input", findAvailableEquipment);
  equipmentCodeInput?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      findAvailableEquipment();
    }
  });

  const submitForm = (form, endpoint, message, validate = () => true) => {
    form?.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!validate()) {
        window.showToast("Escanea, escribe o selecciona un código de equipo disponible.", "warning");
        equipmentCodeInput?.focus();
        return;
      }
      const button = form.querySelector('[type="submit"]');
      button.disabled = true;
      try {
        await window.apiRequest(endpoint, {
          method: "POST",
          body: JSON.stringify(Object.fromEntries(new FormData(form))),
        });
        form.closest("dialog")?.close();
        form.reset();
        if (equipmentIdInput) equipmentIdInput.value = "";
        if (equipmentStatus) equipmentStatus.textContent = "";
        window.showToast(message);
        await loadData();
      } catch (error) {
        window.showToast(error.message, "error");
      } finally {
        button.disabled = false;
      }
    });
  };
  submitForm(document.getElementById("equipment-form"), "/api/equipos-prestables", "Equipo guardado en el inventario de préstamos.");
  submitForm(document.getElementById("loan-form"), "/api/prestamos", "Préstamo registrado. Ya puedes imprimir su constancia.", findAvailableEquipment);

  tableBody?.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-return-loan]");
    if (!button) return;
    const condition = window.prompt("Condición del equipo al devolverlo:");
    if (condition === null) return;
    if (!condition.trim()) {
      window.showToast("Describe la condición del equipo al devolverlo.", "warning");
      return;
    }
    const observations = window.prompt("Observaciones de la devolución (opcional):") || "";
    const state = window.prompt("Estado al devolver (Bueno, Dañado, Reparar, Desincorporar):", "Bueno");
    if (state === null) return;
    if (!["Bueno", "Dañado", "Reparar", "Desincorporar"].includes(state.trim())) {
      window.showToast("Selecciona un estado válido.", "warning");
      return;
    }
    button.disabled = true;
    try {
      await window.apiRequest(`/api/prestamos/${button.dataset.returnLoan}/devolucion`, {
        method: "POST",
        body: JSON.stringify({ condition_at_return: condition, observations, state: state.trim() }),
      });
      window.showToast("Devolución registrada.");
      await loadData();
    } catch (error) {
      window.showToast(error.message, "error");
      button.disabled = false;
    }
  });

  loadData();
});

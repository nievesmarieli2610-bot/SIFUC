document.addEventListener("DOMContentLoaded", () => {
  const toast = (message, type = "success") => window.showToast(message, type);
  const submitJsonForm = (form, endpoint, method, onSuccess) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (event.submitter?.value !== "save") {
        form.closest("dialog")?.close();
        return;
      }
      const button = event.submitter;
      button.disabled = true;
      try {
        const values = Object.fromEntries(new FormData(form).entries());
        const result = await window.apiRequest(endpoint(values), {
          method: method(values),
          body: JSON.stringify(values),
        });
        onSuccess(result, values);
        form.closest("dialog")?.close();
        form.reset();
      } catch (error) {
        toast(error.message, "error");
      } finally {
        button.disabled = false;
      }
    });
  };
  const cell = (row, value, className = "") => {
    const item = row.insertCell();
    item.textContent = value ?? "";
    if (className) item.className = className;
    return item;
  };
  const money = (value) => Number(value || 0).toLocaleString("es-VE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const createEditButton = (product) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "icon-button";
    button.title = "Editar producto";
    button.textContent = "✎";
    Object.assign(button.dataset, {
      editProduct: product.name,
      editCode: product.code,
      editBarcode: product.barcode || "",
      editCategory: product.category,
      editCost: product.cost,
      editPrice: product.price,
      editStock: product.stock,
      editMinimum: product.minimum,
    });
    return button;
  };
  const syncProductRow = (product) => {
    const table = document.querySelector("#products-table tbody");
    if (!table) return;
    let row = [...table.querySelectorAll("[data-product-row]")]
      .find((item) => item.dataset.code === product.code);
    if (!row) {
      row = document.createElement("tr");
      row.dataset.productRow = "";
      table.append(row);
    }
    row.dataset.name = product.name.toLowerCase();
    row.dataset.code = product.code.toLowerCase();
    row.dataset.originalCode = product.code;
    row.dataset.barcode = product.barcode || "";
    row.dataset.category = product.category;
    row.replaceChildren();
    const nameCell = row.insertCell();
    const nameWrap = document.createElement("span");
    nameWrap.className = "product-cell";
    const name = document.createElement("strong");
    name.textContent = product.name;
    nameWrap.append(name);
    nameCell.append(nameWrap);
    cell(row, `${product.code} ${product.barcode || ""}`);
    cell(row, product.category);
    cell(row, `$ ${money(product.cost)}`, "align-right");
    cell(row, `$ ${money(product.price)}`, "align-right amount");
    cell(row, `${product.stock} · mín. ${product.minimum}`, "align-right");
    cell(row, product.active ? (Number(product.stock) <= Number(product.minimum) ? "Stock bajo" : "Disponible") : "Archivado");
    const actions = cell(row, "");
    actions.className = "row-actions";
    actions.append(createEditButton(product));
    const adjust = document.createElement("button");
    adjust.type = "button";
    adjust.className = "icon-button";
    adjust.textContent = "±";
    adjust.dataset.adjustCode = product.code;
    adjust.dataset.openDialog = "adjust-dialog";
    actions.append(adjust);
    const count = document.getElementById("product-count");
    const visible = document.getElementById("visible-product-count");
    if (count) count.textContent = String(table.querySelectorAll("[data-product-row]").length);
    if (visible) visible.textContent = count?.textContent || "0";
  };

  const productForm = document.getElementById("product-form");
  if (productForm) {
    submitJsonForm(
      productForm,
      (data) => data.original_code
        ? `/api/productos/${encodeURIComponent(data.original_code)}`
        : "/api/productos",
      (data) => data.original_code ? "PUT" : "POST",
      (product) => {
        syncProductRow(product);
        toast(`Producto ${product.code} guardado.`);
      },
    );
  }

  const adjustmentForm = document.getElementById("adjust-form");
  if (adjustmentForm) {
    submitJsonForm(
      adjustmentForm,
      () => "/api/inventario/ajustes",
      () => "POST",
      (product) => {
        syncProductRow(product);
        toast("Movimiento de inventario registrado.");
      },
    );
  }

  const expenseForm = document.getElementById("expense-form");
  if (expenseForm) {
    submitJsonForm(expenseForm, () => "/api/egresos", () => "POST", (expense) => {
      const body = document.getElementById("expenses-table-body");
      if (body) {
        body.querySelector("tr td[colspan]")?.closest("tr")?.remove();
        const row = body.insertRow(0);
        cell(row, expense.date);
        cell(row, expense.concept);
        cell(row, expense.category);
        cell(row, expense.method);
        cell(row, `$ ${money(expense.amount)}`, "align-right amount");
      }
      toast("Gasto registrado.");
    });
  }

  const shrinkageForm = document.getElementById("shrinkage-form");
  if (shrinkageForm) {
    submitJsonForm(shrinkageForm, () => "/api/mermas", () => "POST", (result) => {
      const body = document.querySelector("#shrinkages tbody");
      if (body) {
        const row = body.insertRow(0);
        cell(row, result.date);
        cell(row, result.product.name);
        cell(row, `−${result.quantity}`, "align-right negative");
        cell(row, result.reason);
        cell(row, "Registrado");
      }
      toast("Merma registrada y stock actualizado.");
    });
  }

  document.addEventListener("click", async (event) => {
    if (!(event.target instanceof Element)) return;
    const adjustButton = event.target.closest("[data-adjust-code]");
    if (adjustButton) {
      const select = document.querySelector('#adjust-form [name="code"]');
      if (select) select.value = adjustButton.dataset.adjustCode;
      const dialog = document.getElementById("adjust-dialog");
      if (dialog && !dialog.open) dialog.showModal();
    }
    const archiveButton = event.target.closest("[data-archive-product]");
    if (archiveButton && window.confirm(`¿Archivar el producto ${archiveButton.dataset.archiveProduct}?`)) {
      try {
        await window.apiRequest(`/api/productos/${encodeURIComponent(archiveButton.dataset.archiveProduct)}`, { method: "DELETE" });
        const row = archiveButton.closest("[data-product-row]");
        const status = row?.cells[6];
        if (status) status.textContent = "Archivado";
        row?.querySelectorAll("[data-edit-product], [data-adjust-code], [data-archive-product]")
          .forEach((button) => button.remove());
        toast("Producto archivado.");
      } catch (error) {
        toast(error.message, "error");
      }
    }
  });

  const companyForm = document.getElementById("company-form");
  if (companyForm) {
    companyForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (event.submitter?.value !== "save") {
        companyForm.closest("dialog")?.close();
        return;
      }
      const button = event.submitter;
      button.disabled = true;
      try {
        const values = Object.fromEntries(new FormData(companyForm).entries());
        values.payment_mobile = {
          bank: values.payment_bank,
          bank_code: values.payment_bank_code,
          phone: values.payment_phone.replace(/[\s-]/g, ""),
          identity: values.payment_identity.replace(/[\s-]/g, "").toUpperCase(),
        };
        delete values.payment_bank;
        delete values.payment_bank_code;
        delete values.payment_phone;
        delete values.payment_identity;
        const result = await window.apiRequest("/api/empresa", {
          method: "PUT",
          body: JSON.stringify(values),
        });
        for (const [key, value] of Object.entries(result.company)) {
          const display = document.querySelector(`[data-company-field="${key}"]`);
          if (display && typeof value === "string") display.textContent = value;
        }
        for (const [key, value] of Object.entries(result.company.payment_mobile)) {
          const input = companyForm.elements.namedItem(`payment_${key}`);
          if (input) input.value = value;
        }
        companyForm.closest("dialog")?.close();
        toast("Datos institucionales guardados.");
      } catch (error) {
        toast(error.message, "error");
      } finally {
        button.disabled = false;
      }
    });
  }
});

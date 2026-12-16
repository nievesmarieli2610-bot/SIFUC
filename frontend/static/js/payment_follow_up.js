(() => {
  const isAdmin = Boolean(document.currentScript && document.currentScript.dataset.isAdmin === "true");

document.addEventListener("DOMContentLoaded", () => {
  const paymentMethods = ["Pago Móvil", "Efectivo", "Transferencia", "Otro"];
  const canonicalMethod = (method) => ({
    "Pago Móvil": "Pago Móvil",
    "Efectivo": "Efectivo USD",
    "Transferencia": "Transferencia",
    "Otro": "Punto de Venta",
  })[method] || method;
  const bolivarMethods = new Set(["Pago Móvil", "Transferencia"]);

  function updatePaymentForm(form) {
    const method = form.querySelector('[name="method"]');
    const amount = form.querySelector('[name="amount"]');
    const customer = form.querySelector('[name="customer"]');
    const phone = form.querySelector('[name="customer_phone"]');
    const reference = form.querySelector('[name="reference"]');
    const hint = form.querySelector("[data-amount-hint]");
    const isMobilePayment = method.value === "Pago Móvil";
    const inBolivars = bolivarMethods.has(method.value);

    amount.placeholder = inBolivars ? "Monto Bs." : "Monto USD";
    if (hint) hint.textContent = `Abono en ${inBolivars ? "Bs." : "USD"}`;
    customer.required = isMobilePayment;
    phone.required = isMobilePayment;
    phone.placeholder = isMobilePayment
      ? "Teléfono requerido para seguimiento"
      : "Teléfono comprador (opcional)";
    reference.required = ["Pago Móvil", "Transferencia"].includes(method.value);
    reference.placeholder = reference.required ? "Referencia requerida" : "Referencia (opcional)";
  }

  function appendCell(row, value) {
    const cell = document.createElement("td");
    cell.textContent = value === null || value === undefined ? "—" : value;
    row.append(cell);
    return cell;
  }

  function appendEmptyRow(tbody, columnCount, message) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = columnCount;
    cell.textContent = message;
    row.append(cell);
    tbody.replaceChildren(row);
  }

  function createActionButton(label, attributes, className = "btn btn-primary btn-sm") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = className;
    button.textContent = label;
    Object.assign(button.dataset, attributes);
    return button;
  }

  function createPaymentForm(invoice) {
    const form = document.createElement("form");
    form.className = "follow-up-payment-form";
    form.dataset.addPayment = invoice.number;

    const method = document.createElement("select");
    method.name = "method";
    method.setAttribute("aria-label", "Método de pago");
    paymentMethods.forEach((value) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value;
      method.append(option);
    });

    const amount = document.createElement("input");
    amount.name = "amount";
    amount.type = "number";
    amount.min = "0.01";
    amount.step = "0.01";
    amount.required = true;
    amount.placeholder = "Monto USD";

    const hint = document.createElement("small");
    hint.dataset.amountHint = "";
    hint.textContent = "Abono en USD";

    const customer = document.createElement("input");
    customer.name = "customer";
    customer.type = "text";
    customer.maxLength = 150;
    customer.value = invoice.customer || "";
    customer.placeholder = "Nombre comprador";

    const phone = document.createElement("input");
    phone.name = "customer_phone";
    phone.type = "tel";
    phone.maxLength = 50;
    phone.value = invoice.phone || "";
    phone.placeholder = "Teléfono comprador";

    const reference = document.createElement("input");
    reference.name = "reference";
    reference.maxLength = 80;
    reference.placeholder = "Referencia (Pago Móvil)";

    const submit = document.createElement("button");
    submit.className = "btn btn-primary btn-sm";
    submit.type = "submit";
    submit.textContent = "Guardar abono";

    form.append(method, amount, hint, customer, phone, reference, submit);
    updatePaymentForm(form);
    return form;
  }

  async function refreshSections() {
    const followUpData = await window.apiRequest("/api/facturas/seguimiento-pagos");
    const paymentsBody = document.querySelector("#follow-up-payments");
    const callsBody = document.querySelector("#follow-up-calls");
    const invoicesBody = document.querySelector("#open-invoices");
    const pendingCount = document.querySelector(".pending-count");

    if (paymentsBody) {
      if (pendingCount) pendingCount.textContent = followUpData.payments.length;
      if (!followUpData.payments.length) {
        appendEmptyRow(paymentsBody, 6, "No hay pagos pendientes de validación.");
      } else {
        const rows = followUpData.payments.map((payment) => {
          const row = document.createElement("tr");
          const dateCell = appendCell(row, payment.paid_at);
          const invoiceNumber = document.createElement("span");
          invoiceNumber.className = "table-sub";
          invoiceNumber.textContent = payment.invoice_number;
          dateCell.append(document.createElement("br"), invoiceNumber);
          appendCell(row, payment.customer);
          appendCell(row, payment.phone || "—");
          const amountCell = appendCell(row, `${payment.amount} ${payment.currency}`);
          const equivalent = document.createElement("span");
          equivalent.className = "table-sub";
          equivalent.textContent = `USD ${payment.equivalent_usd}`;
          amountCell.append(document.createElement("br"), equivalent);
          appendCell(row, payment.reference || "—");

          const actions = document.createElement("td");
          if (isAdmin) {
            const buttonGroup = document.createElement("div");
            buttonGroup.className = "loan-actions";
            buttonGroup.append(
              createActionButton("Validar", {
                validatePayment: payment.id,
                accepted: "true",
              }),
              createActionButton("Rechazar", {
                validatePayment: payment.id,
                accepted: "false",
              }, "btn btn-secondary btn-sm"),
            );
            actions.append(buttonGroup);
          } else {
            actions.textContent = "Por revisar";
          }
          row.append(actions);
          return row;
        });
        paymentsBody.replaceChildren(...rows);
      }
    }

    if (callsBody) {
      if (!followUpData.calls.length) {
        appendEmptyRow(callsBody, 6, "No hay clientes pendientes de llamada.");
      } else {
        const rows = followUpData.calls.map((invoice) => {
          const row = document.createElement("tr");
          appendCell(row, invoice.number);
          appendCell(row, invoice.customer);
          appendCell(row, invoice.phone || "—");
          appendCell(row, `USD ${invoice.paid_total}`);
          appendCell(row, `USD ${invoice.balance}`);
          const action = document.createElement("td");
          if (isAdmin) {
            action.append(createActionButton("Registrar llamada", {
              markCalled: invoice.number,
            }));
          } else {
            action.textContent = "Pendiente";
          }
          row.append(action);
          return row;
        });
        callsBody.replaceChildren(...rows);
      }
    }

    if (invoicesBody) {
      if (!followUpData.open_invoices.length) {
        appendEmptyRow(invoicesBody, 7, "No hay comprobantes con saldo pendiente.");
      } else {
        const rows = followUpData.open_invoices.map((invoice) => {
          const row = document.createElement("tr");
          const invoiceCell = appendCell(row, invoice.number);
          const customer = document.createElement("span");
          customer.className = "table-sub";
          customer.textContent = invoice.customer;
          invoiceCell.append(document.createElement("br"), customer);
          appendCell(row, invoice.phone || "—");
          appendCell(row, `USD ${invoice.total}`);
          appendCell(row, `USD ${invoice.paid_total}`);
          appendCell(row, `USD ${invoice.balance}`);
          appendCell(row, invoice.payment_due_date || "—");
          const paymentCell = document.createElement("td");
          paymentCell.textContent = "Saldo pendiente";
          if (isAdmin) paymentCell.replaceChildren(createPaymentForm(invoice));
          row.append(paymentCell);
          return row;
        });
        invoicesBody.replaceChildren(...rows);
      }
    }
  }

  document.querySelectorAll("[data-add-payment]").forEach(updatePaymentForm);

  document.addEventListener("change", (event) => {
    if (event.target instanceof Element && event.target.matches('[data-add-payment] [name="method"]')) {
      updatePaymentForm(event.target.closest("[data-add-payment]"));
    }
  });

  document.addEventListener("submit", async (event) => {
    if (!(event.target instanceof HTMLFormElement) || !event.target.matches("[data-add-payment]")) return;
    event.preventDefault();
    const form = event.target;
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    try {
      const formData = Object.fromEntries(new FormData(form));
      formData.method = canonicalMethod(formData.method);
      await window.apiRequest(`/api/facturas/${encodeURIComponent(form.dataset.addPayment)}/pagos`, {
        method: "POST",
        body: JSON.stringify(formData),
      });
      await refreshSections();
      window.showToast("Abono registrado correctamente", "success");
    } catch (error) {
      window.showToast(error.message, "error");
      button.disabled = false;
    }
  });

  document.addEventListener("click", async (event) => {
    if (!(event.target instanceof Element)) return;
    const button = event.target.closest("[data-validate-payment], [data-mark-called]");
    if (!button) return;
    button.disabled = true;

    try {
      if (button.matches("[data-validate-payment]")) {
        await window.apiRequest(
          `/api/pagos/${encodeURIComponent(button.dataset.validatePayment)}/validar`,
          {
            method: "POST",
            body: JSON.stringify({ accepted: button.dataset.accepted === "true" }),
          },
        );
        await refreshSections();
        window.showToast("Pago validado correctamente", "success");
      } else {
        await window.apiRequest(
          `/api/facturas/${encodeURIComponent(button.dataset.markCalled)}/llamada`,
          {
            method: "POST",
            body: JSON.stringify({}),
          },
        );
        await refreshSections();
        window.showToast("Llamada registrada correctamente", "success");
      }
    } catch (error) {
      window.showToast(error.message, "error");
      button.disabled = false;
    }
  });
  });
})();

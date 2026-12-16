document.addEventListener("DOMContentLoaded", () => {
  const search = document.getElementById("product-search");
  const category = document.getElementById("category-filter");
  const status = document.getElementById("status-filter");
  const productRows = [...document.querySelectorAll("[data-product-row]")];
  const updateProductList = () => {
    const query = search?.value.trim().toLowerCase() || "";
    const selectedCategory = category?.value || "";
    const selectedStatus = status?.value || "";
    let visible = 0;
    productRows.forEach((row) => {
      const matchText = `${row.dataset.name} ${row.dataset.code} ${row.dataset.barcode}`.includes(query);
      const matchCategory = !selectedCategory || row.dataset.category === selectedCategory;
      const matchStatus = !selectedStatus || row.dataset.status === selectedStatus;
      row.hidden = !(matchText && matchCategory && matchStatus);
      if (!row.hidden) visible += 1;
    });
    const count = document.getElementById("visible-product-count");
    const label = document.getElementById("product-count");
    if (count) count.textContent = String(visible);
    if (label) label.textContent = String(visible);
  };
  search?.addEventListener("input", updateProductList);
  category?.addEventListener("change", updateProductList);
  status?.addEventListener("change", updateProductList);

  const kardexSearch = document.getElementById("kardex-search");
  const kardexFilter = document.getElementById("kardex-filter");
  const kardexProduct = document.getElementById("kardex-product");
  const kardexRows = [...document.querySelectorAll("[data-kardex-row]")];
  const updateKardex = () => {
    const query = kardexSearch?.value.trim().toLowerCase() || "";
    const type = kardexFilter?.value || "";
    const product = kardexProduct?.value || "";
    let visible = 0;
    kardexRows.forEach((row) => {
      const match = (!query || row.dataset.search.includes(query)) &&
        (!type || row.dataset.kind === type) &&
        (!product || row.dataset.product === product);
      row.hidden = !match;
      if (match) visible += 1;
    });
    const count = document.getElementById("kardex-count");
    if (count) count.textContent = String(visible);
  };
  kardexSearch?.addEventListener("input", updateKardex);
  kardexFilter?.addEventListener("change", updateKardex);
  kardexProduct?.addEventListener("change", updateKardex);

  const pos = document.querySelector("[data-pos]");
  if (!pos) return;

  const rateMilli = Number(pos.dataset.rate);
  const cart = new Map();
  const paymentMethods = JSON.parse(document.getElementById("payment-methods").textContent);
  const paymentDestinations = JSON.parse(document.getElementById("payment-destinations").textContent);
  let payments = [{ method: paymentMethods[0], amountUsdCents: 0, reference: "" }];
  const cartItems = document.getElementById("cart-items");
  const totalLabel = document.getElementById("cart-total");
  const subtotalLabel = document.getElementById("cart-subtotal");
  const bsLabel = document.getElementById("cart-bs-total");
  const checkout = document.querySelector("[data-checkout]");
  const paymentLines = document.getElementById("payment-lines");
  const formatCents = (cents, prefix = "$ ") => {
    const rounded = Math.max(0, Math.round(cents));
    return `${prefix}${Math.floor(rounded / 100).toLocaleString("es-VE")},${String(rounded % 100).padStart(2, "0")}`;
  };
  const formatMoney = (cents) => formatCents(cents);
  const formatBs = (cents) => formatCents(cents, "Bs. ");
  const formatEditableAmount = (cents) =>
    `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, "0")}`;
  const totals = () => {
    let subtotal = 0;
    cart.forEach((line) => {
      subtotal += line.price * line.quantity;
    });
    return { subtotal, total: subtotal };
  };
  const totalDueCents = () => totals().total;
  const paymentAmountUsd = (payment) => payment.amountUsdCents;
  const totalPaidCents = () => payments.reduce((sum, payment) => sum + paymentAmountUsd(payment), 0);

  const parseCents = (value) => {
    const match = value.trim().replace(",", ".").match(/^(\d+)(?:\.(\d{0,2}))?$/);
    if (!match) return null;
    return Number(match[1]) * 100 + Number(`${match[2] || ""}00`.slice(0, 2));
  };
  const VES_METHODS = ["Pago Móvil", "Transferencia"];
  const canonicalMethod = (method) => ({
    "Pago Móvil": "Pago Móvil",
    "Efectivo": "Efectivo USD",
    "Transferencia": "Transferencia",
    "Otro": "Punto de Venta",
  })[method] || method;
  const amountForMethod = (payment) => VES_METHODS.includes(payment.method)
    ? Math.round(payment.amountUsdCents * rateMilli / 1000)
    : payment.amountUsdCents;
  const currencyForMethod = (method) => VES_METHODS.includes(method) ? "Bs. " : "$ ";
  const amountLabelForMethod = (method) => VES_METHODS.includes(method) ? "Monto recibido (Bs.)" : "Monto recibido (USD)";

  const showMessage = (message, type = "success") => window.showToast(message, type);
  const showInvoiceLink = (number, ticketUrl) => {
    const successPanel = document.getElementById("invoice-success");
    const message = document.getElementById("invoice-success-message");
    const link = document.getElementById("invoice-ticket-link");
    if (!successPanel || !message || !link) {
      showMessage(`Factura ${number} emitida, pero no se pudo mostrar el acceso al comprobante.`, "error");
      return;
    }
    message.textContent = `Factura ${number} emitida correctamente.`;
    link.href = ticketUrl;
    link.textContent = `Ver comprobante ${number}`;
    successPanel.hidden = false;
    successPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };

  const updatePaymentStatus = () => {
    const due = totalDueCents();
    const paid = totalPaidCents();
    const remaining = due - paid;
    const dueLabel = document.getElementById("payment-due-total");
    const remainingLabel = document.getElementById("payment-remaining");
    const balance = document.querySelector(".payment-balance");
    const validation = document.getElementById("payment-validation");
    if (dueLabel) dueLabel.textContent = formatMoney(due);
    if (remainingLabel) remainingLabel.textContent = formatMoney(Math.abs(remaining));
    balance?.classList.toggle("is-covered", due > 0 && remaining === 0);
    balance?.classList.toggle("is-over", remaining < 0);
    if (balance && remaining < 0) {
      const label = balance.querySelector("span");
      if (label) label.textContent = "Exceso";
    } else if (balance) {
      const label = balance.querySelector("span");
      if (label) label.textContent = "Saldo pendiente";
    }

    const missingReference = payments.some((payment) =>
      ["Pago Móvil", "Transferencia"].includes(payment.method) &&
      payment.amountUsdCents > 0 &&
      !payment.reference.trim(),
    );
    const valid = due > 0 && remaining >= 0 && !missingReference;
    if (validation) {
      validation.classList.toggle("is-valid", valid);
      validation.classList.toggle("is-invalid", due > 0 && !valid);
      if (due === 0) validation.textContent = "Agrega productos para habilitar el pago.";
      else if (missingReference) validation.textContent = "Completa la referencia de Pago Móvil o Transferencia.";
      else if (remaining > 0) validation.textContent = `Factura con saldo pendiente de ${formatMoney(remaining)}.`;
      else if (remaining < 0) validation.textContent = `El pago excede el total por ${formatMoney(-remaining)}.`;
      else validation.textContent = "Factura pagada completamente.";
    }
    if (checkout) checkout.disabled = !valid;
  };

  const destinationValue = (destination, key, fallback) => destination?.[key] || fallback;
  const createDestinationItem = (container, label, value) => {
    const item = document.createElement("div");
    const caption = document.createElement("small");
    caption.textContent = label;
    const detail = document.createElement("strong");
    detail.textContent = value;
    item.append(caption, detail);
    container.append(item);
  };

  const renderPaymentLines = () => {
    if (!paymentLines) return;
    paymentLines.replaceChildren();
    payments.forEach((payment, index) => {
      const row = document.createElement("div");
      row.className = "payment-line";

      const heading = document.createElement("div");
      heading.className = "payment-line-heading";
      const method = document.createElement("select");
      method.setAttribute("aria-label", `Método de pago ${index + 1}`);
      paymentMethods.forEach((name) => {
        const option = document.createElement("option");
        option.value = name;
        option.textContent = name;
        option.selected = name === payment.method;
        method.append(option);
      });
      method.addEventListener("change", () => {
        payment.method = method.value;
        renderPaymentLines();
        updatePaymentStatus();
      });
      heading.append(method);

      if (payments.length > 1) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "icon-button";
        remove.textContent = "×";
        remove.setAttribute("aria-label", `Quitar método ${index + 1}`);
        remove.addEventListener("click", () => {
          payments.splice(index, 1);
          renderPaymentLines();
          updatePaymentStatus();
        });
        heading.append(remove);
      }
      row.append(heading);

      const amountLabel = document.createElement("label");
      amountLabel.className = "payment-amount-field";
      amountLabel.append(document.createTextNode(amountLabelForMethod(payment.method)));
      const amountInput = document.createElement("input");
      amountInput.type = "text";
      amountInput.inputMode = "decimal";
      amountInput.autocomplete = "off";
      amountInput.value = formatEditableAmount(amountForMethod(payment));
      amountInput.setAttribute("aria-label", `${amountLabelForMethod(payment.method)} para ${payment.method}`);
      const equivalent = document.createElement("small");
      equivalent.className = "payment-usd-equivalent";
      const refreshEquivalent = () => {
        equivalent.textContent = payment.method === "Efectivo Bs"
          ? `Equivale a ${formatMoney(payment.amountUsdCents)}`
          : `Equivale a ${formatBs(Math.round(payment.amountUsdCents * rateMilli / 1000))}`;
      };
      amountInput.addEventListener("input", () => {
        const enteredCents = parseCents(amountInput.value);
        if (enteredCents !== null) {
          payment.amountUsdCents = payment.method === "Efectivo Bs"
            ? Math.round(enteredCents * 1000 / rateMilli)
            : enteredCents;
        }
        refreshEquivalent();
        updatePaymentStatus();
      });
      amountLabel.append(amountInput, equivalent);
      row.append(amountLabel);
      refreshEquivalent();

      if (["Pago Móvil", "Transferencia"].includes(payment.method)) {
        const destination = paymentDestinations?.[payment.method] || {};
        const destinationConfigured = payment.method === "Pago Móvil"
          ? Boolean(destination.bank && destination.phone && destination.identity)
          : Boolean(destination.bank && destination.account);
        const details = document.createElement("div");
        details.className = "payment-destination";
        createDestinationItem(details, "BANCO", destinationValue(destination, "bank", "No configurado"));
        if (destination.bank_code) createDestinationItem(details, "CÓDIGO BANCARIO", destination.bank_code);
        if (payment.method === "Transferencia") {
          createDestinationItem(details, "CUENTA", destinationValue(destination, "account", "No indicada"));
        }
        createDestinationItem(details, "TELÉFONO", destinationValue(destination, "phone", "No indicado"));
        createDestinationItem(details, "RIF / CÉDULA", destinationValue(destination, "identity", "No indicado"));
        row.append(details);
        const demoNote = document.createElement("small");
        demoNote.className = "payment-demo-note";
        demoNote.textContent = destinationConfigured
          ? "Verifica los datos del destinatario antes de confirmar el pago."
          : "Datos no configurados. Solicita a un usuario autorizado que los registre en Empresa; ingresa aquí la referencia del pago.";
        row.append(demoNote);

        const referenceLabel = document.createElement("label");
        referenceLabel.className = "payment-reference";
        referenceLabel.textContent = "Referencia del pago realizado por el cliente";
        const referenceInput = document.createElement("input");
        referenceInput.type = "text";
        referenceInput.maxLength = 30;
        referenceInput.placeholder = "Ingresa el número de referencia";
        referenceInput.value = payment.reference;
        referenceInput.setAttribute("aria-label", "Referencia del pago realizado por el cliente");
        referenceInput.addEventListener("input", () => {
          referenceInput.value = referenceInput.value.replace(/[^0-9]/g, "");
          payment.reference = referenceInput.value.trim();
          updatePaymentStatus();
        });
        referenceLabel.append(referenceInput);
        row.append(referenceLabel);
      }
      paymentLines.append(row);
    });
  };

  const refreshCart = () => {
    if (!cartItems) return;
    if (!cart.size) {
      cartItems.innerHTML = '<div class="cart-empty"><span>▣</span><strong>Tu carrito está vacío</strong><small>Selecciona productos del catálogo para comenzar.</small></div>';
    } else {
      cartItems.replaceChildren();
      cart.forEach((line, id) => {
        const row = document.createElement("div");
        row.className = "cart-line";
        const description = document.createElement("div");
        const name = document.createElement("div");
        name.className = "cart-line-name";
        name.textContent = line.name;
        const controls = document.createElement("div");
        controls.className = "cart-line-controls";
        const minus = document.createElement("button");
        minus.className = "qty-button";
        minus.type = "button";
        minus.textContent = "−";
        minus.setAttribute("aria-label", `Quitar una unidad de ${line.name}`);
        minus.addEventListener("click", () => changeQuantity(id, -1));
        const quantity = document.createElement("span");
        quantity.className = "qty-number";
        quantity.textContent = String(line.quantity);
        const plus = document.createElement("button");
        plus.className = "qty-button";
        plus.type = "button";
        plus.textContent = "+";
        plus.setAttribute("aria-label", `Agregar una unidad de ${line.name}`);
        plus.addEventListener("click", () => changeQuantity(id, 1));
        const remove = document.createElement("button");
        remove.className = "remove-item";
        remove.type = "button";
        remove.textContent = "Quitar";
        remove.addEventListener("click", () => { cart.delete(id); updateCart(); });
        controls.append(minus, quantity, plus, remove);
        description.append(name, controls);
        const price = document.createElement("span");
        price.className = "cart-line-price";
        price.textContent = formatMoney(line.price * line.quantity);
        row.append(description, price);
        cartItems.append(row);
      });
    }
  };

  const updateCart = () => {
    const t = totals();
    if (subtotalLabel) subtotalLabel.textContent = formatMoney(t.subtotal);
    if (totalLabel) totalLabel.textContent = formatMoney(t.total);
    if (bsLabel) bsLabel.textContent = formatBs(Math.round(t.total * rateMilli / 1000));
    if (payments.length === 1) payments[0].amountUsdCents = t.total;
    refreshCart();
    renderPaymentLines();
    updatePaymentStatus();
  };

  const changeQuantity = (id, delta) => {
    const line = cart.get(id);
    if (!line) return;
    const next = line.quantity + delta;
    if (next <= 0) cart.delete(id);
    else if (next <= line.stock) line.quantity = next;
    else showMessage(`Existencia disponible: ${line.stock} unidades.`, "warning");
    updateCart();
  };

  document.querySelectorAll("[data-pos-product]").forEach((button) => {
    button.addEventListener("click", () => {
      const id = button.dataset.id;
      const line = cart.get(id);
      const stock = Number(button.dataset.stock);
      if (line && line.quantity >= stock) {
        showMessage(`Existencia disponible: ${stock} unidades.`, "warning");
        return;
      }
      if (line) line.quantity += 1;
      else cart.set(id, {
        code: button.dataset.id,
        name: button.dataset.name,
        price: Number(button.dataset.price),
        stock,
        quantity: 1,
      });
      updateCart();
    });
  });

  const posSearch = document.getElementById("pos-search");
  posSearch?.addEventListener("input", () => {
    const query = posSearch.value.trim().toLowerCase();
    document.querySelectorAll("[data-pos-product]").forEach((button) => {
      button.hidden = !`${button.dataset.name} ${button.dataset.code} ${button.dataset.barcode}`.toLowerCase().includes(query);
    });
  });

  document.querySelector("[data-add-payment]")?.addEventListener("click", () => {
    if (payments.length >= 5) {
    showMessage("Puedes combinar hasta cinco métodos de pago.", "warning");
      return;
    }
    const remaining = Math.max(0, totalDueCents() - totalPaidCents());
    payments.push({ method: paymentMethods[0], amountUsdCents: remaining, reference: "" });
    renderPaymentLines();
    updatePaymentStatus();
  });

  document.querySelector("[data-clear-cart]")?.addEventListener("click", () => {
    cart.clear();
    payments = [{ method: paymentMethods[0], amountUsdCents: 0, reference: "" }];
    updateCart();
  });
  checkout?.addEventListener("click", () => {
    if (checkout.disabled) return;
    const customer = document.getElementById("invoice-customer")?.value.trim();
    if (!customer) {
      showMessage("Indica el nombre del cliente.", "warning");
      return;
    }
    const invoice = {
      customer,
      customer_phone: document.getElementById("invoice-customer-phone")?.value.trim() || "",
      payment_due_date: document.getElementById("invoice-payment-due-date")?.value || null,
      items: [...cart.values()].map((line) => ({
          code: line.code,
          quantity: line.quantity,
      })),
      payments: payments.filter((payment) => payment.amountUsdCents > 0).map((payment) => {
        const destination = paymentDestinations[payment.method] || {};
        return {
          method: canonicalMethod(payment.method),
            amount: formatEditableAmount(amountForMethod(payment)),
            currency: currencyForMethod(payment.method).trim(),
            reference: payment.reference,
            bank: destination.bank || "",
            phone: destination.phone || "",
            identity: destination.identity || "",
            account: destination.account || "",
        };
      }),
    };
    try {
      checkout.disabled = true;
      window.apiRequest("/api/facturas", {
        method: "POST",
        body: JSON.stringify(invoice),
      }).then((result) => {
        const stockByCode = new Map(result.stock_updates.map((item) => [item.code, item.stock]));
        document.querySelectorAll("[data-pos-product]").forEach((product) => {
          const stock = stockByCode.get(product.dataset.code);
          if (stock === undefined) return;
          product.dataset.stock = String(stock);
          const details = product.querySelector("small");
          if (details) details.textContent = `${product.dataset.code} · ${stock} disponibles`;
          product.disabled = stock < 1;
        });
        cart.clear();
        payments = [{ method: paymentMethods[0], amountUsdCents: 0, reference: "" }];
        document.getElementById("invoice-customer").value = "Consumidor final";
        document.getElementById("invoice-customer-phone").value = "";
        document.getElementById("invoice-payment-due-date").value = "";
        updateCart();
        showInvoiceLink(result.number, result.ticket_url);
        showMessage(`Comprobante ${result.number} emitido; el inventario fue actualizado.`);
      }).catch((error) => {
        showMessage(error.message, "error");
        checkout.disabled = false;
      });
    } catch (error) {
      showMessage(error.message || "No se pudo preparar el comprobante.", "error");
      checkout.disabled = false;
    }
  });

  updateCart();
});

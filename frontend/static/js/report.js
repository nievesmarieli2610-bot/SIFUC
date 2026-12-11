document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("report-filter-form");
  if (!form) return;

  let pendingRequest;
  const showError = (message) => window.showToast(message, "error");

  const loadReport = async (url, updateHistory) => {
    pendingRequest?.abort();
    pendingRequest = new AbortController();
    const response = await fetch(url, {
      headers: { "X-Requested-With": "XMLHttpRequest" },
      signal: pendingRequest.signal,
    });
    if (!response.ok) throw new Error("No se pudo actualizar el reporte.");

    const responseDocument = new DOMParser().parseFromString(await response.text(), "text/html");
    const nextResults = responseDocument.getElementById("report-results");
    const currentResults = window.document.getElementById("report-results");
    const nextForm = responseDocument.getElementById("report-filter-form");
    if (!nextResults || !currentResults || !nextForm) {
      throw new Error("La respuesta no contiene el reporte actualizado.");
    }

    for (const field of form.elements) {
      if (field.name && nextForm.elements.namedItem(field.name)) {
        field.value = nextForm.elements.namedItem(field.name).value;
      }
    }
    currentResults.replaceWith(nextResults);

    const printLink = window.document.getElementById("report-print-link");
    if (printLink) {
      const printUrl = new URL(printLink.href, window.location.href);
      printUrl.search = new URL(url, window.location.href).search;
      printLink.href = printUrl;
    }

    const currentError = window.document.getElementById("report-filter-error");
    const nextError = responseDocument.getElementById("report-filter-error");
    if (currentError && nextError) {
      currentError.hidden = nextError.hidden;
      currentError.querySelector("span:last-child").textContent =
        nextError.querySelector("span:last-child").textContent;
    }
    if (updateHistory) window.history.pushState({}, "", url);
  };

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const url = new URL(form.action, window.location.href);
    new FormData(form).forEach((value, key) => url.searchParams.set(key, value));
    loadReport(url, true).catch((error) => {
      if (error.name !== "AbortError") showError(error.message);
    });
  });

  form.querySelector('[name="tipo"]')?.addEventListener("change", () => form.requestSubmit());

  window.addEventListener("popstate", () => {
    loadReport(window.location.href, false).catch((error) => {
      if (error.name !== "AbortError") showError(error.message);
    });
  });
});

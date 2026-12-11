(() => {
  const token = document.querySelector('meta[name="csrf-token"]')?.content;

  window.showToast = (message, type = "success") => {
    const region = document.getElementById("toast-region") ||
      document.getElementById("ticket-toast");
    if (!region) return;
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    if (region.id === "ticket-toast") toast.classList.add("ticket-toast-message");
    toast.setAttribute("role", type === "error" ? "alert" : "status");
    const text = document.createElement("span");
    text.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Cerrar notificación");
    close.textContent = "×";
    close.addEventListener("click", () => toast.remove());
    toast.append(text, close);
    region.append(toast);
    window.setTimeout(() => toast.remove(), 9000);
  };

  document.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) return;
    event.target.closest(".toast-close")?.closest(".toast")?.remove();
  });
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".toast-region .toast").forEach((toast) => {
      window.setTimeout(() => toast.remove(), 9000);
    });
  });

  window.apiRequest = async (url, options = {}) => {
    const headers = new Headers(options.headers || {});
    if (options.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    if (token && !headers.has("X-CSRFToken")) headers.set("X-CSRFToken", token);
    const response = await fetch(url, { ...options, headers });
    if (response.status === 204) return null;
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(result.error || "La solicitud no pudo completarse.");
      error.status = response.status;
      error.details = result;
      throw error;
    }
    return result;
  };
})();

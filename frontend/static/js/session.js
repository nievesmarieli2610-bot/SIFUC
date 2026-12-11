document.addEventListener("DOMContentLoaded", () => {
  if (document.body.dataset.sessionActive !== "true") return;

  const idleTimeout = Number(document.body.dataset.sessionTimeoutMs);
  if (!Number.isFinite(idleTimeout) || idleTimeout <= 0) {
    throw new Error("El tiempo límite de sesión no es válido.");
  }
  const serverPingInterval = 60_000;
  let lastActivity = Date.now();
  let lastServerPing = lastActivity;
  let idleTimer;

  const showError = (message) => window.showToast(message, "error");

  const expireSession = () => window.location.replace("/");
  const scheduleExpiration = () => {
    window.clearTimeout(idleTimer);
    idleTimer = window.setTimeout(expireSession, Math.max(0, idleTimeout - (Date.now() - lastActivity)));
  };

  const pingServer = async () => {
    await window.apiRequest("/api/actividad", {
      method: "POST",
      keepalive: true,
    });
  };

  const recordActivity = () => {
    const now = Date.now();
    if (now - lastActivity >= idleTimeout) {
      expireSession();
      return;
    }
    lastActivity = now;
    scheduleExpiration();
    if (now - lastServerPing >= serverPingInterval) {
      lastServerPing = now;
      pingServer().catch((error) => {
        if (error.message.includes("sesión") || error.message.includes("iniciar sesión")) expireSession();
        else showError(error.message);
      });
    }
  };

  ["pointerdown", "keydown", "input", "touchstart", "wheel"].forEach((eventName) => {
    document.addEventListener(eventName, recordActivity, { passive: true });
  });
  document.addEventListener("scroll", recordActivity, { capture: true, passive: true });
  scheduleExpiration();
});

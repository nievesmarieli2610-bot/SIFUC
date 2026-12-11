document.addEventListener("DOMContentLoaded", () => {
  const equipmentCodeInput = document.getElementById("loan-equipment-code");
  const equipmentIdInput = document.getElementById("loan-equipment-id");
  const equipmentStatus = document.getElementById("loan-equipment-status");

  const findAvailableEquipment = () => {
    const code = equipmentCodeInput?.value.trim().toUpperCase();
    const option = [...(document.getElementById("available-equipment-codes")?.options || [])]
      .find((item) => item.value.trim().toUpperCase() === code);
    if (!option) {
      if (equipmentIdInput) equipmentIdInput.value = "";
      if (equipmentStatus) {
        equipmentStatus.textContent = code ? "No se encontró un equipo disponible con ese código." : "";
      }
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
        window.showToast(message);
        window.location.reload();
      } catch (error) {
        window.showToast(error.message, "error");
        button.disabled = false;
      }
    });
  };

  submitForm(document.getElementById("equipment-form"), "/api/equipos-prestables", "Equipo guardado en el inventario de préstamos.");
  submitForm(
    document.getElementById("loan-form"),
    "/api/prestamos",
    "Préstamo registrado. Ya puedes imprimir su constancia.",
    findAvailableEquipment,
  );

  document.querySelectorAll("[data-return-loan]").forEach((button) => {
    button.addEventListener("click", async () => {
      const condition = window.prompt("Condición del equipo al devolverlo:");
      if (condition === null) return;
      if (!condition.trim()) {
        window.showToast("Describe la condición del equipo al devolverlo.", "warning");
        return;
      }
      const observations = window.prompt("Observaciones de la devolución (opcional):") || "";
      button.disabled = true;
      try {
        await window.apiRequest(`/api/prestamos/${button.dataset.returnLoan}/devolucion`, {
          method: "POST",
          body: JSON.stringify({
            condition_at_return: condition,
            observations,
          }),
        });
        window.location.reload();
      } catch (error) {
        window.showToast(error.message, "error");
        button.disabled = false;
      }
    });
  });
});

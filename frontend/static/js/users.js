document.addEventListener("DOMContentLoaded", () => {
  const tableBody = document.getElementById("users-table-body");
  const search = document.getElementById("user-search");
  const form = document.getElementById("user-form");
  const dialog = document.getElementById("user-dialog");
  if (!tableBody || !form || !dialog) return;

  const permissions = JSON.parse(document.getElementById("admin-permissions").textContent);
  const permissionNames = new Map(permissions.map((permission) => [permission.key, permission.label]));
  const nameInput = form.elements.namedItem("name");
  const emailInput = form.elements.namedItem("email");
  const passwordInput = form.elements.namedItem("password");
  const userIdInput = form.elements.namedItem("user-id");
  const passwordField = document.getElementById("password-field");
  const passwordHelp = document.getElementById("password-help");
  let users = [];

  const showToast = (message, type = "success") => window.showToast(message, type);

  function initials(name) {
    return name.trim().split(/\s+/).slice(0, 2).map((part) => part[0] || "").join("").toUpperCase();
  }

  function appendCell(row, content) {
    const cell = document.createElement("td");
    cell.append(content);
    row.append(cell);
    return cell;
  }

  function renderUsers() {
    const query = search?.value.trim().toLowerCase() || "";
    const visibleUsers = users.filter((user) =>
      `${user.name} ${user.email} ${user.role}`.toLowerCase().includes(query),
    );
    tableBody.replaceChildren();

    visibleUsers.forEach((user) => {
      const row = document.createElement("tr");
      const person = document.createElement("span");
      person.className = "product-cell";
      const avatar = document.createElement("span");
      avatar.className = "avatar";
      avatar.textContent = initials(user.name);
      const personName = document.createElement("strong");
      personName.textContent = user.name;
      person.append(avatar, personName);
      appendCell(row, person);

      const email = document.createElement("span");
      email.textContent = user.email;
      appendCell(row, email);

      const role = document.createElement("span");
      role.className = `badge ${user.role === "root" ? "badge-info" : "badge-neutral"}`;
      role.textContent = user.role === "root" ? "root · Supervisor" : "admin · Operador";
      appendCell(row, role);

      const permissionCell = document.createElement("td");
      if (user.role === "root") {
        const label = document.createElement("span");
        label.className = "soft-label";
        label.textContent = "Supervisión · solo lectura";
        permissionCell.append(label);
      } else {
        const selected = (user.permissions || []).map((key) => permissionNames.get(key)).filter(Boolean);
        const labels = document.createElement("span");
        labels.className = "permission-summary";
        labels.textContent = selected.length ? selected.join(" · ") : "Sin permisos operativos";
        permissionCell.append(labels);
      }
      row.append(permissionCell);

      const status = document.createElement("span");
      const active = user.status === "Activo";
      status.className = `badge ${active ? "badge-success" : user.is_deleted ? "badge-danger" : "badge-neutral"}`;
      status.textContent = user.status;
      const statusCell = appendCell(row, status);
      if (user.is_deleted) {
        const deletionInfo = document.createElement("small");
        const deletedAt = user.deleted_at ? new Date(user.deleted_at).toLocaleString("es-VE") : "";
        deletionInfo.textContent = `Registro conservado · eliminado por ${user.deleted_by || "usuario desconocido"}${deletedAt ? ` · ${deletedAt}` : ""}`;
        statusCell.append(document.createElement("br"), deletionInfo);
      }

      const actionsCell = document.createElement("td");
      if (user.role === "admin" && !user.is_deleted) {
        const actions = document.createElement("div");
        actions.className = "user-actions";
        const edit = document.createElement("button");
        edit.type = "button";
        edit.className = "btn btn-secondary btn-sm";
        edit.textContent = "Permisos";
        edit.addEventListener("click", () => openEditor(user));
        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = `btn btn-sm ${active ? "btn-danger-soft" : "btn-success-soft"}`;
        toggle.textContent = active ? "Desactivar" : "Activar";
        toggle.setAttribute("aria-label", `${active ? "Desactivar" : "Activar"} cuenta de ${user.name}`);
        toggle.addEventListener("click", () => toggleUserStatus(user));
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "btn btn-danger-soft btn-sm";
        remove.textContent = "Eliminar";
        remove.addEventListener("click", async () => {
          if (!window.confirm(`¿Desactivar y conservar el registro de ${user.name}?`)) return;
          try {
            await window.apiRequest(`/api/usuarios/${encodeURIComponent(user.id)}`, { method: "DELETE" });
            users = (await window.apiRequest("/api/usuarios")).users;
            renderUsers();
            showToast(`Cuenta de ${user.name} eliminada del acceso. El registro y su historial se conservaron.`);
          } catch (error) {
            showToast(error.message, "error");
          }
        });
        actions.append(edit, toggle, remove);
        actionsCell.append(actions);
      } else {
        const protectedLabel = document.createElement("span");
        protectedLabel.className = "soft-label";
        protectedLabel.textContent = user.is_deleted ? "Registro histórico · no editable" : "Cuenta protegida";
        actionsCell.append(protectedLabel);
      }
      row.append(actionsCell);
      tableBody.append(row);
    });

    const count = document.getElementById("user-count");
    if (count) count.textContent = String(users.length);
  }

  function resetForm() {
    form.reset();
    userIdInput.value = "";
    passwordInput.required = true;
    passwordField.hidden = false;
    passwordField.firstChild.textContent = "Contraseña inicial";
    passwordInput.placeholder = "Mínimo 8 caracteres";
    passwordHelp.textContent = "El usuario deberá cambiarla al ingresar por primera vez.";
    form.querySelector("#user-dialog-title").textContent = "Crear usuario admin";
    form.querySelector('[value="save"]').textContent = "Crear usuario";
    form.querySelectorAll('input[name="permissions"]').forEach((input) => { input.checked = true; });
  }

  function openEditor(user) {
    resetForm();
    userIdInput.value = user.id;
    nameInput.value = user.name;
    emailInput.value = user.email;
    passwordInput.required = false;
    passwordField.hidden = false;
    passwordField.firstChild.textContent = "Restablecer contraseña (opcional)";
    passwordInput.placeholder = "Déjala vacía para no cambiarla";
    passwordHelp.textContent = "Si defines una nueva, se cerrarán sus sesiones activas y deberá cambiarla al iniciar.";
    form.querySelector("#user-dialog-title").textContent = "Editar cuenta y permisos";
    form.querySelector('[value="save"]').textContent = "Guardar cambios";
    const enabled = new Set(user.permissions || []);
    form.querySelectorAll('input[name="permissions"]').forEach((input) => {
      input.checked = enabled.has(input.value);
    });
    dialog.showModal();
  }

  async function toggleUserStatus(user) {
    if (user.role !== "admin") {
      showToast("La cuenta root está protegida y no se puede desactivar.", "warning");
      return;
    }
    const activating = user.status !== "Activo";
    const action = activating ? "activar" : "desactivar";
    if (!window.confirm(`¿Deseas ${action} la cuenta de ${user.name}?`)) return;
    try {
      await window.apiRequest(`/api/usuarios/${user.id}`, {
        method: "PUT",
        body: JSON.stringify({
          name: user.name,
          email: user.email,
          username: user.username,
          permissions: user.permissions,
          active: activating,
        }),
      });
      user.status = activating ? "Activo" : "Inactivo";
      renderUsers();
      showToast(`Cuenta de ${user.name}: ${user.status.toLowerCase()}.`);
    } catch (error) {
      showToast(error.message, "error");
    }
  }

  document.querySelector('[data-open-dialog="user-dialog"]')?.addEventListener("click", resetForm);
  search?.addEventListener("input", renderUsers);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (event.submitter?.value !== "save") {
      dialog.close();
      return;
    }

    const id = userIdInput.value;
    const name = nameInput.value.trim();
    const email = emailInput.value.trim().toLowerCase();
    const selectedPermissions = [...form.querySelectorAll('input[name="permissions"]:checked')]
      .map((input) => input.value);
    const payload = {
      name,
      email,
      username: email.split("@", 1)[0],
      permissions: selectedPermissions,
      role: form.elements.namedItem("role")?.value === "Root" ? "root" : "admin",
      active: form.elements.namedItem("status")?.value !== "Desactivado",
    };
    if (!id || passwordInput.value) payload.password = passwordInput.value;
    try {
      if (id) {
        await window.apiRequest(`/api/usuarios/${encodeURIComponent(id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        const existing = users.find((user) => String(user.id) === id);
        if (existing) Object.assign(existing, payload);
        showToast(passwordInput.value
          ? "Contraseña restablecida. El admin deberá cambiarla al iniciar sesión."
          : "Cuenta y permisos del administrador actualizados.");
      } else {
        await window.apiRequest("/api/usuarios", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast("Usuario admin creado.");
      }
      dialog.close();
      const response = await window.apiRequest("/api/usuarios");
      users = response.users;
      renderUsers();
    } catch (error) {
      showToast(error.message, "error");
    }
  });

  window.apiRequest("/api/usuarios")
    .then((response) => {
      users = response.users;
      renderUsers();
    })
    .catch((error) => showToast(error.message, "error"));
});

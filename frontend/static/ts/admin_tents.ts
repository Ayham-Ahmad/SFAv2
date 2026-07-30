import { showToast, confirmDoubleAction } from "./base.js";
import type { TentOut, CompanyOut } from "./types.js";
import { PLAN_LIMITS } from "./types.js";

let databasesLimit = 1;
let databasesCount = 0;

const tableBody =
  document.querySelector<HTMLTableSectionElement>("#tents_table_body");

const addBtn =
  document.querySelector<HTMLButtonElement>("#add_tent_btn");
const modal =
  document.querySelector<HTMLDivElement>("#add_tent_modal");
const form =
  document.querySelector<HTMLFormElement>("#add_tent_form");
const cancelBtn =
  document.querySelector<HTMLButtonElement>("#cancel_tent_btn");
const testBtn =
  document.querySelector<HTMLButtonElement>("#test_tent_btn");
const typeSelect =
  document.querySelector<HTMLSelectElement>("#tent_db_type");

const editModal =
  document.querySelector<HTMLDivElement>("#edit_tent_modal");
const editForm =
  document.querySelector<HTMLFormElement>("#edit_tent_form");
const editNameInput =
  document.querySelector<HTMLInputElement>("#edit_tent_name");
const cancelEditBtn =
  document.querySelector<HTMLButtonElement>("#cancel_edit_btn");
let editingTentId: number | null = null;

function openModal(): void {
  if (modal) modal.style.display = "flex";
  showFields(typeSelect?.value || "mysql");
}

function closeModal(): void {
  if (modal) modal.style.display = "none";
  if (form) form.reset();
  showFields("mysql");
}

function openEditModal(tentId: number, currentName: string): void {
  editingTentId = tentId;
  if (editNameInput) editNameInput.value = currentName;
  if (editModal) editModal.style.display = "flex";
}

function closeEditModal(): void {
  editingTentId = null;
  if (editModal) editModal.style.display = "none";
  if (editNameInput) editNameInput.value = "";
}

function showFields(type: string): void {
  const allFields = document.querySelectorAll<HTMLElement>(".db-fields");
  allFields.forEach((el) => (el.style.display = "none"));

  const target = document.getElementById(`fields_${type}`);
  if (target) target.style.display = "block";
}

typeSelect?.addEventListener("change", () => {
  showFields(typeSelect.value);
});

function sanitizePath(v: string): string {
  return v.trim().replace(/^["']|["']$/g, "");
}

function buildConnectionConfig(): Record<string, unknown> {
  const type = typeSelect?.value ?? "mysql";

  if (type === "mysql") {
    return {
      HOST: (document.getElementById("tent_host") as HTMLInputElement)?.value.trim() || "localhost",
      PORT: parseInt((document.getElementById("tent_port") as HTMLInputElement)?.value.trim() || "3306", 10),
      DATABASE: (document.getElementById("tent_database") as HTMLInputElement)?.value.trim() || "",
      USER: (document.getElementById("tent_user") as HTMLInputElement)?.value.trim() || "",
      PASSWORD: (document.getElementById("tent_password") as HTMLInputElement)?.value || "",
      CHARSET: (document.getElementById("tent_charset") as HTMLInputElement)?.value.trim() || "utf8mb4",
      CONNECT_TIMEOUT: parseInt((document.getElementById("tent_connect_timeout") as HTMLInputElement)?.value.trim() || "10", 10),
    };
  }

  if (type === "postgresql") {
    return {
      HOST: (document.getElementById("tent_pg_host") as HTMLInputElement)?.value.trim() || "localhost",
      PORT: parseInt((document.getElementById("tent_pg_port") as HTMLInputElement)?.value.trim() || "5432", 10),
      DATABASE: (document.getElementById("tent_pg_database") as HTMLInputElement)?.value.trim() || "",
      USER: (document.getElementById("tent_pg_user") as HTMLInputElement)?.value.trim() || "",
      PASSWORD: (document.getElementById("tent_pg_password") as HTMLInputElement)?.value || "",
      SSL_MODE: (document.getElementById("tent_pg_ssl_mode") as HTMLSelectElement)?.value || "prefer",
    };
  }

  if (type === "sqlite") {
    return {
      PATH: sanitizePath((document.getElementById("tent_sqlite_path") as HTMLInputElement)?.value || ""),
      TIMEOUT: parseInt((document.getElementById("tent_sqlite_timeout") as HTMLInputElement)?.value.trim() || "30", 10),
    };
  }

  if (type === "csv") {
    return {
      PATH: sanitizePath((document.getElementById("tent_csv_path") as HTMLInputElement)?.value || ""),
      DELIMITER: (document.getElementById("tent_csv_delimiter") as HTMLInputElement)?.value || ",",
      ENCODING: (document.getElementById("tent_csv_encoding") as HTMLInputElement)?.value.trim() || "utf-8",
    };
  }

  if (type === "mongodb") {
    return {
      URI: (document.getElementById("tent_mongo_uri") as HTMLInputElement)?.value.trim() || "",
      DATABASE: (document.getElementById("tent_mongo_database") as HTMLInputElement)?.value.trim() || "",
    };
  }

  return {};
}

function getFormData(): { db_name: string; db_type: string; connection_config: Record<string, unknown> } | null {
  const dbName = (document.getElementById("tent_db_name") as HTMLInputElement)?.value?.trim();
  const dbType = typeSelect?.value;

  if (!dbName || !dbType) {
    showToast("Display name and database type are required.", "error");
    return null;
  }

  return { db_name: dbName, db_type: dbType, connection_config: buildConnectionConfig() };
}

testBtn?.addEventListener("click", async () => {
  const data = getFormData();
  if (!data) return;

  testBtn.textContent = "Testing...";
  testBtn.disabled = true;

  try {
    const res = await fetch("/api/tents/test", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const result = await res.json();
    if (result.success) {
      showToast(result.message || "Connection successful.", "success");
    } else {
      showToast(result.message || "Connection failed.", "error");
    }
  } catch {
    showToast("Network error. Could not reach server.", "error");
  }

  testBtn.textContent = "Test";
  testBtn.disabled = false;
});

async function handleSubmit(e: Event): Promise<void> {
  e.preventDefault();
  const data = getFormData();
  if (!data) return;

  const res = await fetch("/api/tents/", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });

  if (res.ok) {
    showToast("Database added.", "success");
    closeModal();
    await loadCompany();
    loadTents();
  } else {
    const err = await res.json();
    showToast(err.detail || "Failed to add database.", "error");
  }
}

const refreshAllBtn = document.querySelector<HTMLButtonElement>("#refresh_all_btn");
const tentsOverlay = document.querySelector<HTMLDivElement>("#tents_overlay");

refreshAllBtn?.addEventListener("click", async () => {
  refreshAllBtn.disabled = true;
  addBtn!.disabled = true;
  if (tentsOverlay) tentsOverlay.style.display = "flex";

  document.querySelectorAll<HTMLSpanElement>(".conn-dot").forEach((dot) => {
    dot.className = "conn-dot loading";
    dot.dataset.tip = "Checking...";
  });

  try {
    const res = await fetch("/api/tents/check-all", {
      method: "POST",
      credentials: "include",
    });
    if (res.ok) {
      const data: { results: Array<{ db_id: number; is_connected: boolean }>; summary: string } = await res.json();
      for (const r of data.results) {
        updateConnStatus(r.db_id, r.is_connected);
      }
      showToast(data.summary, "success");
    } else {
      showToast("Failed to refresh connections.", "error");
    }
  } catch {
    showToast("Network error refreshing connections.", "error");
  }

  refreshAllBtn.disabled = false;
  addBtn!.disabled = false;
  if (tentsOverlay) tentsOverlay.style.display = "none";
});

addBtn?.addEventListener("click", openModal);
cancelBtn?.addEventListener("click", closeModal);
modal?.addEventListener("click", (e) => {
  if (e.target === modal) closeModal();
});
form?.addEventListener("submit", handleSubmit);

cancelEditBtn?.addEventListener("click", closeEditModal);
editModal?.addEventListener("click", (e) => {
  if (e.target === editModal) closeEditModal();
});
editForm?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = editingTentId;
  const name = editNameInput?.value?.trim();
  if (!id || !name) return;
  try {
    const res = await fetch(`/api/tents/${id}`, {
      method: "PATCH",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ db_name: name }),
    });
    if (res.ok) {
      showToast("Database renamed.", "success");
      closeEditModal();
      updateRowName(id, name);
    } else {
      const err = await res.json();
      showToast(err.detail || "Failed to rename database.", "error");
    }
  } catch {
    showToast("Network error renaming database.", "error");
  }
});

async function loadCompany(): Promise<void> {
  const response = await fetch("/api/admin/company", {
    credentials: "include",
  });
  if (response.ok) {
    const company: CompanyOut = await response.json();
    databasesLimit = PLAN_LIMITS[company.plan]?.dbs ?? 1;
    databasesCount = company.databases_count;
    updateAddButton();
  }
}

function updateAddButton(): void {
  if (!addBtn) return;
  const atLimit = databasesCount >= databasesLimit;
  addBtn.textContent = `Add Database (${databasesCount}/${databasesLimit})`;
  addBtn.disabled = atLimit;
  if (atLimit) {
    addBtn.style.opacity = "0.5";
    addBtn.style.cursor = "not-allowed";
  } else {
    addBtn.style.opacity = "1";
    addBtn.style.cursor = "pointer";
  }
}

async function loadTents(): Promise<void> {
  if (!tableBody) return;
  tableBody.innerHTML = "<tr><td colspan='8'>Loading...</td></tr>";

  const response = await fetch("/api/tents/", {
    credentials: "include",
  });

  if (response.ok) {
    const tents: TentOut[] = await response.json();
    tents.sort((a, b) => a.db_id - b.db_id);
    tableBody.innerHTML = "";

    if (tents.length === 0) {
      tableBody.innerHTML =
        "<tr><td colspan='8'>No databases found.</td></tr>";
      return;
    }

    for (let i = 0; i < tents.length; i++) {
      const tent = tents[i];
      const tr = document.createElement("tr");

      const lastSynced = tent.last_synced
        ? new Date(tent.last_synced).toLocaleDateString()
        : "Never";

      const createdDate = new Date(tent.db_created_at);
      const formattedCreated = createdDate.toLocaleDateString();

      const dbName: string =
        tent.db_name.length > 40
          ? tent.db_name.slice(0, 40) + "..."
          : tent.db_name;

      const canToggle = tent.is_connected;
      const statusCell = `<div class="status-toggle">
           <span class="status-label ${tent.is_active ? "active" : "inactive"}">${tent.is_active ? "Active" : "Inactive"}</span>
           <button class="toggle-switch ${tent.is_active ? "active" : ""}" data-id="${tent.db_id}" data-active="${tent.is_active}" ${canToggle ? "" : "disabled title=\"Cannot activate — database is unreachable\""}>
             <span class="toggle-knob"></span>
           </button>
         </div>`;

      const dotClass = tent.is_connected ? "connected" : "disconnected";
      const dotTip = tent.is_connected ? "Connected" : "Disconnected";
      const connectedDot = `<span class="conn-dot ${dotClass}" data-db="${tent.db_id}" data-tip="${dotTip}"></span>`;

      const editBtn = `<button class="action-btn edit-name-btn" data-id="${tent.db_id}" data-name="${tent.db_name}" title="Edit name">&#9998;</button>`;
      const refreshBtn = `<button class="action-btn refresh-schema-btn" data-id="${tent.db_id}" title="Refresh schema">↻</button>`;
      const deleteBtn = `<button class="action-btn delete-btn" data-id="${tent.db_id}" title="Delete">&#128465;</button>`;

      tr.innerHTML = `
        <td>${i + 1}</td>
        <td title="${tent.db_name}">${dbName}</td>
        <td>${tent.db_type}</td>
        <td>${statusCell}</td>
        <td style="text-align:center">${connectedDot}</td>
        <td>${lastSynced}</td>
        <td>${formattedCreated}</td>
        <td class="actions-cell">${editBtn}${refreshBtn}${deleteBtn}</td>
      `;
      tableBody.appendChild(tr);
    }

    tableBody.querySelectorAll(".delete-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tentId = Number((btn as HTMLElement).dataset.id);
        confirmDoubleAction("Remove this database?", async () => {
          const res = await fetch(`/api/tents/${tentId}`, {
            method: "DELETE",
            credentials: "include",
          });
          if (res.ok) {
            showToast("Database removed.", "success");
            await loadCompany();
            loadTents();
          } else {
            const data = await res.json();
            showToast(data.detail || "Failed to remove database.", "error");
          }
        });
      });
    });

    tableBody.querySelectorAll<HTMLButtonElement>(".refresh-schema-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.id;
        btn.textContent = "⟳";
        btn.disabled = true;
        try {
          const res = await fetch(`/api/tents/${id}/refresh-schema`, {
            method: "POST",
            credentials: "include",
          });
          if (res.ok) {
            showToast("Schema refreshed successfully.", "success");
          } else {
            const data = await res.json();
            showToast(data.detail || "Failed to refresh schema.", "error");
          }
        } catch {
          showToast("Network error refreshing schema.", "error");
        } finally {
          btn.textContent = "↻";
          btn.disabled = false;
        }
      });
    });

    tableBody.querySelectorAll<HTMLButtonElement>(".edit-name-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = Number((btn as HTMLElement).dataset.id);
        const name = (btn as HTMLElement).dataset.name || "";
        openEditModal(id, name);
      });
    });

    tableBody.querySelectorAll<HTMLButtonElement>(".toggle-switch").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (btn.disabled) return;
        const tentId = Number(btn.dataset.id);
        const isActive = btn.dataset.active === "true";

        if (isActive) {
          confirmDoubleAction("Deactivate this database?", async () => {
            const res = await fetch(`/api/tents/${tentId}`, {
              method: "PATCH",
              credentials: "include",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ is_active: false }),
            });
            if (res.ok) {
              showToast("Database deactivated.", "success");
              updateRowToggle(tentId, false);
              await loadCompany();
            } else {
              const data = await res.json();
              showToast(data.detail || "Failed to deactivate database.", "error");
            }
          }, "Deactivate");
        } else {
          const res = await fetch(`/api/tents/${tentId}`, {
            method: "PATCH",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ is_active: true }),
          });
          if (res.ok) {
            showToast("Database activated.", "success");
            updateRowToggle(tentId, true);
            await loadCompany();
          } else {
            const data = await res.json();
            showToast(data.detail || "Failed to activate database.", "error");
          }
        }
      });
    });

  } else {
    tableBody.innerHTML =
      "<tr><td colspan='8'>Failed to load databases.</td></tr>";
    showToast("Failed to load databases.", "error");
  }
}

async function checkConnections(dbIds: number[]): Promise<void> {
  for (const dbId of dbIds) {
    try {
      const res = await fetch(`/api/tents/${dbId}/check`, {
        credentials: "include",
      });
      if (res.ok) {
        const result: { db_id: number; is_connected: boolean } = await res.json();
        updateConnStatus(result.db_id, result.is_connected);
      }
    } catch {
      updateConnStatus(dbId, false);
    }
  }
}

function updateConnStatus(dbId: number, connected: boolean): void {
  const dot = document.querySelector<HTMLSpanElement>(`.conn-dot[data-db="${dbId}"]`);
  if (dot) {
    dot.className = `conn-dot ${connected ? "connected" : "disconnected"}`;
    dot.dataset.tip = connected ? "Connected" : "Disconnected";
  }

  const toggle = document.querySelector<HTMLButtonElement>(`.toggle-switch[data-id="${dbId}"]`);
  if (toggle) {
    const canToggle = connected;
    toggle.disabled = !canToggle;
    toggle.title = canToggle ? "" : "Cannot activate — database is unreachable";
  }

  const refresh = document.querySelector<HTMLButtonElement>(`.refresh-schema-btn[data-id="${dbId}"]`);
  if (refresh) {
    refresh.disabled = !connected;
    refresh.title = connected ? "Refresh schema" : "Cannot refresh — database is unreachable";
  }
}

function updateRowName(tentId: number, newName: string): void {
  const cells = document.querySelectorAll<HTMLTableCellElement>(`#tents_table_body tr td:nth-child(2)`);
  const rows = document.querySelectorAll<HTMLTableRowElement>(`#tents_table_body tr`);
  for (const row of rows) {
    const editBtn = row.querySelector<HTMLButtonElement>(`.edit-name-btn[data-id="${tentId}"]`);
    if (editBtn) {
      const nameCell = row.querySelector<HTMLTableCellElement>("td:nth-child(2)");
      if (nameCell) {
        const displayName = newName.length > 40 ? newName.slice(0, 40) + "..." : newName;
        nameCell.textContent = displayName;
        nameCell.title = newName;
      }
      editBtn.dataset.name = newName;
      break;
    }
  }
}

function updateRowToggle(tentId: number, active: boolean): void {
  const btn = document.querySelector<HTMLButtonElement>(`.toggle-switch[data-id="${tentId}"]`);
  if (!btn) return;
  btn.dataset.active = String(active);
  btn.classList.toggle("active", active);

  const label = btn.parentElement?.querySelector(".status-label");
  if (label) {
    label.textContent = active ? "Active" : "Inactive";
    label.className = `status-label ${active ? "active" : "inactive"}`;
  }
}

async function init(): Promise<void> {
  await loadCompany();
  await loadTents();
}

init();

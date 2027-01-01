import {
  showToast,
  confirmDoubleAction,
  escapeHtml,
  fetchJSON,
  showModal,
  hideModal,
  bindModalKeydown,
  fetchCompany,
  getPlanLimits,
  formatDateCell,
} from "./base.js";
import type { TentOut, CompanyOut } from "./types.js";

let databasesLimit = 1;
let databasesCount = 0;

const tableBody =
  document.querySelector<HTMLTableSectionElement>("#tents_table_body");

const addBtn = document.querySelector<HTMLButtonElement>("#add_tent_btn");
const modal = document.querySelector<HTMLDivElement>("#add_tent_modal");
const form = document.querySelector<HTMLFormElement>("#add_tent_form");
const cancelBtn = document.querySelector<HTMLButtonElement>("#cancel_tent_btn");
const testBtn = document.querySelector<HTMLButtonElement>("#test_tent_btn");
const submitBtn = document.querySelector<HTMLButtonElement>("#add_tent_submit");
const typeSelect = document.querySelector<HTMLSelectElement>("#tent_db_type");

const editModal = document.querySelector<HTMLDivElement>("#edit_tent_modal");
const editForm = document.querySelector<HTMLFormElement>("#edit_tent_form");
const editNameInput =
  document.querySelector<HTMLInputElement>("#edit_tent_name");
const cancelEditBtn =
  document.querySelector<HTMLButtonElement>("#cancel_edit_btn");
let editingTentId: number | null = null;
let editFocusReturn: HTMLElement | null = null;

function openModal(): void {
  showModal(modal);
  showFields(typeSelect?.value || "mysql");
}

function closeModal(): void {
  hideModal(modal, addBtn);
  if (form) form.reset();
  showFields("mysql");
}

function openEditModal(
  tentId: number,
  currentName: string,
  returnFocusTo?: HTMLElement,
): void {
  editingTentId = tentId;
  editFocusReturn = returnFocusTo || null;
  if (editNameInput) editNameInput.value = currentName;
  showModal(editModal);
}

function closeEditModal(): void {
  editingTentId = null;
  hideModal(editModal, editFocusReturn);
  editFocusReturn = null;
  if (editNameInput) editNameInput.value = "";
}

bindModalKeydown(modal, closeModal);
bindModalKeydown(editModal, closeEditModal);

function showFields(type: string): void {
  const allFields = document.querySelectorAll<HTMLElement>(".db-fields");
  allFields.forEach((el) => (el.style.display = "none"));

  const target = document.getElementById(`fields_${type}`);
  if (target) target.style.display = "block";
}

typeSelect?.addEventListener("change", () => {
  showFields(typeSelect.value);
});

async function uploadTentFile(
  file: File,
  dbType: string,
): Promise<{ path: string; size_mb: number }> {
  const form = new FormData();
  form.append("file", file);
  const result = await fetchJSON<{
    success: boolean;
    data?: { path: string; size_mb: number };
    message?: string;
  }>(`/api/tents/upload?db_type=${encodeURIComponent(dbType)}`, {
    method: "POST",
    body: form,
    toastErrors: false,
  });
  if (!result.success || !result.data?.path) {
    throw new Error(result.message || "Upload failed.");
  }
  return result.data;
}

function bindFileUpload(
  inputId: string,
  statusId: string,
  hiddenId: string,
  dbType: string,
): void {
  const input = document.getElementById(inputId) as HTMLInputElement | null;
  const status = document.getElementById(statusId) as HTMLElement | null;
  const hidden = document.getElementById(hiddenId) as HTMLInputElement | null;
  if (!input) return;

  input.addEventListener("change", async () => {
    const file = input.files?.[0];
    if (!file) return;

    if (hidden) hidden.value = "";
    if (status) {
      status.textContent = "Uploading...";
      status.className = "upload-status uploading";
    }
    input.disabled = true;

    try {
      const data = await uploadTentFile(file, dbType);
      if (hidden) hidden.value = data.path;
      if (status) {
        status.textContent = `Uploaded: ${file.name} (${data.size_mb} MB)`;
        status.className = "upload-status ok";
      }
    } catch (e) {
      if (status) {
        status.textContent = "";
        status.className = "upload-status";
      }
      showToast((e as Error).message, "error");
      input.value = "";
    } finally {
      input.disabled = false;
    }
  });
}

bindFileUpload(
  "tent_sqlite_file",
  "tent_sqlite_upload_status",
  "tent_sqlite_path",
  "sqlite",
);
bindFileUpload(
  "tent_csv_file",
  "tent_csv_upload_status",
  "tent_csv_path",
  "csv",
);
bindFileUpload(
  "tent_excel_file",
  "tent_excel_upload_status",
  "tent_excel_path",
  "excel",
);

function uploadedPathFor(dbType: string): string {
  const id = dbType === "sqlite" ? "tent_sqlite_path" : dbType === "csv" ? "tent_csv_path" : "tent_excel_path";
  return (document.getElementById(id) as HTMLInputElement)?.value?.trim() || "";
}

function buildConnectionConfig(): Record<string, unknown> {
  const type = typeSelect?.value ?? "mysql";

  if (type === "mysql") {
    return {
      HOST:
        (
          document.getElementById("tent_host") as HTMLInputElement
        )?.value.trim() || "localhost",
      PORT: parseInt(
        (
          document.getElementById("tent_port") as HTMLInputElement
        )?.value.trim() || "3306",
        10,
      ),
      DATABASE:
        (
          document.getElementById("tent_database") as HTMLInputElement
        )?.value.trim() || "",
      USER:
        (
          document.getElementById("tent_user") as HTMLInputElement
        )?.value.trim() || "",
      PASSWORD:
        (document.getElementById("tent_password") as HTMLInputElement)?.value ||
        "",
      CHARSET:
        (
          document.getElementById("tent_charset") as HTMLInputElement
        )?.value.trim() || "utf8mb4",
      CONNECT_TIMEOUT: parseInt(
        (
          document.getElementById("tent_connect_timeout") as HTMLInputElement
        )?.value.trim() || "10",
        10,
      ),
    };
  }

  if (type === "postgresql") {
    return {
      HOST:
        (
          document.getElementById("tent_pg_host") as HTMLInputElement
        )?.value.trim() || "localhost",
      PORT: parseInt(
        (
          document.getElementById("tent_pg_port") as HTMLInputElement
        )?.value.trim() || "5432",
        10,
      ),
      DATABASE:
        (
          document.getElementById("tent_pg_database") as HTMLInputElement
        )?.value.trim() || "",
      USER:
        (
          document.getElementById("tent_pg_user") as HTMLInputElement
        )?.value.trim() || "",
      PASSWORD:
        (document.getElementById("tent_pg_password") as HTMLInputElement)
          ?.value || "",
      SSL_MODE:
        (document.getElementById("tent_pg_ssl_mode") as HTMLSelectElement)
          ?.value || "prefer",
    };
  }

  if (type === "sqlite") {
    return {
      PATH: uploadedPathFor("sqlite"),
      TIMEOUT: parseInt(
        (
          document.getElementById("tent_sqlite_timeout") as HTMLInputElement
        )?.value.trim() || "30",
        10,
      ),
    };
  }

  if (type === "csv") {
    return {
      PATH: uploadedPathFor("csv"),
      DELIMITER:
        (document.getElementById("tent_csv_delimiter") as HTMLInputElement)
          ?.value || ",",
      ENCODING:
        (
          document.getElementById("tent_csv_encoding") as HTMLInputElement
        )?.value.trim() || "utf-8",
    };
  }

  if (type === "excel") {
    return {
      PATH: uploadedPathFor("excel"),
    };
  }

  if (type === "mongodb") {
    return {
      URI:
        (
          document.getElementById("tent_mongo_uri") as HTMLInputElement
        )?.value.trim() || "",
      DATABASE:
        (
          document.getElementById("tent_mongo_database") as HTMLInputElement
        )?.value.trim() || "",
    };
  }

  return {};
}

function getFormData(): {
  db_name: string;
  db_type: string;
  connection_config: Record<string, unknown>;
} | null {
  const dbName = (
    document.getElementById("tent_db_name") as HTMLInputElement
  )?.value?.trim();
  const dbType = typeSelect?.value;

  if (!dbName || !dbType) {
    showToast("Display name and database type are required.", "error");
    return null;
  }

  if (dbType === "sqlite" || dbType === "csv" || dbType === "excel") {
    if (!uploadedPathFor(dbType)) {
      showToast("Please upload your database file first.", "error");
      return null;
    }
  }

  if (dbType === "mysql" || dbType === "postgresql") {
    const prefix = dbType === "mysql" ? "tent_" : "tent_pg_";
    const get = (id: string) =>
      (document.getElementById(id) as HTMLInputElement)?.value?.trim() ?? "";
    const missing: string[] = [];
    if (!get(`${prefix}host`)) missing.push("Server Host");
    if (!get(`${prefix}database`)) missing.push("Database Schema");
    if (!get(`${prefix}user`)) missing.push("Username");
    if (!get(`${prefix}password`)) missing.push("Password");
    if (missing.length > 0) {
      showToast(
        `${dbType === "mysql" ? "MySQL" : "PostgreSQL"}: missing required field${missing.length > 1 ? "s" : ""} — ${missing.join(", ")}.`,
        "error",
      );
      return null;
    }
  }

  if (dbType === "mongodb") {
    const get = (id: string) =>
      (document.getElementById(id) as HTMLInputElement)?.value?.trim() ?? "";
    const missing: string[] = [];
    if (!get("tent_mongo_uri")) missing.push("Connection URI");
    if (!get("tent_mongo_database")) missing.push("Database Name");
    if (missing.length > 0) {
      showToast(
        `MongoDB: missing required field${missing.length > 1 ? "s" : ""} — ${missing.join(", ")}.`,
        "error",
      );
      return null;
    }
  }

  return {
    db_name: dbName,
    db_type: dbType,
    connection_config: buildConnectionConfig(),
  };
}

testBtn?.addEventListener("click", async () => {
  const data = getFormData();
  if (!data) return;

  testBtn.textContent = "Testing...";
  testBtn.disabled = true;

  try {
    const result = await fetchJSON<{ success?: boolean; message?: string }>(
      "/api/tents/test",
      { method: "POST", body: data, toastErrors: false },
    );
    if (result.success) {
      showToast(result.message || "Connection successful.", "success");
    } else {
      showToast(result.message || "Connection failed.", "error");
    }
  } catch (e) {
    showToast((e as Error).message, "error");
  }

  testBtn.textContent = "Test";
  testBtn.disabled = false;
});

async function handleSubmit(e: Event): Promise<void> {
  e.preventDefault();
  const data = getFormData();
  if (!data) return;

  const isCsv = data.db_type === "csv";
  const isExcel = data.db_type === "excel";
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = "Adding...";
  }

  try {
    const created = await fetchJSON<TentOut>("/api/tents/", {
      method: "POST",
      body: data,
      toastErrors: false,
    });
    // CSV/Excel conversion runs in the background, so the modal closes right
    // away and the new row shows "Converting..." until the import finishes.
    closeModal();
    if (isCsv) {
      if (created?.db_status === "converting") {
        showToast(
          `CSV "${data.db_name}" is being converted to SQLite in the background — you'll see it in the table when it's ready.`,
          "info",
        );
      } else {
        showToast("CSV converted to SQLite and is ready to use.", "success");
      }
    } else if (isExcel) {
      if (created?.db_status === "converting") {
        showToast(
          `Excel "${data.db_name}" is being imported in the background — you'll see it in the table when it's ready.`,
          "info",
        );
      } else {
        showToast("Excel imported and ready to use.", "success");
      }
    } else {
      showToast("Database added.", "success");
    }
    await loadCompany();
    loadTents();
  } catch (e) {
    showToast((e as Error).message, "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = "Add";
    }
  }
}

const refreshAllBtn =
  document.querySelector<HTMLButtonElement>("#refresh_all_btn");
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
    const data: {
      results: Array<{ db_id: number; is_connected: boolean }>;
      summary: string;
    } = await fetchJSON("/api/tents/check-all", {
      method: "POST",
      toastErrors: false,
    });
    for (const r of data.results) {
      updateConnStatus(r.db_id, r.is_connected);
    }
    showToast(data.summary, "success");
  } catch (e) {
    showToast((e as Error).message, "error");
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
    await fetchJSON(`/api/tents/${id}`, {
      method: "PATCH",
      body: { db_name: name },
      toastErrors: false,
    });
    showToast("Database renamed.", "success");
    closeEditModal();
    updateRowName(id, name);
  } catch (e) {
    showToast((e as Error).message, "error");
  }
});

async function loadCompany(): Promise<void> {
  const company = await fetchCompany<CompanyOut>();
  if (!company) return;
  databasesLimit = getPlanLimits(company).dbs;
  databasesCount = company.databases_count;
  updateAddButton();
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

async function loadTents(silent = false): Promise<void> {
  if (!tableBody) return;
  tableBody.innerHTML = "<tr><td colspan='9'>Loading...</td></tr>";

  try {
    const tents: TentOut[] = await fetchJSON<TentOut[]>("/api/tents/", {
      toastErrors: false,
    });
    renderTents(tents);
  } catch (e) {
    tableBody.innerHTML =
      "<tr><td colspan='9'>Failed to load databases.</td></tr>";
    if (!silent) showToast((e as Error).message, "error");
  }
}

let conversionPollId: number | null = null;

function hasConverting(tents: TentOut[]): boolean {
  return tents.some((t) => t.db_status === "converting");
}

function stopConversionPoll(): void {
  if (conversionPollId !== null) {
    window.clearTimeout(conversionPollId);
    conversionPollId = null;
  }
}

function startConversionPoll(): void {
  stopConversionPoll();
  conversionPollId = window.setTimeout(async () => {
    try {
      const tents: TentOut[] = await fetchJSON<TentOut[]>("/api/tents/", {
        toastErrors: false,
      });
      renderTents(tents);
    } catch {
      stopConversionPoll();
    }
  }, 3000);
}

// Conversion polling can rebuild the table while a file is still uploading.
const replacingFiles = new Set<number>();

function syncFileUpdate(tentId: number): void {
  const row = tableBody?.querySelector(`tr[data-tent-id="${tentId}"]`);
  if (!row) return;

  const updating = replacingFiles.has(tentId);
  row.setAttribute("aria-busy", String(updating));
  // A disabled fieldset preserves each button's own disabled state.
  row.querySelectorAll("fieldset").forEach((group) => {
    group.disabled = updating;
  });
  const status = row.querySelector(".file-update-status");
  if (status) status.textContent = updating ? "Updating..." : "";
}

function renderTents(tents: TentOut[]): void {
  if (!tableBody) return;
  tents.sort((a, b) => a.db_id - b.db_id);
  tableBody.innerHTML = "";

  if (tents.length === 0) {
    tableBody.innerHTML = "<tr><td colspan='9'>No databases found.</td></tr>";
    return;
  }

  for (let i = 0; i < tents.length; i++) {
    const tent = tents[i];
    const tr = document.createElement("tr");
    tr.dataset.tentId = String(tent.db_id);

    const lastSynced = formatDateCell(tent.last_synced);
    const lastPing = formatDateCell(tent.last_ping);
    const formattedCreated = formatDateCell(tent.db_created_at);

    const dbName: string =
      tent.db_name.length > 40
        ? tent.db_name.slice(0, 40) + "..."
        : tent.db_name;

    const converting = tent.db_status === "converting";
    const failed = tent.db_status === "error";

    let statusCell: string;
    if (converting) {
      statusCell = `<div class="status-toggle">
           <span class="status-label converting">Converting...</span>
         </div>`;
    } else if (failed) {
      statusCell = `<div class="status-toggle">
           <span class="status-label error">Failed</span>
         </div>`;
    } else {
      const canToggle = tent.is_connected;
      statusCell = `<button class="toggle-btn" data-id="${tent.db_id}" data-active="${tent.is_active}" ${canToggle ? "" : 'disabled title="Cannot activate — database is unreachable"'}>
           <span class="status-label ${tent.is_active ? "active" : "inactive"}">${tent.is_active ? "Active" : "Inactive"}</span>
         </button>`;
    }

    const dotClass = converting
      ? "loading"
      : tent.is_connected
        ? "connected"
        : "disconnected";
    const dotTip = converting
      ? "Converting..."
      : tent.is_connected
        ? "Connected"
        : "Disconnected";
    const connectedDot = `<span class="conn-dot ${dotClass}" data-db="${tent.db_id}" data-tip="${dotTip}"></span>`;

    const editBtn = `<button class="action-btn edit-name-btn" data-id="${tent.db_id}" data-name="${escapeHtml(tent.db_name)}" data-tooltip="Edit name" ${converting ? "disabled" : ""}>&#9998;</button>`;
    const refreshBtn = `<button class="action-btn refresh-schema-btn" data-id="${tent.db_id}" data-tooltip="Refresh schema" ${converting || failed ? "disabled" : ""}>↻</button>`;
    const isFileTent = tent.db_type === "sqlite" || tent.db_type === "csv" || tent.db_type === "excel";
    const updateBtn =
      isFileTent && !converting
        ? `<button class="action-btn update-file-btn" data-id="${tent.db_id}" data-type="${tent.db_type}" data-tooltip="Update file">&#11014;</button>`
        : "";
    const deleteBtn = `<button class="action-btn delete-btn" data-id="${tent.db_id}" data-tooltip="${converting ? "Delete (cancel)" : "Delete"}">&#128465;</button>`;

    tr.innerHTML = `
      <td>${i + 1}</td>
      <td data-tooltip="${escapeHtml(tent.db_name)}">${escapeHtml(dbName)}</td>
      <td>${escapeHtml(tent.db_type)}</td>
      <td>
        <fieldset class="tent-controls tent-status">${statusCell}</fieldset>
        <span class="status-label converting file-update-status" role="status"></span>
      </td>
      <td style="text-align:center">${connectedDot}</td>
      <td>${lastPing}</td>
      <td>${lastSynced}</td>
      <td>${formattedCreated}</td>
      <td class="actions-cell">
        <fieldset class="tent-controls">${editBtn}${refreshBtn}${updateBtn}${deleteBtn}</fieldset>
      </td>
    `;
    tableBody.appendChild(tr);
    if (replacingFiles.has(tent.db_id)) syncFileUpdate(tent.db_id);
  }

  tableBody.querySelectorAll(".delete-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tentId = Number((btn as HTMLElement).dataset.id);
      confirmDoubleAction("Remove this database?", async () => {
        try {
          await fetchJSON(`/api/tents/${tentId}`, {
            method: "DELETE",
            toastErrors: false,
          });
          showToast("Database removed.", "success");
          await loadCompany();
          loadTents();
        } catch (e) {
          showToast((e as Error).message, "error");
        }
      });
    });
  });

  tableBody
    .querySelectorAll<HTMLButtonElement>(".refresh-schema-btn")
    .forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.id;
        btn.textContent = "⟳";
        btn.disabled = true;
        try {
          const res = await fetchJSON<{
            data?: { empty?: boolean; message?: string };
          }>(`/api/tents/${id}/refresh-schema`, {
            method: "POST",
            toastErrors: false,
          });
          if (res?.data?.empty) {
            showToast(
              res.data.message || "Database is empty. Please add data and refresh the schema again.",
              "error",
            );
          } else {
            showToast("Schema refreshed successfully.", "success");
          }
        } catch (e) {
          showToast((e as Error).message, "error");
        } finally {
          btn.textContent = "↻";
          btn.disabled = false;
        }
      });
    });

  tableBody
    .querySelectorAll<HTMLButtonElement>(".update-file-btn")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        const tentId = Number((btn as HTMLElement).dataset.id);

        const fileInput = document.createElement("input");
        fileInput.type = "file";
        fileInput.accept = ".db,.sqlite,.sqlite3,.csv,.txt,.xlsx,.xls,.xlsm";
        fileInput.style.display = "none";
        document.body.appendChild(fileInput);

        fileInput.addEventListener("change", async () => {
          const file = fileInput.files?.[0];
          fileInput.remove();
          if (!file || replacingFiles.has(tentId)) return;

          replacingFiles.add(tentId);
          syncFileUpdate(tentId);
          try {
            const form = new FormData();
            form.append("file", file);
            await fetchJSON(`/api/tents/${tentId}/replace-file`, {
              method: "POST",
              body: form,
              toastErrors: false,
            });
            showToast("Database file updated successfully.", "success");
            await loadCompany();
            loadTents();
          } catch (e) {
            showToast((e as Error).message, "error");
          } finally {
            replacingFiles.delete(tentId);
            syncFileUpdate(tentId);
          }
        });

        fileInput.click();
      });
    });

  tableBody
    .querySelectorAll<HTMLButtonElement>(".edit-name-btn")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = Number((btn as HTMLElement).dataset.id);
        const name = (btn as HTMLElement).dataset.name || "";
        openEditModal(id, name, btn as HTMLElement);
      });
    });

  tableBody
    .querySelectorAll<HTMLButtonElement>(".toggle-btn")
    .forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (btn.disabled) return;
        const tentId = Number(btn.dataset.id);
        const isActive = btn.dataset.active === "true";
        try {
          await fetchJSON(`/api/tents/${tentId}`, {
            method: "PATCH",
            body: { is_active: !isActive },
            toastErrors: false,
          });
          showToast(
            isActive ? "Database deactivated." : "Database activated.",
            "success",
          );
          updateRowToggle(tentId, !isActive);
          await loadCompany();
        } catch (e) {
          showToast((e as Error).message, "error");
        }
      });
    });

  if (hasConverting(tents)) startConversionPoll();
}

async function checkConnections(dbIds: number[]): Promise<void> {
  for (const dbId of dbIds) {
    try {
      const result: { db_id: number; is_connected: boolean } = await fetchJSON<{
        db_id: number;
        is_connected: boolean;
      }>(`/api/tents/${dbId}/check`, { toastErrors: false });
      updateConnStatus(result.db_id, result.is_connected);
    } catch {
      updateConnStatus(dbId, false);
    }
  }
}

function updateConnStatus(dbId: number, connected: boolean): void {
  const dot = document.querySelector<HTMLSpanElement>(
    `.conn-dot[data-db="${dbId}"]`,
  );
  if (dot) {
    dot.className = `conn-dot ${connected ? "connected" : "disconnected"}`;
    dot.dataset.tip = connected ? "Connected" : "Disconnected";
  }

  const toggle = document.querySelector<HTMLButtonElement>(
    `.toggle-btn[data-id="${dbId}"]`,
  );
  if (toggle) {
    const canToggle = connected;
    toggle.disabled = !canToggle;
    toggle.title = canToggle ? "" : "Cannot activate — database is unreachable";
  }

  const refresh = document.querySelector<HTMLButtonElement>(
    `.refresh-schema-btn[data-id="${dbId}"]`,
  );
  if (refresh) {
    refresh.disabled = !connected;
    refresh.title = connected
      ? "Refresh schema"
      : "Cannot refresh — database is unreachable";
  }
}

function updateRowName(tentId: number, newName: string): void {
  const cells = document.querySelectorAll<HTMLTableCellElement>(
    `#tents_table_body tr td:nth-child(2)`,
  );
  const rows =
    document.querySelectorAll<HTMLTableRowElement>(`#tents_table_body tr`);
  for (const row of rows) {
    const editBtn = row.querySelector<HTMLButtonElement>(
      `.edit-name-btn[data-id="${tentId}"]`,
    );
    if (editBtn) {
      const nameCell =
        row.querySelector<HTMLTableCellElement>("td:nth-child(2)");
      if (nameCell) {
        const displayName =
          newName.length > 40 ? newName.slice(0, 40) + "..." : newName;
        nameCell.textContent = displayName;
        nameCell.title = newName;
      }
      editBtn.dataset.name = newName;
      break;
    }
  }
}

function updateRowToggle(tentId: number, active: boolean): void {
  const btn = document.querySelector<HTMLButtonElement>(
    `.toggle-btn[data-id="${tentId}"]`,
  );
  if (!btn) return;
  btn.dataset.active = String(active);

  const label = btn.querySelector(".status-label");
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

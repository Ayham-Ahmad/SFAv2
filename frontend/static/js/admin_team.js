import { showToast, confirmDoubleAction, getInitials, escapeHtml, fetchJSON, showModal, hideModal, bindModalKeydown, fetchCompany, formatDateCell } from "./base.js";
import { MANAGER_LIMITS } from "./types.js";
let currentUserId = 0;
let managersLimit = 2;
let managersCount = 0;
const tableBody = document.querySelector("#team_table_body");
const addBtn = document.querySelector("#add_member_btn");
const modal = document.querySelector("#add_member_modal");
const form = document.querySelector("#add_member_form");
const cancelBtn = document.querySelector("#cancel_add_btn");
function openModal() {
    showModal(modal);
}
function closeModal() {
    hideModal(modal, addBtn);
    if (form)
        form.reset();
}
bindModalKeydown(modal, closeModal);
async function loadCompany() {
    const stored = localStorage.getItem("user");
    if (stored) {
        try {
            const parsed = JSON.parse(stored);
            currentUserId = parsed.user?.user_id ?? 0;
        }
        catch (e) {
            console.warn("admin_team: ignoring corrupt stored user", e);
        }
    }
    const company = await fetchCompany();
    if (!company)
        return;
    managersLimit = MANAGER_LIMITS[company.plan] ?? 2;
    managersCount = company.managers_count;
    updateAddButton();
}
function updateAddButton() {
    if (!addBtn)
        return;
    const atLimit = managersCount >= managersLimit;
    addBtn.textContent = `Add Member (${managersCount}/${managersLimit})`;
    addBtn.disabled = atLimit;
    if (atLimit) {
        addBtn.style.opacity = "0.5";
        addBtn.style.cursor = "not-allowed";
    }
    else {
        addBtn.style.opacity = "1";
        addBtn.style.cursor = "pointer";
    }
}
async function loadUsers() {
    if (!tableBody)
        return;
    tableBody.innerHTML = "<tr><td colspan='8'>Loading...</td></tr>";
    try {
        const users = await fetchJSON("/api/admin/users", { toastErrors: false });
        users.sort((a, b) => a.user_id - b.user_id);
        tableBody.innerHTML = "";
        if (users.length === 0) {
            tableBody.innerHTML =
                "<tr><td colspan='8'>No team members found.</td></tr>";
            return;
        }
        for (let i = 0; i < users.length; i++) {
            const user = users[i];
            const tr = document.createElement("tr");
            const formattedCreated = formatDateCell(user.user_created_at);
            const lastLogin = formatDateCell(user.last_login);
            const isSelf = user.user_id === currentUserId;
            const deleteBtn = isSelf
                ? '<span style="color:var(--text-muted)">—</span>'
                : `<button class="delete-button" data-id="${user.user_id}">Delete</button>`;
            const statusCell = isSelf
                ? `<span class="status-label active">Active</span>`
                : `<button class="toggle-btn" data-id="${user.user_id}" data-active="${user.is_active}" data-tooltip="${user.is_active ? "Click to deactivate" : "Click to activate"}">
             <span class="status-label ${user.is_active ? "active" : "inactive"}">${user.is_active ? "Active" : "Inactive"}</span>
           </button>`;
            const username = user.username.length > 20
                ? user.username.slice(0, 20) + "..."
                : user.username;
            const email = user.email.length > 20
                ? user.email.slice(0, 20) + "..."
                : user.email;
            const avatarHtml = user.avatar
                ? `<img src="/static/${escapeHtml(user.avatar)}" alt="" style="width:32px;height:32px;border-radius:50%;object-fit:cover;border:1px solid var(--border-default);">`
                : `<span style="display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;border-radius:50%;background-color:var(--accent-primary);color:var(--bg-base);font-weight:bold;font-size:12px;">${getInitials(user.username)}</span>`;
            tr.innerHTML = `
        <td>${avatarHtml}</td>
        <td data-tooltip="${escapeHtml(user.username)}">${escapeHtml(username)}</td>
        <td data-tooltip="${escapeHtml(user.email)}">${escapeHtml(email)}</td>
        <td>${escapeHtml(user.role)}</td>
        <td>${statusCell}</td>
        <td>${lastLogin}</td>
        <td>${formattedCreated}</td>
        <td>${deleteBtn}</td>
      `;
            tableBody.appendChild(tr);
        }
        tableBody.querySelectorAll(".delete-button").forEach((btn) => {
            btn.addEventListener("click", () => {
                const userId = Number(btn.dataset.id);
                confirmDoubleAction("Remove this team member?", async () => {
                    try {
                        await fetchJSON(`/api/admin/users/${userId}`, { method: "DELETE", toastErrors: false });
                        showToast("Member removed.", "success");
                        await loadCompany();
                        loadUsers();
                    }
                    catch (e) {
                        showToast(e.message, "error");
                    }
                });
            });
        });
        tableBody.querySelectorAll(".toggle-btn").forEach((btn) => {
            btn.addEventListener("click", async () => {
                const userId = Number(btn.dataset.id);
                const isActive = btn.dataset.active === "true";
                try {
                    await fetchJSON(`/api/admin/users/${userId}`, { method: "PATCH", body: { is_active: !isActive }, toastErrors: false });
                    showToast(isActive ? "Member deactivated." : "Member activated.", "success");
                    await loadCompany();
                    loadUsers();
                }
                catch (e) {
                    showToast(e.message, "error");
                }
            });
        });
    }
    catch (e) {
        tableBody.innerHTML =
            "<tr><td colspan='8'>Failed to load team members.</td></tr>";
        showToast(e.message, "error");
    }
}
async function handleSubmit(e) {
    e.preventDefault();
    const formData = new FormData(form);
    const username = formData.get("username");
    const email = formData.get("email");
    const password = formData.get("password");
    try {
        await fetchJSON("/api/admin/users", {
            method: "POST",
            body: { username, email, password, role: "manager" },
            toastErrors: false,
        });
        showToast("Member added.", "success");
        closeModal();
        await loadCompany();
        loadUsers();
    }
    catch (e) {
        showToast(e.message, "error");
    }
}
addBtn?.addEventListener("click", openModal);
cancelBtn?.addEventListener("click", closeModal);
modal?.addEventListener("click", (e) => {
    if (e.target === modal)
        closeModal();
});
form?.addEventListener("submit", handleSubmit);
async function init() {
    await loadCompany();
    await loadUsers();
}
init();

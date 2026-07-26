import { showToast, confirmDoubleAction } from "./base.js";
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
    if (modal)
        modal.style.display = "flex";
}
function closeModal() {
    if (modal)
        modal.style.display = "none";
    if (form)
        form.reset();
}
async function loadCompany() {
    const stored = localStorage.getItem("user");
    if (stored) {
        const parsed = JSON.parse(stored);
        currentUserId = parsed.user?.user_id ?? 0;
    }
    const response = await fetch("/api/admin/company", {
        credentials: "include",
    });
    if (response.ok) {
        const company = await response.json();
        managersLimit = MANAGER_LIMITS[company.plan] ?? 2;
        managersCount = company.managers_count;
        updateAddButton();
    }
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
function getInitials(name) {
    return name
        .split(/[\s_]+/)
        .map((w) => w[0])
        .join("")
        .toUpperCase()
        .slice(0, 2);
}
async function loadUsers() {
    if (!tableBody)
        return;
    tableBody.innerHTML = "<tr><td colspan='8'>Loading...</td></tr>";
    const response = await fetch("/api/admin/users", {
        credentials: "include",
    });
    if (response.ok) {
        const users = await response.json();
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
            const createdDate = new Date(user.user_created_at);
            const formattedCreated = createdDate.toLocaleDateString();
            const lastLogin = user.last_login
                ? new Date(user.last_login).toLocaleDateString()
                : "Never";
            const isSelf = user.user_id === currentUserId;
            const deleteBtn = isSelf
                ? '<span style="color:var(--text-muted)">—</span>'
                : `<button class="delete-button" data-id="${user.user_id}">Delete</button>`;
            const statusCell = isSelf
                ? `<span class="status-label active">Active</span>`
                : `<div class="status-toggle">
             <span class="status-label ${user.is_active ? "active" : "inactive"}">${user.is_active ? "Active" : "Inactive"}</span>
             <button class="toggle-switch ${user.is_active ? "active" : ""}" data-id="${user.user_id}" data-active="${user.is_active}">
               <span class="toggle-knob"></span>
             </button>
           </div>`;
            const username = user.username.length > 20
                ? user.username.slice(0, 20) + "..."
                : user.username;
            const email = user.email.length > 20
                ? user.email.slice(0, 20) + "..."
                : user.email;
            const avatarHtml = user.avatar
                ? `<img src="/static/${user.avatar}" alt="" style="width:32px;height:32px;border-radius:50%;object-fit:cover;border:1px solid var(--border-default);">`
                : `<span style="display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;border-radius:50%;background-color:var(--accent-gold);color:var(--bg-base);font-weight:bold;font-size:12px;">${getInitials(user.username)}</span>`;
            tr.innerHTML = `
        <td>${avatarHtml}</td>
        <td title="${user.username}">${username}</td>
        <td title="${user.email}">${email}</td>
        <td>${user.role}</td>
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
                    const res = await fetch(`/api/admin/users/${userId}`, {
                        method: "DELETE",
                        credentials: "include",
                    });
                    if (res.ok) {
                        showToast("Member removed.", "success");
                        await loadCompany();
                        loadUsers();
                    }
                    else {
                        const data = await res.json();
                        showToast(data.detail || "Failed to remove member.", "error");
                    }
                });
            });
        });
        tableBody.querySelectorAll(".toggle-switch").forEach((btn) => {
            btn.addEventListener("click", () => {
                const userId = Number(btn.dataset.id);
                const isActive = btn.dataset.active === "true";
                if (isActive) {
                    confirmDoubleAction("Deactivate this team member?", async () => {
                        const res = await fetch(`/api/admin/users/${userId}`, {
                            method: "PATCH",
                            credentials: "include",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ is_active: false }),
                        });
                        if (res.ok) {
                            showToast("Member deactivated.", "success");
                            await loadCompany();
                            loadUsers();
                        }
                        else {
                            const data = await res.json();
                            showToast(data.detail || "Failed to deactivate member.", "error");
                        }
                    }, "Deactivate");
                }
                else {
                    fetch(`/api/admin/users/${userId}`, {
                        method: "PATCH",
                        credentials: "include",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ is_active: true }),
                    }).then(async (res) => {
                        if (res.ok) {
                            showToast("Member activated.", "success");
                            await loadCompany();
                            loadUsers();
                        }
                        else {
                            const data = await res.json();
                            showToast(data.detail || "Failed to activate member.", "error");
                        }
                    });
                }
            });
        });
    }
    else {
        tableBody.innerHTML =
            "<tr><td colspan='8'>Failed to load team members.</td></tr>";
        showToast("Failed to load team members.", "error");
    }
}
async function handleSubmit(e) {
    e.preventDefault();
    const formData = new FormData(form);
    const username = formData.get("username");
    const email = formData.get("email");
    const password = formData.get("password");
    const response = await fetch("/api/admin/users", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, email, password, role: "manager" }),
    });
    if (response.ok) {
        showToast("Member added.", "success");
        closeModal();
        await loadCompany();
        loadUsers();
    }
    else {
        const data = await response.json();
        showToast(data.detail || "Failed to add member.", "error");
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

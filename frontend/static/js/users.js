import { showToast, escapeHtml, fetchJSON, formatDateCell } from "./base.js";
const tableBody = document.querySelector("#users_table_body");
const countEl = document.getElementById("users_count");
loadUsers();
async function loadUsers() {
    if (!tableBody)
        return;
    tableBody.innerHTML = "<tr><td colspan='8'>Loading...</td></tr>";
    try {
        const users = await fetchJSON("/api/super-admin/all-users", { toastErrors: false });
        if (countEl) {
            const active = users.filter((u) => u.is_active).length;
            countEl.textContent = `${active} active / ${users.length} total`;
        }
        tableBody.innerHTML = "";
        if (users.length === 0) {
            tableBody.innerHTML = "<tr><td colspan='8'>No users found.</td></tr>";
            return;
        }
        for (const user of users) {
            const tr = document.createElement("tr");
            const formattedCreated = formatDateCell(user.user_created_at);
            const lastLogin = formatDateCell(user.last_login);
            const status = user.is_active
                ? '<span class="status-label active">Active</span>'
                : '<span class="status-label inactive">Inactive</span>';
            const username = user.username.length > 20
                ? user.username.slice(0, 20) + "..."
                : user.username;
            const email = user.email.length > 20 ? user.email.slice(0, 20) + "..." : user.email;
            tr.innerHTML = `
        <td>${user.user_id}</td>
        <td data-tooltip="${escapeHtml(user.username)}">${escapeHtml(username)}</td>
        <td data-tooltip="${escapeHtml(user.email)}">${escapeHtml(email)}</td>
        <td>${escapeHtml(user.role)}</td>
        <td>${user.company_id ?? "-"}</td>
        <td>${status}</td>
        <td>${lastLogin}</td>
        <td>${formattedCreated}</td>
      `;
            tableBody.appendChild(tr);
        }
    }
    catch (e) {
        tableBody.innerHTML = "<tr><td colspan='8'>Failed to load users.</td></tr>";
        showToast(e.message, "error");
    }
}

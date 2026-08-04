import { showToast, confirmDoubleAction, escapeHtml, fetchJSON, formatDateCell } from "./base.js";
import type { CompanyOut } from "./types.js";

const tableBody = document.querySelector<HTMLTableSectionElement>(
  "#companies_table_body",
);
const countEl = document.getElementById("companies_count");

loadCompanies();

async function loadCompanies(): Promise<void> {
  if (!tableBody) return;
  tableBody.innerHTML = "<tr><td colspan='8'>Loading...</td></tr>";

  try {
    const companies: CompanyOut[] = await fetchJSON<CompanyOut[]>("/api/super-admin/companies", { toastErrors: false });
    if (countEl) {
      countEl.textContent = `${companies.length} compan${companies.length === 1 ? "y" : "ies"}`;
    }
    tableBody.innerHTML = "";

    if (companies.length === 0) {
      tableBody.innerHTML = "<tr><td colspan='8'>No companies found.</td></tr>";
      return;
    }

    for (const company of companies) {
      const tr = document.createElement("tr");

      const formattedDate = formatDateCell(company.company_created_at);

      const companyName: string =
        company.company_name.length > 20
          ? company.company_name.slice(0, 20) + "..."
          : company.company_name;

      tr.innerHTML = `
        <td>${company.company_id}</td>
        <td data-tooltip="${escapeHtml(company.company_name)}">${escapeHtml(companyName)}</td>
        <td>${escapeHtml(company.plan)}</td>
        <td>${company.databases_count}</td>
        <td>${company.managers_count}</td>
        <td>${company.total_storage_mb.toFixed(2)}</td>
        <td>${formattedDate}</td>
        <td>
            <button class="delete-button" data-id="${company.company_id}" data-name="${escapeHtml(company.company_name)}">Delete</button>
        </td>
      `;

      tableBody.appendChild(tr);
    }

    const deleteButtons =
      document.querySelectorAll<HTMLButtonElement>(".delete-button");
    deleteButtons.forEach((button) => {
      button.addEventListener("click", () => {
        const id = button.getAttribute("data-id");
        const name = button.getAttribute("data-name");

        if (id && name) {
          confirmDoubleAction(
            `Are you sure you want to permanently delete: ${name}?`,
            () => deleteCompany(parseInt(id), name),
          );
        }
      });
    });
  } catch {
    tableBody.innerHTML =
      "<tr><td colspan='8'>Failed to load companies.</td></tr>";
  }
}

async function deleteCompany(
  companyId: number,
  companyName: string,
): Promise<void> {
  try {
    await fetchJSON(`/api/super-admin/companies/${companyId}`, { method: "DELETE", toastErrors: false });
    showToast(`The company ${companyName} was deleted.`, "success");
    await loadCompanies();
  } catch (e) {
    showToast((e as Error).message, "error");
  }
}

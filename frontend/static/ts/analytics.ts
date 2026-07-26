declare const Chart: any;

let isProcessing = false;
let charts: any[] = [];

function escapeHtml(s: string): string {
    const d = document.createElement("div");
    d.textContent = s;
    return d.innerHTML;
}

function formatTime(iso: string): string {
    const d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function scrollToBottom() {
    const el = document.getElementById("chat_messages");
    if (el) el.scrollTop = el.scrollHeight;
}

function autoResize(ta: HTMLTextAreaElement) {
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 120) + "px";
}

function setStatus(text: string, processing: boolean) {
    const el = document.getElementById("chat_status");
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("processing", processing);
}

function setProcessing(v: boolean) {
    isProcessing = v;
    const sendBtn = document.getElementById("chat_send_btn") as HTMLButtonElement;
    const stopBtn = document.getElementById("chat_stop_btn");
    const input = document.getElementById("chat_input") as HTMLTextAreaElement;
    if (sendBtn) sendBtn.disabled = v;
    if (stopBtn) (stopBtn as HTMLElement).style.display = v ? "flex" : "none";
    if (input) input.disabled = v;
}

function hideEmpty() {
    const empty = document.getElementById("chat_empty");
    if (empty) empty.style.display = "none";
}

function renderStepLine(tag: string, tagClass: string, content: string, contentClass?: string) {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "step-line";
    div.innerHTML = `<span class="step-tag step-${tagClass}">${escapeHtml(tag)}</span><span class="step-content${contentClass ? " " + contentClass : ""}">${escapeHtml(content)}</span>`;
    container.appendChild(div);
}

function renderUserMessage(text: string) {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    hideEmpty();
    const div = document.createElement("div");
    div.className = "msg msg-user";
    div.innerHTML = `<span class="msg-prefix">&gt;</span> user: ${escapeHtml(text)}`;
    container.appendChild(div);
    scrollToBottom();
}

function renderLoading() {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "step-line";
    div.id = "loading_indicator";
    div.innerHTML = `<span class="step-tag step-system">...</span><div class="loading-dots"><span></span><span></span><span></span></div>`;
    container.appendChild(div);
    scrollToBottom();
}

function removeLoading() {
    const el = document.getElementById("loading_indicator");
    if (el) el.remove();
}

function renderAnswer(text: string) {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "answer-block";
    div.innerHTML = `<div class="answer-label">Final Answer</div>${escapeHtml(text)}`;
    container.appendChild(div);
    scrollToBottom();
}

function renderError(text: string) {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "error-block";
    div.textContent = text;
    container.appendChild(div);
    scrollToBottom();
}

function renderMetaFooter(meta: any) {
    const container = document.getElementById("chat_messages");
    if (!container || !meta) return;
    const div = document.createElement("div");
    div.className = "meta-footer";
    const time = meta.response_time ? `${meta.response_time}s` : "--";
    const calls = meta.api_call_count ?? "--";
    let tokens = 0;
    if (meta.model_used) {
        for (const m of Object.values(meta.model_used) as any[]) {
            tokens += (m.p_tokens || 0) + (m.c_tokens || 0);
        }
    }
    const tokenStr = tokens > 1000 ? `${(tokens / 1000).toFixed(1)}K` : String(tokens);
    div.innerHTML = `<span>Completed in <span class="meta-value">${time}</span></span><span><span class="meta-value">${calls}</span> API calls</span><span><span class="meta-value">${tokenStr}</span> tokens</span>`;
    container.appendChild(div);
    scrollToBottom();
}

function renderHistoryDivider() {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "history-divider";
    div.textContent = "Current Session";
    container.appendChild(div);
}

function renderHistoryEntry(entry: any) {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    hideEmpty();

    const answer = entry.answer || "(no answer)";
    const time = formatTime(entry.created_at);

    const wrapper = document.createElement("div");
    wrapper.className = "msg";
    wrapper.style.marginBottom = "20px";
    wrapper.style.opacity = "0.7";

    const steps = entry.agent_steps || {};
    const totalSteps = (steps.retrieval || 0) + (steps.advisory || 0) + (steps.math || 0) + (steps.graph || 0);

    let metaStr = "";
    if (entry.response_time) metaStr += `${entry.response_time}s`;
    if (totalSteps > 0) metaStr += ` | ${totalSteps} steps`;

    wrapper.innerHTML =
        `<div style="font-size:11px;color:var(--text-dim);margin-bottom:4px;">${escapeHtml(time)}${metaStr ? " &middot; " + escapeHtml(metaStr) : ""}</div>` +
        `<div class="answer-block" style="margin:0;border-left-color:var(--border-default);">` +
        `<div class="answer-label" style="color:var(--text-muted);">Answer</div>` +
        `${escapeHtml(answer)}</div>`;
    container.appendChild(wrapper);
}

function buildSuggestions() {
    const container = document.getElementById("chat_suggestions");
    if (!container) return;
    const suggestions = [
        "Show me total revenue by branch",
        "What are the top 5 expenses this quarter?",
        "Compare Q1 vs Q2 performance",
        "Generate a monthly sales trend chart",
    ];
    container.innerHTML = "";
    for (const s of suggestions) {
        const chip = document.createElement("button");
        chip.className = "suggestion-chip";
        chip.textContent = s;
        chip.addEventListener("click", () => {
            const input = document.getElementById("chat_input") as HTMLTextAreaElement;
            if (input) {
                input.value = s;
                input.focus();
                autoResize(input);
            }
        });
        container.appendChild(chip);
    }
}

function clearGraphs() {
    for (const c of charts) c.destroy();
    charts = [];
    const container = document.getElementById("graphs_container");
    if (container) container.innerHTML = "";
    const count = document.getElementById("graphs_count");
    if (count) count.textContent = "";
}

function renderGraphs(graphs: any[]) {
    if (!graphs || graphs.length === 0) return;
    const container = document.getElementById("graphs_container");
    const empty = document.getElementById("graphs_empty");
    const count = document.getElementById("graphs_count");
    if (!container) return;
    if (empty) empty.style.display = "none";
    if (count) count.textContent = `${graphs.length} chart${graphs.length > 1 ? "s" : ""}`;

    for (const g of graphs) {
        const card = document.createElement("div");
        card.className = "graph-card";
        const title = document.createElement("div");
        title.className = "graph-card-title";
        title.textContent = g.title || g.graph_type + " chart";
        card.appendChild(title);

        const canvas = document.createElement("canvas");
        card.appendChild(canvas);
        container.appendChild(card);

        const labels = (g.data || []).map((row: any) => row[g.x_column] ?? "");
        const values = (g.data || []).map((row: any) => row[g.y_column] ?? 0);

        const isDark = document.documentElement.getAttribute("data-theme") !== "light";
        const gridColor = isDark ? "rgba(255,255,255,0.08)" : "rgba(0,0,0,0.08)";
        const textColor = isDark ? "#adb5bd" : "#6c757d";
        const accentGold = "#ffc107";

        let chartType = g.graph_type;
        if (chartType === "area") chartType = "line";

        const dataset: any = {
            label: g.y_column || "Value",
            data: values,
            backgroundColor: chartType === "line" ? "rgba(255,193,7,0.15)" : accentGold,
            borderColor: accentGold,
            borderWidth: chartType === "line" ? 2 : 1,
            tension: 0.3,
            fill: g.graph_type === "area",
            pointRadius: chartType === "line" ? 3 : 0,
            pointBackgroundColor: accentGold,
        };

        if (chartType === "pie") {
            const pieColors = ["#ffc107", "#198754", "#0d6efd", "#dc3545", "#6f42c1", "#fd7e14", "#20c997", "#d63384"];
            dataset.backgroundColor = values.map((_: any, i: number) => pieColors[i % pieColors.length]);
            dataset.borderColor = isDark ? "#212529" : "#ffffff";
            dataset.borderWidth = 2;
        }

        const chart = new Chart(canvas, {
            type: chartType,
            data: {
                labels: labels,
                datasets: [dataset],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: chartType === "pie", labels: { color: textColor, font: { family: "monospace", size: 11 } } },
                },
                scales: chartType === "pie" ? {} : {
                    x: {
                        ticks: { color: textColor, font: { family: "monospace", size: 10 }, maxRotation: 45 },
                        grid: { color: gridColor },
                    },
                    y: {
                        ticks: { color: textColor, font: { family: "monospace", size: 10 } },
                        grid: { color: gridColor },
                    },
                },
            },
        });
        charts.push(chart);
    }
}

async function loadHistory() {
    try {
        const res = await fetch("/api/chat/history", { credentials: "include" });
        if (!res.ok) return;
        const data = await res.json();
        const history = data?.data?.history || [];
        if (history.length === 0) return;
        for (const entry of history) {
            renderHistoryEntry(entry);
        }
        renderHistoryDivider();
    } catch {
        // silent
    }
}

async function sendMessage() {
    const input = document.getElementById("chat_input") as HTMLTextAreaElement;
    if (!input || isProcessing) return;
    const text = input.value.trim();
    if (!text) return;

    input.value = "";
    input.style.height = "auto";
    renderUserMessage(text);
    setProcessing(true);
    setStatus("Processing...", true);
    renderLoading();

    try {
        const res = await fetch("/api/chat", {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message: text }),
        });

        removeLoading();

        if (!res.ok) {
            renderError(`HTTP ${res.status}: ${res.statusText}`);
            setProcessing(false);
            setStatus("Ready", false);
            return;
        }

        const json = await res.json();

        if (!json.success) {
            renderError(json.message || "An error occurred.");
        } else {
            const steps = json.meta?.agent_steps || {};
            if (steps.retrieval) renderStepLine("RETRIEVAL", "agent", `${steps.retrieval} query execution${steps.retrieval > 1 ? "s" : ""}`);
            if (steps.advisory) renderStepLine("ADVISORY", "agent", `${steps.advisory} knowledge lookup${steps.advisory > 1 ? "s" : ""}`);
            if (steps.math) renderStepLine("MATH", "agent", `${steps.math} calculation${steps.math > 1 ? "s" : ""}`);
            if (steps.graph) renderStepLine("GRAPH", "agent", `${steps.graph} chart${steps.graph > 1 ? "s" : ""} generated`);

            renderAnswer(json.message || "(empty response)");
            renderMetaFooter(json.meta);

            if (json.data?.graphs?.length) {
                renderGraphs(json.data.graphs);
            }
        }
    } catch (e) {
        removeLoading();
        renderError("Network error. Please try again.");
    }

    setProcessing(false);
    setStatus("Ready", false);
}

function stopGeneration() {
    fetch("/api/chat/stop", {
        method: "POST",
        credentials: "include",
    }).catch(() => {});
}

function init() {
    const input = document.getElementById("chat_input") as HTMLTextAreaElement;
    const sendBtn = document.getElementById("chat_send_btn");
    const stopBtn = document.getElementById("chat_stop_btn");

    if (input) {
        input.addEventListener("input", () => autoResize(input));
        input.addEventListener("keydown", (e: KeyboardEvent) => {
            if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
            }
        });
    }

    if (sendBtn) sendBtn.addEventListener("click", sendMessage);
    if (stopBtn) stopBtn.addEventListener("click", stopGeneration);

    buildSuggestions();
    loadHistory();
}

init();

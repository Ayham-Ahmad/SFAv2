import { showToast, escapeHtml } from "./base.js";
let isProcessing = false;
let charts = [];
let graphBuffer = [];
let hasDatabases = false;
let lastToolCallId = null;
let loadingRemoved = false;
let historyLoaded = false;
const errorMessages = {
    "ALL_MODELS_EXHAUSTED": "All AI models are currently unavailable. Please try again later.",
    "BLOCKED": "This query was blocked for safety reasons.",
    "SQL_EXECUTION_ERROR": "A database error occurred while processing your query.",
};
function formatTime(iso) {
    const d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
function scrollToBottom() {
    const el = document.getElementById("chat_messages");
    if (el)
        el.scrollTop = el.scrollHeight;
}
function autoResize(ta) {
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 120) + "px";
}
function setStatus(text, processing) {
    const el = document.getElementById("chat_status");
    if (!el)
        return;
    el.textContent = text;
    el.classList.toggle("processing", processing);
}
function setProcessing(v) {
    isProcessing = v;
    const sendBtn = document.getElementById("chat_send_btn");
    const stopBtn = document.getElementById("chat_stop_btn");
    const input = document.getElementById("chat_input");
    if (sendBtn)
        sendBtn.disabled = v;
    if (stopBtn)
        stopBtn.style.display = v ? "flex" : "none";
    if (input)
        input.disabled = v;
}
function hideEmpty() {
    const empty = document.getElementById("chat_empty");
    if (empty)
        empty.style.display = "none";
}
function renderStepLine(tag, tagClass, content, contentClass, target, detail) {
    const container = target || document.getElementById("chat_messages");
    if (!container)
        return;
    const div = document.createElement("div");
    div.className = "step-line";
    let html = `<span class="step-tag step-${tagClass}">${escapeHtml(tag)}</span><span class="step-content${contentClass ? " " + contentClass : ""}">${escapeHtml(content)}</span>`;
    if (detail && Object.keys(detail).length > 0) {
        const detailStr = typeof detail === "string" ? detail : JSON.stringify(detail, null, 2);
        html += `<span class="tool-detail" onclick="this.classList.toggle('expanded')">${escapeHtml(detailStr)}</span>`;
    }
    div.innerHTML = html;
    container.appendChild(div);
    scrollToBottom();
}
function renderLiveStep(name, description, target) {
    const container = target || document.getElementById("chat_messages");
    if (!container)
        return;
    const existing = document.getElementById(`live-step-${name}`);
    if (existing) {
        existing.classList.add("step-done");
        return;
    }
    const div = document.createElement("div");
    div.className = "step-line live-step step-done";
    div.id = `live-step-${name}`;
    const tagClass = ["retrieval", "advisory", "math", "graph"].includes(name) ? "agent" : "system";
    div.innerHTML = `<span class="step-tag step-${tagClass}">${escapeHtml(name.toUpperCase())}</span><span class="step-content">${escapeHtml(description)}</span>`;
    container.appendChild(div);
    scrollToBottom();
}
function updateLiveStep(id, tag, tagClass, content) {
    const el = document.getElementById(`live-step-${id}`);
    if (!el) {
        renderStepLine(tag, tagClass, content);
        return;
    }
    el.className = "step-line step-done";
    el.innerHTML = `<span class="step-tag step-${tagClass}">${escapeHtml(tag)}</span><span class="step-content">${escapeHtml(content)}</span>`;
    scrollToBottom();
}
function renderThought(thought, target) {
    const container = target || document.getElementById("chat_messages");
    if (!container || !thought)
        return;
    const div = document.createElement("div");
    div.className = "thought-block";
    const lines = thought.split("\n");
    const first = escapeHtml(lines[0]);
    const rest = lines.length > 1 ? escapeHtml(lines.slice(1).join("\n")) : "";
    const expandIcon = lines.length > 1 ? '<span class="thought-expand">&#9654;</span>' : "";
    const restHtml = rest ? `<div class="thought-full" style="display:none">${rest}</div>` : "";
    div.innerHTML = `<span class="step-tag step-thought">THOUGHT</span><span class="thought-text">${first}</span>${expandIcon}${restHtml}`;
    if (lines.length > 1) {
        div.style.cursor = "pointer";
        div.addEventListener("click", () => {
            const full = div.querySelector(".thought-full");
            const icon = div.querySelector(".thought-expand");
            if (full) {
                const hidden = full.style.display === "none";
                full.style.display = hidden ? "block" : "none";
                if (icon)
                    icon.innerHTML = hidden ? "&#9660;" : "&#9654;";
            }
        });
    }
    container.appendChild(div);
    scrollToBottom();
}
function renderUserMessage(text, target) {
    const container = target || document.getElementById("chat_messages");
    if (!container)
        return;
    hideEmpty();
    const div = document.createElement("div");
    div.className = "msg msg-user";
    div.innerHTML = `<span class="msg-prefix">&gt;</span> user: ${escapeHtml(text)}`;
    container.appendChild(div);
    scrollToBottom();
}
function renderLoading() {
    const container = document.getElementById("chat_messages");
    if (!container)
        return;
    const div = document.createElement("div");
    div.className = "step-line";
    div.id = "loading_indicator";
    div.innerHTML = `<span class="step-tag step-system">...</span><div class="loading-dots"><span></span><span></span><span></span></div>`;
    container.appendChild(div);
    scrollToBottom();
}
function removeLoading() {
    const el = document.getElementById("loading_indicator");
    if (el)
        el.remove();
}
function removeLoadingOnce() {
    if (!loadingRemoved) {
        removeLoading();
        loadingRemoved = true;
    }
}
function renderAnswer(text, interactionId, target) {
    const container = target || document.getElementById("chat_messages");
    if (!container)
        return;
    const div = document.createElement("div");
    div.className = "answer-block";
    const feedbackHtml = interactionId
        ? `<div class="feedback-bar" data-id="${interactionId}">
               <span class="feedback-label">Was this helpful?</span>
               <button class="feedback-btn feedback-like" data-id="${interactionId}" data-val="true" title="Like">&#x1F44D;</button>
               <button class="feedback-btn feedback-dislike" data-id="${interactionId}" data-val="false" title="Dislike">&#x1F44E;</button>
           </div>`
        : "";
    div.innerHTML = `<div class="answer-label">Final Answer</div>${escapeHtml(text)}${feedbackHtml}`;
    container.appendChild(div);
    scrollToBottom();
    if (interactionId) {
        div.querySelectorAll(".feedback-btn").forEach((btn) => {
            btn.addEventListener("click", () => handleFeedback(btn, interactionId));
        });
    }
}
function renderError(text, code, target) {
    const container = target || document.getElementById("chat_messages");
    if (!container)
        return;
    const div = document.createElement("div");
    div.className = "error-block";
    if (code) {
        div.innerHTML = `<span class="error-code">[${escapeHtml(code)}]</span> ${escapeHtml(text)}`;
    }
    else {
        div.textContent = text;
    }
    container.appendChild(div);
    scrollToBottom();
}
function renderMetaFooter(meta, target) {
    const container = target || document.getElementById("chat_messages");
    if (!container || !meta)
        return;
    const div = document.createElement("div");
    div.className = "meta-footer";
    const time = meta.response_time ? `${meta.response_time}s` : "--";
    const calls = meta.api_call_count ?? "--";
    let tokens = 0;
    if (meta.model_used) {
        for (const m of Object.values(meta.model_used)) {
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
    if (!container)
        return;
    const div = document.createElement("div");
    div.className = "history-divider";
    div.textContent = "Current Session";
    container.appendChild(div);
}
function renderHistoryEntry(entry) {
    const container = document.getElementById("chat_messages");
    if (!container)
        return;
    hideEmpty();
    const eventLog = entry.event_log || [];
    const time = formatTime(entry.created_at);
    const wrapper = document.createElement("div");
    wrapper.className = "history-entry";
    wrapper.style.marginBottom = "24px";
    wrapper.style.paddingBottom = "24px";
    wrapper.style.borderBottom = "1px solid var(--border-default)";
    const timestamp = document.createElement("div");
    timestamp.style.cssText = "font-size:11px;color:var(--text-dim);margin-bottom:8px;";
    timestamp.textContent = time;
    wrapper.appendChild(timestamp);
    const interactionGraphs = [];
    if (eventLog.length > 0) {
        for (const event of eventLog) {
            if (event.type === "user_message") {
                const msgDiv = document.createElement("div");
                msgDiv.className = "msg msg-user";
                msgDiv.innerHTML = `<span class="msg-prefix">&gt;</span> user: ${escapeHtml(event.message || "")}`;
                wrapper.appendChild(msgDiv);
            }
            else if (event.type === "session") {
                renderStepLine("SESSION", "system", `Query: ${escapeHtml(event.query_echo || "")}`, undefined, wrapper);
            }
            else if (event.type === "step") {
                if (!["tents", "tables"].includes(event.name)) {
                    renderLiveStep(event.name, event.description, wrapper);
                }
            }
            else if (event.type === "tents") {
                const count = event.tent_ids?.length || 0;
                renderStepLine("TENTS", "system", `Selected ${count} database${count !== 1 ? "s" : ""}`, undefined, wrapper);
            }
            else if (event.type === "tables") {
                const tableCount = Object.values(event.tables || {}).flat().length;
                renderStepLine("TABLES", "system", `Identified ${tableCount} table${tableCount !== 1 ? "s" : ""}`, undefined, wrapper);
            }
            else if (event.type === "plan") {
                renderThought(event.steps || "(no plan)", wrapper);
            }
            else if (event.type === "tool_call") {
                const toolName = (event.tool || "").toUpperCase();
                renderStepLine(toolName || "TOOL", "agent", event.friendly || "", undefined, wrapper, event.detail);
            }
            else if (event.type === "tool_result") {
                const rc = event.row_count;
                const colInfo = event.columns?.length ? ` (${event.columns.length} cols)` : "";
                renderStepLine("RESULT", "system", rc != null ? `${rc} row${rc !== 1 ? "s" : ""} returned${colInfo}` : "Query complete", undefined, wrapper);
            }
            else if (event.type === "graph") {
                renderStepLine("GRAPH", "agent", event.title || "Chart generated", undefined, wrapper);
                interactionGraphs.push(event);
            }
            else if (event.type === "verifier") {
                renderStepLine("VERIFIER", "system", event.verified ? "Answer verified" : "Answer corrected", undefined, wrapper);
            }
            else if (event.type === "thought") {
                renderThought(event.thought, wrapper);
            }
            else if (event.type === "answer") {
                const steps = event.meta?.agent_steps || {};
                if (steps.retrieval)
                    renderStepLine("RETRIEVAL", "agent", `${steps.retrieval} query execution${steps.retrieval > 1 ? "s" : ""}`, undefined, wrapper);
                if (steps.advisory)
                    renderStepLine("ADVISORY", "agent", `${steps.advisory} knowledge lookup${steps.advisory > 1 ? "s" : ""}`, undefined, wrapper);
                if (steps.math)
                    renderStepLine("MATH", "agent", `${steps.math} calculation${steps.math > 1 ? "s" : ""}`, undefined, wrapper);
                if (steps.graph)
                    renderStepLine("GRAPH", "agent", `${steps.graph} chart${steps.graph > 1 ? "s" : ""} generated`, undefined, wrapper);
                if (event.success) {
                    renderAnswer(event.message || "(empty response)", event.meta?.interaction_id, wrapper);
                }
                else {
                    renderError(event.message || "An error occurred.", undefined, wrapper);
                }
                if (event.graphs?.length) {
                    renderGraphs(event.graphs);
                }
            }
            else if (event.type === "metadata") {
                renderMetaFooter(event, wrapper);
            }
            else if (event.type === "error") {
                const code = event.code || "";
                const msg = errorMessages[code] || event.message || "An error occurred.";
                renderError(msg, code, wrapper);
            }
        }
        if (interactionGraphs.length > 0) {
            clearGraphs();
            renderGraphs(interactionGraphs);
        }
    }
    else {
        const answer = entry.answer || "(no answer)";
        const steps = entry.agent_steps || {};
        const totalSteps = (steps.retrieval || 0) + (steps.advisory || 0) + (steps.math || 0) + (steps.graph || 0);
        let metaStr = "";
        if (entry.response_time)
            metaStr += `${entry.response_time}s`;
        if (entry.api_call_count)
            metaStr += `${metaStr ? " · " : ""}${entry.api_call_count} API calls`;
        if (totalSteps > 0)
            metaStr += `${metaStr ? " · " : ""}${totalSteps} steps`;
        let tokenStr = "";
        if (entry.model_used) {
            let tokens = 0;
            for (const m of Object.values(entry.model_used)) {
                tokens += (m.p_tokens || 0) + (m.c_tokens || 0);
            }
            if (tokens > 0)
                tokenStr = tokens > 1000 ? `${(tokens / 1000).toFixed(1)}K` : String(tokens);
        }
        let stepLines = "";
        if (steps.retrieval)
            stepLines += `<div class="step-line"><span class="step-tag step-agent">RETRIEVAL</span><span class="step-content">${steps.retrieval} query execution${steps.retrieval > 1 ? "s" : ""}</span></div>`;
        if (steps.advisory)
            stepLines += `<div class="step-line"><span class="step-tag step-agent">ADVISORY</span><span class="step-content">${steps.advisory} knowledge lookup${steps.advisory > 1 ? "s" : ""}</span></div>`;
        if (steps.math)
            stepLines += `<div class="step-line"><span class="step-tag step-agent">MATH</span><span class="step-content">${steps.math} calculation${steps.math > 1 ? "s" : ""}</span></div>`;
        if (steps.graph)
            stepLines += `<div class="step-line"><span class="step-tag step-agent">GRAPH</span><span class="step-content">${steps.graph} chart${steps.graph > 1 ? "s" : ""} generated</span></div>`;
        let modelStr = "";
        if (entry.model_used) {
            const modelNames = Object.keys(entry.model_used);
            if (modelNames.length > 0)
                modelStr = modelNames.join(", ");
        }
        const fallbackDiv = document.createElement("div");
        fallbackDiv.innerHTML =
            `<div style="font-size:11px;color:var(--text-dim);margin-bottom:4px;">${metaStr ? escapeHtml(metaStr) : ""}${tokenStr ? " · " + escapeHtml(tokenStr) + " tokens" : ""}${modelStr ? " · " + escapeHtml(modelStr) : ""}</div>` +
                stepLines +
                `<div class="answer-block" style="margin:0;border-left-color:var(--border-default);">` +
                `<div class="answer-label" style="color:var(--text-muted);">Answer</div>` +
                `${escapeHtml(answer)}</div>`;
        wrapper.appendChild(fallbackDiv);
    }
    const feedbackBar = document.createElement("div");
    feedbackBar.className = "feedback-bar";
    feedbackBar.style.marginTop = "8px";
    if (entry.interaction_id) {
        feedbackBar.innerHTML = `
            <button class="feedback-btn feedback-like${entry.user_feedback === true ? " selected" : ""}" data-id="${entry.interaction_id}" data-val="true" title="Like">&#x1F44D;</button>
            <button class="feedback-btn feedback-dislike${entry.user_feedback === false ? " selected" : ""}" data-id="${entry.interaction_id}" data-val="false" title="Dislike">&#x1F44E;</button>`;
        feedbackBar.querySelectorAll(".feedback-btn").forEach((btn) => {
            btn.addEventListener("click", () => handleFeedback(btn, entry.interaction_id));
        });
    }
    wrapper.appendChild(feedbackBar);
    container.appendChild(wrapper);
}
async function handleFeedback(btn, interactionId) {
    const val = btn.dataset.val === "true";
    const bar = btn.closest(".feedback-bar");
    if (!bar)
        return;
    try {
        const res = await fetch(`/api/chat/feedback/${interactionId}?feedback=${val}`, {
            method: "POST",
            credentials: "include",
        });
        if (!window.requireAuth(res))
            return;
        if (res.ok) {
            bar.querySelectorAll(".feedback-btn").forEach((b) => b.classList.remove("selected"));
            btn.classList.add("selected");
        }
    }
    catch { /* silent */ }
}
function buildSuggestions() {
    const container = document.getElementById("chat_suggestions");
    if (!container)
        return;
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
            const input = document.getElementById("chat_input");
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
    for (const c of charts)
        c.destroy();
    charts = [];
    const container = document.getElementById("graphs_container");
    if (container)
        container.innerHTML = "";
    const count = document.getElementById("graphs_count");
    if (count)
        count.textContent = "";
}
function renderGraphs(graphs) {
    if (!graphs || graphs.length === 0)
        return;
    const container = document.getElementById("graphs_container");
    const empty = document.getElementById("graphs_empty");
    const count = document.getElementById("graphs_count");
    if (!container)
        return;
    if (empty)
        empty.style.display = "none";
    if (count)
        count.textContent = `${graphs.length} chart${graphs.length > 1 ? "s" : ""}`;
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
        const labels = (g.data || []).map((row) => row[g.x_column] ?? "");
        const values = (g.data || []).map((row) => row[g.y_column] ?? 0);
        const isDark = document.documentElement.getAttribute("data-theme") !== "light";
        const gridColor = isDark ? "rgba(255,255,255,0.08)" : "rgba(0,0,0,0.08)";
        const textColor = isDark ? "#adb5bd" : "#6c757d";
        const accentGold = "#ffc107";
        let chartType = g.graph_type;
        if (chartType === "area")
            chartType = "line";
        const dataset = {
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
            dataset.backgroundColor = values.map((_, i) => pieColors[i % pieColors.length]);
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
        if (!window.requireAuth(res))
            return;
        if (!res.ok)
            return;
        const data = await res.json();
        const history = data?.data?.history || [];
        for (const entry of history) {
            renderHistoryEntry(entry);
        }
        if (history.length > 0) {
            renderHistoryDivider();
        }
        historyLoaded = true;
    }
    catch {
        // silent
    }
}
async function sendMessage() {
    const input = document.getElementById("chat_input");
    if (!input || isProcessing)
        return;
    if (!historyLoaded) {
        showToast("Still loading history — please wait.", "success");
        return;
    }
    const text = input.value.trim();
    if (!text)
        return;
    if (!hasDatabases) {
        showToast("Add at least one database in admin settings before chatting.", "error");
        return;
    }
    const selector = document.getElementById("model_selector");
    const selectedModel = selector?.value || "llama-3.1-8b-instant";
    input.value = "";
    input.style.height = "auto";
    renderUserMessage(text);
    setProcessing(true);
    setStatus("Processing...", true);
    loadingRemoved = false;
    renderLoading();
    try {
        const res = await fetch("/api/chat", {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message: text, model: selectedModel }),
        });
        if (!window.requireAuth(res))
            return;
        if (!res.ok) {
            renderError(`HTTP ${res.status}: ${res.statusText}`);
            setProcessing(false);
            setStatus("Ready", false);
            return;
        }
        const reader = res.body?.getReader();
        const decoder = new TextDecoder();
        if (!reader) {
            renderError("Failed to read response stream.");
            setProcessing(false);
            setStatus("Ready", false);
            return;
        }
        let buffer = "";
        while (true) {
            const { done, value } = await reader.read();
            if (done)
                break;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop() || "";
            for (const line of lines) {
                if (!line.startsWith("data: "))
                    continue;
                const payload = line.slice(6);
                try {
                    const event = JSON.parse(payload);
                    if (event.type === "session") {
                        removeLoadingOnce();
                        renderStepLine("SESSION", "system", `Query: ${escapeHtml(event.query_echo || "")}`);
                    }
                    else if (event.type === "step") {
                        removeLoadingOnce();
                        renderLiveStep(event.name, event.description);
                    }
                    else if (event.type === "tents") {
                        removeLoadingOnce();
                        const count = event.tent_ids?.length || 0;
                        updateLiveStep("tents", "TENTS", "system", `Selected ${count} database${count !== 1 ? "s" : ""}`);
                    }
                    else if (event.type === "tables") {
                        removeLoadingOnce();
                        const tableCount = Object.values(event.tables || {}).flat().length;
                        updateLiveStep("tables", "TABLES", "system", `Identified ${tableCount} table${tableCount !== 1 ? "s" : ""}`);
                    }
                    else if (event.type === "plan") {
                        removeLoadingOnce();
                        renderThought(event.steps || "(no plan)");
                    }
                    else if (event.type === "tool_call") {
                        removeLoadingOnce();
                        lastToolCallId = event.tool || null;
                        const toolName = (event.tool || "").toUpperCase();
                        renderStepLine(toolName || "TOOL", "agent", event.friendly || "", undefined, undefined, event.detail);
                    }
                    else if (event.type === "tool_result") {
                        const rc = event.row_count;
                        const colInfo = event.columns?.length ? ` (${event.columns.length} cols)` : "";
                        renderStepLine("RESULT", "system", rc != null ? `${rc} row${rc !== 1 ? "s" : ""} returned${colInfo}` : "Query complete");
                        lastToolCallId = null;
                    }
                    else if (event.type === "graph") {
                        graphBuffer.push(event.chart_config || event);
                        renderStepLine("GRAPH", "agent", (event.chart_config?.title || event.title) || "Chart generated");
                    }
                    else if (event.type === "verifier") {
                        renderStepLine("VERIFIER", "system", event.verified ? "Answer verified" : "Answer corrected");
                    }
                    else if (event.type === "thought") {
                        removeLoadingOnce();
                        renderThought(event.thought);
                    }
                    else if (event.type === "answer") {
                        if (graphBuffer.length > 0) {
                            renderGraphs(graphBuffer);
                            graphBuffer = [];
                        }
                        const steps = event.meta?.agent_steps || {};
                        if (steps.retrieval)
                            renderStepLine("RETRIEVAL", "agent", `${steps.retrieval} query execution${steps.retrieval > 1 ? "s" : ""}`);
                        if (steps.advisory)
                            renderStepLine("ADVISORY", "agent", `${steps.advisory} knowledge lookup${steps.advisory > 1 ? "s" : ""}`);
                        if (steps.math)
                            renderStepLine("MATH", "agent", `${steps.math} calculation${steps.math > 1 ? "s" : ""}`);
                        if (steps.graph)
                            renderStepLine("GRAPH", "agent", `${steps.graph} chart${steps.graph > 1 ? "s" : ""} generated`);
                        if (event.success) {
                            renderAnswer(event.message || "(empty response)", event.meta?.interaction_id);
                        }
                        else {
                            renderError(event.message || "An error occurred.");
                        }
                    }
                    else if (event.type === "error") {
                        const code = event.code || "";
                        const msg = errorMessages[code] || event.message || "An error occurred.";
                        renderError(msg, code);
                    }
                    else if (event.type === "metadata") {
                        renderMetaFooter(event);
                    }
                }
                catch { /* skip malformed lines */ }
            }
        }
    }
    catch {
        removeLoading();
        renderError("Network error. Please try again.");
    }
    setProcessing(false);
    setStatus("Ready", false);
}
async function stopGeneration() {
    try {
        const res = await fetch("/api/chat/stop", {
            method: "POST",
            credentials: "include",
        });
        window.requireAuth(res);
    }
    catch { /* ignore */ }
}
async function populateModelSelector() {
    const selector = document.getElementById("model_selector");
    if (!selector)
        return;
    try {
        const res = await fetch("/api/models/available", { credentials: "include" });
        if (!window.requireAuth(res))
            return;
        if (!res.ok)
            return;
        const models = await res.json();
        selector.innerHTML = "";
        for (const m of models) {
            const opt = document.createElement("option");
            opt.value = m.model_id;
            opt.textContent = m.display_name;
            selector.appendChild(opt);
        }
        if (selector.options.length > 0) {
            selector.selectedIndex = selector.options.length - 1;
        }
    }
    catch { /* silent */ }
}
function init() {
    const input = document.getElementById("chat_input");
    const sendBtn = document.getElementById("chat_send_btn");
    const stopBtn = document.getElementById("chat_stop_btn");
    if (input) {
        input.addEventListener("input", () => autoResize(input));
        input.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
            }
        });
    }
    if (sendBtn)
        sendBtn.addEventListener("click", sendMessage);
    if (stopBtn)
        stopBtn.addEventListener("click", stopGeneration);
    checkDatabases();
    populateModelSelector();
    buildSuggestions();
    loadHistory();
}
async function checkDatabases() {
    try {
        const res = await fetch("/api/chat/status", { credentials: "include" });
        if (!window.requireAuth(res))
            return;
        if (!res.ok) {
            hasDatabases = false;
            showChatLocked("check", "Unable to verify database status.");
            return;
        }
        const status = await res.json();
        hasDatabases = !status.locked;
        if (status.locked) {
            if (status.total_count === 0) {
                showChatLocked("none", "Add at least one database in admin settings before using the chat.");
            }
            else {
                showChatLocked("inactive", "Check your database connections in admin settings.");
            }
        }
    }
    catch {
        hasDatabases = false;
        showChatLocked("check", "Unable to verify database status.");
    }
}
function showChatLocked(reason, subtitle) {
    const empty = document.getElementById("chat_empty");
    if (empty) {
        const title = empty.querySelector(".chat-empty-title");
        const subEl = empty.querySelector(".chat-empty-subtitle");
        const suggestions = empty.querySelector(".chat-suggestions");
        const titles = {
            none: "No databases configured",
            inactive: "No active databases",
            check: "Cannot verify databases",
        };
        if (title)
            title.textContent = titles[reason] || "Chat unavailable";
        if (subEl)
            subEl.textContent = subtitle;
        if (suggestions)
            suggestions.style.display = "none";
    }
    const input = document.getElementById("chat_input");
    const sendBtn = document.getElementById("chat_send_btn");
    if (input) {
        input.disabled = true;
        input.placeholder = "Add a database in admin settings to start chatting...";
    }
    if (sendBtn)
        sendBtn.disabled = true;
}
init();

import { showToast, escapeHtml, confirmDoubleAction } from "./base.js";

declare const Chart: any;
declare const marked: { parse(text: string, options?: { breaks?: boolean; gfm?: boolean }): string; };

let isProcessing = false;
let stopController: AbortController | null = null;
let stopRequested = false;
let charts: any[] = [];
let graphBuffer: any[] = [];
let hasDatabases = false;
let loadingRemoved = false;
let historyLoaded = false;
let savedGraphCount = 0;
let trackingHistory: any[] = [];

function cssVar(name: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

const errorMessages: Record<string, string> = {
    "ALL_MODELS_EXHAUSTED": "All AI models are currently unavailable. Please try again later.",
    "BLOCKED": "This query was blocked for safety reasons.",
    "SQL_EXECUTION_ERROR": "A database error occurred while processing your query.",
};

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
    if (!v) {
        stopRequested = false;
        stopController = null;
        if (stopBtn) (stopBtn as HTMLElement).textContent = "\u25A0";
    }
}

function hideEmpty() {
    const empty = document.getElementById("chat_empty");
    if (empty) empty.style.display = "none";
}

function renderStepLine(tag: string, tagClass: string, content: string, contentClass?: string, target?: HTMLElement, detail?: any) {
    const container = target || document.getElementById("chat_messages");
    if (!container) return;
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

function renderLiveStep(name: string, description: string, target?: HTMLElement) {
    const container = target || document.getElementById("chat_messages");
    if (!container) return;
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

function updateTrackingTag(tag: { name: string; label: string }) {
    const container = document.getElementById("chat_messages");
    if (!container || !tag) return;
    trackingHistory.push(tag);

    const statusEl = document.getElementById("chat_status");
    if (statusEl) {
        statusEl.textContent = tag.name;
        statusEl.classList.add("processing");
    }

    let widget = document.getElementById("tracking_widget");
    if (!widget) {
        widget = document.createElement("div");
        widget.id = "tracking_widget";
        widget.className = "tracking-widget";
        widget.innerHTML = `<div class="tracking-widget-row"><span class="step-tag step-system tracking-tag-label"></span><span class="tracking-tag-content"></span><span class="tracking-toggle">&#9654;</span></div>`;
        widget.addEventListener("click", toggleTrackingHistory);
        container.appendChild(widget);
    }

    const tagEl = widget.querySelector<HTMLElement>(".tracking-tag-label");
    const contentEl = widget.querySelector<HTMLElement>(".tracking-tag-content");
    const toggle = widget.querySelector<HTMLElement>(".tracking-toggle");
    if (tagEl) tagEl.textContent = tag.name;
    if (contentEl) contentEl.textContent = tag.label || "";
    if (toggle) toggle.textContent = "\u25B6";
    widget.classList.remove("done");
    widget.classList.remove("expanded");
    const history = widget.querySelector<HTMLElement>(".tracking-history");
    if (history) history.remove();
    container.appendChild(widget);
    scrollToBottom();
}

function toggleTrackingHistory() {
    const widget = document.getElementById("tracking_widget");
    if (!widget) return;
    const history = widget.querySelector<HTMLElement>(".tracking-history");
    const toggle = widget.querySelector<HTMLElement>(".tracking-toggle");

    if (widget.classList.contains("expanded")) {
        widget.classList.remove("expanded");
        if (history) history.remove();
        if (toggle) toggle.textContent = "\u25B6";
        return;
    }

    widget.classList.add("expanded");
    let panel = history;
    if (!panel) {
        panel = document.createElement("div");
        panel.className = "tracking-history";
        widget.appendChild(panel);
    }
    panel.innerHTML = trackingHistory.map(t =>
        `<div class="step-line"><span class="step-tag step-system">${escapeHtml(t.name)}</span><span class="step-content">${escapeHtml(t.label || "")}</span></div>`
    ).join("");
    if (toggle) toggle.textContent = "\u25BC";
}

function finalizeTrackingTag() {
    const widget = document.getElementById("tracking_widget");
    if (widget) widget.classList.add("done");
    removeLoadingOnce();
    const statusEl = document.getElementById("chat_status");
    if (statusEl) {
        statusEl.textContent = "Ready";
        statusEl.classList.remove("processing");
    }
}

function renderThought(thought: string, target?: HTMLElement, tag?: string, tagClass?: string) {
    const container = target || document.getElementById("chat_messages");
    if (!container || !thought) return;
    const div = document.createElement("div");
    div.className = "thought-block";
    const lines = thought.split("\n");
    const firstLine = lines[0];
    const words = firstLine.split(/\s+/);
    const preview = words.length > 8 ? words.slice(0, 8).join(" ") + "..." : firstLine;
    const first = escapeHtml(preview);
    const rest = lines.length > 1 ? escapeHtml(lines.slice(1).join("\n")) : "";
    const expandIcon = lines.length > 1 ? '<span class="thought-expand">&#9654;</span>' : "";
    const restHtml = rest ? `<div class="thought-full" style="display:none">${rest}</div>` : "";
    const tagLabel = tag || "THOUGHT";
    const cls = tagClass || "thought";
    div.innerHTML = `<span class="step-tag step-${cls}">${escapeHtml(tagLabel)}</span><div class="thought-content"><span class="thought-text">${first}</span>${expandIcon}${restHtml}</div>`;
    if (lines.length > 1) {
        div.style.cursor = "pointer";
        div.addEventListener("click", () => {
            const full = div.querySelector<HTMLElement>(".thought-full");
            const icon = div.querySelector<HTMLElement>(".thought-expand");
            if (full) {
                const hidden = full.style.display === "none";
                full.style.display = hidden ? "block" : "none";
                if (icon) icon.innerHTML = hidden ? "&#9660;" : "&#9654;";
            }
        });
    }
    container.appendChild(div);
    scrollToBottom();
}

function renderUserMessage(text: string, target?: HTMLElement) {
    const container = target || document.getElementById("chat_messages");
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

function removeLoadingOnce() {
    if (!loadingRemoved) {
        removeLoading();
        loadingRemoved = true;
    }
}

function buildFeedbackHtml(interactionId: number, userFeedback?: boolean): string {
    const likeSel = userFeedback === true ? " selected" : "";
    const disSel = userFeedback === false ? " selected" : "";
    return `<div class="feedback-bar" data-id="${interactionId}">
        <span class="feedback-label">Was this helpful?</span>
        <button class="feedback-btn feedback-like${likeSel}" data-id="${interactionId}" data-val="true" title="Like">&#x1F44D;</button>
        <button class="feedback-btn feedback-dislike${disSel}" data-id="${interactionId}" data-val="false" title="Dislike">&#x1F44E;</button>
    </div>`;
}

function wireFeedbackButtons(container: HTMLElement, interactionId: number) {
    container.querySelectorAll(".feedback-btn").forEach((btn) => {
        btn.addEventListener("click", () => handleFeedback(btn as HTMLButtonElement, interactionId));
    });
}

function renderAnswer(text: string, interactionId?: number, target?: HTMLElement, citations?: string[], userFeedback?: boolean) {
    const container = target || document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "answer-block";
    const rendered = (typeof marked !== "undefined" && marked.parse)
        ? marked.parse(text, { breaks: true, gfm: true })
        : escapeHtml(text);
    const citationHtml = citations && citations.length > 0
        ? `<div class="answer-citations">${citations.map(c => `<div class="citation-item">${escapeHtml(c)}</div>`).join("")}</div>`
        : "";
    const feedbackHtml = interactionId ? buildFeedbackHtml(interactionId, userFeedback) : "";
    div.innerHTML = `<div class="answer-label">Final Answer</div>${rendered}${citationHtml}${feedbackHtml}`;
    container.appendChild(div);
    scrollToBottom();

    if (interactionId) {
        wireFeedbackButtons(div, interactionId);
    }
}

function renderError(text: string, code?: string, target?: HTMLElement) {
    const container = target || document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "error-block";
    if (code) {
        div.innerHTML = `<span class="error-code">[${escapeHtml(code)}]</span> ${escapeHtml(text)}`;
    } else {
        div.textContent = text;
    }
    container.appendChild(div);
    scrollToBottom();
}

function renderMetaFooter(meta: any, target?: HTMLElement) {
    const container = target || document.getElementById("chat_messages");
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

function renderHistoryEntry(entry: any) {
    const container = document.getElementById("chat_messages");
    if (!container) return;
    hideEmpty();

    const eventLog = entry.event_log || [];
    const time = formatTime(entry.created_at);

    const wrapper = document.createElement("div");
    wrapper.className = "history-entry";

    const timestamp = document.createElement("div");
    timestamp.className = "history-entry-time";
    timestamp.textContent = time;
    wrapper.appendChild(timestamp);

    const interactionGraphs: any[] = [];

    if (eventLog.length > 0) {
        for (const event of eventLog) {
            if (event.type === "user_message") {
                const msgDiv = document.createElement("div");
                msgDiv.className = "msg msg-user";
                msgDiv.innerHTML = `<span class="msg-prefix">&gt;</span> user: ${escapeHtml(event.message || "")}`;
                wrapper.appendChild(msgDiv);
            } else if (event.type === "session") {
                renderStepLine("SESSION", "system", `Query: ${escapeHtml(event.query_echo || "")}`, undefined, wrapper);
            } else if (event.type === "step") {
                if (!["tents", "tables"].includes(event.name)) {
                    renderLiveStep(event.name, event.description, wrapper);
                }
            } else if (event.type === "tents") {
                const count = event.tent_ids?.length || 0;
                renderStepLine("TENTS", "system", `Selected ${count} database${count !== 1 ? "s" : ""}`, undefined, wrapper);
            } else if (event.type === "tables") {
                const tableCount = (event.tables || []).reduce((n: number, sel: { tables?: string[] }) => n + (sel.tables || []).length, 0);
                renderStepLine("TABLES", "system", `Identified ${tableCount} table${tableCount !== 1 ? "s" : ""}`, undefined, wrapper);
            } else if (event.type === "plan") {
                renderThought(event.steps || "(no plan)", wrapper, "PLAN", "plan");
            } else if (event.type === "tool_call") {
                const toolName = (event.tool || "").toUpperCase();
                renderStepLine(toolName || "TOOL", "agent", event.friendly || "", undefined, wrapper, event.detail);
            } else if (event.type === "tool_result") {
                const rc = event.row_count;
                const colInfo = event.columns?.length ? ` (${event.columns.length} cols)` : "";
                renderStepLine("RESULT", "system", rc != null ? `${rc} row${rc !== 1 ? "s" : ""} returned${colInfo}` : "Query complete", undefined, wrapper);
            } else if (event.type === "graph") {
                renderStepLine("GRAPH", "agent", event.title || "Chart generated", undefined, wrapper);
                interactionGraphs.push(event);
            } else if (event.type === "verifier") {
                renderStepLine("VERIFIER", "system", event.verified ? "Answer verified" : "Answer corrected", undefined, wrapper);
            } else if (event.type === "thought") {
                renderThought(event.thought, wrapper);
            } else if (event.type === "answer") {
                const steps = event.meta?.agent_steps || {};
                if (steps.retrieval) renderStepLine("RETRIEVAL", "agent", `${steps.retrieval} query execution${steps.retrieval > 1 ? "s" : ""}`, undefined, wrapper);
                if (steps.advisory) renderStepLine("ADVISORY", "agent", `${steps.advisory} knowledge lookup${steps.advisory > 1 ? "s" : ""}`, undefined, wrapper);
                if (steps.math) renderStepLine("MATH", "agent", `${steps.math} calculation${steps.math > 1 ? "s" : ""}`, undefined, wrapper);
                if (steps.graph) renderStepLine("GRAPH", "agent", `${steps.graph} chart${steps.graph > 1 ? "s" : ""} generated`, undefined, wrapper);

                renderAnswer(event.message || "(empty response)", event.meta?.interaction_id, wrapper, event.citations, entry.user_feedback);

                if (event.graphs?.length) {
                    renderGraphs(event.graphs);
                }
            } else if (event.type === "metadata") {
                renderMetaFooter(event, wrapper);
            } else if (event.type === "error") {
                const code = event.code || "";
                const msg = errorMessages[code] || event.message || "An error occurred.";
                renderError(msg, code, wrapper);
            }
        }
        if (interactionGraphs.length > 0) {
            clearGraphs();
            renderGraphs(interactionGraphs);
        }
    } else {
        const answer = entry.answer || "(no answer)";
        const steps = entry.agent_steps || {};
        const totalSteps = (steps.retrieval || 0) + (steps.advisory || 0) + (steps.math || 0) + (steps.graph || 0);

        let metaStr = "";
        if (entry.response_time) metaStr += `${entry.response_time}s`;
        if (entry.api_call_count) metaStr += `${metaStr ? " · " : ""}${entry.api_call_count} API calls`;
        if (totalSteps > 0) metaStr += `${metaStr ? " · " : ""}${totalSteps} steps`;

        let tokenStr = "";
        if (entry.model_used) {
            let tokens = 0;
            for (const m of Object.values(entry.model_used) as any[]) {
                tokens += (m.p_tokens || 0) + (m.c_tokens || 0);
            }
            if (tokens > 0) tokenStr = tokens > 1000 ? `${(tokens / 1000).toFixed(1)}K` : String(tokens);
        }

        let stepLines = "";
        if (steps.retrieval) stepLines += `<div class="step-line"><span class="step-tag step-agent">RETRIEVAL</span><span class="step-content">${steps.retrieval} query execution${steps.retrieval > 1 ? "s" : ""}</span></div>`;
        if (steps.advisory) stepLines += `<div class="step-line"><span class="step-tag step-agent">ADVISORY</span><span class="step-content">${steps.advisory} knowledge lookup${steps.advisory > 1 ? "s" : ""}</span></div>`;
        if (steps.math) stepLines += `<div class="step-line"><span class="step-tag step-agent">MATH</span><span class="step-content">${steps.math} calculation${steps.math > 1 ? "s" : ""}</span></div>`;
        if (steps.graph) stepLines += `<div class="step-line"><span class="step-tag step-agent">GRAPH</span><span class="step-content">${steps.graph} chart${steps.graph > 1 ? "s" : ""} generated</span></div>`;

        let modelStr = "";
        if (entry.model_used) {
            const modelNames = Object.keys(entry.model_used);
            if (modelNames.length > 0) modelStr = modelNames.join(", ");
        }

        const fallbackDiv = document.createElement("div");
        const feedbackHtml = entry.interaction_id ? buildFeedbackHtml(entry.interaction_id, entry.user_feedback) : "";
        fallbackDiv.innerHTML =
            `<div class="history-entry-time">${metaStr ? escapeHtml(metaStr) : ""}${tokenStr ? " · " + escapeHtml(tokenStr) + " tokens" : ""}${modelStr ? " · " + escapeHtml(modelStr) : ""}</div>` +
            stepLines +
            `<div class="answer-block"><div class="answer-label">Final Answer</div>` +
            `${escapeHtml(answer)}${feedbackHtml}</div>`;
        wrapper.appendChild(fallbackDiv);
        if (entry.interaction_id) {
            wireFeedbackButtons(fallbackDiv, entry.interaction_id);
        }
    }

    container.appendChild(wrapper);
}

async function handleFeedback(btn: HTMLButtonElement, interactionId: number) {
    const val = btn.dataset.val === "true";
    const bar = btn.closest(".feedback-bar");
    if (!bar) return;

    try {
        const res = await fetch(`/api/chat/feedback/${interactionId}?feedback=${val}`, {
            method: "POST",
            credentials: "include",
        });
        if (!(window as any).requireAuth(res)) return;
        if (res.ok) {
            bar.querySelectorAll(".feedback-btn").forEach((b) => b.classList.remove("selected"));
            btn.classList.add("selected");
        }
    } catch { /* silent */ }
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

function buildGraphSourceCaption(g: any): HTMLElement | null {
    const prov = g.provenance || {};
    if (!prov.source_query && !prov.source_expression) return null;

    const cap = document.createElement("div");
    cap.className = "graph-card-source";

    const parts: string[] = [];
    if (prov.tables?.length) parts.push(prov.tables.join(", "));
    if (prov.columns?.length) parts.push(prov.columns.join(", "));

    if (parts.length) {
        const line1 = document.createElement("div");
        line1.textContent = "Source: " + parts.join(" · ");
        cap.appendChild(line1);
    }

    const snippet = prov.source_expression
        ? prov.source_expression
        : prov.source_query;
    if (snippet) {
        const line2 = document.createElement("div");
        line2.className = "graph-card-source-snippet";
        line2.title = snippet;
        line2.textContent = (prov.source_type ? prov.source_type.toUpperCase() + ": " : "") + snippet;
        cap.appendChild(line2);
    }

    return cap;
}

function renderGraphs(graphs: any[]) {
    if (!graphs || graphs.length === 0) return;
    const container = document.getElementById("graphs_container");
    const empty = document.getElementById("graphs_empty");
    const count = document.getElementById("graphs_count");
    if (!container) return;
    if (empty) empty.style.display = "none";
    if (count) count.textContent = `${graphs.length} chart${graphs.length > 1 ? "s" : ""}`;

    const accentRgb = cssVar("--accent-primary-rgb");
    const gridColor = `rgba(${accentRgb}, 0.12)`;
    const textColor = cssVar("--text-secondary");
    const accentColor = cssVar("--accent-primary");
    const baseColor = cssVar("--bg-base");

    for (const g of graphs) {
        const card = document.createElement("div");
        card.className = "graph-card";
        const titleEl = document.createElement("div");
        titleEl.className = "graph-card-title";
        titleEl.textContent = g.title || g.chart_type + " chart";
        card.appendChild(titleEl);

        const canvas = document.createElement("canvas");
        card.appendChild(canvas);
        const caption = buildGraphSourceCaption(g);
        if (caption) card.appendChild(caption);
        container.appendChild(card);

        const labels = g.labels || [];
        const datasets = g.datasets || [];
        const axis = g.axis_labels || {};
        const opts = g.options || {};

        let chartType = g.chart_type;
        if (chartType === "area") chartType = "line";

        const colors = ["#ffc107", "#198754", "#0d6efd", "#dc3545", "#6f42c1", "#fd7e14", "#20c997", "#d63384"];
        const isSingle = datasets.length <= 1;

        const chartDatasets = datasets.map((ds: any, i: number) => {
            const ci = colors[i % colors.length];
            const d: any = { label: ds.label || "Value", data: ds.values || [] };

            if (chartType === "line") {
                d.borderColor = accentColor;
                d.borderWidth = 2;
                d.tension = opts.smooth ? 0.3 : 0;
                d.fill = opts.fill_area ? true : false;
                d.pointRadius = opts.show_points ? 3 : 0;
                d.pointBackgroundColor = accentColor;
                d.backgroundColor = opts.fill_area ? `rgba(${accentRgb}, 0.15)` : "transparent";
            } else if (chartType === "bar") {
                d.backgroundColor = isSingle ? accentColor : ci;
                d.borderColor = isSingle ? accentColor : ci;
                d.borderWidth = 1;
            } else if (chartType === "pie") {
                d.backgroundColor = labels.map((_: any, j: number) => colors[j % colors.length]);
                d.borderColor = baseColor;
                d.borderWidth = 2;
            } else if (chartType === "radar") {
                d.backgroundColor = `rgba(${accentRgb}, 0.15)`;
                d.borderColor = ci;
                d.pointBackgroundColor = ci;
                d.borderWidth = 2;
            } else if (chartType === "scatter") {
                d.backgroundColor = accentColor;
                d.pointRadius = 4;
                d.borderColor = accentColor;
            }

            return d;
        });

        const config: any = {
            type: chartType,
            data: { labels: chartType === "scatter" ? [] : labels, datasets: chartDatasets },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        display: chartType === "pie" || chartType === "radar" || datasets.length > 1,
                        labels: { color: textColor, font: { family: "monospace", size: 11 } },
                    },
                },
            },
        };

        if (chartType !== "pie" && chartType !== "radar" && chartType !== "scatter") {
            config.options.scales = {
                x: {
                    title: { display: !!axis.x, text: axis.x || "" },
                    ticks: { color: textColor, font: { family: "monospace", size: 10 }, maxRotation: 45 },
                    grid: { color: gridColor },
                },
                y: {
                    title: { display: !!axis.y, text: axis.y || "" },
                    ticks: { color: textColor, font: { family: "monospace", size: 10 } },
                    grid: { color: gridColor },
                },
            };
        } else if (chartType === "scatter") {
            config.options.scales = {
                x: {
                    type: "linear", position: "bottom",
                    title: { display: !!axis.x, text: axis.x || "" },
                    ticks: { color: textColor, font: { family: "monospace", size: 10 } },
                    grid: { color: gridColor },
                },
                y: {
                    title: { display: !!axis.y, text: axis.y || "" },
                    ticks: { color: textColor, font: { family: "monospace", size: 10 } },
                    grid: { color: gridColor },
                },
            };
        } else if (chartType === "radar") {
            config.options.scales = {
                r: {
                    ticks: { color: textColor, font: { family: "monospace", size: 10 }, backdropColor: "transparent" },
                    grid: { color: gridColor },
                    pointLabels: { color: textColor, font: { family: "monospace", size: 11 } },
                },
            };
        }

        if (g.chart_type === "bar" && opts.horizontal) {
            config.options.indexAxis = "y";
        }

        if (g.chart_type === "pie" && opts.show_donut) {
            config.type = "doughnut";
        }

        if (g.chart_type === "area" && opts.stacked && config.options.scales) {
            const s = config.options.scales;
            if (s.x) s.x.stacked = true;
            if (s.y) s.y.stacked = true;
        }

        const chart = new Chart(canvas, config);
        charts.push(chart);
    }
}

function updateGraphsDeleteBtn() {
    const btn = document.getElementById("graphs_delete_all");
    if (btn) btn.classList.toggle("show", charts.length > 0 || savedGraphCount > 0);
}

async function loadSavedGraphs() {
    try {
        const res = await fetch("/api/graphs/session", { credentials: "include" });
        if (!res.ok) return;
        const data = await res.json();
        const graphs = data?.data?.graphs || [];
        savedGraphCount = graphs.length;
        if (graphs.length > 0) {
            clearGraphs();
            renderGraphs(graphs);
        }
        updateGraphsDeleteBtn();
    } catch { /* ignore */ }
}

function deleteAllGraphs() {
    confirmDoubleAction("Delete all saved graphs? This cannot be undone.", async () => {
        try {
            const res = await fetch("/api/graphs/session/all", { method: "DELETE", credentials: "include" });
            if (!res.ok) return;
            clearGraphs();
            savedGraphCount = 0;
            updateGraphsDeleteBtn();
            const empty = document.getElementById("graphs_empty");
            if (empty) empty.style.display = "flex";
        } catch { /* ignore */ }
    }, "Delete", false);
}

function clearChat() {
    if (isProcessing) {
        showToast("Wait for the current request to finish before clearing.", "success");
        return;
    }
    confirmDoubleAction("Clear the chat history? This hides past conversations for this account.", async () => {
        try {
            const res = await fetch("/api/chat/clear", { method: "POST", credentials: "include" });
            if (!(window as any).requireAuth(res)) return;
            if (!res.ok) return;

            const container = document.getElementById("chat_messages");
            const empty = document.getElementById("chat_empty");
            if (container) {
                for (const child of Array.from(container.children)) {
                    if (child !== empty) child.remove();
                }
            }
            if (empty) empty.style.display = "flex";
            scrollToBottom();
        } catch { /* ignore */ }
    }, "Delete", false);
}

async function loadHistory() {
    try {
        const res = await fetch("/api/chat/history", { credentials: "include" });
        if (!(window as any).requireAuth(res)) return;
        if (!res.ok) return;
        const data = await res.json();
        const history = data?.data?.history || [];
        for (const entry of history) {
            renderHistoryEntry(entry);
        }
        scrollToBottom();
        historyLoaded = true;
    } catch {
        // silent
    }
}

async function sendMessage() {
    const input = document.getElementById("chat_input") as HTMLTextAreaElement;
    if (!input || isProcessing) return;
    if (!historyLoaded) {
        showToast("Still loading history — please wait.", "success");
        return;
    }
    const text = input.value.trim();
    if (!text) return;
    if (!hasDatabases) {
        showToast("Add at least one database in admin settings before chatting.", "error");
        return;
    }

    const selector = document.getElementById("model_selector") as HTMLSelectElement;
    const selectedModel = selector?.value || "llama-3.1-8b-instant";

    input.value = "";
    input.style.height = "auto";
    renderUserMessage(text);
    setProcessing(true);
    setStatus("Processing...", true);
    loadingRemoved = false;
    stopRequested = false;
    trackingHistory = [];
    renderLoading();
    stopController = new AbortController();

    try {
        const res = await fetch("/api/chat", {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message: text, model: selectedModel }),
            signal: stopController.signal,
        });

        if (!(window as any).requireAuth(res)) return;
        if (!res.ok) {
            removeLoading();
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
            if (done) break;
            buffer += decoder.decode(value, { stream: true });

            const lines = buffer.split("\n");
            buffer = lines.pop() || "";

            for (const line of lines) {
                if (!line.startsWith("data: ")) continue;
                const payload = line.slice(6);
                try {
                    const event = JSON.parse(payload);

                    if (event.type === "tracking") {
                        removeLoadingOnce();
                        updateTrackingTag(event.tag);
                    } else if (event.type === "graph") {
                        graphBuffer.push(event.chart_config || event);
                    } else if (event.type === "answer") {
                        if (graphBuffer.length > 0) {
                            renderGraphs(graphBuffer);
                            graphBuffer = [];
                        }
                        finalizeTrackingTag();
                        const steps = event.meta?.agent_steps || {};
                        if (steps.retrieval) renderStepLine("RETRIEVAL", "agent", `${steps.retrieval} query execution${steps.retrieval > 1 ? "s" : ""}`);
                        if (steps.advisory) renderStepLine("ADVISORY", "agent", `${steps.advisory} knowledge lookup${steps.advisory > 1 ? "s" : ""}`);
                        if (steps.math) renderStepLine("MATH", "agent", `${steps.math} calculation${steps.math > 1 ? "s" : ""}`);
                        if (steps.graph) renderStepLine("GRAPH", "agent", `${steps.graph} chart${steps.graph > 1 ? "s" : ""} generated`);

                        renderAnswer(event.message || "(empty response)", event.meta?.interaction_id, undefined, event.citations);
                        loadSavedGraphs();
                    } else if (event.type === "done") {
                        finalizeTrackingTag();
                    } else if (event.type === "stopped") {
                        removeLoading();
                        finalizeTrackingTag();
                        renderStepLine("STOPPED", "system", event.message || "Generation stopped by user.");
                    } else if (event.type === "error") {
                        finalizeTrackingTag();
                        const code = event.code || "";
                        const msg = errorMessages[code] || event.message || "An error occurred.";
                        renderError(msg, code);
                    } else if (event.type === "metadata") {
                        renderMetaFooter(event);
                    }
                } catch { /* skip malformed lines */ }
            }
        }
    } catch {
        removeLoading();
        finalizeTrackingTag();
        if (stopRequested) {
            renderStepLine("STOPPED", "system", "Generation stopped by user.");
        } else {
            renderError("Network error. Please try again.");
        }
    }

    setProcessing(false);
    setStatus("Ready", false);
}

async function stopGeneration() {
    if (!isProcessing || stopRequested) return;
    stopRequested = true;
    const stopBtn = document.getElementById("chat_stop_btn");
    if (stopBtn) (stopBtn as HTMLElement).textContent = "Stopping...";
    try {
        const res = await fetch("/api/chat/stop", {
            method: "POST",
            credentials: "include",
        });
        (window as any).requireAuth(res);
    } catch { /* ignore */ }
    if (stopController) stopController.abort();
}

async function populateModelSelector() {
    const selector = document.getElementById("model_selector") as HTMLSelectElement;
    if (!selector) return;

    try {
        const res = await fetch("/api/models/available", { credentials: "include" });
        if (!(window as any).requireAuth(res)) return;
        if (!res.ok) return;
        const models: { model_id: string; display_name: string }[] = await res.json();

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
    } catch { /* silent */ }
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

    const clearChatBtn = document.getElementById("chat_clear_btn");
    if (clearChatBtn) clearChatBtn.addEventListener("click", clearChat);

    const deleteAllBtn = document.getElementById("graphs_delete_all");
    if (deleteAllBtn) deleteAllBtn.addEventListener("click", deleteAllGraphs);

    checkDatabases();
    populateModelSelector();
    buildSuggestions();
    loadHistory();
    loadSavedGraphs();
}

async function checkDatabases(): Promise<void> {
    try {
        const res = await fetch("/api/chat/status", { credentials: "include" });
        if (!(window as any).requireAuth(res)) return;
        if (!res.ok) {
            hasDatabases = false;
            showChatLocked("check", "Unable to verify database status.");
            return;
        }
        const status: { total_count: number; active_count: number; locked: boolean } = await res.json();
        hasDatabases = !status.locked;
        if (status.locked) {
            if (status.total_count === 0) {
                showChatLocked("none", "Add at least one database in admin settings before using the chat.");
            } else {
                showChatLocked("inactive", "Check your database connections in admin settings.");
            }
        }
    } catch {
        hasDatabases = false;
        showChatLocked("check", "Unable to verify database status.");
    }
}

function showChatLocked(reason: "none" | "inactive" | "check", subtitle: string): void {
    const empty = document.getElementById("chat_empty");
    if (empty) {
        const title = empty.querySelector(".chat-empty-title");
        const subEl = empty.querySelector(".chat-empty-subtitle");
        const suggestions = empty.querySelector(".chat-suggestions");
        const titles: Record<string, string> = {
            none: "No databases configured",
            inactive: "No active databases",
            check: "Cannot verify databases",
        };
        if (title) title.textContent = titles[reason] || "Chat unavailable";
        if (subEl) subEl.textContent = subtitle;
        if (suggestions) (suggestions as HTMLElement).style.display = "none";
    }
    const input = document.getElementById("chat_input") as HTMLTextAreaElement;
    const sendBtn = document.getElementById("chat_send_btn") as HTMLButtonElement;
    if (input) {
        input.disabled = true;
        input.placeholder = "Add a database in admin settings to start chatting...";
    }
    if (sendBtn) sendBtn.disabled = true;
}

init();

import { showToast, escapeHtml, confirmDoubleAction, sanitizeHtml, fetchJSON, getCsrfToken } from "./base.js";
import { applyPlanBlockOverlay, buildChartJsConfig, stopLiveGraph, stopAllLiveGraphs } from "./graphs.js";
import type { ChartConfig, TrackingTag, ChatStreamEvent, HistoryEntry, MetaFooter, StepCounts, ChartInstance, SchemaSelection, SchemaTent, SchemaTable } from "./types.js";

declare const Chart: any;
declare const marked: { parse(text: string, options?: { breaks?: boolean; gfm?: boolean }): string; };

let isProcessing = false;
let stopController: AbortController | null = null;
let stopRequested = false;
let stopFallbackTimer: number | null = null;
const STOP_FALLBACK_MS = 10000;
let charts: ChartInstance[] = [];
let hasDatabases = false;
let chatLockReason: string | null = null;
let loadingRemoved = false;
let historyLoaded = false;
let savedGraphCount = 0;
const renderedGraphIds = new Set<string>();
let trackingHistory: TrackingTag[] = [];
let generationSeq = 0;
let schemaTree: SchemaTent[] = [];
let schemaSelection: SchemaSelection | null = null;
let schemaDrawerOpen = false;

// ── Live session graphs ─────────────────────────────────────────────────────
// Shared with the dashboard via graphs.ts: a saved agent graph built from a
// re-runnable query can be refreshed by the LIVE toggle, which polls the
// materialize endpoint and re-renders the card in place.

function refreshGraphsCount() {
    const container = document.getElementById("graphs_container");
    const count = document.getElementById("graphs_count");
    const empty = document.getElementById("graphs_empty");
    const n = container ? container.querySelectorAll(".graph-card").length : 0;
    if (count) count.textContent = n > 0 ? `${n} chart${n > 1 ? "s" : ""}` : "";
    if (empty) empty.style.display = n > 0 ? "none" : "flex";
}

const errorMessages: Record<string, string> = {
    "ALL_MODELS_EXHAUSTED": "All AI models are currently unavailable. Please try again later.",
    "BLOCKED": "I can't run that query — it didn't pass my safety checks. Try rephrasing it.",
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
        if (stopFallbackTimer !== null) {
            window.clearTimeout(stopFallbackTimer);
            stopFallbackTimer = null;
        }
        if (stopBtn) (stopBtn as HTMLElement).textContent = "\u25A0";
    }
}

function hideEmpty() {
    const empty = document.getElementById("chat_empty");
    if (empty) empty.style.display = "none";
}

function renderStepLine(tag: string, tagClass: string, content: string, contentClass?: string, target?: HTMLElement, detail?: unknown) {
    const container = target || document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    div.className = "step-line";
    const tagSpan = document.createElement("span");
    tagSpan.className = `step-tag step-${tagClass}`;
    tagSpan.textContent = tag;
    const contentSpan = document.createElement("span");
    contentSpan.className = `step-content${contentClass ? " " + contentClass : ""}`;
    contentSpan.textContent = content;
    div.appendChild(tagSpan);
    div.appendChild(contentSpan);
    if (detail !== undefined && detail !== null && (typeof detail === "string" ? detail.length > 0 : Object.keys(detail).length > 0)) {        // F-L3: no inline onclick (CSP-hostile) — bind via addEventListener.
        const detailStr = typeof detail === "string" ? detail : JSON.stringify(detail, null, 2);        const detailSpan = document.createElement("span");
        detailSpan.className = "tool-detail";
        detailSpan.textContent = detailStr;
        detailSpan.addEventListener("click", () => detailSpan.classList.toggle("expanded"));
        div.appendChild(detailSpan);
    }
    container.appendChild(div);
    scrollToBottom();
}

const TRACKING_COLLAPSE_KEY = "sfa-tracking-collapsed";

function trackingPrefCollapsed(): boolean {
    return localStorage.getItem(TRACKING_COLLAPSE_KEY) !== "expanded";
}

function renderTrackingHistory(panel: HTMLElement, tags?: TrackingTag[]) {
    const source = tags || trackingHistory;
    const currentTag = source[source.length - 1];
    const olderTags = currentTag ? source.slice(0, -1).reverse() : [];
    if (olderTags.length === 0) {
        panel.innerHTML = `<div class="step-line"><span class="step-tag step-system">TRACKING</span><span class="step-content">No completed steps yet.</span></div>`;
        return;
    }
    panel.innerHTML = olderTags.map(t =>
        `<div class="step-line"><span class="step-tag step-system">${escapeHtml(t.name)}</span><span class="step-content">${escapeHtml(t.label || "")}</span></div>`
    ).join("");
}

function updateTrackingTag(tag: TrackingTag) {
    const container = document.getElementById("chat_messages");
    if (!container || !tag) return;

    const existingIdx = trackingHistory.findIndex(t => t.name === tag.name);
    if (existingIdx !== -1) {
        trackingHistory.splice(existingIdx, 1);
    }
    trackingHistory.push(tag);

    const statusEl = document.getElementById("chat_status");
    if (statusEl) {
        statusEl.textContent = tag.name;
        statusEl.classList.add("processing");
    }

    let widget = document.getElementById("tracking_widget");
    if (!widget) {
        widget = document.createElement("div");
        const el = widget;
        el.id = "tracking_widget";
        el.className = "tracking-widget";
        el.innerHTML = `<div class="tracking-widget-row"><span class="step-tag step-system tracking-tag-label"></span><span class="tracking-tag-content"></span><span class="tracking-toggle">&#9654;</span></div>`;
        el.addEventListener("click", () => toggleTrackingHistory(el));
        container.appendChild(el);
    }

    const tagEl = widget.querySelector<HTMLElement>(".tracking-tag-label");
    const contentEl = widget.querySelector<HTMLElement>(".tracking-tag-content");
    const toggle = widget.querySelector<HTMLElement>(".tracking-toggle");
    if (tagEl) tagEl.textContent = tag.name;
    if (contentEl) contentEl.textContent = tag.label || "";
    if (toggle) toggle.textContent = "\u25B6";
    widget.classList.remove("done");
    const history = widget.querySelector<HTMLElement>(".tracking-history");
    if (trackingPrefCollapsed()) {
        widget.classList.remove("expanded");
        if (history) history.remove();
        if (toggle) toggle.textContent = "\u25B6";
    } else if (history) {
        widget.classList.add("expanded");
        if (toggle) toggle.textContent = "\u25BC";
        renderTrackingHistory(history);
    }
    scrollToBottom();
}

function toggleTrackingHistory(widget?: HTMLElement) {
    const el = widget || document.getElementById("tracking_widget");
    if (!el || typeof el.classList === "undefined") return;
    const history = el.querySelector<HTMLElement>(".tracking-history");
    const toggle = el.querySelector<HTMLElement>(".tracking-toggle");

    if (el.classList.contains("expanded")) {
        el.classList.remove("expanded");
        if (history) history.remove();
        if (toggle) toggle.textContent = "\u25B6";
        localStorage.setItem(TRACKING_COLLAPSE_KEY, "collapsed");
        return;
    }

    el.classList.add("expanded");
    localStorage.setItem(TRACKING_COLLAPSE_KEY, "expanded");
    let panel = history;
    if (!panel) {
        panel = document.createElement("div");
        panel.className = "tracking-history";
        el.appendChild(panel);
    }
    renderTrackingHistory(panel, (el as any)._tags);
    if (toggle) toggle.textContent = "\u25BC";
}

function collectTrackingTags(eventLog: ChatStreamEvent[]): TrackingTag[] {
    const tags: TrackingTag[] = [];
    for (const event of eventLog) {
        if (event.type === "step") {
            const name = (event.name || "").toUpperCase();
            if (name && !["TENTS", "TABLES", "PLANNER"].includes(name)) {
                tags.push({ name, label: event.description || "" });
            }
        } else if (event.type === "tents") {
            const count = event.tent_ids?.length || 0;
            tags.push({ name: "TENTS", label: `Selected ${count} database${count !== 1 ? "s" : ""}` });
        } else if (event.type === "tables") {
            const tableCount = (event.tables || []).reduce((n: number, sel: { tables?: string[] }) => n + (sel.tables || []).length, 0);
            tags.push({ name: "TABLES", label: `Identified ${tableCount} table${tableCount !== 1 ? "s" : ""}` });
        } else if (event.type === "plan") {
            tags.push({ name: "PLAN", label: "Created analysis plan" });
        } else if (event.type === "specialist") {
            tags.push({ name: "SPECIALIST", label: event.label || event.specialist || "" });
        } else if (event.type === "tool_call") {
            const toolName = (event.tool || "TOOL").toUpperCase();
            tags.push({ name: toolName, label: event.friendly || "" });
        } else if (event.type === "tool_result") {
            const rc = event.row_count;
            tags.push({ name: "RESULT", label: rc != null ? `${rc} row${rc !== 1 ? "s" : ""} returned` : "Query complete" });
        } else if (event.type === "graph") {
            tags.push({ name: "GRAPH", label: event.title || "Chart generated" });
        } else if (event.type === "verifier") {
            tags.push({ name: "VERIFIER", label: event.verified ? "Answer verified" : "Answer corrected" });
        }
    }
    const dedup = new Map<string, TrackingTag>();
    for (const tag of tags) dedup.set(tag.name, tag);
    return [...dedup.values()];
}

function rebuildTrackingWidget(tags: TrackingTag[], container: HTMLElement) {
    if (!container || tags.length === 0) return;

    trackingHistory = tags;

    const widget = document.createElement("div");
    widget.className = "tracking-widget";
    widget.innerHTML = `<div class="tracking-widget-row"><span class="step-tag step-system tracking-tag-label"></span><span class="tracking-tag-content"></span><span class="tracking-toggle">&#9654;</span></div>`;
    widget.addEventListener("click", () => toggleTrackingHistory(widget));
    (widget as any)._tags = tags;

    const tagEl = widget.querySelector<HTMLElement>(".tracking-tag-label");
    const contentEl = widget.querySelector<HTMLElement>(".tracking-tag-content");
    const toggle = widget.querySelector<HTMLElement>(".tracking-toggle");
    const last = tags[tags.length - 1];
    if (tagEl) tagEl.textContent = last.name;
    if (contentEl) contentEl.textContent = last.label || "";
    if (toggle) toggle.textContent = "\u25B6";
    widget.classList.add("done");
    widget.classList.remove("expanded");
    widget.querySelector(".tracking-history")?.remove();

    if (!trackingPrefCollapsed()) {
        widget.classList.add("expanded");
        const panel = document.createElement("div");
        panel.className = "tracking-history";
        widget.appendChild(panel);
        renderTrackingHistory(panel, tags);
        if (toggle) toggle.textContent = "\u25BC";
    }
    const answerBlock = container.querySelector(".answer-block");
    if (answerBlock) {
        container.insertBefore(widget, answerBlock);
    } else {
        container.appendChild(widget);
    }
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

function renderUserMessage(text: string, target?: HTMLElement) {
    const container = target || document.getElementById("chat_messages");
    if (!container) return;
    hideEmpty();
    const div = document.createElement("div");
    const rtl = isRtlText(text);
    div.className = rtl ? "msg msg-user msg-user-rtl" : "msg msg-user";
    if (rtl) div.setAttribute("dir", "rtl");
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
        <button class="feedback-btn feedback-like${likeSel}" data-id="${interactionId}" data-val="true" data-tooltip="Like">&#x1F44D;</button>
        <button class="feedback-btn feedback-dislike${disSel}" data-id="${interactionId}" data-val="false" data-tooltip="Dislike">&#x1F44E;</button>
    </div>`;
}

function wireFeedbackButtons(container: HTMLElement, interactionId: number) {
    container.querySelectorAll(".feedback-btn").forEach((btn) => {
        btn.addEventListener("click", () => handleFeedback(btn as HTMLButtonElement, interactionId));
    });
}

let mathPlaceholders: string[] = [];

function formatNumberCell(cell: string): string {
    const c = cell.trim();
    const match = /^([+-]?)(\d{1,3}(?:\d{3})*)(?:\.(\d+))?$/.exec(c);
    if (!match) return cell;
    const sign = match[1];
    const intPart = match[2].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    const fracPart = match[3] ? "." + match[3] : "";
    return sign + intPart + fracPart;
}

function isTableSeparatorLine(line: string): boolean {
    return /^[\s:│|+┌┐└┘├┤┬┴┼─═║╔╗╚╝\-]+$/.test(line);
}

function isTableLine(line: string): boolean {
    if (/^[\s+|\-]+$/.test(line)) return true;
    if (line.includes("|")) return true;
    return /[│┌┐└┘├┤┬┴┼─═║╔╗╚╝]/.test(line);
}

function splitTableRow(line: string): string[] {
    const parts = line.split(/[│|]/);
    if (parts.length && parts[0].trim() === "") parts.shift();
    if (parts.length && parts[parts.length - 1].trim() === "") parts.pop();
    return parts.map((p) => p.trim());
}

function tableGroupToMarkdown(lines: string[]): string {
    const header = lines.findIndex((l) => !isTableSeparatorLine(l));
    if (header === -1) return lines.join("\n");
    const out: string[] = [];
    let firstRow = true;
    for (const line of lines) {
        if (isTableSeparatorLine(line)) continue;
        const cells = splitTableRow(line).map(formatNumberCell);
        if (cells.length === 0) continue;
        if (firstRow) {
            out.push(`| ${cells.join(" | ")} |`);
            out.push(`| ${cells.map(() => "---").join(" | ")} |`);
            firstRow = false;
        } else {
            out.push(`| ${cells.join(" | ")} |`);
        }
    }
    return out.length > 0 ? out.join("\n") : lines.join("\n");
}

function asciiTablesToMarkdown(text: string): string {
    const input = text.replace(/\r\n/g, "\n").split("\n");
    const output: string[] = [];
    let buffer: string[] = [];
    const flush = () => {
        if (buffer.length > 0) {
            output.push(tableGroupToMarkdown(buffer));
            buffer = [];
        }
    };
    for (const line of input) {
        if (isTableLine(line)) {
            buffer.push(line);
        } else {
            flush();
            output.push(line);
        }
    }
    flush();
    return output.join("\n");
}

function isRtlText(text: string): boolean {
    const stripped = text
        .replace(/\$\$[\s\S]*?\$\$/g, "")
        .replace(/\\\[[\s\S]*?\\\]/g, "")
        .replace(/\\\([\s\S]*?\\\)/g, "")
        .replace(/\$[^$\n]+?\$/g, "")
        .replace(/[#*_`~|>\-\[\](){}]/g, "")
        .replace(/\s+/g, "");
    let rtl = 0;
    let ltr = 0;
    for (const ch of stripped) {
        const code = ch.codePointAt(0)!;
        if ((code >= 0x0600 && code <= 0x06FF) || (code >= 0x0750 && code <= 0x077F) ||
            (code >= 0xFB50 && code <= 0xFDFF) || (code >= 0xFE70 && code <= 0xFEFF)) {
            rtl++;
        } else if ((code >= 0x0041 && code <= 0x005A) || (code >= 0x0061 && code <= 0x007A) ||
                   (code >= 0x00C0 && code <= 0x024F)) {
            ltr++;
        }
    }
    return rtl > ltr;
}

function formatAgentAnswer(text: string): string {
    mathPlaceholders = [];
    let out = text;
    out = out.replace(/\$\$([\s\S]*?)\$\$/g, (_m, body: string) => {
        const idx = mathPlaceholders.length;
        mathPlaceholders.push(`<div class="answer-math-block">${escapeHtml(body.trim())}</div>`);
        return `@@MATH${idx}@@`;
    });
    out = out.replace(/\\\[([\s\S]*?)\\\]/g, (_m, body: string) => {
        const idx = mathPlaceholders.length;
        mathPlaceholders.push(`<div class="answer-math-block">${escapeHtml(body.trim())}</div>`);
        return `@@MATH${idx}@@`;
    });
    out = out.replace(/\\\(([\s\S]*?)\\\)/g, (_m, body: string) => {
        const idx = mathPlaceholders.length;
        mathPlaceholders.push(`<code class="answer-math-inline">${escapeHtml(body.trim())}</code>`);
        return `@@MATH${idx}@@`;
    });
    out = out.replace(/(^|[^$])\$([^$\n]+?)\$/g, (_m, pre: string, body: string) => {
        const trimmed = body.trim();
        const looksLikeMath = /[\\^_{}[\]]/.test(trimmed)
            || /(sqrt|frac|sum|int|cdot|times|sin|cos|tan|log|ln|pi)\b/.test(trimmed)
            || /\d\s*[+\-*/]\s*\d/.test(trimmed)
            || /^[a-z_]\s*[=+\-*/^]\s*/.test(trimmed);
        if (!looksLikeMath) return _m;
        const idx = mathPlaceholders.length;
        mathPlaceholders.push(`<code class="answer-math-inline">${escapeHtml(trimmed)}</code>`);
        return `${pre}@@MATH${idx}@@`;
    });
    return asciiTablesToMarkdown(out);
}

function restoreMathPlaceholders(html: string): string {
    return html.replace(/@@MATH(\d+)@@/g, (_m, i: string) => {
        const idx = Number(i);
        return idx >= 0 && idx < mathPlaceholders.length ? mathPlaceholders[idx] : _m;
    });
}

function renderAnswer(text: string, interactionId?: number, target?: HTMLElement, citations?: string[], userFeedback?: boolean) {
    const container = target || document.getElementById("chat_messages");
    if (!container) return;
    const div = document.createElement("div");
    const rtl = isRtlText(text);
    div.className = rtl ? "answer-block answer-block-rtl" : "answer-block";
    if (rtl) div.setAttribute("dir", "rtl");
    let rendered: string;
    if (typeof marked !== "undefined" && marked.parse) {
        const formatted = formatAgentAnswer(text);
        rendered = sanitizeHtml(marked.parse(formatted, { breaks: true, gfm: true }));
        rendered = restoreMathPlaceholders(rendered);
    } else {
        rendered = escapeHtml(text);
    }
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

function renderMetaFooter(meta: MetaFooter, target?: HTMLElement) {
    const container = target || document.getElementById("chat_messages");
    if (!container || !meta) return;
    const div = document.createElement("div");
    div.className = "meta-footer";
    const time = meta.response_time ? `${meta.response_time}s` : "--";
    const calls = meta.api_call_count ?? "--";
    let tokens = 0;
    const tokenDetail: string[] = [];
    if (meta.model_used) {
        for (const [name, m] of Object.entries(meta.model_used)) {
            const t = (m.p_tokens || 0) + (m.c_tokens || 0);
            tokens += t;
            tokenDetail.push(`${name}: ${t} tokens`);
        }
    }
    const tokenStr = tokens > 1000 ? `${(tokens / 1000).toFixed(1)}K` : String(tokens);
    const tooltip = tokenDetail.length > 0 ? `data-tooltip="${escapeHtml(tokenDetail.join("\n"))}"` : "";
    div.innerHTML = `<span>Completed in <span class="meta-value">${time}</span></span><span><span class="meta-value">${calls}</span> API calls</span><span ${tooltip}><span class="meta-value">${tokenStr}</span> tokens</span>`;
    container.appendChild(div);
    scrollToBottom();
}

function renderHistoryEntry(entry: HistoryEntry) {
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

    if (eventLog.length > 0) {
        for (const event of eventLog) {
            if (event.type === "user_message") {
                const msgDiv = document.createElement("div");
                const userRtl = isRtlText(event.message || "");
                msgDiv.className = userRtl ? "msg msg-user msg-user-rtl" : "msg msg-user";
                if (userRtl) msgDiv.setAttribute("dir", "rtl");
                msgDiv.innerHTML = `<span class="msg-prefix">&gt;</span> user: ${escapeHtml(event.message || "")}`;
                wrapper.appendChild(msgDiv);
            } else if (event.type === "answer") {
                if (event.degraded) {
                    renderStepLine("WARNING", "system", "Some data could not be retrieved; results may be partial.", undefined, wrapper);
                }

                renderAnswer(event.message || "(empty response)", event.meta?.interaction_id, wrapper, event.citations, entry.user_feedback);
            } else if (event.type === "metadata") {
                renderMetaFooter(event, wrapper);
            } else if (event.type === "error") {
                const code = event.code || "";
                const msg = errorMessages[code] || event.message || "An error occurred.";
                renderError(msg, code, wrapper);
            }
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
            for (const m of Object.values(entry.model_used)) {
                tokens += (m.p_tokens || 0) + (m.c_tokens || 0);
            }
            if (tokens > 0) tokenStr = tokens > 1000 ? `${(tokens / 1000).toFixed(1)}K` : String(tokens);
        }

        let stepLines = "";
        if (steps.retrieval) stepLines += `<div class="step-line"><span class="step-tag step-agent">RETRIEVAL</span><span class="step-content">${escapeHtml(String(steps.retrieval))} query execution${steps.retrieval > 1 ? "s" : ""}</span></div>`;
        if (steps.advisory) stepLines += `<div class="step-line"><span class="step-tag step-agent">ADVISORY</span><span class="step-content">${escapeHtml(String(steps.advisory))} knowledge lookup${steps.advisory > 1 ? "s" : ""}</span></div>`;
        if (steps.math) stepLines += `<div class="step-line"><span class="step-tag step-agent">MATH</span><span class="step-content">${escapeHtml(String(steps.math))} calculation${steps.math > 1 ? "s" : ""}</span></div>`;
        if (steps.graph) stepLines += `<div class="step-line"><span class="step-tag step-agent">GRAPH</span><span class="step-content">${escapeHtml(String(steps.graph))} chart${steps.graph > 1 ? "s" : ""} generated</span></div>`;

        let modelStr = "";
        let modelTooltip = "";
        if (entry.model_used) {
            const modelNames = Object.keys(entry.model_used);
            if (modelNames.length > 0) {
                modelStr = modelNames.join(", ");
                const detail: string[] = [];
                for (const [name, m] of Object.entries(entry.model_used)) {
                    detail.push(`${name}: ${(m.p_tokens || 0) + (m.c_tokens || 0)} tokens`);
                }
                modelTooltip = detail.length > 0 ? `data-tooltip="${escapeHtml(detail.join("\n"))}"` : "";
            }
        }

        const fallbackDiv = document.createElement("div");
        const feedbackHtml = entry.interaction_id ? buildFeedbackHtml(entry.interaction_id, entry.user_feedback) : "";
        const degradedHtml = entry.degraded
            ? `<div class="step-line"><span class="step-tag step-system">WARNING</span><span class="step-content">Some data could not be retrieved; results may be partial.</span></div>`
            : "";
        fallbackDiv.innerHTML =
            `<div class="history-entry-time">${metaStr ? escapeHtml(metaStr) : ""}${tokenStr ? " · " + escapeHtml(tokenStr) + " tokens" : ""}${modelStr ? " · <span " + modelTooltip + ">" + escapeHtml(modelStr) + "</span>" : ""}</div>` +
            stepLines +
            degradedHtml +
            `<div class="answer-block"><div class="answer-label">Final Answer</div>` +
            `${typeof marked !== "undefined" && marked.parse ? restoreMathPlaceholders(sanitizeHtml(marked.parse(formatAgentAnswer(answer), { breaks: true, gfm: true }))) : escapeHtml(answer)}${feedbackHtml}</div>`;
        wrapper.appendChild(fallbackDiv);
        if (entry.interaction_id) {
            wireFeedbackButtons(fallbackDiv, entry.interaction_id);
        }
    }

    const entryTags = collectTrackingTags(eventLog);
    if (entryTags.length > 0) {
        rebuildTrackingWidget(entryTags, wrapper);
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
            headers: { "X-CSRF-Token": getCsrfToken() },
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
    renderedGraphIds.clear();
    stopAllLiveGraphs();
    const container = document.getElementById("graphs_container");
    if (container) {
        container.querySelectorAll(".graph-card").forEach((card) => card.remove());
    }
    const count = document.getElementById("graphs_count");
    if (count) count.textContent = "";
}

function buildGraphSourceCaption(g: ChartConfig): HTMLElement | null {
    const prov = g.provenance || {};

    const cap = document.createElement("div");
    cap.className = "graph-card-source";

    const sources = prov.sources && prov.sources.length ? prov.sources : null;

    if (sources) {
        const line1 = document.createElement("div");
        line1.className = "graph-card-source-labels";
        line1.textContent = "Source: " +
            sources.map((s) => s.label || (s.tables || []).join(", ") || "source").join(" · ");
        cap.appendChild(line1);

        // Hover tooltip: a table of database | tables per source.
        const tip = document.createElement("div");
        tip.className = "graph-card-source-tooltip";
        const table = document.createElement("table");
        table.className = "graph-card-source-tooltip-table";
        const thead = document.createElement("thead");
        const headRow = document.createElement("tr");
        const thDb = document.createElement("th");
        thDb.textContent = "Database";
        const thTabs = document.createElement("th");
        thTabs.textContent = "Tables";
        headRow.appendChild(thDb);
        headRow.appendChild(thTabs);
        thead.appendChild(headRow);
        table.appendChild(thead);
        const tbody = document.createElement("tbody");
        for (const s of sources) {
            const tr = document.createElement("tr");
            const tdDb = document.createElement("td");
            tdDb.textContent = s.label || "Source";
            const tdTabs = document.createElement("td");
            tdTabs.textContent = (s.tables || []).join(", ") || "—";
            tr.appendChild(tdDb);
            tr.appendChild(tdTabs);
            tbody.appendChild(tr);
        }
        table.appendChild(tbody);
        tip.appendChild(table);
        cap.appendChild(tip);
    } else {
        const parts: string[] = [];
        if (prov.tables?.length) parts.push(prov.tables.join(", "));
        if (prov.columns?.length) parts.push(prov.columns.join(", "));

        if (parts.length) {
            const line1 = document.createElement("div");
            line1.textContent = "Source: " + parts.join(" · ");
            cap.appendChild(line1);
        }
    }

    const desc = g.description || "";
    if (desc) {
        const line2 = document.createElement("div");
        line2.className = "graph-card-source-snippet";
        line2.textContent = desc;
        cap.appendChild(line2);
    }

    return cap.children.length ? cap : null;
}

// A "NEW" pill on freshly generated graph cards. Clicking it jumps the graphs
// panel to that card and flashes it, so the user can tell the just-made chart
// apart from older saved ones.
function buildNewGraphBadge(card: HTMLElement): HTMLElement {
    const badge = document.createElement("button");
    badge.type = "button";
    badge.className = "graph-card-new";
    badge.title = "Newly generated graph — click to jump to it";
    badge.textContent = "NEW";
    badge.addEventListener("click", () => {
        card.scrollIntoView({ behavior: "smooth", block: "center" });
        card.classList.remove("graph-card-flash");
        void card.offsetWidth; // restart the flash animation
        card.classList.add("graph-card-flash");
    });
    return badge;
}

function renderGraphs(graphs: ChartConfig[], opts: { prepend?: boolean; isNew?: boolean } = {}) {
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
        if (opts.isNew) card.classList.add("graph-card-new-added");
        const titleRow = document.createElement("div");
        titleRow.className = "graph-card-title-row";
        const titleEl = document.createElement("div");
        titleEl.className = "graph-card-title";
        titleEl.textContent = g.title || g.chart_type + " chart";
        const delBtn = document.createElement("button");
        delBtn.className = "graph-card-delete";
        delBtn.type = "button";
        delBtn.title = "Delete this graph";
        delBtn.textContent = "\u00d7";
        titleRow.appendChild(titleEl);
        if (opts.isNew) titleRow.appendChild(buildNewGraphBadge(card));
        card.appendChild(titleRow);
        const controlsRow = document.createElement("div");
        controlsRow.className = "graph-card-controls";
        controlsRow.appendChild(delBtn);
        card.insertBefore(controlsRow, titleRow);

        const canvas = document.createElement("canvas");
        card.appendChild(canvas);
        const captionEl = buildGraphSourceCaption(g);
        if (captionEl) card.appendChild(captionEl);

        // A materialization failure (or an unconfigured graph) renders a message
        // block over the canvas area, mirroring the pinned graphs' error state.
        if (g.state === "error" || g.state === "not configured") {
            const err = document.createElement("div");
            err.className = "graph-card-error";
            err.textContent = g.message
                || (g.state === "error" ? "Could not load this graph." : "Not configured — set it up in Admin Settings.");
            card.insertBefore(err, canvas);
            canvas.style.display = "none";
            delBtn.addEventListener("click", () => deleteGraphCard(g, card, { destroy() {} }));
        } else {
            try {
                const chart = new Chart(canvas, buildChartJsConfig(g));
                charts.push(chart);
                delBtn.addEventListener("click", () => deleteGraphCard(g, card, chart));
                if (g.graph_id != null) renderedGraphIds.add(String(g.graph_id));
            } catch (err) {
                // One bad payload must never take down the other (already saved)
                // graphs — drop just this card and move on.
                console.error("renderGraphs: skipping graph card", err, g);
                card.remove();
            }
        }

        // Live graphs (prepend) go to the TOP of the panel, matching where the
        // newest saved graph sits after a reload; saved-graph loads keep the
        // server's newest-first order (append in array order).
        if (opts.prepend && container.firstChild) {
            container.insertBefore(card, container.firstChild);
        } else {
            container.appendChild(card);
        }

        applyPlanBlockOverlay(card, g.plan_notice);
    }

    refreshGraphsCount();
    if (opts.prepend && container.scrollTop !== undefined) {
        container.scrollTop = 0;
    }
}

// Live-render reconciliation: every graph is rendered from its SSE `graph`
// event, but if a frame was dropped mid-stream (bad payload, hiccup) the saved
// graph would only appear after a reload. At end of stream, render any saved
// graph whose graph_id we never rendered live — by id, so nothing duplicates.
async function renderMissingSavedGraphs() {
    if (renderedGraphIds.size === 0 && savedGraphCount === 0) return;
    try {
        const data = await fetchJSON<{ data: { graphs: ChartConfig[] } }>("/api/graphs/session");
        const graphs = data?.data?.graphs || [];
        const missing = graphs.filter((g) => g.graph_id != null && !renderedGraphIds.has(String(g.graph_id)));
        if (missing.length > 0) renderGraphs(missing, { prepend: true, isNew: true });
    } catch { /* ignore */ }
}

async function loadSavedGraphs() {
    const seq = generationSeq;
    try {
        const data = await fetchJSON<{ data: { graphs: ChartConfig[] } }>("/api/graphs/session");
        if (seq !== generationSeq || isProcessing) return;
        const graphs = data?.data?.graphs || [];
        savedGraphCount = graphs.length;
        clearGraphs();
        if (graphs.length > 0) {
            renderGraphs(graphs);
        } else {
            const empty = document.getElementById("graphs_empty");
            if (empty) empty.style.display = "flex";
        }
    } catch { /* ignore */ }
}

async function refreshSavedGraphCount() {
    const seq = generationSeq;
    try {
        const data = await fetchJSON<{ data: { graphs: ChartConfig[] } }>("/api/graphs/session");
        if (seq !== generationSeq || isProcessing) return;
        savedGraphCount = data?.data?.graphs?.length ?? 0;
    } catch { /* ignore */ }
}

function graphSignature(g: ChartConfig): string {
    const labels = g.labels || [];
    const dss = (g.datasets || []).map((d) => `${d.label || ""}:${(d.values || []).join(",")}`).join("|");
    return [g.title || "", g.chart_type, (g.description || "").slice(0, 80), labels.join("|"), dss].join("::");
}

function deleteGraphCard(g: ChartConfig, card: HTMLElement, chart: ChartInstance) {
    if (g.graph_id != null) stopLiveGraph(String(g.graph_id));
    confirmDoubleAction("Delete this graph? This cannot be undone.", async () => {
        try {
            let graphId = g.graph_id;
            if (!graphId) {
                const data = await fetchJSON<{ data: { graphs: ChartConfig[] } }>("/api/graphs/session", { toastErrors: false });
                const saved = data?.data?.graphs || [];
                const signature = graphSignature(g);
                let match = saved.find((s) => s.graph_id && graphSignature(s) === signature);
                if (!match) match = saved.find((s) => s.title === g.title && s.chart_type === g.chart_type);
                graphId = match?.graph_id;
                if (graphId) g.graph_id = graphId;
            }
            if (graphId) {
                const res = await fetch(`/api/graphs/${graphId}`, { method: "DELETE", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
                if (!(window as any).requireAuth(res)) return;
                if (!res.ok) return;
                savedGraphCount = Math.max(0, savedGraphCount - 1);
            }
            chart.destroy();
            charts = charts.filter((c) => c !== chart);
            card.remove();
            refreshGraphsCount();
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
            const res = await fetch("/api/chat/clear", { method: "POST", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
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
        const data = await fetchJSON<{ data: { history: HistoryEntry[] } }>("/api/chat/history");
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
    const thinkingToggle = document.getElementById("thinking_toggle") as HTMLButtonElement | null;

    input.value = "";
    input.style.height = "auto";
    renderUserMessage(text);
    setProcessing(true);
    setStatus("Processing...", true);
    loadingRemoved = false;
    stopRequested = false;
    trackingHistory = [];
    generationSeq++;
    const staleWidget = document.getElementById("tracking_widget");
    if (staleWidget) staleWidget.remove();
    renderLoading();
    stopController = new AbortController();

    try {
        const selection = buildSelectionPayload();
        const res = await fetch("/api/chat", {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": getCsrfToken() },
            body: JSON.stringify({
                message: text,
                model: selectedModel,
                thinking: thinkingToggle?.getAttribute("aria-pressed") === "true",
                ...(selection ? { selection } : {}),
            }),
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

        // F-L4: parse full SSE frames (accumulate multi-line data: blocks, split on blank line).
        const processSseEvent = (event: ChatStreamEvent) => {
            if (event.type === "tracking") {
                removeLoadingOnce();
                if (event.tag) updateTrackingTag(event.tag);
            } else if (event.type === "specialist") {
                removeLoadingOnce();
                updateTrackingTag({ name: "SPECIALIST", label: event.label || event.specialist || "" });
            } else if (event.type === "graph") {
                renderGraphs([event.chart_config || (event as ChartConfig)], { prepend: true, isNew: true });
            } else if (event.type === "answer") {
                finalizeTrackingTag();
                renderAnswer(event.message || "(empty response)", event.meta?.interaction_id, undefined, event.citations);
                // F-L5: graphs were already rendered live from the SSE graph events — no reload/re-render.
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
        };

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });

            let frameEnd;
            while ((frameEnd = buffer.indexOf("\n\n")) !== -1) {
                const frame = buffer.slice(0, frameEnd);
                buffer = buffer.slice(frameEnd + 2);

                const dataLines: string[] = [];
                for (const line of frame.split("\n")) {
                    if (line.startsWith("data:")) {
                        dataLines.push(line.slice(5).replace(/^ /, ""));
                    }
                }
                if (dataLines.length === 0) continue;

                const payload = dataLines.join("\n");
                try {
                    processSseEvent(JSON.parse(payload));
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
    await renderMissingSavedGraphs();
    await refreshSavedGraphCount();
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
            headers: { "X-CSRF-Token": getCsrfToken() },
        });
        (window as any).requireAuth(res);
    } catch { /* ignore */ }

    // M23: do NOT abort the stream immediately after /stop resolves. The
    // server detects the stop via its in-memory flag + stop frames and emits
    // a `stopped` SSE event, then `metadata`, then `done`; aborting right now
    // races that and the interaction gets recorded as "(incomplete - client
    // disconnected)". Instead let the server's stop frame arrive naturally and
    // only abort as a fallback if the stream is still open after the grace
    // period (defensive — the server normally closes it well within this).
    if (stopFallbackTimer !== null) window.clearTimeout(stopFallbackTimer);
    stopFallbackTimer = window.setTimeout(() => {
        if (stopController) stopController.abort();
    }, STOP_FALLBACK_MS);
}

async function populateModelSelector() {
    const selector = document.getElementById("model_selector") as HTMLSelectElement;
    if (!selector) return;

    try {
        const models: { model_id: string; display_name: string; provider: string; thinking_enabled: boolean }[] = await fetchJSON<{ model_id: string; display_name: string; provider: string; thinking_enabled: boolean }[]>("/api/models/available");

        if (models.length === 0) {
            selector.innerHTML = '<option value="" disabled selected>No models available</option>';
            selector.disabled = true;
            const thinkingToggle = document.getElementById("thinking_toggle") as HTMLButtonElement | null;
            if (thinkingToggle) thinkingToggle.disabled = true;
            const input = document.getElementById("chat_input") as HTMLTextAreaElement | null;
            const sendBtn = document.getElementById("chat_send_btn") as HTMLButtonElement | null;
            if (input) {
                input.disabled = true;
                input.placeholder = "No AI models are available right now. Contact an administrator...";
            }
            if (sendBtn) sendBtn.disabled = true;
            if (chatLockReason === null) {
                const empty = document.getElementById("chat_empty");
                if (empty) {
                    const title = empty.querySelector(".chat-empty-title");
                    const subEl = empty.querySelector(".chat-empty-subtitle");
                    const suggestions = empty.querySelector(".chat-suggestions");
                    if (title) title.textContent = "No models available";
                    if (subEl) subEl.textContent = "All AI models are currently disabled. Ask your administrator to enable a model before chatting.";
                    if (suggestions) (suggestions as HTMLElement).style.display = "none";
                }
            }
            return;
        }

        selector.innerHTML = "";
        selector.disabled = false;
        for (const m of models) {
            const opt = document.createElement("option");
            opt.value = m.model_id;
            opt.textContent = m.display_name;
            opt.dataset.provider = m.provider;
            opt.dataset.thinking = String(!!m.thinking_enabled);
            selector.appendChild(opt);
        }

        if (selector.options.length > 0) {
            selector.selectedIndex = selector.options.length - 1;
        }
        syncThinkingToggle();
    } catch { /* silent */ }
}

function syncThinkingToggle(): void {
    const selector = document.getElementById("model_selector") as HTMLSelectElement | null;
    const thinkingToggle = document.getElementById("thinking_toggle") as HTMLButtonElement | null;
    if (!selector || !thinkingToggle) return;
    const opt = selector.selectedOptions?.[0];
    const isDeepSeek = !!opt && opt.dataset.provider === "deepseek";
    const allowed = isDeepSeek && opt?.dataset.thinking === "true";
    thinkingToggle.disabled = !allowed;
    if (allowed) {
        thinkingToggle.setAttribute("data-tooltip", "Enable thinking mode (DeepSeek models only)");
    } else if (!isDeepSeek) {
        thinkingToggle.setAttribute("data-tooltip", "Thinking mode is available for DeepSeek models only");
    } else {
        thinkingToggle.setAttribute("data-tooltip", "Sorry, thinking is currently disabled for this model");
    }
    if (!allowed) {
        thinkingToggle.setAttribute("aria-pressed", "false");
    }
}

// ── Schema helper drawer (SFAv2) ────────────────────────────────────────────

function initSchemaMenu(): void {
    const toggle = document.getElementById("schema_menu_toggle");
    const clearBtn = document.getElementById("schema_clear_btn");
    const selectAllBtn = document.getElementById("schema_select_all_btn");
    const body = document.getElementById("schema_drawer_body");
    if (!toggle || !clearBtn || !body) return;

    // Let the toggle get clicks without starting a panel drag.
    for (const type of ["mousedown", "touchstart"]) {
        toggle.addEventListener(type, (e: Event) => e.stopPropagation());
    }
    toggle.addEventListener("click", toggleSchemaDrawer);
    clearBtn.addEventListener("click", clearSchemaSelection);
    selectAllBtn?.addEventListener("click", selectAllSchema);

    body.addEventListener("change", onSchemaCheckChange);
    body.addEventListener("click", onSchemaRowClick);

    loadSchemaTree();
}

async function loadSchemaTree(): Promise<void> {
    const body = document.getElementById("schema_drawer_body");
    try {
        const resp = await fetchJSON<{ tents: SchemaTent[] }>("/api/chat/schema-tree", { toastErrors: false });
        schemaTree = resp?.tents || [];
    } catch {
        schemaTree = [];
    }
    if (!body) return;
    body.innerHTML = "";
    if (schemaTree.length === 0) {
        const note = document.createElement("div");
        note.className = "schema-drawer-empty";
        note.textContent = "No connected databases to show.";
        body.appendChild(note);
    } else {
        for (const tent of schemaTree) body.appendChild(buildSchemaTent(tent));
    }
    const selectAllBtn = document.getElementById("schema_select_all_btn") as HTMLButtonElement | null;
    if (selectAllBtn) selectAllBtn.disabled = schemaTree.length === 0;
    updateSchemaFooter();
}

function toggleSchemaDrawer(): void {
    const drawer = document.getElementById("schema_drawer");
    const toggle = document.getElementById("schema_menu_toggle");
    schemaDrawerOpen = !schemaDrawerOpen;
    if (drawer) drawer.classList.toggle("open", schemaDrawerOpen);
    if (toggle) {
        toggle.classList.toggle("open", schemaDrawerOpen);
        toggle.setAttribute("aria-expanded", String(schemaDrawerOpen));
    }
}

function buildSchemaTent(tent: SchemaTent): HTMLElement {
    const wrap = document.createElement("div");
    wrap.className = "schema-tent";
    wrap.dataset.tent = String(tent.tent_id);

    const row = document.createElement("div");
    row.className = "schema-tent-row";
    row.appendChild(makeCaret());
    row.appendChild(makeCheck("tent", String(tent.tent_id)));
    const name = document.createElement("span");
    name.textContent = tent.tent_name;
    row.appendChild(name);
    const meta = document.createElement("span");
    meta.className = "schema-tent-meta";
    meta.textContent = tent.db_type;
    row.appendChild(meta);

    const children = document.createElement("div");
    children.className = "schema-children";
    for (const table of tent.tables) children.appendChild(buildSchemaTable(tent, table));

    wrap.appendChild(row);
    wrap.appendChild(children);
    return wrap;
}

function buildSchemaTable(tent: SchemaTent, table: SchemaTable): HTMLElement {
    const wrap = document.createElement("div");
    wrap.className = "schema-table";
    wrap.dataset.tent = String(tent.tent_id);
    wrap.dataset.table = table.name;

    const row = document.createElement("div");
    row.className = "schema-table-row";
    row.appendChild(makeCaret());
    row.appendChild(makeCheck("table", String(tent.tent_id), table.name));
    const name = document.createElement("span");
    name.textContent = table.name;
    row.appendChild(name);
    const meta = document.createElement("span");
    meta.className = "schema-table-meta";
    meta.textContent = table.row_count != null ? `${table.row_count} rows` : "";
    row.appendChild(meta);

    const children = document.createElement("div");
    children.className = "schema-children";
    for (const col of table.columns) {
        const crow = document.createElement("div");
        crow.className = "schema-column-row";
        crow.dataset.tent = String(tent.tent_id);
        crow.dataset.table = table.name;
        crow.dataset.col = col;
        crow.appendChild(makeCheck("column", String(tent.tent_id), table.name, col));
        const cname = document.createElement("span");
        cname.textContent = col;
        crow.appendChild(cname);
        children.appendChild(crow);
    }
    if (table.columns.length === 0) {
        const note = document.createElement("div");
        note.className = "schema-empty-note";
        note.textContent = "No column metadata";
        children.appendChild(note);
    }

    wrap.appendChild(row);
    wrap.appendChild(children);
    return wrap;
}

function makeCaret(): HTMLElement {
    const caret = document.createElement("span");
    caret.className = "schema-caret";
    caret.textContent = "▶";
    return caret;
}

function makeCheck(
    kind: "tent" | "table" | "column",
    tent: string,
    table?: string,
    col?: string,
): HTMLInputElement {
    const check = document.createElement("input");
    check.type = "checkbox";
    check.className = "schema-check";
    check.dataset.kind = kind;
    check.dataset.tent = tent;
    if (table !== undefined) check.dataset.table = table;
    if (col !== undefined) check.dataset.col = col;
    return check;
}

function onSchemaRowClick(e: MouseEvent): void {
    const target = e.target as HTMLElement;
    if (target.classList.contains("schema-caret")) {
        e.preventDefault();
        e.stopPropagation();
        const row = target.closest<HTMLElement>(".schema-tent-row, .schema-table-row");
        if (!row) return;
        const wrap = row.parentElement;
        const children = wrap?.querySelector<HTMLElement>(":scope > .schema-children");
        if (!children) return;
        const open = children.classList.toggle("open");
        target.classList.toggle("open", open);
        return;
    }
    const row = target.closest<HTMLElement>(".schema-tent-row, .schema-table-row, .schema-column-row");
    if (!row) return;
    const check = row.querySelector<HTMLInputElement>(':scope > input[type="checkbox"]');
    if (check && target !== check) check.click();
}

function onSchemaCheckChange(e: Event): void {
    const check = e.target as HTMLInputElement;
    if (!check.matches('input[type="checkbox"]')) return;
    const kind = check.dataset.kind;
    if (kind === "tent") {
        const tentEl = check.closest<HTMLElement>(".schema-tent");
        if (tentEl) setDescendantChecks(tentEl, check.checked);
    } else if (kind === "table") {
        const tableEl = check.closest<HTMLElement>(".schema-table");
        if (tableEl) setDescendantColumnChecks(tableEl, check.checked);
    }
    syncTentStates();
    syncRowChecks();
    updateSchemaFooter();
}

function setDescendantChecks(wrap: HTMLElement, checked: boolean): void {
    for (const input of wrap.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')) {
        input.checked = checked;
        input.indeterminate = false;
    }
}

function setDescendantColumnChecks(wrap: HTMLElement, checked: boolean): void {
    for (const input of wrap.querySelectorAll<HTMLInputElement>('input[type="checkbox"][data-kind="column"]')) {
        input.checked = checked;
        input.indeterminate = false;
    }
}

function syncTentStates(): void {
    const body = document.getElementById("schema_drawer_body");
    if (!body) return;
    for (const tentEl of body.querySelectorAll<HTMLElement>(".schema-tent")) {
        const tentCheck = tentEl.querySelector<HTMLInputElement>(':scope > .schema-tent-row input[type="checkbox"]');
        if (!tentCheck) continue;
        const tableChecks = Array.from(tentEl.querySelectorAll<HTMLInputElement>('input[type="checkbox"][data-kind="table"]'));
        const checkedCount = tableChecks.filter((c) => c.checked).length;
        if (checkedCount === 0) {
            tentCheck.checked = false;
            tentCheck.indeterminate = false;
        } else if (checkedCount === tableChecks.length && tableChecks.length > 0) {
            tentCheck.checked = true;
            tentCheck.indeterminate = false;
        } else {
            tentCheck.checked = false;
            tentCheck.indeterminate = true;
        }
    }
}

function syncRowChecks(): void {
    const body = document.getElementById("schema_drawer_body");
    if (!body) return;
    for (const row of body.querySelectorAll<HTMLElement>(".schema-tent-row, .schema-table-row, .schema-column-row")) {
        const check = row.querySelector<HTMLInputElement>(':scope > input[type="checkbox"]');
        row.classList.toggle("checked", !!check && check.checked);
    }
}

function clearSchemaSelection(): void {
    const body = document.getElementById("schema_drawer_body");
    if (body) {
        for (const input of body.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')) {
            input.checked = false;
            input.indeterminate = false;
        }
    }
    syncRowChecks();
    updateSchemaFooter();
}

function selectAllSchema(): void {
    const body = document.getElementById("schema_drawer_body");
    if (!body) return;
    for (const input of body.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')) {
        input.checked = true;
        input.indeterminate = false;
    }
    syncRowChecks();
    updateSchemaFooter();
}

function updateSchemaFooter(): void {
    const footer = document.getElementById("schema_drawer_footer");
    const clearBtn = document.getElementById("schema_clear_btn") as HTMLButtonElement | null;
    const badge = document.getElementById("schema_count_badge");
    const selection = buildSelectionPayload();

    const tentSet = new Set<number>();
    let tableCount = 0;
    let colCount = 0;
    if (selection) {
        for (const id of selection.tent_ids || []) tentSet.add(id);
        for (const k of Object.keys(selection.tables || {})) tentSet.add(Number(k));
        for (const k of Object.keys(selection.columns || {})) tentSet.add(Number(k));
        tableCount = Object.values(selection.tables || {}).reduce((n, arr) => n + arr.length, 0);
        colCount = Object.values(selection.columns || {}).reduce(
            (n, perTable) => n + Object.values(perTable).reduce((m, arr) => m + arr.length, 0),
            0,
        );
    }

    if (footer) {
        if (!selection) {
            footer.textContent = "No selection — the pipeline chooses automatically.";
        } else {
            const parts: string[] = [];
            if (tentSet.size > 0) parts.push(`${tentSet.size} database${tentSet.size > 1 ? "s" : ""}`);
            if (tableCount > 0) parts.push(`${tableCount} table${tableCount > 1 ? "s" : ""}`);
            if (colCount > 0) parts.push(`${colCount} column${colCount > 1 ? "s" : ""}`);
            footer.textContent = parts.join(", ") + " — sent with your next message";
        }
    }
    if (badge) {
        const total = tentSet.size + tableCount + colCount;
        badge.textContent = String(total);
        badge.hidden = total === 0;
    }
    const toggle = document.getElementById("schema_menu_toggle");
    if (toggle) {
        toggle.classList.toggle("has-selection", !!selection);
        toggle.setAttribute(
            "data-tooltip",
            selection ? "Schema selection active — database search is skipped" : "Database schema helper",
        );
    }
    if (clearBtn) clearBtn.disabled = !selection;
}

function buildSelectionPayload(): SchemaSelection | null {
    const body = document.getElementById("schema_drawer_body");
    if (!body) return null;
    const tentIds: number[] = [];
    const tables: Record<number, string[]> = {};
    const columns: Record<number, Record<string, string[]>> = {};

    for (const input of body.querySelectorAll<HTMLInputElement>('input[type="checkbox"][data-kind="tent"]:checked')) {
        const id = parseInt(input.dataset.tent || "", 10);
        if (isFinite(id) && !tentIds.includes(id)) tentIds.push(id);
    }
    for (const input of body.querySelectorAll<HTMLInputElement>('input[type="checkbox"][data-kind="table"]:checked')) {
        const id = parseInt(input.dataset.tent || "", 10);
        const name = input.dataset.table || "";
        if (!isFinite(id) || !name) continue;
        (tables[id] = tables[id] || []).push(name);
    }
    for (const input of body.querySelectorAll<HTMLInputElement>('input[type="checkbox"][data-kind="column"]:checked')) {
        const id = parseInt(input.dataset.tent || "", 10);
        const tableName = input.dataset.table || "";
        const col = input.dataset.col || "";
        if (!isFinite(id) || !tableName || !col) continue;
        columns[id] = columns[id] || {};
        (columns[id][tableName] = columns[id][tableName] || []).push(col);
    }

    const hasAny = tentIds.length > 0 || Object.keys(tables).length > 0 || Object.keys(columns).length > 0;
    if (!hasAny) return null;
    return {
        tent_ids: tentIds.length > 0 ? tentIds : null,
        tables: Object.keys(tables).length > 0 ? tables : null,
        columns: Object.keys(columns).length > 0 ? columns : null,
    };
}

const SPLITTER_KEY = "sfa-chat-panel-pct";
const SPLITTER_MIN_PCT = 25;
const SPLITTER_MAX_PCT = 75;
// Dragging must exceed the max limit by this many %-points before the graphs
// panel collapses fully — a normal drag to the limit stops at 75%.
const SPLITTER_COLLAPSE_EXTRA_PCT = 8;function initPanelSplitter(): void {
    const splitter = document.getElementById("panel_splitter");
    const layout = document.querySelector<HTMLElement>(".analytics-layout");
    if (!splitter || !layout) return;

    // Restore the user's last ratio (default 60% chat / 40% graphs). A stored
    // value of 100 means the graphs panel is fully collapsed.
    let chatPct = parseFloat(localStorage.getItem(SPLITTER_KEY) || "");
    if (!isFinite(chatPct)) chatPct = 60;
    if (chatPct !== 100) {
        chatPct = Math.min(SPLITTER_MAX_PCT, Math.max(SPLITTER_MIN_PCT, chatPct));
    } else {
        layout.classList.add("graphs-collapsed");
    }
    layout.style.setProperty("--chat-panel-pct", `${chatPct}%`);

    const applyPct = (pct: number, collapsed: boolean): void => {
        layout.style.setProperty("--chat-panel-pct", `${pct}%`);
        layout.classList.toggle("graphs-collapsed", collapsed);
    };

    const drag = (clientX: number): void => {
        const rect = layout.getBoundingClientRect();
        if (rect.width <= 0) return;
        const pct = ((clientX - rect.left) / rect.width) * 100;
        if (layout.classList.contains("graphs-collapsed")) {
            // Expanding back: only when the cursor moves back past the limit —
            // between 75% and 100% the panel stays collapsed.
            if (pct < SPLITTER_MAX_PCT) {
                applyPct(Math.max(SPLITTER_MIN_PCT, pct), false);
            }
            return;
        }
        // Not collapsed: clamp to [min, max]. Collapse only kicks in when the
        // user drags noticeably PAST the max limit (not at the limit itself).
        if (pct >= SPLITTER_MAX_PCT + SPLITTER_COLLAPSE_EXTRA_PCT) {
            applyPct(100, true);
        } else {
            applyPct(Math.max(SPLITTER_MIN_PCT, Math.min(SPLITTER_MAX_PCT, pct)), false);
        }
    };

    const stopDrag = (): void => {
        splitter.classList.remove("dragging");
        document.body.style.cursor = "";
        document.body.style.userSelect = "";
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        window.removeEventListener("touchmove", onTouchMove);
        window.removeEventListener("touchend", onUp);
        try {
            const current = parseFloat(layout.style.getPropertyValue("--chat-panel-pct"));
            if (isFinite(current)) localStorage.setItem(SPLITTER_KEY, String(current));
        } catch { /* storage may be unavailable */ }
    };

    const onMove = (e: MouseEvent): void => drag(e.clientX);
    const onTouchMove = (e: TouchEvent): void => {
        if (e.touches.length > 0) drag(e.touches[0].clientX);
    };
    const onUp = (): void => stopDrag();

    splitter.addEventListener("mousedown", (e: MouseEvent) => {
        e.preventDefault();
        splitter.classList.add("dragging");
        document.body.style.cursor = "col-resize";
        document.body.style.userSelect = "none";
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
    });

    splitter.addEventListener("touchstart", (e: TouchEvent) => {
        e.preventDefault();
        splitter.classList.add("dragging");
        window.addEventListener("touchmove", onTouchMove, { passive: false });
        window.addEventListener("touchend", onUp);
    });
}

function init() {
    const input = document.getElementById("chat_input") as HTMLTextAreaElement;
    const sendBtn = document.getElementById("chat_send_btn");
    const stopBtn = document.getElementById("chat_stop_btn");

    initPanelSplitter();
    initSchemaMenu();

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

    const modelSelector = document.getElementById("model_selector");
    if (modelSelector) modelSelector.addEventListener("change", syncThinkingToggle);

    const thinkingToggle = document.getElementById("thinking_toggle") as HTMLButtonElement | null;
    if (thinkingToggle) {
        thinkingToggle.addEventListener("click", () => {
            const pressed = thinkingToggle.getAttribute("aria-pressed") === "true";
            thinkingToggle.setAttribute("aria-pressed", pressed ? "false" : "true");
        });
    }

    checkDatabases();
    populateModelSelector();
    buildSuggestions();
    loadHistory();
    loadSavedGraphs();
    wirePlanWarningDismiss();

    // F-L6: destroy live Chart.js instances when the page goes away to avoid leaks.
    window.addEventListener("pagehide", () => {
        for (const c of charts) {
            try { c.destroy(); } catch { /* already destroyed */ }
        }
        charts = [];
        if (stopController) stopController.abort();
    });
}

async function checkDatabases(): Promise<void> {
    try {
        const status: { total_count: number; active_count: number; locked: boolean; plan_blocked: boolean; plan_over_limits: boolean; plan_message: string | null } = await fetchJSON<{ total_count: number; active_count: number; locked: boolean; plan_blocked: boolean; plan_over_limits: boolean; plan_message: string | null }>(
            "/api/chat/status",
            { toastErrors: false },
        );
        hasDatabases = !status.locked;
        if (status.plan_blocked) {
            hasDatabases = false;
            showChatLocked("plan", status.plan_message || "Chat is locked due to your current plan limits.");
            setPlanGraceWarning(null);
        } else if (status.locked) {
            if (status.total_count === 0) {
                showChatLocked("none", "Add at least one database in admin settings before using the chat.");
            } else {
                showChatLocked("inactive", "Check your database connections in admin settings.");
            }
            setPlanGraceWarning(null);
        } else {
            setPlanGraceWarning(status.plan_over_limits ? status.plan_message : null);
        }
    } catch {
        hasDatabases = false;
        setPlanGraceWarning(null);
        showChatLocked("check", "Unable to verify database status.");
    }
}

const PLAN_WARNING_DISMISS_KEY = "sfa_plan_warning_dismissed_chat";

function setPlanGraceWarning(message: string | null): void {
    const banner = document.getElementById("chat_plan_warning");
    const text = document.getElementById("chat_plan_warning_text");
    if (!banner || !text) return;
    if (message && sessionStorage.getItem(PLAN_WARNING_DISMISS_KEY)) {
        return;
    }
    if (message) {
        text.textContent = message;
        banner.hidden = false;
    } else {
        banner.hidden = true;
    }
}

function wirePlanWarningDismiss(): void {
    const banner = document.getElementById("chat_plan_warning");
    const closeBtn = document.getElementById("chat_plan_warning_close");
    if (!banner || !closeBtn) return;
    closeBtn.addEventListener("click", () => {
        banner.hidden = true;
        sessionStorage.setItem(PLAN_WARNING_DISMISS_KEY, "1");
    });
}

function showChatLocked(reason: "none" | "inactive" | "check" | "plan", subtitle: string): void {
    const empty = document.getElementById("chat_empty");
    if (empty) {
        const title = empty.querySelector(".chat-empty-title");
        const subEl = empty.querySelector(".chat-empty-subtitle");
        const suggestions = empty.querySelector(".chat-suggestions");
        const titles: Record<string, string> = {
            none: "No databases configured",
            inactive: "No active databases",
            check: "Cannot verify databases",
            plan: "Chat locked",
        };
        if (title) title.textContent = titles[reason] || "Chat unavailable";
        if (subEl) subEl.textContent = subtitle;
        if (suggestions) (suggestions as HTMLElement).style.display = "none";
    }
    const input = document.getElementById("chat_input") as HTMLTextAreaElement;
    const sendBtn = document.getElementById("chat_send_btn") as HTMLButtonElement;
    if (input) {
        input.disabled = true;
        input.placeholder = reason === "plan"
            ? "Chat is locked due to plan limits. Upgrade your plan or reduce usage..."
            : "Add a database in admin settings to start chatting...";
    }
    if (sendBtn) sendBtn.disabled = true;
}

init();

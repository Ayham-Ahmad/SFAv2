// Dropdown popup with checkboxes that stays in sync with a native multi-select.
// Used for graph_ohlc_columns / graph_value_columns in the admin settings page so
// those fields behave like the rest of the form's dropdowns instead of showing a
// scrollable list box. The hidden <select multiple> keeps all existing logic
// (getMultiSelectVals / setMultiSelectValue / option population) untouched.
const widgets = new Map();
const PLACEHOLDER = "Select columns...";
export function initMultiSelect(id) {
    const sel = document.getElementById(id);
    if (!sel || widgets.has(id))
        return;
    const wrap = document.createElement("div");
    wrap.className = "ms-wrap";
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "ms-trigger";
    const label = document.createElement("span");
    label.className = "ms-label";
    label.textContent = PLACEHOLDER;
    const caret = document.createElement("span");
    caret.className = "ms-caret";
    caret.textContent = "\u25BE";
    trigger.append(label, caret);
    const menu = document.createElement("div");
    menu.className = "ms-menu";
    const optionsBox = document.createElement("div");
    optionsBox.className = "ms-options";
    const actions = document.createElement("div");
    actions.className = "ms-actions";
    const clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.className = "ms-clear";
    clearBtn.textContent = "Clear";
    const count = document.createElement("span");
    count.className = "ms-count";
    actions.append(clearBtn, count);
    menu.append(optionsBox, actions);
    if (sel.parentNode)
        sel.parentNode.replaceChild(wrap, sel);
    wrap.append(sel, trigger, menu);
    sel.classList.add("ms-native");
    const widget = { wrap, trigger, label, menu, optionsBox, count, clearBtn };
    widgets.set(id, widget);
    trigger.addEventListener("click", (e) => {
        e.stopPropagation();
        if (wrap.classList.contains("open")) {
            closeAll();
            return;
        }
        closeAll();
        renderOptions(widget, sel);
        wrap.classList.add("open");
    });
    clearBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        for (const opt of Array.from(sel.options))
            opt.selected = false;
        syncLabel(widget, sel);
        sel.dispatchEvent(new Event("change", { bubbles: true }));
    });
    sel.addEventListener("change", () => syncLabel(widget, sel));
    document.addEventListener("click", (e) => {
        if (!wrap.contains(e.target))
            wrap.classList.remove("open");
    });
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape")
            closeAll();
    });
    syncLabel(widget, sel);
}
function renderOptions(widget, sel) {
    widget.optionsBox.innerHTML = "";
    for (const opt of Array.from(sel.options)) {
        const label = document.createElement("label");
        label.className = "ms-option";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.value = opt.value;
        cb.checked = opt.selected;
        cb.addEventListener("change", () => {
            opt.selected = cb.checked;
            syncLabel(widget, sel);
            sel.dispatchEvent(new Event("change", { bubbles: true }));
        });
        const span = document.createElement("span");
        span.textContent = opt.text;
        span.title = opt.text;
        label.append(cb, span);
        widget.optionsBox.appendChild(label);
    }
}
function syncLabel(widget, sel) {
    const picked = Array.from(sel.selectedOptions);
    widget.count.textContent = picked.length ? String(picked.length) : "";
    widget.label.textContent = picked.length
        ? picked.map((o) => o.text).join(", ")
        : PLACEHOLDER;
    widget.trigger.classList.toggle("has-selection", picked.length > 0);
}
function closeAll() {
    for (const w of widgets.values())
        w.wrap.classList.remove("open");
}
// Call after the native select's <option> list was rebuilt (columns changed).
export function refreshMultiSelect(id) {
    const sel = document.getElementById(id);
    const widget = widgets.get(id);
    if (!sel || !widget)
        return;
    renderOptions(widget, sel);
    syncLabel(widget, sel);
}
// Call after programmatically setting selected values on the native select.
export function syncMultiSelect(id) {
    const sel = document.getElementById(id);
    const widget = widgets.get(id);
    if (!sel || !widget)
        return;
    syncLabel(widget, sel);
}

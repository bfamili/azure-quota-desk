export const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export class SelectionModel {
  constructor(items = []) {
    this.items = items;
    this.selected = new Set();
    this.query = "";
    this.onlySelected = false;
    this.predicate = () => true;
    this.anchor = null;
    this.focused = null;
  }
  visible() {
    const query = this.query.toLowerCase().trim();
    return this.items.filter((item) => this.predicate(item) && (!this.onlySelected || this.selected.has(item.id)) &&
      `${item.label} ${item.detail || ""} ${item.id}`.toLowerCase().includes(query));
  }
  setItems(items) {
    this.items = items;
    const valid = new Set(items.filter((i) => !i.disabled).map((i) => i.id));
    this.selected = new Set([...this.selected].filter((id) => valid.has(id)));
  }
  values() {
    return this.items.filter((i) => this.selected.has(i.id) && !i.disabled).map((i) => i.id);
  }
  selectVisible(replace = false) {
    if (replace) this.selected.clear();
    for (const item of this.visible()) if (!item.disabled) this.selected.add(item.id);
  }
  choose(id, { ctrlKey = false, metaKey = false, shiftKey = false } = {}) {
    const visible = this.visible().filter((i) => !i.disabled).map((i) => i.id);
    if (!visible.includes(id)) return;
    const additive = ctrlKey || metaKey;
    if (shiftKey && visible.includes(this.anchor)) {
      if (!additive) this.selected.clear();
      const start = visible.indexOf(this.anchor), end = visible.indexOf(id);
      for (const key of visible.slice(Math.min(start, end), Math.max(start, end) + 1)) this.selected.add(key);
    } else {
      if (additive) this.selected.has(id) ? this.selected.delete(id) : this.selected.add(id);
      else this.selected = new Set([id]);
      this.anchor = id;
    }
    this.focused = id;
  }
  hiddenCount() {
    const shown = new Set(this.visible().map((i) => i.id));
    return this.values().filter((id) => !shown.has(id)).length;
  }
}

export class ScopePicker {
  constructor(id, onChange, onViewChange = () => {}) {
    this.id = id;
    this.root = document.getElementById(id);
    this.model = new SelectionModel();
    this.onChange = onChange;
    this.onViewChange = onViewChange;
    this.root.innerHTML = `<input id="${id}Search" type="search" aria-label="Search ${id}" placeholder="Search name or ID…"><div class="picker-tools"><button type="button" data-action="all">Select shown</button><button type="button" data-action="only">Only matches</button><button type="button" data-action="clear">Clear all</button></div><div class="picker-summary" id="${id}Count" aria-live="polite"></div><div id="${id}List" class="picker-list" role="listbox" aria-label="${id}" aria-multiselectable="true" tabindex="0"></div><details class="picker-selected"><summary>Review selected items</summary><div data-selected></div></details><p class="picker-help">Click row: replace · Ctrl/Cmd: toggle · Shift: range · Ctrl+A: select shown</p>`;
    this.list = this.root.querySelector('[role="listbox"]');
    this.search = this.root.querySelector('input[type="search"]');
    this.search.addEventListener("input", () => { this.model.query = this.search.value; this.render(); this.onViewChange(); });
    this.root.addEventListener("click", (event) => {
      const action = event.target.closest("[data-action]")?.dataset.action;
      if (action) {
        if (action === "clear") this.model.selected.clear();
        else this.model.selectVisible(action === "only");
        this.changed(); return;
      }
      const remove = event.target.closest("[data-remove]")?.dataset.remove;
      if (remove) { this.model.selected.delete(remove); this.changed(); return; }
      const option = event.target.closest("[data-value]");
      if (!option) return;
      this.model.choose(option.dataset.value, { ...event, ctrlKey: event.ctrlKey || event.target.classList.contains("picker-tick"), metaKey: event.metaKey, shiftKey: event.shiftKey });
      this.list.focus({ preventScroll: true });
      this.changed();
    });
    this.list.addEventListener("keydown", (event) => {
      const visible = this.model.visible().filter((i) => !i.disabled);
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "a") {
        event.preventDefault(); this.model.selectVisible(); this.changed(); return;
      }
      if (!visible.length) return;
      let index = visible.findIndex((i) => i.id === this.model.focused);
      if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
        event.preventDefault();
        index = event.key === "Home" ? 0 : event.key === "End" ? visible.length - 1 :
          Math.max(0, Math.min(visible.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)));
        const id = visible[index].id;
        if ((event.ctrlKey || event.metaKey) && !event.shiftKey) { this.model.focused = id; this.render(); }
        else { this.model.choose(id, event); this.changed(); }
      } else if (event.key === " ") {
        event.preventDefault();
        this.model.choose(this.model.focused || visible[0].id, { ctrlKey: true }); this.changed();
      }
      this.list.querySelector(".focused")?.scrollIntoView({ block: "nearest" });
    });
    this.render();
  }
  values() { return this.model.values(); }
  setItems(items) { this.model.setItems(items); this.render(); }
  changed() { this.render(); this.onChange(); }
  render() {
    const visible = this.model.visible();
    const scroll = this.list.scrollTop;
    this.list.innerHTML = visible.map((item, index) => `<div id="${this.id}-option-${index}" role="option" aria-selected="${this.model.selected.has(item.id)}" aria-disabled="${Boolean(item.disabled)}" class="picker-option ${this.model.focused === item.id ? "focused" : ""}" data-value="${escapeHtml(item.id)}" title="${escapeHtml(`${item.label}\n${item.detail || item.id}`)}"><span class="picker-tick" aria-hidden="true">${this.model.selected.has(item.id) ? "✓" : ""}</span><span>${escapeHtml(item.label)}<small>${escapeHtml(item.detail || item.id)}</small></span></div>`).join("") || '<p class="hint">No matching items.</p>';
    this.list.scrollTop = scroll;
    const focused = this.list.querySelector(".focused");
    if (focused) this.list.setAttribute("aria-activedescendant", focused.id);
    else this.list.removeAttribute("aria-activedescendant");
    const hidden = this.model.hiddenCount();
    this.root.querySelector(".picker-summary").textContent = `${this.values().length} selected · ${visible.length} shown${hidden ? ` · ${hidden} selected hidden by filter` : ""}`;
    this.root.querySelector(".picker-summary").classList.toggle("warning", hidden > 0);
    this.root.querySelector("[data-selected]").innerHTML = this.model.items.filter((i) => this.model.selected.has(i.id)).map((item) => `<div class="selected-item"><span>${escapeHtml(item.label)}<small>${escapeHtml(item.id)}</small></span><button type="button" data-remove="${escapeHtml(item.id)}" aria-label="Remove ${escapeHtml(item.label)}">×</button></div>`).join("") || '<p class="hint">Nothing selected.</p>';
  }
}

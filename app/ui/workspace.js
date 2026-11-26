/* GridStack 12.4.2 owns drag, collision detection and resize. NiceGUI owns content. */
window.MarketWorkspace = {
  grid: null,
  ready: false,
  storage: 'marketpulse.layout.v2',
  read(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch (_) { return fallback; }
  },
  init(selector) {
    if (this.grid) this.grid.destroy(false);
    this.grid = GridStack.init({
      column: 12, cellHeight: 54, margin: 5, float: false,
      minRow: 1, animate: false, handle: '.panel-drag',
      draggable: {cancel: 'button,input,.q-field,.no-drag'},
      resizable: {handles: 'e,se,s,sw,w'}, alwaysShowResizeHandle: true,
      columnOpts: {breakpoints: [{w: 700, c: 1}, {w: 1050, c: 6}]},
    }, selector);
    this.grid.on('change', () => this.save());
    this.grid.on('resizestop', () => window.dispatchEvent(new Event('resize')));
    this.grid.on('dragstop', () => this.save());
    return true;
  },
  save() {
    if (!this.grid) return [];
    // GridStack omits dimensions equal to minW/minH in its compact serialization.
    // Persist explicit dimensions so a reload cannot substitute our panel defaults.
    const items = this.grid.save(false).map(n => ({
      id: n.id, x: n.x ?? 0, y: n.y ?? 0, w: n.w ?? n.minW ?? 1, h: n.h ?? n.minH ?? 1
    }));
    try { localStorage.setItem(this.storage, JSON.stringify(items)); } catch (_) {}
    return items;
  },
  sync(layout) {
    const grid = this.grid;
    if (!grid) return;
    grid.batchUpdate();
    grid.el.querySelectorAll(':scope > .grid-stack-item').forEach(el => {
      if (!el.gridstackNode) grid.makeWidget(el);
    });
    if (Array.isArray(layout)) {
      const safe = layout.filter(p => p && typeof p.id === 'string').map(p => ({
        id: p.id, x: Math.max(0, Math.min(11, Number(p.x)||0)), y: Math.max(0, Number(p.y)||0),
        w: Math.max(1, Math.min(12, Number(p.w)||4)), h: Math.max(3, Math.min(20, Number(p.h)||5))
      }));
      grid.load(safe, false);
    }
    grid.batchUpdate(false);
    window.dispatchEvent(new Event('resize'));
    return this.save();
  },
  remove(id) {
    const el = this.grid?.el.querySelector(`[gs-id="${CSS.escape(id)}"]`);
    if (el) this.grid.removeWidget(el, false);
  },
  locked(value) {
    this.grid?.enableMove(!value);
    this.grid?.enableResize(!value);
  }
};

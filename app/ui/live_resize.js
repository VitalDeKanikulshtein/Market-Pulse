/* Golden Layout 2.6.0 normally only moves a divider while dragging, then resizes
   on mouseup. This version-pinned adapter applies its existing split ratio on
   animation frames. Bounds/minimum sizes remain Golden Layout's responsibility. */
window.enableLiveSplitters = function () {
  const proto = GoldenLayout.RowOrColumn.prototype;
  if (proto.pulseLiveResize) return;
  proto.pulseLiveResize = true;
  const start = proto.onSplitterDragStart;
  const drag = proto.onSplitterDrag;
  const stop = proto.onSplitterDragStop;
  function apply(row) {
    const s = row.pulseSplit;
    if (!s) return;
    const now = performance.now();
    row.pulseLastPaint = now;
    const ratio = (s.beforePixels + row._splitterPosition) / s.totalPixels;
    s.before.size = ratio * s.totalRelative;
    s.after.size = (1 - ratio) * s.totalRelative;
    s.splitter.element.style.top = s.splitter.element.style.left = '0px';
    row.updateSize(false);
  }
  proto.onSplitterDragStart = function (splitter) {
    start.call(this, splitter);
    const items = this.getSplitItems(splitter);
    const beforePixels = parseFloat(items.before.element.style[this._dimension]);
    const afterPixels = parseFloat(items.after.element.style[this._dimension]);
    this.pulseSplit = { ...items, splitter, beforePixels,
      totalPixels: beforePixels + afterPixels, totalRelative: items.before.size + items.after.size, frame: 0 };
    MarketWorkspace.isResizing = true;
  };
  proto.onSplitterDrag = function (splitter, x, y) {
    drag.call(this, splitter, x, y);
    if (!this.pulseSplit || this.pulseSplit.frame || performance.now() - (this.pulseLastPaint || 0) < 32) return;
    this.pulseSplit.frame = requestAnimationFrame(() => {
      if (!this.pulseSplit) return;
      this.pulseSplit.frame = 0;
      apply(this);
    });
  };
  proto.onSplitterDragStop = function (splitter) {
    if (!this.pulseSplit) return stop.call(this, splitter);
    cancelAnimationFrame(this.pulseSplit.frame);
    apply(this);
    this.pulseSplit = null;
    MarketWorkspace.isResizing = false;
    MarketWorkspace.save();
  };
};

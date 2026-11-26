"""Trading workspace: GridStack manages geometry; this module manages panel contents."""
import json
from uuid import uuid4

from nicegui import ui

from app.models import TITLES
from app.replay.demo import INSTRUMENTS
from app.ui.charts import COLORS, chart_options

PANEL_TYPES = {"chart": "График", "feed": "Лента аномалий", "activity": "Детекторы", "book": "Стакан"}
DEFAULT_SYMBOLS = ["SBER@TQBR", "GAZP@TQBR", "LKOH@TQBR", "GMKN@TQBR", "ROSN@TQBR",
                   "NVTK@TQBR", "TATN@TQBR", "MGNT@TQBR", "MOEX@TQBR", "CHMF@TQBR"]


def fmt(value, digits=0):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",") if value is not None else "—"


class TerminalWorkspace:
    def __init__(self, service, open_event, clock):
        self.service, self.open_event, self.clock = service, open_event, clock
        self.focus = service.instrument.security_id
        self.filters = {"kind": "all", "score": 0, "minutes": 0, "instrument": "all"}
        self.specs, self.widgets, self.watch_rows = [], {}, {}
        self.feed_signature = None
        self.selected_event = None
        self.started = False
        self.busy = False
        self.custom_presets = {}
        self.locked = False
        with ui.row().classes("terminal-body"):
            with ui.column().classes("watchlist"):
                with ui.row().classes("watch-head"):
                    ui.label("ОБЗОР РЫНКА").classes("eyebrow")
                    self.watch_count = ui.label("1 / 16").classes("muted text-xs")
                self.watch_container = ui.column().classes("watch-rows")
                self.watch_status = ui.label().classes("watch-status")
                ui.label("Выберите тикер, чтобы открыть график").classes("watch-hint")
                with ui.column().classes("focus-summary"):
                    self.focus_title = ui.label().classes("font-semibold")
                    self.focus_name = ui.label().classes("muted text-xs")
                    self.focus_price = ui.label().classes("focus-price")
                    self.focus_metrics = ui.label().classes("muted text-xs")
            with ui.column().classes("workspace-main"):
                self.grid = ui.element("div").classes("grid-stack").mark("workspace-grid")
                self.empty = ui.label("Добавьте окно через меню «Окно»").classes("workspace-empty")
                self.empty.set_visibility(False)

    def workers(self):
        return self.service.tracked_services()

    def focused(self):
        return self.workers().get(self.focus, self.service)

    async def remember(self):
        payload = {"panels": self.specs, "symbols": list(self.workers()), "filters": self.filters, "locked": self.locked}
        await ui.run_javascript(f"localStorage.setItem('marketpulse.panels.v2',JSON.stringify({json.dumps(payload)}))", timeout=10)

    async def start(self):
        saved = await ui.run_javascript("MarketWorkspace.read('marketpulse.panels.v2',null)", timeout=10)
        layout = await ui.run_javascript("MarketWorkspace.read('marketpulse.layout.v2',null)", timeout=10)
        presets = await ui.run_javascript("MarketWorkspace.read('marketpulse.presets.v2',{})", timeout=10)
        self.custom_presets = presets if isinstance(presets, dict) else {}
        if isinstance(saved, dict):
            self.locked = saved.get("locked") is True
            symbols = saved.get("symbols", [])
            if self.service.mode == "DEMO" and isinstance(symbols, list):
                # Restoring a layout must never replace an active LIVE connection or its credentials.
                await self.service.set_additional_instruments([s for s in symbols[:16] if s in INSTRUMENTS])
            self.specs = self.validate_specs(saved.get("panels", []))
            raw_filters = saved.get("filters", {})
            if isinstance(raw_filters, dict):
                self.filters.update({k: v for k, v in raw_filters.items() if k in self.filters})
                if self.filters["kind"] not in ("all", *TITLES):
                    self.filters["kind"] = "all"
                if self.filters["score"] not in (0, 60, 80):
                    self.filters["score"] = 0
                if self.filters["minutes"] not in (0, 1, 5, 15):
                    self.filters["minutes"] = 0
                if not isinstance(self.filters["instrument"], str):
                    self.filters["instrument"] = "all"
        await ui.run_javascript(f"MarketWorkspace.init('#c{self.grid.id}')", timeout=10)
        self.started = True
        if not self.specs:
            await self.preset("overview")
        else:
            await self.rebuild(layout)

    def validate_specs(self, specs):
        result, ids = [], set()
        if not isinstance(specs, list):
            return result
        for item in specs[:20]:
            if not isinstance(item, dict) or item.get("type") not in PANEL_TYPES:
                continue
            symbol = item.get("security", self.service.instrument.security_id)
            if item["type"] == "chart" and symbol not in self.workers():
                continue
            panel_id = item.get("id", "")
            if not isinstance(panel_id, str) or not panel_id.isalnum() or panel_id in ids:
                panel_id = "p" + uuid4().hex[:10]
            ids.add(panel_id)
            result.append({"id": panel_id, "type": item["type"], "security": symbol})
        return result

    async def rebuild(self, layout=None):
        with self.grid:
            # Detach GridStack's nodes before Vue deletes the content it owns.
            if self.widgets:
                await ui.run_javascript("MarketWorkspace.grid.removeAll(false); true", timeout=10)
            self.grid.clear()
            self.widgets.clear()
            with self.grid:
                for spec in self.specs:
                    self.build_panel(spec)
            await ui.run_javascript(f"MarketWorkspace.sync({json.dumps(layout)})", timeout=10)
            await ui.run_javascript(f"MarketWorkspace.locked({json.dumps(self.locked)})", timeout=10)
            self.feed_signature = None
            self.empty.set_visibility(not self.specs)
            await self.refresh(force=True)
            await self.remember()

    def build_panel(self, spec):
        kind, panel_id = spec["type"], spec["id"]
        width, height = (8, 6) if kind == "chart" else (4, 5)
        min_height = 4 if kind == "chart" else 3
        with ui.element("div").classes("grid-stack-item").props(
                f'gs-id="{panel_id}" gs-w="{width}" gs-h="{height}" gs-min-w="3" gs-min-h="{min_height}"') as item:
            with ui.column().classes("grid-stack-item-content window"):
                with ui.row().classes("panel-drag"):
                    ui.icon("drag_indicator", size="16px").classes("drag-icon")
                    title = ui.label(PANEL_TYPES[kind]).classes("panel-title")
                    ui.space()
                    async def maximize(pid=panel_id):
                        await ui.run_javascript("""(() => {
                          const g=MarketWorkspace.grid;
                          const n=g.engine.nodes.find(n=>n.id===""" + json.dumps(panel_id) + """);
                          if(!n)return;
                          if(n._previous){g.update(n.el,n._previous);delete n._previous;}
                          else {n._previous={x:n.x,y:n.y,w:n.w,h:n.h};g.update(n.el,{x:0,w:g.getColumn(),h:10});}
                          window.dispatchEvent(new Event('resize'));
                        })()""")
                    ui.button(icon="crop_square", on_click=maximize).props("flat dense round size=xs").classes("no-drag").tooltip("Развернуть / восстановить")
                    ui.button(icon="close", on_click=lambda _, pid=panel_id: self.close_panel(pid)).props(
                        "flat dense round size=xs").classes("window-close no-drag").tooltip("Закрыть окно")
                widget = {"item": item, "spec": spec, "title": title, "version": None, "engine": None}
                self.widgets[panel_id] = widget
                if kind == "chart":
                    with ui.row().classes("chart-quote"):
                        widget["price"] = ui.label("—").classes("quote-price")
                        widget["activity"] = ui.label().classes("muted text-xs")
                        ui.space()
                        widget["status"] = ui.label().classes("chart-state")
                    async def click(event, pid=panel_id):
                        data = event.data
                        if isinstance(data, dict) and data.get("event_id"):
                            worker = self.workers().get(self.widgets[pid]["spec"]["security"])
                            found = next((e for e in worker.engine.events if e.id == data["event_id"]), None) if worker else None
                            if found:
                                await self.open_event(found)
                    widget["chart"] = ui.echart(chart_options([], []), on_point_click=click).classes("chart")
                elif kind == "feed":
                    async def update(key, value):
                        self.filters[key] = value
                        await self.remember()
                        await self.refresh(force=True)
                    with ui.row().classes("filter-row"):
                        ui.select({"all": "Все типы", **TITLES}, value=self.filters["kind"],
                                  on_change=lambda e: update("kind", e.value)).props("dense outlined options-dense").classes("type-filter")
                        ui.select({0: "Любая сила", 60: "От 60", 80: "От 80"}, value=self.filters["score"],
                                  on_change=lambda e: update("score", e.value)).props("dense outlined options-dense")
                    with ui.row().classes("filter-row secondary-filters"):
                        options = {"all": "Все инструменты", **{s: s.split("@")[0] for s in self.workers()}}
                        selected = self.filters["instrument"] if self.filters["instrument"] in options else "all"
                        widget["instrument_filter"] = ui.select(options, value=selected,
                            on_change=lambda e: update("instrument", e.value)).props("dense outlined options-dense")
                        ui.select({0: "Вся сессия", 1: "1 мин", 5: "5 мин", 15: "15 мин"}, value=self.filters["minutes"],
                                  on_change=lambda e: update("minutes", e.value)).props("dense outlined options-dense")
                    widget["feed"] = ui.column().classes("feed")
                elif kind == "activity":
                    widget["content"] = ui.column().classes("detectors panel-scroll")
                elif kind == "book":
                    widget["content"] = ui.column().classes("book-content panel-scroll")

    async def close_panel(self, panel_id):
        with self.grid:
            if panel_id not in self.widgets:
                return
            await ui.run_javascript(f"MarketWorkspace.remove({json.dumps(panel_id)})", timeout=10)
            self.widgets.pop(panel_id)["item"].delete()
            self.specs = [p for p in self.specs if p["id"] != panel_id]
            self.empty.set_visibility(not self.specs)
            await self.remember()

    async def add_panel(self, kind, security=None):
        if kind not in PANEL_TYPES:
            return
        security = security or self.focused().instrument.security_id
        existing = next((p for p in self.specs if p["type"] == kind and (kind != "chart" or p["security"] == security)), None)
        if existing:
            await ui.run_javascript(f"document.querySelector('[gs-id=\"{existing['id']}\"]')?.scrollIntoView({{block:'nearest',behavior:'smooth'}})", timeout=10)
            return
        if len(self.specs) >= 20:
            ui.notify("Максимум 20 окон. Закройте лишние.", type="warning")
            return
        spec = {"id": "p" + uuid4().hex[:10], "type": kind, "security": security}
        self.specs.append(spec)
        with self.grid:
            self.build_panel(spec)
        await ui.run_javascript("MarketWorkspace.sync()", timeout=10)
        await ui.run_javascript(f"MarketWorkspace.locked({json.dumps(self.locked)})", timeout=10)
        self.empty.set_visibility(False)
        await self.remember()
        await self.refresh(force=True)

    async def focus_symbol(self, symbol):
        self.focus = symbol
        await self.add_panel("chart", symbol)
        await self.refresh(force=True)

    async def focus_event(self, event):
        self.selected_event, self.focus = event.id, event.security_id
        await self.add_panel("chart", event.security_id)
        for widget in self.widgets.values():
            if widget["spec"]["type"] == "chart" and widget["spec"]["security"] == event.security_id:
                widget["chart"].run_chart_method("dispatchAction", {"type": "dataZoom",
                    "startValue": event.ts_ms - 90000, "endValue": event.ts_ms + 90000})
        self.render_feed()

    async def remove_symbol(self, symbol):
        if symbol == self.service.instrument.security_id:
            return
        await self.service.set_additional_instruments([w.instrument for s, w in self.workers().items()
                                                       if s not in (symbol, self.service.instrument.security_id)])
        self.specs = [p for p in self.specs if p["type"] != "chart" or p["security"] != symbol]
        if self.focus == symbol:
            self.focus = self.service.instrument.security_id
        layout = await ui.run_javascript("MarketWorkspace.save()", timeout=10)
        await self.rebuild(layout)

    async def preset(self, name):
        if self.busy:
            return
        self.busy = True
        try:
            if name in self.custom_presets:
                saved = self.custom_presets[name]
                if self.service.mode == "DEMO":
                    await self.service.set_additional_instruments([s for s in saved.get("symbols", [])[:16] if s in INSTRUMENTS])
                self.specs = self.validate_specs(saved.get("panels", []))
                await self.rebuild(saved.get("layout"))
                return
            count = {"overview": 2, "four": 4, "ten": 10}.get(name, 2)
            if self.service.mode == "DEMO":
                await self.service.set_additional_instruments(DEFAULT_SYMBOLS[:count])
            symbols = list(self.workers())[:count]
            self.specs, layout = [], []
            def panel(kind, symbol, x, y, w, h):
                pid = "p" + uuid4().hex[:10]
                self.specs.append({"id": pid, "type": kind, "security": symbol})
                layout.append({"id": pid, "x": x, "y": y, "w": w, "h": h})
            if name == "overview":
                panel("chart", symbols[0], 0, 0, 8, 7)
                panel("feed", symbols[0], 8, 0, 4, 11)
                panel("chart" if len(symbols) > 1 else "book", symbols[-1], 0, 7, 4, 4)
                panel("activity", symbols[0], 4, 7, 4, 4)
            else:
                columns, height = (2, 5) if name == "four" else (4, 4)
                width = 12 // columns
                for i, symbol in enumerate(symbols):
                    panel("chart", symbol, (i % columns) * width, (i // columns) * height, width, height)
                remainder = len(symbols) % columns
                panel("feed", symbols[0], remainder * width, (len(symbols) // columns) * height,
                      (columns - remainder) * width if remainder else 12, 4)
            await self.rebuild(layout)
            if self.service.mode == "LIVE" and len(symbols) < count:
                ui.notify("Для дополнительных графиков добавьте инструменты через «+ Инструмент»")
        finally:
            self.busy = False

    async def save_preset(self, name):
        name = name.strip()[:40]
        if not name:
            return
        self.custom_presets[name] = {"panels": list(self.specs), "symbols": list(self.workers()),
                                     "layout": await ui.run_javascript("MarketWorkspace.save()")}
        self.custom_presets = dict(list(self.custom_presets.items())[-10:])
        await ui.run_javascript(f"localStorage.setItem('marketpulse.presets.v2',JSON.stringify({json.dumps(self.custom_presets)}))", timeout=10)

    def events(self, security=None):
        rows = []
        for symbol, worker in self.workers().items():
            if security and symbol != security:
                continue
            for event in worker.engine.events:
                if self.filters["kind"] != "all" and event.kind != self.filters["kind"]:
                    continue
                if event.score < self.filters["score"]:
                    continue
                if self.filters["minutes"] and event.ts_ms < worker.current_ms - self.filters["minutes"] * 60000:
                    continue
                if self.filters["instrument"] not in ("all", symbol):
                    continue
                rows.append(event)
        return sorted(rows, key=lambda e: (e.ts_ms, e.id), reverse=True)

    def render_feed(self):
        rows = self.events()
        for widget in self.widgets.values():
            if widget["spec"]["type"] != "feed":
                continue
            widget["title"].set_text(f"Лента аномалий · {len(rows)}")
            container = widget["feed"]
            # Keep existing cards/listeners alive while new symbols report events.
            # Rebuilding the entire feed can discard a click already in transit.
            cards = widget.setdefault("event_cards", {})
            visible = rows[:80]
            wanted = {event.id for event in visible}
            for event_id in set(cards) - wanted:
                cards.pop(event_id).delete()
            if visible and widget.get("empty"):
                widget.pop("empty").delete()
            with container:
                if not visible and not widget.get("empty"):
                    with ui.column().classes("empty") as empty:
                        ui.icon("radar", size="28px")
                        ui.label("Нет событий по выбранным фильтрам")
                    widget["empty"] = empty
                for index, event in enumerate(visible):
                    if event.id in cards:
                        card = cards[event.id]
                        card.classes(add="active" if event.id == self.selected_event else "",
                                     remove="active" if event.id != self.selected_event else "")
                        if container.default_slot.children[index] is not card:
                            card.move(target_index=index)
                        continue
                    async def show(_, ev=event):
                        await self.open_event(ev)
                    with ui.column().classes("event" + (" active" if event.id == self.selected_event else "")).on("click", show) as card:
                        with ui.row().classes("event-top"):
                            ui.label(event.security_id.split("@")[0]).classes("event-symbol")
                            ui.label(self.clock(event.ts_ms)).classes("event-time")
                            ui.space()
                            ui.label(fmt(event.score)).classes("event-score").style(f"color:{COLORS[event.kind]}")
                        ui.label(TITLES[event.kind]).classes("event-title")
                        ui.label(event.explanation).classes("event-copy")
                    cards[event.id] = card
                    if container.default_slot.children[index] is not card:
                        card.move(target_index=index)
        self.feed_signature = tuple(e.id for e in rows)

    def rebuild_watchlist(self):
        self.watch_container.clear()
        self.watch_rows.clear()
        with self.watch_container:
            with ui.row().classes("watch-columns"):
                ui.label("ИНСТРУМЕНТ")
                ui.label("ЦЕНА / СОБЫТИЯ")
            for symbol, worker in self.workers().items():
                with ui.row().classes("watch-row") as row:
                    ui.button(symbol.split("@")[0], on_click=lambda _, s=symbol: self.focus_symbol(s)).props("flat dense no-caps").classes("watch-symbol")
                    with ui.column().classes("watch-numbers"):
                        price = ui.label("—")
                        info = ui.label().classes("watch-info")
                    ui.button(icon="close", on_click=lambda _, s=symbol: self.remove_symbol(s)).props(
                        "flat dense round size=xs").classes("watch-remove").set_enabled(symbol != self.service.instrument.security_id)
                    self.watch_rows[symbol] = (row, price, info)
        self.watch_count.set_text(f"{len(self.watch_rows)} / 16")
        options = {"all": "Все инструменты", **{s: s.split("@")[0] for s in self.workers()}}
        if self.filters["instrument"] not in options:
            self.filters["instrument"] = "all"
        for widget in self.widgets.values():
            if "instrument_filter" in widget:
                widget["instrument_filter"].set_options(options, value=self.filters["instrument"])

    async def refresh(self, force=False):
        workers = self.workers()
        if not self.started:
            return
        if list(self.watch_rows) != list(workers):
            self.rebuild_watchlist()
        if self.focus not in workers:
            self.focus = self.service.instrument.security_id
        snapshots = {s: w.snapshot() for s, w in workers.items()}
        for symbol, worker in workers.items():
            row, price, info = self.watch_rows[symbol]
            snapshot = snapshots[symbol]
            row.classes(add="selected" if symbol == self.focus else "", remove="selected" if symbol != self.focus else "")
            price.set_text(fmt(snapshot["price"], worker.instrument.decimals))
            if worker.mode == "LIVE" and worker.state != "streaming":
                info.set_text({"stale": "Нет данных", "error": "Ошибка", "reconnecting": "Переподключение",
                               "connecting": "Подключение"}.get(worker.state, "Ожидание данных"))
                info.style("color:#eab777")
            else:
                pct = snapshot["change_pct"]
                info.set_text((f"{pct:+.2f}% · " if pct is not None else "") +
                              f"{snapshot['events']} соб. · {fmt(snapshot['frequency'], 1)} /с")
                info.style("color:#77899f")
        active = snapshots[self.focus]
        focused = workers[self.focus]
        self.focus_title.set_text(self.focus.split("@")[0])
        self.focus_name.set_text(focused.instrument.name)
        self.focus_price.set_text(fmt(active["price"], focused.instrument.decimals))
        self.focus_metrics.set_text(f"{fmt(active['volume'])} лот. / {focused.config.windows[0]} с · {active['events']} событий")
        self.watch_status.set_text(f"{sum(s['events'] for s in snapshots.values())} событий · {len(workers)} инструментов")
        for widget in list(self.widgets.values()):
            kind, spec = widget["spec"]["type"], widget["spec"]
            worker = workers.get(spec["security"], focused) if kind == "chart" else focused
            key = (id(worker.engine), worker.version, self.focus if kind != "chart" else spec["security"])
            if not force and widget["version"] == key:
                continue
            widget["version"] = key
            if kind == "chart":
                snapshot = snapshots[worker.instrument.security_id]
                widget["title"].set_text(worker.instrument.security_id.split("@")[0])
                widget["price"].set_text(fmt(snapshot["price"], worker.instrument.decimals))
                widget["activity"].set_text(f"{fmt(snapshot['volume'])} лот. · {fmt(snapshot['frequency'], 1)} сделок/с")
                widget["status"].set_text({"streaming": "LIVE", "reconnecting": "Переподключение", "stale": "Нет данных",
                    "error": "Ошибка", "connecting": "Подключение", "waiting": "Ожидание"}.get(worker.state, worker.mode))
                options = chart_options(worker.engine.bars, list(reversed(self.events(worker.instrument.security_id))))
                if widget["engine"] is not worker.engine:
                    widget["engine"] = worker.engine
                    widget["chart"].run_chart_method("dispatchAction", {"type": "dataZoom", "start": 0, "end": 100})
                widget["chart"].run_chart_method("setOption", {"series": options["series"]})
            elif kind == "activity":
                widget["title"].set_text(f"Детекторы · {self.focus.split('@')[0]}")
                widget["content"].clear()
                with widget["content"]:
                    for detector in ("volume", "frequency", "momentum"):
                        readiness = next(iter(focused.engine.readiness().values()))
                        with ui.row().classes("detector"):
                            ui.label(TITLES[detector]).style(f"color:{COLORS[detector]}")
                            ui.label("Активен" if readiness["ready"] else f"Прогрев {readiness['observations']}/{readiness['required']}").classes("muted text-xs")
                    ui.label(f"Окно {focused.config.windows[0]} с · " + {"quiet": "Низкая", "balanced": "Средняя", "sensitive": "Высокая"}[focused.config.sensitivity] + " чувствительность").classes("muted text-xs")
            elif kind == "book":
                widget["title"].set_text(f"Стакан · {self.focus.split('@')[0]}")
                widget["content"].clear()
                with widget["content"]:
                    if not focused.book.bids and not focused.book.asks:
                        ui.label("Нет данных стакана" if focused.mode != "LIVE" else focused.book_status).classes("empty")
                    else:
                        with ui.row().classes("book-columns"):
                            ui.label("BID, лот.")
                            ui.label("ЦЕНА")
                            ui.label("ASK, лот.")
                        for price, volume in sorted(focused.book.asks.items())[:10][::-1]:
                            self.book_row(price, volume, focused, False)
                        for price, volume in sorted(focused.book.bids.items(), reverse=True)[:10]:
                            self.book_row(price, volume, focused, True)
        signature = tuple(e.id for e in self.events())
        if force or signature != self.feed_signature:
            self.render_feed()

    @staticmethod
    def book_row(price, volume, worker, bid):
        with ui.row().classes("book-level bid" if bid else "book-level ask"):
            ui.label(fmt(volume) if bid else "")
            ui.label(fmt(float(price) / 10 ** worker.instrument.decimals, worker.instrument.decimals))
            ui.label(fmt(volume) if not bid else "")

"""Trading workspace: Golden Layout manages shared splitters; this module manages panel contents."""
import json
from uuid import uuid4

from nicegui import ui

from app.models import TITLES
from app.replay.demo import INSTRUMENTS
from app.ui.charts import chart_options, event_colors, style_options

PANEL_TYPES = {"chart": "График", "feed": "Лента аномалий", "activity": "Детекторы", "book": "Стакан", "watchlist": "Обзор рынка"}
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
        self.theme = "dark"
        self.watch_container = None
        self.event_overrides = {}
        self.palette = {}
        with ui.row().classes("terminal-body"):
            with ui.column().classes("workspace-main"):
                with ui.element("div").classes("dock-workspace").mark("workspace-grid") as self.grid:
                    self.dock_host = ui.element("div").classes("dock-layout")
                    self.panels_host = ui.element("div").classes("dock-panels")
                self.empty = ui.label("Добавьте окно через меню «Окно»").classes("workspace-empty")
                self.empty.set_visibility(False)
        ui.on("dock_closed", lambda e: self.close_panel(e.args["id"]))

    async def set_theme(self, theme, colors=None, event_overrides=None):
        self.theme = theme
        self.palette = colors or {}
        self.event_overrides = event_overrides or event_colors(theme)
        if not self.started:
            return
        for widget in self.widgets.values():
            if "chart" in widget:
                widget["chart"].run_chart_method("setOption", style_options(theme, self.palette))
            if "feed" in widget:
                widget["feed"].clear()
                widget["event_cards"] = {}
                widget.pop("empty", None)
        self.feed_signature = None
        await self.refresh(force=True)

    def workers(self):
        return self.service.tracked_services()

    def focused(self):
        return self.workers().get(self.focus) or next(iter(self.workers().values()), self.service)

    async def remember(self):
        payload = {"panels": self.specs, "symbols": list(self.workers()), "filters": self.filters, "locked": self.locked, "workspace_version": 4}
        await ui.run_javascript(f"localStorage.setItem('marketpulse.panels.v2',JSON.stringify({json.dumps(payload)}))", timeout=10)

    async def start(self):
        saved = await ui.run_javascript("MarketWorkspace.read('marketpulse.panels.v2',null)", timeout=10)
        layout = await ui.run_javascript("MarketWorkspace.read('marketpulse.dock.v3',null)", timeout=10)
        presets = await ui.run_javascript("MarketWorkspace.read('marketpulse.presets.v2',{})", timeout=10)
        self.custom_presets = presets if isinstance(presets, dict) else {}
        if isinstance(saved, dict):
            self.locked = saved.get("locked") is True
            symbols = saved.get("symbols", [])
            if self.service.mode == "DEMO" and isinstance(symbols, list):
                # Restoring a layout must never replace an active LIVE connection or its credentials.
                await self.service.restore_demo_instruments([s for s in symbols[:16] if s in INSTRUMENTS])
            self.specs = self.validate_specs(saved.get("panels", []))
            if saved.get("workspace_version") != 4:
                self.specs.append({"id": "marketwatch", "type": "watchlist", "security": self.service.instrument.security_id})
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
            # Release virtual bindings before NiceGUI deletes panel contents.
            if self.widgets:
                await ui.run_javascript("MarketWorkspace.clear()", timeout=10)
            self.panels_host.clear()
            self.widgets.clear()
            self.watch_rows.clear()
            self.watch_container = None
            with self.panels_host:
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
        with ui.element("div").classes("dock-panel").props(f'data-panel-id="{panel_id}" data-panel-type="{kind}"') as item:
            with ui.column().classes("window"):
                with ui.row().classes("panel-drag"):
                    title = ui.label(PANEL_TYPES[kind]).classes("panel-title")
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
                    widget["chart"] = ui.echart(chart_options([], [], self.theme, self.palette, self.event_overrides), on_point_click=click).classes("chart")
                elif kind == "watchlist":
                    with ui.column().classes("watchlist"):
                        with ui.row().classes("watch-head"):
                            ui.label("ИНСТРУМЕНТЫ").classes("eyebrow")
                            self.watch_count = ui.label().classes("muted text-xs")
                            ui.button(icon="playlist_remove", on_click=self.clear_symbols).props('flat dense round aria-label="Убрать все инструменты"').tooltip("Убрать все инструменты")
                        self.watch_container = ui.column().classes("watch-rows")
                        self.watch_status = ui.label().classes("watch-status")
                        ui.label("Выберите тикер, чтобы открыть график").classes("watch-hint")
                        with ui.column().classes("focus-summary"):
                            self.focus_title = ui.label().classes("font-semibold")
                            self.focus_name = ui.label().classes("muted text-xs")
                            self.focus_price = ui.label().classes("focus-price")
                            self.focus_metrics = ui.label().classes("muted text-xs")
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
            removed = self.widgets.pop(panel_id)
            removed["item"].delete()
            if removed["spec"]["type"] == "watchlist":
                self.watch_container = None
                self.watch_rows.clear()
            self.specs = [p for p in self.specs if p["id"] != panel_id]
            self.empty.set_visibility(not self.specs)
            await self.remember()

    def ensure_chart_specs(self):
        """Create all missing charts before one layout update (up to 16 streams)."""
        opened = {p["security"] for p in self.specs if p["type"] == "chart"}
        for symbol in self.workers():
            if symbol not in opened and len(self.specs) < 20:
                self.specs.append({"id": "p" + uuid4().hex[:10], "type": "chart", "security": symbol})

    async def add_panel(self, kind, security=None):
        if kind not in PANEL_TYPES:
            return
        if kind == "chart" and not self.workers():
            ui.notify("Сначала добавьте инструмент")
            return
        security = security or self.focused().instrument.security_id
        existing = next((p for p in self.specs if p["type"] == kind and (kind != "chart" or p["security"] == security)), None)
        if existing:
            await ui.run_javascript(f"MarketWorkspace.focus({json.dumps(existing['id'])})", timeout=10)
            return
        if len(self.specs) >= 20:
            ui.notify("Максимум 20 окон. Закройте лишние.", type="warning")
            return
        spec = {"id": "p" + uuid4().hex[:10], "type": kind, "security": security}
        self.specs.append(spec)
        with self.panels_host:
            self.build_panel(spec)
        await ui.run_javascript("MarketWorkspace.sync()", timeout=10)
        await ui.run_javascript(f"MarketWorkspace.locked({json.dumps(self.locked)})", timeout=10)
        self.empty.set_visibility(False)
        await self.remember()
        await self.refresh(force=True)

    async def focus_symbol(self, symbol):
        if symbol not in self.workers():
            return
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
        await self.service.remove_instrument(symbol)
        self.specs = [p for p in self.specs if p["type"] != "chart" or p["security"] != symbol]
        if self.focus == symbol:
            self.focus = next(iter(self.workers()), "")
        layout = await ui.run_javascript("MarketWorkspace.save()", timeout=10)
        await self.rebuild(layout)

    async def clear_symbols(self):
        await self.service.clear_instruments()
        self.specs = [p for p in self.specs if p["type"] != "chart"]
        self.focus = ""
        await self.rebuild()

    async def preset(self, name):
        if self.busy:
            return
        self.busy = True
        try:
            if name in self.custom_presets:
                saved = self.custom_presets[name]
                if self.service.mode == "DEMO":
                    await self.service.restore_demo_instruments([s for s in saved.get("symbols", [])[:16] if s in INSTRUMENTS])
                self.specs = self.validate_specs(saved.get("panels", []))
                if saved.get("workspace_version") != 4:
                    self.specs.append({"id": "marketwatch", "type": "watchlist", "security": self.service.instrument.security_id})
                await self.rebuild(saved.get("layout"))
                return
            count = {"overview": 2, "four": 4, "ten": 10}.get(name, 2)
            if self.service.mode == "DEMO":
                await self.service.set_additional_instruments(DEFAULT_SYMBOLS[:count])
            symbols = list(self.workers())[:count]
            self.specs = [{"id": "p" + uuid4().hex[:10], "type": "chart", "security": symbol} for symbol in symbols]
            self.specs.append({"id": "p" + uuid4().hex[:10], "type": "feed", "security": symbols[0] if symbols else ""})
            if name == "overview":
                self.specs.append({"id": "p" + uuid4().hex[:10], "type": "activity", "security": symbols[0] if symbols else ""})
            self.specs.append({"id": "marketwatch", "type": "watchlist", "security": ""})
            await self.rebuild()
            if self.service.mode == "LIVE" and len(symbols) < count:
                ui.notify("Для дополнительных графиков добавьте инструменты через «+ Инструмент»")
        finally:
            self.busy = False

    async def save_preset(self, name):
        name = name.strip()[:40]
        if not name:
            return
        self.custom_presets[name] = {"workspace_version": 4, "panels": list(self.specs), "symbols": list(self.workers()),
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
                    tint = self.event_overrides[event.kind]
                    rgb = [int(tint[i:i+2], 16) for i in (1,3,5)]
                    foreground = "#14202d" if sum(v*w for v,w in zip(rgb,(.2126,.7152,.0722)))>150 else "#ffffff"
                    with ui.column().classes("event" + (" active" if event.id == self.selected_event else "")).style(
                            f"--event-color:{tint};border-left:4px solid {tint};background-color:var(--panel);background-image:linear-gradient(90deg,{tint}18,transparent)").on("click", show) as card:
                        with ui.row().classes("event-top"):
                            icon = {"volume":"bar_chart","frequency":"speed","momentum":"trending_up","imbalance":"balance","liquidity":"waves"}[event.kind]
                            ui.icon(icon, size="18px").style(f"color:{tint}")
                            ui.label(event.security_id.split("@")[0]).classes("event-symbol")
                            ui.label(self.clock(event.ts_ms)).classes("event-time")
                            ui.space()
                            ui.label(fmt(event.score)).classes("event-score").style(f"background:{tint};color:{foreground}")
                        ui.label(TITLES[event.kind]).classes("event-title event-kind").style(f"color:{tint}")
                        ui.label(event.explanation).classes("event-copy")
                    cards[event.id] = card
                    if container.default_slot.children[index] is not card:
                        card.move(target_index=index)
        self.feed_signature = tuple(e.id for e in rows)

    def rebuild_watchlist(self):
        if self.watch_container is None:
            return
        self.watch_container.clear()
        self.watch_rows.clear()
        with self.watch_container:
            with ui.row().classes("watch-columns"):
                ui.label("ИНСТРУМЕНТ")
                ui.label("ЦЕНА / СОБЫТИЯ")
            for symbol, worker in self.workers().items():
                with ui.row().classes("watch-row").on("click", lambda _, s=symbol: self.focus_symbol(s)) as row:
                    ui.label(symbol.split("@")[0]).classes("watch-symbol")
                    with ui.column().classes("watch-numbers"):
                        price = ui.label("—")
                        info = ui.label().classes("watch-info")
                    ui.button(icon="close").props("flat dense round size=xs").classes("watch-remove").on(
                        "click", lambda _, s=symbol: self.remove_symbol(s), js_handler="e => {e.stopPropagation(); emit(e);}")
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
            self.focus = next(iter(workers), "")
        if not workers:
            self.render_feed()
            for widget in self.widgets.values():
                if widget.get("version") == "empty":
                    continue
                widget["version"] = "empty"
                if "chart" in widget:
                    widget["price"].set_text("—")
                    widget["activity"].set_text("")
                    widget["status"].set_text("Нет подписки")
                    widget["chart"].run_chart_method("setOption", {"series": chart_options([], [])["series"]})
                if "content" in widget:
                    widget["content"].clear()
                    with widget["content"]:
                        ui.label("Добавьте инструмент").classes("empty")
            if self.watch_container is not None:
                self.watch_count.set_text("0 / 16")
                self.watch_status.set_text("Нет подписок")
                self.focus_title.set_text("Нет инструментов")
                for label in (self.focus_name, self.focus_price, self.focus_metrics):
                    label.set_text("")
            return
        snapshots = {s: w.snapshot() for s, w in workers.items()}
        for symbol, worker in workers.items():
            if symbol not in self.watch_rows:
                continue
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
        if self.watch_container is not None:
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
                options = chart_options(worker.engine.chart_bars(), list(reversed(self.events(worker.instrument.security_id))), self.theme, self.palette, self.event_overrides)
                if widget["engine"] is not worker.engine:
                    widget["engine"] = worker.engine
                    widget["chart"].run_chart_method("dispatchAction", {"type": "dataZoom", "start": 0, "end": 100})
                widget["chart"].run_chart_method("setOption", {"series": options["series"]})
            elif kind == "activity":
                widget["title"].set_text(f"Детекторы · {self.focus.split('@')[0]}")
                widget["content"].clear()
                with widget["content"]:
                    states = next(iter(focused.engine.readiness().values()))["detectors"]
                    for detector in ("volume", "frequency", "momentum"):
                        readiness = states[detector]
                        with ui.row().classes("detector"):
                            ui.label(TITLES[detector]).style(f"color:{self.event_overrides[detector]}")
                            text = ("Активен" if readiness["ready"] else "Нет разброса в базе" if readiness["state"] == "flat"
                                    else f"Прогрев {readiness['observations']}/{readiness['required']}")
                            ui.label(text).classes("muted text-xs")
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

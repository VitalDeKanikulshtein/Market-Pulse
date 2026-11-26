"""Read-only Cassandra catalogue with local favourites and recent selections."""
import asyncio
import json

from nicegui import ui

from app.cassandra.client import CassandraError


class InstrumentPicker:
    def __init__(self, service, on_connect):
        self.service, self.on_connect = service, on_connect
        self.board, self.page, self.generation = 0, 1, 0
        self.known, self.selected, self.favorites, self.recent = {}, {}, {}, {}
        self.visible, self.adding = False, False
        self.current = []
        with ui.dialog() as self.dialog, ui.column().classes("instrument-dialog"):
            with ui.row().classes("catalog-heading"):
                ui.label("Выбор инструментов").classes("dialog-title")
                ui.space()
                ui.button(icon="close", on_click=self.dialog.close).props('flat round dense aria-label="Закрыть каталог"')
            with ui.row().classes("catalog-body"):
                with ui.column().classes("catalog-boards"):
                    self.boards = {}
                    for board, title in [(0, "Акции MOEX"), (1, "Фьючерсы MOEX"), (2, "Валюта MOEX")]:
                        self.boards[board] = ui.button(title, on_click=lambda _, b=board: self.change_board(b)).props("flat no-caps").classes("catalog-board")
                with ui.column().classes("catalog-main"):
                    self.search = ui.input(placeholder="Поиск по тикеру или названию").props(
                        'outlined dense clearable aria-label="Поиск инструментов"').classes("catalog-search")
                    self.search.add_slot("prepend", '<q-icon name="search"/>')
                    self.tabs = ui.toggle({"all": "Все", "favorites": "Избранное", "recent": "Последние"}, value="all",
                                         on_change=lambda: self.load(1)).props("no-caps unelevated").classes("catalog-tabs")
                    self.message = ui.label().classes("catalog-message")
                    self.table = ui.table(columns=[{"name": "check", "label": "", "field": "chosen"},
                        {"name": "star", "label": "", "field": "favorite"},
                        {"name": "symbol", "label": "Символ", "field": "symbol", "align": "left", "sortable": True},
                        {"name": "name", "label": "Название", "field": "name", "align": "left", "sortable": True}],
                        rows=[], row_key="security_id", pagination=0).props('flat dense hide-bottom no-data-label="Нет инструментов"').classes("catalog-table")
                    self.table.add_slot("body", '''<q-tr :props="props" @click="$parent.$emit('choose', props.row.security_id)" :class="props.row.chosen ? 'catalog-chosen' : ''" style="cursor:pointer">
                      <q-td auto-width><q-checkbox dense :model-value="props.row.chosen" @click.stop @update:model-value="$parent.$emit('choose', props.row.security_id)" /></q-td>
                      <q-td auto-width><q-btn flat round dense size="sm" :icon="props.row.favorite ? 'star' : 'star_border'" @click.stop="$parent.$emit('favorite', props.row.security_id)" aria-label="Избранное" /></q-td>
                      <q-td key="symbol" :props="props">{{ props.row.symbol }}</q-td>
                      <q-td key="name" :props="props">{{ props.row.name }}</q-td></q-tr>''')
                    self.table.on("choose", lambda e: self.choose(e.args))
                    self.table.on("favorite", lambda e: self.favorite(e.args))
                    with ui.row().classes("catalog-pagination"):
                        self.prev = ui.button("Назад", icon="chevron_left", on_click=lambda: self.load(self.page - 1)).props("flat dense no-caps")
                        self.page_label = ui.label("Страница 1")
                        self.next = ui.button("Далее", icon="chevron_right", on_click=lambda: self.load(self.page + 1)).props("flat dense no-caps")
            with ui.row().classes("catalog-footer"):
                self.selection_label = ui.label("Выбрано: 0 / 16").classes("catalog-selection")
                ui.space()
                ui.button("Отмена", on_click=self.dialog.close).props("flat no-caps").classes("button-ghost")
                self.connect = ui.button("Подключить LIVE", on_click=self.submit).classes("button-main")
                self.connect.disable()
        self.search.props("debounce=300")
        self.search.on_value_change(lambda: self.load(1))
        self.dialog.on("hide", self.hide)

    def hide(self):
        self.visible = False
        self.generation += 1

    async def open(self, adding=False):
        self.adding = adding
        self.selected.clear()
        saved = await ui.run_javascript("MarketWorkspace.read('marketpulse.catalog.v1',{})", timeout=10)
        if isinstance(saved, dict):
            self.favorites = saved.get("favorites", {}) if isinstance(saved.get("favorites"), dict) else {}
            self.recent = saved.get("recent", {}) if isinstance(saved.get("recent"), dict) else {}
        self.visible = True
        self.connect.set_text("Добавить инструменты" if adding else "Подключить LIVE")
        self.connect.disable()
        self.selection_label.set_text("Выбрано: 0 / 16")
        self.dialog.open()
        await self.load(1)

    async def change_board(self, board):
        self.board = board
        await self.load(1)

    async def load(self, page):
        if not self.visible:
            return
        self.generation += 1
        request = self.generation
        board, query, tab = self.board, (self.search.value or "").strip(), self.tabs.value
        self.message.set_text("Загружаем каталог…")
        for b, button in self.boards.items():
            button.classes(add="active" if b == board else "", remove="active" if b != board else "")
        try:
            if tab == "all":
                if query:
                    instruments = await self.service.market.find_instruments(board, query)
                    batch = instruments[(page - 1) * 100:page * 100]
                    has_next = len(instruments) > page * 100
                else:
                    batch = await self.service.market.list_instruments(board, max(1, page))
                    has_next = len(batch) == 100
            else:
                # Stored descriptions only drive a search; LIVE metadata is always revalidated by REST.
                stored = self.favorites if tab == "favorites" else self.recent
                missing = [(s, v) for s, v in list(stored.items())[-32:] if isinstance(v, dict)
                           and v.get("board") == board and s not in self.known]
                semaphore = asyncio.Semaphore(3)
                async def restore(symbol, descriptor):
                    async with semaphore:
                        found = await self.service.market.find_instruments(board, descriptor.get("name", symbol.split("@")[0]))
                        self.known.update({i.security_id: i for i in found if i.security_id == symbol})
                await asyncio.gather(*(restore(s, v) for s, v in missing))
                batch = [i for s, i in self.known.items() if s in stored and i.board == board
                         and (not query or query.casefold() in (s + i.name).casefold())]
                batch = batch[:100]
                has_next = False
            if request != self.generation or not self.visible:
                return
            self.page, self.current = page, batch
            self.known.update({i.security_id: i for i in batch})
            self.message.set_text(f"{len(batch)} инструментов" if batch else "Ничего не найдено")
            self.prev.set_enabled(page > 1 and tab == "all")
            self.next.set_enabled(has_next)
            self.page_label.set_text(f"Страница {page}")
            self.render()
        except Exception as error:
            if request == self.generation:
                self.current = []
                self.render()
                self.message.set_text(str(error) if isinstance(error, CassandraError) else "Не удалось загрузить каталог. Повторите поиск.")

    def render(self):
        self.table.rows = [{"security_id": i.security_id, "symbol": i.security_id.split("@")[0], "name": i.name,
                            "chosen": i.security_id in self.selected, "favorite": i.security_id in self.favorites}
                           for i in self.current]
        self.table.update()

    def choose(self, symbol):
        if symbol not in self.known:
            return
        if symbol in self.selected:
            del self.selected[symbol]
        elif len(self.selected) < 16:
            self.selected[symbol] = self.known[symbol]
        else:
            ui.notify("Максимум 16 инструментов", type="warning")
        self.connect.set_enabled(bool(self.selected))
        self.selection_label.set_text(f"Выбрано: {len(self.selected)} / 16 · " + ", ".join(s.split("@")[0] for s in self.selected))
        self.render()

    async def favorite(self, symbol):
        if symbol in self.favorites:
            del self.favorites[symbol]
        else:
            i = self.known[symbol]
            self.favorites[symbol] = {"name": i.name, "board": i.board}
        await self.remember()
        if self.tabs.value == "favorites":
            await self.load(1)
        else:
            self.render()

    async def remember(self):
        value = {"favorites": dict(list(self.favorites.items())[-32:]), "recent": dict(list(self.recent.items())[-32:])}
        await ui.run_javascript(f"localStorage.setItem('marketpulse.catalog.v1',JSON.stringify({json.dumps(value)}))", timeout=10)

    async def submit(self):
        if not self.selected:
            return
        self.connect.disable()
        notice = ui.notification("Подключение выбранных инструментов…", position="bottom-right", spinner=True, timeout=None)
        try:
            await self.on_connect(list(self.selected.values()), self.adding)
            for s, i in self.selected.items():
                self.recent.pop(s, None)
                self.recent[s] = {"name": i.name, "board": i.board}
            await self.remember()
            self.dialog.close()
            ui.notify("Графики открыты · ожидание рыночных данных", position="bottom-right", type="info")
        except ValueError as error:
            self.message.set_text(str(error))
            ui.notify(str(error), position="bottom-right", type="warning")
        except Exception:
            self.message.set_text("Не удалось подключить инструменты. Повторите попытку.")
            ui.notify("Не удалось подключить инструменты", position="bottom-right", type="negative")
        finally:
            notice.dismiss()
            self.connect.set_enabled(bool(self.selected))

"""Settings with a category sidebar and explicit archive-deletion confirmation."""
from nicegui import ui

from app.models import TITLES
from app.ui.palettes import PRESETS, color, events, palette


class SettingsPanel:
    def __init__(self, service, apply_analytics, appearance, change_appearance, clear_archive, reset_history):
        self.appearance = appearance
        self.change_appearance = change_appearance
        self.pages, self.nav, self.theme_buttons = {}, {}, {}
        self.action = None
        with ui.dialog() as self.dialog, ui.column().classes("settings-dialog"):
            with ui.row().classes("settings-heading"):
                ui.label("Настройки радара").classes("dialog-title")
                ui.space()
                ui.button(icon="close", on_click=self.dialog.close).props('flat dense round aria-label="Закрыть настройки"')
            with ui.row().classes("settings-body"):
                with ui.column().classes("settings-nav"):
                    for key, label, icon in [("appearance", "Оформление", "palette"), ("events", "События", "bolt"), ("analytics", "Аналитика", "tune"),
                                              ("history", "История", "history")]:
                        self.nav[key] = ui.button(label, icon=icon, on_click=lambda _, k=key: self.select(k)).props("flat no-caps").classes("settings-nav-button")
                with ui.column().classes("settings-main"):
                    with ui.column().classes("settings-page") as self.pages["appearance"]:
                        ui.label("Тема приложения").classes("settings-section-title")
                        with ui.row().classes("theme-choices"):
                            for key in (*PRESETS, "custom"):
                                values = palette(key, appearance.custom, appearance.custom_mode)
                                title = PRESETS[key][0] if key in PRESETS else "Своя"
                                button = ui.button(title, color=None, on_click=lambda _, t=key: self.set_theme(t)).props("no-caps unelevated").classes("theme-choice")
                                button.style(f"background:linear-gradient(135deg,{values['background']} 50%,{values['panel']} 50%)!important;color:{values['text']}!important")
                                self.theme_buttons[key] = button
                        with ui.expansion("Пользовательская палитра", icon="colorize").classes("w-full custom-colors"):
                            self.custom_mode = ui.select({"dark": "Тёмная основа", "light": "Светлая основа"}, value=appearance.custom_mode, label="Основа").props("outlined dense").classes("w-full")
                            self.custom_fields = {}
                            with ui.row().classes("color-fields"):
                                for key, title in [("background", "Фон"), ("panel", "Панели"), ("text", "Текст"), ("accent", "Акцент")]:
                                    self.custom_fields[key] = ui.color_input(title, value=appearance.custom[key], preview=True).props("outlined dense").classes("palette-input")
                            ui.button("Применить свою палитру", on_click=self.apply_custom).classes("button-main")
                        ui.label("Плотность интерфейса").classes("settings-section-title")
                        self.density = ui.toggle({"normal": "Обычная", "compact": "Компактная"}, value="normal",
                                                 on_change=lambda e: change_appearance(appearance.preset, e.value)).props("no-caps unelevated")
                        ui.label("Оформление сохраняется в этом браузере.").classes("muted text-sm")
                    with ui.column().classes("settings-page") as self.pages["events"]:
                        ui.label("Цвета событий").classes("settings-section-title")
                        ui.label("Цвет применяется к карточке, значку, баллу и маркеру на графике.").classes("muted text-sm")
                        self.event_fields = {}
                        with ui.column().classes("w-full gap-4"):
                            for kind, title in TITLES.items():
                                self.event_fields[kind] = ui.color_input(title, value=events(appearance.theme, appearance.event_overrides)[kind], preview=True).props("outlined dense").classes("w-full")
                        with ui.row().classes("w-full justify-end"):
                            ui.button("По умолчанию", on_click=self.reset_events).props("flat").classes("button-ghost")
                            ui.button("Сохранить цвета", on_click=self.apply_events).classes("button-main")
                    with ui.column().classes("settings-page") as self.pages["analytics"]:
                        ui.label("Параметры детекторов").classes("settings-section-title")
                        self.window_select = ui.select({10: "10 секунд", 30: "30 секунд", 60: "60 секунд"},
                            value=service.config.windows[0], label="Окно анализа").props("outlined").classes("w-full")
                        self.sensitivity_select = ui.select({"quiet": "Низкая · Z ≥ 7", "balanced": "Сбалансированная · Z ≥ 5,5",
                            "sensitive": "Высокая · Z ≥ 3,5"}, value=service.config.sensitivity, label="Чувствительность").props("outlined").classes("w-full")
                        ui.label("В записи параметры пересчитают историю. В LIVE начнётся новый прогрев.").classes("muted text-sm")
                        ui.label("Минимум 20 непустых окон; повтор сигнала одного типа — через 60 секунд.").classes("muted text-sm")
                        ui.button("Применить", on_click=apply_analytics).classes("button-main self-end")
                    with ui.column().classes("settings-page") as self.pages["history"]:
                        ui.label("Записи и события").classes("settings-section-title")
                        ui.label("Удалить завершённые записи, сохранив текущие сессии и подключения LIVE.").classes("dialog-body")
                        ui.button("Очистить архив", icon="delete_outline", on_click=lambda: self.confirm(
                            "Очистить архив?", "Записи завершённых сессий будут удалены. Текущие сессии сохранятся.", clear_archive)).props("no-caps").classes("button-ghost")
                        ui.separator()
                        ui.label("Удалить все записи и текущие события. LIVE и воспроизведение будут остановлены.").classes("dialog-body")
                        ui.button("Сбросить всю историю", icon="delete_forever", on_click=lambda: self.confirm(
                            "Сбросить всю историю?", "Все записи и события будут удалены без возможности восстановления. LIVE и воспроизведение остановятся.", reset_history)).props("no-caps").classes("danger-button")
        with ui.dialog() as self.confirmation, ui.column().classes("dialog-card"):
            self.confirm_title = ui.label().classes("dialog-title")
            self.confirm_text = ui.label().classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=self.confirmation.close).props("flat").classes("button-ghost")
                self.confirm_button = ui.button("Подтвердить удаление", on_click=self.execute).classes("danger-button")
        self.select("appearance")
        self.sync()
        self.dialog.on("show", self.sync)

    def select(self, key):
        for name, page in self.pages.items():
            page.set_visibility(name == key)
            self.nav[name].classes(add="active" if name == key else "", remove="active" if name != key else "")

    def sync(self):
        for theme, button in self.theme_buttons.items():
            button.classes(add="selected" if self.appearance.preset == theme else "", remove="selected" if self.appearance.preset != theme else "")
        self.density.set_value(self.appearance.density)
        self.custom_mode.set_value(self.appearance.custom_mode)
        for key, field in self.custom_fields.items():
            field.set_value(self.appearance.custom[key])
        for key, field in self.event_fields.items():
            field.set_value(events(self.appearance.theme, self.appearance.event_overrides)[key])

    async def set_theme(self, theme):
        await self.change_appearance(theme, self.appearance.density)
        self.sync()

    async def apply_custom(self):
        values = {key: field.value for key, field in self.custom_fields.items()}
        if any(color(v, None) is None for v in values.values()):
            ui.notify("Используйте цвета в формате #RRGGBB", type="warning")
            return
        self.appearance.custom = values
        self.appearance.custom_mode = self.custom_mode.value
        await self.change_appearance("custom", self.appearance.density)
        self.sync()

    async def apply_events(self):
        values = {key: field.value for key, field in self.event_fields.items()}
        if any(color(v, None) is None for v in values.values()):
            ui.notify("Используйте цвета в формате #RRGGBB", type="warning")
            return
        self.appearance.event_overrides = values
        await self.change_appearance(self.appearance.preset, self.appearance.density)
        self.sync()

    async def reset_events(self):
        self.appearance.event_overrides = {}
        await self.change_appearance(self.appearance.preset, self.appearance.density)
        self.sync()

    def confirm(self, title, text, action):
        self.action = action
        self.confirm_title.set_text(title)
        self.confirm_text.set_text(text)
        self.confirmation.open()

    async def execute(self):
        self.confirm_button.disable()
        try:
            await self.action()
            self.confirmation.close()
            self.dialog.close()
        except Exception:
            ui.notify("Не удалось очистить историю. Повторите попытку.", type="negative")
        finally:
            self.confirm_button.enable()

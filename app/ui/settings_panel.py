"""Settings with a category sidebar and explicit archive-deletion confirmation."""
from nicegui import ui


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
                    for key, label, icon in [("appearance", "Оформление", "palette"), ("analytics", "Аналитика", "tune"),
                                              ("history", "История", "history")]:
                        self.nav[key] = ui.button(label, icon=icon, on_click=lambda _, k=key: self.select(k)).props("flat no-caps").classes("settings-nav-button")
                with ui.column().classes("settings-main"):
                    with ui.column().classes("settings-page") as self.pages["appearance"]:
                        ui.label("Тема приложения").classes("settings-section-title")
                        with ui.row().classes("theme-choices"):
                            for key, title, icon in [("dark", "Тёмная", "dark_mode"), ("light", "Светлая", "light_mode")]:
                                self.theme_buttons[key] = ui.button(title, icon=icon, color=None, on_click=lambda _, t=key: self.set_theme(t)).props("no-caps unelevated").classes(f"theme-choice theme-{key}")
                        ui.label("Плотность интерфейса").classes("settings-section-title")
                        self.density = ui.toggle({"normal": "Обычная", "compact": "Компактная"}, value="normal",
                                                 on_change=lambda e: change_appearance(appearance.theme, e.value)).props("no-caps unelevated")
                        ui.label("Оформление сохраняется в этом браузере.").classes("muted text-sm")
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
            button.classes(add="selected" if self.appearance.theme == theme else "", remove="selected" if self.appearance.theme != theme else "")
        self.density.set_value(self.appearance.density)

    async def set_theme(self, theme):
        await self.change_appearance(theme, self.appearance.density)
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

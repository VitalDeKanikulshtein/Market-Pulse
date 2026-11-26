import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nicegui import app, ui

from app.models import TITLES
from app.replay.demo import CHAPTERS, INSTRUMENTS, START_MS
from app.ui.workspace import PANEL_TYPES, TerminalWorkspace
from app.ui.instrument_picker import InstrumentPicker
from app.ui.appearance import Appearance
from app.ui.settings_panel import SettingsPanel

MOSCOW = ZoneInfo("Europe/Moscow")


def clock(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, MOSCOW).strftime("%H:%M:%S") if ts_ms else "—"


def number(value, digits=0):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",") if value is not None else "—"


def register_pages(service):
    assets = Path(__file__).parent
    app.add_static_files('/workspace-assets', assets / 'vendor')
    @ui.page("/")
    async def dashboard():
        ui.add_css(Path(__file__).with_name("styles.css").read_text(encoding="utf8"))
        ui.add_head_html('<link rel="stylesheet" href="/workspace-assets/golden-layout/goldenlayout-base.css"><link rel="stylesheet" href="/workspace-assets/golden-layout/goldenlayout-dark-theme.css">'
                         '<script src="/workspace-assets/golden-layout/golden-layout.js"></script>')
        ui.add_head_html('<script>' + Path(__file__).with_name('workspace.js').read_text(encoding='utf8') + '</script>')
        ui.add_head_html('<script>' + Path(__file__).with_name('live_resize.js').read_text(encoding='utf8') + '</script>')
        ui.add_css(Path(__file__).with_name("themes.css").read_text(encoding="utf8"))
        appearance = Appearance()
        ui.colors(primary="#b6ef66", secondary="#6ca8ff", positive="#b6ef66", dark="#121923")
        seen = {"account": None, "connections": {}}

        with ui.dialog() as detail, ui.column().classes("dialog-card"):
            detail_title = ui.label().classes("dialog-title")
            detail_subtitle = ui.label().classes("muted text-sm")
            detail_score = ui.label().classes("tag tag-lime")
            detail_text = ui.label().classes("dialog-body event-explanation")
            detail_metrics = ui.column().classes("metrics-grid")
            ui.button("Закрыть", on_click=detail.close).props("flat").classes("button-ghost self-end")

        async def open_event(event):
            detail_title.set_text(TITLES[event.kind])
            detail_subtitle.set_text(f"{event.security_id} · {clock(event.ts_ms)} МСК · окно {event.window} с")
            detail_score.set_text(f"{number(event.score, 1)} / 100 · необычность")
            detail_text.set_text(event.explanation)
            detail_metrics.clear()
            labels = {"current": "Наблюдаемое значение", "typical": "Медиана истории", "ratio": "К медиане, ×",
                      "robust_z": "Robust Z", "observations": "Окон в истории", "trades": "Число сделок",
                      "price_change_pct": "Изменение цены, %", "bid": "Bid, лот.", "ask": "Ask, лот.",
                      "imbalance": "Дисбаланс", "total": "Ликвидность, лот."}
            with detail_metrics:
                for key, label in labels.items():
                    if key in event.metrics:
                        with ui.column().classes("metric-box"):
                            ui.label(label).classes("muted text-xs")
                            value = event.metrics[key]
                            ui.label(number(value, 2) if value is not None else "нет базы сравнения").classes("text-lg")
            detail.open()
            await workspace.focus_event(event)

        async def save_preferences():
            value = {"window": service.config.windows[0], "sensitivity": service.config.sensitivity}
            # JSON is passed as a JS literal, never interpolated into a shell command.
            await ui.run_javascript(f"localStorage.setItem('marketpulse.settings',JSON.stringify({json.dumps(value)}))", timeout=10)

        async def apply_settings():
            try:
                await service.configure(int(window_select.value), sensitivity_select.value)
                await save_preferences()
                settings_dialog.close()
                ui.notify("Настройки применены · история пересчитана", type="positive")
            except Exception:
                ui.notify("Не удалось применить настройки", type="negative")

        async def change_appearance(theme, density):
            await appearance.apply(theme, density, workspace)

        async def clear_archive():
            count = await service.clear_archive()
            history_dialog.close()
            ui.notify(f"Архив очищен · удалено сессий: {count}", type="positive")

        async def reset_history():
            await service.reset_history()
            history_dialog.close()
            await source_changed()
            ui.notify("История очищена", type="positive")

        settings_panel = SettingsPanel(service, apply_settings, appearance, change_appearance, clear_archive, reset_history)
        settings_dialog = settings_panel.dialog
        window_select = settings_panel.window_select
        sensitivity_select = settings_panel.sensitivity_select

        async def history():
            history_list.clear()
            rows = await asyncio.to_thread(service.db.sessions)
            with history_list:
                if not rows:
                    ui.label("История пуста").classes("muted")
                for row in rows:
                    with ui.row().classes("w-full items-center justify-between border-b border-slate-700 pb-3"):
                        with ui.column().classes("gap-1"):
                            ui.label(f"{row['security_id']} · {row['source']}").classes("font-bold")
                            ui.label(f"{row['created']} UTC · {row['count']:,} сделок").classes("muted text-xs")
                        async def load(session_id=row["id"]):
                            try:
                                await service.load_session(session_id)
                                await source_changed()
                                history_dialog.close()
                                ui.notify("Сессия загружена", type="positive")
                            except ValueError as error:
                                ui.notify(str(error), type="warning")
                        ui.button("Открыть", on_click=load).props("flat").classes("button-ghost")
            history_dialog.open()

        with ui.dialog() as history_dialog, ui.column().classes("dialog-card"):
            ui.label("Записанные сессии").classes("dialog-title")
            history_list = ui.column().classes("w-full gap-4 max-h-96 overflow-auto")
            ui.button("Закрыть", on_click=history_dialog.close).props("flat").classes("button-ghost self-end")

        live_state = {"adding": False}
        login_state = {"open_live_after": False}

        def open_login():
            login_state["open_live_after"] = False
            login_message.set_text("")
            login_dialog.open()

        def open_account():
            if service.auth.has_session:
                account_dialog.open()
            else:
                open_login()

        async def logout():
            logout_button.disable()
            try:
                await service.logout()
                account_dialog.close()
                await source_changed()
            finally:
                logout_button.enable()

        def change_account():
            account_dialog.close()
            open_login()

        async def open_live():
            if workspace.busy:
                ui.notify("Дождитесь подготовки раскладки")
                return
            live_state["adding"] = False
            if not service.auth.has_credentials:
                authorization_dialog.open()
                return
            await live_picker.open(False)

        def login_for_live():
            authorization_dialog.close()
            login_state["open_live_after"] = True
            login_message.set_text("")
            login_dialog.open()

        async def open_demo():
            if workspace.busy:
                ui.notify("Дождитесь подготовки раскладки")
                return
            if service.mode != "DEMO":
                await service.demo("SBER@TQBR")
                await source_changed()

        async def login_live():
            login_button.disable()
            try:
                await service.login(login_email.value, login_password.value)
                await refresh(force=True)
                login_dialog.close()
                if login_state["open_live_after"]:
                    await live_picker.open(live_state["adding"])
            except Exception as error:
                from app.cassandra.client import CassandraError
                if isinstance(error, CassandraError):
                    login_message.set_text("Неверный email или пароль" if error.status == 401 else str(error))
                else:
                    login_message.set_text("Не удалось войти в Cassandra. Повторите попытку.")
            finally:
                login_password.set_value("")
                login_button.enable()

        async def connect_live(instruments, adding):
            if adding and service.mode == "LIVE":
                existing = [w.instrument for w in service.additional_services.values()]
                await service.set_additional_instruments(existing + instruments)
            else:
                await service.live(instruments[0])
                await service.set_additional_instruments(instruments[1:])
            await source_changed()

        with ui.dialog() as login_dialog, ui.column().classes("dialog-card"):
            ui.label("Вход в Cassandra").classes("dialog-title")
            login_email = ui.input("Email Cassandra").props("outlined autocomplete=username").classes("w-full")
            login_password = ui.input("Пароль", password=True, password_toggle_button=True).props(
                "outlined autocomplete=current-password").classes("w-full")
            login_message = ui.label().classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=login_dialog.close).props("flat").classes("button-ghost")
                login_button = ui.button("Войти", on_click=login_live).classes("button-main")
        login_dialog.on("hide", lambda: login_password.set_value(""))

        with ui.dialog() as account_dialog, ui.column().classes("dialog-card"):
            ui.label("Аккаунт Cassandra").classes("dialog-title")
            ui.label("Вход выполнен").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                logout_button = ui.button("Выйти", icon="logout", on_click=logout).props("flat").classes("button-ghost")
                ui.button("Сменить аккаунт", on_click=change_account).props("flat").classes("button-ghost")
                ui.button("Закрыть", on_click=account_dialog.close).classes("button-main")

        with ui.dialog() as authorization_dialog, ui.column().classes("dialog-card"):
            ui.label("Для LIVE требуется авторизация").classes("dialog-title")
            ui.label("Войдите в Cassandra, чтобы подключить рыночные данные.").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=authorization_dialog.close).props("flat").classes("button-ghost")
                ui.button("Перейти ко входу", on_click=login_for_live).classes("button-main")

        live_picker = InstrumentPicker(service, connect_live)

        async def source_changed():
            workspace.focus = service.instrument.security_id
            workspace.specs = workspace.validate_specs(workspace.specs)
            workspace.ensure_chart_specs()
            layout = await ui.run_javascript("MarketWorkspace.save()", timeout=10)
            await workspace.rebuild(layout)
            await refresh(force=True)

        async def add_instrument():
            if workspace.busy:
                ui.notify("Дождитесь подготовки раскладки")
                return
            if service.mode == "DEMO":
                demo_select.set_value(list(service.additional_services))
                demo_dialog.open()
            elif service.mode == "LIVE":
                live_state["adding"] = True
                if not service.auth.has_credentials:
                    authorization_dialog.open()
                else:
                    await live_picker.open(live_state["adding"])
            else:
                ui.notify("В записи доступен один инструмент. Переключитесь в DEMO или LIVE.", type="warning")

        async def apply_demo_symbols():
            demo_apply.disable()
            notice = ui.notification("Подготовка инструментов…", position="bottom-right", spinner=True, timeout=None)
            try:
                await service.set_additional_instruments(demo_select.value or [])
                workspace.specs = workspace.validate_specs(workspace.specs)
                workspace.ensure_chart_specs()
                layout = await ui.run_javascript("MarketWorkspace.save()", timeout=10)
                await workspace.rebuild(layout)
                await workspace.remember()
                demo_dialog.close()
                ui.notify("Инструменты готовы", type="positive", position="bottom-right")
            except (ValueError, KeyError) as error:
                ui.notify(str(error), type="warning")
            finally:
                notice.dismiss()
                demo_apply.enable()

        with ui.dialog() as demo_dialog, ui.column().classes("dialog-card"):
            ui.label("Инструменты DEMO").classes("dialog-title")
            demo_select = ui.select({s: f"{s.split('@')[0]} · {i.name}" for s, i in INSTRUMENTS.items()},
                                    value=[], multiple=True, label="Добавить в обзор").props(
                                        "outlined use-chips options-dense").classes("w-full")
            ui.label("До 16 инструментов. Любой инструмент можно убрать из обзора.").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=demo_dialog.close).props("flat").classes("button-ghost")
                demo_apply = ui.button("Применить", on_click=apply_demo_symbols).classes("button-main")

        async def reset_demo():
            symbols = list(service.tracked_services())
            await service.demo(service.instrument.security_id if service.instrument.security_id in INSTRUMENTS else "SBER@TQBR")
            await service.set_additional_instruments([s for s in symbols if s in INSTRUMENTS])
            await source_changed()

        async def apply_preset(event):
            if not workspace.started or not event.value or event.value == "layout_menu":
                return
            preset_select.disable()
            notice = ui.notification("Подготовка схемы окон…", position="bottom-right", spinner=True, timeout=None)
            layout_loading.set_visibility(True)
            try:
                await workspace.preset(event.value)
            except Exception:
                ui.notify("Не удалось применить раскладку", type="negative", position="bottom-right")
            finally:
                notice.dismiss()
                layout_loading.set_visibility(False)
                preset_select.enable()

        async def save_layout():
            await workspace.save_preset(preset_name.value or "Моя раскладка")
            preset_select.set_options({"layout_menu": "Выбрать…", "overview": "Обзор", "four": "4 графика", "ten": "10 инструментов",
                                       **{s: s for s in workspace.custom_presets}})
            preset_dialog.close()
            ui.notify("Раскладка сохранена", type="positive")

        with ui.dialog() as preset_dialog, ui.column().classes("dialog-card"):
            ui.label("Сохранить раскладку").classes("dialog-title")
            preset_name = ui.input("Название", value="Моя раскладка").props("outlined maxlength=40").classes("w-full")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=preset_dialog.close).props("flat").classes("button-ghost")
                ui.button("Сохранить", on_click=save_layout).classes("button-main")

        async def lock_layout():
            workspace.locked = not workspace.locked
            await ui.run_javascript(f"MarketWorkspace.locked({json.dumps(workspace.locked)})", timeout=10)
            lock_button.props("icon=lock" if workspace.locked else "icon=lock_open")
            lock_button.set_text("Закреплено" if workspace.locked else "Закрепить")
            await workspace.remember()

        with ui.row().classes("topbar"):
            with ui.row().classes("brand-group items-center"):
                ui.html('<div class="wordmark">market<span>pulse</span></div>', sanitize=False)
                ui.label("/ CASSANDRA").classes("eyebrow hide-mobile")
            with ui.row().classes("header-actions"):
                connection = ui.label().classes("connection-label")
                mode_tag = ui.label().classes("tag")
                with ui.row().classes("mode-switch").props('role="group" aria-label="Источник данных"'):
                    demo_button = ui.button("DEMO", on_click=open_demo).props("flat no-caps dense").classes("mode-option")
                    live_button = ui.button("LIVE", on_click=open_live).props("flat no-caps dense").classes("mode-option")
                account_button = ui.button("Войти", icon="login", on_click=open_account).props("flat no-caps dense").classes("button-ghost account-button")

        with ui.row().classes("workspace-toolbar"):
            with ui.row().classes("toolbar-group"):
                ui.button("Инструмент", icon="add", on_click=add_instrument).props("dense no-caps").classes("button-main add-instrument")
                with ui.button("Окно", icon="dashboard_customize").props("dense flat no-caps").classes("button-ghost"):
                    with ui.menu():
                        for kind, label in PANEL_TYPES.items():
                            ui.menu_item(label, on_click=lambda _, k=kind: workspace.add_panel(k))
                ui.label("Схема окон").classes("control-caption hide-mobile")
                preset_select = ui.select({"layout_menu": "Выбрать…", "overview": "Обзор", "four": "4 графика", "ten": "10 инструментов"},
                                           value="layout_menu", on_change=apply_preset).props('dense outlined options-dense aria-label="Схема окон"').classes("preset-select")
                ui.button(icon="save", on_click=preset_dialog.open).props('flat dense round aria-label="Сохранить раскладку"').tooltip("Сохранить раскладку")
                lock_button = ui.button("Закрепить", icon="lock_open", on_click=lock_layout).props("flat dense no-caps").classes("layout-lock hide-mobile")
                with ui.row().classes("items-center gap-2 hide-mobile") as layout_loading:
                    ui.spinner(size="14px")
                    ui.label("Подготовка…").classes("muted text-xs")
            with ui.row().classes("toolbar-group"):
                instruments_count = ui.label().classes("muted text-xs hide-tablet")
                ui.button("История", icon="history", on_click=history).props("flat dense no-caps").classes("button-ghost")
                ui.button("Настройки", icon="tune", on_click=settings_dialog.open).props("flat dense no-caps").classes("button-ghost")

        async def play():
            if service.mode == "DEMO" and not service.dataset:
                await reset_demo()
            service.toggle_play()

        with ui.row().classes("replay") as replay_panel:
            play_button = ui.button("Запустить демо", icon="play_arrow", on_click=play).props("dense no-caps").classes("button-main")
            ui.button(icon="replay", on_click=reset_demo).props("flat round dense").tooltip("Сбросить демо")
            replay_clock = ui.label().classes("replay-time")
            ui.label("Скорость").classes("control-caption")
            speed_select = ui.select({1: "1×", 4: "4×", 12: "12×", 30: "30×", 60: "60×"}, value=service.speed,
                                     on_change=lambda e: service.set_speed(float(e.value))).props("dense outlined options-dense").classes("speed-select")
            async def seek(event):
                await service.seek(float(event.args) / 100)
                await refresh(force=True)
            progress = ui.slider(min=0, max=100, value=0, step=0.1).on("change", seek).classes("timeline").mark("replay-slider")
            progress.props('aria-label="Позиция воспроизведения"').tooltip("Позиция в записи. Перетащите бегунок для перемотки: графики и события пересчитаются до выбранного момента.")
            with ui.button(icon="help_outline").props('flat round dense aria-label="Как пользоваться демо"').classes("button-ghost"):
                with ui.tooltip().props('anchor="bottom middle" self="top middle"').classes("text-sm"):
                    with ui.column().classes("p-3 gap-2").style("max-width:350px"):
                        ui.label("Навигация по демо").classes("font-semibold")
                        ui.label("Объём, Частота и Импульс — переходы к эпизодам демосценария, а не переключатели детекторов.")
                        ui.label("Кнопка перематывает запись за 10 секунд до эпизода и запускает воспроизведение.")
                        ui.label("Полоса с бегунком показывает позицию в записи. Перетаскивайте его для перемотки; графики и события пересчитываются до выбранного момента.")
            with ui.row().classes("chapter-buttons hide-tablet") as chapters:
                for second, title in CHAPTERS:
                    async def chapter(s=second):
                        if service.mode != "DEMO" or not service.timestamps:
                            return
                        target = START_MS + (s - 10) * 1000
                        await service.seek((target - service.timestamps[0]) / (service.timestamps[-1] - service.timestamps[0]))
                        service.toggle_play()
                    description = {"Объём": "роста объёма торгов", "Частота": "ускорения потока сделок", "Импульс": "ценового импульса"}[title]
                    ui.button(title, on_click=chapter).props("flat dense no-caps").classes("chapter").tooltip(
                        f"Перейти к эпизоду {description}: перемотка за 10 секунд до события и запуск демо")

        workspace = TerminalWorkspace(service, open_event, clock)
        with ui.row().classes("statusbar"):
            footer_state = ui.label()
            ui.space()
            ui.label("Размер — за общий разделитель · перенос — за вкладку").classes("hide-mobile")
            ui.label("МСК").classes("time-zone")

        async def refresh(force=False):
            if service.mode == "LIVE":
                states = {s: w.state for s, w in service.tracked_services().items()}
                for symbol, state in states.items():
                    if seen["connections"].get(symbol) != state and state in ("error", "reconnecting", "stale", "streaming"):
                        label = {"error": "Ошибка подключения", "reconnecting": "Переподключение", "stale": "Нет новых данных", "streaming": "Данные поступают"}[state]
                        ui.notify(f"{symbol.split('@')[0]} · {label}", position="bottom-right",
                                  type="negative" if state == "error" else "positive" if state == "streaming" else "warning")
                seen["connections"] = states
            else:
                seen["connections"] = {}
            signed_in = service.auth.has_session
            if seen["account"] != signed_in:
                if seen["account"] and not signed_in:
                    account_dialog.close()
                seen["account"] = signed_in
                account_button.set_text("Аккаунт" if signed_in else "Войти")
                account_button.props("icon=account_circle" if signed_in else "icon=login")
            mode_tag.set_text(service.mode)
            mode_tag.set_visibility(service.mode == "REPLAY")
            replay_panel.set_visibility(service.mode != "LIVE")
            demo_button.props(f"aria-pressed={'true' if service.mode == 'DEMO' else 'false'}")
            live_button.props(f"aria-pressed={'true' if service.mode == 'LIVE' else 'false'}")
            connection.set_visibility(service.mode == "LIVE")
            connection.set_text({"connecting": "Подключение", "waiting": "Ожидание данных", "streaming": "Подключено",
                "reconnecting": "Переподключение", "stale": "Нет данных", "error": "Ошибка", "idle": "Нет подписок"}.get(service.snapshot()["state"], ""))
            play_button.set_text("Пауза" if service.playing else "Продолжить")
            if service.mode == "DEMO" and service.state == "paused" and not service.engine.events:
                play_button.set_text("Запустить демо")
            play_button.props("icon=pause" if service.playing else "icon=play_arrow")
            play_button.set_enabled(service.mode != "LIVE" and service.state != "finished" and bool(service.tracked_services()))
            progress.set_enabled(service.mode != "LIVE" and bool(service.timestamps))
            speed_select.set_enabled(service.mode != "LIVE")
            chapters.set_visibility(service.mode == "DEMO" and bool(service.timestamps))
            replay_clock.set_text(f"{clock(service.current_ms)} МСК")
            if service.timestamps and service.timestamps[-1] > service.timestamps[0]:
                progress.set_value(min(100, (service.current_ms - service.timestamps[0]) /
                                       (service.timestamps[-1] - service.timestamps[0]) * 100))
            else:
                progress.set_value(0)
            instruments_count.set_text(f"{len(service.tracked_services())} инструментов · {sum(len(w.engine.events) for w in service.tracked_services().values())} событий")
            footer_state.set_text(service.message if service.mode == "LIVE" and service.state in ("error", "stale", "reconnecting")
                                  else f"Окно {service.config.windows[0]} с · " + {"quiet": "Низкая", "balanced": "Средняя", "sensitive": "Высокая"}[service.config.sensitivity] + " чувствительность")
            await workspace.refresh(force)

        async def initialize():
            try:
                await appearance.restore(workspace)
                settings_panel.sync()
                await workspace.start()
                lock_button.props("icon=lock" if workspace.locked else "icon=lock_open")
                lock_button.set_text("Закреплено" if workspace.locked else "Закрепить")
                preset_select.set_options({"layout_menu": "Выбрать…", "overview": "Обзор", "four": "4 графика", "ten": "10 инструментов",
                                           **{s: s for s in workspace.custom_presets}})
                value = await ui.run_javascript("JSON.parse(localStorage.getItem('marketpulse.settings')||'{}')", timeout=10)
                if isinstance(value, dict) and value.get("window") in (10, 30, 60) and value.get("sensitivity") in ("quiet", "balanced", "sensitive"):
                    window_select.set_value(value["window"])
                    sensitivity_select.set_value(value["sensitivity"])
                    if (value["window"], value["sensitivity"]) != (service.config.windows[0], service.config.sensitivity):
                        await service.configure(value["window"], value["sensitivity"])
                await refresh(force=True)
                await ui.run_javascript("MarketWorkspace.ready = true", timeout=10)
            except Exception as error:
                import logging
                import traceback
                frames = [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(error.__traceback__)]
                logging.getLogger(__name__).error("workspace_initialization_failed %s %s", type(error).__name__, frames)
                ui.notify("Не удалось восстановить раскладку. Обновите страницу.", type="negative")
            finally:
                layout_loading.set_visibility(False)

        ui.timer(0.5, refresh)
        ui.timer(0.1, initialize, once=True)

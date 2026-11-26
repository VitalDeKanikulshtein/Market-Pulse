import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nicegui import app, ui

from app.models import TITLES
from app.replay.demo import CHAPTERS, INSTRUMENTS, START_MS
from app.ui.workspace import PANEL_TYPES, TerminalWorkspace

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
        ui.add_head_html('<link rel="stylesheet" href="/workspace-assets/gridstack/gridstack.min.css">'
                         '<script src="/workspace-assets/gridstack/gridstack-all.js"></script>')
        ui.add_head_html('<script>' + Path(__file__).with_name('workspace.js').read_text(encoding='utf8') + '</script>')
        ui.colors(primary="#b6ef66", secondary="#6ca8ff", positive="#b6ef66", dark="#121923")
        seen = {"account": None}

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
            await ui.run_javascript(f"localStorage.setItem('marketpulse.settings',JSON.stringify({json.dumps(value)}))")

        async def apply_settings():
            try:
                await service.configure(int(window_select.value), sensitivity_select.value)
                await save_preferences()
                settings_dialog.close()
                ui.notify("Настройки применены · история пересчитана", type="positive")
            except Exception:
                ui.notify("Не удалось применить настройки", type="negative")

        with ui.dialog() as settings_dialog, ui.column().classes("dialog-card"):
            ui.label("Настройки радара").classes("dialog-title")
            ui.label("Изменение параметров пересчитает запись с начала. В LIVE начнётся новый прогрев.").classes("dialog-body")
            window_select = ui.select({10: "10 секунд", 30: "30 секунд", 60: "60 секунд"},
                                      value=service.config.windows[0], label="Окно анализа").props("outlined").classes("w-full")
            sensitivity_select = ui.select({"quiet": "Низкая · Z ≥ 7", "balanced": "Сбалансированная · Z ≥ 5,5",
                                            "sensitive": "Высокая · Z ≥ 3,5"}, value=service.config.sensitivity,
                                           label="Чувствительность").props("outlined").classes("w-full")
            ui.label("База: минимум 20 неперекрывающихся окон. Повторное событие одного типа — "
                     "не чаще раза в 60 секунд.").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=settings_dialog.close).props("flat").classes("button-ghost")
                ui.button("Применить", on_click=apply_settings).classes("button-main")

        async def history():
            history_list.clear()
            rows = await asyncio.to_thread(service.db.sessions)
            with history_list:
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

        live_choices = {}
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
            live_dialog.open()
            await search_live()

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
            live_choices.clear()
            live_instrument.set_options({}, value=[])
            try:
                await service.login(login_email.value, login_password.value)
                await refresh(force=True)
                login_dialog.close()
                if login_state["open_live_after"]:
                    live_dialog.open()
                    await search_live()
            except Exception as error:
                from app.cassandra.client import CassandraError
                if isinstance(error, CassandraError):
                    login_message.set_text("Неверный email или пароль" if error.status == 401 else str(error))
                else:
                    login_message.set_text("Не удалось войти в Cassandra. Повторите попытку.")
            finally:
                login_password.set_value("")
                login_button.enable()

        async def search_live():
            live_message.set_text("Запрашиваем характеристики инструмента…")
            try:
                instruments = await service.market.find_instruments(int(board_select.value), query_input.value.strip())
                live_choices.clear()
                live_choices.update({i.security_id: i for i in instruments})
                live_instrument.options = {i.security_id: f"{i.security_id} · {i.name}" for i in instruments}
                live_instrument.value = [instruments[0].security_id] if instruments else []
                live_instrument.update()
                live_message.set_text(f"Найдено: {len(instruments)}. Характеристики получены из Security API.")
            except Exception as error:
                from app.cassandra.client import CassandraError
                live_message.set_text(str(error) if isinstance(error, CassandraError) else "Поиск недоступен; проверьте сеть и .env")

        async def connect_live():
            instruments = [live_choices[s] for s in (live_instrument.value or []) if s in live_choices]
            if not instruments:
                live_message.set_text("Сначала найдите и выберите инструменты из справочника Cassandra")
                return
            connect_button.disable()
            try:
                if live_state["adding"] and service.mode == "LIVE":
                    existing = [w.instrument for w in service.additional_services.values()]
                    await service.set_additional_instruments(existing + instruments)
                    for instrument in instruments:
                        await workspace.add_panel("chart", instrument.security_id)
                else:
                    await service.live(instruments[0])
                    await service.set_additional_instruments(instruments[1:])
                    await source_changed()
                await workspace.remember()
                live_dialog.close()
            except ValueError as error:
                live_message.set_text(str(error))
            except Exception:
                live_message.set_text("Не удалось подключить инструменты. Проверьте соединение.")
            finally:
                connect_button.enable()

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
                ui.button("Сменить аккаунт", on_click=change_account).props("flat").classes("button-ghost")
                ui.button("Закрыть", on_click=account_dialog.close).classes("button-main")

        with ui.dialog() as authorization_dialog, ui.column().classes("dialog-card"):
            ui.label("Для LIVE требуется авторизация").classes("dialog-title")
            ui.label("Войдите в Cassandra, чтобы подключить рыночные данные.").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=authorization_dialog.close).props("flat").classes("button-ghost")
                ui.button("Перейти ко входу", on_click=login_for_live).classes("button-main")

        with ui.dialog() as live_dialog, ui.column().classes("dialog-card"):
            ui.label("Инструменты LIVE").classes("dialog-title")
            board_select = ui.select({0: "Акции MOEX", 1: "Фьючерсы FORTS", 2: "Валюта MOEX"},
                                     value=0, label="Площадка").props("outlined").classes("w-full")
            query_input = ui.input("Тикер / название", value="SBER").props("outlined").classes("w-full")
            ui.button("Найти в Cassandra", on_click=search_live).classes("button-ghost")
            live_instrument = ui.select({}, value=[], multiple=True, label="Инструменты · точность из API").props("outlined").classes("w-full")
            live_instrument.props("use-chips options-dense")
            live_message = ui.label("Для фьючерсов используйте поиск по названию; подписка пойдёт по числовому ID.").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=live_dialog.close).props("flat").classes("button-ghost")
                connect_button = ui.button("Подключить LIVE", on_click=connect_live).classes("button-main")

        async def source_changed():
            workspace.focus = service.instrument.security_id
            workspace.specs = workspace.validate_specs(workspace.specs)
            if not any(p["type"] == "chart" for p in workspace.specs):
                workspace.specs.insert(0, {"id": "primary", "type": "chart", "security": service.instrument.security_id})
            layout = await ui.run_javascript("MarketWorkspace.save()")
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
                    live_dialog.open()
                    await search_live()
            else:
                ui.notify("В записи доступен один инструмент. Переключитесь в DEMO или LIVE.", type="warning")

        async def apply_demo_symbols():
            demo_apply.disable()
            try:
                previous = set(service.tracked_services())
                await service.set_additional_instruments(demo_select.value or [])
                workspace.specs = workspace.validate_specs(workspace.specs)
                layout = await ui.run_javascript("MarketWorkspace.save()")
                await workspace.rebuild(layout)
                for symbol in set(service.tracked_services()) - previous:
                    await workspace.add_panel("chart", symbol)
                await workspace.remember()
                demo_dialog.close()
            except (ValueError, KeyError) as error:
                ui.notify(str(error), type="warning")
            finally:
                demo_apply.enable()

        with ui.dialog() as demo_dialog, ui.column().classes("dialog-card"):
            ui.label("Инструменты DEMO").classes("dialog-title")
            demo_select = ui.select({s: f"{s.split('@')[0]} · {i.name}" for s, i in INSTRUMENTS.items()},
                                    value=[], multiple=True, label="Добавить в обзор").props(
                                        "outlined use-chips options-dense").classes("w-full")
            ui.label("До 16 инструментов. Основной инструмент остаётся в обзоре.").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=demo_dialog.close).props("flat").classes("button-ghost")
                demo_apply = ui.button("Применить", on_click=apply_demo_symbols).classes("button-main")

        async def reset_demo():
            symbols = list(service.tracked_services())
            await service.demo(service.instrument.security_id if service.instrument.security_id in INSTRUMENTS else "SBER@TQBR")
            await service.set_additional_instruments([s for s in symbols if s in INSTRUMENTS])
            await source_changed()

        async def apply_preset(event):
            if not workspace.started or not event.value:
                return
            preset_select.disable()
            layout_loading.set_visibility(True)
            try:
                await workspace.preset(event.value)
            except Exception:
                ui.notify("Не удалось применить раскладку", type="negative")
            finally:
                layout_loading.set_visibility(False)
                preset_select.enable()

        async def save_layout():
            await workspace.save_preset(preset_name.value or "Моя раскладка")
            preset_select.set_options({"overview": "Обзор", "four": "4 графика", "ten": "10 инструментов",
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
            await ui.run_javascript(f"MarketWorkspace.locked({json.dumps(workspace.locked)})")
            lock_button.props("icon=lock" if workspace.locked else "icon=lock_open")
            lock_button.set_text("Закреплено" if workspace.locked else "Раскладка")
            await workspace.remember()

        with ui.row().classes("topbar"):
            with ui.row().classes("brand-group items-center"):
                ui.html('<div class="wordmark">market<span>pulse</span></div>', sanitize=False)
                demo_button = ui.button("DEMO", on_click=open_demo).props("flat no-caps dense").classes("mode-option brand-demo")
                ui.label("/ CASSANDRA").classes("eyebrow hide-mobile")
            with ui.row().classes("header-actions"):
                connection = ui.label().classes("connection-label")
                mode_tag = ui.label().classes("tag")
                live_button = ui.button("LIVE", on_click=open_live).props("unelevated no-caps dense").classes("mode-option mode-live")
                account_button = ui.button("Войти", icon="login", on_click=open_account).props("flat no-caps dense").classes("button-ghost account-button")

        with ui.row().classes("workspace-toolbar"):
            with ui.row().classes("toolbar-group"):
                ui.button("Инструмент", icon="add", on_click=add_instrument).props("dense no-caps").classes("button-main add-instrument")
                with ui.button("Окно", icon="dashboard_customize").props("dense flat no-caps").classes("button-ghost"):
                    with ui.menu():
                        for kind, label in PANEL_TYPES.items():
                            ui.menu_item(label, on_click=lambda _, k=kind: workspace.add_panel(k))
                preset_select = ui.select({"overview": "Обзор", "four": "4 графика", "ten": "10 инструментов"},
                                           value=None, label="Раскладки", on_change=apply_preset).props("dense outlined options-dense").classes("preset-select")
                ui.button(icon="save", on_click=preset_dialog.open).props('flat dense round aria-label="Сохранить раскладку"').tooltip("Сохранить раскладку")
                lock_button = ui.button("Раскладка", icon="lock_open", on_click=lock_layout).props("flat dense no-caps").classes("layout-lock hide-mobile")
                with ui.row().classes("items-center gap-2 hide-mobile") as layout_loading:
                    ui.spinner(size="14px")
                    ui.label("Подготовка…").classes("muted text-xs")
            with ui.row().classes("toolbar-group"):
                instruments_count = ui.label().classes("muted text-xs hide-tablet")
                ui.button("История", icon="history", on_click=history).props("flat dense no-caps").classes("button-ghost")
                ui.button("Настройки", icon="tune", on_click=settings_dialog.open).props("flat dense no-caps").classes("button-ghost")

        with ui.row().classes("replay"):
            play_button = ui.button("Запустить демо", icon="play_arrow", on_click=service.toggle_play).props("dense no-caps").classes("button-main")
            ui.button(icon="replay", on_click=reset_demo).props("flat round dense").tooltip("Сбросить демо")
            replay_clock = ui.label().classes("replay-time")
            speed_select = ui.select({1: "1×", 4: "4×", 12: "12×", 30: "30×", 60: "60×"}, value=service.speed,
                                     on_change=lambda e: service.set_speed(float(e.value))).props("dense outlined options-dense").classes("speed-select")
            async def seek(event):
                await service.seek(float(event.args) / 100)
                await refresh(force=True)
            progress = ui.slider(min=0, max=100, value=0, step=0.1).on("change", seek).classes("timeline").mark("replay-slider")
            with ui.row().classes("chapter-buttons hide-tablet") as chapters:
                for second, title in CHAPTERS:
                    async def chapter(s=second):
                        if service.mode != "DEMO" or not service.timestamps:
                            return
                        target = START_MS + (s - 10) * 1000
                        await service.seek((target - service.timestamps[0]) / (service.timestamps[-1] - service.timestamps[0]))
                        service.toggle_play()
                    ui.button(title, on_click=chapter).props("flat dense no-caps").classes("chapter")

        workspace = TerminalWorkspace(service, open_event, clock)
        with ui.row().classes("statusbar"):
            footer_state = ui.label()
            ui.space()
            ui.label("Перемещение — за заголовок · размер — за край или угол").classes("hide-mobile")
            ui.label("МСК").classes("time-zone")

        async def refresh(force=False):
            signed_in = service.auth.has_session
            if seen["account"] != signed_in:
                if seen["account"] and not signed_in:
                    account_dialog.close()
                seen["account"] = signed_in
                account_button.set_text("Аккаунт" if signed_in else "Войти")
                account_button.props("icon=account_circle" if signed_in else "icon=login")
            mode_tag.set_text(service.mode)
            mode_tag.set_visibility(service.mode == "REPLAY")
            demo_button.props(f"aria-pressed={'true' if service.mode == 'DEMO' else 'false'}")
            live_button.props(f"aria-pressed={'true' if service.mode == 'LIVE' else 'false'}")
            connection.set_visibility(service.mode == "LIVE")
            connection.set_text({"connecting": "Подключение", "waiting": "Ожидание данных", "streaming": "Подключено",
                "reconnecting": "Переподключение", "stale": "Нет данных", "error": "Ошибка"}.get(service.state, ""))
            play_button.set_text("Пауза" if service.playing else "Продолжить")
            if service.mode == "DEMO" and service.state == "paused" and not service.engine.events:
                play_button.set_text("Запустить демо")
            play_button.props("icon=pause" if service.playing else "icon=play_arrow")
            play_button.set_enabled(service.mode != "LIVE" and service.state != "finished")
            progress.set_enabled(service.mode != "LIVE")
            speed_select.set_enabled(service.mode != "LIVE")
            chapters.set_visibility(service.mode == "DEMO")
            replay_clock.set_text(f"{clock(service.current_ms)} МСК")
            if service.timestamps and service.timestamps[-1] > service.timestamps[0]:
                progress.set_value(min(100, (service.current_ms - service.timestamps[0]) /
                                       (service.timestamps[-1] - service.timestamps[0]) * 100))
            instruments_count.set_text(f"{len(service.tracked_services())} инструментов · {sum(len(w.engine.events) for w in service.tracked_services().values())} событий")
            footer_state.set_text(service.message if service.mode == "LIVE" and service.state in ("error", "stale", "reconnecting")
                                  else f"Окно {service.config.windows[0]} с · " + {"quiet": "Низкая", "balanced": "Средняя", "sensitive": "Высокая"}[service.config.sensitivity] + " чувствительность")
            await workspace.refresh(force)

        async def initialize():
            try:
                await workspace.start()
                lock_button.props("icon=lock" if workspace.locked else "icon=lock_open")
                lock_button.set_text("Закреплено" if workspace.locked else "Раскладка")
                preset_select.set_options({"overview": "Обзор", "four": "4 графика", "ten": "10 инструментов",
                                           **{s: s for s in workspace.custom_presets}})
                value = await ui.run_javascript("JSON.parse(localStorage.getItem('marketpulse.settings')||'{}')")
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

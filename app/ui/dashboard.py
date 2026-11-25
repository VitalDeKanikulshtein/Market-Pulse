import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nicegui import ui

from app.models import TITLES
from app.replay.demo import CHAPTERS, INSTRUMENTS, START_MS
from app.ui.charts import COLORS, chart_options

MOSCOW = ZoneInfo("Europe/Moscow")


def clock(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, MOSCOW).strftime("%H:%M:%S") if ts_ms else "—"


def number(value, digits=0):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",") if value is not None else "—"


def register_pages(service):
    @ui.page("/")
    async def dashboard():
        ui.add_css(Path(__file__).with_name("styles.css").read_text(encoding="utf8"))
        ui.colors(primary="#b6ef66", secondary="#6ca8ff", positive="#b6ef66", dark="#121923")
        filters = {"kind": "all", "score": 0, "minutes": 0, "instrument": "all"}
        selection = {"id": None}
        seen = {"version": -1, "feed": None, "engine": None, "account": None}

        with ui.dialog() as detail, ui.column().classes("dialog-card"):
            detail_title = ui.label().classes("dialog-title")
            detail_subtitle = ui.label().classes("muted text-sm")
            detail_score = ui.label().classes("tag tag-lime")
            detail_text = ui.label().classes("dialog-body event-explanation")
            detail_metrics = ui.column().classes("metrics-grid")
            ui.button("Закрыть", on_click=detail.close).props("flat").classes("button-ghost self-end")

        def open_event(event):
            selection["id"] = event.id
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
            # A click in the feed also focuses the main chart on the same instant.
            chart.run_chart_method("dispatchAction", {"type": "dataZoom",
                                                      "startValue": event.ts_ms - 90000,
                                                      "endValue": event.ts_ms + 90000})
            detail.open()
            render_feed()

        def chart_click(event):
            data = event.data
            if isinstance(data, dict) and data.get("event_id"):
                found = next((e for e in service.engine.events if e.id == data["event_id"]), None)
                if found:
                    open_event(found)

        async def save_preferences():
            value = {"window": service.config.windows[0], "sensitivity": service.config.sensitivity,
                     "instrument": service.instrument.security_id, "filters": filters}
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
            if service.mode != "DEMO":
                await service.demo(service.instrument.security_id if service.instrument.security_id
                                   in INSTRUMENTS else "SBER@TQBR")

        async def login_live():
            login_button.disable()
            live_choices.clear()
            live_instrument.set_options({})
            try:
                await service.login(login_email.value, login_password.value)
                refresh(force=True)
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
                live_instrument.value = instruments[0].security_id if instruments else None
                live_instrument.update()
                live_message.set_text(f"Найдено: {len(instruments)}. Характеристики получены из Security API.")
            except Exception as error:
                from app.cassandra.client import CassandraError
                live_message.set_text(str(error) if isinstance(error, CassandraError) else "Поиск недоступен; проверьте сеть и .env")

        async def connect_live():
            instrument = live_choices.get(live_instrument.value)
            if not instrument:
                live_message.set_text("Сначала найдите и выберите инструмент из справочника Cassandra")
                return
            await service.live(instrument)
            live_dialog.close()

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
            ui.label("Инструмент LIVE").classes("dialog-title")
            board_select = ui.select({0: "Акции MOEX", 1: "Фьючерсы FORTS", 2: "Валюта MOEX"},
                                     value=0, label="Площадка").props("outlined").classes("w-full")
            query_input = ui.input("Тикер / название", value="SBER").props("outlined").classes("w-full")
            ui.button("Найти в Cassandra", on_click=search_live).classes("button-ghost")
            live_instrument = ui.select({}, label="Инструмент · точность из API").props("outlined").classes("w-full")
            live_message = ui.label("Для фьючерсов используйте поиск по названию; подписка пойдёт по числовому ID.").classes("dialog-body")
            with ui.row().classes("w-full justify-end"):
                ui.button("Отмена", on_click=live_dialog.close).props("flat").classes("button-ghost")
                ui.button("Подключить LIVE", on_click=connect_live).classes("button-main")

        with ui.column().classes("rail"):
            ui.label("M").classes("brand-symbol")
            ui.button(icon="radar", on_click=lambda: ui.navigate.to("/")).props("flat round").classes("active").tooltip("Радар рынка")
            ui.button(icon="history", on_click=history).props("flat round").tooltip("Записанные сессии")
            ui.button(icon="tune", on_click=settings_dialog.open).props("flat round").tooltip("Настройки")
            ui.space()
            ui.button(icon="info_outline", on_click=lambda: ui.notify(
                "Market Pulse · Lite-Invest × СБЕР 21 · команда 34", timeout=8000)).props("flat round").tooltip("О проекте")
        with ui.row().classes("topbar"):
            with ui.row().classes("brand-group items-center"):
                ui.html('<div class="wordmark">market<span>pulse</span></div>', sanitize=False)
                demo_button = ui.button("DEMO", on_click=open_demo).props("flat no-caps").classes("mode-option brand-demo")
                ui.label("/  CASSANDRA").classes("eyebrow hide-mobile")
            with ui.row().classes("items-center gap-3"):
                connection = ui.label().classes("text-sm muted")
                mode_tag = ui.label().classes("text-xs muted")
                live_button = ui.button("LIVE", on_click=open_live).props("unelevated no-caps").classes("mode-option mode-live")
                account_button = ui.button("Войти", icon="login", on_click=open_account).props("flat no-caps").classes("button-ghost account-button")
                ui.label("34").classes("tag hide-mobile")

        with ui.column().classes("workspace"):
            with ui.row().classes("page-heading"):
                with ui.column().classes("gap-0"):
                    ui.label("РАДАР РЫНКА").classes("eyebrow mb-2")
                    ui.label("Рыночная активность").classes("text-[28px] font-semibold tracking-tight").mark("page-title")
                    ui.label("Объём, частота сделок и ценовые импульсы").classes("subheading hide-mobile")
                with ui.row().classes("gap-3 items-center"):
                    ui.button("История", icon="history", on_click=history).props("flat").classes("button-ghost hide-mobile")
                    ui.button("Настройки", icon="tune", on_click=settings_dialog.open).props("flat").classes("button-ghost")
            with ui.row().classes("stats"):
                stat_values, stat_details = [], []
                for title, icon, subtitle in [("Последняя цена", "show_chart", "Цена за одну бумагу"),
                                               ("Объём в окне", "bar_chart", "Объём в лотах"),
                                               ("Частота сделок", "speed", "Сделок в секунду"),
                                               ("Аномалии сессии", "bolt", "Объяснимые события")]:
                    with ui.column().classes("stat"):
                        with ui.row().classes("stat-head"):
                            ui.label(title)
                            ui.icon(icon, size="18px")
                        stat_values.append(ui.label("—").classes("stat-value"))
                        stat_details.append(ui.label(subtitle).classes("stat-detail"))

            with ui.row().classes("main-grid"):
                with ui.column().classes("panel gap-0"):
                    with ui.row().classes("panel-head"):
                        with ui.row().classes("items-center gap-3"):
                            ticker = ui.label("SBER").classes("instrument-name")
                            instrument_name = ui.label("Сбербанк").classes("muted text-sm hide-mobile")
                            ui.label("MOEX").classes("tag hide-mobile")
                        async def change_instrument(event):
                            if event.value and event.value != service.instrument.security_id:
                                await service.demo(event.value)
                                await save_preferences()
                        instrument_select = ui.select({k: k.split("@")[0] for k in INSTRUMENTS},
                                                      value=service.instrument.security_id if service.instrument.security_id in INSTRUMENTS else "SBER@TQBR",
                                                      on_change=change_instrument).props("dense outlined").classes("w-28")
                    chart = ui.echart(chart_options(service.engine.bars, service.engine.events),
                                      on_point_click=chart_click).classes("chart").mark("price-chart")
                    with ui.row().classes("legend"):
                        for kind in ("volume", "frequency", "momentum"):
                            ui.html(f'<span><i class="legend-key" style="background:{COLORS[kind]}"></i>{TITLES[kind]}</span>', sanitize=False)
                    with ui.column().classes("replay w-full"):
                        with ui.row().classes("w-full items-center justify-between gap-2"):
                            with ui.row().classes("items-center gap-2"):
                                play_button = ui.button("Запустить демо", icon="play_arrow", on_click=service.toggle_play).classes("button-main").props("dense padding='6px 12px'")
                                async def reset_demo():
                                    await service.demo(instrument_select.value)
                                ui.button(icon="replay", on_click=reset_demo).props("flat round dense").tooltip("Сбросить демо")
                            with ui.row().classes("items-center gap-2"):
                                replay_clock = ui.label("—").classes("replay-time")
                                speed_select = ui.select({1: "1×", 4: "4×", 12: "12×", 30: "30×", 60: "60×"}, value=12,
                                                        on_change=lambda e: setattr(service, "speed", float(e.value))).props("dense outlined").classes("w-20")
                        async def seek(event):
                            await service.seek(float(event.args) / 100)
                            refresh(force=True)
                        progress = ui.slider(min=0, max=100, value=0, step=0.1).on("change", seek).classes("w-full").mark("replay-slider")
                        with ui.row().classes("w-full justify-between items-center gap-1"):
                            ui.label("СЦЕНАРИЙ").classes("eyebrow")
                            for second, title in CHAPTERS:
                                async def chapter(s=second):
                                    target = START_MS + (s - 10) * 1000
                                    fraction = (target - service.timestamps[0]) / (service.timestamps[-1] - service.timestamps[0]) if service.timestamps else 0
                                    await service.seek(fraction)
                                    service.toggle_play()
                                ui.button(title, on_click=chapter).props("flat dense no-caps").classes("chapter")
                with ui.column().classes("panel gap-0"):
                    with ui.row().classes("panel-head"):
                        ui.label("Лента аномалий").classes("panel-title")
                        feed_count = ui.label("0").classes("tag")
                    async def update_filter(key, value):
                        filters[key] = value
                        refresh(force=True)
                        await save_preferences()
                    with ui.row().classes("filter-row"):
                        type_filter = ui.select({"all": "Все типы", **TITLES}, value="all",
                                               on_change=lambda e: update_filter("kind", e.value)).props("dense outlined")
                        score_filter = ui.select({0: "Любая сила", 60: "От 60", 80: "От 80"}, value=0,
                                                on_change=lambda e: update_filter("score", e.value)).props("dense outlined")
                    with ui.expansion("Период и инструмент").classes("w-full px-3 text-sm muted"):
                        time_filter = ui.select({0: "Вся сессия", 1: "За 1 минуту", 5: "За 5 минут", 15: "За 15 минут"}, value=0,
                                               on_change=lambda e: update_filter("minutes", e.value)).props("dense outlined").classes("w-full")
                        filter_instrument = ui.input("Инструмент", placeholder="Все инструменты",
                                                     on_change=lambda e: update_filter("instrument", e.value or "all")).props("dense outlined").classes("w-full")
                    feed = ui.column().classes("feed w-full").mark("anomaly-feed")

            with ui.row().classes("detectors"):
                detector_states = []
                for kind, description in [("volume", "Сумма лотов против медианы сопоставимых окон."),
                                          ("frequency", "Число сделок и их средний размер: активность в деталях."),
                                          ("momentum", "Движение цены относительно недавней волатильности.")]:
                    with ui.column().classes("detector"):
                        with ui.row().classes("w-full justify-between items-center"):
                            ui.label(TITLES[kind]).classes("detector-title").style(f"color:{COLORS[kind]}")
                            detector_states.append(ui.label("Прогрев").classes("tag"))
                        ui.label(description).classes("detector-description")
                        ui.label("Медиана / MAD / P97,5").classes("eyebrow").style("font-size:11px")
            with ui.row().classes("footer"):
                footer_state = ui.label()

        def visible_events():
            events = sorted(service.engine.events, key=lambda e: (e.ts_ms, e.id))
            return [e for e in reversed(events) if (filters["kind"] == "all" or e.kind == filters["kind"])
                    and e.score >= (filters["score"] or 0)
                    and (not filters["minutes"] or e.ts_ms >= service.current_ms - filters["minutes"] * 60000)
                    and (filters["instrument"] == "all" or filters["instrument"].upper() in e.security_id.upper())]

        def render_feed():
            rows = visible_events()
            feed_count.set_text(str(len(rows)))
            feed.clear()
            with feed:
                if not rows:
                    with ui.column().classes("empty"):
                        ui.icon("radar", size="38px").style("color:#56644b")
                        ui.label("Нет событий").classes("text-base text-slate-300")
                for event in rows[:60]:
                    with ui.column().classes("event" + (" active" if selection["id"] == event.id else "")).on(
                            "click", lambda _, ev=event: open_event(ev)):
                        with ui.row().classes("w-full justify-between items-center"):
                            ui.label(f"{clock(event.ts_ms)} МСК · {event.security_id.split('@')[0]}").classes("event-time")
                            ui.label(number(event.score)).classes("event-score").style(f"color:{COLORS[event.kind]}")
                        ui.label(TITLES[event.kind]).classes("event-title")
                        ui.label(event.explanation).classes("event-copy")
                if len(rows) > 60:
                    ui.label("Показаны последние 60 событий. Сузьте фильтры; полная история сохранена.").classes("muted text-xs")
            seen["feed"] = tuple(e.id for e in rows)

        def refresh(force=False):
            # The page is recreated on reload; the token manager outlives it.
            # Sync auth before the market-version shortcut, including when the market is idle.
            signed_in = service.auth.has_session
            if seen["account"] != signed_in:
                if seen["account"] and not signed_in:
                    account_dialog.close()
                seen["account"] = signed_in
                account_button.set_text("Аккаунт" if signed_in else "Войти")
                account_button.props("icon=account_circle" if signed_in else "icon=login")
            if not force and seen["version"] == service.version:
                return
            seen["version"] = service.version
            snapshot = service.snapshot()
            stat_values[0].set_text(number(snapshot["price"], service.instrument.decimals))
            stat_values[1].set_text(number(snapshot["volume"]))
            stat_values[2].set_text(number(snapshot["frequency"], 1))
            stat_values[3].set_text(str(snapshot["events"]))
            pct = snapshot["change_pct"]
            stat_details[0].set_text(f"{pct:+.2f}% за сессию" if pct is not None else "Изменение за сессию не получено")
            stat_details[1].set_text(f"лот. за {service.config.windows[0]} секунд")
            stat_details[2].set_text("сделок / сек. · среднее в окне")
            readiness = next(iter(snapshot["readiness"].values()))
            ready_text = f"{readiness['observations']} окон · активен" if readiness["ready"] else f"Прогрев {readiness['observations']}/{readiness['required']}"
            stat_details[3].set_text("За выбранный участок сессии")
            for label in detector_states:
                label.set_text(ready_text)
            mode_tag.set_text(service.mode)
            mode_tag.set_visibility(service.mode == "REPLAY")
            demo_button.props(f"aria-pressed={'true' if service.mode == 'DEMO' else 'false'}")
            live_button.props(f"aria-pressed={'true' if service.mode == 'LIVE' else 'false'}")
            connection.set_visibility(service.mode == "LIVE")
            connection.set_text({"connecting": "Подключение", "waiting": "Ожидание данных",
                                 "streaming": "Подключено", "reconnecting": "Переподключение",
                                 "stale": "Нет данных", "error": "Ошибка подключения"}.get(service.state, ""))
            ticker.set_text(service.instrument.security_id.split("@")[0])
            instrument_name.set_text(service.instrument.name)
            replay_clock.set_text(f"{clock(service.current_ms)} МСК")
            play_button.set_text("Пауза" if service.playing else "Продолжить" if service.position else "Воспроизвести")
            if service.mode == "DEMO" and service.state == "paused" and not service.engine.events:
                play_button.set_text("Запустить демо")
            play_button.props("icon=pause" if service.playing else "icon=play_arrow")
            play_button.set_enabled(service.mode != "LIVE" and service.state != "finished")
            progress.set_enabled(service.mode != "LIVE")
            speed_select.set_enabled(service.mode != "LIVE")
            if service.timestamps and service.timestamps[-1] > service.timestamps[0]:
                progress.set_value(min(100, (service.current_ms - service.timestamps[0]) /
                                       (service.timestamps[-1] - service.timestamps[0]) * 100))
            footer_state.set_visibility(service.mode == "LIVE" and service.state in ("error", "stale", "reconnecting"))
            footer_state.set_text(service.message if service.mode == "LIVE" else "")
            rows = visible_events()
            options = chart_options(service.engine.bars, list(reversed(rows)))
            if seen["engine"] is not service.engine:
                seen["engine"] = service.engine
                chart.run_chart_method("dispatchAction", {"type": "dataZoom", "start": 0, "end": 100})
            # Update data only. This preserves a user's zoom instead of reapplying dataZoom every 500 ms.
            chart.run_chart_method("setOption", {"series": options["series"]})
            if force or seen["feed"] != tuple(e.id for e in rows):
                render_feed()

        async def restore_preferences():
            try:
                value = await ui.run_javascript("JSON.parse(localStorage.getItem('marketpulse.settings')||'{}')")
                if not isinstance(value, dict):
                    return
                if value.get("window") in (10, 30, 60) and value.get("sensitivity") in ("quiet", "balanced", "sensitive"):
                    window_select.set_value(value["window"])
                    sensitivity_select.set_value(value["sensitivity"])
                    if (value["window"], value["sensitivity"]) != (service.config.windows[0], service.config.sensitivity):
                        await service.configure(value["window"], value["sensitivity"])
                saved = value.get("filters", {})
                type_filter.set_value(saved.get("kind", "all") if saved.get("kind") in ("all", *TITLES) else "all")
                score_filter.set_value(saved.get("score", 0) if saved.get("score") in (0, 60, 80) else 0)
                time_filter.set_value(saved.get("minutes", 0) if saved.get("minutes") in (0, 1, 5, 15) else 0)
                filter_instrument.set_value(saved.get("instrument", "").replace("all", ""))
                saved_instrument = value.get("instrument")
                if service.mode == "DEMO" and saved_instrument in INSTRUMENTS:
                    instrument_select.set_value(saved_instrument)
            except (TimeoutError, ValueError, TypeError):
                pass
            refresh(force=True)

        render_feed()
        refresh(force=True)
        ui.timer(0.5, refresh)
        ui.timer(0.15, restore_preferences, once=True)


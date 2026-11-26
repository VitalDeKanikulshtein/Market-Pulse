from app.models import TITLES

COLORS = {"volume": "#b6ef66", "frequency": "#6ca8ff", "momentum": "#c6a3ff",
          "imbalance": "#ffba74", "liquidity": "#ff8398"}


LIGHT_COLORS = {"volume": "#4c7d17", "frequency": "#2163b1", "momentum": "#7b40ba", "imbalance": "#a35a10", "liquidity": "#b93651"}


def event_colors(theme):
    return LIGHT_COLORS if theme == "light" else COLORS


def chart_options(bars, events, theme="dark", colors=None, event_overrides=None):
    # Fixed budget: last close per bucket and summed volume; markers keep their exact timestamps.
    bars = list(bars)
    step = max(1, (len(bars) + 1399) // 1400)
    points, volumes = [], []
    for index in range(0, len(bars), step):
        group = bars[index:index + step]
        bar = group[-1]
        if index and bar.second - bars[index - 1].second > 300:
            points.append([bars[index - 1].second * 1000 + 1, None])
        points.append([bar.second * 1000, bar.close])
        volumes.append([bar.second * 1000, sum(b.volume for b in group)])
    options = {
        "backgroundColor": "transparent", "animation": False,
        "textStyle": {"fontFamily": "Segoe UI, sans-serif", "color": "#a0aabb"},
        "grid": [{"left": 52, "right": 18, "top": 16, "bottom": 82},
                 {"left": 52, "right": 18, "bottom": 40, "height": 28}],
        "tooltip": {"trigger": "axis", "backgroundColor": "#19212e", "borderColor": "#354051",
                    "textStyle": {"color": "#f3f6fa"},
                    ":formatter": """params => {const p=params.filter(p=>p.value);if(!p.length)return '';
                      const d=new Date(p[0].value[0]).toLocaleTimeString('ru-RU',{timeZone:'Europe/Moscow'});
                      return d+' МСК<br>'+p.map(x=>x.marker+x.seriesName+': '+
                      Number(x.value[1]).toLocaleString('ru-RU',{maximumFractionDigits:4})).join('<br>')}"""},
        "axisPointer": {"link": [{"xAxisIndex": "all"}]},
        "xAxis": [{"type": "time", "gridIndex": i, "axisLine": {"lineStyle": {"color": "#29313e"}},
                   "axisLabel": {"show": i == 1, "hideOverlap": True, "fontSize": 9,
                                 ":formatter": "v => new Date(v).toLocaleTimeString('ru-RU',"
                                               "{timeZone:'Europe/Moscow',hour:'2-digit',minute:'2-digit'})"},
                   "splitLine": {"show": False}} for i in (0, 1)],
        "yAxis": [{"type": "value", "scale": True, "gridIndex": 0, "splitNumber": 3,
                   "splitLine": {"lineStyle": {"color": "#202733", "type": "dashed"}},
                   "axisLabel": {"color": "#8b97aa", "fontSize": 10}},
                  {"type": "value", "gridIndex": 1, "splitNumber": 2,
                   "axisLabel": {"color": "#6e7b8e", "fontSize": 9}, "splitLine": {"show": False}}],
        "dataZoom": [{"type": "inside", "xAxisIndex": [0, 1], "filterMode": "none"},
                     {"type": "slider", "xAxisIndex": [0, 1], "height": 12, "bottom": 7,
                      "borderColor": "#26303c", "fillerColor": "rgba(182,239,102,.10)",
                      "handleStyle": {"color": "#90b858"}, "textStyle": {"color": "#8b97aa"}}],
        "series": [{"id": "price", "name": "Цена", "type": "line", "data": points,
                    "showSymbol": len(bars) == 1, "symbolSize": 4, "connectNulls": True,
                    "lineStyle": {"width": 1.7, "color": "#b6ef66"},
                    "itemStyle": {"color": "#b6ef66"},
                    "areaStyle": {"color": {"type": "linear", "x": 0, "y": 0, "x2": 0, "y2": 1,
                                            "colorStops": [{"offset": 0, "color": "rgba(182,239,102,.14)"},
                                                           {"offset": 1, "color": "rgba(182,239,102,0)"}]}}},
                   {"id": "volume-bars", "name": "Объём, лот.", "type": "bar", "data": volumes,
                    "xAxisIndex": 1, "yAxisIndex": 1, "itemStyle": {"color": "#344438"},
                    "barMaxWidth": 5},
                   *[{"id": kind, "name": title, "type": "scatter", "symbol": "diamond", "symbolSize": 12,
                      "itemStyle": {"color": COLORS[kind], "borderColor": "#111722", "borderWidth": 2},
                      "z": 10, "data": [{"value": [e.ts_ms, e.price], "event_id": e.id}
                                        for e in events if e.kind == kind and e.price > 0]} for kind, title in TITLES.items()]]}


    if theme == "light":
        replacements = {"#a0aabb": "#52647b", "#19212e": "#ffffff", "#354051": "#cad5e2",
                        "#f3f6fa": "#172b42", "#29313e": "#c9d5e3", "#202733": "#dfe6ee",
                        "#8b97aa": "#536880", "#6e7b8e": "#62778d", "#26303c": "#d5deea",
                        "#90b858": "#527e30", "#344438": "#c1d8b9", "#111722": "#ffffff",
                        "rgba(182,239,102,.14)": "rgba(55,120,35,.12)", "rgba(182,239,102,0)": "rgba(55,120,35,0)",
                        "rgba(182,239,102,.10)": "rgba(55,120,35,.08)", **dict(zip(COLORS.values(), LIGHT_COLORS.values()))}
        def convert(value):
            if isinstance(value, dict):
                return {k: convert(v) for k, v in value.items()}
            if isinstance(value, list):
                return [convert(v) for v in value]
            return replacements.get(value, value) if isinstance(value, str) else value
        options = convert(options)
    if colors:
        options["textStyle"]["color"] = colors["muted"]
        options["tooltip"].update(backgroundColor=colors["panel"], borderColor=colors["edge"])
        options["tooltip"]["textStyle"]["color"] = colors["text"]
        for axis in options["xAxis"]:
            axis["axisLine"]["lineStyle"]["color"] = colors["edge"]
            axis["axisLabel"]["color"] = colors["muted"]
        for axis in options["yAxis"]:
            axis["axisLabel"]["color"] = colors["muted"]
            axis["splitLine"]["lineStyle"] = {"color": colors["edge"], "type": "dashed"}
        options["series"][0]["lineStyle"]["color"] = colors["accent"]
        options["series"][0]["itemStyle"]["color"] = colors["accent"]
        options["series"][0]["areaStyle"]["color"]["colorStops"] = [
            {"offset": 0, "color": colors["accent"] + "24"}, {"offset": 1, "color": colors["accent"] + "00"}]
        options["series"][1]["itemStyle"]["color"] = colors["selected"]
    if event_overrides:
        for series in options["series"][2:]:
            series["itemStyle"]["color"] = event_overrides[series["id"]]
    return options


def style_options(theme, colors=None):
    options = chart_options([], [], theme, colors)
    options.pop("series")
    options.pop("dataZoom")  # Keep the user's zoom when changing theme.
    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if not k.startswith(":")}
        if isinstance(value, list):
            return [clean(v) for v in value]
        return value
    return clean(options)

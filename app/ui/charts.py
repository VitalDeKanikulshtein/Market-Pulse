from app.models import TITLES

COLORS = {"volume": "#b6ef66", "frequency": "#6ca8ff", "momentum": "#c6a3ff",
          "imbalance": "#ffba74", "liquidity": "#ff8398"}


def chart_options(bars, events):
    # Fixed budget: last close per bucket and summed volume; markers keep their exact timestamps.
    bars = list(bars)
    step = max(1, (len(bars) + 1399) // 1400)
    points, volumes = [], []
    for index in range(0, len(bars), step):
        group = bars[index:index + step]
        bar = group[-1]
        points.append([bar.second * 1000, bar.close])
        volumes.append([bar.second * 1000, sum(b.volume for b in group)])
    return {
        "backgroundColor": "transparent", "animation": False,
        "textStyle": {"fontFamily": "Segoe UI, sans-serif", "color": "#a0aabb"},
        "grid": [{"left": 62, "right": 25, "top": 25, "height": "61%"},
                 {"left": 62, "right": 25, "top": "73%", "height": "13%"}],
        "tooltip": {"trigger": "axis", "backgroundColor": "#19212e", "borderColor": "#354051",
                    "textStyle": {"color": "#f3f6fa"},
                    ":formatter": """params => {const p=params.filter(p=>p.value);if(!p.length)return '';
                      const d=new Date(p[0].value[0]).toLocaleTimeString('ru-RU',{timeZone:'Europe/Moscow'});
                      return d+' МСК<br>'+p.map(x=>x.marker+x.seriesName+': '+
                      Number(x.value[1]).toLocaleString('ru-RU',{maximumFractionDigits:4})).join('<br>')}"""},
        "axisPointer": {"link": [{"xAxisIndex": "all"}]},
        "xAxis": [{"type": "time", "gridIndex": i, "axisLine": {"lineStyle": {"color": "#29313e"}},
                   "axisLabel": {"show": i == 1, "hideOverlap": True,
                                 ":formatter": "v => new Date(v).toLocaleTimeString('ru-RU',"
                                               "{timeZone:'Europe/Moscow',hour:'2-digit',minute:'2-digit'})"},
                   "splitLine": {"show": False}} for i in (0, 1)],
        "yAxis": [{"type": "value", "scale": True, "gridIndex": 0,
                   "splitLine": {"lineStyle": {"color": "#202733", "type": "dashed"}},
                   "axisLabel": {"color": "#8b97aa"}},
                  {"type": "value", "gridIndex": 1, "splitNumber": 2,
                   "axisLabel": {"color": "#6e7b8e"}, "splitLine": {"show": False}}],
        "dataZoom": [{"type": "inside", "xAxisIndex": [0, 1], "filterMode": "none"},
                     {"type": "slider", "xAxisIndex": [0, 1], "height": 16, "bottom": 8,
                      "borderColor": "#26303c", "fillerColor": "rgba(182,239,102,.10)",
                      "handleStyle": {"color": "#90b858"}, "textStyle": {"color": "#8b97aa"}}],
        "series": [{"id": "price", "name": "Цена", "type": "line", "data": points,
                    "showSymbol": False, "lineStyle": {"width": 1.7, "color": "#b6ef66"},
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
                                        for e in events if e.kind == kind]} for kind, title in TITLES.items()]]}


"""Validated colour preferences used by CSS and ECharts."""
import re

from app.ui.charts import COLORS, LIGHT_COLORS

PRESETS = {
    "dark": ("Тёмная", "dark", "#0c1017", "#121923", "#e2e9f2", "#b6ef66"),
    "light": ("Светлая", "light", "#edf2f7", "#ffffff", "#193047", "#397e27"),
    "midnight": ("Полночь", "dark", "#080e1f", "#101b32", "#dfeaff", "#91a5ff"),
    "graphite": ("Графит", "dark", "#17191c", "#24262c", "#e4e6eb", "#ddb867"),
    "ocean": ("Океан", "dark", "#071c29", "#102b3d", "#deeff8", "#52d7ee"),
    "forest": ("Лес", "dark", "#0b1c17", "#142c23", "#dcefe4", "#80d6a0"),
    "sand": ("Песок", "light", "#f5eddf", "#fffaf1", "#453a2c", "#9a622b"),
}
CUSTOM_DEFAULT = {"background": "#101820", "panel": "#182633", "text": "#e2edf6", "accent": "#69d9ba"}


def color(value, fallback):
    return value.lower() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else fallback


def mix(a, b, fraction):
    values = [round(int(a[i:i + 2], 16) * (1 - fraction) + int(b[i:i + 2], 16) * fraction) for i in (1, 3, 5)]
    return "#" + "".join(f"{v:02x}" for v in values)


def foreground(background):
    rgb = [int(background[i:i+2], 16) for i in (1, 3, 5)]
    return "#12202d" if sum(v*w for v, w in zip(rgb, (.2126, .7152, .0722))) > 150 else "#ffffff"


def palette(preset, custom=None, custom_mode="dark"):
    if preset == "custom":
        custom = custom if isinstance(custom, dict) else {}
        data = {k: color(custom.get(k), default) for k, default in CUSTOM_DEFAULT.items()}
        mode = "light" if custom_mode == "light" else "dark"
    else:
        _, mode, bg, panel, text, accent = PRESETS.get(preset, PRESETS["dark"])
        data = dict(background=bg, panel=panel, text=text, accent=accent)
    bg, panel, text, accent = (data[k] for k in ("background", "panel", "text", "accent"))
    return {**data, "mode": mode, "muted": mix(bg, text, .66), "edge": mix(panel, text, .20),
            "header": mix(panel, text, .06), "alternate": mix(panel, text, .03), "selected": mix(panel, accent, .16)}


def events(mode, overrides):
    defaults = LIGHT_COLORS if mode == "light" else COLORS
    overrides = overrides if isinstance(overrides, dict) else {}
    return {kind: color(overrides.get(kind), default) for kind, default in defaults.items()}

"""Per-browser theme preferences; no account or market state is stored here."""
import json

from nicegui import ui

from app.ui.palettes import CUSTOM_DEFAULT, PRESETS, color, events, foreground, palette


class Appearance:
    def __init__(self):
        self.theme = "dark"
        self.preset = "dark"
        self.custom = dict(CUSTOM_DEFAULT)
        self.custom_mode = "dark"
        self.event_overrides = {}
        self.density = "normal"
        self.dark_mode = ui.dark_mode(True)

    async def apply(self, theme, density, workspace, persist=True):
        self.preset = theme if theme in (*PRESETS, "custom") else "dark"
        colors = palette(self.preset, self.custom, self.custom_mode)
        self.theme = colors["mode"]
        self.density = density if density in ("normal", "compact") else "normal"
        self.dark_mode.value = self.theme == "dark"
        ui.colors(primary=colors["accent"],
                  secondary="#6ca8ff", positive="#55a63b", dark="#121923")
        values = {"theme": self.theme, "preset": self.preset, "density": self.density,
                  "custom": self.custom, "custom_mode": self.custom_mode, "event_colors": self.event_overrides}
        variables = {"--bg": colors["background"], "--surface": colors["background"], "--panel": colors["panel"],
                     "--text": colors["text"], "--muted": colors["muted"], "--edge": colors["edge"],
                     "--lime": colors["accent"], "--header": colors["header"], "--alternate": colors["alternate"],
                     "--selected": colors["selected"], "--on-accent": foreground(colors["accent"])}
        attrs = {"theme": self.theme, "preset": self.preset, "density": self.density}
        script = f"Object.assign(document.documentElement.dataset,{json.dumps(attrs)});"
        script += f"Object.entries({json.dumps(variables)}).forEach(([k,v])=>document.documentElement.style.setProperty(k,v));"
        if persist:
            script += f"localStorage.setItem('marketpulse.appearance.v1',JSON.stringify({json.dumps(values)}));"
        await ui.run_javascript(script + "true", timeout=10)
        await workspace.set_theme(self.theme, colors, events(self.theme, self.event_overrides))

    async def restore(self, workspace):
        saved = await ui.run_javascript("MarketWorkspace.read('marketpulse.appearance.v1',{})", timeout=10)
        saved = saved if isinstance(saved, dict) else {}
        custom = saved.get("custom", {})
        custom = custom if isinstance(custom, dict) else {}
        self.custom = {k: color(custom.get(k), v) for k, v in CUSTOM_DEFAULT.items()}
        self.custom_mode = "light" if saved.get("custom_mode") == "light" else "dark"
        overrides = saved.get("event_colors", {})
        self.event_overrides = {k: v for k, v in events(saved.get("theme"), overrides).items() if isinstance(overrides, dict) and k in overrides}
        await self.apply(saved.get("preset", saved.get("theme", "dark")), saved.get("density", "normal"), workspace, persist=False)

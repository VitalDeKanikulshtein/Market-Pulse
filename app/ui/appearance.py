"""Per-browser theme preferences; no account or market state is stored here."""
import json

from nicegui import ui


class Appearance:
    def __init__(self):
        self.theme = "dark"
        self.density = "normal"
        self.dark_mode = ui.dark_mode(True)

    async def apply(self, theme, density, workspace, persist=True):
        self.theme = theme if theme in ("dark", "light") else "dark"
        self.density = density if density in ("normal", "compact") else "normal"
        self.dark_mode.value = self.theme == "dark"
        ui.colors(primary="#b6ef66" if self.theme == "dark" else "#367728",
                  secondary="#6ca8ff", positive="#55a63b", dark="#121923")
        values = {"theme": self.theme, "density": self.density}
        script = f"Object.assign(document.documentElement.dataset,{json.dumps(values)});"
        if persist:
            script += f"localStorage.setItem('marketpulse.appearance.v1',JSON.stringify({json.dumps(values)}));"
        await ui.run_javascript(script + "true", timeout=10)
        await workspace.set_theme(self.theme)

    async def restore(self, workspace):
        saved = await ui.run_javascript("MarketWorkspace.read('marketpulse.appearance.v1',{})", timeout=10)
        saved = saved if isinstance(saved, dict) else {}
        await self.apply(saved.get("theme", "dark"), saved.get("density", "normal"), workspace, persist=False)

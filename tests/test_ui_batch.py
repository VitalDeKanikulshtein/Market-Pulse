from types import SimpleNamespace

from app.ui.workspace import TerminalWorkspace


def test_open_every_selected_chart_even_when_other_chart_already_exists():
    workspace = TerminalWorkspace.__new__(TerminalWorkspace)
    workspace.specs = [{"id": "old", "type": "chart", "security": "GAZP@TQBR"},
                       {"id": "feed", "type": "feed", "security": ""}]
    workspace.service = SimpleNamespace(tracked_services=lambda: {"BANE@TQBR": None, "GAZP@TQBR": None})
    workspace.ensure_chart_specs()
    workspace.ensure_chart_specs()
    assert [p["security"] for p in workspace.specs if p["type"] == "chart"] == ["GAZP@TQBR", "BANE@TQBR"]
    assert len(workspace.specs) == 3

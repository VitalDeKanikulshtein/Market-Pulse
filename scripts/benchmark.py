import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.analytics import AnalyticsEngine  # noqa: E402
from app.models import Trade  # noqa: E402
from app.replay.demo import generate_demo  # noqa: E402

source = generate_demo()
# Replicate each actual timestamp 20 times: ~190k trades, without accelerating event-time windows.
engine = AnalyticsEngine(source[0].security_id)
started = time.perf_counter()
for trade in source:
    for _ in range(20):
        engine.ingest(trade)
elapsed = time.perf_counter() - started
print(json.dumps({"trades": len(source) * 20, "seconds": round(elapsed, 3),
                  "trades_per_second": round(len(source) * 20 / elapsed),
                  "bars_in_memory": len(engine.bars), "events_in_memory": len(engine.events)}, indent=2))


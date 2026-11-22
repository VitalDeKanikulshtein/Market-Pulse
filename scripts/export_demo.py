import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.replay.demo import generate_demo  # noqa: E402

parser = argparse.ArgumentParser(description="Экспорт явно синтетических сделок в JSONL")
parser.add_argument("--output", type=Path, default=Path("demo_data/synthetic-sber.jsonl"))
args = parser.parse_args()
args.output.parent.mkdir(parents=True, exist_ok=True)
with args.output.open("w", encoding="utf8") as stream:
    for trade in generate_demo():
        stream.write(json.dumps({"source": "synthetic", **trade.to_dict()}, ensure_ascii=False) + "\n")
print(args.output)


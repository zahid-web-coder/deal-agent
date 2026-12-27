"""Writes the results table in README.md from the files in results/, so no number is typed by hand."""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def percent(value: float) -> str:
    return f"{value:.0%}"


def main() -> int:
    files = [json.loads(path.read_text()) for path in sorted((ROOT / "results").glob("*.json"))]
    lines = ["| Model | Tools | Prompt | Tasks | Passed | Likely range | Wrong prices shown | Steps | Typical time | Cost per pass |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for f in files:
        s = f["summary"]
        low, high = s["likely_range"]
        cost = s["cost_per_pass_usd"]
        lines.append(f"| {f['model']} | {f['toolset']} | {f['prompt']} | {f['split']} | {s['passed']}/{s['of']} ({percent(s['rate'])}) | "
                     f"{percent(low)}–{percent(high)} | {s['problems'].get('price is not real', 0)} | {s['steps_mean']} | "
                     f"{s['seconds_p50']:.1f} s | {'free, local' if cost == 0 else 'unknown' if cost is None else f'${cost:.4f}'} |")
        if s["no_result"]:
            lines[-1] = lines[-1].replace(f["split"], f"{f['split']} ({s['no_result']} had no result)", 1)
    readme = ROOT / "README.md"
    text = readme.read_text()
    new = re.sub(r"(<!-- results -->\n).*?(<!-- /results -->)", lambda m: m[1] + "\n".join(lines) + "\n" + m[2], text, flags=re.DOTALL)
    if "--check" in sys.argv:
        print("README matches the result files" if new == text else "README is out of date: run scripts/results_table.py")
        return new != text
    readme.write_text(new)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())

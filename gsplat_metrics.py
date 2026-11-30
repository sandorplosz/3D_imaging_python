#!/usr/bin/env python3
"""
Tabulate gsplat metrics JSON files (e.g. results/<run>/stats/val_step6999.json)
into a table: rows = steps (ascending), columns = metrics.

Usage:
    python gsplat_metrics_table.py results/lab_run/stats
    python gsplat_metrics_table.py results/lab_run/stats --prefix train
    python gsplat_metrics_table.py results/lab_run/stats --csv metrics.csv
    python gsplat_metrics_table.py results/lab_run/stats --markdown

No third-party dependencies (standard library only).
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

# Metrics where lower is better (used for the "best" row); everything else is higher-is-better.
LOWER_IS_BETTER = {"lpips", "ellipse_time", "mem", "time", "loss"}
# Metrics with no "better" direction; excluded from the best-step summary.
NEUTRAL = {"num_gs", "step"}


def find_files(folder: Path, prefix: str):
    """Return [(step, path)] for files like <prefix>_step<N>[_anything].json, sorted by step."""
    pattern = re.compile(rf"^{re.escape(prefix)}_step(\d+).*\.json$")
    found = []
    for p in folder.iterdir():
        m = pattern.match(p.name)
        if m and p.is_file():
            found.append((int(m.group(1)), p))
    return sorted(found, key=lambda x: x[0])


def flatten(d, parent=""):
    """Flatten nested dicts: {"a": {"b": 1}} -> {"a.b": 1}."""
    out = {}
    for k, v in d.items():
        key = f"{parent}.{k}" if parent else k
        if isinstance(v, dict):
            out.update(flatten(v, key))
        else:
            out[key] = v
    return out


def fmt(v, precision):
    if v is None:
        return "-"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:.{precision}f}"
    return str(v)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path, help="Folder containing the *_step*.json files (gsplat: <result_dir>/stats)")
    ap.add_argument("--prefix", default="val", help="File prefix: 'val' (default) or 'train'")
    ap.add_argument("--precision", type=int, default=4, help="Decimal places for floats (default 4)")
    ap.add_argument("--csv", type=Path, help="Also write the table to this CSV file")
    ap.add_argument("--markdown", action="store_true", help="Print as a Markdown table")
    ap.add_argument("--no-best", action="store_true", help="Don't print the best-step summary")
    args = ap.parse_args()

    if not args.folder.is_dir():
        sys.exit(f"Not a directory: {args.folder}")

    files = find_files(args.folder, args.prefix)
    if not files:
        sys.exit(f"No '{args.prefix}_step*.json' files found in {args.folder}")

    rows, metrics = [], []  # metrics keeps first-seen column order
    for step, path in files:
        try:
            data = flatten(json.loads(path.read_text()))
        except (json.JSONDecodeError, OSError) as e:
            print(f"Warning: skipping {path.name}: {e}", file=sys.stderr)
            continue
        for k in data:
            if k not in metrics:
                metrics.append(k)
        rows.append((step, data))

    header = ["step"] + metrics
    table = [[str(step)] + [fmt(d.get(m), args.precision) for m in metrics] for step, d in rows]

    # Print
    if args.markdown:
        print("| " + " | ".join(header) + " |")
        print("|" + "|".join(["---:"] * len(header)) + "|")
        for r in table:
            print("| " + " | ".join(r) + " |")
    else:
        widths = [max(len(h), *(len(r[i]) for r in table)) for i, h in enumerate(header)]
        line = "  ".join(h.rjust(w) for h, w in zip(header, widths))
        print(line)
        print("-" * len(line))
        for r in table:
            print("  ".join(c.rjust(w) for c, w in zip(r, widths)))

    # Best step per numeric metric
    if not args.no_best and len(rows) > 1:
        print("\nBest step per metric:")
        for m in metrics:
            if m.lower() in NEUTRAL:
                continue
            vals = [(s, d[m]) for s, d in rows
                    if isinstance(d.get(m), (int, float)) and not isinstance(d.get(m), bool)]
            if not vals:
                continue
            lower = any(tag in m.lower() for tag in LOWER_IS_BETTER)
            s, v = (min if lower else max)(vals, key=lambda x: x[1])
            print(f"  {m:<20} {fmt(v, args.precision):>12}  @ step {s}  ({'lower' if lower else 'higher'} is better)")

    # CSV (raw values, full precision)
    if args.csv:
        with args.csv.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            for step, d in rows:
                w.writerow([step] + [d.get(m, "") for m in metrics])
        print(f"\nWrote {args.csv}")


if __name__ == "__main__":
    main()
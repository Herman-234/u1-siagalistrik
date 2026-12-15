"""CLI: python3 -m siagalistrik analyze <file.gcode> [options]"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .core import EnergyConfig, parse_gcode, analyze, render_markdown


def _parse_dt(value: str) -> datetime:
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%H:%M"):
        try:
            dt = datetime.strptime(value, fmt)
            if fmt == "%H:%M":
                now = datetime.now()
                dt = now.replace(hour=dt.hour, minute=dt.minute, second=0, microsecond=0)
            return dt
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(
        f"Bad datetime {value!r}; use YYYY-MM-DDTHH:MM or HH:MM")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="siagalistrik",
        description="U1 SiagaListrik / OutageGuard — outage-aware print planner "
                    "(prototype, unvalidated on physical U1).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="Analyze a G-code file")
    a.add_argument("gcode")
    a.add_argument("--config", help="JSON energy config (see examples/config.example.json)")
    a.add_argument("--base-w", type=float)
    a.add_argument("--bed-max-w", type=float)
    a.add_argument("--nozzle-max-w", type=float)
    a.add_argument("--toolchange-s", type=float)
    a.add_argument("--ups-wh", type=float, help="UPS nameplate capacity (Wh)")
    a.add_argument("--ups-efficiency", type=float, default=0.85)
    a.add_argument("--ups-usable-fraction", type=float, default=1.0,
                   help="Usable depth-of-discharge fraction, e.g. 0.8")
    a.add_argument("--print-start", type=_parse_dt, help="YYYY-MM-DDTHH:MM or HH:MM")
    a.add_argument("--outage-start", type=_parse_dt, help="YYYY-MM-DDTHH:MM or HH:MM")
    a.add_argument("--outage-in-min", type=float,
                   help="Alternative: outage starts N minutes after print start")
    a.add_argument("--outage-duration-min", type=float)
    a.add_argument("--time-source", choices=["auto", "slicer", "motion"], default="auto")
    a.add_argument("--lang", choices=["id", "en", "both"], default="both")
    a.add_argument("--json", dest="json_out", help="Write JSON report here (default: stdout if no --md)")
    a.add_argument("--md", dest="md_out", help="Write Markdown report here")
    args = ap.parse_args(argv)

    cfg = EnergyConfig.from_json_file(args.config) if args.config else EnergyConfig()
    for attr, val in [("base_w", args.base_w), ("bed_max_w", args.bed_max_w),
                      ("nozzle_max_w", args.nozzle_max_w),
                      ("toolchange_s", args.toolchange_s)]:
        if val is not None:
            setattr(cfg, attr, val)

    text = Path(args.gcode).read_text(encoding="utf-8", errors="replace")
    result = analyze(
        parse_gcode(text, cfg), cfg,
        ups_wh=args.ups_wh, ups_efficiency=args.ups_efficiency,
        ups_usable_fraction=args.ups_usable_fraction,
        print_start=args.print_start, outage_start=args.outage_start,
        outage_duration_min=args.outage_duration_min,
        outage_in_min=args.outage_in_min, time_source=args.time_source)

    md = render_markdown(result, lang=args.lang)
    if args.md_out:
        Path(args.md_out).write_text(md, encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    if not args.md_out and not args.json_out:
        print(md)
    else:
        r = result["recommendation"]
        print(f"duration={result['time']['total_hms']} "
              f"energy={result['energy']['total_wh']:.1f}Wh "
              f"avg={result['energy']['avg_power_w']:.0f}W "
              f"recommendation={r['code']}"
              + (f" pause_before_layer={r['pause_before_layer']}"
                 if r.get("pause_before_layer") is not None else ""))
        if args.json_out:
            print(f"json -> {args.json_out}")
        if args.md_out:
            print(f"md   -> {args.md_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

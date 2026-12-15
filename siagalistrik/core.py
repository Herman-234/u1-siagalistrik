"""U1 SiagaListrik / OutageGuard core.

Outage-aware print planner for Snapmaker U1-style multi-tool G-code
(Snapmaker Orca / OrcaSlicer flavour). Pure Python standard library.

IMPORTANT HONESTY NOTE
---------------------
This is a *prototype model*, not a measurement. It has NOT been validated
on a physical Snapmaker U1. Every wattage / duty / heat-rate default below
is a clearly-labelled placeholder that the user must calibrate with a plug
power meter on their own machine before trusting any number for a real
decision. See README.md ("Validation plan").
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from pathlib import Path

# --------------------------------------------------------------------------
# Configuration (all values are configurable; defaults are PLACEHOLDERS)
# --------------------------------------------------------------------------

@dataclass
class EnergyConfig:
    """Configurable energy model. Defaults are placeholders, NOT U1 specs."""

    base_w: float = 25.0               # electronics, fans, motors, lights (W)
    bed_max_w: float = 350.0           # heated-bed element max power (W)
    nozzle_max_w: float = 60.0         # per-nozzle heater max power (W)
    ambient_c: float = 25.0            # room temperature (degC)
    bed_ref_c: float = 100.0           # bed temp at which duty reaches 1.0
    nozzle_ref_c: float = 250.0        # nozzle temp at which duty reaches 1.0
    inactive_nozzle_duty_factor: float = 0.35  # standby tool vs active tool
    accel_fudge: float = 1.15          # motion time multiplier (accel/jerk)
    toolchange_s: float = 5.0          # extra s per T0-T3 change (0 to disable;
                                       # may double-count slicer toolchange moves)
    nozzle_heat_c_per_min: float = 180.0   # for M109 wait estimate
    bed_heat_c_per_min: float = 20.0       # for M190 wait estimate
    pause_nozzle_c: float = 150.0      # nozzle standby temp while paused
    pause_keep_bed: bool = True        # keep bed at target while paused

    @classmethod
    def from_json_file(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown config keys: {sorted(unknown)}")
        return cls(**data)

    def duty(self, target_c: float, ref_c: float) -> float:
        """Linear duty-cycle model: 0 at ambient, 1.0 at ref temp."""
        if target_c <= self.ambient_c:
            return 0.0
        return max(0.0, min(1.0, (target_c - self.ambient_c) / (ref_c - self.ambient_c)))

    def power_w(self, bed_target_c, nozzle_targets_c, active_tool,
                heating_bed=False, heating_nozzle=False) -> float:
        p = self.base_w
        if heating_bed and bed_target_c > self.ambient_c:
            p += self.bed_max_w
        else:
            p += self.bed_max_w * self.duty(bed_target_c, self.bed_ref_c)
        for i, t in enumerate(nozzle_targets_c):
            if t <= self.ambient_c:
                continue
            if heating_nozzle and i == active_tool:
                p += self.nozzle_max_w
            else:
                d = self.duty(t, self.nozzle_ref_c)
                if i != active_tool:
                    d *= self.inactive_nozzle_duty_factor
                p += self.nozzle_max_w * d
        return p

    def pause_power_w(self, bed_target_c) -> float:
        bed = bed_target_c if self.pause_keep_bed else 0.0
        return self.power_w(bed, [self.pause_nozzle_c], 0)


# --------------------------------------------------------------------------
# G-code parsing
# --------------------------------------------------------------------------

@dataclass
class Segment:
    layer: int
    kind: str                 # move | dwell | heat_wait | toolchange
    duration_s: float         # raw (pre time-scale) duration
    bed_target_c: float
    nozzle_targets_c: tuple
    active_tool: int
    heating_bed: bool = False
    heating_nozzle: bool = False
    start_s: float = 0.0      # filled after scaling
    scaled_duration_s: float = 0.0
    power_w: float = 0.0
    energy_wh: float = 0.0


@dataclass
class ParsedPrint:
    segments: list = field(default_factory=list)
    slicer_time_s: float | None = None
    slicer_time_source: str | None = None
    total_layers_comment: int | None = None
    tools_used: set = field(default_factory=set)
    toolchanges: int = 0
    max_bed_c: float = 0.0
    max_nozzle_c: float = 0.0
    layer_z: dict = field(default_factory=dict)
    filament_mm: float = 0.0
    warnings: list = field(default_factory=list)


_TIME_RE = re.compile(
    r"(?:estimated printing time[^=]*=\s*|TIME:\s*)"
    r"(?:(\d+)\s*d\s*)?(?:(\d+)\s*h\s*)?(?:(\d+)\s*m\s*)?(?:(\d+(?:\.\d+)?)\s*s)?",
    re.IGNORECASE)
_PARAM_RE = re.compile(r"([A-Za-z])(-?\d+(?:\.\d+)?)")


def _parse_time_comment(line: str):
    m = _TIME_RE.search(line)
    if not m or not any(m.groups()):
        return None
    d, h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    total = d * 86400 + h * 3600 + mi * 60 + s
    return total if total > 0 else None


def parse_gcode(text: str, cfg: EnergyConfig) -> ParsedPrint:
    """Parse Orca-family G-code into timed segments.

    Handles: ;LAYER: / ;LAYER_CHANGE / ;Z: markers, T0-T3 toolchanges,
    M104/M109 (nozzle, optional T param), M140/M190 (bed), G0/G1/G2/G3
    motion with F feedrate, G4 dwell, G90/G91 + M82/M83 modes, G92,
    and slicer time-estimate comments.
    """
    out = ParsedPrint()
    pos = {"X": 0.0, "Y": 0.0, "Z": 0.0, "E": 0.0}
    feed_mm_min = 1500.0
    absolute_xyz, absolute_e = True, True
    bed_target = 0.0
    nozzle_targets = [0.0, 0.0, 0.0, 0.0]   # T0..T3
    active_tool = 0
    layer = 0
    seen_layer_marker = False
    last_extrude_z = None

    def add(kind, duration, **kw):
        if duration <= 0:
            return
        out.segments.append(Segment(
            layer=layer, kind=kind, duration_s=duration,
            bed_target_c=bed_target, nozzle_targets_c=tuple(nozzle_targets),
            active_tool=active_tool, **kw))

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        comment = ""
        if ";" in line:
            code, comment = line.split(";", 1)
            code, comment = code.strip(), comment.strip()
        else:
            code = line

        # --- comments -----------------------------------------------------
        if comment:
            up = comment.upper()
            if out.slicer_time_s is None and (
                    "ESTIMATED PRINTING TIME" in up or up.startswith("TIME:")):
                t = _parse_time_comment(comment)
                if t:
                    out.slicer_time_s, out.slicer_time_source = t, comment
            m = re.search(r"total layer number:\s*(\d+)", comment, re.I)
            if m:
                out.total_layers_comment = int(m.group(1))
            m = re.match(r"LAYER:\s*(-?\d+)", comment, re.I)
            if m:
                layer = int(m.group(1))
                seen_layer_marker = True
                continue
            if up.startswith("LAYER_CHANGE"):
                if seen_layer_marker:
                    layer += 1
                seen_layer_marker = True
                continue
            m = re.match(r"Z:\s*(-?\d+(?:\.\d+)?)", comment, re.I)
            if m:
                out.layer_z[layer] = float(m.group(1))
                continue
        if not code:
            continue

        # --- toolchange T0..T3 --------------------------------------------
        m = re.fullmatch(r"T(\d+)", code, re.I)
        if m:
            new_tool = int(m.group(1))
            if new_tool > 3:
                out.warnings.append(f"Tool T{new_tool} outside T0-T3; tracked anyway.")
                while len(nozzle_targets) <= new_tool:
                    nozzle_targets.append(0.0)
            changed = new_tool != active_tool or out.toolchanges == 0
            if changed:
                out.toolchanges += 1
            active_tool = new_tool
            out.tools_used.add(new_tool)
            if changed:
                add("toolchange", cfg.toolchange_s)
            continue

        parts = code.split()
        cmd = parts[0].upper()
        params = {k.upper(): float(v) for k, v in _PARAM_RE.findall(code[len(parts[0]):])}

        if cmd in ("G0", "G1", "G2", "G3"):
            if "F" in params and params["F"] > 0:
                feed_mm_min = params["F"]
            delta = {}
            for axis in "XYZ":
                if axis in params:
                    delta[axis] = (params[axis] - pos[axis]) if absolute_xyz else params[axis]
                else:
                    delta[axis] = 0.0
            e_delta = 0.0
            if "E" in params:
                e_delta = (params["E"] - pos["E"]) if absolute_e else params["E"]
            dist = math.sqrt(delta["X"] ** 2 + delta["Y"] ** 2 + delta["Z"] ** 2)
            if dist == 0 and e_delta != 0:      # retract / prime in place
                dist = abs(e_delta)
            # crude layer inference when slicer emitted no layer markers
            if not seen_layer_marker and e_delta > 0 and delta["Z"] == 0:
                z = pos["Z"]
                if last_extrude_z is None:
                    last_extrude_z = z
                elif z - last_extrude_z > 0.05:
                    layer += 1
                    last_extrude_z = z
            for axis in "XYZ":
                pos[axis] += delta[axis]
            if "E" in params:
                pos["E"] = params["E"] if absolute_e else pos["E"] + params["E"]
            if e_delta > 0:
                out.filament_mm += e_delta
            if dist > 0 and feed_mm_min > 0:
                add("move", dist / (feed_mm_min / 60.0) * cfg.accel_fudge)
        elif cmd == "G4":                        # dwell: P ms / S s
            add("dwell", params.get("S", params.get("P", 0.0) / 1000.0))
        elif cmd == "G90":
            absolute_xyz = True
        elif cmd == "G91":
            absolute_xyz = False
        elif cmd == "M82":
            absolute_e = True
        elif cmd == "M83":
            absolute_e = False
        elif cmd == "G92":
            for axis in "XYZE":
                if axis in params:
                    pos[axis] = params[axis]
        elif cmd in ("M104", "M109"):            # nozzle set / set+wait
            tool = int(params.get("T", active_tool))
            while len(nozzle_targets) <= tool:
                nozzle_targets.append(0.0)
            if "S" in params:
                old = nozzle_targets[tool]
                nozzle_targets[tool] = params["S"]
                out.max_nozzle_c = max(out.max_nozzle_c, params["S"])
                out.tools_used.add(tool)
                if cmd == "M109" and params["S"] > old:
                    mins = (params["S"] - max(old, cfg.ambient_c)) / cfg.nozzle_heat_c_per_min
                    add("heat_wait", max(mins, 0.0) * 60.0, heating_nozzle=True)
        elif cmd in ("M140", "M190"):            # bed set / set+wait
            if "S" in params:
                old = bed_target
                bed_target = params["S"]
                out.max_bed_c = max(out.max_bed_c, params["S"])
                if cmd == "M190" and params["S"] > old:
                    mins = (params["S"] - max(old, cfg.ambient_c)) / cfg.bed_heat_c_per_min
                    add("heat_wait", max(mins, 0.0) * 60.0, heating_bed=True)
        # everything else (M106 fan, M400, G28, ...) : no modelled duration
    if not out.segments:
        out.warnings.append("No timed segments found; is this slicer G-code?")
    return out


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------

def _fmt_hms(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def analyze(parsed: ParsedPrint, cfg: EnergyConfig, *,
            ups_wh=None, ups_efficiency=0.85, ups_usable_fraction=1.0,
            print_start: datetime | None = None,
            outage_start: datetime | None = None,
            outage_duration_min: float | None = None,
            outage_in_min: float | None = None,
            time_source: str = "auto") -> dict:
    raw_total = sum(s.duration_s for s in parsed.segments)
    scale, used = 1.0, "motion"
    if time_source in ("auto", "slicer") and parsed.slicer_time_s and raw_total > 0:
        scale, used = parsed.slicer_time_s / raw_total, "slicer"
    elif time_source == "slicer" and not parsed.slicer_time_s:
        parsed.warnings.append("time_source=slicer but no slicer estimate found; using motion.")

    t = 0.0
    for s in parsed.segments:
        s.scaled_duration_s = s.duration_s * scale
        s.start_s = t
        t += s.scaled_duration_s
        s.power_w = cfg.power_w(s.bed_target_c, list(s.nozzle_targets_c),
                                s.active_tool, s.heating_bed, s.heating_nozzle)
        s.energy_wh = s.power_w * s.scaled_duration_s / 3600.0
    total_s, total_wh = t, sum(s.energy_wh for s in parsed.segments)
    avg_w = total_wh * 3600.0 / total_s if total_s else 0.0

    # per-layer table + layer-boundary (safe pause) points
    layers: dict[int, dict] = {}
    for s in parsed.segments:
        L = layers.setdefault(s.layer, {"layer": s.layer, "duration_s": 0.0,
                                        "energy_wh": 0.0, "start_s": s.start_s,
                                        "z_mm": parsed.layer_z.get(s.layer)})
        L["duration_s"] += s.scaled_duration_s
        L["energy_wh"] += s.energy_wh
    cum_wh = 0.0
    layer_rows = []
    for idx in sorted(layers):
        L = layers[idx]
        cum_wh += L["energy_wh"]
        layer_rows.append({**L, "cumulative_wh": cum_wh,
                           "remaining_wh_after": total_wh - cum_wh,
                           "avg_power_w": (L["energy_wh"] * 3600 / L["duration_s"]
                                           if L["duration_s"] else 0.0)})
    # a safe pause point = start of a layer (never mid-layer)
    cum_before, pause_points = 0.0, []
    for row in layer_rows:
        pause_points.append({
            "pause_before_layer": row["layer"], "at_offset_s": row["start_s"],
            "at_offset_hms": _fmt_hms(row["start_s"]),
            "cumulative_wh_before": cum_before,
            "remaining_wh": total_wh - cum_before})
        cum_before = row["cumulative_wh"]

    # UPS
    ups = None
    if ups_wh:
        usable = ups_wh * ups_efficiency * ups_usable_fraction
        # when does the UPS run dry if the outage starts at print start?
        acc, exhaust = 0.0, None
        for s in parsed.segments:
            if acc + s.energy_wh >= usable and s.energy_wh > 0:
                frac = (usable - acc) / s.energy_wh
                exhaust = {"offset_s": s.start_s + frac * s.scaled_duration_s,
                           "layer": s.layer}
                exhaust["offset_hms"] = _fmt_hms(exhaust["offset_s"])
                break
            acc += s.energy_wh
        ups = {"nameplate_wh": ups_wh, "efficiency": ups_efficiency,
               "usable_fraction": ups_usable_fraction, "usable_wh": usable,
               "runtime_at_avg_power_h": usable / avg_w if avg_w else None,
               "covers_full_print": usable >= total_wh,
               "exhaustion_if_outage_at_start": exhaust}

    # outage window (offsets relative to print start)
    outage = None
    o_start = o_end = None
    if outage_in_min is not None:
        o_start = outage_in_min * 60.0
    elif outage_start is not None and print_start is not None:
        o_start = (outage_start - print_start).total_seconds()
    if o_start is not None:
        o_end = o_start + (outage_duration_min or 0.0) * 60.0
        def energy_between(a, b):
            e = 0.0
            for s in parsed.segments:
                lo, hi = max(a, s.start_s), min(b, s.start_s + s.scaled_duration_s)
                if hi > lo and s.scaled_duration_s:
                    e += s.energy_wh * (hi - lo) / s.scaled_duration_s
            return e
        bed_at_outage = next((s.bed_target_c for s in parsed.segments
                              if s.start_s + s.scaled_duration_s > o_start),
                             parsed.max_bed_c)
        pause_w = cfg.pause_power_w(bed_at_outage)
        outage = {
            "start_offset_s": o_start, "end_offset_s": o_end,
            "duration_min": outage_duration_min,
            "overlaps_print": o_end > 0 and o_start < total_s,
            "energy_during_outage_wh": energy_between(max(o_start, 0), min(o_end, total_s)),
            "remaining_wh_at_outage_start": total_wh - energy_between(0, max(o_start, 0)),
            "pause_hold_power_w": pause_w,
        }

    # recommendation
    rec = {"code": "NO_OUTAGE_DATA", "pause_before_layer": None}
    if outage and ups:
        usable = ups["usable_wh"]
        if not outage["overlaps_print"]:
            rec["code"] = "NO_OVERLAP"
        elif outage["remaining_wh_at_outage_start"] <= usable:
            rec["code"] = "FINISH_ON_UPS"
        elif outage["energy_during_outage_wh"] <= usable:
            rec["code"] = "RIDE_THROUGH_ON_UPS"
        else:
            # latest layer boundary at/before outage start whose pause-hold
            # for the rest of the outage fits in the UPS
            best = None
            for p in pause_points:
                if p["at_offset_s"] <= o_start:
                    hold_wh = outage["pause_hold_power_w"] * max(o_end - p["at_offset_s"], 0) / 3600
                    if hold_wh <= usable:
                        best = {**p, "pause_hold_wh": hold_wh}
            if best is None:
                # pause during the outage, before the UPS runs dry
                spent = 0.0
                for p in pause_points:
                    if o_start < p["at_offset_s"] < o_end:
                        spent = outage["energy_during_outage_wh"]  # upper bound check below
                        used_before = sum(
                            s.energy_wh * max(0.0, min(p["at_offset_s"],
                                s.start_s + s.scaled_duration_s) - max(o_start, s.start_s))
                            / s.scaled_duration_s
                            for s in parsed.segments if s.scaled_duration_s)
                        hold_wh = outage["pause_hold_power_w"] * (o_end - p["at_offset_s"]) / 3600
                        if used_before + hold_wh <= usable:
                            best = {**p, "pause_hold_wh": hold_wh,
                                    "energy_used_before_pause_wh": used_before}
            if best:
                rec = {"code": "PAUSE_AT_LAYER", "pause_before_layer": best["pause_before_layer"],
                       "pause_point": best}
            else:
                rec["code"] = "DO_NOT_START_OR_DELAY"
    elif outage:
        rec["code"] = "OUTAGE_WITHOUT_UPS_DATA"
    elif ups:
        rec["code"] = "UPS_COVERS_FULL_PRINT" if ups["covers_full_print"] else "UPS_PARTIAL"

    latest_safe_start = None
    if outage_start is not None:
        finish_before = outage_start - timedelta(seconds=total_s)
        latest_safe_start = {
            "finish_before_outage": finish_before.isoformat(timespec="minutes"),
            "note": "Latest start that finishes before the outage begins "
                    "(no UPS reliance). Starting later relies on UPS/pause plan."}

    return {
        "tool": "U1 SiagaListrik / OutageGuard (prototype, unvalidated on physical U1)",
        "time": {"source_used": used, "slicer_estimate_s": parsed.slicer_time_s,
                 "slicer_comment": parsed.slicer_time_source,
                 "motion_estimate_s": raw_total, "scale_factor": scale,
                 "total_s": total_s, "total_hms": _fmt_hms(total_s)},
        "print": {"layers_detected": len(layer_rows),
                  "total_layers_comment": parsed.total_layers_comment,
                  "tools_used": sorted(parsed.tools_used),
                  "toolchanges": parsed.toolchanges,
                  "max_bed_c": parsed.max_bed_c, "max_nozzle_c": parsed.max_nozzle_c,
                  "filament_mm_extruded": parsed.filament_mm},
        "energy": {"total_wh": total_wh, "avg_power_w": avg_w,
                   "config": asdict(cfg),
                   "assumptions": [
                       "Defaults are placeholders, NOT measured Snapmaker U1 values.",
                       "Duty cycle is linear in target temperature (ambient->ref).",
                       "Only the active nozzle draws full duty; standby tools draw "
                       "inactive_nozzle_duty_factor of theirs.",
                       "Heat-wait (M109/M190) time estimated from heat-rate config.",
                       "Toolchange adds toolchange_s each; set 0 if slicer moves "
                       "already include it."]},
        "layers": layer_rows,
        "safe_pause_points": pause_points,
        "ups": ups,
        "outage": outage,
        "recommendation": rec,
        "latest_safe_start": latest_safe_start,
        "warnings": parsed.warnings,
    }


# --------------------------------------------------------------------------
# Markdown report (ID / EN)
# --------------------------------------------------------------------------

_REC_TEXT = {
    "NO_OUTAGE_DATA": ("Tidak ada data outage/UPS; hanya estimasi energi.",
                       "No outage/UPS data; energy estimate only."),
    "NO_OVERLAP": ("Jendela outage tidak menabrak print. Lanjut normal.",
                   "Outage window does not overlap the print. Proceed normally."),
    "FINISH_ON_UPS": ("Sisa print muat di UPS: selesaikan di UPS.",
                      "Remaining print fits the UPS: finish on UPS."),
    "RIDE_THROUGH_ON_UPS": ("UPS cukup melewati outage; print lanjut setelah listrik kembali.",
                            "UPS can ride through the outage; print continues after power returns."),
    "PAUSE_AT_LAYER": ("Pause aman di batas layer sebelum UPS habis; tahan sampai listrik kembali.",
                       "Pause safely at a layer boundary before the UPS runs dry; hold until power returns."),
    "DO_NOT_START_OR_DELAY": ("UPS tidak cukup untuk finish/pause-hold. Tunda start sampai setelah outage.",
                              "UPS cannot cover finishing or pause-hold. Delay the start until after the outage."),
    "OUTAGE_WITHOUT_UPS_DATA": ("Ada outage tapi data UPS kosong; isi --ups-wh.",
                                "Outage given but no UPS data; pass --ups-wh."),
    "UPS_COVERS_FULL_PRINT": ("UPS menutup seluruh print dari awal.",
                              "UPS covers the whole print from the start."),
    "UPS_PARTIAL": ("UPS hanya menutup sebagian print; lihat titik habisnya.",
                    "UPS covers only part of the print; see exhaustion point."),
}


def render_markdown(result: dict, lang: str = "both", max_layer_rows: int = 60) -> str:
    langs = ["id", "en"] if lang == "both" else [lang]
    out = []
    for lg in langs:
        i = 0 if lg == "id" else 1
        t, p, e = result["time"], result["print"], result["energy"]
        rec = result["recommendation"]
        out.append(f"# U1 SiagaListrik / OutageGuard — {'Laporan' if lg=='id' else 'Report'}")
        out.append("> ⚠️ " + ("Prototipe, BELUM divalidasi di Snapmaker U1 fisik. "
                              "Angka watt adalah placeholder yang wajib dikalibrasi."
                              if lg == "id" else
                              "Prototype, NOT validated on a physical Snapmaker U1. "
                              "Wattages are placeholders that must be calibrated."))
        out.append(f"\n## {'Ringkasan' if lg=='id' else 'Summary'}")
        out.append(f"- {'Durasi' if lg=='id' else 'Duration'}: **{t['total_hms']}** "
                   f"({'sumber' if lg=='id' else 'source'}: {t['source_used']}, "
                   f"motion={_fmt_hms(t['motion_estimate_s'])}, "
                   f"slicer={_fmt_hms(t['slicer_estimate_s']) if t['slicer_estimate_s'] else '-'})")
        out.append(f"- Layer: **{p['layers_detected']}**, tool: {p['tools_used']}, "
                   f"toolchange: {p['toolchanges']}, bed {'maks' if lg=='id' else 'max'} {p['max_bed_c']:.0f}°C, "
                   f"nozzle {'maks' if lg=='id' else 'max'} {p['max_nozzle_c']:.0f}°C")
        out.append(f"- {'Energi total' if lg=='id' else 'Total energy'}: **{e['total_wh']:.1f} Wh**, "
                   f"{'daya rata-rata' if lg=='id' else 'average power'} {e['avg_power_w']:.0f} W")
        if result["ups"]:
            u = result["ups"]
            out.append(f"- UPS: {u['nameplate_wh']:.0f} Wh × eff {u['efficiency']} = "
                       f"**{u['usable_wh']:.1f} Wh** usable, runtime @avg "
                       f"**{u['runtime_at_avg_power_h']:.2f} h**" if u["runtime_at_avg_power_h"]
                       else f"- UPS usable **{u['usable_wh']:.1f} Wh**")
            if u["exhaustion_if_outage_at_start"]:
                x = u["exhaustion_if_outage_at_start"]
                out.append(f"  - {'Kalau outage dari awal, UPS habis di' if lg=='id' else 'If outage from start, UPS empties at'} "
                           f"{x['offset_hms']} (layer {x['layer']})")
        if result["outage"]:
            o = result["outage"]
            out.append(f"- Outage: offset {_fmt_hms(max(o['start_offset_s'],0))}–"
                       f"{_fmt_hms(max(o['end_offset_s'],0))}, "
                       f"{'energi selama outage' if lg=='id' else 'energy during outage'} "
                       f"{o['energy_during_outage_wh']:.1f} Wh, "
                       f"pause-hold {o['pause_hold_power_w']:.0f} W")
        out.append(f"\n## {'Rekomendasi' if lg=='id' else 'Recommendation'}")
        out.append(f"**{rec['code']}** — {_REC_TEXT.get(rec['code'], ('',''))[i]}")
        if rec.get("pause_before_layer") is not None:
            pp = rec["pause_point"]
            out.append(f"- {'Pause sebelum layer' if lg=='id' else 'Pause before layer'} "
                       f"**{rec['pause_before_layer']}** @ {pp['at_offset_hms']}, "
                       f"hold ≈ {pp.get('pause_hold_wh', 0):.1f} Wh")
        if result["latest_safe_start"]:
            out.append(f"- {'Start paling telat (selesai sebelum outage)' if lg=='id' else 'Latest safe start (finish before outage)'}: "
                       f"**{result['latest_safe_start']['finish_before_outage']}**")
        out.append(f"\n## {'Energi per layer' if lg=='id' else 'Energy per layer'}")
        out.append(f"| Layer | Z mm | {'Durasi' if lg=='id' else 'Duration'} | Wh | {'Kum.' if lg=='id' else 'Cum.'} Wh | {'Sisa' if lg=='id' else 'Remaining'} Wh | W avg |")
        out.append("|---:|---:|---:|---:|---:|---:|---:|")
        rows = result["layers"]
        shown = rows if len(rows) <= max_layer_rows else rows[:max_layer_rows // 2] + rows[-max_layer_rows // 2:]
        for r in shown:
            out.append(f"| {r['layer']} | {r['z_mm'] if r['z_mm'] is not None else '-'} | "
                       f"{_fmt_hms(r['duration_s'])} | {r['energy_wh']:.2f} | "
                       f"{r['cumulative_wh']:.2f} | {r['remaining_wh_after']:.2f} | {r['avg_power_w']:.0f} |")
        if len(rows) > max_layer_rows:
            out.append(f"\n_({'ditampilkan' if lg=='id' else 'showing'} {len(shown)}/{len(rows)} layer; "
                       f"{'lengkap di JSON' if lg=='id' else 'full table in JSON'})_")
        out.append(f"\n## {'Asumsi model' if lg=='id' else 'Model assumptions'}")
        for a in e["assumptions"]:
            out.append(f"- {a}")
        out.append(f"- config: `{json.dumps(e['config'])}`")
        if result["warnings"]:
            out.append(f"\n## {'Peringatan' if lg=='id' else 'Warnings'}")
            out += [f"- {w}" for w in result["warnings"]]
        out.append("")
    return "\n".join(out)

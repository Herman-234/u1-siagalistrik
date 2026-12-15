import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from siagalistrik.core import EnergyConfig, parse_gcode, analyze, render_markdown

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = (ROOT / "examples" / "sample_u1_synthetic.gcode").read_text()

SMALL = """
; total layer number: 2
; estimated printing time (normal mode) = 10m 0s
M140 S60
M104 T0 S210
M104 T2 S240
M190 S60
M109 T0 S210
T0
G90
M83
;LAYER:0
;Z:0.2
G1 X100 Y0 E5 F3000
T2
G1 X100 Y100 E5 F3000
;LAYER:1
;Z:0.4
G1 Z0.4 F600
G1 X0 Y100 E5 F3000
M104 T0 S0
M140 S0
"""


class TestParser(unittest.TestCase):
    def test_layers_tools_temps(self):
        p = parse_gcode(SMALL, EnergyConfig())
        self.assertEqual(p.total_layers_comment, 2)
        self.assertEqual(p.tools_used, {0, 2})
        self.assertEqual(p.max_bed_c, 60)
        self.assertEqual(p.max_nozzle_c, 240)
        self.assertEqual(p.slicer_time_s, 600)
        self.assertEqual(p.layer_z[1], 0.4)

    def test_toolchange_counted_on_change_only(self):
        p = parse_gcode("T0\nT0\nT1\nT1\nT3\n", EnergyConfig())
        self.assertEqual(p.toolchanges, 3)  # initial T0, T1, T3
        self.assertEqual(p.tools_used, {0, 1, 3})

    def test_motion_time_approximation(self):
        # 60 mm at 3600 mm/min = 1 s, x accel_fudge 1.0 here
        cfg = EnergyConfig(accel_fudge=1.0, toolchange_s=0)
        p = parse_gcode("G90\nG1 X60 Y0 F3600\n", cfg)
        self.assertAlmostEqual(sum(s.duration_s for s in p.segments), 1.0, places=6)

    def test_dwell_and_heat_wait(self):
        cfg = EnergyConfig(bed_heat_c_per_min=35.0)
        p = parse_gcode("G4 S2\nM190 S60\n", cfg)  # (60-25)/35 = 1 min wait
        kinds = [(s.kind, round(s.duration_s)) for s in p.segments]
        self.assertIn(("dwell", 2), kinds)
        self.assertIn(("heat_wait", 60), kinds)

    def test_sample_file(self):
        p = parse_gcode(SAMPLE, EnergyConfig())
        self.assertEqual(p.total_layers_comment, 12)
        self.assertEqual(p.tools_used, {0, 1})
        self.assertGreater(p.toolchanges, 1)


class TestEnergy(unittest.TestCase):
    def test_duty_model(self):
        cfg = EnergyConfig()
        self.assertEqual(cfg.duty(25, 100), 0.0)
        self.assertEqual(cfg.duty(100, 100), 1.0)
        self.assertAlmostEqual(cfg.duty(62.5, 100), 0.5)

    def test_slicer_time_scaling_and_layer_energy(self):
        cfg = EnergyConfig()
        r = analyze(parse_gcode(SMALL, cfg), cfg)
        self.assertEqual(r["time"]["source_used"], "slicer")
        self.assertAlmostEqual(r["time"]["total_s"], 600, places=3)
        self.assertEqual(len(r["layers"]), 2)
        self.assertAlmostEqual(
            sum(l["energy_wh"] for l in r["layers"]), r["energy"]["total_wh"], places=6)
        self.assertAlmostEqual(r["layers"][-1]["cumulative_wh"],
                               r["energy"]["total_wh"], places=6)
        self.assertGreater(r["energy"]["total_wh"], 0)

    def test_motion_time_source_override(self):
        cfg = EnergyConfig()
        r = analyze(parse_gcode(SMALL, cfg), cfg, time_source="motion")
        self.assertEqual(r["time"]["source_used"], "motion")
        self.assertLess(r["time"]["total_s"], 600)


class TestUpsOutage(unittest.TestCase):
    def setUp(self):
        self.cfg = EnergyConfig()
        self.parsed = parse_gcode(SAMPLE, self.cfg)

    def test_ups_usable_and_runtime(self):
        r = analyze(self.parsed, self.cfg, ups_wh=600, ups_efficiency=0.85)
        self.assertAlmostEqual(r["ups"]["usable_wh"], 510.0)
        self.assertAlmostEqual(r["ups"]["runtime_at_avg_power_h"],
                               510.0 / r["energy"]["avg_power_w"], places=6)
        self.assertTrue(r["ups"]["covers_full_print"])

    def test_ups_exhaustion_layer(self):
        r = analyze(self.parsed, self.cfg, ups_wh=50, ups_efficiency=1.0)
        ex = r["ups"]["exhaustion_if_outage_at_start"]
        self.assertIsNotNone(ex)
        self.assertTrue(0 <= ex["layer"] < 12)
        self.assertEqual(r["recommendation"]["code"], "UPS_PARTIAL")

    def test_finish_on_ups_and_latest_safe_start(self):
        r = analyze(self.parsed, self.cfg, ups_wh=600, ups_efficiency=0.85,
                    print_start=datetime(2026, 12, 14, 19, 0),
                    outage_start=datetime(2026, 12, 14, 19, 20),
                    outage_duration_min=30)
        self.assertEqual(r["recommendation"]["code"], "FINISH_ON_UPS")
        # 48 min print, outage 19:20 -> latest finish-before start 18:32
        self.assertEqual(r["latest_safe_start"]["finish_before_outage"],
                         "2026-12-14T18:32")

    def test_ride_through(self):
        # small UPS, short outage mid-print, print continues after
        r = analyze(self.parsed, self.cfg, ups_wh=40, ups_efficiency=1.0,
                    outage_in_min=10, outage_duration_min=5)
        self.assertEqual(r["recommendation"]["code"], "RIDE_THROUGH_ON_UPS")

    def test_pause_at_layer(self):
        # UPS too small to print through a long outage, big enough to hold pause
        r = analyze(self.parsed, self.cfg, ups_wh=100, ups_efficiency=1.0,
                    outage_in_min=10, outage_duration_min=25)
        self.assertEqual(r["recommendation"]["code"], "PAUSE_AT_LAYER")
        self.assertIsNotNone(r["recommendation"]["pause_before_layer"])
        # pause point is a layer boundary; here the planner prints into the
        # outage and pauses at a later boundary, which must still fit the UPS
        pp = r["recommendation"]["pause_point"]
        self.assertLess(pp["at_offset_s"], 35 * 60)  # before outage end
        self.assertLessEqual(
            pp.get("energy_used_before_pause_wh", 0) + pp["pause_hold_wh"], 100)

    def test_do_not_start(self):
        r = analyze(self.parsed, self.cfg, ups_wh=10, ups_efficiency=1.0,
                    outage_in_min=5, outage_duration_min=600)
        self.assertEqual(r["recommendation"]["code"], "DO_NOT_START_OR_DELAY")

    def test_no_overlap(self):
        r = analyze(self.parsed, self.cfg, ups_wh=100,
                    outage_in_min=500, outage_duration_min=60)
        self.assertEqual(r["recommendation"]["code"], "NO_OVERLAP")

    def test_safe_pause_points_are_layer_boundaries(self):
        r = analyze(self.parsed, self.cfg)
        starts = {round(l["start_s"], 3) for l in r["layers"]}
        for p in r["safe_pause_points"]:
            self.assertIn(round(p["at_offset_s"], 3), starts)


class TestReportAndCli(unittest.TestCase):
    def test_markdown_bilingual_and_honest(self):
        cfg = EnergyConfig()
        r = analyze(parse_gcode(SAMPLE, cfg), cfg, ups_wh=600)
        md = render_markdown(r, lang="both")
        self.assertIn("BELUM divalidasi", md)
        self.assertIn("NOT validated", md)
        self.assertIn("Energi per layer", md)
        self.assertIn("Energy per layer", md)
        json.dumps(r)  # must be JSON-serialisable

    def test_cli_smoke(self):
        with tempfile.TemporaryDirectory() as td:
            j, m = Path(td) / "r.json", Path(td) / "r.md"
            proc = subprocess.run(
                [sys.executable, "-m", "siagalistrik", "analyze",
                 str(ROOT / "examples" / "sample_u1_synthetic.gcode"),
                 "--config", str(ROOT / "examples" / "config.example.json"),
                 "--ups-wh", "600", "--outage-in-min", "20",
                 "--outage-duration-min", "30",
                 "--json", str(j), "--md", str(m)],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(j.read_text())
            self.assertEqual(data["print"]["layers_detected"], 12)
            self.assertIn("recommendation=", proc.stdout)
            self.assertIn("OutageGuard", m.read_text())


if __name__ == "__main__":
    unittest.main()

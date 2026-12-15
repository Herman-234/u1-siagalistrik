# U1 SiagaListrik / OutageGuard — Laporan
> ⚠️ Prototipe, BELUM divalidasi di Snapmaker U1 fisik. Angka watt adalah placeholder yang wajib dikalibrasi.

## Ringkasan
- Durasi: **48m00s** (sumber: slicer, motion=7m20s, slicer=48m00s)
- Layer: **12**, tool: [0, 1], toolchange: 8, bed maks 60°C, nozzle maks 210°C
- Energi total: **194.2 Wh**, daya rata-rata 243 W
- UPS: 600 Wh × eff 0.85 = **510.0 Wh** usable, runtime @avg **2.10 h**
- Outage: offset 20m00s–50m00s, energi selama outage 109.5 Wh, pause-hold 222 W

## Rekomendasi
**FINISH_ON_UPS** — Sisa print muat di UPS: selesaikan di UPS.
- Start paling telat (selesai sebelum outage): **2026-12-14T18:32**

## Energi per layer
| Layer | Z mm | Durasi | Wh | Kum. Wh | Sisa Wh | W avg |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0.2 | 4m13s | 17.86 | 17.86 | 176.36 | 254 |
| 1 | 0.4 | 3m38s | 15.41 | 33.27 | 160.94 | 254 |
| 2 | 0.6 | 4m11s | 17.66 | 50.94 | 143.28 | 254 |
| 3 | 0.8 | 4m11s | 17.72 | 68.66 | 125.56 | 254 |
| 4 | 1.0 | 3m38s | 15.41 | 84.07 | 110.15 | 254 |
| 5 | 1.2 | 4m11s | 17.66 | 101.73 | 92.48 | 254 |
| 6 | 1.4 | 4m11s | 16.31 | 118.05 | 76.17 | 234 |
| 7 | 1.6 | 3m38s | 14.00 | 132.04 | 62.17 | 231 |
| 8 | 1.8 | 4m11s | 16.04 | 148.08 | 46.14 | 230 |
| 9 | 2.0 | 4m11s | 16.10 | 164.18 | 30.04 | 231 |
| 10 | 2.2 | 3m38s | 14.00 | 178.18 | 16.04 | 231 |
| 11 | 2.4 | 4m11s | 16.04 | 194.22 | 0.00 | 230 |

## Asumsi model
- Defaults are placeholders, NOT measured Snapmaker U1 values.
- Duty cycle is linear in target temperature (ambient->ref).
- Only the active nozzle draws full duty; standby tools draw inactive_nozzle_duty_factor of theirs.
- Heat-wait (M109/M190) time estimated from heat-rate config.
- Toolchange adds toolchange_s each; set 0 if slicer moves already include it.
- config: `{"base_w": 25.0, "bed_max_w": 350.0, "nozzle_max_w": 60.0, "ambient_c": 25.0, "bed_ref_c": 100.0, "nozzle_ref_c": 250.0, "inactive_nozzle_duty_factor": 0.35, "accel_fudge": 1.15, "toolchange_s": 5.0, "nozzle_heat_c_per_min": 180.0, "bed_heat_c_per_min": 20.0, "pause_nozzle_c": 150.0, "pause_keep_bed": true}`

# U1 SiagaListrik / OutageGuard — Report
> ⚠️ Prototype, NOT validated on a physical Snapmaker U1. Wattages are placeholders that must be calibrated.

## Summary
- Duration: **48m00s** (source: slicer, motion=7m20s, slicer=48m00s)
- Layer: **12**, tool: [0, 1], toolchange: 8, bed max 60°C, nozzle max 210°C
- Total energy: **194.2 Wh**, average power 243 W
- UPS: 600 Wh × eff 0.85 = **510.0 Wh** usable, runtime @avg **2.10 h**
- Outage: offset 20m00s–50m00s, energy during outage 109.5 Wh, pause-hold 222 W

## Recommendation
**FINISH_ON_UPS** — Remaining print fits the UPS: finish on UPS.
- Latest safe start (finish before outage): **2026-12-14T18:32**

## Energy per layer
| Layer | Z mm | Duration | Wh | Cum. Wh | Remaining Wh | W avg |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0.2 | 4m13s | 17.86 | 17.86 | 176.36 | 254 |
| 1 | 0.4 | 3m38s | 15.41 | 33.27 | 160.94 | 254 |
| 2 | 0.6 | 4m11s | 17.66 | 50.94 | 143.28 | 254 |
| 3 | 0.8 | 4m11s | 17.72 | 68.66 | 125.56 | 254 |
| 4 | 1.0 | 3m38s | 15.41 | 84.07 | 110.15 | 254 |
| 5 | 1.2 | 4m11s | 17.66 | 101.73 | 92.48 | 254 |
| 6 | 1.4 | 4m11s | 16.31 | 118.05 | 76.17 | 234 |
| 7 | 1.6 | 3m38s | 14.00 | 132.04 | 62.17 | 231 |
| 8 | 1.8 | 4m11s | 16.04 | 148.08 | 46.14 | 230 |
| 9 | 2.0 | 4m11s | 16.10 | 164.18 | 30.04 | 231 |
| 10 | 2.2 | 3m38s | 14.00 | 178.18 | 16.04 | 231 |
| 11 | 2.4 | 4m11s | 16.04 | 194.22 | 0.00 | 230 |

## Model assumptions
- Defaults are placeholders, NOT measured Snapmaker U1 values.
- Duty cycle is linear in target temperature (ambient->ref).
- Only the active nozzle draws full duty; standby tools draw inactive_nozzle_duty_factor of theirs.
- Heat-wait (M109/M190) time estimated from heat-rate config.
- Toolchange adds toolchange_s each; set 0 if slicer moves already include it.
- config: `{"base_w": 25.0, "bed_max_w": 350.0, "nozzle_max_w": 60.0, "ambient_c": 25.0, "bed_ref_c": 100.0, "nozzle_ref_c": 250.0, "inactive_nozzle_duty_factor": 0.35, "accel_fudge": 1.15, "toolchange_s": 5.0, "nozzle_heat_c_per_min": 180.0, "bed_heat_c_per_min": 20.0, "pause_nozzle_c": 150.0, "pause_keep_bed": true}`

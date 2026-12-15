# U1 SiagaListrik / OutageGuard

**Outage-aware print planner untuk daerah listrik tidak stabil** — prototype
software untuk printer multi-tool kelas Snapmaker U1 (G-code Snapmaker Orca /
OrcaSlicer, tool T0–T3).

> ⚠️ **Jujur dulu / Honesty first:** prototipe ini **BELUM divalidasi di
> Snapmaker U1 fisik**. Semua angka watt default adalah *placeholder* yang
> wajib dikalibrasi dengan power meter colokan di mesin sendiri sebelum
> dipakai mengambil keputusan nyata. This prototype has **NOT been validated
> on a physical Snapmaker U1**; default wattages are placeholders that must
> be calibrated with a plug power meter on your own machine.

## Masalah / Problem

Di banyak daerah, listrik padam (outage) di tengah print panjang = print
gagal, filament terbuang, kadang nozzle/bed bermasalah. Pertanyaan praktisnya
sebelum menekan *start*:

1. Print ini butuh berapa Wh, dan layer mana yang paling boros?
2. UPS saya (mis. 600 Wh) tahan berapa lama di print ini?
3. Kalau padam jam 19:20 selama 30 menit: lanjut di UPS, pause di layer
   berapa, atau tunda start?
4. Paling telat start jam berapa supaya selesai sebelum padam?

SiagaListrik menjawabnya dari file G-code, sebelum print dimulai.

## Fitur yang sudah jadi / What works

- Parser G-code Orca-family (stdlib Python saja, tanpa dependensi):
  - layer dari `;LAYER:` / `;LAYER_CHANGE` / `;Z:` (fallback: kenaikan Z saat ekstrusi)
  - toolchange `T0`–`T3`, suhu `M104/M109` (termasuk `M104 T1 S…`), bed `M140/M190`
  - estimasi waktu: komentar slicer (`estimated printing time …`) dipakai
    sebagai skala bila ada; selain itu aproksimasi gerak G0/G1/G2/G3 dari
    feedrate × `accel_fudge`, plus dwell `G4`, heat-wait, toolchange
- Model energi **configurable** (JSON / flag CLI): `base_w`, `bed_max_w`,
  `nozzle_max_w`, duty-cycle linear terhadap suhu target, tool standby lebih
  hemat, suhu pause, dll. Semua asumsi ditulis di output.
- Input UPS: kapasitas Wh, efisiensi, fraksi usable (depth-of-discharge).
- Input jendela outage: `--outage-start` + durasi, atau `--outage-in-min`.
- Output **JSON + Markdown (Bahasa Indonesia + English)**:
  - Wh per layer + kumulatif + sisa, daya rata-rata per layer
  - runtime UPS pada daya rata-rata; layer & waktu UPS habis bila padam dari awal
  - rekomendasi: `FINISH_ON_UPS` / `RIDE_THROUGH_ON_UPS` / `PAUSE_AT_LAYER` /
    `DO_NOT_START_OR_DELAY` / `NO_OVERLAP`
  - titik pause aman **di batas layer** (tidak pernah tengah layer), termasuk
    opsi print dulu masuk ke outage lalu pause di batas layer berikutnya
  - *latest safe start*: start paling telat yang selesai sebelum outage
- Sample G-code sintetis + 18 unit tests (`unittest`, stdlib).

Temuan model yang penting: **pause-hold hampir seboros print bila bed tetap
panas** (bed mendominasi daya). Pause baru hemat besar bila bed diturunkan/
dimatikan — tapi itu berisiko lepas adhesi/warping. Planner menampilkan angka
pause-hold-nya supaya keputusan itu sadar, bukan asal.

## Belum jadi / Not yet

- Belum divalidasi di U1 fisik; belum ada profil watt terukur per material.
- Belum membaca `.3mf`/thumbnail/metadata Orca selain komentar G-code.
- Belum terhubung ke printer/UPS (tidak ada Moonraker/Klipper/UPS telemetry,
  tidak ada auto-pause) — ini planner *sebelum* print, bukan controller.
- Model duty linear sederhana; belum memodelkan chamber heater, kipas,
  akselerasi per-segmen (jerk/accel planner), atau kurva discharge UPS nyata.
- Belum ada UI; CLI + laporan saja.

## Pakai / Usage

```bash
# tanpa install (dari folder ini):
python3 -m siagalistrik analyze examples/sample_u1_synthetic.gcode \
  --ups-wh 600 --ups-efficiency 0.85 \
  --print-start 2026-12-14T19:00 \
  --outage-start 2026-12-14T19:20 --outage-duration-min 30 \
  --json report.json --md report.md

# konfigurasi energi sendiri (hasil kalibrasi power meter):
python3 -m siagalistrik analyze print.gcode \
  --config examples/config.example.json --ups-wh 1000 --outage-in-min 45 \
  --outage-duration-min 60 --lang id
```

Tests:

```bash
python3 -m unittest discover -s tests -v
```

## Asumsi model / Model assumptions

| Parameter | Default (placeholder) | Arti |
|---|---:|---|
| `base_w` | 25 W | elektronik, kipas, motor |
| `bed_max_w` | 350 W | elemen bed maksimum |
| `nozzle_max_w` | 60 W | heater per nozzle |
| duty | linear ambient→ref (bed 100 °C, nozzle 250 °C) | penyederhanaan |
| `inactive_nozzle_duty_factor` | 0.35 | tool standby vs aktif |
| `accel_fudge` | 1.15 | koreksi akselerasi gerak |
| `toolchange_s` | 5 dtk | ekstra per ganti tool (0 bila sudah di gerak slicer) |
| heat rate | nozzle 180 °C/mnt, bed 20 °C/mnt | estimasi tunggu M109/M190 |
| `pause_nozzle_c` / `pause_keep_bed` | 150 °C / true | keadaan pause-hold |

Bila komentar waktu slicer ada, semua durasi segmen diskalakan proporsional
ke estimasi slicer (`--time-source motion` untuk mematikan).

## Rencana validasi komunitas / Community validation plan

1. **Kalibrasi watt:** pemilik U1 mengukur dengan power meter colokan
   (mis. smart plug ber-logging): idle, heat-up bed/nozzle terpisah, print
   PLA/PETG/ABS pada beberapa suhu bed/nozzle, pause-hold. Publikasikan
   profil JSON per material di repo; ganti default placeholder dengan median
   terukur + rentangnya.
2. **Validasi waktu:** bandingkan estimasi slicer vs planner vs waktu nyata
   untuk ≥10 print multi-tool; laporkan error %.
3. **Validasi energi:** bandingkan Wh planner vs Wh meter untuk print yang
   sama; target awal error <15%, lalu perbaiki model duty.
4. **Uji UPS aman:** discharge test terkontrol (beban print pendek, diawasi,
   tidak membuka UPS, tidak melebihi rating) untuk mengukur efisiensi &
   usable Wh nyata vs nameplate.
5. **Uji pause nyata:** pause di batas layer yang direkomendasikan, cek
   adhesi/layer shift saat resume, untuk beberapa material & durasi hold.
6. Kumpulkan laporan outage nyata (jadwal padam bergilir/pln setempat) sebagai
   dataset skenario, tanpa data pribadi.

Keselamatan: jangan membuka UPS/baterai, jangan melebihi rating UPS/kabel,
dan jangan tinggalkan print pause-hold tanpa pengawasan lebih lama dari yang
diperlukan. Planner ini alat bantu keputusan, bukan jaminan print selamat.

## Struktur / Layout

```
siagalistrik/   core.py (parser+model+laporan), cli.py
examples/       sample_u1_synthetic.gcode (sintetis), config.example.json
tests/          test_siagalistrik.py (18 tests)
```

Lisensi: MIT. Python ≥3.10, standard library saja.

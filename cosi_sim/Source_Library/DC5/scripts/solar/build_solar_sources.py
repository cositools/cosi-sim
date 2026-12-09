"""
DC5 solar flares (Solar group, Request 16): library directories from the solar group's inputs.

Usage: python3 build_solar_sources.py <solar package dir> <Source_Library/DC5 dir>

<solar package dir> holds flare_manifest.csv and source_file/absolute/ (the solar group's
DC5_Sun_Source package, or the output of generate_sources.py --output <dir>). Only the
absolute edition is used; the solar group's shifted edition used one common t_ref for all
flares (the start of the orientation file), which leaves times up to ~7.9e6 s.

For each flare this writes DC5/sources/Solar/<name>/ (one directory per source, as in the rest
of the library) in the convention of the GRBs and particle events: times relative to the
flare's own t_ref, the first orientation row of the flare (= the flare start), so the
light curve and the orientation file run from 0 to 1200 s:

  <name>.source                       DC5 source file (the solar group's definition)
  Solar_spectrum.dat.gz               the shared X4.8 spectral shape (EN footer added)
  <name>_lightcurve.dat               the original light curve (absolute unix times)
  <name>_lightcurve_shifted.dat       the light curve in t - t_ref (the file the source uses)
  <ori stem>_cut.ori                  the solar group's 1 s orientation cut (absolute times)
  <ori stem>_cut_normed.ori           the same rows in t - t_ref (the file to give MEGAlib)
  sim_time_reference.txt              t_ref and the absolute / shifted windows
  README_DC5.md

plus DC5/sources/Solar/README.md and flares.csv (truth table). Checks: light-curve mean 1 over
the light curve (so Flux is the time average over the flare), spectrum integral, Flux = GOES
scale x X4.8 reference flux, orientation rows 1 s apart covering the light curve exactly.
Running it again gives the same files.
"""
import csv
import gzip
import os
import re
import sys
from decimal import Decimal
from pathlib import Path

import numpy as np

PKG, DC5 = Path(sys.argv[1]), Path(sys.argv[2])
ABS = PKG / "source_file" / "absolute"
OUT = DC5 / "sources" / "Solar"
DURATION = 1200
GOES = {"C": 1e-6, "M": 1e-5, "X": 1e-4}
RANGE_CUTS = """# Define DC5 sim settings (optimizes sim time):
DefaultRangeCut 0.005
Region Spacecraft
Spacecraft.Volume SCbody
Spacecraft.RangeCut 1.

Region Pipebody
Pipebody.Volume PIPbody
Pipebody.RangeCut 1.
"""


def dp(path):
    x, y = [], []
    for line in open(path):
        s = line.split()
        if s[:1] == ["DP"]:
            x.append(float(s[1])); y.append(float(s[2]))
    return np.array(x), np.array(y)


def keyword(text, name, key):
    m = re.search(r"^%s\.%s\s+(.*\S)\s*$" % (re.escape(name), key), text, re.M)
    assert m, (name, key)
    return m.group(1)


def shifted(stamp, t_ref):
    return "%.9f" % (Decimal(stamp) - t_ref)


ref_lines = (ABS / "sim_time_reference.txt").read_text().splitlines()
ori_source = [l.split()[1] for l in ref_lines if l.startswith("orientation_file")][0]
ori_stem = Path(ori_source).stem                      # DC4_final_530km_3_month_with_slew_1sbins_GalacticEarth_SAA

E, S = dp(ABS / "Solar_spectrum.dat")
ref_flux = float(np.trapezoid(S, E))
spectrum_text = (ABS / "Solar_spectrum.dat").read_text()
if not spectrum_text.rstrip().endswith("EN"):
    spectrum_text = spectrum_text.rstrip("\n") + "\nEN\n"

flares = list(csv.DictReader(open(PKG / "flare_manifest.csv")))
OUT.mkdir(parents=True, exist_ok=True)
table = []
for f in flares:
    name = f["source_name"]
    d = OUT / name
    d.mkdir(exist_ok=True)
    start, stop = int(f["start_unix_s"]), int(f["stop_unix_s"])
    src_text = (ABS / (name + ".source")).read_text()

    # Orientation cut: 1 s rows from the flare start to its end; t_ref = first row = flare start.
    ori_lines = (ABS / (name + "_cut.ori")).read_text().splitlines(keepends=True)
    og = [i for i, l in enumerate(ori_lines) if l.startswith("OG ")]
    stamps = [Decimal(ori_lines[i].split()[1]) for i in og]
    assert stamps == [Decimal(start) + k for k in range(DURATION + 1)], name
    t_ref = stamps[0]
    t_ref_str = "%.1f" % t_ref
    cut, normed = ori_stem + "_cut.ori", ori_stem + "_cut_normed.ori"
    (d / cut).write_text("".join(ori_lines))
    out = list(ori_lines)
    for i in og:
        tok = ori_lines[i].split()
        out[i] = "OG %s %s\n" % (shifted(tok[1], t_ref), " ".join(tok[2:]))
    (d / normed).write_text("".join(out))

    # Light curve: original (absolute) and shifted to t - t_ref.
    lc_name = keyword(src_text, name, "Lightcurve").split()[-1]
    lc_lines = (ABS / lc_name).read_text().splitlines(keepends=True)
    (d / lc_name).write_text("".join(lc_lines))
    lc_shift = Path(lc_name).stem + "_shifted.dat"
    new = ["# Seconds since t_ref = %s (unix s, flare start); dimensionless mean-one Gaussian.\n" % t_ref_str]
    for l in lc_lines:
        tok = l.split()
        if tok[:1] == ["DP"]:
            new.append("DP %s %s\n" % (shifted(tok[1], t_ref), tok[2]))
        elif tok[:1] == ["IP"]:
            new.append(l)
    new.append("EN\n")
    (d / lc_shift).write_text("".join(new))

    # Checks: the Flux keyword is the time average over the light curve.
    t, y = dp(d / lc_shift)
    lc_mean = float(np.trapezoid(y, t) / (t[-1] - t[0]))
    assert abs(t[0]) < 1e-9 and abs(t[-1] - DURATION) < 1e-9 and abs(lc_mean - 1) < 1e-9, (name, t[0], t[-1], lc_mean)
    flux_str = keyword(src_text, name, "Flux")
    g = f["goes_class"]
    scale = GOES[g[0]] * float(g[1:]) / (GOES["X"] * 4.8)
    assert abs(float(flux_str) / (scale * ref_flux) - 1) < 1e-12, name
    assert abs(float(flux_str) / float(f["mean_flux_ph_cm2_s"]) - 1) < 1e-12, name

    with gzip.GzipFile(d / "Solar_spectrum.dat.gz", "wb", mtime=0) as z:
        z.write(spectrum_text.encode())
    orientation = keyword(src_text, name, "Orientation")
    pol = keyword(src_text, name, "Polarization").split()
    pf, pa = float(pol[1]), float(pol[2])
    pol_line = "%s.Polarization galactic %s %s" % (name, pol[1], pol[2])
    source = f"""{RANGE_CUTS}
DataChallenge.Source               {name}
{name}.ParticleType    1
{name}.Beam            FarFieldPointSource 0 0

# Orientation: Sun direction at the flare midpoint ({f['midpoint_utc']}), fixed during the flare
{name}.Orientation     {orientation}

# Spectrum: shared X4.8 reference shape, 100-10000 keV (the Flux sets the rate)
{name}.Spectrum        File Solar_spectrum.dat

# Average photon flux in photon/cm2/s, 100-10000 keV: the time average over the 1200 s light curve
# (GOES {g}: {scale:.6g} x the X4.8 reference flux {ref_flux:.10g})
{name}.Flux            {flux_str}

# Polarization: fraction in [0,1], angle in [0,180] (MEGAlib galactic convention); constant during the flare
{pol_line}

# Lightcurve
# Light-curve times are relative to t_ref = {t_ref_str} (unix s, flare start = first orientation row).
# Simulate with {normed} and add t_ref to the simulated times afterwards.
# Original light curve (absolute unix times): {lc_name}; see sim_time_reference.txt.
{name}.Lightcurve     File false  {lc_shift}

# Earth occultation:
{name}.EarthOccultation false
"""
    (d / (name + ".source")).write_text(source)
    (d / "sim_time_reference.txt").write_text(f"""# MEGAlib simulation time reference for {name}
t_ref                      {t_ref_str}
lightcurve_original        {lc_name}
lightcurve_shifted         {lc_shift}
flare_start_absolute       {start:.6f}
flare_end_absolute         {stop:.6f}
flare_start_shifted        {start - int(t_ref):.6f}
flare_end_shifted          {stop - int(t_ref):.6f}
orientation_file           {ori_source}
orientation_cut            {cut}
orientation_cut_normed     {normed}
orientation_rows           {len(og)}
orientation_start_shifted  0.000000
orientation_end_shifted    {float(stamps[-1] - t_ref):.6f}
# After the Cosima run, add t_ref to the simulated event times to recover the absolute times.
""")
    l, b = float(f["sun_l_mid_deg"]), float(f["sun_b_mid_deg"])
    day = (start - 1835487300) / 86400 + 1
    pol_text = "unpolarized (fraction 0)" if pf == 0 else "fraction %g, angle %g deg (MEGAlib galactic convention)" % (pf, pa)
    (d / "README_DC5.md").write_text(f"""# Solar flare {f['event_id']} (GOES {g}, new in DC5) — DC5

**DC5 status:** new (Solar group)
**Time:** {f['start_utc']} – {f['stop_utc']} (unix {start} – {stop}, day {day:.2f} of the orientation file), 1200 s
**Position:** the Sun at the flare midpoint, l = {l:.4f} deg, b = {b:.4f} deg (fixed during the flare)

## Model

The DC5 solar-flare model of the COSI Solar group: one spectral shape and one light-curve shape for all eight flares, scaled by the GOES class. The spectrum (100–10000 keV) is the sum of a nuclear de-excitation template, the 2.223 MeV neutron-capture line, a Vernazza annihilation/positronium template, a thermal tail and a three-power-law bremsstrahlung continuum, normalised for an X4.8 flare (Shih et al. 2009); all components scale linearly with the GOES peak-flux label relative to X4.8 (here {scale:.6g}). The light curve is a Gaussian (σ = 115.3 s) centred at 600 s, mean 1 over the 1200 s. See `../README.md` and `scripts/solar/MODEL.txt`.

- Flux: {float(flux_str):.6g} ph/cm²/s (100–10000 keV), the time average over the flare; fluence {float(flux_str) * DURATION:.6g} ph/cm².
- Polarization: {pol_text}, constant in time and energy.

## Light-curve flux

Correct: the Flux keyword is the time average over the 1200 s light curve, and the light curve has mean 1 over its own time range (checked), which is how MEGAlib normalises it.

## Simulation inputs

Times are relative to this flare's own t_ref = {t_ref_str} (the flare start, first row of the orientation cut), as for the GRBs: the light curve and the orientation file `{normed}` run from 0 to 1200 s. Add t_ref to the simulated times afterwards. The automation does this by itself and splits the flare into time chunks with equal expected photons. Without the automation, simulate with `{normed}`, gunzip `Solar_spectrum.dat.gz` first, and add t_ref to the times.

## References

- [Shih, Lin & Smith 2009, ApJL 698, L152 (2.223 MeV line and bremsstrahlung fluences)](https://doi.org/10.1088/0004-637X/698/2/L152)

_Source file follows the cosi-sim Source_Library conventions; select it in inputs.yaml as `DC5/sources/Solar/{name}`._
""")
    table.append({"event": f["event_id"], "source": name, "goes_class": g, "start_utc": f["start_utc"], "stop_utc": f["stop_utc"],
                  "start_unix_s": start, "stop_unix_s": stop, "t_ref": t_ref_str, "day": "%.4f" % day,
                  "sun_l_deg": f["sun_l_mid_deg"], "sun_b_deg": f["sun_b_mid_deg"], "scale_from_X48": "%.10g" % scale,
                  "flux_ph_cm2_s": flux_str, "fluence_ph_cm2": "%.10g" % (float(flux_str) * DURATION),
                  "polarization_fraction": pol[1], "polarization_angle_deg": pol[2], "library_path": "DC5/sources/Solar/" + name})
    print("%-15s t_ref %s  LC mean %.12f  Flux %s" % (name, t_ref_str, lc_mean, flux_str))

with open(OUT / "flares.csv", "w", newline="") as fcsv:
    w = csv.DictWriter(fcsv, fieldnames=list(table[0]))
    w.writeheader(); w.writerows(table)

rows = "\n".join("| %s | %s | %s – %s | %.2f | %.2f, %.2f | %.6g | %.6g | %s |" % (
    r["event"], r["goes_class"], r["start_utc"].replace("T", " ").rstrip("Z"), r["stop_utc"][11:19], float(r["day"]),
    float(r["sun_l_deg"]), float(r["sun_b_deg"]), float(r["flux_ph_cm2_s"]), float(r["fluence_ph_cm2"]),
    "–" if float(r["polarization_fraction"]) == 0 else "%g, %g°" % (float(r["polarization_fraction"]), float(r["polarization_angle_deg"])))
    for r in table)
(OUT / "README.md").write_text(f"""# DC5 solar flares

Eight solar flares, F01–F08, from the COSI Solar group (model and inputs: `scripts/solar/`). They share one photon spectrum and one Gaussian light curve; the GOES class sets the flux. Each flare lasts 1200 s and peaks at 600 s; the Sun position is fixed at the flare midpoint.

| Event | GOES | Start – stop (UTC, 2028) | Day | Sun (l, b) deg | Flux (ph/cm²/s, 100–10000 keV) | Fluence (ph/cm²) | Polarization (fraction, angle) |
|---|---|---|---|---|---|---|---|
{rows}

`flares.csv` has the same table with the unix times and t_ref of each flare.

**Flux.** The Flux keyword is the time-averaged flux over the 1200 s light curve (100–10000 keV), and the light curve has mean 1 over its time range, so MEGAlib gives the intended flux at every time. The spectrum file `Solar_spectrum.dat.gz` is the X4.8 shape; its integral is the X4.8 flux, {ref_flux:.10g} ph/cm²/s, and each flare's Flux is that times (GOES peak flux / X4.8).

**Simulation inputs.** Each directory is one source, in the convention of the GRBs: times relative to the flare's own t_ref (the flare start, the first row of its orientation cut; `sim_time_reference.txt`). The light curve (`*_lightcurve_shifted.dat`) and orientation file (`{ori_stem}_cut_normed.ori`) run from 0 to 1200 s; the original light curve and the cut with absolute times are kept. The cuts are the 1 s rows of `{ori_source}`; at the 15 s steps they are identical to `DC4_final_530km_3_month_with_slew_15sbins_GalacticEarth_SAA.ori`, which has livetime 15 s (no SAA) over every flare. The Sun is 0–44° off-axis and well above the Earth horizon during all flares.

**Automation.** The flares run in time mode on their own orientation cut: the flare is split into time chunks with equal expected photons, and t_ref is added back to the simulated times.

**Changes to the solar group's package.** One directory per flare (the package had all flares in one directory), times relative to each flare's own t_ref (the package's shifted edition used the start of the orientation file for all flares, which leaves times up to 7.9e6 s), the DC5 range-cut settings in the source files, an `EN` footer on the spectrum and the shifted light curves, and the spectrum gzipped. The model, fluxes, positions, polarization and orientation rows are unchanged. `scripts/solar/build_solar_sources.py` makes these directories from the package; `scripts/solar/generate_sources.py` (the solar group's generator) recreates the package.
""")
print("X4.8 reference flux %.16g; wrote %d flares to %s" % (ref_flux, len(table), OUT))

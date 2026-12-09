# DC5 solar flares

Eight solar flares, F01–F08, from the COSI Solar group (model and inputs: `scripts/solar/`). They share one photon spectrum and one Gaussian light curve; the GOES class sets the flux. Each flare lasts 1200 s and peaks at 600 s; the Sun position is fixed at the flare midpoint.

| Event | GOES | Start – stop (UTC, 2028) | Day | Sun (l, b) deg | Flux (ph/cm²/s, 100–10000 keV) | Fluence (ph/cm²) | Polarization (fraction, angle) |
|---|---|---|---|---|---|---|---|
| F01 | C9.5 | 2028-03-01 03:17:15 – 03:37:15 | 1.07 | 61.15, -54.95 | 1.03793 | 1245.51 | – |
| F02 | C4.8 | 2028-03-11 08:54:31 – 09:14:31 | 11.31 | 78.52, -58.95 | 0.524427 | 629.312 | 0.3, 30° |
| F03 | C1.0 | 2028-03-23 19:23:27 – 19:43:27 | 23.74 | 102.94, -60.03 | 0.109256 | 131.107 | 0.3, 60° |
| F04 | X4.8 | 2028-04-01 23:26:26 – 23:46:26 | 32.91 | 120.14, -57.95 | 52.4427 | 62931.2 | 0.21, 45° |
| F05 | C7.5 | 2028-04-22 12:23:15 – 12:43:15 | 53.45 | 148.40, -47.05 | 0.819417 | 983.301 | 0.1, 90° |
| F06 | C3.1 | 2028-05-10 17:03:00 – 17:23:00 | 71.64 | 163.84, -33.79 | 0.338692 | 406.431 | – |
| F07 | M5.6 | 2028-05-20 19:15:45 – 19:35:45 | 81.74 | 170.29, -25.82 | 6.11831 | 7341.98 | 0.3, 120° |
| F08 | C8.5 | 2028-05-31 00:53:15 – 01:13:15 | 91.97 | 175.97, -17.52 | 0.928673 | 1114.41 | 0.25, 150° |

`flares.csv` has the same table with the unix times and t_ref of each flare.

**Flux.** The Flux keyword is the time-averaged flux over the 1200 s light curve (100–10000 keV), and the light curve has mean 1 over its time range, so MEGAlib gives the intended flux at every time. The spectrum file `Solar_spectrum.dat.gz` is the X4.8 shape; its integral is the X4.8 flux, 52.44269448 ph/cm²/s, and each flare's Flux is that times (GOES peak flux / X4.8).

**Simulation inputs.** Each directory is one source, in the convention of the GRBs: times relative to the flare's own t_ref (the flare start, the first row of its orientation cut; `sim_time_reference.txt`). The light curve (`*_lightcurve_shifted.dat`) and orientation file (`DC4_final_530km_3_month_with_slew_1sbins_GalacticEarth_SAA_cut_normed.ori`) run from 0 to 1200 s; the original light curve and the cut with absolute times are kept. The cuts are the 1 s rows of `DC4_final_530km_3_month_with_slew_1sbins_GalacticEarth_SAA.ori`; at the 15 s steps they are identical to `DC4_final_530km_3_month_with_slew_15sbins_GalacticEarth_SAA.ori`, which has livetime 15 s (no SAA) over every flare. The Sun is 0–44° off-axis and well above the Earth horizon during all flares.

**Automation.** The flares run in time mode on their own orientation cut: the flare is split into time chunks with equal expected photons, and t_ref is added back to the simulated times.

**Changes to the solar group's package.** One directory per flare (the package had all flares in one directory), times relative to each flare's own t_ref (the package's shifted edition used the start of the orientation file for all flares, which leaves times up to 7.9e6 s), the DC5 range-cut settings in the source files, an `EN` footer on the spectrum and the shifted light curves, and the spectrum gzipped. The model, fluxes, positions, polarization and orientation rows are unchanged. `scripts/solar/build_solar_sources.py` makes these directories from the package; `scripts/solar/generate_sources.py` (the solar group's generator) recreates the package.

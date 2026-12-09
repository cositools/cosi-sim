# Solar flare F07 (GOES M5.6, new in DC5) — DC5

**DC5 status:** new (Solar group)
**Time:** 2028-05-20T19:15:45Z – 2028-05-20T19:35:45Z (unix 1842462945 – 1842464145, day 81.74 of the orientation file), 1200 s
**Position:** the Sun at the flare midpoint, l = 170.2909 deg, b = -25.8231 deg (fixed during the flare)

## Model

The DC5 solar-flare model of the COSI Solar group: one spectral shape and one light-curve shape for all eight flares, scaled by the GOES class. The spectrum (100–10000 keV) is the sum of a nuclear de-excitation template, the 2.223 MeV neutron-capture line, a Vernazza annihilation/positronium template, a thermal tail and a three-power-law bremsstrahlung continuum, normalised for an X4.8 flare (Shih et al. 2009); all components scale linearly with the GOES peak-flux label relative to X4.8 (here 0.116667). The light curve is a Gaussian (σ = 115.3 s) centred at 600 s, mean 1 over the 1200 s. See `../README.md` and `scripts/solar/MODEL.txt`.

- Flux: 6.11831 ph/cm²/s (100–10000 keV), the time average over the flare; fluence 7341.98 ph/cm².
- Polarization: fraction 0.3, angle 120 deg (MEGAlib galactic convention), constant in time and energy.

## Light-curve flux

Correct: the Flux keyword is the time average over the 1200 s light curve, and the light curve has mean 1 over its own time range (checked), which is how MEGAlib normalises it.

## Simulation inputs

Times are relative to this flare's own t_ref = 1842462945.0 (the flare start, first row of the orientation cut), as for the GRBs: the light curve and the orientation file `DC4_final_530km_3_month_with_slew_1sbins_GalacticEarth_SAA_cut_normed.ori` run from 0 to 1200 s. Add t_ref to the simulated times afterwards. The automation does this by itself and splits the flare into time chunks with equal expected photons. Without the automation, simulate with `DC4_final_530km_3_month_with_slew_1sbins_GalacticEarth_SAA_cut_normed.ori`, gunzip `Solar_spectrum.dat.gz` first, and add t_ref to the times.

## References

- [Shih, Lin & Smith 2009, ApJL 698, L152 (2.223 MeV line and bremsstrahlung fluences)](https://doi.org/10.1088/0004-637X/698/2/L152)

_Source file follows the cosi-sim Source_Library conventions; select it in inputs.yaml as `DC5/sources/Solar/Solar_F07_M56`._

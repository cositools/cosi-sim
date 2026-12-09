# DC5 solar-flare sources

Eight solar flares, F01-F08, share one photon-spectrum shape and one Gaussian
light-curve shape. Each flare lasts 1200 s and peaks at elapsed 600 s.
The Sun position is fixed at each flare's midpoint. GOES class sets the flux
scale; polarization is constant within each event.

## Contents

```text
DC5_Sun_Source/
  README.md
  flare_manifest.csv                 Event times, positions, fluxes and polarization
  source_file/
    absolute/                        Absolute Unix UTC seconds
    shifted/                         Seconds since the common mission origin
  org_spectrum/
    generate_sources.py              Model and event settings at the top of this file
    MODEL.txt                        Equations, units, template origins and references
    lightcurve_shape.txt             Relative-time, mean-one Gaussian
    source_overview.pdf              Sun directions, light curve and photon spectra
    templates/                       Text nuclear, Vernazza, line and thermal bases
```

Each source folder contains 26 files in one flat directory: eight source
fragments, eight light curves, eight native 1-s orientation cuts, one shared
`Solar_spectrum.dat` and one `sim_time_reference.txt`.

## Event settings

Dates are in 2028 UTC. Flux is the 1200-s mean integrated over 100-10000 keV,
in ph cm^-2 s^-1. Galactic coordinates are listed in `flare_manifest.csv`.

| Event | GOES | Start | Stop | PF [%] | Native PA [deg] | Mean flux |
|---|---|---|---|---:|---:|---:|
| F01 | C9.5 | 03-01 03:17:15 | 03:37:15 | 0 | 0 | 1.0379283 |
| F02 | C4.8 | 03-11 08:54:31 | 09:14:31 | 30 | 30 | 0.52442694 |
| F03 | C1.0 | 03-23 19:23:27 | 19:43:27 | 30 | 60 | 0.10925561 |
| F04 | X4.8 | 04-01 23:26:26 | 23:46:26 | 21 | 45 | 52.442694 |
| F05 | C7.5 | 04-22 12:23:15 | 12:43:15 | 10 | 90 | 0.8194171 |
| F06 | C3.1 | 05-10 17:03:00 | 17:23:00 | 0 | 0 | 0.3386924 |
| F07 | M5.6 | 05-20 19:15:45 | 19:35:45 | 30 | 120 | 6.1183144 |
| F08 | C8.5 | 05-31 00:53:15 | 01:13:15 | 25 | 150 | 0.92867271 |

The spectrum file defines the energy-sampling shape. Each source's `.Flux`
sets the absolute photon rate. All component amplitudes scale linearly with
the numerical GOES peak-flux label relative to X4.8; shapes stay fixed.
This is a prescribed simulation scaling. PA uses the native MEGAlib `galactic`
convention; F04 native 45 deg corresponds to IAU PA 44.9982354 deg.
PA has no physical effect when PF=0.

## Source files and time reference

Use paths from the selected `absolute/` or `shifted/` source folder. Include a
fragment in a parent Cosima run that defines `Run DataChallenge`, for example:

```text
Include Solar_F04_X48.source
```

The parent run supplies geometry, physics, sky orientation and its stop clock.
For F04, the absolute edition uses `Solar_F04_X48_cut.ori` and stop clock
1838245586 s. The shifted edition uses `Solar_F04_X48_cut_normed.ori` and
stop clock 2758286 s.

The common origin is **t_ref = 1835487300.0 Unix s**, the first timestamp of
the full three-month orientation file (2028-03-01 01:35:00 UTC). The shifted
edition uses `t_shifted = t_absolute - t_ref`. Add t_ref once to recover
absolute event times; absolute-edition times already use Unix UTC seconds.
Each `sim_time_reference.txt` lists the complete event mappings.

Native orientation cuts preserve nine OG fields: time, X-axis latitude and
longitude, Z-axis latitude and longitude, altitude, and Earth-zenith latitude
and longitude. Each has 1201 boundary records spanning 1200 s.

## Recreate or adjust the inputs

Edit the settings at the top of `org_spectrum/generate_sources.py`:

- `PARAMETERS`: X4.8 mean component normalizations and continuum parameters.
- `EVENTS`: GOES classes, start times, fixed Sun coordinates, PF and PA.
- `DURATION_S`, `T_REF`: common duration and mission time origin.

From this package root, with Python and NumPy installed:

```bash
python org_spectrum/generate_sources.py --output regenerated
```

The script recreates the two source folders and `flare_manifest.csv` in a new
output directory. It uses the supplied text templates, LC shape and native
orientation cuts; configuration files and IDL are not required.
Changes to event dates require matching Sun directions and orientation cuts.
The frozen line and thermal bases retain the documented centroid, width and
temperature. See `org_spectrum/MODEL.txt` for the formulas and template units.

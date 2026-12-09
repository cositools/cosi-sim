# Automated simulation pipeline (SLURM)

Two scripts run the full cosi-sim workflow for a list of library sources, from directory setup to the final SAA-cut FITS file:

| Script | Runs in | Does |
|---|---|---|
| `setup_sims.py` | MEGAlib / cosi-sim environment | makes `<sim_root>/<class>/<source>/` with `inputs.yaml`, `cosipy_inputs.yaml`, `Sources/`, `Simulations/sim_<i>/` and the job scripts |
| `run_pipeline.py` | any `python3` (standard library only) | submits the jobs, checks them, resubmits failures, runs mimrec, the overflow filter and cosipy, and copies the final file |

Everything that is specific to you (paths, environments, SLURM settings) is in one config file, `pipeline_config.yaml`.

## Quick start

```bash
cp pipeline_config.yaml my_config.yaml        # fill in your paths
cp templates/inputs.yaml templates/cosipy_inputs.yaml /my/templates/   # or use your own

# 1. Set up (in the MEGAlib environment, where cosi_sim is installed):
python setup_sims.py -c my_config.yaml --list sources.txt --dry-run   # check the list
python setup_sims.py -c my_config.yaml --list sources.txt

# 2. Submit and follow:
python run_pipeline.py submit /path/to/simulations
cat /path/to/simulations/pipeline_status.txt         # every source: stage, last message
python run_pipeline.py status /path/to/simulations   # with live checks of the sim outputs
```

`<sim_root>/pipeline_status.txt` has one line per source with its mode, stage, number of resubmissions, the time of the last change and the last message. Sources with a problem come first (`failed_*` stages, `error` when a post-processing job stopped, `post_not_submitted`, `cancelled`), then the ones that are running or waiting, then the ones only set up, then `done`. The file is rewritten by `setup_sims.py`, by every `run_pipeline.py` command that changes a source and by each post-processing job, so it is always current (a job that SLURM kills, e.g. at its time limit, cannot record that; its source stays at the last stage it reached). For a source with a problem, see `<run_dir>/check_report.txt`, `logs/` and the history in `automation.json`.

`sources.txt` has one library path per line; `#` starts a comment, and an optional second word forces the mode:

```
DC5/sources/Galactic/cygX3
DC5/sources/Galactic/magnetar2
DC5/sources/GRBs/bn081207680
DC5/sources/ParticleEvents/LOCLPAR0000
DC5/sources/Galactic/1RXSJ170849   flux
```

Sources can also be given on the command line instead of `--list`.

## The modes

The mode is chosen from the library source file:

| Mode | When | Simulation | Notes |
|---|---|---|---|
| `time` | every source that is not a burst or particle event (solar flares included) | `num_sims` time chunks, one array task each | orientation bins from `cosi_sim.pipeline.make_orientation_bins`, as `run_parallel_sims.py` (+1 chunk if the orientation file does not divide evenly). Light curves: see [Light curves](#light-curves) |
| `flux` | only if given in the source list, or for a repeating light curve whose time chunks cannot work (setup says why) | `num_sims` runs of the full exposure | every `.Flux` in the copied source file is divided by `num_sims` (the library file is not changed) |
| `grb` | source under a `GRBs/` category | one job | uses the `*_normed.ori` in the source directory |
| `acs` | source under a `ParticleEvents*` category | one job | as `grb`, with `PreTriggerMode EveryEventWithHits` and no revan; see [Particle events](#particle-events-acs) |

Each sim runs exactly the steps of `run_sims.py`: `define_sim()`, `run_cosima(seed=random)` (the seed is saved in `cosima_seed.txt`), `run_revan(geo_file=revan_geometry)`. The `New Modulo` line that cosima prints at every repeat of a repeating light curve is left out of the terminal output.

## Sources with several components

A source whose file has more than one component and a repeating light curve (e.g. `DC4/sources/Galactic/Crab`: the nebula and three pulsar components; `DC5/sources/Galactic/PSRB1509`: three pulsed bands) is split automatically. Each component is set up as its own run, `<class>/<source>__<component>`, with only that component in its source file and its own mode and chunking: a mode after the source in the source list applies to every component, otherwise each component runs in time chunks.

The run `<class>/<source>` combines them. It has no simulations of its own; `submit` submits its components (also when you give only `<class>/<source>`), and `status`, `check`, `resubmit` and `cancel` on it act on the components. Each component's post-processing job only checks its sims (resubmitting failures). The last component to finish runs the combined steps in `<class>/<source>`: `merge` (a tra file listing the tra files of every sim of every component), then mimrec + overflow filter, plots, cosipy and copy as for any other source, so there is one extracted tra file and one final file for the source. If a component is resubmitted, the combined steps run again once it is done. To run them by hand: `run_pipeline.py finish <class>/<source>`.

## Log size limit

Every simulation job runs under `watch_logs.py`, which adds up the sizes of the job's cosima/revan terminal output and its SLURM output and error files every 10 s. Above `slurm.max_log_size` (default `1G` per job; `null` turns it off) the job is stopped and the reason is written to `Output/log_limit_exceeded.txt` in the sim directory. The check reports such sims, and they are not resubmitted automatically (stage `failed_log_limit`): look at the terminal output, fix the cause, then `run_pipeline.py resubmit <run_dir>`.

## Particle events (ACS)

Particle events (e.g. `DC5/sources/ParticleEvents/`) are for the ACS (BGO shield) light curves. In `acs` mode the event is simulated like a burst, with the geometry of the inputs template and `PreTriggerMode EveryEventWithHits` in the Cosima source file, so events with hits only in the BGO shields are kept. There is no revan, mimrec or cosipy: `finish` checks that the time-fixed `fixed_times.inc1.id1.sim.gz` is complete and copies it to `<products_dir>/ACS/<class>/<event>.inc1.id1.sim.gz`.

With `particle_germanium: true` in the config, `setup_sims.py` also sets up every particle event in `grb` mode (standard trigger criteria), in `<sim_root>/<class>_Ge/<event>`. That run goes through the full chain (revan, mimrec, cosipy), so the event is in the Compton data as well. The default is `false` (ACS only).

Particle events are bright (many electrons, each tracked through the spacecraft), so both runs are split into `particle_event_jobs` flux chunks (default 100): every job simulates the whole event with the intensity divided by that number (the `AP` values of the copied beam file, and any `Flux`), with its own seed. This is statistically the same as one run at the full intensity. The germanium chunks are combined like flux chunks of any source; the ACS chunks are merged into one `.sim.gz` file, in time order, with new event IDs and the total number of simulated events. The wall time per chunk is `slurm.grb_time`.

## Light curves

**Times relative to t_ref.** MEGAlib has trouble with light curves at large absolute times: short bursts, and repeating light curves with periods below ~0.86 s (the number of repeats is stored in a 32-bit integer). Such library sources have a `sim_time_reference.txt` (made with `python -m cosi_sim.pipeline.time_reference`). Burst light curves are stored in times t − t_ref (`*_shifted.dat`), with each burst's own t_ref: the first orientation row kept for it, so the burst starts within the first second. Small times are needed because cosima finds the next photon time in a sloped light-curve bin by solving a quadratic in absolute time (ns); at large times the solution falls on a coarse grid, and a bright burst then emits photon after photon at the same time without the simulation advancing. Repeating light curves hold one cycle starting at 0 and are used as they are, so the first cycle starts at t_ref (the first orientation time). In any mode, these sources are simulated in t − t_ref:
- **GRBs, particle events and other sources with their own orientation cut** (a single `*_normed.ori` in the source directory) use that file. A source with its own cut that is not a burst (the DC5 solar flares) runs in `time` mode over its cut: its light curve covers the cut, and it gets `num_sims` time chunks with equal expected photons (see below), or flux chunks with `flux` in the source list.
- **Other sources** use the template orientation file shifted by t_ref. It is written once to `<sim_root>` and shared.

Each job then runs `modify_sim_times(..., t_ref)`, so the events get their absolute times back, and revan, mimrec and cosipy work on `fixed_times`.

**Time chunks for light curves that do not repeat.** MEGAlib scales a light curve so that its mean over the light curve's time range is 1, so `Flux` is the time-averaged flux. `cosi_sim.pipeline.lightcurve_chunks` cuts such a source into `num_sims` time chunks:
- each chunk has its own light curve (cut to the chunk) and its own flux, `Flux` × (light-curve mean over the chunk) / (mean over the whole light curve), so the chunks add up to the source;
- the chunk boundaries give every chunk the same expected number of photons, so the jobs take about the same time and times without emission get no chunk (a nova outburst of a few hours is split into `num_sims` short chunks);
- components without a light curve get a flat one over the chunk;
- the chunks run in times t − t_ref (t_ref = first orientation time) and `modify_sim_times` adds t_ref back, because MEGAlib's search for the next emission time loses precision at unix times when photons arrive quickly.

Each `Simulations/sim_<i>` holds the chunk's `GalacticScan.ori` and `Sources/` (source file and light curves). Each job only reads its own short light curve, which is much faster than a flux chunk that walks the whole light curve.

**Time chunks for repeating light curves.** A repeating light curve gets the standard `num_sims` time chunks. cosima starts a light curve at its first time stamp, so each chunk gets its own light curve that starts at the chunk start, with the phase of the repeated light curve at that time (`cosi_sim.pipeline.lightcurve_chunks.write_repeating_chunks`): if the period is shorter than the chunk, one period, still repeating, with the unchanged `Flux`; otherwise the light curve over the chunk, not repeating, with `Flux` × (mean over the chunk) / (mean over the period). Each chunk runs in its own times, from its start (orientation rows and light curve from 0), and the job adds t_ref + chunk start back (`time_offset.txt` in the sim directory), so the times stay small and the phase is exact. Each repeating light curve must start at 0, and a source cannot mix repeating and non-repeating light curves (sources with several components are split, see above); otherwise `setup_sims.py` uses flux chunks and says why. Put `flux` after the source in the source list to use flux chunks anyway.

**Start and stop times.** A light curve that does not repeat must have the same start and stop times as the orientation file of the simulation. For bursts (`grb` mode), it must lie inside it. A repeating light curve must not need more than 2^31 repeats to reach the orientation times. Otherwise `setup_sims.py` skips the source and says why (also with `--dry-run`); `Setup.setup_srcs()` stops with the same error.

## What happens after `submit`

For each source, `submit` sends the simulation job (array or single) and a post-processing job that waits for it with `--dependency=afterany`. No job sits idle polling the queue. The post-processing job runs `run_pipeline.py finish <run_dir>`:

1. **check**: each sim must have `<name>.inc1.id1.tra.gz` and a revan terminal output ending with "Event reconstruction finished" (the `check_revan_parallel` criteria). Failed sims are resubmitted automatically as a smaller array, together with a new post-processing job, up to `slurm.max_retries` times. The result is in `check_report.txt`.
2. **mimrec**: in the MEGAlib environment, `run_mimrec(extract_root=True)` on the combined tra file, then `OverflowFilter.py`.
3. **plots**: in the MEGAlib environment, `plot_spectrum`, `plot_lc` and `plot_image` from the mimrec extraction. The figures (`spectra.pdf`, `LCs.pdf`, `sim_image.png`) go to `<products_dir>/Images/<class>/<source>/`. If a plot fails, the history says so and the pipeline continues; `finish` makes the missing plots later.
4. **cosipy**: in the cosipy environment, `UnBinnedData.read_tra` and `cut_SAA_events`. If the events are not in time order (flux chunks, combined components), they are sorted by time first, so the final file is always time ordered.
5. **copy**: the `*_with_SAAcut` file goes to `products_dir`.

Each environment is sourced in a fresh login shell, as after logging in again, so the environment you submitted from does not carry over (your `~/.bashrc` is loaded, as at a normal login). Progress is stored in `<run_dir>/automation.json`. Logs are in `<run_dir>/logs/`.

## Commands

```bash
python run_pipeline.py submit   <dirs> [--max-jobs N | --no-queue | --chain] [--dry-run] [--force]
python run_pipeline.py fill     <sim_root>
python run_pipeline.py status   <dirs>
python run_pipeline.py check    <dirs>
python run_pipeline.py finish   <run_dir> [--from check|mimrec|plots|cosipy|copy] [--no-resubmit]   # acs: check|copy
python run_pipeline.py resubmit <run_dir> [--all]
python run_pipeline.py cancel   <dirs>
```

`<dirs>` can be source directories or any directory above them (the simulation root, a class directory).

- `--max-jobs N` (or `slurm.max_jobs` in the config) turns on rolling submission, below. `--no-queue` ignores `slurm.max_jobs` and submits everything at once.
- `--chain` starts each source's sims only after the previous source's sims have ended. This limits how many jobs *run* at once, but all chained jobs are still *submitted* (pending), so it does not help with a limit on submitted jobs such as Palmetto's.
- `finish` can be run by hand (e.g. on an interactive node). It continues from the first step that has not completed; for a source finished before the plots step existed, it makes only the plots.
- `resubmit` resubmits only the failed sims, plus a new post-processing job, and resets the automatic retry count.

## Scratch space

The per-job `Simulations/` directories hold most of the data (`.sim` and `.tra` files of every job). To keep them off your project space, set `scratch_root` in the config:

```yaml
scratch_root: "/scratch/<user>/DC5"
```

`setup_sims.py` then writes `Simulations/` and `logs/` of each source to `<scratch_root>/<class>/<source>/`, and the run directory holds links to them. Everything else (inputs, `Sources/`, `Output/` with the mimrec and cosipy files, `automation.json`) stays in `sim_root`, and all commands work as before. GRB and particle-event runs have no `Simulations/`; only their `logs/` go to scratch. Without `scratch_root` nothing changes.

Scratch is usually purged after some time without access (check your cluster's policy): let a source finish (including resubmissions) before then. Once its final file is in `products_dir`, its scratch directory can be deleted. If a source's scratch files were purged before it finished, set it up again with `--force`.

## Rolling submission (job limits)

SLURM clusters usually cap how many jobs one user can have pending + running, and every array task counts. On Palmetto 2 the `normal` QOS of the `work1` partition has `MaxSubmitPU = 3000`, so with `num_sims: 1000` (about 1002 jobs per source) only two sources fit at once; a third `sbatch` is rejected. Check your cluster with:

```bash
scontrol show partition work1 | grep -i qos
sacctmgr show qos format=name%20,maxsubmitpu,maxjobspu
```

Set `slurm.max_jobs` a little below that limit (e.g. 2900, leaving room for resubmissions and interactive jobs) and submit everything once:

```bash
python run_pipeline.py submit /path/to/simulations
```

The sources go into a queue file, `<sim_root>/pipeline_queue.json`, and are submitted in order while your total job count (`squeue`, all your jobs) stays at or below `max_jobs`. A smaller source, such as a GRB, can go ahead of a large one that does not fit yet. Each post-processing job submits the next waiting sources once its own sims have left the queue (after the check step), and again when it ends. There is no polling: at most two `squeue` calls per post-processing job.

Waiting sources show as `waiting` in `status`. If none of a queue's sources is running (e.g. your other jobs used the whole budget when you submitted), nothing will submit the waiting ones; `status` then tells you to run `run_pipeline.py fill <sim_root>`. `cancel` on a waiting source removes it from the queue.

`max_jobs` is saved with each source when `setup_sims.py` runs, and `submit` uses the value of the sources it is about to submit (sources already submitted or finished are ignored). So if you turn on rolling submission after setting some sources up, either rerun `setup_sims.py --force` for the ones not yet submitted, or pass `--max-jobs 2900` to `submit`.

## Notes

- `setup_sims.py` refuses to redo a source that is already set up unless `--force` is given (this deletes its `Simulations/`).
- Library files stored as `.dat.gz` (thin-disk maps, magnetar light curves, particle-event beams) are gunzipped in place in the source library, as `setup_srcs()` needs them unzipped.
- The generated `run_sims.py`, `post_megalib.py`, `post_cosipy.py` and `*.sh` files are plain scripts that can be read, edited or run by hand.

#!/usr/bin/env python3
"""
Set up cosi-sim simulation directories for a list of library sources.

    python setup_sims.py -c pipeline_config.yaml DC4/sources/Galactic/cygX3 ...
    python setup_sims.py -c pipeline_config.yaml --list sources.txt
    python setup_sims.py -c pipeline_config.yaml --list sources.txt --dry-run

Run it in the environment where cosi_sim is installed (the MEGAlib environment).
A source list file has one library path per line, optionally followed by a mode
(time, flux, grb or acs) to override the automatic choice; '#' starts a comment.

For each source this writes <sim_root>/<class>/<name>/ with:
    inputs.yaml, cosipy_inputs.yaml   from your templates, with the per-source keys set
    Sources/                          from Setup.setup_srcs() (= run_sim_setup.py)
    Simulations/sim_<i>/              one directory per job, as run_parallel_sims.py
                                      (with scratch_root: Simulations/ and logs/ are links
                                      to <scratch_root>/<class>/<name>/)
    Output/<name>.inc1.id1.tra.gz     list of the per-job tra files, as run_parallel_sims.py
    run_sims.py                       cosima + revan for one job
    slurm_array_job.sh | grb_job.sh   the simulation job
    post_megalib.py, post_cosipy.py   mimrec + overflow filter; cosipy + SAA cut
    post_plots.py                     spectrum, light curve and image plots
    postprocess.sh                    runs run_pipeline.py finish
    automation.json                   settings and progress, used by run_pipeline.py

Modes (chosen automatically):
    grb   source under a GRBs/ category: one run with the time-shifted (normed)
          orientation file in the source directory.
    acs   source under a ParticleEvents* category (particle events for the ACS): one run
          as for grb, with PreTriggerMode EveryEventWithHits in the Cosima source file (keeps
          events with hits only in the BGO shields) and without revan; the .sim.gz file is
          the product (copied to <products_dir>/ACS/<class>/).
          With particle_germanium: true in the config, each such source is also set up
          in grb mode with the standard geometry in <sim_root>/<class>_Ge/<name>, so the
          event is in the Compton (germanium) data as well.
    time  everything else: the exposure split into num_sims time chunks
          (cosi_sim.pipeline.make_orientation_bins, as run_parallel_sims.py).
          A repeating light curve gets a light curve per chunk that starts at the chunk start
          with the right phase (one period, or the light curve over the chunk if the period
          is longer), and each such chunk runs in times from its own start.
          A light curve that does not repeat is cut into the chunks
          (cosi_sim.pipeline.lightcurve_chunks): each chunk gets its own light curve and
          flux (Flux x chunk mean / mean of the light curve), and the chunks are chosen
          with equal expected photons, so times without emission get no chunk.

A source with more than one component and a repeating light curve (e.g. DC4 Crab)
is split: each component is set up as its own run in <sim_root>/<class>/<name>__<component>
(only that component in its source file; its own mode and chunking, the source-list mode
applies to all), and <sim_root>/<class>/<name> combines them: when all components are checked,
its post-processing makes one tra file of all their sims and runs mimrec, plots, cosipy and copy.

Sources with normalized times (a sim_time_reference.txt in the library
directory, see cosi_sim.pipeline.time_reference) are simulated in times t - t_ref
in every mode: sources with their own orientation cut in the library directory (a single
*_normed.ori: GRBs, particle events, solar flares) with that file, other sources with the
template orientation file shifted by t_ref (written once to <sim_root>). Each job then adds
t_ref back with modify_sim_times and runs revan on fixed_times. A source with its own cut
that is not a burst (e.g. a solar flare) runs in time mode over that cut: time chunks with
equal expected photons over its light curve.

A light curve that does not repeat must have the same start and stop times as the
orientation file (bursts: lie inside it), and a repeating light curve must not need more
than 2^31 repeats to reach the orientation times; otherwise the source is skipped with an error.

Then submit with:  python run_pipeline.py submit <sim_root or run dirs>
"""

import argparse
import glob
import gzip
import json
import os
import re
import shutil
import sys

import yaml

import cosi_sim
from cosi_sim.pipeline.sim_setup import Setup
from cosi_sim.pipeline import source_list
from cosi_sim.pipeline.make_orientation_bins import make_bins
from cosi_sim.pipeline.lightcurve_chunks import LightCurveError, write_chunks, write_repeating_chunks
from cosi_sim.pipeline.time_reference import (check_lightcurves, lightcurve_time_range, lightcurves,
                                             orientation_time_range, read_time_reference,
                                             write_shifted_orientation)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_pipeline import STATE_FILE, AUTOMATION_DIR, now, load_state, save_state, POST_PLOTS_PY  # noqa: E402

LIBRARY = os.path.join(os.path.dirname(cosi_sim.__file__), "Source_Library")

REQUIRED_CONFIG = ["sim_root", "products_dir", "inputs_template", "cosipy_template",
                   "megalib_env", "cosipy_env", "revan_geometry", "overflow_filter", "num_sims"]
SLURM_DEFAULTS = {"extra_directives": [], "sim_time": "0:55:00", "sim_mem": "3G",
                  "flux_time": "0:55:00", "flux_mem": "3G", "grb_time": "2:00:00", "grb_mem": "8G",
                  "post_time": "12:00:00", "post_mem": "32G", "start_jitter": 60,
                  "array_throttle": None, "max_retries": 2, "max_jobs": None, "max_log_size": "1G"}


class SetupError(Exception):
    pass


# ---------------------------------------------------------------------------
# Config and inputs
# ---------------------------------------------------------------------------

def load_config(path):
    with open(path) as f:
        cfg = yaml.safe_load(f)
    missing = [k for k in REQUIRED_CONFIG if cfg.get(k) in (None, "")]
    if missing:
        sys.exit("Config %s is missing: %s" % (path, ", ".join(missing)))
    cfg.setdefault("output_label", "{source}_3months_unbinned_data_filtered")
    cfg.setdefault("grb_output_label", "{source}_unbinned_data_filtered")
    cfg.setdefault("grb_orientation_file", None)
    cfg.setdefault("grb_time_reference", None)
    cfg.setdefault("particle_germanium", False)
    cfg.setdefault("particle_event_jobs", 100)
    cfg.setdefault("scratch_root", None)
    if cfg.get("bgo_geometry_file"):
        print("NOTE: bgo_geometry_file is no longer used: acs runs use the geometry of the inputs template "
              "and keep BGO-only events with PreTriggerMode %s." % ACS_PRE_TRIGGER_MODE)
    cfg.setdefault("class_map", {})
    cfg["class_map"] = cfg["class_map"] or {}
    cfg.setdefault("orchestrator_python", "python3")
    slurm = dict(SLURM_DEFAULTS)
    slurm.update(cfg.get("slurm") or {})
    cfg["slurm"] = slurm
    for key in ["sim_root", "scratch_root", "products_dir", "inputs_template", "cosipy_template", "megalib_env",
                "cosipy_env", "revan_geometry", "overflow_filter", "grb_orientation_file"]:
        if cfg.get(key):
            cfg[key] = os.path.abspath(os.path.expanduser(cfg[key]))
    if cfg["scratch_root"] and os.path.realpath(cfg["scratch_root"]) == os.path.realpath(cfg["sim_root"]):
        cfg["scratch_root"] = None                      # same place: nothing to link
    return cfg


def check_paths(cfg, template):
    """Fail early on paths that do not exist (before writing 1000 directories)."""
    problems = []
    for key in ["inputs_template", "cosipy_template", "megalib_env", "cosipy_env",
                "revan_geometry", "overflow_filter"]:
        if not os.path.exists(cfg[key]):
            problems.append("config %s: %s" % (key, cfg[key]))
    for key in ["geometry_file", "orientation_file"]:
        if not os.path.exists(str(template.get(key))):
            problems.append("inputs template %s: %s" % (key, template.get(key)))
    for key in ["revan_config", "mimrec_config"]:
        value = str(template.get(key))
        if value != "none" and not os.path.exists(value):
            problems.append("inputs template %s: %s" % (key, value))
    with open(cfg["cosipy_template"]) as f:
        ori = yaml.safe_load(f).get("ori_file")
    if not os.path.exists(str(ori)):
        problems.append("cosipy template ori_file: %s" % ori)
    if problems:
        sys.exit("These paths do not exist:\n  " + "\n  ".join(problems))
    if template.get("run_nuc"):
        sys.exit("inputs template has run_nuc: True. The nuclearizer (2016 balloon data) is not part of "
                 "this automated workflow; set run_nuc: False.")


def read_source_list(args):
    entries = [(s, None) for s in args.sources]
    if args.list:
        with open(args.list) as f:
            for line in f:
                line = line.split("#")[0].strip()
                if not line:
                    continue
                parts = line.split()
                mode = parts[1] if len(parts) > 1 else None
                entries.append((parts[0], mode))
    for src, mode in entries:
        if mode not in (None, "time", "flux", "grb", "acs"):
            sys.exit("Unknown mode '%s' for %s (use time, flux, grb or acs)." % (mode, src))
    return [(src.strip("/"), mode) for src, mode in entries]


def yaml_value(value):
    if isinstance(value, bool):
        return "True" if value else "False"
    return json.dumps(value)      # JSON strings, numbers and lists are valid YAML


def set_yaml_keys(text, values):
    """Set top-level keys in a YAML text, keeping comments and layout."""
    for key, value in values.items():
        pattern = re.compile(r"^(%s:[ \t]*)([^#\n]*?)([ \t]*#.*)?$" % re.escape(key), re.M)
        if pattern.search(text):
            text = pattern.sub(lambda m: m.group(1) + yaml_value(value) + (m.group(3) or ""), text, count=1)
        else:
            text = text.rstrip("\n") + "\n%s: %s\n" % (key, yaml_value(value))
    loaded = yaml.load(text, Loader=yaml.FullLoader)
    for key, value in values.items():
        if loaded.get(key) != value:
            raise SetupError("could not set %s in yaml (got %r)" % (key, loaded.get(key)))
    return text


# ---------------------------------------------------------------------------
# Source inspection
# ---------------------------------------------------------------------------

def library_source_file(src):
    return os.path.join(LIBRARY, src, os.path.basename(src) + ".source")


def active_lines(path):
    with open(path) as f:
        return [l for l in f if l.strip() and not l.lstrip().startswith("#")]


def lightcurve_flags(path, component=None):
    """Repeat flags (True/False) of the active Lightcurve lines of a source file (or of one component)."""
    flags = []
    for line in active_lines(path):
        m = re.match(r"\s*(\S+)\.Lightcurve\s+File\s+(\S+)", line)
        if m and component in (None, m.group(1)):
            flags.append(m.group(2).lower() == "true")
    return flags


def source_components(path):
    """Names of the components (<run>.Source <name> lines) of a source file, in order."""
    names = []
    for line in active_lines(path):
        m = re.match(r"\s*\S+\.Source\s+(\S+)", line)
        if m and m.group(1) not in names:
            names.append(m.group(1))
    return names


def split_components(src):
    """Components to simulate separately, or [] to simulate the source as one run.

    A source with more than one component and a repeating light curve is split: each
    component is simulated as its own run (with its own mode and chunking) and the events
    are combined afterwards. One source file with several repeating light curves (and
    possibly a steady component) can neither be cut into time chunks nor run quickly in
    flux chunks.
    """
    lib_file = library_source_file(src)
    names = source_components(lib_file)
    return names if len(names) > 1 and any(lightcurve_flags(lib_file)) else []


def keep_component(path, component, components):
    """Reduce a copied source file to one component (drops the lines of the others)."""
    others = set(components) - {component}
    kept = []
    for line in open(path):
        split = line.split()
        if split and not line.lstrip().startswith("#"):
            if split[0].split(".")[0] in others:
                continue
            if split[0].endswith(".Source") and len(split) > 1 and split[1] in others:
                continue
        kept.append(line)
    with open(path, "w") as f:
        f.writelines(kept)


def check_repeating_for_time_chunks(source_file, ori_range, component=None):
    """Problems with simulating the repeating light curves of a source in time chunks.

    cosima starts each chunk at its first orientation time and moves the start to the first
    light-curve time if that is later, and when a repeating light curve wraps around it
    restarts at x = 0 (MFunction::FindX). So each repeating light curve must start at 0, and
    the orientation times of the simulation must not be earlier than that.
    """
    problems = []
    lc_dir = os.path.dirname(os.path.abspath(source_file))
    only = component
    for component, repeats, name in lightcurves(source_file):
        if not repeats or only not in (None, component):
            continue
        t0, _ = lightcurve_time_range(os.path.join(lc_dir, name))
        if t0 != 0:
            problems.append("%s: light curve %s starts at %r s; a repeating light curve must start at 0"
                            % (component, name, t0))
        elif ori_range[0] < 0:
            problems.append("%s: the orientation times start at %r s, before the light curve (0 s)"
                            % (component, ori_range[0]))
    return problems


def detect_mode(src):
    parts = src.split("/")
    if any(p.startswith("ParticleEvents") for p in parts[:-1]):
        return "acs"
    if "GRBs" in parts[:-1]:
        return "grb"
    return "time"          # also for repeating light curves (flux only if their time chunks cannot work)


def class_name(src, cfg):
    parts = src.split("/")
    if "sources" in parts[:-1]:
        category = parts[parts.index("sources") + 1]
    else:
        category = parts[-2] if len(parts) > 1 else "Other"
    if category == os.path.basename(src):
        category = "Other"
    return cfg["class_map"].get(category, category)


def referenced_files(src):
    """Data files a library source file points to (spectra, maps, light curves)."""
    files = []
    for line in active_lines(library_source_file(src)):
        split = line.split()
        if len(split) < 3:
            continue
        if split[0].endswith(".Spectrum") and split[1] == "File":
            files.append(split[2])
        elif split[0].endswith(".Beam") and split[1] in ("FarFieldNormalizedEnergyBeamFluxFunction",
                                                         "FarFieldFileZenithDependent"):
            files.append(split[2])
        elif split[0].endswith(".Lightcurve") and len(split) >= 4:
            files.append(split[3])
    return files


def gunzip_library_files(src, dry_run=False):
    """Some library maps and light curves are stored as .dat.gz; setup_srcs needs them unzipped."""
    done = []
    for name in referenced_files(src):
        path = os.path.join(LIBRARY, src, name)
        if os.path.exists(path):
            continue
        if not os.path.exists(path + ".gz"):
            raise SetupError("library file %s does not exist" % path)
        if not dry_run:
            try:
                with gzip.open(path + ".gz", "rb") as fin, open(path, "wb") as fout:
                    shutil.copyfileobj(fin, fout)
            except OSError as err:
                raise SetupError("cannot gunzip %s.gz in the library (%s); gunzip it by hand" % (path, err))
        done.append(name)
    return done


def own_orientation(src):
    """The source's own orientation cut in t - t_ref (the single *_normed.ori in its library
    directory), or None."""
    normed = sorted(glob.glob(os.path.join(LIBRARY, src, "*_normed.ori")))
    return normed[0] if len(normed) == 1 else None


def grb_inputs(src, cfg):
    lib_dir = os.path.join(LIBRARY, src)
    ori = own_orientation(src)
    if ori:
        pass
    elif cfg["grb_orientation_file"]:
        ori = cfg["grb_orientation_file"]
    else:
        raise SetupError("no *_normed.ori in %s and no grb_orientation_file in the config" % lib_dir)
    t_ref = read_time_reference(lib_dir)
    if t_ref is None:
        t_ref = cfg["grb_time_reference"]
    if t_ref is None:
        raise SetupError("no t_ref in %s/sim_time_reference.txt; make the burst inputs with "
                         "python -m cosi_sim.pipeline.time_reference --ori <1 s orientation file> %s" % (lib_dir, lib_dir))
    return ori, float(t_ref)


def normed_orientation(template_ori, t_ref, sim_root, dry_run=False):
    """The template orientation file shifted by t_ref, shared by all normalized sources of a sim_root."""
    stem = os.path.splitext(os.path.basename(template_ori))[0]
    tag = "%d" % t_ref if t_ref == int(t_ref) else repr(t_ref)
    path = os.path.join(sim_root, "%s_normed_%s.ori" % (stem, tag))
    if dry_run:
        return path
    expected = orientation_time_range(template_ori)[0] - t_ref
    if os.path.exists(path) and abs(orientation_time_range(path)[0] - expected) < 1e-3:
        return path
    os.makedirs(sim_root, exist_ok=True)
    tmp = path + ".tmp%d" % os.getpid()
    write_shifted_orientation(template_ori, tmp, t_ref)
    os.replace(tmp, path)
    print("    wrote %s (orientation file in t - t_ref)" % path)
    return path


def is_particle_event(src):
    return any(p.startswith("ParticleEvents") for p in src.split("/")[:-1])


def scale_intensities(sources_dir, n):
    """Divide every .Flux and the intensities (AP values) of every beam file of the copied
    source files by n (flux chunks of a particle event: intensity in the beam file)."""
    changes = []
    for path in sorted(glob.glob(os.path.join(sources_dir, "*.source"))):
        for line in active_lines(path):
            split = line.split()
            if len(split) >= 3 and split[0].endswith(".Beam") and split[1] == "FarFieldNormalizedEnergyBeamFluxFunction":
                beam = split[2] if os.path.isabs(split[2]) else os.path.join(sources_dir, split[2])
                lines = open(beam).readlines()
                n_ap = 0
                for k, l in enumerate(lines):
                    t = l.split()
                    if t and t[0] == "AP":
                        lines[k] = "%s %.6e\n" % (" ".join(t[:-1]), float(t[-1]) / n)
                        n_ap += 1
                with open(beam, "w") as f:
                    f.writelines(lines)
                changes.append({"file": os.path.basename(beam), "keyword": split[0], "values": n_ap})
    try:
        changes += scale_fluxes(sources_dir, n)
    except SetupError:
        pass                                   # no Flux keyword (local events: intensity in the beam file)
    if not changes:
        raise SetupError("no .Flux keyword or beam file intensity found in %s" % sources_dir)
    return changes


def scale_fluxes(sources_dir, num_sims):
    """Divide every .Flux in the copied source files by num_sims (flux chunks)."""
    changes = []
    pattern = re.compile(r"^(\s*)(\S+\.Flux)(\s+)(\S+)(.*)$")
    for path in sorted(glob.glob(os.path.join(sources_dir, "*.source"))):
        lines = open(path).readlines()
        for k, line in enumerate(lines):
            m = pattern.match(line.rstrip("\n"))
            if not m or line.lstrip().startswith("#"):
                continue
            old = float(m.group(4))
            new = old / num_sims
            lines[k] = "%s%s%s%.6e%s\n" % (m.group(1), m.group(2), m.group(3), new, m.group(5))
            changes.append({"file": os.path.basename(path), "keyword": m.group(2), "flux": old, "scaled": new})
        with open(path, "w") as f:
            f.writelines(lines)
    if not changes:
        raise SetupError("flux mode, but no .Flux keyword found in %s" % sources_dir)
    return changes


# ---------------------------------------------------------------------------
# Generated scripts
# ---------------------------------------------------------------------------

def sbatch_header(cfg, job_name, time, mem, log_name, array=None):
    lines = ["#!/bin/bash",
             "#SBATCH --time=%s" % time,
             "#SBATCH -o logs/%s" % log_name.replace("KIND", "output"),
             "#SBATCH -e logs/%s" % log_name.replace("KIND", "error")]
    if array:
        lines.append("#SBATCH --array=%s" % array)
    lines += ["#SBATCH --job-name=%s" % job_name,
              "#SBATCH --ntasks=1",
              "#SBATCH --mem-per-cpu=%s" % mem]
    lines += ["#SBATCH %s" % d for d in cfg["slurm"]["extra_directives"]]
    return "\n".join(lines) + "\n"


def source_env(env_script):
    env_dir, env_file = os.path.split(env_script)
    return "cd %s\nsource %s\n" % (env_dir, env_file)


CHUNK_TIME_OFFSET = "time_offset.txt"     # in a sim directory: the time to add to the simulated times
ACS_PRE_TRIGGER_MODE = "EveryEventWithHits"     # acs mode: keep events with hits only in the BGO shields


def run_sims_py(cfg, t_ref, file_name, chunk_sources=False, revan=True, pre_trigger_mode=None):
    text = ("# Simulation job (cosima%s), written by setup_sims.py.\n" % (" + revan" if revan else "")
            + "import os, random\n"
            "from cosi_sim.pipeline.simulate import Simulate\n\n"
            "instance = Simulate(\"inputs.yaml\")\n")
    if chunk_sources:
        text += ("# Light-curve time chunk: use this chunk's Sources/ (its own light curve and flux):\n"
                 "instance.run_dir = os.getcwd()\n")
    text += ("seed = random.randint(0, 2**31 - 1)\n"
            "with open(\"cosima_seed.txt\", \"w\") as f:\n"
            "    f.write(\"%d\\n\" % seed)\n"
            + ("instance.define_sim(pre_trigger_mode=%r)\n" % pre_trigger_mode if pre_trigger_mode
               else "instance.define_sim()\n")
            + "# cosima prints a line at every repeat of a repeating light curve (MFunction::FindX):\n"
            "instance.run_cosima(seed=seed, drop_lines=[\"New Modulo\"])\n")
    if t_ref is not None:
        text += ("\n# Shift the sim times back to absolute times (the run used t - t_ref; a chunk with its\n"
                 "# own time origin has the offset in %s):\n"
                 "t_offset = %r\n"
                 "if os.path.exists(%r):\n"
                 "    t_offset = float(open(%r).read())\n"
                 "instance.modify_sim_times(\"%s.inc1.id1.sim.gz\", t_offset)\n"
                 "instance.name = \"fixed_times\"\n\n"
                 % (CHUNK_TIME_OFFSET, t_ref, CHUNK_TIME_OFFSET, CHUNK_TIME_OFFSET, file_name))
    if revan:
        text += ("revan_geo = %s\n"
                 "instance.run_revan(geo_file=revan_geo)\n" % json.dumps(cfg["revan_geometry"]))
    return text


def post_megalib_py(cfg, sim_name):
    return ("# Post-processing step 1 (MEGAlib environment), written by setup_sims.py.\n"
            "import os, sys\n"
            "from cosi_sim.pipeline.simulate import Simulate\n\n"
            "revan_geo = %s\n"
            "extracted = \"Output/%s.inc1.id1.extracted.tra.gz\"\n"
            "filtered = \"Output/%s.inc1.id1.extracted.filtered.tra.gz\"\n\n"
            "# Remove outputs of an earlier run, so a failed mimrec cannot leave a stale file:\n"
            "for old in (extracted, filtered):\n"
            "    if os.path.exists(old):\n"
            "        os.remove(old)\n\n"
            "instance = Simulate(\"inputs.yaml\")\n"
            "instance.name = %s\n"
            "instance.run_mimrec(extract_root=True, geo_file=revan_geo)\n"
            "if not os.path.isfile(extracted) or os.path.getsize(extracted) == 0:\n"
            "    sys.exit(\"mimrec did not write \" + extracted)\n\n"
            "os.chdir(\"Output\")\n"
            "code = os.system(f\"python %s -f %s.inc1.id1.extracted.tra.gz -g {revan_geo}\")\n"
            "os.chdir(\"../\")\n"
            "sys.exit(1 if code else 0)\n"
            % (json.dumps(cfg["revan_geometry"]), sim_name, sim_name, json.dumps(sim_name),
               cfg["overflow_filter"], sim_name))


def post_cosipy_py(label):
    return ("# Post-processing step 2 (cosipy environment), written by setup_sims.py.\n"
            "import numpy as np\n"
            "from cosipy import UnBinnedData\n\n"
            "analysis = UnBinnedData(\"cosipy_inputs.yaml\")\n"
            "savefile = %s\n"
            "analysis.read_tra(output_name=savefile)\n\n"
            "# Events in time order (the tra file is not, e.g. for flux chunks or combined components;\n"
            "# recent cosipy versions sort in read_tra already):\n"
            "times = analysis.cosi_dataset[\"TimeTags\"]\n"
            "if np.any(np.diff(times) < 0):\n"
            "    order = np.argsort(times, kind=\"stable\")\n"
            "    for key in analysis.cosi_dataset:\n"
            "        analysis.cosi_dataset[key] = analysis.cosi_dataset[key][order]\n"
            "    analysis.write_unbinned_output(savefile)\n"
            "    print(\"Sorted %%d events by time.\" %% len(times))\n\n"
            "analysis.cut_SAA_events(output_name=savefile + \"_with_SAAcut\")\n" % json.dumps(label))


def watched(cfg, run_dir, command):
    """command, run under watch_logs.py when slurm.max_log_size is set."""
    limit = cfg["slurm"].get("max_log_size")
    if not limit:
        return command
    return ("# Stop the job if its log files grow above slurm.max_log_size:\n"
            "%s %s --limit %s --marker Output/log_limit_exceeded.txt --slurm-logs %s "
            "--logs 'Output/*terminal_output*.txt' -- %s"
            % (cfg["orchestrator_python"], os.path.join(AUTOMATION_DIR, "watch_logs.py"), limit,
               os.path.join(run_dir, "logs"), command))


def write_job_scripts(run_dir, cfg, state):
    slurm = cfg["slurm"]
    name = state["source_name"]
    files = {}
    if state["mode"] in ("grb", "acs") and state["njobs"] == 1:
        files["grb_job.sh"] = (
            sbatch_header(cfg, name, slurm["grb_time"], slurm["grb_mem"], "sim_KIND.%j")
            + "\n#The MEGAlib environment first needs to be sourced:\n" + source_env(cfg["megalib_env"])
            + "\n#Run the simulation in the source directory:\n"
            + "cd %s\nexport MPLBACKEND=Agg\n%s\n" % (run_dir, watched(cfg, run_dir, "python run_sims.py")))
    else:
        kind = {"flux": "flux", "grb": "grb", "acs": "grb"}.get(state["mode"], "sim")   # wall time and memory
        mode_time, mode_mem = slurm[kind + "_time"], slurm[kind + "_mem"]
        jitter = int(slurm["start_jitter"] or 0)
        files["slurm_array_job.sh"] = (
            sbatch_header(cfg, name, mode_time, mode_mem, "sim_KIND.%A_%a", "0-%d" % (state["njobs"] - 1))
            + ("\n#Need to delay job start times by random number to prevent overloading system:\n"
               "sleep `expr $RANDOM %% %d`\n" % jitter if jitter > 0 else "")
            + "\n#The MEGAlib environment first needs to be sourced:\n" + source_env(cfg["megalib_env"])
            + "\n#Change to the source directory and run job\n"
            + "cd %s\n" % run_dir
            + "cp run_sims.py inputs.yaml Simulations/sim_$SLURM_ARRAY_TASK_ID\n"
            + "cd Simulations/sim_$SLURM_ARRAY_TASK_ID\n"
            + "export MPLBACKEND=Agg\n%s\n" % watched(cfg, run_dir, "python run_sims.py"))
    files["postprocess.sh"] = (
        sbatch_header(cfg, name + "_post", slurm["post_time"], slurm["post_mem"], "post_KIND.%j")
        + ("\n# Check the sim (resubmitting a failure), then copy the .sim.gz file. Safe to rerun by hand.\n"
           if state["mode"] == "acs" else
           "\n# Check the sims (resubmitting failures). When all components of %s are done, the\n"
           "# last one runs the combined post-processing in %s. Safe to rerun by hand.\n"
           % (state["source"], state.get("combine_into")) if state.get("component") else
           "\n# Check the sims (resubmitting failures), then mimrec, overflow filter,\n"
           "# cosipy and copy of the final file. Safe to rerun by hand.\n")
        + "cd %s\n" % run_dir
        + "%s %s finish %s\n" % (cfg["orchestrator_python"], os.path.join(AUTOMATION_DIR, "run_pipeline.py"), run_dir))
    files["run_sims.py"] = run_sims_py(cfg, state.get("t_ref"), state["file_name"], bool(state.get("lightcurve_chunks") or state.get("repeating_lightcurve_time_chunks")),
                                       revan=state["mode"] != "acs",
                                       pre_trigger_mode=ACS_PRE_TRIGGER_MODE if state["mode"] == "acs" else None)
    if state["mode"] != "acs" and not state.get("component"):
        files["post_megalib.py"] = post_megalib_py(cfg, state["sim_name"])
        files["post_cosipy.py"] = post_cosipy_py(state["output_label"])
        files["post_plots.py"] = POST_PLOTS_PY
    for fname, text in files.items():
        path = os.path.join(run_dir, fname)
        with open(path, "w") as f:
            f.write(text)
        if fname.endswith(".sh"):
            os.chmod(path, 0o755)


# ---------------------------------------------------------------------------
# Main per-source setup
# ---------------------------------------------------------------------------

def scratch_dir_for(run_dir, cfg):
    """<scratch_root>/<class>/<name> for a run directory, or None without scratch_root."""
    if not cfg.get("scratch_root"):
        return None
    return os.path.join(cfg["scratch_root"], os.path.relpath(run_dir, cfg["sim_root"]))


def work_dir(run_dir, sub, scratch, clean=False):
    """Make <run_dir>/<sub>. With a scratch directory it is a link to <scratch>/<sub>, so every
    path through the run directory stays the same. clean: start empty (removes the old files,
    also in scratch); otherwise existing files are kept (moved to scratch if needed)."""
    path = os.path.join(run_dir, sub)
    target = os.path.join(scratch, sub) if scratch else None
    if os.path.islink(path):                            # set up earlier with scratch_root
        old = os.path.realpath(path)
        if clean and os.path.isdir(old):
            shutil.rmtree(old)
        if target is None or old != os.path.realpath(target):
            os.unlink(path)
    elif os.path.isdir(path):
        if clean:
            shutil.rmtree(path)
        elif target:                                    # keep earlier files (e.g. logs)
            os.makedirs(target, exist_ok=True)
            for entry in os.listdir(path):
                shutil.move(os.path.join(path, entry), os.path.join(target, entry))
            os.rmdir(path)
    if target:
        os.makedirs(target, exist_ok=True)
        if not os.path.islink(path):
            os.symlink(target, path)
    else:
        os.makedirs(path, exist_ok=True)
    return path


def make_sim_dirs(run_dir, state, extra_files):
    """Simulations/sim_<i> with inputs.yaml, run_sims.py and (time chunks) GalacticScan.ori.

    For light-curve time chunks the directories already hold GalacticScan.ori and Sources/.
    """
    sims = os.path.join(run_dir, "Simulations")
    if not state.get("lightcurve_chunks"):
        work_dir(run_dir, "Simulations", state.get("scratch_dir"), clean=True)
    for i in range(state["njobs"]):
        d = os.path.join(sims, "sim_%d" % i)
        os.makedirs(d, exist_ok=True)
        for fname in ("inputs.yaml", "run_sims.py"):
            shutil.copy2(os.path.join(run_dir, fname), d)
        if extra_files:
            shutil.move(extra_files(i), os.path.join(d, "GalacticScan.ori"))   # may be on scratch


def write_combined_tra(run_dir, state):
    """Output/<name>.inc1.id1.tra.gz listing the per-job tra files (as run_parallel_sims.py)."""
    out = os.path.join(run_dir, "Output")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "%s.inc1.id1.tra.gz" % state["sim_name"])
    with gzip.open(path, "wt") as f:
        f.write("TYPE TRA\n\n")
        for i in range(state["njobs"]):
            f.write("IN %s\n" % os.path.join(run_dir, "Simulations", "sim_%d" % i, "Output",
                                             "%s.inc1.id1.tra.gz" % state["sim_name"]))
        f.write("EN")


def run_dir_for(src, cfg, class_suffix="", component=None):
    name = os.path.basename(src)
    return os.path.join(cfg["sim_root"], class_name(src, cfg) + class_suffix,
                        "%s__%s" % (name, component) if component else name)


COMBINED_SIM_NAME = "combined"


def setup_combined(src, cfg, template_text, components, force=False, dry_run=False):
    """The run directory that combines the components of a split source.

    It has no simulations of its own. When every component's sims are checked, the last
    component's post-processing job runs its steps: a combined tra file listing the tra files
    of all component sims, then mimrec + overflow filter, plots, cosipy and copy, as for any
    other source, so there is one extracted tra file and one final file for the source.
    """
    name = os.path.basename(src)
    cls = class_name(src, cfg)
    run_dir = run_dir_for(src, cfg)
    comp_dirs = [run_dir_for(src, cfg, component=c) for c in components]
    if os.path.isfile(os.path.join(run_dir, STATE_FILE)):
        existing = load_state(run_dir)
        if existing["source"] != src or existing["mode"] != "combined":
            raise SetupError("%s is already used by %s; use another sim_root or class_map for this source"
                             % (run_dir, existing["source"]))
        if not force:
            raise SetupError("already set up in %s (stage: %s); use --force to redo it" % (run_dir, existing["stage"]))
    if dry_run:
        print("%-50s %-5s -> %s  (combines %d components)" % (src, "comb.", run_dir, len(components)))
        return
    os.makedirs(run_dir, exist_ok=True)
    os.makedirs(os.path.join(run_dir, "logs"), exist_ok=True)
    out = os.path.join(run_dir, "Output")
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    with open(os.path.join(run_dir, "inputs.yaml"), "w") as f:
        f.write(set_yaml_keys(template_text, {"run_dir": run_dir, "src_list": [src], "num_sims": int(cfg["num_sims"]),
                                              "parallel_time_sims": False, "lightcurve": False,
                                              "mcosima": False, "clear_sims": True}))
    filtered = "Output/%s.inc1.id1.extracted.filtered.tra.gz" % COMBINED_SIM_NAME
    with open(cfg["cosipy_template"]) as f:
        cosipy_text = f.read()
    with open(os.path.join(run_dir, "cosipy_inputs.yaml"), "w") as f:
        f.write(set_yaml_keys(cosipy_text, {"data_file": filtered}))
    label = cfg["output_label"].format(source=name)
    state = {
        "source": src, "source_name": name, "class": cls, "mode": "combined", "run_dir": run_dir,
        "components": comp_dirs, "njobs": 0, "num_sims": int(cfg["num_sims"]),
        "file_name": COMBINED_SIM_NAME, "sim_name": COMBINED_SIM_NAME,
        "filtered_tra": filtered, "output_label": label, "products_dir": cfg["products_dir"],
        "megalib_env": cfg["megalib_env"], "cosipy_env": cfg["cosipy_env"],
        "revan_geometry": cfg["revan_geometry"], "slurm": cfg["slurm"],
        "stage": "setup", "attempt": 0, "completed": [], "jobs": [],
        "history": ["%s  set up: combines the components %s" % (now(), ", ".join(components))],
    }
    slurm = cfg["slurm"]
    files = {
        "post_megalib.py": post_megalib_py(cfg, COMBINED_SIM_NAME),
        "post_cosipy.py": post_cosipy_py(label),
        "post_plots.py": POST_PLOTS_PY,
        "postprocess.sh": (sbatch_header(cfg, name + "_post", slurm["post_time"], slurm["post_mem"], "post_KIND.%j")
                           + "\n# Combined post-processing of the components (run automatically by the last\n"
                             "# component's post-processing job). Safe to rerun by hand.\n"
                           + "cd %s\n" % run_dir
                           + "%s %s finish %s\n" % (cfg["orchestrator_python"],
                                                    os.path.join(AUTOMATION_DIR, "run_pipeline.py"), run_dir)),
    }
    for fname, text in files.items():
        path = os.path.join(run_dir, fname)
        with open(path, "w") as f:
            f.write(text)
        if fname.endswith(".sh"):
            os.chmod(path, 0o755)
    save_state(run_dir, state)
    print("%-50s comb. -> %s\n    combines %d components: %s"
          % (src, run_dir, len(components), ", ".join(os.path.basename(d) for d in comp_dirs)))


def setup_source(src, mode, cfg, template_text, template, force=False, dry_run=False, class_suffix="",
                 component=None, combine_into=None):
    """Set up one source. class_suffix: appended to the class directory (germanium runs of particle events).
    component: simulate only this component of the source file, in <class>/<source>__<component>; its
    events are combined with the other components in combine_into (see setup_combined)."""
    lib_file = library_source_file(src)
    if not os.path.isfile(lib_file):
        raise SetupError("not in the source library (%s not found)" % lib_file)
    if src not in source_list.read_source_list(LIBRARY):
        raise SetupError("not in Source_Library/master_source_list.txt (or Source_Library/DC5/source_list.txt)")

    auto = mode is None
    mode = mode or ("time" if component else detect_mode(src))
    name = os.path.basename(src)
    run_name = "%s__%s" % (name, component) if component else name
    cls = class_name(src, cfg) + class_suffix
    run_dir = os.path.join(cfg["sim_root"], cls, run_name)
    scratch = scratch_dir_for(run_dir, cfg)
    num_sims = int(cfg["num_sims"])

    if os.path.isfile(os.path.join(run_dir, STATE_FILE)):
        existing = load_state(run_dir)
        if existing["source"] != src or existing.get("component") != component:
            # Never let one library source replace another (e.g. DC2 and DC4 Galactic/Crab):
            raise SetupError("%s is already used by %s; use another sim_root or class_map for this source"
                             % (run_dir, existing["source"] + (" (component %s)" % existing["component"]
                                                               if existing.get("component") else "")))
        if not force:
            raise SetupError("already set up in %s (stage: %s); use --force to redo it"
                             % (run_dir, existing["stage"]))

    # Times relative to t_ref (normalized light curves) and the orientation file of the sims:
    t_ref, grb_ori = None, None
    single = mode in ("grb", "acs")
    if single:
        grb_ori, t_ref = grb_inputs(src, cfg)
        ori_range = orientation_time_range(grb_ori)
    else:
        t_ref = read_time_reference(os.path.join(LIBRARY, src))
        # A source with its own orientation cut (e.g. a solar flare) is simulated over that cut:
        grb_ori = own_orientation(src) if t_ref is not None else None
        if grb_ori:
            ori_range = orientation_time_range(grb_ori)
        else:
            o0, o1 = orientation_time_range(template["orientation_file"])
            ori_range = (o0 - t_ref, o1 - t_ref) if t_ref is not None else (o0, o1)

    lc_flags = lightcurve_flags(lib_file, component)
    repeating_time = mode == "time" and any(lc_flags)
    flux_note = None
    if repeating_time:
        # Every chunk keeps the full repeating light curve and the Flux. cosima folds absolute times
        # into the light curve, so the phase is continuous across chunks and each chunk gets
        # Flux x the light-curve integral over it.
        problems = check_repeating_for_time_chunks(lib_file, ori_range, component)
        if not all(lc_flags):
            problems.insert(0, "this source has both repeating and non-repeating light curves")
        if problems and not auto:
            raise SetupError("time chunks for a repeating light curve: " + "; ".join(problems) + "; use flux mode")
        if problems:                        # automatic mode: flux chunks instead
            mode, repeating_time = "flux", False
            flux_note = "flux chunks, since time chunks cannot be used: " + "; ".join(problems)

    # Light curves that do not repeat must match the orientation file (bursts: lie inside it):
    problems = check_lightcurves(lib_file, ori_range, burst=single)
    if problems:
        raise SetupError("light curve check failed: " + "; ".join(problems))

    if dry_run:
        gz = gunzip_library_files(src, dry_run=True)
        note = "  (times - t_ref %r)" % t_ref if t_ref is not None else ""
        print("%-50s %-5s -> %s%s%s%s" % (src + (" [%s]" % component if component else ""), mode, run_dir, note,
                                        "  (gunzip %s)" % ", ".join(gz) if gz else "",
                                        "  (%s in %s)" % ("logs/" if single else "Simulations/, logs/", scratch) if scratch else ""))
        return

    unzipped = gunzip_library_files(src)
    for name_gz in unzipped:
        print("    gunzipped %s in the source library" % name_gz)

    os.makedirs(run_dir, exist_ok=True)
    work_dir(run_dir, "logs", scratch)
    for old in ("Output", "Orientation_Bins"):
        if os.path.isdir(os.path.join(run_dir, old)):
            shutil.rmtree(os.path.join(run_dir, old))

    # inputs.yaml:
    keys = {"run_dir": run_dir, "src_list": [src], "num_sims": num_sims,
            "parallel_time_sims": mode == "time", "lightcurve": False,
            "mcosima": False, "clear_sims": True}
    if grb_ori:
        local_ori = os.path.join(run_dir, os.path.basename(grb_ori))
        shutil.copy2(grb_ori, local_ori)
        keys["orientation_file"] = local_ori
    elif t_ref is not None:
        keys["orientation_file"] = normed_orientation(template["orientation_file"], t_ref, cfg["sim_root"])
    with open(os.path.join(run_dir, "inputs.yaml"), "w") as f:
        f.write(set_yaml_keys(template_text, keys))
    file_name = template["name"]
    sim_name = "fixed_times" if t_ref is not None else file_name

    # cosipy_inputs.yaml:
    with open(cfg["cosipy_template"]) as f:
        cosipy_text = f.read()
    filtered = "Output/%s.inc1.id1.extracted.filtered.tra.gz" % sim_name
    if mode != "acs" and not component:
        with open(os.path.join(run_dir, "cosipy_inputs.yaml"), "w") as f:
            f.write(set_yaml_keys(cosipy_text, {"data_file": filtered}))

    # Sources/ (same as run_sim_setup.py):
    home = os.getcwd()
    try:
        os.chdir(run_dir)
        Setup("inputs.yaml").setup_srcs()
    except SystemExit:
        raise SetupError("Setup.setup_srcs() failed")
    finally:
        os.chdir(home)
    if component:
        keep_component(os.path.join(run_dir, "Sources", name + ".source"), component, source_components(lib_file))

    flux_scaling = scale_fluxes(os.path.join(run_dir, "Sources"), num_sims) if mode == "flux" else []
    # Particle events: flux chunks of the whole event (intensity / particle_event_jobs per job):
    burst_chunks = int(cfg["particle_event_jobs"] or 1) if single and is_particle_event(src) else 1
    if burst_chunks > 1:
        flux_scaling = scale_intensities(os.path.join(run_dir, "Sources"), burst_chunks)

    # Number of jobs (time chunks get one more if the orientation file does not divide evenly):
    extra_files, lc_chunks = None, None
    if mode == "time" and lc_flags and not repeating_time:
        sims = work_dir(run_dir, "Simulations", scratch, clean=True)
        # The chunks run in times t - t_ref (t_ref: first orientation time), as GRBs do:
        lc_ori = keys.get("orientation_file", template["orientation_file"])
        shift = 0.0
        if t_ref is None:
            t_ref = shift = orientation_time_range(lc_ori)[0]
            sim_name = "fixed_times"
            filtered = "Output/%s.inc1.id1.extracted.filtered.tra.gz" % sim_name
            if not component:
                with open(os.path.join(run_dir, "cosipy_inputs.yaml"), "w") as f:
                    f.write(set_yaml_keys(cosipy_text, {"data_file": filtered}))
        try:
            lc_chunks = write_chunks(os.path.join(run_dir, "Sources", name + ".source"), os.path.join(run_dir, "Sources"),
                                     lc_ori, num_sims, lambda k: os.path.join(sims, "sim_%d" % k), t_shift=shift)
        except (LightCurveError, OSError) as err:
            raise SetupError("light-curve time chunks: %s" % err)
        njobs = lc_chunks["chunks"]
        lc_chunks = {k: lc_chunks[k] for k in ("chunks", "start", "stop", "photons_per_cm2")}
    elif mode == "time":
        try:
            os.chdir(run_dir)
            extra = make_bins(num_sims, keys.get("orientation_file", template["orientation_file"]), False, "")
        finally:
            os.chdir(home)
        njobs = num_sims + extra
        extra_files = lambda i: os.path.join(run_dir, "Orientation_Bins", "bin_%d.ori" % i)  # noqa: E731
    elif mode == "flux":
        njobs = num_sims
    else:
        njobs = burst_chunks

    label = (cfg["grb_output_label"] if mode == "grb" else cfg["output_label"]).format(source=name)
    if mode == "acs" or component:
        filtered, label = None, None
    state = {
        "source": src, "source_name": run_name, "class": cls, "mode": mode, "run_dir": run_dir,
        "component": component, "combine_into": combine_into,
        "njobs": njobs, "num_sims": num_sims, "file_name": file_name, "sim_name": sim_name,
        "filtered_tra": filtered, "output_label": label, "products_dir": cfg["products_dir"],
        "megalib_env": cfg["megalib_env"], "cosipy_env": cfg["cosipy_env"],
        "revan_geometry": cfg["revan_geometry"], "t_ref": t_ref,
        "orientation_file": keys.get("orientation_file", template["orientation_file"]),
        "flux_scaling": flux_scaling, "lightcurve_chunks": lc_chunks, "repeating_lightcurve_time_chunks": repeating_time,
        "slurm": cfg["slurm"], "scratch_dir": scratch,
        "acs_products_dir": os.path.join(cfg["products_dir"], "ACS", cls) if mode == "acs" else None,
        "stage": "setup", "attempt": 0, "completed": [], "jobs": [],
        "history": ["%s  set up (%s mode, %d job%s)" % (now(), mode, njobs, "s" if njobs > 1 else "")],
    }
    write_job_scripts(run_dir, cfg, state)
    if njobs > 1 or not single:
        make_sim_dirs(run_dir, state, extra_files)
        if mode != "acs":
            write_combined_tra(run_dir, state)
        if mode == "time" and not lc_chunks:
            os.rmdir(os.path.join(run_dir, "Orientation_Bins"))
        if repeating_time:
            # cosima starts a light curve at its first time stamp, so each chunk gets light curves
            # that start at the chunk start (lightcurve_chunks.write_repeating_chunks):
            # Each chunk runs in times t - (t_ref + chunk start): orientation and light curves from 0.
            sims = os.path.join(run_dir, "Simulations")
            ranges = [orientation_time_range(os.path.join(sims, "sim_%d" % i, "GalacticScan.ori")) for i in range(njobs)]
            try:
                rep = write_repeating_chunks(os.path.join(run_dir, "Sources", name + ".source"),
                                             os.path.join(run_dir, "Sources"), ranges,
                                             lambda k: os.path.join(sims, "sim_%d" % k))
            except (LightCurveError, OSError) as err:
                raise SetupError("repeating light-curve time chunks: %s" % err)
            for i, (a, _) in enumerate(ranges):
                d = os.path.join(sims, "sim_%d" % i)
                ori = os.path.join(d, "GalacticScan.ori")
                write_shifted_orientation(ori, ori + ".tmp", a)
                os.replace(ori + ".tmp", ori)
                with open(os.path.join(d, CHUNK_TIME_OFFSET), "w") as f:
                    f.write("%r\n" % ((t_ref or 0.0) + a))
            state["repeating_chunks"] = {n: {"period": v["period"], "split": v["split"]} for n, v in rep.items()}
    save_state(run_dir, state)

    msg = "%-50s %-5s %5d job%s -> %s" % (src + (" [%s]" % component if component else ""), mode, njobs,
                                            "s" if njobs > 1 else " ", run_dir)
    if flux_scaling:
        msg += "\n    flux / %d: %s" % (njobs, ", ".join(
            "%s %.4g -> %.4g" % (c["keyword"], c["flux"], c["scaled"]) if "flux" in c else
            "%s intensities (%d values in %s)" % (c["keyword"], c["values"], c["file"]) for c in flux_scaling))
    if lc_chunks:
        msg += ("\n    light curve: %d time chunks with equal expected photons over [%.1f, %.1f] s; "
                "flux of each chunk from the light curve" % (lc_chunks["chunks"], lc_chunks["start"], lc_chunks["stop"]))
    if flux_note:
        msg += "\n    " + flux_note
    if repeating_time:
        for n, v in state["repeating_chunks"].items():
            msg += "\n    repeating light curve %s (period %.6g s): %s" % (n, v["period"], v["split"])
    if mode == "acs":
        msg += "\n    PreTriggerMode %s (BGO-only events kept); no revan; product: the .sim.gz file" % ACS_PRE_TRIGGER_MODE
    if t_ref is not None:
        ori_note = "chunk orientation files" if lc_chunks else "orientation %s" % os.path.basename(keys["orientation_file"])
        msg += "\n    times relative to t_ref %r: %s; sim times fixed after cosima" % (t_ref, ori_note)
    if scratch:
        msg += "\n    %s to %s" % ("logs/ is a link" if single else "Simulations/ and logs/ are links", scratch)
    print(msg)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-c", "--config", required=True, help="pipeline_config.yaml")
    p.add_argument("sources", nargs="*", help="library paths, e.g. DC4/sources/Galactic/cygX3")
    p.add_argument("--list", help="file with one library path per line (optional mode after it)")
    p.add_argument("--force", action="store_true", help="redo sources that are already set up")
    p.add_argument("--dry-run", action="store_true", help="show what would be done")
    args = p.parse_args(argv)

    cfg = load_config(args.config)
    entries = read_source_list(args)
    if not entries:
        p.error("give sources on the command line or with --list")
    with open(cfg["inputs_template"]) as f:
        template_text = f.read()
    template = yaml.load(template_text, Loader=yaml.FullLoader)
    check_paths(cfg, template)

    # Runs: each source, plus a germanium run (grb mode, standard geometry) for particle events
    # if particle_germanium is set:
    # A source with several components and a repeating light curve is split into one run per
    # component plus a run that combines them (split_components):
    runs = []
    for src, mode in entries:
        try:
            acs = (mode or detect_mode(src)) == "acs"
            components = split_components(src)
        except OSError:
            acs, components = False, []      # not in the library: reported by setup_source
        if components:
            runs += [(src, mode, "", c) for c in components]
            runs.append((src, mode, "", components))
            continue
        runs.append((src, mode, "", None))
        if acs and cfg["particle_germanium"]:
            runs.append((src, "grb", "_Ge", None))
    failed = []
    targets = {}
    for src, mode, suffix, comp in runs:
        run_dir = run_dir_for(src, cfg, suffix, comp if isinstance(comp, str) else None)
        if run_dir in targets and targets[run_dir] != src:
            sys.exit("%s and %s would both use %s; simulate them in separate sim_roots (or use class_map)."
                     % (targets[run_dir], src, run_dir))
        targets[run_dir] = src
    skipped = set()
    for src, mode, suffix, comp in runs:
        try:
            if isinstance(comp, list):                   # the combining run, after its components
                if src in skipped:
                    raise SetupError("not set up, since a component failed")
                setup_combined(src, cfg, template_text, comp, force=args.force, dry_run=args.dry_run)
            else:
                setup_source(src, mode, cfg, template_text, template, force=args.force, dry_run=args.dry_run,
                             class_suffix=suffix, component=comp,
                             combine_into=run_dir_for(src, cfg) if comp else None)
        except SetupError as err:
            what = (" (germanium run)" if suffix else "" if comp is None else
                    " (combined)" if isinstance(comp, list) else " [%s]" % comp)
            print("%-50s SKIPPED: %s" % (src + what, err))
            failed.append(src)
            skipped.add(src)
    print()
    print("%d of %d runs %s." % (len(runs) - len(failed), len(runs),
                                 "checked" if args.dry_run else "set up"))
    if not args.dry_run and len(failed) < len(runs):
        sys.path.insert(0, AUTOMATION_DIR)
        from run_pipeline import write_status_file
        print("Status of all sources: %s" % write_status_file(cfg["sim_root"]))
        print("Submit with:  python %s submit %s"
              % (os.path.join(AUTOMATION_DIR, "run_pipeline.py"), cfg["sim_root"]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

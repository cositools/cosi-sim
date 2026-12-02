#!/usr/bin/env python3
"""
Check simulated particle events against their inputs: arrival directions and energies of the
electrons (detector frame) against the beam file, and event times against the light curve.

    python check_particle_events.py check <run_dir> [--sims FILE ...] [--all-events] [--out check.png]
    python check_particle_events.py make-test <run_dir> [--events 200000]

<run_dir> is a run directory of the automation (e.g. <sim_root>/ParticleEvents/LOCLPAR0000); its
automation.json gives the library source, t_ref and the chunks.

check
    Reads the initial electron of every event (the IA INIT line: energy and direction of motion;
    the arrival direction is the opposite) and the event time (TI) from the .sim files: by default
    the time-fixed sim files of every chunk of the run (the ACS runs keep them; the germanium runs
    delete them after revan). It compares
      * the arrival directions, in detector theta (from +z) and phi (from +x toward +y), and the
        energies with the beam file (FarFieldNormalizedEnergyBeamFluxFunction): expected counts per
        beam-grid bin = d(phi) d(cos theta) dE x the beam value at the bin centre, which is how
        MEGAlib's MFunction3DSpherical draws them;
      * the event times (t - t_ref) with the light curve (KS test).
    The production runs only keep events with hits (ACS: PreTriggerMode EveryEventWithHits;
    germanium: triggered events), so their directions and energies are weighted by the detector
    response and are not expected to follow the beam file exactly: the plots show them for
    inspection, and only the times are tested. For a strict test of directions and energies, use a
    run that keeps every electron (make-test) and pass --all-events.

make-test
    Writes <run_dir>/check_everything/: the cosima file of the run's first chunk with
    PreTriggerMode Everything (every simulated electron is stored, with or without hits) and the
    beam intensity scaled to about --events electrons. Run it with cosima (it prints the command,
    a few minutes), then: check <run_dir> --sims <run_dir>/check_everything/check_everything.inc1.id1.sim.gz --all-events

Standard library, numpy and matplotlib; scipy for p-values if it is installed.
"""

import argparse
import glob
import gzip
import json
import math
import os
import re
import sys

import numpy as np

try:
    from scipy import stats
except ImportError:          # p-values are then left out
    stats = None


# ---------------------------------------------------------------------------
# Inputs: run, library source, beam file, light curve
# ---------------------------------------------------------------------------

def library_dir():
    import cosi_sim
    return os.path.join(os.path.dirname(cosi_sim.__file__), "Source_Library")


def opener(path):
    return gzip.open(path, "rt") if path.endswith(".gz") else open(path)


def run_inputs(run_dir):
    state = json.load(open(os.path.join(run_dir, "automation.json")))
    src = state["source"]
    lib = os.path.join(library_dir(), src)
    name = os.path.basename(src)
    text = open(os.path.join(lib, name + ".source")).read()
    beam = re.search(r"^\s*\S+\.Beam\s+FarFieldNormalizedEnergyBeamFluxFunction\s+(\S+)", text, re.M)
    lc = re.search(r"^\s*\S+\.Lightcurve\s+File\s+\S+\s+(\S+)", text, re.M)
    if not beam or not lc:
        sys.exit("%s: no FarFieldNormalizedEnergyBeamFluxFunction beam or no light curve" % src)
    beam = os.path.join(lib, beam.group(1))
    if not os.path.exists(beam) and os.path.exists(beam + ".gz"):
        beam += ".gz"
    return {"state": state, "name": name, "beam": beam, "lightcurve": os.path.join(lib, lc.group(1)),
            "t_ref": float(state["t_ref"])}


def read_beam(path):
    """phi, theta, energy axes and values V[phi, theta, energy] (e/cm2/s/sr/keV)."""
    axes, values = {}, []
    with opener(path) as f:
        for line in f:
            t = line.split()
            if not t:
                continue
            if t[0] in ("PA", "TA", "EA"):
                axes[t[0]] = np.array([float(v) for v in t[1:]])
            elif t[0] == "AP":
                values.append((int(t[1]), int(t[2]), int(t[3]), float(t[4])))
    V = np.zeros((len(axes["PA"]), len(axes["TA"]), len(axes["EA"])))
    for i, j, k, v in values:
        V[i, j, k] = v
    return axes["PA"], axes["TA"], axes["EA"], V


def beam_bin_weights(phi, theta, energy, V):
    """Expected fraction per beam-grid bin, as MFunction3DSpherical::GetRandom draws:
    d(phi) [rad] x d(cos theta) x dE x the value at the bin centre (mean of the 8 corners, LIN)."""
    centre = sum(V[a:a + len(phi) - 1, b:b + len(theta) - 1, c:c + len(energy) - 1]
                 for a in (0, 1) for b in (0, 1) for c in (0, 1)) / 8.0
    dphi = np.radians(np.diff(phi))[:, None, None]
    dcos = np.abs(np.diff(np.cos(np.radians(theta))))[None, :, None]
    dE = np.diff(energy)[None, None, :]
    w = centre * dphi * dcos * dE
    return w / w.sum()


def read_lightcurve(path):
    x, y = [], []
    for line in open(path):
        t = line.split()
        if t[:1] == ["DP"]:
            x.append(float(t[1]))
            y.append(float(t[2]))
    return np.array(x), np.array(y)


# ---------------------------------------------------------------------------
# Sim files
# ---------------------------------------------------------------------------

def read_events(paths):
    """Event time (TI), initial energy and arrival direction (theta, phi in the detector frame)."""
    times, energies, thetas, phis = [], [], [], []
    n_files = 0
    for path in paths:
        n_files += 1
        t, init = None, None
        with opener(path) as f:
            for line in f:
                if line.startswith("SE"):
                    if init is not None and t is not None:
                        times.append(t); energies.append(init[0]); thetas.append(init[1]); phis.append(init[2])
                    t, init = None, None
                elif line.startswith("TI "):
                    t = float(line.split()[1])
                elif line.startswith("IA INIT") and init is None:
                    fields = line[7:].split(";")
                    if len(fields) < 23:
                        sys.exit("%s: unexpected IA INIT line (expected the standard sim format): %s"
                                 % (path, line.strip()))
                    d = -np.array([float(v) for v in fields[16:19]])      # arrival = -(direction of motion)
                    d /= np.linalg.norm(d)
                    theta = math.degrees(math.acos(max(-1.0, min(1.0, d[2]))))
                    phi = math.degrees(math.atan2(d[1], d[0])) % 360.0
                    init = (float(fields[22]), theta, phi)
        if init is not None and t is not None:
            times.append(t); energies.append(init[0]); thetas.append(init[1]); phis.append(init[2])
    return n_files, np.array(times), np.array(energies), np.array(thetas), np.array(phis)


def chi2_test(observed, expected, min_expected=5.0):
    """Chi-square of observed vs expected counts (bins with small expectation merged in order)."""
    obs, exp = [], []
    o_acc = e_acc = 0.0
    for o, e in zip(observed, expected):
        o_acc += o; e_acc += e
        if e_acc >= min_expected:
            obs.append(o_acc); exp.append(e_acc); o_acc = e_acc = 0.0
    if e_acc > 0 and exp:
        obs[-1] += o_acc; exp[-1] += e_acc
    obs, exp = np.array(obs), np.array(exp)
    chi2 = float(np.sum((obs - exp) ** 2 / exp)) if len(exp) else float("nan")
    dof = max(len(exp) - 1, 1)
    p = float(stats.chi2.sf(chi2, dof)) if stats else None
    return chi2, dof, p


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def default_sims(run_dir):
    files = sorted(glob.glob(os.path.join(run_dir, "Simulations", "sim_*", "Output", "fixed_times.inc1.id1.sim.gz")))
    return files or sorted(glob.glob(os.path.join(run_dir, "Output", "fixed_times.inc1.id1.sim.gz")))


def cmd_check(args):
    inp = run_inputs(args.run_dir)
    sims = args.sims or default_sims(args.run_dir)
    if not sims:
        sys.exit("No sim files found in %s (the germanium runs delete them after revan; use the ACS run, "
                 "or make-test)." % args.run_dir)
    n_files, ti, energy, theta, phi = read_events(sims)
    if len(ti) == 0:
        sys.exit("No events with an IA INIT line in %d sim file(s)." % n_files)
    t = ti - inp["t_ref"] if np.median(ti) > 1e8 else ti           # times in t - t_ref
    PA, TA, EA, V = read_beam(inp["beam"])
    w = beam_bin_weights(PA, TA, EA, V)
    n = len(t)
    lines = ["%s: %d events in %d sim file(s)%s" % (inp["name"], n, n_files,
             "" if args.all_events else " (events with hits only: directions and energies are response-weighted)")]

    # Times vs the light curve:
    lx, ly = read_lightcurve(inp["lightcurve"])
    cum = np.concatenate([[0.0], np.cumsum(np.diff(lx) * (ly[1:] + ly[:-1]) / 2)])

    def cdf(v):
        v = np.clip(np.asarray(v, dtype=float), lx[0], lx[-1])
        i = np.clip(np.searchsorted(lx, v, side="right") - 1, 0, len(lx) - 2)
        slope = (ly[i + 1] - ly[i]) / (lx[i + 1] - lx[i])
        dv = v - lx[i]
        return (cum[i] + ly[i] * dv + 0.5 * slope * dv * dv) / cum[-1]
    outside = int(np.sum((t < lx[0] - 1e-6) | (t > lx[-1] + 1e-6)))
    lines.append("times (t - t_ref): %.3f to %.3f s; light curve %.3f to %.3f s; %d events outside it"
                 % (t.min(), t.max(), lx[0], lx[-1], outside))
    if stats:
        ks = stats.kstest(t, cdf)
        lines.append("times vs light curve: KS D = %.4f, p = %.3g %s"
                     % (ks.statistic, ks.pvalue, "(ok)" if ks.pvalue > 0.01 else "(MISMATCH)"))

    # Directions and energies vs the beam file (beam-grid bins):
    def hist3(values, edges):
        return np.histogram(values, bins=edges)[0]
    h_theta, h_phi, h_e = hist3(theta, TA), hist3(phi, PA), hist3(energy, EA)
    e_theta, e_phi, e_e = n * w.sum(axis=(0, 2)), n * w.sum(axis=(1, 2)), n * w.sum(axis=(0, 1))
    tests = [("theta (from +z)", h_theta, e_theta), ("phi (from +x)", h_phi, e_phi), ("energy", h_e, e_e)]
    h2 = np.histogram2d(phi, theta, bins=[PA, TA])[0]
    e2 = n * w.sum(axis=2)
    tests.append(("theta-phi map", h2.ravel(), e2.ravel()))
    outside_e = int(np.sum((energy < EA[0]) | (energy > EA[-1])))
    for label, o, e in tests:
        chi2, dof, p = chi2_test(o, e)
        verdict = "" if not args.all_events or p is None else ("(ok)" if p > 0.01 else "(MISMATCH)")
        lines.append("%-16s chi2 = %8.1f / %d dof%s %s" % (label, chi2, dof,
                     ", p = %.3g" % p if p is not None else "", verdict))
    lines.append("energies outside the beam grid (%.0f-%.0f keV): %d" % (EA[0], EA[-1], outside_e))
    print("\n".join(lines))

    # Plots:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(2, 3, figsize=(16, 9))
    for a, data, title in ((ax[0, 0], h2, "Simulated arrival directions"), (ax[0, 1], e2, "Expected from the beam file")):
        im = a.pcolormesh(PA, TA, data.T, shading="flat")
        a.set_xlabel("phi in the detector frame [deg] (from +x toward +y)")
        a.set_ylabel("theta [deg] (from +z)")
        a.set_title(title)
        a.invert_yaxis()
        fig.colorbar(im, ax=a, label="events per bin")
    for a, edges, o, e, label, logx in ((ax[0, 2], TA, h_theta, e_theta, "theta [deg]", False),
                                         (ax[1, 0], PA, h_phi, e_phi, "phi [deg]", False),
                                         (ax[1, 1], EA, h_e, e_e, "initial energy [keV]", True)):
        widths = np.diff(edges)
        a.step(edges[:-1], e / widths, where="post", label="expected (beam file)")
        centres = (edges[1:] + edges[:-1]) / 2 if not logx else np.sqrt(edges[1:] * edges[:-1])
        keep = o > 0 if logx else np.ones(len(o), bool)          # empty bins left out on log scales
        a.errorbar(centres[keep], (o / widths)[keep], yerr=(np.sqrt(np.maximum(o, 1)) / widths)[keep],
                   fmt="o", ms=3, label="simulated")
        a.set_xlabel(label)
        a.set_ylabel("events per unit")
        if logx:
            a.set_xscale("log"); a.set_yscale("log")
        a.legend()
    a = ax[1, 2]
    edges = np.linspace(lx[0], lx[-1], 41)
    o = np.histogram(t, bins=edges)[0]
    e = n * np.diff(cdf(edges))
    a.step(edges[:-1], e, where="post", label="expected (light curve)")
    a.errorbar((edges[1:] + edges[:-1]) / 2, o, yerr=np.sqrt(np.maximum(o, 1)), fmt="o", ms=3, label="simulated")
    a.set_xlabel("t - t_ref [s]")
    a.set_ylabel("events per bin")
    a.legend()
    fig.suptitle("%s: %d events%s" % (inp["name"], n, "" if args.all_events else
                 " (events with hits: directions and energies weighted by the detector response)"))
    fig.tight_layout()
    out = args.out or os.path.join(args.run_dir, "check_particle_event.png")
    fig.savefig(out, dpi=110)
    print("plots: %s" % out)
    return 0


# ---------------------------------------------------------------------------
# make-test
# ---------------------------------------------------------------------------

def count_ts(path):
    ts = None
    with opener(path) as f:
        for line in f:
            if line.startswith("TS "):
                ts = int(float(line.split()[1]))
    return ts


def cmd_make_test(args):
    run_dir = os.path.abspath(args.run_dir)
    chunks = sorted(glob.glob(os.path.join(run_dir, "Simulations", "sim_*")), key=lambda d: int(d.rsplit("_", 1)[1]))
    chunk = chunks[0] if chunks else run_dir
    cosima_file = os.path.join(chunk, "Output", "GalacticScan.source")
    sim = os.path.join(chunk, "Output", "fixed_times.inc1.id1.sim.gz")
    if not os.path.exists(cosima_file):
        sys.exit("No %s: the chunk has not been simulated yet." % cosima_file)
    ts = count_ts(sim) if os.path.exists(sim) else None
    if not ts and not args.scale:
        sys.exit("No TS line in %s; give the intensity scale by hand with --scale." % sim)
    scale = args.scale or min(1.0, args.events / ts)
    out = os.path.join(run_dir, "check_everything")
    os.makedirs(out, exist_ok=True)

    text = open(cosima_file).read()
    inc = re.search(r"^Include\s+(\S+)", text, re.M)
    if not inc:
        sys.exit("No Include line in %s" % cosima_file)
    src_text = open(inc.group(1)).read()
    beam = re.search(r"^(\s*\S+\.Beam\s+FarFieldNormalizedEnergyBeamFluxFunction\s+)(\S+)", src_text, re.M)
    beam_path = beam.group(2) if os.path.isabs(beam.group(2)) else os.path.join(os.path.dirname(inc.group(1)), beam.group(2))
    new_beam = os.path.join(out, "check_beam.dat")
    with opener(beam_path) as fi, open(new_beam, "w") as fo:
        for line in fi:
            t = line.split()
            if t and t[0] == "AP":
                line = "%s %.6e\n" % (" ".join(t[:-1]), float(t[-1]) * scale)
            fo.write(line)
    src_text = src_text[:beam.start(2)] + new_beam + src_text[beam.end(2):]
    new_src = os.path.join(out, "check_source.source")
    open(new_src, "w").write(src_text)

    text = text.replace(inc.group(0), "Include %s" % new_src)
    text = re.sub(r"^PreTriggerMode.*\n", "", text, flags=re.M)
    text = re.sub(r"^(Run\s+\S+)", "PreTriggerMode                       Everything\n\n\\1", text, count=1, flags=re.M)
    text = re.sub(r"^(\S+\.FileName\s+)\S+", "\\1check_everything", text, count=1, flags=re.M)
    open(os.path.join(out, "check_everything.source"), "w").write(text)
    print("Wrote %s (every electron stored; beam intensity x %.3g%s)."
          % (os.path.join(out, "check_everything.source"), scale,
             ", about %d electrons" % round(ts * scale) if ts else ""))
    print("Run it in the MEGAlib environment:\n    cd %s && cosima -z -s 1 check_everything.source > cosima_terminal_output.txt\n"
          "then:\n    python %s check %s --sims %s --all-events --out %s"
          % (out, os.path.abspath(__file__), run_dir, os.path.join(out, "check_everything.inc1.id1.sim.gz"),
             os.path.join(out, "check_everything.png")))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("check", help="compare simulated events with the beam file and light curve")
    s.add_argument("run_dir")
    s.add_argument("--sims", nargs="+", help="sim files (default: the time-fixed sim files of every chunk)")
    s.add_argument("--all-events", action="store_true",
                   help="the sim files keep every electron (make-test): test directions and energies strictly")
    s.add_argument("--out", help="plot file (default <run_dir>/check_particle_event.png)")
    s.set_defaults(func=cmd_check)
    s = sub.add_parser("make-test", help="write a short cosima run that stores every electron")
    s.add_argument("run_dir")
    s.add_argument("--events", type=int, default=200000, help="about this many electrons (default 200000)")
    s.add_argument("--scale", type=float, help="intensity scale for the test run (default from --events)")
    s.set_defaults(func=cmd_make_test)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

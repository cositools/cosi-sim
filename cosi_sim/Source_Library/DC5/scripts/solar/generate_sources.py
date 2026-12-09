#!/usr/bin/env python3
"""Recreate the DC5 F01-F08 Cosima inputs using Python + NumPy.

Edit the settings below; no configuration files or IDL installation are needed.
Text templates and the supplied native orientation cuts are resolved relative
to this script. Write to a new --output directory to preserve existing inputs.

cosi-sim copy (DC5/scripts/solar/): the templates are stored gzipped and the native
orientation cuts are read from the library directories DC5/sources/Solar/<name>/.
The output is the solar group's two-folder layout (source_file/absolute and
source_file/shifted); build_solar_sources.py makes the library directories from
its absolute edition.
"""
import argparse
import csv
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import re
import numpy as np

HERE = Path(__file__).resolve().parent

# EDIT SETTINGS HERE. Flux amplitudes are FULL-1200-SECOND MEANS at Earth.
# Shape tables cover 100-10000 keV; LC and supplied cuts span 1200 seconds.
REFERENCE_CLASS = 'X4.8'
DURATION_S = 1200
T_REF = Decimal('1835487300.0')  # First timestamp of the FULL mission ori.
ORIENTATION_SOURCE_NAME = 'DC4_final_530km_3_month_with_slew_1sbins_GalacticEarth_SAA.ori'

# Frozen line/thermal shapes support the listed centroid, width and temperature.
PARAMETERS = {'normalization_reference': 'Full 1200-second mean photon spectrum at Earth',
 'energy_unit': 'keV',
 'density_unit': 'ph cm^-2 s^-1 keV^-1',
 'nuclear_norm': 0.5046794981165423,
 'line22_flux_ph_cm2_s': 0.16654423437845897,
 'line22_centroid_keV': 2223.0,
 'line22_sigma_keV': 1.0,
 'vern_norm': 0.10093589962330847,
 'thermal_EM_1e49_cm3': 1.6654423437845896,
 'thermal_kT_keV': 2.8,
 'thermal_abundance': 1.0,
 'f3pow_K': 33.30884687569179,
 'f3pow_index1': 1.5,
 'f3pow_break1_keV': 25.0,
 'f3pow_index2': 3.2,
 'f3pow_break2_keV': 500.0,
 'f3pow_index3': 2.3,
 'f3pow_pivot_keV': 50.0}

# Sun coordinates are fixed midpoint directions in Galactic degrees.
# Changing event dates requires matching Sun coordinates and orientation cuts.
# PA uses the native MEGAlib galactic convention. PF is a fraction, not percent.
EVENTS = [{'event_id': 'F01',
  'goes_class': 'C9.5',
  'start_utc': '2028-03-01T03:17:15Z',
  'sun_l_mid_deg': 61.15263894064744,
  'sun_b_mid_deg': -54.95078132648297,
  'polarization_fraction': 0.0,
  'native_polarization_angle_deg': 0.0},
 {'event_id': 'F02',
  'goes_class': 'C4.8',
  'start_utc': '2028-03-11T08:54:31Z',
  'sun_l_mid_deg': 78.52027123117915,
  'sun_b_mid_deg': -58.95222450641172,
  'polarization_fraction': 0.3,
  'native_polarization_angle_deg': 30.0},
 {'event_id': 'F03',
  'goes_class': 'C1.0',
  'start_utc': '2028-03-23T19:23:27Z',
  'sun_l_mid_deg': 102.94305760631178,
  'sun_b_mid_deg': -60.02645689224458,
  'polarization_fraction': 0.3,
  'native_polarization_angle_deg': 60.0},
 {'event_id': 'F04',
  'goes_class': 'X4.8',
  'start_utc': '2028-04-01T23:26:26Z',
  'sun_l_mid_deg': 120.13966443209392,
  'sun_b_mid_deg': -57.95409601645304,
  'polarization_fraction': 0.21,
  'native_polarization_angle_deg': 45.0},
 {'event_id': 'F05',
  'goes_class': 'C7.5',
  'start_utc': '2028-04-22T12:23:15Z',
  'sun_l_mid_deg': 148.3987763547558,
  'sun_b_mid_deg': -47.0504352535624,
  'polarization_fraction': 0.1,
  'native_polarization_angle_deg': 90.0},
 {'event_id': 'F06',
  'goes_class': 'C3.1',
  'start_utc': '2028-05-10T17:03:00Z',
  'sun_l_mid_deg': 163.84312500894703,
  'sun_b_mid_deg': -33.78955504530652,
  'polarization_fraction': 0.0,
  'native_polarization_angle_deg': 0.0},
 {'event_id': 'F07',
  'goes_class': 'M5.6',
  'start_utc': '2028-05-20T19:15:45Z',
  'sun_l_mid_deg': 170.2909324546729,
  'sun_b_mid_deg': -25.823147528854975,
  'polarization_fraction': 0.3,
  'native_polarization_angle_deg': 120.0},
 {'event_id': 'F08',
  'goes_class': 'C8.5',
  'start_utc': '2028-05-31T00:53:15Z',
  'sun_l_mid_deg': 175.96630053493084,
  'sun_b_mid_deg': -17.522221444306048,
  'polarization_fraction': 0.25,
  'native_polarization_angle_deg': 150.0}]


def goes_peak(label):
    match = re.fullmatch(r'([CMX])([0-9]+(?:\.[0-9]+)?)', label)
    if match is None:
        raise ValueError(f'Use a numerical class such as C4.8, M4.8, X4.8: {label}')
    value = {'C': 1e-6, 'M': 1e-5, 'X': 1e-4}[match[1]] * float(match[2])
    if not np.isfinite(value) or value <= 0:
        raise ValueError('GOES amplitude must be positive')
    return value


def evaluate_model(parameters):
    """Full-1200-s-mean differential density; frozen native templates + f_3pow."""
    if parameters['thermal_kT_keV'] != 2.8 or parameters['thermal_abundance'] != 1:
        raise ValueError('The supplied thermal basis is fixed at kT=2.8 keV, abundance=1')
    nucleus = np.loadtxt(HERE/'templates/nuclear_unit.txt.gz')
    vern = np.loadtxt(HERE/'templates/vern_unit.txt.gz')
    thermal = np.loadtxt(HERE/'templates/thermal_unit_EM49.txt.gz')
    np.testing.assert_array_equal(nucleus[:, :2], vern[:, :2])
    np.testing.assert_array_equal(nucleus[:, :2], thermal[:, :2])
    low, high = nucleus[:, 0], nucleus[:, 1]
    # The native model used findgen()*float(.1)+float(1), then float32 means.
    grid = np.arange(99991, dtype=np.float32)*np.float32(.1)+np.float32(1.)
    native_x = ((grid[:-1]+grid[1:])/np.float32(2.))[990:].astype(float)
    assert len(native_x) == len(low)
    if parameters['line22_centroid_keV'] != 2223 or parameters['line22_sigma_keV'] != 1:
        raise ValueError('The frozen native Gaussian basis is for 2223 keV, sigma=1 keV only')
    sparse = np.loadtxt(HERE/'templates/line2223_unit_sparse.txt.gz')
    line = np.zeros(len(low))
    index = np.searchsorted(low, sparse[:, 0])
    np.testing.assert_array_equal(low[index], sparse[:, 0])
    np.testing.assert_array_equal(high[index], sparse[:, 1])
    line[index] = sparse[:, 2]
    p = parameters
    pivot, b1, b2 = p['f3pow_pivot_keV'], p['f3pow_break1_keV'], p['f3pow_break2_keV']
    g1, g2, g3 = p['f3pow_index1'], p['f3pow_index2'], p['f3pow_index3']
    if not (0 < b1 < b2 and min(g1, g2, g3) > 0):
        raise ValueError('Require increasing positive breaks and positive photon indices')
    c1 = (pivot/b1)**(g1-g2)
    c2 = c1*(pivot/b2)**(g2-g3)
    continuum = p['f3pow_K'] * np.where(native_x <= b1, (pivot/native_x)**g1,
        np.where(native_x <= b2, c1*(pivot/native_x)**g2, c2*(pivot/native_x)**g3))
    components = np.array([p['nuclear_norm']*nucleus[:, 2],
        p['line22_flux_ph_cm2_s']*line, p['vern_norm']*vern[:, 2],
        p['thermal_EM_1e49_cm3']*thermal[:, 2], continuum])
    if not np.all(np.isfinite(components)) or np.any(components < 0):
        raise ValueError('Model must be nonnegative and finite')
    return low, high, components


def write_dp(path, x, y, comment):
    with path.open('w') as stream:
        stream.write('# '+comment+'\nIP LinLin\n')
        for a, b in zip(x, y):
            stream.write(f'DP {a:.10f} {b:.16e}\n')



def read_orientation(event):
    """Read the supplied native cut for this event; keep every field as text."""
    # cosi-sim copy: the native cuts are in the library directories DC5/sources/Solar/<name>/
    matches = list((HERE.parents[1]/'sources'/'Solar').glob(
        'Solar_'+event['event_id']+'_*/*_cut.ori'))
    if len(matches) != 1:
        raise ValueError('Expected one bundled orientation cut for '+event['event_id'])
    rows = [line.split() for line in matches[0].read_text().splitlines()
            if line.startswith('OG ')]
    if any(len(row) != 9 for row in rows):
        raise ValueError('Native orientation rows must have nine OG fields')
    stamps = [Decimal(row[1]) for row in rows]
    expected = [Decimal(event['start_unix_s'])+i for i in range(DURATION_S+1)]
    if stamps != expected:
        raise ValueError('Event time and bundled orientation cut do not match: '+event['event_id'])
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True,
                        help='New output root for source_file/ and flare_manifest.csv')
    out = parser.parse_args().output.resolve()
    if (out/'source_file').exists():
        raise FileExistsError('Choose a new output directory to preserve existing files')
    low, high, components = evaluate_model(PARAMETERS)
    density = components.sum(0)
    energy = np.r_[100., (low+high)/2, 10000.]
    shape = np.r_[density[0], density, density[-1]]
    integral = getattr(np, 'trapezoid', None) or np.trapz
    reference_flux = float(integral(shape, energy))
    lc = np.loadtxt(HERE/'lightcurve_shape.txt')
    if lc[0,0] != 0 or lc[-1,0] != DURATION_S:
        raise ValueError('LC support must match DURATION_S')
    np.testing.assert_allclose(integral(lc[:,1], lc[:,0]), DURATION_S, rtol=2e-15)
    events = []
    for settings in EVENTS:
        e = dict(settings)
        start = datetime.fromisoformat(e['start_utc'].replace('Z', '+00:00'))
        epoch = int(start.timestamp())
        pf, pa = e['polarization_fraction'], e['native_polarization_angle_deg']
        if not np.isfinite(pf) or not 0 <= pf <= 1 or not np.isfinite(pa) or not 0 <= pa < 180:
            raise ValueError('Invalid PF or PA for '+e['event_id'])
        e.update(start_unix_s=epoch, midpoint_unix_s=epoch+DURATION_S//2,
                 stop_unix_s=epoch+DURATION_S,
                 source_name='Solar_'+e['event_id']+'_'+e['goes_class'].replace('.', ''),
                 duration_s=DURATION_S, polarization_percent=100*pf)
        for key, offset in [('start',0), ('midpoint',DURATION_S//2), ('stop',DURATION_S)]:
            e[key+'_utc'] = (start+timedelta(seconds=offset)).isoformat(timespec='seconds').replace('+00:00','Z')
        e['scale_from_X48'] = goes_peak(e['goes_class'])/goes_peak(REFERENCE_CLASS)
        e['mean_flux_ph_cm2_s'] = reference_flux*e['scale_from_X48']
        e['fluence_ph_cm2'] = e['mean_flux_ph_cm2_s']*DURATION_S
        e['start_shifted_s'] = float(Decimal(epoch)-T_REF)
        e['stop_shifted_s'] = float(Decimal(epoch+DURATION_S)-T_REF)
        events.append(e)
    cuts = {e['event_id']:read_orientation(e) for e in events}
    for mode in ['absolute', 'shifted']:
        folder = out/'source_file'/mode
        folder.mkdir(parents=True)
        write_dp(folder/'Solar_spectrum.dat', energy, shape,
            'Shared X4.8 reference SHAPE only, 100-10000 keV; each source .Flux controls its total normalization.')
        for e in events:
            name = e['source_name']
            shift = T_REF if mode == 'shifted' else Decimal(0)
            lc_name = name+('_lightcurve_shifted.dat' if mode=='shifted' else '_lightcurve.dat')
            ori_name = name+('_cut_normed.ori' if mode=='shifted' else '_cut.ori')
            with (folder/lc_name).open('w') as stream:
                stream.write('# '+mode+' seconds; same dimensionless mean-one Gaussian.\nIP LinLin\n')
                for x,y in lc:
                    stamp = Decimal(e['start_unix_s'])+Decimal(f'{x:.9f}')-shift
                    stream.write(f'DP {stamp:.9f} {y:.16e}\n')
            with (folder/ori_name).open('w') as stream:
                stream.write('# Type OrientationsGalactic\n# Native nine-token MEGAlib OG format.\n')
                for row in cuts[e['event_id']]:
                    stamp = Decimal(row[1])-shift
                    stream.write(f'OG {stamp:.9f} '+' '.join(row[2:9])+'\n')
                stream.write('EN\n')
            text = f"""# {e['event_id']} {e['goes_class']}; UTC {e['start_utc']} -- {e['stop_utc']}
# Clock: {mode}. See sim_time_reference.txt; run from this source folder.
# Shared spectrum supplies the shape. Flux is the full-1200-s mean, 100-10000 keV.
DataChallenge.Source {name}
{name}.ParticleType 1
{name}.Beam FarFieldPointSource 0 0
{name}.Orientation Galactic Fixed {e['sun_b_mid_deg']:.12f} {e['sun_l_mid_deg']:.12f}
{name}.Spectrum File Solar_spectrum.dat
{name}.Flux {e['mean_flux_ph_cm2_s']:.16e}
{name}.Lightcurve File false {lc_name}
{name}.Polarization galactic {e['polarization_fraction']:.8f} {e['native_polarization_angle_deg']:.8f}
{name}.EarthOccultation false
"""
            (folder/(name+'.source')).write_text(text)
            prefix = '' if mode=='absolute' else 'shifted_'
            for key, basename in [('source_file', name+'.source'), ('spectrum_file', 'Solar_spectrum.dat'),
                                  ('lightcurve_file', lc_name), ('orientation_file', ori_name)]:
                e[prefix+key] = f'source_file/{mode}/{basename}'
        refs = f"""# MEGAlib simulation time reference for DC5 solar F01-F08
active_clock {mode}
t_ref {T_REF}
reference_definition first OG timestamp of the FULL three-month original orientation file
orientation_file {ORIENTATION_SOURCE_NAME}
time_conversion_absolute_from_shifted t_absolute = t_shifted + t_ref, ONCE
absolute_variant_addition none; its event times are already absolute Unix seconds
native_orientation_format OG time lat_x lon_x lat_z lon_z altitude Earth_lat Earth_lon
# event source LC ori absolute_start absolute_stop shifted_start shifted_stop orientation_rows
"""
        for e in events:
            prefix = '' if mode=='absolute' else 'shifted_'
            refs += ' '.join([e['event_id'], Path(e[prefix+'source_file']).name,
                Path(e[prefix+'lightcurve_file']).name, Path(e[prefix+'orientation_file']).name,
                str(e['start_unix_s']), str(e['stop_unix_s']),
                str(Decimal(e['start_unix_s'])-T_REF), str(Decimal(e['stop_unix_s'])-T_REF),
                str(DURATION_S+1)])+'\n'
        (folder/'sim_time_reference.txt').write_text(refs)
    with (out/'flare_manifest.csv').open('w',newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(events[0]))
        writer.writeheader()
        writer.writerows(events)
    print(f'Created {len(events)} flares in absolute/shifted editions.')
    print(f'X4.8 mean 100-10000 keV flux: {reference_flux:.16g} ph cm^-2 s^-1')
    print('Output:', out)


if __name__ == '__main__':
    main()

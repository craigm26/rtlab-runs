#!/usr/bin/env python3
"""Stage 0 Fast-Fail Preflight Linter, Cost Estimator & Powder XRD Fingerprint Generator.

Run in <1 second before spending minutes or hours on Quantum ESPRESSO DFPT:

    python3 preflight.py dryruns/h3s-200gpa-dryrun.json
    python3 preflight.py dryruns/h3s-200gpa-dryrun.json --xrd --json
    python3 preflight.py jobs/li2bh6-0gpa-q2.json --check-hull agm001192748

Checks performed (pure Python stdlib; uses spglib automatically if installed):
  1. Schema & published-materials-only gate + UPF SHA-256 format verification.
  2. Periodic minimum interatomic distance across 3x3x3 images & PAW/USPP core-sphere
     overlap check (Rcut_US(A) + Rcut_US(B) < d_min(A,B)) using official PSlibrary 1.0.0 radii.
  3. Translational centering / conventional-vs-primitive cell check (spglib if present,
     plus exact stdlib fractional-translation detector for I/F/C/A/B-centered cells).
  4. Calibrated Colab CPU wall-time & compute-tier classifier (Tier 1 Colab vs Tier 2/3 HPC).
  5. Optional multi-hull Alexandria PBE vs PBEsol stability cross-check (flags PBEsol traps).
  6. Zero-compute simulated powder XRD reflection fingerprint (Cu K-alpha 1.5406 A) to
     help experimentalists identify phases without waiting for phonons.
"""
import argparse
import json
import math
import re
import sys
import urllib.request
from pathlib import Path

BOHR_PER_ANG = 1.8897259886
ANG_PER_BOHR = 1.0 / BOHR_PER_ANG

# Official QE PSlibrary 1.0.0 PAW/USPP ultrasoft augmentation cutoff radii (Bohr).
# Override automatically if a local UPF file is inspected via parse_upf_rcut().
PSLIB_RCUT_BOHR = {
    'H': 1.00, 'He': 1.40, 'Li': 1.80, 'Be': 1.60, 'B': 1.60, 'C': 1.60, 'N': 1.40, 'O': 1.40,
    'F': 1.40, 'Na': 2.20, 'Mg': 2.20, 'Al': 2.00, 'Si': 1.80, 'P': 1.80, 'S': 1.70, 'Cl': 1.70,
    'K': 2.40, 'Ca': 2.30, 'Sc': 2.30, 'Ti': 2.20, 'V': 2.20, 'Cr': 2.20, 'Mn': 2.20, 'Fe': 2.20,
    'Co': 2.20, 'Ni': 2.20, 'Cu': 2.20, 'Zn': 2.20, 'Ga': 2.10, 'Ge': 2.00, 'As': 2.00, 'Se': 1.90,
    'Y': 2.40, 'Zr': 2.30, 'Nb': 2.30, 'Mo': 2.30, 'Ru': 2.30, 'Rh': 2.30, 'Pd': 2.30, 'Ag': 2.40,
    'Sn': 2.20, 'Sb': 2.20, 'Te': 2.10, 'Ba': 2.50, 'La': 2.50, 'Ce': 2.50, 'Pr': 2.50, 'Lu': 2.40,
    'Hf': 2.30, 'Ta': 2.30, 'W': 2.30, 'Re': 2.30, 'Os': 2.30, 'Ir': 2.30, 'Pt': 2.40, 'Au': 2.40,
    'Hg': 2.40, 'Pb': 2.40, 'Bi': 2.40,
}

# Approximate valence electrons in standard PSlibrary 1.0.0 PAW pseudopotentials (for cost model).
VALENCE_ELEC = {
    'H': 1, 'Li': 3, 'Be': 4, 'B': 3, 'C': 4, 'N': 5, 'O': 6, 'F': 7, 'Na': 9, 'Mg': 10,
    'Al': 3, 'Si': 4, 'P': 5, 'S': 6, 'Cl': 7, 'K': 9, 'Ca': 10, 'Sc': 11, 'Ti': 12, 'V': 13,
    'Cr': 14, 'Mn': 15, 'Fe': 16, 'Co': 17, 'Ni': 18, 'Cu': 11, 'Zn': 12, 'Y': 11, 'Zr': 12,
    'Nb': 13, 'Mo': 14, 'Ru': 16, 'Rh': 17, 'Pd': 18, 'Ag': 11, 'Sn': 14, 'Ba': 10, 'La': 11,
    'Lu': 25, 'Ir': 15, 'Pt': 18, 'Au': 11, 'Hg': 12, 'Pb': 14,
}

ATOMIC_NUMBER = {
    'H': 1, 'He': 2, 'Li': 3, 'Be': 4, 'B': 5, 'C': 6, 'N': 7, 'O': 8, 'F': 9, 'Ne': 10,
    'Na': 11, 'Mg': 12, 'Al': 13, 'Si': 14, 'P': 15, 'S': 16, 'Cl': 17, 'K': 19, 'Ca': 20,
    'Sc': 21, 'Ti': 22, 'V': 23, 'Cr': 24, 'Mn': 25, 'Fe': 26, 'Co': 27, 'Ni': 28, 'Cu': 29,
    'Zn': 30, 'Ga': 31, 'Ge': 32, 'As': 33, 'Se': 34, 'Y': 39, 'Zr': 40, 'Nb': 41, 'Mo': 42,
    'Ru': 44, 'Rh': 45, 'Pd': 46, 'Ag': 47, 'Sn': 50, 'Sb': 51, 'Te': 52, 'Ba': 56, 'La': 57,
    'Ce': 58, 'Pr': 59, 'Lu': 71, 'Hf': 72, 'Ta': 73, 'W': 74, 'Re': 75, 'Os': 76, 'Ir': 77,
    'Pt': 78, 'Au': 79, 'Hg': 80, 'Pb': 82, 'Bi': 83,
}

# Standard Bravais centering translations to catch unreduced conventional cells without spglib.
CENTERING_SHIFTS = (
    ('I-centered (BCC)', [(0.5, 0.5, 0.5)]),
    ('F-centered (FCC)', [(0.0, 0.5, 0.5), (0.5, 0.0, 0.5), (0.5, 0.5, 0.0)]),
    ('C-centered', [(0.5, 0.5, 0.0)]),
    ('A-centered', [(0.0, 0.5, 0.5)]),
    ('B-centered', [(0.5, 0.0, 0.5)]),
    ('R-centered (hex)', [(2.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0), (1.0 / 3.0, 2.0 / 3.0, 2.0 / 3.0)]),
)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def cell_volume(cell):
    return abs(_dot(cell[0], _cross(cell[1], cell[2])))


def reciprocal_lattice(cell):
    """Return 2*pi * (A^-1)^T in inverse Angstrom."""
    a1, a2, a3 = cell
    vol = _dot(a1, _cross(a2, a3))
    if abs(vol) < 1e-12:
        raise ValueError('degenerate lattice cell (zero volume)')
    s = 2.0 * math.pi / vol
    b1 = tuple(x * s for x in _cross(a2, a3))
    b2 = tuple(x * s for x in _cross(a3, a1))
    b3 = tuple(x * s for x in _cross(a1, a2))
    return (b1, b2, b3)


def frac_to_cart(cell, f):
    return (
        f[0] * cell[0][0] + f[1] * cell[1][0] + f[2] * cell[2][0],
        f[0] * cell[0][1] + f[1] * cell[1][1] + f[2] * cell[2][1],
        f[0] * cell[0][2] + f[1] * cell[1][2] + f[2] * cell[2][2],
    )


def parse_upf_rcut(upf_path):
    """Extract max augmentation/us cutoff radius (Bohr) from a local QE UPF file if available."""
    text = Path(upf_path).read_text(errors='replace')
    radii = []
    for pat in (
        r'cutoff_radius\s*=\s*"([0-9.E+-]+)"',
        r'ultrasoft_cutoff_radius\s*=\s*"([0-9.E+-]+)"',
        r'Rcut\s+US\s*:\s*([0-9.]+)',
    ):
        for m in re.findall(pat, text):
            try:
                v = float(m)
                if 0.2 <= v <= 6.0:
                    radii.append(v)
            except ValueError:
                pass
    return max(radii) if radii else None


def min_interatomic_distances(cell, positions):
    """Compute minimum periodic distance (Angstrom) per unordered element pair across 3x3x3 images."""
    n = len(positions)
    pair_min = {}
    shortest = None
    for i in range(n):
        ei, xi, yi, zi = positions[i]
        for j in range(i, n):
            ej, xj, yj, zj = positions[j]
            best = float('inf')
            for da in (-1, 0, 1):
                for db in (-1, 0, 1):
                    for dc in (-1, 0, 1):
                        if i == j and da == 0 and db == 0 and dc == 0:
                            continue
                        df = ((xj + da) - xi, (yj + db) - yi, (zj + dc) - zi)
                        dx, dy, dz = frac_to_cart(cell, df)
                        d = math.sqrt(dx * dx + dy * dy + dz * dz)
                        if d < best:
                            best = d
            key = tuple(sorted((ei, ej)))
            if best < pair_min.get(key, float('inf')):
                pair_min[key] = best
            if shortest is None or best < shortest['dist_angstrom']:
                shortest = {'pair': f'{key[0]}-{key[1]}', 'dist_angstrom': round(best, 4),
                            'dist_bohr': round(best * BOHR_PER_ANG, 4)}
    return pair_min, shortest


def check_paw_overlap(cell, positions, upf_dir=None, species=None):
    """Check Rcut_US(A) + Rcut_US(B) < d_min(A,B) for every atom pair."""
    rcuts = {}
    if species:
        for el, _, upf_name in species:
            r = None
            if upf_dir and (Path(upf_dir) / upf_name).is_file():
                r = parse_upf_rcut(Path(upf_dir) / upf_name)
            rcuts[el] = r if r is not None else PSLIB_RCUT_BOHR.get(el, 2.0)
    pair_min, shortest = min_interatomic_distances(cell, positions)
    overlaps = []
    pair_report = []
    for (a, b), d_ang in sorted(pair_min.items()):
        d_bohr = d_ang * BOHR_PER_ANG
        ra = rcuts.get(a, PSLIB_RCUT_BOHR.get(a, 2.0))
        rb = rcuts.get(b, PSLIB_RCUT_BOHR.get(b, 2.0))
        rsum = ra + rb
        margin = d_bohr - rsum
        row = {
            'pair': f'{a}-{b}',
            'd_min_angstrom': round(d_ang, 4),
            'd_min_bohr': round(d_bohr, 4),
            'rcut_sum_bohr': round(rsum, 3),
            'margin_bohr': round(margin, 3),
            'overlap': margin < 0.0,
        }
        pair_report.append(row)
        if margin < 0.0:
            overlaps.append(row)
    return {'shortest_bond': shortest, 'pairs': pair_report, 'overlaps': overlaps, 'ok': not overlaps}


def _wrap_dist(f1, f2):
    d = [((f1[k] - f2[k] + 0.5) % 1.0) - 0.5 for k in range(3)]
    return math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])


def check_primitive_cell(cell, positions, tol=1e-3):
    """Detect whether the cell is primitive or an unreduced conventional/supercell."""
    try:
        import spglib  # type: ignore
        elems = sorted({p[0] for p in positions})
        numbers = [elems.index(p[0]) + 1 for p in positions]
        fracs = [[p[1], p[2], p[3]] for p in positions]
        prim = spglib.find_primitive((cell, fracs, numbers), symprec=tol)
        ds = spglib.get_symmetry_dataset((cell, fracs, numbers), symprec=tol)
        if prim is not None:
            prim_nat = len(prim[2])
            sg = f"{ds.international} (#{ds.number})" if ds is not None else 'unknown'
            return {
                'method': 'spglib',
                'is_primitive': prim_nat == len(positions),
                'input_nat': len(positions),
                'primitive_nat': prim_nat,
                'space_group': sg,
                'reduction_factor': round(len(positions) / max(1, prim_nat), 2),
            }
    except Exception:
        pass

    # Stdlib fallback: detect Bravais centering translations and 2x2x2 trivial supercell shifts.
    by_el = {}
    for el, x, y, z in positions:
        by_el.setdefault(el, []).append((x % 1.0, y % 1.0, z % 1.0))

    def has_translation(shift):
        for el, pts in by_el.items():
            for p in pts:
                shifted = ((p[0] + shift[0]) % 1.0, (p[1] + shift[1]) % 1.0, (p[2] + shift[2]) % 1.0)
                if not any(_wrap_dist(shifted, q) < tol for q in pts):
                    return False
        return True

    for label, shifts in CENTERING_SHIFTS:
        if all(has_translation(s) for s in shifts):
            factor = len(shifts) + 1
            return {
                'method': 'stdlib-centering',
                'is_primitive': False,
                'input_nat': len(positions),
                'primitive_nat': len(positions) // factor,
                'centering_detected': label,
                'reduction_factor': float(factor),
            }

    for axis, shift in (('a/2', (0.5, 0.0, 0.0)), ('b/2', (0.0, 0.5, 0.0)), ('c/2', (0.0, 0.0, 0.5))):
        if has_translation(shift):
            return {
                'method': 'stdlib-supercell',
                'is_primitive': False,
                'input_nat': len(positions),
                'primitive_nat': len(positions) // 2,
                'centering_detected': f'2x supercell along {axis}',
                'reduction_factor': 2.0,
            }

    return {
        'method': 'stdlib-centering',
        'is_primitive': True,
        'input_nat': len(positions),
        'primitive_nat': len(positions),
        'reduction_factor': 1.0,
    }


def estimate_colab_cost(spec):
    """Empirical Colab High-RAM wall-time & tier estimate calibrated to RT Lab runs.

    Anchors (RT Lab measured / verified):
      - MgB2 (3 atoms, 8 e-, q=6^3, kscf=16..48): ~8-28 min High-RAM
      - H3S Im-3m (4 atoms, 9 e-, q=4^3, kscf=12^3): ~15-35 min High-RAM
      - Li2BH6 Fm-3m (9 atoms, 15 e-, q=2^3, kscf=8^3): ~32 min High-RAM (75 min standard CPU)
      - LaSc2H24 P6/mmm (27 atoms, 57 e-, q=2^3..4^3): ~720-7200+ min -> Tier 3 Partner HPC
      - Property SCF+NSCF+DOS (2-8 atoms): ~1-8 min High-RAM
    """
    positions = spec.get('positions') or []
    nat = len(positions)
    nelec = sum(VALENCE_ELEC.get(p[0], 10) for p in positions)
    recipe = spec.get('recipe', 'crystal')
    kscf = spec.get('kscf') or [8, 8, 8]
    nk_full = max(1, int(kscf[0]) * int(kscf[1]) * int(kscf[2]))
    ecut_scale = (float(spec.get('ecutwfc', 60)) / 60.0) ** 1.4
    spin_mult = 1.8 if int(spec.get('nspin', 1)) == 2 else 1.0

    if recipe == 'property':
        knscf = spec.get('knscf') or kscf
        nk_nscf = max(1, int(knscf[0]) * int(knscf[1]) * int(knscf[2]))
        # Calibrated to 1-4 atom FeNi/NaFeO2/Si/Pt (~1-10 min on Colab High-RAM; symmetry reduces full k-mesh)
        k_eff = (nk_full + 0.35 * nk_nscf) ** 0.52
        est_min = 0.5 + 0.00018 * (nelec ** 2.1) * k_eff * ecut_scale * spin_mult
        est_min = max(1.0, round(est_min, 1))
        tier = 'Tier 1 (Colab CPU)' if est_min <= 45 else ('Tier 2 (Workstation)' if est_min <= 240 else 'Tier 3 (Partner HPC)')
        return {
            'nat': nat,
            'approx_valence_electrons': nelec,
            'recipe': recipe,
            'est_highmem_minutes': est_min,
            'est_colab_units': round(est_min / 60.0 * 0.14, 3),
            'recommended_tier': tier,
            'colab_feasible': est_min <= 60.0,
        }

    # DFPT scaling anchored to li2bh6-0gpa-q2 (nat=9, nelec=15, kscf=8^3=512, q=2^3=8 -> ~32 min High-RAM)
    q = spec.get('q') or [2, 2, 2]
    nq_full = max(1, int(q[0]) * int(q[1]) * int(q[2]))
    # DFPT scales roughly as nat * (nelec^2.4) * (nk_full^0.55) * (nq_full^0.65) (symmetry reduces full grids)
    ref = 9.0 * (15.0 ** 2.4) * (512.0 ** 0.55) * (8.0 ** 0.65)
    cur = max(1, nat) * (max(1, nelec) ** 2.4) * (nk_full ** 0.55) * (nq_full ** 0.65)
    est_min = round(max(4.0, 32.0 * (cur / ref) * ecut_scale * spin_mult), 1)

    if est_min <= 75.0:
        tier = 'Tier 1 (Colab CPU)'
    elif est_min <= 360.0:
        tier = 'Tier 2 (Workstation / Cloud)'
    else:
        tier = 'Tier 3 (Partner HPC)'
    return {
        'nat': nat,
        'approx_valence_electrons': nelec,
        'recipe': recipe,
        'kscf': kscf,
        'q': q,
        'est_highmem_minutes': est_min,
        'est_colab_units': round(est_min / 60.0 * 0.14, 3),
        'recommended_tier': tier,
        'colab_feasible': est_min <= 75.0,
    }


def simulate_xrd(cell, positions, wavelength_a=1.5406, two_theta_min=10.0, two_theta_max=90.0, top_n=12):
    """Zero-compute powder XRD peak table (Cu K-alpha 1.5406 A default) for experimental phase ID."""
    b1, b2, b3 = reciprocal_lattice(cell)
    g_max = 4.0 * math.pi * math.sin(math.radians(two_theta_max / 2.0)) / wavelength_a
    # Safe Miller index bounds from reciprocal vector norms
    norms = [max(1e-6, math.sqrt(_dot(v, v))) for v in (b1, b2, b3)]
    # Add safety factor for oblique cells
    vol_b = abs(_dot(b1, _cross(b2, b3)))
    hmax = [min(10, max(2, int(math.ceil(g_max * math.sqrt(_dot(_cross(b2, b3), _cross(b2, b3))) / max(1e-9, vol_b))) + 1)),
            min(10, max(2, int(math.ceil(g_max * math.sqrt(_dot(_cross(b3, b1), _cross(b3, b1))) / max(1e-9, vol_b))) + 1)),
            min(10, max(2, int(math.ceil(g_max * math.sqrt(_dot(_cross(b1, b2), _cross(b1, b2))) / max(1e-9, vol_b))) + 1))]

    # Group equivalent reflections by 2-theta (0.08 deg tolerance)
    peaks = []
    for h in range(-hmax[0], hmax[0] + 1):
        for k in range(-hmax[1], hmax[1] + 1):
            for l in range(-hmax[2], hmax[2] + 1):
                if h == 0 and k == 0 and l == 0:
                    continue
                gx = h * b1[0] + k * b2[0] + l * b3[0]
                gy = h * b1[1] + k * b2[1] + l * b3[1]
                gz = h * b1[2] + k * b2[2] + l * b3[2]
                g = math.sqrt(gx * gx + gy * gy + gz * gz)
                if g < 1e-6 or g > g_max:
                    continue
                sin_th = g * wavelength_a / (4.0 * math.pi)
                if sin_th >= 1.0:
                    continue
                two_theta = math.degrees(2.0 * math.asin(sin_th))
                if two_theta < two_theta_min or two_theta > two_theta_max:
                    continue
                # Structure factor F(hkl) with smooth Gaussian form-factor decay f(s) ~ Z * exp(-1.5 * s^2)
                s_val = sin_th / wavelength_a
                re_f = 0.0
                im_f = 0.0
                for el, x, y, z in positions:
                    z_num = ATOMIC_NUMBER.get(el, 10)
                    ff = z_num * math.exp(-1.5 * s_val * s_val)
                    phase = 2.0 * math.pi * (h * x + k * y + l * z)
                    re_f += ff * math.cos(phase)
                    im_f += ff * math.sin(phase)
                f2 = re_f * re_f + im_f * im_f
                if f2 < 1e-3:
                    continue
                th = math.radians(two_theta / 2.0)
                lp = (1.0 + math.cos(2.0 * th) ** 2) / (math.sin(th) ** 2 * math.cos(th))
                intensity = f2 * lp
                d_hkl = 2.0 * math.pi / g
                peaks.append((two_theta, d_hkl, intensity, (h, k, l)))

    peaks.sort(key=lambda r: r[0])
    merged = []
    for tt, d_hkl, inten, hkl in peaks:
        if merged and abs(tt - merged[-1]['two_theta_deg']) < 0.08:
            merged[-1]['raw_intensity'] += inten
            merged[-1]['multiplicity'] += 1
        else:
            merged.append({
                'two_theta_deg': round(tt, 2),
                'd_spacing_angstrom': round(d_hkl, 4),
                'hkl_example': list(hkl),
                'multiplicity': 1,
                'raw_intensity': inten,
            })
    if not merged:
        return []
    max_i = max(p['raw_intensity'] for p in merged)
    for p in merged:
        p['rel_intensity'] = round(100.0 * p['raw_intensity'] / max_i, 1)
        p.pop('raw_intensity')
    merged = [p for p in merged if p['rel_intensity'] >= 1.0]
    merged.sort(key=lambda p: (-p['rel_intensity'], p['two_theta_deg']))
    return sorted(merged[:top_n], key=lambda p: p['two_theta_deg'])


def check_alexandria_hulls(alexandria_ids, timeout=30):
    """Compare Alexandria PBE vs PBEsol hull distances to catch PBEsol-only hydride traps."""
    results = []
    for mid in alexandria_ids:
        entry = {'id': mid, 'pbe_mev_atom': None, 'pbesol_mev_atom': None, 'decomposition_pbe': None, 'pbesol_trap': False}
        for db, key in (('pbe', 'pbe_mev_atom'), ('pbesol', 'pbesol_mev_atom')):
            url = (
                f'https://alexandria.icams.rub.de/{db}/v1/structures/{mid}'
                '?response_fields=chemical_formula_reduced,_alexandria_hull_distance,_alexandria_decomposition'
            )
            try:
                with urllib.request.urlopen(url, timeout=timeout) as r:
                    data = json.loads(r.read().decode('utf-8')).get('data')
                if data:
                    attr = data['attributes']
                    entry['formula'] = attr.get('chemical_formula_reduced')
                    hd = attr.get('_alexandria_hull_distance')
                    if hd is not None:
                        entry[key] = round(1000.0 * float(hd), 1)
                    if db == 'pbe':
                        entry['decomposition_pbe'] = attr.get('_alexandria_decomposition') or '-'
            except Exception as e:
                entry[f'{db}_error'] = str(e)[:120]
        if entry['pbe_mev_atom'] is not None and entry['pbesol_mev_atom'] is not None:
            if entry['pbe_mev_atom'] - entry['pbesol_mev_atom'] >= 30.0:
                entry['pbesol_trap'] = True
        results.append(entry)
    return results


def preflight_spec(spec, upf_dir=None, include_xrd=False):
    """Run all offline Stage-0 preflight checks on a job/dry-run spec dict."""
    blockers = []
    warnings = []

    if spec.get('published') is not True:
        blockers.append('NOT_PUBLISHED: spec must declare "published": true (published materials only)')
    if not spec.get('id') or not re.fullmatch(r'[a-z0-9-]{3,48}', str(spec.get('id'))):
        blockers.append('BAD_ID: id must match ^[a-z0-9-]{3,48}$')

    upfs = spec.get('upf') or {}
    if not upfs:
        blockers.append('MISSING_UPF: spec must pin pseudopotentials by SHA-256 in "upf"')
    for fn, digest in upfs.items():
        if not re.fullmatch(r'[0-9a-f]{64}', str(digest)):
            blockers.append(f'BAD_UPF_SHA256: {fn} digest is not 64 lowercase hex chars')

    cell = spec.get('cell_angstrom')
    positions = spec.get('positions')
    species = spec.get('species')
    if not cell or not positions:
        # Legacy mgb2 recipe uses built-in geometry
        if spec.get('recipe') == 'mgb2':
            return {
                'id': spec.get('id'),
                'recipe': 'mgb2',
                'passed': not blockers,
                'blockers': blockers,
                'warnings': ['Legacy mgb2 recipe uses built-in hexagonal MgB2 geometry.'],
            }
        blockers.append('MISSING_GEOMETRY: cell_angstrom and positions are required')
        return {'id': spec.get('id'), 'passed': False, 'blockers': blockers, 'warnings': warnings}

    vol = cell_volume(cell)
    if vol < 5.0:
        blockers.append(f'DEGENERATE_CELL: cell volume {vol:.3f} A^3 is unphysically small')

    paw = check_paw_overlap(cell, positions, upf_dir=upf_dir, species=species)
    if not paw['ok']:
        for ov in paw['overlaps']:
            blockers.append(
                f"PAW_CORE_OVERLAP: {ov['pair']} d_min={ov['d_min_bohr']} Bohr < "
                f"Rcut_sum={ov['rcut_sum_bohr']} Bohr (switch to harder high-pressure UPF)"
            )

    prim = check_primitive_cell(cell, positions)
    if not prim['is_primitive']:
        warnings.append(
            f"NON_PRIMITIVE_CELL: {prim['input_nat']} atoms can reduce to {prim['primitive_nat']} atoms "
            f"({prim.get('centering_detected', prim.get('space_group', 'primitive'))}; "
            f"{prim['reduction_factor']}x cell reduction saves ~{int(prim['reduction_factor']**2)}x-{int(prim['reduction_factor']**3)}x DFPT cost)"
        )

    cost = estimate_colab_cost(spec)
    if not cost['colab_feasible']:
        warnings.append(
            f"EXCEEDS_COLAB_TIER: estimated ~{cost['est_highmem_minutes']:.0f} min High-RAM "
            f"-> route to {cost['recommended_tier']}"
        )

    # Check if pressure is high-pressure vs ambient 1 bar
    p_gpa = float(spec.get('pressure_gpa', 0.0) or 0.0)
    if p_gpa > 1.0:
        warnings.append(
            f'HIGH_PRESSURE_CONTROL: pressure_gpa={p_gpa:g} GPa — keep strictly separate from RT Lab 1-bar claims'
        )

    # Hydrogen ZPE advisory for H-bearing structures
    has_h = any(p[0] == 'H' for p in positions)
    if has_h and spec.get('recipe') == 'crystal':
        warnings.append(
            'ANHARMONIC_ZPE_NOTE: H-bearing harmonic DFPT omits quantum zero-point energy (~50-150 meV/atom); '
            'shallow soft modes (-120..-20 cm-1) belong on the Tier-3 SSCHA watchlist rather than hard disposal.'
        )

    report = {
        'schema': 'rtlab.preflight.v1',
        'id': spec.get('id'),
        'material': spec.get('material'),
        'track': spec.get('track', 'superconductors'),
        'recipe': spec.get('recipe', 'crystal'),
        'pressure_gpa': p_gpa,
        'cell_volume_a3': round(vol, 3),
        'volume_per_atom_a3': round(vol / len(positions), 3),
        'passed': not blockers,
        'blockers': blockers,
        'warnings': warnings,
        'paw_check': paw,
        'primitive_check': prim,
        'cost_estimate': cost,
    }
    if include_xrd:
        report['xrd_cu_ka'] = simulate_xrd(cell, positions)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description='Stage 0 Fast-Fail Preflight Linter for RT Lab / Matter for Humanity')
    ap.add_argument('spec', help='Path to jobs/<id>.json or dryruns/<id>.json')
    ap.add_argument('--upf-dir', help='Optional directory containing local UPF files for exact Rcut parsing')
    ap.add_argument('--xrd', action='store_true', help='Compute simulated Cu K-alpha powder XRD peaks')
    ap.add_argument('--check-hull', nargs='*', default=[], help='Optional Alexandria IDs to check PBE vs PBEsol hull')
    ap.add_argument('--json', action='store_true', help='Emit machine-readable JSON output')
    args = ap.parse_args(argv)

    spec = json.loads(Path(args.spec).read_text(encoding='utf-8'))
    rep = preflight_spec(spec, upf_dir=args.upf_dir, include_xrd=args.xrd)
    if args.check_hull:
        rep['hull_checks'] = check_alexandria_hulls(args.check_hull)
        for hc in rep['hull_checks']:
            if hc.get('pbesol_trap'):
                rep['warnings'].append(
                    f"PBESOL_HULL_TRAP: {hc['id']} ({hc.get('formula')}) is {hc['pbesol_mev_atom']} meV/atom PBEsol "
                    f"but {hc['pbe_mev_atom']} meV/atom PBE (decomposes to {hc['decomposition_pbe']})"
                )

    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        status = 'PASS' if rep['passed'] else 'FAIL (BLOCKED)'
        print(f"[Stage-0 Preflight] {rep['id']} ({rep.get('material', '?')}): {status}")
        if 'paw_check' in rep:
            sb = rep['paw_check']['shortest_bond']
            print(f"  Shortest bond: {sb['pair']} = {sb['dist_angstrom']} A ({sb['dist_bohr']} Bohr) | PAW overlap: {'NONE' if rep['paw_check']['ok'] else 'DETECTED'}")
        if 'primitive_check' in rep:
            pc = rep['primitive_check']
            print(f"  Primitive cell: {pc['is_primitive']} ({pc['input_nat']} -> {pc['primitive_nat']} atoms, via {pc['method']})")
        if 'cost_estimate' in rep:
            ce = rep['cost_estimate']
            print(f"  Est. runtime: ~{ce['est_highmem_minutes']} min High-RAM (~{ce['est_colab_units']} units) | {ce['recommended_tier']}")
        for b in rep['blockers']:
            print(f"  BLOCKER: {b}")
        for w in rep['warnings']:
            print(f"  WARNING: {w}")
        if rep.get('xrd_cu_ka'):
            print('  Simulated Cu K-alpha XRD top peaks (2theta deg, d A, I_rel%):')
            for p in rep['xrd_cu_ka'][:8]:
                print(f"    2theta={p['two_theta_deg']:6.2f} deg  d={p['d_spacing_angstrom']:6.4f} A  I={p['rel_intensity']:5.1f}%  hkl={tuple(p['hkl_example'])}")
    sys.exit(0 if rep['passed'] else 1)


if __name__ == '__main__':
    main()

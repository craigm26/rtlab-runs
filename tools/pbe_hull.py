"""Distance above the PBE convex hull for Alexandria entries, from the Alexandria OPTIMADE API (PBE database).
    python3 tools/pbe_hull.py agm001192748 agm001193145 ...
Why: the Alexandria phonon and e-ph sets are PBEsol, and the PBEsol database is much smaller than the PBE one. Hydrogen-rich
compounds can sit on the PBEsol hull because their competing phases are missing from it (notes/2026-12-11.md, section 2).
Check the PBE hull before treating a hydride as stable.
Data: Alexandria (Schmidt et al.), CC BY 4.0, https://alexandria.icams.rub.de/"""
import json, sys, urllib.request

for mid in sys.argv[1:]:
    url = f'https://alexandria.icams.rub.de/pbe/v1/structures/{mid}?response_fields=chemical_formula_reduced,_alexandria_hull_distance,_alexandria_decomposition'
    d = json.load(urllib.request.urlopen(url, timeout=60)).get('data')
    if not d:
        print(mid, 'not in the PBE database'); continue
    a = d['attributes']
    print(f"{mid} {a['chemical_formula_reduced']:12s} {1000 * a['_alexandria_hull_distance']:7.0f} meV/atom above the PBE hull"
          f"  (decomposes to:{a['_alexandria_decomposition'] or ' -'})")

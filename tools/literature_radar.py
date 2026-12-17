#!/usr/bin/env python3
"""Automated Preprint & Literature Triage Radar (for human-reviewed candidate briefs).

    python3 tools/literature_radar.py --category cond-mat.supr-con --max-results 15
    python3 tools/literature_radar.py --from-json fixture.json --markdown

Queries arXiv Atom API (or reads a local JSON fixture for offline/CI testing), extracts
reported pressures, Tc values, evidence classes, and scientific red flags (VCA doping,
PBEsol-only stability, megabar pressure, unconfirmed single-group claims), and produces a
concise Markdown/JSON triage brief for human review.

STRICT RULE: Read-only triage tool. Never files GitHub issues or PRs unattended, and
processes published/public preprints only.
"""
import argparse
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ARXIV_API = 'https://export.arxiv.org/api/query'
ATOM_NS = {'atom': 'http://www.w3.org/2005/Atom'}

_TC_RE = re.compile(r'\bT[_\s]?c\b[^.\n]{0,45}?(\d{2,3}(?:\.\d+)?)\s*K\b|\b(\d{2,3}(?:\.\d+)?)\s*K\b[^.\n]{0,30}?(?:superconduct|onset|transition)', re.I)
_GPA_RE = re.compile(r'(\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?)\s*GPa\b', re.I)
_AMBIENT_RE = re.compile(r'\b(ambient pressure|1\s*bar|0\s*GPa|zero pressure|atmospheric pressure)\b', re.I)
_MEASURED_RE = re.compile(r'\b(synthesiz|diamond anvil|electrical transport|zero resistance|meissner|magnetoresistance|squids?|ac susceptibility|thin film)\b', re.I)
_THEORY_RE = re.compile(r'\b(first[- ]principles|density functional|dfpt|eliashberg|allen[- ]dynes|sscha|ab initio|high[- ]throughput|machine learning)\b', re.I)

RED_FLAG_PATTERNS = (
    ('vca_doping_artifact', re.compile(r'\b(virtual crystal approximation|\bVCA\b|rigid[- ]band)\b', re.I)),
    ('pbesol_only_risk', re.compile(r'\bPBEsol\b', re.I)),
    ('megabar_pressure', re.compile(r'\b(1[5-9]\d|2\d\d|3\d\d)\s*GPa\b', re.I)),
    ('mlip_only_risk', re.compile(r'\b(MACE|MatterSim|SevenNet|universal interatomic potential|MLIP)\b', re.I)),
    ('anharmonic_needed', re.compile(r'\b(hydride|clathrate|H_?3S|LaH|ScH|La-Sc-H|BH_?6)\b', re.I)),
)


def classify_paper(entry):
    """Score and triage one paper dict {id, title, abstract, authors, published, url}."""
    title = ' '.join((entry.get('title') or '').split())
    abstract = ' '.join((entry.get('abstract') or '').split())
    blob = f'{title}. {abstract}'

    tcs = []
    for m in _TC_RE.finditer(blob):
        val = m.group(1) or m.group(2)
        if val:
            try:
                f = float(val)
                if 1.0 <= f <= 450.0:
                    tcs.append(f)
            except ValueError:
                pass

    gpas = [m.group(1).replace(' ', '') for m in _GPA_RE.finditer(blob)]
    ambient = bool(_AMBIENT_RE.search(blob))
    has_exp = bool(_MEASURED_RE.search(blob))
    has_th = bool(_THEORY_RE.search(blob))

    if has_exp and not has_th:
        evidence = 'measured_unconfirmed'
    elif has_exp and has_th:
        evidence = 'measured_unconfirmed_plus_theory'
    else:
        evidence = 'predicted_literature'

    flags = []
    for code, pat in RED_FLAG_PATTERNS:
        if pat.search(blob):
            flags.append(code)

    max_tc = max(tcs) if tcs else None
    # Prioritize ambient-pressure or experimental-support papers with concrete falsifiable numbers
    score = 0
    if ambient:
        score += 35
    if max_tc is not None and max_tc >= 40.0:
        score += 25
    if has_exp:
        score += 20
    if 'vca_doping_artifact' in flags:
        score -= 15
    if 'megabar_pressure' in flags and not ambient:
        score -= 10
    if 'anharmonic_needed' in flags:
        score += 10

    if ambient and max_tc and max_tc >= 50:
        action = 'HIGH PRIORITY: Run Stage-0 preflight + multi-hull PBE check + rtlab-skeptic review'
    elif has_exp and gpas:
        action = 'EXPERIMENTAL SUPPORT: Check XRD/precursor feasibility & Tier 1/2/3 compute cost'
    elif max_tc and max_tc >= 30:
        action = 'WATCH: Check if published CIF/Alexandria ID is available for Stage-0 triage'
    else:
        action = 'LOG ONLY: Low direct match to RT Lab / Matter for Humanity screening funnel'

    return {
        'id': entry.get('id', ''),
        'title': title,
        'published': (entry.get('published') or '')[:10],
        'url': entry.get('url') or entry.get('id', ''),
        'evidence_class': evidence,
        'ambient_mentioned': ambient,
        'pressures_gpa': sorted(set(gpas)),
        'max_reported_tc_k': max_tc,
        'red_flags': flags,
        'triage_score': score,
        'recommended_action': action,
    }


def fetch_arxiv(category='cond-mat.supr-con', query='', max_results=15, timeout=30):
    search_q = f'cat:{category}' + (f' AND ({query})' if query else '')
    params = urllib.parse.urlencode({
        'search_query': search_q,
        'sortBy': 'submittedDate',
        'sortOrder': 'descending',
        'max_results': max_results,
    })
    url = f'{ARXIV_API}?{params}'
    req = urllib.request.Request(url, headers={'User-Agent': 'MatterForHumanity-LiteratureRadar/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        xml_bytes = r.read()
    root = ET.fromstring(xml_bytes)
    entries = []
    for e in root.findall('atom:entry', ATOM_NS):
        entries.append({
            'id': (e.findtext('atom:id', '', ATOM_NS) or '').strip(),
            'title': (e.findtext('atom:title', '', ATOM_NS) or '').strip(),
            'abstract': (e.findtext('atom:summary', '', ATOM_NS) or '').strip(),
            'published': (e.findtext('atom:published', '', ATOM_NS) or '').strip(),
            'url': (e.findtext('atom:id', '', ATOM_NS) or '').strip(),
        })
    return entries


def format_markdown(triaged):
    lines = [
        '# Weekly Literature & Preprint Triage Brief (Human Review Required)',
        '',
        '> **Scientific honesty:** All entries below are automated pre-triage summaries of public preprints.',
        '> Never treat `predicted_literature` or `measured_unconfirmed` as a confirmed discovery, and never file jobs without human review.',
        '',
        '| Score | Evidence | Ambient? | Max Tc (K) | Pressures (GPa) | Flags | Title & Recommended Action |',
        '|---:|---|---|---:|---|---|---|',
    ]
    for r in triaged:
        tc_s = f"{r['max_reported_tc_k']:.0f}" if r['max_reported_tc_k'] is not None else '—'
        gp_s = ', '.join(r['pressures_gpa']) or ('0 (ambient)' if r['ambient_mentioned'] else '—')
        fl_s = ', '.join(f'`{f}`' for f in r['red_flags']) or 'none'
        lines.append(
            f"| {r['triage_score']} | `{r['evidence_class']}` | {'Yes' if r['ambient_mentioned'] else 'No'} | "
            f"{tc_s} | {gp_s} | {fl_s} | [{r['title'][:90]}]({r['url']})<br>**Next:** {r['recommended_action']} |"
        )
    return '\n'.join(lines) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description='Automated preprint triage radar for RT Lab / Matter for Humanity')
    ap.add_argument('--category', default='cond-mat.supr-con')
    ap.add_argument('--query', default='')
    ap.add_argument('--max-results', type=int, default=15)
    ap.add_argument('--from-json', help='Read paper list from a local JSON file (offline/CI mode)')
    ap.add_argument('--markdown', action='store_true', help='Output Markdown triage brief instead of JSON')
    args = ap.parse_args(argv)

    if args.from_json:
        raw = json.loads(Path(args.from_json).read_text(encoding='utf-8'))
    else:
        raw = fetch_arxiv(category=args.category, query=args.query, max_results=args.max_results)

    triaged = sorted((classify_paper(e) for e in raw), key=lambda r: (-r['triage_score'], r['published']))
    if args.markdown:
        print(format_markdown(triaged))
    else:
        print(json.dumps({'schema': 'rtlab.radar.v1', 'count': len(triaged), 'items': triaged}, indent=2))


if __name__ == '__main__':
    main()

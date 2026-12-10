#!/usr/bin/env python3
"""Share confirmed runs with NOMAD (nomad-lab.eu), the open materials-data repository, so they are findable
and citable next to the large databases. NOMAD reads Quantum ESPRESSO output itself.

    python3 nomad_share.py build JOB                     zip the job's runs into nomad/JOB.zip (confirmed jobs only)
    python3 nomad_share.py upload JOB --server test      upload to NOMAD's test server (wiped from time to time)
    python3 nomad_share.py upload JOB --server prod      upload to the real server, unpublished: check it in the browser
    python3 nomad_share.py publish UPLOAD_ID --server prod   publish it (permanent, CC BY 4.0, no embargo)

Upload and publish need NOMAD_TOKEN: a personal access token the maintainer makes in NOMAD's own web page
(account settings). This script never asks for a password. Each step is separate on purpose: publishing to
NOMAD cannot be undone, so a person looks at the upload first.

What goes in: for each run, the program's input and output files exactly as judged (one folder per run),
plus a README naming the job, the question, the judge's verdict and the donors' board names.
"""
import io, json, os, sys, urllib.parse, urllib.request, uuid, zipfile
from pathlib import Path
import judge

HERE = Path(__file__).resolve().parent
SERVERS = {'test': 'https://nomad-lab.eu/test/backend/api/v1', 'prod': 'https://nomad-lab.eu/prod/v1/api/v1'}
REPO_URL = 'https://github.com/craigm26/rtlab-runs'


def build(job, allow_unconfirmed=False):
    b = json.loads((HERE / 'board.json').read_text())['jobs'].get(job)   # read, never rebuilt here
    if not b:
        sys.exit('no such job')
    if b['state'] != 'confirmed' and not allow_unconfirmed:
        sys.exit(f"{job} is '{b['state']}'. Only confirmed jobs go to NOMAD (two independent runs that agree).")
    runs = [r for r in b['runs'] if r['verdict'] in ('confirmed', 'unconfirmed')]
    if b['state'] == 'confirmed':
        runs = [r for r in runs if r['verdict'] == 'confirmed']
    jf = json.loads((HERE / 'jobs' / f'{job}.json').read_text())
    out = HERE / 'nomad' / f'{job}.zip'
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for r in runs:
            files = judge.read(HERE / 'runs' / job / r['file'])
            for name, text in files.items():
                z.writestr(f"{Path(r['file']).stem}/{name}", text)
        z.writestr('README.md', readme(job, jf, b, runs))
    print(f'wrote {out} ({len(runs)} runs)')
    return out


def readme(job, jf, b, runs):
    lines = [f'# RT Lab donated runs: {job}', '',
             f"Question: {jf['question']}", '',
             f"State on the board: {b['state']}.", '',
             'Computed model output (Quantum ESPRESSO 7.4, density-functional perturbation theory), not measurements.',
             '"Confirmed" means two independent donors ran the same recipe and every coupling value agrees within '
             f"{jf['agree_within']}. It does not mean the recipe is the right physics.", '',
             'Runs (one folder each; folder name = result file name):']
    lines += [f"- {Path(r['file']).stem}: {r['verdict']}, donor: {r['donor']}, {r.get('cpu', '')}" for r in runs]
    lines += ['', f'Recipe, judge and job file: {REPO_URL} (jobs/{job}.json, run.py, judge.py).',
              'License: CC BY 4.0. Credit: RT Lab (craigmerry.com/rtlab/) and the donors named above.']
    return '\n'.join(lines) + '\n'


def api(server, method, path, token, body=None, ctype='application/json'):
    req = urllib.request.Request(SERVERS[server] + path, method=method, data=body,
                                 headers={'Authorization': f'Bearer {token}', 'Content-Type': ctype, 'Accept': 'application/json',
                                          'User-Agent': 'rtlab-runs-nomad-share'})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read() or b'{}')


def token():
    t = os.environ.get('NOMAD_TOKEN', '').strip()
    if not t:
        sys.exit('set NOMAD_TOKEN to a personal access token made in NOMAD\'s web page (this script never asks for a password)')
    return t


def upload(job, server):
    z = HERE / 'nomad' / f'{job}.zip'
    if not z.exists():
        sys.exit(f'run `python3 nomad_share.py build {job}` first')
    t = token()
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{z.name}"\r\n'
            'Content-Type: application/zip\r\n\r\n').encode() + z.read_bytes() + f'\r\n--{boundary}--\r\n'.encode()
    q = urllib.parse.urlencode({'upload_name': f'RT Lab donated runs: {job}', 'file_name': z.name})
    up = api(server, 'POST', f'/uploads?{q}', t, body, f'multipart/form-data; boundary={boundary}')
    uid = up.get('upload_id') or up.get('data', {}).get('upload_id')
    if not uid:
        sys.exit(f'NOMAD did not return an upload id: {json.dumps(up)[:300]}')
    jf = json.loads((HERE / 'jobs' / f'{job}.json').read_text())
    api(server, 'POST', f'/uploads/{uid}/edit', t, json.dumps({'metadata': {
        'comment': f"RT Lab donated runs, job {job}: {jf['question']} Computed model output, not measurements. See README.md.",
        'references': [f'{REPO_URL}/blob/main/jobs/{job}.json', f'{REPO_URL}/blob/main/board.json', 'https://craigmerry.com/rtlab/']}}).encode())
    gui = 'https://nomad-lab.eu/test/projects/' if server == 'test' else 'https://nomad-lab.eu/prod/v1/gui/v2/projects/'
    print(f'uploaded, not published: {uid}\ncheck it here before publishing: {gui}{uid}')


def publish(uid, server):
    if server == 'prod' and input(f'Publish {uid} on the real NOMAD server? This is permanent. Type the upload id to confirm: ').strip() != uid:
        sys.exit('not published')
    api(server, 'POST', f'/uploads/{urllib.parse.quote(uid)}/action/publish?embargo_length=0', token())
    print(f'publishing {uid}; NOMAD processes it and then lists it publicly')


def main():
    a = sys.argv[1:]
    server = a[a.index('--server') + 1] if '--server' in a else None
    if a[:1] == ['build'] and len(a) >= 2:
        build(a[1], '--include-unconfirmed' in a)
    elif a[:1] == ['upload'] and len(a) == 4 and server in SERVERS:
        upload(a[1], server)
    elif a[:1] == ['publish'] and len(a) == 4 and server in SERVERS:
        publish(a[1], server)
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()

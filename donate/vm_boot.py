# Runs once in the VM's kernel. Arms the shutdown timer first, then starts the job detached,
# so a lost connection, a closed laptop or a dead coordinator still ends the billing.
import json, os, subprocess, sys
os.makedirs('/content/job/out', exist_ok=True)
DEADMAN = '''
import os, time, urllib.request
end = time.time() + __SECONDS__
open('/content/deadman.armed', 'w').write(str(end))
while time.time() < end:
    time.sleep(min(15, max(0.1, end - time.time())))
while True:
    try:
        urllib.request.urlopen(urllib.request.Request('http://' + os.environ['TBE_RUNTIME_ADDR'] + '/unassign', method='POST', data=b''), timeout=20)
    except Exception as e:
        open('/content/deadman.err', 'a').write(repr(e) + chr(10))
    time.sleep(20)
'''
RUNNER = '''
import hashlib, json, os, subprocess, sys, tarfile, time
os.chdir('/content/job')
t0, log = time.time(), open('/content/job/out/log.txt', 'w')
job = json.load(open('job.json'))
rc = 0
if job.get('pip'):
    rc = subprocess.call(['uv', 'pip', 'install', '--system', *job['pip']], stdout=log, stderr=log)
t1 = time.time()
if rc == 0:
    rc = subprocess.call([sys.executable, '-u', 'main.py'], stdout=log, stderr=log)
log.flush()
sh = lambda c: subprocess.run(c, shell=True, capture_output=True, text=True).stdout.strip()
json.dump({'exit': rc, 'install_seconds': t1 - t0, 'main_seconds': time.time() - t1, 'cpus': os.cpu_count(),
           'cpu': sh("lscpu | sed -n 's/^Model name: *//p'"), 'gpu': sh('nvidia-smi --query-gpu=name,memory.total --format=csv,noheader'),
           'python': sys.version.split()[0], 'packages': sh('uv pip freeze --system').splitlines()}, open('out/vm.json', 'w'), indent=1)
with tarfile.open('/content/out.tgz', 'w:gz') as t:
    t.add('out', arcname='out')
sha = hashlib.sha256(open('/content/out.tgz', 'rb').read()).hexdigest()
json.dump({'exit': rc, 'sha256': sha}, open('/content/done.tmp', 'w'))
os.rename('/content/done.tmp', '/content/done.json')
'''
open('/content/deadman.py', 'w').write(DEADMAN)
open('/content/runner.py', 'w').write(RUNNER)
quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
import time
if not os.path.exists('/content/deadman.armed'):      # first call arms the timer; the second, after upload, starts the job
    dead = subprocess.Popen([sys.executable, '/content/deadman.py'], **quiet)
    for _ in range(40):
        if os.path.exists('/content/deadman.armed'):
            break
        time.sleep(0.25)
    assert os.path.exists('/content/deadman.armed') and dead.poll() is None, 'shutdown timer did not arm'
if os.path.exists('/content/bundle.tgz') and not os.path.exists('/content/runner.started'):   # a retried call never starts it twice
    open('/content/runner.started', 'w').write('1')
    subprocess.run(['tar', 'xzf', '/content/bundle.tgz', '-C', '/content/job'], check=True)
    subprocess.Popen([sys.executable, '/content/runner.py'], **quiet)
print('RTLAB>' + json.dumps({'armed': True}))

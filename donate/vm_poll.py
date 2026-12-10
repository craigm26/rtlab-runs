import json, os
d = json.load(open('/content/done.json')) if os.path.exists('/content/done.json') else None
log = '/content/job/out/log.txt'
tail = open(log, errors='replace').read()[-600:] if os.path.exists(log) else ''
print('RTLAB>' + json.dumps({'done': bool(d), 'exit': d and d['exit'], 'sha256': d and d['sha256'], 'tail': tail}))

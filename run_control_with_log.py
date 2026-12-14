import os
import subprocess
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(ROOT, 'system_breakers_control_debug.log')
cmd = [sys.executable, '-u', os.path.join(ROOT, 'system_breakers_control.py')]
with open(LOG, 'a', encoding='utf-8', buffering=1) as log:
    log.write('\n' + '=' * 60 + '\n')
    log.write(f'[{datetime.now():%Y-%m-%d %H:%M:%S}] CONTROL WRAPPER START\n')
    log.flush()
    try:
        proc = subprocess.Popen(
            cmd, cwd=ROOT, stdin=None, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace', bufsize=1,
            creationflags=getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0),
        )
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            log.write(line)
            log.flush()
        rc = proc.wait()
    except KeyboardInterrupt:
        log.write(f'[{datetime.now():%Y-%m-%d %H:%M:%S}] WRAPPER KEYBOARD INTERRUPT\n')
        try:
            proc.send_signal(getattr(__import__('signal'), 'SIGINT'))
            rc = proc.wait(timeout=10)
        except Exception:
            proc.kill()
            rc = 130
    log.write(f'[{datetime.now():%Y-%m-%d %H:%M:%S}] CONTROL WRAPPER EXIT code={rc}\n')
    log.flush()
sys.exit(rc)

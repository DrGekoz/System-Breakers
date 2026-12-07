"""Launch the DRS master queue runner DETACHED so no session teardown can kill it.

wmic process call create is broken on this box (memory: WMI process create fails),
so this uses subprocess with DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NEW_CONSOLE.

Usage: python drs_launch_detached.py <launcher.bat> [logfile]
"""
import os, subprocess, sys, time

CREATE_NEW_PROCESS_GROUP = 0x00000200
DETACHED_PROCESS = 0x00000008
CREATE_NEW_CONSOLE = 0x00000010
CREATE_NO_WINDOW = 0x08000000

launcher = sys.argv[1]
logfile = sys.argv[2] if len(sys.argv) > 2 else None

# DETACHED_PROCESS and CREATE_NEW_CONSOLE are mutually exclusive on Windows
# (combining them gives WinError 87). DETACHED_PROCESS alone is what keeps the
# child out of this session's process tree, which is the property we need.
flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
out = None
if logfile:
    os.makedirs(os.path.dirname(logfile), exist_ok=True)
    out = open(logfile, "ab", buffering=0)

p = subprocess.Popen(
    ["cmd.exe", "/c", launcher],
    cwd=os.path.dirname(os.path.dirname(os.path.abspath(launcher))),
    stdin=subprocess.DEVNULL,
    stdout=out or subprocess.DEVNULL,
    stderr=subprocess.STDOUT if out else subprocess.DEVNULL,
    creationflags=flags,
    close_fds=True,
)
if out:
    out.close()
time.sleep(2)
print("PID", p.pid, "alive:", p.poll() is None)
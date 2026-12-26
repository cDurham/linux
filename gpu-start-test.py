#!/usr/bin/env python3
# Run on the device, as root: times starts of an A7, A8 or A8X GPU, with the old pauses and with the waits for the hardware.
import glob, os, re, subprocess, sys, time

NEW, OLD = 200, 5
LIMIT_US = 90000
P = "/sys/module/powervr/parameters/apple_settle_ms"
BAD = re.compile(r"stuck|did not start|no alive|not reached|stayed busy|lockup|resetting|MMU fault|registers not accessed|PLL not locked", re.I)

def rd(p):
    with open(p) as f: return f.read().strip("\0\n ")
def wr(p, v):
    with open(p, "w") as f: f.write(str(v))
def stop(why):
    print("NOT RUN:", why); print("RESULT: NOT RUN"); sys.exit(2)

if os.geteuid(): stop("start it with sudo")
print("device ", rd("/proc/device-tree/model") if os.path.exists("/proc/device-tree/model") else "?")
print("kernel ", os.uname().release)
start = glob.glob("/sys/kernel/debug/dri/*/apple_start")
if not start or not os.path.exists(P): stop("the GPU driver is not running (A7, A8X: boot with powervr.exp_hw_support=1)")
start = start[0]
try: loaded = "t7000_wait_pll" in rd("/sys/kernel/debug/dynamic_debug/control")
except OSError: loaded = "on top of the waits" in subprocess.run(["modinfo", "-p", "powervr"], capture_output=True, text=True).stdout
if not loaded: stop("this kernel does not have the change")
gpu = next((os.path.realpath(d) for d in glob.glob("/sys/class/drm/renderD*/device")
            if os.path.basename(os.path.realpath(d + "/driver")) == "powervr"), None)
if not gpu: stop("no powervr device")
DELAY = gpu + "/power/autosuspend_delay_ms"
old_ms, old_delay = rd(P), rd(DELAY)
try:
    wr("/sys/kernel/debug/dynamic_debug/control", "module powervr func t7000_wait_* +p"); dbg = True
except OSError: dbg = False
km = os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK); os.lseek(km, 0, os.SEEK_END)
log = []
def drain():
    while True:
        try: log.append(os.read(km, 8192).decode(errors="replace").split("\n")[0].split(";", 1)[-1])
        except BlockingIOError: return
        except BrokenPipeError: continue

def run(ms, n):
    t, busy = [], 0
    wr(P, ms)
    for i in range(n):
        end = time.monotonic() + 5
        while rd(gpu + "/power/runtime_status") != "suspended" and time.monotonic() < end: time.sleep(0.02)
        if rd(gpu + "/power/runtime_status") != "suspended":
            busy += 1; continue
        a = time.monotonic(); wr(start, 1); t.append(1000 * (time.monotonic() - a)); drain()
    if t: print("%s  %d starts, average %.1f ms, longest %.1f ms%s" % ("old 100 ms pauses " if ms else "waits for hardware", len(t), sum(t) / len(t), max(t), ", %d skipped: GPU in use" % busy if busy else ""))
    return len(t)

failed = None; a = b = 0
try:
    wr(DELAY, 200)
    a = run(100, OLD); b = run(0, NEW)
except OSError as e: failed = "the GPU did not start: %s" % e
finally:
    wr(P, old_ms); wr(DELAY, old_delay)
    if dbg: wr("/sys/kernel/debug/dynamic_debug/control", "module powervr func t7000_wait_* -p")
drain()
slow = []
for name in ("SoC voltage manager status", "GPU PLL"):
    seen = {}
    for l in log:
        m = re.search(name + r" (0x[0-9a-f]+|0) after (\d+) us", l)
        if m: seen.setdefault(m.group(1), []).append(int(m.group(2)))
    for v, us in seen.items(): print("%s %s: %d times, longest wait %d us" % (name, v, len(us), max(us)))
    slow += ["%s %s: %d waits ran into the 100 ms limit" % (name, v, n) for v, us in seen.items() if (n := sum(u >= LIMIT_US for u in us))]
if not dbg: print("waits not logged: this kernel has no dynamic debug")
bad = [l for l in log if BAD.search(l) or "after 100 ms" in l] + slow
for l in bad[:10]: print("LOG ", l)
if failed: print("FAIL ", failed)
ok = not failed and not bad and b >= NEW // 2
print("RESULT:", "PASS" if ok else "FAIL" if failed or bad else "NOT RUN (the GPU was in use, lock the screen and try again)")
sys.exit(0 if ok else 1)

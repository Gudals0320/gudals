"""명령 하나를 돌리며 걸린 시간과 GPU 메모리 최고치를 잰다.

python measure.py <결과.json> -- <명령> [인자...]
"""
import json, subprocess, sys, threading, time
from pathlib import Path


def vram_used():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.strip()
    return int(out.splitlines()[0]) if out else -1


def main():
    dest = Path(sys.argv[1])
    cmd = sys.argv[sys.argv.index("--") + 1:]
    base = vram_used()
    peak = [base]
    stop = threading.Event()

    def sample():
        while not stop.is_set():
            peak[0] = max(peak[0], vram_used())
            time.sleep(0.5)

    t = threading.Thread(target=sample, daemon=True)
    t.start()
    start = time.perf_counter()
    log = dest.with_suffix(".log")
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        rc = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT).returncode
    wall = time.perf_counter() - start
    stop.set()
    t.join()
    rec = {"cmd": cmd, "exit": rc, "wall_s": round(wall, 2), "vram_base_mib": base,
           "vram_peak_mib": peak[0], "vram_delta_mib": peak[0] - base}
    dest.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rec, ensure_ascii=False))
    sys.exit(rc)


if __name__ == "__main__":
    main()

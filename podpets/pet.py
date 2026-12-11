"""The pet itself: one small process in one pod.

Every tick the pet gets hungrier by taking BITE_MIB more memory. Its stomach
is the pod's memory limit, so if nobody feeds it the kernel stops it for
using too much memory (OOMKilled) and the operator marks it as fainted.
Feeding frees the memory. Only the Python standard library is used.

  GET  /status   name, species, hunger and mood as JSON
  POST /feed     empties the stomach (optional {"mib": n} to free only n MiB)
  GET  /healthz  200 while the pet is awake
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MIB = 1 << 20


def read_int(path):
    try:
        with open(path) as f:
            raw = f.read().strip()
        return None if raw == "max" else int(raw)
    except (OSError, ValueError):
        return None


def memory_limit_and_usage():
    """Bytes from the container's cgroup (v2 first, then v1)."""
    limit = read_int("/sys/fs/cgroup/memory.max")
    usage = read_int("/sys/fs/cgroup/memory.current")
    if usage is None:
        limit = read_int("/sys/fs/cgroup/memory/memory.limit_in_bytes")
        usage = read_int("/sys/fs/cgroup/memory/memory.usage_in_bytes")
    if limit is not None and limit > 1 << 50:  # v1 reports "no limit" as a huge number
        limit = None
    return limit, usage


def mood(percent):
    if percent is None:
        return "unknown"
    if percent < 50:
        return "content"
    if percent < 75:
        return "peckish"
    if percent < 90:
        return "hungry"
    return "starving"


class Pet:
    def __init__(self, name, species, bite_mib, tick):
        self.name, self.species = name, species
        self.bite_mib, self.tick = bite_mib, tick
        self.stomach = []  # one bytearray per MiB of hunger
        self.meals = 0
        self.born = time.time()
        self.lock = threading.Lock()

    def live(self):
        while True:
            time.sleep(self.tick)
            with self.lock:
                for _ in range(self.bite_mib):
                    block = bytearray(MIB)
                    block[::4096] = b"x" * (MIB // 4096)  # touch every page so it is really used
                    self.stomach.append(block)

    def feed(self, mib=None):
        with self.lock:
            n = len(self.stomach) if mib is None else min(mib, len(self.stomach))
            del self.stomach[len(self.stomach) - n:]
            self.meals += 1
            return n

    def status(self):
        limit, usage = memory_limit_and_usage()
        percent = round(100 * usage / limit, 1) if limit and usage is not None else None
        with self.lock:
            hunger = len(self.stomach)
        return {"name": self.name, "species": self.species, "hungerMiB": hunger,
                "memoryUsedMiB": round(usage / MIB, 1) if usage is not None else None,
                "stomachMiB": round(limit / MIB) if limit else None,
                "hungerPercent": percent, "mood": mood(percent), "meals": self.meals,
                "ageSeconds": round(time.time() - self.born, 1)}


def handler_for(pet):
    class Handler(BaseHTTPRequestHandler):
        def send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/status":
                self.send(200, pet.status())
            elif self.path == "/healthz":
                self.send(200, {"awake": True})
            else:
                self.send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/feed":
                return self.send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            freed = pet.feed(body.get("mib"))
            self.send(200, {"freedMiB": freed, **pet.status()})

        def log_message(self, *args):
            pass
    return Handler


def main():
    pet = Pet(os.environ.get("PET_NAME", "pet"), os.environ.get("PET_SPECIES", "cat"),
              int(os.environ.get("BITE_MIB", "2")), float(os.environ.get("TICK_SECONDS", "1")))
    threading.Thread(target=pet.live, daemon=True).start()
    port = int(os.environ.get("PORT", "8080"))
    print(f"{pet.name} the {pet.species} is awake on port {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), handler_for(pet)).serve_forever()


if __name__ == "__main__":
    main()

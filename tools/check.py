"""End-to-end check on a real local cluster.

Needs kubectl pointed at a cluster (KUBECONFIG) and the podpets:0.1 image
loaded into it (tools/load-image.sh). Everything happens in a fresh
namespace, which is deleted at the end. Writes results/check.json and
docs/index.html.
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = "podpets-check"
checks = []
timings = {}


def ok(name, cond, detail=""):
    checks.append({"check": name, "passed": bool(cond), "detail": detail})
    print(("ok   " if cond else "FAIL ") + name + (f" ({detail})" if detail else ""), flush=True)


def kubectl(*args, stdin=None, check=True):
    r = subprocess.run(["kubectl", *args], input=stdin, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"kubectl {' '.join(args)}: {r.stderr.strip()}")
    return r


def get(kind, name):
    r = kubectl("-n", NS, "get", kind, name, "-o", "json", check=False)
    return json.loads(r.stdout) if r.returncode == 0 else None


def status(name):
    p = get("pet", name)
    return (p or {}).get("status") or {}


def wait(what, fn, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = fn()
        if v:
            return v, round(time.time() - t0, 1)
        time.sleep(0.25)
    return None, round(time.time() - t0, 1)


def pet(name, **spec):
    body = {"apiVersion": "podpets.lukascs.dev/v1", "kind": "Pet",
            "metadata": {"name": name, "namespace": NS}, "spec": spec}
    return kubectl("apply", "-f", "-", stdin=json.dumps(body), check=False)


def main():
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                       cwd=ROOT, capture_output=True, text=True)
    ok("unit tests", r.returncode == 0, r.stderr.strip().splitlines()[-1])

    server = kubectl("version", "-o", "json").stdout
    timings["kubernetes"] = json.loads(server)["serverVersion"]["gitVersion"]
    kubectl("delete", "namespace", NS, "--ignore-not-found", "--wait=true")
    t0 = time.time()
    kubectl("apply", "-f", os.path.join(ROOT, "deploy", "crd.yaml"))
    kubectl("wait", "--for=condition=Established", "crd/pets.podpets.lukascs.dev", "--timeout=60s")
    kubectl("apply", "-f", os.path.join(ROOT, "deploy", "operator.yaml"))
    kubectl("-n", "podpets-system", "rollout", "restart", "deploy/podpets-operator")
    kubectl("-n", "podpets-system", "rollout", "status", "deploy/podpets-operator", "--timeout=120s")
    ok("CRD and operator installed", True, f"{time.time() - t0:.1f} s, Kubernetes {timings['kubernetes']}")
    kubectl("create", "namespace", NS)

    bad = pet("tiny", appetiteMiB=8)
    ok("schema rejects a stomach under 32 MiB", bad.returncode != 0 and "32" in bad.stderr)

    # Birth
    pet("biscuit", species="capybara", appetiteMiB=64, biteMiB=1)
    st, t = wait("awake", lambda: status("biscuit").get("phase") == "Awake" and status("biscuit"))
    timings["birth_to_awake_s"] = t
    p = get("pod", "pet-biscuit")
    limit = p["spec"]["containers"][0]["resources"]["limits"]["memory"] if p else None
    owner = p["metadata"]["ownerReferences"][0]["kind"] if p else None
    ok("a new pet gets a pod whose memory limit is its stomach", bool(st) and limit == "64Mi" and owner == "Pet",
       f"Awake after {t} s, memory limit {limit}, owner {owner}")

    # Hunger grows
    st, t = wait("hungry", lambda: (status("biscuit").get("hungerMiB") or 0) >= 10 and status("biscuit"), 60)
    ok("hunger rises and shows in the Pet status", bool(st),
       f"{st.get('hungerMiB')} MiB of hunger, {st.get('hungerPercent')}% of the memory limit, mood {st.get('mood')}" if st else "")
    before = st.get("hungerMiB") if st else None

    # Feeding
    kubectl("-n", NS, "patch", "pet", "biscuit", "--type", "merge", "-p", '{"spec":{"feedings":1}}')
    st, t = wait("fed", lambda: status("biscuit").get("fedCount") == 1 and status("biscuit"), 30)
    timings["feed_s"] = t
    ok("feeding empties the stomach", bool(st) and st.get("hungerMiB", 99) < before,
       f"hunger {before} -> {st.get('hungerMiB')} MiB, {t} s after the patch" if st else "")

    # Kill the pod: the pet faints, then wakes up again
    uid = get("pod", "pet-biscuit")["metadata"]["uid"]
    kubectl("-n", NS, "delete", "pod", "pet-biscuit", "--wait=false")
    st, t_faint = wait("fainted", lambda: status("biscuit").get("phase") == "Fainted" and status("biscuit"), 30)
    ok("killing the pod makes the pet faint", bool(st) and st.get("faints") == 1,
       f"Fainted {t_faint} s after kubectl delete pod: {st.get('lastFaintReason')}" if st else "")
    st, t_back = wait("revived", lambda: status("biscuit").get("phase") == "Awake" and status("biscuit"), 60)
    new = get("pod", "pet-biscuit")
    ok("the fainted pet wakes up in a new pod", bool(st) and new and new["metadata"]["uid"] != uid
       and st.get("revives") == 1, f"Awake again {t_back} s later (revive delay 10 s)")
    timings["faint_detect_s"], timings["revive_s"] = t_faint, t_back

    # Starving: nobody feeds crumb
    t0 = time.time()
    pet("crumb", species="hamster", appetiteMiB=40, biteMiB=4, tickSeconds=0.5, reviveAfterSeconds=60)
    st, t = wait("starved", lambda: status("crumb").get("phase") == "Fainted" and status("crumb"), 90)
    timings["starve_s"] = round(time.time() - t0, 1)
    ok("a pet that is never fed starves (OOMKilled) and faints", bool(st) and "OOMKilled" in st.get("lastFaintReason", ""),
       f"{timings['starve_s']} s after birth: {st.get('lastFaintReason')}" if st else "")
    gone, t = wait("pod removed", lambda: get("pod", "pet-crumb") is None, 30)
    ok("the operator removes the dead pod", bool(gone))

    ev = json.loads(kubectl("-n", NS, "get", "events", "--field-selector", "involvedObject.kind=Pet",
                            "-o", "json").stdout)["items"]
    reasons = sorted({e["reason"] for e in ev})
    ok("events tell the story", {"Born", "Awake", "Fed", "Fainted", "Revived"} <= set(reasons), ", ".join(reasons))

    table = kubectl("-n", NS, "get", "pets").stdout
    ok("kubectl get pets shows species, phase, mood, hunger and faints",
       all(h in table.splitlines()[0] for h in ("SPECIES", "PHASE", "MOOD", "HUNGER%", "FAINTS")))
    print(table)

    kubectl("-n", NS, "delete", "pet", "biscuit")
    gone, t = wait("gc", lambda: get("pod", "pet-biscuit") is None, 60)
    ok("deleting a pet removes its pod", bool(gone), f"{t} s, through the owner reference")

    logs = kubectl("-n", "podpets-system", "logs", "deploy/podpets-operator").stdout
    kubectl("delete", "namespace", NS, "--wait=false")

    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    summary = {"timings": timings, "table": table, "checks": checks,
               "operator_log": [l for l in logs.splitlines() if NS in l][-20:],
               "passed": sum(c["passed"] for c in checks), "total": len(checks)}
    with open(os.path.join(ROOT, "results", "check.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
        f.write("\n")
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_docs.py")], check=True)
    print(f"{summary['passed']} of {summary['total']} checks passed")
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    sys.exit(main())

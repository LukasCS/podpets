"""What the operator should do for one pet, as a pure function.

decide(pet, pod, now) looks at the Pet resource and its pod (or None) and
returns the actions to take and the status fields to write. It does no I/O,
so the tests can walk a pet through its whole life without a cluster.
"""
from datetime import datetime, timezone

GROUP = "podpets.lukascs.dev"
VERSION = "v1"
KIND = "Pet"
PLURAL = "pets"
PET_LABEL = GROUP + "/pet"
DEFAULTS = {"species": "cat", "appetiteMiB": 64, "biteMiB": 2, "tickSeconds": 1.0,
            "feedings": 0, "reviveAfterSeconds": 10}


def spec_of(pet):
    return {**DEFAULTS, **(pet.get("spec") or {})}


def pod_name(pet):
    return "pet-" + pet["metadata"]["name"]


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def desired_pod(pet, image, pull_policy="IfNotPresent"):
    meta, spec = pet["metadata"], spec_of(pet)
    memory = f"{int(spec['appetiteMiB'])}Mi"
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {
            "name": pod_name(pet), "namespace": meta["namespace"],
            "labels": {"app.kubernetes.io/name": "podpets-pet", PET_LABEL: meta["name"]},
            "ownerReferences": [{"apiVersion": f"{GROUP}/{VERSION}", "kind": KIND, "name": meta["name"],
                                 "uid": meta["uid"], "controller": True, "blockOwnerDeletion": True}],
        },
        "spec": {
            "restartPolicy": "Never",
            "terminationGracePeriodSeconds": 1,
            "containers": [{
                "name": "pet", "image": image, "imagePullPolicy": pull_policy,
                "command": ["python3", "-m", "podpets.pet"],
                "env": [{"name": "PET_NAME", "value": meta["name"]},
                        {"name": "PET_SPECIES", "value": str(spec["species"])},
                        {"name": "BITE_MIB", "value": str(int(spec["biteMiB"]))},
                        {"name": "TICK_SECONDS", "value": str(float(spec["tickSeconds"]))}],
                "ports": [{"containerPort": 8080, "name": "http"}],
                # Hunger is a resource limit: the stomach is the memory limit.
                "resources": {"limits": {"memory": memory, "cpu": "200m"},
                              "requests": {"memory": memory, "cpu": "10m"}},
                "readinessProbe": {"httpGet": {"path": "/healthz", "port": 8080},
                                   "periodSeconds": 1, "failureThreshold": 2},
            }],
        },
    }


def owned_by(pod, pet):
    refs = (pod.get("metadata") or {}).get("ownerReferences") or []
    return any(r.get("uid") == pet["metadata"]["uid"] for r in refs)


def terminated(pod):
    for cs in (pod.get("status") or {}).get("containerStatuses") or []:
        t = (cs.get("state") or {}).get("terminated")
        if t:
            return t
    return None


def ready(pod):
    for c in (pod.get("status") or {}).get("conditions") or []:
        if c.get("type") == "Ready":
            return c.get("status") == "True"
    return False


def faint(status, reason, now):
    patch = {"phase": "Fainted", "faints": int(status.get("faints") or 0) + 1,
             "lastFaintReason": reason, "faintedAt": iso(now), "mood": "fainted"}
    return patch, [("event", "Warning", "Fainted", reason)]


def decide(pet, pod, now):
    """Return (actions, status_patch, requeue_seconds).

    actions: ("create_pod", manifest-builder key), ("delete_pod", name),
             ("feed", feedings), ("poll",), ("event", type, reason, message)
    """
    spec, st = spec_of(pet), pet.get("status") or {}
    phase = st.get("phase")
    actions, patch = [], {}
    if pod is not None and not owned_by(pod, pet):
        msg = f"a pod named {pod_name(pet)} already exists and does not belong to this pet"
        return [("event", "Warning", "NameTaken", msg)], {"phase": "Blocked", "lastFaintReason": msg}, None

    if phase == "Fainted":
        if pod is not None:
            if not (pod["metadata"].get("deletionTimestamp")):
                actions.append(("delete_pod", pod["metadata"]["name"]))
            return actions, patch, 1
        wait = parse_iso(st["faintedAt"]) + float(spec["reviveAfterSeconds"]) - now
        if wait > 0:
            return actions, patch, wait
        actions += [("create_pod",), ("event", "Normal", "Revived",
                                      f"{pet['metadata']['name']} wakes up after fainting")]
        patch = {"phase": "Waking", "revives": int(st.get("revives") or 0) + 1, "mood": "groggy"}
        return actions, patch, None

    if pod is None:
        if st.get("podUID"):  # it had a pod and the pod is gone: someone killed it
            patch, actions = faint(st, "its pod was deleted", now)
            return actions, patch, float(spec["reviveAfterSeconds"])
        return [("create_pod",), ("event", "Normal", "Born", f"{pet['metadata']['name']} the "
                                  f"{spec['species']} is born with a {spec['appetiteMiB']} MiB stomach")], \
            {"phase": "Born", "faints": 0, "revives": 0, "fedCount": int(spec["feedings"])}, None

    if pod["metadata"].get("deletionTimestamp"):
        patch, actions = faint(st, "its pod was deleted", now)
        return actions, patch, 1
    t = terminated(pod)
    if t is not None or (pod.get("status") or {}).get("phase") == "Failed":
        if t and t.get("reason") == "OOMKilled":
            reason = f"starved: its hunger reached the {spec['appetiteMiB']} MiB memory limit (OOMKilled)"
        elif t:
            reason = f"its process stopped ({t.get('reason')}, exit code {t.get('exitCode')})"
        else:
            reason = "its pod failed"
        patch, actions = faint(st, reason, now)
        actions.append(("delete_pod", pod["metadata"]["name"]))
        return actions, patch, 1

    if ready(pod):
        if phase != "Awake":
            patch["phase"] = "Awake"
            actions.append(("event", "Normal", "Awake", f"{pet['metadata']['name']} is awake"))
        if int(spec["feedings"]) > int(st.get("fedCount") or 0):
            actions.append(("feed", int(spec["feedings"])))
        actions.append(("poll",))
    return actions, patch, None

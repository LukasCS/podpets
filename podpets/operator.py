"""The PodPets operator.

It watches Pet resources and their pods, and every few seconds it visits each
pet to read its hunger. For each pet it calls logic.decide() and carries out
the actions: create or delete the pod, feed the pet over HTTP, record events
and write the Pet's status. Run inside the cluster (see deploy/operator.yaml).
"""
import json
import logging
import os
import queue
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request

from . import logic
from .kube import ApiError, Kube

log = logging.getLogger("podpets")
IMAGE = os.environ.get("PET_IMAGE", "podpets:0.1")
PULL_POLICY = os.environ.get("PET_PULL_POLICY", "IfNotPresent")
RESYNC = float(os.environ.get("RESYNC_SECONDS", "2"))
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PETS = f"/apis/{logic.GROUP}/{logic.VERSION}"


def pet_path(ns, name=""):
    return f"{PETS}/namespaces/{ns}/{logic.PLURAL}" + (f"/{name}" if name else "")


def pod_path(ns, name=""):
    return f"/api/v1/namespaces/{ns}/pods" + (f"/{name}" if name else "")


class Operator:
    def __init__(self, kube):
        self.kube = kube
        self.queue = queue.Queue()
        self.pending = set()
        self.lock = threading.Lock()
        self.due = {}  # key -> time a timed requeue is due

    def enqueue(self, key):
        with self.lock:
            if key in self.pending:
                return
            self.pending.add(key)
        self.queue.put(key)

    # --- watches ---------------------------------------------------------
    def watch_forever(self, list_path, key_of):
        while True:
            try:
                listing = self.kube.call("GET", list_path)
                for item in listing.get("items", []):
                    self.enqueue(key_of(item))
                rv = listing["metadata"]["resourceVersion"]
                for ev in self.kube.watch(list_path, rv):
                    if ev.get("type") == "ERROR":
                        break
                    if ev.get("type") == "BOOKMARK":
                        continue
                    self.enqueue(key_of(ev["object"]))
            except Exception as e:  # reconnect after any error
                log.warning("watch %s restarting: %s", list_path, e)
                time.sleep(1)

    def resync_forever(self):
        while True:
            time.sleep(RESYNC)
            try:
                for item in self.kube.call("GET", PETS + "/" + logic.PLURAL).get("items", []):
                    self.enqueue(pet_key(item))
            except Exception as e:
                log.warning("resync failed: %s", e)

    # --- one pet -----------------------------------------------------------
    def reconcile(self, key):
        ns, name = key
        pet = self.kube.get(pet_path(ns, name))
        if pet is None:
            return  # deleted; Kubernetes removes the pod through its owner reference
        pod = self.kube.get(pod_path(ns, logic.pod_name(pet)))
        actions, patch, requeue = logic.decide(pet, pod, time.time())
        for action in actions:
            kind = action[0]
            if kind == "create_pod":
                try:
                    created = self.kube.call("POST", pod_path(ns), logic.desired_pod(pet, IMAGE, PULL_POLICY))
                except ApiError as e:
                    # Already there (we lost a race with ourselves): adopt it if it is this pet's.
                    created = self.kube.get(pod_path(ns, logic.pod_name(pet))) if e.code == 409 else None
                    if not created or not logic.owned_by(created, pet):
                        raise
                patch["podUID"] = created["metadata"]["uid"]
                patch["podName"] = created["metadata"]["name"]
            elif kind == "delete_pod":
                try:
                    self.kube.call("DELETE", pod_path(ns, action[1]), {"gracePeriodSeconds": 0})
                except ApiError as e:
                    if e.code != 404:
                        raise
            elif kind == "feed":
                body = self.pet_http(pod, "POST", "/feed")
                if body is not None:
                    patch["fedCount"] = action[1]
                    self.event(pet, "Normal", "Fed", f"{name} ate and freed {body['freedMiB']} MiB of hunger")
                    patch.update(hunger_fields(body))
            elif kind == "poll":
                body = self.pet_http(pod, "GET", "/status")
                if body is not None:
                    patch.update(hunger_fields(body))
            elif kind == "event":
                self.event(pet, *action[1:])
        patch["observedGeneration"] = pet["metadata"].get("generation")
        status = pet.get("status") or {}
        if any(status.get(k) != v for k, v in patch.items()):
            self.kube.call("PATCH", pet_path(ns, name) + "/status", {"status": patch},
                           "application/merge-patch+json")
        if requeue is not None:
            self.due[key] = time.time() + requeue

    def pet_http(self, pod, method, path):
        ip = (pod.get("status") or {}).get("podIP")
        if not ip:
            return None
        req = urllib.request.Request(f"http://{ip}:8080{path}", data=b"{}" if method == "POST" else None,
                                     method=method, headers={"Content-Type": "application/json"})
        try:
            with DIRECT.open(req, timeout=2) as r:
                return json.loads(r.read())
        except Exception as e:
            log.info("pet %s %s did not answer: %s", path, ip, e)
            return None

    def event(self, pet, etype, reason, message):
        meta = pet["metadata"]
        now = logic.iso(time.time())
        body = {"apiVersion": "v1", "kind": "Event",
                "metadata": {"generateName": meta["name"] + ".", "namespace": meta["namespace"]},
                "involvedObject": {"apiVersion": f"{logic.GROUP}/{logic.VERSION}", "kind": logic.KIND,
                                   "name": meta["name"], "namespace": meta["namespace"], "uid": meta["uid"]},
                "type": etype, "reason": reason, "message": message, "count": 1,
                "firstTimestamp": now, "lastTimestamp": now, "source": {"component": "podpets-operator"}}
        try:
            self.kube.call("POST", f"/api/v1/namespaces/{meta['namespace']}/events", body)
        except ApiError as e:
            log.warning("event not recorded: %s", e)
        log.info("%s/%s %s: %s", meta["namespace"], meta["name"], reason, message)

    def timers_forever(self):
        while True:
            time.sleep(0.25)
            now = time.time()
            for key, at in list(self.due.items()):
                if at <= now:
                    self.due.pop(key, None)
                    self.enqueue(key)

    def run(self):
        pod_list = "/api/v1/pods?labelSelector=" + urllib.parse.quote("app.kubernetes.io/name=podpets-pet")
        threads = [
            (self.watch_forever, (PETS + "/" + logic.PLURAL, pet_key)),
            (self.watch_forever, (pod_list, lambda p: (p["metadata"]["namespace"],
                                                       p["metadata"]["labels"][logic.PET_LABEL]))),
            (self.resync_forever, ()), (self.timers_forever, ()),
        ]
        for fn, args in threads:
            threading.Thread(target=fn, args=args, daemon=True).start()
        log.info("operator started, pet image %s", IMAGE)
        while True:
            key = self.queue.get()
            with self.lock:
                self.pending.discard(key)
            try:
                self.reconcile(key)
            except Exception as e:
                log.warning("reconcile %s/%s failed: %s", key[0], key[1], e)
                self.due[key] = time.time() + 1


def pet_key(item):
    return item["metadata"]["namespace"], item["metadata"]["name"]


def hunger_fields(body):
    return {"hungerMiB": body.get("hungerMiB"), "memoryUsedMiB": body.get("memoryUsedMiB"),
            "hungerPercent": body.get("hungerPercent"), "mood": body.get("mood")}


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # As PID 1 in a container, Python ignores SIGTERM unless told otherwise. Exit at once,
    # so an old operator never keeps working next to its replacement.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    Operator(Kube()).run()


if __name__ == "__main__":
    main()

# PodPets

A virtual pet that is a Kubernetes pod. You create a `Pet` custom resource and
an operator looks after it:

- **Born:** the operator creates a pod for the pet. The pod's memory limit is
  the pet's stomach (`spec.appetiteMiB`).
- **Hunger is a resource limit:** every tick the pet takes `spec.biteMiB` more
  memory. Its hunger shows in the Pet's status as a share of the memory limit,
  with a mood (content, peckish, hungry, starving).
- **Feeding:** raise `spec.feedings` by one. The operator calls the pet's
  `/feed` endpoint and the memory is freed.
- **Fainting:** if nobody feeds it, the kernel stops the pet for using too
  much memory (OOMKilled). If someone deletes its pod, it faints too. Either
  way the operator records why, waits `spec.reviveAfterSeconds`, and starts a
  new pod.

The operator and the pet use only the Python standard library, including a
small Kubernetes API client, so the image installs nothing from a package
index.

```
$ kubectl get pets
NAME      SPECIES    PHASE     MOOD      HUNGER%   STOMACH   FAINTS   AGE
biscuit   capybara   Awake     content   25.5      64        1        31s
crumb     hamster    Fainted   fainted   76.4      40        1        6s
```

## Measured

From `python tools/see_it_run.py` on 2026-12-11 (13 of 13 checks of `tools/check.py` passed) on a one-node
k3s v1.31.4 cluster in Docker Desktop on a Windows laptop:

| Step | Time |
|---|---|
| Install the CRD and operator, operator ready | 3.4 s |
| New Pet to awake pod | 1.5 s |
| Feeding (`spec.feedings` raised) to empty stomach in the status | 0.2 s |
| `kubectl delete pod` to Fainted | 0.2 s |
| Fainted to awake in a new pod (revive delay 10 s) | 10.6 s |
| Unfed hamster (40 MiB stomach, 8 MiB a second) to OOMKilled and Fainted | 5.6 s |
| Delete the Pet to pod removed (owner reference) | 2.4 s |

The other checks: the schema refuses a stomach under 32 MiB, the operator
deletes the dead pod, events (Born, Awake, Fed, Fainted, Revived) are
recorded, and `kubectl get pets` shows the columns above.

## Try it

```
tools/load-image.sh                 # build podpets:0.1 and load it (CLUSTER=k3s or kind)
kubectl apply -f deploy/crd.yaml -f deploy/operator.yaml
kubectl apply -f examples/biscuit.yaml
kubectl get pets -w
tools/feed.sh biscuit               # feed once
kubectl delete pod pet-biscuit      # biscuit faints, then wakes up
kubectl get events --field-selector involvedObject.kind=Pet
python3 tools/check.py              # the full end-to-end check
```

## See it run

`python tools/see_it_run.py` (needs Docker, kubectl, Playwright and Chrome) starts k3s in a Docker container the
way k3d does (`rancher/k3s`, privileged, API on 127.0.0.1:16443), builds the image and imports it, runs the 13
checks of `tools/check.py`, opens the result page in Chrome and removes the cluster. On 2026-12-11 on a Windows
laptop: 8 of 8. It runs on every push in GitHub Actions, which then publishes the result page.
`python tools/see_it_run.py https://lukascs.github.io/podpets/` checks the published page.

![Result page](docs/result.png)

Only k3s was tested. On a machine where k3s cannot run inside Docker, `tools/k3s-up.sh` runs the binary from the
`rancher/k3s` image directly on a Linux host, with containerd told not to lower `oom_score_adj`. The kind path in
`tools/load-image.sh` was not run.

The image is built on `python:3.13-slim`. The first version used Ubuntu's `python3-minimal`, which has no `json`
module, so the operator crashed at start on a fresh build; that version had only been run from an image built with
a fuller Python.

## Parts

- `deploy/crd.yaml`: the `Pet` resource, with validation, defaults, a status
  subresource and `kubectl get` columns
- `deploy/operator.yaml`: namespace, service account, RBAC limited to pets,
  pods and events, and the operator (one replica, Recreate, non-root,
  read-only root filesystem)
- `podpets/logic.py`: what to do for one pet, as a pure function (unit tested)
- `podpets/operator.py`: watches pets and pods, reconciles, feeds and reads
  hunger over HTTP, records events and writes status
- `podpets/kube.py`: the small API client (service account token, watches)
- `podpets/pet.py`: the pet process
- `tools/check.py`: the end-to-end check; writes `results/check.json` and
  `docs/index.html`

## License

MIT

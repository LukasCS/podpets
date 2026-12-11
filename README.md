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

From the last run of `tools/check.py` (13 of 13 checks passed) on a one-node
k3s v1.31.4 cluster on a 4-core VM:

| Step | Time |
|---|---|
| Install the CRD and operator, operator ready | 2.3 s |
| New Pet to awake pod | 0.9 s |
| Feeding (`spec.feedings` raised) to empty stomach in the status | 0.2 s |
| `kubectl delete pod` to Fainted | 0.2 s |
| Fainted to awake in a new pod (revive delay 10 s) | 11.5 s |
| Unfed hamster (40 MiB stomach, 8 MiB a second) to OOMKilled and Fainted | 6.0 s |
| Delete the Pet to pod removed (owner reference) | 2.8 s |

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

Only k3s was tested. `tools/k3s-up.sh` starts the cluster the way it was run
for the numbers above: k3s taken from the `rancher/k3s` image and run directly
on the host, because k3s inside Docker could not start containers on that VM,
and with containerd told not to lower `oom_score_adj` (root there lacks
`CAP_SYS_RESOURCE`). The kind path in `tools/load-image.sh` was not run.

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

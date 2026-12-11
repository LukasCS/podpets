#!/bin/sh
# Build the image and make it available to a local cluster without a registry.
#   CLUSTER=k3s  (default) imports into k3s's containerd
#   CLUSTER=kind imports into a kind cluster
set -e
cd "$(dirname "$0")/.."
docker build -q --build-arg BASE="${BASE:-python:3.13-slim}" -t podpets:0.1 . >/dev/null
case "${CLUSTER:-k3s}" in
  k3s)  docker save podpets:0.1 | ${CTR:-k3s ctr} -n k8s.io images import - >/dev/null ;;
  kind) kind load docker-image podpets:0.1 ;;
  *)    echo "unknown CLUSTER ${CLUSTER}" >&2; exit 1 ;;
esac
echo "podpets:0.1 loaded into ${CLUSTER:-k3s}"

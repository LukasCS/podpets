#!/bin/sh
# Start a one-node k3s cluster directly on this Linux machine, using only the
# rancher/k3s image from Docker Hub (no download from GitHub). This is how the
# checks in this repo were run, on a VM where:
#   - k3s inside Docker could not start containers (nested runc failed), and
#   - root lacks CAP_SYS_RESOURCE, so containerd must not lower oom_score_adj.
# Needs root and Docker. Anywhere kind or k3d works, use that instead.
set -e
VERSION=${K3S_VERSION:-v1.31.4-k3s1}
BIN=/opt/k3s/bin
DATA=/var/lib/rancher/k3s
CFG=$DATA/agent/etc/containerd

if [ ! -x $BIN/k3s ]; then
  docker image inspect rancher/k3s:$VERSION >/dev/null 2>&1 || docker pull -q rancher/k3s:$VERSION
  id=$(docker create rancher/k3s:$VERSION)
  mkdir -p /opt/k3s && docker cp "$id":/bin $BIN && docker rm "$id" >/dev/null
fi
# The cluster pulls nothing: give it the two system images it needs.
mkdir -p $DATA/agent/images
for img in rancher/mirrored-pause:3.6 rancher/mirrored-coredns-coredns:1.12.0; do
  docker image inspect $img >/dev/null 2>&1 || docker pull -q $img
done
docker save rancher/mirrored-pause:3.6 rancher/mirrored-coredns-coredns:1.12.0 -o $DATA/agent/images/system.tar

start() {
  # The cluster needs no internet, and a proxy would break its own traffic.
  setsid nohup env -u HTTPS_PROXY -u HTTP_PROXY -u https_proxy -u http_proxy PATH="$PATH:$BIN" $BIN/k3s server \
    --disable=traefik,metrics-server,local-storage --write-kubeconfig-mode=644 >/tmp/k3s.log 2>&1 &
}
if [ ! -f $CFG/config.toml.tmpl ]; then
  start
  until [ -f $CFG/config.toml ]; do sleep 1; done
  pkill -f "^$BIN/k3s server"; sleep 5
  sed 's/^\[plugins."io.containerd.grpc.v1.cri"\]$/&\n  restrict_oom_score_adj = true/' \
    $CFG/config.toml > $CFG/config.toml.tmpl
fi
pgrep -f "^$BIN/k3s server" >/dev/null || start
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
until $BIN/kubectl get nodes 2>/dev/null | grep -q " Ready"; do sleep 2; done
ln -sf $BIN/kubectl /usr/local/bin/kubectl
echo "k3s is ready. export KUBECONFIG=$KUBECONFIG"
echo "Load the image with: CTR=\"$BIN/ctr --address /run/k3s/containerd/containerd.sock\" tools/load-image.sh"

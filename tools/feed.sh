#!/bin/sh
# Feed a pet once: raise spec.feedings by one.  Usage: tools/feed.sh NAME [NAMESPACE]
set -e
ns=${2:-default}
n=$(kubectl -n "$ns" get pet "$1" -o jsonpath='{.spec.feedings}')
kubectl -n "$ns" patch pet "$1" --type merge -p "{\"spec\":{\"feedings\":$(( ${n:-0} + 1 ))}}"

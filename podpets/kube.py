"""A very small Kubernetes API client (standard library only).

Inside a pod it uses the service account token and CA. Outside a cluster it
is not used: the check script talks to the cluster with kubectl.
"""
import json
import os
import ssl
import urllib.error
import urllib.request

SA = "/var/run/secrets/kubernetes.io/serviceaccount"


class ApiError(Exception):
    def __init__(self, code, body):
        super().__init__(f"{code}: {body[:300]}")
        self.code = code


class Kube:
    def __init__(self):
        host = os.environ["KUBERNETES_SERVICE_HOST"]
        port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
        self.base = f"https://{host}:{port}"
        self.token = open(os.path.join(SA, "token")).read().strip()
        self.ctx = ssl.create_default_context(cafile=os.path.join(SA, "ca.crt"))
        # In-cluster traffic must never go through a proxy.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPSHandler(context=self.ctx))

    def _req(self, method, path, body=None, ctype="application/json", timeout=10):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", ctype)
        return self.opener.open(req, timeout=timeout)

    def call(self, method, path, body=None, ctype="application/json"):
        try:
            with self._req(method, path, body, ctype) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode(errors="replace")) from None

    def get(self, path):
        try:
            return self.call("GET", path)
        except ApiError as e:
            if e.code == 404:
                return None
            raise

    def watch(self, path, resource_version, timeout=240):
        """Yield watch events until the server closes the stream."""
        sep = "&" if "?" in path else "?"
        url = f"{path}{sep}watch=1&allowWatchBookmarks=true&resourceVersion={resource_version}&timeoutSeconds={timeout}"
        with self._req("GET", url, timeout=timeout + 30) as r:
            for line in r:
                if line.strip():
                    yield json.loads(line)

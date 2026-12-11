"""Checks everything a visitor is told, against the real thing.

    python tools/see_it_run.py                                      a one-node k3s cluster in Docker (rancher/k3s, the
                                                                    way k3d runs it), the image built and imported, the
                                                                    13 checks of tools/check.py, the result page in Chrome;
                                                                    the cluster is removed at the end
    python tools/see_it_run.py https://lukascs.github.io/podpets/   only the published result page

Needs Docker, kubectl, Playwright and an installed Chrome. Exit code 1 when a check fails.
"""
import functools
import http.server
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
K3S = "rancher/k3s:v1.31.4-k3s1"
NAME = "podpets-see-it-run"
PORT = 16443
results = []


def check(name, good, detail=""):
    results.append(bool(good))
    print(("ok   " if good else "FAIL ") + name, detail, flush=True)


def run(*args, timeout=600, **kw):
    return subprocess.run(list(args), capture_output=True, timeout=timeout, **kw)


def port_free(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def cluster(kubeconfig):
    run("docker", "rm", "-f", NAME)
    if not port_free(PORT):
        check(f"port {PORT} is free for the cluster", False)
        return False
    built = run("docker", "build", "-q", "-t", "podpets:0.1", str(ROOT))
    check("the image builds", built.returncode == 0, built.stderr.decode(errors="replace")[-300:])
    started = run("docker", "run", "-d", "--name", NAME, "--privileged", "-p", f"127.0.0.1:{PORT}:6443", K3S, "server",
                  "--disable=traefik,metrics-server", "--tls-san", "127.0.0.1", "--write-kubeconfig-mode=644")
    if started.returncode:
        check("k3s starts in Docker", False, started.stderr.decode(errors="replace")[-300:])
        return False
    t0 = time.time()
    while time.time() - t0 < 180:
        nodes = run("docker", "exec", NAME, "kubectl", "get", "nodes", timeout=30)
        if b" Ready" in nodes.stdout:
            break
        time.sleep(2)
    check("k3s starts in Docker and its node is Ready", b" Ready" in nodes.stdout, f"{time.time() - t0:.0f} s")
    config = run("docker", "exec", NAME, "cat", "/etc/rancher/k3s/k3s.yaml").stdout.decode()
    pathlib.Path(kubeconfig).write_text(config.replace("https://127.0.0.1:6443", f"https://127.0.0.1:{PORT}"), encoding="utf-8")
    image = subprocess.Popen(["docker", "save", "podpets:0.1"], stdout=subprocess.PIPE)
    imported = run("docker", "exec", "-i", NAME, "ctr", "-n", "k8s.io", "images", "import", "-", stdin=image.stdout)
    image.wait(timeout=120)
    check("the image is imported into the cluster", imported.returncode == 0)
    return imported.returncode == 0


def end_to_end(kubeconfig):
    ran = run(sys.executable, str(ROOT / "tools" / "check.py"), timeout=900, env={**os.environ, "KUBECONFIG": kubeconfig})
    said = ran.stdout.decode("utf-8", "replace")
    print("\n".join("     " + line for line in said.strip().splitlines()))
    check("tools/check.py: 13 of 13 checks on the cluster", ran.returncode == 0 and "13 of 13 checks passed" in said)
    if ran.returncode:
        print(ran.stderr.decode("utf-8", "replace")[-2000:])


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def page_checks(p, url):
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1100, "height": 1300})
    problems = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.goto(url)
    page.wait_for_selector("h2")
    items = page.locator("li")
    passed = page.locator("li.p")
    check("the page lists 13 checks, all passed", items.count() == 13 and passed.count() == 13, f"{passed.count()} of {items.count()}")
    table = page.locator("pre").first.text_content()
    check("the page shows kubectl get pets with the two pets", "biscuit" in table and "crumb" in table and "Fainted" in table)
    log = page.locator("pre").nth(1).text_content()
    check("the operator log tells the story: born, fed, fainted, revived", all(w in log for w in ("Born", "Fed", "Fainted", "Revived")))
    if not url.startswith("https"):
        page.screenshot(path=ROOT / "docs" / "result.png", full_page=True)
    check("no script errors", not problems, "; ".join(problems))
    browser.close()


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else None
    static = None
    work = tempfile.mkdtemp(prefix="podpets-")
    kubeconfig = os.path.join(work, "k3s.yaml")
    try:
        with sync_playwright() as p:
            if not url:
                if cluster(kubeconfig):
                    end_to_end(kubeconfig)
                static = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "docs")))
                threading.Thread(target=static.serve_forever, daemon=True).start()
            page_checks(p, url or f"http://127.0.0.1:{static.server_address[1]}/")
    finally:
        if static:
            static.shutdown()
        if not url:
            run("docker", "rm", "-f", NAME)
            print("cluster removed; port free again:", port_free(PORT))
    print(sum(results), "of", len(results))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())

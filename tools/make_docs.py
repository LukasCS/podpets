"""Build docs/index.html from results/check.json."""
import html
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ck = json.load(open(os.path.join(ROOT, "results", "check.json"), encoding="utf-8"))
    t = ck["timings"]
    items = "".join(f"<li class='{'p' if c['passed'] else 'f'}'>{'✔' if c['passed'] else '✘'} "
                    f"{html.escape(c['check'])}{': ' + html.escape(c['detail']) if c['detail'] else ''}</li>"
                    for c in ck["checks"])
    log = html.escape("\n".join(line.split(" INFO ")[-1] for line in ck["operator_log"]))
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PodPets: a virtual pet is a pod</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#232136;background:#fdf8f2}}
pre{{background:#232136;color:#f6efe6;padding:1rem;overflow-x:auto;border-radius:6px;font-size:.85rem}}
li.p{{color:#245c36}} li.f{{color:#a11}} .stats{{display:flex;gap:1rem;flex-wrap:wrap}}
.stats div{{background:#fff;border:1px solid #e3d7c8;border-radius:8px;padding:.6rem 1rem}}
.stats b{{display:block;font-size:1.4rem}}
</style></head><body>
<h1>PodPets</h1>
<p>A virtual pet is a Kubernetes pod. A custom resource called <code>Pet</code> describes it, and an
operator looks after it. The pet's stomach is the pod's memory limit: every second the pet gets
hungrier by using more memory. Feed it (raise <code>spec.feedings</code>) and the memory is freed.
Forget to feed it and the kernel stops it for using too much memory, and the pet faints. Delete its
pod and it faints too. A fainted pet wakes up in a new pod after a short rest.</p>
<p>Last run of <code>tools/check.py</code> on a local k3s cluster ({html.escape(t['kubernetes'])}):
{ck['passed']} of {ck['total']} checks passed.</p>
<div class="stats">
<div><b>{t['birth_to_awake_s']} s</b>from Pet to awake pod</div>
<div><b>{t['feed_s']} s</b>from feeding to empty stomach</div>
<div><b>{t['faint_detect_s']} s</b>from pod kill to Fainted</div>
<div><b>{t['starve_s']} s</b>for an unfed hamster to starve</div>
</div>
<h2>kubectl get pets</h2><pre>{html.escape(ck['table'])}</pre>
<h2>Checks</h2><ul>{items}</ul>
<h2>Operator log</h2><pre>{log}</pre>
<p><a href="https://github.com/LukasCS/podpets">Source</a></p>
</body></html>
"""
    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    open(os.path.join(ROOT, "docs", "index.html"), "w", encoding="utf-8").write(page)


if __name__ == "__main__":
    main()

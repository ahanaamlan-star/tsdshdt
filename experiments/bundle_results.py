"""Pack the small, presentation-relevant files of RESULTS/ into ONE file (netlify/results_bundle.json) so that a repository
upload needs a single file instead of ~140. Per-run dumps (runs.csv / runs.json) stay out; they remain in the full zip."""
import base64, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); R = os.path.join(ROOT, "RESULTS")
SKIP = {"runs.json", "runs.csv", "progress.json"}
out = {}
for d, _, fs in os.walk(R):
    for f in fs:
        if f in SKIP or not f.lower().endswith((".csv", ".json", ".png", ".svg")): continue
        p = os.path.join(d, f); rel = os.path.relpath(p, R).replace(os.sep, "/")
        if os.path.getsize(p) > 1_000_000: continue
        raw = open(p, "rb").read()
        out[rel] = {"b64": base64.b64encode(raw).decode()} if f.lower().endswith(".png") else {"text": raw.decode("utf-8")}
dst = os.path.join(ROOT, "netlify", "results_bundle.json"); json.dump(out, open(dst, "w"), separators=(",", ":"))
print(len(out), "files ->", dst, round(os.path.getsize(dst) / 1e6, 2), "MB")

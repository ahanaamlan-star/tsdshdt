#!/usr/bin/env bash
# Builds the Netlify publish folder: the dashboard + the pre-computed RESULTS served as static files.
# Netlify build command:  bash netlify/build_static.sh      Publish directory: netlify/public
set -e; cd "$(dirname "$0")/.."
(cd frontend && npm install --no-audit --no-fund && VITE_STATIC=1 npm run build)
rm -rf netlify/public && mkdir -p netlify/public/results
cp -r frontend/dist/. netlify/public/
# copy only small result files (csv/json/png/svg), skip per-run dumps >2MB
if [ -d RESULTS ]; then
  (cd RESULTS && find . -type f \( -name '*.csv' -o -name '*.json' -o -name '*.png' -o -name '*.svg' \) -size -2048k -print0 | xargs -0 -I{} cp --parents {} ../netlify/public/results/)
elif [ -f netlify/results_bundle.json ]; then
  python3 netlify/expand_bundle.py netlify/results_bundle.json netlify/public/results
else
  echo "WARNING: neither RESULTS/ nor netlify/results_bundle.json found - the Results tab will be empty."
fi
python3 - <<'PY' || echo "[]" > netlify/public/results-index.json
import json, os
os.makedirs("netlify/public/results", exist_ok=True)
root = "netlify/public/results"; out = []
for d, _, fs in os.walk(root):
    if "summary.json" in fs:
        out.append({"dir": os.path.relpath(d, root), **json.load(open(os.path.join(d, "summary.json")))})
json.dump(out, open("netlify/public/results-index.json", "w"))
print("indexed", len(out), "result suites")
PY
cp netlify/_redirects netlify/public/_redirects
[ -f PAPER_TABLES.md ] && cp PAPER_TABLES.md netlify/public/PAPER_TABLES.md || true
echo '{"error":"Static Netlify demo: no live backend connected (see README, Netlify section)."}' > netlify/public/no-backend.json

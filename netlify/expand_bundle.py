"""Expand netlify/results_bundle.json into netlify/public/results/ (used when the RESULTS/ folder is not in the repository)."""
import base64, json, os, sys
src, dst = sys.argv[1], sys.argv[2]
for rel, v in json.load(open(src)).items():
    p = os.path.join(dst, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(base64.b64decode(v["b64"]) if "b64" in v else v["text"].encode("utf-8"))
print("expanded results bundle")

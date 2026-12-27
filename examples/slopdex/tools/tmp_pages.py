import json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lib.github import GitHub  # noqa: E402
g = GitHub()
out = {}
for r in ("cybermsouth-oss/nova-tv-config", "luisrex8/a-premiere-befaren", "Wiraddapa/ableton-live-vejalor-music-studio", "shoulburn-jpg/illegal-soccer-script", "Layhorn/script-automation-toolkit"):
    o, n = r.split("/")
    d = g.query('query { repository(owner: %s, name: %s) { page: object(expression: "HEAD:index.html") { ... on Blob { text } } } }' % (json.dumps(o), json.dumps(n)))
    out[r] = ((d["repository"] or {}).get("page") or {}).get("text") or ""
(ROOT / "release").mkdir(exist_ok=True)
(ROOT / "release" / "tmp_pages.json").write_text(json.dumps({k: re.sub("http", "hxxp", v) for k, v in out.items()}))

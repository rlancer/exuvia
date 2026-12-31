"""Each demo on the site says whose it is and leads on: to the project behind it, the docs of what it shows, and a copy of one's own."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = (REPO / ".github" / "workflows" / "deploy-site.yml").read_text(encoding="utf-8")
DEMOS = re.findall(r"^ +publish_demo (\w+) (\w+) ", WORKFLOW, re.MULTILINE)


@pytest.mark.parametrize("example, view", DEMOS, ids=[d[0] for d in DEMOS])
def test_a_demo_leads_back_to_exuvia(example, view):
    slug = example.replace("_", "-")
    files = sorted((REPO / "examples" / example / "views" / view).glob("*.tsx"))
    code = "\n".join(f.read_text(encoding="utf-8") for f in files).replace("${SLUG}", slug)
    assert 'className="brand" href="https://exuvia.run/"' in code
    assert "How it was made" in code and 'id="made"' in code
    assert f"https://exuvia.run/examples/{slug}/" in code
    assert f"https://github.com/rlancer/exuvia/tree/main/examples/{example}" in code
    assert "href={WORKBENCH}" in code and "IN_WORKBENCH" in code  # the bar is not for a workbench
    docs = set(re.findall(r"https://exuvia\.run/docs/([\w-]+)/", code))
    assert "deploy-free" in docs and len(docs) > 1, docs
    assert not [d for d in docs if not (REPO / "docs" / f"{d}.md").is_file()]

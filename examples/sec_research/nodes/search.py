"""A question, ready to search with: its vector and its words, as one SQL query over the index.

The query itself runs wherever it is asked (the view, the agent's
``query_data``, the HTTP API), so it sees only what that reader may see.
"""

from __future__ import annotations

import exuvia


@exuvia.node(params=["question"], live=86400)
def search():
    from lib.index import search_sql, terms
    from lib.models import embed

    question = exuvia.param("question").strip()
    if not question:
        return {"question": "", "terms": [], "sql": None}
    words = sorted(set(terms(question)))
    return {"question": question, "terms": words, "sql": search_sql(embed([question])[0].tolist(), words)}

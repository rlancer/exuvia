import datetime as dt

import exuvia
import pandas as pd

TRUSTED = ("checked", "corrected")


@exuvia.node(partition_by="seen_on", key=["seen_on", "state", "field"], merge=True)
def changes(matrix):
    """What is no longer what it was: a row for each answer that changed since an earlier run, and a post with them."""
    from lib.questions import LABELS

    known = exuvia.state()  # {"Ohio threshold": the last value that was checked}
    first = len(known) == 0
    today = dt.date.today().isoformat()
    rows = []
    # A disputed or missing answer is not news: it would come and go with the model's mood.
    for r in matrix[matrix["status"].isin(TRUSTED)].itertuples():
        name = f"{r.state} {r.field}"
        before, known[name] = known.get(name), r.value
        if before is not None and before != r.value:
            rows.append({"seen_on": today, "state": r.state, "field": r.field, "before": before, "after": r.value,
                         "status": r.status, "url": r.url})
    if first:
        print(f"the first run: {len(known)} answers to compare the next one with")
    if not rows:
        return pd.DataFrame(columns=["seen_on", "state", "field", "before", "after", "status", "url"]).astype("string")
    lines = [f"- **{r['state']}**, {LABELS[r['field']].lower()}: {r['before']} → {r['after']}"
             + (" (corrected by hand)" if r["status"] == "corrected" else "") + f" ([source]({r['url']}))" for r in rows]
    exuvia.post(f"### {len(rows)} {'answer' if len(rows) == 1 else 'answers'} changed\n\n" + "\n".join(lines), view="state_privacy_laws")
    return pd.DataFrame(rows)

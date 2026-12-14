"""Paper-only exact-market comparison; no wagering or recommendations."""
from datetime import datetime, timezone
from math import isfinite

def compare_quotes(quotes, now, max_age_seconds=900):
    if now.tzinfo is None or max_age_seconds <= 0:
        raise ValueError("Timezone-aware clock and positive age required")
    groups = {}
    for q in quotes:
        if q.get("league") not in ("NFL","NBA","NCAAF","NCAAB"):
            continue
        if q.get("market") not in ("h2h","spreads"):
            continue
        try:
            stamp = datetime.fromisoformat(q["timestamp"].replace("Z","+00:00"))
            age = (now-stamp).total_seconds()
            price = float(q["decimal_price"])
            line = float(q["line"]) if q["market"] == "spreads" else None
            if not isfinite(price) or price <= 1 or not 0 <= age <= max_age_seconds:
                continue
            if line is not None and not isfinite(line):
                continue
            key = (q["league"],q["event_id"],q["market"],q["selection"],line)
            if not all(key[:4]) or not q["provider"]:
                continue
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        row = dict(q, implied_probability=1/price, decimal_price=price, paper_only=True)
        providers = groups.setdefault(key,{})
        old = providers.get(q["provider"])
        if old is None or stamp > old[0]:
            providers[q["provider"]] = (stamp,row)
    return {key: sorted((v[1] for v in providers.values()),key=lambda q:q["provider"])
            for key,providers in groups.items()}

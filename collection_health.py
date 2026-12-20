"""Read-only diagnostics. A late result is never a grading rule."""
from datetime import datetime, timedelta

def review_queue(rows, now):
    counts = {"Upcoming": 0, "Started": 0, "Review ≥6h": 0, "Unknown start": 0}
    for row in rows:
        if row.get("result") != "PENDING":
            continue
        try:
            start = datetime.fromisoformat(str(row["start"]).replace("Z", "+00:00"))
            age = now - start
        except (KeyError, ValueError, TypeError):
            counts["Unknown start"] += 1
            continue
        label = "Upcoming" if age < timedelta() else "Review ≥6h" if age >= timedelta(hours=6) else "Started"
        counts[label] += 1
    return counts

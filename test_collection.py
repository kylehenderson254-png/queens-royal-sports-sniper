from collection_health import review_queue
from datetime import datetime, timezone
def test_queue():
    rows=[dict(result='PENDING',start=x) for x in ['2026-12-20T16:00Z','2026-12-20T18:00Z','2026-12-20T17:00-06:00','bad',None,'2026-12-20T18:00']]
    rows.append(dict(result='PUSH'))
    assert review_queue(rows,datetime(2026,12,20,22,tzinfo=timezone.utc))=={'Upcoming':1,'Started':1,'Review ≥6h':1,'Unknown start':3}
    assert rows[0]['result']=='PENDING'

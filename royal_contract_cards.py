"""Read-only compact V8.1A research view; no orders or journal writes."""
import html
import math
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from statistics import mean
import streamlit as st
from royal_nba_research import fetch, parse_box, summarize, MARKETS

@st.cache_data(ttl=3600, show_spinner=False)
def _box(event, stamp, teams):
    try:
        return parse_box(fetch('summary', event=event), event, stamp, set(teams)), ''
    except Exception as exc:
        return [], str(exc)[:180]

class ResearchWorker:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.key = None
        self.value = None
        self.completed = 0
        import threading
        self.lock = threading.Lock()

    def poll(self, jobs, upcoming):
        key = tuple((j[0], j[1], j[2]) for j in jobs)
        with self.lock:
            if self.future is not None and self.future.done():
                try: self.value = self.future.result()
                except Exception: self.value = ([], 0, len(jobs))
                self.future = None
                self.completed = time.monotonic()
            if self.future is None and (key != self.key or time.monotonic()-self.completed > 3600):
                self.key = key
                self.value = None
                self.future = self.pool.submit(_research, jobs, upcoming)
            return self.value, self.future is not None

@st.cache_resource
def _worker():
    return ResearchWorker()

def _research(jobs, upcoming):
    grouped = defaultdict(list)
    ok = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(0, len(jobs), 4):
            batch = list(pool.map(lambda j: _box(*j), jobs[i:i+4]))
            for rows, err in batch:
                ok += not bool(err)
                for row in rows:
                    grouped[(row['id'], row['team'])].append(row)
            # The pilot's fetch raises an exception on rate limits; stop on any failed batch.
            if any("429" in err for _, err in batch):
                break
    return list(grouped.values()), ok, len(jobs)

def _history_jobs(active, index, today, parse_date, utc):
    # Existing scoreboard records do not contain ESPN team IDs. Obtain IDs from
    # the actual current NBA scoreboard; never infer IDs from display names.
    return _nba_jobs(today.isoformat())

@st.cache_data(ttl=1800, show_spinner=False)
def _nba_jobs(day):
    from datetime import date, timedelta, datetime, timezone
    today = date.fromisoformat(day)
    board = fetch('scoreboard', dates=today.strftime('%Y%m%d'), limit=100)
    upcoming = {}
    for event in board.get('events', []):
        if event.get('status', {}).get('type', {}).get('state') != 'pre': continue
        try:
            start = datetime.fromisoformat(event['date'].replace('Z','+00:00'))
            if start <= datetime.now(timezone.utc): continue
            for c in event['competitions'][0]['competitors']:
                t = c['team']; upcoming[str(t['id'])] = (t.get('displayName', ''), event.get('name',''), start.isoformat())
        except (KeyError, IndexError, ValueError, TypeError): continue
    # Reuse date-level requests per cache period; use date range to reduce traffic.
    if not upcoming: raise RuntimeError("No future pregame events in ESPN scoreboard for "+day)
    events = {}
    errors = []
    dates = [today-timedelta(days=i) for i in range(1,46)]
    def read_day(day):
        try: return fetch('scoreboard', dates=day.strftime('%Y%m%d'), limit=100), ''
        except Exception as exc: return {}, str(exc)[:180]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for offset in range(0,len(dates),7):
            batch=list(pool.map(read_day,dates[offset:offset+7]))
            for data,err in batch:
                if err: errors.append(err)
                for e in data.get('events', []):
                    try:
                        status=e['status']['type']
                        if not status.get('completed') or status.get('name') != 'STATUS_FINAL': continue
                        ids = {str(c['team']['id']) for c in e['competitions'][0]['competitors']} & upcoming.keys()
                        if ids: events[str(e['id'])] = (e['date'], ids)
                    except (KeyError, IndexError, TypeError): continue
            if any('429' in err for _,err in batch): break
    if not events: raise RuntimeError(errors[0] if errors else "ESPN returned no completed games matching upcoming team IDs")
    chosen=defaultdict(set)
    for tid in upcoming:
        for eid,(stamp,ids) in sorted(events.items(), key=lambda x:x[1][0], reverse=True):
            if tid in ids and len(chosen[tid]) < 12: chosen[tid].add(eid)
    selected=set().union(*chosen.values()) if chosen else set()
    jobs=[(eid, events[eid][0], tuple(sorted(events[eid][1]))) for eid in sorted(selected,key=lambda k:events[k][0],reverse=True)]
    return jobs, upcoming

# Keep discovery itself off the UI thread, too.
@st.cache_resource
def _discovery():
    return ThreadPoolExecutor(max_workers=1), {}, __import__('threading').Lock()

def _poll_jobs(today):
    pool, entries, lock = _discovery()
    key=today.isoformat()
    with lock:
        entry=entries.get(key)
        if entry is None or (entry[0].done() and time.monotonic()-entry[1]>1800):
            entry=(pool.submit(_nba_jobs,key),time.monotonic()); entries[key]=entry
        if not entry[0].done(): return None
        return entry[0].result()

def render_compact(candidates, active, index, selected, today, league_mark,
                   projection_summary, experimental_value, fresh_research_price,
                   local, parse_date, utc, poly_league):
    e=lambda x:html.escape(str(x),quote=True)
    st.markdown('''<style>.rc81{background:#1b122b;border:1px solid #745098;border-radius:12px;padding:9px 12px;margin:3px 0;color:#f6efff;font-size:13px}.rc81 b{color:#f3cf7c}.rc81 small{color:#cbb7e1}.rc81 .main{font-size:18px;font-weight:800;margin:4px 0}.rc81 img{width:23px;height:23px;vertical-align:middle;margin-right:6px}</style>''',unsafe_allow_html=True)
    eligible=[x for x in candidates if parse_date(x[1]['start']) and parse_date(x[1]['start'])>utc()]
    def rank(x):
        v=experimental_value(x[2],x[1],None)
        return (x[2].get('confidence')!='RESEARCH B', -(v[0] if v else 0),x[1]['start'])
    eligible.sort(key=rank)
    st.subheader('👑 Top team research')
    st.caption(f'{len(eligible)} upcoming forecasts · Showing up to 4 · Paper research only')
    for i,(_,m,r,price,slug,status,both) in enumerate(eligible[:4]):
        if i%4==0: cols=st.columns(4)
        g=m['game']; projected,margin=projection_summary(r,m)
        p=fresh_research_price(price,r.get('quote_ts')) if r.get('quote_fresh') else None
        last=r.get('team_prices',{}).get(r['selection'])
        ts=r.get('quote_ts')
        quote_label=(f"ASK {p*100:.1f}¢" if p is not None else f"LAST {last*100:.1f}¢ · STALE ({max(0,int(time.time()-ts))}s old)" if last is not None and ts is not None else "PRICE UNAVAILABLE")
        quote_color='#75dda0' if p is not None else '#ffd18a' 
        scores=projected.split(' – ')
        total=f'{sum(map(float,scores)):.1f}' if len(scores)==2 else '—'
        logo=g.get('logos',{}).get(r['selection'],'') or ''
        img=f'<img src="{e(logo)}" alt="" width="23" height="23" style="width:23px;height:23px;max-width:23px;object-fit:contain;vertical-align:middle">' if logo.startswith('https://') else ''
        link = f'<a href="https://polymarket.us/event/{e(slug)}" target="_blank" rel="noopener noreferrer">Event ↗</a>' if slug and __import__('re').fullmatch(r'[a-zA-Z0-9_-]+',slug) else ''
        with cols[i%4]:
            st.markdown(f'<div class="rc81"><small>{league_mark(m["sport"])} · {e(local(m["start"]))}</small><div class="main">{img}👑 {e(r["selection"])} · WIN</div><div>{e(m["away"])} vs {e(m["home"])}</div><div style="font-size:18px;font-weight:800;color:{quote_color}">{e(quote_label)}</div><div>Projected score: <b>{e(projected)}</b></div><div>Model margin: {e(margin)} · Total: {e(total)}</div><small>{e(r["confidence"])} · {"Preview" if r.get("preview") else "Locked forecast"}</small><div>{link}</div><small>Research: historical scores, venue and opponent adjustment.</small></div>',unsafe_allow_html=True)
    if not eligible: st.info('No upcoming team forecasts with sufficient history.')
    if selected not in ('All','NBA'): return
    st.subheader('NBA player research')
    try: discovery=_poll_jobs(today)
    except Exception as exc: st.caption('NBA schedule/history unavailable: '+str(exc)[:180]); return
    if discovery is None: st.caption('Collecting NBA schedule and historical game IDs automatically…'); return
    jobs, upcoming=discovery
    if not jobs: st.caption('No usable upcoming NBA history found.'); return
    result,busy=_worker().poll(jobs,upcoming)
    if result is None: st.caption(f'Collecting historical box scores automatically ({len(jobs)} games)…'); return
    groups,ok,total=result
    profiles=[]
    for rows in groups:
        rows=sorted({r['event']:r for r in rows}.values(),key=lambda r:r['stamp'],reverse=True)
        team=rows[0]['team']; game=upcoming.get(team)
        if not game or not parse_date(game[2]) or parse_date(game[2])<=utc() or len(rows)<5: continue
        if mean(r['minutes'] for r in rows[:5])<20: continue
        profiles.append((mean(r['minutes'] for r in rows[:5]),rows,game))
    profiles.sort(key=lambda x:(-x[0],x[1][0]['name']))
    st.caption(f'{ok}/{total} box scores retrieved · Up to 4 player profiles by recent minutes · No verified player lines or injury status')
    for i,(minutes,rows,game) in enumerate(profiles[:4]):
        if i%4==0: cols=st.columns(4)
        stats={k:summarize(rows,k) for k in ('PTS','REB','AST','PRA')}
        for v in stats.values():
            v["Display"] = v["Projection"] if v["Projection"] is not None else v["Avg10"]
        with cols[i%4]:
            st.markdown(f'<div class="rc81"><small>{e(game[0])} · {e(local(game[2]))}</small><div class="main">{e(rows[0]["name"])}</div><div>PTS <b>{stats["PTS"]["Display"]}</b> · REB <b>{stats["REB"]["Display"]}</b> · AST <b>{stats["AST"]["Display"]}</b></div><div>PRA <b>{stats["PRA"]["Display"]}</b> · Recent minutes {minutes:.1f}</div><small>{len(rows)} games · {"Projection" if len(rows)>=20 else "Recent average only"} · Contract unverified</small></div>',unsafe_allow_html=True)

    if not profiles: st.caption('No player profiles with at least 5 completed games and sufficient recent minutes yet.')

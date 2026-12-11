"""Read-only compact V8.9 research view; no orders or journal writes."""
import html
import math
import re
import unicodedata
import time
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import mean, median
import streamlit as st
from royal_nba_research import fetch, parse_box, summarize, MARKETS

@st.cache_data(ttl=900, show_spinner=False)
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
        key = (tuple((j[0], j[1], j[2]) for j in jobs), tuple(sorted(upcoming.items())))
        with self.lock:
            if self.future is not None and self.future.done():
                try: self.value = self.future.result()
                except Exception: self.value = ([], 0, len(jobs))
                self.future = None
                self.completed = time.monotonic()
            if self.future is None and (key != self.key or time.monotonic()-self.completed > (300 if self.value and self.value[1]==0 else 3600)):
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

@st.cache_data(ttl=900, show_spinner=False)
def _team_directory():
    data = fetch('teams', limit=100)
    entries = data.get('sports', [])[0]['leagues'][0]['teams']
    lookup = defaultdict(set)
    for entry in entries:
        team = entry.get('team', {})
        tid = str(team.get('id') or '')
        if tid:
            for field in ('displayName', 'shortDisplayName', 'name', 'abbreviation'):
                name = team.get(field)
                if name: lookup[str(name).strip().casefold()].add(tid)
    return {name: next(iter(ids)) for name, ids in lookup.items() if len(ids)==1}

def _history_jobs(active, index, today, parse_date, utc):
    upcoming = {}
    directory = None
    def ids_for(game):
        nonlocal directory
        ids = game.get('team_ids') or {}
        if all(ids.get(n) for n in game.get('teams', [])) and game.get('teams'): return ids
        if directory is None: directory = _team_directory()
        return {n: str(ids.get(n) or directory.get(str(n).strip().casefold()) or '') for n in game.get('teams', [])}
    # Older cached scoreboard snapshots may predate the team_ids field.
    for sport, game in active:
        start = parse_date(game.get('date'))
        if sport != 'NBA' or game.get('state') != 'pre' or not start or start <= utc() or start.astimezone(__import__('zoneinfo').ZoneInfo('America/Chicago')).date() != today:
            continue
        for name, tid in ids_for(game).items():
            if tid: upcoming[tid] = (name, ' vs '.join(game['teams']), start.isoformat())
    if not upcoming: return [], {}, 'No upcoming NBA team IDs in scoreboard snapshot'
    historical = []
    for (sport, eid), g in index.items():
        stamp = parse_date(g.get('date'))
        if sport != 'NBA' or not g.get('completed') or g.get('state') != 'post' or not stamp or stamp >= utc(): continue
        if any(word in str(g.get('detail','')).lower() for word in ('cancel','postpon','forfeit','abandon','suspend')): continue
        ids = set(ids_for(g).values()) & upcoming.keys()
        if ids: historical.append((str(eid), stamp.isoformat(), ids))
    historical.sort(key=lambda j:j[1],reverse=True)
    # Start with the earliest four matchups to bound traffic; expand only as needed in later versions.
    targets = set(sorted(upcoming,key=lambda tid:upcoming[tid][2])[:8])
    chosen = defaultdict(int); jobs=[]
    for eid, stamp, ids in historical:
        relevant=ids & targets
        if not any(chosen[t]<12 for t in relevant): continue
        jobs.append((eid,stamp,tuple(sorted(relevant))))
        for tid in relevant: chosen[tid]+=1
    return jobs, upcoming, f'{len(historical)} matching completed games; {len(jobs)} selected box scores'

def qualifies(r, m, price, experimental_value):
    # Screening rule only; the existing probability model is uncalibrated.
    if price is None or not 0 < price < 1 or r.get('preview') or r.get('result') != 'PENDING' or r.get('confidence') != 'RESEARCH B':
        return False
    v = experimental_value(r, m, price)
    return bool(v and v[1] is not None and v[0] >= .60 and v[1] >= .07)

def paper_benchmark(rows, market):
    # Construct a historical comparison line without using the latest five games.
    # This is a descriptive trend screen, not an exchange contract or validated forecast.
    values=[r[market] for r in rows[:20]]
    if len(values)<10: return None
    line=math.floor(median(values[5:]))+0.5
    recent=values[:5]
    over=sum(v>line for v in recent)
    direction='OVER' if over>=4 else 'UNDER' if over<=1 else None
    if direction is None: return None
    hits=lambda v: sum(x>line if direction=='OVER' else x<line for x in v)
    if hits(values[:10])<6: return None
    projection=.4*mean(recent)+.6*mean(values)
    if (projection-line)*(1 if direction=='OVER' else -1)<=0: return None
    return dict(market=market,line=line,direction=direction,projection=projection,
                hits=[(hits(values[:n]),len(values[:n])) for n in (5,10,20)])

def _norm_name(value):
    return ' '.join(re.findall(r'[a-z0-9]+',unicodedata.normalize('NFKD',str(value)).encode('ascii','ignore').decode().lower()))

def _prop_title(title):
    # Integer at-least thresholds are equivalent to over N minus 0.5 for integer stats.
    m=re.fullmatch(r'Will (.+?) record at least (\d+) (points|(?:total )?rebounds|assists|combined points, rebounds and assists|(?:made )?three pointers|three pointers made|3 pointers made) in (.+?)\?',title,re.I)
    if m:
        labels={'points':'PTS','rebounds':'REB','total rebounds':'REB','assists':'AST','combined points, rebounds and assists':'PRA','three pointers':'3PM','made three pointers':'3PM','three pointers made':'3PM','3 pointers made':'3PM'}
        n=int(m[2])
        return (m[1],labels[m[3].lower()],n-.5,n) if n>0 else None
    m=re.fullmatch(r'(.+?)\s+(Points Rebounds Assists|Points|Rebounds|Assists|Three Pointers Made|Three Pointers|3 Pointers Made)\s+(?:Over|Under|O/U)\s+(\d+\.5)\s*\??',title,re.I)
    labels={'points':'PTS','rebounds':'REB','assists':'AST','points rebounds assists':'PRA','three pointers':'3PM','three pointers made':'3PM','3 pointers made':'3PM'}
    return (m[1],labels[m[2].lower()],float(m[3]),None) if m else None

def listed_prop(market, rows):
    if not isinstance(market,dict) or market.get('active') is not True or market.get('closed') is True or market.get('hidden') is True: return None
    parsed=_prop_title(str(market.get('question') or market.get('title') or ''))
    if not parsed or _norm_name(parsed[0]) != _norm_name(rows[0]['name']): return None
    _,stat,line,threshold=parsed
    typ=str(market.get('sportsMarketType') or '').lower()
    if not typ.startswith('basketball_player_') or any(x in typ for x in ('quarter','half','period')): return None
    try:
        raw=market.get('line'); raw=raw.get('value') if isinstance(raw,dict) else raw
        if float(raw) not in ((line,threshold) if threshold is not None else (line,)): return None
    except (ValueError,TypeError): return None
    vals=[r[stat] for r in rows[:20] if stat in r and r[stat] is not None]
    if len(vals)<8: return None
    return dict(market=stat,line=line,projection=.4*mean(vals[:5])+.6*mean(vals),hits=[(sum(v>line for v in vals[:n]),len(vals[:n])) for n in (5,10,20)])

@st.cache_data(ttl=900, show_spinner=False)
def _event_details(slugs):
    import requests
    from urllib.parse import quote
    details={}; errors=[]
    for slug in slugs[:8]:
        if not re.fullmatch(r'[a-zA-Z0-9_-]+',slug): continue
        try:
            response=requests.get('https://gateway.polymarket.us/v1/events/slug/'+quote(slug,safe=''),timeout=4)
            if response.status_code==429:
                errors.append('HTTP 429: detail scan stopped'); break
            response.raise_for_status()
            payload=response.json()
            event=payload.get('event',payload) if isinstance(payload,dict) else {}
            if not isinstance(event,dict) or event.get('slug')!=slug or not isinstance(event.get('markets'),list):
                errors.append(slug+': unexpected detail schema'); continue
            details[slug]=event['markets']
        except (requests.RequestException,ValueError) as exc:
            errors.append(slug+': '+type(exc).__name__)
    return details,errors

def market_diagnostics(events, error, active, parse_date, utc, match_poly_event):
    """Inspect public feed metadata without additional quote requests."""
    rows=[]; counts=Counter(); games=[]; matched={}
    for sport, game in active:
        start=parse_date(game.get('date'))
        if sport!='NBA' or game.get('state')!='pre' or not start or start<=utc(): continue
        event,_=match_poly_event(events,game['teams'],game.get('abbr',{}),start)
        games.append({'Game':' vs '.join(game['teams']), 'Event match':str(event.get('slug','')) if event else 'No unique match', 'Markets':len(event.get('markets') or []) if event else 0})
        if event: matched[event.get('slug')]=event
    for event in events:
        if not isinstance(event,dict): continue
        for market in event.get('markets') or []:
            if not isinstance(market,dict): continue
            typ=str(market.get('sportsMarketType') or '(missing)')
            counts[typ]+=1
            title=str(market.get('question') or market.get('title') or '')
            sides=market.get('marketSides') or []
            side_summary=[{k:v for k,v in side.items() if k in ('description','title','name','label','long','teamId','tradable','participantId','playerId')} for side in sides if isinstance(side,dict)]
            rows.append({'Event':str(event.get('slug','')), 'Matched game':event.get('slug') in matched, 'Type':typ,'Title':title,'Short title':str(market.get('titleShort') or ''),'Line':str(market.get('line','(missing)')),'Active':str(market.get('active','(missing)')),'Closed':str(market.get('closed','(missing)')),'Hidden':str(market.get('hidden','(missing)')),'Sides':str(side_summary),'Fields':', '.join(sorted(market.keys()))})
    return rows,counts,games


def prop_rejection(market, profiles):
    if market.get('closed') is True or market.get('hidden') is True: return 'Closed or hidden'
    if market.get('active') is not True: return 'Active flag missing or not true'
    typ=str(market.get('sportsMarketType') or '').lower()
    if not typ.startswith('basketball_player_'): return 'Unsupported or missing player market type'
    if any(x in typ for x in ('quarter','half','period')): return 'Partial game market'
    title=str(market.get('question') or market.get('title') or '')
    parsed=_prop_title(title)
    if not parsed: return 'Title format not supported'
    candidates=[r for r in profiles if _norm_name(r[0]['name'])==_norm_name(parsed[0])]
    if not candidates: return 'No exact player history match'
    try:
        raw=market.get('line'); raw=raw.get('value') if isinstance(raw,dict) else raw
        if float(raw) not in ((parsed[2],parsed[3]) if parsed[3] is not None else (parsed[2],)): return 'Title and line field disagree'
    except (TypeError,ValueError): return 'Missing numeric line field'
    return 'Matched' if any(listed_prop(market,r) for r in candidates) else 'Insufficient usable history'



def render_compact(candidates, active, index, selected, today, league_mark,
                   projection_summary, experimental_value, fresh_research_price,
                   local, parse_date, utc, poly_quote, poly_league, match_poly_event):
    e=lambda x:html.escape(str(x),quote=True)
    st.markdown('''<style>.rc81{background:#1b122b;border:1px solid #745098;border-radius:12px;padding:9px 12px;margin:3px 0;color:#f6efff;font-size:13px}.rc81 b{color:#f3cf7c}.rc81 small{color:#cbb7e1}.rc81 .main{font-size:18px;font-weight:800;margin:4px 0}.rc81 img{width:23px!important;height:23px!important;max-width:23px!important;vertical-align:middle;margin-right:6px}</style>''',unsafe_allow_html=True)
    eligible=[x for x in candidates if parse_date(x[1]['start']) and parse_date(x[1]['start'])>utc()]
    def rank(x):
        v=experimental_value(x[2],x[1],None)
        return (x[2].get('confidence')!='RESEARCH B', -(v[0] if v else 0),x[1]['start'])
    eligible.sort(key=rank)
    st.subheader("👑 Queen's Team Research")
    st.caption(f'{len(eligible)} upcoming forecasts · Paper research only · V8.9 cards')
    show_teams=st.checkbox('Show more team forecasts',key='v84_more_teams') if len(eligible)>4 else False
    cards=[]
    for i,(_,m,r,price,slug,status,both) in enumerate(eligible):
        g=m['game']; projected,margin=projection_summary(r,m)
        market=r.get('quote_market')
        last=ts=p=None
        if market and {market.get('long'),market.get('short')}==set(g['teams']):
            q, quote_status, ts, fresh=poly_quote(market['slug'],1)
            if q and r['selection'] in (market['long'],market['short']):
                last=q[0 if market['long']==r['selection'] else 1]
                p=fresh_research_price(last,ts) if fresh else None
        quote_label=(f"ASK {p*100:.1f}¢" if p is not None else f"LAST {last*100:.1f}¢ · STALE ({max(0,int(time.time()-ts))}s old)" if last is not None and ts is not None else "PRICE UNAVAILABLE")
        quote_color='#75dda0' if p is not None else '#ffd18a' 
        scores=projected.split(' – ')
        total=f'{sum(map(float,scores)):.1f}' if len(scores)==2 else '—'
        logo=g.get('logos',{}).get(r['selection'],'') or ''
        img=f'<img src="{e(logo)}" alt="" width="23" height="23" style="width:23px;height:23px;max-width:23px;object-fit:contain;vertical-align:middle">' if logo.startswith('https://') else ''
        link = f'<a href="https://polymarket.us/event/{e(slug)}" target="_blank" rel="noopener noreferrer">Event ↗</a>' if slug and __import__('re').fullmatch(r'[a-zA-Z0-9_-]+',slug) else ''
        royal=qualifies(r,m,p,experimental_value)
        crown='👑 ' if royal else ''
        tier="👑 QUEEN'S PICK · PAPER ONLY" if royal else 'STANDARD FORECAST'
        border='border:2px solid #ddb650;box-shadow:0 0 12px #ddb65055;' if royal else ''
        tier_color='#f3cf7c' if royal else '#cbb7e1'
        listed=' · '.join([str(r.get('market_spread','Unverified'))]+r.get('listed_total_labels',[]))
        v=experimental_value(r,m,p) if p is not None else None
        detail=f'Experimental model: {v[0]:.0%} · gross gap {v[1]*100:+.1f} pts (before fees)' if v and v[1] is not None else 'Contract value not verified'
        cards.append((royal, f'<div class="rc81" style="{border}"><div style="font-weight:800;color:{tier_color}">{e(tier)}</div><br><small>{league_mark(m["sport"])} · {e(local(m["start"]))}</small><div class="main">{img}{crown}{e(r["selection"])} · WIN</div><div>{e(m["away"])} vs {e(m["home"])}</div><div style="font-size:25px;font-weight:800;color:{quote_color}">{e(quote_label)}</div><div>Projected score: <b>{e(projected)}</b></div><div>Model margin: {e(margin)} · Total: {e(total)}</div><small>{e(r["confidence"])} · {"Preview" if r.get("preview") else "Locked forecast"}</small><div>{link}</div><small>Research: historical scores, venue and opponent adjustment.</small><br><small>{e(detail)}</small><br><small>Listed lines: {e(listed)}</small></div>'))
    cards.sort(key=lambda item: not item[0])
    st.caption(f"{sum(royal for royal,_ in cards)} Queen paper candidates · All matched winner markets queued; fresh quote + experimental model screen; not calibrated, injuries unverified.")
    if not any(royal for royal,_ in cards): st.caption("No qualified Queen team candidates in this snapshot.")
    for i,(_,markup) in enumerate(cards if show_teams else cards[:4]):
        if i%4==0: cols=st.columns(4)
        with cols[i%4]: st.markdown(markup,unsafe_allow_html=True)
    if not eligible: st.info('No upcoming team forecasts with sufficient history.')
    # Team-only release: player research disabled before any player data requests.
    return
    st.subheader('NBA player contract research')
    events, market_error = poly_league('NBA')
    # Enrich only uniquely matched upcoming games, preserving league identity fields.
    slugs=[]
    for sport, game in sorted(active,key=lambda pair:str(pair[1].get('date',''))):
        start=parse_date(game.get('date'))
        if sport!='NBA' or game.get('state')!='pre' or not start or start<=utc(): continue
        if start.astimezone(__import__('zoneinfo').ZoneInfo('America/Chicago')).date()!=today: continue
        event,_=match_poly_event(events,game['teams'],game.get('abbr',{}),start)
        if event and event.get('slug') not in slugs: slugs.append(event['slug'])
    details, detail_errors=_event_details(tuple(slugs[:8])) if slugs else ({},[])
    enriched=[]
    for event in events:
        if not isinstance(event,dict): continue
        merged={m['slug']:m for m in event.get('markets') or [] if isinstance(m,dict) and m.get('slug')}
        for m in details.get(event.get('slug'),[]):
            if isinstance(m,dict) and m.get('slug'): merged[m['slug']]=m
        enriched.append(dict(event,markets=list(merged.values())) if event.get('slug') in details else event)
    events=enriched
    diagnostic_rows, type_counts, game_matches = market_diagnostics(events, market_error, active, parse_date, utc, match_poly_event)
    with st.expander('Contract feed diagnostics · NBA', expanded=False):
        st.caption('Polymarket US · general league feed plus cached event details. Kalshi not connected. No additional quote requests.')
        st.write(f'{len(events)} events · {len(diagnostic_rows)} market records · {sum(bool(g["Markets"]) for g in game_matches)} upcoming games with market records')
        st.write(f'Event details: {len(details)}/{min(len(slugs),8)} retrieved')
        if detail_errors: st.caption('; '.join(detail_errors))
        if market_error: st.warning(str(market_error))
        if game_matches: st.dataframe(game_matches, hide_index=True)
        if type_counts: st.dataframe([{'Market type':k,'Count':v} for k,v in type_counts.most_common()],hide_index=True)
        if diagnostic_rows:
            sample=sorted(diagnostic_rows,key=lambda r:(not r['Matched game'], 'player' not in r['Type'].lower(),r['Type']))
            st.caption('Raw public market metadata · matched games first · up to 100 records')
            st.dataframe(sample[:100],hide_index=True)
        else: st.caption('No market records in this feed response.')
    try: discovery=_history_jobs(active,index,today,parse_date,utc)
    except Exception as exc: st.caption('NBA schedule/history unavailable: '+str(exc)[:180]); return
    if discovery is None: st.caption('Collecting NBA schedule and historical game IDs automatically…'); return
    jobs, upcoming, diagnostic=discovery
    if not jobs: st.caption('NBA history unavailable: '+diagnostic); return
    result,busy=_worker().poll(jobs,upcoming)
    if result is None: st.caption(f'Collecting historical box scores automatically ({len(jobs)} games)…'); return
    groups,ok,total=result
    profiles=[]
    for rows in groups:
        rows=sorted({r['event']:r for r in rows}.values(),key=lambda r:r['stamp'],reverse=True)
        if not rows: continue
        game=upcoming.get(rows[0]['team'])
        if not game or not parse_date(game[2]) or parse_date(game[2])<=utc() or len(rows)<8: continue
        minutes=mean(r['minutes'] for r in rows[:5])
        if minutes<20: continue
        profiles.append((minutes,rows,game))
    profiles.sort(key=lambda x:(-min(len(x[1]),20),-x[0],x[1][0]['name']))
    st.caption(f'{ok}/{total} box scores retrieved · Earliest four matchups · Player availability unverified')
    # Use explicit full-name, stat, verified threshold and matched pregame event.
    listed = []
    matched_games = {}
    for sport, game in active:
        start = parse_date(game.get('date'))
        if sport != 'NBA' or game.get('state') != 'pre' or not start or start <= utc(): continue
        event, _ = match_poly_event(events, game['teams'], game.get('abbr',{}), start)
        if event: matched_games[(start.isoformat(), ' vs '.join(game['teams']))] = event
    rejects=Counter(); reject_rows=[]
    for game_key,event in matched_games.items():
        relevant=[rows for _,rows,g in profiles if (g[2],g[1])==game_key]
        for market in event.get('markets') or []:
            if not isinstance(market,dict): continue
            reason=prop_rejection(market,relevant)
            rejects[reason]+=1
            reject_rows.append({'Title':str(market.get('question') or market.get('title') or ''),'Type':str(market.get('sportsMarketType') or ''),'Reason':reason})
    with st.expander('Player matching details',expanded=False):
        st.caption(f'{len(profiles)} eligible historical profiles · {len(matched_games)} uniquely matched upcoming NBA events')
        if rejects: st.dataframe([{'Matcher result':k,'Count':v} for k,v in rejects.most_common()],hide_index=True)
        if reject_rows: st.dataframe(sorted(reject_rows,key=lambda r:'player' not in r['Type'].lower())[:100],hide_index=True)
        else: st.caption('No market records available for matched games.')
    for minutes, rows, game in profiles:
        event = matched_games.get((game[2],game[1]))
        if not event: continue
        for market in event.get('markets') or []:
            item = listed_prop(market, rows)
            if item: listed.append((item, rows, game))
    # Deduplicate repeated listings and show one descriptive comparison per player/stat.
    unique = {}
    for item, rows, game in listed:
        unique.setdefault((rows[0]['id'],game[2],item['market'],item['line']), (item,rows,game))
    listed = sorted(unique.values(),key=lambda x:(x[1][0]['name'],x[0]['market'],x[0]['line']))
    st.caption(f'{len(listed)} explicit listed player lines matched to history · Prices, settlement rules and availability not verified')
    if market_error: st.caption('Market discovery: '+str(market_error))
    if listed:
        show_listed=st.checkbox('Show more matched lines',key='v86_listed') if len(listed)>4 else False
        for i,(item,rows,game) in enumerate(listed if show_listed else listed[:4]):
            if i%4==0: cols=st.columns(4)
            rates=' · '.join(f'L{n}: {over}/{count} over' for n,(over,count) in zip((5,10,20),item['hits']))
            with cols[i%4]:
                st.markdown(f'<div class="rc81"><small>LISTED LINE · PAPER RESEARCH</small><div class="main">{e(rows[0]["name"])}</div><div>{e(game[0])} · {e(local(game[2]))}</div><div style="font-size:21px;color:#f3cf7c;font-weight:800">{item["line"]:g} {e(item["market"])}</div><div>Historical model: <b>{item["projection"]:.1f}</b></div><div>{e(rates)}</div><small>Historical counts only · price and injury status unverified</small></div>',unsafe_allow_html=True)
    else:
        st.caption('No explicit player lines matched. Showing independent research instead.')
    # One candidate per player, fixed priority order rather than choosing the most flattering stat.
    trends=[]
    matched_ids={rows[0]['id'] for _,rows,_ in listed}
    for minutes,rows,game in profiles:
        if rows[0]['id'] in matched_ids: continue
        for stat in ('PTS','REB','AST','PRA','3PM','STL','BLK'):
            item=paper_benchmark(rows,stat)
            if item:
                trends.append((item,rows,game))
                break
    trends.sort(key=lambda x:(-x[0]['hits'][0][0],-x[0]['hits'][1][0],-len(x[1]),x[1][0]['name']))
    st.caption('Independent player trends · Paper trend screen only · Hypothetical stat benchmark from older games; last five held out when setting line. Not an available prop or verified value.')
    more=st.checkbox('Show more player research',key='v85_more_players') if len(trends)>4 else False
    if not trends: st.info('No qualifying historical stat trends in the available sample.')
    for i,(item,rows,game) in enumerate(trends if more else trends[:4]):
        if i%4==0: cols=st.columns(4)
        rates=' · '.join(f'L{n}: {h}/{count}' for n,(h,count) in zip((5,10,20),item['hits']))
        direction=e(item['direction']); line=item['line']; projection=item['projection']
        with cols[i%4]:
            st.markdown(f'<div class="rc81"><small>HISTORICAL TREND · PAPER ONLY</small><br><small>{e(game[0])} · {e(local(game[2]))}</small><div class="main">{e(rows[0]["name"])}</div><div style="font-size:21px;color:#f3cf7c;font-weight:800">{direction} {line:g} {e(item["market"])}</div><div>Historical model: <b>{projection:.1f}</b></div><div>{e(rates)}</div><small>Hypothetical line · Price, roster and injuries unverified</small></div>',unsafe_allow_html=True)
    if not profiles: st.caption('No player profiles with sufficient recent history yet.')

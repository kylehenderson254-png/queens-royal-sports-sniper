"""Read-only NBA research pilot. No journal writes or betting actions."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from statistics import mean
from concurrent.futures import ThreadPoolExecutor
import requests

BASE = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/'
CT = ZoneInfo('America/Chicago')
MARKETS = ('PTS','REB','AST','PRA','3PM','STL','BLK')

def fetch(path, **params):
    r = requests.get(BASE + path, params=params, timeout=10)
    r.raise_for_status()
    return r.json()

def parse_box(data, event_id, stamp, team_ids):
    rows = []
    for team in data.get('boxscore', {}).get('players', []):
        tid = str(team.get('team', {}).get('id', ''))
        if tid not in team_ids:
            continue
        for group in team.get('statistics', []):
            labels = group.get('labels', [])
            if not {'MIN','PTS','REB','AST','STL','BLK','3PT'}.issubset(labels):
                continue
            for a in group.get('athletes', []):
                if a.get('didNotPlay') or a.get('inactive'):
                    continue
                athlete = a.get('athlete', {})
                try:
                    s = dict(zip(labels, a['stats']))
                    minutes = float(s['MIN']) if ':' not in s['MIN'] else int(s['MIN'].split(':')[0]) + int(s['MIN'].split(':')[1])/60
                    vals = {k:int(s[k]) for k in ('PTS','REB','AST','STL','BLK')}
                    vals['3PM'] = int(s['3PT'].split('-')[0])
                    if minutes <= 0 or min(vals.values()) < 0 or not athlete.get('id'):
                        continue
                except (KeyError, ValueError, TypeError, AttributeError):
                    continue
                vals['PRA'] = vals['PTS']+vals['REB']+vals['AST']
                rows.append(dict(id=str(athlete['id']), name=athlete.get('displayName',''), team=tid, event=event_id, stamp=stamp, minutes=minutes, **vals))
    return rows

def summarize(rows, market, line=None):
    unique = {r['event']:r for r in rows}
    values = [r[market] for r in sorted(unique.values(),key=lambda r:r['stamp'],reverse=True)]
    result = {}
    for n in (5,10,20):
        v=values[:n]
        result[f'N{n}']=len(v)
        result[f'Avg{n}']=round(mean(v),2) if v else None
        if line is not None:
            result[f'Over{n}']=sum(x>line for x in v)
            result[f'Under{n}']=sum(x<line for x in v)
            result[f'Push{n}']=sum(x==line for x in v)
    result['Projection']=round(.4*mean(values[:5])+.6*mean(values[:20]),2) if len(values)>=20 else None
    return result

def collect():
    now=datetime.now(timezone.utc)
    today=now.astimezone(CT).date()
    board=fetch('scoreboard',dates=today.strftime('%Y%m%d'),limit=100)
    upcoming=[]
    for e in board.get('events',[]):
        if e.get('status',{}).get('type',{}).get('state')!='pre': continue
        stamp=datetime.fromisoformat(e['date'].replace('Z','+00:00'))
        if stamp>now: upcoming.append((stamp,e))
    if not upcoming: return [],'No upcoming NBA games found today.',now.isoformat()
    start,game=min(upcoming,key=lambda x:x[0])
    teams={str(c['team']['id']) for c in game['competitions'][0]['competitors']}
    # Pilot covers the first upcoming matchup, not the entire slate.
    history=fetch('scoreboard',dates=f'{(today-timedelta(days=65)):%Y%m%d}-{today:%Y%m%d}',limit=1000)
    events={}
    for e in history.get('events',[]):
        status=e.get('status',{}).get('type',{})
        if status.get('name')!='STATUS_FINAL' or not status.get('completed'): continue
        stamp=datetime.fromisoformat(e['date'].replace('Z','+00:00'))
        if stamp>=now: continue
        ids={str(c['team']['id']) for c in e['competitions'][0]['competitors']}
        if ids & teams: events[str(e['id'])]=(stamp,ids)
    selected=set()
    for tid in teams:
        selected.update(k for k,(d,ids) in sorted(events.items(),key=lambda x:x[1][0],reverse=True) if tid in ids) # bounded below
    selected=sorted(selected,key=lambda k:events[k][0],reverse=True)[:40]
    def read(k):
        try: return parse_box(fetch('summary',event=k),k,events[k][0].isoformat(),teams),True
        except (requests.RequestException,ValueError,KeyError,TypeError): return [],False
    with ThreadPoolExecutor(max_workers=3) as pool: batches=list(pool.map(read,selected))
    players={}
    for rows,ok in batches:
        for r in rows: players.setdefault((r['id'],r['team']),[]).append(r)
    output=[]
    for rows in players.values():
        for market in MARKETS:
            output.append(dict(Player=rows[0]['name'],TeamID=rows[0]['team'],Market=market,**summarize(rows,market)))
    return output,f"{game.get('name','NBA matchup')} · {start.astimezone(CT):%I:%M %p CT} · {sum(ok for _,ok in batches)}/{len(selected)} box scores retrieved",now.isoformat()

def render():
    import streamlit as st
    st.subheader('NBA · Automatic research pilot')
    st.info('NO PLAY · Current player lines, injuries and calibrated probabilities are not connected. No new picks are locked.')
    st.caption('ESPN historical box scores · first upcoming NBA matchup only · cached for one hour. No paid odds credits used.')
    cached=st.cache_data(ttl=3600,show_spinner=False)(collect)
    if st.button('Run NBA research',key='nba_auto_scan'):
        try:
            with st.spinner('Collecting completed NBA box scores…'):
                st.session_state['nba_auto_result']=cached()
        except (requests.RequestException,ValueError,KeyError,TypeError) as exc:
            st.warning('NBA data unavailable: '+type(exc).__name__)
            st.session_state.pop('nba_auto_result',None)
    if 'nba_auto_result' in st.session_state:
        rows,status,stamp=st.session_state['nba_auto_result']
        st.caption(status+' · collected '+stamp)
        if rows: st.dataframe(rows,hide_index=True)
        else: st.warning('No usable player statistics returned.')
        st.caption('Experimental projections only; partial windows shown with sample counts. No verified market lines or confidence grades.')

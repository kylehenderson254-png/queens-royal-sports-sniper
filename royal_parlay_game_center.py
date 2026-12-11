"""Read-only game-scoped prop browser. No journal or orders."""
import os
from zoneinfo import ZoneInfo
from datetime import timedelta
from datetime import datetime, timezone
import requests
import streamlit as st

SPORTS = {"NFL":"americanfootball_nfl","NBA":"basketball_nba"}
BOOKS = "prizepicks,underdog,novig,kalshi"

def key():
    try:
        return os.getenv("PARLAY_API_KEY") or st.secrets.get("PARLAY_API_KEY", "")
    except Exception:
        return os.getenv("PARLAY_API_KEY", "")

@st.cache_data(ttl=900, show_spinner=False)
def board(sport, event_id, _key):
    r = requests.get("https://parlay-api.com/v1/sports/"+SPORTS[sport]+"/props",
        headers={"X-API-Key":_key}, params={"bookmakers":BOOKS,"limit":10000,"eventId":event_id}, timeout=25)
    if r.status_code != 200:
        raise RuntimeError("Provider HTTP "+str(r.status_code))
    rows = r.json()
    if not isinstance(rows,list):
        raise RuntimeError("Unexpected provider response")
    return rows, {k:r.headers.get(k) for k in ("x-requests-remaining","x-result-has-more","x-result-truncated","x-result-degraded")}, datetime.now(timezone.utc).isoformat()

def render():
    st.subheader("👑 Game Center | Player Props")
    st.caption("Read-only research • NFL / NBA • no automatic API calls")
    sport = st.segmented_control("League",list(SPORTS),default="NFL",key="parlay_sport") or "NFL"
    if not key():
        st.info("Add PARLAY_API_KEY to the running Streamlit app secrets. GitHub Actions secrets do not transfer to Streamlit.")
        return
    today=datetime.now(ZoneInfo("America/Chicago")).date()
    try:
        schedule=day_schedule(sport,str(today))
    except Exception:
        st.error("Schedule unavailable. Try again later.")
        return
    if not schedule:
        st.info("No scheduled games returned for today.")
        return
    selection_key="royal_fixture_"+sport+"_"+str(today)
    selected=next((g for g in schedule if g["id"]==st.session_state.get(selection_key)),None)
    if selected is None:
        st.markdown("### Today's matchups")
        st.caption("Central time • Select a matchup • No paid requests")
        for start in range(0,len(schedule),3):
            cols=st.columns(3)
            for col,g in zip(cols,schedule[start:start+3]):
                with col:
                    with st.container(border=True):
                        st.caption(g["time"]+" · "+g["tv"])
                        for side in ("away","home"):
                            logo,name=st.columns([1,5])
                            if g.get(side+"_logo"):
                                logo.image(g[side+"_logo"],width=36)
                            name.markdown("**"+g[side]+"**")
                        st.caption(g["status"])
                        if st.button("Open matchup",key="fixture_"+sport+"_"+g["id"],use_container_width=True):
                            st.session_state[selection_key]=g["id"]
                            st.rerun()
        return
    if st.button("← All games",key="royal_back_"+sport):
        st.session_state.pop(selection_key,None)
        st.rerun()
    with st.container(border=True):
        left,mid,right=st.columns([1,2,1])
        if selected.get("away_logo"):
            left.image(selected["away_logo"],width=64)
        left.markdown("**"+selected["away"]+"**")
        mid.markdown("### VS")
        mid.caption(selected["time"]+" · "+selected["tv"]+" · "+selected["status"])
        if selected.get("home_logo"):
            right.image(selected["home_logo"],width=64)
        right.markdown("**"+selected["home"]+"**")
    snapshot_key="parlay_selected_"+sport+"_"+selected["id"]
    if st.button("Load / refresh selected game (3 credits if not cached)",key="parlay_load"):
        try:
            events=event_list(sport,str(today),key())
            matches=[e for e in events if norm(e.get("home_team"))==norm(selected["home"]) and norm(e.get("away_team"))==norm(selected["away"]) and local_day(e.get("commence_time"))==str(today)]
            ids={str(e.get("canonical_event_id") or e.get("id") or e.get("event_id")) for e in matches}
            ids.discard("None")
            if len(ids)!=1:
                st.warning("No unique provider fixture match; no paid prop request made.")
            else:
                st.session_state[snapshot_key]=board(sport,next(iter(ids)),key())
        except Exception:
            st.error("Provider request failed. Check quota or service status.")
    snapshot=st.session_state.get(snapshot_key)
    if not snapshot:
        st.caption("Load this game's offers when needed.")
        return
    rows,headers,stamp=snapshot
    st.caption("Snapshot "+stamp+" | Credits remaining: "+str(headers.get("x-requests-remaining") or "unknown"))
    if any(str(headers.get(k)).lower() not in ("none","false","0","") for k in ("x-result-has-more","x-result-truncated","x-result-degraded")):
        st.warning("Partial or degraded board; additional offers may exist.")
    items=[r for r in rows if isinstance(r,dict) and norm(r.get("home_team"))==norm(selected["home"]) and norm(r.get("away_team"))==norm(selected["away"])]
    if not items:
        st.info("No verified fixture-linked offers returned.")
        return
    st.info("NO QUALIFIED LOCKS — player history, availability and price value have not yet been joined and validated.")
    st.caption("Browse actual offers below; these are not ranked picks.")
    with st.expander("Browse player offers", expanded=False):
        markets=sorted({str(r.get("market_key") or "Unknown") for r in items})
        filters=st.columns(3)
        market=filters[0].selectbox("Stat category",["All"]+markets,format_func=lambda x:x.replace("player_","").replace("_"," ").title(),key="parlay_market_"+sport)
        sources=sorted({str(r.get("bookmaker") or "Unknown") for r in items})
        source=filters[1].selectbox("Platform",["All"]+sources,key="parlay_source_"+sport)
        search=filters[2].text_input("Find player",key="parlay_player_"+sport).strip().casefold()
        shown=[]
        for r in items:
            player=str(r.get("player") or r.get("player_name") or "Unknown")
            if market!="All" and r.get("market_key")!=market: continue
            if source!="All" and r.get("bookmaker")!=source: continue
            if search and search not in player.casefold(): continue
            shown.append({"Player":player,"Stat":r.get("market") or r.get("market_key"),"Period":r.get("period") or "UNKNOWN","Line":r.get("line"),"Over (API)":r.get("over_price"),"Under (API)":r.get("under_price"),"Platform":r.get("bookmaker"),"Updated UTC":r.get("last_update")})
        st.caption("DFS API prices may be normalized, not actual slip payouts. Verify on the platform. No model probabilities or locked recommendations yet.")
        if st.checkbox("Show entire filtered board",key="parlay_full_"+sport):
            st.dataframe(shown,hide_index=True,use_container_width=True)
        if shown:
            names=sorted({r["Player"] for r in shown if r["Player"]!="Unknown"})
            st.caption(f"{len(names)} distinct players • {len(shown)} offers")
            if names:
                player=st.selectbox("Compare one player",names,key="parlay_compare_"+sport)
                st.dataframe([r for r in shown if r["Player"]==player],hide_index=True,use_container_width=True)

def norm(value):
    return " ".join(str(value or "").casefold().split())

def local_day(value):
    try:
        return str(datetime.fromisoformat(value.replace("Z","+00:00")).astimezone(ZoneInfo("America/Chicago")).date())
    except Exception:
        return ""

@st.cache_data(ttl=900,show_spinner=False)
def event_list(sport,day,_key):
    r=requests.get("https://parlay-api.com/v1/sports/"+SPORTS[sport]+"/events",headers={"X-API-Key":_key},timeout=20)
    r.raise_for_status()
    data=r.json()
    if not isinstance(data,list):
        raise ValueError("Unexpected events response")
    return data

@st.cache_data(ttl=900,show_spinner=False)
def day_schedule(sport,day):
    league={"NFL":"football/nfl","NBA":"basketball/nba"}[sport]
    r=requests.get("https://site.api.espn.com/apis/site/v2/sports/"+league+"/scoreboard",params={"dates":day.replace("-",""),"limit":100},timeout=20)
    r.raise_for_status()
    out=[]
    for e in r.json().get("events",[]):
        if local_day(e.get("date"))!=day: continue
        c=e["competitions"][0]
        teams={x["homeAway"]:x["team"]["displayName"] for x in c["competitors"]}
        logos={x["homeAway"]:x["team"].get("logo","") for x in c["competitors"]}
        networks=sorted({n for b in c.get("broadcasts",[]) for n in b.get("names",[]) if n})
        dt=datetime.fromisoformat(e["date"].replace("Z","+00:00")).astimezone(ZoneInfo("America/Chicago"))
        out.append({"id":e["id"],"home":teams["home"],"away":teams["away"],"time":dt.strftime("%I:%M %p CT"),"tv":", ".join(networks) or "Not listed","status":e.get("status",{}).get("type",{}).get("description","Unknown"),"sort":dt.isoformat(),"home_logo":logos.get("home"),"away_logo":logos.get("away")})
    return sorted(out,key=lambda g:g["sort"])

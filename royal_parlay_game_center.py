"""Read-only game-scoped prop browser. No journal or orders."""
import os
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
def board(sport, _key):
    r = requests.get("https://parlay-api.com/v1/sports/"+SPORTS[sport]+"/props",
        headers={"X-API-Key":_key}, params={"bookmakers":BOOKS,"limit":5000}, timeout=25)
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
    if st.button("Load / refresh "+sport+" board (3 credits if not cached)",key="parlay_load"):
        try:
            st.session_state["parlay_board_"+sport]=board(sport,key())
        except Exception:
            st.error("Provider request failed. Check key, quota or service status.")
    snapshot=st.session_state.get("parlay_board_"+sport)
    if not snapshot:
        st.caption("Load the board to begin.")
        return
    rows,headers,stamp=snapshot
    st.caption("Snapshot "+stamp+" | Credits remaining: "+str(headers.get("x-requests-remaining") or "unknown"))
    if any(str(headers.get(k)).lower() not in ("none","false","0","") for k in ("x-result-has-more","x-result-truncated","x-result-degraded")):
        st.warning("Partial or degraded board; additional offers may exist.")
    games={}
    unmatched=0
    for r in rows:
        if not isinstance(r,dict): continue
        home,away=r.get("home_team"),r.get("away_team")
        event=r.get("canonical_event_id") or r.get("event_id")
        if not home or not away or not event:
            unmatched+=1
            continue
        ident=(str(event),str(home),str(away))
        games.setdefault(ident,[]).append(r)
    if unmatched:
        st.caption(f"{unmatched} rows excluded because fixture identity was not verified.")
    if not games:
        st.info("No verified fixture-linked props in this snapshot.")
        return
    game=st.selectbox("Select game",list(games),format_func=lambda g:g[2]+" @ "+g[1],key="parlay_game_"+sport)
    items=games[game]
    st.markdown("**"+game[2]+" @ "+game[1]+"**")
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

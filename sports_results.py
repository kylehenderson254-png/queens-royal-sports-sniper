"""Read-only grading and report helpers. A forecast alone never implies a stake."""
import csv
import io
import math
import re
from decimal import Decimal, DecimalException, ROUND_HALF_UP


def interruption(game):
    detail=str(game.get("detail","")).lower()
    if "postpon" in detail or "suspend" in detail or detail.strip()=="ppd":
        return "POSTPONED"
    if "cancel" in detail or "abandon" in detail or "void" in detail:
        return "VOID" if game.get("completed") is True and game.get("state")=="post" else "VOID REVIEW"
    if "forfeit" in detail:
        return "FINAL / NEEDS REVIEW"


def grade_new(r,g):
    if not g or set(g.get("teams",[]))!={r["home"],r["away"]}:
        return None
    if str(g.get("event_id"))!=str(r.get("event_id")) or not g.get("event_id"):
        return None
    if g.get("home") and g["home"]!=r["home"]:
        return None
    if g.get("completed") is not True or g.get("state")!="post":
        return None
    hold=interruption(g)
    if hold:
        return "VOID" if hold=="VOID" else None
    def score(v):
        if isinstance(v,dict):
            v=v.get("value")
        if isinstance(v,bool):
            raise ValueError
        value=float(v)
        if not math.isfinite(value):
            raise ValueError
        return value
    try:
        h,a=[score(g["scores"][r[k]]) for k in ("home","away")]
        if min(h,a)<0:
            return None
        expected = r["home"] if h>a else r["away"] if a>h else None
        if g.get("winner") and g["winner"] != expected:
            return None
        kind,selection=r["kind"],r["selection"]
        if kind in ("WINNER","SPREAD"):
            if selection not in (r["home"],r["away"]):
                return None
            if kind=="WINNER":
                if h==a:
                    return "PUSH" if not g.get("winner") else None
                if g.get("winner")!=(r["home"] if h>a else r["away"]):
                    return None
                return "WIN" if selection==g["winner"] else "LOSS"
            # Stored line always describes the home side.
            edge=(h-a+score(r["line"]))*(1 if selection==r["home"] else -1)
        elif kind=="TOTAL" and selection in ("OVER","UNDER"):
            edge=(h+a-score(r["line"]))*(1 if selection=="OVER" else -1)
        else:
            return None
        return "PUSH" if abs(edge)<1e-8 else "WIN" if edge>0 else "LOSS"
    except (KeyError,TypeError,ValueError,OverflowError):
        return None


def key(r):
    return f"{r['sport']}:{r['event_id']}:{r['phase']}:{r['kind']}"


def settle(rows,source):
    grades={key(r):r["result"] for r in rows}
    seen=set()
    for record in csv.DictReader(source,strict=True):
        ticket=record["ticket"]
        legs=record["legs"].split("|")
        stake=Decimal(record["stake"])
        odds=Decimal(record["decimal_odds"])
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}",ticket) or ticket in seen
                or len(set(legs))!=len(legs) or not stake.is_finite() or not odds.is_finite()
                or not 0<stake<=1000000 or stake.as_tuple().exponent < -2 or not 1<odds<=1000000):
            raise ValueError
        seen.add(ticket)
        results={grades[k] for k in legs}
        payout=None
        status="PENDING"
        if results<={"WIN","LOSS","PUSH","VOID"}:
            if "LOSS" in results:
                status,payout="LOSS",Decimal(0)
            elif results=={"WIN"}:
                status,payout="WIN",(stake*odds).quantize(Decimal(".01"),rounding=ROUND_HALF_UP)
            elif "WIN" in results:
                status="REPRICE REQUIRED"
            else:
                status,payout="VOID" if results=={"VOID"} else "PUSH",stake
        yield dict(ticket=ticket,category="Straight" if len(legs)==1 else "Parlay",
                   legs=record["legs"],stake=stake,decimal_odds=odds,status=status,
                   returned=payout,net=payout-stake if payout is not None else None)


def export(rows):
    buf=io.StringIO()
    w=csv.writer(buf)
    w.writerow(rows[0].keys())
    for row in rows:
        w.writerow(["'"+s if isinstance(s,str) and s.lstrip().startswith(("=","+","-","@")) else s for s in row.values()])
    return buf.getvalue()


def panel(st,rows):
    with st.expander("Paper tickets · stakes and returns"):
        st.caption("Use saved leg IDs and the actual quoted decimal odds for the entire ticket. Separate parlay legs with |. No implied stakes. Partially voided winners require repricing. Gross returns include stake.")
        picks=[dict(leg=key(r),selection=r['selection'],start=r['start'],line=r.get('line'),result=r['result']) for r in rows]
        st.download_button("Download leg IDs and grades",export(picks),"sports-legs.csv","text/csv")
        st.code("ticket,legs,stake,decimal_odds")
        source=st.file_uploader("Paper tickets CSV · processed for this session",type="csv")
        if source is None:
            return
        try:
            if source.size>1000000:
                raise ValueError
            results=list(settle(rows,io.StringIO(source.getvalue().decode("utf-8-sig"))))
            if not results:
                raise ValueError
        except (csv.Error,KeyError,ValueError,DecimalException,TypeError,AttributeError):
            st.warning("Check unique ticket IDs, leg IDs, odds and stakes. Maximum 1 MB.")
            return
        for category in ("Straight","Parlay"):
            subset=[r for r in results if r["category"]==category]
            graded=[r for r in subset if r["net"] is not None]
            net=sum(r["net"] for r in graded)
            st.caption(f"{category} · {len(graded)}/{len(subset)} settled · net USD {net:.2f}" if graded else f"{category} · no settled tickets")
        st.dataframe(results,hide_index=True)
        st.download_button("Save paper ticket history CSV",export(results),"sports-paper.csv","text/csv")


def historical_final(pick, fetch, decode):
    """Accept one exact ESPN college football event only after normal grading checks."""
    event = str(pick.get("event_id",""))
    if pick.get("sport")!="NCAAF" or not re.fullmatch(r"[0-9]{6,12}",event):
        return None
    try:
        header = fetch(event)["header"]
        if str(header["id"])!=event or len(header["competitions"])!=1:
            return None
        game = decode(header,"NCAAF")
        if game and grade_new(pick,game):
            return game
    except (KeyError,IndexError,ValueError,TypeError,AttributeError,OSError):
        return None

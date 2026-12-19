from sports_results import grade_new,interruption,settle
from io import StringIO
import pytest
r=dict(sport="NFL",home="A",away="B",selection="B",event_id="1",phase="PREGAME",kind="WINNER")
g=dict(teams=["A","B"],home="A",event_id="1",scores={"A":21,"B":18},winner="A",state="post",completed=True)

def test_grade():
    assert grade_new(r,g)=="LOSS"
    assert grade_new(dict(r,selection="A"),g)=="WIN"
    assert grade_new(dict(r,kind="SPREAD",line=-3),g)=="PUSH"
    assert grade_new(dict(r,kind="SPREAD",line=-3.5),g)=="WIN"
    assert grade_new(dict(r,kind="TOTAL",line=39,selection="OVER"),g)=="PUSH"
    assert grade_new(r,dict(g,detail="Canceled"))=="VOID"
    assert interruption(dict(g,detail="PPD"))=="POSTPONED"

@pytest.mark.parametrize("changes",[dict(completed=False),dict(detail="postponed"),dict(winner="B"),dict(scores={"A":"nan","B":3}),dict(event_id="2"),dict(home="B")])
def test_hold(changes):
    assert grade_new(r,dict(g,**changes)) is None

def test_paper():
    rows=[dict(r,result="WIN"),dict(r,event_id="2",result="PUSH")]
    header="ticket,legs,stake,decimal_odds\n"
    one="a,NFL:1:PREGAME:WINNER,10,2.1\n"
    two="b,NFL:1:PREGAME:WINNER|NFL:2:PREGAME:WINNER,5,4\n"
    records=list(settle(rows,StringIO(header+one+two)))
    assert records[0]["net"]==11 and records[1]["net"] is None
    assert records[1]["status"]=="REPRICE REQUIRED"
    with pytest.raises(ValueError):
        list(settle(rows,StringIO(header+one+one)))
    rows[1]["result"]="WIN"
    assert next(settle(rows,StringIO(header+two)))["net"]==15

@pytest.mark.parametrize("pick",[dict(r,kind="SPREAD",line=-3),dict(r,kind="TOTAL",line=39,selection="OVER")])
def test_conflicting_final(pick):
    assert grade_new(pick,dict(g,winner="B")) is None
    assert grade_new(pick,dict(g,scores={"A":21,"B":21})) is None
    assert grade_new(pick,dict(g,winner=None))=="PUSH"

def test_college_summary():
    from sports_results import historical_final
    p=dict(r,sport="NCAAF",event_id="123456789")
    game=dict(g,event_id=p["event_id"])
    read=lambda event:dict(header=dict(id=event,competitions=[{}]))
    for bad in (dict(game,event_id="different"),dict(game,winner="B"),dict(game,completed=False)):
        assert historical_final(p,read,lambda *_:bad) is None
    assert historical_final(p,read,lambda *_:game)==game
    assert historical_final(p,lambda _:{"header":{}},lambda *_:game) is None

def test_ticket_history():
    rows=[dict(r,result="VOID"),dict(r,event_id="2",result="LOSS")]
    s="ticket,legs,stake,decimal_odds\na,NFL:1:PREGAME:WINNER,7.55,2.5\nb,NFL:2:PREGAME:WINNER,12,1.9\n"
    assert [x["net"] for x in settle(rows,StringIO(s))]==[0,-12]
    rows[1]["result"]="PENDING"
    assert list(settle(rows,StringIO(s)))[1]["net"] is None

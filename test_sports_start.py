from unittest.mock import Mock
from sports_start import collect_loop

def test_retry_and_resume():
    stop=Mock()
    stop.is_set.side_effect=[False,False,False,True]
    collect=Mock(side_effect=[TimeoutError(),(0,{},0,0,0,[],False),(0,{},0,0,0,[],True)])
    collect_loop(collect,lambda:"private",stop)
    assert [x.args[0] for x in stop.wait.call_args_list]==[60,120,900]
    assert all(x.args==("private","") for x in collect.call_args_list)

def test_disabled():
    stop=Mock()
    stop.is_set.return_value=False
    collect=Mock()
    collect_loop(collect,lambda:"",stop)
    collect.assert_not_called()

def test_single_result_per_committed_event():
    import paper_alerts as alerts
    from unittest.mock import patch
    event=dict(sport="NBA",kind="WINNER",start="2026-12-23T01:00Z",selection="Test")
    with patch.object(alerts.pool,"submit") as submit:
        alerts.sports("https://discord.com/api/webhooks/123/mock",[(event,"WIN")]*2)
        submit.assert_called_once()
        assert submit.call_args.args[-1].count("🟢")==1

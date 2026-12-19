from unittest.mock import patch
import unittest
import paper_alerts as alerts

class Delivery(unittest.TestCase):
    def test_allowlist(self):
        with patch.object(alerts.pool,"submit") as send:
            alerts.queue("https://other.example","Sports",["x"])
            alerts.queue(None,"Sports",["x"])
            send.assert_not_called()
            alerts.queue("https://discord.com/api/webhooks/123/mock","Sports",["x","x"])
            send.assert_called_once()
            assert "paper" not in send.call_args.args[-1].lower()
            assert send.call_args.args[-1].count("\nx")==1

    def test_rate(self):
        with patch.object(alerts.http.client,"HTTPSConnection") as conn,patch.object(alerts.time,"sleep"):
            from unittest.mock import Mock
            conn.return_value.getresponse.side_effect=[Mock(status=429,getheader=lambda *_:"1"),Mock(status=204)]
            assert alerts.deliver("/test","sample")
            assert conn.return_value.request.call_count==2
            assert '"parse": []' in conn.return_value.request.call_args.args[2]

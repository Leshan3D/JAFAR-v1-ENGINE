import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from flask import Flask
import analyst
import analyst_prices as prices
import analyst_web as web
from research_terminal import save


class EventResearchTests(TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        app = Flask(__name__)
        app.register_blueprint(analyst.routes(self.data))
        self.client = app.test_client()

    def ask(self, question, **body):
        response = self.client.post("/api/analyst", json={"question":question, **body})
        return [json.loads(line) for line in response.text.splitlines()]

    def test_research_then_followup(self):
        refs = [{"title":"Fed release","url":"https://www.federalreserve.gov/","kind":"official page excerpt","text":"2:00 EDT"}]
        window = {"event":"2023-07-26","rows":[{"symbol":"DGS2","change":6,"change_unit":"bp"}]}
        replies = [["WE","B fomc July 26 2023"],["READ https://www.federalreserve.gov/"],
                   ["WI","NDOW 2023-07-26 DGS2"],["Measured six basis points [S2]."],["The release was at 2:00 EDT [S2]."]]
        with patch.object(analyst,"provider_chunks",side_effect=replies) as model, patch.object(
                web,"search",return_value=[dict(refs[0],kind="search excerpt")]), patch.object(
                web,"official_page", return_value=refs), patch.object(prices,"window",return_value=window):
            first = self.ask("How did yields react?")
            self.assertEqual([e["delta"] for e in first if "delta" in e],["Measured six basis points [S2]."])
            self.assertEqual(first[-1]["windows"],[window])
            self.assertEqual([r["id"] for r in first[-1]["references"]],["S1","S2"])
            self.assertNotIn("text",first[-1]["references"][1])
            next_turn = self.ask("At what time?",session=first[0]["session"])
        self.assertEqual(next_turn[-1]["references"][0]["id"],"S2")
        self.assertIn("2:00 EDT",model.call_args.args[1][1]["content"])

    def test_unavailable_search_can_explain_gap(self):
        with patch.object(analyst,"provider_chunks",side_effect=[["WEB Iran statement"],["I could not verify it."]]) as model, patch.object(
                web,"search",side_effect=web.requests.Timeout):
            result = self.ask("What was announced?")
        self.assertIn("Source unavailable",model.call_args.args[1][1]["content"])
        self.assertTrue(result[-1]["done"])

    def test_snapshot_window_omits_overlapping_and_unfinished_bars(self):
        bars = [{"timestamps":f"2023-07-26T{hour}:00:00+00:00","close":value}
                for hour, value in [(16,99),(17,100),(18,90),(19,101)]]
        path = self.data/"snapshot_BTCUSDT.json"
        save(path,{"candle_interval":"1h","price_data":bars,"snapshot_time":"2023-07-26T20:01:00Z"})
        event = datetime(2023,7,26,18,10,tzinfo=timezone.utc)
        row = prices.snapshot_window(self.data,"BTCUSDT",event)
        self.assertEqual((row["before"],row["after"],row["change"]), (100,101,1))
        save(path,{"candle_interval":"1h","price_data":bars,"snapshot_time":"2023-07-26T19:30:00Z"})
        self.assertIsNone(prices.snapshot_window(self.data,"BTCUSDT",event))

    def test_daily_yields_and_missing_symbols(self):
        from datetime import date
        days = [date(2023,7,i) for i in (25,26,27)]
        points = [(d,d,v) for d,v in zip(days,[4.85,4.82,4.91])]
        row = prices.compare(points,days[1],"FRED","yield %","1d")
        self.assertEqual((row["change"],row["event_date_close"],row["change_unit"]), (6,4.82,"bp"))
        self.assertIsNone(prices.compare(points[:2],days[1],"FRED","yield %","1d"))
        with self.assertRaises(ValueError):
            prices.window(self.data,"2023-07-26T12:00:00",["SP500"])
        with self.assertRaises(ValueError):
            prices.window(self.data,"2023-07-26",["../secret"])

    def test_official_pages_constrain_redirects(self):
        from unittest.mock import MagicMock
        response=MagicMock()
        response.__enter__.return_value=response
        response.is_redirect=True
        response.headers={"Location":"https://example.org/private"}
        with patch.object(web.requests,"get",return_value=response) as get:
            with self.assertRaises(ValueError): web.official_page("https://www.federalreserve.gov/example")
            self.assertEqual(get.call_count,1)

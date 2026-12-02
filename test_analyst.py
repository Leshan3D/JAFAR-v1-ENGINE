import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from flask import Flask
import analyst
from research_terminal import save, root_dir


class AnalystTests(TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.app = Flask(__name__)
        self.app.register_blueprint(analyst.routes(self.data))
        self.client = self.app.test_client()
        save(self.data/"signals.json",[{"asset":"BTCUSDT","action":"HOLD","composite_score":2.9}])

    def ask(self,question,**fields):
        r=self.client.post("/api/analyst",json=dict(question=question,**fields))
        self.assertEqual(r.status_code,200)
        return [json.loads(s) for s in r.text.splitlines()]

    def test_followup_pins_evidence(self):
        with patch.object(analyst,"provider_chunks",return_value=["BTC ","is HOLD."]) as model:
            first=self.ask("Explain")
            save(self.data/"signals.json",[])
            second=self.ask("Why?",session=first[0]["session"])
        self.assertEqual(first[-1]["source"],second[-1]["source"])
        self.assertIn("BTCUSDT",model.call_args.args[1][1]["content"])
        self.assertIn("BTC is HOLD.",[m["content"] for m in model.call_args.args[1]])

    def test_scan_answers_after_completion(self):
        def scan(data,symbols):
            self.assertEqual(symbols,["BTCUSDT","GC=F"])
            path=root_dir(data)/"fixture"
            path.mkdir(parents=True)
            save(path/"job.json",{"status":"complete"})
            save(path/"report.json",{"as_of":"2030-01-01","tables":[],"assets":[],"caveats":[]})
            return {"assets":symbols,"id":"fixture"}
        with patch.object(analyst,"provider_chunks",side_effect=[["RUN BTCUSDT,GC=F"],["Scan complete."]]), patch.object(analyst,"start",side_effect=scan):
            events=self.ask("Scan bitcoin and gold")
        self.assertEqual(events[-1]["source"]["id"],"fixture")
        self.assertEqual(sum(e.get("run")=="fixture" for e in events),1)

    def test_custom_cli(self):
        import sys
        cmd=[sys.executable,"-c","import json,sys; print(json.load(sys.stdin)[-1]['content'])"]
        with patch.dict(os.environ,{"JAFAR_CHAT_AGENT_ARGV":json.dumps(cmd)}):
            self.assertIn("Hello",self.ask("Hello",provider="agent")[1]["delta"])

    def test_api_stream(self):
        from unittest.mock import MagicMock
        response=MagicMock()
        response.__enter__.return_value=response
        response.iter_lines.return_value=[b'data: {"choices":[{"delta":{"content":"Hello"}}]}',b'data: [DONE]']
        with patch.object(analyst.requests,"post",return_value=response) as post:
            self.assertEqual(self.ask("Query",provider="api",key="sample")[1]["delta"],"Hello")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"],"Bearer sample")

    def test_remote_denied(self):
        r=self.client.post("/api/analyst",json={"question":"hi"},headers={"Origin":"https://other.example"})
        self.assertEqual(r.status_code,403)

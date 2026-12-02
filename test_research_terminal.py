from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from datetime import datetime, timezone

from flask import Flask
import research_terminal as terminal
from research_report import build_report, markdown


class ReportTests(TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.data = Path(self.temp)
        self.app = Flask(__name__)
        self.app.register_blueprint(terminal.routes(self.temp))
        self.client = self.app.test_client()
        now = datetime.now(timezone.utc).isoformat()
        self.sig = dict(asset="BTCUSDT",action="HOLD",composite_score=-7.4,data_as_of=now,
                        factors=[dict(factor="news",weight=.25,score=-10),dict(factor="macro",weight=.05,score=5.6)])

    def test_report(self):
        report = build_report([self.sig])
        self.assertEqual(report["assets"][0]["tables"][0]["rows"][0][-1],"-8.3")
        self.assertIn("below -8",report["tables"][1]["rows"][0][-1])
        self.assertIn("| Contribution |",markdown(report))

    def test_web(self):
        terminal.save(self.data/"signals.json",[self.sig])
        self.assertIn(b'data-asset="BTCUSDT"',self.client.get("/research/report").data)
        r=self.client.get("/research/report?format=md")
        self.assertEqual(r.mimetype,"text/markdown")
        self.assertIn(b"HOLD / watch-list",r.data)
        self.assertEqual(self.client.post("/api/research",json={"assets":["TYPO"]}).status_code,400)
        self.assertEqual(self.client.post("/api/research",json={"assets":[]},headers={"Origin":"https://elsewhere.example"}).status_code,403)

    def test_isolated_run_and_error_recovery(self):
        terminal.save(self.data/"signals.json",[self.sig])
        with patch.object(terminal.subprocess,"Popen"):
            result=self.client.post("/api/research",json={"assets":["BTCUSDT"]})
            self.assertEqual(result.status_code,202)
        directory=self.data/"research_runs"/result.json["id"]
        def fake(command,**kw):
            self.assertEqual(kw["env"]["TRADING_MODE"],"off")
            self.assertEqual(kw["env"]["JAFAR_ONLY"],"BTCUSDT")
            self.assertEqual(kw["cwd"],directory)
            terminal.save(directory/"signals.json",[dict(self.sig,composite_score=2.9)])
        with patch.object(terminal.subprocess,"run",side_effect=fake):
            terminal.worker(directory)
        self.assertEqual(self.client.get("/api/research").json["status"],"complete")
        self.assertEqual(terminal.read(self.data/"signals.json")[0]["composite_score"],-7.4)
        self.assertIn(b"2.9",self.client.get("/research/report?format=md").data)
        with patch.object(terminal.subprocess,"Popen"):
            second=terminal.start(self.data,["GC=F"])
        directory=self.data/"research_runs"/second["id"]
        with patch.object(terminal.subprocess,"run",side_effect=OSError("fixture failure")):
            terminal.worker(directory)
        self.assertEqual(terminal.status(self.data)["status"],"failed")
        self.assertIn(b"2.9",self.client.get("/research/report?format=md").data)

    def test_sizing_export(self):
        signal = dict(self.sig,action="BUY",levels={"entry":100,"stop_loss":95,"bias":"LONG"})
        terminal.save(self.data/"signals.json",[signal])
        export = self.client.get("/research/report?format=md&equity=5000&leverage=10").text
        self.assertIn("| 1% equity risk | 10.00000 | 1,000.00 | 100.00 | 50.00 |",export)
        self.assertNotIn("Illustrative sizing",self.client.get("/research/report?format=md").text)

    def test_concurrent(self):
        root=terminal.root_dir(self.data)
        root.mkdir()
        with (root/"active.lock").open("a") as lock:
            terminal.fcntl.flock(lock,terminal.fcntl.LOCK_EX)
            self.assertEqual(self.client.post("/api/research",json={"assets":[]}).status_code,409)

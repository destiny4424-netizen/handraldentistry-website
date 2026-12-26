"""Moving the clinic app's old lab cases into Handral Lab, on a real server (own process, scratch databases)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

SERVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")
PORT = 3268


class LabMove(unittest.TestCase):
    def start(self):
        env = dict(os.environ, CLINIC_DB=os.path.join(self.tmp, "clinic.db"), CLINIC_PORT=str(PORT), CLINIC_ADMIN_PASSWORD="doctor-pw")
        env.pop("CLINIC_LAB_DB", None)
        self.proc = subprocess.Popen([sys.executable, SERVER], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                return urllib.request.urlopen("http://127.0.0.1:%d/healthz" % PORT, timeout=2).read()
            except OSError:
                time.sleep(0.05)
        self.fail("server did not start")

    def stop(self):
        self.proc.terminate()
        self.proc.wait()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.start()
        self.addCleanup(self.stop)
        self.tok = None
        self.tok = self.call("/api/login", {"username": "doctor", "password": "doctor-pw"})["token"]

    def call(self, path, body=None):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), json.dumps(body).encode() if body is not None else None,
                                   {"Authorization": "Bearer %s" % self.tok, "Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(r, timeout=5).read())

    def save(self, where, *recs):
        self.call(where, {"changes": [{"col": c, "id": i, "data": d, "deleted": d is None} for c, i, d in recs]})

    def lab(self, col):
        return {d["id"]: d["data"] for d in self.call("/api/lab/changes?since=0")["docs"] if d["col"] == col and not d["deleted"]}

    def test_move(self):
        self.save("/api/lab/save", ("labs", "L", {"name": "demo lab", "phone": ""}), ("patients", "q2", {"name": "Two", "phone": "+91 90000 00002"}),
                  ("cases", "typed", {"patientId": "q2", "caseNo": "IS-2", "status": "sent"}))
        case = {"patient": "One", "patientId": "p1", "work": "Crown", "lab": "Demo Lab", "labPhone": "9000000009", "caseNo": "IS-1",
                "status": "received", "log": [{"s": "sent", "d": "2026-12-01"}]}
        self.save("/api/save", ("patients", "p1", {"name": "One", "phone": "9000000001", "clinic": "vidyagiri", "medical": "private"}),
                  ("patients", "p2", {"name": "two", "phone": "9000000002"}), ("patients", "p3", {"name": "No lab work"}),
                  ("appointments", "a0", {"patientId": "p1", "date": "2020-01-01", "treatment": "Fitting: Crown", "status": "booked"}),
                  ("appointments", "a1", {"patientId": "p1", "date": "2099-01-02", "time": "10:30", "treatment": "Fitting: Crown", "status": "booked"}),
                  ("labcases", "c1", case), ("labcases", "c2", dict(case, patientId="p2", patient="two", caseNo="IS-2")),
                  ("labcases", "c3", dict(case, patientId="gone", patient="Deleted Patient", caseNo="", lab="Other Lab")))
        cases, pats, labs = self.lab("cases"), self.lab("patients"), self.lab("labs")
        self.assertEqual(set(cases), {"typed", "c1", "c3"})      # c2 was already typed in
        self.assertEqual((cases["c1"]["fitDate"], cases["c1"]["fitTime"], cases["c1"]["status"], cases["c1"]["log"]), ("2099-01-02", "10:30", "received", case["log"]))
        self.assertEqual(set(pats), {"p1", "q2", "gone"})
        self.assertEqual((pats["p1"]["phone"], pats["p1"]["clinic"]), ("9000000001", "vidyagiri"))
        self.assertNotIn("medical", pats["p1"])
        self.assertEqual(sorted(l["name"] for l in labs.values()), ["Other Lab", "demo lab"])
        self.assertEqual((cases["c1"]["labId"], labs["L"]["phone"]), ("L", "9000000009"))

        # Running again changes nothing; work done in Handral Lab is never overwritten or brought back
        self.save("/api/save", ("appointments", "a1", None))
        rev = self.call("/api/lab/changes?since=0")["rev"]
        self.stop()
        self.start()
        self.assertEqual(self.call("/api/lab/changes?since=0")["rev"], rev)
        self.save("/api/lab/save", ("cases", "c1", dict(cases["c1"], status="fitted")), ("cases", "c3", None))
        self.save("/api/save", ("labcases", "c1", dict(case, status="sent")), ("labcases", "c4", dict(case, caseNo="IS-4")))
        cases = self.lab("cases")
        self.assertEqual((cases["c1"]["status"], "c3" in cases, "c4" in cases), ("fitted", False, True))
        self.assertEqual(sum(d["col"] == "labcases" for d in self.call("/api/changes?since=0")["docs"]), 4)   # clinic copies kept


if __name__ == "__main__":
    unittest.main()

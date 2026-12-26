"""Integration acceptance tests; uses a temporary SQLite database only."""
import csv
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import app as mod
from seed_demo import main as seed

ROOT = Path(__file__).resolve().parents[1]

class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db = mod.DB_PATH
        mod.DB_PATH = str(Path(self.temp.name) / "test.db")
        mod.app.config.update(TESTING=True)
        seed()
        self.client = mod.app.test_client()
        self.assertEqual(self.client.get("/").status_code, 200)
        with self.client.session_transaction() as state:
            self.token = state["csrf_token"]

    def tearDown(self):
        mod.pending_field_errors.clear()
        mod.DB_PATH = self.old_db
        self.temp.cleanup()

    def counts(self):
        with mod.connect() as db:
            return tuple(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                         for table in ("products", "sales"))

    def post(self, url, fields):
        return self.client.post(url, data={"csrf_token": self.token, **fields},
                                follow_redirects=True)

    def upload(self, name):
        return self.post("/import", {"file": (io.BytesIO((ROOT / "control_csv" / name).read_bytes()), name)})

    def daily(self, day):
        return mod.get_analysis(day, day)

    def test_seed_idempotent(self):
        self.assertEqual(self.counts(), (15, 42))
        seed()
        self.assertEqual(self.counts(), (15, 42))
        rows, total, _ = mod.get_analysis()
        self.assertEqual(total, 6800000)
        self.assertEqual(rows[-1]["sku"], "SKU-015")

    def test_control_80_15_5(self):
        self.assertEqual(self.upload("test_80_15_5.csv").status_code, 200)
        rows, total, _ = self.daily("2026-04-01")
        positive = [r for r in rows if r["revenue_cents"]]
        self.assertEqual(total, 10000)
        self.assertEqual([r["group"] for r in positive], ["A", "B", "C"])
        self.assertEqual([r["cumulative"] for r in positive], ["80,00", "95,00", "100,00"])
        self.assertIn("3 записей продаж", self.client.get("/?start=2026-04-01&end=2026-04-01").get_data(as_text=True))

    def test_control_70_20_10(self):
        self.assertEqual(self.upload("test_70_20_10.csv").status_code, 200)
        rows, total, _ = self.daily("2026-04-02")
        self.assertEqual(total, 10000)
        self.assertEqual([r["group"] for r in rows if r["revenue_cents"]], ["A", "A", "B"])

    def test_control_zero(self):
        self.assertEqual(self.upload("test_zero.csv").status_code, 200)
        rows, total, _ = self.daily("2026-04-03")
        self.assertEqual((rows, total), ([], 0))
        page = self.client.get("/?start=2026-04-03&end=2026-04-03").get_data(as_text=True)
        self.assertIn("Нет базы для анализа", page)
        self.assertIn("1 записей продаж", page)

    def test_invalid_csv_does_not_change_data(self):
        before = self.counts()
        page = self.upload("test_invalid.csv").get_data(as_text=True)
        self.assertIn("Строка 2", page)
        self.assertIn("field-error", page)
        self.assertEqual(self.counts(), before)
        broken = b"date,sku,quantity,price\n2026-04-04,SKU-001,1,7\n2026-04-04,UNKNOWN,1,7\n2026-04-04,SKU-001,1,-1\n"
        page = self.post("/import", {"file": (io.BytesIO(broken), "mixed.csv")}).get_data(as_text=True)
        self.assertIn("Строка 3", page)
        self.assertIn("Строка 4", page)
        self.assertEqual(self.counts(), (before[0], before[1]+1))

    def test_manual_validation_and_conflict(self):
        before = self.counts()
        page = self.post("/products", {"sku": "SKU-001", "name": "Duplicate"}).get_data(as_text=True)
        self.assertIn("уже существует", page)
        sale = {"sale_date": "2026-04-05", "product_id": "1", "quantity": "1", "unit_price": "1"}
        for field, value in (("unit_price", "1e100"), ("quantity", "-1"), ("quantity", str(2**63)), ("product_id", "99999"), ("sale_date", "2026-02-31"), ("unit_price", "-1")):
            response = self.post("/sales", {**sale, field:value})
            self.assertEqual(response.status_code, 200)
            self.assertIn("field-error", response.get_data(as_text=True))
            self.assertEqual(self.counts(), before)
        self.assertEqual(self.post("/sales", sale).status_code, 200)
        self.assertEqual(self.counts(), (before[0], before[1]+1))

    def test_csrf(self):
        before=self.counts()
        for url in ("/products", "/sales", "/import"):
            response=self.client.post(url,data={})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(self.counts(),before)

    def test_filters_and_export(self):
        self.upload("test_80_15_5.csv")
        day="2026-04-01"
        response=self.client.get("/export",query_string={"start":day,"end":day})
        rows=list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(rows[1][2:6],["80,00","80,00","80,00","A"])
        self.assertEqual(rows[2][2:6],["15,00","15,00","95,00","B"])
        self.assertEqual(rows[3][2:6],["5,00","5,00","100,00","C"])
        for query in ("start=bad", "start=2026-04-02&end=2026-04-01"):
            page=self.client.get("/?"+query).get_data(as_text=True)
            self.assertIn("Уточните даты периода",page)
            self.assertEqual(self.client.get("/export?"+query).status_code,302)
        self.assertIn("Использованы 80 и 95", self.client.get("/?a=95&b=80").get_data(as_text=True))

    def test_csv_formula_and_html(self):
        self.post("/products", {"sku":"=1+1","name":"<script>alert(1)</script>"})
        with mod.connect() as db:
            pid=db.execute("SELECT id FROM products WHERE sku=?",("=1+1",)).fetchone()[0]
        self.post("/sales", {"sale_date":"2026-04-06","product_id":str(pid),"quantity":"1","unit_price":"100"})
        page=self.client.get("/?start=2026-04-06&end=2026-04-06").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)
        response=self.client.get("/export?start=2026-04-06&end=2026-04-06")
        rows=list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(rows[1][0],"'=1+1")

    def test_restart_persistence(self):
        self.upload("test_80_15_5.csv")
        env={**os.environ,"ABC_DB_PATH":mod.DB_PATH}
        code="from app import get_analysis; print(get_analysis('2026-04-01','2026-04-01')[1])"
        output=subprocess.check_output([sys.executable,"-c",code],cwd=ROOT,env=env,text=True)
        self.assertEqual(output.strip(),"10000")

if __name__ == "__main__":
    unittest.main()

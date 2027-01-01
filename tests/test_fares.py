import asyncio
from contextlib import closing
from decimal import Decimal
from pathlib import Path
import tempfile
import sqlite3
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app import main


class FareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(main, "DB_PATH", Path(self.temp.name) / "test.sqlite3")
        self.db_patch.start()

        async def initialize():
            async with main.lifespan(main.app):
                pass

        asyncio.run(initialize())

    def tearDown(self):
        self.db_patch.stop()
        self.temp.cleanup()

    def test_start_end_and_rounding(self):
        data = main.FareInput(name=" Ada ", phone="9876543210", hourly_rate=Decimal("24.00"))
        with patch.object(main.time, "time", return_value=1000):
            started = main.start_fare(data)
        self.assertEqual(started["name"], "Ada")
        with patch.object(main.time, "time", return_value=2800):
            ended = main.end_fare(started["id"])
        self.assertEqual(ended["elapsed_seconds"], 1800)
        self.assertEqual(ended["fare"], "12.00")
        with patch.object(main.time, "time", return_value=5000):
            self.assertEqual(main.end_fare(started["id"])["fare"], "12.00")
        self.assertEqual(len(main.list_fares()), 1)

    def test_invalid_input(self):
        for rate in ["0", "-1", "1.001"]:
            with self.assertRaises(ValidationError):
                main.FareInput(name="Ada", phone="9876543210", hourly_rate=rate)
        with self.assertRaises(ValidationError):
            main.FareInput(name=" ", phone="9876543210", hourly_rate="1")

    def test_phone_validation_message(self):
        for phone in ["123", "98765432101", "98765abc10"]:
            with self.assertRaises(ValidationError) as error:
                main.FareInput(name="Ada", phone=phone, hourly_rate="1")
            self.assertIn("Phone number must contain exactly 10 digits", str(error.exception))

    def test_missing_session(self):
        with self.assertRaises(HTTPException) as error:
            main.end_fare(123)
        self.assertEqual(error.exception.status_code, 404)

    def test_payment_and_balance(self):
        data = main.FareInput(name="Ada", phone="9876543210", hourly_rate="24")
        with patch.object(main.time, "time", return_value=1000):
            started = main.start_fare(data)
            with self.assertRaises(HTTPException) as error:
                main.record_payment(started["id"], main.PaymentInput(money_received="5"))
            self.assertEqual(error.exception.status_code, 409)
        with patch.object(main.time, "time", return_value=2800):
            ended = main.end_fare(started["id"])
        self.assertEqual(ended["balance"], "12.00")
        for index, (received, balance) in enumerate([("5.00", "7.00"), ("12.00", "0.00"), ("15.00", "-3.00"), ("0", "12.00")]):
            with patch.object(main.time, "time", return_value=1000):
                session = main.start_fare(main.FareInput(name="Ada", phone=f"900000000{index}", hourly_rate="24"))
            with patch.object(main.time, "time", return_value=2800):
                main.end_fare(session["id"])
            result = main.record_payment(session["id"], main.PaymentInput(money_received=received))
            self.assertEqual(result["balance"], balance)
            with self.assertRaises(HTTPException) as error:
                main.record_payment(session["id"], main.PaymentInput(money_received="1"))
            self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(main.list_fares()[0]["money_received"], "0.00")
        for received in ["-1", "1.001"]:
            with self.assertRaises(ValidationError):
                main.PaymentInput(money_received=received)

    def test_existing_database_migration(self):
        old_db = Path(self.temp.name) / "old.sqlite3"
        with closing(sqlite3.connect(old_db)) as db, db:
            db.execute("CREATE TABLE fares (id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL, hourly_cents INTEGER NOT NULL, started_at REAL NOT NULL, ended_at REAL)")
            db.execute("INSERT INTO fares VALUES (1, 'Ada', '123', 2400, 1000, 2800)")
        async def migrate():
            async with main.lifespan(main.app):
                pass
        with patch.object(main, "DB_PATH", old_db):
            asyncio.run(migrate())
            fare = main.list_fares()[0]
            self.assertEqual(fare["fare"], "12.00")
            self.assertIsNone(fare["money_received"])

    def test_balance_carries_forward_without_rewriting_history(self):
        def complete(name, phone, start, end):
            with patch.object(main.time, "time", return_value=start):
                fare = main.start_fare(main.FareInput(name=name, phone=phone, hourly_rate="60"))
            with patch.object(main.time, "time", return_value=end):
                main.end_fare(fare["id"])
            return fare["id"]

        first = complete("Ada", "9876543210", 1000, 4600)
        main.record_payment(first, main.PaymentInput(money_received="40"))
        complete("Sam", "9876543210", 5000, 8600)
        complete("Lee", "9876543211", 9000, 12600)
        fares = main.list_fares()
        self.assertEqual([f["balance"] for f in fares], ["60.00", "80.00", "20.00"])
        main.edit_duration(first, main.DurationInput(elapsed_seconds=3000))
        self.assertEqual([f["balance"] for f in main.list_fares()], ["60.00", "80.00", "10.00"])

    def test_edit_duration_recalculates_only_that_session(self):
        data = main.FareInput(name="Ada", phone="9876543210", hourly_rate="60")
        with patch.object(main.time, "time", return_value=1000):
            first = main.start_fare(data)
            with self.assertRaises(HTTPException) as error:
                main.edit_duration(first["id"], main.DurationInput(elapsed_seconds=1800))
            self.assertEqual(error.exception.status_code, 409)
        with patch.object(main.time, "time", return_value=4600):
            main.end_fare(first["id"])
        main.record_payment(first["id"], main.PaymentInput(money_received="20"))
        with patch.object(main.time, "time", return_value=5000):
            second = main.start_fare(data)
        with patch.object(main.time, "time", return_value=8600):
            main.end_fare(second["id"])
        edited = main.edit_duration(first["id"], main.DurationInput(elapsed_seconds=1800))
        self.assertEqual(edited["elapsed_seconds"], 1800)
        self.assertEqual(edited["fare"], "30.00")
        self.assertEqual(edited["balance"], "10.00")
        self.assertEqual(main.list_fares()[0]["balance"], "100.00")
        with self.assertRaises(HTTPException) as error:
            main.record_payment(first["id"], main.PaymentInput(money_received="10"))
        self.assertEqual(error.exception.status_code, 409)
        with self.assertRaises(HTTPException) as error:
            main.edit_duration(first["id"], main.DurationInput(elapsed_seconds=100))
        self.assertEqual(error.exception.status_code, 409)

    def test_balance_summary_counts_each_phone_once(self):
        self.assertEqual(main.balance_summary()["yet_to_receive"], "0.00")
        for name, phone, start, end, payment in [
            ("Ada", "9876543210", 1000, 4600, "40"),
            ("Sam", "9876543210", 5000, 8600, "10"),
            ("Lee", "9876543211", 9000, 12600, "20"),
        ]:
            with patch.object(main.time, "time", return_value=start):
                fare = main.start_fare(main.FareInput(name=name, phone=phone, hourly_rate="60"))
            with patch.object(main.time, "time", return_value=end):
                main.end_fare(fare["id"])
            main.record_payment(fare["id"], main.PaymentInput(money_received=payment))
        self.assertEqual(main.balance_summary()["yet_to_receive"], "110.00")

    def test_search_and_remarks(self):
        fare = main.start_fare(main.FareInput(name="Ada", phone="9876543210", hourly_rate="60"))
        updated = main.edit_remarks(fare["id"], main.RemarksInput(remarks="  Airport pickup  "))
        self.assertEqual(updated["remarks"], "Airport pickup")
        for query in ["ada", "43210", "airport"]:
            self.assertEqual([f["id"] for f in main.list_fares(query)], [fare["id"]])
        self.assertEqual(main.list_fares("missing"), [])
        main.edit_remarks(fare["id"], main.RemarksInput(remarks=""))
        self.assertEqual(main.list_fares("airport"), [])
        with self.assertRaises(ValidationError):
            main.RemarksInput(remarks="x" * 1001)

    def test_reset_erases_history_and_balance_including_active_sessions(self):
        data = main.FareInput(name="Ada", phone="9876543210", hourly_rate="60")
        with patch.object(main.time, "time", return_value=1000):
            first = main.start_fare(data)
        with patch.object(main.time, "time", return_value=4600):
            main.end_fare(first["id"])
        main.record_payment(first["id"], main.PaymentInput(money_received="20"))
        main.edit_remarks(first["id"], main.RemarksInput(remarks="Pickup"))
        active = main.start_fare(data)
        self.assertEqual(main.balance_summary()["yet_to_receive"], "40.00")
        self.assertEqual(main.reset_sessions(), {"deleted_sessions": 2, "yet_to_receive": "0.00"})
        self.assertEqual(main.list_fares(), [])
        self.assertEqual(main.list_fares("Pickup"), [])
        self.assertEqual(main.balance_summary()["yet_to_receive"], "0.00")
        self.assertEqual(main.reset_sessions()["deleted_sessions"], 0)
        with self.assertRaises(HTTPException) as error:
            main.end_fare(active["id"])
        self.assertEqual(error.exception.status_code, 404)
        with patch.object(main.time, "time", return_value=5000):
            new = main.start_fare(data)
            ended = main.end_fare(new["id"])
        self.assertGreater(new["id"], active["id"])
        self.assertEqual(ended["balance"], "0.00")


if __name__ == "__main__":
    unittest.main()

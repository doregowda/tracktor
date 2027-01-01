from contextlib import asynccontextmanager, contextmanager
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sqlite3
import time
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR.parent / "fares.sqlite3"
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@contextmanager
def database():
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS fares (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            hourly_cents INTEGER NOT NULL,
            started_at REAL NOT NULL,
            ended_at REAL,
            received_cents INTEGER,
            opening_balance_cents INTEGER,
            balance_cents INTEGER,
            elapsed_seconds_override INTEGER,
            payment_locked INTEGER NOT NULL DEFAULT 0,
            duration_locked INTEGER NOT NULL DEFAULT 0,
            remarks TEXT NOT NULL DEFAULT ''
        )""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(fares)")}
        if "received_cents" not in columns:
            db.execute("ALTER TABLE fares ADD COLUMN received_cents INTEGER")
        if "opening_balance_cents" not in columns:
            db.execute("ALTER TABLE fares ADD COLUMN opening_balance_cents INTEGER")
        if "balance_cents" not in columns:
            db.execute("ALTER TABLE fares ADD COLUMN balance_cents INTEGER")
        if "elapsed_seconds_override" not in columns:
            db.execute("ALTER TABLE fares ADD COLUMN elapsed_seconds_override INTEGER")
        if "payment_locked" not in columns:
            db.execute("ALTER TABLE fares ADD COLUMN payment_locked INTEGER NOT NULL DEFAULT 0")
        if "duration_locked" not in columns:
            db.execute("ALTER TABLE fares ADD COLUMN duration_locked INTEGER NOT NULL DEFAULT 0")
        if "remarks" not in columns:
            db.execute("ALTER TABLE fares ADD COLUMN remarks TEXT NOT NULL DEFAULT ''")
        # Preserve the original per-session calculation for existing records.
        for row in db.execute(
            "SELECT * FROM fares WHERE ended_at IS NOT NULL AND balance_cents IS NULL"
        ).fetchall():
            fare_cents = calculate_fare_cents(row, row["ended_at"])
            db.execute(
                "UPDATE fares SET opening_balance_cents = 0, balance_cents = ? WHERE id = ?",
                (fare_cents - (row["received_cents"] or 0), row["id"]),
            )
    yield


app = FastAPI(title="Fare Timer", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


class FareInput(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    phone: str
    hourly_rate: Annotated[Decimal, Field(gt=0, le=1000000, decimal_places=2)]

    @field_validator("name")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Must not be blank")
        return value

    @field_validator("phone")
    @classmethod
    def phone_digits(cls, value: str) -> str:
        if len(value) != 10 or not value.isascii() or not value.isdigit():
            raise ValueError("Phone number must contain exactly 10 digits")
        return value

class PaymentInput(BaseModel):
    money_received: Annotated[Decimal, Field(ge=0, le=1000000000, decimal_places=2)]


class DurationInput(BaseModel):
    elapsed_seconds: Annotated[int, Field(ge=0, le=315360000)]


class RemarksInput(BaseModel):
    remarks: Annotated[str, Field(max_length=1000)]


def elapsed_seconds_for(row: sqlite3.Row, end: float) -> float:
    if row["ended_at"] is not None and row["elapsed_seconds_override"] is not None:
        return row["elapsed_seconds_override"]
    return max(0, end - row["started_at"])


def calculate_fare_cents(row: sqlite3.Row, end: float) -> int:
    seconds = elapsed_seconds_for(row, end)
    return int((Decimal(str(seconds)) * row["hourly_cents"] / 3600).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    ))


def present_fare(row: sqlite3.Row, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    end = row["ended_at"] if row["ended_at"] is not None else now
    seconds = elapsed_seconds_for(row, end)
    cents = calculate_fare_cents(row, end)
    received = row["received_cents"]
    return {
        "id": row["id"],
        "name": row["name"],
        "phone": row["phone"],
        "hourly_rate": row["hourly_cents"] / 100,
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "elapsed_seconds": seconds,
        "fare": f"{Decimal(cents) / 100:.2f}",
        "money_received": f"{Decimal(received) / 100:.2f}" if received is not None else None,
        "balance": f"{Decimal(row['balance_cents']) / 100:.2f}" if row["balance_cents"] is not None else None,
        "payment_locked": bool(row["payment_locked"]),
        "duration_locked": bool(row["duration_locked"]),
        "remarks": row["remarks"],
    }


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    asset_versions = {
        name: (BASE_DIR / "static" / name).stat().st_mtime_ns
        for name in ("app.js", "local-sessions.js", "style.css")
    }
    return templates.TemplateResponse(
        request=request, name="index.html", context={"asset_versions": asset_versions}
    )


@app.get("/api/fares")
def list_fares(q: Annotated[str, Field(max_length=200)] = ""):
    query = q.strip()
    with database() as db:
        if query:
            rows = db.execute(
                """SELECT * FROM fares
                   WHERE instr(lower(name), lower(?)) > 0
                      OR instr(phone, ?) > 0
                      OR instr(lower(remarks), lower(?)) > 0
                   ORDER BY id DESC LIMIT 50""",
                (query, query, query),
            ).fetchall()
        else:
            rows = db.execute("SELECT * FROM fares ORDER BY id DESC LIMIT 50").fetchall()
    now = time.time()
    return [present_fare(row, now) for row in rows]


@app.get("/api/balance-summary")
def balance_summary():
    with database() as db:
        rows = db.execute(
            """SELECT phone, balance_cents FROM fares
               WHERE ended_at IS NOT NULL
               ORDER BY ended_at DESC, id DESC"""
        ).fetchall()
    latest_balances: dict[str, int] = {}
    for row in rows:
        if row["phone"] not in latest_balances:
            latest_balances[row["phone"]] = row["balance_cents"] or 0
    total = sum(latest_balances.values())
    return {"yet_to_receive": f"{Decimal(total) / 100:.2f}"}


@app.delete("/api/fares")
def reset_sessions():
    with database() as db:
        cursor = db.execute("DELETE FROM fares")
        deleted = cursor.rowcount
    return {"deleted_sessions": deleted, "yet_to_receive": "0.00"}


@app.post("/api/fares", status_code=201)
def start_fare(data: FareInput):
    with database() as db:
        cursor = db.execute(
            "INSERT INTO fares (name, phone, hourly_cents, started_at) VALUES (?, ?, ?, ?)",
            (data.name, data.phone, int(data.hourly_rate * 100), time.time()),
        )
        row = db.execute("SELECT * FROM fares WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return present_fare(row)


@app.post("/api/fares/{fare_id}/end")
def end_fare(fare_id: int):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Fare not found")
        if row["ended_at"] is None:
            previous = db.execute(
                """SELECT balance_cents FROM fares
                   WHERE phone = ? AND ended_at IS NOT NULL AND id != ?
                   ORDER BY ended_at DESC, id DESC LIMIT 1""",
                (row["phone"], fare_id),
            ).fetchone()
            opening = (previous["balance_cents"] or 0) if previous else 0
            ended = time.time()
            balance = opening + calculate_fare_cents(row, ended) - (row["received_cents"] or 0)
            db.execute(
                "UPDATE fares SET ended_at = ?, opening_balance_cents = ?, balance_cents = ? WHERE id = ?",
                (ended, opening, balance, fare_id),
            )
            row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
    return present_fare(row)


@app.put("/api/fares/{fare_id}/payment")
def record_payment(fare_id: int, data: PaymentInput):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Fare not found")
        if row["ended_at"] is None:
            raise HTTPException(status_code=409, detail="End the session before recording payment")
        if row["payment_locked"]:
            raise HTTPException(status_code=409, detail="Payment has been saved permanently")
        received = int(data.money_received * 100)
        balance = (row["opening_balance_cents"] or 0) + calculate_fare_cents(row, row["ended_at"]) - received
        db.execute("UPDATE fares SET received_cents = ?, balance_cents = ?, payment_locked = 1 WHERE id = ?",
                   (received, balance, fare_id))
        row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
    return present_fare(row)


@app.put("/api/fares/{fare_id}/duration")
def edit_duration(fare_id: int, data: DurationInput):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Fare not found")
        if row["ended_at"] is None:
            raise HTTPException(status_code=409, detail="End the session before editing its duration")
        if row["duration_locked"]:
            raise HTTPException(status_code=409, detail="Duration has been saved permanently")
        db.execute("UPDATE fares SET elapsed_seconds_override = ?, duration_locked = 1 WHERE id = ?",
                   (data.elapsed_seconds, fare_id))
        row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
        balance = (row["opening_balance_cents"] or 0) + calculate_fare_cents(row, row["ended_at"]) - (row["received_cents"] or 0)
        db.execute("UPDATE fares SET balance_cents = ? WHERE id = ?", (balance, fare_id))
        row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
    return present_fare(row)


@app.put("/api/fares/{fare_id}/remarks")
def edit_remarks(fare_id: int, data: RemarksInput):
    with database() as db:
        cursor = db.execute("UPDATE fares SET remarks = ? WHERE id = ?", (data.remarks.strip(), fare_id))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Fare not found")
        row = db.execute("SELECT * FROM fares WHERE id = ?", (fare_id,)).fetchone()
    return present_fare(row)

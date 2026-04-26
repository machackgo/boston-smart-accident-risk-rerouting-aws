"""
database.py — Database connection and prediction logging.

Connection mode is selected at startup (checked in this order):

  1. DATABASE_URL env var — direct SQLAlchemy URL for any PostgreSQL
     (AWS RDS, Supabase, Neon, etc.)

  2. USE_SQLITE_FALLBACK=true — in-memory SQLite loaded from the bundled
     data/crashes_cache.parquet file. No external database needed.
     Crash-read endpoints work fully; prediction logging silently no-ops
     (no route_predictions table exists in the SQLite).

  3. Cloud SQL Python Connector — GCP Cloud Run production path (default).
     Used when neither of the above env vars is set.

A DB failure in log_prediction() never raises to the caller — errors are
printed and swallowed so the prediction response is always returned to the user.
"""

import os
import sqlalchemy
from pathlib import Path

_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_USE_SQLITE   = os.environ.get("USE_SQLITE_FALLBACK", "false").lower() == "true"

_INSTANCE = "boston-rerouting:us-central1:boston-risk-postgres"
_DB_NAME  = "boston_risk_db"
_DB_USER  = "postgres"

_engine: sqlalchemy.engine.Engine | None = None

_PARQUET_PATH = Path(__file__).resolve().parents[1] / "data" / "crashes_cache.parquet"


def _make_sqlite_engine() -> sqlalchemy.engine.Engine:
    """Load crash data from the bundled parquet into an in-memory SQLite database."""
    import pandas as pd
    engine = sqlalchemy.create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    df = pd.read_parquet(_PARQUET_PATH)
    df.to_sql("boston_crashes", engine, index=False, if_exists="replace")
    print(f"[database] SQLite fallback: loaded {len(df):,} crash rows from parquet")
    return engine


def _get_engine() -> sqlalchemy.engine.Engine:
    global _engine
    if _engine is None:
        if _DATABASE_URL:
            _engine = sqlalchemy.create_engine(_DATABASE_URL, pool_pre_ping=True)
            print("[database] Using DATABASE_URL connection")
        elif _USE_SQLITE:
            _engine = _make_sqlite_engine()
        else:
            from google.cloud.sql.connector import Connector
            from src.secrets import get_secret

            connector = Connector()

            def _getconn():
                return connector.connect(
                    _INSTANCE,
                    "pg8000",
                    user=_DB_USER,
                    password=get_secret("cloudsql-postgres-password"),
                    db=_DB_NAME,
                )

            _engine = sqlalchemy.create_engine(
                "postgresql+pg8000://",
                creator=_getconn,
                pool_size=2,       # small pool — logging writes are infrequent
                max_overflow=0,    # never exceed pool_size connections
                pool_pre_ping=True,
            )
    return _engine


_INSERT = sqlalchemy.text("""
    INSERT INTO route_predictions (
        endpoint, origin, destination, departure_time,
        duration_minutes, distance_miles, num_alternatives,
        risk_class, confidence, prob_low, prob_medium, prob_high,
        weather_condition, temperature_f, is_precipitation, is_low_visibility,
        midpoint_lat, midpoint_lng, hour_of_day,
        recommended_route_index, safety_score, num_hotspots, num_high_hotspots,
        model_version, response_time_ms
    ) VALUES (
        :endpoint, :origin, :destination, :departure_time,
        :duration_minutes, :distance_miles, :num_alternatives,
        :risk_class, :confidence, :prob_low, :prob_medium, :prob_high,
        :weather_condition, :temperature_f, :is_precipitation, :is_low_visibility,
        :midpoint_lat, :midpoint_lng, :hour_of_day,
        :recommended_route_index, :safety_score, :num_hotspots, :num_high_hotspots,
        :model_version, :response_time_ms
    )
""")


def log_prediction(row: dict) -> None:
    """Insert one row into route_predictions. Errors are logged, never raised."""
    try:
        engine = _get_engine()
        with engine.connect() as conn:
            conn.execute(_INSERT, row)
            conn.commit()
    except Exception as exc:
        print(f"[database] log_prediction failed (non-fatal): {exc}")


# Public alias so api.py can share the same engine for crash queries.
get_engine = _get_engine

"""Exercise upgrade recovery through persisted data and a fresh application process."""

import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl
from tivelo_contracts.data import Bar, BarQuery
from tivelo_data import DataEngine
from tivelo_data.jsonl import JSONLinesProvider
from tivelo_data.providers import FixedSourceResolver, SyncRequest

START = datetime(2025, 1, 1, tzinfo=UTC)
END = datetime(2025, 2, 1, tzinfo=UTC)
STOCK = "600519.SH"


def seed(root: Path):
    from app.services import watchlist

    watchlist.add(STOCK)
    shares = root / "financials/shares/part.parquet"
    shares.parent.mkdir(parents=True)
    pl.DataFrame(
        {
            "symbol": [STOCK],
            "period_end": [date(2024, 12, 31)],
            "announce_date": [date(2025, 1, 2)],
            "observed_at": [END],
            "total_shares": [1000],
        }
    ).write_parquet(shares)
    bar = Bar(
        instrument_id=STOCK,
        timeframe="1d",
        bar_start="2025-01-02T01:30:00Z",
        bar_end="2025-01-02T07:00:00Z",
        trading_date="2025-01-02",
        session_id="cn.synthetic.day",
        open="10",
        high="12",
        low="9",
        close="11",
        volume="1000",
        quantity_unit="share",
        quote_currency="CNY",
        turnover="11000",
        price_basis="raw",
        available_at="2025-01-02T07:00:00Z",
        ingested_at="2025-01-02T07:01:00Z",
        source_id="tickflow",
        revision_id="r1",
    )
    source = root / "source.jsonl"
    source.write_text(bar.model_dump_json() + "\n", encoding="utf-8")
    request = SyncRequest(
        dataset_id="raw-daily",
        record_type="bar",
        market_id="cn.equity",
        asset_class="equity",
        instrument_ids=(STOCK,),
        timeframe="1d",
        price_basis="raw",
        start=START,
        end=END,
    )
    provider = JSONLinesProvider(
        source,
        request,
        source_id=bar.source_id,
        knowledge_basis="historical_versions",
        bar_convention_id="synthetic.day",
    )
    engine = DataEngine(
        root / "tivelo", FixedSourceResolver(provider, provider.configuration_digest)
    )
    version = engine.publish(engine.sync(engine.plan_sync(request)))
    snapshot = engine.create_snapshot((version.version_id,))
    source.unlink()
    return snapshot.snapshot_id, version.version_id


def reopen(root, version, snapshot, dataset):
    backend = Path(__file__).resolve().parents[1]
    env = dict(
        os.environ,
        DATA_DIR=str(root),
        TSP_ENV_FILE=str(root / "blank.env"),
        PYTHONPATH=str(backend),
        KLINE_API_BASE_URL="",
        AUTH_PASSWORD="",
    )
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(version), snapshot, dataset],
        cwd=backend,
        env=env,
        check=True,
        timeout=60,
    )


def verify(version, snapshot, dataset):
    import socket
    from unittest.mock import patch

    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app
    from app.services import financial_versions, preferences, watchlist

    root = Path(os.environ["DATA_DIR"])
    assert settings.data_dir.resolve() == root.resolve()
    with (
        patch.object(socket, "getaddrinfo", side_effect=OSError("offline")),
        TestClient(app) as client,
    ):
        assert client.get("/health").status_code == 200
        saved = preferences.load()
        assert saved["provider_routes_version"] == int(version)
        assert saved["realtime_data_provider"] == "another"
        assert [item["symbol"] for item in watchlist.list_symbols()] == [STOCK]
        shares = financial_versions.load_versions(root, "shares")
        assert shares["total_shares"].to_list() == [1000]
        assert shares["observed_at"].to_list() == [END]
        with DataEngine(root / "tivelo").open_reader(snapshot) as reader:
            assert reader.manifest.contents.datasets[0].version_id == dataset
            bars = reader.bars(
                BarQuery(instrument_ids=(STOCK,), timeframe="1d", start=START, end=END, as_of=END)
            )
            assert len(bars) == 1 and bars[0].source_id == "tickflow" and bars[0].close == 11


if __name__ == "__main__":
    verify(*sys.argv[1:])

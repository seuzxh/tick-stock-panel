-- Generated from DataStore registration; all fixture assets exist.
-- Replace <DATA_DIR> with a SQL-escaped POSIX path before use.
CREATE OR REPLACE VIEW kline_daily AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_daily/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_enriched AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_daily_enriched/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_index_daily AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_index_daily/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_index_enriched AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_index_enriched/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_etf_daily AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_etf_daily/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_etf_enriched AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_etf_enriched/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_etf_minute AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_etf_minute/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_minute AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_minute/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW adj_factor AS
                SELECT * FROM read_parquet('<DATA_DIR>/adj_factor/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW adj_factor_etf AS
                SELECT * FROM read_parquet('<DATA_DIR>/adj_factor_etf/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW instruments AS
                SELECT * FROM read_parquet('<DATA_DIR>/instruments/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW instruments_index AS
                SELECT * FROM read_parquet('<DATA_DIR>/instruments_index/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW instruments_etf AS
                SELECT * FROM read_parquet('<DATA_DIR>/instruments_etf/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW instruments_ext AS
                SELECT * FROM read_parquet('<DATA_DIR>/instruments_ext/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_ext AS
                SELECT * FROM read_parquet('<DATA_DIR>/kline_ext/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW financials_metrics AS
                SELECT * FROM read_parquet('<DATA_DIR>/financials/metrics/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW financials_income AS
                SELECT * FROM read_parquet('<DATA_DIR>/financials/income/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW financials_balance_sheet AS
                SELECT * FROM read_parquet('<DATA_DIR>/financials/balance_sheet/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW financials_cash_flow AS
                SELECT * FROM read_parquet('<DATA_DIR>/financials/cash_flow/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW financials_shares AS
                SELECT * FROM read_parquet('<DATA_DIR>/financials/shares/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW depth5 AS
                SELECT * FROM read_parquet('<DATA_DIR>/depth5/**/*.parquet', union_by_name=true);

CREATE OR REPLACE VIEW kline_daily_all AS
                SELECT symbol, date, open, high, low, close, volume, amount,
                       'stock' AS asset_type, 'tickflow' AS source
                FROM kline_daily
             UNION ALL BY NAME
                SELECT symbol, date, open, high, low, close, volume, amount,
                       'index' AS asset_type, 'tickflow' AS source
                FROM kline_index_daily
             UNION ALL BY NAME
                SELECT symbol, date, open, high, low, close, volume, amount,
                       'etf' AS asset_type, 'tickflow' AS source
                FROM kline_etf_daily;

CREATE OR REPLACE VIEW kline_enriched_all AS SELECT *, 'stock' AS asset_type, 'tickflow' AS source FROM kline_enriched UNION ALL BY NAME SELECT *, 'index' AS asset_type, 'tickflow' AS source FROM kline_index_enriched UNION ALL BY NAME SELECT *, 'etf' AS asset_type, 'tickflow' AS source FROM kline_etf_enriched;

CREATE OR REPLACE VIEW kline_minute_all AS
                SELECT symbol, datetime, open, high, low, close, volume, amount,
                       'stock' AS asset_type, 'tickflow' AS source
                FROM kline_minute
             UNION ALL BY NAME
                SELECT symbol, datetime, open, high, low, close, volume, amount,
                       'etf' AS asset_type, 'tickflow' AS source
                FROM kline_etf_minute;

CREATE OR REPLACE VIEW instruments_all AS
                SELECT symbol, name, code, exchange, 'stock' AS asset_type, 'tickflow' AS source
                FROM instruments
             UNION ALL BY NAME
                SELECT symbol, name, code, NULL AS exchange, 'index' AS asset_type, 'tickflow' AS source
                FROM instruments_index
                WHERE coalesce(asset_type, 'index') != 'etf'
             UNION ALL BY NAME
                SELECT symbol, name, code, NULL AS exchange, 'etf' AS asset_type, 'tickflow' AS source
                FROM instruments_etf;

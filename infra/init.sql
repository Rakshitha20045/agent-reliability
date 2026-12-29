CREATE ROLE retail_reader LOGIN PASSWORD 'reader_local';
ALTER ROLE retail_reader SET default_transaction_read_only = on;
ALTER ROLE retail_reader SET statement_timeout = '10s';
REVOKE TEMPORARY ON DATABASE retail FROM PUBLIC;

CREATE SCHEMA retail;
CREATE TABLE retail.lines (
    row_id bigint PRIMARY KEY,
    invoice text,
    stock_code text,
    description text,
    quantity integer,
    occurred_at timestamp,
    price numeric,
    customer_id bigint,
    country text
);
CREATE INDEX ON retail.lines (occurred_at, row_id);
CREATE INDEX ON retail.lines (country, occurred_at, row_id);
CREATE INDEX ON retail.lines (stock_code, occurred_at, row_id);
CREATE TABLE retail.snapshot (sha256 text PRIMARY KEY, profile jsonb NOT NULL);
CREATE VIEW retail.visible_lines AS
SELECT row_id, invoice, stock_code, description, quantity, occurred_at, price, country
FROM retail.lines;
GRANT USAGE ON SCHEMA retail TO retail_reader;
GRANT SELECT ON retail.visible_lines TO retail_reader;
GRANT SELECT (sha256) ON retail.snapshot TO retail_reader;

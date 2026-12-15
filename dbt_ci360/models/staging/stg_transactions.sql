-- Transactions, typed on landing (../land_transactions.py). Exact duplicate rows
-- (2.97M, 9.4%) are KEPT: the data has no quantity column, so a repeated row is
-- another unit sold. Prices are DECIMAL(10,5), the same type MySQL stores, so totals
-- reconcile.
--
-- Incremental, like the models downstream (macros/incremental_months.sql): a refresh
-- deletes the last stored month and reads only the Parquet month folders from there
-- on, instead of all 31.8M rows. `transactions_through` (unset by default) replays
-- the data as if it ended on that date; it is only used to test the incremental
-- models (ci/check_incremental.py).
{{ config(
    materialized='incremental',
    incremental_strategy='append',
    pre_hook="{{ delete_reprocessed_months('t_dat') }}"
) }}

select
    t_dat,
    customer_id,
    article_id,
    price,
    sales_channel_id
from {{ source('hm', 'transactions') }}
where
    true
    {% if is_incremental() %}
        and month >= {{ reprocess_from_literal('t_dat') }}  -- partition filter
    {% endif %}
    {% if var('transactions_through', none) %}
        and t_dat <= date '{{ var("transactions_through") }}'
    {% endif %}

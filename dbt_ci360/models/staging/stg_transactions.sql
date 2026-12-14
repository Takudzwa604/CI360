-- Transactions, typed on read. Exact duplicate rows (2.97M, 9.4%) are KEPT:
-- the data has no quantity column, so a repeated row is another unit sold.
-- Prices are DECIMAL(10,5), the same type MySQL stores, so totals reconcile.
-- `transactions_through` (unset by default) replays the data as if it ended on that
-- date; it is only used to test the incremental models (ci/check_incremental.py).
select
    t_dat,
    customer_id,
    article_id,
    price,
    sales_channel_id
from {{ source('hm', 'transactions') }}
{% if var('transactions_through', none) %}
    where t_dat <= date '{{ var("transactions_through") }}'
{% endif %}

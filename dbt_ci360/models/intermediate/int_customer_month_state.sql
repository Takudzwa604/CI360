-- Each purchasing customer's state at every month-end from their first purchase on:
-- spend to date, last purchase to date and days since it. The final snapshot is the
-- dataset end (2020-09-22) rather than the end of September, so the last row matches
-- customer_metrics exactly. Feeds dim_customer_segment_history.
--
-- Incremental: a refresh deletes the last stored month (it may be partial; see
-- macros/incremental_months.sql), then carries each customer's state forward from the
-- latest month-end still in the table, reading only the newer transactions. Spend is
-- carried as an exact decimal and only rounded at the end, so the result is identical
-- to a full rebuild (checked by ci/check_incremental.py).
{{ config(
    materialized='incremental',
    incremental_strategy='append',
    pre_hook="{{ delete_reprocessed_months('as_of_date') }}"
) }}

with dataset_end as (
    select max(t_dat) as end_date from {{ ref('stg_transactions') }}
),

-- Every existing customer's state at the latest month-end kept in the table; empty on
-- a full build, so the carry-forward below adds nothing.
previous_state as (
    {% if is_incremental() %}
        select
            customer_id,
            spend_to_date,
            last_purchase_date
        from {{ this }}
        where as_of_date = {{ last_loaded('as_of_date') }}
    {% else %}
        select
            cast(null as varchar)        as customer_id,
            cast(null as decimal(38, 5)) as spend_to_date,
            cast(null as date)           as last_purchase_date
        where false
    {% endif %}
),

new_transactions as (
    select
        customer_id,
        t_dat,
        price
    from {{ ref('stg_transactions') }}
    {% if is_incremental() %}
        where t_dat > {{ last_loaded('as_of_date') }}
    {% endif %}
),

monthly as (
    select
        t.customer_id,
        least(last_day(t.t_dat), d.end_date) as as_of_date,
        sum(t.price)                         as spend,
        max(t.t_dat)                         as last_purchase_in_month
    from new_transactions as t
    cross join dataset_end as d
    group by t.customer_id, as_of_date
),

as_of_dates as (
    select distinct as_of_date from monthly
),

-- First month to emit per customer: their first purchase month, or (for customers
-- already in the table) the first new month.
first_month as (
    select
        customer_id,
        min(first_as_of_date) as first_as_of_date
    from (
        select
            customer_id,
            as_of_date as first_as_of_date
        from monthly
        union all
        select
            customer_id,
            date '1900-01-01' as first_as_of_date
        from previous_state
    ) as first_months
    group by customer_id
),

-- Every month-end from the customer's first month, including months with no purchase.
grid as (
    select
        f.customer_id,
        a.as_of_date
    from first_month as f
    inner join as_of_dates as a on f.first_as_of_date <= a.as_of_date
),

filled as (
    select
        g.customer_id,
        g.as_of_date,
        coalesce(m.spend, 0) as spend,
        m.last_purchase_in_month
    from grid as g
    left join monthly as m
        on g.customer_id = m.customer_id and g.as_of_date = m.as_of_date
),

running as (
    select
        f.customer_id,
        f.as_of_date,
        coalesce(p.spend_to_date, 0)
        + sum(f.spend) over customer_to_date                    as spend_to_date,
        coalesce(
            max(f.last_purchase_in_month) over customer_to_date,
            p.last_purchase_date
        )                                                       as last_purchase_date
    from filled as f
    left join previous_state as p on f.customer_id = p.customer_id
    window customer_to_date as (
        partition by f.customer_id order by f.as_of_date
        rows between unbounded preceding and current row
    )
)

select
    customer_id,
    as_of_date,
    cast(spend_to_date as decimal(38, 5))                 as spend_to_date,
    round(spend_to_date, 2)                               as lifetime_value_to_date,
    last_purchase_date,
    date_diff('day', last_purchase_date, as_of_date)      as days_since_last_purchase
from running

-- Each purchasing customer's state at every month-end from their first purchase on:
-- lifetime value to date, last purchase to date and days since it. The final
-- snapshot is the dataset end (2020-09-22) rather than the end of September, so the
-- last row matches customer_metrics exactly. Feeds dim_customer_segment_history.
with dataset_end as (
    select max(t_dat) as end_date from {{ ref('stg_transactions') }}
),

monthly as (
    select
        t.customer_id,
        least(last_day(t.t_dat), d.end_date) as as_of_date,
        sum(t.price)                         as spend,
        max(t.t_dat)                         as last_purchase_in_month
    from {{ ref('stg_transactions') }} as t
    cross join dataset_end as d
    group by t.customer_id, as_of_date
),

as_of_dates as (
    select distinct as_of_date from monthly
),

first_month as (
    select
        customer_id,
        min(as_of_date) as first_as_of_date
    from monthly
    group by customer_id
),

-- Every month-end from the customer's first purchase month, including months with no purchase.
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
)

select
    customer_id,
    as_of_date,
    round(sum(spend) over customer_to_date, 2)                                     as lifetime_value_to_date,
    max(last_purchase_in_month) over customer_to_date                              as last_purchase_date,
    date_diff('day', max(last_purchase_in_month) over customer_to_date, as_of_date) as days_since_last_purchase
from filled
window customer_to_date as (
    partition by customer_id order by as_of_date
    rows between unbounded preceding and current row
)

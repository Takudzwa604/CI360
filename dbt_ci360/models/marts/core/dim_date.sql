-- One row per calendar day from the first to the last transaction date.
with bounds as (
    select
        min(t_dat) as first_day,
        max(t_dat) as last_day
    from {{ ref('stg_transactions') }}
),

days as (
    select cast(unnest(generate_series(first_day, last_day, interval 1 day)) as date) as date_day
    from bounds
)

select
    date_day,
    year(date_day)                    as calendar_year,
    quarter(date_day)                 as calendar_quarter,
    month(date_day)                   as month_of_year,
    strftime(date_day, '%Y-%m')       as calendar_month,
    monthname(date_day)               as month_name,
    weekofyear(date_day)              as iso_week,
    isodow(date_day)                  as day_of_week,     -- 1 = Monday
    dayname(date_day)                 as day_name,
    isodow(date_day) in (6, 7)        as is_weekend
from days

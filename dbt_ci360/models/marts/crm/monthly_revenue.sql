-- Revenue per calendar month.
select
    strftime(t_dat, '%Y-%m') as month,  -- noqa: RF04
    sum(price)               as revenue
from {{ ref('stg_transactions') }}
group by month
order by month

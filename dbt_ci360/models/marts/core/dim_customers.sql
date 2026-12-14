-- Customer dimension: one row per registered customer, with lifetime attributes and the
-- current segment (as of the dataset end). Customers who never bought have no segment.
-- For how a customer's segment changed over time, see dim_customer_segment_history.
select
    m.customer_id,
    m.age,
    case
        when m.age is null then 'Unknown'
        when m.age < 25 then '16-24'
        when m.age < 35 then '25-34'
        when m.age < 45 then '35-44'
        when m.age < 55 then '45-54'
        when m.age < 65 then '55-64'
        else '65+'
    end                                 as age_band,
    c.is_placeholder_postal_code,
    m.customer_lifetime_value > 0       as is_purchaser,
    m.first_purchase_date,
    m.last_purchase_date,
    m.cohort_month,
    m.customer_lifetime_value,
    m.total_transactions,
    s.segment                           as current_segment,
    s.expected_90d_spend
from {{ ref('customer_metrics') }} as m
inner join {{ ref('stg_customers') }} as c on m.customer_id = c.customer_id
left join {{ ref('customer_segments') }} as s on m.customer_id = s.customer_id

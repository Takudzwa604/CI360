-- One row per purchasing customer with a value + recency segment (as of the dataset
-- end) and expected 90-day spend. The rules themselves live in the segment_case macro
-- (macros/segment_case.sql), shared with dim_customer_segment_history; unit tests in
-- _marts_unit_tests.yml check every boundary. push_metrics.py writes the result to
-- hm_customers, and build_crm_customers.py adds the churn score and revenue at risk.
select
    customer_id,
    {{ segment_case('customer_lifetime_value', 'days_since_last_purchase') }} as segment,
    customer_lifetime_value,
    total_transactions,
    days_since_last_purchase,
    tenure_days,
    customer_lifetime_value * 90 / greatest(tenure_days, 90)                    as expected_90d_spend
from {{ ref('customer_metrics') }}
where customer_lifetime_value > 0

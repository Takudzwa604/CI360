-- Slowly changing dimension (type 2) of customer segments: one row per period in
-- which a customer stayed in the same segment, with valid_from / valid_to.
-- Segments are evaluated at every month-end with the same rules as customer_segments
-- (segment_case macro), and consecutive months in the same segment are collapsed.
-- valid_to is the snapshot date the next segment was first seen (exclusive); the
-- current row has valid_to = NULL and matches customer_segments (tested).
--
-- The source is a fixed historical dataset, so history is rebuilt from transactions
-- rather than captured with a dbt snapshot, which would only ever see one version.
with state as (
    select
        customer_id,
        as_of_date,
        {{ segment_case('lifetime_value_to_date', 'days_since_last_purchase') }} as segment
    from {{ ref('int_customer_month_state') }}
    where lifetime_value_to_date > 0
),

flagged as (
    select
        *,
        case
            when segment = lag(segment) over (partition by customer_id order by as_of_date) then 0
            else 1
        end as is_new_period
    from state
),

numbered as (
    select
        *,
        sum(is_new_period) over (
            partition by customer_id order by as_of_date
            rows between unbounded preceding and current row
        ) as segment_sequence
    from flagged
),

periods as (
    select
        customer_id,
        segment_sequence,
        segment,
        min(as_of_date) as valid_from
    from numbered
    group by customer_id, segment_sequence, segment
)

select
    customer_id || '|' || strftime(valid_from, '%Y-%m-%d')                     as segment_history_id,
    customer_id,
    segment_sequence,
    segment,
    lag(segment) over (partition by customer_id order by valid_from)          as previous_segment,
    valid_from,
    lead(valid_from) over (partition by customer_id order by valid_from)      as valid_to,
    lead(valid_from) over (partition by customer_id order by valid_from) is null as is_current
from periods

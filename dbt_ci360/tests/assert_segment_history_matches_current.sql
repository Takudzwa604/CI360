-- Fails if a customer's current row in the segment history disagrees with
-- customer_segments, or a customer appears in only one of them.
with current_history as (
    select
        customer_id,
        segment
    from {{ ref('dim_customer_segment_history') }}
    where is_current
)

select
    coalesce(h.customer_id, s.customer_id) as customer_id,
    h.segment                              as history_segment,
    s.segment                              as current_segment
from current_history as h
full outer join {{ ref('customer_segments') }} as s on h.customer_id = s.customer_id
where h.segment is distinct from s.segment

{#
    The CI360 segment rules, in one place. Used by customer_segments (segment as of
    the dataset end) and dim_customer_segment_history (segment at every month-end),
    so the current segment and the history can never disagree about the rules.
    Rules are applied top to bottom and the first match wins; the unit test
    segment_rules_at_every_boundary checks each edge.
#}
{% macro segment_case(lifetime_value, days_since_last_purchase) -%}
    case
        when {{ lifetime_value }} >= 1.50 and {{ days_since_last_purchase }} <= 30             then 'High-Value Loyal'
        when {{ lifetime_value }} >= 0.75 and {{ days_since_last_purchase }} between 31 and 90 then 'Growth Potential'
        when {{ days_since_last_purchase }} > 180                                              then 'Dormant'
        when {{ days_since_last_purchase }} between 91 and 180                                 then 'At-Risk'
        else 'One-Time'
    end
{%- endmacro %}

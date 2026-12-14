-- Sales fact. Grain: one row per unit sold (the source has no quantity column, so
-- each row, including exact repeats, is one item). Foreign keys: date_day -> dim_date,
-- customer_id -> dim_customers, article_id -> dim_articles.
--
-- Incremental: a refresh deletes the last stored month and appends every transaction
-- after the latest date still in the table (macros/incremental_months.sql). There is
-- no natural key (repeated identical rows are separate units), so whole days are
-- replaced rather than rows merged.
--
-- sales_line_id is a surrogate key for the row: unique, but not stable across full
-- rebuilds, because identical rows are interchangeable. Numbering without ORDER BY
-- avoids sorting 31.8M rows; new rows are numbered after the current maximum.
{{ config(
    materialized='incremental',
    incremental_strategy='append',
    pre_hook="{{ delete_reprocessed_months('date_day') }}"
) }}

with new_rows as (
    select *
    from {{ ref('stg_transactions') }}
    {% if is_incremental() %}
        where t_dat > {{ last_loaded('date_day') }}
    {% endif %}
),

id_offset as (
    {% if is_incremental() %}
        select coalesce(max(sales_line_id), 0) as max_id from {{ this }}
    {% else %}
        select 0 as max_id
    {% endif %}
)

select
    o.max_id + row_number() over ()     as sales_line_id,  -- no sort needed: see note above
    n.t_dat                             as date_day,
    n.customer_id,
    n.article_id,
    case n.sales_channel_id
        when 1 then 'Store'
        when 2 then 'Online'
    end                                 as sales_channel,
    1                                   as quantity,
    n.price                             as revenue
from new_rows as n
cross join id_offset as o

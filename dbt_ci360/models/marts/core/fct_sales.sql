-- Sales fact. Grain: one row per unit sold (the source has no quantity column, so
-- each row, including exact repeats, is one item). Foreign keys: date_day -> dim_date,
-- customer_id -> dim_customers, article_id -> dim_articles.
-- sales_line_id is a surrogate key for the row; repeated identical rows are
-- interchangeable, so it is unique within a build but not stable across rebuilds;
-- numbering without ORDER BY avoids sorting 31.8M rows.
select
    row_number() over ()                as sales_line_id,  -- no sort needed: see note above
    t_dat                               as date_day,
    customer_id,
    article_id,
    case sales_channel_id
        when 1 then 'Store'
        when 2 then 'Online'
    end                                 as sales_channel,
    1                                   as quantity,
    price                               as revenue
from {{ ref('stg_transactions') }}

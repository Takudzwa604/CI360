-- Product dimension: one row per article in the catalogue (including the 995 never sold).
select
    article_id,
    product_code,
    prod_name           as product_name,
    product_type_name   as product_type,
    product_group_name  as product_group,
    colour_group_name   as colour,
    department_name     as department,
    index_group_name    as index_group,
    section_name        as section,
    garment_group_name  as garment_group,
    detail_desc         as description
from {{ ref('stg_articles') }}

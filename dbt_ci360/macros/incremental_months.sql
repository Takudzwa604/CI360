{#
    Incremental models in this project rebuild whole months. On an incremental run the
    pre-hook deletes the most recent `reprocess_months` months already in the table
    (default 1: the last month, which may be partial, e.g. 2020-09-22), then the model
    appends everything after the latest date still in the table. Raise the var to
    reload late-arriving transactions further back; `--full-refresh` rebuilds it all.
#}

{% macro reprocess_from(date_column) -%}
    cast(date_trunc('month', (select max({{ date_column }}) from {{ this }}))
        - to_months({{ var('reprocess_months', 1) | int - 1 }}) as date)
{%- endmacro %}

{% macro delete_reprocessed_months(date_column) -%}
    {%- if is_incremental() -%}
        delete from {{ this }} where {{ date_column }} >= {{ reprocess_from(date_column) }}
    {%- endif -%}
{%- endmacro %}

{#
    The same first reprocessed month as a date literal, looked up when the model
    compiles (dbt compiles before running pre-hooks, so this sees the table before the
    delete). DuckDB skips Parquet month folders only for a constant filter, not for a
    subquery. Before the first build it is 1900-01-01, i.e. read everything.
#}
{% macro reprocess_from_literal(date_column) -%}
    {%- set start = none -%}
    {%- if execute and is_incremental() -%}
        {%- set start = run_query('select ' ~ reprocess_from(date_column)).columns[0].values()[0] -%}
    {%- endif -%}
    date '{{ start or "1900-01-01" }}'
{%- endmacro %}

{# Latest date kept after the pre-hook delete: the model processes rows after it. #}
{% macro last_loaded(date_column) -%}
    (select coalesce(max({{ date_column }}), date '1900-01-01') from {{ this }})
{%- endmacro %}

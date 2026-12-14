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

{# Latest date kept after the pre-hook delete: the model processes rows after it. #}
{% macro last_loaded(date_column) -%}
    (select coalesce(max({{ date_column }}), date '1900-01-01') from {{ this }})
{%- endmacro %}

{# By default dbt names schemas "<target schema>_<custom schema>" (main_staging).
   Override so a model's +schema is used exactly: "staging" and "marts". #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}

{{ config(severity='warn') }}

-- Tickers whose prices come only from daily loads (no full load as a base).
-- Why: without a full load there is no single download to anchor the series, so
-- Yahoo's adjustment basis cannot be vouched for (and history is just a few
-- days). The fix is to run a full backfill for them. Returned rows are the
-- warnings; an empty result means every ticker has a full load.

select
    ticker
from {{ source('raw', 'prices') }}
group by ticker
having max(case when coalesce(load_kind, 'full') = 'full' then 1 else 0 end) = 0

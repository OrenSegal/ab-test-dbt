-- The seed is pinned by SHA-256 in scripts/fetch_data.sh, so its arm counts are fixed.
-- Fails if the summary's players or retained counts drift from the raw file's
-- (for example retention columns swapped, or a rate computed wrongly).
with expected as (
    select 'gate_30' as variant, 44700 as players, 20034 as retained_d1, 8502 as retained_d7
    union all
    select 'gate_40', 45489, 20119, 8279
)
select e.variant
from expected e
left join {{ ref('agg_experiment_arms') }} a on a.variant = e.variant
where a.variant is null
   or a.players != e.players
   or round(a.retention_d1 * a.players) != e.retained_d1
   or round(a.retention_d7 * a.players) != e.retained_d7

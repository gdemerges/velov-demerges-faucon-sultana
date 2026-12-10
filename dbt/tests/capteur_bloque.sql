{# Capteur bloqué : bikes_available identique sur au moins 12 relevés consécutifs, et toujours figé au dernier
   relevé de la station. Sur l'historique simulé, le plus long palier normal dure 10 h. Les paliers à 0 ou à la
   capacité sont écartés : une station vide ou pleine toute la nuit est un problème de régulation, pas de capteur.
   Avertissement seulement : un capteur en panne ne doit pas bloquer gold. scripts/dbt_build.sh pousse le nombre de
   stations retournées dans le Pushgateway (velov_capteurs_bloques), Prometheus alerte (CapteurBloque).
   Retourne une ligne par station figée. #}
{{ config(severity='warn') }}

with recent as (
    select station_id, observed_at, capacity, bikes_available
    from {{ ref('silver_station_status') }}
    where observed_at > (select max(observed_at) from {{ ref('silver_station_status') }}) - interval '2 days'
),

changes as (
    select *,
           bikes_available is distinct from lag(bikes_available) over w as change,
           max(observed_at) over (partition by station_id) as last_seen
    from recent
    window w as (partition by station_id order by observed_at)
),

paliers as (
    select *, count(*) filter (where change) over (partition by station_id order by observed_at) as palier
    from changes
)

select station_id,
       min(bikes_available)  as bikes_available,
       min(observed_at)      as figee_depuis,
       count(*)              as releves
from paliers
group by station_id, palier, last_seen
having count(*) >= 12
   and max(observed_at) = last_seen
   and min(bikes_available) > 0
   and min(bikes_available) < min(capacity)

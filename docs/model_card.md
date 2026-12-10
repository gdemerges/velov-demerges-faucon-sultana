# Model card : velov-availability

> Mise à jour à chaque nouvelle version promue. Inspirée de Mitchell et al., "Model Cards for Model Reporting" (2019).

## 1. Identité
- Nom / version : `velov-availability`, `model_version` **0.2.0**, servi sur la VM depuis le 20/11/2026 (10 h UTC) ;
  hors registre (`registry` vide dans `/v1/model`). Nouveauté : jours fériés et vacances scolaires (section 5)
- Date d'entraînement : 2026-11-20 09:58 UTC, pendant le build de l'image (`MODEL_FROM=train`, ADR-0004) :
  simulateur 90 jours, seed 42, empreinte des données `4a861c99`, SHA-256 de l'artefact `e822e260`
- Responsables (trinôme) : Demerges / Faucon / Sultana
- Emplacement de l'artefact : dans l'image `velov-api:0.2.0-6033a85` (reconstruite à l'identique depuis `0.2.0-d9be716`, même empreinte) (`/app/models/model.onnx` + `metadata.json`),
  copié pour le monitoring dans `~/velov-mlops/models/served/` (runbook, section 10)
- Comparé au modèle précédent (0.1.0, image `velov-api:0.1.0-21a1b81`, toujours présente sur la VM pour un retour
  arrière) : MAE à l'entraînement 1,354 contre 1,339 ; semaine normale rejouée 1,350 contre 1,309 (ratio 0,74
  contre 0,72). Le 0.2.0 ne bat pas le 0.1.0 sur le simulateur : la règle de S4 ne l'aurait pas promu. Il est
  servi par décision du trinôme, pour mesurer l'effet du calendrier sur les données réelles.
- Historique : jusqu'au TP5, le modèle servi était la version 3 du registre MLflow (`@champion`, `model_version`
  0.3.0, run `71af0a0d`, commit `2a1bec7`). Le dépôt a été réinstallé sur la VM au TP6 et son registre est vide.
  Les sections 3 et 4 décrivent encore la v3 ; la section 8 (Monitoring) mesure le 0.1.0.

## 2. Usage prévu
- Ce que le modèle prédit : le nombre de vélos disponibles dans une heure, par station Vélo'v
- Utilisateurs et décisions alimentées : application qui indique à l'usager s'il trouvera un vélo à H+1
- Usages hors périmètre : prévision au-delà d'une heure, rééquilibrage logistique, stations jamais vues
  (l'encodage les ignore : la prédiction se rabat sur les autres features)

## 3. Données
- Source, période, volume : simulateur (`velov.data`, 140 jours, 20 stations, 67 200 lignes,
  2026-05-31 -> 2026-10-18 UTC, empreinte du contenu `e51e9a3d`) ; la table gold réelle prend le relais
  quand la collecte couvre largement plus que les 14 jours de test
- Découpage : temporel, test sur les 14 derniers jours (on prédit le futur ; un découpage aléatoire ferait
  fuiter l'autocorrélation horaire)
- Limites connues : données simulées (profils résidentiel / bureau / loisir), météo commune à la ville,
  aucun événement exceptionnel (grève, travaux)

## 4. Performance
Mesurée par `velov.promote` sur la fenêtre la plus récente (2026-10-04 21:00 -> 2026-10-18 20:00 UTC, 6 720 lignes).

| Métrique | Modèle (v3) | Champion précédent (v1) | Baseline (persistance) | Seuil d'acceptation |
|---|---|---|---|---|
| MAE (vélos) | 1,371 | 1,506 | 1,926 | < persistance et <= champion - 2 % |
| MAE heures de pointe (7-9 h, 17-19 h, Lyon) | 1,458 | 1,672 | - | suivie, non bloquante |

- Bruit lié à la seed (90 jours, même code, mêmes données) : seed 42 -> 1,339, seed 7 -> 1,345 ; de 0 à 3 :
  1,339 à 1,360 (cours S4), soit jusqu'à 1,6 %. Le seuil de 2 % de la règle de promotion se place au-dessus.
- Le champion v1 faisait 1,339 à son entraînement et 1,506 sur la fenêtre récente (+12 %) : il a vieilli
  (températures jamais vues, un modèle à arbres extrapole mal).

## 5. Contrat d'entrée / sortie
- Entrées : `station_id` (>= 1), `timestamp` avec fuseau, `capacity` (1-100), `bikes_available` (0-capacity),
  `temperature` (-30 à 50 °C), `is_raining` ; champ inconnu refusé (422)
- Sortie : `predicted_bikes` en vélos, bornée à [0, capacity], `target_timestamp` en UTC, `model_version`
- Nouvelle station : pas d'erreur, la station est ignorée par l'encodage one-hot
- Features calendaires (depuis `model_version` 0.2.0) : `is_public_holiday` (11 jours fériés de métropole,
  calculés) et `is_school_holiday` (vacances scolaires de Lyon, zone A, table officielle de
  data.education.gouv.fr recopiée dans `velov/calendrier.py`). Elles sont déduites du `timestamp`, en date
  locale : le contrat d'entrée ne change pas. La table couvre jusqu'à la rentrée 2027 ; au-delà,
  `is_school_holiday` vaut 0 avec un avertissement dans les logs, et un test échoue six mois avant l'échéance.
  Effet mesuré sur le simulateur : aucun (MAE 1,352 contre 1,347 sans, moyenne de 3 seeds, dans le bruit), car
  le simulateur ne modélise ni fériés ni vacances et toute la fenêtre de test tombe pendant les vacances d'été.
  L'effet se mesurera sur la table gold réelle (rentrée de septembre, Toussaint, Noël).

## 6. Risques, limites et données
- Dérive attendue : saison (température), travaux, nouvelles stations ; mesurée en S6 (section 8)
- **Données personnelles : aucune.** Le modèle et l'API ne voient que l'état agrégé de chaque station : vélos
  disponibles, capacité, horodatage, et la météo de Lyon. Aucun identifiant d'abonné ni trajet n'entre dans le
  pipeline. Les clients de l'API sont des services, pas des personnes. La table `predictions` journalise des
  requêtes sans auteur : la clé d'API est partagée et n'est jamais enregistrée (ADR-0007).
- **Ce qui changerait si les trajets des abonnés entraient dans le pipeline** (origine, destination, heure, identifiant
  de carte) :
  - ce seraient des données personnelles au sens du RGPD : un trajet domicile-travail régulier réidentifie une
    personne, même pseudonymisée ;
  - il faudrait une base légale et une finalité écrites, une durée de conservation, et une analyse d'impact (AIPD),
    car il s'agit de localisation à grande échelle ;
  - minimiser : agréger par station et par heure **avant** bronze, de sorte que le modèle n'ait jamais besoin du
    trajet individuel ;
  - le journal `predictions`, les exports MLflow et le bucket S3 entreraient dans le périmètre : chiffrement,
    accès nominatifs, purge ;
  - une clé d'API partagée ne suffirait plus : identité par client, journal des accès, TLS de bout en bout
    (ADR-0007, « Ce qui ferait changer d'avis »).
- **Altération du modèle** : l'API refuse un `model.onnx` dont l'empreinte SHA-256 diffère de `metadata.json`
  (`/ready` en 503). Sur S3, le bucket est versionné, et le rôle de tâche ne peut que lire `models/*` (simulateur IAM,
  TP8). Depuis le TP8, l'empreinte est aussi un tag `model_sha256` de la version du registre :
  - `velov.export` refuse un paquet qui ne correspond plus à ce tag ;
  - l'API refuse de **démarrer** si le modèle chargé diffère d'`EXPECTED_MODEL_SHA256`. Cette variable est fixée par
    `release.sh` sur la VM, et par la définition de tâche (`MODEL_SHA256`) sur Fargate.

  Un modèle remplacé avec son `metadata.json` est donc refusé. Limites :
  - les versions enregistrées avant le TP8 n'ont pas ce tag, et le contrôle est alors désactivé (avertissement de
    `release.sh`) ;
  - qui peut écrire à la fois le registre et le dépôt de déploiement reste hors de portée de ce contrôle.

## 7. Exploitation
- Latence cible : < 50 ms par prédiction (S5)
- Réentraînement : planifié chaque lundi à 6 h (crontab de la VM, `velov.retrain`), promotion validée par
  un membre du trinôme (`velov.promote --apply`) ; règle : même fenêtre, bat la persistance, bat le champion de 2 %
- Livraison et retour arrière : [runbook](runbook.md), section 5

## 8. Monitoring (S6, EX-21)

`velov.monitor` compare deux fenêtres de 7 jours :
- la **référence** : la première semaine de la fenêtre de test du modèle servi, avec ses prédictions ;
- la **semaine courante** : les 7 derniers jours de la table `predictions`, une ligne par station et par heure.

Il juge chaque prédiction faite à t avec l'observation de t + 1 h.

Modèle mesuré : celui qu'embarque l'image du TP6, `model_version` 0.1.0. Il est entraîné pendant le build sur le
simulateur (90 jours, seed 42), et ses données ont l'empreinte `4a861c99`, identique à `data/velov_history.csv`.
À l'entraînement, son ratio modèle / persistance vaut **0,71** (1,339 / 1,879). Trois semaines ont été rejouées
avec `velov.replay`, 3 360 prédictions chacune, dont 3 340 ont leur vérité (la dernière heure attend encore la
suivante).

| Semaine rejouée | Colonnes en dérive (score, seuil 0,1) | MAE modèle | MAE persistance | Ratio | Alerte |
|---|---|---|---|---|---|
| Normale | `temperature` (0,39) | 1,309 | 1,821 | 0,72 | non |
| Froid (−15 °C) | `temperature` (4,44) ; `predicted_bikes` 0,09 | 1,419 | 1,821 | 0,78 | non |
| Déménagement (stations de bureaux à partir du 3e jour) | `temperature` (0,39), `bikes_available` (0,25), `occupancy_rate` (0,30), `predicted_bikes` (0,26) | 1,584 | 1,818 | 0,87 | **oui** : 7 stations |

Mesuré le 20/11/2026 sur la VM (`velov.replay` vers `https://192.168.1.234`, puis `velov.monitor` sur la VM ;
rapports dans `~/velov-mlops/reports/<scénario>/`), et en local sur la même stack : chiffres identiques entre
les deux, et identiques à ceux du cours (S6 · 22).

**1. Quelles colonnes dérivent, et pourquoi ?**
- `temperature` dérive dans les trois semaines, même la normale : la référence est la première semaine de test
  (mi-août), la semaine rejouée est la dernière (fin août), environ 1,5 °C plus fraîche. C'est de la saisonnalité,
  pas une panne : l'erreur ne bouge pas (0,72 contre 0,71).
- Le froid fait exploser le score de `temperature` (4,44), mais les prédictions bougent peu (0,09) : le modèle
  s'appuie peu sur la température.
- Le déménagement fait dériver les entrées liées à l'occupation et la sortie du modèle (0,25 à 0,30), avec une
  température normale : c'est l'usage des stations qui a changé.

**2. Le ratio à la persistance, comparé à celui de l'entraînement.**
- Semaine normale : 0,72, au niveau de l'entraînement (0,71).
- Froid : 0,78, une perte modérée pour une température jamais vue.
- Déménagement : 0,87. C'est la seule semaine qui coûte vraiment, alors que ce n'est pas celle où la dérive est
  la plus forte.

**3. Les stations les plus mal prédites : un segment qui décroche ?**
Oui, dans la semaine de déménagement. Les 7 stations au-dessus de la persistance (ratio > 1,0) sont exactement
les stations de bureaux déplacées : 2, 5, 8, 11, 14, 17, 20. Sur la station 17, le modèle fait 2,85 contre 2,79
pour la persistance ; sur la station 14, 2,77 contre 2,74. Le ratio global (0,87) reste sous le seuil et ne
voit rien : c'est le suivi par station qui alerte. Dans les semaines normale et froid, les stations 14 et 17 sont
aussi les plus mal prédites (autour de 1,8 à 2,0), mais elles restent bien sous la persistance (ratio 0,62 à 0,69).

**4. Réentraîner ou non, et le seuil d'alerte retenu.**
- Normale et froid : **on ne réentraîne pas**. La dérive est lue, notée ici, et le ratio reste à moins de
  0,07 de l'entraînement.
- Déménagement : **on réentraîne** sur des données qui contiennent le nouveau comportement (`velov.retrain`).
  La promotion suit la règle de S4 (`velov.promote`, validée par un membre du trinôme), sans automatisme.
- **Seuils retenus** (calibrés par backtest, [ADR-0005](adr/0005-seuils-monitoring.md)) : fenêtre de **3 jours**,
  ratio global > **0,87**, pire station > **1,19** sur au moins **64** prédictions. Sur 55 passages quotidiens
  rejoués : 2 % de fausses alertes (16 % avec les seuils du TP6, 0,90 / 1,0 / 100 sur 7 jours), déménagement
  détecté dans 100 % des cas, en 54 h médianes (102 h au TP6).
- Scénarios conçus, mêmes seuils (backtest, [résultats](backtest/resultats.md)) :

  | Scénario | En 48 h | En 7 jours | Délai médian |
  |---|---|---|---|
  | Déménagement (fourni) | 14 % | 100 % | 54 h |
  | Capteur bloqué : 3 stations figées 24 h | 58 % | 73 % | 30 h |
  | Chantier : capacité divisée par deux sur 5 stations voisines | 22 % | 100 % | 54 h |

  Le déménagement est vu par le ratio global (51 cas sur 55) ; le capteur et le chantier, qui ne touchent que
  3 et 5 stations, par le seuil par station (38 sur 40 et 52 sur 55). Le capteur bloqué est le plus
  vite repéré (la persistance devient parfaite sur une valeur figée, le modèle non), mais une panne de 24 h sort de
  la fenêtre de 3 jours au bout de 78 h : passé ce délai, elle n'est plus détectable (27 % de pannes manquées).
- Limite : avec un passage par jour, les dégradations durables (déménagement, chantier) sont vues au troisième
  passage, rarement en moins de 48 h. Pour faire mieux, il faut un passage plus fréquent, pas d'autres seuils
  (mesure en S8).
- On n'alerte pas sur la dérive : la semaine normale dérive déjà.


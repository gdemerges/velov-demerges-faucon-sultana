# ADR-0007 : Clé d'API et Secrets Manager pour sécuriser l'API

- Statut : accepté
- Date : 2026-12-10
- Auteurs : trinôme Demerges, Faucon, Sultana (binôme `b04`)

Numéro 0007 et non 0004 comme dans l'énoncé du TP8 : l'ADR-0004 (livraison du modèle) existait déjà.

## Contexte

Jusqu'au TP7, quiconque joignait l'API pouvait prédire. Sur la VM, c'était le réseau de l'école ; dans le cloud, une
IP publique filtrée par groupe de sécurité. Le coût d'un appel abusif est réel : le débit d'une tâche sous le SLO est
d'environ 20 req/s ([couts.md](../couts.md)). Au-delà, tous les clients sortent du SLO, et le passage à deux tâches
triple la facture. Les clients sont des applications que nous opérons (application mobile de l'opérateur, batch,
monitoring), pas des usagers finaux. L'API ne traite aucune donnée personnelle (model card, section 6).

Deux décisions sont à prendre :

1. Comment l'API reconnaît un client autorisé.
2. Où vit le secret qui le prouve, pour qu'il ne soit ni dans le dépôt, ni dans l'image, ni dans la définition de tâche.

## Options envisagées

**Authentifier le client**

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Clé d'API partagée, en-tête `X-API-Key` | une dépendance FastAPI, aucun service en plus ; se teste en trois cas ; rotation par simple changement de variable | un secret partagé : qui le détient peut tout faire ; pas d'identité par usager ; se transmet en clair si TLS manque (sur Fargate, HTTP seul, voir Conséquences) |
| B. OAuth2 / OIDC (jetons JWT d'un fournisseur d'identité) | identité par usager, jetons courts, révocation fine, scopes | un fournisseur à opérer ou payer (Cognito), flux de connexion côté client ; démesuré pour des clients qui sont nos propres services |
| C. mTLS (certificat client) | identité forte, rien de rejouable sans la clé privée | une PKI à tenir (émission, renouvellement, révocation) ; Fargate sans ALB ne termine pas TLS, il faudrait le faire dans l'API |

**Stocker le secret dans le cloud**

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Secrets Manager | injection native ECS (`secrets` / `valueFrom`) ; rotation planifiable ; journalisé dans CloudTrail ; suppression différée par défaut (7 à 30 jours), rattrapable | 0,40 $/secret/mois + 0,05 $ pour 10 000 appels (un appel par démarrage de tâche : négligeable) |
| B. Parameter Store `SecureString` | gratuit au niveau standard ; même `valueFrom` dans la définition de tâche | pas de rotation intégrée ; quotas d'appels plus bas ; chiffrement KMS à configurer soi-même |
| C. Variable `environment` de la définition de tâche | rien à créer | la valeur se lit en clair dans la console, `describe-task-definition` et chaque révision, pour toujours (EX-23 violée) |

## Décision

Nous retenons une **clé d'API dans l'en-tête `X-API-Key`** et **Secrets Manager** :

- La clé est vérifiée par la dépendance `require_key` de `src/velov/api/security.py` :
  - comparaison à temps constant (`secrets.compare_digest`, en octets) ;
  - 401 sans clé ou avec une mauvaise clé, avant même la validation du corps : un inconnu n'apprend rien du contrat.
- Sans `API_KEY` (ou avec moins de 16 caractères), **l'API refuse de démarrer**. Il n'y a pas de valeur par défaut :
  une API mal configurée ne sert rien, plutôt que d'accepter une clé « dev » connue de tous.
- **Routes protégées** : `/v1/predict` et `/v1/predict/batch`, qui coûtent du calcul et sont la raison d'être du
  service.
- **Routes publiques**, et pourquoi :
  - `/health` et `/ready` : sondes du HEALTHCHECK, d'ECS et du proxy, qui n'ont pas de clé ;
  - `/v1/model` : version, empreinte et métriques du modèle, sans donnée de client. `release.sh` et la CI la
    lisent, et elle sert au diagnostic ;
  - `/metrics` : jamais exposée par le proxy (404) ; Prometheus la lit dans le réseau du compose.
- **Où vit la clé** :
  - sur la VM, dans `.env` (ignoré par git, lu par `compose.yaml`) ;
  - dans le cloud, dans le secret `velov/<B>/api-key` : la définition de tâche n'en porte que l'ARN (`valueFrom`),
    et le rôle d'exécution ne peut lire que `velov/<B>/*` (`deploy/ecs/secret-policy.json`).
- **Limite de débit** (Stretch) :
  - 1 200 requêtes par minute et par clé, soit la capacité d'une tâche sous le SLO, et 4 fois la pointe nominale
    de 5 req/s ;
  - au-delà, 429 avec `Retry-After` ;
  - l'identifiant est la clé et non l'IP : derrière le NAT de l'école ou le proxy, toute la salle partagerait le
    même compteur.

Secrets Manager plutôt que Parameter Store : la rotation intégrée et la suppression différée valent 0,40 $ par mois
pour un seul secret.

## Conséquences

- **Plus facile** :
  - la rotation tient en un changement de valeur puis un redémarrage (runbook, section 11) ;
  - le secret ne figure dans aucun artefact versionné : ni dépôt, ni image (vérifié en CI), ni définition de tâche.
- **Plus difficile** :
  - chaque client doit porter la clé : Locust, `velov.replay`, le job CI de l'image et la commande de vérification
    du runbook ont été adaptés ;
  - un test de charge doit tourner avec `RATE_LIMIT_PER_MINUTE=0`, sinon il mesure des 429.
- **À surveiller** :
  - **sur Fargate, l'API est en HTTP** : la clé passe en clair entre le poste et la tâche. C'est acceptable pour
    une tâche de TP filtrée sur l'IP de la salle et démontée le jour même. En production, un ALB avec certificat
    ACM terminerait TLS (déjà chiffré au niveau pic dans [couts.md](../couts.md)) ;
  - le compteur de débit de l'API est celui d'un process : avec N tâches ou N workers, la limite effective est N
    fois plus haute. Sur la VM, Nginx tient un compteur **partagé** par clé (`limit_req`, 20 req/s, burst 40) :
    c'est lui qui fait foi derrière le proxy. Sur Fargate sans ALB, seul le compteur de l'API existe.
- **Clé unique, rotation en deux temps** :
  - rotation **planifiée** : `API_KEY` prend la nouvelle valeur et `API_KEY_PREVIOUS` garde l'ancienne, toutes deux
    acceptées. Le compteur `velov_api_key_previous_total` dit quand plus personne n'utilise l'ancienne ; on retire
    alors `API_KEY_PREVIOUS`. Aucun client n'est coupé ;
  - rotation **après une fuite** : on ne pose pas `API_KEY_PREVIOUS`. L'ancienne clé est refusée tout de suite,
    et tous les clients sont coupés jusqu'à ce qu'ils aient la nouvelle : c'est voulu.

## Ce qui ferait changer d'avis

- **Des utilisateurs finaux**, par exemple des abonnés qui interrogent l'API depuis l'application. Un secret
  embarqué dans un client mobile est extractible, et il faut alors une identité par usager : OAuth2 / OIDC (option B).
- **Un client mobile ou tiers hors de notre contrôle** : même raison. Au minimum, une clé par client pour pouvoir
  en révoquer une sans couper les autres.
- **Plus de 2 tâches ou un trafic > 20 req/s** : la limite de débit doit passer dans un compteur partagé (ALB + WAF
  rate-based rule, ou Redis), et TLS dans un ALB.
- **Des données personnelles dans le pipeline** (trajets des abonnés, model card section 6) : l'authentification ne
  suffit plus, il faut aussi une autorisation fine, une journalisation des accès, et TLS de bout en bout. mTLS
  (option C) est à considérer pour les appels de service à service.

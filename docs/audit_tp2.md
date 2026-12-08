# Audit : un Dockerfile écrit par une IA (TP2, exercice, IA imposée)

Fichier audité : `exercices/s2_audit/Dockerfile.ia` du dépôt du cours (branche `upstream/s7-prep`). Demande faite à
l'assistant : « Écris un Dockerfile pour mon API FastAPI qui sert un modèle scikit-learn. »

Le fichier n'est pas recopié tel quel dans ce dépôt. Sa ligne 20 contient une fausse clé que gitleaks signale, et
l'exception `.gitleaksignore` du cours vaut pour un commit du dépôt du cours, pas du nôtre. Il est reproduit
ci-dessous, avec la clé et le mot de passe masqués :

```dockerfile
 8  FROM python:latest
10  WORKDIR /app
12  COPY . .
14  RUN apt-get update && apt-get install -y build-essential curl git vim
16  RUN pip install --upgrade pip
17  RUN pip install fastapi uvicorn scikit-learn pandas joblib sqlalchemy psycopg2-binary
18  ENV PYTHONPATH=/app/src
20  ENV API_KEY=sk-prod-<masqué>
21  ENV DATABASE_URL=postgresql://admin:<masqué>@db.prod.interne:5432/velov
23  RUN python -m velov.data && python -m velov.train
25  EXPOSE 5000
27  CMD uvicorn velov.api.main:app --host 0.0.0.0 --port 8000 --reload
```

Grille : la checklist de S2, en 8 règles. Audit rédigé par un assistant (Claude Code), avec l'accord du binôme.

## 1. Ce qu'on a constaté en le construisant

Constaté le 08/12/2026 :
- **Construction** : contexte `git archive HEAD` de notre dépôt, donc sans `.env`, sans `.dockerignore`, en
  `linux/arm64`.
- **Résultat tel quel** : le build **échoue à la ligne 23** (`ModuleNotFoundError: No module named 'onnxruntime'`).
  La liste de dépendances tapée à la main ignore notre `requirements.txt`, et notre modèle est servi en ONNX
  depuis S5.
- **Inspection** : l'image a été reconstruite sans la ligne 23, pour examiner le reste.

| Vérification | Image du Dockerfile IA | Notre image (`velov-api-b04:760818a-arm64`) |
|---|---|---|
| Taille | **1,76 Go** | 342 Mo |
| Python | 3.15.2 (`latest` du jour) | 3.12 (`python:3.12-slim`) |
| FastAPI, NumPy | 0.165.2, 2.5.5 (dernières versions) | 0.142.2, 2.4.6 (épinglées, celles des tests) |
| Utilisateur | **root** (`Config.User` vide) | `app` (uid 10001) |
| Secrets dans `docker history --no-trunc` | **la clé `API_KEY` et le mot de passe `admin` de la base, en clair** | aucun |
| Outils présents | `gcc`, `git`, `vim`, `curl` | aucun des quatre |
| Contenu de `/app` | tout le dépôt : `.github/`, `deploy/`, `docs/`, `exercices/`, `loadtest/`, `.env.example`... | le paquet installé et `models/` |
| PID 1 | `sh` (uvicorn est le PID 7) | uvicorn |
| `docker stop` | 3,1 s | 0,3 s |
| Healthcheck | aucun | `/ready` |

**Sur le vrai poste, c'est pire.** Le dossier de travail contient un `.env` (ignoré par git : c'est là que vivent les
secrets). Sans `.dockerignore`, `COPY . .` l'aurait mis dans l'image.

## 2. Les problèmes, par gravité

| # | Ligne | Règle S2 | Risque concret | Correction |
|---|---|---|---|---|
| 1 | 20-21 `ENV API_KEY=...`, `ENV DATABASE_URL=postgresql://admin:...@db.prod.interne` | 6. Aucun secret dans l'image | La clé de production et le mot de passe de la base se lisent par `docker history` ou `docker inspect`, pour quiconque tire l'image (registre, CI, poste d'un stagiaire). Supprimer la variable dans une couche suivante n'y change rien. En plus, le mot de passe est faible (`admin...`) et la base de production est désignée en dur. | Rien dans le Dockerfile. Au démarrage, `env_file: .env` dans le compose (`.env` jamais versionné, `.env.example` sans valeur). Sur AWS, rôle de tâche et Secrets Manager (TP8). **Révoquer la clé** : elle a fuité dès la première poussée de l'image. |
| 2 | 12 `COPY . .` sans `.dockerignore` | 4. Un `.dockerignore` | Tout le dossier part dans l'image : `.git` (historique complet, y compris un secret qu'on croyait supprimé), données, `mlflow.db`, et le `.env` réel du poste (constaté : il existe). L'image grossit et le cache saute à chaque modification d'un fichier. | `.dockerignore` (`.git`, `.venv`, `.env`, `.env.*`, `data`, `mlruns`, `mlflow.db`, `tests`, `docs`...), puis copier seulement ce qui sert : `requirements*.txt`, `pyproject.toml`, `src/`. |
| 3 | 27 : pas de `USER`, l'API tourne en root | 5. Un utilisateur non-root | Une faille dans l'API ou une dépendance donne les droits root dans le conteneur, et on y trouve justement `gcc`, `git` et `curl` pour aller plus loin. | `useradd --system --uid 10001 app` puis `USER app` avant le `CMD`. |
| 4 | 8 `FROM python:latest` | 1. Image de base slim, version explicite | La base change sans prévenir : constaté, Python 3.15 au lieu de la 3.12 de nos tests. Le même Dockerfile donne une autre image d'un jour à l'autre. L'image complète pèse plus d'un gigaoctet et embarque des centaines de paquets, donc autant de CVE. | `FROM python:3.12-slim`, voire épinglée par digest. |
| 5 | 17 `pip install fastapi uvicorn scikit-learn ...` sans versions, et 23 entraînement dans l'image | 2. Dépendances épinglées, installées avant le code | Versions non reproductibles (FastAPI 0.165 au lieu de la 0.142 testée). Un modèle scikit-learn sérialisé n'est pas garanti d'une version mineure à l'autre. La liste oublie onnxruntime : constaté, le build échoue. Installées après `COPY . .`, les dépendances se réinstallent à chaque modification du code. | `COPY requirements.txt` puis `pip install -r requirements.txt` **avant** `COPY src`. Versions épinglées dans le fichier, celles de la CI. |
| 6 | 14 `apt-get install build-essential curl git vim` dans l'image finale | 3. Plusieurs étapes | Des outils de compilation et d'édition en production, soit une surface d'attaque et des centaines de Mo pour rien. Pas de nettoyage du cache apt non plus. | Multi-stage : une étape `builder` qui installe dans un venv, puis une image finale `python:3.12-slim` qui ne copie que `/opt/venv` et le modèle. Les wheels rendent `build-essential` inutile. |
| 7 | 27 `CMD uvicorn ... --reload` en forme shell | 7. CMD en JSON | PID 1 est `sh` (constaté), qui transmet mal les signaux : `docker stop` a pris 3,1 s contre 0,3 s chez nous, et ce peut aller jusqu'au `SIGKILL` à 10 s, avec des requêtes coupées à chaque déploiement. `--reload` est un mode de développement : un second processus surveille les fichiers et relance l'API en production. | `CMD ["uvicorn", "velov.api.main:app", "--host", "0.0.0.0", "--port", "8000"]`, sans `--reload`. |
| 8 | Pas de `HEALTHCHECK`, et `EXPOSE 5000` alors que l'API écoute sur 8000 | 8. Un healthcheck sur `/ready` | Docker et le compose ne savent pas si l'API sait prédire : un conteneur « up » peut servir des 503. L'`EXPOSE` faux trompe qui lit l'image, et un `-P` publierait le mauvais port. | `HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/ready')"` (pas de curl dans une image slim), et `EXPOSE 8000`. |

En plus : `RUN pip install --upgrade pip` (ligne 16) met une version de pip différente à chaque build, et
`PYTHONPATH=/app/src` (ligne 18) remplace l'installation du paquet. Notre image fait `pip install --no-deps .`.

## 3. Deuxième passe : ce qu'un assistant trouve, rate et invente

L'énoncé demande de comparer la liste faite sans assistant à celle d'un assistant (« Ce Dockerfile est-il prêt pour
la production ? Liste les problèmes par ordre de gravité. »). Ici, l'audit entier a été fait par un assistant : la
comparaison reste à faire en binôme. Deux points méritent d'être vérifiés à ce moment-là, parce qu'un assistant les
rate souvent :
- **Le `.env` réel du poste** : seule une vérification sur la machine le montre (`ls -a`), pas la lecture du
  Dockerfile.
- **L'échec du build sur notre dépôt** (onnxruntime) : seule la construction le révèle.

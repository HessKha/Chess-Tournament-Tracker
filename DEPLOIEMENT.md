# Transformer l'app en exécutable autonome
## (utilisable sur PC Windows ou téléphone Android/iOS via le réseau local)

---

## Option A — Exécutable Windows (.exe) avec PyInstaller

### Étape 1 — Prérequis (à faire une seule fois)

```cmd
pip install pyinstaller
```

### Étape 2 — Créer le fichier de lancement `run.py`

Créez un fichier `run.py` à la racine du projet (même dossier que `app.py`) :

```python
# run.py
import webbrowser, threading, time
from app import app

def open_browser():
    time.sleep(1.5)
    webbrowser.open('http://localhost:5000')

threading.Thread(target=open_browser, daemon=True).start()
app.run(host='0.0.0.0', port=5000, debug=False)
```

### Étape 3 — Générer l'exécutable

Depuis le dossier du projet :

```cmd
pyinstaller --onefile --noconsole --add-data "templates;templates" run.py
```

> `--onefile` : un seul fichier .exe
> `--noconsole` : pas de fenêtre noire
> `--add-data "templates;templates"` : inclut le dossier HTML

Le fichier `dist\run.exe` est créé.

### Étape 4 — Utilisation

Double-cliquer sur `dist\run.exe` → le navigateur s'ouvre automatiquement sur `http://localhost:5000`.

---

## Option B — Accès depuis un téléphone (même réseau Wi-Fi)

**Pas besoin d'exécutable séparé** — l'app Flask tourne déjà sur `0.0.0.0` (accessible sur le réseau local).

### Étape 1 — Trouver l'IP locale du PC

```cmd
ipconfig
```

Chercher **Adresse IPv4** (ex : `192.168.1.42`).

### Étape 2 — Lancer le serveur normalement

```cmd
python app.py
```

### Étape 3 — Ouvrir sur le téléphone

Sur le téléphone (connecté au même Wi-Fi), ouvrir le navigateur et aller sur :

```
http://192.168.1.42:5000
```

L'interface s'adapte automatiquement au format mobile (responsive).

---

## Option C — Application Android avec WebView (avancé)

Cette option crée une vraie app Android qui embarque le serveur Flask.

### Prérequis
- Python for Android / Buildozer **ou** utiliser **Kivy**
- Plus complexe, recommandé seulement si vous avez l'expérience Android.

**Alternative plus simple** : utiliser l'Option B (accès réseau local) depuis Chrome sur Android — l'expérience est quasi identique à une app native grâce au design responsive.

---

## Option D — Déploiement sur serveur web (accès depuis n'importe où)

Pour accéder depuis n'importe quel appareil sans être sur le même Wi-Fi.

### Solution simple : PythonAnywhere (gratuit)

1. Créer un compte sur [pythonanywhere.com](https://pythonanywhere.com)
2. Uploader `app.py`, `scraper.py`, `templates/`
3. Créer une Web App Flask pointant sur `app.py`
4. L'URL sera du type `https://monnom.pythonanywhere.com`

### Solution locale (réseau domestique) : exposer avec ngrok

```cmd
pip install pyngrok
```

Ajouter à `run.py` :
```python
from pyngrok import ngrok
public_url = ngrok.connect(5000)
print(f"Accès public : {public_url}")
```

→ Génère une URL temporaire `https://xxxx.ngrok.io` accessible de partout.

---

## Résumé des options

| Option | Plateforme | Complexité | Hors-ligne |
|---|---|---|---|
| A — .exe PyInstaller | PC Windows | ⭐ Facile | ✅ Oui |
| B — Accès réseau Wi-Fi | Tel + PC | ⭐ Très facile | ✅ Oui (réseau local) |
| C — App Android native | Android | ⭐⭐⭐ Difficile | ✅ Oui |
| D — Serveur en ligne | Tous | ⭐⭐ Moyen | ❌ Internet requis |

**Recommandé** : Option A pour PC, Option B pour téléphone.

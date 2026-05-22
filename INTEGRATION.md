# Guide d'Intégration — Plugin XTasks

Ce guide explique comment configurer et intégrer le plugin **XTasks** dans l'écosystème **XCore** et comment l'utiliser avec **XFlow**.

## ⚙️ Configuration du Plugin

La configuration principale se fait via le fichier `plugin.yaml` ou par des variables d'environnement.

### 1. Variables d'Environnement

| Variable | Description | Valeur par défaut |
|----------|-------------|-------------------|
| `TASK_MANAGER_DB_URL` | URL de connexion SQLAlchemy | `sqlite+aiosqlite:///./task_manager.db` |
| `LOG_LEVEL` | Niveau de log (DEBUG, INFO, etc.) | `INFO` |

### 2. Services Requis

Le plugin XTasks nécessite que les services suivants soient activés dans le noyau XCore :
- `db` : Un adaptateur SQL asynchrone.
- `cache` : Pour les statistiques du dashboard.
- `scheduler` : Pour la vérification automatique des tâches en retard (Overdue).

## 🚀 Installation & Déploiement

1. **Installation des dépendances** :
   ```bash
   pip install -r requirements.txt
   ```

2. **Chargement dans XCore** :
   Ajoutez le chemin du plugin dans votre configuration XCore ou utilisez la CLI :
   ```bash
   xcore plugins install ./app/XTasks
   ```

3. **Initialisation de la base de données** :
   Le plugin crée automatiquement les tables nécessaires lors du premier chargement via `on_load()`.

## 🔗 Intégration XFlow (Automation)

XTasks expose des actions IPC que vous pouvez appeler depuis vos workflows XFlow.

### Exemple : Créer une tâche automatiquement
**Action** : `task.create`
**Payload** :
```json
{
  "data": {
    "title": "Vérifier les logs serveurs",
    "description": "Une erreur 500 a été détectée",
    "priority": "high",
    "due_date": "2026-05-22T10:00:00Z"
  },
  "user_id": "system_monitor"
}
```

### Exemple : Assigner une équipe
**Action** : `task.assign`
**Payload** :
```json
{
  "task_id": "UUID_DE_LA_TACHE",
  "user_ids": ["user_abc", "user_xyz"]
}
```

## 📡 Événements Émis

Vous pouvez écouter ces événements dans d'autres plugins pour réagir aux changements :

- `task.created` : Déclenché à la création.
- `task.status_changed` : Déclenché lors d'un changement d'état.
- `task.overdue` : Déclenché par le scheduler quand une date limite est dépassée.

---

## 🛠 Support technique

Pour toute question sur l'intégration, contactez l'équipe **XCore** ou référez-vous au fichier `contributor.yaml`.

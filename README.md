# XTasks — Enterprise Task Management Plugin

[![XCore Framework](https://img.shields.io/badge/XCore-v2.0-blue)](https://github.com/traoreera/XTasks)
[![Python](https://img.shields.io/badge/Python-3.9+-green)](https://www.python.org/)

**XTasks** est un plugin de gestion de tâches robuste pour l'écosystème **XCore**. Il permet de planifier, d'assigner et de suivre les tâches métier avec une intégration profonde dans les workflows automatisés via **XFlow**.

## 🚀 Fonctionnalités Clés

- **Cycle de Vie Complet** : Workflow structuré (`TODO` → `PROGRESS` → `REVIEW` → `DONE`) avec gestion des blocages et annulations.
- **Collaboration temps réel** : Multi-assignation d'utilisateurs, commentaires et tags.
- **Intégration XFlow** : Entièrement pilotable via IPC pour des automatisations complexes.
- **Vérification Overdue** : Système de rappel automatique pour les échéances dépassées.
- **Tableau de Bord** : Statistiques détaillées sur la charge de travail et la productivité.

## 🛠 Architecture & Stack

- **Framework** : FastAPI (pour les endpoints HTTP)
- **Base de données** : SQLAlchemy 2.0 (Async) avec support SQLite/PostgreSQL
- **Validation** : Pydantic v2
- **Scheduler** : Intégration native avec le SchedulerService de XCore

## 📂 Structure du Projet

```text
src/
├── main.py          # Point d'entrée du plugin (Classe Plugin)
├── ipc.py           # Définition des actions IPC (XFlow)
├── models/          # Modèles SQLAlchemy (Task, Comment, etc.)
├── repositories/    # Couche d'accès aux données
├── routes/          # Endpoints API FastAPI
├── schemas/         # Modèles Pydantic v2
└── services/        # Logique métier et événements
```

## ⚙️ Configuration

Le plugin utilise des variables d'environnement définies dans `plugin.yaml` :

- `TASK_MANAGER_DB_URL` : URL de connexion à la base de données.
- `TIMEOUT_SECONDS` : Délai d'exécution maximal des actions.

## 📡 Intégration XFlow (IPC)

| Action | Description | Paramètres clés |
|--------|-------------|-----------------|
| `task.create` | Créer une tâche | `title`, `priority`, `due_date` |
| `task.assign` | Assigner des membres | `task_id`, `user_ids` |
| `task.change_status` | Modifier l'état | `task_id`, `status` |
| `task.state` | Stats dashboard | `user_id` (optionnel) |

## 📦 Installation

```bash
# Installer les dépendances
pip install -r requirements.txt

# Charger le plugin dans XCore
xcore plugin load /path/to/XTasks
```

## 👥 Contributeurs

Voir le fichier [contributor.yaml](./contributor.yaml) pour la liste complète.

---
Développé avec ❤️ par la **XCore Team** & **Eliezer Traore**.

# Intégration XFlow — Plugin XTasks

Plugin de gestion des tâches entreprise : planification, assignation et suivi d'avancement.

## ⚡ Actions IPC

| Action | Qualified Name | Entrée (Payload) | Sortie |
| :--- | :--- | :--- | :--- |
| **Create Task** | `task.create` | `TaskCreate` | `{"data": TaskOut}` |
| **Change Status** | `task.change_status` | `{"task_id": string, "status": string}` | `{"data": TaskOut}` |
| **Assign** | `task.assign` | `{"task_id": string, "user_ids": array}` | `{"assigned": array, "skipped": array}` |
| **State** | `task.state` | `{"user_id": string}` | `{"data": DashboardStats}` |

---

## 📦 Détail des Objets (Schemas)

### `TaskOut`
L'objet représentant une tâche complète.
- `id`: (string) ID unique (UUID).
- `title`: (string) Titre de la tâche.
- `description`: (string, optionnel) Description longue.
- `priority`: (string) `low`, `medium`, `high`, `critical`.
- `status`: (string) `todo`, `progress`, `review`, `blocked`, `done`, `cancelled`, `archived`.
- `progress`: (int) Pourcentage d'avancement (0-100).
- `due_date`: (datetime, optionnel) Date limite.
- `created_by`: (string) ID de l'utilisateur créateur.
- `assignees`: (array[`AssigneeOut`]) Liste des personnes assignées.
- `tags`: (array[string]) Liste d'étiquettes.

### `TaskCreate`
- `title`: (string, requis) Titre.
- `description`: (string, optionnel) Description.
- `priority`: (string) Défaut: `medium`.
- `due_date`: (datetime, optionnel).
- `assignee_ids`: (array[string]) Liste des UUIDs des utilisateurs à assigner dès la création.

### `DashboardStats`
- `open_tasks`: (int) Nombre de tâches non terminées.
- `done_tasks`: (int) Nombre de tâches terminées.
- `overdue_tasks`: (int) Nombre de tâches en retard.
- `load_by_user`: (dict) Mapping `{ "user_id": nombre_de_tâches_actives }`.

## 📡 Événements (Event Bus)

- `task.created`: `{ "task_id", "title", "assignees", "type": "created" }`.
- `task.status_changed`: `{ "task_id", "old_status", "new_status", "changed_by" }`.
- `task.overdue`: `{ "count", "tasks": [...] }`.
- `ext.notification.send` (Émis) : Utilisé pour notifier les assignés.

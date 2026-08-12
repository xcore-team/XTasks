# Plugin xtasks

Plugin xcore de gestion des tâches enterprise — multi-tenant, multi-assignement,
workflow de statut, commentaires, journal d'activité, dashboard KPIs, archivage,
cron, notifications temps réel via xpulse.

---

## Table des matières

1. [Architecture](#architecture)
2. [Modèle de données](#modèle-de-données)
3. [Workflow de statut](#workflow-de-statut)
4. [API HTTP](#api-http)
5. [IPC (inter-plugin)](#ipc-inter-plugin)
6. [Événements xcore](#événements-xcore)
7. [Notifications xpulse](#notifications-xpulse)
8. [Services cron](#services-cron)
9. [Administration](#administration)
10. [Configuration (plugin.yaml)](#configuration-pluginyaml)
11. [Migrations Alembic](#migrations-alembic)
12. [Installation dans l'hôte](#installation-dans-lhôte)

---

## Architecture

```
app/tasks/
├── plugin.yaml              # manifest xcore
├── alembic.ini
├── migrations/
│   └── versions/
│       └── 0001_initial.py
└── src/
    ├── main.py              # classe Plugin (entry_point)
    ├── models/
    │   ├── base.py          # ModelBase, TenantMixin
    │   ├── enums.py         # TaskStatus, TaskPriority, TaskType, ActivityAction…
    │   └── task.py          # Task, TaskAssignee, TaskComment, TaskWatcher, TaskActivity
    ├── repositories/
    │   ├── task.py          # TaskRepository
    │   ├── comment.py       # TaskCommentRepository
    │   ├── activity.py      # TaskActivityRepository
    │   └── admin.py         # AdminTaskRepository (cross-tenant)
    ├── schemas/
    │   ├── task.py          # TaskCreate, TaskUpdate, TaskResponse, TaskFilter…
    │   ├── comment.py       # CommentCreate, CommentResponse…
    │   ├── activity.py      # ActivityFilter, ActivityResponse…
    │   ├── dashboard.py     # TaskDashboard, KPIs
    │   └── query.py         # Pydantic query params (TaskListQuery, PurgeQuery…)
    ├── services/
    │   ├── task_service.py      # logique métier principale
    │   ├── cron_service.py      # jobs planifiés
    │   ├── notifications.py     # PulseNotifier (bridge xpulse)
    │   ├── admin_service.py     # SuperAdminService (cross-tenant)
    │   ├── tenant_admin_service.py  # TenantAdminService (un tenant)
    │   └── exceptions.py
    └── routes/
        ├── tasks.py         # CRUD tâches
        ├── comments.py      # commentaires
        ├── activity.py      # journal d'activité
        ├── dashboard.py     # KPIs
        ├── admin.py         # admin tenant
        ├── super_admin.py   # super-admin cross-tenant
        └── deps.py          # factories de service, extraction tenant/actor
```

**Flux de requête :**
```
HTTP → routes/*.py → task_service.py → repositories/*.py → DB
                   ↓
              PulseNotifier → ext.notification.publish/broadcast → xpulse → SSE
                   ↓
              ws.broadcast → WebSocket
```

---

## Modèle de données

### Table `tasks`

| Colonne | Type | Description |
|---|---|---|
| `id` | Integer PK | Auto-incrémenté |
| `tenant_id` | String(36) | Isolation multi-tenant (requis) |
| `title` | String(200) | Titre (requis) |
| `description` | Text | Détail (optionnel) |
| `type` | String(50) | `task` \| `bug` \| `feature` \| `review` (défaut : `task`) |
| `category` | String(100) | Catégorie libre |
| `tags` | JSON | Liste de libellés |
| `project_id` | String(36) | Contexte projet |
| `branch_id` | String(36) | Contexte branche |
| `related_module` | String(100) | Module applicatif lié |
| `parent_task_id` | Integer FK | Sous-tâche (auto-référentiel) |
| `assignor_id` | String(36) | Créateur / donneur d'ordre |
| `status` | String(20) | Voir [workflow](#workflow-de-statut) |
| `priority` | String(20) | `low` \| `normal` \| `high` \| `critical` |
| `start_date` | DateTime tz | Date de début |
| `due_date` | DateTime tz | Échéance (indexée) |
| `completed_date` | DateTime tz | Remplie automatiquement à `completed` |
| `is_archived` | Boolean | Archivée (défaut : false) |
| `archived_at` | DateTime tz | Date d'archivage |
| `archived_by` | String(36) | Acteur de l'archivage |
| `estimated_hours` | Float | Estimation temps (> 0) |
| `spent_hours` | Float | Temps passé (≥ 0, défaut : 0) |
| `progress` | Integer | 0–100 (mis à 100 à `completed`) |
| `steps` | JSON | `[{id, text, completed, order}]` |
| `extra_metadata` | JSON | Données libres |

### Table `task_assignees` — multi-assignement

Un utilisateur peut être assigné qu'une seule fois à la même tâche.
Contrainte unique `(task_id, user_id)`.

| Colonne | Type |
|---|---|
| `task_id` | FK → tasks.id CASCADE |
| `user_id` | String(36) |
| `tenant_id` | String(36) |
| `role` | String(50) nullable — `lead`, `reviewer`, `contributor` |

### Table `task_comments` — soft-delete

| Colonne | Type |
|---|---|
| `task_id` | FK → tasks.id CASCADE |
| `author_id` | String(36) |
| `content` | Text |
| `edited_at` | DateTime tz nullable |
| `is_deleted` | Boolean (défaut : false) |

### Table `task_watchers`

Abonnés aux notifications. Les assignés et l'assignor sont ajoutés
automatiquement à la création. Contrainte unique `(task_id, user_id)`.

### Table `task_activities` — journal d'audit

Chaque opération génère une entrée immuable.

| Colonne | Exemple |
|---|---|
| `actor_id` | user_id ou `"system"` (cron) |
| `action` | `created`, `status_changed`, `field_updated`, `commented`… |
| `field` | `status`, `due_date`, `assignees`… |
| `old_value` | `{"value": "pending"}` |
| `new_value` | `{"value": "in_progress"}` |
| `note` | Raison libre ou id du commentaire |

---

## Workflow de statut

```
pending ──► in_progress ──► completed
   │              │
   │         blocked ──► in_progress
   │              │
   └──────────────┴──► cancelled  (terminal)
```

Les transitions invalides lèvent `InvalidStatusTransitionError` (HTTP 422).
L'admin peut forcer n'importe quelle transition via `PATCH /xtasks/admin/tasks/{id}/force-status`.

---

## API HTTP

Toutes les routes sont préfixées `/xtasks`.

> **Choix d'ownership (audit xtasks Constat 9)** — `xtasks:tasks:write`/
> `xtasks:tasks:delete` autorisent la modification/suppression de
> **n'importe quelle tâche du tenant**, pas seulement celles où l'acteur est
> `assignor_id` ou membre de `assignees`. Ce n'est pas un oubli : c'est le
> même modèle que le reste de la plateforme (l'autorisation fine vient du
> RBAC/`xauth`, pas d'une vérification applicative par ressource) — à la
> différence volontaire des commentaires, où `edit_comment`/`delete_comment`
> imposent bien `author_id == actor_id`, car un commentaire est perçu comme
> une propriété individuelle plutôt qu'une ressource d'équipe. Si un besoin
> de granularité "mes tâches uniquement" apparaît, introduire un grant dédié
> (`xtasks:tasks:write:own`) plutôt que d'ajouter une vérification implicite
> ici.

### Tâches

| Méthode | Chemin | Permission | Description |
|---|---|---|---|
| GET | `/` | `xtasks:tasks:read` | Liste + filtres + pagination |
| POST | `/` | `xtasks:tasks:write` | Créer une tâche |
| GET | `/{task_id}` | `xtasks:tasks:read` | Détail |
| PATCH | `/{task_id}` | `xtasks:tasks:write` | Modifier |
| DELETE | `/{task_id}` | `xtasks:tasks:delete` | Supprimer |
| PATCH | `/{task_id}/status` | `xtasks:tasks:write` | Changer le statut |
| PATCH | `/{task_id}/progress` | `xtasks:tasks:write` | Mettre à jour la progression |

**Paramètres de filtrage (GET `/`) :**

```
status, priority, assigneeId, assignorId, projectId, branchId,
relatedModule, type, category, overdueOnly,
page (défaut 1), limit (défaut 20), sort, order (asc|desc)
```

### Commentaires

| Méthode | Chemin | Description |
|---|---|---|
| GET | `/{task_id}/comments/` | Liste paginée |
| POST | `/{task_id}/comments/` | Ajouter |
| PATCH | `/{task_id}/comments/{comment_id}` | Modifier (auteur uniquement) |
| DELETE | `/{task_id}/comments/{comment_id}` | Soft-delete (auteur uniquement) |

### Journal d'activité

| Méthode | Chemin | Description |
|---|---|---|
| GET | `/{task_id}/activity` | Historique filtré |

Paramètres : `actorId`, `action`, `field`, `after`, `before`, `page`, `limit`

### Dashboard

| Méthode | Chemin | Description |
|---|---|---|
| GET | `/dashboard` | KPIs du tenant |

Réponse `TaskDashboard` :
```json
{
  "totalTasks": 42,
  "activeTasks": 18,
  "overdueTasks": 3,
  "completedThisMonth": 12,
  "cancelledThisMonth": 1,
  "byStatus": { "pending": 5, "inProgress": 10, "blocked": 3, "completed": 22, "cancelled": 2 },
  "byPriority": { "low": 4, "normal": 20, "high": 15, "critical": 3 },
  "avgProgress": 61.4,
  "totalEstimatedHours": 320.0,
  "totalSpentHours": 198.5,
  "onTimeCompletionRate": 0.83,
  "workload": [{ "userId": "...", "taskCount": 5, "totalSpentHours": 22.0 }],
  "tasksByProject": { "proj-1": 15, "proj-2": 27 }
}
```

### Administration tenant (`/xtasks/admin`)

Permission requise : `xtasks:admin`

| Méthode | Chemin | Description |
|---|---|---|
| GET | `/overview` | Métriques du tenant |
| GET | `/audit/{actor_id}` | Actions d'un utilisateur |
| PATCH | `/tasks/{task_id}/force-status` | Forcer un statut (bypass workflow) |
| POST | `/tasks/bulk-reassign` | Réassignation en masse |
| POST | `/archive/completed` | Archiver tâches terminées > N jours |
| POST | `/archive/batch` | Archiver une liste précise |
| POST | `/archive/{task_id}/restore` | Désarchiver |
| DELETE | `/purge/archived` | Hard-delete des archivées (dryRun disponible) |
| DELETE | `/purge/comments` | Purge commentaires soft-deletés |
| GET | `/export` | Export plat JSON/CSV |

### Super-admin cross-tenant (`/xtasks/super-admin`)

Permission requise : `admin:*`

| Méthode | Chemin | Description |
|---|---|---|
| GET | `/stats` | KPIs agrégés tous tenants |
| GET | `/tenants` | Vue par tenant (triée par retards) |
| GET | `/tenants/{tenant_id}` | Vue détaillée d'un tenant |
| POST | `/tenants/{tenant_id}/archive/completed` | Archive pour un tenant |
| POST | `/tenants/{tenant_id}/archive/{task_id}/restore` | Désarchive |
| DELETE | `/tenants/{tenant_id}/purge/archived` | Purge un tenant |
| DELETE | `/purge/archived/all` | Purge tous les tenants |
| DELETE | `/purge/comments` | Purge commentaires (tous tenants ou un seul) |
| GET | `/tenants/{tenant_id}/export` | Export d'un tenant |
| GET | `/audit/{actor_id}` | Audit d'un acteur (tous tenants) |

---

## IPC (inter-plugin)

Appels depuis un autre plugin :

```python
# Liste des tâches d'un tenant
result = await self.ctx.ipc.call("xtasks", "xtasks.list", {
    "tenant_id": "tid-123",
    "page": 1,
    "per_page": 20,
})

# Détail d'une tâche
result = await self.ctx.ipc.call("xtasks", "xtasks.get", {
    "task_id": 42,
    "tenant_id": "tid-123",
})

# Créer une tâche
result = await self.ctx.ipc.call("xtasks", "xtasks.create", {
    "tenant_id": "tid-123",
    "title": "Ma tâche",
    "assignor_id": "user-1",
    "assignees": [{"user_id": "user-2", "role": "lead"}],
    "priority": "high",
})

# Changer le statut (avec validation workflow)
result = await self.ctx.ipc.call("xtasks", "xtasks.update_status", {
    "task_id": 42,
    "tenant_id": "tid-123",
    "status": "in_progress",
    "actor_id": "user-1",
})
```

---

## Événements xcore

### Émis par xtasks

| Événement | Payload | Déclencheur |
|---|---|---|
| `xtasks.task.overdue` | `task_id, tenant_id, title, due_date, assignor_id, assignee_ids` | Cron horaire |
| `xtasks.task.due_soon` | `task_id, tenant_id, title, due_date, hours_remaining, assignor_id, assignee_ids` | Cron horaire |
| `xtasks.task.stale` | `task_id, tenant_id, title, status, assignor_id, inactive_since` | Cron quotidien |
| `xtasks.digest.ready` | `tenant_id, date, overdue, blocked, completed_yesterday, in_progress` | Cron quotidien |

### Écoutés par xtasks

| Événement | Action |
|---|---|
| `xauth.tenant.deleted` | Archive toutes les tâches du tenant |
| `xtasks.task.overdue` | Relayé vers xpulse (notification watchers) |

---

## Notifications xpulse

Le `PulseNotifier` (`services/notifications.py`) émet des événements xpulse
en fire-and-forget. Une panne xpulse/Redis ne fait jamais échouer l'opération.

### Canaux Redis

- `"notification"` — personnel, filtré par `user_id` (SSE individuel)
- `"tenant-{tenant_id}"` — broadcast à tous les membres abonnés du tenant

### Tableau des notifications

| Déclencheur | Canal | Destinataires | `event_type` |
|---|---|---|---|
| Tâche créée | `notification` | Chaque assigné | `task.assigned` |
| Tâche créée | `tenant-{id}` | Tout le tenant | `task.created` |
| Tâche modifiée (champs) | `notification` | Watchers (sauf acteur) | `task.updated` |
| Échéance modifiée | `notification` | Watchers (sauf acteur) | `task.due_date_changed` |
| Assignés ajoutés | `notification` | Nouveaux assignés | `task.assigned` |
| Assignés retirés | `notification` | Retirés | `task.unassigned` |
| Statut changé | `notification` | Watchers (sauf acteur) | `task.status_changed` |
| Statut → `completed` | `tenant-{id}` | Tout le tenant | `task.completed` |
| Tâche supprimée | `notification` | Watchers (sauf acteur) | `task.deleted` |
| Commentaire ajouté | `notification` | Watchers (sauf auteur) | `task.comment` |
| Cron : en retard | `notification` | Tous les watchers | `task.overdue` |
| Cron : due bientôt | `notification` | Tous les watchers | `task.due_soon` |
| Cron : stale | `notification` | Assignor uniquement | `task.stale` |
| Cron : digest | `tenant-{id}` | Tout le tenant | `task.digest` |

---

## Services cron

`TaskCronService` est instancié dans `Plugin.on_start` et enregistré
sur le scheduler xcore.

| Job | Fréquence | Description |
|---|---|---|
| `sweep_overdue` | Toutes les heures | Détecte les tâches en retard, notifie les watchers |
| `sweep_due_soon` | Toutes les heures | Rappel avant échéance (fenêtre configurable) |
| `sweep_stale` | Quotidien | Tâches inactives depuis N jours, alerte l'assignor |
| `daily_digest` | Quotidien | Résumé par tenant (retards, bloquées, complétées hier) |

Les jobs sont déduplicés : un seul marquage par tâche par jour
(vérifié via `task_activities`).

---

## Administration

### Deux niveaux d'admin

**`TenantAdminService`** — scoped à un seul tenant (le tenant du user connecté)

```python
svc = TenantAdminService(db, tenant_id)

await svc.overview()                         # métriques du tenant
await svc.actor_audit("user-123")            # actions d'un user
await svc.force_status(task_id, "completed", actor_id, reason="Admin override")
await svc.bulk_reassign([1,2,3], from_user, to_user, actor_id)
await svc.archive_completed(actor_id, older_than_days=30)
await svc.archive_batch([1,2,3], actor_id)
await svc.restore_task(task_id, actor_id)
await svc.purge_archived(actor_id, archived_older_than_days=90, dry_run=True)
await svc.purge_soft_deleted_comments(older_than_days=180, dry_run=False)
await svc.export_tasks(status="completed", include_archived=True)
```

**`SuperAdminService`** — cross-tenant, sans contrainte de tenant

```python
svc = SuperAdminService(db)

await svc.global_stats()
await svc.list_tenants_summary()
await svc.tenant_overview("tid-123")
await svc.archive_completed("tid-123", actor_id, older_than_days=30)
await svc.restore_task(task_id, "tid-123", actor_id)
await svc.purge_archived("tid-123", actor_id, dry_run=True)
await svc.purge_all_tenants_archived(actor_id)
await svc.purge_soft_deleted_comments(tenant_id=None)  # tous les tenants
await svc.export_tasks("tid-123")
await svc.actor_audit("user-123", tenant_id=None)       # tous les tenants
```

### `dry_run`

`purge_archived` et `purge_soft_deleted_comments` acceptent `dry_run=True` :
retourne le nombre d'entrées qui seraient supprimées sans exécuter le DELETE.

---

## Configuration (plugin.yaml)

```yaml
config:
  archive_after_days: 30       # délai cron archivage auto
  purge_after_days: 90         # délai purge archivées
  purge_comments_after_days: 180
  due_soon_hours: 24           # fenêtre rappel due_soon
  stale_days: 5                # inactivité avant alerte stale
  default_page_size: 20
  max_page_size: 100
  max_assignees: 50
```

Les valeurs `due_soon_hours` et `stale_days` sont lues dans `Plugin.on_start`
via `self.ctx.config` et passées à `TaskCronService`.

### RBAC

| Grant | Tenant grantable | Usage |
|---|---|---|
| `xtasks:tasks:read` | oui | Lire les tâches |
| `xtasks:tasks:write` | oui | Créer, modifier, commenter |
| `xtasks:tasks:delete` | oui | Supprimer |
| `xtasks:admin` | oui | Administration tenant |

---

## Migrations Alembic

```bash
# Depuis app/tasks/
alembic upgrade head       # appliquer toutes les migrations
alembic downgrade -1       # rollback d'une révision
alembic current            # révision active

# Générer une migration après modification du modèle
alembic revision --autogenerate -m "add_xxx_field"
```

En production, xcore passe la connexion active via
`context.config.attributes["connection"]` — aucune URL à configurer.

### Révisions

| ID | Description |
|---|---|
| `0001_initial` | Création de toutes les tables (tasks, task_assignees, task_comments, task_watchers, task_activities) avec index et contraintes |

---

## Installation dans l'hôte

1. Copier `app/tasks/` dans `../auth/app/xtasks/`
2. Enregistrer le plugin dans `../auth/kernel.py` :
   ```python
   kernel.load_plugin("app/xtasks")
   ```
3. Signer si nécessaire :
   ```bash
   python kernel.py  # génère la signature trusted
   ```
4. Appliquer les migrations :
   ```bash
   cd app/xtasks && alembic upgrade head
   ```
5. Démarrer :
   ```bash
   make run
   ```

### Dépendances requises

- Plugin `auth` ≥ 1.0.0
- Service `db` (SQLAlchemy async)
- Service `ext.websocket` (optionnel — WebSocket temps réel)
- Plugin `xpulse` (optionnel — notifications SSE)
- Service `scheduler` (optionnel — jobs cron)

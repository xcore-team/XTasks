# Intégrations — Plugin xtasks

Ce document décrit comment `xtasks` s'intègre avec les autres plugins
du runtime xcore : quels IPC il consomme, quels événements il écoute
et quels événements il émet à destination de chaque plugin.

> **État réel vs documenté (audit xtasks Constat 2)** — un `grep` exhaustif
> sur `ipc.call`/`ctx.ipc` dans `src/` ne trouve que le relais
> `xpulse.notify` (section xpulse) et `xauth.tenant.deleted` en écoute
> (section 1). **Les sections 1 (hors écoute d'événement), 3 (xflow) et 4
> (company) ci-dessous décrivent une intégration prévue, jamais
> implémentée** — aucun appel `xauth.log_event`/`xauth.has_permission`/
> `xauth.get_user`/`xauth.get_tenant`/`xauth.users.list.tenant`,
> `company.get`/`company.members.list`/`company.branches.list`, ni
> `xflow.trigger` n'existe dans le code. `plugin.yaml` ne déclare d'ailleurs
> que `xpulse.publish`/`xpulse.broadcast` comme IPC sortants autorisés —
> ces appels seraient probablement refusés par le moteur de permissions IPC
> même s'ils étaient implémentés demain. Chaque bloc de code Python de ces
> trois sections est un exemple d'intention, pas un extrait du dépôt.
> Conséquence concrète la plus significative : **aucune action xtasks
> n'atteint le journal d'audit centralisé de xauth** — seul le journal
> local `task_activities` (invisible hors du plugin) trace les actions.

---

## Carte d'intégration

```
          ┌──────────────────────────────────────────────────────────┐
          │                      xtasks                              │
          │                                                          │
          │  routes → task_service → repositories → DB              │
          │                ↓                                         │
          │          PulseNotifier ──► ext.notification.* ──► xpulse│
          │                ↓                                         │
          │          ctx.ipc.call ──► xauth / company / xflow       │
          │                ↓                                         │
          │          ctx.events.emit ──► xflow triggers              │
          └──────────────────────────────────────────────────────────┘
                 ▲                    ▲
         xauth.tenant.deleted    xlicense middleware
         (archive tenant)        (bloque HTTP 402)
```

---

## 1. xauth ⚠️ (IPC sortants non implémentés — voir bandeau ci-dessus ; seule l'écoute de `xauth.tenant.deleted` est réelle)

**Relation :** xtasks dépend de xauth pour l'identité, le RBAC et l'audit.

### IPC consommés par xtasks

| Action | Quand | Payload |
|---|---|---|
| `xauth.verify_token` | Validation manuelle d'un JWT (hors middleware) | `{ "token": "<jwt>" }` |
| `xauth.has_permission` | Vérification programmatique d'un grant | `{ "user_id", "tenant_id", "permission" }` |
| `xauth.get_user` | Résolution email/nom dans les exports | `{ "user_id" }` |
| `xauth.get_tenant` | Résolution nom du tenant dans les exports super-admin | `{ "tenant_id" }` |
| `xauth.log_event` | Journaliser une action xtasks dans l'audit xauth | voir ci-dessous |
| `xauth.users.list.tenant` | Membres disponibles pour bulk-reassign | `{ "tenant_id": "<tid>" }` |

**Exemple `xauth.log_event` depuis xtasks :**

```python
await self.ctx.ipc.call("auth", "xauth.log_event", {
    "action": "xtasks.task.deleted",
    "tenant_id": tenant_id,
    "user_id": actor_id,
    "resource": "task",
    "resource_id": str(task_id),
    "metadata": {"title": task_title},
})
```

**Exemple `xauth.users.list.tenant` pour bulk-reassign :**

```python
result = await self.ctx.ipc.call("auth", "xauth.users.list.tenant", {
    "tenant_id": tenant_id,
})
member_ids = result.get("users", [])
```

### Événements xauth écoutés par xtasks

| Événement | Payload | Action dans xtasks |
|---|---|---|
| `xauth.tenant.deleted` | `{ "tenant_id" }` | Archive toutes les tâches du tenant (via `SuperAdminService.archive_completed`) |

**Souscription dans `Plugin.on_load` :**

```python
async def _subscribe_events(self):
    await self.ctx.events.subscribe(
        "xauth.tenant.deleted",
        self._on_tenant_deleted,
    )

async def _on_tenant_deleted(self, event):
    tenant_id = event.data.get("tenant_id")
    if tenant_id:
        svc = SuperAdminService(self._db, ws=self._ws, events=self.ctx.events)
        await svc.archive_completed(tenant_id, actor_id="system")
```

---

## 2. xpulse

**Relation :** xtasks envoie des notifications SSE via le bus d'événements.
Aucun appel IPC direct — tout passe par `ext.notification.publish` et
`ext.notification.broadcast` pour rester découplé de l'état de Redis.

### Canaux Redis utilisés

| Canal | Audience | Filtrage SSE |
|---|---|---|
| `"notification"` | Utilisateur précis | Filtré par `user_id` |
| `"tenant-{tenant_id}"` | Tous les membres abonnés du tenant | Aucun filtre |

### Événements émis vers xpulse

#### Notifications personnelles (`ext.notification.publish`)

```python
await self.ctx.events.emit("ext.notification.publish", {
    "user_id": "<uid>",
    "channels": ["notification"],
    "event_type": "task.assigned",
    "text": "Vous avez été assigné à la tâche « Fix bug #42 ».",
    "task_id": 42,
    "title": "Fix bug #42",
}, source="xtasks")
```

| `event_type` | Destinataires | Déclencheur |
|---|---|---|
| `task.assigned` | Nouveaux assignés | Création ou modification des assignés |
| `task.unassigned` | Assignés retirés | Modification des assignés |
| `task.updated` | Watchers (sauf acteur) | PATCH `/{task_id}` |
| `task.due_date_changed` | Watchers (sauf acteur) | Modification `due_date` |
| `task.status_changed` | Watchers (sauf acteur) | PATCH `/{task_id}/status` |
| `task.deleted` | Watchers (sauf acteur) | DELETE `/{task_id}` |
| `task.comment` | Watchers (sauf auteur) | POST `/{task_id}/comments/` |
| `task.overdue` | Tous les watchers | Cron `sweep_overdue` (horaire) |
| `task.due_soon` | Tous les watchers | Cron `sweep_due_soon` (horaire) |
| `task.stale` | Assignor uniquement | Cron `sweep_stale` (quotidien) |

#### Broadcasts tenant (`ext.notification.broadcast`)

```python
await self.ctx.events.emit("ext.notification.broadcast", {
    "channels": [f"tenant-{tenant_id}"],
    "event_type": "task.created",
    "text": "Nouvelle tâche créée : « Fix bug #42 ».",
    "task_id": 42,
    "tenant_id": tenant_id,
    "assignor_id": actor_id,
}, source="xtasks")
```

| `event_type` | Déclencheur |
|---|---|
| `task.created` | POST `/xtasks/` |
| `task.completed` | Statut → `completed` |
| `task.digest` | Cron `daily_digest` (quotidien) |

### Permissions requises dans `plugin.yaml`

```yaml
permissions:
  - resource: "xpulse.publish"
    actions: ["*"]
    effect: allow
  - resource: "xpulse.broadcast"
    actions: ["*"]
    effect: allow
```

---

## 3. xflow ⚠️ (non implémenté — voir bandeau ci-dessus)

**Relation :** bidirectionnelle. xflow peut déclencher des actions xtasks
comme étapes d'un workflow ; xtasks peut déclencher des workflows xflow
sur des événements clés.

### IPC xtasks exposés à xflow

xflow appelle ces actions comme `steps` d'un workflow :

```yaml
# Exemple de step xflow appelant xtasks
- name: create_onboarding_task
  plugin: xtasks
  action: xtasks.create
  payload:
    tenant_id: "{{ trigger.tenant_id }}"
    title: "Configurer l'environnement"
    assignor_id: "{{ trigger.owner_id }}"
    assignees:
      - user_id: "{{ trigger.new_member_id }}"
        role: "lead"
    priority: "high"
```

| Action IPC | Cas d'usage dans xflow |
|---|---|
| `xtasks.create` | Créer automatiquement des tâches (onboarding, sprint…) |
| `xtasks.update_status` | Faire avancer le statut depuis un step de workflow |
| `xtasks.list` | Condition "toutes les tâches d'un projet sont complétées" |
| `xtasks.get` | Lire les détails d'une tâche pour enrichir un step suivant |

### Appel xflow depuis xtasks

```python
# Déclencher un workflow de revue quand une tâche passe à "completed"
await self.ctx.ipc.call("xflow", "xflow.trigger", {
    "workflow_name": "task_completed_review",
    "payload": {
        "task_id": task_id,
        "tenant_id": self.tenant_id,
        "actor_id": actor_id,
    },
})
```

### Événements xtasks qui peuvent déclencher un workflow xflow

```python
# Dans xflow — abonnement à un événement xtasks
@event_bus.on("xtasks.task.overdue")
async def escalate_overdue(event):
    await xflow.trigger("escalation_flow", event.data)
```

| Événement xtasks | Workflow xflow suggéré |
|---|---|
| `xtasks.task.overdue` | Escalade automatique (notifier le manager) |
| `xtasks.task.stale` | Relance ou réassignation automatique |
| `xtasks.digest.ready` | Envoi d'email de synthèse quotidienne |

---

## 4. company ⚠️ (non implémenté — voir bandeau ci-dessus)

**Relation :** xtasks consomme company pour enrichir les données (noms,
membres, branches). Toujours optionnel — xtasks stocke les IDs sans FK.

### IPC consommés

```python
# Résolution du nom d'entreprise dans les exports super-admin
company = await self.ctx.ipc.call("company", "company.get", {
    "tenant_id": tenant_id,
})
company_name = company.get("name", tenant_id)

# Membres disponibles pour l'assignation
result = await self.ctx.ipc.call("company", "company.members.list", {
    "tenant_id": tenant_id,
})
members = result.get("members", [])

# Branches disponibles pour contexte de tâche
result = await self.ctx.ipc.call("company", "company.branches.list", {
    "tenant_id": tenant_id,
})
```

| Action | Quand l'utiliser |
|---|---|
| `company.get` | Export super-admin → nom de l'entreprise |
| `company.members.list` | Suggestion d'assignés, bulk-reassign cross-tenant |
| `company.branches.list` | Validation / auto-complétion de `branch_id` |

---

## 5. xlicense

**Relation :** passive côté xtasks. Le middleware xlicense contrôle
l'accès aux routes via HTTP 402. xtasks ne fait aucun appel à xlicense.

### Comportement

| État licence | Impact sur xtasks |
|---|---|
| `active` | Toutes les routes `/xtasks/*` accessibles |
| `trial` | Routes accessibles (selon quotas du plan) |
| `suspended` | HTTP 402 sur toutes les routes |
| `expired` | HTTP 402 sur toutes les routes |
| `revoked` | HTTP 402 sur toutes les routes |

Le passage de statut est géré par xlicense → xpulse → SSE tenant.
xtasks reçoit la notification via son abonnement au canal `tenant-{id}`
comme n'importe quel autre membre du tenant.

---

## Résumé des dépendances

```
xtasks
  ├── REQUIS    auth          identité, RBAC, JWT, audit
  ├── OPTIONNEL xpulse        notifications SSE temps réel
  ├── OPTIONNEL xflow         automatisation et orchestration
  ├── OPTIONNEL company       résolution des membres et branches
  └── PASSIVE   xlicense      contrôle d'accès via middleware
```

### Pattern de dégradation gracieuse

Tous les appels vers les plugins optionnels sont protégés :

```python
# xpulse — PulseNotifier absorbe les erreurs silencieusement
try:
    await self._events.emit("ext.notification.publish", {...})
except Exception as exc:
    logger.warning("PulseNotifier: %s", exc)

# xflow / company — vérifier la disponibilité avant d'appeler
if self.ctx.has_plugin("xflow"):
    await self.ctx.ipc.call("xflow", "xflow.trigger", {...})
```

Un plugin optionnel absent ou en panne ne doit jamais faire
échouer une opération xtasks.

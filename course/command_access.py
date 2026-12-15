"""ImageNexus public ABI. Keys match Flask rules, never user-supplied URLs."""
PUBLIC = {
    "GET setup": "setup-status", "POST setup": "setup",
    "POST register": "register", "POST login": "login",
    "POST reset-password": "reset-password",
}
SESSION = {
    "GET capabilities": "capabilities", "GET me": "me", "POST logout": "logout",
    "GET settings/me": "settings", "POST settings/me": "settings --apply",
    "POST settings/password": "password", "POST settings/recovery": "recovery-code",
    "POST settings/close": "close-account",
    "GET urgent": "urgent", "POST urgent/apply": "request-urgent",
    "GET storage": "storage", "POST files": "file-put",
    "GET files/<key>/download": "file-get", "POST files/<key>/verify": "file-verify",
    "POST files/<key>/remove": "file-remove",
    "POST folders": "folder-create", "POST folders/<key>/remove": "folder-remove",
    "POST gallery/folders": "album-create", "POST gallery/folders/<key>/remove": "album-remove",
    "GET gallery": "gallery", "POST gallery": "gallery-put",
    "GET gallery/<key>": "gallery-get", "POST gallery/<key>/remove": "gallery-remove",
    "GET jobs": "history", "POST jobs": "submit",
    "GET jobs/<key>": "detail", "GET jobs/<key>/events": "events",
    "GET jobs/<key>/tiles/<int:tile>": "tile", "POST jobs/<key>/verify": "verify",
    "POST jobs/<key>/rename": "rename",
    "GET jobs/<key>/download": "download",
    **{"POST jobs/<key>/" + action: action for action in ("pause", "resume", "cancel", "delete", "pin", "unpin")},
}
ADMIN = {
    "GET vault": "vault", "POST vault/<action>/<key>": "vault-action",
    "POST gallery/public": "gallery-public-put",
    "GET testing/catalog": "test-catalog",
    "POST testing/preview": "test-preview",
    "POST testing/run": "test-run",
    "GET testing/records": "test-records",
    "GET testing/records/<key>": "test-report",
    "GET testing/samples/<name>": "test-catalog",
    "GET testing/records/<key>/previews/<digest>": "test-report",
    "GET testing/records/<key>/watch": "test-watch",
    "POST testing/records/<key>/case": "test-case-add",
    "POST testing/records/<key>/unlist": "test-case-remove",
    "POST testing/<kind>/<key>/delete": "test-delete",
    "POST testing/<kind>/<key>/restore": "test-restore",
    "POST testing/records/<key>/stop": "test-stop",
    "POST invite": "invite", "GET urgent/manage": "manage-urgent",
    "POST urgent/manage": "manage-urgent", "GET settings/system": "settings --system",
    "POST settings/system": "settings --system --apply",
    "GET capacity": "capacity", "POST capacity": "capacity",
    "GET storage/<key>/<filename>": "allocation",
    "GET queue": "queue", "GET scheduler": "scheduler", "POST scheduler": "scheduler",
    "GET workers": "workers", "POST workers/<int:index>/hold": "hold",
    "POST workers/resize": "resize-workers",
    "POST slots": "slots", "POST route-goal": "goal", "GET memory": "memory",
    "GET memory/<int:pid>/pcb": "pcb", "GET jobs/<key>/jcb": "jcb",
    "GET health/history": "health", "GET performance": "performance",
    "POST jobs/demo": "demo", "GET jobs/<key>/usage": "usage",
    "POST jobs/<key>/terminate": "terminate",
    "GET photos": "photos", "GET photos/<int:number>": "photo",
    "GET replays": "replays", "GET replays/<name>": "replay",

}
ACCESS = {key: level for level, group in (("public", PUBLIC), ("session", SESSION),
                                         ("admin", ADMIN)) for key in group}


def capabilities(role):
    groups = [PUBLIC, SESSION]
    if role == "admin":
        groups.append(ADMIN)
    return [{"command": command, "operation": key, "access": ACCESS[key]}
            for group in groups for key, command in group.items()]

"""Bounded offline indexing for explicitly configured scheduled refreshes."""
from time import monotonic

from .catalog import SyncLease
from .clip_content import ClipContentSearch
from .desk import Desk
from .semantic_model import SemanticModel, SemanticModelError
from .semantic_search import SemanticSearch


def prepare_search(catalog, seconds=60):
    model = SemanticModel(catalog.data_dir)
    status = model.status()
    if status["model_state"] != "ready":
        return status
    lease = SyncLease(catalog.data_dir / "semantic-model")
    if not lease.acquire():
        return {"state": "already_running"}
    try:
        desk = Desk(catalog.data_dir, catalog)
        stills = SemanticSearch(catalog, model, desk_db=desk.db)
        pending = {"stills": stills, "clips": ClipContentSearch(desk, stills)}
        progress = {}
        deadline = monotonic() + seconds
        # Alternate between stills and movies so a long queue cannot starve either.
        while pending and monotonic() < deadline:
            for name, search in list(pending.items()):
                try:
                    progress[name] = search.prepare()
                except SemanticModelError as exc:
                    progress[name] = {"state": "error", "message": str(exc)}
                if progress[name]["state"] != "indexing":
                    del pending[name]
                if monotonic() >= deadline:
                    break
        return progress
    finally:
        lease.release()

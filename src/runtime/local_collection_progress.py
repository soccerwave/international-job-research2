"""Local collection progress; never implies vacancy closure."""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from src.runtime.local_outbox import atomic_write, canonical_bytes

class Progress:
    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {"countries":{}, "queue":{}}

    def save(self):
        atomic_write(self.path, canonical_bytes(self.data))

    def due(self, country, hours=24):
        value = self.data["countries"].get(country)
        return not value or datetime.now(timezone.utc) - datetime.fromisoformat(value) >= timedelta(hours=hours)

    def record(self, country, records, complete):
        for record in records:
            key = record["source"]["source_job_id"]
            if record["description"].get("full_jd"):
                self.data["queue"].pop(key, None)
            else:
                self.data["queue"][key] = record
        if complete:
            self.data["countries"][country] = datetime.now(timezone.utc).isoformat()
        self.save()

    def ordered_due(self, countries, hours=24):
        attempts = self.data.get("attempts", {})
        return sorted((c for c in countries if self.due(c, hours)),
                      key=lambda c: (c in self.data["countries"], attempts.get(c, "")))

    def attempted(self, country):
        self.data.setdefault("attempts", {})[country] = datetime.now(timezone.utc).isoformat()
        self.save()

    def pending(self, limit):
        return sorted(self.data["queue"].values(), key=lambda r: (r["dates"].get("deadline_at") or "9999", r["source"]["retrieved_at"]))[:limit]

    def resolved(self, record):
        self.data["queue"].pop(record["source"]["source_job_id"], None)
        self.save()

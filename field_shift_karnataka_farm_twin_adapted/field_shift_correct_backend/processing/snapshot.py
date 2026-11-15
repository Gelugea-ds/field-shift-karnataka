"""Integrity-checked JSON snapshots for repeatable offline analysis."""
import hashlib, json
from pathlib import Path
from datetime import datetime, timezone


def write_snapshot(payload: dict, path: str | Path) -> dict:
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    body=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
    digest=hashlib.sha256(body).hexdigest()
    envelope={"snapshot_version":"1.0","created_at":datetime.now(timezone.utc).isoformat(),
              "sha256":digest,"payload":payload}
    path.write_text(json.dumps(envelope,indent=2,ensure_ascii=False),encoding="utf-8")
    return {"path":str(path),"sha256":digest,"bytes":path.stat().st_size}


def read_snapshot(path: str | Path) -> dict:
    envelope=json.loads(Path(path).read_text(encoding="utf-8"))
    body=json.dumps(envelope["payload"],sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
    actual=hashlib.sha256(body).hexdigest()
    if actual != envelope.get("sha256"):
        raise ValueError("Snapshot checksum mismatch: file may be incomplete or modified")
    return envelope["payload"]

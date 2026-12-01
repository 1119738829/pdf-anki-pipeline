from __future__ import annotations

import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any


def _parse_legacy_col(cursor: sqlite3.Cursor) -> tuple[dict[int, str], dict[int, dict[str, Any]]]:
    row = cursor.execute("SELECT decks, models FROM col LIMIT 1").fetchone()
    if row is None:
        return {}, {}
    raw_decks, raw_models = row[0], row[1]
    if not raw_decks or not raw_models:
        return {}, {}
    decks_obj = json.loads(raw_decks)
    models_obj = json.loads(raw_models)
    decks_map = {int(deck_id): str(info.get("name", "")) for deck_id, info in decks_obj.items()}
    models_map: dict[int, dict[str, Any]] = {}
    for model_id, info in models_obj.items():
        fields = [str(field.get("name", "")) for field in sorted(info.get("flds", []), key=lambda item: item.get("ord", 0))]
        templates = []
        for tmpl in sorted(info.get("tmpls", []), key=lambda item: item.get("ord", 0)):
            templates.append({"name": str(tmpl.get("name", "")), "qfmt": str(tmpl.get("qfmt", "")), "afmt": str(tmpl.get("afmt", ""))})
        models_map[int(model_id)] = {
            "id": int(model_id),
            "name": str(info.get("name", "")),
            "type": int(info.get("type", 0)),
            "css": str(info.get("css", "")),
            "fields": fields,
            "templates": templates,
        }
    return decks_map, models_map


def _parse_modern_tables(cursor: sqlite3.Cursor) -> tuple[dict[int, str], dict[int, dict[str, Any]]]:
    decks_map: dict[int, str] = {}
    for deck_id, deck_name in cursor.execute("SELECT id, name FROM decks").fetchall():
        decks_map[int(deck_id)] = str(deck_name).replace("\x1f", "::")

    models_map: dict[int, dict[str, Any]] = {}
    for ntid, name, config in cursor.execute("SELECT id, name, config FROM notetypes").fetchall():
        fields = [
            str(row[0])
            for row in cursor.execute("SELECT name FROM fields WHERE ntid=? ORDER BY ord", (ntid,)).fetchall()
        ]
        templates = []
        for tmpl_name, tmpl_cfg in cursor.execute("SELECT name, config FROM templates WHERE ntid=? ORDER BY ord", (ntid,)).fetchall():
            cfg_len = len(tmpl_cfg) if isinstance(tmpl_cfg, (bytes, bytearray)) else 0
            templates.append({"name": str(tmpl_name), "qfmt": "", "afmt": "", "raw_config_len": cfg_len})
        model_type = 1 if isinstance(config, (bytes, bytearray)) and b"\x18\x01" in config else 0
        models_map[int(ntid)] = {
            "id": int(ntid),
            "name": str(name),
            "type": model_type,
            "css": "",
            "fields": fields,
            "templates": templates,
        }
    return decks_map, models_map


def read_sqlite_collection(db_path: Path, *, deck_prefix: str = "") -> dict[str, Any]:
    db_path = db_path.resolve()
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite collection not found: {db_path}")

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        cursor = conn.cursor()
        tables = {row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        decks_map, models_map = _parse_legacy_col(cursor)
        if (not decks_map or not models_map) and {"decks", "notetypes"}.issubset(tables):
            modern_decks, modern_models = _parse_modern_tables(cursor)
            if not decks_map:
                decks_map = modern_decks
            if not models_map:
                models_map = modern_models

        if deck_prefix:
            target_dids = {
                did
                for did, dname in decks_map.items()
                if dname == deck_prefix or dname.startswith(f"{deck_prefix}::")
            }
        else:
            target_dids = set(decks_map.keys())

        cards_rows = cursor.execute(
            "SELECT id, nid, did, ord, type, queue, due, ivl, reps, lapses FROM cards"
        ).fetchall()
        notes_rows = cursor.execute("SELECT id, guid, mid, mod, tags, flds, sfld FROM notes").fetchall()
    finally:
        conn.close()

    notes_by_id: dict[int, dict[str, Any]] = {}
    for nid, guid, mid, mod_ts, tags_str, flds_str, sfld in notes_rows:
        model_info = models_map.get(int(mid), {"name": f"Unknown({mid})", "fields": [], "type": 0, "css": "", "templates": []})
        field_values = str(flds_str).split("\x1f")
        field_names = list(model_info.get("fields", []))
        named_fields: dict[str, str] = {}
        for idx, val in enumerate(field_values):
            key = field_names[idx] if idx < len(field_names) else f"Field_{idx}"
            named_fields[key] = val
        notes_by_id[int(nid)] = {
            "nid": int(nid),
            "guid": str(guid),
            "mid": int(mid),
            "model_name": model_info.get("name", ""),
            "mod": int(mod_ts),
            "tags": [tag for tag in str(tags_str).strip().split() if tag],
            "raw_fields": field_values,
            "fields": named_fields,
            "sfld": str(sfld),
        }

    cards: list[dict[str, Any]] = []
    active_nids: set[int] = set()
    for cid, nid, did, card_ord, card_type, queue, due, ivl, reps, lapses in cards_rows:
        if int(did) not in target_dids:
            continue
        active_nids.add(int(nid))
        cards.append(
            {
                "cid": int(cid),
                "nid": int(nid),
                "did": int(did),
                "deck_name": decks_map.get(int(did), f"UnknownDeck({did})"),
                "ord": int(card_ord),
                "type": int(card_type),
                "queue": int(queue),
                "due": int(due),
                "ivl": int(ivl),
                "reps": int(reps),
                "lapses": int(lapses),
            }
        )

    filtered_notes = [notes_by_id[nid] for nid in sorted(active_nids) if nid in notes_by_id]
    filtered_decks = {did: decks_map[did] for did in sorted(target_dids) if did in decks_map}
    used_mids = {note["mid"] for note in filtered_notes}
    filtered_models = {mid: models_map[mid] for mid in sorted(used_mids) if mid in models_map}

    return {
        "source": str(db_path),
        "decks": filtered_decks,
        "models": filtered_models,
        "notes": filtered_notes,
        "cards": cards,
    }


def read_apkg_package(apkg_path: Path, *, deck_prefix: str = "") -> dict[str, Any]:
    apkg_path = apkg_path.resolve()
    if not apkg_path.exists():
        raise FileNotFoundError(f"APKG not found: {apkg_path}")

    with zipfile.ZipFile(apkg_path, "r") as zf:
        names = set(zf.namelist())
        db_entry = None
        for candidate in ("collection.anki21", "collection.anki2"):
            if candidate in names:
                db_entry = candidate
                break
        if db_entry is None:
            if "collection.anki21b" in names:
                raise RuntimeError("APKG uses zstd-compressed collection.anki21b without legacy collection.anki2/21.")
            raise RuntimeError(f"No Anki database found inside {apkg_path}")

        media_map: dict[str, str] = {}
        if "media" in names:
            raw_media = zf.read("media").decode("utf-8", errors="replace").strip()
            if raw_media.startswith("{"):
                parsed = json.loads(raw_media)
                media_map = {str(key): str(val) for key, val in parsed.items()}

        missing_zip_media = [key for key in media_map if key not in names]
        media_sizes: dict[str, int] = {}
        for zip_key, filename in media_map.items():
            if zip_key in names:
                media_sizes[filename] = zf.getinfo(zip_key).file_size

        with tempfile.TemporaryDirectory() as tmpdir:
            extracted_db = Path(tmpdir) / db_entry
            extracted_db.write_bytes(zf.read(db_entry))
            collection = read_sqlite_collection(extracted_db, deck_prefix=deck_prefix)

    collection["source"] = str(apkg_path)
    collection["db_entry"] = db_entry
    collection["media_map"] = media_map
    collection["media_files"] = set(media_map.values())
    collection["media_sizes"] = media_sizes
    collection["missing_zip_media"] = missing_zip_media
    collection["zip_entries"] = sorted(names)
    return collection

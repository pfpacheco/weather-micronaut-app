"""Build a read-only geocoder database from an OpenStreetMap JSONL place export."""

import argparse
import json
import sqlite3
import sys
import tempfile
from compression import zstd
from contextlib import closing
from pathlib import Path

from .geocoder import SCHEMA


def place_rows(source):
    for line in source:
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("type") != "Place":
            continue
        for place in record["content"]:
            coordinates = place.get("centroid")
            if not isinstance(coordinates, list) or len(coordinates) < 2:
                continue
            lon, lat = coordinates[:2]
            if type(lon) not in (int, float) or type(lat) not in (int, float):
                continue
            if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                continue
            address = place.get("address") or {}
            names = place.get("name") or {}
            name = names.get("name") or names.get("name:pt")
            street = address.get("street")
            house = place.get("housenumber") or address.get("housenumber")
            street_address = " ".join(str(part) for part in (street, house) if part)
            parts = (name, street_address, address.get("suburb"), address.get("district"),
                     address.get("city"), address.get("county"), address.get("state"),
                     place.get("postcode") or address.get("postcode"),
                     {"br": "Brasil"}.get(place.get("country_code"), place.get("country_code")))
            unique = {}
            for part in parts:
                if isinstance(part, str) and part.strip():
                    unique.setdefault(part.strip().casefold(), part.strip())
            if not name and not street:
                continue
            label = ", ".join(unique.values())
            aliases = (names.get("alt_name"), names.get("short_name"), names.get("name:pt"))
            words = " ".join([label, *(alias for alias in aliases if isinstance(alias, str))])
            yield label, lat, lon, float(place.get("importance") or 0), words


def build(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        work = Path(temporary.name)
    try:
        with closing(sqlite3.connect(work)) as db:
            db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; " + SCHEMA)
            batch = []
            count = 0
            for count, row in enumerate(place_rows(source), start=1):
                batch.append((count, *row))
                if len(batch) == 10000:
                    insert(db, batch)
                    batch.clear()
                    if count % 250000 == 0:
                        print(f"Indexed {count:,} places", file=sys.stderr, flush=True)
            insert(db, batch)
            if not count:
                raise ValueError("The export contained no searchable places.")
            db.commit()
        work.chmod(0o644)
        work.replace(destination)
    finally:
        work.unlink(missing_ok=True)
    return count


def insert(db, batch):
    db.executemany("INSERT INTO places VALUES (?, ?, ?, ?, ?)", (row[:5] for row in batch))
    db.executemany("INSERT INTO search(rowid, words) VALUES (?, ?)", ((i, words) for i, _, _, _, _, words in batch))
    db.executemany("INSERT INTO spatial VALUES (?, ?, ?, ?, ?)",
                   ((i, lon, lon, lat, lat) for i, _, lat, lon, _, _ in batch))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--source", type=Path, help="JSONL or JSONL.zst place export; defaults to stdin")
    args = parser.parse_args()
    if args.source:
        open_source = zstd.open if args.source.suffix == ".zst" else open
        with open_source(args.source, "rb") as source:
            count = build(source, args.database)
    else:
        count = build(sys.stdin.buffer, args.database)
    print(f"Indexed {count:,} places in {args.database}")


if __name__ == "__main__":
    main()

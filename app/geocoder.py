import math
import re
import sqlite3
from contextlib import closing
from pathlib import Path

WORDS = re.compile(r"[^\W_]+", re.UNICODE)
STREET_ABBREVIATIONS = {"r": "rua", "av": "avenida", "dr": "doutor", "dra": "doutora"}
SCHEMA = """
CREATE TABLE places (id INTEGER PRIMARY KEY, label TEXT NOT NULL, lat REAL NOT NULL,
                     lon REAL NOT NULL, importance REAL NOT NULL);
CREATE VIRTUAL TABLE search USING fts5(words, content='', tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE spatial USING rtree(id, min_lon, max_lon, min_lat, max_lat);
"""


class Geocoder:
    def __init__(self, path: str):
        self.uri = Path(path).resolve().as_uri() + "?mode=ro"

    def search(self, query: str, limit: int = 6):
        words = WORDS.findall(query)
        if not words:
            return []
        terms = []
        for index, word in enumerate(words):
            abbreviation = STREET_ABBREVIATIONS.get(word.casefold())
            term = f'"{word}"' + ("*" if index == len(words) - 1 else "")
            terms.append(f'({term} OR "{abbreviation}")' if abbreviation else term)
        with closing(sqlite3.connect(self.uri, uri=True)) as db:
            rows = db.execute("""
                WITH matches AS (
                    SELECT rowid, rank FROM search
                    WHERE search MATCH ? ORDER BY rank LIMIT ?
                )
                SELECT label, lat, lon FROM matches
                JOIN places ON places.id = matches.rowid
                ORDER BY matches.rank - importance, places.id
            """, (" AND ".join(terms), limit * 50))
            return self.suggestions(rows, limit)

    def reverse(self, lat: float, lon: float, limit: int = 5):
        scale = max(math.cos(math.radians(lat)), 0.01)
        with closing(sqlite3.connect(self.uri, uri=True)) as db:
            for radius in (0.002, 0.01, 0.05, 0.25, 1):
                width = min(radius / scale, 180)
                west, east = lon - width, lon + width
                bounds = [(max(west, -180), min(east, 180))]
                if west < -180:
                    bounds.append((west + 360, 180))
                if east > 180:
                    bounds.append((-180, east - 360))
                candidates = {}
                for left, right in bounds:
                    rows = db.execute("""
                        SELECT label, lat, lon FROM spatial
                        JOIN places ON places.id = spatial.id
                        WHERE min_lon <= ? AND max_lon >= ? AND min_lat <= ? AND max_lat >= ?
                    """, (right, left, lat + radius, lat - radius))
                    for label, y, x in rows:
                        dx = min(abs(x - lon), 360 - abs(x - lon)) * scale
                        distance = (y - lat) ** 2 + dx ** 2
                        key = label.casefold()
                        previous = candidates.get(key)
                        if distance <= radius ** 2 and (previous is None or distance < previous[0]):
                            candidates[key] = distance, label, y, x
                if len(candidates) >= limit or radius == 1:
                    nearest = ((label, y, x) for _, label, y, x in sorted(candidates.values()))
                    return self.suggestions(nearest, limit)

    @staticmethod
    def suggestions(rows, limit):
        suggestions = []
        seen = set()
        for label, lat, lon in rows:
            key = label.casefold()
            if key in seen:
                continue
            seen.add(key)
            suggestions.append({"label": label, "lat": lat, "lon": lon})
            if len(suggestions) == limit:
                break
        return suggestions

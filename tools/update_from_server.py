#!/usr/bin/env python3
"""Download the newest public SQLite database and rebuild data/shops.json."""
import datetime
import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from build_data import BUDAPEST, build

BASE = "http://mobil-webservice.nemzetidohany.gov.hu/"
DATA = pathlib.Path("data/shops.json")
RETRIES = 3


def get(url, timeout):
    """Fetch with bounded retries and include the final transport error."""
    last_error = None
    for attempt in range(1, RETRIES + 1):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "dohanybolt-kereso-web/1.0"}
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt < RETRIES:
                delay = attempt * 5
                print(
                    f"Letöltési hiba ({attempt}/{RETRIES}): {exc}; "
                    f"újrapróbálkozás {delay} mp múlva.",
                    flush=True,
                )
                time.sleep(delay)
    raise RuntimeError(f"Nem sikerült letölteni: {url}: {last_error}") from last_error


def atomic_write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
        ) as file:
            temp_path = pathlib.Path(file.name)
            json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp_path, path)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def stamp_checked(path=DATA):
    """Record the last successful server check without risking a partial JSON file."""
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("meta", {})["checkedAt"] = datetime.datetime.now(BUDAPEST).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    atomic_write_json(path, data)


def main():
    db_path = None
    output_path = None
    try:
        info = json.loads(get(BASE + "tsm_getlastupdate.php", 30))
        last = info["Response"]["LastUpdate"].strip()
        datetime.datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
    except Exception as exc:
        print(f"Nem sikerült lekérni a szerver adatbázisának dátumát: {exc}", file=sys.stderr)
        return 1

    try:
        local = None
        if DATA.exists():
            local = json.loads(DATA.read_text(encoding="utf-8"))["meta"].get("lastUpdate")
        print(f"Szerver: {last} | helyi: {local}", flush=True)

        if local and last <= local:
            print("Nincs újabb adatbázis.", flush=True)
            stamp_checked()
            return 0

        blob = get(BASE + "tsm_getlastsqlite.php", 120)
        if not blob.startswith(b"SQLite format 3\x00"):
            raise RuntimeError(
                f"A letöltött fájl nem SQLite adatbázis (méret: {len(blob)} bájt). "
                f"Válasz eleje: {blob[:120]!r}"
            )

        with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as file:
            db_path = pathlib.Path(file.name)
            file.write(blob)

        with sqlite3.connect(db_path) as connection:
            integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"Sérült SQLite adatbázis: {integrity}")
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='Trafik'"
            ).fetchone():
                raise RuntimeError("A letöltött SQLite adatbázisból hiányzik a Trafik tábla.")

        DATA.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            suffix=".json", dir=DATA.parent, delete=False
        ) as file:
            output_path = pathlib.Path(file.name)

        build(str(db_path), last, str(output_path))
        result = json.loads(output_path.read_text(encoding="utf-8"))
        result.setdefault("meta", {})["checkedAt"] = datetime.datetime.now(BUDAPEST).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        atomic_write_json(output_path, result)
        os.replace(output_path, DATA)
        output_path = None
        print(f"Adatbázis frissítve: {last}", flush=True)
        return 0
    except Exception as exc:
        print(f"Adatfrissítési hiba: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        for path in (db_path, output_path):
            if path and path.exists():
                path.unlink()


if __name__ == "__main__":
    sys.exit(main())

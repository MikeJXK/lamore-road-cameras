"""Build the Lamore LCM4/LCM5 country snapshots from the SpeedCamOnline map."""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import html
import http.client
import json
import math
from pathlib import Path
import re
import struct
import time
import zlib

from shapely import Polygon, Point, prepare

BASE = Path(__file__).resolve().parent
SITE = BASE / "site"
SPEED = re.compile(r"Ограничение скорости:\s*(\d+)")
RECORD = struct.Struct(">qiiBh")
DETAILED = struct.Struct(">qiiBhH")
ICON = re.compile(r"(?:^|/)RADARS(\d+)\.png(?:\?.*)?$")
REAR = re.compile(r"\bв\s+спину\b", re.I)


def details(row):
    """Lower 15 bits encode source type + 1 (zero means unknown)."""
    icon = ICON.search(row.get("options", {}).get("iconImageHref", ""))
    kind = int(icon[1]) + 1 if icon else 0
    body = row["properties"]["balloonContentBody"]
    description = html.unescape(re.sub(r"<[^>]*>", " ", body)).split("Старый номер:")[0]
    rear = any(not re.search(r"\bне\s+$", description[:m.start()], re.I)
               and not description[m.end():].lstrip().startswith("?")
               for m in REAR.finditer(description))
    return (kind if kind < 32768 else 0) | (0x8000 if rear else 0)

COUNTRIES = {"RU": "Россия", "AZ": "Азербайджан", "AM": "Армения", "BY": "Беларусь",
             "KZ": "Казахстан", "KG": "Кыргызстан", "MD": "Молдова", "TJ": "Таджикистан",
             "TM": "Туркменистан", "UZ": "Узбекистан"}


def areas(code):
    with (BASE / "borders" / f"{code}.bin").open("rb") as source:
        def integer():
            return struct.unpack(">i", source.read(4))[0]
        for _ in range(integer()):
            rings = [Polygon([(integer()/1e6, integer()/1e6) for _ in range(integer())])
                     for _ in range(integer())]
            region = rings[0]
            for ring in rings[1:]:
                region = region.symmetric_difference(ring)
            prepare(region)
            yield region


class Map:
    def __init__(self, fixtures=None):
        self.fixtures = fixtures
        self.connection = None

    def request(self, region, layer):
        w, s, e, n = region.bounds
        zoom = 8 if layer == "cam" else 15
        query = (f"/datajson.php?type={layer}&left={max(-180,w-.00001):.5f}&top={n+.00001:.5f}"
                 f"&right={min(180,e+.00001):.5f}&bottom={s-.00001:.5f}&zoom={zoom}")
        page = f"https://speedcamonline.ru/geo/{(n+s)/2:.5f}/{(w+e)/2:.5f}/{zoom}/"
        if self.connection is None:
            self.connection = http.client.HTTPSConnection("speedcamonline.ru", timeout=12)
        if self.connection.sock is None:
            self.connection.connect()
        self.connection.sock.settimeout(75)
        self.connection.request("GET", query, headers={
            "Referer": page, "X-Requested-With": "XMLHttpRequest",
            "Accept-Encoding": "gzip", "User-Agent": "Lamore/1.0 (github.com/MikeJXK/lamore-road-cameras)"})
        response = self.connection.getresponse()
        if response.status != 200:
            self.connection.close()
            if response.status in (403, 429):
                raise PermissionError(f"HTTP {response.status}")
            raise ValueError(f"HTTP {response.status}")
        raw = response.read()
        if response.getheader("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw)

    def fetch(self, code, number, region, layer, required=False):
        if self.fixtures:
            key = code if layer == "cam" else code + "-G"
            with gzip.open(self.fixtures / f"{key}-{number}.gz") as src:
                return json.load(src).get("features", [])
        for attempt in range(3):
            time.sleep((1.3, 5, 15)[attempt])
            try:
                doc = self.request(region, layer)
                if doc["type"] != "FeatureCollection":
                    raise ValueError("Unexpected map response")
                rows = doc.get("features", [])
                if required and not rows:
                    raise ValueError("Missing populated area")
                return rows
            except PermissionError:
                raise
            except (OSError, ValueError, http.client.HTTPException):
                if self.connection:
                    self.connection.close()
                if attempt == 2:
                    raise


def heading(geometry):
    shape = geometry["type"]
    coords = geometry["coordinates"]
    if shape == "Circle":
        return -1
    if shape == "LineString" and len(coords) == 2:
        (lat, lon), (a, b) = coords
        both = False
    elif shape == "Polygon" and len(coords[0]) in (4, 7):
        (lat, lon), left, right = coords[0][:3]
        a, b = [(x+y)/2 for x, y in zip(left, right)]
        both = len(coords[0]) == 7
    else:
        raise ValueError("Unexpected control geometry")
    if lat == a and lon == b:
        raise ValueError("Empty axis")
    angle = math.degrees(math.atan2((lon-b)*math.cos(math.radians(lat)), lat-a))
    return math.floor(angle+.5) % 360 + (360 if both else 0)


def camera_id(text):
    key = 0xcbf29ce484222325
    for ch in text:
        key = ((key ^ ord(ch)) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return key & 0x7FFFFFFFFFFFFFFF


def collect(source, code, old_counts):
    cameras = {}
    counts = []
    for n, region in enumerate(areas(code)):
        old = old_counts[n] if n < len(old_counts) else 0
        points = {}
        for row in source.fetch(code, n, region, "cam", required=old >= 5):
            props = row["properties"]
            if props["iconCaption"] != "Контроль ПДД":
                continue
            lat, lon = row["geometry"]["coordinates"]
            if not region.covers(Point(lon, lat)):
                continue
            limit = int(SPEED.search(props["balloonContentBody"])[1])
            points[row["id"]] = (math.floor(lat*1e7+.5), math.floor(lon*1e7+.5),
                                 limit if 0 < limit <= 250 else 0, details(row))
        if old >= 5 and not points:
            raise ValueError(f"Area {n} unexpectedly empty")
        counts.append(len(points))
        if not points:
            continue
        directions = {row["id"].removesuffix("-conus"): heading(row["geometry"])
                      for row in source.fetch(code, n, region, "grafics", required=True)
                      if row["id"].endswith("-conus")}
        for key, point in points.items():
            cameras[camera_id(key)] = (*point[:3], directions[key], point[3])
    if not cameras or len(cameras) > 400000 or len(cameras) < sum(old_counts)*.85:
        raise ValueError(f"Unexpected count: {len(cameras)}")
    return cameras, counts


def publish(code, cameras, counts):
    path = SITE / f"{code}.lcm.gz"
    manifest = SITE / f"{code}.json"
    previous = json.loads(manifest.read_text()) if manifest.exists() else {}
    ordered = sorted(cameras.items())
    stamp = int(time.time())

    def archive(target, magic, records, old):
        if target.exists() and old and gzip.decompress(target.read_bytes())[18:-4] == records:
            return {k: old[k] for k in ("timestamp", "bytes", "sha256")}
        raw = struct.pack(">4s2sqi", magic, code.encode(), stamp, len(cameras)) + records
        data = gzip.compress(raw + struct.pack(">I", zlib.crc32(raw)), mtime=0)
        target.write_bytes(data)
        return dict(timestamp=stamp, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())

    legacy = archive(path, b"LCM4", b"".join(RECORD.pack(k, *v[:4]) for k,v in ordered), previous)
    v5 = archive(SITE / f"{code}.v5.lcm.gz", b"LCM5",
                 b"".join(DETAILED.pack(k, *v) for k,v in ordered), previous.get("v5"))
    meta = dict(country=code, count=len(cameras), **legacy, tiles=counts, v5=v5)
    manifest.write_text(json.dumps(meta, separators=(",", ":"))+"\n")
    print(code, len(cameras), "dummy", sum((v[-1]&32767)==301 for _,v in ordered),
          "rear", sum(v[-1]>>15 for _,v in ordered), flush=True)


def index():
    links = []
    for code, name in COUNTRIES.items():
        path = SITE / f"{code}.json"
        if path.exists():
            meta = json.loads(path.read_text())
            date = datetime.fromtimestamp(meta.get("v5", meta)["timestamp"], timezone.utc).strftime("%d.%m.%Y")
            count = format(meta["count"], ",").replace(",", " ")
            suffix = "v5.lcm.gz" if "v5" in meta else "lcm.gz"
            links.append(f'<li><a href="{code}.{suffix}">{name}</a> · {count} · {date}</li>')
    (SITE / "index.html").write_text('''<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Дорожные камеры Lamore</title>
<style>body{max-width:48rem;margin:auto;padding:2rem;font:18px/1.7 system-ui;color:#172e37}a{color:#006452}</style>
<h1>Дорожные камеры Lamore</h1>
<p>Базы для некоммерческого использования в Lamore. Формат LCM5, сжатие gzip.
Дата указывает на последнюю сборку с изменениями.</p>
<p>Источник камер — <a href="https://speedcamonline.ru/">SpeedCamOnline.ru</a>
и <a href="https://speedcam.online/">Speedcam.online</a>.
Границы — <a href="https://www.naturalearthdata.com/">Natural Earth</a>.</p>
<p>Страна · число точек · дата обновления</p>
<ul>''' + "\n".join(links) + '''</ul>
<p>Архив для старых версий — <a href="ru-cameras.gpx.gz">GPX России</a>,
© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> ·
<a href="https://download.geofabrik.de/russia/">Geofabrik</a> ·
<a href="https://opendatacommons.org/licenses/odbl/1-0/">ODbL 1.0</a>.</p></html>
''', encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument("countries", nargs="*")
    args = parser.parse_args()
    source = Map(args.fixtures)
    errors = []
    for code in args.countries or COUNTRIES:
        if code not in COUNTRIES:
            parser.error(code)
        try:
            path = SITE / f"{code}.json"
            old = json.loads(path.read_text())["tiles"] if path.exists() else []
            publish(code, *collect(source, code, old))
        except Exception as exc:
            print(f"::warning::{code}: {exc}", flush=True)
            errors.append(code)
            if isinstance(exc, PermissionError) or len(errors) >= 3:
                break
    index()
    if errors:
        raise SystemExit("Failed: " + ", ".join(errors))

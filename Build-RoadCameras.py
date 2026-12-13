"""Build the Russian camera GPX from Geofabrik and advance it with regional diffs."""

import argparse
import gzip
import re
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from http.client import HTTPException, IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import osmium


EXTRACT = "https://download.geofabrik.de/russia/russia-latest.osm.pbf"
UPDATES = "https://download.geofabrik.de/russia/updates"
GPX = "http://www.topografix.com/GPX/1/1"
LAMORE = "urn:lamore:road-cameras:1"
ATTRIBUTION = "© OpenStreetMap contributors · Geofabrik · ODbL 1.0"
RETRY_DELAYS = (10, 30, 60, 120)

ET.register_namespace("", GPX)
ET.register_namespace("lamore", LAMORE)


def download(url, destination=None):
    request = Request(url, headers={"User-Agent": "Lamore road cameras (MikeJXK/lamore-road-cameras)"})
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            with urlopen(request, timeout=90) as response:
                if destination is None:
                    return response.read()
                with destination.open("wb") as target:
                    shutil.copyfileobj(response, target, 1024 * 1024)
                    expected = response.headers.get("Content-Length")
                    if expected and target.tell() != int(expected):
                        raise IncompleteRead(b"", int(expected) - target.tell())
                return
        except (URLError, ConnectionError, TimeoutError, HTTPException) as error:
            if isinstance(error, HTTPError):
                error.close()
                if error.code not in (408, 429) and not 500 <= error.code < 600:
                    raise
            if attempt == len(RETRY_DELAYS):
                raise
            delay = RETRY_DELAYS[attempt]
            print(f"{url}: {error}. Retrying in {delay}s (retry {attempt + 1}/{len(RETRY_DELAYS)})", flush=True)
            time.sleep(delay)


def replication_state(text):
    properties = dict(line.split("=", 1) for line in text.splitlines() if not line.startswith("#") and "=" in line)
    return int(properties["sequenceNumber"]), datetime.fromisoformat(properties["timestamp"].replace("\\", ""))


def camera_attributes(node):
    tags = node.tags
    speed = re.fullmatch(r"(\d{1,3})(?:\s*(mph|km/h))?", tags.get("maxspeed", "").strip(), re.ASCII)
    limit = speed[1] if speed and int(speed[1]) > 0 else ""
    enforcement = tags.get("enforcement", "")
    camera_type = {"": "fixed", "maxspeed": "fixed", "traffic_signals": "red_light"}.get(enforcement, enforcement)
    return {
        "id": str(node.id),
        "type": camera_type,
        "maxspeed": limit,
        "unit": ("mph" if speed[2] == "mph" else "kmh") if limit else "",
        "country_code": "RU",
    }


def apply_nodes(nodes, cameras):
    for node in nodes:
        if node.deleted or node.tags.get("highway") != "speed_camera":
            cameras.pop(node.id, None)
        else:
            cameras[node.id] = (f"{node.location.lat:.7f}", f"{node.location.lon:.7f}", camera_attributes(node))


def bootstrap(path):
    nodes = osmium.FileProcessor(osmium.io.File(str(path), "pbf"), osmium.osm.NODE)
    header = nodes.header
    if header.get("osmosis_replication_base_url").rstrip("/") != UPDATES:
        raise ValueError("The PBF is not the Geofabrik Russian Federation extract")
    sequence = int(header.get("osmosis_replication_sequence_number"))
    timestamp = datetime.fromisoformat(header.get("osmosis_replication_timestamp"))
    cameras = {}
    apply_nodes(nodes.with_filter(osmium.filter.TagFilter(("highway", "speed_camera"))), cameras)
    return sequence, timestamp, cameras


def read_database(path):
    with gzip.open(path, "rb") as source:
        root = ET.parse(source).getroot()
    state = root.find(f"./{{{GPX}}}metadata/{{{GPX}}}extensions/{{{LAMORE}}}snapshot")
    if state is None:
        raise ValueError("Missing Geofabrik replication state in the previous database")
    cameras = {}
    for point in root.findall(f"{{{GPX}}}wpt"):
        camera = point.find(f"./{{{GPX}}}extensions/{{{LAMORE}}}camera")
        cameras[int(camera.attrib["id"])] = (point.attrib["lat"], point.attrib["lon"], camera.attrib)
    if not cameras or len(cameras) != int(state.attrib["count"]):
        raise ValueError("The previous camera database is incomplete")
    return int(state.attrib["sequence"]), datetime.fromisoformat(state.attrib["timestamp"]), cameras


def advance(sequence, timestamp, cameras):
    latest, _ = replication_state(download(f"{UPDATES}/state.txt").decode("ascii"))
    for number in range(sequence + 1, latest + 1):
        digits = f"{number:09d}"
        address = f"{UPDATES}/{digits[:3]}/{digits[3:6]}/{digits[6:]}"
        confirmed, updated = replication_state(download(f"{address}.state.txt").decode("ascii"))
        if confirmed != number or updated <= timestamp:
            raise ValueError(f"Invalid replication state for sequence {number}")
        diff = osmium.io.FileBuffer(download(f"{address}.osc.gz"), "osc.gz")
        apply_nodes(osmium.FileProcessor(diff, osmium.osm.NODE), cameras)
        sequence, timestamp = number, updated
    return sequence, timestamp


def write_database(path, sequence, timestamp, cameras):
    if not cameras:
        raise ValueError("Refusing to publish an empty camera database")
    root = ET.Element(f"{{{GPX}}}gpx", version="1.1", creator="Lamore / Geofabrik")
    metadata = ET.SubElement(root, f"{{{GPX}}}metadata")
    ET.SubElement(metadata, f"{{{GPX}}}desc").text = ATTRIBUTION
    copyright = ET.SubElement(metadata, f"{{{GPX}}}copyright", author="OpenStreetMap contributors")
    ET.SubElement(copyright, f"{{{GPX}}}license").text = "https://opendatacommons.org/licenses/odbl/1-0/"
    extensions = ET.SubElement(metadata, f"{{{GPX}}}extensions")
    ET.SubElement(extensions, f"{{{LAMORE}}}snapshot", sequence=str(sequence), timestamp=timestamp.isoformat(), count=str(len(cameras)))
    for node_id in sorted(cameras):
        latitude, longitude, attributes = cameras[node_id]
        waypoint = ET.SubElement(root, f"{{{GPX}}}wpt", lat=latitude, lon=longitude)
        extensions = ET.SubElement(waypoint, f"{{{GPX}}}extensions")
        ET.SubElement(extensions, f"{{{LAMORE}}}camera", attributes)

    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        pending = Path(directory) / path.name
        xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        pending.write_bytes(gzip.compress(xml, compresslevel=9, mtime=0))
        pending.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path to the published .gpx.gz file")
    parser.add_argument("--pbf", type=Path, help="Use an existing Geofabrik Russia PBF when creating the first database")
    args = parser.parse_args()

    exists = args.output.is_file()
    if exists:
        sequence, timestamp, cameras = read_database(args.output)
    elif args.pbf:
        sequence, timestamp, cameras = bootstrap(args.pbf)
    else:
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "russia.osm.pbf"
            download(EXTRACT, snapshot)
            sequence, timestamp, cameras = bootstrap(snapshot)

    updated_sequence, updated_timestamp = advance(sequence, timestamp, cameras)
    if not exists or updated_sequence != sequence:
        write_database(args.output, updated_sequence, updated_timestamp, cameras)
    print(f"Geofabrik sequence {updated_sequence}, OSM {updated_timestamp.isoformat()}, {len(cameras)} cameras")


if __name__ == "__main__":
    main()

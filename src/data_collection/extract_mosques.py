
"""
iMosque Disaster Resilience
OSM Mosque Extraction Pipeline

Input:
    data/raw/osm/indonesia-latest.osm.pbf

Output:
    data/interim/osm_mosques.csv
    data/interim/osm_mosques.parquet
    results/statistics/osm_extraction_report.csv

Requirements:
    pip install osmium pandas pyarrow shapely
"""

import argparse
import logging
import re
import sys
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone

import osmium
import pandas as pd
from shapely.geometry import Polygon


# =========================================================
# 1. PROJECT CONFIGURATION
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_INPUT = (
    PROJECT_ROOT / "data" / "raw" / "osm"
    / "indonesia-latest.osm.pbf"
)

OUTPUT_DIR = PROJECT_ROOT / "data" / "interim"
RESULT_DIR = PROJECT_ROOT / "results" / "statistics"

# Approximate bounding box of Indonesia.
# This is NOT an exact national administrative boundary.
# It may include Timor-Leste and other neighboring areas.
INDONESIA_BBOX = (94.5, -11.5, 141.5, 6.5)

# Name patterns used to distinguish mosque and mushalla.
MUSHALLA_PATTERN = re.compile(
    r"\b(musholla|mushola|mushalla|musala|surau|langgar)\b",
    re.IGNORECASE
)

MOSQUE_PATTERN = re.compile(
    r"\b(masjid|mosque)\b",
    re.IGNORECASE
)

NON_MUSLIM_RELIGIONS = {
    "christian",
    "christianity",
    "buddhist",
    "buddhism",
    "hindu",
    "hinduism",
    "jewish",
    "judaism",
    "sikh",
    "taoist",
}


# =========================================================
# 2. LOGGING
# =========================================================

def setup_logging():

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )


# =========================================================
# 3. HELPER FUNCTIONS
# =========================================================

def get_tag(tags, key, default=None):
    """Safely retrieve an OSM tag."""

    try:
        return tags.get(key, default)
    except Exception:
        return default


def normalize_text(value):
    """Normalize text values."""

    if value is None:
        return None

    value = str(value).strip()

    if not value:
        return None

    return re.sub(r"\s+", " ", value)


def is_inside_bbox(lon, lat, bbox=INDONESIA_BBOX):
    """Check whether coordinates fall within the approximate bbox."""

    min_lon, min_lat, max_lon, max_lat = bbox

    return (
        min_lon <= lon <= max_lon
        and min_lat <= lat <= max_lat
    )


def classify_facility(tags):
    """
    Classify an OSM object as mosque or mushalla.

    Explicit non-Muslim religion tags are excluded.
    Objects with insufficient evidence are excluded.
    """

    amenity = (get_tag(tags, "amenity", "") or "").lower()
    building = (get_tag(tags, "building", "") or "").lower()
    religion = (get_tag(tags, "religion", "") or "").lower()
    name = normalize_text(get_tag(tags, "name", "")) or ""

    # Exclude explicitly non-Muslim religious facilities.
    if religion in NON_MUSLIM_RELIGIONS:
        return None

    has_worship_tag = (
        amenity in {"place_of_worship", "mosque"}
    )

    is_mosque_building = building == "mosque"

    is_muslim_worship = religion == "muslim"

    name_suggests_mushalla = bool(
        MUSHALLA_PATTERN.search(name)
    )

    name_suggests_mosque = bool(
        MOSQUE_PATTERN.search(name)
    )

    # Mushalla / surau / langgar classification.
    if (
        name_suggests_mushalla
        and (has_worship_tag or is_mosque_building)
    ):
        return "mushalla"

    # Strong evidence for a mosque.
    if (
        is_mosque_building
        or amenity == "mosque"
        or (has_worship_tag and is_muslim_worship)
        or (
            has_worship_tag
            and name_suggests_mosque
            and religion in {"", "muslim"}
        )
    ):
        return "mosque"

    return None


def extract_address(tags):
    """Extract available address information."""

    return {
        "address": get_tag(tags, "addr:full"),
        "street": get_tag(tags, "addr:street"),
        "house_number": get_tag(tags, "addr:housenumber"),
        "village": get_tag(tags, "addr:village"),
        "district": get_tag(tags, "addr:district"),
        "city": (
            get_tag(tags, "addr:city")
            or get_tag(tags, "addr:municipality")
        ),
        "province": (
            get_tag(tags, "addr:province")
            or get_tag(tags, "addr:state")
        ),
        "postcode": get_tag(tags, "addr:postcode"),
    }


# =========================================================
# 4. OSM EXTRACTION HANDLER
# =========================================================

class MosqueExtractor(osmium.SimpleHandler):

    def __init__(self, bbox=INDONESIA_BBOX):

        super().__init__()

        self.bbox = bbox
        self.records = []

        self.total_nodes = 0
        self.total_ways = 0
        self.invalid_geometry = 0
        self.outside_bbox = 0

        self.facility_counts = Counter()
        self.object_types = Counter()

    def create_record(
        self,
        osm_id,
        osm_type,
        tags,
        lon,
        lat,
        geometry_type
    ):
        """Validate and convert an OSM object into a record."""

        if not is_inside_bbox(lon, lat, self.bbox):
            self.outside_bbox += 1
            return

        facility_type = classify_facility(tags)

        if facility_type is None:
            return

        name = normalize_text(get_tag(tags, "name"))

        # Preserve unnamed facilities for later validation.
        address = extract_address(tags)

        record = {
            "osm_id": int(osm_id),
            "osm_type": osm_type,
            "osm_key": f"{osm_type}/{osm_id}",
            "mosque_name": name,
            "facility_type": facility_type,
            "latitude": round(lat, 7),
            "longitude": round(lon, 7),
            "geometry_type": geometry_type,

            "religion": get_tag(tags, "religion"),
            "amenity": get_tag(tags, "amenity"),
            "building": get_tag(tags, "building"),
            "denomination": get_tag(tags, "denomination"),

            "province": address["province"],
            "city": address["city"],
            "district": address["district"],
            "village": address["village"],
            "address": address["address"],
            "street": address["street"],
            "house_number": address["house_number"],
            "postcode": address["postcode"],

            "operator": get_tag(tags, "operator"),
            "website": get_tag(tags, "website"),
            "phone": (
                get_tag(tags, "phone")
                or get_tag(tags, "contact:phone")
            ),

            "source": "OpenStreetMap",
            "osm_timestamp": None,
            "extraction_timestamp": datetime.now(
                timezone.utc
            ).isoformat()
        }

        self.records.append(record)

        self.facility_counts[facility_type] += 1
        self.object_types[osm_type] += 1

    # -----------------------------------------------------
    # NODE EXTRACTION
    # -----------------------------------------------------

    def node(self, n):

        self.total_nodes += 1

        if not n.location.valid():
            self.invalid_geometry += 1
            return

        lon = n.location.lon
        lat = n.location.lat

        self.create_record(
            osm_id=n.id,
            osm_type="node",
            tags=n.tags,
            lon=lon,
            lat=lat,
            geometry_type="Point"
        )

    # -----------------------------------------------------
    # WAY EXTRACTION
    # -----------------------------------------------------

    def way(self, w):

        self.total_ways += 1

        coordinates = []

        try:
            for node in w.nodes:

                if not node.location.valid():
                    continue

                coordinates.append((
                    node.location.lon,
                    node.location.lat
                ))

        except Exception:
            self.invalid_geometry += 1
            return

        if not coordinates:
            self.invalid_geometry += 1
            return

        # For closed polygons, use geometric centroid.
        # For open ways, use the mean coordinate.
        if (
            len(coordinates) >= 4
            and coordinates[0] == coordinates[-1]
        ):
            try:
                polygon = Polygon(coordinates)

                if polygon.is_valid and not polygon.is_empty:
                    centroid = polygon.centroid
                    lon = centroid.x
                    lat = centroid.y
                else:
                    lon = sum(p[0] for p in coordinates) / len(coordinates)
                    lat = sum(p[1] for p in coordinates) / len(coordinates)

            except Exception:
                self.invalid_geometry += 1
                return

        else:
            lon = sum(p[0] for p in coordinates) / len(coordinates)
            lat = sum(p[1] for p in coordinates) / len(coordinates)

        self.create_record(
            osm_id=w.id,
            osm_type="way",
            tags=w.tags,
            lon=lon,
            lat=lat,
            geometry_type="Polygon" if (
                len(coordinates) >= 4
                and coordinates[0] == coordinates[-1]
            ) else "LineString"
        )


# =========================================================
# 5. DATA QUALITY CONTROL
# =========================================================

def validate_dataframe(df):

    if df.empty:
        logging.warning("No mosque records were extracted.")
        return df

    logging.info("Starting data quality validation...")

    # Remove duplicate OSM object identifiers.
    before = len(df)

    df = df.drop_duplicates(
        subset=["osm_key"],
        keep="first"
    ).copy()

    logging.info(
        "Duplicate OSM objects removed: %s",
        before - len(df)
    )

    # Validate coordinate ranges.
    df["latitude"] = pd.to_numeric(
        df["latitude"], errors="coerce"
    )

    df["longitude"] = pd.to_numeric(
        df["longitude"], errors="coerce"
    )

    valid_coordinates = (
        df["latitude"].between(-90, 90)
        & df["longitude"].between(-180, 180)
    )

    invalid_count = (~valid_coordinates).sum()

    df = df.loc[valid_coordinates].copy()

    logging.info(
        "Invalid coordinates removed: %s",
        invalid_count
    )

    # Standardize text fields.
    text_columns = [
        "mosque_name",
        "facility_type",
        "province",
        "city",
        "district",
        "village"
    ]

    for column in text_columns:
        df[column] = df[column].apply(normalize_text)

    # Generate internal identifier.
    df = df.reset_index(drop=True)

    df.insert(
        0,
        "mosque_id",
        [
            f"OSM_{i:07d}"
            for i in range(1, len(df) + 1)
        ]
    )

    return df


# =========================================================
# 6. EXPORT DATA
# =========================================================

def export_data(df, output_dir):

    output_dir.mkdir(parents=True, exist_ok=True)

    csv_path = output_dir / "osm_mosques.csv"
    parquet_path = output_dir / "osm_mosques.parquet"

    # Export CSV.
    df.to_csv(
        csv_path,
        index=False,
        encoding="utf-8-sig"
    )

    # Export Parquet.
    df.to_parquet(
        parquet_path,
        index=False,
        engine="pyarrow",
        compression="snappy"
    )

    logging.info("CSV exported: %s", csv_path)
    logging.info("Parquet exported: %s", parquet_path)


# =========================================================
# 7. GENERATE EXPERIMENT REPORT
# =========================================================

def generate_report(
    df,
    extractor,
    report_dir,
    input_path
):

    report_dir.mkdir(parents=True, exist_ok=True)

    report_path = report_dir / "osm_extraction_report.csv"

    statistics = {
        "metric": [
            "input_file",
            "input_file_size_mb",
            "total_osm_nodes_scanned",
            "total_osm_ways_scanned",
            "invalid_geometry_objects",
            "outside_bbox_objects",
            "total_extracted_records",
            "total_mosques",
            "total_mushallas",
            "named_facilities",
            "unnamed_facilities",
            "missing_province",
            "missing_city",
            "duplicate_osm_keys",
            "unique_provinces"
        ],

        "value": [
            str(input_path),
            round(input_path.stat().st_size / (1024 ** 2), 2),
            extractor.total_nodes,
            extractor.total_ways,
            extractor.invalid_geometry,
            extractor.outside_bbox,
            len(df),
            int((df["facility_type"] == "mosque").sum()) if not df.empty else 0,
            int((df["facility_type"] == "mushalla").sum()) if not df.empty else 0,
            int(df["mosque_name"].notna().sum()) if not df.empty else 0,
            int(df["mosque_name"].isna().sum()) if not df.empty else 0,
            int(df["province"].isna().sum()) if not df.empty else 0,
            int(df["city"].isna().sum()) if not df.empty else 0,
            int(df["osm_key"].duplicated().sum()) if not df.empty else 0,
            int(df["province"].nunique()) if not df.empty else 0
        ]
    }

    pd.DataFrame(statistics).to_csv(
        report_path,
        index=False,
        encoding="utf-8-sig"
    )

    logging.info("Experiment report saved: %s", report_path)


# =========================================================
# 8. MAIN PIPELINE
# =========================================================

def main():

    parser = argparse.ArgumentParser(
        description="Extract mosque facilities from OSM PBF."
    )

    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="Input OSM PBF file"
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_DIR
    )

    parser.add_argument(
        "--report",
        type=Path,
        default=RESULT_DIR
    )

    args = parser.parse_args()

    setup_logging()

    logging.info("=" * 60)
    logging.info("iMosque OSM EXTRACTION PIPELINE")
    logging.info("=" * 60)

    input_path = args.input.resolve()

    if not input_path.exists():
        logging.error(
            "Input PBF file not found: %s",
            input_path
        )
        sys.exit(1)

    if input_path.stat().st_size == 0:
        logging.error("Input PBF file is empty.")
        sys.exit(1)

    logging.info("Input: %s", input_path)

    logging.info(
        "Input size: %.2f MB",
        input_path.stat().st_size / (1024 ** 2)
    )

    logging.info("Starting PBF extraction...")

    extractor = MosqueExtractor()

    try:
        # locations=True enables coordinates for way nodes.
        extractor.apply_file(
            str(input_path),
            locations=True
        )

    except Exception as exc:
        logging.exception("PBF extraction failed: %s", exc)
        sys.exit(1)

    logging.info("PBF extraction completed.")

    logging.info(
        "Raw extracted facilities: %s",
        len(extractor.records)
    )

    logging.info(
        "Facility categories: %s",
        dict(extractor.facility_counts)
    )

    # Convert records into DataFrame.
    df = pd.DataFrame(extractor.records)

    # Data quality validation.
    df = validate_dataframe(df)

    # Export CSV and Parquet.
    export_data(df, args.output)

    # Generate experiment report.
    generate_report(
        df,
        extractor,
        args.report,
        input_path
    )

    logging.info("=" * 60)
    logging.info("EXTRACTION SUMMARY")
    logging.info("=" * 60)

    logging.info("Total facilities: %s", len(df))

    if not df.empty:
        logging.info(
            "Mosques: %s",
            (df["facility_type"] == "mosque").sum()
        )

        logging.info(
            "Mushallas: %s",
            (df["facility_type"] == "mushalla").sum()
        )

        logging.info(
            "Missing names: %s",
            df["mosque_name"].isna().sum()
        )

    logging.info("PIPELINE FINISHED SUCCESSFULLY.")


if __name__ == "__main__":
    main()

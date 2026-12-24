import json
import sqlite3
import struct
from contextlib import closing

import pyproj
import pytest
import shapefile
from shipdet_service.areas import load, open_geopackage
from shipdet_service.jobs import JobProblem

SQUARE = [(56.0, 24.0), (56.0, 25.0), (57.0, 25.0), (57.0, 24.0), (56.0, 24.0)]


def ring(path):
    return [tuple(round(v, 6) for v in p) for p in load(path).area["coordinates"][0]]


def test_geojson_with_one_area(tmp_path):
    path = tmp_path / "a.geojson"
    path.write_text(json.dumps({"type": "Polygon", "coordinates": [SQUARE]}))
    assert ring(path) == SQUARE
    assert load(path).exact


def test_several_areas_become_one_outline(tmp_path):
    path = tmp_path / "a.json"
    other = [(x + 3, y) for x, y in SQUARE]
    path.write_text(json.dumps({"type": "MultiPolygon", "coordinates": [[SQUARE], [other]]}))
    found = load(path)
    assert (found.parts, found.exact) == (2, False)
    xs = [p[0] for p in found.area["coordinates"][0]]
    assert (min(xs), max(xs), len(xs)) == (56, 60, 5)


def test_shapefile_in_metres(tmp_path):
    system = pyproj.CRS(32640)
    change = pyproj.Transformer.from_crs(4326, system, always_xy=True).transform
    with shapefile.Writer(str(tmp_path / "a")) as writer:
        writer.field("N", "N")
        writer.poly([[change(*p) for p in SQUARE]])
        writer.record(1)
    (tmp_path / "a.prj").write_text(system.to_wkt("WKT1_ESRI"))
    assert ring(tmp_path / "a.shp") == SQUARE
    (tmp_path / "a.prj").unlink()
    with pytest.raises(JobProblem, match=r"\.prj"):
        load(tmp_path / "a.shp")


@pytest.mark.parametrize("height", [False, True])
def test_geopackage(tmp_path, height):
    path = tmp_path / "a.gpkg"
    numbers = [v for x, y in SQUARE for v in ((x, y, 5.0) if height else (x, y))]
    shape = struct.pack("<BIII", 1, 1003 if height else 3, 1, 5)
    shape += struct.pack(f"<{len(numbers)}d", *numbers)
    head = b"GP\x00\x03" + struct.pack("<i4d", 4326, 56, 57, 24, 25)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE gpkg_geometry_columns (table_name, column_name, srs_id);
        CREATE TABLE gpkg_spatial_ref_sys (srs_id, definition);
        INSERT INTO gpkg_geometry_columns VALUES ('my areas', 'geom', 4326);
        CREATE TABLE "my areas" (geom BLOB);
    """)
    db.execute("INSERT INTO gpkg_spatial_ref_sys VALUES (4326, ?)", (pyproj.CRS(4326).to_wkt(),))
    db.execute('INSERT INTO "my areas" VALUES (?)', (head + shape,))
    db.commit()
    db.close()
    assert ring(path) == SQUARE


def test_kml(tmp_path):
    path = tmp_path / "a.kml"
    text = " ".join(f"{x},{y},0" for x, y in SQUARE)
    path.write_text(
        f"<kml xmlns='http://www.opengis.net/kml/2.2'><Placemark><Polygon><outerBoundaryIs>"
        f"<LinearRing><coordinates>{text}</coordinates></LinearRing></outerBoundaryIs></Polygon>"
        f"</Placemark></kml>"
    )
    assert ring(path) == SQUARE


@pytest.mark.parametrize("content", ["", "[1]", '{"type":"Point","coordinates":[1,2]}'])
def test_other_files_are_refused(tmp_path, content):
    path = tmp_path / "a.geojson"
    path.write_text(content)
    with pytest.raises(JobProblem):
        load(path)


@pytest.mark.parametrize("what", ("g", "gpkg_geometry_columns"))
def test_a_view_in_a_geopackage_is_refused(tmp_path, what):
    path = tmp_path / "a.gpkg"
    endless = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(f"""
            CREATE TABLE gpkg_spatial_ref_sys (srs_id, definition);
            CREATE TABLE gpkg_geometry_columns (table_name, column_name, srs_id);
            INSERT INTO gpkg_geometry_columns VALUES ('g', 'shape', 4326);
            DROP TABLE IF EXISTS {what};
            CREATE VIEW {what} AS {endless} 'g' AS table_name, x'00' AS shape FROM n WHERE i < 0;
        """)
    with pytest.raises(JobProblem, match="cannot be read"):
        load(path)


def test_a_question_that_takes_too_long_is_stopped(tmp_path):
    path = tmp_path / "a.gpkg"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE gpkg_spatial_ref_sys (srs_id, definition);
            CREATE TABLE gpkg_geometry_columns (table_name, column_name, srs_id);""")
    with open_geopackage(path, 0.1) as db, pytest.raises(sqlite3.OperationalError):
        db.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) "
            "SELECT i FROM n WHERE i < 0"
        ).fetchall()

"""Geospatial primitives and the real GIS layers."""

from __future__ import annotations

import pytest

from app.geospatial import service as gs
from app.schemas.core import Coordinate
from app.utils.geo import (
    bbox_around,
    destination_point,
    distance_to_geometry_km,
    grid_points,
    haversine_km,
    point_in_geometry,
    point_in_polygon,
)

SQUARE = [[[80.0, 13.0], [81.0, 13.0], [81.0, 14.0], [80.0, 14.0], [80.0, 13.0]]]
SQUARE_WITH_HOLE = SQUARE + [[[80.4, 13.4], [80.6, 13.4], [80.6, 13.6], [80.4, 13.6], [80.4, 13.4]]]

LAYERS_PRESENT = bool(gs.available_layers())
requires_gis = pytest.mark.skipif(
    not LAYERS_PRESENT, reason="GIS layers not installed; run scripts/prepare_gis.py"
)


class TestDistance:
    def test_known_distance_chennai_nagapattinam(self):
        d = haversine_km(13.0827, 80.2707, 10.76377, 79.84313)
        assert 255 < d < 270

    def test_zero_distance(self):
        assert haversine_km(13.0, 80.0, 13.0, 80.0) == pytest.approx(0.0, abs=1e-9)

    def test_destination_round_trip(self):
        lat, lon = destination_point(13.0, 80.3, 90.0, 50.0)
        assert haversine_km(13.0, 80.3, lat, lon) == pytest.approx(50.0, abs=0.05)

    def test_one_degree_latitude(self):
        assert haversine_km(13.0, 80.0, 14.0, 80.0) == pytest.approx(111.2, abs=0.5)


class TestPointInPolygon:
    def test_inside(self):
        assert point_in_polygon(13.5, 80.5, SQUARE) is True

    def test_outside(self):
        assert point_in_polygon(12.0, 80.5, SQUARE) is False
        assert point_in_polygon(13.5, 82.0, SQUARE) is False

    def test_hole_is_excluded(self):
        assert point_in_polygon(13.5, 80.5, SQUARE_WITH_HOLE) is False
        assert point_in_polygon(13.2, 80.2, SQUARE_WITH_HOLE) is True

    def test_multipolygon_dispatch(self):
        geom = {"type": "MultiPolygon", "coordinates": [SQUARE]}
        assert point_in_geometry(13.5, 80.5, geom) is True
        assert point_in_geometry(10.0, 80.5, geom) is False

    def test_degenerate_ring_is_false(self):
        assert point_in_polygon(13.5, 80.5, [[[80.0, 13.0], [81.0, 13.0]]]) is False


class TestDistanceToGeometry:
    def test_inside_polygon_is_zero(self):
        assert distance_to_geometry_km(13.5, 80.5, {"type": "Polygon", "coordinates": SQUARE}) == 0.0

    def test_outside_polygon_positive(self):
        d = distance_to_geometry_km(12.0, 80.5, {"type": "Polygon", "coordinates": SQUARE})
        assert d == pytest.approx(111.3, abs=2.0)


class TestGrid:
    def test_all_points_within_radius(self):
        pts = grid_points(13.2, 80.5, 30.0, 8.0, 240)
        assert pts
        assert all(haversine_km(13.2, 80.5, la, lo) <= 30.5 for la, lo in pts)

    def test_respects_max_points(self):
        assert len(grid_points(13.2, 80.5, 100.0, 2.0, 25)) == 25

    def test_ordered_by_distance(self):
        """Nearest-first, so truncating the list keeps the closest candidates.

        grid_points ranks by a local equirectangular offset while this measures
        great-circle distance. The two disagree slightly, and the gap grows with
        range: measured worst case is 0.0117 km at 28.8 km (0.04%). The 50 m
        bound below absorbs that projection error while still catching a real
        ordering bug, which would invert by kilometres.
        """
        pts = grid_points(13.2, 80.5, 30.0, 8.0, 240)
        dists = [haversine_km(13.2, 80.5, la, lo) for la, lo in pts]
        worst = max((a - b for a, b in zip(dists, dists[1:])), default=0.0)
        assert worst < 0.05, f"ordering inverted by {worst:.4f} km"
        # And the overall trend must still be strictly nearest-first.
        assert dists[0] < dists[len(dists) // 2] < dists[-1]

    def test_rejects_zero_spacing(self):
        with pytest.raises(ValueError):
            grid_points(13.0, 80.0, 10.0, 0.0)


class TestBBox:
    def test_contains_circle(self):
        lat_min, lat_max, lon_min, lon_max = bbox_around(13.2, 80.5, 30.0)
        assert lat_min < 13.2 < lat_max
        assert lon_min < 80.5 < lon_max
        # Longitude span must be widened by 1/cos(lat).
        assert (lon_max - lon_min) > (lat_max - lat_min)

    def test_stays_in_valid_range(self):
        lat_min, lat_max, lon_min, lon_max = bbox_around(89.9, 179.9, 500.0)
        assert -90 <= lat_min <= lat_max <= 90
        assert -180 <= lon_min <= lon_max <= 180


@requires_gis
class TestRealLayers:
    def test_layers_have_provenance(self):
        for layer_id, prov in gs.available_layers().items():
            assert prov.licence, f"{layer_id} missing licence"
            assert prov.attribution, f"{layer_id} missing attribution"
            assert prov.downloaded_at, f"{layer_id} missing download date"
            assert prov.is_live is False, "static layers must not claim to be live"

    def test_eez_excludes_land(self):
        """The documented basis for ORCA's sea test."""
        assert gs.inside_eez(13.0827, 80.2707) is False  # Chennai city
        assert gs.inside_eez(12.97, 77.59) is False  # Bengaluru, far inland
        assert gs.inside_eez(13.2, 80.5) is True  # offshore

    def test_far_ocean_is_outside_indian_eez(self):
        assert gs.inside_eez(5.0, 60.0) is False

    def test_offshore_nudge_lands_at_sea(self):
        coord = Coordinate(latitude=13.0827, longitude=80.2707)
        moved, dist, was = gs.nudge_offshore(coord)
        assert was is True
        assert dist > 0
        assert gs.is_sea(moved.latitude, moved.longitude) is True

    def test_nudge_leaves_open_sea_alone(self):
        coord = Coordinate(latitude=13.5, longitude=81.5)
        _, dist, was = gs.nudge_offshore(coord)
        assert was is False
        assert dist == 0.0

    def test_shore_edge_is_not_reported_as_maritime_boundary(self):
        """Regression: a point 18 km offshore is near the SHORE, not the EEZ limit."""
        coast = gs.distance_to_coast_km(13.2, 80.5)
        _, kind = gs.classify_eez_edge(13.2, 80.5, coast)
        assert kind == "shore"

    def test_far_offshore_edge_is_a_maritime_boundary(self):
        coast = gs.distance_to_coast_km(14.0, 84.0)
        _, kind = gs.classify_eez_edge(14.0, 84.0, coast)
        assert kind == "maritime_boundary"

    def test_missing_layer_is_reported_not_faked(self):
        check = gs.check_point(Coordinate(latitude=13.2, longitude=80.5))
        # MPA data is terms-gated and not bundled; it must be declared missing.
        assert "marine_protected_areas" in check.layers_unavailable
        assert all(z.zone_type != "marine_protected_area" for z in check.zone_hits)

    def test_check_point_returns_coast_distance(self):
        check = gs.check_point(Coordinate(latitude=13.2, longitude=80.5))
        assert check.distance_to_coast_km is not None
        assert 0 < check.distance_to_coast_km < 100

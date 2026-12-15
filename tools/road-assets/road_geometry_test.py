"""检查道路的曲率、坡度和标线间距。"""

import math
import unittest

import numpy as np

from road_geometry import (along_distance, metric_mask, resample_path, roadside_line, round_path_corners,
                           smooth_guardrail, smooth_vertical_profile)
from road_signs import sign_mesh, warning_signs


class RoadGeometryTest(unittest.TestCase):
    def test_signs_follow_the_drivers_right_on_both_approaches(self):
        angle = np.linspace(0, math.pi / 2, 49)
        curve = np.column_stack((40 * np.cos(angle), 40 * np.sin(angle), np.zeros_like(angle)))
        for base, turn in ((curve, "left"), (curve[::-1], "right")):
            kinds = ["surface"] * len(base)
            pole, forward, kind = next(warning_signs(base, 7.2, kinds, lambda x, y: 0))
            self.assertEqual(kind, turn)
            tangent = base[9, :2] - base[7, :2]
            right = tangent[[1, 0]] * [1, -1] / np.linalg.norm(tangent)
            self.assertGreater((pole[:2] - base[8, :2]) @ right, 3.82)
            self.assertGreater(forward @ tangent, 0)
            for material, polygon in sign_mesh(pole, forward, kind):
                points = np.array(polygon)
                self.assertLess(np.max((points[:, :2] - base[8, :2]) @ right), 3.6 + .8)
                if material != "steel":
                    area = np.cross(points - pole, np.roll(points, -1, axis=0) - pole).sum(axis=0)
                    self.assertLess(area[:2] @ forward, 0)
            self.assertEqual(list(warning_signs(base, 7.2, ["tunnel"] * len(base), lambda x, y: 0)), [])

    def test_signs_for_winding_road_and_cut_slope(self):
        x = np.arange(241)
        base = np.column_stack((x, 15 * np.sin(x * math.pi / 70), np.zeros_like(x)))
        kinds = ["surface"] * len(base)
        flat = list(warning_signs(base, 7.2, kinds, lambda x, y: 0))
        self.assertIn("winding", [kind for _, _, kind in flat])
        slope = next(warning_signs(base, 7.2, kinds, lambda x, y: y - 15 * np.sin(x * math.pi / 70)))
        self.assertEqual(slope[2], "rock-left")

    def test_downhill_inner_guardrail_does_not_fold_back(self):
        xy = round_path_corners([[-40, 38], [0, 0], [24, 24]])
        base = np.column_stack((xy, -0.1 * along_distance(xy)))
        tangent = np.gradient(xy, axis=0)
        normal = tangent[:, [1, 0]] * [-1, 1] / np.linalg.norm(tangent, axis=1)[:, None]
        offset = np.column_stack((normal * 3.82, np.zeros(len(base))))
        inner = base + offset
        self.assertLess(np.diff(inner[:, 0]).min(), 0)
        fixed, station = smooth_guardrail(base, inner)
        steps = np.diff(fixed, axis=0)
        self.assertTrue(np.all(steps[:, 0] > 0))
        self.assertTrue(np.all(np.diff(station) > 0))
        headings = np.arctan2(steps[:, 1], steps[:, 0])
        self.assertLess(np.max(abs(np.diff(headings))), math.radians(5))
        self.assertLess(np.max(abs(steps[:, 2]) / np.linalg.norm(steps[:, :2], axis=1)), 0.3)
        np.testing.assert_array_equal(fixed[abs(xy[:, 0]) > 10], inner[abs(xy[:, 0]) > 10])
        outer, original_station = smooth_guardrail(base, base - offset)
        np.testing.assert_array_equal(outer, base - offset)
        np.testing.assert_array_equal(original_station, along_distance(base))

        changed = np.any(inner != fixed, axis=1)
        tangent = np.gradient(fixed[:, :2], axis=0)
        directions = tangent[:, [1, 0]] * [-1, 1] / np.linalg.norm(tangent, axis=1)[:, None]
        rails = {1: (fixed, station, directions, changed)}
        edge = roadside_line(base, normal, rails, 3.6, 3.6, .108)
        stripe = roadside_line(base, normal, rails, 3.6, 3.3, .125)
        crown = base + [0, 0, .18]
        np.testing.assert_allclose(stripe, crown + (edge - crown) * (3.3 / 3.6) + [0, 0, .011])
        np.testing.assert_allclose(np.linalg.norm(edge[:, :2] - fixed[:, :2], axis=1), .22)
        delta = np.diff(edge[:, :2], axis=0)
        across = edge[:-1, :2] - base[:-1, :2]
        self.assertTrue(np.all(delta[:, 0] * across[:, 1] - delta[:, 1] * across[:, 0] > 0))

    def test_vector_corner_rounds_without_leaving_the_source_road(self):
        path = round_path_corners([[0, 0], [50, 0], [50, 50]], max_deviation=1)
        near = path[(path[:, 0] > 44) & (path[:, 1] < 6)]
        delta = np.diff(near, axis=0)
        headings = np.unwrap(np.arctan2(delta[:, 1], delta[:, 0]))
        self.assertLess(np.degrees(abs(np.diff(headings))).max(), 3)
        self.assertLessEqual(np.minimum(abs(path[:, 1]), abs(path[:, 0]-50)).max(), 1.001)
        np.testing.assert_allclose(path[[0, -1]], [[0, 0], [50, 50]])

    def test_hairpin_keeps_radius_and_smooth_tangents(self):
        radius = 115.0
        straight = np.column_stack((np.linspace(-700, 700, 72), np.full(72, -radius)))
        angle = np.linspace(-math.pi / 2, math.pi / 2, 24)
        arc = np.column_stack((700 + radius * np.cos(angle), radius * np.sin(angle)))
        exit_line = np.column_stack((np.linspace(700, -700, 72), np.full(72, radius)))
        path = resample_path(np.vstack((straight, arc, exit_line)), 5.0)
        delta = np.diff(path, axis=0)
        lengths = np.linalg.norm(delta, axis=1)
        turns = np.arccos(np.clip(np.sum(delta[:-1] * delta[1:], axis=1) / (lengths[:-1] * lengths[1:]), -1, 1))
        self.assertLess(lengths.max(), 5.01)
        self.assertLess(np.degrees(turns.max()), 3.2)
        in_arc = path[path[:, 0] > 702]
        radius_error = np.abs(np.linalg.norm(in_arc - [700, 0], axis=1) - radius)
        self.assertLess(radius_error.max(), 0.25)
        np.testing.assert_allclose(path[0], straight[0])
        np.testing.assert_allclose(path[-1], exit_line[-1])

    def test_vertical_crest_has_bounded_grade_and_curvature(self):
        x = np.arange(0, 1205, 5.0)
        points = np.column_stack((x, np.zeros_like(x)))
        height = np.where(x < 600, x * 0.10, (1200 - x) * 0.10)
        z = smooth_vertical_profile(points, height, max_grade=0.105, vertical_radius=800.0)
        grade = np.diff(z) / 5.0
        self.assertLessEqual(abs(grade).max(), 0.105001)
        self.assertLessEqual(abs(np.diff(grade)).max() / 5.0, 1 / 800 + 3e-8)
        self.assertAlmostEqual(z[0], height[0], places=6)
        self.assertAlmostEqual(z[-1], height[-1], places=6)
        self.assertGreater(z[len(z) // 2], 52.0)

    def test_tunnel_heights_and_portal_grades_are_preserved(self):
        x = np.arange(0, 1505, 5.0)
        points = np.column_stack((x, np.zeros_like(x)))
        a, b = 100, 200
        z = 20 * np.sin(x / 210)
        z[a:b + 1] = np.linspace(z[a], z[b], b - a + 1)
        output = smooth_vertical_profile(points, z, max_grade=0.105, vertical_radius=700.0, fixed_interval=(a, b))
        np.testing.assert_allclose(output[a:b + 1], z[a:b + 1], atol=1e-8)
        grades = np.diff(output) / 5.0
        self.assertLessEqual(abs(grades).max(), 0.105001)
        self.assertLessEqual(abs(np.diff(grades)).max() / 5.0, 1 / 700 + 3e-8)

    def test_marking_density_uses_metres(self):
        for spacing in (0.5, 1.0, 2.5):
            x = np.arange(0, 150 + spacing, spacing)
            points = np.column_stack((x, np.zeros_like(x)))
            mask = metric_mask(points, dash=6, gap=9)
            painted_length = np.diff(along_distance(points))[mask].sum()
            self.assertLessEqual(abs(painted_length - 60), 10)


if __name__ == "__main__":
    unittest.main()

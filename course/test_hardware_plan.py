import unittest
from hardware_plan import bounds, layout, apply_grid, recommend, plan_parallel, MIB


class Planning(unittest.TestCase):
    def test_edges_cover_once(self):
        for w, h, c, r in ((513, 385, 5, 4), (1, 7, 1, 7), (17, 1, 7, 1), (31, 23, 3, 5)):
            areas = [bounds(w, h, c, r, i) for i in range(c * r)]
            self.assertEqual(sum(a * b for _, _, a, b in areas), w * h)
            self.assertEqual(
                len({(i, j) for x, y, a, b in areas for i in range(x, x + a) for j in range(y, y + b)}),
                w * h,
            )
            for axis in (2, 3):
                sizes = [a[axis] for a in areas]
                self.assertLessEqual(max(sizes) - min(sizes), 1)
        self.assertEqual(layout(1792, 1580, 4), (2, 2))
        self.assertEqual(layout(1792, 1195, 2), (2, 1))

    def test_budget_and_topology(self):
        self.assertEqual(recommend(48, 48, 4096 * MIB, "balanced"), 48)
        self.assertEqual(recommend(48, 3, 4096 * MIB, "balanced"), 3)
        self.assertEqual(recommend(48, 48, 288 * MIB, "performance"), 2)
        self.assertEqual(recommend(48, 48, 160 * MIB, "eco"), 1)

    def test_route(self):
        base = dict(goal="balanced", backend="cpu", headroom_mib=512)
        state = dict(cpu_budget=8, automatic=True, maximum=8)
        hw = dict(visible_cores=4, pipeline="fast")
        decide = lambda op: plan_parallel(base, 1792, 1580, op, state, hw)
        self.assertEqual(decide("median")["tiles"], 4)
        self.assertEqual(decide("invert")["tiles"], 1)
        state["competing"] = 4
        self.assertEqual(decide("median")["planned_slots"], 1)
        state["degraded"] = True
        self.assertEqual(decide("median"), base)

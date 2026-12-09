import unittest

from orbit_play.motion import OrientationTracker, fuzz


class MotionTests(unittest.TestCase):
    def test_orientation_matches_chiaki_ng(self):
        # The same samples through chiaki-ng's chiaki_orientation_tracker_update and
        # apply_to_controller_state (lib/src/orientation.c) gave these orientations.
        tracker = OrientationTracker()
        results = []
        for index in range(120):
            if index < 40:
                gyro, accel = (0, 0, 0), (0, 1, 0)  # at rest, flat
            elif index < 80:
                gyro, accel = (0, 1.5, 0), (0, 1, 0)  # turning about the vertical axis
            else:
                gyro, accel = (.8, 0, 0), (0, .9, .43)  # tilting
            results.append(tracker.update(gyro, accel, (index + 1) * .004))
        expected = {0: (0, 0, 0, 1), 39: (0, 0, 0, 1), 79: (-.000645, .118428, .000063, .993683),
                    119: (.02338, .118428, .000063, .992687)}
        for index, orientation in expected.items():
            for got, want in zip(results[index], orientation):
                self.assertAlmostEqual(got, want, places=5, msg=index)

    def test_fuzz_holds_tiny_changes_and_passes_large_ones(self):
        self.assertEqual(fuzz(.5002, .5), .5)
        self.assertAlmostEqual(fuzz(.5005, .5), .75 * .5 + .25 * .5005)
        self.assertAlmostEqual(fuzz(.501, .5), .6 * .5 + .4 * .501)
        self.assertEqual(fuzz(.6, .5), .6)


if __name__ == '__main__':
    unittest.main()

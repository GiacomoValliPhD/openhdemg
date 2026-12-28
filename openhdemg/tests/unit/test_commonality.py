"""
To run the tests using unittest, execute from the openhdemg/tests directory:
    python -m unittest discover
"""


import unittest
import numpy as np
from openhdemg.library.openfiles import emg_from_samplefile
from openhdemg.library.commonality import (
    pooled_intramuscular_coherence, z_score_coherence,
)


class TestCommonality(unittest.TestCase):
    """
    Test the functions/classes in the commonality module.
    """

    def test_z_score_coherence_factor(self):
        """
        Test the z-scoring factor without overlap and with 50% overlap.
        """

        emgfile = emg_from_samplefile()  # 32.5 s

        # No overlap: 32 segments of 1 s
        res = z_score_coherence(
            pooled_intramuscular_coherence(emgfile, overlap_seconds=0)
        )
        self.assertAlmostEqual(res["factor"], np.sqrt(2 * 32))

        # 50% overlap: 64 segments of 1 s, starting every 0.5 s. The
        # correlation between adjacent Hann windows is 1/6.
        res = z_score_coherence(
            pooled_intramuscular_coherence(emgfile, overlap_seconds=0.5)
        )
        k_tilde = 64 / (1 + 2 * (63 / 64) * (1 / 6) ** 2)
        self.assertAlmostEqual(res["factor"], np.sqrt(2 * k_tilde), places=2)


if __name__ == '__main__':
    unittest.main()

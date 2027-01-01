"""Narration / descriptive-audio demotion (31 Dec 2026, 9-1-1 S02E03).

A generic underscore MP4 with a foreign episode title and no release
tokens was an audio-description rip: narration baked into the only
audio track. Its fat declared size won the detail key over the normal
720p AMZN NTb release. Suspect files must rank below every proper
release, explicitly labelled narration must never be usable, and a
proper release must not be flagged.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from app import content_identity, picker

RUNTIME = 2640  # ~44 min episode


def _stream(filename, size, name="Stream"):
    return {
        "name": name,
        "url": "https://stream.invalid/x",
        "behaviorHints": {"filename": filename, "videoSize": size},
        "_source_key": "x:aiostreams",
        picker._IDENTITY_STATE_KEY: content_identity.STRONG,
    }


# The measured pair: narration MP4 is the fatter file.
NARRATION_MP4 = _stream(
    "9-1-1_S02E03_Hjelpen kommer ikke.mp4", 1_395_864_371)
NTB = _stream(
    "9-1-1.S02E03.720p.AMZN.WEB-DL.DDP5.1.H.264-NTb.mkv", 1_100_000_000)
EXPLICIT = _stream(
    "9-1-1.S02E03.720p.AMZN.WEB-DL.H.264.Descriptive.Audio-NTb.mkv",
    1_300_000_000)


class NarrationDemotionTests(unittest.TestCase):
    def setUp(self):
        self._patches = [
            patch.object(picker.reputation, "blocked", return_value=False),
            patch.object(picker.reputation, "cooled", return_value=False),
            patch.object(picker.source_health, "is_blocked",
                         return_value=False),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def test_generic_underscore_mp4_is_suspect(self):
        self.assertTrue(picker._narration_suspect(NARRATION_MP4))
        self.assertEqual(picker._narration_free(NARRATION_MP4), 0)

    def test_explicit_narration_label_is_suspect(self):
        self.assertTrue(picker._narration_suspect(EXPLICIT))
        for label in ("Narration", "Narrated", "Audio.Description",
                      "Visually.Impaired", "Described.Video"):
            s = _stream(f"Show.S01E01.720p.WEB-DL.H.264.{label}-GRP.mkv",
                        1_000_000_000)
            self.assertTrue(picker._narration_suspect(s), label)

    def test_proper_release_not_flagged(self):
        self.assertFalse(picker._narration_suspect(NTB))
        self.assertEqual(picker._narration_free(NTB), 1)
        # A generic-looking MP4 carrying release tokens is not suspect.
        s = _stream("Show_S01E01_720p.WEB-DL.H.264-GRP.mp4", 900_000_000)
        self.assertFalse(picker._narration_suspect(s))

    def test_smaller_proper_release_outranks_narration_mp4(self):
        self.assertLess(NTB["behaviorHints"]["videoSize"],
                        NARRATION_MP4["behaviorHints"]["videoSize"])
        ranked = sorted([NARRATION_MP4, NTB], key=picker._quality_key,
                        reverse=True)
        self.assertIs(ranked[0], NTB)
        self.assertGreater(picker._quality_key(NTB),
                           picker._quality_key(NARRATION_MP4))
        # Verified/delivery ordering keeps the same demotion.
        self.assertGreater(picker._verified_quality_key((NTB, None)),
                           picker._verified_quality_key((NARRATION_MP4, None)))
        self.assertGreater(picker._probe_key(NTB),
                           picker._probe_key(NARRATION_MP4))

    def test_explicit_narration_never_usable(self):
        for profile in ("mobile", "full"):
            self.assertFalse(
                picker._usable(EXPLICIT, picker.PROFILES[profile], RUNTIME),
                profile)

    def test_proper_release_usable_on_tv_lane(self):
        self.assertTrue(
            picker._usable(NTB, picker.PROFILES["mobile"], RUNTIME))


if __name__ == "__main__":
    unittest.main()

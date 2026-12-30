"""TV tiered fallback: tier 2 (1080p H.264), tier 3 (720p HEVC),
identity fallback, and honest-empty behaviour for the mobile lane."""

from __future__ import annotations

import time
import unittest
from unittest.mock import AsyncMock, patch

from app import content_identity, picker, probe

RUNTIME = 3600


def _stream(filename, url="https://stream.invalid/x", size=2_000_000_000,
            source="x:aiostreams"):
    return {
        "name": "Stream",
        "url": url,
        "behaviorHints": {"filename": filename, "videoSize": size},
        "_source_key": source,
        picker._IDENTITY_STATE_KEY: content_identity.STRONG,
    }


class TvTierUsableTests(unittest.TestCase):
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

    def usable(self, stream, profile):
        return picker._usable(stream, picker.PROFILES[profile], RUNTIME)

    def test_tier2_accepts_1080_h264_under_cap(self):
        s = _stream("Example.Movie.2024.1080p.WEB-DL.H.264-GRP.mkv",
                    size=4_000_000_000)
        self.assertTrue(self.usable(s, "mobile_t2"))
        self.assertFalse(self.usable(s, "mobile"))
        self.assertFalse(self.usable(s, "mobile_t3"))

    def test_tier2_rejects_hevc_hdr_10bit_remux_atmos(self):
        for tag in ("HEVC", "x265", "AV1", "HDR10", "Dolby.Vision",
                    "10bit.H.264", "REMUX.H.264", "TrueHD.H.264",
                    "Atmos.H.264"):
            s = _stream(f"Example.Movie.2024.1080p.WEB-DL.{tag}-GRP.mkv",
                        size=4_000_000_000)
            self.assertFalse(self.usable(s, "mobile_t2"), tag)

    def test_tier2_rejects_over_bitrate_cap(self):
        s = _stream("Example.Movie.2024.1080p.WEB-DL.H.264-GRP.mkv",
                    size=9_000_000_000)  # 2.5 MB/s > 1.4 MB/s ceiling
        self.assertFalse(self.usable(s, "mobile_t2"))

    def test_tier2_rejects_claimed_720(self):
        s = _stream("Example.Movie.2024.720p.WEB-DL.H.264-GRP.mkv")
        self.assertTrue(self.usable(s, "mobile"))
        self.assertFalse(self.usable(s, "mobile_t2"))

    def test_tier3_accepts_720_hevc_only(self):
        s = _stream("Example.Movie.2024.720p.WEB-DL.HEVC-GRP.mkv")
        self.assertTrue(self.usable(s, "mobile_t3"))
        self.assertFalse(self.usable(s, "mobile"))
        self.assertFalse(self.usable(s, "mobile_t2"))

    def test_tier3_rejects_hdr_atmos_1080_and_h264(self):
        for name in ("Example.Movie.2024.720p.WEB-DL.HEVC.HDR-GRP.mkv",
                     "Example.Movie.2024.720p.WEB-DL.HEVC.Atmos-GRP.mkv",
                     "Example.Movie.2024.1080p.WEB-DL.HEVC-GRP.mkv",
                     "Example.Movie.2024.720p.WEB-DL.H.264-GRP.mkv"):
            self.assertFalse(self.usable(_stream(name), "mobile_t3"), name)

    def test_measured_codec_and_height_override_label(self):
        s = _stream("Example.Movie.2024.720p.WEB-DL.H.264-GRP.mkv")
        s["_vcodec_real"] = "hevc"
        self.assertFalse(self.usable(s, "mobile"))
        s = _stream("Example.Movie.2024.720p.WEB-DL.H.264-GRP.mkv")
        s["_vheight"] = 1080
        self.assertFalse(self.usable(s, "mobile"))


class TvTieredFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        picker._tv_fallback_cache.clear()
        picker._transport_ok_ctx.set([])
        self.profile = content_identity.IdentityProfile(
            media="movie", imdb_id="tt1234567",
            aliases=("Example Movie",), years=frozenset({2024}),
            runtime_seconds=RUNTIME)

    async def _run(self, raw, media="movie", media_id="tt1234567",
                   profile=None):
        profile = profile or self.profile

        async def resolve_identity(*_a, **_k):
            picker._set_identity_profile(profile)

        async def fake_probe(candidates, *_a, **_k):
            return [(s, probe.ProbeResult(True, ttfb=0.1,
                                           speed_bps=5_000_000))
                    for s in candidates]

        with (patch.object(picker.sources, "search_all",
                           return_value=["x:aiostreams"]),
              patch.object(picker.sources, "start", return_value=None),
              patch.object(picker.sources, "get",
                           new=AsyncMock(return_value=raw)),
              patch.object(picker.sources, "in_progress",
                           return_value=False),
              patch.object(picker.library, "enabled", return_value=False),
              patch.object(picker, "_resolve_identity_profile",
                           side_effect=resolve_identity),
              patch.object(picker, "_resolve_accept_langs",
                           new=AsyncMock(return_value=None)),
              patch.object(picker, "_runtime_seconds",
                           new=AsyncMock(return_value=RUNTIME)),
              patch.object(picker.probe, "probe_race",
                           side_effect=fake_probe),
              patch.object(picker.candidate_health, "should_skip",
                           return_value=False),
              patch.object(picker.reputation, "blocked",
                           return_value=False),
              patch.object(picker.reputation, "cooled",
                           return_value=False),
              patch.object(picker.source_health, "is_blocked",
                           return_value=False)):
            return await picker._tv_tiered_fallback(
                media, media_id, time.monotonic())

    async def test_tier2_serves_1080_h264_when_no_720(self):
        raw = [_stream("Example.Movie.2024.1080p.WEB-DL.H.264-GRP.mkv",
                       size=4_000_000_000)]
        # Identity must be assessed by the fallback, not pre-stamped.
        del raw[0][picker._IDENTITY_STATE_KEY]
        streams = await self._run(raw)
        self.assertEqual(1, len(streams))
        self.assertIn("Fallback 1080p H.264", streams[0]["name"])
        self.assertTrue(streams[0]["name"].startswith("⚠ 1 ·"),
                        streams[0]["name"])

    async def test_tier1_pool_gets_foreground_probe(self):
        # Race answered empty with a nonempty tier-1 pool still verifying;
        # the fallback must probe it in the foreground, not answer empty.
        raw = [_stream("Example.Movie.2024.720p.WEB-DL.H.264-GRP.mkv")]
        del raw[0][picker._IDENTITY_STATE_KEY]
        streams = await self._run(raw)
        self.assertEqual(1, len(streams))
        self.assertNotIn("Fallback", streams[0]["name"])

    async def test_tier3_serves_720_hevc_labelled(self):
        raw = [_stream("Example.Movie.2024.720p.WEB-DL.HEVC-GRP.mkv")]
        del raw[0][picker._IDENTITY_STATE_KEY]
        streams = await self._run(raw)
        self.assertEqual(1, len(streams))
        self.assertIn("Fallback 720p HEVC", streams[0]["name"])

    async def test_identity_fallback_compatible_trusted_routing(self):
        # Exact title, no episode tag: identity stays compatible. Trusted
        # IMDb routing (x:aiostreams queried by exact id/episode) plus no
        # contradiction lets it serve, labelled unverified.
        profile = content_identity.IdentityProfile(
            media="series", imdb_id="tt7654321",
            aliases=("Example Show",), years=frozenset({2024}),
            season=1, episode=2, runtime_seconds=RUNTIME)
        raw = [_stream("Example.Show.720p.WEB.H.264-GRP.mkv")]
        del raw[0][picker._IDENTITY_STATE_KEY]
        streams = await self._run(raw, media="series",
                                  media_id="tt7654321:1:2", profile=profile)
        self.assertEqual(1, len(streams))
        self.assertIn("Unverified identity", streams[0]["name"])

    async def test_upstream_nonzero_unusable_returns_empty_no_notice(self):
        raw = [_stream("Example.Movie.2024.720p.HDCAM.H.264-GRP.mkv"),
               _stream("Example.Movie.2024.2160p.WEB-DL.HEVC-GRP.mkv",
                       url="https://stream.invalid/y",
                       size=20_000_000_000)]
        for s in raw:
            del s[picker._IDENTITY_STATE_KEY]
        streams = await self._run(raw)
        self.assertEqual([], streams)

    async def test_contradiction_never_serves(self):
        raw = [_stream("Other.Movie.2024.1080p.WEB-DL.H.264-GRP.mkv",
                       size=4_000_000_000)]
        del raw[0][picker._IDENTITY_STATE_KEY]
        streams = await self._run(raw)
        self.assertEqual([], streams)

    async def test_upstream_zero_returns_nothing_found_notice(self):
        streams = await self._run([])
        self.assertEqual(1, len(streams))
        self.assertIn("Nothing Found", streams[0]["name"])

    async def test_pick_mobile_empty_enters_fallback(self):
        notice = [picker._notice_stream("not_found")]
        with (patch.object(picker, "_pick_fast",
                           new=AsyncMock(return_value=notice)),
              patch.object(picker, "_tv_tiered_fallback",
                           new=AsyncMock(return_value=[{"name": "fb"}]))
              as fb):
            streams = await picker.pick("movie", "tt1234567", "mobile")
        self.assertEqual([{"name": "fb"}], streams)
        fb.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

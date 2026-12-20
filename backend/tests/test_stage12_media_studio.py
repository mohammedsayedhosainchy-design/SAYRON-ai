"""Comprehensive tests for Stage 12: Advanced Media Studio.

Clearly separates:
1. REAL end-to-end tests using installed ffmpeg/ffprobe on synthetic PNG, WAV, and MP4 fixtures.
2. HONEST capability/unavailable tests for optional engines not installed in this container
   (OCR, rembg, local Whisper STT BN/EN, local TTS, and AI image/audio/video generation).
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from app.db.database import Database
from app.db.migrations import LATEST_SCHEMA_VERSION
from app.modules.autonomous_agent import AutonomousAgentService
from app.modules.media_studio import (
    MediaNotFoundError,
    MediaSecurityError,
    MediaStudioService,
    MediaUnavailableError,
    detect_media_capabilities,
)
from app.modules.media_studio.security import resolve_confined_path, redact_metadata_secrets

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _make_png(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "color=c=green:s=160x120:d=1",
            "-frames:v", "1",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _make_wav_with_silence(path: Path) -> None:
    # 0.8s tone + 0.8s silence + 0.8s tone so silencedetect finds real speech/silence segments
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=0.8",
            "-f", "lavfi", "-i", "sine=frequency=660:duration=0.8",
            "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[out]",
            "-map", "[out]",
            "-ar", "16000", "-ac", "1",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _make_mp4(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=2:size=160x120:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=520:duration=2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class TestStage12MediaStudio(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.db = Database(self.tmp_path / "test_media.db")
        self.db.initialize()
        self.svc = MediaStudioService(
            db=self.db,
            storage_dir=self.tmp_path / "media_store",
        )

    def tearDown(self) -> None:
        self.svc.cleanup_privacy_session()
        self.svc.cleanup_temp_files()
        self.tmp.cleanup()

    def test_schema_v9_media_tables_exist(self) -> None:
        health = self.db.health_check()
        self.assertEqual(health["schema_version"], LATEST_SCHEMA_VERSION)
        self.assertIn("media_assets", health["tables"])
        self.assertIn("media_jobs", health["tables"])
        self.assertIn("media_outputs", health["tables"])

    def test_capabilities_report_honestly(self) -> None:
        caps = detect_media_capabilities()
        self.assertEqual(caps["ffmpeg"], HAS_FFMPEG)
        status = self.svc.get_status()
        self.assertFalse(status["raw_audio_retained_by_default"])
        self.assertTrue(status["privacy_session_isolation"])

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe required for real media processing tests")
    def test_real_image_metadata_resize_crop_convert_compress_enhance(self) -> None:
        img_file = self.tmp_path / "sample.png"
        _make_png(img_file)
        asset = self.svc.register_media_bytes(filename="sample.png", data=img_file.read_bytes())
        self.assertEqual(asset.media_type.value, "image")

        info = self.svc.analyze_image(asset.asset_id)
        self.assertEqual(info["metadata"]["video"]["width"], 160)
        self.assertEqual(info["metadata"]["video"]["height"], 120)

        resized = self.svc.process_image(
            asset.asset_id,
            operation="resize",
            target_format="jpg",
            width=80,
            height=60,
            quality=75,
        )
        self.assertEqual(resized["job"]["status"], "completed")
        out_id = resized["output"]["output_id"]
        _, out_path = self.svc.get_output_file(out_id)
        self.assertTrue(out_path.is_file())
        self.assertGreater(out_path.stat().st_size, 0)

        cropped = self.svc.process_image(
            asset.asset_id,
            operation="crop",
            target_format="webp",
            crop={"x": 10, "y": 10, "width": 64, "height": 64},
            enhance=True,
        )
        self.assertEqual(cropped["job"]["status"], "completed")

        # Cleanup output
        self.assertTrue(self.svc.delete_output(out_id)["ok"])

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe required for real audio tests")
    def test_real_audio_metadata_vad_convert_trim_and_no_raw_retention(self) -> None:
        wav_file = self.tmp_path / "voice_sample.wav"
        _make_wav_with_silence(wav_file)

        # Default: raw audio is NOT retained permanently
        asset = self.svc.register_media_bytes(filename="voice_sample.wav", data=wav_file.read_bytes())
        self.assertTrue(asset.ephemeral_raw_audio)
        self.assertEqual(asset.metadata.get("has_audio"), True)

        vad_res = self.svc.process_audio(asset.asset_id, operation="vad", noise_db=-35.0, min_silence_sec=0.4)
        self.assertEqual(vad_res["job"]["status"], "completed")
        self.assertGreaterEqual(len(vad_res["vad"]["silence_segments"]), 1)
        self.assertGreaterEqual(len(vad_res["vad"]["active_segments"]), 1)

        trimmed = self.svc.process_audio(
            asset.asset_id,
            operation="trim",
            target_format="mp3",
            start_sec=0.1,
            end_sec=0.7,
        )
        self.assertEqual(trimmed["job"]["status"], "completed")
        # Ephemeral raw audio should be purged after processing
        with self.assertRaises(MediaNotFoundError):
            self.svc.inspect_asset(asset.asset_id)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe required for real video tests")
    def test_real_video_analyze_thumbnail_frames_audio_trim_compress_subtitles(self) -> None:
        mp4_file = self.tmp_path / "clip.mp4"
        _make_mp4(mp4_file)
        asset = self.svc.register_media_bytes(filename="clip.mp4", data=mp4_file.read_bytes())

        analysis = self.svc.analyze_video(asset.asset_id, scene_threshold=0.35)
        self.assertIn("duration", analysis["summary"])
        self.assertEqual(analysis["metadata"]["video"]["width"], 160)

        thumb = self.svc.generate_video_thumbnail(asset.asset_id, at_seconds=0.3, width=120)
        self.assertEqual(thumb["job"]["status"], "completed")

        frames = self.svc.extract_video_frames(asset.asset_id, fps=1.0, max_frames=2)
        self.assertEqual(len(frames["outputs"]), 2)

        extracted_audio = self.svc.process_video(asset.asset_id, operation="extract_audio", target_format="wav")
        self.assertEqual(extracted_audio["job"]["status"], "completed")

        trimmed = self.svc.process_video(asset.asset_id, operation="trim", target_format="mp4", start_sec=0.0, end_sec=1.0)
        self.assertEqual(trimmed["job"]["status"], "completed")

        compressed = self.svc.process_video(asset.asset_id, operation="compress", target_format="mp4", crf=32, width=128)
        self.assertEqual(compressed["job"]["status"], "completed")

        srt = self.svc.generate_subtitles(
            asset.asset_id,
            segments=[{"start": 0.0, "end": 1.2, "text": "Hello SAYRON"}],
            fmt="srt",
        )
        self.assertIn("00:00:00,000 --> 00:00:01,200", srt["subtitles"])
        vtt = self.svc.generate_subtitles(
            asset.asset_id,
            segments=[{"start": 0.0, "end": 1.2, "text": "স্বাগতম SAYRON"}],
            fmt="vtt",
        )
        self.assertTrue(vtt["subtitles"].startswith("WEBVTT"))

    def test_honest_unavailable_optional_engines_and_generation_adapters(self) -> None:
        # Provider registry must honestly report unconfigured generation providers
        providers = self.svc.list_providers()
        by_id = {p["provider_id"]: p for p in providers}
        self.assertEqual(by_id["local_ffmpeg"]["status"], "available" if HAS_FFMPEG else "unavailable")
        self.assertEqual(by_id["video_gen_adapter"]["status"], "not_configured")
        self.assertEqual(by_id["audio_gen_adapter"]["status"], "not_configured")

        img_gen = self.svc.generate_media(modality="image", prompt="emerald logo")
        self.assertFalse(img_gen["ok"])
        self.assertEqual(img_gen["status"], "not_configured")

        vid_gen = self.svc.generate_media(modality="video", prompt="short promo clip")
        self.assertFalse(vid_gen["ok"])
        self.assertTrue(vid_gen.get("paid_approval_required"))

        tts = self.svc.synthesize_tts("Hello world", language="en")
        self.assertFalse(tts["ok"])
        self.assertEqual(tts["status"], "unavailable")

        if HAS_FFMPEG:
            img_file = self.tmp_path / "ocr_test.png"
            _make_png(img_file)
            asset = self.svc.register_media_bytes(filename="ocr_test.png", data=img_file.read_bytes())
            ocr = self.svc.image_ocr(asset.asset_id)
            self.assertEqual(ocr["status"], "unavailable")
            with self.assertRaises(MediaUnavailableError):
                self.svc.process_image(asset.asset_id, operation="remove_background", target_format="png")

    def test_security_privacy_isolation_and_metadata_redaction(self) -> None:
        with self.assertRaises(MediaSecurityError):
            self.svc.register_media_bytes(filename="script.exe", data=b"MZ123")
        with self.assertRaises(MediaSecurityError):
            self.svc.register_media_bytes(filename="empty.png", data=b"")
        with self.assertRaises(MediaSecurityError):
            resolve_confined_path(self.tmp_path, "../../etc/shadow")

        redacted = redact_metadata_secrets({"comment": "token api_key=sk-1234567890abcdefghij"})
        self.assertNotIn("sk-1234567890abcdefghij", redacted["comment"])

        if HAS_FFMPEG:
            before = self.db.health_check()["table_counts"]["media_jobs"]
            img_file = self.tmp_path / "priv.png"
            _make_png(img_file)
            asset = self.svc.register_media_bytes(
                filename="priv.png",
                data=img_file.read_bytes(),
                privacy_session=True,
            )
            self.svc.process_image(asset.asset_id, operation="resize", target_format="jpg", width=64)
            after = self.db.health_check()["table_counts"]["media_jobs"]
            self.assertEqual(before, after)
            removed = self.svc.cleanup_privacy_session()
            self.assertGreaterEqual(removed, 2)

    def test_autonomous_agent_stage12_integration(self) -> None:
        agent = AutonomousAgentService(db=self.db, media_service=self.svc)
        task = agent.create_task(goal="Check video thumbnail and ffmpeg capability")
        plan_res = agent.generate_plan(task["task_id"], use_ai_planner=False)
        caps = [s["capability"] for s in plan_res["plan"]["steps"]]
        self.assertIn("media_studio", caps)
        agent.approve_plan(task["task_id"])
        final = agent.start_task(task["task_id"])
        self.assertEqual(final["task"]["status"], "completed")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from monitor_desktop.video_tools import BUILTIN_LOOK_NAMES, MonitorSettings, apply_cube_lut, built_in_lut, load_cube_lut, process_frame


def _per_pixel_cube_lut(frame: np.ndarray, lut: np.ndarray, amount: float) -> np.ndarray:
    """Reference: normalise, round and gather every pixel in float."""
    size = lut.shape[0]
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    coords = np.clip((rgb * (size - 1)).round().astype(np.int32), 0, size - 1)
    graded = lut[coords[:, :, 0], coords[:, :, 1], coords[:, :, 2]]
    graded_bgr = cv2.cvtColor(np.clip(graded * 255, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    amount = float(np.clip(amount, 0, 1))
    return cv2.addWeighted(frame, 1 - amount, graded_bgr, amount, 0)


class VideoToolsTests(unittest.TestCase):
    def test_process_frame_applies_desqueeze_and_assists(self) -> None:
        frame = np.zeros((80, 120, 3), dtype=np.uint8)
        frame[:, 60:] = (255, 255, 255)
        settings = MonitorSettings(zebra=True, peaking=True, guide=True, desqueeze=1.5)
        processed = process_frame(frame, settings, None)
        self.assertEqual(processed.shape, (80, 180, 3))
        self.assertEqual(processed.dtype, np.uint8)

    def test_load_cube_lut_reads_valid_file(self) -> None:
        values = "\n".join("0.0 0.0 0.0" for _ in range(8))
        with tempfile.TemporaryDirectory() as directory:
            lut_path = Path(directory) / "test.cube"
            lut_path.write_text(f"LUT_3D_SIZE 2\n{values}\n", encoding="utf-8")
            lut = load_cube_lut(str(lut_path))
        self.assertIsNotNone(lut)
        assert lut is not None
        self.assertEqual(lut.shape, (2, 2, 2, 3))

    def test_built_in_looks_are_usable_cube_luts(self) -> None:
        neutral = built_in_lut("Neutral")
        warm = built_in_lut("Warm Film")

        self.assertIsNone(neutral)
        self.assertEqual(BUILTIN_LOOK_NAMES[0], "Neutral")
        assert warm is not None
        self.assertEqual(warm.shape, (17, 17, 17, 3))
        self.assertTrue(np.all((warm >= 0) & (warm <= 1)))

    def test_cube_lut_uses_the_nearest_entry_in_bgr_order(self) -> None:
        lut = np.zeros((2, 2, 2, 3), dtype=np.float32)
        lut[1, 0, 0] = (1.0, 0.0, 0.0)
        lut[0, 0, 1] = (0.0, 0.0, 0.2)
        # BGR pixels: red, blue, red 127 (rounds down), red 128 (rounds up).
        frame = np.array([[[0, 0, 255], [255, 0, 0], [0, 0, 127], [0, 0, 128]]], dtype=np.uint8)

        graded = apply_cube_lut(frame, lut, 1.0)

        self.assertEqual(graded.tolist(), [[[0, 0, 255], [51, 0, 0], [0, 0, 0], [0, 0, 255]]])

    def test_cube_lut_matches_the_per_pixel_reference(self) -> None:
        rng = np.random.default_rng(5)
        levels = np.arange(256, dtype=np.uint8)
        every_level = np.stack((levels, levels[::-1], np.roll(levels, 85)), axis=-1)[np.newaxis]
        frames = (every_level, rng.integers(0, 256, size=(48, 64, 3), dtype=np.uint8))
        luts = (
            built_in_lut("Warm Film"),
            built_in_lut("Monochrome"),
            rng.random((33, 33, 33, 3), dtype=np.float32) * 1.2 - 0.1,
        )
        for lut in luts:
            for frame in frames:
                for source in (frame, frame[:, ::-1]):
                    for amount in (1.0, 0.35):
                        np.testing.assert_array_equal(
                            apply_cube_lut(source, lut, amount), _per_pixel_cube_lut(source, lut, amount)
                        )


if __name__ == "__main__":
    unittest.main()

import unittest
from pathlib import Path

import cv2
import numpy as np

from src.eye_classifier import EyeClassifier


IMAGES = Path(__file__).with_name("images")


class ClassifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.classifier = EyeClassifier()
        cls.classifier.classify(np.zeros((32, 32, 3), dtype=np.uint8))

    def test_preprocessing(self):
        image = np.full((48, 64, 3), [0, 127, 255], dtype=np.uint8)
        tensor = self.classifier.preprocess(image)
        self.assertEqual(tensor.shape, (1, 3, 32, 32))
        self.assertEqual(tensor.dtype, np.float32)
        self.assertTrue(tensor.flags.c_contiguous)
        np.testing.assert_allclose(
            tensor, np.broadcast_to(np.array([-127, 0, 128])[None, :, None, None]
                                    / 255, tensor.shape)
        )

    def test_invalid_image(self):
        with self.assertRaises(ValueError):
            self.classifier.classify(np.empty((0, 0, 3), dtype=np.uint8))
        with self.assertRaises(ValueError):
            self.classifier.classify(np.zeros((32, 32), dtype=np.uint8))

    def test_static_images(self):
        cases = (
            ("open-neo.png", "open"),
            ("open-omz.png", "open"),
            ("closed-pixabay.png", "closed"),
            ("closed-omz.png", "closed"),
            ("partial-blink-17.png", "partial (exploratory)"),
            ("partial-blink-37.png", "partial (exploratory)"),
        )
        print("\nimage | expected | predicted | open | closed | inference_ms", flush=True)
        for filename, expected in cases:
            with self.subTest(image=filename):
                image = cv2.imread(str(IMAGES / filename), cv2.IMREAD_COLOR)
                self.assertIsNotNone(image, filename)
                prediction = self.classifier.classify(image)
                scores = prediction.scores
                print(
                    f"{filename} | {expected} | {prediction.label} | "
                    f"{scores['open']:.6f} | {scores['closed']:.6f} | "
                    f"{prediction.inference_ms:.3f}", flush=True
                )
                self.assertEqual(set(scores), {"open", "closed"})
                self.assertTrue(all(0.0 <= score <= 1.0 for score in scores.values()))
                self.assertAlmostEqual(sum(scores.values()), 1.0, places=5)
                self.assertEqual(prediction.label, max(scores, key=scores.__getitem__))
                self.assertGreater(prediction.inference_ms, 0.0)
                if expected in ("open", "closed"):
                    self.assertEqual(prediction.label, expected)

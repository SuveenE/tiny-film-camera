from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src" / "tiny-film-cam"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

import web


class RecentReviewTest(unittest.TestCase):
    def test_review_controls_are_hidden_until_review_and_leave_scrolling_native(self):
        page = web.render_page().decode()
        self.assertIn('id="review-navigation" role="group" aria-label="Review recent captures" hidden', page)
        self.assertIn('aria-label="Newer capture"', page)
        self.assertIn('aria-label="Older capture"', page)
        self.assertIn("touch-action: pan-y pinch-zoom", page)
        self.assertIn('latestFrame.dataset.media !== "image"', page)
        self.assertIn('bindReviewNavigation();', page)
        self.assertIn('setPreviewMode(true);', page)
        self.assertIn('preview.draggable = false;', page)

    @unittest.skipUnless(shutil.which("node"), "Node is required for the review gestures")
    def test_review_gesture_direction_threshold_and_no_wrapping(self):
        script = web.render_page().decode().split("<script>")[1].split("</script>")[0]
        functions = script[script.index("function stepReview("):script.index("function bindReviewNavigation(")]
        subprocess.run(
            ["node", "-e", functions + """
            const assert = require("node:assert/strict");
            assert.equal(reviewSwipeStep(-100, 3), 1);
            assert.equal(reviewSwipeStep(100, -3), -1);
            assert.equal(reviewSwipeStep(47, 0), 0);
            assert.equal(reviewSwipeStep(80, 95), 0);
            assert.equal(reviewSwipeStep(-60, 50), 0);
            assert.equal(reviewSwipeStep(0, 100), 0);
            let isGalleryPage = false, previewRequested = false, selectedCaptureIndex = 0;
            let captureImages = [{}, {}, {}], reviewNavigation = {hidden: false};
            function selectCapture(index) { selectedCaptureIndex = index; }
            stepReview(-1);
            assert.equal(selectedCaptureIndex, 0);
            stepReview(1);
            assert.equal(selectedCaptureIndex, 1);
            stepReview(1);
            stepReview(1);
            assert.equal(selectedCaptureIndex, 2);
            previewRequested = true;
            stepReview(-1);
            assert.equal(selectedCaptureIndex, 2);
            previewRequested = false;
            stepReview(-1);
            assert.equal(selectedCaptureIndex, 1);
            reviewNavigation.hidden = true;
            stepReview(-1);
            assert.equal(selectedCaptureIndex, 1);
            """],
            check=True,
        )

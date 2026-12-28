import unittest
from kaggle_batch_failsafe import BudgetConfig, run_failsafe_batch


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, seconds: float):
        self.t += seconds


class TestKaggleBatchFailsafe(unittest.TestCase):
    def test_drains_audio_then_art_until_budget_safety_margin(self):
        clock = FakeClock()
        audio_queue = [{"chapter": 296}, {"chapter": 297}, {"chapter": 298}]
        art_queue = [{"chapter": 295}]

        def claim_audio():
            return audio_queue.pop(0) if audio_queue else None

        def do_audio(job):
            clock.advance(600)  # 10 min per chapter audio
            # Completing audio unlocks scene-based art for the same chapter.
            art_queue.append({"chapter": job["chapter"]})
            return {"verified": True}

        def claim_art():
            return art_queue.pop(0) if art_queue else None

        def do_art(job):
            clock.advance(300)  # 5 min per chapter images
            return {"verified": True}

        # 60m budget, 15m safety margin, 10m est -> stops claiming once elapsed > 35m
        budget = BudgetConfig(
            session_budget_seconds=3600,
            safety_margin_seconds=900,
            estimated_chapter_seconds=600,
        )
        summary = run_failsafe_batch(
            claim_next_audio=claim_audio,
            process_audio_and_archive=do_audio,
            claim_next_art=claim_art,
            process_art_and_archive=do_art,
            clock=clock,
            budget=budget,
        )
        self.assertEqual(summary["stop_reason"], "budget_safety_margin")
        self.assertEqual(summary["completed_audio"], [296, 297, 298])
        # After 30m audio (elapsed=1800), 295 art fits (elapsed=2100, remaining=1500 >= 900+600),
        # so 296 art also fits (elapsed=2400, remaining=1200 < 1500); then it stops cleanly at margin.
        self.assertEqual(summary["completed_art"], [295, 296])
        self.assertEqual(summary["failed"], [])

    def test_continues_after_single_chapter_failure_and_stops_when_empty(self):
        clock = FakeClock()
        audio_queue = [{"chapter": 296}, {"chapter": 297}]
        art_queue = []

        def do_audio(job):
            clock.advance(60)
            if job["chapter"] == 296:
                raise RuntimeError("transient chapter error")
            return {"verified": True}

        summary = run_failsafe_batch(
            claim_next_audio=lambda: audio_queue.pop(0) if audio_queue else None,
            process_audio_and_archive=do_audio,
            claim_next_art=lambda: art_queue.pop(0) if art_queue else None,
            process_art_and_archive=lambda j: {"verified": True},
            clock=clock,
            budget=BudgetConfig(session_budget_seconds=3600, safety_margin_seconds=300, estimated_chapter_seconds=300),
        )
        self.assertEqual(summary["stop_reason"], "queue_empty")
        self.assertEqual(summary["completed_audio"], [297])
        self.assertEqual(summary["failed"], [{"kind": "audio", "chapter": 296, "error": "RuntimeError"}])


if __name__ == "__main__":
    unittest.main()

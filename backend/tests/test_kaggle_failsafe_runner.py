import json
import os
import unittest
from kaggle_failsafe_runner import (
    COLAB_VISUAL_PARITY,
    REQUIRED_KAGGLE_SECRETS,
    build_failsafe_notebook,
    load_kaggle_secrets_into_env,
)


class TestKaggleFailsafeRunner(unittest.TestCase):
    def test_visual_parity_matches_colab_with_real_bin_weight(self):
        self.assertEqual(COLAB_VISUAL_PARITY["base_model"], "cagliostrolab/animagine-xl-4.0")
        self.assertEqual(COLAB_VISUAL_PARITY["adapter_repo"], "h94/IP-Adapter")
        self.assertEqual(COLAB_VISUAL_PARITY["adapter_weight_name"], "ip-adapter_sdxl.bin")
        self.assertEqual(COLAB_VISUAL_PARITY["width"], 1344)
        self.assertEqual(COLAB_VISUAL_PARITY["height"], 768)
        self.assertEqual(COLAB_VISUAL_PARITY["num_inference_steps"], 28)
        self.assertEqual(COLAB_VISUAL_PARITY["guidance_scale"], 5.0)
        self.assertEqual(COLAB_VISUAL_PARITY["ip_adapter_scale"], 0.55)
        self.assertEqual(COLAB_VISUAL_PARITY["output_format"], "WEBP")
        self.assertEqual(COLAB_VISUAL_PARITY["output_quality"], 94)

    def test_notebook_has_no_embedded_secrets_and_unlimited_mode(self):
        nb = build_failsafe_notebook()
        raw = json.dumps(nb)
        self.assertEqual(nb["nbformat"], 4)
        self.assertIn("ip-adapter_sdxl.bin", raw)
        self.assertIn("UserSecretsClient", raw)
        self.assertIn("MAX_CHAPTERS = None", raw)
        # Never contain placeholder/real token markers
        self.assertNotIn("KGAT_", raw)
        self.assertNotIn("AIza", raw)

    def test_load_secrets_fails_fast_when_missing(self):
        with self.assertRaises(RuntimeError):
            load_kaggle_secrets_into_env(lambda k: None)

    def test_load_secrets_populates_env_without_returning_values(self):
        backup = {k: os.environ.get(k) for k in REQUIRED_KAGGLE_SECRETS}
        try:
            res = load_kaggle_secrets_into_env(lambda k: "dummy-" + k if k in REQUIRED_KAGGLE_SECRETS else None)
            self.assertEqual(set(res["present"]), set(REQUIRED_KAGGLE_SECRETS))
            self.assertFalse(res["art_enabled"])
            self.assertNotIn("dummy-", json.dumps(res))
        finally:
            for k, v in backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()

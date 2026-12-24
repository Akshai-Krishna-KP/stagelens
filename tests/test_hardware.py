import unittest
from unittest.mock import patch

from stagelens.hardware import Device, GIB, assess_device, estimate_memory, model_details


class HardwareTests(unittest.TestCase):
    def details(self, **overrides):
        return {"weights": 2 * GIB, "source": "test", "installed": True,
                "info": {}, "ram_resident": 0, "vram_resident": 0, **overrides}

    def test_full_gpu_with_headroom_is_smooth_estimate(self):
        device = Device(16 * GIB, 8 * GIB, 8, 12 * GIB, 16 * GIB, "Test GPU")
        self.assertEqual(assess_device(device, self.details(), 8192)["rating"], "can run smoothly")

    def test_cpu_is_runnable_but_not_optimal(self):
        device = Device(16 * GIB, 8 * GIB, 8)
        self.assertEqual(assess_device(device, self.details(), 8192)["rating"], "can run, but not optimal")

    def test_available_not_total_memory_controls_fit(self):
        device = Device(64 * GIB, GIB, 8)
        self.assertEqual(assess_device(device, self.details(), 8192)["rating"], "cannot run this model")

    def test_unknown_size_is_not_invented(self):
        device = Device(64 * GIB, 32 * GIB, 8)
        self.assertEqual(assess_device(device, self.details(weights=None), 8192)["rating"], "unknown")

    def test_unified_memory_is_not_double_counted(self):
        device = Device(8 * GIB, 3 * GIB, 8, 3 * GIB, 8 * GIB, "Apple", True)
        self.assertEqual(assess_device(device, self.details(), 8192)["rating"], "cannot run this model")

    def test_loaded_model_memory_can_be_reused(self):
        device = Device(16 * GIB, 3 * GIB, 8)
        details = self.details(ram_resident=3 * GIB)
        self.assertEqual(assess_device(device, details, 8192)["rating"], "can run, but not optimal")

    def test_larger_context_requires_more_memory(self):
        self.assertGreater(estimate_memory(GIB, 16384, {})[0], estimate_memory(GIB, 4096, {})[0])



    def test_unavailable_local_metadata_leaves_size_unknown(self):
        with patch("stagelens.hardware.client") as mocked:
            mocked.return_value.list.side_effect = ConnectionError("offline")
            self.assertIsNone(model_details("unknown:tag", 5)["weights"])

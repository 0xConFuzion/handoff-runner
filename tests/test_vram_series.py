#!/usr/bin/env python3
"""Test script to verify VRAM fields are properly included in series output."""

import tempfile
import time
from pathlib import Path
from handoff_runner.performance.storage import PerfStore

def test_series_includes_vram_fields():
    """Test that the series method includes gpu_mem_used and gpu_mem_total fields."""
    
    # Create a temporary database file
    with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
        db_path = f.name
    
    try:
        # Initialize storage
        store = PerfStore(db_path)
        store.initialize()
        
        # Insert test sample with VRAM data
        sample = {
            "ts": time.time(),
            "run_id": 1,
            "item_id": 1,
            "cpu_pct": 50.0,
            "rss_bytes": 1000000,
            "gpu_util": 75.0,
            "gpu_mem_used": 2048000000,  # 2GB
            "gpu_mem_total": 8589934592,  # 8GB
            "gpu_power_w": 150.0,
            "cpu_temp_c": 65.0,
            "gpu_temp_c": 75.0,
        }
        
        store.insert_sample(sample)
        
        # Get series data
        series = store.series(900, 10)
        
        # Verify all expected fields are present
        expected_fields = [
            "t", "cpu", "rss", "gpu", "power", 
            "cpu_temp", "gpu_temp", "disk_read", "disk_write", 
            "ai_cpu", "kv_cache", "gpu_mem_used", "gpu_mem_total"
        ]
        
        for field in expected_fields:
            assert field in series, f"Missing field: {field}"
            assert isinstance(series[field], list), f"Field {field} should be a list"
        
        # Verify that VRAM fields have values
        assert len(series["gpu_mem_used"]) >= 1
        assert len(series["gpu_mem_total"]) >= 1
        
        print("✓ All VRAM fields are properly included in series output")
        print(f"✓ gpu_mem_used: {series['gpu_mem_used']}")
        print(f"✓ gpu_mem_total: {series['gpu_mem_total']}")
        
    finally:
        # Clean up
        Path(db_path).unlink(missing_ok=True)

if __name__ == "__main__":
    test_series_includes_vram_fields()
    print("All tests passed!")
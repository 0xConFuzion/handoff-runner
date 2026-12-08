"""Unit tests for the model storage rename and stored-path rewrite.

Existing installs keep models under ``models/hf``; the app now uses
``models/huggingface``. The migration must move files without ever
overwriting a collision, be idempotent, and rewrite a stored ``model_path``.
"""
from __future__ import annotations

from pathlib import Path

from handoff_runner.integrations.model_downloads import (
    migrate_model_storage,
    rewrite_stored_path,
)


def test_moves_hf_into_huggingface(tmp_path):
    models = tmp_path / "models"
    old = models / "hf" / "acme" / "repo" / "model.gguf"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"weights")

    renamed = migrate_model_storage(models)

    assert renamed == {
        str((models / "hf").resolve()): str((models / "huggingface").resolve())
    }
    assert not (models / "hf").exists()
    moved = models / "huggingface" / "acme" / "repo" / "model.gguf"
    assert moved.read_bytes() == b"weights"


def test_collisions_are_kept_not_overwritten(tmp_path):
    models = tmp_path / "models"
    old = models / "hf" / "repo" / "model.gguf"
    new = models / "huggingface" / "repo" / "model.gguf"
    old.parent.mkdir(parents=True)
    new.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    new.write_bytes(b"new")

    migrate_model_storage(models)

    # The existing target wins; the old copy is left behind rather than lost.
    assert new.read_bytes() == b"new"
    assert old.read_bytes() == b"old"


def test_is_idempotent(tmp_path):
    models = tmp_path / "models"
    (models / "hf" / "repo").mkdir(parents=True)
    (models / "hf" / "repo" / "model.gguf").write_bytes(b"w")

    assert migrate_model_storage(models)
    assert migrate_model_storage(models) == {}


def test_noop_without_old_folder(tmp_path):
    assert migrate_model_storage(tmp_path / "models") == {}


def test_rewrite_stored_path(tmp_path):
    old = str(tmp_path / "models" / "hf")
    new = str(tmp_path / "models" / "huggingface")
    renamed = {old: new}

    assert rewrite_stored_path(old + "/a/b.gguf", renamed, tmp_path) == new + "/a/b.gguf"
    outside = str(tmp_path / "other" / "b.gguf")
    assert rewrite_stored_path(outside, renamed, tmp_path) == outside
    assert rewrite_stored_path("", renamed, tmp_path) == ""


def test_rewrite_relative_path_uses_base_dir(tmp_path):
    renamed = {
        str((tmp_path / "models" / "hf").resolve()): str(
            (tmp_path / "models" / "huggingface").resolve()
        )
    }

    result = rewrite_stored_path("models/hf/x.gguf", renamed, tmp_path)

    assert result.endswith("huggingface/x.gguf")
    assert Path(result).is_absolute()

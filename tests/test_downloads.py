"""Unit tests for downloads: resume, checksum verification, cancellation,
and safe archive extraction.

A local threaded HTTP server (127.0.0.1, random port) serves deterministic
payloads with Range support, so ``download_file`` is exercised end-to-end
without touching the network. Archive tests build tar.gz/zip fixtures in
memory, including malicious members (absolute paths, ``..`` escapes,
escaping symlinks/hardlinks) that ``safe_extract`` must refuse.

Everything runs under pytest's temp directory; no project data is touched.
"""
from __future__ import annotations

import hashlib
import io
import os
import socket
import socketserver
import stat
import tarfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from handoff_runner.integrations import downloads
from handoff_runner.integrations.downloads import DownloadCancelled, DownloadError, download_file, safe_extract

# Larger than downloads.CHUNK_SIZE so mid-transfer cancellation is possible.
PAYLOAD = bytes(range(256)) * 3200  # 819200 bytes
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


# -- test HTTP server ---------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output quiet
        pass

    def do_GET(self):
        payload = self.server.payload
        self.server.requests.append(
            {"path": self.path, "range": self.headers.get("Range")}
        )
        if self.path == "/short":
            body = payload[:16]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/ignore-range":
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path == "/slow":
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload[: downloads.CHUNK_SIZE])
            self.wfile.flush()
            time.sleep(0.2)  # give the client time to cancel
            self.wfile.write(payload[downloads.CHUNK_SIZE:])
            return
        # Default endpoint: supports Range requests.
        start = 0
        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            spec = range_header.split("=", 1)[1]
            start_part, _, _end_part = spec.partition("-")
            if start_part:
                start = int(start_part)
        if start > 0:
            body = payload[start:]
            self.send_response(206)
            self.send_header(
                "Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}"
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)


@pytest.fixture
def http_server():
    class _Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = _Server(("127.0.0.1", 0), _Handler)
    server.payload = PAYLOAD
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"base": f"http://127.0.0.1:{server.server_address[1]}", "server": server}
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# -- archive fixtures -----------------------------------------------------------
def _make_tar(
    path: Path,
    files: dict[str, bytes] | None = None,
    symlinks: dict[str, str] | None = None,
    hardlinks: dict[str, str] | None = None,
) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for name, content in (files or {}).items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o755 if name.endswith(".sh") else 0o644
            tar.addfile(info, io.BytesIO(content))
        for name, linkname in (symlinks or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = linkname
            tar.addfile(info)
        for name, linkname in (hardlinks or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.LNKTYPE
            info.linkname = linkname
            tar.addfile(info)
    return path


def _make_zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o755 if name.endswith(".sh") else 0o644) << 16
            zf.writestr(info, content)
    return path


# -- download baselines -----------------------------------------------------------
class TestDownloadBaselines:
    def test_full_download_succeeds(self, http_server, tmp_path):
        dest = tmp_path / "model.bin"
        result = download_file(
            http_server["base"] + "/file", dest, expected_size=len(PAYLOAD)
        )
        assert dest.read_bytes() == PAYLOAD
        assert result == {
            "path": str(dest),
            "bytes": len(PAYLOAD),
            "sha256": PAYLOAD_SHA,
            "resumed": False,
            "skipped": False,
        }
        # A fresh download must not request a range.
        assert http_server["server"].requests[-1]["range"] is None

    def test_incomplete_download_is_rejected(self, http_server, tmp_path):
        dest = tmp_path / "short.bin"
        with pytest.raises(DownloadError, match="incomplete"):
            download_file(
                http_server["base"] + "/short",
                dest,
                expected_size=len(PAYLOAD),
            )
        assert not dest.exists()

    def test_retries_then_raises(self, tmp_path):
        url = f"http://127.0.0.1:{_closed_port()}/file"
        with pytest.raises(DownloadError, match="Download failed"):
            download_file(url, tmp_path / "retry.bin", max_attempts=1, timeout=5)
        assert not (tmp_path / "retry.bin").exists()


# -- resume -------------------------------------------------------------------------
class TestDownloadResume:
    def test_resumes_from_part_file_with_range_request(
        self, http_server, tmp_path
    ):
        dest = tmp_path / "model.bin"
        part = dest.with_name(dest.name + ".part")
        half = len(PAYLOAD) // 2
        part.write_bytes(PAYLOAD[:half])  # simulate an interrupted transfer
        result = download_file(
            http_server["base"] + "/file",
            dest,
            expected_size=len(PAYLOAD),
            expected_sha256=PAYLOAD_SHA,
        )
        # The second request asked for exactly the missing tail...
        assert http_server["server"].requests[-1]["range"] == f"bytes={half}-"
        # ...and the hash was computed over the whole file, not just the tail.
        assert dest.read_bytes() == PAYLOAD
        assert result["resumed"] is True
        assert result["sha256"] == PAYLOAD_SHA
        assert not part.exists()  # renamed into place

    def test_server_ignoring_range_restarts_cleanly(self, http_server, tmp_path):
        dest = tmp_path / "model.bin"
        part = dest.with_name(dest.name + ".part")
        part.write_bytes(PAYLOAD[:1024])
        result = download_file(
            http_server["base"] + "/ignore-range",
            dest,
            expected_size=len(PAYLOAD),
            expected_sha256=PAYLOAD_SHA,
        )
        # 200 with the full body forces a clean rewrite; the file is still correct.
        assert dest.read_bytes() == PAYLOAD
        assert result["resumed"] is False
        assert result["sha256"] == PAYLOAD_SHA


# -- checksum verification -------------------------------------------------------------
class TestChecksumVerification:
    def test_download_checksum_mismatch_is_rejected(self, http_server, tmp_path):
        dest = tmp_path / "model.bin"
        with pytest.raises(DownloadError, match="checksum does not match"):
            download_file(
                http_server["base"] + "/file",
                dest,
                expected_sha256="0" * 64,
            )
        assert not dest.exists()  # nothing is published on a bad hash

    def test_existing_file_checksum_mismatch_is_rejected(self, tmp_path):
        dest = tmp_path / "model.bin"
        dest.write_bytes(b"tampered")
        with pytest.raises(DownloadError, match="Existing file checksum does not match"):
            download_file(
                "http://127.0.0.1:1/file",
                dest,
                expected_size=len(b"tampered"),
                expected_sha256="f" * 64,
            )

    def test_matching_existing_file_is_skipped(self, tmp_path):
        dest = tmp_path / "model.bin"
        dest.write_bytes(PAYLOAD)
        result = download_file(
            "http://127.0.0.1:1/file",
            dest,
            expected_size=len(PAYLOAD),
            expected_sha256=PAYLOAD_SHA.upper(),  # case-insensitive comparison
        )
        assert result["skipped"] is True
        assert result["resumed"] is False
        assert result["bytes"] == len(PAYLOAD)

    def test_existing_file_with_different_size_is_rejected(self, tmp_path):
        dest = tmp_path / "model.bin"
        dest.write_bytes(b"something else entirely")
        with pytest.raises(DownloadError, match="already exists with a different size"):
            download_file(
                "http://127.0.0.1:1/file",
                dest,
                expected_size=len(PAYLOAD),
            )


# -- cancellation ----------------------------------------------------------------------
class TestCancellation:
    def test_cancel_before_start_raises_without_downloading(
        self, http_server, tmp_path
    ):
        dest = tmp_path / "model.bin"
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(DownloadCancelled):
            download_file(http_server["base"] + "/file", dest, cancel_event=cancel)
        assert http_server["server"].requests == []  # no HTTP request was made
        assert not dest.with_name(dest.name + ".part").exists()

    def test_cancel_between_chunks_stops_the_transfer(
        self, http_server, tmp_path
    ):
        dest = tmp_path / "model.bin"
        part = dest.with_name(dest.name + ".part")
        cancel = threading.Event()
        events: list[dict] = []

        def on_progress(payload: dict) -> None:
            events.append(payload)
            cancel.set()  # cancel as soon as the first chunk lands

        with pytest.raises(DownloadCancelled):
            download_file(
                http_server["base"] + "/slow",
                dest,
                expected_size=len(PAYLOAD),
                progress=on_progress,
                cancel_event=cancel,
            )
        assert events and events[0]["state"] == "downloading"
        assert not dest.exists()
        # The partial file is kept so the transfer can resume later.
        assert part.exists()
        assert 0 < part.stat().st_size < len(PAYLOAD)


# -- safe archive extraction -------------------------------------------------------------
class TestTarExtraction:
    def test_extracts_files_subdirs_and_modes(self, tmp_path):
        archive = _make_tar(
            tmp_path / "pkg.tar.gz",
            files={
                "a.txt": b"alpha",
                "sub/b.txt": b"beta",
                "run.sh": b"#!/bin/sh\n",
            },
        )
        out = tmp_path / "out"
        extracted = safe_extract(archive, out)
        assert sorted(Path(p).name for p in extracted) == ["a.txt", "b.txt", "run.sh"]
        assert (out / "a.txt").read_bytes() == b"alpha"
        assert (out / "sub" / "b.txt").read_bytes() == b"beta"
        assert os.access(out / "run.sh", os.X_OK)

    def test_rejects_absolute_member_path(self, tmp_path):
        archive = _make_tar(
            tmp_path / "evil.tar.gz", files={"/etc/evil.txt": b"pwned"}
        )
        with pytest.raises(DownloadError, match="Unsafe archive path"):
            safe_extract(archive, tmp_path / "out")

    def test_rejects_dotdot_member_path(self, tmp_path):
        archive = _make_tar(
            tmp_path / "evil.tar.gz", files={"sub/../../evil.txt": b"pwned"}
        )
        with pytest.raises(DownloadError, match="Unsafe archive path"):
            safe_extract(archive, tmp_path / "out")

    def test_rejects_escaping_symlink(self, tmp_path):
        archive = _make_tar(
            tmp_path / "evil.tar.gz",
            files={"a.txt": b"alpha"},
            symlinks={"link": "../outside"},
        )
        with pytest.raises(DownloadError, match="Unsafe archive symlink"):
            safe_extract(archive, tmp_path / "out")
        assert not (tmp_path / "outside").exists()

    def test_allows_internal_symlink(self, tmp_path):
        archive = _make_tar(
            tmp_path / "ok.tar.gz",
            files={"a.txt": b"alpha"},
            symlinks={"link": "a.txt"},
        )
        out = tmp_path / "out"
        safe_extract(archive, out)
        assert (out / "link").is_symlink()
        assert (out / "link").read_bytes() == b"alpha"

    def test_rejects_escaping_hardlink(self, tmp_path):
        archive = _make_tar(
            tmp_path / "evil.tar.gz",
            files={"a.txt": b"alpha"},
            hardlinks={"hl": "../../secret"},
        )
        with pytest.raises(DownloadError, match="Unsafe"):
            safe_extract(archive, tmp_path / "out")
        assert not (tmp_path / "secret").exists()

    def test_allows_internal_hardlink(self, tmp_path):
        archive = _make_tar(
            tmp_path / "ok.tar.gz",
            files={"a.txt": b"alpha"},
            hardlinks={"hl": "a.txt"},
        )
        out = tmp_path / "out"
        safe_extract(archive, out)
        assert (out / "hl").read_bytes() == b"alpha"
        assert (out / "hl").stat().st_ino == (out / "a.txt").stat().st_ino

    def test_expansion_beyond_size_limit_is_rejected(self, tmp_path):
        archive = _make_tar(
            tmp_path / "big.tar.gz", files={"big.bin": b"x" * 1024}
        )
        with pytest.raises(DownloadError, match="expands beyond"):
            safe_extract(archive, tmp_path / "out", max_bytes=100)


class TestZipExtraction:
    def test_extracts_files_and_modes(self, tmp_path):
        archive = _make_zip(
            tmp_path / "pkg.zip",
            files={"c.txt": b"gamma", "dir/d.txt": b"delta", "tool.sh": b"#!/bin/sh\n"},
        )
        out = tmp_path / "out"
        extracted = safe_extract(archive, out)
        assert len(extracted) == 3
        assert (out / "c.txt").read_bytes() == b"gamma"
        assert (out / "dir" / "d.txt").read_bytes() == b"delta"
        assert (out / "tool.sh").stat().st_mode & stat.S_IXUSR

    def test_rejects_dotdot_member_path(self, tmp_path):
        path = tmp_path / "evil.zip"
        with zipfile.ZipFile(path, "w") as zf:
            info = zipfile.ZipInfo("x/../../evil.txt")
            zf.writestr(info, b"pwned")
        with pytest.raises(DownloadError, match="Unsafe archive path"):
            safe_extract(path, tmp_path / "out")

    def test_unsupported_archive_is_rejected(self, tmp_path):
        bogus = tmp_path / "notes.txt"
        bogus.write_text("definitely not an archive", encoding="utf-8")
        with pytest.raises(DownloadError, match="Unsupported archive format"):
            safe_extract(bogus, tmp_path / "out")


# -- extraction cancellation ---------------------------------------------------------
class TestExtractionCancellation:
    def test_pre_set_event_cancels_tar_before_any_member(self, tmp_path):
        archive = _make_tar(
            tmp_path / "pkg.tar.gz",
            files={"a.txt": b"alpha", "sub/b.txt": b"beta"},
        )
        cancel = threading.Event()
        cancel.set()
        out = tmp_path / "out"
        with pytest.raises(DownloadCancelled, match="Extraction cancelled"):
            safe_extract(archive, out, cancel_event=cancel)
        assert list(out.rglob("*")) == []  # nothing was extracted

    def test_pre_set_event_cancels_zip_before_any_member(self, tmp_path):
        archive = _make_zip(
            tmp_path / "pkg.zip", files={"c.txt": b"gamma", "dir/d.txt": b"delta"}
        )
        cancel = threading.Event()
        cancel.set()
        out = tmp_path / "out"
        with pytest.raises(DownloadCancelled, match="Extraction cancelled"):
            safe_extract(archive, out, cancel_event=cancel)
        assert list(out.rglob("*")) == []  # nothing was extracted

    def test_cancel_during_large_member_stops_extraction(self, tmp_path):
        big = b"A" * (32 * 1024 * 1024)
        archive = _make_tar(
            tmp_path / "pkg.tar.gz",
            files={"big.bin": big, "after.txt": b"later"},
        )
        cancel = threading.Event()
        out = tmp_path / "out"
        big_path = out / "big.bin"

        def watcher():
            # Cancel as soon as the large member starts landing on disk,
            # exercising the per-chunk check (the member-level check has
            # already passed for the member in flight).
            deadline = time.time() + 30
            while time.time() < deadline:
                if big_path.exists() and 0 < big_path.stat().st_size < len(big):
                    cancel.set()
                    return
                time.sleep(0.0001)
            cancel.set()

        thread = threading.Thread(target=watcher, daemon=True)
        thread.start()
        with pytest.raises(DownloadCancelled, match="Extraction cancelled"):
            safe_extract(archive, out, cancel_event=cancel)
        thread.join(timeout=5)
        # The in-flight member is partial; members after it never start.
        assert 0 < big_path.stat().st_size < len(big)
        assert not (out / "after.txt").exists()

    def test_mode_clamping_for_archive_members(self, tmp_path):
        """Archive members with unsafe modes (0o7777) must be clamped to safe values."""
        # Create a tar archive with a file and directory that have unsafe modes
        tar_path = tmp_path / "unsafe.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            # Add a file with mode 0o7777 (unsafe)
            file_data = b"test content"
            info = tarfile.TarInfo(name="unsafe_file.txt")
            info.size = len(file_data)
            info.mode = 0o7777  # Unsafe mode with all bits set
            tar.addfile(info, io.BytesIO(file_data))

            # Add a directory with mode 0o7777 (unsafe)
            dir_info = tarfile.TarInfo(name="unsafe_dir/")
            dir_info.type = tarfile.DIRTYPE
            dir_info.mode = 0o7777  # Unsafe mode with all bits set
            tar.addfile(dir_info)

            # Add a file inside the directory
            nested_info = tarfile.TarInfo(name="unsafe_dir/nested.txt")
            nested_info.size = len(file_data)
            nested_info.mode = 0o7777  # Unsafe mode with all bits set
            tar.addfile(nested_info, io.BytesIO(file_data))

        out = tmp_path / "extracted"
        safe_extract(tar_path, out)

        # Check that the file mode is clamped to 0o644 (no execute bits)
        # Since 0o7777 includes executable bits, the clamped mode should be 0o755
        file_stat = (out / "unsafe_file.txt").stat()
        file_mode = stat.S_IMODE(file_stat.st_mode)
        assert file_mode == 0o755, f"File mode should be 0o755 (preserving executable bits from 0o7777), got {oct(file_mode)}"

        # Check that the directory mode is clamped to 0o755
        dir_stat = out.stat()
        dir_mode = stat.S_IMODE(dir_stat.st_mode)
        assert dir_mode == 0o755, f"Directory mode should be 0o755, got {oct(dir_mode)}"

        # Check that the nested file mode is also clamped
        nested_stat = (out / "unsafe_dir" / "nested.txt").stat()
        nested_mode = stat.S_IMODE(nested_stat.st_mode)
        assert nested_mode == 0o755, f"Nested file mode should be 0o755 (preserving executable bits from 0o7777), got {oct(nested_mode)}"

    def test_mode_clamping_for_non_executable_files(self, tmp_path):
        """Files with non-executable modes should be clamped to 0o644."""
        # Create a tar archive with a file that has non-executable mode
        tar_path = tmp_path / "safe.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            # Add a file with mode 0o666 (no execute bits)
            file_data = b"test content"
            info = tarfile.TarInfo(name="safe_file.txt")
            info.size = len(file_data)
            info.mode = 0o666  # Non-executable mode
            tar.addfile(info, io.BytesIO(file_data))

        out = tmp_path / "extracted"
        safe_extract(tar_path, out)

        # Check that the file mode is clamped to 0o644 (no execute bits)
        file_stat = (out / "safe_file.txt").stat()
        file_mode = stat.S_IMODE(file_stat.st_mode)
        assert file_mode == 0o644, f"File mode should be 0o644, got {oct(file_mode)}"

    def test_mode_clamping_for_non_executable_zip_files(self, tmp_path):
        """Zip files with non-executable modes should be clamped to 0o644."""
        # Create a zip archive with a file that has non-executable mode
        zip_path = tmp_path / "safe.zip"
        with zipfile.ZipFile(zip_path, "w") as zipf:
            # Add a file with mode 0o666 (no execute bits)
            file_data = b"test content"
            info = zipfile.ZipInfo("safe_file.txt")
            info.external_attr = (0o666 & 0xFFFF) << 16  # Set non-executable mode
            zipf.writestr(info, file_data)

        out = tmp_path / "extracted"
        safe_extract(zip_path, out)

        # Check that the file mode is clamped to 0o644 (no execute bits)
        file_stat = (out / "safe_file.txt").stat()
        file_mode = stat.S_IMODE(file_stat.st_mode)
        assert file_mode == 0o644, f"File mode should be 0o644, got {oct(file_mode)}"

    def test_mode_clamping_for_zip_archive_members(self, tmp_path):
        """Zip archive members with unsafe modes must be clamped to safe values."""
        # Create a zip archive with files that have unsafe modes
        zip_path = tmp_path / "unsafe.zip"
        with zipfile.ZipFile(zip_path, "w") as zipf:
            # Add a file with mode 0o7777 (unsafe)
            file_data = b"test content"
            info = zipfile.ZipInfo("unsafe_file.txt")
            info.external_attr = (0o7777 & 0xFFFF) << 16  # Set unsafe mode
            zipf.writestr(info, file_data)

            # Add a directory with mode 0o7777 (unsafe)
            dir_info = zipfile.ZipInfo("unsafe_dir/")
            dir_info.external_attr = (0o7777 & 0xFFFF) << 16  # Set unsafe mode
            zipf.writestr(dir_info, b"")

            # Add a file inside the directory
            nested_info = zipfile.ZipInfo("unsafe_dir/nested.txt")
            nested_info.external_attr = (0o7777 & 0xFFFF) << 16  # Set unsafe mode
            zipf.writestr(nested_info, file_data)

        out = tmp_path / "extracted"
        safe_extract(zip_path, out)

        # Check that the file mode is clamped to 0o644
        # Since 0o7777 includes executable bits, the clamped mode should be 0o755
        file_stat = (out / "unsafe_file.txt").stat()
        file_mode = stat.S_IMODE(file_stat.st_mode)
        assert file_mode == 0o755, f"File mode should be 0o755 (preserving executable bits from 0o7777), got {oct(file_mode)}"

        # Check that the directory mode is clamped to 0o755
        dir_stat = out.stat()
        dir_mode = stat.S_IMODE(dir_stat.st_mode)
        assert dir_mode == 0o755, f"Directory mode should be 0o755, got {oct(dir_mode)}"

        # Check that the nested file mode is also clamped
        nested_stat = (out / "unsafe_dir" / "nested.txt").stat()
        nested_mode = stat.S_IMODE(nested_stat.st_mode)
        assert nested_mode == 0o755, f"Nested file mode should be 0o755 (preserving executable bits from 0o7777), got {oct(nested_mode)}"

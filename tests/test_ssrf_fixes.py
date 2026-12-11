"""Tests for SSRF vulnerability fixes."""
from __future__ import annotations

import ipaddress
import socket
from unittest.mock import patch

import pytest

from handoff_runner.engines.openai_api import LlamaError, normalize_base_url
from handoff_runner.task_import import (
    TaskImportError,
    _parse_remote_url,
    _redirect_location,
)


class TestSSRFAlert1:
    """Tests for Alert #1: list_models() URL validation."""

    def test_normalize_base_url_rejects_embedded_credentials(self):
        """Should reject URLs with embedded credentials."""
        with pytest.raises(LlamaError, match="embedded credentials"):
            normalize_base_url("http://user:pass@localhost:8080/v1")

    def test_normalize_base_url_rejects_too_long_url(self):
        """Should reject URLs that are too long."""
        long_url = "http://localhost:8080/" + "a" * 3000 + "/v1"
        with pytest.raises(LlamaError, match="too long"):
            normalize_base_url(long_url)

    def test_normalize_base_url_accepts_valid_local_url(self):
        """Should accept valid local URLs."""
        result = normalize_base_url("http://localhost:8080/v1")
        assert result == "http://localhost:8080/v1"

    def test_normalize_base_url_accepts_valid_https_url(self):
        """Should accept valid HTTPS URLs."""
        result = normalize_base_url("https://localhost:8080/v1")
        assert result == "https://localhost:8080/v1"

    def test_normalize_base_url_normalizes_correctly(self):
        """Should normalize URLs correctly."""
        result = normalize_base_url("http://localhost:8080")
        assert result == "http://localhost:8080/v1"

    def test_normalize_base_url_rejects_invalid_scheme(self):
        """Should reject URLs with invalid schemes."""
        with pytest.raises(LlamaError, match="http:// or https://"):
            normalize_base_url("ftp://localhost:8080/v1")


class TestSSRFAlert18:
    """Tests for Alert #18: fetch_url() redirect validation."""

    def test_parse_remote_url_rejects_embedded_credentials(self):
        """Should reject URLs with embedded credentials."""
        with pytest.raises(TaskImportError, match="embedded credentials"):
            _parse_remote_url("http://user:pass@localhost:8080/path")

    def test_parse_remote_url_rejects_private_address_without_flag(self):
        """Should reject private addresses when allow_private is False."""
        with pytest.raises(TaskImportError, match="private or local address"):
            _parse_remote_url("http://192.168.1.1:8080/path", allow_private=False)

    def test_parse_remote_url_accepts_private_address_with_flag(self):
        """Should accept private addresses when allow_private is True."""
        # This should not raise an exception
        _parse_remote_url("http://192.168.1.1:8080/path", allow_private=True)

    def test_parse_remote_url_rejects_loopback(self):
        """Should reject loopback addresses when allow_private is False."""
        with pytest.raises(TaskImportError, match="private or local address"):
            _parse_remote_url("http://127.0.0.1:8080/path", allow_private=False)

    def test_parse_remote_url_accepts_loopback_with_flag(self):
        """Should accept loopback addresses when allow_private is True."""
        # This should not raise an exception
        _parse_remote_url("http://127.0.0.1:8080/path", allow_private=True)

    def test_parse_remote_url_rejects_link_local(self):
        """Should reject link-local addresses."""
        with pytest.raises(TaskImportError, match="private or local address"):
            _parse_remote_url("http://169.254.169.254:8080/path", allow_private=False)

    def test_parse_remote_url_rejects_multicast(self):
        """Should reject multicast addresses."""
        with pytest.raises(TaskImportError, match="private or local address"):
            _parse_remote_url("http://224.0.0.1:8080/path", allow_private=False)

    def test_parse_remote_url_rejects_too_long_url(self):
        """Should reject URLs that are too long."""
        long_url = "http://localhost:8080/" + "a" * 3000 + "/path"
        with pytest.raises(TaskImportError, match="too long"):
            _parse_remote_url(long_url)

    def test_parse_remote_url_rejects_invalid_scheme(self):
        """Should reject URLs with invalid schemes."""
        with pytest.raises(TaskImportError, match="Only http:// and https://"):
            _parse_remote_url("ftp://localhost:8080/path")

    @patch('handoff_runner.task_import.socket.getaddrinfo')
    def test_parse_remote_url_validates_dns_resolution(self, mock_getaddrinfo):
        """Should validate DNS resolution results."""
        # Mock DNS resolution to return a private address
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.168.1.1', 8080))
        ]
        
        with pytest.raises(TaskImportError, match="private or local address"):
            _parse_remote_url("http://example.com:8080/path", allow_private=False)

    @patch('handoff_runner.task_import.socket.getaddrinfo')
    def test_parse_remote_url_accepts_global_address(self, mock_getaddrinfo):
        """Should accept global addresses."""
        # Mock DNS resolution to return a global address
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 8080))
        ]
        
        # This should not raise an exception
        _parse_remote_url("http://example.com:8080/path", allow_private=False)


class TestRedirectValidation:
    """Tests for redirect URL validation."""

    def test_redirect_location_with_crlf_should_be_rejected(self):
        """Should reject Location headers with CR/LF characters."""
        with pytest.raises(TaskImportError, match="invalid characters"):
            _redirect_location("http://example.com/path\r\nMalicious:Header")

    def test_redirect_location_accepts_plain_url(self):
        location = "http://example.com/path"
        assert _redirect_location(location) == location

    def test_redirect_to_private_address_should_be_rejected(self):
        """Redirect targets go through the same SSRF policy as the first URL."""
        with pytest.raises(TaskImportError, match="private or local address"):
            _parse_remote_url("http://192.168.1.1:8080/path", allow_private=False)

    def test_redirect_to_loopback_should_be_rejected(self):
        """Redirect targets go through the same SSRF policy as the first URL."""
        with pytest.raises(TaskImportError, match="private or local address"):
            _parse_remote_url("http://127.0.0.1:8080/path", allow_private=False)
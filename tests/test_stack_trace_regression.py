"""Regression tests for stack trace leaks in API responses.

These tests ensure that API endpoints never return raw exception text or
stack traces to clients, which could expose sensitive information.

Regression tests for:
- Alert #2: safe_error function in helpers.py
- Alert #3: Local API models endpoint in models.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    """Create a test client with authenticated session."""
    monkeypatch.setattr("handoff_runner.config.DATA_DIR", tmp_path / "data")
    monkeypatch.setattr("handoff_runner.config.DB_PATH", tmp_path / "data" / "app.db")
    monkeypatch.setattr("handoff_runner.config.HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr("handoff_runner.config.MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr("handoff_runner.config.BACKUPS_DIR", tmp_path / "data" / "backups")
    monkeypatch.setattr("handoff_runner.config.TOOLS_DIR", tmp_path / "data" / "tools")

    sys.modules.pop("app", None)
    import app as app_module

    app_module.store.set_settings(
        {
            "handoff_dir": str(tmp_path / "handoffs"),
            "workdir": str(tmp_path),
            "engine": "preview",
        }
    )
    from tests.auth_util import authenticate

    with app_module.app.test_client() as test_client:
        authenticate(test_client, app_module)
        yield test_client, app_module, tmp_path
    sys.modules.pop("app", None)


class TestStackTraceRegression:
    """Test that no API endpoint leaks stack traces or exception details."""

    def test_safe_error_function(self, api_client):
        """Test that safe_error function returns generic messages.
        
        Regression test for alert #2: ensure the safe_error function doesn't
        leak exception details in responses.
        """
        client, app_module, tmp_path = api_client
        
        # Test through a Flask app context
        with app_module.app.app_context():
            from handoff_runner.web import helpers
            
            # Create a test exception with sensitive information
            test_exception = ValueError("Test error with sensitive info: /secret/path")
            
            # Call safe_error
            result = helpers.safe_error(test_exception)
            
            # Extract the error message from the response
            if isinstance(result, tuple) and len(result) == 2:
                response, status = result
                error_message = str(response.get_data(as_text=True))
            else:
                error_message = str(result)
            
            # Should not contain exception details or stack traces
            assert "Traceback" not in error_message, "Stack trace found in error message"
            assert "/secret/path" not in error_message, "Sensitive path found in error message"
            assert "ValueError" not in error_message, "Exception type leaked in error message"
            
            # Should contain a generic error message
            assert "An error occurred" in error_message

    def test_local_api_models_error_handling(self, api_client):
        """Test that Local API models endpoint returns generic error messages.
        
        Regression test for alert #3: ensure raw exception text is not returned
        when there are issues loading Local API models.
        """
        client, app_module, tmp_path = api_client
        
        # Mock the openai_api.list_models to raise a LlamaError
        from unittest.mock import patch
        from handoff_runner.engines import openai_api
        
        with patch('handoff_runner.engines.openai_api.list_models') as mock_list:
            # Create a LlamaError instance with sensitive details
            test_error = openai_api.LlamaError(
                "Test connection error with sensitive details and API keys"
            )
            mock_list.side_effect = test_error
            
            # Make a request to the Local API models endpoint
            response = client.post('/api/localapi/models', json={
                'base_url': 'https://test.com',
                'api_key': 'test-key'
            })
            
            # Should return an error but with generic message
            assert response.status_code in [400, 500, 502], f"Unexpected status code: {response.status_code}"
            
            # Parse JSON response
            payload = response.get_json()
            error_message = str(payload.get("error", ""))
            
            # Should not contain exception details or stack traces
            assert "Traceback" not in error_message, "Stack trace found in error message"
            assert "File" not in error_message, "File path found in error message"
            assert "line" not in error_message.lower(), "Line number found in error message"
            assert "Test connection error" not in error_message, "Original error message leaked"
            assert "sensitive details" not in error_message, "Sensitive info leaked"
            assert "API keys" not in error_message, "API keys leaked"
            
            # Should contain a generic error message
            assert "Could not load Local API models" in error_message

    def test_opencode_models_error_handling(self, api_client):
        """Test that OpenCode models endpoint returns generic error messages.
        
        Regression test to ensure OpenCode model loading errors don't leak
        stack traces.
        """
        client, app_module, tmp_path = api_client
        
        # Test with invalid OpenCode configuration
        response = client.get('/api/opencode/models')
        
        # Should return a valid response
        assert response.status_code in [200, 400], f"Unexpected status code: {response.status_code}"
        
        # Parse JSON response
        payload = response.get_json()
        
        # If there's an error, it should be generic
        if "error" in payload:
            error_message = str(payload["error"])
            assert "Traceback" not in error_message, "Stack trace found in error message"
            assert "File" not in error_message, "File path found in error message"
            assert "line" not in error_message.lower(), "Line number found in error message"

    def test_error_response_structure(self, api_client):
        """Test that error responses have the expected structure without leaks."""
        client, app_module, tmp_path = api_client
        
        # Test various endpoints that might return errors
        test_endpoints = [
            ('/api/run/status', {}, "Run status"),
            ('/api/models', {}, "Models list"),
        ]
        
        for endpoint, data, description in test_endpoints:
            response = client.post(endpoint, json=data)
            
            # Response should be valid JSON
            assert response.content_type.startswith("application/json")
            
            # If error response, check format
            if response.status_code >= 400:
                payload = response.get_json()
                
                # Should have error structure
                assert "error" in payload, f"Error key missing in {endpoint}"
                
                # Error message should be a string
                error_message = payload["error"]
                assert isinstance(error_message, str), f"Error should be string in {endpoint}"
                
                # Error message should be reasonable length (not a full stack trace)
                assert len(error_message) < 500, f"Error message too long in {endpoint}"
                
                # Error message should not contain sensitive information
                assert "Traceback" not in error_message, f"Stack trace found in {endpoint}"
                assert "File " not in error_message, f"File path found in {endpoint}"
                assert ":" not in error_message or error_message.count(":") < 3, f"Too many colons in {endpoint}"

    def test_exception_types_not_leaked(self, api_client):
        """Test that different exception types are handled generically."""
        client, app_module, tmp_path = api_client
        
        # Test various scenarios that might raise different exceptions
        test_scenarios = [
            ('/api/localapi/models', {
                'base_url': 'https://invalid-url.com',
                'api_key': 'test'
            }, "Invalid API endpoint"),
        ]
        
        for endpoint, data, description in test_scenarios:
            response = client.post(endpoint, json=data)
            
            # If error response, check it doesn't leak exception type
            if response.status_code >= 400:
                payload = response.get_json()
                error_message = str(payload.get("error", ""))
                
                # Should not leak exception types
                assert "Exception" not in error_message, f"Exception type leaked in {description}"
                assert "Error:" not in error_message, f"Error prefix leaked in {description}"
                assert "LlamaError" not in error_message, f"LlamaError type leaked in {description}"
                assert "ValueError" not in error_message, f"ValueError type leaked in {description}"
                assert "RuntimeError" not in error_message, f"RuntimeError type leaked in {description}"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

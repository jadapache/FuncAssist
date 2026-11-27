"""
Custom exception hierarchy for FuncAssist application.

Provides domain-specific exceptions that map to appropriate HTTP status codes
and can be caught by error handling middleware for consistent error responses.
"""

from fastapi import HTTPException
from typing import Any, Optional


class BaseApplicationException(HTTPException):
    """Base exception for all application-specific errors.
    
    Inherits from HTTPException to integrate seamlessly with FastAPI
    error handling middleware.
    """
    
    status_code: int = 500
    detail: str = "Internal server error"
    
    def __init__(
        self,
        detail: Optional[str] = None,
        status_code: Optional[int] = None,
        headers: Optional[dict[str, str]] = None,
    ):
        if detail is not None:
            self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        
        super().__init__(
            status_code=self.status_code,
            detail=self.detail,
            headers=headers,
        )


def _with_reason(message: str, reason: Optional[str]) -> str:
    """Append ': reason' to a message when a reason is given."""
    return f"{message}: {reason}" if reason else message


def _prefixed(prefix: Optional[str], message: str) -> str:
    """Put 'prefix: ' before a message when there is a prefix."""
    return f"{prefix}: {message}" if prefix else message


def _chunk_label(chunk_index: Optional[int]) -> Optional[str]:
    return f"Chunk {chunk_index}" if chunk_index is not None else None


class _ResourceStateError(BaseApplicationException):
    """Error about a resource, named by its identifier when one is given; `state` ends the message."""

    state = ""

    def __init__(
        self,
        resource: str,
        identifier: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ):
        subject = f"{resource} '{identifier}'" if identifier else resource
        super().__init__(detail=f"{subject} {self.state}", status_code=self.status_code, headers=headers)


class _ReasonedError(BaseApplicationException):
    """Error whose message is a `template` filled with a subject, followed by an optional reason."""

    template = "{}"

    def __init__(
        self,
        subject: str,
        reason: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ):
        detail = _with_reason(self.template.format(subject), reason)
        super().__init__(detail=detail, status_code=self.status_code, headers=headers)


class FeatureNotFoundError(_ResourceStateError):
    """Raised when a requested feature or resource is not found.

    Maps to HTTP 404 Not Found.
    """

    status_code = 404
    detail = "Feature or resource not found"
    state = "not found"


class MissingContextError(_ReasonedError):
    """Raised when required context or configuration is missing.

    Maps to HTTP 400 Bad Request.
    """

    status_code = 400
    detail = "Missing required context or configuration"
    template = "Missing {}"


class ValidationError(BaseApplicationException):
    """Raised when input validation fails.
    
    Maps to HTTP 422 Unprocessable Entity.
    """
    
    status_code = 422
    detail = "Validation failed"
    
    def __init__(
        self,
        field: str,
        reason: str,
        headers: Optional[dict[str, str]] = None,
    ):
        detail = f"Validation failed for '{field}': {reason}"
        super().__init__(detail=detail, status_code=422, headers=headers)


class IntegrationError(_ReasonedError):
    """Raised when external service integration fails.

    Maps to HTTP 502 Bad Gateway.
    """

    status_code = 502
    detail = "External service integration failed"
    template = "{} integration failed"


class AIProviderError(BaseApplicationException):
    """Raised when AI provider operations fail.
    
    Maps to HTTP 502 Bad Gateway for external provider issues,
    or 400 Bad Request for configuration issues.
    """
    
    status_code = 502
    detail = "AI provider error"
    
    def __init__(self, provider: str, reason: str, is_config_error: bool = False, headers: Optional[dict[str, str]] = None):
        detail = f"{provider} provider error: {reason}"
        status = 400 if is_config_error else 502
        super().__init__(detail=detail, status_code=status, headers=headers)


class DuplicateResourceError(_ResourceStateError):
    """Raised when attempting to create a duplicate resource.

    Maps to HTTP 409 Conflict.
    """

    status_code = 409
    detail = "Resource already exists"
    state = "already exists"


class OperationNotAllowedError(_ReasonedError):
    """Raised when an operation is not allowed in the current state.

    Maps to HTTP 403 Forbidden.
    """

    status_code = 403
    detail = "Operation not allowed"
    template = "Operation '{}' not allowed"


class StorageError(_ReasonedError):
    """Raised when storage operations fail.

    Maps to HTTP 500 Internal Server Error.
    """

    status_code = 500
    detail = "Storage operation failed"
    template = "Storage operation '{}' failed"


class AudioAnalysisError(BaseApplicationException):
    """Raised when audio file analysis fails.
    
    This occurs when ffprobe cannot analyze the file due to corruption,
    unsupported format, or missing audio stream.
    
    Maps to HTTP 422 Unprocessable Entity.
    """
    
    status_code = 422
    detail = "Audio file analysis failed"
    
    def __init__(
        self,
        reason: str,
        filename: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
    ):
        detail = _prefixed(f"File '{filename}'" if filename else None, f"Audio analysis failed: {reason}")
        super().__init__(detail=detail, status_code=422, headers=headers)


class FFmpegError(BaseApplicationException):
    """Raised when FFmpeg processing fails.
    
    Contains detailed error information from ffmpeg subprocess including
    stderr output and return code for debugging.
    
    Maps to HTTP 422 Unprocessable Entity.
    """
    
    status_code = 422
    detail = "FFmpeg processing failed"
    
    def __init__(self, message: str, stderr: str = "", returncode: int = 0, headers: Optional[dict[str, str]] = None):
        self.stderr = stderr
        self.returncode = returncode
        detail = f"FFmpeg error: {message}"
        if returncode:
            detail = f"{detail} (exit code: {returncode})"
        super().__init__(detail=detail, status_code=422, headers=headers)


class ChunkingError(BaseApplicationException):
    """Raised when audio chunking operations fail.
    
    This occurs during the process of splitting long audio files into
    processable chunks for cloud APIs.
    
    Maps to HTTP 422 Unprocessable Entity.
    """
    
    status_code = 422
    detail = "Audio chunking failed"
    
    def __init__(
        self,
        reason: str,
        chunk_index: Optional[int] = None,
        headers: Optional[dict[str, str]] = None,
    ):
        detail = _prefixed(_chunk_label(chunk_index), f"Chunking failed: {reason}")
        super().__init__(detail=detail, status_code=422, headers=headers)


class TranscriptionError(BaseApplicationException):
    """Raised when transcription pipeline fails.
    
    This is a generic error for any failure during the transcription process,
    including API errors, validation failures, or pipeline issues.
    
    Maps to HTTP 422 Unprocessable Entity.
    """
    
    status_code = 422
    detail = "Transcription processing failed"
    
    def __init__(
        self,
        message: str,
        chunk_index: Optional[int] = None,
        headers: Optional[dict[str, str]] = None,
    ):
        self.chunk_index = chunk_index
        detail = _prefixed(_chunk_label(chunk_index), f"Transcription error: {message}")
        super().__init__(detail=detail, status_code=422, headers=headers)

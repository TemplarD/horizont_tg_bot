class HorizontError(Exception):
    """Base error for the application."""


class ConfigurationError(HorizontError):
    """Configuration is missing or invalid."""


class ProviderError(HorizontError):
    """An external provider (embeddings, LLM, Qdrant) failed."""


class DimensionMismatch(ProviderError):
    """The embedding provider returned a vector of an unexpected size."""

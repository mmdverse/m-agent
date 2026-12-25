"""Independent multi-path Internet Gateway shared by every agent and web tool."""
from app.internet.gateway import internet_gateway
from app.internet.ssrf import SSRFError, validate_public_url

__all__ = ["internet_gateway", "SSRFError", "validate_public_url"]

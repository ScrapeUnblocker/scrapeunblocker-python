"""Official Python client for the ScrapeUnblocker web scraping API.

Basic usage::

    from scrapeunblocker import Client

    su = Client(api_key="YOUR_API_KEY")          # or set SCRAPEUNBLOCKER_KEY
    html = su.get_page_source("https://example.com")
    product = su.get_parsed("https://www.amazon.com/dp/B08N5WRWNW")

See https://docs.scrapeunblocker.com for the full API reference.
"""

from ._async_client import AsyncClient
from ._client import Client
from .exceptions import (
    APIError,
    AuthenticationError,
    BlockedError,
    BrowserTimeoutError,
    BudgetExceededError,
    ConnectionError,
    CreditLimitExceededError,
    InvalidRequestError,
    NoDataExtractedError,
    NoSubscriptionError,
    NotFoundError,
    PaymentFailedError,
    PaymentRequiredError,
    QuotaExceededError,
    RateLimitError,
    ScrapeTimeoutError,
    ScrapeUnblockerError,
    ServerError,
    StepFailedError,
    TargetNotFoundError,
    UnsupportedContentError,
    UpstreamOutageError,
    ValidationError,
)
from .models import (
    CapturedPage,
    PageHeaders,
    PageResult,
    ParsedPage,
    Screenshot,
    XhrCall,
)
from .version import __version__

__all__ = [
    "Client",
    "AsyncClient",
    "ParsedPage",
    "PageResult",
    "PageHeaders",
    "CapturedPage",
    "XhrCall",
    "Screenshot",
    "ScrapeUnblockerError",
    "APIError",
    "AuthenticationError",
    "NoSubscriptionError",
    "PaymentRequiredError",
    "QuotaExceededError",
    "CreditLimitExceededError",
    "BudgetExceededError",
    "PaymentFailedError",
    "InvalidRequestError",
    "BlockedError",
    "NotFoundError",
    "TargetNotFoundError",
    "BrowserTimeoutError",
    "UnsupportedContentError",
    "ValidationError",
    "StepFailedError",
    "NoDataExtractedError",
    "RateLimitError",
    "UpstreamOutageError",
    "ServerError",
    "ScrapeTimeoutError",
    "ConnectionError",
    "__version__",
]

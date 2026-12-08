"""Exception hierarchy for the ScrapeUnblocker client.

Every error raised by the client derives from :class:`ScrapeUnblockerError`,
so ``except ScrapeUnblockerError`` catches everything. API responses map to
typed subclasses by status code, letting callers react to a hard block
differently than a transient upstream outage without parsing status codes by
hand.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional

if TYPE_CHECKING:  # pragma: no cover
    from .models import Screenshot


class ScrapeUnblockerError(Exception):
    """Base class for every error raised by this library."""


class APIError(ScrapeUnblockerError):
    """An error response returned by the ScrapeUnblocker API.

    Attributes:
        status_code: The HTTP status code of the response.
        body: The raw response body (text), useful for debugging.
    """

    def __init__(self, message: str, *, status_code: int, body: Optional[str] = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class AuthenticationError(APIError):
    """The API key was rejected (HTTP 401).

    Two distinct cases produce a 401, both raised as this class (or the
    :class:`NoSubscriptionError` subclass for the second one):

    * ``Unauthorized`` - the key is not recognised. Usually a typo, a
      truncated copy-paste, trailing whitespace or a newline in the header
      value, an empty value, or a key that has been rotated in the dashboard.
    * ``No valid subscription`` - the key itself is fine, but the account
      behind it has no plan covering today.

    Omitting the API key entirely is a 400, not a 401, and is raised as
    :class:`InvalidRequestError`. Nothing is scraped for a 401, so it is not
    billed and does not count against your quota.
    """


class NoSubscriptionError(AuthenticationError):
    """The key is valid but the account has no active plan (HTTP 401).

    Raised when the API answers a 401 with ``No valid subscription``. Pick a
    plan at https://app.scrapeunblocker.com - access resumes within about a
    minute, and the key does not change.
    """


class PaymentRequiredError(APIError):
    """The account has a billing problem (HTTP 402).

    Your credentials are fine - the request was stopped for a billing reason.
    There are four of them, each raised as a dedicated subclass so you can
    react to them separately, or catch ``PaymentRequiredError`` for all four:

    * :class:`QuotaExceededError` - ``Quota exceeded``
    * :class:`CreditLimitExceededError` - ``Credit limit exceeded``
    * :class:`BudgetExceededError` - ``User set budget exceeded``
    * :class:`PaymentFailedError` - ``Payment failed - update payment method``

    When more than one applies, the most serious wins: failed payment
    outranks credit limit, which outranks quota, which outranks your own
    budget limit. All four resolve themselves once the underlying billing
    state changes - access returns within roughly a minute, with no key
    change needed.

    Like a 401, a 402 is refused before anything is scraped, so it is never
    billed and consumes no quota. Retrying it is pointless; fix the billing
    state first.
    """


class QuotaExceededError(PaymentRequiredError):
    """Every request the plan allows this period has been used (HTTP 402).

    On plans that permit overages this only fires past the quota *plus* the
    overage allowance; inside that band requests still succeed and the extra
    usage is invoiced. Any active coupon credit is spent before plan quota.

    The counter resets at the start of the next billing period, which runs
    from the subscription's anniversary day, not the first of the month.
    Upgrade at https://app.scrapeunblocker.com to continue sooner.
    """


class CreditLimitExceededError(PaymentRequiredError):
    """The unpaid balance has passed the account's credit limit (HTTP 402).

    The balance counted here is the amount remaining on open invoices plus
    metered usage already consumed but not yet invoiced. Outstanding invoices
    are finalised and charged automatically when this triggers, so with a
    working card it usually clears itself within about a minute.
    """


class BudgetExceededError(PaymentRequiredError):
    """The account reached the monthly budget limit you set (HTTP 402).

    Raised when the API answers a 402 with ``User set budget exceeded``. The
    limit is set in your profile (EUR, excluding VAT) and spend is counted the
    way the invoice is: the plan's fixed monthly fee, if any, plus the
    requests billed on top of it. Requests paid from coupon credit do not
    count.

    The key works again at the start of the next billing period, or within
    about a minute after you raise or remove the limit at
    https://app.scrapeunblocker.com/dashboard/profile.
    """


class PaymentFailedError(PaymentRequiredError):
    """A card payment has been declined three times (HTTP 402).

    Those attempts are the payment provider's automatic retries spread over
    several days, so reaching this state means a card has been failing for a
    while - typically expired, cancelled, or short of funds.

    Subscribing to a new plan does **not** clear this: the old unpaid invoice
    stays open, and the block stays until that specific invoice is paid.
    Update the payment method at https://app.scrapeunblocker.com.
    """


class InvalidRequestError(APIError):
    """The request was rejected as invalid (HTTP 400).

    Raised for a malformed URL or unsupported scheme, for a missing
    ``x-scrapeunblocker-key`` header (``Missing x-scrapeunblocker-key``), and
    for a URL that belongs to a dedicated plugin - the response names the
    endpoint to use instead.
    """


class NotFoundError(APIError):
    """Something the call asked for does not exist (HTTP 404).

    Plugin methods raise it when the item they look up (a product, a
    profile) does not exist. When the *target page itself* answered 404 or
    410, the more specific :class:`TargetNotFoundError` subclass is raised
    instead.
    """


class TargetNotFoundError(NotFoundError):
    """The target page itself does not exist (HTTP 404 or 410).

    Raised by ``get_page_source()`` / ``get_parsed()`` / ``get_image()`` /
    ``screenshot()`` when the site you asked for answered 404 or 410 on its
    own. The API passes that status through and
    marks it with the ``X-Origin-Status`` header, which is how this is told
    apart from an API-side 404. It is the target's final answer, not a block,
    so it is never retried - and the call is billed, because the page was
    fetched and delivered.

    Attributes:
        origin_status: The status the target answered with (404 or 410).
        html: The target's own not-found page as served (can be empty), or
            ``None`` when the response body is a parsed-data JSON payload.
        destination_url: The URL the target answered for, when the API sent
            it (``X-Destination-URL``).
        screenshot: With ``screenshot()``: the
            :class:`~scrapeunblocker.Screenshot` of the target's not-found
            page (``html`` and ``body`` are then ``None``); otherwise
            ``None``.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        body: Optional[str] = None,
        origin_status: int,
        html: Optional[str] = None,
        destination_url: Optional[str] = None,
        screenshot: Optional["Screenshot"] = None,
    ):
        super().__init__(message, status_code=status_code, body=body)
        self.origin_status = origin_status
        self.html = html
        self.destination_url = destination_url
        self.screenshot = screenshot


class BrowserTimeoutError(APIError):
    """The browser run did not finish in time on our side (HTTP 408).

    Distinct from :class:`ScrapeTimeoutError`, which is *this client* giving
    up locally. Here the API answered - it just could not render the page in
    the time allowed. Retrying usually helps.
    """


class UnsupportedContentError(APIError):
    """The URL serves a content type the call cannot return (HTTP 415).

    ``get_page_source()`` raises it for something other than HTML (for
    images, use ``get_image()``); ``get_image()`` raises it for something
    other than an image, such as a page URL. The message names the content
    type that was found.
    """


class ValidationError(APIError):
    """A request parameter is missing or has the wrong type (HTTP 422).

    Unlike the other errors, the body is JSON with a ``detail`` array that
    pinpoints each problem field::

        {"detail": [{"loc": ["query", "url"],
                     "msg": "field required",
                     "type": "value_error.missing"}]}

    Use :attr:`APIError.body` to read it.
    """


class StepFailedError(ValidationError):
    """A browser step in a ``steps`` sequence could not run (HTTP 422).

    Raised when the API executes the ordered ``steps`` you passed to
    ``get_page_source()`` and one of them fails - a selector never appears, a
    ``wait_for_text`` times out, and so on. The API answers 422 with a JSON
    body of ``{"error": "step_failed", ...}``, and this subclass surfaces its
    fields directly so you do not have to parse the body by hand:

    Attributes:
        step_index: Zero-based index of the step that failed.
        action: The action name of the failed step, e.g. ``"click"``.
        reason: Human-readable explanation of the failure.
        selector: The selector the step was acting on, if any.
        html: The page HTML captured at the moment the step failed, useful
            for working out why the selector was not there.
        xhr: With ``capture_xhr`` (``get_page_with_xhr()``): the
            :class:`~scrapeunblocker.XhrCall` responses the page received
            before the step failed; otherwise ``None``.

    It derives from :class:`ValidationError` (itself a 422), so existing
    ``except ValidationError`` handlers keep catching it.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        body: Optional[str] = None,
        step_index: Optional[int] = None,
        action: Optional[str] = None,
        reason: Optional[str] = None,
        selector: Optional[str] = None,
        html: Optional[str] = None,
        xhr: Optional[List[Any]] = None,
    ):
        super().__init__(message, status_code=status_code, body=body)
        self.step_index = step_index
        self.action = action
        self.reason = reason
        self.selector = selector
        self.html = html
        self.xhr = xhr


class NoDataExtractedError(ValidationError):
    """Deprecated: the API no longer sends this 422.

    A page that rendered but held no structured data now comes back from
    ``get_parsed()`` as a normal :class:`~scrapeunblocker.ParsedPage` with
    ``data_extracted=False`` and the page on ``html`` (a billed 200). The
    class stays exported so existing ``except NoDataExtractedError`` handlers
    keep importing; it is raised only for a legacy 422 body of
    ``{"error": "no_data_extracted", "detail": ...}``.

    Attributes:
        detail: The API's explanation from the response body.

    It derives from :class:`ValidationError` (itself a 422), so existing
    ``except ValidationError`` handlers keep catching it.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        body: Optional[str] = None,
        detail: Optional[str] = None,
    ):
        super().__init__(message, status_code=status_code, body=body)
        self.detail = detail


class BlockedError(APIError):
    """The target site blocked every available bypass path (HTTP 403).

    This is the target's anti-bot protection winning, not a problem with your
    request. Blocked calls are not billed.
    """


class RateLimitError(APIError):
    """Too many requests against your account in a short window (HTTP 429)."""


class UpstreamOutageError(APIError):
    """The origin site returned a server-side outage page (HTTP 503).

    This means the *target* is down, not ScrapeUnblocker. Retrying later
    usually succeeds.
    """


class ServerError(APIError):
    """ScrapeUnblocker returned an unexpected 5xx error.

    Also covers the 504 returned when a SERP fetch times out; lowering
    ``pages_to_check`` or choosing a different ``proxy_country`` helps if it
    persists.
    """


class ScrapeTimeoutError(ScrapeUnblockerError):
    """The request did not complete within the configured timeout."""


class ConnectionError(ScrapeUnblockerError):
    """The client could not reach the ScrapeUnblocker API."""

"""Synchronous ScrapeUnblocker client."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

import httpx

from . import _base
from .exceptions import ConnectionError as SUConnectionError
from .exceptions import ScrapeTimeoutError
from ._plugins import _PluginMethods
from .models import CapturedPage, PageHeaders, PageResult, ParsedPage, Screenshot
from .version import __version__


class _SkyscannerNamespace:
    """Skyscanner plugin endpoints (flights, hotels, car hire)."""

    def __init__(self, client: "Client"):
        self._c = client

    def flight_locations(self, q: str, **params: Any) -> Any:
        return self._c._post_json("/flights/skyscanner-locations", q=q, **params)

    def flights(self, **params: Any) -> Any:
        return self._c._post_json("/flights/skyscanner-quotes", **params)

    def hotel_locations(self, q: str, **params: Any) -> Any:
        return self._c._post_json("/hotels/skyscanner-locations", q=q, **params)

    def hotels(self, **params: Any) -> Any:
        return self._c._post_json("/hotels/skyscanner-quotes", **params)

    def carhire_locations(self, q: str, **params: Any) -> Any:
        return self._c._post_json("/carhire/skyscanner-locations", q=q, **params)

    def carhire(self, **params: Any) -> Any:
        return self._c._post_json("/carhire/skyscanner-quotes", **params)


class _SouthwestNamespace:
    """Southwest Airlines plugin endpoints (flights)."""

    def __init__(self, client: "Client"):
        self._c = client

    def flights(
        self,
        origin: str,
        dest: str,
        depart_date: str,
        return_date: Optional[str] = None,
        adults: int = 1,
        fare_type: str = "dollars",
        proxy_country: str = "US",
        max_attempts: int = 3,
    ) -> Any:
        """Search Southwest Airlines fares and return the raw booking JSON.

        Southwest fares are not sold through the usual aggregators, so this
        queries Southwest's own booking/shopping API directly and returns its
        response untouched.

        Args:
            origin: Origin airport IATA code, e.g. ``"DAL"``.
            dest: Destination airport IATA code, e.g. ``"HOU"``.
            depart_date: Outbound date as ``YYYY-MM-DD``.
            return_date: Inbound date as ``YYYY-MM-DD``. Omit for one-way.
            adults: Number of adult passengers (1-8).
            fare_type: Price the fares in ``"dollars"`` or ``"points"``.
            proxy_country: Proxy country (ISO-2); Southwest is US-only.
            max_attempts: How many times the API retries the booking flow (1-5).

        Returns:
            The raw Southwest booking/shopping JSON.
        """
        return self._c._post_json(
            "/flights/southwest-quotes",
            origin=origin,
            dest=dest,
            depart_date=depart_date,
            return_date=return_date,
            adults=adults,
            fare_type=fare_type,
            proxy_country=proxy_country,
            max_attempts=max_attempts,
        )


class Client(_PluginMethods):
    """Client for the ScrapeUnblocker API.

    Args:
        api_key: Your API key. Falls back to the ``SCRAPEUNBLOCKER_KEY``
            environment variable when omitted.
        base_url: Override the API host (rarely needed).
        timeout: Per-request timeout in seconds. Rendering heavy, protected
            pages can take a while, so the default is generous (180s).
        max_retries: How many times to retry transient failures (429/5xx and
            network errors) with exponential backoff.

    Example:
        >>> from scrapeunblocker import Client
        >>> su = Client(api_key="YOUR_API_KEY")
        >>> html = su.get_page_source("https://example.com")
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: str = _base.DEFAULT_BASE_URL,
        timeout: float = _base.DEFAULT_TIMEOUT,
        max_retries: int = _base.DEFAULT_MAX_RETRIES,
    ):
        self._api_key = _base.resolve_api_key(api_key)
        self._max_retries = max_retries
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={
                _base.API_KEY_HEADER: self._api_key,
                "User-Agent": _base.user_agent(__version__),
                "Accept": "*/*",
            },
        )
        self.skyscanner = _SkyscannerNamespace(self)
        self.southwest = _SouthwestNamespace(self)

    # -- context manager ------------------------------------------------
    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # -- low-level request with retry -----------------------------------
    def _request(self, path: str, params: Dict[str, Any]) -> httpx.Response:
        attempt = 0
        while True:
            try:
                response = self._http.post(path, params=params)
            except httpx.TimeoutException as exc:
                raise ScrapeTimeoutError(str(exc)) from exc
            except httpx.TransportError as exc:
                if attempt < self._max_retries:
                    self._sleep(attempt)
                    attempt += 1
                    continue
                raise SUConnectionError(str(exc)) from exc

            if _base.is_retryable(response.status_code) and attempt < self._max_retries:
                self._sleep(attempt)
                attempt += 1
                continue

            _base.raise_for_status(response)
            return response

    @staticmethod
    def _sleep(attempt: int) -> None:
        time.sleep(min(0.5 * (2 ** attempt), 8.0))

    def _post_json(self, path: str, **params: Any) -> Any:
        response = self._request(path, _base.build_params(**params))
        return response.json()

    # -- public API -----------------------------------------------------
    def get_page_source(
        self,
        url: str,
        *,
        proxy_country: Optional[str] = None,
        time_sleep: Optional[int] = None,
        method: Optional[str] = None,
        value: Optional[str] = None,
        method_timeout: Optional[int] = None,
        steps: Optional[List[Dict[str, Any]]] = None,
        list_elements: bool = False,
        session: Optional[str] = None,
    ) -> Any:
        """Fetch a URL and return the fully rendered HTML.

        The page is loaded in a real browser behind the appropriate anti-bot
        bypass chain, so JavaScript-heavy and protected sites come back
        rendered.

        Args:
            url: The page to fetch.
            proxy_country: ISO country code to route through (e.g. ``"US"``).
            time_sleep: Extra seconds to wait after load before capture.
            method: Advanced render-wait method (``"css"``, ``"js"``, ...).
            value: The selector/expression paired with ``method``.
            method_timeout: Cap in seconds for the render-wait method.
            steps: An ordered list of browser-action dicts run in a real
                browser after the page loads, e.g.
                ``[{"action": "click", "selector": "#more"},
                {"action": "wait_for", "selector": ".results"}]``. Supported
                actions: ``wait_for`` (``selector``, ``selector_type?``,
                ``timeout_ms?``), ``wait_for_text`` (``value``, ``timeout_ms?``),
                ``wait`` (``value`` ms), ``click``, ``type`` (``value``,
                ``clear?``), ``select`` (``value``), ``press_key`` (``value``
                one of Enter/Tab/Escape/Backspace/Delete/Space/Arrow*/Home/End/
                PageUp/PageDown) and ``scroll`` (``value`` ``"bottom"`` or an
                int pixel amount). ``selector_type`` is one of ``css``
                (default), ``xPath``, ``className`` or ``tagName``. A request
                with steps runs once and is non-idempotent; if a step fails the
                API answers 422 and this method raises
                :class:`~scrapeunblocker.StepFailedError` carrying
                ``step_index``, ``action``, ``reason``, ``selector`` and
                ``html``.
            list_elements: When ``True`` the API returns a JSON dict
                (``{"url", "count", "elements": [...]}``) describing the
                interactive/labelled elements on the page instead of HTML -
                handy for discovering the selectors to drive ``steps``. The
                method then returns that parsed ``dict`` rather than a string.
            session: Send calls that pass the same id through the same proxy
                IP (1-64 letters, digits, ``_``, ``.`` or ``-``; anything else
                raises :class:`~scrapeunblocker.ValidationError`). The session
                is private to your API key and expires after 10 minutes
                without calls. When its IP cannot get the page, the call is
                answered through another IP and the session moves to it. Up
                to 4 calls of a session run on its IP at once; more parallel
                calls are answered through other IPs. A different
                ``proxy_country`` gets a new IP in that country. This method
                returns the page only, so it does not say whether the IP
                changed; the results of :meth:`get_parsed`,
                :meth:`get_page_with_cookies`, :meth:`get_page_with_headers`,
                :meth:`get_page_with_xhr` and :meth:`screenshot` carry
                ``session_changed``.

        Returns:
            The page HTML as a string, or the parsed JSON ``dict`` when
            ``list_elements=True``.

        Raises:
            TargetNotFoundError: The target page itself answered 404 or 410.
                The call is billed; the not-found page is on ``.html``.
        """
        params = _base.build_params(
            url=url,
            proxy_country=proxy_country,
            time_sleep=time_sleep,
            method=method,
            value=value,
            method_timeout=method_timeout,
            steps=json.dumps(steps) if steps is not None else None,
            list_elements=True if list_elements else None,
            session=session,
        )
        response = self._request("/getPageSource", params)
        if list_elements:
            return response.json()
        return response.text

    def get_markdown(
        self,
        url: str,
        *,
        main_content_only: bool = True,
        proxy_country: Optional[str] = None,
        time_sleep: Optional[int] = None,
        method: Optional[str] = None,
        value: Optional[str] = None,
        method_timeout: Optional[int] = None,
        steps: Optional[List[Dict[str, Any]]] = None,
        session: Optional[str] = None,
    ) -> str:
        """Fetch a URL and return the rendered page as clean Markdown.

        Built for LLMs, agents and RAG pipelines. The page is rendered in a
        real browser behind the same anti-bot bypass chain as
        :meth:`get_page_source`, then converted to Markdown: headings, lists,
        tables, absolute links, images with their alt text and code blocks,
        without scripts, styles, navigation, footers, forms or hidden
        elements. Billed like an HTML call.

        Args:
            url: The page to fetch.
            main_content_only: Keep only the page's main content, without
                navigation, the site header, footer and sidebars (the
                default). Pass ``False`` to convert the whole page.
            proxy_country: ISO country code to route through (e.g. ``"US"``).
            time_sleep: Extra seconds to wait after load before capture.
            method: Advanced render-wait method (``"css"``, ``"js"``, ...).
            value: The selector/expression paired with ``method``.
            method_timeout: Cap in seconds for the render-wait method.
            steps: Browser actions run after the page loads and before it is
                converted - the same list :meth:`get_page_source` takes. A
                failed step raises :class:`~scrapeunblocker.StepFailedError`.
            session: Send calls that pass the same id through the same proxy
                IP; see :meth:`get_page_source`. The Markdown string does not
                say whether the IP changed.

        Returns:
            The page as a Markdown string.

        Raises:
            TargetNotFoundError: The target page itself answered 404 or 410.
                The call is billed; the not-found page, as Markdown, is on
                ``.html``.
        """
        params = _base.build_params(
            url=url,
            markdown=True,
            main_content_only=False if main_content_only is False else None,
            proxy_country=proxy_country,
            time_sleep=time_sleep,
            method=method,
            value=value,
            method_timeout=method_timeout,
            steps=json.dumps(steps) if steps is not None else None,
            session=session,
        )
        response = self._request("/getPageSource", params)
        return response.text

    def get_parsed(
        self,
        url: str,
        *,
        refresh_rules: bool = False,
        rules_hint: Optional[str] = None,
        proxy_country: Optional[str] = None,
        time_sleep: Optional[int] = None,
        session: Optional[str] = None,
    ) -> ParsedPage:
        """Fetch a URL and return structured JSON instead of HTML.

        The API extracts fields using Schema.org, ``__NEXT_DATA__`` or
        AI-generated rules - no per-site parser to maintain.

        Args:
            url: The page to parse.
            refresh_rules: Force-regenerate the cached extraction rules for
                this domain (use when a parse comes back clearly wrong).
            rules_hint: Free-text steer for regeneration, e.g. ``"price is
                missing"``.
            proxy_country: ISO country code to route through.
            time_sleep: Extra seconds to wait after load before capture.
            session: Send calls that pass the same id through the same proxy
                IP; see :meth:`get_page_source`. ``session_changed`` on the
                result is ``True`` when the call was answered through another
                IP.

        Returns:
            A :class:`ParsedPage` with ``page_type``, ``source`` and ``data``.
            When the page rendered but held no structured data, ``data`` is
            empty, ``data_extracted`` is ``False`` and ``html`` carries the
            rendered page (billed like any delivered page).

        Raises:
            TargetNotFoundError: The target page itself answered 404 or 410
                (billed). ``.html`` is ``None`` here - the body is JSON.
        """
        params = _base.build_params(
            url=url,
            parsed_data=True,
            refresh_rules=refresh_rules or None,
            rules_hint=rules_hint,
            proxy_country=proxy_country,
            time_sleep=time_sleep,
            session=session,
        )
        response = self._request("/getPageSource", params)
        return ParsedPage.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    def get_page_with_cookies(
        self,
        url: str,
        *,
        proxy_country: Optional[str] = None,
        time_sleep: Optional[int] = None,
        session: Optional[str] = None,
    ) -> PageResult:
        """Fetch a URL and also return the cookies and proxy that served it.

        Args:
            url: The page to fetch.
            proxy_country: ISO country code to route through.
            time_sleep: Extra seconds to wait after load before capture.
            session: Send calls that pass the same id through the same proxy
                IP; see :meth:`get_page_source`. ``session_changed`` on the
                result is ``True`` when the call was answered through another
                IP.

        Returns:
            A :class:`PageResult` with ``html``, ``cookies`` and ``proxy``.
        """
        params = _base.build_params(
            url=url,
            get_cookies=True,
            proxy_country=proxy_country,
            time_sleep=time_sleep,
            session=session,
        )
        response = self._request("/getPageSource", params)
        return PageResult.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    def get_page_with_headers(
        self,
        url: str,
        *,
        get_cookies: bool = False,
        proxy_country: Optional[str] = None,
        time_sleep: Optional[int] = None,
        session: Optional[str] = None,
    ) -> PageHeaders:
        """Fetch a URL and also return the target's status, final URL and headers.

        The page is rendered as usual and comes back with the status the
        target answered with, the URL after redirects, the target's response
        headers (lowercase names; ``set-cookie`` is always a list) and the
        headers that were sent to it. A target's own 401, 451 or 5xx page is
        returned like any other page, with that status in ``status_code``.

        Args:
            url: The page to fetch.
            get_cookies: Also return the cookies set during the visit.
            proxy_country: ISO country code to route through.
            time_sleep: Extra seconds to wait after load before capture.
            session: Send calls that pass the same id through the same proxy
                IP; see :meth:`get_page_source`. ``session_changed`` on the
                result is ``True`` when the call was answered through another
                IP.

        Returns:
            A :class:`PageHeaders` with ``html``, ``status_code``,
            ``final_url``, ``headers``, ``request_headers`` and ``proxy``
            (each can be ``None`` when it could not be observed), plus
            ``cookies`` when ``get_cookies=True``.

        Raises:
            TargetNotFoundError: The target page itself answered 404 or 410.
                The call is billed; the not-found page is on ``.html`` and the
                full JSON, headers included, on ``.body``.
        """
        params = _base.build_params(
            url=url,
            get_headers=True,
            get_cookies=True if get_cookies else None,
            proxy_country=proxy_country,
            time_sleep=time_sleep,
            session=session,
        )
        response = self._request("/getPageSource", params)
        return PageHeaders.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    def get_page_with_xhr(
        self,
        url: str,
        capture_xhr: str,
        *,
        steps: Optional[List[Dict[str, Any]]] = None,
        proxy_country: Optional[str] = None,
        get_cookies: bool = False,
        session: Optional[str] = None,
    ) -> CapturedPage:
        """Fetch a URL and return the page's own XHR/fetch responses with it.

        Many sites render from a JSON API the page calls itself, and that API
        often refuses direct requests (the page signs each call). The page is
        rendered in a real browser and every XHR/fetch response whose URL
        contains ``capture_xhr`` comes back in the order the page received
        it: up to 20 responses and 10 MB of bodies.

        Args:
            url: The page to fetch.
            capture_xhr: A fragment of the API URL to capture, e.g.
                ``"/api/search"`` (plain substring match).
            steps: Browser actions that make the page fire the call (a search,
                "load more"); same format as :meth:`get_page_source`.
            proxy_country: ISO country code to route through.
            get_cookies: Also return the cookies set during the visit.
            session: Send calls that pass the same id through the same proxy
                IP; see :meth:`get_page_source`. ``session_changed`` on the
                result is ``True`` when the call was answered through another
                IP.

        Returns:
            A :class:`CapturedPage` with ``html``, ``xhr`` (a list of
            :class:`XhrCall`), ``xhr_truncated`` and ``proxy``.

        Raises:
            StepFailedError: A step failed (422); its ``xhr`` holds the
                responses the page received before that.
        """
        params = _base.build_params(
            url=url,
            capture_xhr=capture_xhr,
            steps=json.dumps(steps) if steps is not None else None,
            proxy_country=proxy_country,
            get_cookies=True if get_cookies else None,
            session=session,
        )
        response = self._request("/getPageSource", params)
        return CapturedPage.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    def screenshot(
        self,
        url: str,
        *,
        full_page: bool = False,
        format: str = "png",
        proxy_country: Optional[str] = None,
        steps: Optional[List[Dict[str, Any]]] = None,
        session: Optional[str] = None,
    ) -> Screenshot:
        """Render a URL in a real browser and return an image of the page.

        The page is loaded behind the same anti-bot bypass chain as
        :meth:`get_page_source` and captured as a PNG or JPEG. The API caps a
        screenshot call at 90 seconds; the client's default ``timeout``
        (180 s) leaves room for that, so keep it at 120 s or more if you
        lower it.

        Args:
            url: The page to capture.
            full_page: ``False`` (default) captures the visible window;
                ``True`` captures the whole page, cut at 16,000 px (the
                result's ``clipped`` is then ``True``).
            format: ``"png"`` (default) or ``"jpeg"`` (``"jpg"`` is accepted
                too). Anything else raises ``ValueError`` before a request is
                sent. A PNG over 10 MB comes back as a JPEG; the result's
                ``format`` says which one you got.
            proxy_country: ISO country code to route through (e.g. ``"US"``).
            steps: Browser actions run after the page loads and before the
                capture (accept a cookie banner, open a tab, scroll); same
                format as :meth:`get_page_source`. A failed step raises
                :class:`~scrapeunblocker.StepFailedError`.
            session: Send calls that pass the same id through the same proxy
                IP; see :meth:`get_page_source`. ``session_changed`` on the
                result is ``True`` when the call was answered through another
                IP.

        Returns:
            A :class:`Screenshot` with ``content`` (the image bytes),
            ``content_type``, ``format``, ``width``, ``height``, ``clipped``,
            ``origin_status`` and ``session_changed``, plus ``save(path)``.

        Raises:
            TargetNotFoundError: The target page itself answered 404 or 410.
                The call is billed; the image of the not-found page is on
                ``.screenshot``.
            BlockedError: The target blocked every bypass path (403, not
                billed).
            ValidationError: Bad parameters (422).
            ServerError: The page loaded but the screenshot could not be taken
                (502, not billed), or the API timed out (504).
        """
        image_format = _base.screenshot_format(format)
        params = _base.build_params(
            url=url,
            screenshot=True,
            screenshot_full_page=True if full_page else None,
            # PNG is the API's default, so it is only sent for JPEG.
            screenshot_format=image_format if image_format != "png" else None,
            proxy_country=proxy_country,
            steps=json.dumps(steps) if steps is not None else None,
            session=session,
        )
        response = self._request("/getPageSource", params)
        return _base.decode_screenshot(response)

    def serp(
        self,
        keyword: str,
        *,
        proxy_country: Optional[str] = None,
        pages_to_check: int = 1,
        wait_after_load: int = 0,
        captcha_pause: int = 0,
        full_urls: bool = False,
        language: Optional[str] = None,
    ) -> Any:
        """Run a Google search and return the parsed SERP as JSON.

        The result has `organic` results and `topAds` / `bottomAds` (title,
        real url, description, position, displayedUrl, domain, favicon,
        sitelinks; organic adds source, date, rating, richSnippet and
        thumbnail, ads advertiser), `aiOverview`, `totalResults`, the
        `proxyCountry` and `language` actually used, and the first page's
        other blocks: peopleAlsoAsk, relatedSearches, relatedSearchLinks,
        knowledgeGraph, topStories, videos (title, url, platform, channel,
        date, duration, views), shortVideos (title, url, platform, channel,
        duration), images (title, url of the page, source, imageUrl),
        discussions (social posts and forum threads: title, url, platform,
        author, date, publishedAt, engagement, duration), localResults,
        relatedWebsites (title, url, domain, source, ...), hotels (name,
        price, priceRaw, currency, rating, ratingMax, reviews, stars, source,
        url, ...), shoppingResults, sponsoredProducts (shopping ads: the
        shoppingResults fields plus domain; url is None because an ad links
        through Google's click tracker) and spellingCorrection (each empty or
        None when Google shows none). Every block is read the same way
        whatever ``language`` the page is in.

        Args:
            keyword: The search query.
            proxy_country: ISO country code to search from.
            pages_to_check: How many result pages to fetch (1-10).
            wait_after_load: Seconds to wait after the page loads.
            captcha_pause: Kept for compatibility; the API ignores it.
            full_urls: Wait until Google gives out every result's real URL.
                Google releases a results page's links a few at a time, the
                last ones up to about 40 seconds after the search. Without
                this flag the call returns sooner, and a result whose link
                has not come yet has the site's home page as its ``url`` (or
                a Google redirect link when Google shows no site). With it,
                the call takes up to about 40 seconds longer, and the links
                of the page's video, short video, discussion and
                related-website cards are followed to the real page as well.
                Billed the same.
            language: Language of the Google interface, as a language code:
                ``"de"``, ``"fr"``, ``"pt-BR"``, ``"zh-TW"`` (Google's
                ``hl``). English when omitted. It is more than the labels:
                Google ranks by it too, so ``language="de"`` with
                ``proxy_country="DE"`` returns what a German user sees
                (German Wikipedia, the brand's German accounts). The
                response's ``language`` says which language was used. A
                value that is not a language code raises
                :class:`ValidationError` (422).
        """
        return self._post_json(
            "/serpApi",
            keyword=keyword,
            proxy_country=proxy_country,
            pages_to_check=pages_to_check,
            wait_after_load=wait_after_load or None,
            captcha_pause=captcha_pause or None,
            full_urls=full_urls or None,
            language=language,
        )

    def google_local(
        self,
        keyword: str,
        *,
        proxy_country: Optional[str] = None,
        hl: Optional[str] = None,
        gl: Optional[str] = None,
        pages: Optional[int] = None,
    ) -> Any:
        """Search Google Local (Maps) and return the businesses as JSON.

        Returns about 20 businesses per result page, each with name, rating,
        reviews, price, category, address, hours and a top review snippet.
        ``pagesFetched`` in the response is how many result pages returned new
        businesses (and were billed).

        Args:
            keyword: The search phrase, e.g. "coffee shops in chicago".
            proxy_country: Proxy country (ISO-2). Local results are
                location-sensitive, so set the market you want.
            gl: Google country of search (ISO-2 lowercase, e.g. "us").
            hl: Google UI language (e.g. "en", "de").
            pages: How many result pages to fetch (1-10, ~20 businesses each),
                merged into one ``results`` list without repeats. Each page
                that returned new businesses is billed as one request; a
                search can run out of results before ``pages``.
        """
        return self._post_json(
            "/maps/google-local",
            keyword=keyword,
            proxy_country=proxy_country,
            hl=hl,
            gl=gl,
            pages=pages,
        )

    def google_images(
        self,
        q: str,
        *,
        proxy_country: Optional[str] = None,
        pages: Optional[int] = None,
        gl: Optional[str] = None,
        max_results: Optional[int] = None,
        time_range: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
    ) -> Any:
        """Search Google Images and return the image results as JSON.

        Returns image results, each with the full-size ``imageUrl`` and its
        ``sourceDomain``, plus the source page URL, title, source name,
        thumbnail URL, pixel dimensions and file size. ``pagesFetched`` in the
        response is how many result pages the call fetched (and was billed for).

        Args:
            q: The search keyword, e.g. "golden retriever puppy".
            proxy_country: Country to search from (ISO-2). The Google market
                follows it automatically.
            pages: How many result pages to fetch (1-5, ~100 results each).
                Each page fetched is billed as one request.
            gl: Optional Google market override (ISO-2 lowercase, e.g. "de").
                Leave unset to follow ``proxy_country``.
            max_results: Optional cap on the number of results (1-500).
            time_range: Only images Google found within this recent period:
                ``"hour"``, ``"day"``, ``"week"``, ``"month"`` or ``"year"``.
                On a scheduled scan, set it to the interval between scans to
                get only the new images. Cannot be combined with
                ``date_from`` / ``date_to``.
            date_from: Only images Google found on or after this date
                (``"YYYY-MM-DD"``). Works alone or with ``date_to``.
            date_to: Only images Google found on or before this date
                (``"YYYY-MM-DD"``). Works alone or with ``date_from``.
        """
        return self._post_json(
            "/images/google-search",
            q=q,
            pages=pages,
            gl=gl,
            max_results=max_results,
            proxy_country=proxy_country,
            time_range=time_range,
            date_from=date_from,
            date_to=date_to,
        )

    def meta_ad_library(
        self,
        advertiser: str,
        *,
        country: Optional[str] = None,
        active_status: Optional[str] = None,
        media_type: Optional[str] = None,
        max_ads: Optional[int] = None,
    ) -> Any:
        """Return an advertiser's Meta/Facebook Ad Library ads as JSON.

        Returns the ads an advertiser is (or was) running, each with ad text,
        CTA text, display format, creatives (image and video URLs), link URL,
        platforms, when it started running and whether it is still active.

        Args:
            advertiser: The advertiser name or page, e.g. "Nike".
            country: Ad Library country (ISO-2). API default: US.
            active_status: ``"active"``, ``"inactive"`` or ``"all"``.
                API default: active.
            media_type: ``"all"``, ``"image"``, ``"video"`` or ``"meme"``.
                API default: all.
            max_ads: Maximum number of ads to return. API default: 50.
        """
        return self._post_json(
            "/ads/meta-ad-library",
            advertiser=advertiser,
            country=country,
            active_status=active_status,
            media_type=media_type,
            max_ads=max_ads,
        )

    def oopbuy_search(
        self,
        keyword: str,
        *,
        channel: str = "1688",
        page: int = 1,
        page_size: int = 20,
        sort: str = "default",
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Search Oopbuy goods and return the products as JSON.

        Returns products from the selected sourcing channel, each with SPU,
        title (English and Chinese), price, monthly sales, image and URL.

        Args:
            keyword: The search phrase, e.g. "wireless earbuds".
            channel: Sourcing channel: ``"1688"``, ``"taobao"`` or
                ``"official"``.
            page: Result page number (1-based).
            page_size: Products per page (max 60).
            sort: Ordering: ``"default"``, ``"price_asc"``, ``"price_desc"``
                or ``"best_selling"``.
            proxy_country: Proxy country (ISO-2).
        """
        return self._post_json(
            "/goods/oopbuy-search",
            keyword=keyword,
            channel=channel,
            page=page,
            page_size=page_size,
            sort=sort,
            proxy_country=proxy_country,
        )

    def ebay_search(
        self,
        keyword: str,
        *,
        marketplace: str = "ebay.com",
        page: int = 1,
        page_size: int = 60,
        condition: Optional[str] = None,
        sort: str = "best_match",
        listing_type: str = "all",
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        free_shipping: bool = False,
        seller: Optional[str] = None,
        category: Optional[str] = None,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Search eBay and return the listings as JSON.

        Each listing carries title, numeric price and currency, condition,
        seller username and feedback, shipping cost, sold/watcher/bid counts,
        image and a clean item URL.

        When eBay finds no exact match it still serves a page of loosely
        related suggestions; the response then sets ``exactMatches`` to
        ``False``, so check that field before using the listings.

        Args:
            keyword: The search phrase, e.g. "iphone 13".
            marketplace: Regional eBay site, e.g. ``"ebay.com"``, ``"ebay.de"``.
            page: Result page number (1-based).
            page_size: Listings per page: 60, 120 or 240.
            condition: ``"new"``, ``"open_box"``, ``"refurbished"``,
                ``"used"`` or ``"for_parts"``.
            sort: ``"best_match"``, ``"newly_listed"``, ``"ending_soon"``,
                ``"price_asc"`` or ``"price_desc"``.
            listing_type: ``"all"``, ``"buy_it_now"`` or ``"auction"``.
            min_price: Lowest price to include, in the marketplace's currency.
            max_price: Highest price to include, in the marketplace's currency.
            free_shipping: Keep only listings eBay marks as free delivery.
            seller: Restrict the search to one seller's username.
            category: eBay category id to search inside, e.g. ``"131090"``.
            proxy_country: Proxy country (ISO-2).
        """
        return self._post_json(
            "/marketplace/ebay-search",
            keyword=keyword,
            marketplace=marketplace,
            page=page,
            page_size=page_size,
            condition=condition,
            sort=sort,
            listing_type=listing_type,
            min_price=min_price,
            max_price=max_price,
            free_shipping=free_shipping or None,
            seller=seller,
            category=category,
            proxy_country=proxy_country,
        )

    def amazon_product(
        self,
        *,
        asin: Optional[str] = None,
        url: Optional[str] = None,
        marketplace: str = "amazon.com",
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape one Amazon product by ASIN or URL and return it as JSON.

        Returns title, brand, numeric price and currency, list price and
        savings, availability, rating, review count, seller, feature bullets,
        categories and images. Prices come back in the marketplace's own
        currency: ``proxy_country`` defaults to the marketplace's home country
        (amazon.com -> US).

        Args:
            asin: 10-char product id, e.g. ``"B0BSHF7WHW"`` (books use their
                ISBN-10). Pair with ``marketplace``.
            url: Full product URL instead of ``asin``; the ASIN and marketplace
                are read from it.
            marketplace: Regional Amazon site, e.g. ``"amazon.com"``,
                ``"amazon.de"``.
            proxy_country: Proxy country (ISO-2). Defaults to the
                marketplace's home country.
        """
        return self._post_json(
            "/marketplace/amazon-product",
            asin=asin,
            url=url,
            marketplace=marketplace,
            proxy_country=proxy_country,
        )

    def amazon_search(
        self,
        keyword: str,
        *,
        marketplace: str = "amazon.com",
        page: int = 1,
        sort: str = "featured",
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Search Amazon and return the result cards as JSON.

        Each card carries asin, title, numeric price and currency, list price,
        rating, review count, a clean product URL, image and the sponsored /
        prime flags. Fetch a card's full detail with :meth:`amazon_product`.
        Prices are in the marketplace's own currency.

        Args:
            keyword: The search phrase, e.g. "wireless headphones".
            marketplace: Regional Amazon site, e.g. ``"amazon.com"``,
                ``"amazon.de"``.
            page: Result page number (1-based).
            sort: ``"featured"``, ``"price_asc"``, ``"price_desc"``,
                ``"avg_review"`` or ``"newest"``.
            min_price: Lowest price to include, in the marketplace's currency.
            max_price: Highest price to include, in the marketplace's currency.
            proxy_country: Proxy country (ISO-2). Defaults to the
                marketplace's home country.
        """
        return self._post_json(
            "/marketplace/amazon-search",
            keyword=keyword,
            marketplace=marketplace,
            page=page,
            sort=sort,
            min_price=min_price,
            max_price=max_price,
            proxy_country=proxy_country,
        )

    def tiktok_profile(
        self,
        username: str,
        *,
        max_videos: int = 10,
        video_details: bool = True,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape a public TikTok creator profile and its newest videos.

        Returns the exact follower, following, like and video counts (TikTok
        publishes rounded numbers for display and exact ones underneath),
        bio, bio link, verified / private / organization / seller flags,
        avatar, and a ``videos`` array of the creator's newest posts - each in
        the full :meth:`tiktok_video` shape. No login or cookies.

        Args:
            username: Handle (``"nasa"``, ``"@nasa"``) or a profile URL.
            max_videos: Newest videos to include, 0-200. ``0`` is profile only.
                Up to 10 come from TikTok's server-rendered widget in seconds;
                more scrolls the real grid in a browser session (10-30 s).
            video_details: Read each widget-listed video's own page for exact
                engagement, hashtags, music and media URLs.
            proxy_country: Proxy country (ISO-2); only for region-locked items.
        """
        return self._post_json(
            "/social/tiktok-profile",
            username=username,
            max_videos=max_videos,
            video_details=None if video_details else False,
            proxy_country=proxy_country,
        )

    def tiktok_video(
        self,
        url: str,
        *,
        include_transcript: bool = False,
        transcript_language: Optional[str] = None,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape one TikTok video or photo post.

        Returns description, hashtags, mentions, language, publish date, exact
        ``stats`` (plays, likes, comments, shares, saves, reposts), the author
        with their stats, ``video`` (duration, size, codec, cover, play and
        download URLs, per-quality variants, subtitle tracks), ``images`` for
        photo posts, ``music``, ``flags``, content ``labels`` and location.
        With ``include_transcript=True`` the subtitle track is downloaded too
        and returned as plain text in ``transcript``.

        Args:
            url: Video / photo-post URL, a bare video id, or a ``vm.tiktok.com``
                short link.
            include_transcript: Also return the subtitle track as text.
            transcript_language: Preferred subtitle language when several
                exist, e.g. ``"eng-US"`` or just ``"eng"``.
            proxy_country: Proxy country (ISO-2).
        """
        return self._post_json(
            "/social/tiktok-video",
            url=url,
            include_transcript=include_transcript or None,
            transcript_language=transcript_language,
            proxy_country=proxy_country,
        )

    def tiktok_hashtag(
        self,
        hashtag: str,
        *,
        max_videos: int = 10,
        video_details: bool = True,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape a TikTok hashtag: total views and videos plus its videos.

        Args:
            hashtag: Name (``"nasa"``, ``"#nasa"``) or a tag URL.
            max_videos: Videos to include, 0-200. ``0`` is totals only.
            video_details: Read each widget-listed video's own page for the
                full video shape.
            proxy_country: Proxy country (ISO-2).
        """
        return self._post_json(
            "/social/tiktok-hashtag",
            hashtag=hashtag,
            max_videos=max_videos,
            video_details=None if video_details else False,
            proxy_country=proxy_country,
        )

    def tiktok_search(
        self,
        query: str,
        *,
        max_results: int = 20,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Search TikTok videos by keyword.

        Runs the search in a browser session that clears TikTok's captcha, so
        the ``results`` carry TikTok's own ranking - each in the full
        :meth:`tiktok_video` shape. Takes 20-45 s.

        Args:
            query: Search keywords, e.g. ``"space telescope"``.
            max_results: Videos to return, 1-200 (about 12 per scroll).
            proxy_country: Proxy country (ISO-2) - the region TikTok ranks for.
        """
        return self._post_json(
            "/social/tiktok-search",
            query=query,
            max_results=max_results,
            proxy_country=proxy_country,
        )

    def tiktok_comments(
        self,
        url: str,
        *,
        max_comments: int = 50,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape the comments of a TikTok post.

        Opens the post in a browser session that clears TikTok's captcha and
        returns ``comments`` - each with text, createdAt, likes, replyCount,
        language, author, isCreator, likedByCreator and preloaded replies -
        plus ``totalComments`` and ``hasMore``. Takes 20-45 s.

        Args:
            url: Video / photo-post URL, bare id or short link.
            max_comments: Top-level comments to return, 1-500 (20 per scroll).
            proxy_country: Proxy country (ISO-2).
        """
        return self._post_json(
            "/social/tiktok-comments",
            url=url,
            max_comments=max_comments,
            proxy_country=proxy_country,
        )

    def temu_search(
        self,
        keyword: str,
        *,
        limit: Optional[int] = None,
        sort: Optional[str] = None,
    ) -> Any:
        """Search Temu by keyword.

        Deprecated: Temu's plugin is unlisted; kept for compatibility.

        Returns the matching product urls (about 40 per page); fetch each
        url's data with :meth:`temu_product`.

        Args:
            keyword: Search phrase, e.g. 'kids toys' or 'phone case'.
            limit: Max product urls to return (one search page carries ~40).
                API default: 40.
            sort: Result order, using Temu's own sort: ``relevance``
                (default), ``best_selling``, ``recent``, ``price_asc`` or
                ``price_desc``.

        Calls ``POST /goods/temu-search``.
        """
        return self._post_json(
            "/goods/temu-search",
            keyword=keyword,
            limit=limit,
            sort=sort,
        )

    def temu_product(
        self,
        url: str,
    ) -> Any:
        """Scrape a Temu product page.

        Deprecated: Temu's plugin is unlisted; kept for compatibility.

        Args:
            url: Full Temu product url, e.g.
                'https://www.temu.com/xyz-g-601099512345678.html'. Must be a
                product page (its path ends in ``-g-<id>.html``).

        Calls ``POST /goods/temu-product``.
        """
        return self._post_json(
            "/goods/temu-product",
            url=url,
        )

    def get_image(
        self, url: str, *, proxy_country: Optional[str] = None
    ) -> bytes:
        """Fetch an image and return its bytes exactly as the image host
        serves them - the original format (JPEG, PNG, WebP, AVIF, GIF, SVG,
        ...), nothing re-encoded.

        ``url`` must point at the image itself: a page URL raises
        :class:`UnsupportedContentError`, and an image the host answers 404
        or 410 for raises :class:`TargetNotFoundError`.
        """
        params = _base.build_params(url=url, proxy_country=proxy_country)
        response = self._request("/getImage", params)
        return response.content

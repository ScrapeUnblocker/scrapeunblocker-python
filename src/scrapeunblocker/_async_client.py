"""Asynchronous ScrapeUnblocker client (mirror of the sync client)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional

import httpx

from . import _base
from .exceptions import ConnectionError as SUConnectionError
from .exceptions import ScrapeTimeoutError
from ._plugins import _AsyncPluginMethods
from .models import CapturedPage, PageHeaders, PageResult, ParsedPage, Screenshot
from .version import __version__


class _AsyncSkyscannerNamespace:
    """Skyscanner plugin endpoints (flights, hotels, car hire)."""

    def __init__(self, client: "AsyncClient"):
        self._c = client

    async def flight_locations(self, q: str, **params: Any) -> Any:
        return await self._c._post_json("/flights/skyscanner-locations", q=q, **params)

    async def flights(self, **params: Any) -> Any:
        return await self._c._post_json("/flights/skyscanner-quotes", **params)

    async def hotel_locations(self, q: str, **params: Any) -> Any:
        return await self._c._post_json("/hotels/skyscanner-locations", q=q, **params)

    async def hotels(self, **params: Any) -> Any:
        return await self._c._post_json("/hotels/skyscanner-quotes", **params)

    async def carhire_locations(self, q: str, **params: Any) -> Any:
        return await self._c._post_json("/carhire/skyscanner-locations", q=q, **params)

    async def carhire(self, **params: Any) -> Any:
        return await self._c._post_json("/carhire/skyscanner-quotes", **params)


class _AsyncSouthwestNamespace:
    """Southwest Airlines plugin endpoints (flights)."""

    def __init__(self, client: "AsyncClient"):
        self._c = client

    async def flights(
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

        See :meth:`scrapeunblocker.Client.southwest.flights` for the full
        parameter reference. Omit ``return_date`` for a one-way search.
        """
        return await self._c._post_json(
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


class AsyncClient(_AsyncPluginMethods):
    """Async client for the ScrapeUnblocker API.

    Mirrors :class:`~scrapeunblocker.Client`; every method is a coroutine.

    Example:
        >>> import asyncio
        >>> from scrapeunblocker import AsyncClient
        >>> async def main():
        ...     async with AsyncClient(api_key="YOUR_API_KEY") as su:
        ...         html = await su.get_page_source("https://example.com")
        >>> asyncio.run(main())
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
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={
                _base.API_KEY_HEADER: self._api_key,
                "User-Agent": _base.user_agent(__version__),
                "Accept": "*/*",
            },
        )
        self.skyscanner = _AsyncSkyscannerNamespace(self)
        self.southwest = _AsyncSouthwestNamespace(self)

    async def __aenter__(self) -> "AsyncClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, path: str, params: Dict[str, Any]) -> httpx.Response:
        attempt = 0
        while True:
            try:
                response = await self._http.post(path, params=params)
            except httpx.TimeoutException as exc:
                raise ScrapeTimeoutError(str(exc)) from exc
            except httpx.TransportError as exc:
                if attempt < self._max_retries:
                    await self._sleep(attempt)
                    attempt += 1
                    continue
                raise SUConnectionError(str(exc)) from exc

            if _base.is_retryable(response.status_code) and attempt < self._max_retries:
                await self._sleep(attempt)
                attempt += 1
                continue

            _base.raise_for_status(response)
            return response

    @staticmethod
    async def _sleep(attempt: int) -> None:
        await asyncio.sleep(min(0.5 * (2 ** attempt), 8.0))

    async def _post_json(self, path: str, **params: Any) -> Any:
        response = await self._request(path, _base.build_params(**params))
        return response.json()

    async def get_page_source(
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

        See :meth:`scrapeunblocker.Client.get_page_source` for the full
        parameter reference. ``steps`` runs an ordered list of browser-action
        dicts after load (raising :class:`~scrapeunblocker.StepFailedError` on
        a failed step), and ``list_elements=True`` returns the page's elements
        as a JSON ``dict`` instead of HTML. A target page that answers 404 or
        410 raises :class:`~scrapeunblocker.TargetNotFoundError` (billed).
        ``session`` sends calls that pass the same id through the same proxy
        IP; the returned page does not say whether the IP changed.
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
        response = await self._request("/getPageSource", params)
        if list_elements:
            return response.json()
        return response.text

    async def get_markdown(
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

        Built for LLMs, agents and RAG pipelines; billed like an HTML call.
        See :meth:`scrapeunblocker.Client.get_markdown` for the full
        parameter reference. ``main_content_only`` (default ``True``) keeps
        only the main content, without navigation, site header, footer and
        sidebars; pass ``False`` for the whole page. A target page that
        answers 404 or 410 raises :class:`~scrapeunblocker.TargetNotFoundError`
        (billed; the not-found page, as Markdown, is on ``.html``).
        ``session`` works as in :meth:`get_page_source`.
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
        response = await self._request("/getPageSource", params)
        return response.text

    async def get_parsed(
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

        See :meth:`scrapeunblocker.Client.get_parsed`. A page with no
        structured data comes back with ``data_extracted=False`` and the
        rendered page on ``html``. With ``session``, ``session_changed`` on the
        result says whether the call was answered through another IP.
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
        response = await self._request("/getPageSource", params)
        return ParsedPage.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    async def get_page_with_cookies(
        self,
        url: str,
        *,
        proxy_country: Optional[str] = None,
        time_sleep: Optional[int] = None,
        session: Optional[str] = None,
    ) -> PageResult:
        """Fetch a URL and also return the cookies and proxy that served it.

        See :meth:`scrapeunblocker.Client.get_page_with_cookies` (``session``
        and ``session_changed`` included).
        """
        params = _base.build_params(
            url=url,
            get_cookies=True,
            proxy_country=proxy_country,
            time_sleep=time_sleep,
            session=session,
        )
        response = await self._request("/getPageSource", params)
        return PageResult.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    async def get_page_with_headers(
        self,
        url: str,
        *,
        get_cookies: bool = False,
        proxy_country: Optional[str] = None,
        time_sleep: Optional[int] = None,
        session: Optional[str] = None,
    ) -> PageHeaders:
        """Fetch a URL and also return the target's status, final URL and headers.

        See :meth:`Client.get_page_with_headers` (``session`` and
        ``session_changed`` included).
        """
        params = _base.build_params(
            url=url,
            get_headers=True,
            get_cookies=True if get_cookies else None,
            proxy_country=proxy_country,
            time_sleep=time_sleep,
            session=session,
        )
        response = await self._request("/getPageSource", params)
        return PageHeaders.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    async def get_page_with_xhr(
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

        See :meth:`Client.get_page_with_xhr` (``session`` and
        ``session_changed`` included).
        """
        params = _base.build_params(
            url=url,
            capture_xhr=capture_xhr,
            steps=json.dumps(steps) if steps is not None else None,
            proxy_country=proxy_country,
            get_cookies=True if get_cookies else None,
            session=session,
        )
        response = await self._request("/getPageSource", params)
        return CapturedPage.from_response(
            response.json(), session_changed=_base.session_changed(response)
        )

    async def screenshot(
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

        See :meth:`Client.screenshot`.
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
        response = await self._request("/getPageSource", params)
        return _base.decode_screenshot(response)

    async def serp(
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
        """Run a Google search and return the parsed SERP as JSON - the same
        result as :meth:`Client.serp` (organic results, ads, AI Overview and
        the first page's other blocks, among them shortVideos, images,
        discussions, relatedWebsites, hotels and sponsoredProducts).
        ``full_urls=True`` waits until Google gives out every result's real
        URL (up to about 40 seconds longer); ``language`` (``"de"``,
        ``"pt-BR"``, ...) sets the language of the Google interface, English
        when omitted. See :meth:`Client.serp`."""
        return await self._post_json(
            "/serpApi",
            keyword=keyword,
            proxy_country=proxy_country,
            pages_to_check=pages_to_check,
            wait_after_load=wait_after_load or None,
            captcha_pause=captcha_pause or None,
            full_urls=full_urls or None,
            language=language,
        )

    async def google_local(
        self,
        keyword: str,
        *,
        proxy_country: Optional[str] = None,
        hl: Optional[str] = None,
        gl: Optional[str] = None,
        pages: Optional[int] = None,
    ) -> Any:
        """Search Google Local (Maps) and return the businesses as JSON."""
        return await self._post_json(
            "/maps/google-local",
            keyword=keyword,
            proxy_country=proxy_country,
            hl=hl,
            gl=gl,
            pages=pages,
        )

    async def google_images(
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
        """Search Google Images and return the image results as JSON."""
        return await self._post_json(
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

    async def meta_ad_library(
        self,
        advertiser: str,
        *,
        country: Optional[str] = None,
        active_status: Optional[str] = None,
        media_type: Optional[str] = None,
        max_ads: Optional[int] = None,
    ) -> Any:
        """Return an advertiser's Meta/Facebook Ad Library ads as JSON."""
        return await self._post_json(
            "/ads/meta-ad-library",
            advertiser=advertiser,
            country=country,
            active_status=active_status,
            media_type=media_type,
            max_ads=max_ads,
        )

    async def oopbuy_search(
        self,
        keyword: str,
        *,
        channel: str = "1688",
        page: int = 1,
        page_size: int = 20,
        sort: str = "default",
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Search Oopbuy goods and return the products as JSON."""
        return await self._post_json(
            "/goods/oopbuy-search",
            keyword=keyword,
            channel=channel,
            page=page,
            page_size=page_size,
            sort=sort,
            proxy_country=proxy_country,
        )

    async def ebay_search(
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
        """Search eBay and return the listings as JSON."""
        return await self._post_json(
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

    async def amazon_product(
        self,
        *,
        asin: Optional[str] = None,
        url: Optional[str] = None,
        marketplace: str = "amazon.com",
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape one Amazon product by ASIN or URL and return it as JSON.

        Prices come back in the marketplace's own currency: ``proxy_country``
        defaults to the marketplace's home country (amazon.com -> US). Pass
        either ``asin`` (with ``marketplace``) or a full product ``url``.
        """
        return await self._post_json(
            "/marketplace/amazon-product",
            asin=asin,
            url=url,
            marketplace=marketplace,
            proxy_country=proxy_country,
        )

    async def amazon_search(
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

        Each card carries asin, title, price and currency, list price, rating,
        review count, a clean product URL, image and the sponsored / prime
        flags. ``sort`` is one of ``"featured"``, ``"price_asc"``,
        ``"price_desc"``, ``"avg_review"`` or ``"newest"``.
        """
        return await self._post_json(
            "/marketplace/amazon-search",
            keyword=keyword,
            marketplace=marketplace,
            page=page,
            sort=sort,
            min_price=min_price,
            max_price=max_price,
            proxy_country=proxy_country,
        )

    async def tiktok_profile(
        self,
        username: str,
        *,
        max_videos: int = 10,
        video_details: bool = True,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape a public TikTok creator profile and its newest videos."""
        return await self._post_json(
            "/social/tiktok-profile",
            username=username,
            max_videos=max_videos,
            video_details=None if video_details else False,
            proxy_country=proxy_country,
        )

    async def tiktok_video(
        self,
        url: str,
        *,
        include_transcript: bool = False,
        transcript_language: Optional[str] = None,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape one TikTok video or photo post."""
        return await self._post_json(
            "/social/tiktok-video",
            url=url,
            include_transcript=include_transcript or None,
            transcript_language=transcript_language,
            proxy_country=proxy_country,
        )

    async def tiktok_hashtag(
        self,
        hashtag: str,
        *,
        max_videos: int = 10,
        video_details: bool = True,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape a TikTok hashtag: total views and videos plus its videos."""
        return await self._post_json(
            "/social/tiktok-hashtag",
            hashtag=hashtag,
            max_videos=max_videos,
            video_details=None if video_details else False,
            proxy_country=proxy_country,
        )

    async def tiktok_search(
        self,
        query: str,
        *,
        max_results: int = 20,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Search TikTok videos by keyword."""
        return await self._post_json(
            "/social/tiktok-search",
            query=query,
            max_results=max_results,
            proxy_country=proxy_country,
        )

    async def tiktok_comments(
        self,
        url: str,
        *,
        max_comments: int = 50,
        proxy_country: Optional[str] = None,
    ) -> Any:
        """Scrape the comments of a TikTok post."""
        return await self._post_json(
            "/social/tiktok-comments",
            url=url,
            max_comments=max_comments,
            proxy_country=proxy_country,
        )

    async def temu_search(
        self,
        keyword: str,
        *,
        limit: Optional[int] = None,
        sort: Optional[str] = None,
    ) -> Any:
        """Search Temu by keyword.

        Deprecated: Temu's plugin is unlisted; kept for compatibility.

        See :meth:`scrapeunblocker.Client.temu_search`.
        """
        return await self._post_json(
            "/goods/temu-search",
            keyword=keyword,
            limit=limit,
            sort=sort,
        )

    async def temu_product(
        self,
        url: str,
    ) -> Any:
        """Scrape a Temu product page.

        Deprecated: Temu's plugin is unlisted; kept for compatibility.

        See :meth:`scrapeunblocker.Client.temu_product`.
        """
        return await self._post_json(
            "/goods/temu-product",
            url=url,
        )

    async def get_image(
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
        response = await self._request("/getImage", params)
        return response.content

import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from scrapeunblocker import (
    APIError,
    AsyncClient,
    AuthenticationError,
    BlockedError,
    BrowserTimeoutError,
    BudgetExceededError,
    Client,
    CreditLimitExceededError,
    InvalidRequestError,
    NoDataExtractedError,
    NoSubscriptionError,
    NotFoundError,
    ParsedPage,
    PaymentFailedError,
    PaymentRequiredError,
    QuotaExceededError,
    RateLimitError,
    ScrapeUnblockerError,
    ServerError,
    StepFailedError,
    TargetNotFoundError,
    UnsupportedContentError,
    UpstreamOutageError,
    ValidationError,
)

BASE = "https://api.scrapeunblocker.com"


def make_client(**kwargs):
    return Client(api_key="test-key", **kwargs)


def test_requires_api_key(monkeypatch):
    monkeypatch.delenv("SCRAPEUNBLOCKER_KEY", raising=False)
    with pytest.raises(ScrapeUnblockerError):
        Client()


def test_api_key_from_env(monkeypatch):
    monkeypatch.setenv("SCRAPEUNBLOCKER_KEY", "from-env")
    client = Client()
    assert client._api_key == "from-env"


@respx.mock
def test_get_page_source_returns_html():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, text="<html>hi</html>")
    )
    with make_client() as su:
        html = su.get_page_source("https://example.com", proxy_country="US")
    assert html == "<html>hi</html>"
    request = route.calls.last.request
    assert request.headers["x-scrapeunblocker-key"] == "test-key"
    assert "url=https%3A%2F%2Fexample.com" in str(request.url)
    assert "proxy_country=US" in str(request.url)


@respx.mock
def test_none_params_are_omitted():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, text="ok")
    )
    with make_client() as su:
        su.get_page_source("https://example.com")
    url = str(route.calls.last.request.url)
    assert "proxy_country" not in url
    assert "time_sleep" not in url


@respx.mock
def test_steps_are_json_encoded_into_query():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, text="<html>done</html>")
    )
    steps = [
        {"action": "click", "selector": "#more"},
        {"action": "wait_for", "selector": ".results", "timeout_ms": 5000},
    ]
    with make_client() as su:
        html = su.get_page_source("https://example.com", steps=steps)
    assert html == "<html>done</html>"
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    # The steps list is sent as a single JSON-encoded query param.
    assert json.loads(query["steps"][0]) == steps
    assert "list_elements" not in query


@respx.mock
def test_list_elements_sends_flag_and_returns_json():
    payload = {
        "url": "https://example.com",
        "count": 1,
        "elements": [{"tag": "button", "selector": "#more", "text": "More"}],
    }
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=payload)
    )
    with make_client() as su:
        out = su.get_page_source("https://example.com", list_elements=True)
    assert out == payload
    url = str(route.calls.last.request.url)
    assert "list_elements=true" in url


@respx.mock
def test_list_elements_false_omits_flag_and_returns_html():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, text="<html>plain</html>")
    )
    with make_client() as su:
        out = su.get_page_source("https://example.com")
    assert out == "<html>plain</html>"
    assert "list_elements" not in str(route.calls.last.request.url)


@respx.mock
def test_step_failure_raises_step_failed_error():
    body = json.dumps(
        {
            "error": "step_failed",
            "step_index": 1,
            "action": "click",
            "reason": "selector not found",
            "selector": "#missing",
            "html": "<html>partial</html>",
        }
    )
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, text=body)
    )
    steps = [{"action": "click", "selector": "#missing"}]
    with make_client(max_retries=0) as su:
        with pytest.raises(StepFailedError) as info:
            su.get_page_source("https://example.com", steps=steps)
    err = info.value
    assert err.status_code == 422
    assert err.step_index == 1
    assert err.action == "click"
    assert err.reason == "selector not found"
    assert err.selector == "#missing"
    assert err.html == "<html>partial</html>"
    # StepFailedError is a ValidationError, so old handlers still catch it.
    assert isinstance(err, ValidationError)


@respx.mock
def test_plain_422_still_raises_validation_error():
    # A non-step_failed 422 (ordinary FastAPI validation) stays a ValidationError.
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, json={"detail": [{"msg": "field required"}]})
    )
    with make_client(max_retries=0) as su:
        with pytest.raises(ValidationError) as info:
            su.get_page_source("https://example.com")
    assert not isinstance(info.value, StepFailedError)


@respx.mock
async def test_async_steps_and_list_elements():
    payload = {"url": "https://example.com", "count": 0, "elements": []}
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=payload)
    )
    steps = [{"action": "scroll", "value": "bottom"}]
    async with AsyncClient(api_key="test-key") as su:
        out = await su.get_page_source(
            "https://example.com", steps=steps, list_elements=True
        )
    assert out == payload
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert json.loads(query["steps"][0]) == steps
    assert query["list_elements"][0] == "true"


MARKDOWN = "# A Light in the Attic\n\n| Price | £51.77 |\n| --- | --- |\n"


def markdown_response(status=200, text=MARKDOWN, headers=None):
    return httpx.Response(
        status,
        text=text,
        headers={"Content-Type": "text/markdown; charset=utf-8", **(headers or {})},
    )


@respx.mock
def test_get_markdown_sends_markdown_and_returns_text():
    route = respx.post(f"{BASE}/getPageSource").mock(return_value=markdown_response())
    with make_client() as su:
        out = su.get_markdown("https://example.com/book", proxy_country="US")
    assert out == MARKDOWN
    request = route.calls.last.request
    assert request.url.path == "/getPageSource"
    assert request.headers["x-scrapeunblocker-key"] == "test-key"
    query = parse_qs(urlparse(str(request.url)).query)
    assert query["url"] == ["https://example.com/book"]
    assert query["markdown"] == ["true"]
    assert query["proxy_country"] == ["US"]
    # The API keeps only the main content by default, so true is never sent.
    assert "main_content_only" not in query
    # The other response formats cannot be combined with markdown.
    for other in ("parsed_data", "get_cookies", "list_elements"):
        assert other not in query


@respx.mock
def test_get_markdown_main_content_only_false_is_sent():
    route = respx.post(f"{BASE}/getPageSource").mock(return_value=markdown_response())
    with make_client() as su:
        su.get_markdown("https://example.com", main_content_only=False)
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query["markdown"] == ["true"]
    assert query["main_content_only"] == ["false"]


@respx.mock
def test_get_markdown_passes_render_options_and_steps():
    route = respx.post(f"{BASE}/getPageSource").mock(return_value=markdown_response())
    steps = [{"action": "click", "selector": "#more"}]
    with make_client() as su:
        su.get_markdown(
            "https://example.com",
            time_sleep=2,
            method="css",
            value=".content",
            method_timeout=10,
            steps=steps,
        )
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query["time_sleep"] == ["2"]
    assert query["method"] == ["css"]
    assert query["value"] == [".content"]
    assert query["method_timeout"] == ["10"]
    assert json.loads(query["steps"][0]) == steps


@respx.mock
def test_get_markdown_target_not_found_carries_the_markdown_page():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=markdown_response(404, "# Not Found", {"X-Origin-Status": "404"})
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as info:
            su.get_markdown("https://example.com/gone")
    assert info.value.origin_status == 404
    assert info.value.html == "# Not Found"
    assert route.call_count == 1


@respx.mock
async def test_async_get_markdown():
    route = respx.post(f"{BASE}/getPageSource").mock(return_value=markdown_response())
    async with AsyncClient(api_key="test-key") as su:
        out = await su.get_markdown("https://example.com")
        assert out == MARKDOWN
        query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
        assert query["markdown"] == ["true"]
        assert "main_content_only" not in query

        await su.get_markdown("https://example.com", main_content_only=False)
        query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
        assert query["main_content_only"] == ["false"]


@respx.mock
def test_get_parsed_returns_parsed_page():
    payload = {"data": {"page_type": "product", "source": "schema.org", "data": {"price": 10}}}
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(200, json=payload))
    with make_client() as su:
        result = su.get_parsed("https://example.com/p/1")
    assert isinstance(result, ParsedPage)
    assert result.page_type == "product"
    assert result.data == {"price": 10}
    assert result.data_extracted is True
    assert result.html is None
    assert result.detail is None


EMPTY_PARSE = {
    "data": {"page_type": "unknown", "data": {}},
    "data_extracted": False,
    "detail": "The page was rendered, but no structured data could be extracted "
              "from it. The rendered HTML is in `html`.",
    "html": "<html>\n <body>\n  <h1>\n   Example\n  </h1>\n </body>\n</html>",
}


@respx.mock
def test_get_parsed_with_no_data_returns_the_page():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=EMPTY_PARSE)
    )
    with make_client() as su:
        result = su.get_parsed("https://example.com")
    assert isinstance(result, ParsedPage)
    assert result.data_extracted is False
    assert result.page_type == "unknown"
    assert result.data == {}
    assert "Example" in result.html
    assert result.detail.startswith("The page was rendered")
    assert route.call_count == 1


@respx.mock
@pytest.mark.asyncio
async def test_async_get_parsed_with_no_data_returns_the_page():
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(200, json=EMPTY_PARSE))
    async with AsyncClient(api_key="test-key") as su:
        result = await su.get_parsed("https://example.com")
    assert result.data_extracted is False
    assert "Example" in result.html


@respx.mock
def test_parsed_data_flag_sent():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json={"data": {}})
    )
    with make_client() as su:
        su.get_parsed("https://example.com", refresh_rules=True, rules_hint="price missing")
    url = str(route.calls.last.request.url)
    assert "parsed_data=true" in url
    assert "refresh_rules=true" in url
    assert "rules_hint=price+missing" in url or "rules_hint=price%20missing" in url


@respx.mock
def test_serp():
    route = respx.post(f"{BASE}/serpApi").mock(
        return_value=httpx.Response(200, json={"organic": []})
    )
    with make_client() as su:
        out = su.serp("hello world", pages_to_check=2)
    assert out == {"organic": []}
    url = str(route.calls.last.request.url)
    assert "keyword=hello" in url
    assert "pages_to_check=2" in url
    assert "full_urls" not in url
    assert "language" not in url


@respx.mock
def test_serp_full_urls():
    route = respx.post(f"{BASE}/serpApi").mock(
        return_value=httpx.Response(200, json={"organic": []})
    )
    with make_client() as su:
        su.serp("hello world", full_urls=True)
        su.serp("hello world", full_urls=False)
    first = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    second = parse_qs(urlparse(str(route.calls[1].request.url)).query)
    assert first["full_urls"] == ["true"]
    assert "full_urls" not in second


@respx.mock
def test_serp_language():
    route = respx.post(f"{BASE}/serpApi").mock(
        return_value=httpx.Response(200, json={"organic": [], "language": "de"})
    )
    with make_client() as su:
        out = su.serp("hello world", proxy_country="DE", language="de")
        su.serp("hello world")
    assert out["language"] == "de"
    first = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    second = parse_qs(urlparse(str(route.calls[1].request.url)).query)
    assert first["language"] == ["de"]
    assert first["proxy_country"] == ["DE"]
    assert "language" not in second


@respx.mock
async def test_async_serp_language():
    route = respx.post(f"{BASE}/serpApi").mock(
        return_value=httpx.Response(200, json={"organic": []})
    )
    async with AsyncClient(api_key="test-key") as su:
        await su.serp("hello world", language="pt-BR")
        await su.serp("hello world")
    first = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    second = parse_qs(urlparse(str(route.calls[1].request.url)).query)
    assert first["language"] == ["pt-BR"]
    assert "language" not in second


@respx.mock
async def test_async_serp_full_urls():
    route = respx.post(f"{BASE}/serpApi").mock(
        return_value=httpx.Response(200, json={"organic": []})
    )
    async with AsyncClient(api_key="test-key") as su:
        await su.serp("hello world", full_urls=True)
        await su.serp("hello world")
    first = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    second = parse_qs(urlparse(str(route.calls[1].request.url)).query)
    assert first["full_urls"] == ["true"]
    assert "full_urls" not in second


@respx.mock
def test_google_local():
    route = respx.post(f"{BASE}/maps/google-local").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    with make_client() as su:
        out = su.google_local("coffee shops in chicago", proxy_country="US", gl="us")
    assert out == {"results": []}
    url = str(route.calls.last.request.url)
    assert "keyword=coffee" in url
    assert "proxy_country=US" in url
    assert "gl=us" in url
    assert "pages" not in url


@respx.mock
def test_google_local_pages():
    route = respx.post(f"{BASE}/maps/google-local").mock(
        return_value=httpx.Response(200, json={"results": [], "pagesFetched": 2})
    )
    with make_client() as su:
        out = su.google_local("coffee shops in chicago", proxy_country="US", pages=3)
    assert out["pagesFetched"] == 2
    url = str(route.calls.last.request.url)
    assert "pages=3" in url
    assert "proxy_country=US" in url


@respx.mock
def test_google_lens_tab_and_full_urls():
    route = respx.post(f"{BASE}/images/google-lens").mock(
        return_value=httpx.Response(200, json={"exactMatches": [], "totalMatches": 0})
    )
    with make_client() as su:
        out = su.google_lens("https://example.com/photo.jpg", tab="exact", full_urls=True)
        su.google_lens("https://example.com/photo.jpg")
    assert out["exactMatches"] == []
    first = parse_qs(urlparse(str(route.calls[0].request.url)).query)
    second = parse_qs(urlparse(str(route.calls[1].request.url)).query)
    assert first["tab"] == ["exact"]
    assert first["full_urls"] == ["true"]
    assert first["url"] == ["https://example.com/photo.jpg"]
    assert "tab" not in second
    assert "full_urls" not in second


@respx.mock
def test_google_images():
    route = respx.post(f"{BASE}/images/google-search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    with make_client() as su:
        out = su.google_images("golden retriever puppy", proxy_country="US", gl="us")
    assert out == {"results": []}
    url = str(route.calls.last.request.url)
    assert "q=golden" in url
    assert "proxy_country=US" in url
    assert "gl=us" in url
    assert "max_results" not in url


@respx.mock
def test_google_images_pages():
    route = respx.post(f"{BASE}/images/google-search").mock(
        return_value=httpx.Response(200, json={"results": [], "pagesFetched": 3})
    )
    with make_client() as su:
        out = su.google_images("golden retriever puppy", proxy_country="DE", pages=3)
    assert out["pagesFetched"] == 3
    url = str(route.calls.last.request.url)
    assert "pages=3" in url
    assert "proxy_country=DE" in url
    assert "gl=" not in url


@respx.mock
def test_google_images_time_range():
    route = respx.post(f"{BASE}/images/google-search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    with make_client() as su:
        su.google_images("eiffel tower", proxy_country="US", time_range="day")
    url = str(route.calls.last.request.url)
    assert "time_range=day" in url
    assert "date_from" not in url
    assert "date_to" not in url


@respx.mock
def test_google_images_date_window():
    route = respx.post(f"{BASE}/images/google-search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    with make_client() as su:
        su.google_images("eiffel tower", date_from="2026-10-01", date_to="2026-10-07")
    url = str(route.calls.last.request.url)
    assert "date_from=2026-10-01" in url
    assert "date_to=2026-10-07" in url
    assert "time_range" not in url


@respx.mock
async def test_async_google_images_time_params():
    route = respx.post(f"{BASE}/images/google-search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    async with AsyncClient(api_key="test-key") as su:
        await su.google_images("eiffel tower", time_range="week")
        await su.google_images("eiffel tower", date_from="2026-10-01")
    first = str(route.calls[0].request.url)
    second = str(route.calls[1].request.url)
    assert "time_range=week" in first
    assert "date_from=2026-10-01" in second
    assert "date_to" not in second


@respx.mock
def test_meta_ad_library():
    route = respx.post(f"{BASE}/ads/meta-ad-library").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    with make_client() as su:
        out = su.meta_ad_library("Nike", country="US")
    assert out == {"results": []}
    url = str(route.calls.last.request.url)
    assert "advertiser=Nike" in url
    assert "country=US" in url
    assert "active_status" not in url


@respx.mock
def test_oopbuy_search():
    route = respx.post(f"{BASE}/goods/oopbuy-search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    with make_client() as su:
        out = su.oopbuy_search("wireless earbuds", channel="taobao", sort="price_asc")
    assert out == {"results": []}
    url = str(route.calls.last.request.url)
    assert "keyword=wireless" in url
    assert "channel=taobao" in url
    assert "page=1" in url
    assert "page_size=20" in url
    assert "sort=price_asc" in url
    assert "proxy_country" not in url


@respx.mock
def test_ebay_search():
    route = respx.post(f"{BASE}/marketplace/ebay-search").mock(
        return_value=httpx.Response(200, json={"results": [], "exactMatches": True})
    )
    with make_client() as su:
        out = su.ebay_search(
            "iphone 13",
            marketplace="ebay.de",
            condition="used",
            sort="newly_listed",
            min_price=100,
            max_price=300,
        )
    assert out == {"results": [], "exactMatches": True}
    url = str(route.calls.last.request.url)
    assert "keyword=iphone" in url
    assert "marketplace=ebay.de" in url
    assert "condition=used" in url
    assert "sort=newly_listed" in url
    assert "min_price=100" in url
    assert "max_price=300" in url
    assert "page_size=60" in url
    # Unset optional filters must not be sent at all.
    assert "seller" not in url
    assert "free_shipping" not in url


@respx.mock
def test_amazon_product():
    route = respx.post(f"{BASE}/marketplace/amazon-product").mock(
        return_value=httpx.Response(200, json={"asin": "B0BSHF7WHW", "price": 49.99})
    )
    with make_client() as su:
        out = su.amazon_product(asin="B0BSHF7WHW", marketplace="amazon.com")
    assert out == {"asin": "B0BSHF7WHW", "price": 49.99}
    url = str(route.calls.last.request.url)
    assert "asin=B0BSHF7WHW" in url
    assert "marketplace=amazon.com" in url
    # Unset optional params must not be sent at all.
    assert "url=" not in url
    assert "proxy_country" not in url


@respx.mock
def test_amazon_search():
    route = respx.post(f"{BASE}/marketplace/amazon-search").mock(
        return_value=httpx.Response(200, json={"results": [], "resultsCollected": 0})
    )
    with make_client() as su:
        out = su.amazon_search(
            "wireless headphones",
            marketplace="amazon.de",
            sort="price_asc",
            min_price=50,
            max_price=200,
        )
    assert out == {"results": [], "resultsCollected": 0}
    url = str(route.calls.last.request.url)
    assert "keyword=wireless" in url
    assert "marketplace=amazon.de" in url
    assert "sort=price_asc" in url
    assert "min_price=50" in url
    assert "max_price=200" in url
    assert "page=1" in url


@respx.mock
def test_get_image_returns_bytes():
    respx.post(f"{BASE}/getImage").mock(
        return_value=httpx.Response(200, content=b"\x89PNG")
    )
    with make_client() as su:
        data = su.get_image("https://example.com/x.png")
    assert data == b"\x89PNG"


@respx.mock
def test_get_image_dead_image_raises_target_not_found():
    respx.post(f"{BASE}/getImage").mock(
        return_value=httpx.Response(404, content=b"", headers={"X-Origin-Status": "404"})
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as exc:
            su.get_image("https://example.com/gone.jpg")
    assert exc.value.origin_status == 404


@respx.mock
def test_get_image_page_url_raises_unsupported_content():
    respx.post(f"{BASE}/getImage").mock(
        return_value=httpx.Response(415, text="The URL returned text/html, not an image.")
    )
    with make_client() as su:
        with pytest.raises(UnsupportedContentError):
            su.get_image("https://example.com/product/1")


@respx.mock
def test_skyscanner_flights():
    route = respx.post(f"{BASE}/flights/skyscanner-quotes").mock(
        return_value=httpx.Response(200, json={"itineraries": []})
    )
    with make_client() as su:
        out = su.skyscanner.flights(origin="London", dest="Paris")
    assert out == {"itineraries": []}
    assert "origin=London" in str(route.calls.last.request.url)


@respx.mock
def test_southwest_flights():
    route = respx.post(f"{BASE}/flights/southwest-quotes").mock(
        return_value=httpx.Response(200, json={"trips": []})
    )
    with make_client() as su:
        out = su.southwest.flights(
            origin="DAL",
            dest="HOU",
            depart_date="2026-10-20",
            return_date="2026-10-27",
            fare_type="points",
        )
    assert out == {"trips": []}
    url = str(route.calls.last.request.url)
    assert "origin=DAL" in url
    assert "dest=HOU" in url
    assert "depart_date=2026-10-20" in url
    assert "return_date=2026-10-27" in url
    assert "fare_type=points" in url
    # Defaults are sent through as-is.
    assert "adults=1" in url
    assert "proxy_country=US" in url
    assert "max_attempts=3" in url


@respx.mock
def test_southwest_flights_one_way_omits_return_date():
    route = respx.post(f"{BASE}/flights/southwest-quotes").mock(
        return_value=httpx.Response(200, json={"trips": []})
    )
    with make_client() as su:
        su.southwest.flights(origin="DAL", dest="HOU", depart_date="2026-10-20")
    # return_date is None, so it must not be sent at all.
    assert "return_date" not in str(route.calls.last.request.url)


@respx.mock
async def test_async_southwest_flights():
    route = respx.post(f"{BASE}/flights/southwest-quotes").mock(
        return_value=httpx.Response(200, json={"trips": []})
    )
    async with AsyncClient(api_key="test-key") as su:
        out = await su.southwest.flights(
            origin="DAL", dest="HOU", depart_date="2026-10-20"
        )
    assert out == {"trips": []}
    assert "origin=DAL" in str(route.calls.last.request.url)


@respx.mock
@pytest.mark.parametrize(
    "status,exc",
    [
        (400, InvalidRequestError),
        (401, AuthenticationError),
        (402, PaymentRequiredError),
        (403, BlockedError),
        (404, NotFoundError),
        (408, BrowserTimeoutError),
        (415, UnsupportedContentError),
        (422, ValidationError),
        (429, RateLimitError),
        (503, UpstreamOutageError),
        (418, APIError),
    ],
)
def test_error_mapping(status, exc):
    # max_retries=0 so 429/503 raise immediately instead of retrying.
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(status, text="nope")
    )
    with make_client(max_retries=0) as su:
        with pytest.raises(exc) as info:
            su.get_page_source("https://example.com")
    assert info.value.status_code == status


@respx.mock
@pytest.mark.parametrize("status", [404, 410])
def test_target_not_found_raises_with_the_page(status):
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(
            status,
            text="<html><h1>Not Found</h1></html>",
            headers={
                "X-Origin-Status": str(status),
                "X-Destination-URL": "https://example.com/gone",
            },
        )
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as info:
            su.get_page_source("https://example.com/gone")
    err = info.value
    assert err.status_code == status
    assert err.origin_status == status
    assert err.html == "<html><h1>Not Found</h1></html>"
    assert err.destination_url == "https://example.com/gone"
    assert "billed" in str(err)
    # A NotFoundError, so existing handlers keep catching it...
    assert isinstance(err, NotFoundError)
    # ...and never retried: the target's answer will not change.
    assert route.call_count == 1


@respx.mock
def test_target_not_found_with_cookies_exposes_the_html():
    body = json.dumps({"html": "<html>gone</html>", "cookies": [], "proxy_address": "direct"})
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(404, text=body, headers={"X-Origin-Status": "404"})
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as info:
            su.get_page_with_cookies("https://example.com/gone")
    assert info.value.html == "<html>gone</html>"
    assert info.value.body == body


@respx.mock
def test_target_not_found_with_parsed_data_has_no_html():
    body = json.dumps({"data": {"page_type": "not_found", "data": {}}})
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(404, text=body, headers={"X-Origin-Status": "404"})
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as info:
            su.get_parsed("https://example.com/gone")
    # The body is the parsed-data JSON, not the target's page: html stays None
    # instead of handing back JSON as if it were HTML.
    assert info.value.html is None
    assert info.value.body == body
    assert info.value.origin_status == 404


NO_DATA = json.dumps({
    "error": "no_data_extracted",
    "detail": "The page was rendered, but no structured data could be extracted "
              "from it. Not billed. Call without parsed_data to get the HTML.",
})


# Legacy: the API no longer sends this 422, but its mapping stays in place.
@respx.mock
def test_no_data_extracted_raises_a_typed_error():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, text=NO_DATA)
    )
    with make_client() as su:
        with pytest.raises(NoDataExtractedError) as info:
            su.get_parsed("https://example.com")
    err = info.value
    assert err.status_code == 422
    assert "Not billed" in str(err)
    assert err.detail.startswith("The page was rendered")
    # A ValidationError, so existing handlers keep catching it...
    assert isinstance(err, ValidationError)
    assert not isinstance(err, StepFailedError)
    # ...and never retried: the same page yields the same result.
    assert route.call_count == 1


@respx.mock
def test_no_data_extracted_without_detail_still_says_not_billed():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, text=json.dumps({"error": "no_data_extracted"}))
    )
    with make_client() as su:
        with pytest.raises(NoDataExtractedError) as info:
            su.get_parsed("https://example.com")
    assert "Not billed" in str(info.value)
    assert info.value.detail is None


@respx.mock
@pytest.mark.asyncio
async def test_async_no_data_extracted():
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(422, text=NO_DATA))
    async with AsyncClient(api_key="test-key") as su:
        with pytest.raises(NoDataExtractedError):
            await su.get_parsed("https://example.com")


@respx.mock
def test_api_404_without_origin_status_stays_not_found():
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(404, text="nope"))
    with make_client() as su:
        with pytest.raises(NotFoundError) as info:
            su.get_page_source("https://example.com")
    assert not isinstance(info.value, TargetNotFoundError)


@respx.mock
def test_legacy_200_with_origin_status_returns_the_page():
    # Before the API passed the status through, a dead URL came back as a 200
    # carrying X-Origin-Status. That still returns the page, not an error.
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, text="<html>gone</html>", headers={"X-Origin-Status": "404"})
    )
    with make_client() as su:
        assert su.get_page_source("https://example.com/gone") == "<html>gone</html>"


@respx.mock
@pytest.mark.asyncio
async def test_async_target_not_found():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(410, text="", headers={"X-Origin-Status": "410"})
    )
    async with AsyncClient(api_key="test-key") as su:
        with pytest.raises(TargetNotFoundError) as info:
            await su.get_page_source("https://example.com/gone")
    assert info.value.origin_status == 410
    assert info.value.html == ""


@respx.mock
@pytest.mark.parametrize(
    "body,exc",
    [
        ("Quota exceeded\n", QuotaExceededError),
        ("Credit limit exceeded\n", CreditLimitExceededError),
        ("User set budget exceeded\n", BudgetExceededError),
        ("Payment failed - update payment method\n", PaymentFailedError),
        ("something new we do not know yet", PaymentRequiredError),
    ],
)
def test_billing_error_subclass_from_body(body, exc):
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(402, text=body))
    with make_client(max_retries=0) as su:
        with pytest.raises(exc) as info:
            su.get_page_source("https://example.com")
    assert info.value.status_code == 402
    assert isinstance(info.value, PaymentRequiredError)
    assert info.value.body == body


@respx.mock
@pytest.mark.parametrize(
    "body,exc",
    [
        ("No valid subscription\n", NoSubscriptionError),
        ("Unauthorized\n", AuthenticationError),
    ],
)
def test_auth_error_subclass_from_body(body, exc):
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(401, text=body))
    with make_client(max_retries=0) as su:
        with pytest.raises(exc) as info:
            su.get_page_source("https://example.com")
    assert isinstance(info.value, AuthenticationError)
    assert info.value.status_code == 401


@respx.mock
@pytest.mark.parametrize("status", [401, 402])
def test_auth_and_billing_errors_are_not_retried(status):
    # These clear when the key or billing state changes, never on a retry.
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(status, text="Quota exceeded")
    )
    with make_client(max_retries=3) as su:
        with pytest.raises(ScrapeUnblockerError):
            su.get_page_source("https://example.com")
    assert route.call_count == 1


@respx.mock
def test_retries_then_succeeds():
    route = respx.post(f"{BASE}/getPageSource").mock(
        side_effect=[
            httpx.Response(503, text="outage"),
            httpx.Response(200, text="recovered"),
        ]
    )
    with make_client(max_retries=2) as su:
        html = su.get_page_source("https://example.com")
    assert html == "recovered"
    assert route.call_count == 2


@respx.mock
async def test_async_get_page_source():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, text="<html>async</html>")
    )
    async with AsyncClient(api_key="test-key") as su:
        html = await su.get_page_source("https://example.com")
    assert html == "<html>async</html>"


@respx.mock
async def test_async_error_mapping():
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(403, text="blocked"))
    async with AsyncClient(api_key="test-key", max_retries=0) as su:
        with pytest.raises(BlockedError):
            await su.get_page_source("https://example.com")


@respx.mock
async def test_async_meta_ad_library():
    route = respx.post(f"{BASE}/ads/meta-ad-library").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    async with AsyncClient(api_key="test-key") as su:
        out = await su.meta_ad_library("Nike", country="US")
    assert out == {"results": []}
    url = str(route.calls.last.request.url)
    assert "advertiser=Nike" in url
    assert "country=US" in url


@respx.mock
def test_tiktok_profile():
    route = respx.post(f"{BASE}/social/tiktok-profile").mock(
        return_value=httpx.Response(200, json={"username": "nasa", "videos": [], "videosCollected": 0})
    )
    with make_client() as su:
        out = su.tiktok_profile("nasa", max_videos=5, video_details=False)
    assert out["username"] == "nasa"
    url = str(route.calls.last.request.url)
    assert "username=nasa" in url
    assert "max_videos=5" in url
    assert "video_details=false" in url


@respx.mock
def test_tiktok_video_and_hashtag():
    v = respx.post(f"{BASE}/social/tiktok-video").mock(
        return_value=httpx.Response(200, json={"id": "7665075736742530317", "stats": {"plays": 1}})
    )
    h = respx.post(f"{BASE}/social/tiktok-hashtag").mock(
        return_value=httpx.Response(200, json={"hashtag": "nasa", "stats": {"views": 1}, "videos": []})
    )
    with make_client() as su:
        video = su.tiktok_video("7665075736742530317", include_transcript=True, transcript_language="eng")
        tag = su.tiktok_hashtag("#nasa", max_videos=0)
    assert video["id"] == "7665075736742530317" and tag["hashtag"] == "nasa"
    vurl = str(v.calls.last.request.url)
    assert "url=7665075736742530317" in vurl and "include_transcript=true" in vurl and "transcript_language=eng" in vurl
    hurl = str(h.calls.last.request.url)
    assert "hashtag=%23nasa" in hurl and "max_videos=0" in hurl
    # Defaults are not sent.
    assert "video_details=" not in hurl


@respx.mock
def test_tiktok_search_and_comments():
    s = respx.post(f"{BASE}/social/tiktok-search").mock(return_value=httpx.Response(200, json={"query": "space", "results": []}))
    c = respx.post(f"{BASE}/social/tiktok-comments").mock(return_value=httpx.Response(200, json={"videoId": "1", "comments": []}))
    with make_client() as su:
        assert su.tiktok_search("space", max_results=30, proxy_country="US")["query"] == "space"
        assert su.tiktok_comments("7665075736742530317", max_comments=100)["videoId"] == "1"
    assert "query=space" in str(s.calls.last.request.url) and "max_results=30" in str(s.calls.last.request.url)
    assert "max_comments=100" in str(c.calls.last.request.url)


@respx.mock
async def test_temu_methods_kept_for_compatibility():
    s = respx.post(f"{BASE}/goods/temu-search").mock(return_value=httpx.Response(200, json={"urls": []}))
    p = respx.post(f"{BASE}/goods/temu-product").mock(return_value=httpx.Response(200, json={"name": "Toy"}))
    product_url = "https://www.temu.com/xyz-g-601099512345678.html"
    with make_client() as su:
        assert su.temu_search("kids toys", limit=10, sort="best_selling") == {"urls": []}
        assert su.temu_product(product_url) == {"name": "Toy"}
    assert parse_qs(urlparse(str(s.calls.last.request.url)).query) == {
        "keyword": ["kids toys"],
        "limit": ["10"],
        "sort": ["best_selling"],
    }
    assert parse_qs(urlparse(str(p.calls.last.request.url)).query) == {"url": [product_url]}
    async with AsyncClient(api_key="test-key") as su:
        assert await su.temu_search("phone case") == {"urls": []}
        assert await su.temu_product(product_url) == {"name": "Toy"}
    assert parse_qs(urlparse(str(s.calls.last.request.url)).query) == {"keyword": ["phone case"]}


CAPTURED = {
    "html": "<html>results</html>",
    "xhr": [
        {"url": "https://api.example.com/v2/items?page=1", "method": "GET",
         "status": 200, "content_type": "application/json", "body": "{\"items\": [1, 2]}"},
        {"url": "https://api.example.com/v2/items?page=2", "method": "GET",
         "status": 403, "content_type": None, "body": None, "body_omitted": "binary"},
    ],
    "xhr_truncated": False,
    "proxy": "us",
}


@respx.mock
def test_get_page_with_xhr_returns_the_captured_calls():
    from scrapeunblocker import CapturedPage, XhrCall

    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=CAPTURED)
    )
    steps = [{"action": "click", "selector": "#more"}]
    with make_client() as su:
        page = su.get_page_with_xhr(
            "https://example.com/search", "/v2/items", steps=steps, proxy_country="us"
        )
    assert isinstance(page, CapturedPage)
    assert page.html == "<html>results</html>"
    assert page.proxy == "us" and page.xhr_truncated is False
    first, second = page.xhr
    assert isinstance(first, XhrCall)
    assert first.status == 200 and first.json() == {"items": [1, 2]}
    assert second.body is None and second.body_omitted == "binary"
    with pytest.raises(ValueError):
        second.json()
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query["capture_xhr"] == ["/v2/items"]
    assert json.loads(query["steps"][0]) == steps
    assert "get_cookies" not in query


@respx.mock
def test_step_failure_with_capture_carries_the_calls():
    body = dict(error="step_failed", step_index=0, action="click", reason="gone",
                html="<html/>", xhr=CAPTURED["xhr"][:1])
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, text=json.dumps(body))
    )
    with make_client(max_retries=0) as su:
        with pytest.raises(StepFailedError) as info:
            su.get_page_with_xhr("https://example.com", "/v2/items",
                                 steps=[{"action": "click", "selector": "#x"}])
    assert [c.url for c in info.value.xhr] == [CAPTURED["xhr"][0]["url"]]


@respx.mock
def test_step_failure_without_capture_has_no_calls():
    body = dict(error="step_failed", step_index=0, action="click", reason="gone")
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, text=json.dumps(body))
    )
    with make_client(max_retries=0) as su:
        with pytest.raises(StepFailedError) as info:
            su.get_page_source("https://example.com", steps=[{"action": "click", "selector": "#x"}])
    assert info.value.xhr is None


@respx.mock
async def test_async_get_page_with_xhr():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=CAPTURED)
    )
    async with AsyncClient(api_key="test-key") as su:
        page = await su.get_page_with_xhr("https://example.com", "/v2/items")
    assert len(page.xhr) == 2 and page.xhr[0].json() == {"items": [1, 2]}
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query == {"url": ["https://example.com"], "capture_xhr": ["/v2/items"]}


WITH_HEADERS = {
    "html": "<!DOCTYPE html><html>hi</html>",
    "status_code": 200,
    "final_url": "https://www.example.com/",
    "headers": {
        "content-type": "text/html",
        "set-cookie": ["a=1; Path=/", "b=2"],
        "vary": "Accept, Cookie",
    },
    "request_headers": {"user-agent": "Mozilla/5.0", "accept": "text/html"},
    "proxy": "us",
}


@respx.mock
def test_get_page_with_headers_returns_status_url_and_headers():
    from scrapeunblocker import PageHeaders

    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=WITH_HEADERS)
    )
    with make_client() as su:
        page = su.get_page_with_headers("https://example.com")
    assert isinstance(page, PageHeaders)
    assert page.html == "<!DOCTYPE html><html>hi</html>"
    assert page.status_code == 200
    assert page.final_url == "https://www.example.com/"
    assert page.headers["content-type"] == "text/html"
    assert page.headers["set-cookie"] == ["a=1; Path=/", "b=2"]
    assert page.headers["vary"] == "Accept, Cookie"
    assert page.request_headers == {"user-agent": "Mozilla/5.0", "accept": "text/html"}
    assert page.proxy == "us"
    assert page.cookies is None
    assert page.raw == WITH_HEADERS
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query == {"url": ["https://example.com"], "get_headers": ["true"]}


@respx.mock
def test_get_page_with_headers_sends_cookies_and_render_options():
    payload = dict(WITH_HEADERS, cookies=[{"name": "a", "value": "1"}])
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=payload)
    )
    with make_client() as su:
        page = su.get_page_with_headers(
            "https://example.com", get_cookies=True, proxy_country="US", time_sleep=2
        )
    assert page.cookies == [{"name": "a", "value": "1"}]
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query["get_headers"] == ["true"]
    assert query["get_cookies"] == ["true"]
    assert query["proxy_country"] == ["US"]
    assert query["time_sleep"] == ["2"]


@respx.mock
def test_get_page_with_headers_when_nothing_was_observed():
    payload = {
        "html": "<html>hi</html>",
        "status_code": None,
        "final_url": None,
        "headers": None,
        "request_headers": None,
        "proxy": None,
    }
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(200, json=payload))
    with make_client() as su:
        page = su.get_page_with_headers("https://example.com")
    assert page.html == "<html>hi</html>"
    assert page.status_code is None and page.final_url is None
    assert page.headers is None and page.request_headers is None
    assert page.proxy is None


@respx.mock
def test_get_page_with_headers_returns_a_target_error_page():
    # A target's own 5xx page is a delivered page: HTTP 200 from the API,
    # the target's status inside the JSON.
    payload = dict(WITH_HEADERS, status_code=503)
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(200, json=payload))
    with make_client() as su:
        page = su.get_page_with_headers("https://example.com")
    assert page.status_code == 503


@respx.mock
def test_target_not_found_with_headers_exposes_the_html():
    body = json.dumps(dict(WITH_HEADERS, status_code=404, html="<html>gone</html>"))
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(404, text=body, headers={"X-Origin-Status": "404"})
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as info:
            su.get_page_with_headers("https://example.com/gone")
    assert info.value.html == "<html>gone</html>"
    assert info.value.body == body
    assert json.loads(info.value.body)["headers"]["set-cookie"] == ["a=1; Path=/", "b=2"]


@respx.mock
async def test_async_get_page_with_headers():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, json=WITH_HEADERS)
    )
    async with AsyncClient(api_key="test-key") as su:
        page = await su.get_page_with_headers("https://example.com", get_cookies=True)
    assert page.status_code == 200
    assert page.headers["set-cookie"] == ["a=1; Path=/", "b=2"]
    query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query == {
        "url": ["https://example.com"],
        "get_headers": ["true"],
        "get_cookies": ["true"],
    }


# -- sticky sessions (session=...) ---------------------------------------------

# (method, positional args, mocked response body); each one calls /getPageSource.
SESSION_METHODS = [
    ("get_page_source", ("https://example.com",), None),
    ("get_markdown", ("https://example.com",), None),
    ("get_parsed", ("https://example.com",), {"data": {"page_type": "product", "data": {}}}),
    ("get_page_with_cookies", ("https://example.com",), {"html": "<html>hi</html>"}),
    ("get_page_with_headers", ("https://example.com",), WITH_HEADERS),
    ("get_page_with_xhr", ("https://example.com", "/api/"), {"html": "<html>hi</html>"}),
]

# The methods that return a result object, and so can carry session_changed.
RESULT_METHODS = [m for m in SESSION_METHODS if m[2] is not None]


def _session_response(body, headers=None):
    if body is None:
        return httpx.Response(200, text="<html>hi</html>", headers=headers)
    return httpx.Response(200, json=body, headers=headers)


@pytest.mark.parametrize("name,args,body", SESSION_METHODS)
@respx.mock
def test_session_is_sent_only_when_given(name, args, body):
    route = respx.post(f"{BASE}/getPageSource").mock(return_value=_session_response(body))
    with make_client() as su:
        getattr(su, name)(*args)
        assert "session" not in parse_qs(urlparse(str(route.calls.last.request.url)).query)
        getattr(su, name)(*args, session="cart_1.a-b")
        query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query["session"] == ["cart_1.a-b"]
    assert query["url"] == ["https://example.com"]


@pytest.mark.parametrize("name,args,body", SESSION_METHODS)
@respx.mock
async def test_async_session_is_sent_only_when_given(name, args, body):
    route = respx.post(f"{BASE}/getPageSource").mock(return_value=_session_response(body))
    async with AsyncClient(api_key="test-key") as su:
        await getattr(su, name)(*args)
        assert "session" not in parse_qs(urlparse(str(route.calls.last.request.url)).query)
        await getattr(su, name)(*args, session="s1")
        query = parse_qs(urlparse(str(route.calls.last.request.url)).query)
    assert query["session"] == ["s1"]


@pytest.mark.parametrize("name,args,body", RESULT_METHODS)
@pytest.mark.parametrize(
    "headers,expected",
    [
        ({"X-Session-Changed": "true"}, True),
        ({"X-Session-Changed": "false"}, False),
        (None, False),
    ],
)
@respx.mock
def test_session_changed_reflects_the_header(name, args, body, headers, expected):
    respx.post(f"{BASE}/getPageSource").mock(return_value=_session_response(body, headers))
    with make_client() as su:
        result = getattr(su, name)(*args, session="s1")
    assert result.session_changed is expected


@pytest.mark.parametrize("name,args,body", RESULT_METHODS)
@respx.mock
async def test_async_session_changed_reflects_the_header(name, args, body):
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=_session_response(body, {"X-Session-Changed": "true"})
    )
    async with AsyncClient(api_key="test-key") as su:
        result = await getattr(su, name)(*args, session="s1")
    assert result.session_changed is True


@respx.mock
def test_invalid_session_id_raises_validation_error():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, json={"detail": [{"loc": ["query", "session"]}]})
    )
    with make_client() as su:
        with pytest.raises(ValidationError):
            su.get_page_source("https://example.com", session="no spaces")


# -- screenshot ----------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16


def _image(content=PNG, content_type="image/png", status=200, **headers):
    base = {"Content-Type": content_type, "X-Screenshot-Width": "1280",
            "X-Screenshot-Height": "720"}
    base.update(headers)
    return httpx.Response(status, content=content, headers=base)


def _query(route):
    return parse_qs(urlparse(str(route.calls.last.request.url)).query)


@respx.mock
def test_screenshot_returns_the_png():
    from scrapeunblocker import Screenshot

    route = respx.post(f"{BASE}/getPageSource").mock(return_value=_image())
    with make_client() as su:
        shot = su.screenshot("https://example.com")
    assert isinstance(shot, Screenshot)
    assert shot.content == PNG
    assert shot.content_type == "image/png" and shot.format == "png"
    assert shot.width == 1280 and shot.height == 720
    assert shot.clipped is False
    assert shot.origin_status is None
    assert shot.session_changed is False
    # Only the parameters that differ from the API's defaults are sent.
    assert _query(route) == {"url": ["https://example.com"], "screenshot": ["true"]}


@respx.mock
@pytest.mark.parametrize("fmt", ["jpeg", "jpg", "JPEG"])
def test_screenshot_full_page_jpeg_clipped(fmt):
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=_image(JPEG, "image/jpeg", **{
            "X-Screenshot-Height": "16000", "X-Screenshot-Clipped": "true"})
    )
    with make_client() as su:
        shot = su.screenshot("https://example.com", full_page=True, format=fmt)
    assert shot.content == JPEG and shot.format == "jpeg"
    assert shot.height == 16000 and shot.clipped is True
    query = _query(route)
    assert query["screenshot_full_page"] == ["true"]
    assert query["screenshot_format"] == ["jpeg"]


@respx.mock
def test_screenshot_reports_a_png_that_came_back_as_jpeg():
    # A PNG over 10 MB is sent as a JPEG; format follows the Content-Type.
    respx.post(f"{BASE}/getPageSource").mock(return_value=_image(JPEG, "image/jpeg"))
    with make_client() as su:
        shot = su.screenshot("https://example.com", full_page=True)
    assert shot.format == "jpeg"


@respx.mock
def test_screenshot_sends_steps_session_and_country():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=_image(**{"X-Session-Changed": "true"})
    )
    steps = [{"action": "click", "selector": "#accept"}, {"action": "wait", "value": 500}]
    with make_client() as su:
        shot = su.screenshot("https://example.com", steps=steps, session="s1",
                             proxy_country="DE")
    assert shot.session_changed is True
    query = _query(route)
    assert json.loads(query["steps"][0]) == steps
    assert query["session"] == ["s1"]
    assert query["proxy_country"] == ["DE"]
    assert "screenshot_format" not in query and "screenshot_full_page" not in query


@respx.mock
def test_screenshot_without_size_headers():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"})
    )
    with make_client() as su:
        shot = su.screenshot("https://example.com")
    assert shot.width is None and shot.height is None


def test_screenshot_rejects_an_unknown_format():
    with make_client() as su:
        with pytest.raises(ValueError):
            su.screenshot("https://example.com", format="gif")


@respx.mock
def test_screenshot_save_writes_the_bytes(tmp_path):
    respx.post(f"{BASE}/getPageSource").mock(return_value=_image())
    with make_client() as su:
        shot = su.screenshot("https://example.com")
    target = tmp_path / "page.png"
    shot.save(target)
    assert target.read_bytes() == PNG


@respx.mock
@pytest.mark.parametrize("status", [404, 410])
def test_screenshot_of_a_missing_page_raises_with_the_image(status):
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=_image(status=status, **{
            "X-Origin-Status": str(status),
            "X-Destination-URL": "https://example.com/gone"})
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as info:
            su.screenshot("https://example.com/gone")
    err = info.value
    assert err.origin_status == status
    assert err.html is None and err.body is None
    assert err.destination_url == "https://example.com/gone"
    assert err.screenshot.content == PNG
    assert err.screenshot.origin_status == status
    assert err.screenshot.width == 1280
    assert route.call_count == 1


@respx.mock
def test_screenshot_legacy_200_with_origin_status():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=_image(**{"X-Origin-Status": "404"})
    )
    with make_client() as su:
        shot = su.screenshot("https://example.com/gone")
    assert shot.origin_status == 404 and shot.content == PNG


@respx.mock
def test_screenshot_502_is_an_error_not_an_image(monkeypatch):
    monkeypatch.setattr(Client, "_sleep", staticmethod(lambda attempt: None))
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(502, text="Screenshot failed: the page loaded but "
                                    "could not be captured. Not billed.",
                                    headers={"Content-Type": "text/plain"})
    )
    with make_client() as su:
        with pytest.raises(ServerError) as info:
            su.screenshot("https://example.com")
    assert info.value.status_code == 502
    assert "could not be captured" in info.value.body
    # A 502 is transient: retried like any other call before it surfaces.
    assert route.call_count == 3


@respx.mock
def test_screenshot_422_raises_validation_error():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, json={
            "detail": "screenshot=true cannot be combined with parsed_data"})
    )
    with make_client() as su:
        with pytest.raises(ValidationError) as info:
            su.screenshot("https://example.com")
    assert not isinstance(info.value, StepFailedError)
    assert "cannot be combined" in info.value.body


@respx.mock
def test_screenshot_step_failure_raises_step_failed():
    body = dict(error="step_failed", step_index=0, action="click", reason="not found",
                selector="#accept", html="<html/>")
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(422, text=json.dumps(body))
    )
    with make_client() as su:
        with pytest.raises(StepFailedError) as info:
            su.screenshot("https://example.com", steps=[{"action": "click", "selector": "#accept"}])
    assert info.value.selector == "#accept"


@respx.mock
def test_screenshot_403_raises_blocked():
    respx.post(f"{BASE}/getPageSource").mock(return_value=httpx.Response(403, text="Blocked"))
    with make_client() as su:
        with pytest.raises(BlockedError):
            su.screenshot("https://example.com")


@respx.mock
def test_screenshot_that_is_not_an_image_raises():
    # A host that does not know screenshot=true answers with the page's HTML.
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=httpx.Response(200, text="<html>hi</html>",
                                    headers={"Content-Type": "text/html"})
    )
    with make_client() as su:
        with pytest.raises(APIError) as info:
            su.screenshot("https://example.com")
    assert "text/html" in str(info.value)


@respx.mock
def test_get_page_source_404_image_body_is_not_a_screenshot():
    # Only a screenshot call turns an image 404 into a .screenshot.
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=_image(status=404, **{"X-Origin-Status": "404"})
    )
    with make_client() as su:
        with pytest.raises(TargetNotFoundError) as info:
            su.get_page_source("https://example.com/gone")
    assert info.value.screenshot is None


@respx.mock
async def test_async_screenshot():
    route = respx.post(f"{BASE}/getPageSource").mock(
        return_value=_image(JPEG, "image/jpeg", **{"X-Screenshot-Clipped": "true"})
    )
    async with AsyncClient(api_key="test-key") as su:
        shot = await su.screenshot("https://example.com", full_page=True, format="jpeg",
                                   session="s1")
    assert shot.content == JPEG and shot.format == "jpeg" and shot.clipped is True
    assert _query(route) == {
        "url": ["https://example.com"],
        "screenshot": ["true"],
        "screenshot_full_page": ["true"],
        "screenshot_format": ["jpeg"],
        "session": ["s1"],
    }


@respx.mock
async def test_async_screenshot_of_a_missing_page():
    respx.post(f"{BASE}/getPageSource").mock(
        return_value=_image(status=404, **{"X-Origin-Status": "404"})
    )
    async with AsyncClient(api_key="test-key") as su:
        with pytest.raises(TargetNotFoundError) as info:
            await su.screenshot("https://example.com/gone")
    assert info.value.screenshot.content == PNG

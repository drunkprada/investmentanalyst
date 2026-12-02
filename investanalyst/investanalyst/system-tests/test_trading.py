import json
import os
import re
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from uuid import uuid4

import pytest
from playwright.sync_api import Page, expect

PROJECT = Path(__file__).resolve().parent.parent
JAR = PROJECT / "target" / "investanalyst-0.0.1-SNAPSHOT.jar"


@pytest.fixture(scope="session")
def market_provider():
    # Fixed provider responses make the system tests independent of live prices.
    prices = {"AAPL": "100.00", "MSFT": "100.00"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            request = urlsplit(self.path)
            symbol = parse_qs(request.query).get("symbol", [""])[0]
            if self.headers.get("Authorization") != "apikey test-only":
                status, body = 401, {"message": "Unauthorized"}
            elif request.path == "/price" and symbol in prices:
                status, body = 200, {"price": prices[symbol]}
            else:
                status, body = 503, {"message": "Provider unavailable"}

            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", prices
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(scope="session")
def app_url(market_provider, tmp_path_factory):
    if not JAR.is_file():
        pytest.fail("Build the application first: ./mvnw -DskipTests package")

    provider_url, _ = market_provider
    # Do not use the development database or real provider credentials.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    url = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "SPRING_PROFILES_ACTIVE": "",
        "SPRING_DATASOURCE_URL": "jdbc:postgresql://127.0.0.1:5432/investanalyst_test",
        "SPRING_JPA_HIBERNATE_DDL_AUTO": "update",
        "SERVER_ADDRESS": "127.0.0.1",
        "SERVER_PORT": str(port),
        "API_KEY": "test-only",
        "MARKET_DATA_API_KEY": "test-only",
        "MARKET_DATA_BASE_URL": provider_url,
    }

    log_path = tmp_path_factory.mktemp("backend") / "spring-boot.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(
            ["java", "-jar", str(JAR)], cwd=PROJECT, env=env,
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                try:
                    with urlopen(url + "/portfolio", timeout=2) as response:
                        if response.status == 200:
                            break
                except OSError:
                    pass
                time.sleep(0.5)
            else:
                pytest.fail(f"Backend startup timed out; see {log_path}")

            if process.poll() is not None:
                pytest.fail(f"Backend stopped; see {log_path}")
            yield url
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


@pytest.fixture(autouse=True)
def reset_quotes(market_provider):
    _, prices = market_provider
    prices.update({"AAPL": "100.00", "MSFT": "100.00"})
    yield prices


def create_portfolio(page: Page, app_url):
    page.goto(app_url)
    expect(page.locator("#portfolioSelect option").first).not_to_have_text("Loading…")
    name = f"System Test {uuid4().hex[:8]}"
    page.locator("#portfolioName").fill(name)
    page.locator("#initialCash").fill("1000")
    page.get_by_role("button", name="Create portfolio").click()
    expect(page.locator("#notice")).to_have_text("Portfolio created.")
    expect(page.locator("#selectedName")).to_have_text(name)
    expect(page.locator("#availableCash")).to_have_text("$1,000.00")
    expect(page.locator("#holdingCount")).to_have_text("0")
    expect(page.locator("#price")).to_have_count(0)
    return name, page.locator("#portfolioSelect").input_value()


def trade(page: Page, action, ticker, quantity, status=204):
    page.locator("#tradeType").select_option(action)
    page.locator("#ticker").fill(ticker)
    page.locator("#quantity").fill(str(quantity))

    with page.expect_response(
        lambda response: response.request.method == "POST"
        and urlsplit(response.url).path.endswith("/" + action)
    ) as result:
        page.locator("#tradeSubmit").click()

    assert result.value.status == status
    if status == 204:
        expect(page.locator("#notice")).to_have_text(f"Simulated {action} completed.")
    else:
        expect(page.locator("#notice")).to_have_class(re.compile(r"\berror\b"))
        expect(page.locator("#notice")).not_to_have_text("")

    expect(page.locator("#tradeSubmit")).to_be_enabled()


def assert_holding(page: Page, quantity, average="$100.00"):
    expect(page.locator("#holdingCount")).to_have_text("1")
    cells = page.locator("#holdingsBody tr").first.locator("td")
    expect(cells).to_have_text(["AAPL", str(quantity), average])


def assert_trade(page: Page, action, quantity, price):
    cells = page.locator("#tradesBody tr").first.locator("td")
    expect(cells.nth(0)).to_have_text(action)
    expect(cells.nth(1)).to_have_text("AAPL")
    expect(cells.nth(2)).to_have_text(str(quantity))
    expect(cells.nth(3)).to_have_text(price)


def reload_portfolio(page: Page, name, portfolio_id):
    page.reload()
    expect(page.locator(f'#portfolioSelect option[value="{portfolio_id}"]')).to_be_attached()
    page.locator("#portfolioSelect").select_option(portfolio_id)
    expect(page.locator("#selectedName")).to_have_text(name)


def test_successful_trading_and_persistence(page: Page, app_url, reset_quotes):
    name, portfolio_id = create_portfolio(page, app_url)
    trade(page, "buy", "AAPL", 2)
    expect(page.locator("#availableCash")).to_have_text("$800.00")
    assert_holding(page, 2)
    assert_trade(page, "BUY", 2, "$100.00")
    expect(page.locator("#tradesBody tr")).to_have_count(1)

    reset_quotes["AAPL"] = "120.00"
    trade(page, "sell", "AAPL", 1)
    expect(page.locator("#availableCash")).to_have_text("$920.00")
    assert_holding(page, 1)
    assert_trade(page, "SELL", 1, "$120.00")

    reload_portfolio(page, name, portfolio_id)
    expect(page.locator("#availableCash")).to_have_text("$920.00")
    assert_holding(page, 1)
    expect(page.locator("#tradesBody tr")).to_have_count(2)

    trade(page, "sell", "AAPL", 1)
    expect(page.locator("#availableCash")).to_have_text("$1,040.00")
    expect(page.locator("#holdingCount")).to_have_text("0")
    expect(page.locator("#holdingsBody")).to_contain_text("No holdings yet.")
    expect(page.locator("#tradesBody tr")).to_have_count(3)


def test_rejected_trades_preserve_portfolio(page: Page, app_url):
    name, portfolio_id = create_portfolio(page, app_url)
    trade(page, "buy", "AAPL", 2)

    trade(page, "buy", "MSFT", 9, status=409)
    expect(page.locator("#availableCash")).to_have_text("$800.00")
    assert_holding(page, 2)
    expect(page.locator("#tradesBody tr")).to_have_count(1)

    trade(page, "sell", "AAPL", 3, status=409)
    expect(page.locator("#availableCash")).to_have_text("$800.00")
    assert_holding(page, 2)
    expect(page.locator("#tradesBody tr")).to_have_count(1)

    reload_portfolio(page, name, portfolio_id)
    expect(page.locator("#availableCash")).to_have_text("$800.00")
    assert_holding(page, 2)
    assert_trade(page, "BUY", 2, "$100.00")
    expect(page.locator("#tradesBody tr")).to_have_count(1)


def test_provider_failure_preserves_portfolio(page: Page, app_url):
    name, portfolio_id = create_portfolio(page, app_url)
    trade(page, "buy", "AAPL", 2)
    trade(page, "buy", "FAIL", 1, status=502)
    expect(page.locator("#availableCash")).to_have_text("$800.00")
    assert_holding(page, 2)
    expect(page.locator("#tradesBody tr")).to_have_count(1)

    reload_portfolio(page, name, portfolio_id)
    expect(page.locator("#availableCash")).to_have_text("$800.00")
    assert_holding(page, 2)
    expect(page.locator("#tradesBody tr")).to_have_count(1)

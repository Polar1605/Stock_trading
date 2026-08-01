"""
Handles starting the IBKR Client Portal Gateway, logging in via Selenium,
and shutting it down cleanly. No 2FA — username/password only.
"""

import os
import subprocess
import time
import logging
from pathlib import Path
import requests
import urllib3
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.action_chains import ActionChains
from webdriver_manager.chrome import ChromeDriverManager
from dotenv import load_dotenv

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
load_dotenv()

GATEWAY_DIR  = r"C:\Users\Alfred\Downloads\clientportal.gw (1)"
GATEWAY_BAT  = r"bin\run.bat"
GATEWAY_CONF = r"root\conf.yaml"
BASE_URL     = "https://localhost:5000"
AUTH_URL     = f"{BASE_URL}/v1/api/iserver/auth/status"

_gateway_proc: subprocess.Popen | None = None
log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Gateway lifecycle
# ---------------------------------------------------------------------------

def kill_existing_gateway():
    """Kill any java.exe left over from a previous gateway run."""
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq java.exe"],
        capture_output=True, text=True
    )
    if "java.exe" in result.stdout:
        log.info("Killing leftover java.exe process from previous session")
        subprocess.run(["taskkill", "/F", "/IM", "java.exe"], capture_output=True)
        time.sleep(2)


def start_gateway() -> subprocess.Popen:
    global _gateway_proc
    kill_existing_gateway()
    log.info("Starting IBKR Client Portal Gateway...")
    _gateway_proc = subprocess.Popen(
        ["cmd", "/c", GATEWAY_BAT, GATEWAY_CONF],
        cwd=GATEWAY_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    log.info(f"Gateway started (PID {_gateway_proc.pid})")
    _wait_for_gateway_ready(timeout=90)
    return _gateway_proc


def _wait_for_gateway_ready(timeout: int = 90):
    log.info("Waiting for gateway HTTP server to come up...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(AUTH_URL, verify=False, timeout=5)
            # 200 = up but not yet authed; 401 = same — either means the server is listening
            if r.status_code in (200, 401):
                log.info("Gateway is responding")
                return
        except requests.exceptions.ConnectionError:
            pass
        time.sleep(3)
    raise TimeoutError(f"Gateway did not respond within {timeout}s")


def shutdown_gateway():
    global _gateway_proc
    if _gateway_proc and _gateway_proc.poll() is None:
        log.info("Shutting down gateway...")
        # The gateway runs as a grandchild (cmd -> run.bat -> java.exe -> java.exe),
        # so terminating just the top-level cmd process leaves java.exe orphaned.
        # taskkill /T kills the whole process tree rooted at that PID.
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(_gateway_proc.pid)],
            capture_output=True,
        )
        try:
            _gateway_proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
        log.info("Gateway stopped")
    _gateway_proc = None


# ---------------------------------------------------------------------------
# Selenium login
# ---------------------------------------------------------------------------

def login_ibkr():
    username = os.environ.get("IBKR_USERNAME")
    password = os.environ.get("IBKR_PASSWORD")
    paper = os.environ.get("IBKR_PAPER", "false").lower() == "true"
    if not username or not password:
        raise EnvironmentError("IBKR_USERNAME / IBKR_PASSWORD not set in .env")

    log.info("Launching headless Chrome to log into IBKR gateway (paper=%s)...", paper)
    driver = _build_driver()
    try:
        _do_login(driver, username, password, paper=paper)
        _wait_for_auth(timeout=45)
        log.info("IBKR authentication confirmed")
    finally:
        driver.quit()


def _build_driver() -> webdriver.Chrome:
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--log-level=3")
    opts.add_argument("--ignore-certificate-errors")
    opts.add_argument("--ignore-ssl-errors=yes")
    opts.add_argument("--allow-insecure-localhost")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1280,800")
    return webdriver.Chrome(
        service=Service(ChromeDriverManager().install()),
        options=opts,
    )


def _do_login(driver: webdriver.Chrome, username: str, password: str, paper: bool = False):
    # Navigate to root; the gateway redirects to the login form
    driver.get(BASE_URL)
    driver.save_screenshot(str(Path(__file__).parent / "logs" / "selenium_login.png"))
    log.info(f"Screenshot saved — current URL: {driver.current_url}")
    wait = WebDriverWait(driver, 30)

    # Switch to paper mode before filling credentials (toggle is above the form)
    if paper:
        _enable_paper_toggle(driver, wait)

    # Locate username field
    user_field = _find_element(wait, [
        (By.CSS_SELECTOR, "input[placeholder='Username']"),
        (By.ID, "xyz-field-username"),
        (By.NAME, "user_name"),
    ])
    user_field.clear()
    user_field.send_keys(username)
    log.info("Entered username")

    # Locate password field
    pass_field = _find_element(wait, [
        (By.CSS_SELECTOR, "input[placeholder='Password']"),
        (By.ID, "xyz-field-password"),
        (By.NAME, "password"),
        (By.CSS_SELECTOR, "input[type='password']"),
    ])
    pass_field.clear()
    pass_field.send_keys(password)
    log.info("Entered password")

    # Submit — try a submit button first, fall back to form submit
    try:
        btn = _find_element(wait, [
            (By.XPATH, "//button[normalize-space()='Login']"),
            (By.CSS_SELECTOR, "button[type='submit'], input[type='submit']"),
        ])
        btn.click()
    except Exception:
        pass_field.submit()
    log.info("Login form submitted")
    time.sleep(3)
    driver.save_screenshot(str(Path(__file__).parent / "logs" / "selenium_post_login.png"))
    log.info(f"Post-login screenshot saved — current URL: {driver.current_url}")


def _enable_paper_toggle(driver: webdriver.Chrome, wait: WebDriverWait):
    """Switch the Live/Paper toggle to Paper on the IBKR gateway login form."""
    driver.save_screenshot(str(Path(__file__).parent / "logs" / "selenium_before_toggle.png"))
    log.info("Attempting to click Paper trading toggle...")

    # Try clicking the "Paper" text label or the toggle input directly
    locators = [
        (By.ID, "toggle1"),
    ]
    for by, value in locators:
        try:
            el = WebDriverWait(driver, 8).until(EC.presence_of_element_located((by, value)))
            driver.execute_script("arguments[0].scrollIntoView(true);", el)
            time.sleep(0.2)
            driver.execute_script("arguments[0].click();", el)
            log.info("Paper trading toggle clicked via '%s'", value)
            time.sleep(0.5)
            driver.save_screenshot(str(Path(__file__).parent / "logs" / "selenium_after_toggle.png"))
            return
        except Exception as e:
            log.debug("Locator '%s' failed: %s", value, e)
            continue

    log.warning("Paper trading toggle not found — proceeding without it")
    driver.save_screenshot(str(Path(__file__).parent / "logs" / "selenium_toggle_failed.png"))


def _find_element(wait: WebDriverWait, locators: list):
    """Try multiple (By, value) locators in order; return the first that appears."""
    last_exc = None
    for by, value in locators:
        try:
            return wait.until(EC.presence_of_element_located((by, value)))
        except Exception as e:
            last_exc = e
    raise RuntimeError(f"Could not locate login field. Last error: {last_exc}")


def _wait_for_auth(timeout: int = 45):
    log.info("Waiting for IBKR to confirm authentication...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(AUTH_URL, verify=False, timeout=5)
            data = r.json()
            if data.get("authenticated") and data.get("connected"):
                return
        except Exception:
            pass
        time.sleep(3)
    raise TimeoutError(f"Authentication not confirmed within {timeout}s")

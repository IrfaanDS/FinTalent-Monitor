import os
import json
import time
from datetime import datetime, timezone
from dotenv import load_dotenv
from pymongo import MongoClient
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import TimeoutException

# Load environment variables from .env
load_dotenv()

# ============================
# CONFIGURATION
# ============================
class Config:
    MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
    DB_NAME = "office_monitor"
    COLLECTION_NAME = "sessions"
    SESSION_ID = "fintalent_cookies"
    
    FINTALENT_EMAIL = os.getenv("FINTALENT_EMAIL")
    FINTALENT_PASSWORD = os.getenv("FINTALENT_PASSWORD")
    TARGET_URL = "https://talent.fintalent.io/overview"
    
    HEADLESS = os.getenv("HEADLESS", "False").lower() == "true"
    COOKIES_FILE = "fintalent_cookies.json"
    
    CHROME_BIN = os.getenv("CHROME_BIN")
    CHROMEDRIVER_PATH = os.getenv("CHROMEDRIVER_PATH")

# ============================
# DRIVER SETUP
# ============================
def initialize_driver():
    """Initialize Chrome WebDriver with anti-detection options."""
    options = Options()
    if Config.HEADLESS:
        options.add_argument("--headless=new")
    
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    
    user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    options.add_argument(f"user-agent={user_agent}")

    if Config.CHROME_BIN:
        options.binary_location = Config.CHROME_BIN

    if Config.CHROMEDRIVER_PATH:
        service = Service(executable_path=Config.CHROMEDRIVER_PATH)
    else:
        service = Service()

    driver = webdriver.Chrome(service=service, options=options)
    
    # Anti-detection script to override navigator.webdriver
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
        "source": """
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            })
        """
    })
    
    return driver

# ============================
# DATABASE SETUP
# ============================
def get_session_collection():
    """Get MongoDB session collection."""
    try:
        client = MongoClient(Config.MONGO_URI)
        return client[Config.DB_NAME][Config.COLLECTION_NAME]
    except Exception as e:
        print(f"FAILED: MongoDB connection error: {e}")
        return None

# ============================
# CORE LOGIC
# ============================
def is_logged_in(driver):
    """Check if we are successfully logged in and on the overview page."""
    try:
        current_url = driver.current_url.lower()
        if "login" in current_url or "signin" in current_url or "auth" in current_url:
            return False
        # Look for elements unique to the overview page (like profile info, project cards, logout, etc.)
        # As a fallback, check if we are on the target URL
        return "overview" in current_url
    except:
        return False

def save_cookies(driver):
    """Save browser cookies and LocalStorage to MongoDB and local JSON file."""
    try:
        cookies = driver.get_cookies()
        local_storage = driver.execute_script("return window.localStorage;")
        
        if not cookies:
            print("WARNING: No cookies found to save.")
            return False

        session_data = {
            "cookies": cookies,
            "local_storage": local_storage,
            "saved_at": datetime.now(timezone.utc).isoformat()
        }

        # Save to local JSON fallback
        with open(Config.COOKIES_FILE, "w") as f:
            json.dump(session_data, f)
        print(f"SUCCESS: Session data saved to local file: {Config.COOKIES_FILE}")

        # Save to MongoDB
        collection = get_session_collection()
        if collection is not None:
            collection.update_one(
                {"_id": Config.SESSION_ID},
                {"$set": session_data},
                upsert=True
            )
            print(f"SUCCESS: Session data saved to MongoDB (ID: {Config.SESSION_ID})")
            print(f"Total cookies saved: {len(cookies)}")
            return True
    except Exception as e:
        print(f"ERROR: Error saving session data: {e}")
    return False

def perform_login(driver):
    """Attempt automated login to FinTalent."""
    try:
        print(f"Opening FinTalent target URL...")
        driver.get(Config.TARGET_URL)
        time.sleep(4)
        
        current_url = driver.current_url
        print(f"Current URL: {current_url}")
        
        if is_logged_in(driver):
            return True
            
        print(f"Automated login starting for: {Config.FINTALENT_EMAIL}")
        
        # Look for email input field with multiple common selectors
        email_selectors = [
            "input[type='email']", 
            "input[name='email']", 
            "input[id*='email']",
            "input[placeholder*='email' i]",
            "input[name='username']"
        ]
        email_field = None
        for sel in email_selectors:
            try:
                email_field = WebDriverWait(driver, 8).until(EC.presence_of_element_located((By.CSS_SELECTOR, sel)))
                if email_field: 
                    print(f"  Found email field using selector: '{sel}'")
                    break
            except: 
                continue
        
        if not email_field:
            print("WARNING: Automated login email field not found. Trying page source scan...")
            return False

        email_field.click()
        email_field.clear()
        email_field.send_keys(Config.FINTALENT_EMAIL)
        time.sleep(0.5)

        # Look for password input field
        pass_selectors = [
            "input[type='password']", 
            "input[name='password']", 
            "input[id*='password']",
            "input[placeholder*='password' i]"
        ]
        pass_field = None
        for sel in pass_selectors:
            try:
                pass_field = WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.CSS_SELECTOR, sel)))
                if pass_field: 
                    print(f"  Found password field using selector: '{sel}'")
                    break
            except: 
                continue
            
        if not pass_field:
            print("WARNING: Automated login password field not found.")
            return False

        pass_field.click()
        pass_field.clear()
        pass_field.send_keys(Config.FINTALENT_PASSWORD)
        time.sleep(0.5)
        
        # Submit form: try pressing Enter key
        pass_field.send_keys(Keys.ENTER)
        print("  Submitted login credentials via Enter key")
        time.sleep(5)
        
        # If still on login/auth page, try finding and clicking submit button
        if not is_logged_in(driver):
            submit_selectors = [
                "button[type='submit']",
                "input[type='submit']",
                "//button[contains(translate(text(), 'LOGINSIGNIN', 'loginsignin'), 'log') or contains(translate(text(), 'LOGINSIGNIN', 'loginsignin'), 'sign')]"
            ]
            for sel in submit_selectors:
                try:
                    if sel.startswith("//"):
                        btn = driver.find_element(By.XPATH, sel)
                    else:
                        btn = driver.find_element(By.CSS_SELECTOR, sel)
                    driver.execute_script("arguments[0].click();", btn)
                    print(f"  Clicked submit button using selector: '{sel}'")
                    time.sleep(5)
                    break
                except:
                    continue
        
        # Wait for redirect to overview
        WebDriverWait(driver, 15).until(
            lambda d: "overview" in d.current_url.lower()
        )
        return True
    except Exception as e:
        print(f"WARNING: Automated login failed or timed out: {e}")
        return False

# ============================
# MAIN EXECUTION
# ============================
def main():
    print("==================================================")
    print("STARTING: FinTalent Cookie Saver")
    print("==================================================")
    
    driver = initialize_driver()
    try:
        print(f"Opening FinTalent overview page...")
        driver.get(Config.TARGET_URL)
        time.sleep(5)

        if is_logged_in(driver):
            print("SUCCESS: Login detected automatically via existing session.")
        else:
            print("LOGIN REQUIRED.")
            success = perform_login(driver)
            
            if not success:
                print("\n" + "!"*50)
                print("MANUAL LOGIN REQUIRED")
                print("Please complete login manually in the browser window.")
                print("Solve any CAPTCHAs or MFA if they appear.")
                print("Press Enter here after the FinTalent overview page is fully loaded.")
                print("!"*50 + "\n")
                input("Press Enter to continue...")

        # Final check and save session
        if is_logged_in(driver) or "overview" in driver.current_url.lower():
            save_cookies(driver)
            print("SUCCESS: Caching complete.")
        else:
            print(f"FAILED: Current URL is {driver.current_url}. Failed to verify login state.")

    except Exception as e:
        print(f"ERROR: An error occurred in main: {e}")
    finally:
        print("Done. Closing browser.")
        driver.quit()

if __name__ == "__main__":
    main()

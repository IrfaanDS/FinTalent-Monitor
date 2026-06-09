import os
import sys
import re
import json
import requests
from datetime import datetime
from dotenv import load_dotenv
from pymongo import MongoClient

# Ensure UTF-8 output
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

# Load .env file
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), ".env"))

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
WEBHOOK_URL = os.getenv("WEBHOOK_URL")
PLATFORM_NAME = "fintalent"

# Initialize LLM API clients
openai_client = None
gemini_model = None
is_groq = False
groq_model = "llama-3.1-70b-versatile"

if os.getenv("GROQ_API_KEY"):
    try:
        from openai import OpenAI
        openai_client = OpenAI(
            api_key=os.getenv("GROQ_API_KEY"),
            base_url="https://api.groq.com/openai/v1"
        )
        is_groq = True
        groq_model = os.getenv("GROQ_MODEL", "llama-3.1-70b-versatile")
        print(f"✅ Initialized Groq client with model: {groq_model}")
    except Exception as e:
        print(f"Warning: Failed to initialize Groq client: {e}")

elif os.getenv("OPENAI_API_KEY"):
    try:
        from openai import OpenAI
        openai_client = OpenAI()
        print("✅ Initialized OpenAI client.")
    except Exception as e:
        print(f"Warning: Failed to import/initialize openai: {e}")

elif os.getenv("GEMINI_API_KEY"):
    try:
        import google.generativeai as genai
        genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
        gemini_model = genai.GenerativeModel('gemini-1.5-flash')
        print("✅ Initialized Gemini client.")
    except Exception as e:
        print(f"Warning: Failed to import/initialize google-generativeai: {e}")

# If no API key is found, notify
if not openai_client and not gemini_model:
    print("⚠️ No LLM credentials found (set GROQ_API_KEY, GEMINI_API_KEY, or OPENAI_API_KEY in .env). Run will use programmatic mapping fallbacks.")


def make_llm_call(prompt: str) -> dict:
    """Make LLM call to extract semantic taxonomy and format as JSON."""
    default_response = {
        "platform_category": "Consulting",
        "category": "Strategy / Consulting",
        "universal_category_secondary": "",
        "daily_rate_low": 0.0,
        "daily_rate_high": 0.0,
        "duration_months_low": 0.0,
        "duration_months_high": 0.0,
        "utilization_pct": 1.0,
        "role_type": "Consultant",
        "work_type": "Remote",
        "industry": "",
        "industry_secondary": ""
    }

    # Use OpenAI or Groq if client available
    if openai_client:
        try:
            model_name = groq_model if is_groq else "gpt-4o-mini"
            response = openai_client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": "You are a data extraction assistant. Return raw JSON matching the requested schema. No formatting markdown like ```json."},
                    {"role": "user", "content": prompt}
                ],
                response_format={"type": "json_object"} if not is_groq else None,
                temperature=0.1
            )
            content = response.choices[0].message.content.strip()
            # Clean markdown formatting if returned
            content = re.sub(r'^```json\s*|```$', '', content, flags=re.MULTILINE | re.IGNORECASE).strip()
            return json.loads(content)
        except Exception as e:
            print(f"  LLM Error (OpenAI/Groq): {e}")
            return default_response

    # Use Gemini if key available
    elif gemini_model:
        try:
            response = gemini_model.generate_content(
                prompt,
                generation_config={"response_mime_type": "application/json"}
            )
            content = response.text.strip()
            content = re.sub(r'^```json\s*|```$', '', content, flags=re.MULTILINE | re.IGNORECASE).strip()
            return json.loads(content)
        except Exception as e:
            print(f"  LLM Error (Gemini): {e}")
            return default_response

    return default_response


def analyze_project_with_llm(project: dict) -> dict:
    """Prepare prompt and parse LLM response for semantic columns."""
    prompt = f"""
    Analyze this project posting and extract taxonomy and financial info.
    Return ONLY a JSON object (no markdown, no formatting wrapper) with the exact keys:
    {{
      "platform_category": "string - primary taxonomy classification (e.g. Program Management, Finance, Corporate Development, M&A Advisory, Strategy, PMI)",
      "category": "string - specific area of expertise (e.g. Program and Project Management, Financial Services, Due Diligence)",
      "universal_category_secondary": "string - optional secondary category classification or empty string",
      "daily_rate_low": number - estimate lowest daily rate in USD (if hourly, multiply by 8. If empty, estimate based on role/industry)",
      "daily_rate_high": number - estimate highest daily rate in USD (if hourly, multiply by 8. If empty, estimate based on role/industry)",
      "duration_months_low": number - low end duration in months",
      "duration_months_high": number - high end duration in months",
      "utilization_pct": number - estimated utilization as fraction between 0.0 and 1.0 (e.g., 3 days/week = 0.6, full-time = 1.0)",
      "role_type": "string - e.g. Consultant, Advisor, Manager, Chief of Staff, CFO",
      "work_type": "string - Remote, Hybrid, or Onsite",
      "industry": "string - primary industry (e.g. Financial Services, Healthcare, Property Services, Technology)",
      "industry_secondary": "string - secondary industry or empty string"
    }}

    Project Metadata:
    Title: {project.get('title', '')}
    Description: {project.get('description', '')}
    Location: {project.get('location', '')}
    Budget: {project.get('budget', '')}
    Duration: {project.get('duration', '')}
    """
    return make_llm_call(prompt)


def map_record_to_row(project: dict) -> list:
    """Build spreadsheet row list from deterministic logic and LLM extraction."""
    # 1. Deterministic Columns
    detected_at_str = project.get("detected_at", "")
    try:
        dt = datetime.strptime(detected_at_str, "%Y-%m-%d %H:%M:%S")
        scan_datetime = dt.strftime("%m/%d/%Y %H:%M:%S")
        week_num = dt.isocalendar()[1]
    except:
        scan_datetime = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
        week_num = datetime.now().isocalendar()[1]

    # Calculate estimated posted date
    posted_date_est = ""
    time_posted = project.get("time_posted", "")
    try:
        m = re.search(r'(\d+)\s*(hour|day|week|month)s?\s*ago', time_posted, re.IGNORECASE)
        if m:
            val = int(m.group(1))
            unit = m.group(2).lower()
            now = datetime.now()
            if "hour" in unit:
                est_dt = now
            elif "day" in unit:
                est_dt = now - timedelta(days=val)
            elif "week" in unit:
                est_dt = now - timedelta(weeks=val)
            elif "month" in unit:
                est_dt = now - timedelta(days=val*30)
            posted_date_est = est_dt.strftime("%m/%d/%Y")
    except:
        pass
    if not posted_date_est:
        posted_date_est = datetime.now().strftime("%m/%d/%Y")

    # 2. Semantic LLM Columns
    semantic = analyze_project_with_llm(project)

    # Compute Potential Values (Daily Rate * Duration * 20 days/month * Utilization)
    daily_rate_low = semantic.get("daily_rate_low", 0.0)
    daily_rate_high = semantic.get("daily_rate_high", 0.0)
    duration_low = semantic.get("duration_months_low", 0.0)
    duration_high = semantic.get("duration_months_high", 0.0)
    utilization = semantic.get("utilization_pct", 1.0)

    potential_value_low = daily_rate_low * duration_low * 20.0 * utilization
    potential_value_high = daily_rate_high * duration_high * 20.0 * utilization

    # Formatted rate/value outputs
    rate_low_str = f"${int(daily_rate_low):,}" if daily_rate_low else ""
    rate_high_str = f"${int(daily_rate_high):,}" if daily_rate_high else ""
    value_low_str = f"${int(potential_value_low):,}" if potential_value_low else ""
    value_high_str = f"${int(potential_value_high):,}" if potential_value_high else ""

    # Assemble spreadsheet columns matching lead's schema
    row = [
        scan_datetime,                                  # Scan Date/Time
        posted_date_est,                                # Posted Date (est.)
        semantic.get("platform_category", ""),          # Platform Category
        semantic.get("category", ""),                   # Category
        semantic.get("universal_category_secondary", ""),# Universal Category - Secondary
        project.get("title", ""),                       # Project
        project.get("description", ""),                 # Description
        semantic.get("industry", ""),                   # Industry
        semantic.get("industry_secondary", ""),          # Industry - Secondary
        rate_low_str,                                   # Daily Rate - Low
        rate_high_str,                                  # Daily Rate
        str(duration_low) if duration_low else "",      # Duration (Months) - Low
        str(duration_high) if duration_high else "",    # Duration (Months)
        str(utilization),                               # Utilization %
        semantic.get("role_type", ""),                  # Role Type
        semantic.get("work_type", ""),                  # Work Type
        project.get("location", ""),                    # Location
        "FinTalent",                                    # Source
        value_low_str,                                  # Potential Value - Low
        value_high_str,                                 # Potential Value
        project.get("url", ""),                         # Opportunity URL
        str(week_num),                                  # Week
        "FINTALENT"                                     # Flat Platform
    ]
    return row


def process_uninserted_records():
    """Main pipeline loop: pull new records, map, post to webhook."""
    print("🔌 Connecting to MongoDB...")
    client = MongoClient(MONGO_URI)
    db = client["office_monitor"]
    collection = db["projects"]

    # Pull project records that haven't been inserted to the spreadsheet yet
    query = {
        "platform": PLATFORM_NAME,
        "inserted_to_sheet": {"$ne": True}
    }
    
    records = list(collection.find(query))
    if not records:
        print("💡 No new uninserted records found.")
        return

    print(f"📦 Found {len(records)} new project(s) to process.")
    for rec in records:
        print(f"  → Processing: {rec.get('title', 'Untitled')[:40]}...")
        row = map_record_to_row(rec)

        # Append to Google Sheet via Webhook
        try:
            response = requests.post(WEBHOOK_URL, json={"row": row})
            if response.status_code == 200 and "success" in response.text.lower():
                print("    ✅ Successfully inserted to Google Sheet.")
                # Mark as processed in database
                collection.update_one(
                    {"_id": rec["_id"]},
                    {"$set": {"inserted_to_sheet": True}}
                )
            else:
                print(f"    ❌ Webhook returned unexpected status/body: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"    ❌ Failed to post to webhook: {e}")


if __name__ == "__main__":
    process_uninserted_records()

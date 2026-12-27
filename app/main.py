"""
BizPilot AI — Smart Vendor & Project Intelligence Platform
Run from the project root:
    .\.venv\Scripts\Activate.ps1
    python -m streamlit run app/main.py

Existing app/bizpilot.db is preserved. The app performs additive SQLite migrations only.
"""

import os
import re
import json
import time
import sqlite3
import urllib.parse
import urllib.request
import uuid
from io import BytesIO
from pathlib import Path
from datetime import date, datetime

import streamlit as st
import pandas as pd
from dotenv import load_dotenv

try:
    from groq import Groq
except ImportError:
    Groq = None


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "bizpilot.db"
load_dotenv(BASE_DIR.parent / ".env")

MODEL_NAME = "openai/gpt-oss-20b"
OSM_USER_AGENT = "BizPilotAI/2.0 (vendor and project management app)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"

VENDOR_CATEGORIES = [
    "Furniture suppliers",
    "Computer and electronics suppliers",
    "CCTV and security providers",
    "Electrical shops and contractors",
    "Internet and telecom providers",
]

TASK_STATUSES = ["Not Started", "In Progress", "Blocked", "Completed"]


# ============================================================
# PAGE CONFIGURATION AND STYLING
# ============================================================

st.set_page_config(
    page_title="BizPilot AI | Project Intelligence",
    page_icon="🚀",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    :root { color-scheme: dark; }
    .stApp, [data-testid="stAppViewContainer"] {
        background: radial-gradient(circle at 12% 0%, #17365f 0%, #101b32 38%, #0b1220 100%);
        color: #eef4ff;
    }
    [data-testid="stHeader"] { background: rgba(9, 17, 31, .82); }
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #101d35 0%, #0b1426 100%);
        border-right: 1px solid rgba(115, 166, 255, .22);
    }
    [data-testid="stSidebar"] * { color: #e8f0ff; }
    .block-container { padding-top: 1.35rem; padding-bottom: 2.2rem; max-width: 1500px; }
    h1, h2, h3, h4 { color: #f4f7ff !important; letter-spacing: -.02em; }
    p, label, [data-testid="stMarkdownContainer"] { color: #d8e3f5; }
    [data-testid="stMetric"] {
        background: linear-gradient(145deg, rgba(35, 69, 116, .78), rgba(22, 39, 68, .88));
        border: 1px solid rgba(117, 169, 255, .30);
        padding: 16px 18px; border-radius: 16px;
        box-shadow: 0 10px 26px rgba(0,0,0,.18);
    }
    [data-testid="stMetricLabel"] { color: #a9c6ef !important; }
    [data-testid="stMetricValue"] { color: #ffffff !important; }
    .hero {
        padding: 1.5rem 1.7rem; border-radius: 18px;
        border: 1px solid rgba(99, 179, 237, .35);
        background: linear-gradient(115deg, rgba(31, 93, 159, .55), rgba(20, 128, 120, .30));
        margin-bottom: 1rem; box-shadow: 0 12px 32px rgba(0,0,0,.18);
    }
    .small-muted { color: #9eb2cf; font-size: .88rem; }
    [data-testid="stVerticalBlockBorderWrapper"] {
        background: rgba(21, 37, 63, .66); border-color: rgba(120, 159, 211, .22) !important;
        border-radius: 15px;
    }
    [data-testid="stDataFrame"], [data-testid="stTable"] {
        background: rgba(17, 31, 54, .85); border-radius: 12px;
    }
    [data-testid="stTextInput"] input, [data-testid="stNumberInput"] input,
    [data-testid="stTextArea"] textarea, [data-testid="stDateInput"] input,
    [data-testid="stSelectbox"] div[data-baseweb="select"] > div,
    [data-testid="stMultiSelect"] div[data-baseweb="select"] > div {
        background: #172944 !important; color: #f4f7ff !important;
        border-color: #38577e !important; border-radius: 10px !important;
    }
    [data-testid="stTextInput"] input::placeholder,
    [data-testid="stTextArea"] textarea::placeholder { color: #91a8c8 !important; }
    .stButton > button, [data-testid="stFormSubmitButton"] button {
        background: linear-gradient(100deg, #2878d0, #168f9b) !important;
        color: white !important; border: 0 !important; border-radius: 10px !important;
        font-weight: 650; min-height: 2.55rem; box-shadow: 0 5px 15px rgba(13, 107, 173, .22);
    }
    .stButton > button:hover, [data-testid="stFormSubmitButton"] button:hover {
        filter: brightness(1.12); border: 1px solid rgba(255,255,255,.35) !important;
    }
    [data-testid="stProgressBar"] > div > div { background: linear-gradient(90deg, #2d8de0, #20c7a5); }
    [data-testid="stAlert"] { border-radius: 12px; }
    hr { border-color: rgba(128, 164, 211, .22); }
    a { color: #79c6ff !important; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ============================================================
# DATABASE — SAFE, ADDITIVE MIGRATIONS
# ============================================================

def db_connection():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def table_columns(conn, table_name):
    return {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def add_column_if_missing(conn, table_name, column_name, column_definition):
    if column_name not in table_columns(conn, table_name):
        conn.execute(
            f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}"
        )


def create_database():
    with db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT NOT NULL,
                requirement TEXT NOT NULL,
                budget REAL NOT NULL,
                status TEXT DEFAULT 'Active'
            )
        """)
        add_column_if_missing(conn, "projects", "location", "TEXT DEFAULT ''")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS vendors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                osm_type TEXT,
                osm_id TEXT,
                name TEXT NOT NULL,
                category TEXT,
                address TEXT,
                phone TEXT,
                website TEXT,
                latitude REAL,
                longitude REAL,
                map_url TEXT,
                UNIQUE(project_id, osm_type, osm_id)
            )
        """)

        # New directory fields are added without removing old vendor records.
        vendor_migrations = {
            "source": "TEXT DEFAULT 'OpenStreetMap'",
            "rating": "REAL",
            "review_count": "INTEGER",
            "rating_source": "TEXT DEFAULT ''",
            "rating_source_url": "TEXT DEFAULT ''",
            "rating_checked_at": "TEXT DEFAULT ''",
            "verification_status": "TEXT DEFAULT 'Not verified'",
            "price_range": "TEXT DEFAULT ''",
            "notes": "TEXT DEFAULT ''",
            "created_at": "TEXT DEFAULT ''",
        }
        for column, definition in vendor_migrations.items():
            add_column_if_missing(conn, "vendors", column, definition)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS quotations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                vendor_name TEXT NOT NULL,
                category TEXT NOT NULL,
                quoted_price REAL NOT NULL,
                delivery_days INTEGER NOT NULL,
                payment_terms TEXT,
                notes TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS project_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                task_name TEXT NOT NULL,
                vendor_category TEXT DEFAULT '',
                estimated_cost REAL DEFAULT 0,
                dependency TEXT DEFAULT '',
                due_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Not Started',
                notes TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Separate payment ledger. Creating this table does not alter existing records.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS project_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                vendor_name TEXT NOT NULL,
                description TEXT DEFAULT '',
                total_amount REAL NOT NULL DEFAULT 0,
                paid_amount REAL NOT NULL DEFAULT 0,
                due_date TEXT DEFAULT '',
                payment_method TEXT DEFAULT '',
                reference_number TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Uploaded documents are stored in app/uploads; this table stores their metadata.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS project_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                document_name TEXT NOT NULL,
                document_type TEXT DEFAULT '',
                vendor_name TEXT DEFAULT '',
                file_path TEXT NOT NULL,
                uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()


create_database()


# ============================================================
# COMMON DATABASE FUNCTIONS
# ============================================================

def get_projects():
    with db_connection() as conn:
        return conn.execute(
            "SELECT * FROM projects ORDER BY id DESC"
        ).fetchall()


def get_project(project_id):
    with db_connection() as conn:
        return conn.execute(
            "SELECT * FROM projects WHERE id = ?", (int(project_id),)
        ).fetchone()


def save_project(name, requirement, budget, location):
    with db_connection() as conn:
        conn.execute("""
            INSERT INTO projects (project_name, requirement, budget, location)
            VALUES (?, ?, ?, ?)
        """, (name, requirement, float(budget), location))


def get_project_vendors(project_id):
    with db_connection() as conn:
        return conn.execute("""
            SELECT * FROM vendors
            WHERE project_id = ?
            ORDER BY category, name
        """, (int(project_id),)).fetchall()


def get_project_quotations(project_id):
    with db_connection() as conn:
        return conn.execute("""
            SELECT * FROM quotations
            WHERE project_id = ?
            ORDER BY category, quoted_price, delivery_days
        """, (int(project_id),)).fetchall()


def get_project_tasks(project_id):
    with db_connection() as conn:
        return conn.execute("""
            SELECT * FROM project_tasks
            WHERE project_id = ?
            ORDER BY due_date, id
        """, (int(project_id),)).fetchall()


def save_quotation(project_id, vendor_name, category, price, days, payment, notes):
    with db_connection() as conn:
        conn.execute("""
            INSERT INTO quotations
            (project_id, vendor_name, category, quoted_price, delivery_days,
             payment_terms, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            int(project_id), vendor_name, category, float(price), int(days),
            payment, notes
        ))


def add_task(project_id, name, category, cost, dependency, due_date, notes):
    with db_connection() as conn:
        conn.execute("""
            INSERT INTO project_tasks
            (project_id, task_name, vendor_category, estimated_cost,
             dependency, due_date, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            int(project_id), name, category, float(cost),
            dependency, due_date, notes
        ))


def update_task(task_id, status, notes):
    with db_connection() as conn:
        conn.execute("""
            UPDATE project_tasks
            SET status = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (status, notes, int(task_id)))


def move_task_to_project(task_id, new_project_id):
    with db_connection() as conn:
        conn.execute(
            "UPDATE project_tasks SET project_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (int(new_project_id), int(task_id)),
        )


def get_project_payments(project_id):
    with db_connection() as conn:
        return conn.execute("""
            SELECT * FROM project_payments
            WHERE project_id = ?
            ORDER BY CASE WHEN due_date = '' THEN 1 ELSE 0 END, due_date, id DESC
        """, (int(project_id),)).fetchall()


def add_payment(project_id, vendor_name, description, total_amount, paid_amount,
                due_date, payment_method, reference_number, notes):
    with db_connection() as conn:
        conn.execute("""
            INSERT INTO project_payments
            (project_id, vendor_name, description, total_amount, paid_amount,
             due_date, payment_method, reference_number, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            int(project_id), vendor_name, description, float(total_amount),
            float(paid_amount), due_date, payment_method, reference_number, notes,
        ))


def update_payment(payment_id, paid_amount, payment_method, reference_number, notes):
    with db_connection() as conn:
        conn.execute("""
            UPDATE project_payments
            SET paid_amount = ?, payment_method = ?, reference_number = ?,
                notes = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            float(paid_amount), payment_method, reference_number, notes, int(payment_id),
        ))


def payment_status(payment, today=None):
    today = today or date.today().isoformat()
    total = float(payment["total_amount"] or 0)
    paid = float(payment["paid_amount"] or 0)
    if total > 0 and paid >= total:
        return "Paid"
    if paid > 0:
        return "Partially Paid"
    if payment["due_date"] and payment["due_date"] < today:
        return "Overdue"
    return "Pending"


def get_project_documents(project_id):
    with db_connection() as conn:
        return conn.execute(
            "SELECT * FROM project_documents WHERE project_id=? ORDER BY uploaded_at DESC, id DESC",
            (int(project_id),),
        ).fetchall()


def save_document_record(project_id, document_name, document_type, vendor_name, file_path):
    with db_connection() as conn:
        conn.execute("""
            INSERT INTO project_documents
            (project_id, document_name, document_type, vendor_name, file_path)
            VALUES (?, ?, ?, ?, ?)
        """, (int(project_id), document_name, document_type, vendor_name, file_path))


def get_report_data(project_id):
    with db_connection() as conn:
        return {
            "vendors": conn.execute("SELECT name, category, address, phone, website, rating, review_count, verification_status, source FROM vendors WHERE project_id=? ORDER BY name", (int(project_id),)).fetchall(),
            "quotations": conn.execute("SELECT vendor_name, category, quoted_price, delivery_days, payment_terms, notes, created_at FROM quotations WHERE project_id=? ORDER BY quoted_price", (int(project_id),)).fetchall(),
            "tasks": conn.execute("SELECT task_name, vendor_category, estimated_cost, due_date, status, notes FROM project_tasks WHERE project_id=? ORDER BY due_date", (int(project_id),)).fetchall(),
            "payments": conn.execute("SELECT vendor_name, description, total_amount, paid_amount, due_date, payment_method, reference_number, notes FROM project_payments WHERE project_id=? ORDER BY due_date", (int(project_id),)).fetchall(),
        }


# ============================================================
# AI HELPER
# ============================================================

def ask_ai(system_prompt, user_prompt, max_tokens=1800, temperature=0.2):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError(
            "GROQ_API_KEY was not found. Keep your existing key in the project-root .env file."
        )
    if Groq is None:
        raise ImportError("The Groq package is missing. Install it with: pip install groq")

    client = Groq(api_key=api_key)
    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=temperature,
        max_completion_tokens=max_tokens,
    )
    return response.choices[0].message.content


# ============================================================
# VENDOR DIRECTORY — MANUAL ENTRIES AND OPENSTREETMAP LISTINGS
# ============================================================

def add_manual_vendor(project_id, data):
    with db_connection() as conn:
        conn.execute("""
            INSERT INTO vendors
            (project_id, osm_type, osm_id, name, category, address, phone,
             website, map_url, source, rating, review_count, rating_source,
             rating_source_url, rating_checked_at, verification_status,
             price_range, notes)
            VALUES (?, 'manual', ?, ?, ?, ?, ?, ?, ?, 'Manual entry',
                    ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            int(project_id),
            f"manual-{datetime.now().strftime('%Y%m%d%H%M%S%f')}",
            data["name"], data["category"], data["address"], data["phone"],
            data["website"], data["map_url"], data["rating"],
            data["review_count"], data["rating_source"],
            data["rating_source_url"], data["rating_checked_at"],
            data["verification_status"], data["price_range"], data["notes"],
        ))


def update_manual_vendor(vendor_id, data):
    with db_connection() as conn:
        conn.execute("""
            UPDATE vendors
            SET name=?, category=?, address=?, phone=?, website=?,
                map_url=?, rating=?, review_count=?, rating_source=?,
                rating_source_url=?, rating_checked_at=?,
                verification_status=?, price_range=?, notes=?
            WHERE id=? AND source='Manual entry'
        """, (
            data["name"], data["category"], data["address"], data["phone"],
            data["website"], data["map_url"], data["rating"],
            data["review_count"], data["rating_source"],
            data["rating_source_url"], data["rating_checked_at"],
            data["verification_status"], data["price_range"], data["notes"],
            int(vendor_id),
        ))


def save_osm_vendors(project_id, vendors):
    # Only update matching OSM records. Never delete manual directory entries.
    with db_connection() as conn:
        for vendor in vendors:
            conn.execute("""
                INSERT INTO vendors
                (project_id, osm_type, osm_id, name, category, address, phone,
                 website, latitude, longitude, map_url, source,
                 verification_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OpenStreetMap',
                        'Not verified')
                ON CONFLICT(project_id, osm_type, osm_id) DO UPDATE SET
                    name=excluded.name,
                    category=excluded.category,
                    address=excluded.address,
                    phone=excluded.phone,
                    website=excluded.website,
                    latitude=excluded.latitude,
                    longitude=excluded.longitude,
                    map_url=excluded.map_url,
                    source='OpenStreetMap'
            """, (
                int(project_id), vendor["osm_type"], vendor["osm_id"],
                vendor["name"], vendor["category"], vendor["address"],
                vendor["phone"], vendor["website"], vendor["latitude"],
                vendor["longitude"], vendor["map_url"],
            ))


def category_from_tags(tags):
    shop = tags.get("shop", "").lower()
    office = tags.get("office", "").lower()
    craft = tags.get("craft", "").lower()
    service = tags.get("service", "").lower()
    telecom = tags.get("telecom", "").lower()

    if shop == "furniture":
        return "Furniture suppliers"
    if shop in ("computer", "electronics", "mobile_phone"):
        return "Computer and electronics suppliers"
    if shop in ("security", "cctv") or craft in ("security", "locksmith"):
        return "CCTV and security providers"
    if shop in ("electrical", "hardware") or craft in ("electrician", "electrical"):
        return "Electrical shops and contractors"
    if office in ("telecommunication", "telecommunications") or service == "internet":
        return "Internet and telecom providers"
    if telecom in ("service_provider", "internet"):
        return "Internet and telecom providers"
    return None


def geocode_location(location):
    params = urllib.parse.urlencode({
        "q": location, "format": "jsonv2", "limit": 1
    })
    request = urllib.request.Request(
        f"{NOMINATIM_URL}?{params}",
        headers={"User-Agent": OSM_USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        results = json.loads(response.read().decode("utf-8"))
    if not results:
        return None
    return float(results[0]["lat"]), float(results[0]["lon"]), results[0].get(
        "display_name", location
    )


def query_osm_vendors(latitude, longitude, radius_m=20000, city_label=""):
    query = f"""
    [out:json][timeout:90];
    (
      nwr(around:{radius_m},{latitude},{longitude})["shop"~"^(furniture|computer|electronics|mobile_phone|security|cctv|electrical|hardware)$"];
      nwr(around:{radius_m},{latitude},{longitude})["office"~"^(telecommunication|telecommunications)$"];
      nwr(around:{radius_m},{latitude},{longitude})["craft"~"^(security|electrician|electrical|locksmith)$"];
      nwr(around:{radius_m},{latitude},{longitude})["service"="internet"];
      nwr(around:{radius_m},{latitude},{longitude})["telecom"~"^(service_provider|internet)$"];
    );
    out center tags;
    """
    request = urllib.request.Request(
        OVERPASS_URL,
        data=urllib.parse.urlencode({"data": query}).encode("utf-8"),
        headers={
            "User-Agent": OSM_USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=110) as response:
        data = json.loads(response.read().decode("utf-8"))

    output = []
    for element in data.get("elements", []):
        tags = element.get("tags", {})
        category = category_from_tags(tags)
        name = tags.get("name") or tags.get("brand")
        if not category or not name:
            continue

        center = element.get("center", {})
        lat = element.get("lat", center.get("lat"))
        lon = element.get("lon", center.get("lon"))
        city = tags.get("addr:city") or city_label
        address_parts = [
            tags.get("addr:housenumber"), tags.get("addr:street"),
            tags.get("addr:suburb"), city, tags.get("addr:state"),
            "India",
        ]
        address = ", ".join(dict.fromkeys(x for x in address_parts if x))
        osm_type = element.get("type", "")
        osm_id = str(element.get("id", ""))

        output.append({
            "osm_type": osm_type,
            "osm_id": osm_id,
            "name": name.strip(),
            "category": category,
            "address": address,
            "phone": tags.get("phone") or tags.get("contact:phone") or "",
            "website": tags.get("website") or tags.get("contact:website") or "",
            "latitude": float(lat) if lat is not None else None,
            "longitude": float(lon) if lon is not None else None,
            "map_url": f"https://www.openstreetmap.org/{osm_type}/{osm_id}",
        })
    return output


def discover_vendors(location):
    coordinates = geocode_location(location)
    if not coordinates:
        return [], None
    lat, lon, matched = coordinates
    found = query_osm_vendors(lat, lon, 20000, location.split(",")[0].strip())
    return found, matched


# ============================================================
# RISK DETECTION AND VENDOR SCORING
# ============================================================

def detect_quotation_risks(quote, project):
    risks = []
    payment = (quote["payment_terms"] or "").strip().lower()
    notes = (quote["notes"] or "").strip().lower()
    requirement = (project["requirement"] or "").lower()

    match = re.search(r"(\d{1,3})\s*%\s*(?:advance|upfront)", payment)
    if match:
        percent = int(match.group(1))
        level = "High" if percent >= 75 else "Medium" if percent >= 30 else "Low"
        risks.append({
            "level": level,
            "area": "Advance payment",
            "finding": f"{percent}% advance is stated.",
            "action": "Confirm refund terms and consider milestone-based payments.",
        })
    elif not payment:
        risks.append({
            "level": "Medium", "area": "Payment terms",
            "finding": "Payment terms were not provided.",
            "action": "Request the advance, balance due date and cancellation terms in writing.",
        })

    checks = [
        ("Warranty", r"\b(warranty|guarantee)\b",
         "Ask for duration, coverage, exclusions and service process."),
        ("Product specifications", r"\b(model|brand|specification|specs|quantity|configuration)\b",
         "Record brand/model, quantity and exact configuration."),
        ("Taxes and charges", r"\b(gst|tax|taxes|inclusive|excluding)\b",
         "Ask for a final price breakdown including taxes and extra charges."),
        ("Delivery and installation", r"\b(delivery charge|shipping|transport|freight|installation|setup)\b",
         "Confirm transport, unloading, installation and related costs."),
        ("Quotation validity", r"\b(valid until|validity|valid for|expires|expiry)\b",
         "Ask how long the quoted price and delivery commitment remain valid."),
    ]
    for area, pattern, action in checks:
        if not re.search(pattern, notes):
            risks.append({
                "level": "Medium" if area in ("Warranty", "Product specifications", "Taxes and charges") else "Low",
                "area": area,
                "finding": f"{area} details were not found in the quotation notes.",
                "action": action,
            })

    category_words = {
        "Furniture suppliers": ["furniture", "desk", "chair", "table", "cabinet"],
        "Computer and electronics suppliers": ["computer", "laptop", "desktop", "electronics", "printer"],
        "CCTV and security providers": ["cctv", "camera", "surveillance", "security"],
        "Electrical shops and contractors": ["electrical", "wiring", "lighting", "electrician"],
        "Internet and telecom providers": ["internet", "broadband", "wifi", "telecom", "network"],
    }
    selected = category_words.get(quote["category"], [])
    selected_mentioned = any(word in requirement for word in selected)
    other_mentioned = any(
        word in requirement
        for category, words in category_words.items()
        if category != quote["category"]
        for word in words
    )
    if other_mentioned and not selected_mentioned:
        risks.append({
            "level": "High",
            "area": "Project-category match",
            "finding": "The project description does not clearly mention this quotation category.",
            "action": "Confirm that this quotation matches a real project requirement.",
        })
    return risks


def risk_level(risks):
    levels = [item["level"] for item in risks]
    if "High" in levels:
        return "High"
    if "Medium" in levels:
        return "Medium"
    return "Low"


def calculate_vendor_scores(quotes, project):
    if not quotes:
        return []
    lowest = min(float(q["quoted_price"]) for q in quotes)
    fastest = min(int(q["delivery_days"]) for q in quotes)
    results = []

    for quote in quotes:
        price = float(quote["quoted_price"])
        days = int(quote["delivery_days"])
        price_score = (lowest / price) * 70 if price > 0 else 0
        if days == 0:
            delivery_score = 30
        elif fastest == 0:
            delivery_score = 0
        else:
            delivery_score = (fastest / days) * 30

        comparison_score = price_score + delivery_score
        risks = detect_quotation_risks(quote, project)
        penalty = sum({"High": 20, "Medium": 8, "Low": 2}[r["level"]] for r in risks)
        risk_score = max(0, 100 - min(penalty, 100))
        combined = comparison_score * 0.70 + risk_score * 0.30

        results.append({
            "Vendor": quote["vendor_name"],
            "Price (₹)": price,
            "Delivery (days)": days,
            "Comparison score": round(comparison_score, 1),
            "Risk score": round(risk_score, 1),
            "Combined score": round(combined, 1),
            "Risk level": risk_level(risks),
            "Risk alerts": len(risks),
            "risks": risks,
        })
    return sorted(results, key=lambda item: item["Combined score"], reverse=True)


# ============================================================
# UI HELPERS
# ============================================================

def project_selector(label, key):
    projects = get_projects()
    if not projects:
        st.info("Create a project first to use this section.")
        return None, None
    options = {
        f"{p['project_name']}  ·  Project {p['id']}": int(p["id"])
        for p in projects
    }
    selected_label = st.selectbox(label, list(options.keys()), key=key)
    project_id = options[selected_label]
    return project_id, get_project(project_id)


def page_header(title, description):
    st.title(title)
    st.caption(description)
    st.divider()


def format_rupees(value):
    return f"₹{float(value or 0):,.2f}"


def show_vendor_card(vendor):
    with st.container(border=True):
        left, right = st.columns([3, 1])
        with left:
            st.markdown(f"**{vendor['name']}**")
            st.caption(f"{vendor['category']} · {vendor['source'] or 'Existing record'}")
            st.write(vendor["address"] or "Address not listed")
            if vendor["phone"]:
                st.write(f"Phone: {vendor['phone']}")
            if vendor["website"]:
                st.write(f"Website: {vendor['website']}")
            if vendor["price_range"]:
                st.write(f"Price range: {vendor['price_range']}")
            if vendor["map_url"]:
                st.markdown(f"[Open vendor/source link]({vendor['map_url']})")
        with right:
            if vendor["rating"] is not None:
                st.metric("Rating", f"{float(vendor['rating']):.1f}/5")
                st.caption(f"{vendor['review_count'] or 0} reviews")
            else:
                st.metric("Rating", "Not provided")
            st.caption(vendor["verification_status"] or "Not verified")
        if vendor["rating_source"]:
            st.caption(
                f"Rating source: {vendor['rating_source']} · "
                f"Checked: {vendor['rating_checked_at'] or 'Date not recorded'}"
            )
            if vendor["rating_source_url"]:
                st.markdown(f"[View rating source]({vendor['rating_source_url']})")
        if vendor["notes"]:
            st.write(vendor["notes"])


# ============================================================
# PAGE: OVERVIEW DASHBOARD
# ============================================================

def page_dashboard():
    page_header(
        "🚀 BizPilot AI",
        "A unified workspace for project planning, vendor research, procurement decisions and execution tracking.",
    )
    projects = get_projects()
    if not projects:
        st.markdown(
            '<div class="hero"><h3>Welcome to BizPilot AI</h3>'
            '<p>Create your first project to begin planning, discovering suppliers, '
            'comparing quotations and tracking execution.</p></div>',
            unsafe_allow_html=True,
        )
        st.info("Use **Create Project** in the sidebar to get started.")
        return

    with db_connection() as conn:
        total_vendors = conn.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
        total_quotes = conn.execute("SELECT COUNT(*) FROM quotations").fetchone()[0]
        total_tasks = conn.execute("SELECT COUNT(*) FROM project_tasks").fetchone()[0]
        active_projects = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE status='Active'"
        ).fetchone()[0]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Projects", len(projects))
    c2.metric("Active projects", active_projects)
    c3.metric("Vendor records", total_vendors)
    c4.metric("Quotations", total_quotes)

    st.subheader("Project portfolio")
    project_rows = []
    for project in projects:
        tasks = get_project_tasks(project["id"])
        completed = sum(1 for task in tasks if task["status"] == "Completed")
        progress = completed / len(tasks) * 100 if tasks else 0
        project_rows.append({
            "Project": project["project_name"],
            "Location": project["location"] or "Not provided",
            "Budget (₹)": float(project["budget"]),
            "Tasks": len(tasks),
            "Progress": f"{progress:.0f}%",
            "Status": project["status"],
        })
    st.dataframe(pd.DataFrame(project_rows), use_container_width=True, hide_index=True)

    selected_id, selected_project = project_selector(
        "Choose a project for a quick snapshot", "dashboard_project"
    )
    if selected_project:
        vendors = get_project_vendors(selected_id)
        quotes = get_project_quotations(selected_id)
        tasks = get_project_tasks(selected_id)
        completed = sum(1 for task in tasks if task["status"] == "Completed")
        overdue = [
            task for task in tasks
            if task["status"] != "Completed" and task["due_date"] < date.today().isoformat()
        ]
        task_cost = sum(float(task["estimated_cost"] or 0) for task in tasks)
        quote_prices = [float(q["quoted_price"]) for q in quotes]

        st.subheader(f"Snapshot: {selected_project['project_name']}")
        a, b, c, d = st.columns(4)
        a.metric("Project budget", format_rupees(selected_project["budget"]))
        b.metric("Vendor records", len(vendors))
        c.metric("Saved quotations", len(quotes))
        d.metric("Overdue tasks", len(overdue))

        progress = completed / len(tasks) if tasks else 0
        st.write("Task completion")
        st.progress(progress)
        st.caption(f"{completed} of {len(tasks)} tasks completed.")

        budget_remaining = float(selected_project["budget"]) - task_cost
        st.write("Estimated task costs")
        st.metric("Remaining against task estimates", format_rupees(budget_remaining))
        st.caption("This uses entered task estimates, not confirmed actual spending.")

        if quote_prices:
            st.metric("Lowest saved quotation", format_rupees(min(quote_prices)))
        if overdue:
            st.warning("Some tasks are past their target dates. Review the task tracker.")
        if not tasks:
            with db_connection() as conn:
                other_task_rows = conn.execute("""
                    SELECT p.id, p.project_name, COUNT(t.id) AS task_count
                    FROM projects p
                    JOIN project_tasks t ON t.project_id = p.id
                    WHERE p.id != ?
                    GROUP BY p.id, p.project_name
                    ORDER BY p.id
                """, (int(selected_id),)).fetchall()
            if other_task_rows:
                locations = ", ".join(
                    f"{row['project_name']} (Project {row['id']}: {row['task_count']} tasks)"
                    for row in other_task_rows
                )
                st.info(
                    "This project has no tasks assigned yet. Existing tasks are saved under: "
                    + locations
                    + ". Open Project Progress and use the task reassignment control if they belong here."
                )

        payments = get_project_payments(selected_id)
        total_paid = sum(float(p["paid_amount"] or 0) for p in payments)
        total_outstanding = sum(
            max(0.0, float(p["total_amount"] or 0) - float(p["paid_amount"] or 0))
            for p in payments
        )
        st.subheader("Payment snapshot")
        pay_a, pay_b, pay_c = st.columns(3)
        pay_a.metric("Payment records", len(payments))
        pay_b.metric("Amount paid", format_rupees(total_paid))
        pay_c.metric("Outstanding", format_rupees(total_outstanding))

        st.caption(
            "Vendor directory records may be manually entered or public map listings. "
            "A listing or rating is not proof of supplier quality or trustworthiness."
        )


# ============================================================
# PAGE: CREATE PROJECT
# ============================================================

def page_create_project():
    page_header(
        "📁 Create Project",
        "Enter the project scope, location and approved budget. These details are reused by the project agents.",
    )
    with st.form("create_project_form", clear_on_submit=True):
        name = st.text_input("Project name", placeholder="Example: New Office Setup")
        location = st.text_input(
            "Project location",
            placeholder="Example: Kakinada, Andhra Pradesh, India",
        )
        requirement = st.text_area(
            "Project requirements",
            placeholder="Describe the work, materials, equipment and services required.",
            height=140,
        )
        budget = st.number_input("Total project budget (₹)", min_value=1.0, value=500000.0, step=10000.0)
        submitted = st.form_submit_button("Create project", type="primary")

    if submitted:
        if not name.strip() or not location.strip() or not requirement.strip():
            st.error("Please complete the project name, location and requirements.")
        else:
            save_project(name.strip(), requirement.strip(), budget, location.strip())
            st.success("Project created successfully.")
            st.rerun()

    st.subheader("Saved projects")
    projects = get_projects()
    if projects:
        for project in projects:
            with st.expander(f"{project['project_name']} · Project {project['id']}"):
                st.write("**Location:**", project["location"] or "Not provided")
                st.write("**Budget:**", format_rupees(project["budget"]))
                st.write("**Requirements:**", project["requirement"])
                st.write("**Status:**", project["status"])
    else:
        st.info("No projects have been created yet.")


# ============================================================
# PAGE: AI PLANNING AND BUDGET VALIDATION
# ============================================================

def page_planning():
    page_header(
        "🤖 AI Project Planning",
        "Generate a structured project plan and review AI-estimated costs against the project budget.",
    )
    project_id, project = project_selector("Select a project", "planning_project")
    if not project:
        return

    st.subheader("Project details")
    st.write(f"**{project['project_name']}** · {project['location']}")
    st.write(project["requirement"])
    st.metric("Approved project budget", format_rupees(project["budget"]))

    if st.button("Generate AI project plan", type="primary"):
        prompt = f"""
Create a practical multi-vendor project plan.
Project: {project['project_name']}
Location: {project['location']}
Requirements: {project['requirement']}
Total budget: ₹{project['budget']:,.2f}

Return:
1. Project understanding
2. Tasks and required vendor categories in a table
3. Budget estimate by category in a table, including contingency if appropriate
4. Risks and assumptions
5. Recommended next steps

Rules:
- Do not invent real vendor names or contact details.
- Estimates must not exceed the total budget.
- Clearly label costs as AI estimates, not supplier quotations.
- Check arithmetic and use simple English.
"""
        try:
            with st.spinner("The planning agent is preparing the plan..."):
                answer = ask_ai(
                    "You are BizPilot AI's careful business project planning assistant.",
                    prompt,
                    max_tokens=2600,
                )
            st.session_state["latest_project_plan"] = answer
            st.session_state["latest_project_plan_id"] = project_id
        except Exception as exc:
            st.error("The AI plan could not be generated.")
            st.caption(str(exc))

    if (
        st.session_state.get("latest_project_plan")
        and st.session_state.get("latest_project_plan_id") == project_id
    ):
        plan = st.session_state["latest_project_plan"]
        st.subheader("Generated project plan")
        st.markdown(plan)

        amounts = [
            float(value.replace(",", ""))
            for value in re.findall(r"(?:₹|Rs\.?\s*)([\d,]+(?:\.\d+)?)", plan, flags=re.I)
        ]
        if amounts:
            estimated_total = sum(amounts)
            # Text extraction can include repeated figures; present it only as a rough scan.
            st.info(
                "Budget figures detected in the AI response are shown for review only. "
                "Check the category table manually because repeated amounts may appear in explanations."
            )
            st.metric("Project budget", format_rupees(project["budget"]))
        st.caption("AI-generated estimates are planning suggestions, not supplier quotations.")


# ============================================================
# PAGE: VENDOR DISCOVERY
# ============================================================

def page_discovery():
    page_header(
        "🔎 Real Vendor Discovery",
        "Search public OpenStreetMap listings around the project location. These are candidate listings, not verified suppliers.",
    )
    project_id, project = project_selector("Select a project", "discovery_project")
    if not project:
        return

    st.write("**Search location:**", project["location"] or "Not provided")
    st.caption("Public map data may be incomplete or outdated. Contact businesses to confirm details.")

    if st.button("Search public vendor listings", type="primary"):
        if not project["location"]:
            st.error("This project has no location.")
        else:
            try:
                with st.spinner("Searching OpenStreetMap..."):
                    found, matched = discover_vendors(project["location"])
                    save_osm_vendors(project_id, found)
                if matched:
                    st.success(f"Search completed near: {matched}")
                    st.write(f"Newly retrieved candidate listings: {len(found)}")
                    st.rerun()
                else:
                    st.warning("The location could not be matched. Check its spelling.")
            except Exception as exc:
                st.error("Vendor discovery could not be completed. The public map service may be busy.")
                st.caption(str(exc))

    vendors = [
        v for v in get_project_vendors(project_id)
        if (v["source"] or "OpenStreetMap") == "OpenStreetMap"
    ]
    st.subheader(f"Saved public listings ({len(vendors)})")
    if vendors:
        selected_category = st.selectbox(
            "Filter by vendor category",
            ["All categories"] + VENDOR_CATEGORIES,
            key="discovery_category",
        )
        for vendor in vendors:
            if selected_category == "All categories" or vendor["category"] == selected_category:
                show_vendor_card(vendor)
    else:
        st.info("No public listings saved for this project yet.")
    st.caption("Map data © OpenStreetMap contributors.")


# ============================================================
# PAGE: MANUAL VENDOR DIRECTORY
# ============================================================

def page_vendor_directory():
    page_header(
        "🏢 Vendor Directory",
        "Add and maintain a structured supplier list. Ratings and review counts must come from a real source you record.",
    )
    project_id, project = project_selector("Select a project", "directory_project")
    if not project:
        return

    st.info(
        "Enter ratings only when you have checked a real source. Leave the rating blank if it is unavailable. "
        "BizPilot does not create or estimate ratings."
    )

    with st.expander("＋ Add a vendor manually", expanded=True):
        with st.form("manual_vendor_form", clear_on_submit=True):
            name = st.text_input("Vendor / business name")
            category = st.selectbox("Category", VENDOR_CATEGORIES)
            address = st.text_input("Address / service area")
            phone = st.text_input("Phone number")
            website = st.text_input("Website URL")
            map_url = st.text_input("Business profile / map URL")
            st.markdown("**Rating details (optional)**")
            rating = st.number_input("Rating out of 5", min_value=0.0, max_value=5.0, value=0.0, step=0.1)
            review_count = st.number_input("Number of reviews", min_value=0, value=0, step=1)
            rating_source = st.text_input("Rating source", placeholder="Example: Google Business Profile")
            rating_source_url = st.text_input("Rating source URL")
            rating_date = st.date_input("Date rating was checked", value=date.today())
            verification = st.selectbox(
                "Verification status",
                ["Not verified", "Contacted", "Details checked", "Documents checked"],
            )
            price_range = st.text_input("Approximate price range (optional)")
            notes = st.text_area("Notes (optional)", placeholder="Services, products, capabilities or follow-up notes")
            save = st.form_submit_button("Save vendor", type="primary")

        if save:
            if not name.strip():
                st.error("Enter the vendor name.")
            elif rating > 0 and not rating_source.strip():
                st.error("If you enter a rating, also enter its source.")
            else:
                add_manual_vendor(project_id, {
                    "name": name.strip(),
                    "category": category,
                    "address": address.strip(),
                    "phone": phone.strip(),
                    "website": website.strip(),
                    "map_url": map_url.strip(),
                    "rating": float(rating) if rating > 0 else None,
                    "review_count": int(review_count) if rating > 0 else None,
                    "rating_source": rating_source.strip(),
                    "rating_source_url": rating_source_url.strip(),
                    "rating_checked_at": rating_date.isoformat() if rating > 0 else "",
                    "verification_status": verification,
                    "price_range": price_range.strip(),
                    "notes": notes.strip(),
                })
                st.success("Vendor saved to the directory.")
                st.rerun()

    vendors = get_project_vendors(project_id)
    st.subheader(f"Directory records ({len(vendors)})")
    if not vendors:
        st.info("No vendor records yet. Add a vendor above or use Real Vendor Discovery.")
        return

    filters = ["All categories"] + VENDOR_CATEGORIES
    category_filter = st.selectbox("Filter category", filters, key="directory_filter")
    source_filter = st.selectbox(
        "Filter source",
        ["All sources", "Manual entry", "OpenStreetMap"],
        key="directory_source_filter",
    )
    for vendor in vendors:
        if category_filter != "All categories" and vendor["category"] != category_filter:
            continue
        source = vendor["source"] or "OpenStreetMap"
        if source_filter != "All sources" and source != source_filter:
            continue
        show_vendor_card(vendor)

    manual_vendors = [v for v in vendors if v["source"] == "Manual entry"]
    if manual_vendors:
        with st.expander("Edit a manually entered vendor"):
            edit_options = {
                f"{v['name']} · ID {v['id']}": v for v in manual_vendors
            }
            chosen = st.selectbox("Choose vendor", list(edit_options.keys()), key="edit_vendor_select")
            current = edit_options[chosen]
            with st.form("edit_vendor_form"):
                edit_name = st.text_input("Name", value=current["name"])
                edit_category = st.selectbox(
                    "Category", VENDOR_CATEGORIES,
                    index=VENDOR_CATEGORIES.index(current["category"])
                    if current["category"] in VENDOR_CATEGORIES else 0,
                )
                edit_address = st.text_input("Address", value=current["address"] or "")
                edit_phone = st.text_input("Phone", value=current["phone"] or "")
                edit_website = st.text_input("Website", value=current["website"] or "")
                edit_map = st.text_input("Profile / map URL", value=current["map_url"] or "")
                current_rating = float(current["rating"] or 0)
                edit_rating = st.number_input(
                    "Rating out of 5", min_value=0.0, max_value=5.0,
                    value=current_rating, step=0.1,
                )
                edit_reviews = st.number_input(
                    "Review count", min_value=0, value=int(current["review_count"] or 0),
                )
                edit_source = st.text_input("Rating source", value=current["rating_source"] or "")
                edit_source_url = st.text_input("Rating source URL", value=current["rating_source_url"] or "")
                edit_date_text = st.text_input("Rating checked date (YYYY-MM-DD)", value=current["rating_checked_at"] or "")
                edit_verification = st.selectbox(
                    "Verification status",
                    ["Not verified", "Contacted", "Details checked", "Documents checked"],
                    index=["Not verified", "Contacted", "Details checked", "Documents checked"].index(
                        current["verification_status"] or "Not verified"
                    ),
                )
                edit_price = st.text_input("Price range", value=current["price_range"] or "")
                edit_notes = st.text_area("Notes", value=current["notes"] or "")
                update = st.form_submit_button("Update vendor")
            if update:
                if not edit_name.strip():
                    st.error("Vendor name cannot be empty.")
                elif edit_rating > 0 and not edit_source.strip():
                    st.error("Enter the rating source or clear the rating.")
                else:
                    update_manual_vendor(current["id"], {
                        "name": edit_name.strip(), "category": edit_category,
                        "address": edit_address.strip(), "phone": edit_phone.strip(),
                        "website": edit_website.strip(), "map_url": edit_map.strip(),
                        "rating": edit_rating if edit_rating > 0 else None,
                        "review_count": edit_reviews if edit_rating > 0 else None,
                        "rating_source": edit_source.strip(),
                        "rating_source_url": edit_source_url.strip(),
                        "rating_checked_at": edit_date_text.strip(),
                        "verification_status": edit_verification,
                        "price_range": edit_price.strip(), "notes": edit_notes.strip(),
                    })
                    st.success("Vendor updated.")
                    st.rerun()


# ============================================================
# PAGE: QUOTATION COMPARISON
# ============================================================

def page_quotations():
    page_header(
        "⚖️ Quotation Comparison",
        "Save supplier quotations and compare the entered price and delivery time. A public map listing is not a quotation.",
    )
    project_id, project = project_selector("Select a project", "quotation_project")
    if not project:
        return

    directory_vendors = get_project_vendors(project_id)
    vendor_names = sorted({v["name"] for v in directory_vendors if v["name"]})
    with st.form("quotation_entry_form", clear_on_submit=True):
        vendor_mode = st.radio(
            "Vendor name",
            ["Choose from directory", "Enter manually"],
            horizontal=True,
        )
        if vendor_mode == "Choose from directory" and vendor_names:
            vendor_name = st.selectbox("Select vendor", vendor_names)
        else:
            vendor_name = st.text_input("Vendor name")
        category = st.selectbox("Quotation category", VENDOR_CATEGORIES)
        price = st.number_input("Quoted price (₹)", min_value=1.0, step=500.0)
        delivery = st.number_input("Delivery time (days)", min_value=0, max_value=3650, step=1)
        payment = st.text_input("Payment terms", placeholder="Example: 30% advance, balance after installation")
        notes = st.text_area(
            "Other quotation details",
            placeholder="Warranty, model/specifications, GST, transport, installation, quote validity...",
        )
        submit = st.form_submit_button("Save quotation", type="primary")

    if submit:
        if not vendor_name.strip():
            st.error("Enter or select a vendor name.")
        else:
            save_quotation(project_id, vendor_name.strip(), category, price, delivery, payment.strip(), notes.strip())
            st.success("Quotation saved.")
            st.rerun()

    quotes = get_project_quotations(project_id)
    st.subheader(f"Saved quotations ({len(quotes)})")
    if not quotes:
        st.info("Add at least two quotations in the same category to compare suppliers.")
        return

    category_filter = st.selectbox(
        "Choose category to compare",
        sorted({q["category"] for q in quotes}),
        key="quote_category_filter",
    )
    selected_quotes = [q for q in quotes if q["category"] == category_filter]
    quote_table = [{
        "Vendor": q["vendor_name"],
        "Category": q["category"],
        "Price (₹)": float(q["quoted_price"]),
        "Delivery (days)": int(q["delivery_days"]),
        "Payment terms": q["payment_terms"] or "Not provided",
        "Notes": q["notes"] or "Not provided",
    } for q in selected_quotes]
    st.dataframe(pd.DataFrame(quote_table), use_container_width=True, hide_index=True)

    if len(selected_quotes) < 2:
        st.info("Add one more quotation in this category to compare.")
        return

    low_price = min(float(q["quoted_price"]) for q in selected_quotes)
    fastest = min(int(q["delivery_days"]) for q in selected_quotes)
    scored = []
    for q in selected_quotes:
        p = float(q["quoted_price"])
        days = int(q["delivery_days"])
        p_score = (low_price / p) * 70
        d_score = 30 if days == 0 else ((fastest / days) * 30 if fastest else 0)
        scored.append({
            "Vendor": q["vendor_name"],
            "Price (₹)": p,
            "Delivery (days)": days,
            "Price score": round(p_score, 1),
            "Delivery score": round(d_score, 1),
            "Comparison score / 100": round(p_score + d_score, 1),
        })
    scored.sort(key=lambda x: x["Comparison score / 100"], reverse=True)
    st.subheader("Price and delivery ranking")
    st.dataframe(pd.DataFrame(scored), use_container_width=True, hide_index=True)
    st.caption("Scoring: 70% price and 30% delivery speed. This does not measure quality or supplier reliability.")

    if st.button("Generate AI quotation explanation"):
        prompt = f"""
Project: {project['project_name']}
Requirements: {project['requirement']}
Category: {category_filter}
Project budget: ₹{project['budget']}
Quotation data and calculated scores:
{json.dumps(scored, ensure_ascii=False, indent=2)}

Explain the ranking, trade-offs and missing information to verify.
Do not invent vendor facts, quality ratings, warranties or hidden charges.
Do not call any vendor verified or trustworthy.
"""
        try:
            with st.spinner("Reviewing quotations..."):
                st.markdown(ask_ai(
                    "You are a cautious procurement comparison assistant.",
                    prompt,
                    max_tokens=1400,
                ))
        except Exception as exc:
            st.error("AI comparison could not be generated.")
            st.caption(str(exc))


# ============================================================
# PAGE: RISK DETECTION
# ============================================================

def page_risks():
    page_header(
        "🛡️ Quotation Risk Detection",
        "Screen saved quotations for missing payment, warranty, specification and delivery information.",
    )
    project_id, project = project_selector("Select a project", "risk_project")
    if not project:
        return
    quotes = get_project_quotations(project_id)
    if not quotes:
        st.info("Save quotations first.")
        return

    category = st.selectbox("Quotation category", sorted({q["category"] for q in quotes}), key="risk_category")
    selected = [q for q in quotes if q["category"] == category]
    report = []
    detailed = []
    for quote in selected:
        risks = detect_quotation_risks(quote, project)
        report.append({
            "Vendor": quote["vendor_name"],
            "Price (₹)": float(quote["quoted_price"]),
            "Delivery (days)": int(quote["delivery_days"]),
            "Risk level": risk_level(risks),
            "Alerts": len(risks),
        })
        detailed.append((quote, risks))

    st.dataframe(pd.DataFrame(report), use_container_width=True, hide_index=True)
    for quote, risks in detailed:
        with st.expander(f"{quote['vendor_name']} · {risk_level(risks)} risk · {len(risks)} alerts"):
            if not risks:
                st.success("No rule-based warning was found in the entered details. This is not vendor verification.")
            for item in risks:
                if item["level"] == "High":
                    st.error(f"{item['level']} — {item['area']}: {item['finding']}")
                elif item["level"] == "Medium":
                    st.warning(f"{item['level']} — {item['area']}: {item['finding']}")
                else:
                    st.info(f"{item['level']} — {item['area']}: {item['finding']}")
                st.write("Recommended action:", item["action"])

    if st.button("Generate AI risk explanation"):
        payload = [{
            "vendor": q["vendor_name"],
            "price": float(q["quoted_price"]),
            "payment_terms": q["payment_terms"] or "Not provided",
            "notes": q["notes"] or "Not provided",
            "risks": risks,
        } for q, risks in detailed]
        prompt = f"""
Project: {project['project_name']}
Requirements: {project['requirement']}
Risk findings:
{json.dumps(payload, ensure_ascii=False, indent=2)}

Explain the most important gaps and practical next steps.
Distinguish missing information from proven problems. Do not claim a vendor is fraudulent,
unsafe or trustworthy. Use only the supplied data.
"""
        try:
            with st.spinner("Preparing risk explanation..."):
                st.markdown(ask_ai(
                    "You are a cautious procurement risk assistant.",
                    prompt,
                    max_tokens=1400,
                ))
        except Exception as exc:
            st.error("AI risk explanation could not be generated.")
            st.caption(str(exc))


# ============================================================
# PAGE: VENDOR DECISION SUPPORT
# ============================================================

def page_decisions():
    page_header(
        "🧠 Vendor Decision Support",
        "Create a provisional shortlist using quotation price, delivery speed and rule-based quotation risk findings.",
    )
    project_id, project = project_selector("Select a project", "decision_project")
    if not project:
        return
    quotes = get_project_quotations(project_id)
    if not quotes:
        st.info("Save quotations first.")
        return
    category = st.selectbox("Category", sorted({q["category"] for q in quotes}), key="decision_category")
    selected = [q for q in quotes if q["category"] == category]
    if len(selected) < 2:
        st.info("At least two quotations in the same category are needed.")
        return

    results = calculate_vendor_scores(selected, project)
    st.caption(
        "Combined score = 70% price/delivery comparison score + 30% risk score. "
        "Risk penalties: High 20, Medium 8, Low 2 points per alert, capped at 100."
    )
    display = [{k: v for k, v in row.items() if k != "risks"} for row in results]
    st.dataframe(pd.DataFrame(display), use_container_width=True, hide_index=True)

    winner = results[0]
    st.success(
        f"Provisional top-ranked option: {winner['Vendor']} "
        f"({winner['Combined score']}/100)"
    )
    st.write("Before making a purchase, verify identity, product specifications, warranty, taxes, payment terms, delivery and references.")
    for row in results:
        with st.expander(f"{row['Vendor']} · {row['Combined score']}/100"):
            for risk in row["risks"]:
                st.write(f"- **{risk['level']} — {risk['area']}:** {risk['action']}")
            if not row["risks"]:
                st.write("No rule-based alert found in the entered details.")

    if st.button("Generate AI vendor decision explanation"):
        prompt = f"""
Project: {project['project_name']}
Requirements: {project['requirement']}
Category: {category}
Scored quotation data:
{json.dumps(results, ensure_ascii=False, indent=2)}

Explain which vendor ranks first under the supplied scoring method and why.
Compare price, delivery and detected risks. List questions to resolve before ordering.
Do not invent vendor facts, ratings, warranties or references. Do not change scores.
Call the result a provisional recommendation, not an instruction to purchase.
"""
        try:
            with st.spinner("Evaluating vendor trade-offs..."):
                st.markdown(ask_ai(
                    "You are a cautious vendor decision-support assistant.",
                    prompt,
                    max_tokens=1500,
                ))
        except Exception as exc:
            st.error("AI decision explanation could not be generated.")
            st.caption(str(exc))


# ============================================================
# PAGE: TASK TRACKER
# ============================================================

def page_tasks():
    page_header(
        "📅 Project Execution & Progress",
        "Create tasks, assign target dates, update task status and identify overdue work.",
    )
    project_id, project = project_selector("Select a project", "tasks_project")
    if not project:
        return

    with st.form("new_task_form", clear_on_submit=True):
        task_name = st.text_input("Task name", placeholder="Example: Install office computers")
        category = st.selectbox("Responsible vendor category", ["Not assigned"] + VENDOR_CATEGORIES)
        cost = st.number_input("Estimated task cost (₹)", min_value=0.0, step=500.0)
        dependency = st.text_input("Dependency (optional)", placeholder="Example: Complete wiring first")
        due = st.date_input("Target completion date")
        notes = st.text_area("Task notes")
        add = st.form_submit_button("Add task", type="primary")
    if add:
        if not task_name.strip():
            st.error("Enter a task name.")
        else:
            add_task(
                project_id, task_name.strip(),
                "" if category == "Not assigned" else category,
                cost, dependency.strip(), due.isoformat(), notes.strip(),
            )
            st.success("Task added.")
            st.rerun()

    tasks = get_project_tasks(project_id)
    if not tasks:
        st.info("No tasks yet. Add your first task above.")
        return

    today = date.today().isoformat()
    completed = sum(1 for task in tasks if task["status"] == "Completed")
    in_progress = sum(1 for task in tasks if task["status"] == "In Progress")
    blocked = sum(1 for task in tasks if task["status"] == "Blocked")
    overdue = [
        task for task in tasks
        if task["status"] != "Completed" and task["due_date"] and task["due_date"] < today
    ]
    progress = completed / len(tasks)

    a, b, c, d = st.columns(4)
    a.metric("Total tasks", len(tasks))
    b.metric("Completed", completed)
    c.metric("In progress", in_progress)
    d.metric("Overdue", len(overdue))
    st.progress(progress)
    st.caption(f"Overall completion: {progress * 100:.0f}%")
    if blocked:
        st.warning(f"{blocked} task(s) are blocked.")
    if overdue:
        st.error(f"{len(overdue)} task(s) are overdue.")
    else:
        st.success("No overdue tasks based on entered dates and statuses.")

    rows = [{
        "Task": t["task_name"],
        "Category": t["vendor_category"] or "Not assigned",
        "Estimated cost (₹)": float(t["estimated_cost"] or 0),
        "Due date": t["due_date"],
        "Status": t["status"],
        "Dependency": t["dependency"] or "—",
    } for t in tasks]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    st.subheader("Update task progress")
    all_projects = get_projects()
    project_targets = {
        f"{p['project_name']} · Project {p['id']}": int(p["id"])
        for p in all_projects
    }

    for task in tasks:
        with st.expander(f"{task['task_name']} · {task['status']}"):
            with st.form(f"task_update_{task['id']}"):
                status = st.selectbox(
                    "Status", TASK_STATUSES,
                    index=TASK_STATUSES.index(task["status"])
                    if task["status"] in TASK_STATUSES else 0,
                    key=f"status_{task['id']}",
                )
                task_notes = st.text_area(
                    "Progress notes", value=task["notes"] or "",
                    key=f"notes_{task['id']}",
                )
                save = st.form_submit_button("Save update")
            if save:
                update_task(task["id"], status, task_notes.strip())
                st.success("Task updated.")
                st.rerun()

            current_target_label = next(
                (label for label, pid in project_targets.items() if pid == project_id),
                list(project_targets.keys())[0],
            )
            other_target_labels = [
                label for label, pid in project_targets.items() if pid != project_id
            ]
            if other_target_labels:
                with st.form(f"move_task_{task['id']}"):
                    target_label = st.selectbox(
                        "Move this task to another project",
                        other_target_labels,
                        key=f"move_target_{task['id']}",
                    )
                    move = st.form_submit_button("Move task")
                if move:
                    move_task_to_project(task["id"], project_targets[target_label])
                    st.success(f"Task moved to {target_label}.")
                    st.rerun()

    if overdue and st.button("Generate AI delay recovery suggestions"):
        payload = [{
            "task": t["task_name"], "due_date": t["due_date"],
            "status": t["status"], "dependency": t["dependency"],
            "notes": t["notes"],
        } for t in overdue]
        prompt = f"""
Project: {project['project_name']}
Overdue tasks:
{json.dumps(payload, ensure_ascii=False, indent=2)}
Suggest practical recovery actions in priority order. Do not invent causes,
blame vendors or promise new completion dates. Use simple English.
"""
        try:
            with st.spinner("Preparing recovery suggestions..."):
                st.markdown(ask_ai(
                    "You are a cautious project coordination assistant.",
                    prompt,
                    max_tokens=1200,
                ))
        except Exception as exc:
            st.error("AI delay suggestions could not be generated.")
            st.caption(str(exc))


# ============================================================
# PAGE: PAYMENT TRACKING
# ============================================================

def page_payments():
    page_header(
        "💳 Payment Tracking",
        "Record vendor payments, monitor pending balances and track payment due dates for each project.",
    )
    project_id, project = project_selector("Select a project", "payments_project")
    if not project:
        return

    st.subheader(f"Payment ledger · {project['project_name']}")
    with st.form("new_payment_form", clear_on_submit=True):
        col1, col2 = st.columns(2)
        with col1:
            vendor_name = st.text_input("Vendor / payee name", placeholder="Example: ABC Computers")
            description = st.text_input("Payment purpose", placeholder="Example: 5 desktop computers")
            total_amount = st.number_input("Total amount (₹)", min_value=1.0, step=500.0)
            paid_amount = st.number_input("Amount already paid (₹)", min_value=0.0, step=500.0)
        with col2:
            due_date = st.date_input("Payment due date")
            payment_method = st.selectbox(
                "Payment method", ["Not recorded", "UPI", "Bank transfer", "Cash", "Cheque", "Card", "Other"]
            )
            reference_number = st.text_input("Transaction / reference ID (optional)")
            notes = st.text_area("Notes (optional)")
        submitted = st.form_submit_button("Add payment record", type="primary")

    if submitted:
        if not vendor_name.strip():
            st.error("Enter the vendor or payee name.")
        elif total_amount <= 0:
            st.error("Total amount must be greater than zero.")
        elif paid_amount > total_amount:
            st.error("Amount paid cannot be greater than the total amount.")
        else:
            add_payment(
                project_id, vendor_name.strip(), description.strip(), total_amount,
                paid_amount, due_date.isoformat(), payment_method,
                reference_number.strip(), notes.strip(),
            )
            st.success("Payment record saved.")
            st.rerun()

    payments = get_project_payments(project_id)
    today = date.today().isoformat()
    total_amount_sum = sum(float(p["total_amount"] or 0) for p in payments)
    paid_sum = sum(float(p["paid_amount"] or 0) for p in payments)
    outstanding_sum = sum(
        max(0.0, float(p["total_amount"] or 0) - float(p["paid_amount"] or 0))
        for p in payments
    )
    overdue_count = sum(1 for p in payments if payment_status(p, today) == "Overdue")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Payment records", len(payments))
    m2.metric("Total committed", format_rupees(total_amount_sum))
    m3.metric("Amount paid", format_rupees(paid_sum))
    m4.metric("Outstanding balance", format_rupees(outstanding_sum))
    if overdue_count:
        st.warning(f"{overdue_count} payment record(s) are overdue. Review the due dates and balances.")

    if not payments:
        st.info("No payment records yet. Add the first record using the form above.")
        return

    rows = []
    for payment in payments:
        balance = max(0.0, float(payment["total_amount"] or 0) - float(payment["paid_amount"] or 0))
        rows.append({
            "Vendor": payment["vendor_name"],
            "Purpose": payment["description"] or "—",
            "Total (₹)": float(payment["total_amount"] or 0),
            "Paid (₹)": float(payment["paid_amount"] or 0),
            "Balance (₹)": balance,
            "Due date": payment["due_date"] or "Not set",
            "Status": payment_status(payment, today),
            "Method": payment["payment_method"] or "Not recorded",
        })
    st.subheader("Payment status overview")
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    st.subheader("Update a payment")
    payment_labels = {
        f"{p['vendor_name']} · {p['description'] or 'Payment'} · Record {p['id']}": p
        for p in payments
    }
    selected_label = st.selectbox("Choose payment record", list(payment_labels.keys()))
    selected_payment = payment_labels[selected_label]
    with st.form(f"update_payment_{selected_payment['id']}"):
        new_paid = st.number_input(
            "Updated amount paid (₹)", min_value=0.0,
            max_value=float(selected_payment["total_amount"] or 0),
            value=min(float(selected_payment["paid_amount"] or 0), float(selected_payment["total_amount"] or 0)),
            step=500.0,
        )
        new_method = st.selectbox(
            "Payment method", ["Not recorded", "UPI", "Bank transfer", "Cash", "Cheque", "Card", "Other"],
            index=( ["Not recorded", "UPI", "Bank transfer", "Cash", "Cheque", "Card", "Other"].index(selected_payment["payment_method"])
                    if selected_payment["payment_method"] in ["Not recorded", "UPI", "Bank transfer", "Cash", "Cheque", "Card", "Other"] else 0 )
        )
        new_reference = st.text_input("Transaction / reference ID", value=selected_payment["reference_number"] or "")
        new_notes = st.text_area("Notes", value=selected_payment["notes"] or "")
        update = st.form_submit_button("Save payment update", type="primary")
    if update:
        update_payment(selected_payment["id"], new_paid, new_method, new_reference.strip(), new_notes.strip())
        st.success("Payment details updated.")
        st.rerun()

    st.caption(
        "Statuses are calculated from total amount, amount paid and due date: "
        "Paid, Partially Paid, Pending or Overdue. Keep transaction references for your records."
    )


# ============================================================
# BUSINESS HUB: DOCUMENTS AND REPORTS
# ============================================================

def page_documents():
    page_header(
        "📁 Document Center",
        "Keep project quotations, invoices, bills and supporting files together.",
    )
    project_id, project = project_selector("Select a project", "documents_project")
    if not project:
        return

    st.subheader(f"Upload documents · {project['project_name']}")
    uploaded = st.file_uploader(
        "Choose a document",
        type=["pdf", "doc", "docx", "xls", "xlsx", "csv", "txt", "png", "jpg", "jpeg"],
        help="Maximum file size is controlled by your Streamlit configuration. Avoid uploading passwords or confidential personal information.",
    )
    col1, col2 = st.columns(2)
    with col1:
        doc_type = st.selectbox("Document type", ["Quotation", "Invoice", "Bill / Receipt", "Agreement", "Warranty", "Other"])
    with col2:
        vendor_name = st.text_input("Related vendor (optional)")
    if st.button("Save document", type="primary", disabled=uploaded is None):
        try:
            upload_dir = BASE_DIR / "uploads" / f"project_{int(project_id)}"
            upload_dir.mkdir(parents=True, exist_ok=True)
            original_name = Path(uploaded.name).name
            safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original_name).stem).strip("._") or "document"
            suffix = Path(original_name).suffix.lower()
            stored_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}_{safe_stem}{suffix}"
            destination = upload_dir / stored_name
            destination.write_bytes(uploaded.getvalue())
            save_document_record(project_id, original_name, doc_type, vendor_name.strip(), str(destination))
            st.success("Document saved to this project.")
            st.rerun()
        except Exception as exc:
            st.error("The document could not be saved.")
            st.caption(str(exc))

    docs = get_project_documents(project_id)
    st.subheader(f"Saved project documents ({len(docs)})")
    if not docs:
        st.info("No documents uploaded for this project yet.")
        return
    for doc in docs:
        with st.container(border=True):
            c1, c2, c3 = st.columns([3, 1, 1])
            with c1:
                st.markdown(f"**{doc['document_name']}**")
                st.caption(f"{doc['document_type']} · {doc['vendor_name'] or 'No vendor linked'} · Uploaded {doc['uploaded_at']}")
            path = Path(doc["file_path"])
            with c2:
                if path.is_file():
                    st.download_button(
                        "Download", data=path.read_bytes(), file_name=doc["document_name"],
                        key=f"download_document_{doc['id']}", use_container_width=True,
                    )
                else:
                    st.warning("File missing")
            with c3:
                st.caption(path.suffix.upper().lstrip(".") or "FILE")


def page_reports():
    page_header(
        "📊 Project Reports",
        "Create downloadable project summaries in Excel and PDF using the records currently saved in BizPilot AI.",
    )
    project_id, project = project_selector("Select a project", "reports_project")
    if not project:
        return
    data = get_report_data(project_id)
    vendors, quotes, tasks, payments = (data[k] for k in ("vendors", "quotations", "tasks", "payments"))
    budget = float(project["budget"] or 0)
    quoted_total = sum(float(q["quoted_price"] or 0) for q in quotes)
    committed = sum(float(x["total_amount"] or 0) for x in payments)
    paid = sum(float(x["paid_amount"] or 0) for x in payments)
    completed = sum(1 for t in tasks if t["status"] == "Completed")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Project budget", format_rupees(budget))
    m2.metric("Vendor records", len(vendors))
    m3.metric("Quotations", len(quotes))
    m4.metric("Task completion", f"{completed}/{len(tasks)}")
    st.caption("Reports include only information saved in this project. Public directory listings are not verified suppliers, and missing ratings remain blank.")

    def frame(rows):
        return pd.DataFrame([dict(row) for row in rows]) if rows else pd.DataFrame()

    summary = pd.DataFrame([
        {"Metric": "Project", "Value": project["project_name"]},
        {"Metric": "Location", "Value": project["location"] if "location" in project.keys() else ""},
        {"Metric": "Budget (INR)", "Value": budget},
        {"Metric": "Vendor records", "Value": len(vendors)},
        {"Metric": "Quotation records", "Value": len(quotes)},
        {"Metric": "Total quoted (INR)", "Value": quoted_total},
        {"Metric": "Task count", "Value": len(tasks)},
        {"Metric": "Completed tasks", "Value": completed},
        {"Metric": "Payments committed (INR)", "Value": committed},
        {"Metric": "Payments paid (INR)", "Value": paid},
        {"Metric": "Payments outstanding (INR)", "Value": max(0, committed-paid)},
        {"Metric": "Generated at", "Value": datetime.now().strftime("%Y-%m-%d %H:%M")},
    ])

    col_a, col_b = st.columns(2)
    with col_a:
        excel_buffer = BytesIO()
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            summary.to_excel(writer, sheet_name="Summary", index=False)
            frame(vendors).to_excel(writer, sheet_name="Vendors", index=False)
            frame(quotes).to_excel(writer, sheet_name="Quotations", index=False)
            frame(tasks).to_excel(writer, sheet_name="Tasks", index=False)
            frame(payments).to_excel(writer, sheet_name="Payments", index=False)
        st.download_button(
            "⬇️ Download Excel report", data=excel_buffer.getvalue(),
            file_name=f"BizPilot_{re.sub(r'[^A-Za-z0-9_-]+', '_', project['project_name'])}_Report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary", use_container_width=True,
        )
    with col_b:
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
            pdf_buffer = BytesIO()
            doc = SimpleDocTemplate(pdf_buffer, pagesize=A4, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
            styles = getSampleStyleSheet()
            story = [Paragraph("BizPilot AI — Project Report", styles["Title"]), Spacer(1, 10), Paragraph(project["project_name"], styles["Heading2"]), Spacer(1, 8)]
            summary_rows = [["Metric", "Value"]] + [[str(r["Metric"]), str(r["Value"])] for _, r in summary.iterrows()]
            table = Table(summary_rows, colWidths=[220, 260], repeatRows=1)
            table.setStyle(TableStyle([
                ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#17365f")),
                ("TEXTCOLOR", (0,0), (-1,0), colors.white),
                ("GRID", (0,0), (-1,-1), .4, colors.HexColor("#9aaac0")),
                ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.whitesmoke, colors.HexColor("#edf3fa")]),
                ("PADDING", (0,0), (-1,-1), 6),
            ]))
            story.append(table)
            story.append(Spacer(1, 14))
            story.append(Paragraph("Vendor Directory", styles["Heading2"]))
            vendor_rows = [["Vendor", "Category", "Rating", "Verification"]]
            vendor_rows += [[str(v["name"]), str(v["category"] or ""), str(v["rating"] if v["rating"] is not None else "Not recorded"), str(v["verification_status"] or "Not verified")] for v in vendors]
            if len(vendor_rows) == 1: vendor_rows.append(["No vendor records", "", "", ""])
            vt = Table(vendor_rows, repeatRows=1)
            vt.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#167d89")), ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("GRID", (0,0), (-1,-1), .35, colors.grey), ("FONTSIZE", (0,0), (-1,-1), 8), ("VALIGN", (0,0), (-1,-1), "TOP")]))
            story.append(vt)
            story.append(Spacer(1, 12))
            story.append(Paragraph("Quotation, task and payment details are available in the Excel workbook.", styles["BodyText"]))
            doc.build(story)
            st.download_button(
                "⬇️ Download PDF report", data=pdf_buffer.getvalue(),
                file_name=f"BizPilot_{re.sub(r'[^A-Za-z0-9_-]+', '_', project['project_name'])}_Report.pdf",
                mime="application/pdf", use_container_width=True,
            )
        except ImportError:
            st.warning("PDF export requires reportlab. Install it with: pip install reportlab")


# ============================================================
# SIDEBAR NAVIGATION
# ============================================================

def _select_workspace_navigation():
    st.session_state["last_navigation"] = "workspace"


def _select_business_hub_navigation():
    st.session_state["last_navigation"] = "hub"


if "last_navigation" not in st.session_state:
    st.session_state["last_navigation"] = "workspace"

with st.sidebar:
    st.markdown("# 🚀 BizPilot AI")
    st.caption("Project & Vendor Intelligence")
    st.divider()
    st.markdown("### WORKSPACE")
    workspace_page = st.radio(
        "WORKSPACE",
        [
            "Overview Dashboard",
            "Create Project",
            "AI Project Planning",
            "Real Vendor Discovery",
            "Quotation Comparison",
            "Risk Detection",
            "Vendor Decision Support",
            "Project Progress",
            "Payment Tracking",
        ],
        label_visibility="collapsed",
        key="workspace_navigation",
        on_change=_select_workspace_navigation,
    )
    st.divider()
    st.markdown("### 🧰 BUSINESS HUB")
    hub_page = st.radio(
        "BUSINESS HUB",
        ["Vendor Profiles", "Document Center", "Project Reports"],
        label_visibility="collapsed",
        key="business_hub_navigation",
        on_change=_select_business_hub_navigation,
    )
    st.divider()
    st.caption("Data is stored locally in app/bizpilot.db.")
    st.caption("AI explanations require your existing GROQ_API_KEY in .env.")
    st.caption("Public map listings are not verified suppliers.")

PAGES = {
    "Overview Dashboard": page_dashboard,
    "Create Project": page_create_project,
    "AI Project Planning": page_planning,
    "Real Vendor Discovery": page_discovery,
    "Quotation Comparison": page_quotations,
    "Risk Detection": page_risks,
    "Vendor Decision Support": page_decisions,
    "Project Progress": page_tasks,
    "Payment Tracking": page_payments,
    "Vendor Profiles": page_vendor_directory,
    "Document Center": page_documents,
    "Project Reports": page_reports,
}

# Follow whichever sidebar group the user most recently selected.
page = hub_page if st.session_state["last_navigation"] == "hub" else workspace_page
PAGES[page]()

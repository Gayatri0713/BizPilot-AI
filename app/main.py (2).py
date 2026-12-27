import streamlit as st
import sqlite3
import os
import re
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path
from dotenv import load_dotenv
from groq import Groq

# ---------------- CONFIGURATION ----------------

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "bizpilot.db"

load_dotenv(BASE_DIR.parent / ".env")

OSM_USER_AGENT = "BizPilotAI/1.0 (local project vendor discovery app)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"


# ---------------- DATABASE ----------------

def create_database():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_name TEXT NOT NULL,
            requirement TEXT NOT NULL,
            budget REAL NOT NULL,
            status TEXT DEFAULT 'Active'
        )
    """)

    cursor.execute("PRAGMA table_info(projects)")
    columns = [column[1] for column in cursor.fetchall()]
    if "location" not in columns:
        cursor.execute("ALTER TABLE projects ADD COLUMN location TEXT DEFAULT ''")

    cursor.execute("""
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

    conn.commit()
    conn.close()


def save_project(name, requirement, budget, location):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        INSERT INTO projects (project_name, requirement, budget, location)
        VALUES (?, ?, ?, ?)
    """, (name, requirement, budget, location))
    conn.commit()
    conn.close()


def get_projects():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    projects = conn.execute("SELECT * FROM projects ORDER BY id DESC").fetchall()
    conn.close()
    return projects


def get_vendor_count():
    conn = sqlite3.connect(DB_PATH)
    count = conn.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
    conn.close()
    return count


def get_project_vendors(project_id):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM vendors WHERE project_id = ? ORDER BY category, name",
        (project_id,)
    ).fetchall()
    conn.close()
    return rows


def save_vendors(project_id, vendors):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM vendors WHERE project_id = ?", (project_id,))

    for vendor in vendors:
        cursor.execute("""
            INSERT OR IGNORE INTO vendors
            (project_id, osm_type, osm_id, name, category, address,
             phone, website, latitude, longitude, map_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            project_id,
            vendor["osm_type"],
            vendor["osm_id"],
            vendor["name"],
            vendor["category"],
            vendor["address"],
            vendor["phone"],
            vendor["website"],
            vendor["latitude"],
            vendor["longitude"],
            vendor["map_url"]
        ))

    conn.commit()
    conn.close()


# ---------------- AI PLANNING AGENT ----------------

def generate_project_plan(project):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY not found. Check your .env file.")

    client = Groq(api_key=api_key)
    prompt = f"""
You are the BizPilot AI Planning Agent.
Analyze this business project and create a practical multi-vendor project plan.

Project name: {project['project_name']}
Project location: {project['location']}
Requirements: {project['requirement']}
Total budget: Rs. {project['budget']}

Return these sections:
1. PROJECT UNDERSTANDING
2. REQUIRED TASKS AND VENDOR CATEGORIES
   Create a table: Task | Required vendor category | Estimated cost in Rs. | Task dependency
3. BUDGET SUMMARY
   Create a markdown table: Category | Estimated Cost (Rs.)
   Include all categories and contingency if needed. Make sure category estimates add up correctly.
   Clearly label amounts as AI estimates, not quotations.
4. PROJECT RISKS
5. NEXT STEPS

Important:
- Do not invent real vendor names or contact details.
- Do not exceed the customer's total budget.
- Use simple, clear English.
- Check your arithmetic carefully.
"""
    response = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[
            {"role": "system", "content": "You are an expert business project planning assistant."},
            {"role": "user", "content": prompt}
        ],
        temperature=0.2,
        max_completion_tokens=3000
    )
    return response.choices[0].message.content


# ---------------- BUDGET VALIDATOR ----------------

def extract_budget_costs(plan):
    costs = []
    contingency_cost = 0
    stated_total = None
    in_budget_summary = False

    for line in plan.splitlines():
        if "budget summary" in line.lower():
            in_budget_summary = True
            continue
        if not in_budget_summary:
            continue
        if re.match(r"^\s*\d+\.\s+", line):
            break
        if not line.strip().startswith("|"):
            continue

        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        if len(cells) < 2:
            continue

        category = cells[0].replace("*", "").strip()
        cost_text = cells[1].replace("*", "").strip()
        if not category or "category" in category.lower():
            continue
        if not cost_text or set(cost_text.replace("-", "").strip()) == set():
            continue

        match = re.fullmatch(
            r"(?:₹|Rs\.?\s*)?([\d,]+(?:\.\d+)?)",
            cost_text,
            flags=re.IGNORECASE
        )
        if not match:
            continue

        amount = float(match.group(1).replace(",", ""))
        if "total" in category.lower():
            stated_total = amount
            continue

        costs.append(amount)
        if "contingency" in category.lower():
            contingency_cost += amount

    return costs, contingency_cost, stated_total


# ---------------- REAL VENDOR DISCOVERY ----------------

def geocode_location(location):
    """Convert the user-entered project location into coordinates."""
    params = urllib.parse.urlencode({
        "q": location,
        "format": "jsonv2",
        "limit": 1
    })
    request = urllib.request.Request(
        f"{NOMINATIM_URL}?{params}",
        headers={"User-Agent": OSM_USER_AGENT}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        results = json.loads(response.read().decode("utf-8"))

    if not results:
        return None

    return float(results[0]["lat"]), float(results[0]["lon"]), results[0].get("display_name", location)


def category_from_tags(tags):
    """Map OpenStreetMap tags to the vendor categories BizPilot needs."""
    shop = tags.get("shop", "")
    office = tags.get("office", "")
    craft = tags.get("craft", "")
    service = tags.get("service", "")

    if shop == "furniture":
        return "Furniture suppliers"
    if shop in ("computer", "electronics"):
        return "Computer and electronics suppliers"
    if shop == "security" or craft == "security":
        return "CCTV and security providers"
    if shop in ("electrical", "hardware") or craft in ("electrician", "electrical"):
        return "Electrical shops and contractors"
    if office in ("telecommunication", "telecommunications") or service == "internet":
        return "Internet and telecom providers"
    if shop == "mobile_phone":
        return "Internet and telecom providers"
    return None


def discover_vendors(location, radius_m=20000):
    """Find candidate business listings in the requested categories."""
    coordinates = geocode_location(location)
    if not coordinates:
        return [], None

    latitude, longitude, matched_location = coordinates

    # Broader tags improve coverage, but every result is still a public map listing.
    query = f"""
    [out:json][timeout:90];
    (
      nwr(around:{radius_m},{latitude},{longitude})[\"shop\"~\"^(furniture|computer|electronics|security|electrical|hardware|mobile_phone)$\"];
      nwr(around:{radius_m},{latitude},{longitude})[\"office\"~\"^(telecommunication|telecommunications)$\"];
      nwr(around:{radius_m},{latitude},{longitude})[\"craft\"~\"^(security|electrician|electrical)$\"];
      nwr(around:{radius_m},{latitude},{longitude})[\"service\"=\"internet\"];
    );
    out center tags;
    """

    request = urllib.request.Request(
        OVERPASS_URL,
        data=urllib.parse.urlencode({"data": query}).encode("utf-8"),
        headers={
            "User-Agent": OSM_USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded"
        },
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=100) as response:
        data = json.loads(response.read().decode("utf-8"))

    vendors = []
    seen_places = set()

    for element in data.get("elements", []):
        tags = element.get("tags", {})
        category = category_from_tags(tags)
        name = tags.get("name") or tags.get("brand")
        if not category or not name:
            continue

        osm_type = element.get("type", "")
        osm_id = str(element.get("id", ""))
        center = element.get("center", {})
        lat = element.get("lat", center.get("lat"))
        lon = element.get("lon", center.get("lon"))

        # Remove duplicate map objects for the same named business at the same location.
        place_key = (
            name.strip().casefold(),
            category,
            round(float(lat), 4) if lat is not None else None,
            round(float(lon), 4) if lon is not None else None
        )
        if place_key in seen_places:
            continue
        seen_places.add(place_key)

        address_parts = [
            tags.get("addr:housenumber"),
            tags.get("addr:street"),
            tags.get("addr:suburb"),
            tags.get("addr:city"),
            tags.get("addr:state")
        ]
        address = ", ".join(part for part in address_parts if part) or "Address not listed"

        vendors.append({
            "osm_type": osm_type,
            "osm_id": osm_id,
            "name": name.strip(),
            "category": category,
            "address": address,
            "phone": tags.get("phone") or tags.get("contact:phone") or "Not listed",
            "website": tags.get("website") or tags.get("contact:website") or "",
            "latitude": float(lat) if lat is not None else None,
            "longitude": float(lon) if lon is not None else None,
            "map_url": f"https://www.openstreetmap.org/{osm_type}/{osm_id}"
        })

    return vendors, matched_location


# ---------------- PAGE SETUP ----------------

st.set_page_config(page_title="BizPilot AI", page_icon="🚀", layout="wide")
create_database()

st.title("🚀 BizPilot AI")
st.subheader("Smart Multi-Vendor Project Management")
st.write("Plan projects, discover vendors, compare quotations and monitor progress with AI.")
st.divider()


# ---------------- DASHBOARD ----------------

projects = get_projects()
total_projects = len(projects)
active_projects = sum(1 for project in projects if project["status"] == "Active")

col1, col2, col3 = st.columns(3)
col1.metric("Total Projects", total_projects)
col2.metric("Total Vendors", get_vendor_count())
col3.metric("Active Projects", active_projects)
st.divider()


# ---------------- CREATE PROJECT ----------------

st.header("Create a New Project")

with st.form("project_form"):
    project_name = st.text_input("Project Name")
    location = st.text_input(
        "Project Location",
        placeholder="Example: Kakinada, Andhra Pradesh, India"
    )
    requirement = st.text_area("Describe your project requirements")
    budget = st.number_input("Project Budget (₹)", min_value=0, step=1000)
    submitted = st.form_submit_button("Create Project")

    if submitted:
        if project_name.strip() and location.strip() and requirement.strip() and budget > 0:
            save_project(project_name.strip(), requirement.strip(), budget, location.strip())
            st.success("Project saved successfully!")
            st.rerun()
        else:
            st.error("Please enter project name, location, requirements and a valid budget.")


# ---------------- SAVED PROJECTS ----------------

st.divider()
st.header("📁 Your Saved Projects")
projects = get_projects()

if projects:
    for project in projects:
        with st.expander(f"Project {project['id']}: {project['project_name']}"):
            st.write("**Location:**", project["location"] or "Not provided")
            st.write("**Requirements:**", project["requirement"])
            st.write("**Budget:** ₹", project["budget"])
            st.write("**Status:**", project["status"])
else:
    st.info("No projects saved yet.")


# ---------------- AI PROJECT PLANNER ----------------

st.divider()
st.header("🤖 BizPilot AI - Planning Agent")

if projects:
    project_options = {
        f"{p['project_name']} (Project {p['id']})": p["id"]
        for p in projects
    }
    selected_project = st.selectbox("Select a project for AI planning", list(project_options.keys()))
    selected_id = project_options[selected_project]
    selected_data = next(p for p in projects if p["id"] == selected_id)

    if st.button("Generate AI Project Plan"):
        with st.spinner("BizPilot AI is analyzing your project..."):
            try:
                plan = generate_project_plan(selected_data)
                st.success("AI Project Plan Generated!")
                st.markdown(plan)

                st.divider()
                st.header("💰 Smart Budget Validator")
                costs, contingency_cost, stated_total = extract_budget_costs(plan)

                if costs:
                    actual_total = sum(costs)
                    project_budget = float(selected_data["budget"])
                    remaining = project_budget - actual_total

                    col1, col2, col3 = st.columns(3)
                    col1.metric("Project Budget", f"₹{project_budget:,.0f}")
                    col2.metric("AI Estimated Total", f"₹{actual_total:,.0f}")
                    col3.metric("Remaining Budget", f"₹{remaining:,.0f}")

                    if stated_total is not None:
                        st.write(f"**AI stated total:** ₹{stated_total:,.0f}")
                        if stated_total != actual_total:
                            st.warning("The AI's stated total does not match the calculated category total.")
                        else:
                            st.success("AI stated total matches the calculated category total.")

                    if actual_total > project_budget:
                        st.error("Budget exceeded! Reduce project costs.")
                    else:
                        st.success("Category estimates are within your budget.")

                    if contingency_cost > 0:
                        st.info(
                            f"Contingency already included: ₹{contingency_cost:,.0f}. "
                            "It is included in the estimated total."
                        )
                    else:
                        reserve = project_budget * 0.05
                        st.write(f"**Suggested 5% contingency reserve:** ₹{reserve:,.0f}")
                        if remaining >= reserve:
                            st.success("Remaining budget can cover the suggested reserve.")
                        else:
                            st.warning("Remaining budget is below the suggested reserve.")
                else:
                    st.warning("Could not extract costs from the AI budget summary. Check its table format.")

            except Exception as e:
                st.error("Could not generate the AI plan. Please check your API key and connection.")
                st.caption(f"Error details: {e}")
else:
    st.info("Create a project first to use the AI Planning Agent.")


# ---------------- REAL VENDOR DISCOVERY AGENT ----------------

st.divider()
st.header("🏪 BizPilot AI - Real Vendor Discovery Agent")
st.write(
    "Search OpenStreetMap business listings near your project's location. "
    "Results are candidate listings, not verified suppliers."
)

if projects:
    vendor_project_options = {
        f"{p['project_name']} (Project {p['id']})": p["id"]
        for p in projects
    }
    vendor_project_label = st.selectbox(
        "Select a project for vendor discovery",
        list(vendor_project_options.keys()),
        key="vendor_project_select"
    )
    vendor_project_id = vendor_project_options[vendor_project_label]
    vendor_project = next(p for p in projects if p["id"] == vendor_project_id)

    st.write("**Search location:**", vendor_project["location"] or "Not provided")

    if st.button("Find Real Vendors Near This Project"):
        if not vendor_project["location"]:
            st.error("This project has no location. Please create a project with a location.")
        else:
            try:
                with st.spinner("Searching public business listings. This may take a little time..."):
                    found_vendors, matched_location = discover_vendors(vendor_project["location"])
                    save_vendors(vendor_project_id, found_vendors)

                if matched_location:
                    st.success(f"Search completed near: {matched_location}")
                    st.info(
                        f"Found {len(found_vendors)} named business listings. "
                        "Some listings may not have phone numbers or websites."
                    )
                else:
                    st.warning("The location could not be found. Check the spelling and try again.")
            except Exception as e:
                st.error("Vendor search could not be completed. The public map service may be busy or unavailable.")
                st.caption(f"Technical details: {e}")

    saved_vendors = get_project_vendors(vendor_project_id)

    if saved_vendors:
        st.subheader(f"Saved Vendor Listings ({len(saved_vendors)})")
        vendor_categories = [
            "Furniture suppliers",
            "Computer and electronics suppliers",
            "CCTV and security providers",
            "Electrical shops and contractors",
            "Internet and telecom providers"
        ]

        for category in vendor_categories:
            category_vendors = [v for v in saved_vendors if v["category"] == category]
            st.markdown(f"#### {category} ({len(category_vendors)})")
            if not category_vendors:
                st.info("No matching public listings found in this category. This does not prove that no vendors exist locally.")
                continue

            for vendor in category_vendors:
                with st.container(border=True):
                    st.markdown(f"**{vendor['name']}**")
                    st.write("Address:", vendor["address"])
                    st.write("Phone:", vendor["phone"])
                    if vendor["website"]:
                        st.write("Website:", vendor["website"])
                    st.markdown(f"[View on OpenStreetMap]({vendor['map_url']})")
    else:
        st.info("No vendor listings saved for this project yet. Click the search button above.")

    st.caption(
        "Map data © OpenStreetMap contributors. Listings may be incomplete or outdated. "
        "Contact each business to confirm services, availability and quotations."
    )
else:
    st.info("Create a project first to discover vendors.")

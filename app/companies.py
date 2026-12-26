"""Company classification: Foreign MNC / Indian MNC / established / startup / unknown.

Sources, strongest first:
  manual        - you set it on the Companies page (never overwritten automatically)
  naukri-filter - the card came from a Naukri search page where you ticked that "Company type" filter
  seed          - a short built-in list of well-known companies (headquarters are public knowledge)
Anything else stays 'unknown' (Needs review) and is NOT placed in a category. A company is never
treated as an MNC just because the name sounds international.
"""
import re

from . import db

CATEGORIES = {
    "foreign_mnc": "Foreign MNC",
    "indian_mnc": "Indian MNC",
    "est_indian": "Established Indian company",
    "est_foreign": "Established foreign company",
    "established": "Established company (Naukri: Corporate)",
    "startup": "Startup",
    "unknown": "Unknown / needs review",
}
SOURCE_RANK = {"manual": 3, "naukri-tag": 2, "naukri-filter": 2, "seed": 1, "auto": 0}

# Naukri's own "Company type" filter labels -> our categories
NAUKRI_TYPES = {"foreign mnc": "foreign_mnc", "indian mnc": "indian_mnc", "startup": "startup",
                "corporate": "established"}

_SUFFIX = re.compile(r"\b(private|pvt|limited|ltd|llp|inc|incorporated|corp|corporation|plc|gmbh|co|company|"
                     r"india|global|services|solutions|technologies|technology|tech|software|systems|"
                     r"consulting|consultancy|labs?|it)\b\.?", re.I)


def normalize(name):
    """'Luxoft India LLP' -> 'luxoft'; 'HCL Technologies Ltd.' -> 'hcl'. Used only as a lookup key."""
    s = (name or "").strip().lower().replace("&", " and ")
    truncated = bool(re.search(r"(\.{2,}|…)$", s))   # Naukri cards cut long names: 'Rainclouds Global Solutio...'
    s = re.sub(r"\.{2,}|…", " ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    words = s.split()
    if truncated and len(words) > 1:
        words = words[:-1]                        # drop the cut-off word so it matches the full name
    core = [w for w in words if not _SUFFIX.fullmatch(w)]
    return " ".join(core or words).strip()


# Well-known companies only. Headquarters / origin is public knowledge; edit on the Companies page.
SEED = {
    "foreign_mnc": [
        "Accenture", "Capgemini", "IBM", "Microsoft", "Google", "Amazon", "AWS", "Oracle", "SAP", "Deloitte",
        "EY", "Ernst and Young", "KPMG", "PwC", "PricewaterhouseCoopers", "Cognizant", "Luxoft", "DXC", "NTT Data",
        "Siemens", "Bosch", "Robert Bosch", "Philips", "Honeywell", "JPMorgan Chase", "JP Morgan", "Goldman Sachs",
        "Morgan Stanley", "Barclays", "HSBC", "Citi", "Citibank", "Wells Fargo", "American Express", "Walmart",
        "Target", "Dell", "HP", "Hewlett Packard Enterprise", "Cisco", "Intel", "NVIDIA", "Qualcomm", "Adobe",
        "Salesforce", "ServiceNow", "Thomson Reuters", "Gartner", "Optum", "UnitedHealth Group", "Atos",
        "Ericsson", "Nokia", "Genpact", "EPAM", "Globant", "Thoughtworks", "Publicis Sapient", "Nagarro",
        "Visa", "Mastercard", "PayPal", "Uber", "Meta", "Apple", "Samsung", "LG", "Sony", "Shell", "BP",
        "Unilever", "Hindustan Unilever", "Nestle", "Novartis", "Pfizer", "AstraZeneca", "GE", "General Electric",
        "GE HealthCare", "Schneider Electric", "ABB", "Airbus", "Boeing", "Caterpillar", "Cummins", "Mercedes-Benz",
        "Continental", "ZF", "Valeo", "Synopsys", "Cadence", "Micron", "Texas Instruments", "Analog Devices",
        "NXP", "AMD", "Arm", "VMware", "Broadcom", "Red Hat", "Atlassian", "Intuit", "Autodesk", "Workday",
        "Fidelity", "BlackRock", "State Street", "Northern Trust", "Deutsche Bank", "UBS", "BNY", "BNY Mellon",
        "Standard Chartered", "Societe Generale", "BNP Paribas", "Natwest", "Lloyds", "Ford", "Volvo",
        "Renault Nissan", "Nissan", "Toyota", "Hitachi", "Fujitsu", "NEC", "Canon", "Panasonic", "Kyndryl",
        "Conduent", "Concentrix", "Teleperformance", "Sutherland", "Boston Consulting Group", "BCG",
        "McKinsey", "Bain", "Motorola Solutions", "Computacenter", "Protiviti", "Robert Half", "SHL",
        "TE Connectivity", "Staples", "Mphasis",  # Mphasis: moved below
    ],
    "indian_mnc": [
        "TCS", "Tata Consultancy Services", "Infosys", "Wipro", "HCL", "HCLTech", "Tech Mahindra", "LTIMindtree",
        "L and T Technology Services", "LTTS", "Larsen and Toubro", "Persistent Systems", "Coforge", "Hexaware",
        "Zensar", "Cyient", "Birlasoft", "KPIT", "Sonata Software", "Mastek", "Happiest Minds", "Tata Elxsi",
        "Reliance Industries", "Jio", "Reliance Jio", "Info Edge", "Fractal Analytics", "Fractal", "Mu Sigma",
        "Tata Communications", "Bharti Airtel", "Airtel", "Mahindra", "Tata Motors", "Tata Steel", "Bajaj Finserv",
        "HDFC Bank", "ICICI Bank", "Axis Bank", "Kotak Mahindra Bank", "Indegene", "Sasken", "Newgen Software",
        "Intellect Design Arena", "Ramco Systems", "Zoho", "Freshworks", "Nucleus Software", "3i Infotech",
        "Mindtree", "Larsen and Toubro Infotech", "LTI", "NIIT Technologies", "Firstsource", "Datamatics",
        "Polaris", "Subex", "Tanla Platforms", "Route Mobile", "Affle", "Quess", "Wipro Enterprises",
    ],
}
SEED["foreign_mnc"].remove("Mphasis")
SEED["indian_mnc"].append("Mphasis")
# Large, established Indian companies that are not usually called MNCs
SEED["est_indian"] = ["Bajaj Finance", "Easemytrip", "EaseMyTrip", "Tata iQ", "Swiggy", "Zomato", "Eternal", "Paytm", "One97 Communications", "Nykaa",
                      "PolicyBazaar", "PB Fintech", "Naukri", "Info Edge India"]


def seed(con):
    """Insert the built-in list once; never overrides a manual or Naukri-filter classification."""
    for cat, names in SEED.items():
        for n in names:
            upsert(con, n, cat, "seed", "high")


def upsert(con, display, category, source, confidence="medium"):
    key = normalize(display)
    if not key or category not in CATEGORIES:
        return None
    r = con.execute("SELECT * FROM companies WHERE name_norm=?", (key,)).fetchone()
    if r and SOURCE_RANK.get(r["source"], 0) > SOURCE_RANK.get(source, 0):
        return r["category"]                       # a stronger source already decided
    if r and r["source"] == source == "naukri-filter" and r["category"] != category and category == "established":
        return r["category"]                       # 'Corporate' never downgrades a known MNC tick
    con.execute("INSERT INTO companies(name_norm,display,category,confidence,source,updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(name_norm) DO UPDATE SET display=COALESCE(companies.display, excluded.display), "
                "category=excluded.category, confidence=excluded.confidence, source=excluded.source, "
                "updated_at=excluded.updated_at", (key, display, category, confidence, source, db.now()))
    return category


def ensure(con, display):
    """Make sure the company is listed (as unknown if new). Returns its normalised key."""
    key = normalize(display)
    if key:
        con.execute("INSERT OR IGNORE INTO companies(name_norm,display,category,confidence,source,updated_at) "
                    "VALUES(?,?,?,?,?,?)", (key, display, "unknown", "low", "auto", db.now()))
    return key


def category_of(con, display):
    r = con.execute("SELECT category FROM companies WHERE name_norm=?", (normalize(display),)).fetchone()
    return r["category"] if r else "unknown"


def naukri_type_to_cat(label):
    return NAUKRI_TYPES.get((label or "").strip().lower())


def sync_jobs(con):
    """Fill jobs.company_norm for every job and register unknown companies for review."""
    for r in con.execute("SELECT id, company FROM jobs WHERE company_norm IS NULL OR company_norm=''").fetchall():
        con.execute("UPDATE jobs SET company_norm=? WHERE id=?", (ensure(con, r["company"]) or "", r["id"]))


def tag_in(lines):
    """Naukri prints the company type as a chip on job cards / pages ('Foreign MNC', 'Indian MNC',
    'Startup', 'Corporate'). Returns our category if exactly one such chip is present."""
    found = {NAUKRI_TYPES[l.strip().lower()] for l in lines if l.strip().lower() in NAUKRI_TYPES}
    return found.pop() if len(found) == 1 else None

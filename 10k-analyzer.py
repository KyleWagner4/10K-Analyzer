from flask import Flask, request, render_template_string
import requests
from datetime import date
import json

app = Flask(__name__)

HEADERS = {
    "User-Agent": "Kyle Wagner wagnerkc03@yahoo.com"
}

_ticker_map_cache = None


def get_ticker_map():
    global _ticker_map_cache
    if _ticker_map_cache is None:
        resp = requests.get("https://www.sec.gov/files/company_tickers.json", headers=HEADERS)
        resp.raise_for_status()
        raw = resp.json()
        _ticker_map_cache = {
            entry["ticker"].upper(): str(entry["cik_str"]).zfill(10)
            for entry in raw.values()
        }
    return _ticker_map_cache


def period_days(entry):
    start = date.fromisoformat(entry["start"])
    end = date.fromisoformat(entry["end"])
    return (end - start).days


def get_annual_series(us_gaap_tags, tag_name):
    if tag_name not in us_gaap_tags:
        return None

    entries = us_gaap_tags[tag_name]["units"].get("USD", [])
    if not entries:
        entries = us_gaap_tags[tag_name]["units"].get("USD/shares", [])

    annual_entries = []
    for e in entries:
        if e.get("form") != "10-K":
            continue
        if "start" in e:
            if period_days(e) > 300:
                annual_entries.append(e)
        else:
            annual_entries.append(e)

    seen = {}
    for e in annual_entries:
        period_key = e["end"]
        if period_key not in seen:
            seen[period_key] = e
        else:
            existing = seen[period_key]
            existing_days = period_days(existing) if "start" in existing else None
            new_days = period_days(e) if "start" in e else None
            if new_days is not None and existing_days is not None:
                if abs(new_days - 365) < abs(existing_days - 365):
                    seen[period_key] = e
                elif abs(new_days - 365) == abs(existing_days - 365) and e["filed"] > existing["filed"]:
                    seen[period_key] = e
            elif e["filed"] > existing["filed"]:
                seen[period_key] = e

    return sorted(seen.values(), key=lambda e: e["end"])


def merge_series(*series_lists):
    merged = {}
    for series in series_lists:
        if not series:
            continue
        for e in series:
            period_key = e["end"]
            if period_key not in merged or e["filed"] > merged[period_key]["filed"]:
                merged[period_key] = e
    return sorted(merged.values(), key=lambda e: e["end"])


METRIC_TAGS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "gross_profit": ["GrossProfit"],
    "operating_expenses": ["OperatingExpenses", "CostsAndExpenses"],
    "operating_income": ["OperatingIncomeLoss"],
    "interest_expense": ["InterestExpense", "InterestExpenseDebt", "InterestExpenseNonoperating", "InterestExpenseOther"],
    "pretax_income": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"],
    "tax_expense": ["IncomeTaxExpenseBenefit"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "eps_basic": ["EarningsPerShareBasic"],
    "eps_diluted": ["EarningsPerShareDiluted"],
    "shares_outstanding": ["WeightedAverageNumberOfSharesOutstandingBasic"],
    "total_assets": ["Assets"],
    "current_assets": ["AssetsCurrent"],
    "total_liabilities": ["Liabilities"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "stockholders_equity": ["StockholdersEquity"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "long_term_debt": ["LongTermDebtNoncurrent", "LongTermDebt", "UnsecuredLongTermDebt", "DebtAndCapitalLeaseObligations", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"],
    "inventory": ["InventoryNet"],
    "accounts_receivable": ["AccountsReceivableNetCurrent", "AccountsNotesAndLoansReceivableNetCurrent"],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "investing_cash_flow": ["NetCashProvidedByUsedInInvestingActivities"],
    "financing_cash_flow": ["NetCashProvidedByUsedInFinancingActivities"],
    "dividends_paid": ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
}

INCOME_STATEMENT_ROWS = [
    ("revenue", "Revenue"),
    ("cost_of_revenue", "Cost of Revenue"),
    ("gross_profit", "Gross Profit"),
    ("operating_expenses", "Operating Expenses"),
    ("operating_income", "Operating Income (EBIT)"),
    ("interest_expense", "Interest Expense"),
    ("pretax_income", "Pre-Tax Income"),
    ("tax_expense", "Income Tax Expense"),
    ("net_income", "Net Income"),
    ("eps_basic", "EPS (Basic)"),
    ("eps_diluted", "EPS (Diluted)"),
]

BALANCE_SHEET_ROWS = [
    ("total_assets", "Total Assets"),
    ("current_assets", "Current Assets"),
    ("cash", "Cash & Equivalents"),
    ("inventory", "Inventory"),
    ("accounts_receivable", "Accounts Receivable"),
    ("total_liabilities", "Total Liabilities"),
    ("current_liabilities", "Current Liabilities"),
    ("long_term_debt", "Long-Term Debt"),
    ("stockholders_equity", "Stockholders' Equity"),
]

CASH_FLOW_ROWS = [
    ("operating_cash_flow", "Operating Cash Flow"),
    ("capex", "Capital Expenditures"),
    ("free_cash_flow", "Free Cash Flow"),
    ("investing_cash_flow", "Investing Cash Flow"),
    ("financing_cash_flow", "Financing Cash Flow"),
    ("dividends_paid", "Dividends Paid"),
    ("buybacks", "Share Buybacks"),
]

RATIO_ROWS = [
    ("net_margin", "Net Margin", "pct", "high"),
    ("gross_margin", "Gross Margin", "pct", "high"),
    ("operating_margin", "Operating Margin", "pct", "high"),
    ("roa", "Return on Assets (ROA)", "pct", "high"),
    ("roe", "Return on Equity (ROE)", "pct", "high"),
    ("current_ratio", "Current Ratio", "ratio", "high"),
    ("debt_to_equity", "Debt / Equity", "ratio", "low"),
    ("free_cash_flow", "Free Cash Flow", "dollars", "high"),
]


def fetch_all_metrics(us_gaap_tags):
    results = {}
    for metric_name, tag_candidates in METRIC_TAGS.items():
        series_list = [get_annual_series(us_gaap_tags, tag) for tag in tag_candidates]
        merged = merge_series(*series_list)
        results[metric_name] = merged
    return results


def combine_all_metrics(metric_series_dict):
    combined = {}
    for metric_name, series in metric_series_dict.items():
        for e in series or []:
            fy = e["end"][:4]
            combined.setdefault(fy, {})[metric_name] = e["val"]
            combined[fy]["period_end"] = e["end"]

    for fy, vals in combined.items():
        rev = vals.get("revenue")
        ni = vals.get("net_income")
        gp = vals.get("gross_profit")
        oi = vals.get("operating_income")
        assets = vals.get("total_assets")
        equity = vals.get("stockholders_equity")
        liabilities = vals.get("total_liabilities")
        cur_assets = vals.get("current_assets")
        cur_liabilities = vals.get("current_liabilities")
        ocf = vals.get("operating_cash_flow")
        capex = vals.get("capex")
        cogs = vals.get("cost_of_revenue")

        if gp is None and rev is not None and cogs is not None:
            gp = rev - cogs
            vals["gross_profit"] = gp

        if liabilities is None and assets is not None and equity is not None:
            liabilities = assets - equity
            vals["total_liabilities"] = liabilities

        if ni is not None and rev:
            vals["net_margin"] = round(ni / rev * 100, 2)
        if gp is not None and rev:
            vals["gross_margin"] = round(gp / rev * 100, 2)
        if oi is not None and rev:
            vals["operating_margin"] = round(oi / rev * 100, 2)
        if ni is not None and assets:
            vals["roa"] = round(ni / assets * 100, 2)
        if ni is not None and equity and equity > 0:
            vals["roe"] = round(ni / equity * 100, 2)
        if cur_assets is not None and cur_liabilities:
            vals["current_ratio"] = round(cur_assets / cur_liabilities, 2)
        if liabilities is not None and equity and equity > 0:
            vals["debt_to_equity"] = round(liabilities / equity, 2)
        if ocf is not None and capex is not None:
            vals["free_cash_flow"] = ocf - abs(capex)

    return dict(sorted(combined.items(), reverse=True))


def fetch_company_data(ticker):
    ticker_map = get_ticker_map()
    ticker = ticker.upper().strip()

    if ticker not in ticker_map:
        return None, None, f"Ticker '{ticker}' not found in SEC EDGAR ticker list."

    cik = ticker_map[ticker]
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

    resp = requests.get(url, headers=HEADERS)
    if resp.status_code != 200:
        return None, None, f"Could not retrieve EDGAR data for '{ticker}' (CIK {cik})."

    data = resp.json()
    entity_name = data.get("entityName", ticker)
    us_gaap_tags = data.get("facts", {}).get("us-gaap", {})

    if not us_gaap_tags:
        return None, None, f"No financial data available for '{ticker}'."

    all_series = fetch_all_metrics(us_gaap_tags)
    combined = combine_all_metrics(all_series)

    return entity_name, combined, None


def fmt_dollars(val):
    if val is None:
        return "—"
    return f"${val:,.0f}"


def fmt_pct(val):
    if val is None:
        return "—"
    return f"{val:.2f}%"


def fmt_ratio(val):
    if val is None:
        return "—"
    return f"{val:.2f}x"


def fmt_eps(val):
    if val is None:
        return "—"
    return f"${val:.2f}"


def fmt_value(key, val):
    if key in ("eps_basic", "eps_diluted"):
        return fmt_eps(val)
    return fmt_dollars(val)


def winner(val_a, val_b, direction):
    if val_a is None or val_b is None or val_a == val_b:
        return None
    if direction == "high":
        return "a" if val_a > val_b else "b"
    else:
        return "a" if val_a < val_b else "b"


PAGE_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>10-K / 10-Q Filing Analyzer</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Source+Serif+4:wght@400;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap');

  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    background: #faf8f3;
    color: #1c1c1a;
    font-family: 'Source Serif 4', Georgia, serif;
    line-height: 1.6;
  }
  .masthead {
    border-bottom: 3px double #1c1c1a;
    padding: 32px 48px 20px;
    max-width: 1080px;
    margin: 0 auto;
  }
  .masthead-eyebrow {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
    letter-spacing: 2px;
    text-transform: uppercase;
    color: #8a5a2e;
    margin-bottom: 8px;
  }
  .masthead h1 { font-size: 38px; font-weight: 700; letter-spacing: -0.5px; }
  .masthead-sub { font-size: 14px; color: #5c5a52; margin-top: 6px; font-style: italic; }

  main { max-width: 1080px; margin: 0 auto; padding: 36px 48px 80px; }

  .search-box {
    display: flex; gap: 10px; margin-bottom: 12px;
    border: 1px solid #1c1c1a; padding: 4px; background: #fff;
  }
  .search-box input {
    flex: 1; border: none; padding: 12px 14px;
    font-family: 'IBM Plex Mono', monospace; font-size: 14px;
    letter-spacing: 1px; text-transform: uppercase; background: transparent;
  }
  .search-box input:focus { outline: none; }
  .search-box .vs-label {
    display: flex; align-items: center; padding: 0 6px;
    font-family: 'IBM Plex Mono', monospace; font-size: 11px;
    color: #8a8475; letter-spacing: 1px;
  }
  .search-box button {
    background: #1c1c1a; color: #faf8f3; border: none; padding: 12px 24px;
    font-family: 'IBM Plex Mono', monospace; font-size: 12px;
    letter-spacing: 1.5px; text-transform: uppercase; cursor: pointer;
  }
  .search-box button:hover { background: #8a5a2e; }
  .search-hint {
    font-family: 'IBM Plex Mono', monospace; font-size: 10.5px; color: #8a8475;
    margin-bottom: 30px; letter-spacing: 0.3px;
  }

  .error-note {
    border-left: 3px solid #a33; background: #fdf2f2; padding: 14px 18px;
    font-size: 14px; color: #7a2222; margin-bottom: 30px;
  }

  .entity-header { margin-bottom: 24px; padding-bottom: 16px; border-bottom: 1px solid #d8d3c8; }
  .entity-header h2 { font-size: 26px; font-weight: 600; }
  .entity-header .meta {
    font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: #8a5a2e;
    letter-spacing: 1px; text-transform: uppercase; margin-top: 4px;
  }
  .entity-header.dual h2 { font-size: 22px; }
  .dual-names { display: flex; gap: 40px; }
  .dual-names > div { flex: 1; }

  .year-select-row {
    display: flex; align-items: center; gap: 12px; margin-bottom: 28px;
  }
  .year-select-row label {
    font-family: 'IBM Plex Mono', monospace; font-size: 11px; letter-spacing: 1px;
    text-transform: uppercase; color: #5c5a52;
  }
  .year-select-row select {
    font-family: 'IBM Plex Mono', monospace; font-size: 14px; font-weight: 600;
    padding: 8px 14px; border: 1px solid #1c1c1a; background: #fff; color: #1c1c1a;
    cursor: pointer;
  }

  .tabs {
    display: flex; gap: 2px; margin-bottom: 0; border-bottom: 2px solid #1c1c1a;
    flex-wrap: wrap;
  }
  .tab-button {
    font-family: 'IBM Plex Mono', monospace; font-size: 11.5px; letter-spacing: 1px;
    text-transform: uppercase; padding: 12px 20px; background: #efe9da;
    border: 1px solid #1c1c1a; border-bottom: none; cursor: pointer;
    color: #5c5a52; position: relative; top: 2px;
  }
  .tab-button.active { background: #faf8f3; color: #1c1c1a; font-weight: 600; }
  .tab-content { display: none; padding-top: 30px; max-width: 640px; }
  .tab-content.active { display: block; }
  .tab-content.wide { max-width: 100%; }

  .stat-row {
    display: flex; justify-content: space-between; align-items: baseline;
    padding: 14px 4px; border-bottom: 1px solid #ebe7dd;
  }
  .stat-row:hover { background: #f3efe4; }
  .stat-label { font-size: 15px; color: #3a382f; }
  .stat-value {
    font-family: 'IBM Plex Mono', monospace; font-size: 16px; font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .negative { color: #a33; }

  .compare-table { width: 100%; border-collapse: collapse; }
  .compare-table th {
    font-family: 'IBM Plex Mono', monospace; font-size: 11px; letter-spacing: 1px;
    text-transform: uppercase; color: #5c5a52; text-align: right;
    padding: 10px 14px; border-bottom: 2px solid #1c1c1a;
  }
  .compare-table th:first-child { text-align: left; }
  .compare-table td {
    text-align: right; padding: 12px 14px; border-bottom: 1px solid #ebe7dd;
    font-family: 'IBM Plex Mono', monospace; font-size: 14.5px;
    font-variant-numeric: tabular-nums;
  }
  .compare-table td:first-child {
    text-align: left; font-family: 'Source Serif 4', Georgia, serif; font-size: 15px;
  }
  .compare-table tr:hover { background: #f3efe4; }
  .win { color: #2a6b3f; font-weight: 700; }
  .win::after { content: " ▲"; font-size: 10px; }

  .period-note {
    font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: #8a8475;
    margin-bottom: 18px; letter-spacing: 0.5px;
  }

  .charts-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 40px;
    margin-top: 8px;
  }
  .chart-box {
    background: #fff;
    border: 1px solid #ebe7dd;
    border-radius: 4px;
    padding: 20px;
  }

  footer {
    max-width: 1080px; margin: 40px auto 0; padding: 20px 48px;
    border-top: 1px solid #d8d3c8; font-family: 'IBM Plex Mono', monospace;
    font-size: 10.5px; color: #8a8475; letter-spacing: 0.5px;
  }
</style>
</head>
<body>

<div class="masthead">
  <p class="masthead-eyebrow">Filed with the U.S. Securities and Exchange Commission</p>
  <h1>10-K / 10-Q Filing Analyzer</h1>
  <p class="masthead-sub">Structured financial data, pulled directly from SEC EDGAR XBRL filings.</p>
</div>

<main>
  <form class="search-box" method="GET" action="/">
    <input type="text" name="ticker" placeholder="Ticker, e.g. AAPL" value="{{ ticker_a or '' }}" autofocus>
    <span class="vs-label">vs (optional)</span>
    <input type="text" name="ticker_b" placeholder="Ticker to compare, e.g. MSFT" value="{{ ticker_b or '' }}">
    <button type="submit">Analyze</button>
  </form>
  <p class="search-hint">Leave the second field blank for a single-company view, or fill both to compare side by side.</p>

  {% if error %}
  <div class="error-note">{{ error }}</div>
  {% endif %}

  {% if entity_a %}
  <div class="entity-header {{ 'dual' if entity_b else '' }}">
    {% if entity_b %}
    <div class="dual-names">
      <div>
        <h2>{{ entity_a }}</h2>
        <p class="meta">{{ ticker_a }}</p>
      </div>
      <div>
        <h2>{{ entity_b }}</h2>
        <p class="meta">{{ ticker_b }}</p>
      </div>
    </div>
    {% else %}
    <h2>{{ entity_a }}</h2>
    <p class="meta">{{ ticker_a }} &nbsp;·&nbsp; Annual figures, most recent filings, USD</p>
    {% endif %}
  </div>

  <div class="year-select-row">
    <label for="year-select">Fiscal Year</label>
    <select id="year-select" name="year" form="year-form">
      {% for fy in fiscal_years %}
      <option value="{{ fy }}" {{ 'selected' if fy == selected_year else '' }}>FY{{ fy }}</option>
      {% endfor %}
    </select>
  </div>
  <form id="year-form" method="GET" action="/" style="display:none;">
    <input type="hidden" name="ticker" value="{{ ticker_a }}">
    <input type="hidden" name="ticker_b" value="{{ ticker_b }}">
  </form>
  <script>
    document.getElementById('year-select').addEventListener('change', function() {
      document.getElementById('year-form').submit();
    });
  </script>

  <div class="tabs">
    <button class="tab-button active" onclick="showTab(event, 'income')">Income Statement</button>
    <button class="tab-button" onclick="showTab(event, 'balance')">Balance Sheet</button>
    <button class="tab-button" onclick="showTab(event, 'cashflow')">Cash Flow</button>
    <button class="tab-button" onclick="showTab(event, 'ratios')">Ratios &amp; Valuation</button>
    <button class="tab-button" onclick="showTab(event, 'trends')">Trends</button>
  </div>

  {% set year_a = combined_a.get(selected_year, {}) %}
  {% set year_b = combined_b.get(selected_year, {}) if combined_b else {} %}

  {% for tab_id, rows in [('income', income_rows), ('balance', balance_rows), ('cashflow', cashflow_rows)] %}
  <div id="{{ tab_id }}" class="tab-content {{ 'active' if tab_id == 'income' else '' }} {{ 'wide' if entity_b else '' }}">
    <p class="period-note">Period ending {{ year_a.get('period_end', '—') }}</p>
    {% if entity_b %}
    <table class="compare-table">
      <thead><tr><th>Line Item</th><th>{{ ticker_a }}</th><th>{{ ticker_b }}</th></tr></thead>
      <tbody>
        {% for key, label in rows %}
        {% set val_a = year_a.get(key) %}
        {% set val_b = year_b.get(key) %}
        {% set w = winner(val_a, val_b, 'high') %}
        <tr>
          <td>{{ label }}</td>
          <td class="{{ 'win' if w == 'a' else '' }} {{ 'negative' if val_a and val_a < 0 else '' }}">{{ fmt_value(key, val_a) }}</td>
          <td class="{{ 'win' if w == 'b' else '' }} {{ 'negative' if val_b and val_b < 0 else '' }}">{{ fmt_value(key, val_b) }}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
    {% else %}
    {% for key, label in rows %}
      {% set val = year_a.get(key) %}
      <div class="stat-row">
        <span class="stat-label">{{ label }}</span>
        <span class="stat-value {{ 'negative' if val and val < 0 else '' }}">{{ fmt_value(key, val) }}</span>
      </div>
    {% endfor %}
    {% endif %}
  </div>
  {% endfor %}

  <div id="ratios" class="tab-content {{ 'wide' if entity_b else '' }}">
    <p class="period-note">Period ending {{ year_a.get('period_end', '—') }}</p>
    {% if entity_b %}
    <table class="compare-table">
      <thead><tr><th>Metric</th><th>{{ ticker_a }}</th><th>{{ ticker_b }}</th></tr></thead>
      <tbody>
        {% for key, label, kind, direction in ratio_rows %}
        {% set val_a = year_a.get(key) %}
        {% set val_b = year_b.get(key) %}
        {% set w = winner(val_a, val_b, direction) %}
        <tr>
          <td>{{ label }}</td>
          {% if kind == 'pct' %}
          <td class="{{ 'win' if w == 'a' else '' }} {{ 'negative' if val_a and val_a < 0 else '' }}">{{ fmt_pct(val_a) }}</td>
          <td class="{{ 'win' if w == 'b' else '' }} {{ 'negative' if val_b and val_b < 0 else '' }}">{{ fmt_pct(val_b) }}</td>
          {% elif kind == 'ratio' %}
          <td class="{{ 'win' if w == 'a' else '' }} {{ 'negative' if val_a and val_a < 0 else '' }}">{{ fmt_ratio(val_a) }}</td>
          <td class="{{ 'win' if w == 'b' else '' }} {{ 'negative' if val_b and val_b < 0 else '' }}">{{ fmt_ratio(val_b) }}</td>
          {% else %}
          <td class="{{ 'win' if w == 'a' else '' }} {{ 'negative' if val_a and val_a < 0 else '' }}">{{ fmt_dollars(val_a) }}</td>
          <td class="{{ 'win' if w == 'b' else '' }} {{ 'negative' if val_b and val_b < 0 else '' }}">{{ fmt_dollars(val_b) }}</td>
          {% endif %}
        </tr>
        {% endfor %}
      </tbody>
    </table>
    {% else %}
    {% for key, label, kind, direction in ratio_rows %}
      {% set val = year_a.get(key) %}
      <div class="stat-row">
        <span class="stat-label">{{ label }}</span>
        {% if kind == 'pct' %}
          <span class="stat-value {{ 'negative' if val and val < 0 else '' }}">{{ fmt_pct(val) }}</span>
        {% elif kind == 'ratio' %}
          <span class="stat-value {{ 'negative' if val and val < 0 else '' }}">{{ fmt_ratio(val) }}</span>
        {% else %}
          <span class="stat-value {{ 'negative' if val and val < 0 else '' }}">{{ fmt_dollars(val) }}</span>
        {% endif %}
      </div>
    {% endfor %}
    {% endif %}
  </div>

  <div id="trends" class="tab-content wide">
    <p class="period-note">All available years · USD</p>
    <div class="charts-grid">
      <div class="chart-box"><canvas id="chart-revenue"></canvas></div>
      <div class="chart-box"><canvas id="chart-net-income"></canvas></div>
      <div class="chart-box"><canvas id="chart-gross-margin"></canvas></div>
      <div class="chart-box"><canvas id="chart-operating-margin"></canvas></div>
      <div class="chart-box"><canvas id="chart-free-cash-flow"></canvas></div>
      <div class="chart-box"><canvas id="chart-roa"></canvas></div>
    </div>
  </div>

  {% endif %}
</main>

<footer>
  Data sourced from SEC EDGAR XBRL Frames API &nbsp;·&nbsp; For informational purposes only, not investment advice.
</footer>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<script>
  const combinedA = {{ combined_a_json | safe }};
  const combinedB = {{ combined_b_json | safe }};
  const tickerA = "{{ ticker_a }}";
  const tickerB = "{{ ticker_b }}";

  const yearsA = Object.keys(combinedA).sort();
  const yearsB = Object.keys(combinedB).sort();

  const sharedYears = (() => {
  let years = (tickerB && yearsB.length)
    ? yearsA.filter(y => yearsB.includes(y))
    : yearsA;
  // Only show last 10 years for cleaner charts
  return years.slice(-10);
})();

  function getValues(combined, years, key) {
    return years.map(y => {
      const val = combined[y]?.[key];
      return (val !== undefined && val !== null) ? val : null;
    });
  }

  function toB(v) { return v !== null ? +(v / 1e9).toFixed(2) : null; }

  const BASE_OPTS = {
    responsive: true,
    plugins: {
      legend: {
        position: 'top',
        labels: { font: { family: 'IBM Plex Mono', size: 11 }, color: '#5c5a52' }
      }
    },
    scales: {
      x: { ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#5c5a52' }, grid: { color: '#ebe7dd' } },
      y: { ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#5c5a52' }, grid: { color: '#ebe7dd' } }
    }
  };

  const chartInstances = {};

  function makeChart(canvasId, title, key, isPct) {
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;

    if (chartInstances[canvasId]) {
      chartInstances[canvasId].destroy();
      delete chartInstances[canvasId];
    }

    const suffix = isPct ? '%' : 'B';
    const transform = isPct ? (v => v) : toB;

    const datasets = [{
      label: tickerA,
      data: getValues(combinedA, sharedYears, key).map(transform),
      borderColor: '#2a6b3f',
      backgroundColor: 'rgba(42,107,63,0.08)',
      tension: 0.3,
      pointRadius: 4,
      fill: false,
    }];

    if (tickerB && Object.keys(combinedB).length) {
      datasets.push({
        label: tickerB,
        data: getValues(combinedB, sharedYears, key).map(transform),
        borderColor: '#8a5a2e',
        backgroundColor: 'rgba(138,90,46,0.08)',
        tension: 0.3,
        pointRadius: 4,
        fill: false,
      });
    }

    chartInstances[canvasId] = new Chart(ctx, {
      type: 'line',
      data: { labels: sharedYears.map(y => 'FY' + y), datasets },
      options: {
        ...BASE_OPTS,
        plugins: {
          ...BASE_OPTS.plugins,
          title: {
            display: true,
            text: title + (isPct ? ' (%)' : ' ($B)'),
            font: { family: 'Source Serif 4', size: 13, weight: '600' },
            color: '#1c1c1a',
            padding: { bottom: 10 }
          },
          tooltip: {
            callbacks: {
              label: ctx => ctx.dataset.label + ': ' + (ctx.parsed.y !== null ? ctx.parsed.y + suffix : '—')
            }
          }
        },
        scales: {
          ...BASE_OPTS.scales,
          y: {
            ...BASE_OPTS.scales.y,
            ticks: {
              ...BASE_OPTS.scales.y.ticks,
              callback: v => v + suffix
            }
          }
        }
      }
    });
  }

  let chartsBuilt = false;

  function buildCharts() {
    if (!Object.keys(combinedA).length) return;
    chartsBuilt = true;
    setTimeout(() => {
      makeChart('chart-revenue',          'Revenue',          'revenue',          false);
      makeChart('chart-net-income',       'Net Income',       'net_income',       false);
      makeChart('chart-gross-margin',     'Gross Margin',     'gross_margin',     true);
      makeChart('chart-operating-margin', 'Operating Margin', 'operating_margin', true);
      makeChart('chart-free-cash-flow',   'Free Cash Flow',   'free_cash_flow',   false);
      makeChart('chart-roa',              'Return on Assets', 'roa',              true);
    }, 50);
  }

  function showTab(evt, tabId) {
    document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.tab-button').forEach(el => el.classList.remove('active'));
    document.getElementById(tabId).classList.add('active');
    evt.currentTarget.classList.add('active');
    if (tabId === 'trends') buildCharts();
  }
</script>

</body>
</html>
"""


@app.route("/")
def index():
    ticker_a = request.args.get("ticker", "").strip()
    ticker_b = request.args.get("ticker_b", "").strip()
    entity_a = entity_b = None
    combined_a = combined_b = None
    error = None
    fiscal_years = []
    selected_year = request.args.get("year", "")

    if ticker_a:
        entity_a, combined_a, error = fetch_company_data(ticker_a)

        if not error and ticker_b:
            entity_b, combined_b, error_b = fetch_company_data(ticker_b)
            if error_b:
                error = error_b
                entity_b = None
                combined_b = None

        if combined_a:
            fiscal_years = list(combined_a.keys())
            if combined_b:
                years_b = set(combined_b.keys())
                fiscal_years = [fy for fy in fiscal_years if fy in years_b]
            if not selected_year or selected_year not in fiscal_years:
                selected_year = fiscal_years[0] if fiscal_years else ""

    combined_a_json = json.dumps(combined_a or {})
    combined_b_json = json.dumps(combined_b or {})

    return render_template_string(
        PAGE_TEMPLATE,
        ticker_a=ticker_a,
        ticker_b=ticker_b,
        entity_a=entity_a,
        entity_b=entity_b,
        combined_a=combined_a or {},
        combined_b=combined_b or {},
        combined_a_json=combined_a_json,
        combined_b_json=combined_b_json,
        error=error,
        fiscal_years=fiscal_years,
        selected_year=selected_year,
        income_rows=INCOME_STATEMENT_ROWS,
        balance_rows=BALANCE_SHEET_ROWS,
        cashflow_rows=CASH_FLOW_ROWS,
        ratio_rows=RATIO_ROWS,
        fmt_dollars=fmt_dollars,
        fmt_pct=fmt_pct,
        fmt_ratio=fmt_ratio,
        fmt_eps=fmt_eps,
        fmt_value=fmt_value,
        winner=winner,
    )


if __name__ == "__main__":
    app.run(debug=True, port=5050)


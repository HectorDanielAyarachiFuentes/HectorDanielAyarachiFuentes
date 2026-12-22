#!/usr/bin/env python3
"""Generate bespoke tactile-hardware & telemetry SVG cards for stats, languages, and streaks."""

from __future__ import annotations

import datetime
import html
import json
import os
import re
import urllib.request
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USER", "HectorDanielAyarachiFuentes")
TOKEN = os.environ.get("METRICS_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
ROOT_DIR = Path(__file__).resolve().parents[2]
CARD_DIR = ROOT_DIR / "CARD"

LANG_COLORS = {
    "JavaScript": "#f5b700",
    "HTML": "#ff6b35",
    "Python": "#64b5f6",
    "Rust": "#fb7185",
    "TypeScript": "#38bdf8",
    "CSS": "#4ade80",
    "SCSS": "#f472b6",
    "Typst": "#2dd4bf",
    "Vue": "#34d399",
    "Jupyter Notebook": "#fbbf24",
    "Java": "#f59e0b",
    "C++": "#e879f9",
    "Shell": "#a3e635",
}


def http_request(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> str:
    req_headers = {"User-Agent": "profile-card-generator/3.0"}
    if TOKEN:
        req_headers["Authorization"] = f"Bearer {TOKEN}"
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", "ignore")


def fetch_contributions_and_streaks(start_year: int = 2023) -> dict:
    """Parse GitHub's public contributions calendar HTML for accurate multi-year totals and streaks."""
    today = datetime.date.today()
    current_year = today.year
    by_year: dict[int, int] = {}
    day_active: dict[str, bool] = {}

    for yr in range(start_year, current_year + 1):
        url = f"https://github.com/users/{USERNAME}/contributions?from={yr}-01-01&to={yr}-12-31"
        page = http_request(url)
        match = re.search(rf"([\d,]+)\s+contributions?\s+in\s+{yr}", page)
        by_year[yr] = int(match.group(1).replace(",", "")) if match else 0
        for cell in re.finditer(r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"', page):
            day_active[cell.group(1)] = int(cell.group(2)) > 0

    today_str = today.isoformat()
    valid_days = sorted(d for d in day_active if d <= today_str)
    longest_streak = 0
    running = 0
    prev_dt: datetime.date | None = None

    for d_str in valid_days:
        dt = datetime.date.fromisoformat(d_str)
        if day_active[d_str]:
            running = (running + 1) if (prev_dt and (dt - prev_dt).days == 1) else 1
            longest_streak = max(longest_streak, running)
        else:
            running = 0
        prev_dt = dt

    current_streak = 0
    cursor = today if day_active.get(today_str, False) else today - datetime.timedelta(days=1)
    while day_active.get(cursor.isoformat(), False):
        current_streak += 1
        cursor -= datetime.timedelta(days=1)

    return {
        "by_year": by_year,
        "total_contributions": sum(by_year.values()),
        "year_contributions": by_year.get(current_year, 0),
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "current_year": current_year,
        "updated_date": today_str,
    }


def fetch_graphql_profile() -> dict | None:
    """Use GraphQL (when token is present) to aggregate stars, followers, own repos, and language bytes."""
    if not TOKEN:
        return None

    query = """
    query($login: String!, $cursor: String) {
      user(login: $login) {
        followers { totalCount }
        repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, first: 100, after: $cursor) {
          totalCount
          pageInfo { hasNextPage endCursor }
          nodes {
            stargazerCount
            forkCount
            languages(first: 8, orderBy: {field: SIZE, direction: DESC}) {
              edges {
                size
                node { name color }
              }
            }
          }
        }
        allPublic: repositories(ownerAffiliations: OWNER, privacy: PUBLIC) {
          totalCount
        }
      }
    }
    """
    cursor = None
    stars = 0
    forks = 0
    own_repos = 0
    public_repos = 0
    followers = 0
    lang_bytes: dict[str, int] = {}
    lang_colors: dict[str, str] = {}

    for _ in range(10):
        payload = json.dumps({"query": query, "variables": {"login": USERNAME, "cursor": cursor}}).encode("utf-8")
        raw = http_request(
            "https://api.github.com/graphql",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        parsed = json.loads(raw)
        if "errors" in parsed or not parsed.get("data", {}).get("user"):
            return None

        user = parsed["data"]["user"]
        followers = user["followers"]["totalCount"]
        public_repos = user["allPublic"]["totalCount"]
        repo_conn = user["repositories"]
        own_repos = repo_conn["totalCount"]

        for node in repo_conn["nodes"]:
            stars += node["stargazerCount"]
            forks += node["forkCount"]
            for edge in node["languages"]["edges"]:
                lname = edge["node"]["name"]
                lang_bytes[lname] = lang_bytes.get(lname, 0) + edge["size"]
                if edge["node"].get("color"):
                    lang_colors[lname] = edge["node"]["color"]

        page_info = repo_conn["pageInfo"]
        if not page_info["hasNextPage"]:
            break
        cursor = page_info["endCursor"]

    return {
        "followers": followers,
        "public_repos": public_repos,
        "own_repos": own_repos,
        "stars": stars,
        "forks": forks,
        "lang_weights": lang_bytes,
        "lang_colors": lang_colors,
        "lang_mode": "bytes",
    }


def fetch_rest_profile() -> dict:
    """Fallback public REST aggregator when no GraphQL token is available."""
    user = json.loads(http_request(f"https://api.github.com/users/{USERNAME}"))
    repos = []
    for page in range(1, 10):
        batch = json.loads(
            http_request(f"https://api.github.com/users/{USERNAME}/repos?per_page=100&page={page}&sort=updated")
        )
        if not batch:
            break
        repos.extend(batch)

    own = [r for r in repos if not r.get("fork")]
    stars = sum(r.get("stargazers_count", 0) for r in own)
    forks = sum(r.get("forks_count", 0) for r in own)
    lang_counts: dict[str, int] = {}
    for r in own:
        lang = r.get("language")
        if lang:
            lang_counts[lang] = lang_counts.get(lang, 0) + 1

    return {
        "followers": user.get("followers", 0),
        "public_repos": user.get("public_repos", len(repos)),
        "own_repos": len(own),
        "stars": stars,
        "forks": forks,
        "lang_weights": lang_counts,
        "lang_colors": {},
        "lang_mode": "repos",
    }


def compute_rank(stats: dict, contrib: dict) -> str:
    score = (
        min(stats["stars"] / 250.0, 1.0) * 0.25
        + min(contrib["year_contributions"] / 2200.0, 1.0) * 0.35
        + min(stats["followers"] / 2500.0, 1.0) * 0.20
        + min(stats["own_repos"] / 250.0, 1.0) * 0.20
    )
    if score >= 0.85:
        return "S+"
    if score >= 0.72:
        return "S"
    if score >= 0.58:
        return "A+"
    return "A"


def allocate_waffle_cells(items: list[tuple[str, float, str]], total_cells: int = 100) -> list[str]:
    """Distribute 100 LED squares cleanly using the Largest Remainder Method."""
    if not items:
        return ["#2a3140"] * total_cells
    exact = [(item[1] / 100.0) * total_cells for item in items]
    counts = [int(x) for x in exact]
    remainder = total_cells - sum(counts)
    order = sorted(range(len(items)), key=lambda i: -(exact[i] - counts[i]))
    for i in order[:remainder]:
        counts[i] += 1
    cells: list[str] = []
    for item, cnt in zip(items, counts):
        cells.extend([item[2]] * cnt)
    return (cells + ["#2a3140"] * total_cells)[:total_cells]


def render_stats_card(stats: dict, contrib: dict) -> str:
    """Flight-deck instrument cluster with 4 recessed digital counters + rotating radar scope."""
    rank = compute_rank(stats, contrib)
    tiles = [
        ("STARS", f"{stats['stars']:,}", "#ff6b35", "totales"),
        (f"COMMITS {contrib['current_year']}", f"{contrib['year_contributions']:,}", "#4ade80", "contribuciones"),
        ("REPOSITORIOS", f"{stats['own_repos']:,}", "#64b5f6", f"{stats['public_repos']} públicos"),
        ("SEGUIDORES", f"{stats['followers']:,}", "#f5b700", "comunidad"),
    ]

    tiles_svg = []
    for idx, (lbl, val, color, sub) in enumerate(tiles):
        col = idx % 2
        row = idx // 2
        tx = 22 + col * 144
        ty = 64 + row * 82
        tiles_svg.append(
            f"""  <g transform="translate({tx}, {ty})">
    <rect width="134" height="72" rx="6" fill="#0b0e14" stroke="#2a3342" stroke-width="1"/>
    <rect x="0" y="0" width="4" height="72" rx="2" fill="{color}"/>
    <text x="14" y="18" class="tile-lbl">{html.escape(lbl)}</text>
    <text x="14" y="45" class="tile-val" fill="{color}">{html.escape(val)}</text>
    <text x="14" y="61" class="tile-sub">{html.escape(sub)}</text>
  </g>"""
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="500" height="240" viewBox="0 0 500 240" role="img" aria-label="Panel de telemetría de GitHub">
  <defs>
    <linearGradient id="radarBeam" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#4ade80" stop-opacity="0"/>
      <stop offset="100%" stop-color="#4ade80" stop-opacity="0.35"/>
    </linearGradient>
    <pattern id="gridStats" width="20" height="20" patternUnits="userSpaceOnUse">
      <path d="M 20 0 L 0 0 0 20" fill="none" stroke="#ffffff" stroke-opacity="0.03" stroke-width="1"/>
    </pattern>
  </defs>
  <style>
    .hdr {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 11.5px; font-weight: 700; fill: #f4efe6; letter-spacing: 1px; }}
    .hdr-sub {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 9px; fill: #9ca3af; }}
    .tile-lbl {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 9px; font-weight: 700; fill: #9ca3af; letter-spacing: 0.9px; }}
    .tile-val {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 23px; font-weight: 800; }}
    .tile-sub {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 10px; fill: #6b7280; }}
    .rad-lbl {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 9px; font-weight: 700; fill: #4ade80; letter-spacing: 1.5px; }}
    .rad-val {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 28px; font-weight: 900; fill: #f4efe6; }}
  </style>

  <!-- Housing -->
  <rect width="500" height="240" rx="10" fill="#131720"/>
  <rect width="500" height="240" rx="10" fill="url(#gridStats)"/>
  <rect x="1" y="1" width="498" height="238" rx="10" fill="none" stroke="#2f3848" stroke-width="1.4"/>
  <!-- Corner Screws -->
  <circle cx="10" cy="10" r="2.2" fill="#4b5563"/><circle cx="490" cy="10" r="2.2" fill="#4b5563"/>
  <circle cx="10" cy="230" r="2.2" fill="#4b5563"/><circle cx="490" cy="230" r="2.2" fill="#4b5563"/>

  <!-- Header -->
  <rect x="22" y="18" width="456" height="32" rx="4" fill="#191f2b" stroke="#2c3546"/>
  <circle cx="36" cy="34" r="3.5" fill="#4ade80">
    <animate attributeName="opacity" values="1;0.3;1" dur="2s" repeatCount="indefinite"/>
  </circle>
  <text x="48" y="38" class="hdr">FLIGHT_DECK // TELEMETRY</text>
  <text x="466" y="38" text-anchor="end" class="hdr-sub">{stats['forks']} forks · LIVE</text>

{chr(10).join(tiles_svg)}

  <!-- Animated Radar Scope -->
  <g transform="translate(396, 141)">
    <rect x="-82" y="-77" width="164" height="154" rx="8" fill="#09100e" stroke="#23362c" stroke-width="1.2"/>
    <circle cx="0" cy="-6" r="54" fill="#0c1a14" stroke="#1e3d2d" stroke-width="1.2"/>
    <circle cx="0" cy="-6" r="38" fill="none" stroke="#1e3d2d" stroke-width="1" stroke-dasharray="3 3"/>
    <circle cx="0" cy="-6" r="22" fill="none" stroke="#1e3d2d" stroke-width="1"/>
    <line x1="-54" y1="-6" x2="54" y2="-6" stroke="#1a3427" stroke-width="1"/>
    <line x1="0" y1="-60" x2="0" y2="48" stroke="#1a3427" stroke-width="1"/>

    <!-- Rotating Radar Sweep Wedge -->
    <g transform="translate(0, -6)">
      <g>
        <animateTransform attributeName="transform" type="rotate" from="0 0 0" to="360 0 0" dur="5.5s" repeatCount="indefinite"/>
        <path d="M 0 0 L 0 -54 A 54 54 0 0 1 46 -28 Z" fill="url(#radarBeam)"/>
        <line x1="0" y1="0" x2="0" y2="-54" stroke="#4ade80" stroke-width="1.5" stroke-opacity="0.85"/>
      </g>
    </g>

    <!-- Radar Blips -->
    <circle cx="-26" cy="-24" r="2.5" fill="#ff6b35"><animate attributeName="opacity" values="0.2;1;0.2" dur="2.7s" repeatCount="indefinite"/></circle>
    <circle cx="30" cy="14" r="2.2" fill="#f5b700"><animate attributeName="opacity" values="0.2;1;0.2" dur="3.4s" repeatCount="indefinite"/></circle>
    <circle cx="18" cy="-34" r="2" fill="#64b5f6"><animate attributeName="opacity" values="0.2;1;0.2" dur="2.2s" repeatCount="indefinite"/></circle>

    <!-- Center Rank Readout -->
    <circle cx="0" cy="-6" r="20" fill="#0b1310" stroke="#4ade80" stroke-opacity="0.7" stroke-width="1.5"/>
    <text x="0" y="2" text-anchor="middle" class="rad-val">{rank}</text>
    <text x="0" y="65" text-anchor="middle" class="rad-lbl">RANK // SECTOR NQN</text>
  </g>
</svg>
"""


def render_langs_card(stats: dict) -> str:
    """10x10 LED Waffle Matrix (100 squares) + crisp hardware legend."""
    weights = dict(stats["lang_weights"])
    total = sum(weights.values()) or 1
    sorted_langs = sorted(weights.items(), key=lambda x: -x[1])

    top = sorted_langs[:5]
    others_val = sum(v for _, v in sorted_langs[5:])
    items: list[tuple[str, float, str]] = []

    for name, val in top:
        pct = (val / total) * 100.0
        color = LANG_COLORS.get(name) or stats["lang_colors"].get(name) or "#94a3b8"
        items.append((name, pct, color))
    if others_val > 0:
        items.append(("Otros", (others_val / total) * 100.0, "#64748b"))

    cells = allocate_waffle_cells(items, 100)
    grid_rects = []
    # 10x10 matrix on the left (10*13 = 130x130)
    for idx, color in enumerate(cells):
        r = idx // 10
        c = idx % 10
        cx = c * 14
        cy = r * 14
        grid_rects.append(f'    <rect x="{cx}" y="{cy}" width="11" height="11" rx="2.2" fill="{color}"/>')

    legend_rows = []
    for idx, (name, pct, color) in enumerate(items[:6]):
        y = 70 + idx * 24
        legend_rows.append(
            f"""  <g transform="translate(184, {y})">
    <rect x="0" y="2" width="10" height="10" rx="2" fill="{color}"/>
    <text x="16" y="11" class="leg-name">{html.escape(name)}</text>
    <text x="172" y="11" text-anchor="end" class="leg-pct" fill="{color}">{pct:.1f}%</text>
  </g>"""
        )

    mode_label = "BYTES REALES" if stats["lang_mode"] == "bytes" else f"{stats['own_repos']} REPOS"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="380" height="240" viewBox="0 0 380 240" role="img" aria-label="Matriz de lenguajes de {USERNAME}">
  <style>
    .hdr {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 11.5px; font-weight: 700; fill: #f4efe6; letter-spacing: 0.8px; }}
    .hdr-sub {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 8.5px; font-weight: 700; fill: #ff6b35; }}
    .leg-name {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 11.5px; font-weight: 700; fill: #e5e0d8; }}
    .leg-pct {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 11px; font-weight: 700; }}
    .foot {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 8.5px; fill: #6b7280; }}
  </style>

  <rect width="380" height="240" rx="10" fill="#131720"/>
  <rect x="1" y="1" width="378" height="238" rx="10" fill="none" stroke="#2f3848" stroke-width="1.4"/>
  <circle cx="10" cy="10" r="2.2" fill="#4b5563"/><circle cx="370" cy="10" r="2.2" fill="#4b5563"/>
  <circle cx="10" cy="230" r="2.2" fill="#4b5563"/><circle cx="370" cy="230" r="2.2" fill="#4b5563"/>

  <!-- Header -->
  <rect x="20" y="18" width="340" height="32" rx="4" fill="#191f2b" stroke="#2c3546"/>
  <rect x="30" y="27" width="5" height="14" rx="1" fill="#f5b700"/>
  <text x="43" y="38" class="hdr">CODE_MATRIX // 10×10</text>
  <text x="348" y="38" text-anchor="end" class="hdr-sub">{html.escape(mode_label)}</text>

  <!-- 10x10 LED Waffle Display -->
  <rect x="20" y="64" width="151" height="151" rx="8" fill="#0b0e14" stroke="#2a3342"/>
  <g transform="translate(27, 71)">
{chr(10).join(grid_rects)}
  </g>

  <!-- Legend -->
{chr(10).join(legend_rows)}
  <text x="270" y="220" text-anchor="middle" class="foot">1 LED = 1% DEL CÓDIGO</text>
</svg>
"""


def render_streak_card(contrib: dict) -> str:
    """Andean Elevation Profile + 3 Mechanical Split-Flap Counters."""
    years = sorted(contrib["by_year"].items())[-4:]
    max_yr = max((v for _, v in years), default=1) or 1

    # Elevation coordinates for the 4 years in chart area (x=420..856, y=38..136)
    xs = [454, 576, 698, 820]
    pts = []
    for x, (yr, cnt) in zip(xs, years):
        y = 132 - int(74 * (cnt / max_yr))
        pts.append((x, y, yr, cnt))

    line_d = f"M {pts[0][0]} {pts[0][1]} C {pts[0][0]+48} {pts[0][1]}, {pts[1][0]-48} {pts[1][1]}, {pts[1][0]} {pts[1][1]} C {pts[1][0]+48} {pts[1][1]}, {pts[2][0]-48} {pts[2][1]}, {pts[2][0]} {pts[2][1]} C {pts[2][0]+48} {pts[2][1]}, {pts[3][0]-48} {pts[3][1]}, {pts[3][0]} {pts[3][1]}"
    area_d = f"{line_d} L {pts[-1][0]} 140 L {pts[0][0]} 140 Z"

    nodes_svg = []
    for idx, (x, y, yr, cnt) in enumerate(pts):
        is_cur = yr == contrib["current_year"]
        col = "#ff6b35" if is_cur else "#64b5f6"
        nodes_svg.append(
            f"""    <line x1="{x}" y1="{y}" x2="{x}" y2="140" stroke="{col}" stroke-opacity="0.28" stroke-dasharray="2 3"/>
    <circle cx="{x}" cy="{y}" r="4.5" fill="#0b0e14" stroke="{col}" stroke-width="2.2"/>
    <text x="{x}" y="{y - 10}" text-anchor="middle" class="el-val" fill="{col}">{cnt:,}</text>
    <text x="{x}" y="156" text-anchor="middle" class="el-yr">{yr}</text>"""
        )

    cur_days = contrib["current_streak"]
    cur_unit = "día" if cur_days == 1 else "días"
    long_days = contrib["longest_streak"]

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="180" viewBox="0 0 900 180" role="img" aria-label="Perfil de elevación y rachas de {USERNAME}">
  <defs>
    <linearGradient id="elevFill" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#64b5f6" stop-opacity="0.32"/>
      <stop offset="100%" stop-color="#64b5f6" stop-opacity="0.02"/>
    </linearGradient>
    <linearGradient id="elevLine" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#64b5f6"/>
      <stop offset="65%" stop-color="#4ade80"/>
      <stop offset="100%" stop-color="#ff6b35"/>
    </linearGradient>
    <path id="elevPath" d="{line_d}"/>
  </defs>
  <style>
    .odo-lbl {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 9px; font-weight: 700; fill: #9ca3af; letter-spacing: 1px; }}
    .odo-val {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 26px; font-weight: 800; }}
    .odo-sub {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 10px; fill: #6b7280; }}
    .sec-hdr {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 9.5px; font-weight: 700; fill: #9ca3af; letter-spacing: 1.2px; }}
    .el-val {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 10px; font-weight: 700; }}
    .el-yr {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 10px; font-weight: 700; fill: #e5e0d8; }}
  </style>

  <rect width="900" height="180" rx="10" fill="#131720"/>
  <rect x="1" y="1" width="898" height="178" rx="10" fill="none" stroke="#2f3848" stroke-width="1.4"/>
  <circle cx="10" cy="10" r="2.2" fill="#4b5563"/><circle cx="890" cy="10" r="2.2" fill="#4b5563"/>
  <circle cx="10" cy="170" r="2.2" fill="#4b5563"/><circle cx="890" cy="170" r="2.2" fill="#4b5563"/>

  <!-- Left 3 Mechanical Odometer Modules -->
  <g transform="translate(22, 18)">
    <!-- Total All-Time -->
    <rect width="368" height="66" rx="7" fill="#0b0e14" stroke="#2a3342"/>
    <text x="16" y="21" class="odo-lbl">CONTRIBUCIONES ({years[0][0]}–{years[-1][0]})</text>
    <text x="16" y="51" class="odo-val" fill="#64b5f6">{contrib['total_contributions']:,}</text>
    <text x="352" y="48" text-anchor="end" class="odo-sub">acumulado histórico</text>

    <!-- Current & Longest Streak split -->
    <g transform="translate(0, 76)">
      <rect width="179" height="68" rx="7" fill="#0b0e14" stroke="#2a3342"/>
      <circle cx="15" cy="17" r="3" fill="#ff6b35"><animate attributeName="opacity" values="1;0.3;1" dur="1.8s" repeatCount="indefinite"/></circle>
      <text x="25" y="20" class="odo-lbl">RACHA ACTUAL</text>
      <text x="15" y="50" class="odo-val" fill="#ff6b35">{cur_days} <tspan font-size="13" fill="#9ca3af">{cur_unit}</tspan></text>

      <rect x="189" width="179" height="68" rx="7" fill="#0b0e14" stroke="#2a3342"/>
      <text x="204" y="20" class="odo-lbl">RÉCORD MÁXIMO</text>
      <text x="204" y="50" class="odo-val" fill="#4ade80">{long_days} <tspan font-size="13" fill="#9ca3af">días</tspan></text>
    </g>
  </g>

  <!-- Right Andean Elevation Activity Profile -->
  <rect x="406" y="18" width="472" height="144" rx="7" fill="#0b0e14" stroke="#2a3342"/>
  <text x="422" y="36" class="sec-hdr">ELEVATION_PROFILE // ACTIVIDAD POR AÑO</text>
  <line x1="422" y1="140" x2="862" y2="140" stroke="#242c3a" stroke-width="1"/>

  <path d="{area_d}" fill="url(#elevFill)"/>
  <use href="#elevPath" fill="none" stroke="url(#elevLine)" stroke-width="2.6" stroke-linecap="round"/>
  <circle r="3.2" fill="#f4efe6">
    <animateMotion dur="4.5s" repeatCount="indefinite"><mpath href="#elevPath"/></animateMotion>
  </circle>

  <g>
{chr(10).join(nodes_svg)}
  </g>
</svg>
"""


def main() -> None:
    CARD_DIR.mkdir(parents=True, exist_ok=True)
    contrib = fetch_contributions_and_streaks(start_year=2023)
    stats = fetch_graphql_profile()
    if stats is None:
        stats = fetch_rest_profile()

    (CARD_DIR / "stats-card.svg").write_text(render_stats_card(stats, contrib), encoding="utf-8")
    (CARD_DIR / "langs-card.svg").write_text(render_langs_card(stats), encoding="utf-8")
    (CARD_DIR / "streak.svg").write_text(render_streak_card(contrib), encoding="utf-8")
    print(
        f"Generated cards for {USERNAME}: stars={stats['stars']}, own_repos={stats['own_repos']}, "
        f"followers={stats['followers']}, total_contrib={contrib['total_contributions']}, "
        f"cur_streak={contrib['current_streak']}, max_streak={contrib['longest_streak']}"
    )


if __name__ == "__main__":
    main()

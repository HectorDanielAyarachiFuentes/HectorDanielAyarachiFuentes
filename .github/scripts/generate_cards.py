#!/usr/bin/env python3
"""Generate dynamic, theme-matched GitHub profile SVG cards for stats, languages, and streaks."""

from __future__ import annotations

import datetime
import html
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USER", "HectorDanielAyarachiFuentes")
TOKEN = os.environ.get("METRICS_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
ROOT_DIR = Path(__file__).resolve().parents[2]
CARD_DIR = ROOT_DIR / "CARD"

LANG_COLORS = {
    "JavaScript": "#facc15",
    "TypeScript": "#38bdf8",
    "Python": "#60a5fa",
    "HTML": "#fb923c",
    "CSS": "#a855f7",
    "SCSS": "#f472b6",
    "Rust": "#f97316",
    "C++": "#ec4899",
    "Typst": "#2dd4bf",
    "Vue": "#4ade80",
    "Jupyter Notebook": "#fbbf24",
    "Java": "#f59e0b",
    "Shell": "#34d399",
}


def http_request(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> str:
    req_headers = {"User-Agent": "profile-card-generator/2.0"}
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
            if prev_dt and (dt - prev_dt).days == 1:
                running += 1
            else:
                running = 1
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
            primaryLanguage { name color }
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


def compute_rank(stats: dict, contrib: dict) -> tuple[str, float]:
    """Compute a consistent visual rank label and gauge fill ratio (0..1)."""
    score = (
        min(stats["stars"] / 250.0, 1.0) * 0.25
        + min(contrib["year_contributions"] / 2200.0, 1.0) * 0.35
        + min(stats["followers"] / 2500.0, 1.0) * 0.20
        + min(stats["own_repos"] / 250.0, 1.0) * 0.20
    )
    if score >= 0.85:
        return "S+", min(0.96, score)
    if score >= 0.72:
        return "S", min(0.92, score)
    if score >= 0.58:
        return "A+", min(0.86, score)
    return "A", max(0.65, score)


def render_stats_card(stats: dict, contrib: dict) -> str:
    rank, fill_ratio = compute_rank(stats, contrib)
    circumference = 2 * 3.14159265 * 42
    dash_offset = circumference * (1.0 - fill_ratio)

    rows = [
        ("Stars Totales", f"{stats['stars']:,}", "#38bdf8", "#818cf8", min(1.0, stats["stars"] / 200.0), "star"),
        (
            f"Contribuciones ({contrib['current_year']})",
            f"{contrib['year_contributions']:,}",
            "#a855f7",
            "#ec4899",
            min(1.0, contrib["year_contributions"] / 2200.0),
            "flame",
        ),
        (
            "Repositorios Propios",
            f"{stats['own_repos']:,}",
            "#22d3ee",
            "#3b82f6",
            min(1.0, stats["own_repos"] / 300.0),
            "repo",
        ),
        (
            "Seguidores",
            f"{stats['followers']:,}",
            "#34d399",
            "#22d3ee",
            min(1.0, stats["followers"] / 2500.0),
            "users",
        ),
    ]

    icons = {
        "star": '<path d="M6 1.2l1.45 2.95 3.25.47-2.35 2.29.55 3.24L6 8.62l-2.9 1.53.55-3.24L1.3 4.62l3.25-.47z" fill="none" stroke="#38bdf8" stroke-width="1.2" stroke-linejoin="round"/>',
        "flame": '<path d="M6.4 1.2c.2 1.8-.9 2.7-1.6 3.6-.8 1-1.3 1.9-1.3 3.1A2.7 2.7 0 0 0 6.2 10.6a2.7 2.7 0 0 0 2.7-2.7c0-1.6-.9-2.8-1.5-3.6-.4-.6-.8-1.5-1-3.1z" fill="none" stroke="#ec4899" stroke-width="1.2" stroke-linejoin="round"/>',
        "repo": '<rect x="2" y="1.8" width="8" height="8.4" rx="1.4" fill="none" stroke="#22d3ee" stroke-width="1.2"/><line x1="2" y1="4.4" x2="10" y2="4.4" stroke="#22d3ee" stroke-width="1.1"/>',
        "users": '<circle cx="4.8" cy="4.2" r="1.7" fill="none" stroke="#34d399" stroke-width="1.2"/><path d="M1.8 10c.3-1.6 1.5-2.4 3-2.4s2.7.8 3 2.4" fill="none" stroke="#34d399" stroke-width="1.2" stroke-linecap="round"/><path d="M8.3 3.2a1.4 1.4 0 0 1 0 2.6M8.9 7.8c1 .2 1.7.9 1.9 2.1" fill="none" stroke="#34d399" stroke-width="1.1" stroke-linecap="round"/>',
    }

    rows_svg = []
    for idx, (label, val, c1, c2, ratio, icon_key) in enumerate(rows):
        y = 66 + idx * 41
        bar_w = max(24, int(286 * ratio))
        rows_svg.append(
            f"""  <g transform="translate(24, {y})">
    <g transform="translate(0, 1)">{icons[icon_key]}</g>
    <text x="19" y="10" class="label">{html.escape(label)}</text>
    <text x="286" y="10" text-anchor="end" class="value">{html.escape(val)}</text>
    <rect x="0" y="17" width="286" height="5" rx="2.5" fill="#181824"/>
    <rect x="0" y="17" width="{bar_w}" height="5" rx="2.5" fill="url(#barG{idx})">
      <animate attributeName="width" from="0" to="{bar_w}" dur="0.9s" fill="freeze"/>
    </rect>
  </g>"""
        )

    bar_defs = "\n".join(
        f'    <linearGradient id="barG{i}" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="{r[2]}"/><stop offset="100%" stop-color="{r[3]}"/></linearGradient>'
        for i, r in enumerate(rows)
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="500" height="240" viewBox="0 0 500 240" role="img" aria-label="Estadísticas de GitHub de {USERNAME}">
  <defs>
    <linearGradient id="bgObsidian" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#050507"/>
      <stop offset="100%" stop-color="#0c0e17"/>
    </linearGradient>
    <linearGradient id="neonTop" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#3b82f6"/>
      <stop offset="50%" stop-color="#8b5cf6"/>
      <stop offset="100%" stop-color="#ec4899"/>
    </linearGradient>
    <linearGradient id="ringGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#38bdf8"/>
      <stop offset="50%" stop-color="#a855f7"/>
      <stop offset="100%" stop-color="#ec4899"/>
    </linearGradient>
    <pattern id="microGrid" width="28" height="28" patternUnits="userSpaceOnUse">
      <path d="M 28 0 L 0 0 0 28" fill="none" stroke="#ffffff" stroke-opacity="0.025" stroke-width="1"/>
    </pattern>
    <filter id="neonGlow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="3.5" result="blur"/>
      <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
{bar_defs}
  </defs>
  <style>
    .hdr {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 13px; font-weight: 700; fill: #f4f4f5; letter-spacing: 0.8px; }}
    .sub {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 10px; fill: #71717a; }}
    .label {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 12px; font-weight: 500; fill: #a1a1aa; }}
    .value {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 12.5px; font-weight: 700; fill: #f4f4f5; }}
    .rank-lbl {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 9.5px; fill: #a1a1aa; letter-spacing: 1.8px; }}
    .rank-val {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 28px; font-weight: 800; fill: #ffffff; }}
    .rank-sub {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 9px; fill: #8b5cf6; }}
  </style>

  <rect width="500" height="240" rx="14" fill="url(#bgObsidian)"/>
  <rect width="500" height="240" rx="14" fill="url(#microGrid)"/>
  <rect x="0.5" y="0.5" width="499" height="239" rx="14" fill="none" stroke="#27272a" stroke-width="1"/>
  <rect x="24" y="0" width="452" height="2.2" rx="1.1" fill="url(#neonTop)"/>

  <!-- Ambient radial glow -->
  <circle cx="410" cy="135" r="78" fill="#8b5cf6" opacity="0.08" filter="url(#neonGlow)"/>

  <!-- Header -->
  <circle cx="29" cy="30" r="4" fill="#34d399">
    <animate attributeName="opacity" values="1;0.35;1" dur="2.2s" repeatCount="indefinite"/>
  </circle>
  <text x="41" y="34" class="hdr">TELEMETRÍA GITHUB</text>
  <text x="476" y="34" text-anchor="end" class="sub">{stats['public_repos']} públicos · {stats['forks']} forks</text>
  <line x1="24" y1="48" x2="476" y2="48" stroke="#1f202c" stroke-width="1"/>

{chr(10).join(rows_svg)}

  <!-- Animated Dual-Ring Rank Gauge -->
  <g transform="translate(410, 140)">
    <rect x="-64" y="-76" width="128" height="152" rx="12" fill="#090910" stroke="#1e2030" stroke-width="1"/>
    <circle cx="0" cy="-6" r="49" fill="none" stroke="#3b82f6" stroke-opacity="0.25" stroke-width="1" stroke-dasharray="4 5">
      <animateTransform attributeName="transform" type="rotate" from="0 0 -6" to="360 0 -6" dur="18s" repeatCount="indefinite"/>
    </circle>
    <circle cx="0" cy="-6" r="42" fill="none" stroke="#181824" stroke-width="6"/>
    <circle cx="0" cy="-6" r="42" fill="none" stroke="url(#ringGrad)" stroke-width="6" stroke-linecap="round"
            stroke-dasharray="{circumference:.1f}" stroke-dashoffset="{dash_offset:.1f}" transform="rotate(-90 0 -6)" filter="url(#neonGlow)"/>
    <text x="0" y="-21" text-anchor="middle" class="rank-lbl">RANK</text>
    <text x="0" y="9" text-anchor="middle" class="rank-val" filter="url(#neonGlow)">{rank}</text>
    <text x="0" y="57" text-anchor="middle" class="rank-sub">LIVE METRICS</text>
  </g>
</svg>
"""


def render_langs_card(stats: dict) -> str:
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

    # Stacked bar segments inside clipped pill (width 332)
    bar_x = 0.0
    bar_w_total = 332.0
    segments = []
    for name, pct, color in items:
        seg_w = max(4.0, bar_w_total * (pct / 100.0))
        segments.append(f'      <rect x="{bar_x:.1f}" y="0" width="{seg_w + 1:.1f}" height="10" fill="{color}"/>')
        bar_x += seg_w

    rows_svg = []
    for idx, (name, pct, color) in enumerate(items[:6]):
        y = 88 + idx * 23
        mini_w = max(8, int(115 * (pct / 100.0)))
        rows_svg.append(
            f"""  <g transform="translate(24, {y})">
    <circle cx="5" cy="7" r="4" fill="{color}" filter="url(#langGlow)"/>
    <text x="17" y="11" class="lang-name">{html.escape(name)}</text>
    <rect x="150" y="5" width="115" height="4" rx="2" fill="#181824"/>
    <rect x="150" y="5" width="{mini_w}" height="4" rx="2" fill="{color}" opacity="0.9"/>
    <text x="332" y="11" text-anchor="end" class="lang-pct" fill="{color}">{pct:.1f}%</text>
  </g>"""
        )

    mode_label = "por código" if stats["lang_mode"] == "bytes" else f"{stats['own_repos']} repos"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="380" height="240" viewBox="0 0 380 240" role="img" aria-label="Lenguajes más usados por {USERNAME}">
  <defs>
    <linearGradient id="bgLang" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#050507"/>
      <stop offset="100%" stop-color="#0c0e17"/>
    </linearGradient>
    <linearGradient id="neonTopL" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#22d3ee"/>
      <stop offset="50%" stop-color="#8b5cf6"/>
      <stop offset="100%" stop-color="#ec4899"/>
    </linearGradient>
    <pattern id="microGridL" width="28" height="28" patternUnits="userSpaceOnUse">
      <path d="M 28 0 L 0 0 0 28" fill="none" stroke="#ffffff" stroke-opacity="0.025" stroke-width="1"/>
    </pattern>
    <clipPath id="pillClip">
      <rect x="0" y="0" width="332" height="10" rx="5"/>
    </clipPath>
    <filter id="langGlow" x="-40%" y="-40%" width="180%" height="180%">
      <feGaussianBlur stdDeviation="2.2" result="blur"/>
      <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <style>
    .hdr {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 13px; font-weight: 700; fill: #f4f4f5; letter-spacing: 0.8px; }}
    .sub {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 10px; fill: #71717a; }}
    .lang-name {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 12px; font-weight: 500; fill: #e4e4e7; }}
    .lang-pct {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 11.5px; font-weight: 700; }}
  </style>

  <rect width="380" height="240" rx="14" fill="url(#bgLang)"/>
  <rect width="380" height="240" rx="14" fill="url(#microGridL)"/>
  <rect x="0.5" y="0.5" width="379" height="239" rx="14" fill="none" stroke="#27272a" stroke-width="1"/>
  <rect x="24" y="0" width="332" height="2.2" rx="1.1" fill="url(#neonTopL)"/>

  <!-- Header -->
  <circle cx="29" cy="30" r="4" fill="#a855f7">
    <animate attributeName="opacity" values="1;0.4;1" dur="2.6s" repeatCount="indefinite"/>
  </circle>
  <text x="41" y="34" class="hdr">TOP LENGUAJES</text>
  <text x="356" y="34" text-anchor="end" class="sub">{html.escape(mode_label)}</text>
  <line x1="24" y1="48" x2="356" y2="48" stroke="#1f202c" stroke-width="1"/>

  <!-- Stacked progress bar -->
  <g transform="translate(24, 62)">
    <rect width="332" height="10" rx="5" fill="#181824"/>
    <g clip-path="url(#pillClip)">
{chr(10).join(segments)}
    </g>
  </g>

{chr(10).join(rows_svg)}
</svg>
"""


def render_streak_card(contrib: dict) -> str:
    years = sorted(contrib["by_year"].items())[-4:]
    max_yr = max((v for _, v in years), default=1) or 1

    year_pills = []
    start_x = 28
    slot_w = 212
    for idx, (yr, cnt) in enumerate(years):
        px = start_x + idx * slot_w
        fill_w = max(14, int(116 * (cnt / max_yr)))
        is_cur = yr == contrib["current_year"]
        color = "#ec4899" if is_cur else "#3b82f6"
        year_pills.append(
            f"""  <g transform="translate({px}, 136)">
    <text x="0" y="9" class="yr-lbl">{yr}</text>
    <rect x="36" y="2" width="116" height="6" rx="3" fill="#181824"/>
    <rect x="36" y="2" width="{fill_w}" height="6" rx="3" fill="{color}" opacity="0.9"/>
    <text x="196" y="9" text-anchor="end" class="yr-cnt">{cnt:,}</text>
  </g>"""
        )

    cur_days = contrib["current_streak"]
    cur_unit = "día consecutivo" if cur_days == 1 else "días consecutivos"
    long_days = contrib["longest_streak"]
    long_unit = "día consecutivo" if long_days == 1 else "días consecutivos"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="165" viewBox="0 0 900 165" role="img" aria-label="Racha y actividad histórica de {USERNAME}">
  <defs>
    <linearGradient id="bgStreak" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#050507"/>
      <stop offset="100%" stop-color="#0c0e17"/>
    </linearGradient>
    <linearGradient id="neonStreak" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#3b82f6"/>
      <stop offset="50%" stop-color="#8b5cf6"/>
      <stop offset="100%" stop-color="#ec4899"/>
    </linearGradient>
    <pattern id="gridStreak" width="32" height="32" patternUnits="userSpaceOnUse">
      <path d="M 32 0 L 0 0 0 32" fill="none" stroke="#ffffff" stroke-opacity="0.025" stroke-width="1"/>
    </pattern>
    <filter id="glowS" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="4" result="blur"/>
      <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <style>
    .kpi-lbl {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 10.5px; fill: #71717a; letter-spacing: 1.4px; }}
    .kpi-val {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 32px; font-weight: 800; }}
    .kpi-sub {{ font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; font-size: 11px; fill: #a1a1aa; }}
    .yr-lbl {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 10.5px; fill: #a1a1aa; font-weight: 600; }}
    .yr-cnt {{ font-family: 'Fira Code', ui-monospace, monospace; font-size: 10.5px; fill: #e4e4e7; font-weight: 700; }}
  </style>

  <rect width="900" height="165" rx="14" fill="url(#bgStreak)"/>
  <rect width="900" height="165" rx="14" fill="url(#gridStreak)"/>
  <rect x="0.5" y="0.5" width="899" height="164" rx="14" fill="none" stroke="#27272a" stroke-width="1"/>
  <rect x="28" y="0" width="844" height="2.2" rx="1.1" fill="url(#neonStreak)"/>

  <!-- 3 KPI Cards -->
  <rect x="24" y="16" width="272" height="96" rx="10" fill="#090910" stroke="#1e2030" stroke-width="1"/>
  <rect x="314" y="16" width="272" height="96" rx="10" fill="#0b0b14" stroke="#8b5cf6" stroke-opacity="0.45" stroke-width="1"/>
  <rect x="604" y="16" width="272" height="96" rx="10" fill="#090910" stroke="#1e2030" stroke-width="1"/>

  <!-- Left: All-time Contributions -->
  <g transform="translate(160, 38)">
    <text x="0" y="0" text-anchor="middle" class="kpi-lbl">CONTRIBUCIONES TOTALES</text>
    <text x="0" y="38" text-anchor="middle" class="kpi-val" fill="#38bdf8" filter="url(#glowS)">{contrib['total_contributions']:,}</text>
    <text x="0" y="58" text-anchor="middle" class="kpi-sub">Acumulado {years[0][0]} – {years[-1][0]}</text>
  </g>

  <!-- Center: Current Streak -->
  <g transform="translate(450, 38)">
    <text x="0" y="0" text-anchor="middle" class="kpi-lbl">RACHA ACTUAL</text>
    <text x="0" y="38" text-anchor="middle" class="kpi-val" fill="#fb923c" filter="url(#glowS)">{cur_days}</text>
    <text x="0" y="58" text-anchor="middle" class="kpi-sub">{cur_unit} · hoy</text>
  </g>

  <!-- Right: Longest Streak -->
  <g transform="translate(740, 38)">
    <text x="0" y="0" text-anchor="middle" class="kpi-lbl">RACHA MÁXIMA</text>
    <text x="0" y="38" text-anchor="middle" class="kpi-val" fill="#34d399" filter="url(#glowS)">{long_days}</text>
    <text x="0" y="58" text-anchor="middle" class="kpi-sub">{long_unit} · récord</text>
  </g>

  <!-- Yearly Timeline Footer -->
  <line x1="24" y1="124" x2="876" y2="124" stroke="#1f202c" stroke-width="1"/>
{chr(10).join(year_pills)}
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
        f"Updated SVGs for {USERNAME}: stars={stats['stars']}, own_repos={stats['own_repos']}, "
        f"followers={stats['followers']}, total_contrib={contrib['total_contributions']}, "
        f"cur_streak={contrib['current_streak']}, max_streak={contrib['longest_streak']}"
    )


if __name__ == "__main__":
    main()

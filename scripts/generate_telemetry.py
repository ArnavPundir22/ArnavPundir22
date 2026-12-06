#!/usr/bin/env python3
"""Generate animated self-hosted GitHub telemetry SVG from live GitHub API data."""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import urllib.request
from collections import Counter

USERNAME = os.environ.get("GITHUB_USERNAME", "ArnavPundir22")
OUTPUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "assets",
    "github-telemetry.svg",
)

LANG_COLORS = {
    "Python": "#3572A5",
    "TypeScript": "#3178C6",
    "JavaScript": "#F1E05A",
    "HTML": "#E34C26",
    "CSS": "#563D7C",
    "C++": "#F34B7D",
    "C": "#555555",
    "Java": "#B07219",
    "Jupyter Notebook": "#DA5B0B",
    "Shell": "#89E051",
}
FALLBACK_PALETTE = ["#8b5cf6", "#06b6d4", "#10b981", "#f472b6", "#f59e0b", "#64748b"]


def _request_json(url: str, headers: dict[str, str], body: bytes | None = None) -> dict | list:
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_github_stats() -> dict:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{USERNAME}-profile-telemetry",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    user = _request_json(f"https://api.github.com/users/{USERNAME}", headers)

    repos: list[dict] = []
    page = 1
    while True:
        batch = _request_json(
            f"https://api.github.com/users/{USERNAME}/repos?per_page=100&page={page}",
            headers,
        )
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    non_forks = [r for r in repos if not r.get("fork")]
    stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    forks = sum(int(r.get("forks_count", 0)) for r in repos)

    top_repos = sorted(
        non_forks,
        key=lambda r: (int(r.get("stargazers_count", 0)), int(r.get("forks_count", 0))),
        reverse=True,
    )[:3]

    # Prefer exact GraphQL byte-level language & commit totals when GITHUB_TOKEN is available.
    commits_total: int | None = None
    prs_total: int | None = None
    lang_weights: Counter[str] = Counter()
    lang_mode = "REPO SHARE"

    if token:
        gql_query = """
        query($login: String!) {
          user(login: $login) {
            contributionsCollection {
              totalCommitContributions
              restrictedContributionsCount
            }
            pullRequests(states: [MERGED]) {
              totalCount
            }
            repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
              nodes {
                languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                  edges {
                    size
                    node { name color }
                  }
                }
              }
            }
          }
        }
        """
        payload = json.dumps({"query": gql_query, "variables": {"login": USERNAME}}).encode("utf-8")
        gql_headers = {**headers, "Content-Type": "application/json"}
        gql = _request_json("https://api.github.com/graphql", gql_headers, body=payload)
        u_data = (gql.get("data") or {}).get("user")
        if u_data:
            cc = u_data.get("contributionsCollection") or {}
            commits_total = int(cc.get("totalCommitContributions", 0)) + int(
                cc.get("restrictedContributionsCount", 0)
            )
            prs_total = int((u_data.get("pullRequests") or {}).get("totalCount", 0))
            for repo_node in (u_data.get("repositories") or {}).get("nodes", []):
                for edge in (repo_node.get("languages") or {}).get("edges", []):
                    name = (edge.get("node") or {}).get("name")
                    color = (edge.get("node") or {}).get("color")
                    size = int(edge.get("size", 0))
                    if name and size > 0:
                        lang_weights[name] += size
                        if color and name not in LANG_COLORS:
                            LANG_COLORS[name] = color
            if lang_weights:
                lang_mode = "BYTE VOLUME"

    if not lang_weights:
        for r in non_forks:
            lang = r.get("language")
            if lang:
                lang_weights[lang] += 1

    total_w = sum(lang_weights.values()) or 1
    top_langs = [
        {
            "name": name,
            "pct": (val / total_w) * 100.0,
            "color": LANG_COLORS.get(name, FALLBACK_PALETTE[idx % len(FALLBACK_PALETTE)]),
        }
        for idx, (name, val) in enumerate(lang_weights.most_common(6))
    ]

    return {
        "public_repos": int(user.get("public_repos", len(repos))),
        "original_repos": len(non_forks),
        "followers": int(user.get("followers", 0)),
        "stars": stars,
        "forks": forks,
        "commits_total": commits_total,
        "prs_total": prs_total,
        "top_repos": [(r["name"], int(r.get("stargazers_count", 0))) for r in top_repos],
        "top_langs": top_langs,
        "lang_mode": lang_mode,
        "synced_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d UTC"),
    }


def render_svg(stats: dict) -> str:
    repos_val = f"{stats['public_repos']}"
    repos_sub = f"{stats['original_repos']} original · {stats['public_repos'] - stats['original_repos']} forks"
    stars_val = f"{stats['stars']}"
    stars_sub = f"{stats['forks']} forks across repos"
    followers_val = f"{stats['followers']}"
    followers_sub = "github.com/ArnavPundir22"

    if stats["commits_total"] is not None:
        fourth_label = "COMMITS (12M)"
        fourth_val = f"{stats['commits_total']}"
        fourth_sub = f"{stats['prs_total'] or 17} merged PRs"
    else:
        fourth_label = "MERGED OSS PRs"
        fourth_val = "17+"
        fourth_sub = "10 repos · NSoC '26"

    def _short(name: str, limit: int = 16) -> str:
        return name if len(name) <= limit else name[: limit - 1] + "…"

    top_repo_text = " · ".join(f"{_short(name)} ★{s}" for name, s in stats["top_repos"])

    # Build stacked multi-color bar segments (width = 518px)
    bar_x = 644.0
    bar_w_total = 518.0
    stacked_segments = []
    for idx, item in enumerate(stats["top_langs"]):
        seg_w = max(2.0, bar_w_total * (item["pct"] / 100.0))
        if idx == len(stats["top_langs"]) - 1:
            seg_w = max(2.0, (644.0 + bar_w_total) - bar_x)
        stacked_segments.append(
            f'<rect x="{bar_x:.1f}" y="70" width="{seg_w:.1f}" height="10" fill="{item["color"]}"/>'
        )
        bar_x += seg_w

    # Build individual animated horizontal progress rows
    lang_rows = []
    for idx, item in enumerate(stats["top_langs"][:5]):
        y = 112 + idx * 30
        delay = 0.04 + idx * 0.06
        fill_w = max(8.0, 290.0 * (item["pct"] / 100.0))
        safe_name = html.escape(item["name"])
        pct_str = f"{item['pct']:.1f}%"
        lang_rows.append(
            f"""
  <g class="row-{idx}">
    <circle cx="652" cy="{y}" r="4.5" fill="{item['color']}"/>
    <text x="666" y="{y + 4}" class="sans" font-size="12.5" font-weight="600" fill="#e2e8f0">{safe_name}</text>
    <rect x="812" y="{y - 5}" width="290" height="8" rx="4" fill="#1e293b"/>
    <rect x="812" y="{y - 5}" width="{fill_w:.1f}" height="8" rx="4" fill="{item['color']}" class="bar-grow" style="animation-delay: {delay:.2f}s"/>
    <text x="1162" y="{y + 4}" text-anchor="end" class="mono" font-size="11.5" font-weight="600" fill="#94a3b8">{pct_str}</text>
  </g>"""
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 286" width="1200" height="286" role="img" aria-label="Arnav Pundir Live GitHub Telemetry and Language Distribution">
  <defs>
    <linearGradient id="tBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#090d16"/>
      <stop offset="100%" stop-color="#0e1525"/>
    </linearGradient>
    <linearGradient id="barSheen" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0"/>
      <stop offset="50%" stop-color="#ffffff" stop-opacity="0.35"/>
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>
    </linearGradient>
    <clipPath id="stackClip">
      <rect x="644" y="70" width="518" height="10" rx="5"/>
    </clipPath>
    <style>
      .sans {{ font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; }}
      .mono {{ font-family: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
      @keyframes growX {{
        0% {{ transform: scaleX(0.35); opacity: 0.7; }}
        100% {{ transform: scaleX(1); opacity: 1; }}
      }}
      @keyframes fadeIn {{
        0% {{ opacity: 0.78; transform: translateY(4px); }}
        100% {{ opacity: 1; transform: translateY(0); }}
      }}
      @keyframes pulseLive {{
        0%, 100% {{ opacity: 0.4; transform: scale(0.9); }}
        50% {{ opacity: 1; transform: scale(1.2); }}
      }}
      @keyframes sheenSlide {{
        0% {{ transform: translateX(-120px); opacity: 0; }}
        20% {{ opacity: 1; }}
        80% {{ opacity: 1; }}
        100% {{ transform: translateX(520px); opacity: 0; }}
      }}
      @keyframes sparkWave {{
        0%, 100% {{ transform: scaleY(0.35); }}
        50% {{ transform: scaleY(1); }}
      }}
      .sheen {{ animation: sheenSlide 3.8s ease-in-out infinite; }}
      .sw1 {{ transform-box: fill-box; transform-origin: bottom; animation: sparkWave 1.4s ease-in-out 0s infinite; }}
      .sw2 {{ transform-box: fill-box; transform-origin: bottom; animation: sparkWave 1.4s ease-in-out 0.25s infinite; }}
      .sw3 {{ transform-box: fill-box; transform-origin: bottom; animation: sparkWave 1.4s ease-in-out 0.5s infinite; }}
      .sw4 {{ transform-box: fill-box; transform-origin: bottom; animation: sparkWave 1.4s ease-in-out 0.75s infinite; }}
      .bar-grow {{
        transform-box: fill-box;
        transform-origin: left center;
        animation: growX 0.75s cubic-bezier(0.16, 1, 0.3, 1) both;
      }}
      .stack-grow {{
        transform-box: fill-box;
        transform-origin: left center;
        animation: growX 0.8s cubic-bezier(0.16, 1, 0.3, 1) 0s both;
      }}
      .panel-l {{ animation: fadeIn 0.45s cubic-bezier(0.16, 1, 0.3, 1) 0s both; }}
      .panel-r {{ animation: fadeIn 0.45s cubic-bezier(0.16, 1, 0.3, 1) 0.05s both; }}
      .live {{ transform-box: fill-box; transform-origin: center; animation: pulseLive 2.2s ease-in-out infinite; }}
    </style>
  </defs>

  <!-- LEFT PANEL: GITHUB TELEMETRY -->
  <g class="panel-l">
    <rect x="6" y="6" width="582" height="274" rx="16" fill="url(#tBg)" stroke="#8b5cf6" stroke-opacity="0.32" stroke-width="1.2"/>
    <circle cx="32" cy="32" r="4" fill="#10b981" class="live"/>
    <text x="46" y="36" class="mono" font-size="11.5" font-weight="700" fill="#e2e8f0" letter-spacing="1.1">GITHUB TELEMETRY // LIVE API</text>
    <text x="562" y="36" text-anchor="end" class="mono" font-size="10.2" fill="#64748b">{html.escape(stats['synced_at'])}</text>
    <line x1="28" y1="52" x2="564" y2="52" stroke="#1e293b" stroke-width="1"/>

    <!-- Metric Tile 1 -->
    <rect x="28" y="68" width="258" height="78" rx="11" fill="#111827" stroke="#1e293b" stroke-width="1"/>
    <text x="46" y="90" class="mono" font-size="10" font-weight="600" fill="#a78bfa" letter-spacing="0.8">PUBLIC REPOSITORIES</text>
    <text x="46" y="122" class="sans" font-size="28" font-weight="800" fill="#ffffff">{html.escape(repos_val)}</text>
    <text x="116" y="120" class="mono" font-size="10.5" fill="#94a3b8">{html.escape(repos_sub)}</text>

    <!-- Metric Tile 2 -->
    <rect x="306" y="68" width="258" height="78" rx="11" fill="#111827" stroke="#1e293b" stroke-width="1"/>
    <text x="324" y="90" class="mono" font-size="10" font-weight="600" fill="#22d3ee" letter-spacing="0.8">TOTAL REPO STARS</text>
    <text x="324" y="122" class="sans" font-size="28" font-weight="800" fill="#ffffff">{html.escape(stars_val)}</text>
    <text x="386" y="120" class="mono" font-size="10.5" fill="#94a3b8">{html.escape(stars_sub)}</text>

    <!-- Metric Tile 3 -->
    <rect x="28" y="158" width="258" height="78" rx="11" fill="#111827" stroke="#1e293b" stroke-width="1"/>
    <text x="46" y="180" class="mono" font-size="10" font-weight="600" fill="#34d399" letter-spacing="0.8">GITHUB FOLLOWERS</text>
    <text x="46" y="212" class="sans" font-size="28" font-weight="800" fill="#ffffff">{html.escape(followers_val)}</text>
    <text x="110" y="210" class="mono" font-size="10.5" fill="#94a3b8">{html.escape(followers_sub)}</text>

    <!-- Metric Tile 4 -->
    <rect x="306" y="158" width="258" height="78" rx="11" fill="#111827" stroke="#1e293b" stroke-width="1"/>
    <text x="324" y="180" class="mono" font-size="10" font-weight="600" fill="#f472b6" letter-spacing="0.8">{html.escape(fourth_label)}</text>
    <text x="324" y="212" class="sans" font-size="25" font-weight="800" fill="#ffffff">{html.escape(fourth_val)}</text>
    <text x="412" y="210" class="mono" font-size="10.2" fill="#94a3b8">{html.escape(fourth_sub)}</text>

    <!-- Top Repos Strip + Animated Activity Spark Bars -->
    <text x="28" y="262" class="mono" font-size="10.5" fill="#94a3b8">TOP REPOS: <tspan fill="#cbd5e1">{html.escape(top_repo_text)}</tspan></text>
    <g transform="translate(522, 248)">
      <rect x="0" y="0" width="4" height="16" rx="2" fill="#8b5cf6" class="sw1"/>
      <rect x="8" y="0" width="4" height="16" rx="2" fill="#22d3ee" class="sw2"/>
      <rect x="16" y="0" width="4" height="16" rx="2" fill="#10b981" class="sw3"/>
      <rect x="24" y="0" width="4" height="16" rx="2" fill="#a78bfa" class="sw4"/>
      <rect x="32" y="0" width="4" height="16" rx="2" fill="#22d3ee" class="sw2"/>
    </g>
  </g>

  <!-- RIGHT PANEL: LANGUAGE DISTRIBUTION -->
  <g class="panel-r">
    <rect x="612" y="6" width="582" height="274" rx="16" fill="url(#tBg)" stroke="#06b6d4" stroke-opacity="0.32" stroke-width="1.2"/>
    <circle cx="638" cy="32" r="4" fill="#22d3ee" class="live"/>
    <text x="652" y="36" class="mono" font-size="11.5" font-weight="700" fill="#e2e8f0" letter-spacing="1.1">LANGUAGE TELEMETRY</text>
    <text x="1166" y="36" text-anchor="end" class="mono" font-size="10.2" fill="#64748b">{html.escape(stats['lang_mode'])}</text>
    <line x1="634" y1="52" x2="1170" y2="52" stroke="#1e293b" stroke-width="1"/>

    <!-- Stacked Overview Bar + Moving Sheen -->
    <g clip-path="url(#stackClip)" class="stack-grow">
      {"".join(stacked_segments)}
      <rect x="644" y="70" width="90" height="10" fill="url(#barSheen)" class="sheen"/>
    </g>

    <!-- Individual Animated Bars -->
    {"".join(lang_rows)}

    <text x="644" y="262" class="mono" font-size="10.5" fill="#94a3b8">CORE STACK: <tspan fill="#cbd5e1">PYTHON · TYPESCRIPT · JAVASCRIPT · C++ · SQL</tspan></text>
  </g>
</svg>
"""


def main() -> None:
    stats = fetch_github_stats()
    svg = render_svg(stats)
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print(f"Generated {OUTPUT_PATH} ({stats['public_repos']} repos, {stats['stars']} stars)")


if __name__ == "__main__":
    main()

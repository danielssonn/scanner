#!/usr/bin/env python3
"""
Engineering Maturity Scanner
Analyzes GitHub repositories for engineering maturity signals.

Usage:
    python scanner.py --repos repo1,repo2,repo3 --token YOUR_GITHUB_TOKEN
    python scanner.py --repos-file repos.txt --token YOUR_GITHUB_TOKEN
    python scanner.py --org YOUR_ORG --token YOUR_GITHUB_TOKEN
"""

import argparse
import json
import os
import sys
import base64
from datetime import datetime, timedelta
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Optional, Any
import requests
from concurrent.futures import ThreadPoolExecutor


# =============================================================================
# Configuration
# =============================================================================

THRESHOLDS = {
    "commits_30d": (15, 30, 60),        # L1, L2, L3
    "branch_age_days": (14, 5, 1),       # L1, L2, L3 (lower is better)
    "commit_size": (500, 200, 100),      # L1, L2, L3 (lower is better)
    "contributors": (2, 3, 4),           # L1, L2, L3
    "top_contributor_pct": (80, 50, 35), # L1, L2, L3 (lower is better)
    "pr_merge_days": (7, 2, 0.17),       # L1, L2, L3 (lower is better)
}


# =============================================================================
# Data Models
# =============================================================================

@dataclass
class RepoMetrics:
    # Commit patterns
    commits_30d: int = 0
    commits_90d: int = 0
    avg_commit_size: int = 0

    # Branch health
    active_branches: int = 0
    avg_branch_age_days: float = 0
    default_branch: str = "main"

    # Contributors
    contributors_90d: int = 0
    contributors_all: int = 0
    top_contributor_pct: float = 0
    top_contributor: str = ""
    bus_factor: int = 0

    # PRs
    open_prs: int = 0
    avg_pr_merge_days: float = 0
    stale_prs: int = 0

    # Code quality
    has_readme: bool = False
    has_contributing: bool = False
    has_license: bool = False
    has_codeowners: bool = False

    # Pipeline
    has_ci: bool = False
    ci_platform: str = ""
    has_tests: bool = False
    has_security_scan: bool = False
    has_linting: bool = False

    # Security
    has_security_policy: bool = False
    has_dependabot: bool = False
    branch_protection: bool = False


@dataclass
class RepoReport:
    repo_name: str
    repo_url: str = ""
    scan_timestamp: str = ""

    metrics: RepoMetrics = field(default_factory=RepoMetrics)

    # Scores (0-10 each)
    scores: Dict[str, int] = field(default_factory=dict)
    overall_score: int = 0
    max_score: int = 80
    maturity_level: str = "Unknown"

    issues: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


# =============================================================================
# GitHub API Client
# =============================================================================

class GitHubClient:
    def __init__(self, token: str = None):
        self.base_url = "https://api.github.com"
        self.headers = {"Accept": "application/vnd.github.v3+json"}
        if token:
            self.headers["Authorization"] = f"token {token}"

    def get(self, endpoint: str, params: Dict = None) -> Optional[Any]:
        try:
            resp = requests.get(f"{self.base_url}/{endpoint}",
                              headers=self.headers, params=params, timeout=30)
            return resp.json() if resp.status_code == 200 else None
        except Exception:
            return None

    def get_paginated(self, endpoint: str, params: Dict = None, max_pages: int = 5) -> List:
        results = []
        params = params or {}
        params['per_page'] = 100

        for page in range(1, max_pages + 1):
            params['page'] = page
            data = self.get(endpoint, params)
            if not data:
                break
            results.extend(data)
            if len(data) < 100:
                break
        return results


# =============================================================================
# Scanner
# =============================================================================

class MaturityScanner:
    def __init__(self, token: str):
        self.client = GitHubClient(token)

    def scan_repo(self, repo_full_name: str) -> RepoReport:
        parts = repo_full_name.split('/')
        if len(parts) != 2:
            return RepoReport(repo_name=repo_full_name, errors=[f"Invalid format: {repo_full_name}"])

        owner, repo = parts
        print(f"Scanning {repo_full_name}...")

        repo_info = self.client.get(f"repos/{owner}/{repo}")
        if not repo_info:
            return RepoReport(repo_name=repo_full_name, errors=["Could not access repository"])

        report = RepoReport(
            repo_name=repo_full_name,
            repo_url=repo_info.get('html_url', ''),
            scan_timestamp=datetime.utcnow().isoformat()
        )

        try:
            m = report.metrics
            m.default_branch = repo_info.get('default_branch', 'main')

            # Analyze commits
            self._analyze_commits(owner, repo, m)

            # Analyze branches
            self._analyze_branches(owner, repo, m)

            # Analyze contributors
            self._analyze_contributors(owner, repo, m)

            # Analyze PRs
            self._analyze_prs(owner, repo, m)

            # Analyze repo contents (docs, CI, deps)
            self._analyze_contents(owner, repo, m)

            # Analyze security
            self._analyze_security(owner, repo, m)

            # Calculate scores
            self._calculate_scores(report)

            # Generate findings
            self._generate_findings(report)

        except Exception as e:
            report.errors.append(str(e))

        return report

    def _analyze_commits(self, owner: str, repo: str, m: RepoMetrics):
        since_90d = (datetime.utcnow() - timedelta(days=90)).isoformat()
        commits = self.client.get_paginated(f"repos/{owner}/{repo}/commits",
                                            {'since': since_90d}, max_pages=10)
        if not commits:
            return

        m.commits_90d = len(commits)
        since_30d = (datetime.utcnow() - timedelta(days=30)).strftime('%Y-%m-%d')
        m.commits_30d = sum(1 for c in commits
                          if c.get('commit', {}).get('author', {}).get('date', '')[:10] >= since_30d)

        # Sample commit sizes (first 10 to reduce API calls)
        sizes = []
        for commit in commits[:10]:
            detail = self.client.get(f"repos/{owner}/{repo}/commits/{commit['sha']}")
            if detail and 'stats' in detail:
                sizes.append(detail['stats'].get('total', 0))
        m.avg_commit_size = int(sum(sizes) / len(sizes)) if sizes else 0

    def _analyze_branches(self, owner: str, repo: str, m: RepoMetrics):
        branches = self.client.get_paginated(f"repos/{owner}/{repo}/branches", max_pages=3)
        if not branches:
            return

        m.active_branches = len(branches)
        now = datetime.utcnow()
        ages = []

        for branch in branches[:10]:  # Sample first 10
            detail = self.client.get(f"repos/{owner}/{repo}/branches/{branch['name']}")
            if detail:
                date_str = detail.get('commit', {}).get('commit', {}).get('author', {}).get('date', '')
                if date_str:
                    try:
                        dt = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
                        ages.append((now - dt.replace(tzinfo=None)).days)
                    except ValueError:
                        pass

        m.avg_branch_age_days = sum(ages) / len(ages) if ages else 0

    def _analyze_contributors(self, owner: str, repo: str, m: RepoMetrics):
        contributors = self.client.get_paginated(f"repos/{owner}/{repo}/contributors", max_pages=3)
        if not contributors:
            return

        m.contributors_all = len(contributors)
        total = sum(c.get('contributions', 0) for c in contributors)

        if total > 0:
            top = max(contributors, key=lambda x: x.get('contributions', 0))
            m.top_contributor = top.get('login', '')
            m.top_contributor_pct = (top.get('contributions', 0) / total) * 100

            # Bus factor
            sorted_c = sorted(contributors, key=lambda x: x.get('contributions', 0), reverse=True)
            cumulative = 0
            for i, c in enumerate(sorted_c, 1):
                cumulative += c.get('contributions', 0)
                if cumulative >= total * 0.5:
                    m.bus_factor = i
                    break

        # Recent contributors
        since_90d = (datetime.utcnow() - timedelta(days=90)).isoformat()
        commits = self.client.get_paginated(f"repos/{owner}/{repo}/commits",
                                            {'since': since_90d}, max_pages=3)
        authors = {c.get('author', {}).get('login') for c in commits if c.get('author')}
        m.contributors_90d = len(authors - {None})

    def _analyze_prs(self, owner: str, repo: str, m: RepoMetrics):
        prs = self.client.get_paginated(f"repos/{owner}/{repo}/pulls", {'state': 'all'}, max_pages=3)
        if not prs:
            return

        now = datetime.utcnow()
        open_prs = [p for p in prs if p.get('state') == 'open']
        merged_prs = [p for p in prs if p.get('merged_at')]

        m.open_prs = len(open_prs)

        # Stale PRs
        for pr in open_prs:
            try:
                created = datetime.fromisoformat(pr['created_at'].replace('Z', '+00:00'))
                if (now - created.replace(tzinfo=None)).days > 14:
                    m.stale_prs += 1
            except (KeyError, ValueError):
                pass

        # Merge time
        merge_times = []
        for pr in merged_prs[:30]:
            try:
                created = datetime.fromisoformat(pr['created_at'].replace('Z', '+00:00'))
                merged = datetime.fromisoformat(pr['merged_at'].replace('Z', '+00:00'))
                merge_times.append((merged - created).total_seconds() / 86400)
            except (KeyError, ValueError):
                pass
        m.avg_pr_merge_days = sum(merge_times) / len(merge_times) if merge_times else 0

    def _analyze_contents(self, owner: str, repo: str, m: RepoMetrics):
        contents = self.client.get(f"repos/{owner}/{repo}/contents/")
        if not contents:
            return

        files = {item['name'].lower() for item in contents if item.get('type') == 'file'}
        dirs = {item['name'].lower() for item in contents if item.get('type') == 'dir'}

        # Documentation
        m.has_readme = any(f.startswith('readme') for f in files)
        m.has_contributing = 'contributing.md' in files
        m.has_license = any(f.startswith('license') for f in files)

        # CODEOWNERS
        if '.github' in dirs:
            gh_contents = self.client.get(f"repos/{owner}/{repo}/contents/.github")
            if gh_contents:
                gh_files = {item['name'].lower() for item in gh_contents if item.get('type') == 'file'}
                m.has_codeowners = 'codeowners' in gh_files

        # CI/CD
        ci_configs = {
            '.travis.yml': 'Travis CI', 'jenkinsfile': 'Jenkins',
            'azure-pipelines.yml': 'Azure', '.gitlab-ci.yml': 'GitLab',
        }
        for cfg, platform in ci_configs.items():
            if cfg in files:
                m.has_ci, m.ci_platform = True, platform

        # GitHub Actions
        workflows = self.client.get(f"repos/{owner}/{repo}/contents/.github/workflows")
        if workflows:
            m.has_ci, m.ci_platform = True, "GitHub Actions"

            for wf in workflows[:3]:
                if wf.get('type') == 'file' and wf['name'].endswith(('.yml', '.yaml')):
                    content = self.client.get(f"repos/{owner}/{repo}/contents/.github/workflows/{wf['name']}")
                    if content and content.get('content'):
                        try:
                            decoded = base64.b64decode(content['content']).decode().lower()
                            if any(x in decoded for x in ['test', 'pytest', 'jest', 'npm test']):
                                m.has_tests = True
                            if any(x in decoded for x in ['snyk', 'codeql', 'trivy', 'semgrep']):
                                m.has_security_scan = True
                            if any(x in decoded for x in ['lint', 'eslint', 'pylint', 'flake8']):
                                m.has_linting = True
                        except Exception:
                            pass

        # Dependabot
        if self.client.get(f"repos/{owner}/{repo}/contents/.github/dependabot.yml"):
            m.has_dependabot = True

    def _analyze_security(self, owner: str, repo: str, m: RepoMetrics):
        if self.client.get(f"repos/{owner}/{repo}/contents/SECURITY.md"):
            m.has_security_policy = True
        if self.client.get(f"repos/{owner}/{repo}/contents/.github/SECURITY.md"):
            m.has_security_policy = True

        protection = self.client.get(f"repos/{owner}/{repo}/branches/{m.default_branch}/protection")
        m.branch_protection = protection is not None

    def _calculate_scores(self, report: RepoReport):
        m = report.metrics
        s = report.scores

        # Commits (0-10)
        thresholds = THRESHOLDS["commits_30d"]
        if m.commits_30d >= thresholds[2]: s['commits'] = 10
        elif m.commits_30d >= thresholds[1]: s['commits'] = 7
        elif m.commits_30d >= thresholds[0]: s['commits'] = 4
        else: s['commits'] = 1

        # Adjust for commit size
        if m.avg_commit_size > 0:
            size_thresh = THRESHOLDS["commit_size"]
            if m.avg_commit_size <= size_thresh[2]: s['commits'] = min(10, s['commits'] + 2)
            elif m.avg_commit_size > size_thresh[0]: s['commits'] = max(0, s['commits'] - 2)

        # Branches (0-10)
        age_thresh = THRESHOLDS["branch_age_days"]
        if m.avg_branch_age_days <= age_thresh[2]: s['branches'] = 10
        elif m.avg_branch_age_days <= age_thresh[1]: s['branches'] = 7
        elif m.avg_branch_age_days <= age_thresh[0]: s['branches'] = 4
        else: s['branches'] = 2

        # Contributors (0-10)
        contrib_thresh = THRESHOLDS["contributors"]
        top_thresh = THRESHOLDS["top_contributor_pct"]

        contrib_score = 0
        if m.contributors_90d >= contrib_thresh[2]: contrib_score = 5
        elif m.contributors_90d >= contrib_thresh[1]: contrib_score = 3
        elif m.contributors_90d >= contrib_thresh[0]: contrib_score = 2

        if m.top_contributor_pct <= top_thresh[2]: contrib_score += 5
        elif m.top_contributor_pct <= top_thresh[1]: contrib_score += 3
        elif m.top_contributor_pct <= top_thresh[0]: contrib_score += 1
        s['contributors'] = contrib_score

        # PRs (0-10)
        pr_thresh = THRESHOLDS["pr_merge_days"]
        if m.avg_pr_merge_days <= pr_thresh[2]: s['prs'] = 10
        elif m.avg_pr_merge_days <= pr_thresh[1]: s['prs'] = 7
        elif m.avg_pr_merge_days <= pr_thresh[0]: s['prs'] = 4
        else: s['prs'] = 2
        if m.stale_prs > 3: s['prs'] = max(0, s['prs'] - 2)

        # Docs (0-10)
        s['docs'] = sum([m.has_readme * 3, m.has_contributing * 2,
                        m.has_license * 2, m.has_codeowners * 3])

        # Pipeline (0-10)
        s['pipeline'] = sum([m.has_ci * 3, m.has_tests * 3,
                            m.has_security_scan * 2, m.has_linting * 2])

        # Security (0-10)
        s['security'] = sum([m.has_security_policy * 2, m.has_dependabot * 3,
                            m.branch_protection * 5])

        # Dependencies (0-10) - simplified, just dependabot
        s['deps'] = 10 if m.has_dependabot else 0

        # Overall
        report.overall_score = sum(s.values())
        pct = (report.overall_score / report.max_score) * 100

        if pct >= 80: report.maturity_level = "L3"
        elif pct >= 55: report.maturity_level = "L2"
        elif pct >= 30: report.maturity_level = "L1"
        else: report.maturity_level = "Below L1"

    def _generate_findings(self, report: RepoReport):
        m = report.metrics

        # Critical
        if m.top_contributor_pct > 85:
            report.issues.append(f"Single contributor owns {m.top_contributor_pct:.0f}% of commits")
        if not m.has_ci:
            report.issues.append("No CI/CD pipeline detected")
        if m.commits_30d < 5:
            report.issues.append(f"Only {m.commits_30d} commits in last 30 days")

        # Warnings
        if m.contributors_90d < 3:
            report.warnings.append(f"Only {m.contributors_90d} active contributors")
        if m.avg_branch_age_days > 7:
            report.warnings.append(f"Average branch age is {m.avg_branch_age_days:.1f} days")
        if m.avg_pr_merge_days > 3:
            report.warnings.append(f"Average PR merge time is {m.avg_pr_merge_days:.1f} days")
        if not m.branch_protection:
            report.warnings.append("Branch protection not enabled")

        # Recommendations
        if not m.has_security_scan:
            report.recommendations.append("Add security scanning (Dependabot, Snyk, CodeQL)")
        if not m.has_dependabot:
            report.recommendations.append("Enable Dependabot for dependency updates")
        if not m.has_codeowners:
            report.recommendations.append("Add CODEOWNERS file")

    def scan_repos(self, repos: List[str], parallel: bool = True) -> List[RepoReport]:
        if parallel and len(repos) > 1:
            with ThreadPoolExecutor(max_workers=3) as executor:
                return list(executor.map(self.scan_repo, repos))
        return [self.scan_repo(r) for r in repos]


# =============================================================================
# Report Generator
# =============================================================================

def generate_report(reports: List[RepoReport], fmt: str = "text", detailed: bool = False) -> str:
    reports = sorted(reports, key=lambda r: r.overall_score, reverse=True)

    if fmt == "json":
        return json.dumps({
            "scan_time": datetime.utcnow().isoformat(),
            "repositories": [asdict(r) for r in reports]
        }, indent=2, default=str)

    if fmt == "markdown":
        return _markdown_report(reports)

    return _text_report(reports, detailed)


def _text_report(reports: List[RepoReport], detailed: bool) -> str:
    lines = ["=" * 120, "ENGINEERING MATURITY SCAN RESULTS", "=" * 120, ""]

    total = len(reports)
    levels = {lvl: len([r for r in reports if r.maturity_level == lvl])
              for lvl in ["L3", "L2", "L1", "Below L1"]}

    lines.append("SUMMARY")
    lines.append("-" * 40)
    for lvl, count in levels.items():
        lines.append(f"  {lvl}: {count} ({count/total*100:.0f}%)")
    lines.append("")

    # Detailed scores table
    lines.append("DETAILED SCORES")
    lines.append("-" * 120)
    header = (f"{'Repository':<40} | {'Commits':>7} | {'Branch':>6} | {'Contrib':>7} | "
              f"{'PRs':>4} | {'Docs':>4} | {'Pipeline':>8} | {'Deps':>4} | {'Security':>8} | "
              f"{'TOTAL':>5} | {'Level':<8}")
    lines.append(header)
    lines.append("-" * 120)

    for r in reports:
        s = r.scores
        line = (
            f"{r.repo_name:<40} | "
            f"{s.get('commits', 0):>7} | "
            f"{s.get('branches', 0):>6} | "
            f"{s.get('contributors', 0):>7} | "
            f"{s.get('prs', 0):>4} | "
            f"{s.get('docs', 0):>4} | "
            f"{s.get('pipeline', 0):>8} | "
            f"{s.get('deps', 0):>4} | "
            f"{s.get('security', 0):>8} | "
            f"{r.overall_score:>5} | "
            f"{r.maturity_level:<8}"
        )
        lines.append(line)

    lines.append("-" * 120)
    lines.append("Max score per category: 10. Total max: 80.")
    lines.append("")

    if detailed:
        for r in reports:
            m = r.metrics
            lines.extend(["", "=" * 80, f"DETAILS: {r.repo_name}", "=" * 80])
            lines.append(f"Score: {r.overall_score}/{r.max_score} ({r.maturity_level})")
            lines.append("")
            lines.append("KEY METRICS")
            lines.append("-" * 40)
            lines.append(f"  Commits (30 days):      {m.commits_30d}")
            lines.append(f"  Avg commit size:        {m.avg_commit_size} lines")
            lines.append(f"  Active branches:        {m.active_branches}")
            lines.append(f"  Avg branch age:         {m.avg_branch_age_days:.1f} days")
            lines.append(f"  Contributors (90 days): {m.contributors_90d}")
            lines.append(f"  Top contributor:        {m.top_contributor} ({m.top_contributor_pct:.0f}%)")
            lines.append(f"  Bus factor:             {m.bus_factor}")
            lines.append(f"  Open PRs:               {m.open_prs}")
            lines.append(f"  Avg PR merge time:      {m.avg_pr_merge_days:.1f} days")
            lines.append(f"  CI Platform:            {m.ci_platform or 'None'}")
            lines.append(f"  Has tests in CI:        {'Yes' if m.has_tests else 'No'}")
            lines.append(f"  Has security scan:      {'Yes' if m.has_security_scan else 'No'}")
            lines.append(f"  Branch protection:      {'Yes' if m.branch_protection else 'No'}")
            if r.issues:
                lines.append("\nCRITICAL ISSUES")
                lines.append("-" * 40)
                lines.extend(f"  🔴 {i}" for i in r.issues)
            if r.warnings:
                lines.append("\nWARNINGS")
                lines.append("-" * 40)
                lines.extend(f"  ⚠️  {w}" for w in r.warnings)
            if r.recommendations:
                lines.append("\nRECOMMENDATIONS")
                lines.append("-" * 40)
                lines.extend(f"  💡 {rec}" for rec in r.recommendations)

    return "\n".join(lines)


def _markdown_report(reports: List[RepoReport]) -> str:
    total = len(reports)
    levels = {lvl: len([r for r in reports if r.maturity_level == lvl])
              for lvl in ["L3", "L2", "L1", "Below L1"]}

    lines = ["# Engineering Maturity Scan Report", "", "## Summary", ""]
    lines.append("| Level | Count | % |")
    lines.append("|-------|-------|---|")
    for lvl, count in levels.items():
        lines.append(f"| {lvl} | {count} | {count/total*100:.0f}% |")

    lines.extend(["", "## Repositories", ""])
    lines.append("| Repository | Score | Level |")
    lines.append("|------------|-------|-------|")
    for r in reports:
        lines.append(f"| [{r.repo_name}]({r.repo_url}) | {r.overall_score} | {r.maturity_level} |")

    return "\n".join(lines)


# =============================================================================
# CLI
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Engineering Maturity Scanner")
    parser.add_argument("--repos", type=str, help="Comma-separated repos (owner/repo)")
    parser.add_argument("--repos-file", type=str, help="File with repos (one per line)")
    parser.add_argument("--org", type=str, help="GitHub org to scan")
    parser.add_argument("--token", type=str, default=os.environ.get("GITHUB_TOKEN"))
    parser.add_argument("--output", choices=["text", "json", "markdown"], default="text")
    parser.add_argument("--output-file", type=str)
    parser.add_argument("--detailed", action="store_true")

    args = parser.parse_args()

    repos = []
    if args.repos:
        repos = [r.strip() for r in args.repos.split(",") if r.strip()]
    if args.repos_file:
        with open(args.repos_file) as f:
            repos.extend(l.strip() for l in f if l.strip() and not l.startswith("#"))
    if args.org:
        client = GitHubClient(args.token)
        org_repos = client.get_paginated(f"orgs/{args.org}/repos", {'type': 'all'}, max_pages=20)
        repos.extend(r['full_name'] for r in org_repos)

    if not repos:
        print("Error: No repositories specified")
        sys.exit(1)

    print(f"Scanning {len(repos)} repositories...")

    scanner = MaturityScanner(args.token)
    reports = scanner.scan_repos(repos)

    output = generate_report(reports, args.output, args.detailed)

    if args.output_file:
        with open(args.output_file, 'w') as f:
            f.write(output)
        print(f"Report written to: {args.output_file}")
    else:
        print(output)

    sys.exit(1 if any(r.maturity_level == "Below L1" for r in reports) else 0)


if __name__ == "__main__":
    main()

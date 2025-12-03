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


@dataclass
class UserMetrics:
    # Profile
    username: str = ""
    name: str = ""
    company: str = ""
    location: str = ""
    profile_url: str = ""
    created_at: str = ""
    account_age_days: int = 0

    # Influence metrics
    followers: int = 0
    following: int = 0
    public_repos: int = 0
    total_stars_received: int = 0
    total_forks_received: int = 0

    # Contribution totals (aggregated)
    total_commits: int = 0
    total_prs_opened: int = 0
    total_prs_merged: int = 0
    total_pr_reviews: int = 0
    total_issues_opened: int = 0
    total_issues_closed: int = 0

    # Code impact
    total_additions: int = 0
    total_deletions: int = 0
    repos_contributed_to: int = 0

    # PR Author Quality metrics
    pr_merge_rate: float = 0.0           # % of PRs that got merged
    avg_pr_size: int = 0                  # avg lines changed per PR
    avg_pr_comments_received: float = 0.0 # avg comments received on PRs
    avg_pr_time_to_merge_hours: float = 0.0  # avg time from open to merge
    prs_with_tests: int = 0               # PRs that include test files
    prs_with_docs: int = 0                # PRs that include doc changes
    self_merged_prs: int = 0              # PRs merged without review (bad)
    reverted_prs: int = 0                 # PRs that were reverted (bad)

    # PR Reviewer Quality metrics
    reviews_given: int = 0                # total reviews given
    reviews_with_comments: int = 0        # reviews that had substantive comments
    avg_review_comments: float = 0.0      # avg comments per review
    avg_review_turnaround_hours: float = 0.0  # avg time to first review
    approvals_given: int = 0              # reviews that approved
    changes_requested: int = 0            # reviews that requested changes
    review_depth_score: float = 0.0       # calculated review quality score

    # Breakdown by repo
    contributions_by_repo: Dict[str, Dict] = field(default_factory=dict)

    # Languages
    languages: Dict[str, int] = field(default_factory=dict)

    # Organizations
    orgs: List[str] = field(default_factory=list)

    # Category scores (0-100)
    scores: Dict[str, int] = field(default_factory=dict)
    overall_score: int = 0
    rating: str = ""  # "Expert", "Senior", "Mid", "Junior", "Beginner"


@dataclass
class UserReport:
    username: str
    scan_timestamp: str = ""
    metrics: UserMetrics = field(default_factory=UserMetrics)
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
# User Scanner
# =============================================================================

class UserScanner:
    def __init__(self, token: str):
        self.client = GitHubClient(token)

    def scan_user(self, username: str) -> UserReport:
        print(f"Scanning user {username}...")

        report = UserReport(
            username=username,
            scan_timestamp=datetime.utcnow().isoformat()
        )

        user_info = self.client.get(f"users/{username}")
        if not user_info:
            report.errors.append(f"Could not access user: {username}")
            return report

        try:
            m = report.metrics
            self._analyze_profile(user_info, m)
            self._analyze_repos(username, m)
            self._analyze_prs(username, m)
            self._analyze_issues(username, m)
            self._analyze_reviews(username, m)
            self._analyze_pr_author_quality(username, m)
            self._analyze_pr_reviewer_quality(username, m)
            self._analyze_orgs(username, m)
            self._calculate_scores(m)
        except Exception as e:
            report.errors.append(str(e))

        return report

    def _analyze_profile(self, user_info: Dict, m: UserMetrics):
        m.username = user_info.get('login', '')
        m.name = user_info.get('name', '') or ''
        m.company = user_info.get('company', '') or ''
        m.location = user_info.get('location', '') or ''
        m.profile_url = user_info.get('html_url', '')
        m.created_at = user_info.get('created_at', '')
        m.public_repos = user_info.get('public_repos', 0)
        m.followers = user_info.get('followers', 0)
        m.following = user_info.get('following', 0)

        if m.created_at:
            try:
                created = datetime.fromisoformat(m.created_at.replace('Z', '+00:00'))
                m.account_age_days = (datetime.utcnow() - created.replace(tzinfo=None)).days
            except ValueError:
                pass

    def _analyze_repos(self, username: str, m: UserMetrics):
        repos = self.client.get_paginated(f"users/{username}/repos",
                                          {'type': 'owner', 'sort': 'pushed'}, max_pages=5)
        if not repos:
            return

        m.total_stars_received = sum(r.get('stargazers_count', 0) for r in repos)
        m.total_forks_received = sum(r.get('forks_count', 0) for r in repos)

        # Languages from owned repos
        for r in repos:
            lang = r.get('language')
            if lang:
                m.languages[lang] = m.languages.get(lang, 0) + 1

        # Get commit counts for owned repos (sample top 10 by recent activity)
        for repo in repos[:10]:
            repo_name = repo['full_name']
            contributors = self.client.get(f"repos/{repo_name}/contributors", {'per_page': 100})
            if contributors:
                for c in contributors:
                    if c.get('login', '').lower() == username.lower():
                        commits = c.get('contributions', 0)
                        m.total_commits += commits
                        m.contributions_by_repo[repo_name] = {
                            'commits': commits,
                            'stars': repo.get('stargazers_count', 0),
                            'language': repo.get('language', 'Unknown')
                        }
                        break

    def _analyze_prs(self, username: str, m: UserMetrics):
        # Get all PRs by user
        prs_opened = self.client.get("search/issues",
            {'q': f'author:{username} type:pr', 'per_page': 100})
        prs_merged = self.client.get("search/issues",
            {'q': f'author:{username} type:pr is:merged', 'per_page': 100})

        if prs_opened and 'total_count' in prs_opened:
            m.total_prs_opened = prs_opened['total_count']

            # Track repos contributed to via PRs
            if 'items' in prs_opened:
                for pr in prs_opened['items']:
                    repo_url = pr.get('repository_url', '')
                    if repo_url:
                        repo_name = '/'.join(repo_url.split('/')[-2:])
                        if repo_name not in m.contributions_by_repo:
                            m.contributions_by_repo[repo_name] = {'commits': 0, 'prs': 0}
                        m.contributions_by_repo[repo_name]['prs'] = \
                            m.contributions_by_repo[repo_name].get('prs', 0) + 1

        if prs_merged and 'total_count' in prs_merged:
            m.total_prs_merged = prs_merged['total_count']

        m.repos_contributed_to = len(m.contributions_by_repo)

    def _analyze_issues(self, username: str, m: UserMetrics):
        issues_opened = self.client.get("search/issues",
            {'q': f'author:{username} type:issue', 'per_page': 1})
        issues_closed = self.client.get("search/issues",
            {'q': f'author:{username} type:issue is:closed', 'per_page': 1})

        if issues_opened and 'total_count' in issues_opened:
            m.total_issues_opened = issues_opened['total_count']
        if issues_closed and 'total_count' in issues_closed:
            m.total_issues_closed = issues_closed['total_count']

    def _analyze_reviews(self, username: str, m: UserMetrics):
        # Search for PR reviews by user
        reviews = self.client.get("search/issues",
            {'q': f'reviewed-by:{username} type:pr', 'per_page': 1})
        if reviews and 'total_count' in reviews:
            m.total_pr_reviews = reviews['total_count']

    def _analyze_pr_author_quality(self, username: str, m: UserMetrics):
        """Analyze quality of PRs authored by user."""
        # Get recent PRs by user with details
        prs = self.client.get("search/issues", {
            'q': f'author:{username} type:pr',
            'sort': 'created',
            'order': 'desc',
            'per_page': 100
        })

        if not prs or 'items' not in prs:
            return

        pr_items = prs.get('items', [])
        if not pr_items:
            return

        merged_count = 0
        total_comments = 0
        merge_times = []
        tests_count = 0
        docs_count = 0
        self_merged = 0
        reverted = 0
        total_size = 0
        size_count = 0

        for pr in pr_items[:50]:  # Sample 50 PRs for detailed analysis
            pr_url = pr.get('pull_request', {}).get('url', '')
            if not pr_url:
                continue

            # Extract owner/repo/number from URL
            parts = pr_url.split('/')
            if len(parts) < 5:
                continue

            owner, repo, _, pr_number = parts[-4], parts[-3], parts[-2], parts[-1]

            # Get detailed PR info
            pr_detail = self.client.get(f"repos/{owner}/{repo}/pulls/{pr_number}")
            if not pr_detail:
                continue

            # Check if merged
            if pr_detail.get('merged'):
                merged_count += 1

                # Calculate time to merge
                try:
                    created = datetime.fromisoformat(pr_detail['created_at'].replace('Z', '+00:00'))
                    merged = datetime.fromisoformat(pr_detail['merged_at'].replace('Z', '+00:00'))
                    merge_hours = (merged - created).total_seconds() / 3600
                    merge_times.append(merge_hours)
                except (KeyError, ValueError):
                    pass

                # Check for self-merge (author merged without review)
                merged_by = pr_detail.get('merged_by', {}).get('login', '').lower()
                if merged_by == username.lower():
                    # Check if there were any reviews
                    reviews = self.client.get(f"repos/{owner}/{repo}/pulls/{pr_number}/reviews")
                    if not reviews or len(reviews) == 0:
                        self_merged += 1

            # Get PR size
            additions = pr_detail.get('additions', 0)
            deletions = pr_detail.get('deletions', 0)
            if additions > 0 or deletions > 0:
                total_size += additions + deletions
                size_count += 1

            # Count comments received
            total_comments += pr_detail.get('comments', 0) + pr_detail.get('review_comments', 0)

            # Check for test/doc changes in files
            files = self.client.get(f"repos/{owner}/{repo}/pulls/{pr_number}/files")
            if files:
                has_tests = False
                has_docs = False
                for f in files:
                    filename = f.get('filename', '').lower()
                    if 'test' in filename or '_test.' in filename or 'spec.' in filename:
                        has_tests = True
                    if 'readme' in filename or 'doc' in filename or filename.endswith('.md'):
                        has_docs = True
                if has_tests:
                    tests_count += 1
                if has_docs:
                    docs_count += 1

            # Check for reverts (title contains "Revert")
            title = pr_detail.get('title', '').lower()
            if title.startswith('revert'):
                reverted += 1

        # Calculate metrics
        total_prs = len(pr_items)
        if total_prs > 0:
            m.pr_merge_rate = (merged_count / min(total_prs, 50)) * 100
            m.avg_pr_comments_received = total_comments / min(total_prs, 50)
            m.prs_with_tests = tests_count
            m.prs_with_docs = docs_count
            m.self_merged_prs = self_merged
            m.reverted_prs = reverted

        if size_count > 0:
            m.avg_pr_size = int(total_size / size_count)

        if merge_times:
            m.avg_pr_time_to_merge_hours = sum(merge_times) / len(merge_times)

    def _analyze_pr_reviewer_quality(self, username: str, m: UserMetrics):
        """Analyze quality of PR reviews given by user."""
        # Get PRs reviewed by user
        reviewed_prs = self.client.get("search/issues", {
            'q': f'reviewed-by:{username} type:pr',
            'sort': 'created',
            'order': 'desc',
            'per_page': 100
        })

        if not reviewed_prs or 'items' not in reviewed_prs:
            return

        pr_items = reviewed_prs.get('items', [])
        if not pr_items:
            return

        reviews_given = 0
        reviews_with_comments = 0
        total_review_comments = 0
        turnaround_times = []
        approvals = 0
        changes_requested = 0

        for pr in pr_items[:30]:  # Sample 30 PRs for review analysis
            pr_url = pr.get('pull_request', {}).get('url', '')
            if not pr_url:
                continue

            parts = pr_url.split('/')
            if len(parts) < 5:
                continue

            owner, repo, _, pr_number = parts[-4], parts[-3], parts[-2], parts[-1]

            # Get PR details for timing
            pr_detail = self.client.get(f"repos/{owner}/{repo}/pulls/{pr_number}")
            pr_created = None
            if pr_detail:
                try:
                    pr_created = datetime.fromisoformat(pr_detail['created_at'].replace('Z', '+00:00'))
                except (KeyError, ValueError):
                    pass

            # Get reviews on this PR
            reviews = self.client.get(f"repos/{owner}/{repo}/pulls/{pr_number}/reviews")
            if not reviews:
                continue

            # Find reviews by this user
            for review in reviews:
                if review.get('user', {}).get('login', '').lower() != username.lower():
                    continue

                reviews_given += 1
                state = review.get('state', '')

                if state == 'APPROVED':
                    approvals += 1
                elif state == 'CHANGES_REQUESTED':
                    changes_requested += 1

                # Check for comments in review
                body = review.get('body', '') or ''
                if len(body.strip()) > 10:  # Has meaningful comment
                    reviews_with_comments += 1

                # Calculate turnaround time
                if pr_created:
                    try:
                        review_submitted = datetime.fromisoformat(
                            review['submitted_at'].replace('Z', '+00:00'))
                        turnaround = (review_submitted - pr_created).total_seconds() / 3600
                        if turnaround > 0:  # Only positive values
                            turnaround_times.append(turnaround)
                    except (KeyError, ValueError):
                        pass

            # Get review comments for this PR by user
            review_comments = self.client.get(
                f"repos/{owner}/{repo}/pulls/{pr_number}/comments")
            if review_comments:
                user_comments = [c for c in review_comments
                               if c.get('user', {}).get('login', '').lower() == username.lower()]
                total_review_comments += len(user_comments)

        # Calculate metrics
        m.reviews_given = reviews_given
        m.reviews_with_comments = reviews_with_comments
        m.approvals_given = approvals
        m.changes_requested = changes_requested

        if reviews_given > 0:
            m.avg_review_comments = total_review_comments / reviews_given

            # Review depth score (0-100):
            # - Higher % of reviews with substantive comments = better
            # - Balance of approvals and change requests = better
            # - Faster turnaround = better
            comment_ratio = reviews_with_comments / reviews_given
            feedback_ratio = changes_requested / reviews_given if reviews_given > 0 else 0

            # Depth score: weighted combination
            depth = (comment_ratio * 50) + (min(feedback_ratio, 0.5) * 40)  # Cap feedback at 50%
            m.review_depth_score = min(100, depth + 10)  # Base 10 for participating

        if turnaround_times:
            m.avg_review_turnaround_hours = sum(turnaround_times) / len(turnaround_times)

    def _analyze_orgs(self, username: str, m: UserMetrics):
        orgs = self.client.get_paginated(f"users/{username}/orgs", max_pages=3)
        if orgs:
            m.orgs = [o.get('login', '') for o in orgs]

    def _calculate_scores(self, m: UserMetrics):
        s = m.scores

        # Volume Score (0-100): Raw output
        commit_score = min(100, m.total_commits / 5)  # 500 commits = 100
        pr_score = min(100, m.total_prs_merged * 2)    # 50 merged PRs = 100
        s['volume'] = int((commit_score + pr_score) / 2)

        # Impact Score (0-100): Stars, forks, influence
        star_score = min(100, m.total_stars_received / 10)  # 1000 stars = 100
        fork_score = min(100, m.total_forks_received / 5)   # 500 forks = 100
        follower_score = min(100, m.followers / 5)          # 500 followers = 100
        s['impact'] = int((star_score + fork_score + follower_score) / 3)

        # Collaboration Score (0-100): PRs, reviews, issues
        pr_collab = min(100, m.total_prs_opened * 2)        # 50 PRs = 100
        review_score = min(100, m.total_pr_reviews * 2)     # 50 reviews = 100
        issue_score = min(100, m.total_issues_opened)       # 100 issues = 100
        s['collaboration'] = int((pr_collab + review_score + issue_score) / 3)

        # Breadth Score (0-100): Diversity of work
        repo_score = min(100, m.repos_contributed_to * 5)   # 20 repos = 100
        lang_score = min(100, len(m.languages) * 15)        # 7 languages = 100
        org_score = min(100, len(m.orgs) * 20)              # 5 orgs = 100
        s['breadth'] = int((repo_score + lang_score + org_score) / 3)

        # Experience Score (0-100): Account age and consistency
        age_score = min(100, m.account_age_days / 18)       # 5 years = 100
        consistency = min(100, m.public_repos * 2)          # 50 repos = 100
        s['experience'] = int((age_score + consistency) / 2)

        # PR Author Quality Score (0-100): Quality of authored PRs
        # High merge rate, small PRs, includes tests, fast merge time, no self-merges/reverts
        merge_rate_score = min(100, m.pr_merge_rate)  # 100% = 100
        size_score = max(0, 100 - (m.avg_pr_size / 10))  # <100 lines = 90+, penalty for large PRs
        test_score = min(100, m.prs_with_tests * 4)  # 25 PRs with tests = 100
        time_score = max(0, 100 - (m.avg_pr_time_to_merge_hours / 2))  # <24h = 88+
        penalty = (m.self_merged_prs * 5) + (m.reverted_prs * 10)  # Penalty for bad practices
        s['pr_author'] = max(0, min(100, int((merge_rate_score + size_score + test_score + time_score) / 4 - penalty)))

        # PR Reviewer Quality Score (0-100): Quality of reviews given
        # Reviews with substance, timely, good balance of approvals/change requests
        review_volume = min(100, m.reviews_given * 2)  # 50 reviews = 100
        comment_score = min(100, m.avg_review_comments * 20)  # 5 comments/review = 100
        depth_score = m.review_depth_score  # Already 0-100
        turnaround_score = max(0, 100 - (m.avg_review_turnaround_hours / 2))  # <24h = 88+
        s['pr_reviewer'] = int((review_volume + comment_score + depth_score + turnaround_score) / 4)

        # Overall Score (weighted average) - now includes PR quality
        m.overall_score = int(
            s['volume'] * 0.20 +
            s['impact'] * 0.15 +
            s['collaboration'] * 0.15 +
            s['breadth'] * 0.10 +
            s['experience'] * 0.10 +
            s['pr_author'] * 0.15 +
            s['pr_reviewer'] * 0.15
        )

        # Rating
        if m.overall_score >= 80:
            m.rating = "Expert"
        elif m.overall_score >= 60:
            m.rating = "Senior"
        elif m.overall_score >= 40:
            m.rating = "Mid-Level"
        elif m.overall_score >= 20:
            m.rating = "Junior"
        else:
            m.rating = "Beginner"

    def scan_users(self, users: List[str], parallel: bool = True) -> List[UserReport]:
        if parallel and len(users) > 1:
            with ThreadPoolExecutor(max_workers=3) as executor:
                return list(executor.map(self.scan_user, users))
        return [self.scan_user(u) for u in users]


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
# User Report Generator
# =============================================================================

def generate_user_report(reports: List[UserReport], fmt: str = "text") -> str:
    # Sort by overall score
    reports = sorted(reports, key=lambda r: r.metrics.overall_score, reverse=True)

    if fmt == "json":
        return json.dumps({
            "scan_time": datetime.utcnow().isoformat(),
            "users": [asdict(r) for r in reports]
        }, indent=2, default=str)

    if fmt == "markdown":
        return _user_markdown_report(reports)

    return _user_text_report(reports)


def _score_bar(score: int, max_score: int = 100) -> str:
    filled = int((score / max_score) * 10)
    return "█" * filled + "░" * (10 - filled)


def _user_text_report(reports: List[UserReport]) -> str:
    lines = ["=" * 130, "DEVELOPER CONTRIBUTION REPORT", "=" * 130, ""]

    # Summary table
    lines.append("SUMMARY")
    lines.append("-" * 130)
    lines.append(f"{'Username':<20} | {'Rating':<12} | {'Score':>5} | {'Volume':>6} | {'Impact':>6} | {'Collab':>6} | {'Breadth':>7} | {'Exp':>5} | {'PR Auth':>7} | {'PR Rev':>6}")
    lines.append("-" * 130)

    for r in reports:
        m = r.metrics
        s = m.scores
        lines.append(
            f"{m.username:<20} | {m.rating:<12} | {m.overall_score:>5} | "
            f"{s.get('volume', 0):>6} | {s.get('impact', 0):>6} | "
            f"{s.get('collaboration', 0):>6} | {s.get('breadth', 0):>7} | {s.get('experience', 0):>5} | "
            f"{s.get('pr_author', 0):>7} | {s.get('pr_reviewer', 0):>6}"
        )

    lines.append("-" * 130)
    lines.append("")

    # Detailed reports
    for r in reports:
        m = r.metrics
        s = m.scores

        lines.extend([
            "=" * 80,
            f"DEVELOPER: {m.username}",
            "=" * 80,
            "",
        ])

        # Rating box
        rating_emoji = {"Expert": "🏆", "Senior": "⭐", "Mid-Level": "📈", "Junior": "🌱", "Beginner": "🌱"}.get(m.rating, "")
        lines.extend([
            f"  RATING: {rating_emoji} {m.rating}  (Score: {m.overall_score}/100)",
            "",
        ])

        # Score breakdown
        lines.append("SCORES")
        lines.append("-" * 40)
        lines.append(f"  Volume:        {_score_bar(s.get('volume', 0))} {s.get('volume', 0):>3}/100")
        lines.append(f"  Impact:        {_score_bar(s.get('impact', 0))} {s.get('impact', 0):>3}/100")
        lines.append(f"  Collaboration: {_score_bar(s.get('collaboration', 0))} {s.get('collaboration', 0):>3}/100")
        lines.append(f"  Breadth:       {_score_bar(s.get('breadth', 0))} {s.get('breadth', 0):>3}/100")
        lines.append(f"  Experience:    {_score_bar(s.get('experience', 0))} {s.get('experience', 0):>3}/100")
        lines.append(f"  PR Author:     {_score_bar(s.get('pr_author', 0))} {s.get('pr_author', 0):>3}/100")
        lines.append(f"  PR Reviewer:   {_score_bar(s.get('pr_reviewer', 0))} {s.get('pr_reviewer', 0):>3}/100")
        lines.append("")

        # Profile
        lines.append("PROFILE")
        lines.append("-" * 40)
        lines.append(f"  Name:         {m.name or m.username}")
        lines.append(f"  Company:      {m.company or 'N/A'}")
        lines.append(f"  Location:     {m.location or 'N/A'}")
        lines.append(f"  Profile:      {m.profile_url}")
        years = m.account_age_days // 365
        lines.append(f"  Member for:   {years} years ({m.account_age_days} days)")
        lines.append("")

        # Contribution totals
        lines.append("CONTRIBUTION TOTALS")
        lines.append("-" * 40)
        lines.append(f"  Total commits:      {m.total_commits:,}")
        lines.append(f"  PRs opened:         {m.total_prs_opened:,}")
        lines.append(f"  PRs merged:         {m.total_prs_merged:,}")
        lines.append(f"  PR merge rate:      {(m.total_prs_merged / m.total_prs_opened * 100) if m.total_prs_opened > 0 else 0:.0f}%")
        lines.append(f"  PR reviews:         {m.total_pr_reviews:,}")
        lines.append(f"  Issues opened:      {m.total_issues_opened:,}")
        lines.append(f"  Issues closed:      {m.total_issues_closed:,}")
        lines.append(f"  Repos contributed:  {m.repos_contributed_to}")
        lines.append("")

        # PR Author Quality
        lines.append("PR AUTHOR QUALITY")
        lines.append("-" * 40)
        lines.append(f"  Merge rate:         {m.pr_merge_rate:.0f}%")
        lines.append(f"  Avg PR size:        {m.avg_pr_size:,} lines")
        lines.append(f"  Avg time to merge:  {m.avg_pr_time_to_merge_hours:.1f} hours")
        lines.append(f"  Avg comments recv:  {m.avg_pr_comments_received:.1f}")
        lines.append(f"  PRs with tests:     {m.prs_with_tests}")
        lines.append(f"  PRs with docs:      {m.prs_with_docs}")
        lines.append(f"  Self-merged PRs:    {m.self_merged_prs}" + (" ⚠️" if m.self_merged_prs > 5 else ""))
        lines.append(f"  Reverted PRs:       {m.reverted_prs}" + (" ⚠️" if m.reverted_prs > 2 else ""))
        lines.append("")

        # PR Reviewer Quality
        lines.append("PR REVIEWER QUALITY")
        lines.append("-" * 40)
        lines.append(f"  Reviews given:      {m.reviews_given}")
        lines.append(f"  With comments:      {m.reviews_with_comments}")
        lines.append(f"  Avg comments/review:{m.avg_review_comments:.1f}")
        lines.append(f"  Avg turnaround:     {m.avg_review_turnaround_hours:.1f} hours")
        lines.append(f"  Approvals:          {m.approvals_given}")
        lines.append(f"  Changes requested:  {m.changes_requested}")
        lines.append(f"  Review depth score: {m.review_depth_score:.0f}/100")
        lines.append("")

        # Influence
        lines.append("INFLUENCE")
        lines.append("-" * 40)
        lines.append(f"  Followers:      {m.followers:,}")
        lines.append(f"  Public repos:   {m.public_repos}")
        lines.append(f"  Stars received: {m.total_stars_received:,}")
        lines.append(f"  Forks received: {m.total_forks_received:,}")
        lines.append("")

        # Organizations
        if m.orgs:
            lines.append("ORGANIZATIONS")
            lines.append("-" * 40)
            lines.append(f"  {', '.join(m.orgs)}")
            lines.append("")

        # Languages
        if m.languages:
            lines.append("LANGUAGES")
            lines.append("-" * 40)
            sorted_langs = sorted(m.languages.items(), key=lambda x: x[1], reverse=True)
            for lang, count in sorted_langs[:7]:
                lines.append(f"  {lang:<15} {count} repos")
            lines.append("")

        # Top repos by contribution
        if m.contributions_by_repo:
            lines.append("TOP REPOSITORIES (by commits)")
            lines.append("-" * 40)
            sorted_repos = sorted(m.contributions_by_repo.items(),
                                 key=lambda x: x[1].get('commits', 0), reverse=True)
            for repo, data in sorted_repos[:10]:
                commits = data.get('commits', 0)
                prs = data.get('prs', 0)
                stars = data.get('stars', 0)
                lang = data.get('language', '')
                lines.append(f"  {repo}")
                lines.append(f"      {commits:,} commits | {prs} PRs | ⭐ {stars} | {lang}")
            lines.append("")

        if r.errors:
            lines.append("ERRORS")
            lines.append("-" * 40)
            for e in r.errors:
                lines.append(f"  ❌ {e}")
            lines.append("")

        lines.append("")

    # Scoring explanation
    lines.extend([
        "=" * 80,
        "SCORING METHODOLOGY",
        "=" * 80,
        "",
        "Volume (20%):       Commits + merged PRs - measures raw output",
        "Impact (15%):       Stars + forks + followers - measures influence",
        "Collaboration (15%): PRs + reviews + issues - measures teamwork",
        "Breadth (10%):      Repos + languages + orgs - measures diversity",
        "Experience (10%):   Account age + repo count - measures tenure",
        "PR Author (15%):    Merge rate, PR size, tests, time-to-merge - measures code quality",
        "PR Reviewer (15%):  Review depth, comments, turnaround - measures review quality",
        "",
        "Rating Scale:",
        "  Expert:     80-100  |  Senior:    60-79",
        "  Mid-Level:  40-59   |  Junior:    20-39",
        "  Beginner:   0-19",
        ""
    ])

    return "\n".join(lines)


def _user_markdown_report(reports: List[UserReport]) -> str:
    lines = ["# Developer Contribution Report", ""]

    # Summary table
    lines.append("## Summary")
    lines.append("")
    lines.append("| Username | Rating | Score | Volume | Impact | Collab | Breadth | Exp | PR Auth | PR Rev |")
    lines.append("|----------|--------|-------|--------|--------|--------|---------|-----|---------|--------|")

    for r in reports:
        m = r.metrics
        s = m.scores
        rating_emoji = {"Expert": "🏆", "Senior": "⭐", "Mid-Level": "📈", "Junior": "🌱", "Beginner": "🌱"}.get(m.rating, "")
        lines.append(
            f"| [{m.username}]({m.profile_url}) | {rating_emoji} {m.rating} | **{m.overall_score}** | "
            f"{s.get('volume', 0)} | {s.get('impact', 0)} | {s.get('collaboration', 0)} | "
            f"{s.get('breadth', 0)} | {s.get('experience', 0)} | {s.get('pr_author', 0)} | {s.get('pr_reviewer', 0)} |"
        )

    lines.append("")

    # Detailed sections
    for r in reports:
        m = r.metrics
        s = m.scores

        lines.extend([
            f"## {m.username}",
            "",
            f"**{m.name or m.username}** | {m.location or 'N/A'} | {m.company or 'N/A'}",
            "",
        ])

        rating_emoji = {"Expert": "🏆", "Senior": "⭐", "Mid-Level": "📈", "Junior": "🌱", "Beginner": "🌱"}.get(m.rating, "")
        lines.append(f"### {rating_emoji} Rating: {m.rating} ({m.overall_score}/100)")
        lines.append("")

        # Scores
        lines.append("| Category | Score |")
        lines.append("|----------|-------|")
        lines.append(f"| Volume | {s.get('volume', 0)}/100 |")
        lines.append(f"| Impact | {s.get('impact', 0)}/100 |")
        lines.append(f"| Collaboration | {s.get('collaboration', 0)}/100 |")
        lines.append(f"| Breadth | {s.get('breadth', 0)}/100 |")
        lines.append(f"| Experience | {s.get('experience', 0)}/100 |")
        lines.append(f"| **PR Author** | **{s.get('pr_author', 0)}/100** |")
        lines.append(f"| **PR Reviewer** | **{s.get('pr_reviewer', 0)}/100** |")
        lines.append("")

        # Contributions
        lines.append("### Contributions")
        lines.append("")
        lines.append("| Metric | Count |")
        lines.append("|--------|-------|")
        lines.append(f"| Commits | {m.total_commits:,} |")
        lines.append(f"| PRs Opened | {m.total_prs_opened:,} |")
        lines.append(f"| PRs Merged | {m.total_prs_merged:,} |")
        lines.append(f"| PR Reviews | {m.total_pr_reviews:,} |")
        lines.append(f"| Issues | {m.total_issues_opened:,} |")
        lines.append(f"| Repos | {m.repos_contributed_to} |")
        lines.append("")

        # PR Author Quality
        lines.append("### PR Author Quality")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("|--------|-------|")
        lines.append(f"| Merge Rate | {m.pr_merge_rate:.0f}% |")
        lines.append(f"| Avg PR Size | {m.avg_pr_size:,} lines |")
        lines.append(f"| Avg Time to Merge | {m.avg_pr_time_to_merge_hours:.1f} hours |")
        lines.append(f"| PRs with Tests | {m.prs_with_tests} |")
        lines.append(f"| PRs with Docs | {m.prs_with_docs} |")
        lines.append(f"| Self-Merged | {m.self_merged_prs} |")
        lines.append(f"| Reverted | {m.reverted_prs} |")
        lines.append("")

        # PR Reviewer Quality
        lines.append("### PR Reviewer Quality")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("|--------|-------|")
        lines.append(f"| Reviews Given | {m.reviews_given} |")
        lines.append(f"| With Comments | {m.reviews_with_comments} |")
        lines.append(f"| Avg Comments/Review | {m.avg_review_comments:.1f} |")
        lines.append(f"| Avg Turnaround | {m.avg_review_turnaround_hours:.1f} hours |")
        lines.append(f"| Approvals | {m.approvals_given} |")
        lines.append(f"| Changes Requested | {m.changes_requested} |")
        lines.append(f"| Depth Score | {m.review_depth_score:.0f}/100 |")
        lines.append("")

        # Influence
        lines.append("### Influence")
        lines.append("")
        lines.append(f"👥 {m.followers:,} followers | ⭐ {m.total_stars_received:,} stars | 🍴 {m.total_forks_received:,} forks")
        lines.append("")

        # Languages
        if m.languages:
            lines.append("### Languages")
            lines.append("")
            sorted_langs = sorted(m.languages.items(), key=lambda x: x[1], reverse=True)[:5]
            lines.append(" | ".join(f"**{lang}** ({count})" for lang, count in sorted_langs))
            lines.append("")

        if m.orgs:
            lines.append("### Organizations")
            lines.append("")
            lines.append(", ".join(f"`{org}`" for org in m.orgs))
            lines.append("")

        lines.append("---")
        lines.append("")

    return "\n".join(lines)


# =============================================================================
# CLI
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Engineering Maturity Scanner & User Contribution Analyzer",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Scan repositories
  python scanner.py --repos owner/repo1,owner/repo2 --token TOKEN
  python scanner.py --org myorg --token TOKEN --output markdown

  # Scan users
  python scanner.py --users user1,user2 --token TOKEN
  python scanner.py --users-file users.txt --token TOKEN --output json
        """
    )

    # Repository scanning options
    repo_group = parser.add_argument_group('Repository Scanning')
    repo_group.add_argument("--repos", type=str, help="Comma-separated repos (owner/repo)")
    repo_group.add_argument("--repos-file", type=str, help="File with repos (one per line)")
    repo_group.add_argument("--org", type=str, help="GitHub org to scan all repos")

    # User scanning options
    user_group = parser.add_argument_group('User Scanning')
    user_group.add_argument("--users", type=str, help="Comma-separated GitHub usernames")
    user_group.add_argument("--users-file", type=str, help="File with usernames (one per line)")

    # Common options
    parser.add_argument("--token", type=str, default=os.environ.get("GITHUB_TOKEN"),
                       help="GitHub token (or set GITHUB_TOKEN env var)")
    parser.add_argument("--output", choices=["text", "json", "markdown"], default="text",
                       help="Output format")
    parser.add_argument("--output-file", type=str, help="Write output to file")
    parser.add_argument("--detailed", action="store_true", help="Include detailed metrics (repos only)")

    args = parser.parse_args()

    # Collect users
    users = []
    if args.users:
        users = [u.strip() for u in args.users.split(",") if u.strip()]
    if args.users_file:
        with open(args.users_file) as f:
            users.extend(l.strip() for l in f if l.strip() and not l.startswith("#"))

    # Collect repos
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

    if not repos and not users:
        print("Error: No repositories or users specified")
        print("Use --repos, --repos-file, --org for repository scanning")
        print("Use --users, --users-file for user scanning")
        sys.exit(1)

    output_parts = []

    # Scan users if specified
    if users:
        print(f"Scanning {len(users)} users...")
        scanner = UserScanner(args.token)
        user_reports = scanner.scan_users(users)
        output_parts.append(generate_user_report(user_reports, args.output))

    # Scan repos if specified
    if repos:
        print(f"Scanning {len(repos)} repositories...")
        scanner = MaturityScanner(args.token)
        repo_reports = scanner.scan_repos(repos)
        output_parts.append(generate_report(repo_reports, args.output, args.detailed))

    output = "\n\n".join(output_parts)

    if args.output_file:
        with open(args.output_file, 'w') as f:
            f.write(output)
        print(f"Report written to: {args.output_file}")
    else:
        print(output)

    # Exit code based on repo scan results (if any)
    if repos:
        sys.exit(1 if any(r.maturity_level == "Below L1" for r in repo_reports) else 0)
    sys.exit(0)


if __name__ == "__main__":
    main()

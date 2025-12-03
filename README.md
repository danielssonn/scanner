# Engineering Maturity Scanner

Analyzes GitHub repositories and developers based on observable signals, not self-reported metrics.

## Philosophy

**Code doesn't lie. Code doesn't spin. Code is current state.**

Two scanning modes:
1. **Repository Scanner** - Maturity levels for codebases (L1-L3)
2. **Developer Scanner** - Contribution ratings for users (Beginner to Expert)

---

## Installation

```bash
pip install requests
```

## Environment Variable

```bash
export GITHUB_TOKEN=your_token_here
```

---

# Repository Scanning

Analyzes repositories for engineering maturity signals.

## Usage

```bash
# Scan specific repos
python scanner.py --repos owner/repo1,owner/repo2 --token TOKEN

# Scan from file
python scanner.py --repos-file repos.txt --token TOKEN

# Scan entire org
python scanner.py --org YOUR_ORG --token TOKEN

# Output formats: text (default), markdown, json
python scanner.py --repos owner/repo --token TOKEN --output markdown

# Detailed report with metrics and recommendations
python scanner.py --repos owner/repo --token TOKEN --detailed
```

## Maturity Levels

| Level | Score | Description |
|-------|-------|-------------|
| **L3** | 80%+ (64+) | Autonomous - World-class practices |
| **L2** | 55-79% (44-63) | Trusted - Solid practices |
| **L1** | 30-54% (24-43) | Developing - Building capability |
| **Below L1** | <30% (<24) | Needs attention |

## Scoring Categories (0-10 each, max 80)

| Category | What's Measured |
|----------|-----------------|
| **Commits** | Frequency (60+/month = L3), size (<100 lines = L3) |
| **Branches** | Avg age (<1 day = L3, <5 days = L2, <14 days = L1) |
| **Contributors** | Count (4+ = L3), concentration (<35% top = L3) |
| **PRs** | Merge time (<4h = L3), stale count |
| **Docs** | README (3), CODEOWNERS (3), LICENSE (2), CONTRIBUTING (2) |
| **Pipeline** | CI (3), tests (3), security scan (2), linting (2) |
| **Security** | Branch protection (5), Dependabot (3), SECURITY.md (2) |
| **Dependencies** | Dependabot enabled (10) |

## Sample Output

```
DETAILED SCORES
------------------------------------------------------------------------------------------------------------------------
Repository                               | Commits | Branch | Contrib |  PRs | Docs | Pipeline | Deps | Security | TOTAL | Level
------------------------------------------------------------------------------------------------------------------------
org/service-a                            |      10 |      9 |      10 |    9 |    8 |       10 |   10 |       10 |    76 | L3
org/service-b                            |       7 |      6 |       7 |    6 |    7 |        7 |    5 |        6 |    51 | L2
```

---

# Developer Scanning

Analyzes GitHub users and rates their contributions.

## Usage

```bash
# Scan specific users
python scanner.py --users user1,user2,user3 --token TOKEN

# Scan from file
python scanner.py --users-file users.txt --token TOKEN

# Output formats
python scanner.py --users octocat --token TOKEN --output markdown
python scanner.py --users octocat --token TOKEN --output json
```

## Developer Ratings

| Rating | Score | Description |
|--------|-------|-------------|
| 🏆 **Expert** | 80-100 | Exceptional contributor |
| ⭐ **Senior** | 60-79 | Strong contributor |
| 📈 **Mid-Level** | 40-59 | Solid contributor |
| 🌱 **Junior** | 20-39 | Growing contributor |
| 🌱 **Beginner** | 0-19 | New contributor |

## Scoring Categories (weighted average)

| Category | Weight | What's Measured | 100 Score = |
|----------|--------|-----------------|-------------|
| **Volume** | 20% | Commits + merged PRs | 500 commits or 50 merged PRs |
| **Impact** | 15% | Stars + forks + followers | 1000 stars, 500 forks, 500 followers |
| **Collaboration** | 15% | PRs + reviews + issues | 50 PRs, 50 reviews, 100 issues |
| **Breadth** | 10% | Repos + languages + orgs | 20 repos, 7 languages, 5 orgs |
| **Experience** | 10% | Account age + repo count | 5 years, 50 repos |
| **PR Author** | 15% | Quality of PRs authored | High merge rate, small PRs, tests included |
| **PR Reviewer** | 15% | Quality of reviews given | Substantive comments, timely turnaround |

## PR Quality Metrics

### PR Author Quality
Measures how well a developer writes PRs:

| Metric | Description | Good Practice |
|--------|-------------|---------------|
| Merge Rate | % of PRs that get merged | >80% |
| Avg PR Size | Lines changed per PR | <200 lines |
| Time to Merge | Hours from open to merge | <24 hours |
| PRs with Tests | PRs that include test files | Higher is better |
| PRs with Docs | PRs that include documentation | Higher is better |
| Self-Merged | PRs merged without review | Lower is better (penalty) |
| Reverted | PRs that were reverted | 0 is ideal (penalty) |

### PR Reviewer Quality
Measures how well a developer reviews others' code:

| Metric | Description | Good Practice |
|--------|-------------|---------------|
| Reviews Given | Total reviews performed | Active participation |
| With Comments | Reviews with substantive feedback | Higher ratio is better |
| Avg Comments | Comments per review | Thorough reviews |
| Turnaround | Time to first review | <24 hours |
| Approvals | Approve decisions | Balanced with changes |
| Changes Requested | Requests for changes | Shows thoroughness |
| Depth Score | Composite quality score (0-100) | Higher is better |

## Metrics Collected

- **Contributions**: Total commits, PRs opened/merged, PR reviews, issues opened/closed
- **Influence**: Followers, stars received, forks received
- **Scope**: Repos contributed to, languages used, organizations
- **PR Author Quality**: Merge rate, PR size, time-to-merge, tests, docs, self-merges, reverts
- **PR Reviewer Quality**: Review count, comments, turnaround, approvals, depth score
- **Per-repo breakdown**: Commits and PRs by repository

## Sample Output

```
SUMMARY
----------------------------------------------------------------------------------------------------------------------------------
Username             | Rating       | Score | Volume | Impact | Collab | Breadth |   Exp | PR Auth | PR Rev
----------------------------------------------------------------------------------------------------------------------------------
torvalds             | Expert       |    85 |    100 |     85 |     78 |      95 |   100 |      72 |     68
octocat              | Senior       |    62 |     45 |     72 |     68 |      58 |    82 |      65 |     58
----------------------------------------------------------------------------------------------------------------------------------

================================================================================
DEVELOPER: torvalds
================================================================================

  RATING: 🏆 Expert  (Score: 85/100)

SCORES
----------------------------------------
  Volume:        ██████████ 100/100
  Impact:        ████████░░  85/100
  Collaboration: ███████░░░  78/100
  Breadth:       █████████░  95/100
  Experience:    ██████████ 100/100
  PR Author:     ███████░░░  72/100
  PR Reviewer:   ██████░░░░  68/100

CONTRIBUTION TOTALS
----------------------------------------
  Total commits:      58,392
  PRs opened:         156
  PRs merged:         142
  PR merge rate:      91%
  PR reviews:         2,847

PR AUTHOR QUALITY
----------------------------------------
  Merge rate:         91%
  Avg PR size:        245 lines
  Avg time to merge:  18.5 hours
  PRs with tests:     12
  PRs with docs:      8
  Self-merged PRs:    3
  Reverted PRs:       1

PR REVIEWER QUALITY
----------------------------------------
  Reviews given:      156
  With comments:      89
  Avg comments/review:2.4
  Avg turnaround:     12.3 hours
  Approvals:          98
  Changes requested:  42
  Review depth score: 68/100
```

---

# Combined Scanning

Scan both repos and users in one command:

```bash
python scanner.py --org myorg --users user1,user2 --token TOKEN --output markdown
```

---

## GitHub API Usage

**Repository scan**: ~25-40 API calls per repo
**User scan**: ~50-150 API calls per user (includes PR quality analysis)

**Rate limits:**
- Authenticated: 5,000 requests/hour
- Unauthenticated: 60 requests/hour

> Note: PR quality analysis fetches detailed information for up to 50 authored PRs and 30 reviewed PRs per user.

---

## CI/CD Integration

```yaml
# GitHub Actions
- name: Run Maturity Scan
  run: |
    python scanner.py --repos ${{ github.repository }} --token ${{ secrets.GITHUB_TOKEN }} --output json > maturity.json

- name: Scan Contributors
  run: |
    python scanner.py --users ${{ github.actor }} --token ${{ secrets.GITHUB_TOKEN }} --output json > contributor.json
```

---

## Architecture

```
scanner.py
├── GitHubClient          - API client (get, get_paginated)
├── MaturityScanner       - Repository analysis
│   └── RepoMetrics/RepoReport
├── UserScanner           - Developer analysis
│   └── UserMetrics/UserReport
└── Report Generators     - text, markdown, json output
```

## License

MIT

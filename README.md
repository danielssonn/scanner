# Engineering Maturity Scanner

Analyzes GitHub repositories for engineering maturity signals based on codebase patterns, not self-reported metrics.

## Philosophy

**Code doesn't lie. Code doesn't spin. Code is current state.**

This scanner derives maturity levels directly from observable repository signals:
- Commit patterns (frequency, size, distribution)
- Branch health (age, staleness)
- Contributor distribution (bus factor)
- PR velocity (time to merge, review patterns)
- Pipeline maturity (CI/CD, tests, security scanning)
- Documentation quality
- Security posture

## Maturity Levels

| Level | Score | Description |
|-------|-------|-------------|
| **L3** | 80%+ (64+) | Autonomous - World-class engineering practices |
| **L2** | 55-79% (44-63) | Trusted - Solid practices, room for improvement |
| **L1** | 30-54% (24-43) | Developing - Building capability |
| **Below L1** | <30% (<24) | Needs immediate attention |

## Installation

```bash
pip install requests
```

## Usage

### Scan specific repositories

```bash
python scanner.py --repos owner/repo1,owner/repo2 --token YOUR_GITHUB_TOKEN
```

### Scan from a file

```bash
# repos.txt (one repo per line)
# owner/repo1
# owner/repo2

python scanner.py --repos-file repos.txt --token YOUR_GITHUB_TOKEN
```

### Scan entire organization

```bash
python scanner.py --org YOUR_ORG --token YOUR_GITHUB_TOKEN
```

### Output formats

```bash
# Text (default) - includes detailed score breakdown
python scanner.py --repos owner/repo --token TOKEN

# Markdown
python scanner.py --repos owner/repo --token TOKEN --output markdown

# JSON
python scanner.py --repos owner/repo --token TOKEN --output json

# Write to file
python scanner.py --repos owner/repo --token TOKEN --output markdown --output-file report.md
```

### Detailed reports

```bash
# Includes key metrics, issues, warnings, and recommendations per repo
python scanner.py --repos owner/repo --token TOKEN --detailed
```

## Environment Variable

Set `GITHUB_TOKEN` environment variable to avoid passing token each time:

```bash
export GITHUB_TOKEN=your_token_here
python scanner.py --repos owner/repo
```

## Scoring Categories

Each category scores 0-10 points, for a maximum of 80 points total.

### Commit Patterns (10 points)
- Commits in last 30 days
- Average commit size (smaller is better)

| Level | Commits/Month | Avg Size |
|-------|---------------|----------|
| L3 | 60+ | <100 lines |
| L2 | 30+ | <200 lines |
| L1 | 15+ | <500 lines |

### Branch Health (10 points)
- Average branch age (fresher is better)

| Level | Avg Branch Age |
|-------|----------------|
| L3 | <1 day |
| L2 | <5 days |
| L1 | <14 days |

### Contributor Health (10 points)
- Active contributors in last 90 days
- Top contributor percentage (lower concentration is better)
- Bus factor calculation

| Level | Contributors | Top Contributor % |
|-------|--------------|-------------------|
| L3 | 4+ | <35% |
| L2 | 3+ | <50% |
| L1 | 2+ | <80% |

### PR Health (10 points)
- Average time to merge
- Stale PR count (open >14 days)

| Level | Avg Merge Time |
|-------|----------------|
| L3 | <4 hours |
| L2 | <2 days |
| L1 | <7 days |

### Documentation (10 points)
| File | Points |
|------|--------|
| README | 3 |
| CODEOWNERS | 3 |
| LICENSE | 2 |
| CONTRIBUTING | 2 |

### Pipeline Maturity (10 points)
| Feature | Points |
|---------|--------|
| CI/CD config | 3 |
| Tests in CI | 3 |
| Security scanning | 2 |
| Linting | 2 |

### Security Posture (10 points)
| Feature | Points |
|---------|--------|
| Branch protection | 5 |
| Dependabot | 3 |
| SECURITY.md | 2 |

### Dependencies (10 points)
| Feature | Points |
|---------|--------|
| Dependabot enabled | 10 |

## Sample Output

```
========================================================================================================================
ENGINEERING MATURITY SCAN RESULTS
========================================================================================================================

SUMMARY
----------------------------------------
  L3: 1 (25%)
  L2: 1 (25%)
  L1: 1 (25%)
  Below L1: 1 (25%)

DETAILED SCORES
------------------------------------------------------------------------------------------------------------------------
Repository                               | Commits | Branch | Contrib |  PRs | Docs | Pipeline | Deps | Security | TOTAL | Level
------------------------------------------------------------------------------------------------------------------------
org/service-a                            |      10 |      9 |      10 |    9 |    8 |       10 |   10 |       10 |    76 | L3
org/service-b                            |       7 |      6 |       7 |    6 |    7 |        7 |    5 |        6 |    51 | L2
org/service-c                            |       4 |      4 |       3 |    4 |    4 |        4 |    5 |        3 |    31 | L1
org/service-d                            |       1 |      2 |       1 |    2 |    1 |        2 |    0 |        0 |     9 | Below L1
------------------------------------------------------------------------------------------------------------------------
Max score per category: 10. Total max: 80.
```

## GitHub API Usage

The scanner makes approximately **25-40 API calls per repository**:

| Analysis | Calls |
|----------|-------|
| Repo info | 1 |
| Commits (90 days) | 1-10 pages |
| Commit details | up to 10 |
| Branches | 1-3 pages |
| Branch details | up to 10 |
| Contributors | 1-3 pages |
| PRs | 1-3 pages |
| Contents checks | 5-10 |
| Security/protection | 3-4 |

**Rate limits:**
- Authenticated: 5,000 requests/hour
- Unauthenticated: 60 requests/hour

## Integration

### CI/CD Integration

Add to your CI pipeline to track maturity over time:

```yaml
# GitHub Actions example
- name: Run Maturity Scan
  run: |
    python scanner.py --repos ${{ github.repository }} --token ${{ secrets.GITHUB_TOKEN }} --output json > maturity.json
```

### Scheduled Scanning

Run weekly/daily to track trends:

```bash
# cron: 0 0 * * 0 (weekly on Sunday)
python scanner.py --org your-org --token $TOKEN --output json --output-file reports/$(date +%Y-%m-%d).json
```

## What This Scanner Does NOT Do

- Access private code content (only metadata)
- Run tests or static analysis
- Check for specific vulnerabilities
- Measure code coverage (requires CI integration)

## Architecture

The scanner is organized into:

- **`GitHubClient`** - Simple API client with `get()` and `get_paginated()` methods
- **`MaturityScanner`** - Main scanner with `_analyze_*` methods for each category
- **`RepoMetrics`** - Single dataclass holding all collected metrics
- **`RepoReport`** - Report with scores, findings, and recommendations
- **Report generators** - Functions for text, markdown, and JSON output

## License

MIT

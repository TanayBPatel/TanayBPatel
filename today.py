import calendar
import datetime
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

USER_NAME = os.environ.get("USER_NAME", "TanayBPatel")
ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN", "").strip()
BIRTHDAY = datetime.date(2005, 11, 30)
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

# Layout constants matching dark_mode.svg and light_mode.svg right panel
LINE_WIDTH = 68
LEFT_W = 38
RIGHT_W = LINE_WIDTH - LEFT_W - 3  # 27
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def format_plural(unit):
    return "s" if unit != 1 else ""


def calc_uptime(birthday, today=None):
    """Compute calendar years, months, and days since birthday."""
    if today is None:
        today = datetime.datetime.now(IST).date()

    years = today.year - birthday.year
    months = today.month - birthday.month
    days = today.day - birthday.day

    if days < 0:
        months -= 1
        prev_year = today.year - 1 if today.month == 1 else today.year
        prev_month = 12 if today.month == 1 else today.month - 1
        days += calendar.monthrange(prev_year, prev_month)[1]

    if months < 0:
        years -= 1
        months += 12

    cake = " 🎂" if (months == 0 and days == 0) else ""
    return (
        f"{years} year{format_plural(years)}, "
        f"{months} month{format_plural(months)}, "
        f"{days} day{format_plural(days)}{cake}"
    )


def dots(length):
    """Format dot justification matching Neofetch terminal spacing."""
    if length <= 0:
        return ""
    if length == 1:
        return " "
    if length == 2:
        return ". "
    return " " + ("." * (length - 2)) + " "


def set_text(root, element_id, text):
    el = root.find(f".//*[@id='{element_id}']")
    if el is not None:
        el.text = text


def svg_overwrite(filename, age_data, stats=None):
    """Update dynamic text nodes and dot justification in an SVG profile card."""
    tree = ET.parse(filename)
    root = tree.getroot()

    # Always keep live uptime fresh (even without API token)
    set_text(root, "age_data", age_data)
    age_dots_len = max(2, LINE_WIDTH - (len(". Uptime:") + len(age_data)))
    set_text(root, "age_data_dots", dots(age_dots_len))

    if stats is not None:
        repos_s = f"{stats['repos']:,}"
        contrib_s = f"{stats['contrib']:,}"
        stars_s = f"{stats['stars']:,}"
        commits_s = f"{stats['commits']:,}"
        followers_s = f"{stats['followers']:,}"
        net_s = f"{stats['net_loc']:,}"
        add_s = f"{stats['add_loc']:,}"
        del_s = f"{stats['del_loc']:,}"

        set_text(root, "repo_data", repos_s)
        set_text(root, "contrib_data", contrib_s)
        set_text(root, "repo_data_dots", dots(max(2, LEFT_W - (8 + len(repos_s) + 15 + len(contrib_s) + 1))))

        set_text(root, "star_data", stars_s)
        set_text(root, "star_data_dots", dots(max(2, RIGHT_W - (6 + len(stars_s)))))

        set_text(root, "commit_data", commits_s)
        set_text(root, "commit_data_dots", dots(max(2, LEFT_W - (10 + len(commits_s)))))

        set_text(root, "follower_data", followers_s)
        set_text(root, "follower_data_dots", dots(max(2, RIGHT_W - (10 + len(followers_s)))))

        set_text(root, "loc_data", net_s)
        set_text(root, "loc_add", add_s)
        set_text(root, "loc_del", del_s)
        set_text(root, "loc_del_dots", "")
        loc_fixed_len = 26 + len(net_s) + 3 + len(add_s) + 4 + len(del_s) + 4
        set_text(root, "loc_data_dots", dots(max(2, LINE_WIDTH - loc_fixed_len)))

    tree.write(filename, encoding="utf-8", xml_declaration=True)


def graphql_request(query, variables=None, retries=3):
    payload = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    headers = {
        "Authorization": f"bearer {ACCESS_TOKEN}",
        "Content-Type": "application/json",
        "User-Agent": f"{USER_NAME}-readme-updater",
    }
    for attempt in range(retries):
        req = urllib.request.Request("https://api.github.com/graphql", data=payload, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            if "errors" in body:
                raise RuntimeError(f"GraphQL errors: {body['errors']}")
            return body["data"]
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 502, 503) and attempt + 1 < retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise RuntimeError(f"GitHub API HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc


def fetch_repositories(owner_affiliations):
    query = """
    query($login: String!, $affiliations: [RepositoryAffiliation], $cursor: String) {
      user(login: $login) {
        repositories(first: 100, after: $cursor, ownerAffiliations: $affiliations) {
          totalCount
          edges {
            node {
              nameWithOwner
              stargazers { totalCount }
              defaultBranchRef {
                target {
                  ... on Commit {
                    history { totalCount }
                  }
                }
              }
            }
          }
          pageInfo { endCursor hasNextPage }
        }
      }
    }
    """
    nodes = []
    total_count = 0
    cursor = None
    while True:
        data = graphql_request(
            query,
            {"login": USER_NAME, "affiliations": owner_affiliations, "cursor": cursor},
        )
        repo_conn = data["user"]["repositories"]
        total_count = repo_conn["totalCount"]
        nodes.extend(edge["node"] for edge in repo_conn["edges"])
        if not repo_conn["pageInfo"]["hasNextPage"]:
            break
        cursor = repo_conn["pageInfo"]["endCursor"]
    return total_count, nodes


def fetch_repo_loc(owner, repo_name, owner_id):
    query = """
    query($owner: String!, $name: String!, $cursor: String) {
      repository(owner: $owner, name: $name) {
        defaultBranchRef {
          target {
            ... on Commit {
              history(first: 100, after: $cursor) {
                edges {
                  node {
                    author { user { id } }
                    additions
                    deletions
                  }
                }
                pageInfo { endCursor hasNextPage }
              }
            }
          }
        }
      }
    }
    """
    my_commits = 0
    additions = 0
    deletions = 0
    cursor = None
    while True:
        data = graphql_request(query, {"owner": owner, "name": repo_name, "cursor": cursor})
        branch = data["repository"]["defaultBranchRef"]
        if branch is None:
            break
        hist = branch["target"]["history"]
        for edge in hist["edges"]:
            user = edge["node"]["author"]["user"]
            if user and user.get("id") == owner_id:
                my_commits += 1
                additions += edge["node"]["additions"]
                deletions += edge["node"]["deletions"]
        if not hist["pageInfo"]["hasNextPage"]:
            break
        cursor = hist["pageInfo"]["endCursor"]
    return my_commits, additions, deletions


def fetch_github_stats():
    user_query = """
    query($login: String!) {
      user(login: $login) {
        id
        followers { totalCount }
      }
    }
    """
    user_data = graphql_request(user_query, {"login": USER_NAME})["user"]
    owner_id = user_data["id"]
    followers = int(user_data["followers"]["totalCount"])

    owned_count, owned_nodes = fetch_repositories(["OWNER"])
    stars = sum(node["stargazers"]["totalCount"] for node in owned_nodes)

    contrib_count, contrib_nodes = fetch_repositories(["OWNER", "COLLABORATOR", "ORGANIZATION_MEMBER"])

    os.makedirs("cache", exist_ok=True)
    cache_path = os.path.join("cache", f"{hashlib.sha256(USER_NAME.encode('utf-8')).hexdigest()}.json")
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            cache = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        cache = {}

    updated_cache = {}
    for node in contrib_nodes:
        # Hash nameWithOwner so private repository names are never stored in cache
        repo_hash = hashlib.sha256(node["nameWithOwner"].encode("utf-8")).hexdigest()
        branch = node.get("defaultBranchRef")
        if branch is None:
            updated_cache[repo_hash] = {"total_commits": 0, "my_commits": 0, "additions": 0, "deletions": 0}
            continue

        total_commits = int(branch["target"]["history"]["totalCount"])
        cached_entry = cache.get(repo_hash)
        if cached_entry and cached_entry.get("total_commits") == total_commits:
            updated_cache[repo_hash] = cached_entry
        else:
            owner, repo_name = node["nameWithOwner"].split("/", 1)
            my_commits, additions, deletions = fetch_repo_loc(owner, repo_name, owner_id)
            updated_cache[repo_hash] = {
                "total_commits": total_commits,
                "my_commits": my_commits,
                "additions": additions,
                "deletions": deletions,
            }
            # Persist partial progress so interrupted runs do not lose completed repos
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(updated_cache, f, indent=2, sort_keys=True)

    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(updated_cache, f, indent=2, sort_keys=True)

    commits = sum(entry["my_commits"] for entry in updated_cache.values())
    add_loc = sum(entry["additions"] for entry in updated_cache.values())
    del_loc = sum(entry["deletions"] for entry in updated_cache.values())
    return {
        "repos": owned_count,
        "contrib": contrib_count,
        "stars": stars,
        "commits": commits,
        "followers": followers,
        "add_loc": add_loc,
        "del_loc": del_loc,
        "net_loc": add_loc - del_loc,
    }


if __name__ == "__main__":
    age_data = calc_uptime(BIRTHDAY)
    stats = None
    if ACCESS_TOKEN:
        stats = fetch_github_stats()
        print("Updated GitHub stats:", stats)
    else:
        print(
            "ACCESS_TOKEN is not set; updated Uptime only and kept existing GitHub stats "
            "(add a Personal Access Token as secrets.ACCESS_TOKEN to refresh private + public repo stats automatically)."
        )

    for svg_file in ("dark_mode.svg", "light_mode.svg"):
        svg_overwrite(svg_file, age_data, stats)
        print(f"Updated {svg_file}")

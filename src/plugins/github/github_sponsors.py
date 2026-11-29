from .github_render import draw_sponsors
import requests
from utils.http_client import get_http_session
import logging

logger = logging.getLogger(__name__)

GRAPHQL_QUERY = """
query($username: String!) {
  user(login: $username) {
    sponsorshipsAsMaintainer(first: 100) {
      totalCount
      nodes {
        createdAt
        sponsorEntity {
          ... on User {
            login
            name
          }
          ... on Organization {
            login
            name
          }
        }
        tier {
          name
          monthlyPriceInCents
        }
      }
    }
    estimatedNextSponsorsPayoutInCents
  }
}
"""

def sponsors_generate_image(plugin_instance, settings, device_config):
    dimensions = device_config.get_resolution()
    if device_config.get_config("orientation") == "vertical":
        dimensions = dimensions[::-1]

    api_key = device_config.load_env_key("GITHUB_SECRET")
    if not api_key:
        raise RuntimeError("GitHub API Key not configured.")

    github_username = settings.get("githubUsername")
    if not github_username:
        raise RuntimeError("GitHub username is required.")

    data = fetch_sponsorships(github_username, api_key)
    total_per_month = calculate_monthly_total(data)

    return draw_sponsors(dimensions, settings, github_username, total_per_month)

# -------------------------
# Helper functions
# -------------------------

def fetch_sponsorships(username, api_key):
    url = "https://api.github.com/graphql"
    headers = {"Authorization": f"Bearer {api_key}"}
    variables = {"username": username}

    resp = get_http_session().post(url, json={"query": GRAPHQL_QUERY, "variables": variables}, headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    if "errors" in data:
        raise RuntimeError(f"GitHub API returned errors: {data['errors']}")

    logger.debug(f"Fetched sponsor data for {username}: {data}")
    return data

def calculate_monthly_total(data) -> int:
    sponsorships = data['data']['user']['sponsorshipsAsMaintainer']['nodes']
    total_per_month = sum(s['tier']['monthlyPriceInCents'] / 100 for s in sponsorships)
    return int(total_per_month)

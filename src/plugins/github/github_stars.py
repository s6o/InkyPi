from .github_render import draw_stars
import logging
import requests
from utils.http_client import get_http_session

logger = logging.getLogger(__name__)

def stars_generate_image(plugin_instance, settings, device_config):
    username = settings.get('githubUsername')
    repository = settings.get('githubRepository')

    dimensions = device_config.get_resolution()
    if device_config.get_config("orientation") == "vertical":
        dimensions = dimensions[::-1]

    github_repository = username + "/" + repository
    if not github_repository:
        raise RuntimeError("GitHub repository is required.")

    try:
        stars = fetch_stars(github_repository)
    except Exception as e:
        logger.error(f"GitHub graphql request failed: {str(e)}")
        raise RuntimeError(f"GitHub request failure, please check logs")

    return draw_stars(dimensions, settings, github_repository, stars)

def fetch_stars(github_repository):
    url = f"https://api.github.com/repos/{github_repository}"
    headers = {"Accept": "application/json"}

    response = get_http_session().get(url, headers=headers, timeout=30)
    if response.status_code == 200:
        data = response.json()
    else:
        logger.error(f"GitHub Stars Plugin: Error: {response.status_code} - {response.text}")
        data = {"stargazers_count": 0}

    return data['stargazers_count']


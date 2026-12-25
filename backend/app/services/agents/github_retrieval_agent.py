from app.services.agents.base import BaseAgent
from app.services.tools.github_fetcher import GitHubDataFetcher


class GitHubRetrievalAgent(GitHubDataFetcher, BaseAgent):
    """Compatibility adapter for GitHubDataFetcher. New callers should use the service directly."""

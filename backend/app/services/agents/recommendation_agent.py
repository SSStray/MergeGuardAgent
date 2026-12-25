from app.services.agents.base import BaseAgent
from app.services.tools.prompt_recommender import PromptRecommender


class RecommendationAgent(PromptRecommender, BaseAgent):
    """Compatibility adapter for PromptRecommender. New callers should use the service directly."""

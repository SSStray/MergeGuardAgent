from app.services.agents.base import BaseAgent
from app.services.tools.report_builder import WeeklyReportBuilder


class ReportAgent(WeeklyReportBuilder, BaseAgent):
    """Compatibility adapter for WeeklyReportBuilder. New callers should use the service directly."""

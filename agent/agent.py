"""
Factory for creating the Daycoval agent using Microsoft Agent Framework.

Usage:
    from agent import build_agent
    agent = build_agent()
"""

from __future__ import annotations

from azure.identity import AzureCliCredential, DefaultAzureCredential
from agent_framework.azure import AzureOpenAIResponsesClient

from config import settings
from tools import LeadsTools


def _get_credential():
    if settings.AZURE_AUTH_METHOD == "cli":
        return AzureCliCredential()
    return DefaultAzureCredential()


def build_agent():
    """Build and return the agent configured with lead query tools."""
    leads = LeadsTools()

    # Strip path/query from endpoint — framework needs only the base URL
    import re
    base_endpoint = re.sub(r"(/openai/.*|\?.*)", "", settings.AZURE_OPENAI_ENDPOINT).rstrip("/")

    client_kwargs: dict = dict(
        endpoint=base_endpoint,
        deployment_name=settings.AZURE_OPENAI_RESPONSES_DEPLOYMENT_NAME,
    )
    # Use managed identity when explicitly configured — even if an API key exists in env.
    # API key is only used for local/dev (AZURE_AUTH_METHOD != "managed_identity").
    if settings.AZURE_AUTH_METHOD != "managed_identity" and settings.AZURE_OPENAI_API_KEY:
        client_kwargs["api_key"] = settings.AZURE_OPENAI_API_KEY
    else:
        client_kwargs["credential"] = _get_credential()

    client = AzureOpenAIResponsesClient(**client_kwargs)

    agent = client.as_agent(
        name=settings.AGENT_NAME,
        instructions=settings.AGENT_INSTRUCTIONS,
        tools=[
            leads.get_top_leads,
            leads.get_recent_leads,
            leads.search_lead_by_name,
            leads.get_lead_details,
            leads.get_leads_summary,
            leads.compare_clusters,
            leads.explain_lead_score,
            leads.get_key_conversion_factors,
            leads.get_temporal_analysis,
            leads.get_leads_by_day,
            leads.estimate_conversion,
            leads.compare_conversion_rates,
            leads.get_revenue_potential,
            leads.get_poc_summary,
            leads.check_data_anomalies,
            leads.get_model_metrics,
            leads.get_approved_leads,
            leads.get_approved_summary,
            leads.get_approved_by_period,
            leads.run_safe_query,
        ],
    )

    return agent

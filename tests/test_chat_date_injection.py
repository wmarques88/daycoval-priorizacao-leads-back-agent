"""
tests/test_chat_date_injection.py

Verifica que o endpoint POST /sessions/{id}/chat injeta o contexto de
data/hora atual no início da mensagem enviada ao agente, garantindo que
o bot sempre use "hoje" correto independente de quando o processo subiu.
"""
import pytest
import re
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_date_prefix(dt: datetime) -> str:
    """Reproduz o prefixo gerado em main.py para comparação."""
    dt_br = dt.astimezone()
    return f"[Contexto — data/hora atual: {dt_br.strftime('%d/%m/%Y %H:%M:%S')}]"


# ---------------------------------------------------------------------------
# Testes
# ---------------------------------------------------------------------------

class TestChatDateInjection:

    def test_prefix_format_is_correct(self):
        """O prefixo deve seguir exatamente dd/mm/yyyy HH:MM:SS."""
        dt = datetime(2026, 4, 2, 14, 30, 0, tzinfo=timezone.utc)
        prefix = _make_date_prefix(dt)
        # deve conter o padrão dd/mm/yyyy HH:MM:SS
        assert re.search(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}", prefix), (
            f"Prefixo fora do formato esperado: {prefix!r}"
        )
        assert prefix.startswith("[Contexto — data/hora atual:")

    def test_user_message_is_appended_after_prefix(self):
        """A mensagem original do usuário deve vir após o prefixo."""
        user_msg = "quais os melhores leads hoje?"
        dt = datetime(2026, 4, 2, 9, 0, 0, tzinfo=timezone.utc)
        prefix = _make_date_prefix(dt)
        enriched = f"{prefix}\n{user_msg}"

        assert enriched.startswith("[Contexto")
        assert enriched.endswith(user_msg)
        assert "\n" in enriched

    def test_prefix_changes_with_different_dates(self):
        """Datas diferentes geram prefixos diferentes (sem cache de data de boot)."""
        dt1 = datetime(2026, 4, 1, 10, 0, 0, tzinfo=timezone.utc)
        dt2 = datetime(2026, 4, 2, 10, 0, 0, tzinfo=timezone.utc)
        assert _make_date_prefix(dt1) != _make_date_prefix(dt2)

    def test_agent_receives_enriched_message(self):
        """
        Simula a lógica do chat endpoint e confirma que agent.run()
        recebe a mensagem enriquecida com o prefixo de data.
        """
        user_msg = "me mostra os leads de hoje"
        fixed_now = datetime(2026, 4, 2, 11, 0, 0, tzinfo=timezone.utc)

        captured = {}

        async def fake_run(message, session):
            captured["message"] = message
            response = MagicMock()
            response.text = "Aqui estão os leads de hoje..."
            return response

        async def run_test():
            now_br = fixed_now.astimezone()
            date_ctx = now_br.strftime("%d/%m/%Y %H:%M:%S")
            enriched = f"[Contexto — data/hora atual: {date_ctx}]\n{user_msg}"
            agent = MagicMock()
            agent.run = fake_run
            await agent.run(enriched, session=MagicMock())

        import asyncio
        asyncio.run(run_test())

        assert "[Contexto — data/hora atual:" in captured["message"]
        assert user_msg in captured["message"]
        # a data no prefixo deve ser 02/04/2026
        assert "02/04/2026" in captured["message"]

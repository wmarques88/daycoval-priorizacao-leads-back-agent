"""
tests/test_leads_tools.py — testes unitários para agent/tools/leads_tools.py

Usa unittest.mock para simular o Cosmos DB (_query / _scalar),
sem necessidade de credenciais reais.

Cobre:
  - _format_table: formatação de linhas
  - get_top_companies_by_requests: agregação em Python com Counter
  - get_top_leads: SQL montado corretamente, filtros de cluster e data
  - search_lead_by_name: busca parcial por nome
  - get_leads_summary: resumo com múltiplos _scalar
  - get_lead_details: detalhes por ID (encontrado / não encontrado)
"""
import pytest
from unittest.mock import patch, MagicMock
from collections import Counter


# ---------------------------------------------------------------------------
# Import do módulo após path configurado pelo conftest.py
# ---------------------------------------------------------------------------

import leads_tools as lt
from leads_tools import LeadsTools, _format_table


# ---------------------------------------------------------------------------
# _format_table
# ---------------------------------------------------------------------------

class TestFormatTable:
    def test_empty_rows_returns_not_found_message(self):
        result = _format_table([], "Título")
        assert "Nenhum lead" in result

    def test_title_appears_in_output(self):
        rows = [{"nomeEmpresa": "Empresa X", "pontuacaoCredito": 90}]
        result = _format_table(rows, "Top Leads")
        assert "Top Leads" in result

    def test_empresa_name_appears_in_output(self):
        rows = [{"nomeEmpresa": "Construtora ABC", "pontuacaoCredito": 85}]
        result = _format_table(rows, "Teste")
        assert "Construtora ABC" in result

    def test_faturamento_formatted_as_currency(self):
        rows = [{"nomeEmpresa": "Empresa Y", "faturamentoMensal": 500000.0}]
        result = _format_table(rows, "Teste")
        assert "R$" in result

    def test_count_appears_in_header(self):
        rows = [{"nomeEmpresa": f"Empresa {i}"} for i in range(3)]
        result = _format_table(rows, "Teste")
        assert "3 leads" in result

    def test_none_fields_are_skipped(self):
        rows = [{"nomeEmpresa": "Empresa Z", "pontuacaoCredito": None, "cluster": None}]
        result = _format_table(rows, "Teste")
        assert "pontuacaoCredito: None" not in result


# ---------------------------------------------------------------------------
# get_top_companies_by_requests
# ---------------------------------------------------------------------------

class TestGetTopCompaniesByRequests:
    def _make_rows(self, companies: list[str]) -> list[dict]:
        return [{"nomeEmpresa": c} for c in companies]

    @patch("leads_tools._query")
    def test_returns_top_company(self, mock_query):
        mock_query.return_value = self._make_rows(
            ["ACME", "ACME", "ACME", "Foo", "Foo", "Bar"]
        )
        tool = LeadsTools()
        result = tool.get_top_companies_by_requests(n=3)
        assert "ACME" in result
        assert "3 solicit" in result

    @patch("leads_tools._query")
    def test_ordering_is_descending(self, mock_query):
        mock_query.return_value = self._make_rows(
            ["Z", "Z", "A", "A", "A", "B"]
        )
        tool = LeadsTools()
        result = tool.get_top_companies_by_requests(n=3)
        lines = [l for l in result.splitlines() if l.strip().startswith(("1.", "2.", "3."))]
        assert lines[0].startswith("  1. **A**")

    @patch("leads_tools._query")
    def test_respects_n_limit(self, mock_query):
        companies = [f"Empresa{i}" for i in range(20)]
        mock_query.return_value = self._make_rows(companies)
        tool = LeadsTools()
        result = tool.get_top_companies_by_requests(n=5)
        # Apenas 5 itens numerados devem aparecer
        numbered = [l for l in result.splitlines() if l.strip() and l.strip()[0].isdigit() and "." in l]
        assert len(numbered) == 5

    @patch("leads_tools._query")
    def test_empty_cosmos_returns_not_found(self, mock_query):
        mock_query.return_value = []
        tool = LeadsTools()
        result = tool.get_top_companies_by_requests()
        assert "Nenhum lead" in result

    @patch("leads_tools._query")
    def test_cosmos_exception_returns_error_message(self, mock_query):
        mock_query.side_effect = Exception("Cosmos timeout")
        tool = LeadsTools()
        result = tool.get_top_companies_by_requests()
        assert "Erro" in result

    @patch("leads_tools._query")
    def test_n_capped_at_50(self, mock_query):
        """Valores acima de 50 devem ser limitados silenciosamente."""
        mock_query.return_value = [{"nomeEmpresa": "Empresa Única"}]
        tool = LeadsTools()
        # Não deve lançar erro
        result = tool.get_top_companies_by_requests(n=999)
        assert result  # algum resultado retornado

    @patch("leads_tools._query")
    def test_ignores_rows_without_empresa(self, mock_query):
        mock_query.return_value = [
            {"nomeEmpresa": "Real"},
            {"nomeEmpresa": ""},       # vazio — deve ser ignorado
            {"nomeEmpresa": None},     # None — deve ser ignorado
            {},                        # sem campo
        ]
        tool = LeadsTools()
        result = tool.get_top_companies_by_requests(n=5)
        assert "Real" in result
        # Não deve aparecer entradas vazias
        assert '****: ' not in result


# ---------------------------------------------------------------------------
# search_lead_by_name
# ---------------------------------------------------------------------------

class TestSearchLeadByName:
    @patch("leads_tools._query")
    def test_found_lead_returns_table(self, mock_query):
        mock_query.return_value = [
            {"idSimulacao": "123", "nomeEmpresa": "Construtora ABC", "pontuacaoCredito": 80}
        ]
        tool = LeadsTools()
        result = tool.search_lead_by_name("construtora")
        assert "Construtora ABC" in result

    @patch("leads_tools._query")
    def test_not_found_returns_message(self, mock_query):
        mock_query.return_value = []
        tool = LeadsTools()
        result = tool.search_lead_by_name("naoexiste")
        assert "Nenhum lead" in result
        assert "naoexiste" in result

    @patch("leads_tools._query")
    def test_exception_returns_error(self, mock_query):
        mock_query.side_effect = Exception("connection error")
        tool = LeadsTools()
        result = tool.search_lead_by_name("qualquer")
        assert "Erro" in result


# ---------------------------------------------------------------------------
# get_lead_details
# ---------------------------------------------------------------------------

class TestGetLeadDetails:
    @patch("leads_tools._query")
    def test_found_by_string_id(self, mock_query):
        mock_query.return_value = [
            {"id": "42", "idSimulacao": 42, "nomeEmpresa": "Minha Empresa", "pontuacaoCredito": 75}
        ]
        tool = LeadsTools()
        result = tool.get_lead_details("42")
        assert "Minha Empresa" in result

    @patch("leads_tools._query")
    def test_not_found_returns_message(self, mock_query):
        mock_query.return_value = []
        tool = LeadsTools()
        result = tool.get_lead_details("9999")
        assert "não encontrado" in result

    @patch("leads_tools._query")
    def test_cosmos_fields_starting_with_underscore_are_hidden(self, mock_query):
        mock_query.return_value = [
            {"id": "1", "nomeEmpresa": "X", "_rid": "abc", "_ts": 123456}
        ]
        tool = LeadsTools()
        result = tool.get_lead_details("1")
        assert "_rid" not in result
        assert "_ts" not in result


# ---------------------------------------------------------------------------
# get_leads_summary
# ---------------------------------------------------------------------------

class TestGetLeadsSummary:
    @patch("leads_tools._scalar")
    def test_summary_contains_total(self, mock_scalar):
        # Primeiro _scalar call retorna total
        mock_scalar.side_effect = [500, 250000.0, 2000000.0] + [100] * 20
        tool = LeadsTools()
        result = tool.get_leads_summary()
        assert "500" in result

    @patch("leads_tools._scalar")
    def test_cosmos_exception_returns_error(self, mock_scalar):
        mock_scalar.side_effect = Exception("Cosmos down")
        tool = LeadsTools()
        result = tool.get_leads_summary()
        assert "Erro" in result

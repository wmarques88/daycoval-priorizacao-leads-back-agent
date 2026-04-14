"""
Lead tools for the Daycoval agent.

Data source: Cosmos DB — container 'leads' (database 'leads_db')
All tools query Cosmos DB directly — no in-memory cache, no DataFrame.

Key fields (camelCase stored in Cosmos):
  - idSimulacao              → unique lead ID
  - nomeSocio                → partner/owner name
  - nomeEmpresa              → company name
  - scoreOriginacao          → Score AA | Score A+ | Score A | Sem Pontuação
  - scoreCliente             → internal client rating (A-, B, …)
  - faturamentoMensal        → declared monthly revenue
  - valorSolicitadoCliente   → requested loan amount
  - etapa / statusSimulacao  → funnel stage / simulation status
  - dataHoraCadastro         → registration timestamp (ISO string, sortable)
  - pontuacaoCredito         → numeric score 0-100 (ML model output)
  - classificacaoRisco       → Risco Muito Baixo | Risco Médio | Risco Alto
  - cluster                  → alta | media | baixa | sem_score
  - nichoCliente             → customer niche segment
  - efetivado                → bool — lead was approved/contracted
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated

from dotenv import load_dotenv
from pydantic import Field

from cosmos_init import get_cosmos_client
from config import settings

logger = logging.getLogger("daycoval.tools")

_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(_ENV_PATH, override=False)

_COSMOS_DATABASE  = os.environ.get("COSMOS_DB_DATABASE", "leads_db")
_COSMOS_CONTAINER = "leads"



# # Cosmos helpers

def _container():
    client = get_cosmos_client()
    return (
        client
        .get_database_client(_COSMOS_DATABASE)
        .get_container_client(_COSMOS_CONTAINER)
    )


def _query(sql: str, params: list[dict] | None = None) -> list[dict]:
    """Run a SQL query and return all result items."""
    kwargs: dict = {"enable_cross_partition_query": True}
    if params:
        kwargs["parameters"] = params
    return list(_container().query_items(query=sql, **kwargs))


def _scalar(sql: str, params: list[dict] | None = None):
    """Run a VALUE query and return the single scalar result (or None)."""
    rows = _query(sql, params)
    return rows[0] if rows else None


def _date_cutoff(days: int) -> str:
    """Return ISO timestamp string for utcnow - days."""
    return (datetime.utcnow() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")



# # Tool class

class LeadsTools:
    """Query tools for the Daycoval leads agent. All tools hit Cosmos DB directly."""

    # 1. Top leads
    def get_top_leads(
        self,
        n: Annotated[int, Field(description="Number of leads to return (default: 10, max: 100).")] = 10,
        cluster: Annotated[str | None, Field(description="Filter by cluster: 'alta', 'media', 'baixa', or 'sem_score'. Optional.")] = None,
        date_filter: Annotated[str | None, Field(
            description=(
                "Filter by registration date (dataHoraCadastro). "
                "Accepts: 'hoje', 'ontem', 'ultimos_7_dias', 'ultimos_30_dias', or 'YYYY-MM-DD'. Optional."
            )
        )] = None,
    ) -> str:
        """Return the top-N leads ordered by credit score, optionally filtered by cluster and/or date period."""
        n = min(max(1, n), 100)

        where_parts: list[str] = []
        params: list[dict] = []
        date_label = ""

        if cluster:
            _CLUSTER_TO_RISCO = {
                "alta": "Risco Muito Baixo",
                "media": "Risco Baixo",
                "baixa": "Risco Medio",
                "sem_score": "Risco Alto",
            }
            risco_val = _CLUSTER_TO_RISCO.get(cluster.lower(), cluster)
            where_parts.append("c.classificacaoRisco = @cluster")
            params.append({"name": "@cluster", "value": risco_val})

        if date_filter:
            today = datetime.utcnow().date()
            filtro = date_filter.strip().lower()
            if filtro in ("hoje", "today"):
                where_parts.append("c.dataHoraCadastro >= @date_from AND c.dataHoraCadastro < @date_to")
                params += [{"name": "@date_from", "value": today.isoformat()},
                           {"name": "@date_to",   "value": (today + timedelta(days=1)).isoformat()}]
                date_label = f"hoje ({today})"
            elif filtro in ("ontem", "yesterday"):
                d = today - timedelta(days=1)
                where_parts.append("c.dataHoraCadastro >= @date_from AND c.dataHoraCadastro < @date_to")
                params += [{"name": "@date_from", "value": d.isoformat()},
                           {"name": "@date_to",   "value": today.isoformat()}]
                date_label = f"ontem ({d})"
            elif filtro in ("ultimos_7_dias", "7_dias", "semana"):
                where_parts.append("c.dataHoraCadastro >= @date_from")
                params.append({"name": "@date_from", "value": _date_cutoff(7)})
                date_label = "últimos 7 dias"
            elif filtro in ("ultimos_30_dias", "30_dias", "mes"):
                where_parts.append("c.dataHoraCadastro >= @date_from")
                params.append({"name": "@date_from", "value": _date_cutoff(30)})
                date_label = "últimos 30 dias"
            else:
                try:
                    if "/" in filtro:
                        d = datetime.strptime(filtro, "%d/%m/%Y").date()
                    else:
                        d = datetime.strptime(filtro, "%Y-%m-%d").date()
                    where_parts.append("c.dataHoraCadastro >= @date_from AND c.dataHoraCadastro < @date_to")
                    params += [{"name": "@date_from", "value": d.isoformat()},
                               {"name": "@date_to",   "value": (d + timedelta(days=1)).isoformat()}]
                    date_label = str(d)
                except ValueError:
                    return f"Formato de data não reconhecido: '{date_filter}'. Use 'hoje', 'ontem', 'ultimos_7_dias', 'ultimos_30_dias' ou 'YYYY-MM-DD'."

        where_clause = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        sql = (
            f"SELECT TOP {n} c.idSimulacao, c.nomeEmpresa, c.scoreOriginacao,"
            f" c.cluster, c.pontuacaoCredito, c.faturamentoMensal"
            f" FROM c {where_clause}"
            f" ORDER BY c.pontuacaoCredito DESC"
        )

        try:
            rows = _query(sql, params or None)
        except Exception as e:
            logger.exception("get_top_leads failed")
            return f"Erro ao consultar leads: {e}"

        if not rows:
            suffix = (f" — {date_label}" if date_label else "") + (f" — cluster: {cluster}" if cluster else "")
            return f"Nenhum lead encontrado{suffix}."

        title = f"Top {n} leads" + (f" — {date_label}" if date_label else "") + " (por score)"
        return _format_table(rows, title)

    # 1b. Most recent leads (by registration date)
    def get_recent_leads(
        self,
        n: Annotated[int, Field(description="Number of leads to return (default: 10, max: 100).")] = 10,
        cluster: Annotated[str | None, Field(description="Filter by cluster: 'alta', 'media', 'baixa', or 'sem_score'. Optional.")] = None,
    ) -> str:
        """Return the N most recently registered leads, ordered by registration date (newest first)."""
        n = min(max(1, n), 100)
        where_parts: list[str] = []
        params: list[dict] = []

        if cluster:
            _CLUSTER_TO_RISCO = {
                "alta": "Risco Muito Baixo",
                "media": "Risco Baixo",
                "baixa": "Risco Medio",
                "sem_score": "Risco Alto",
            }
            risco_val = _CLUSTER_TO_RISCO.get(cluster.lower(), cluster)
            where_parts.append("c.classificacaoRisco = @cluster")
            params.append({"name": "@cluster", "value": risco_val})

        where_clause = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        sql = (
            f"SELECT TOP {n} c.idSimulacao, c.nomeEmpresa, c.scoreOriginacao,"
            f" c.classificacaoRisco, c.pontuacaoCredito, c.faturamentoMensal, c.dataHoraCadastro"
            f" FROM c {where_clause}"
            f" ORDER BY c.dataHoraCadastro DESC"
        )
        try:
            rows = _query(sql, params or None)
        except Exception as e:
            logger.exception("get_recent_leads failed")
            return f"Erro ao consultar leads recentes: {e}"

        if not rows:
            return "Nenhum lead encontrado."

        lines = [f"**{n} leads mais recentes (por data de cadastro)**\n"]
        for r in rows:
            parts = []
            for k in ["nomeEmpresa", "idSimulacao", "cluster", "pontuacaoCredito", "faturamentoMensal", "dataHoraCadastro"]:
                v = r.get(k)
                if v is not None and str(v) not in ("", "None"):
                    if k == "faturamentoMensal":
                        try:
                            v = f"R$ {float(v):,.0f}"
                        except Exception:
                            pass
                    parts.append(f"{k}: {v}")
            lines.append("  • " + " | ".join(parts))
        return "\n".join(lines)
    def search_lead_by_name(
        self,
        name: Annotated[str, Field(description="Partial or full name to search (company or partner).")],
        max_results: Annotated[int, Field(description="Maximum results to return (default: 10).")] = 10,
    ) -> str:
        """Search leads by company name or partner name (case-insensitive partial match)."""
        max_results = min(max_results, 50)
        sql = (
            f"SELECT TOP {max_results}"
            f" c.idSimulacao, c.nomeEmpresa, c.nomeSocio, c.scoreOriginacao, c.cluster, c.pontuacaoCredito"
            f" FROM c"
            f" WHERE CONTAINS(LOWER(c.nomeEmpresa), @q) OR CONTAINS(LOWER(c.nomeSocio), @q)"
        )
        try:
            rows = _query(sql, [{"name": "@q", "value": name.strip().lower()}])
        except Exception as e:
            logger.exception("search_lead_by_name failed")
            return f"Erro ao buscar leads: {e}"

        if not rows:
            return f"Nenhum lead encontrado com o nome '{name}'."
        return _format_table(rows, f"Leads com '{name}'")

    # 3. Lead details by ID
    def get_lead_details(
        self,
        lead_id: Annotated[str, Field(description="Unique lead ID (idSimulacao).")],
    ) -> str:
        """Return all available fields for a specific lead by its ID."""
        # The Cosmos document 'id' field is always stored as str(idSimulacao).
        # Query by c.id (string partitionKey) to handle both numeric and string idSimulacao.
        id_str = str(lead_id).strip()
        try:
            rows = _query(
                "SELECT * FROM c WHERE c.id = @id",
                [{"name": "@id", "value": id_str}],
            )
            # Fallback: idSimulacao stored as number
            if not rows:
                try:
                    id_num = int(id_str)
                    rows = _query(
                        "SELECT * FROM c WHERE c.idSimulacao = @id",
                        [{"name": "@id", "value": id_num}],
                    )
                except ValueError:
                    pass
        except Exception as e:
            logger.exception("get_lead_details failed")
            return f"Erro ao buscar lead: {e}"

        if not rows:
            return f"Lead '{lead_id}' não encontrado."

        lines = [f"**Lead: {lead_id}**"]
        for k, v in sorted(rows[0].items()):
            if not str(k).startswith("_") and v is not None and str(v) not in ("", "None"):
                lines.append(f"  • {k}: {v}")
        return "\n".join(lines)

    # 4. Overall summary
    def get_leads_summary(self) -> str:
        """Return a high-level summary: totals, risk distribution, nicho breakdown, revenue stats."""
        _RISCOS = [
            ("Risco Muito Baixo", "Alta Prioridade"),
            ("Risco Baixo",       "Média Prioridade"),
            ("Risco Medio",       "Baixa Prioridade"),
            ("Risco Alto",        "Sem Score"),
        ]
        _NICHOS = [
            "Grandes Contas - VIP", "Premium - Pre-Aprovado", "Grandes Contas - Analise",
            "Aprovacao Automatica - VIP+", "Clientes Padrao - Bom Risco",
            "Clientes Padrao - Medio Risco", "Credito Rapido - Prazo Curto",
            "Clientes Restritos - Analise Especializada",
        ]
        try:
            total   = _scalar("SELECT VALUE COUNT(1) FROM c") or 0
            avg_rev = _scalar("SELECT VALUE AVG(c.faturamentoMensal) FROM c WHERE IS_NUMBER(c.faturamentoMensal)")
            max_rev = _scalar("SELECT VALUE MAX(c.faturamentoMensal) FROM c WHERE IS_NUMBER(c.faturamentoMensal)")
            risco_counts = {
                risco: _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = '{risco}'") or 0
                for risco, _ in _RISCOS
            }
            nicho_counts = {
                n: _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.nichoCliente = '{n}'") or 0
                for n in _NICHOS
            }
        except Exception as e:
            logger.exception("get_leads_summary failed")
            return f"Erro ao consultar resumo: {e}"

        lines = ["**Resumo da Base de Leads**", f"  • Total de leads: {total:,}"]

        lines.append("\n**Distribuição por Classificação de Risco:**")
        for risco, label in _RISCOS:
            cnt = risco_counts.get(risco, 0)
            pct = cnt / total * 100 if total else 0
            lines.append(f"  • {label} ({risco}): {cnt:,} ({pct:.1f}%)")

        lines.append("\n**Top Nichos:**")
        for nicho, cnt in sorted(nicho_counts.items(), key=lambda x: -x[1]):
            if cnt > 0:
                lines.append(f"  • {nicho}: {cnt:,}")

        if avg_rev is not None:
            lines.append("\n**Faturamento Mensal Declarado:**")
            lines.append(f"  • Média:  R$ {avg_rev:,.2f}")
            if max_rev is not None:
                lines.append(f"  • Máximo: R$ {max_rev:,.2f}")

        return "\n".join(lines)

    # 5. Compare clusters
    def compare_clusters(self) -> str:
        """Compare all risk classifications: count, share, avg revenue, avg requested amount, avg score."""
        _RISCO_MAP = [
            ("Risco Muito Baixo", "Alta Prioridade"),
            ("Risco Baixo",       "Média Prioridade"),
            ("Risco Medio",       "Baixa Prioridade"),
            ("Risco Alto",        "Sem Score"),
        ]
        try:
            total = _scalar("SELECT VALUE COUNT(1) FROM c") or 1
            rows = []
            for risco, label in _RISCO_MAP:
                cnt     = _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = '{risco}'") or 0
                avg_rev = _scalar(f"SELECT VALUE AVG(c.faturamentoMensal) FROM c WHERE c.classificacaoRisco = '{risco}' AND IS_NUMBER(c.faturamentoMensal)")
                avg_req = _scalar(f"SELECT VALUE AVG(c.valorSolicitadoCliente) FROM c WHERE c.classificacaoRisco = '{risco}' AND IS_DEFINED(c.valorSolicitadoCliente)")
                avg_scr = _scalar(f"SELECT VALUE AVG(c.pontuacaoCredito) FROM c WHERE c.classificacaoRisco = '{risco}'")
                rows.append((risco, label, cnt, avg_rev, avg_req, avg_scr))
        except Exception as e:
            logger.exception("compare_clusters failed")
            return f"Erro ao comparar clusters: {e}"

        lines = ["**Comparação por Classificação de Risco**\n"]
        for risco, label, cnt, avg_rev, avg_req, avg_scr in rows:
            pct = cnt / total * 100
            lines.append(f"### {label} — {risco} ({cnt:,} leads — {pct:.1f}%)")
            if avg_rev is not None:
                lines.append(f"  • Faturamento médio:      R$ {avg_rev:,.2f}")
            if avg_req is not None:
                lines.append(f"  • Valor solicitado médio: R$ {avg_req:,.2f}")
            if avg_scr is not None:
                lines.append(f"  • Score crédito médio:    {avg_scr:.1f}")
        return "\n".join(lines)

    # 6. Explain lead score
    def explain_lead_score(
        self,
        lead_id: Annotated[str, Field(description="Unique lead ID (idSimulacao).")],
    ) -> str:
        """Explain why a lead received its score."""
        sql = (
            "SELECT c.idSimulacao, c.pontuacaoCredito, c.classificacaoRisco, c.cluster,"
            " c.scoreOriginacao, c.nichoCliente, c.faturamentoMensal, c.valorSolicitadoCliente,"
            " c.etapa, c.statusSimulacao, c.scoreCliente,"
            " c.motivosStatusPendenciado, c.observacaoStatusPendenciado"
            " FROM c WHERE c.idSimulacao = @id"
        )
        try:
            rows = _query(sql, [{"name": "@id", "value": str(lead_id).strip()}])
        except Exception as e:
            logger.exception("explain_lead_score failed")
            return f"Erro ao buscar lead: {e}"

        if not rows:
            return f"Lead '{lead_id}' não encontrado."

        r = rows[0]
        lines = [
            f"**Explicação do Score — Lead {lead_id}**",
            f"  • Pontuação de crédito: {r.get('pontuacaoCredito', 'N/A')}/100",
            f"  • Classificação risco:  {r.get('classificacaoRisco', 'N/A')}",
            f"  • Cluster:              {r.get('cluster', 'N/A')}",
            f"  • Score originação:     {r.get('scoreOriginacao', 'N/A')}",
            f"  • Nicho:                {r.get('nichoCliente', 'N/A')}",
        ]
        for field, label, is_money in [
            ("faturamentoMensal",      "Faturamento mensal",   True),
            ("valorSolicitadoCliente", "Valor solicitado",     True),
            ("etapa",                  "Etapa",                False),
            ("statusSimulacao",        "Status",               False),
            ("scoreCliente",           "Score cliente",        False),
        ]:
            v = r.get(field)
            if v is not None and str(v) not in ("", "None"):
                val = f"R$ {float(v):,.2f}" if is_money else v
                lines.append(f"  • {label}: {val}")
        for field, label in [("motivosStatusPendenciado", "Motivos pendência"),
                              ("observacaoStatusPendenciado", "Ação pendência")]:
            v = r.get(field)
            if v and str(v) not in ("-", "", "None"):
                lines.append(f"  • {label}: {v}")
        return "\n".join(lines)

    # 7. Key conversion factors
    def get_key_conversion_factors(self) -> str:
        """Analyse which attributes are most associated with high-priority leads (Risco Muito Baixo)."""
        _ALTA_RISCO = "Risco Muito Baixo"
        try:
            total        = _scalar("SELECT VALUE COUNT(1) FROM c") or 1
            total_alta   = _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = '{_ALTA_RISCO}'") or 0
            avg_rev_alta = _scalar(f"SELECT VALUE AVG(c.faturamentoMensal) FROM c WHERE c.classificacaoRisco = '{_ALTA_RISCO}' AND IS_NUMBER(c.faturamentoMensal)")
            avg_rev_all  = _scalar("SELECT VALUE AVG(c.faturamentoMensal) FROM c WHERE IS_NUMBER(c.faturamentoMensal)")
            # Fetch fields for Python-side aggregation (GROUP BY not supported on this Cosmos instance)
            etapa_data = _query(f"SELECT c.etapa FROM c WHERE c.classificacaoRisco = '{_ALTA_RISCO}'")
            nicho_data = _query(f"SELECT c.nichoCliente FROM c WHERE c.classificacaoRisco = '{_ALTA_RISCO}'")
        except Exception as e:
            logger.exception("get_key_conversion_factors failed")
            return f"Erro ao consultar fatores: {e}"

        from collections import Counter
        etapa_counts = Counter(r.get("etapa") for r in etapa_data if r.get("etapa"))
        nicho_counts = Counter(r.get("nichoCliente") for r in nicho_data if r.get("nichoCliente"))

        pct_alta = total_alta / total * 100
        lines = [
            "**Fatores-Chave dos Leads Alta Prioridade (Risco Muito Baixo)**\n",
            f"Total alta prioridade: {total_alta:,} de {total:,} ({pct_alta:.1f}%)",
        ]
        if etapa_counts:
            lines.append("\n**Top etapas (leads alta prioridade):**")
            for etapa, cnt in etapa_counts.most_common(5):
                pct = cnt / total_alta * 100 if total_alta else 0
                lines.append(f"  • {etapa}: {cnt:,} ({pct:.1f}%)")
        if avg_rev_alta is not None and avg_rev_all is not None:
            lines.append("\n**Faturamento médio:**")
            lines.append(f"  • Alta prioridade: R$ {avg_rev_alta:,.2f}")
            lines.append(f"  • Base completa:   R$ {avg_rev_all:,.2f}")
        if nicho_counts:
            lines.append("\n**Top nichos (leads alta prioridade):**")
            for nicho, cnt in nicho_counts.most_common(5):
                lines.append(f"  • {nicho}: {cnt:,}")
        return "\n".join(lines)

    # 8. Temporal analysis
    def get_temporal_analysis(
        self,
        days: Annotated[int, Field(description="Number of past days to analyse (default: 30).")] = 30,
    ) -> str:
        """Return lead volume and risk distribution registered in the last N days."""
        cutoff = _date_cutoff(days)
        params = [{"name": "@cutoff", "value": cutoff}]
        _RISCO_MAP = [
            ("Risco Muito Baixo", "Alta Prioridade"),
            ("Risco Baixo",       "Média Prioridade"),
            ("Risco Medio",       "Baixa Prioridade"),
            ("Risco Alto",        "Sem Score"),
        ]
        try:
            total_recent = _scalar("SELECT VALUE COUNT(1) FROM c WHERE c.dataHoraCadastro >= @cutoff", params) or 0
            risco_counts: dict[str, int] = {}
            if total_recent > 0:
                for risco, label in _RISCO_MAP:
                    cnt = _scalar(
                        f"SELECT VALUE COUNT(1) FROM c WHERE c.dataHoraCadastro >= @cutoff AND c.classificacaoRisco = '{risco}'",
                        params
                    ) or 0
                    risco_counts[label] = cnt
        except Exception as e:
            logger.exception("get_temporal_analysis failed")
            return f"Erro ao consultar análise temporal: {e}"

        lines = [
            f"**Análise Temporal — últimos {days} dias**",
            f"  • Novos leads: {total_recent:,}",
        ]
        if total_recent == 0:
            lines.append("  Nenhum lead encontrado no período.")
        elif risco_counts:
            lines.append("\n**Por classificação de risco:**")
            for label, cnt in sorted(risco_counts.items(), key=lambda x: -x[1]):
                lines.append(f"  • {label}: {cnt:,}")
        return "\n".join(lines)

    # 8b. Leads per day (for a specific month or period)
    def get_leads_by_day(
        self,
        month: Annotated[str | None, Field(
            description="Month in YYYY-MM format (e.g. '2026-03'). Defaults to current month."
        )] = None,
    ) -> str:
        """Return the count of leads registered per day for a given month."""
        if month:
            try:
                ref = datetime.strptime(month, "%Y-%m")
            except ValueError:
                return f"Formato de mês inválido: '{month}'. Use YYYY-MM (ex: '2026-03')."
        else:
            ref = datetime.utcnow().replace(day=1)

        start = ref.strftime("%Y-%m-01T00:00:00")
        # First day of next month
        if ref.month == 12:
            end = f"{ref.year + 1}-01-01T00:00:00"
        else:
            end = f"{ref.year}-{ref.month + 1:02d}-01T00:00:00"

        label = ref.strftime("%B %Y")
        params = [{"name": "@start", "value": start}, {"name": "@end", "value": end}]

        # Cosmos DB does not support GROUP BY on computed expressions (e.g. SUBSTRING).
        # Fetch only the date field and aggregate in Python instead.
        sql = (
            "SELECT c.dataHoraCadastro"
            " FROM c"
            " WHERE c.dataHoraCadastro >= @start AND c.dataHoraCadastro < @end"
        )
        try:
            rows = _query(sql, params)
        except Exception as e:
            logger.exception("get_leads_by_day failed")
            return f"Erro ao consultar leads por dia: {e}"

        if not rows:
            return f"Nenhum lead encontrado em {label}."

        # Aggregate by date prefix (YYYY-MM-DD) in Python
        from collections import Counter
        counts: Counter = Counter()
        for r in rows:
            ts = r.get("dataHoraCadastro", "")
            if ts and len(ts) >= 10:
                counts[ts[:10]] += 1

        total = sum(counts.values())
        days_with_data = len(counts)
        avg = total / days_with_data if days_with_data else 0

        lines = [
            f"**Leads por dia — {label}**",
            f"Total: {total:,} leads | Média: {avg:.0f}/dia",
            "",
        ]
        for day in sorted(counts):
            cnt = counts[day]
            bar = "▓" * min(int(cnt / max(avg, 1) * 10), 30)
            lines.append(f"  {day}  {cnt:>5,}  {bar}")
        return "\n".join(lines)

    # 9. Estimate conversion
    def estimate_conversion(
        self,
        cluster: Annotated[str, Field(description="Prioridade: 'alta' (Risco Muito Baixo), 'media' (Risco Baixo), 'baixa' (Risco Medio), ou 'sem_score' (Risco Alto).")] = "alta",
    ) -> str:
        """Estimate conversions for a priority segment based on efetivado ratio."""
        _CLUSTER_TO_RISCO = {
            "alta":      "Risco Muito Baixo",
            "media":     "Risco Baixo",
            "baixa":     "Risco Medio",
            "sem_score": "Risco Alto",
        }
        c = cluster.lower().strip()
        risco = _CLUSTER_TO_RISCO.get(c, c)
        params = [{"name": "@risco", "value": risco}]
        try:
            total       = _scalar("SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = @risco", params) or 0
            approved    = _scalar("SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = @risco AND c.efetivado = true", params) or 0
            status_data = _query("SELECT c.statusSimulacao FROM c WHERE c.classificacaoRisco = @risco", params)
        except Exception as e:
            logger.exception("estimate_conversion failed")
            return f"Erro ao estimar conversão: {e}"

        if total == 0:
            return f"Nenhum lead encontrado para '{cluster}' (classificação: {risco})."

        from collections import Counter
        status_counts = Counter(r.get("statusSimulacao") for r in status_data if r.get("statusSimulacao"))
        pct = approved / total * 100
        lines = [
            f"**Estimativa de Conversão — {cluster.upper()} ({risco})**",
            f"  • Total de leads:              {total:,}",
            f"  • Aprovados (efetivado=true):  {approved:,} ({pct:.1f}%)",
            f"  • Projeção: a cada 100 ligações → ~{pct:.0f} aprovações",
        ]
        if status_counts:
            lines.append("\n**Distribuição de status:**")
            for status, cnt in status_counts.most_common(5):
                lines.append(f"  • {status}: {cnt:,}")
        return "\n".join(lines)

    # 9b. Compare conversion rates across all clusters
    def compare_conversion_rates(self) -> str:
        """Compare efetivado conversion rate across all 4 risk classifications."""
        _RISCO_MAP = [
            ("Risco Muito Baixo", "alta"),
            ("Risco Baixo",       "media"),
            ("Risco Medio",       "baixa"),
            ("Risco Alto",        "sem_score"),
        ]
        try:
            rows: list[tuple[float, str, str, int, int]] = []
            for risco, label in _RISCO_MAP:
                total    = _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = '{risco}'") or 0
                approved = _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = '{risco}' AND c.efetivado = true") or 0
                pct      = approved / total * 100 if total else 0.0
                rows.append((pct, label, risco, total, approved))
        except Exception as e:
            logger.exception("compare_conversion_rates failed")
            return f"Erro ao comparar taxas de conversão: {e}"

        rows.sort(key=lambda x: -x[0])  # descending by conversion rate

        lines = ["**Comparativo de Taxa de Conversão por Classificação de Risco**\n"]
        lines.append(f"{'Segmento':<12} {'Classificação':<22} {'Total':>8} {'Efetivados':>11} {'Taxa (%)':>10}")
        lines.append("-" * 70)
        for pct, label, risco, total, approved in rows:
            lines.append(f"{label:<12} {risco:<22} {total:>8,} {approved:>11,} {pct:>9.1f}%")

        best = rows[0]
        lines.append(f"\n✅ Melhor conversão: **{best[1].upper()} — {best[2]}** ({best[0]:.1f}%)")
        return "\n".join(lines)

    # 9c. Revenue potential for top N leads
    def get_revenue_potential(
        self,
        top_n: Annotated[int, Field(description="Number of top-scored leads to analyse (default 100).")] = 100,
    ) -> str:
        """Estimate revenue potential for the top-N leads by credit score."""
        n = max(1, min(top_n, 500))
        sql_sum = (
            f"SELECT VALUE SUM(c.valorSolicitadoCliente) FROM c "
            f"WHERE c.classificacaoRisco = 'Risco Muito Baixo' AND IS_DEFINED(c.valorSolicitadoCliente)"
        )
        sql_avg_val = (
            f"SELECT VALUE AVG(c.valorSolicitadoCliente) FROM c "
            f"WHERE c.classificacaoRisco = 'Risco Muito Baixo' AND IS_DEFINED(c.valorSolicitadoCliente)"
        )
        sql_avg_fat = (
            f"SELECT VALUE AVG(c.faturamentoMensal) FROM c "
            f"WHERE c.classificacaoRisco = 'Risco Muito Baixo' AND IS_DEFINED(c.faturamentoMensal)"
        )
        sql_count = "SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = 'Risco Muito Baixo'"
        sql_topn = (
            f"SELECT TOP {n} c.idSimulacao, c.nomeEmpresa, c.pontuacaoCredito, "
            f"c.valorSolicitadoCliente, c.faturamentoMensal "
            f"FROM c ORDER BY c.pontuacaoCredito DESC"
        )
        try:
            alta_count   = _scalar(sql_count) or 0
            sum_val      = _scalar(sql_sum) or 0.0
            avg_val      = _scalar(sql_avg_val) or 0.0
            avg_fat      = _scalar(sql_avg_fat) or 0.0
            top_rows     = _query(sql_topn)
        except Exception as e:
            logger.exception("get_revenue_potential failed")
            return f"Erro ao calcular potencial de receita: {e}"

        # top-n stats
        vals = [r.get("valorSolicitadoCliente") for r in top_rows if r.get("valorSolicitadoCliente")]
        fats = [r.get("faturamentoMensal") for r in top_rows if r.get("faturamentoMensal")]
        topn_sum_val = sum(v for v in vals if v is not None)
        topn_avg_val = topn_sum_val / len(vals) if vals else 0.0
        topn_avg_fat = sum(f for f in fats if f is not None) / len(fats) if fats else avg_fat

        lines = [
            f"**Potencial de Receita — Top {n} Leads por Score**\n",
            f"  • Leads analisados (top {n} por score):   {len(top_rows):,}",
            f"  • Valor médio solicitado (top {n}):       R$ {topn_avg_val:,.2f}",
            f"  • Soma total solicitada (top {n}):        R$ {topn_sum_val:,.2f}",
            f"  • Faturamento mensal médio (top {n}):     R$ {topn_avg_fat:,.2f}",
            f"",
            f"**Cluster Risco Muito Baixo (benchmark geral):**",
            f"  • Total de leads no segmento:              {alta_count:,}",
            f"  • Valor médio solicitado (Risco Muito Baixo): R$ {avg_val:,.2f}",
            f"  • Soma potencial (Risco Muito Baixo):        R$ {sum_val:,.2f}",
            f"",
            f"⚠️  O ROI real requer: taxa de conversão confirmada, ticket médio contratado "
            f"e custo por abordagem. Use estimate_conversion para a estimativa de conversão por cluster.",
        ]
        return "\n".join(lines)

    # 10. PoC summary
    def get_poc_summary(self) -> str:
        """Return a PoC-ready executive summary: key metrics, risk distribution, date range."""
        _RISCO_MAP = [
            ("Risco Muito Baixo", "Alta Prioridade"),
            ("Risco Baixo",       "Média Prioridade"),
            ("Risco Medio",       "Baixa Prioridade"),
            ("Risco Alto",        "Sem Score"),
        ]
        try:
            total    = _scalar("SELECT VALUE COUNT(1) FROM c") or 0
            date_min = _scalar("SELECT VALUE MIN(c.dataHoraCadastro) FROM c WHERE IS_DEFINED(c.dataHoraCadastro)")
            date_max = _scalar("SELECT VALUE MAX(c.dataHoraCadastro) FROM c WHERE IS_DEFINED(c.dataHoraCadastro)")
            risco_counts = {
                risco: _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.classificacaoRisco = '{risco}'") or 0
                for risco, _ in _RISCO_MAP
            }
        except Exception as e:
            logger.exception("get_poc_summary failed")
            return f"Erro ao gerar resumo: {e}"

        lines = ["**PoC Executive Summary — Daycoval Lead Prioritisation**\n", f"Total de leads: {total:,}"]
        if date_min and date_max:
            lines.append(f"Período: {date_min[:10]} → {date_max[:10]}")
        lines.append("\n**Breakdown por Classificação de Risco:**")
        for risco, label in _RISCO_MAP:
            cnt = risco_counts.get(risco, 0)
            pct = cnt / total * 100 if total else 0
            lines.append(f"  • {label:20s} ({risco}): {cnt:5,} ({pct:5.1f}%)")
        return "\n".join(lines)

    # 11. Data anomalies
    def check_data_anomalies(
        self,
        days: Annotated[int, Field(description="Analyse only the last N days. 0 = full dataset.")] = 0,
    ) -> str:
        """Check for data quality issues and volume anomalies."""
        try:
            total_all  = _scalar("SELECT VALUE COUNT(1) FROM c") or 1
            date_min   = _scalar("SELECT VALUE MIN(c.dataHoraCadastro) FROM c WHERE IS_DEFINED(c.dataHoraCadastro)")
            date_max   = _scalar("SELECT VALUE MAX(c.dataHoraCadastro) FROM c WHERE IS_DEFINED(c.dataHoraCadastro)")
            no_score   = _scalar("SELECT VALUE COUNT(1) FROM c WHERE NOT IS_DEFINED(c.pontuacaoCredito)")
            no_empresa = _scalar("SELECT VALUE COUNT(1) FROM c WHERE NOT IS_DEFINED(c.nomeEmpresa)")
            no_cluster = _scalar("SELECT VALUE COUNT(1) FROM c WHERE NOT IS_DEFINED(c.cluster)")
            total_period = None
            if days > 0:
                cutoff = _date_cutoff(days)
                total_period = _scalar("SELECT VALUE COUNT(1) FROM c WHERE c.dataHoraCadastro >= @cutoff", [{"name": "@cutoff", "value": cutoff}]) or 0
        except Exception as e:
            logger.exception("check_data_anomalies failed")
            return f"Erro ao verificar anomalias: {e}"

        lines = ["**Relatório de Qualidade de Dados**\n", f"Total de leads: {total_all:,}"]
        if date_min and date_max:
            lines.append(f"Período: {date_min[:10]} → {date_max[:10]}")
            try:
                from datetime import datetime as _dt
                d_min = _dt.strptime(date_min[:10], "%Y-%m-%d")
                d_max = _dt.strptime(date_max[:10], "%Y-%m-%d")
                range_days = max((d_max - d_min).days, 1)
                lines.append(f"Média diária histórica: {total_all / range_days:.0f} leads/dia")
            except Exception:
                pass
        if days > 0 and total_period is not None:
            today_label = "hoje" if days == 1 else f"últimos {days} dias"
            lines.append(f"\nLeads nos {today_label}: {total_period:,} ({total_period/days:.0f}/dia)")
        lines.append("\n**Nulos em colunas críticas:**")
        for label, cnt in [("pontuacaoCredito", no_score), ("nomeEmpresa", no_empresa), ("cluster", no_cluster)]:
            pct  = (cnt or 0) / total_all * 100
            flag = " ⚠️" if pct > 5 else ""
            lines.append(f"  • {label}: {cnt or 0:,} ({pct:.1f}%){flag}")
        return "\n".join(lines)

    # 12. Model metrics — reads from Cosmos container 'model_metrics'
    def get_model_metrics(self) -> str:
        """Return ML model performance metrics from Cosmos DB (container model_metrics, id='latest')."""
        _SKIP_KEYS = {"id", "_rid", "_self", "_etag", "_attachments", "_ts"}
        try:
            client = get_cosmos_client()
            container = (
                client
                .get_database_client(_COSMOS_DATABASE)
                .get_container_client(settings.COSMOS_DB_STATISTICS_CONTAINER)
            )
            rows = list(container.query_items(
                query="SELECT * FROM c WHERE c.id = 'latest'",
                enable_cross_partition_query=True,
            ))
        except Exception as e:
            logger.exception("get_model_metrics failed")
            return f"Erro ao consultar métricas do modelo: {e}"

        if not rows:
            return (
                "**Métricas do Modelo ML — dados não disponíveis**\n\n"
                "Nenhum documento encontrado no container `model_metrics`.\n"
                "O pipeline do Azure ML ainda não executou ou não salvou as estatísticas."
            )

        m = rows[0]
        run_id   = m.get("run_id", "N/A")
        saved_at = m.get("saved_at", "N/A")
        if saved_at and len(saved_at) > 19:
            saved_at = saved_at[:19].replace("T", " ") + " UTC"

        lines = [
            "**Métricas do Modelo ML — Último Run**\n",
            f"  • Run ID:        {run_id}",
            f"  • Atualizado em: {saved_at}",
        ]

        # Well-known fields — format if present
        _KNOWN = [
            ("total_leads",             "Total leads",            False),
            ("n_clusters",              "Clusters (K)",           False),
            ("algoritmo",               "Algoritmo",              False),
            ("versao_modelo",           "Versão",                 False),
            ("data_treino",             "Data treino",            False),
        ]
        for key, label, _ in _KNOWN:
            v = m.get(key)
            if v is not None:
                lines.append(f"  • {label}: {v}")

        # Clustering quality block
        qual = m.get("qualidade_clustering") or m.get("clustering_quality") or {}
        if qual and isinstance(qual, dict):
            lines.append("\n**Qualidade dos Clusters:**")
            for qk, ql in [
                ("silhouette_score",       "Silhouette Score"),
                ("davies_bouldin_index",   "Davies-Bouldin Index"),
                ("calinski_harabasz_index","Calinski-Harabasz Index"),
            ]:
                v = qual.get(qk)
                if v is not None:
                    lines.append(f"  • {ql}: {v}")

        # Nicho distribution block
        nichos = m.get("distribuicao_nichos") or m.get("nicho_distribution") or {}
        total  = m.get("total_leads", 0) or 1
        if nichos and isinstance(nichos, dict):
            lines.append("\n**Distribuição dos Nichos:**")
            for nicho, count in sorted(nichos.items(), key=lambda x: -x[1]):
                pct = count / total * 100
                lines.append(f"  • {nicho}: {count:,} ({pct:.1f}%)")

        # Any other top-level fields not yet shown
        shown = _SKIP_KEYS | {"run_id", "saved_at", "qualidade_clustering",
                              "clustering_quality", "distribuicao_nichos",
                              "nicho_distribution"} | {k for k, _, _ in _KNOWN}
        extras = {k: v for k, v in m.items() if k not in shown and v is not None}
        if extras:
            lines.append("\n**Demais campos:**")
            for k, v in extras.items():
                if isinstance(v, (dict, list)):
                    lines.append(f"  • {k}: {json.dumps(v, ensure_ascii=False)[:200]}")
                else:
                    lines.append(f"  • {k}: {v}")

        return "\n".join(lines)

    # 13. Approved leads
    def get_approved_leads(
        self,
        days: Annotated[int | None, Field(description="Filtra aprovados dos últimos N dias. None para todos.")] = None,
    ) -> str:
        """Retorna leads efetivados/aprovados (efetivado=true), opcionalmente por período."""
        where  = "WHERE c.efetivado = true"
        params: list[dict] = []
        date_label = ""
        if days:
            cutoff = _date_cutoff(days)
            where += " AND c.dataHoraCadastro >= @cutoff"
            params.append({"name": "@cutoff", "value": cutoff})
            date_label = f" nos últimos {days} dias"

        sql = (
            f"SELECT TOP 20 c.idSimulacao, c.nomeEmpresa, c.nomeSocio,"
            f" c.cluster, c.pontuacaoCredito, c.classificacaoRisco,"
            f" c.faturamentoMensal, c.valorSolicitadoCliente, c.nichoCliente, c.dataHoraCadastro"
            f" FROM c {where} ORDER BY c.pontuacaoCredito DESC"
        )
        try:
            rows  = _query(sql, params or None)
            total = _scalar(f"SELECT VALUE COUNT(1) FROM c {where}", params or None) or 0
        except Exception as e:
            logger.exception("get_approved_leads failed")
            return f"Erro ao consultar aprovados: {e}"

        if not rows:
            return f"Nenhum lead aprovado encontrado{date_label}."

        lines = [f"**Leads Aprovados/Efetivados{date_label}: {total:,} leads**\n"]
        for r in rows:
            lines.append("---")
            for col, label, is_money in [
                ("nomeEmpresa",            "Empresa",          False),
                ("nomeSocio",              "Sócio",            False),
                ("cluster",                "Cluster",          False),
                ("pontuacaoCredito",       "Pontuação",        False),
                ("classificacaoRisco",     "Risco",            False),
                ("faturamentoMensal",      "Faturamento",      True),
                ("valorSolicitadoCliente", "Valor Solicitado", True),
                ("nichoCliente",           "Nicho",            False),
                ("dataHoraCadastro",       "Cadastro",         False),
            ]:
                v = r.get(col)
                if v is not None and str(v) not in ("", "None"):
                    val = f"R$ {float(v):,.2f}" if is_money else v
                    lines.append(f"  • {label}: {val}")
        if total > 20:
            lines.append(f"\n... e mais {total - 20} leads aprovados.")
        return "\n".join(lines)

    # 14. Approved summary
    def get_approved_summary(self) -> str:
        """Resumo estatístico dos leads efetivados."""
        _RISCOS = [
            ("Risco Muito Baixo", "Alta Prioridade"),
            ("Risco Baixo",       "Média Prioridade"),
            ("Risco Medio",       "Baixa Prioridade"),
            ("Risco Alto",        "Sem Score"),
        ]
        _NICHOS = [
            "Grandes Contas - VIP", "Premium - Pre-Aprovado", "Grandes Contas - Analise",
            "Aprovacao Automatica - VIP+", "Clientes Padrao - Bom Risco",
            "Clientes Padrao - Medio Risco", "Credito Rapido - Prazo Curto",
            "Clientes Restritos - Analise Especializada",
        ]
        try:
            total_all   = _scalar("SELECT VALUE COUNT(1) FROM c") or 1
            total_aprov = _scalar("SELECT VALUE COUNT(1) FROM c WHERE c.efetivado = true") or 0
            avg_rev     = _scalar("SELECT VALUE AVG(c.faturamentoMensal) FROM c WHERE c.efetivado = true AND IS_NUMBER(c.faturamentoMensal)")
            sum_rev     = _scalar("SELECT VALUE SUM(c.faturamentoMensal) FROM c WHERE c.efetivado = true AND IS_NUMBER(c.faturamentoMensal)")
            date_min    = _scalar("SELECT VALUE MIN(c.dataHoraCadastro) FROM c WHERE c.efetivado = true")
            date_max    = _scalar("SELECT VALUE MAX(c.dataHoraCadastro) FROM c WHERE c.efetivado = true")
            risco_counts = {
                risco: _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.efetivado = true AND c.classificacaoRisco = '{risco}'") or 0
                for risco, _ in _RISCOS
            }
            nicho_counts = {
                n: _scalar(f"SELECT VALUE COUNT(1) FROM c WHERE c.efetivado = true AND c.nichoCliente = '{n}'") or 0
                for n in _NICHOS
            }
        except Exception as e:
            logger.exception("get_approved_summary failed")
            return f"Erro ao consultar resumo aprovados: {e}"

        if total_aprov == 0:
            return "Nenhum lead aprovado/efetivado encontrado na base de dados."

        lines = [
            "**Resumo de Leads Aprovados/Efetivados**\n",
            f"  • Total aprovados: {total_aprov:,} de {total_all:,} ({total_aprov/total_all*100:.1f}% da base)",
        ]
        lines.append("\n**Por classificação de risco:**")
        for risco, label in _RISCOS:
            cnt = risco_counts.get(risco, 0)
            if cnt > 0:
                lines.append(f"  • {label} ({risco}): {cnt:,} ({cnt/total_aprov*100:.1f}%)")
        if avg_rev is not None:
            lines.append("\n**Faturamento mensal (aprovados):**")
            lines.append(f"  • Média: R$ {avg_rev:,.2f}")
            if sum_rev is not None:
                lines.append(f"  • Total: R$ {sum_rev:,.2f}")
        if date_min and date_max:
            lines.append("\n**Período de aprovações:**")
            lines.append(f"  • Mais antiga:  {date_min[:10]}")
            lines.append(f"  • Mais recente: {date_max[:10]}")
        lines.append("\n**Top nichos (aprovados):**")
        for nicho, cnt in sorted(nicho_counts.items(), key=lambda x: -x[1]):
            if cnt > 0:
                lines.append(f"  • {nicho}: {cnt:,}")
        return "\n".join(lines)

    # 15. Approved by period
    def get_approved_by_period(
        self,
        start_date: Annotated[str, Field(description="Data inicial no formato YYYY-MM-DD.")],
        end_date: Annotated[str | None, Field(description="Data final YYYY-MM-DD. Se omitido, usa hoje.")] = None,
    ) -> str:
        """Retorna leads efetivados registrados em um período específico."""
        end    = end_date or datetime.utcnow().strftime("%Y-%m-%d")
        params = [{"name": "@start", "value": start_date}, {"name": "@end", "value": end + "T23:59:59"}]
        sql = (
            "SELECT TOP 50 c.idSimulacao, c.nomeEmpresa, c.nomeSocio,"
            " c.cluster, c.pontuacaoCredito, c.faturamentoMensal, c.dataHoraCadastro"
            " FROM c"
            " WHERE c.efetivado = true AND c.dataHoraCadastro >= @start AND c.dataHoraCadastro <= @end"
            " ORDER BY c.dataHoraCadastro DESC"
        )
        total_sql = (
            "SELECT VALUE COUNT(1) FROM c"
            " WHERE c.efetivado = true AND c.dataHoraCadastro >= @start AND c.dataHoraCadastro <= @end"
        )
        try:
            rows  = _query(sql, params)
            total = _scalar(total_sql, params) or 0
        except Exception as e:
            logger.exception("get_approved_by_period failed")
            return f"Erro ao consultar aprovados por período: {e}"

        if not rows:
            return f"Nenhum lead aprovado entre {start_date} e {end}."

        lines = [f"**Leads Aprovados de {start_date} a {end}: {total:,} leads**\n"]
        for r in rows:
            lines.append("---")
            for col, label, is_money in [
                ("nomeEmpresa",       "Empresa",     False),
                ("nomeSocio",         "Sócio",       False),
                ("cluster",           "Cluster",     False),
                ("pontuacaoCredito",  "Pontuação",   False),
                ("faturamentoMensal", "Faturamento", True),
                ("dataHoraCadastro",  "Cadastro",    False),
            ]:
                v = r.get(col)
                if v is not None and str(v) not in ("", "None"):
                    val = f"R$ {float(v):,.2f}" if is_money else v
                    lines.append(f"  • {label}: {val}")
        if total > 50:
            lines.append(f"\n... e mais {total - 50} leads aprovados no período.")
        return "\n".join(lines)

    # 16. Safe custom query (fallback)
    def run_safe_query(
        self,
        sql: Annotated[str, Field(
            description=(
                "A read-only Cosmos DB SQL query against the 'leads' container (alias 'c'). "
                "Must start with SELECT. Must NOT contain UPDATE, DELETE, INSERT, UPSERT, DROP, "
                "CREATE, ALTER, REPLACE, EXECUTE, or SP_ calls. "
                "Always use TOP to limit results (max 200). "
                "Example: SELECT TOP 10 c.nomeEmpresa, c.pontuacaoCredito FROM c WHERE c.classificacaoRisco = 'Risco Muito Baixo' ORDER BY c.pontuacaoCredito DESC"
            )
        )],
        description: Annotated[str, Field(
            description="One-line description of what this query answers, shown to the user."
        )] = "",
    ) -> str:
        """Execute a safe, read-only SQL query against the Cosmos DB leads container and return the results."""
        import re

        # Safety validation
        sql_clean = sql.strip()

        # Must be a SELECT
        if not re.match(r'^\s*SELECT\b', sql_clean, re.IGNORECASE):
            return "❌ Query rejeitada: apenas queries SELECT são permitidas."

        # Block any write or schema operations
        _BLOCKED = re.compile(
            r'\b(UPDATE|DELETE|INSERT|UPSERT|DROP|CREATE|ALTER|REPLACE|EXECUTE|EXEC|SP_|XP_|TRUNCATE|MERGE)\b',
            re.IGNORECASE,
        )
        match = _BLOCKED.search(sql_clean)
        if match:
            return f"❌ Query rejeitada: palavra-chave proibida detectada: '{match.group()}'. Apenas SELECT é permitido."

        # Must reference container alias c
        if not re.search(r'\bFROM\s+c\b', sql_clean, re.IGNORECASE):
            return "❌ Query rejeitada: deve usar FROM c (container 'leads')."

        # SELECT VALUE queries are scalar aggregates (e.g. SELECT VALUE COUNT(1) FROM c).
        # TOP is invalid in that syntax — skip injection entirely.
        _is_value_query = bool(re.match(r'^\s*SELECT\s+VALUE\b', sql_clean, re.IGNORECASE))

        # Enforce TOP limit — inject TOP 200 if not present (skip for VALUE queries)
        _MAX_TOP = 200
        if not _is_value_query:
            top_match = re.search(r'\bTOP\s+(\d+)\b', sql_clean, re.IGNORECASE)
            if top_match:
                requested = int(top_match.group(1))
                if requested > _MAX_TOP:
                    sql_clean = re.sub(
                        r'\bTOP\s+\d+\b',
                        f'TOP {_MAX_TOP}',
                        sql_clean,
                        count=1,
                        flags=re.IGNORECASE,
                    )
                    logger.info("run_safe_query: capped TOP %d → %d", requested, _MAX_TOP)
            else:
                # Inject TOP after SELECT
                sql_clean = re.sub(
                    r'^(\s*SELECT\b)',
                    f'\\1 TOP {_MAX_TOP}',
                    sql_clean,
                    count=1,
                    flags=re.IGNORECASE,
                )

        logger.info("run_safe_query executing: %s", sql_clean)

        # Execute
        try:
            rows = _query(sql_clean)
        except Exception as e:
            logger.exception("run_safe_query failed")
            return f"❌ Erro ao executar query: {e}\n\nQuery executada:\n{sql_clean}"

        if not rows:
            msg = f"Nenhum resultado encontrado."
            if description:
                msg = f"**{description}**\n{msg}"
            return msg

        # Format output
        title = description or f"Resultado da query ({len(rows)} linha(s))"
        lines = [f"**{title}**\n"]

        # SELECT VALUE queries return raw scalars (int/float/str), not dicts
        if not isinstance(rows[0], dict):
            if len(rows) == 1:
                v = rows[0]
                if isinstance(v, float):
                    lines.append(f"  • Resultado: {v:,.2f}")
                elif isinstance(v, int):
                    lines.append(f"  • Resultado: {v:,}")
                else:
                    lines.append(f"  • Resultado: {v}")
            else:
                for i, v in enumerate(rows):
                    lines.append(f"  • [{i+1}] {v:,}" if isinstance(v, (int, float)) else f"  • [{i+1}] {v}")
            lines.append(f"\n_Query executada: `{sql_clean}`_")
            return "\n".join(lines)

        # Get columns from first row (excluding Cosmos internals)
        cols = [k for k in rows[0].keys() if not k.startswith("_")]

        if len(rows) == 1 and len(cols) <= 4:
            # Single scalar/aggregation result — show inline
            for k, v in rows[0].items():
                if not k.startswith("_"):
                    if isinstance(v, float):
                        lines.append(f"  • {k}: {v:,.2f}")
                    elif isinstance(v, int):
                        lines.append(f"  • {k}: {v:,}")
                    else:
                        lines.append(f"  • {k}: {v}")
        else:
            # Multi-row result
            for r in rows:
                parts = []
                for k in cols:
                    v = r.get(k)
                    if v is None or str(v) in ("", "None"):
                        continue
                    if isinstance(v, float):
                        parts.append(f"{k}: {v:,.2f}")
                    elif isinstance(v, int):
                        parts.append(f"{k}: {v:,}")
                    else:
                        parts.append(f"{k}: {v}")
                lines.append("  • " + " | ".join(parts))

        lines.append(f"\n_Query executada: `{sql_clean}`_")
        return "\n".join(lines)

    # Top companies by number of requests (GROUP BY workaround)
    def get_top_companies_by_requests(
        self,
        n: Annotated[int, Field(description="Number of top companies to return (default: 10, max: 50).")] = 10,
    ) -> str:
        """Return the top N companies with the most loan simulation requests, ordered by count descending.
        Cosmos DB does not support GROUP BY + ORDER BY together, so aggregation is done in Python.
        """
        from collections import Counter

        n = min(max(1, n), 50)
        sql = "SELECT c.nomeEmpresa FROM c WHERE IS_STRING(c.nomeEmpresa)"
        try:
            rows = _query(sql)
        except Exception as e:
            logger.exception("get_top_companies_by_requests failed")
            return f"Erro ao consultar empresas: {e}"

        if not rows:
            return "Nenhum lead encontrado."

        counter = Counter(
            r.get("nomeEmpresa", "").strip()
            for r in rows
            if r.get("nomeEmpresa")
        )
        top = counter.most_common(n)

        if not top:
            return "Nenhuma empresa encontrada."

        lines = [f"**Top {n} empresas com mais solicitações de empréstimo**\n"]
        for i, (empresa, count) in enumerate(top, 1):
            plural = "ões" if count != 1 else "ão"
            lines.append(f"  {i}. **{empresa}**: {count} solicitaç{plural}")
        return "\n".join(lines)


def _format_table(rows: list[dict], title: str) -> str:
    if not rows:
        return f"{title}\n  Nenhum lead encontrado."
    lines = [f"**{title}** ({len(rows)} leads)\n"]
    for r in rows:
        parts = []
        for k in ["nomeEmpresa", "nomeSocio", "idSimulacao", "cluster",
                  "scoreOriginacao", "pontuacaoCredito", "faturamentoMensal"]:
            v = r.get(k)
            if v is not None and str(v) not in ("", "None"):
                if k == "faturamentoMensal":
                    try:
                        v = f"R$ {float(v):,.0f}"
                    except Exception:
                        pass
                parts.append(f"{k}: {v}")
        lines.append("  • " + " | ".join(parts))
    return "\n".join(lines)

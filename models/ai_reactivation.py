"""Automated daily CRM lead generation for inactive customers."""

from __future__ import annotations

import json
import logging
from datetime import timedelta

from markupsafe import escape

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None


class SomazaAIReactivationConfig(models.Model):
    _name = "somaza.ai.reactivation.config"
    _description = "Configuração de Reativação Diária de Clientes"
    _order = "company_id, id"

    name = fields.Char(string="Nome da Regra", default="Reativação Diária de Clientes", required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", string="Empresa", default=lambda self: self.env.company, required=True)
    min_days_inactive = fields.Integer(string="Dias mínimos sem comprar", default=180, required=True)
    max_days_inactive = fields.Integer(string="Dias máximos sem comprar", default=730, required=True)
    min_total_spent = fields.Float(string="Total histórico mínimo (R$)", default=5000.0, required=True)
    exclude_delinquent = fields.Boolean(string="Ignorar inadimplentes", default=True)
    dedup_days = fields.Integer(string="Janela anti-duplicidade (dias)", default=90, required=True)
    max_leads_per_run = fields.Integer(string="Máximo de leads por execução", default=20, required=True)
    reasoning_effort = fields.Selection(
        [("low", "Rápido (Low)"), ("medium", "Equilibrado (Medium)"), ("high", "Profundo (High)")],
        string="Nível de Raciocínio IA",
        default="low",
        required=True,
    )
    fallback_user_id = fields.Many2one("res.users", string="Vendedor Padrão (se sem vendedor ativo)")
    tag_id = fields.Many2one("crm.tag", string="Marcador CRM")
    last_run_at = fields.Datetime(string="Última execução", readonly=True)
    last_run_summary = fields.Text(string="Resumo da última execução", readonly=True)

    @api.constrains("min_days_inactive", "max_days_inactive", "dedup_days", "max_leads_per_run")
    def _check_intervals(self):
        for rec in self:
            if rec.min_days_inactive < 1 or rec.max_days_inactive < 1 or rec.dedup_days < 1:
                raise ValidationError("Os campos de dias devem ser maiores que zero.")
            if rec.min_days_inactive > rec.max_days_inactive:
                raise ValidationError("Dias mínimos sem comprar não pode ser maior que dias máximos.")
            if not (1 <= rec.max_leads_per_run <= 100):
                raise ValidationError("O máximo de leads por execução deve ficar entre 1 e 100.")

    # ── Candidate Selection ────────────────────────────────────────────────

    def _find_candidates(self) -> list[dict]:
        self.ensure_one()
        cid = self.company_id.id
        chat_helper = self.env["somaza.ai.chat"]
        today_d = chat_helper._today()
        tz = chat_helper._user_tz()

        min_d = max(1, min(self.min_days_inactive, 3650))
        max_d = max(min_d, min(self.max_days_inactive, 3650))
        dedup_d = max(1, min(self.dedup_days, 3650))
        lim = max(1, min(self.max_leads_per_run, 100))

        cut_recent = (today_d - timedelta(days=min_d)).isoformat()
        cut_oldest = (today_d - timedelta(days=max_d)).isoformat()
        dedup_cut = (today_d - timedelta(days=dedup_d)).isoformat()

        extra_where = []
        extra_params: list = []
        if self.exclude_delinquent:
            extra_where.append(
                "NOT EXISTS (SELECT 1 FROM account_move am "
                "WHERE am.partner_id = p.id AND am.company_id = %s "
                "AND am.move_type = 'out_invoice' AND am.state = 'posted' "
                "AND am.payment_state IN ('not_paid', 'partial') "
                "AND am.invoice_date_due < %s::date)"
            )
            extra_params.extend([cid, today_d.isoformat()])

        extra_sql = ("AND " + " AND ".join(extra_where)) if extra_where else ""
        sql = f"""
            WITH s AS (
                SELECT so.partner_id,
                       MAX((so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s)::date) AS ultima_compra,
                       COUNT(so.id) AS qtd_pedidos,
                       ROUND(SUM(so.amount_total)::numeric, 2) AS total_gasto
                FROM sale_order so
                WHERE so.company_id = %s AND so.state = 'sale'
                GROUP BY so.partner_id
            )
            SELECT p.id AS partner_id, p.name AS partner_name, p.phone, p.mobile, p.email, p.city,
                   p.user_id AS raw_user_id,
                   (u.active = TRUE AND COALESCE(u.share, FALSE) = FALSE
                    AND EXISTS (
                        SELECT 1 FROM res_company_users_rel r
                        WHERE r.user_id = u.id AND r.cid = %s
                    )) AS user_valid,
                   s.ultima_compra, s.qtd_pedidos, s.total_gasto
            FROM s
            JOIN res_partner p ON p.id = s.partner_id
            LEFT JOIN res_users u ON u.id = p.user_id
            WHERE p.active = TRUE
              AND COALESCE(p.ref, '') != '1'
              AND (COALESCE(p.phone, '') != '' OR COALESCE(p.mobile, '') != '' OR COALESCE(p.email, '') != '')
              AND s.ultima_compra < %s::date
              AND s.ultima_compra >= %s::date
              AND s.total_gasto >= %s
              AND NOT EXISTS (
                  SELECT 1 FROM crm_lead cl
                  LEFT JOIN crm_stage st ON st.id = cl.stage_id
                  WHERE cl.partner_id = p.id
                    AND cl.company_id = %s
                    AND (
                        (cl.active = TRUE AND cl.probability < 100 AND COALESCE(st.is_won, FALSE) = FALSE)
                        OR (cl.create_date >= %s::date AND (cl.name ILIKE '[Reativação]%%' OR cl.description ILIKE '%%Resumo do Histórico%%'))
                    )
              )
              {extra_sql}
            ORDER BY s.total_gasto DESC
            LIMIT %s
        """
        params = [tz, cid, cid, cut_recent, cut_oldest, self.min_total_spent, cid, dedup_cut] + extra_params + [lim]
        self.env.cr.execute(sql, tuple(params))
        cols = [d[0] for d in self.env.cr.description]
        rows = [dict(zip(cols, r)) for r in self.env.cr.fetchall()]
        if not rows:
            return []

        pids = [r["partner_id"] for r in rows]
        pt_name = chat_helper._pt_name_sql("pt")
        self.env.cr.execute(
            f"""
            SELECT t.pid, lat.produto, lat.data_compra
            FROM UNNEST(%s::int[]) AS t(pid)
            CROSS JOIN LATERAL (
                SELECT {pt_name} AS produto,
                       (so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s)::date AS data_compra
                FROM sale_order so
                JOIN sale_order_line sol ON sol.order_id = so.id
                JOIN product_product pp ON pp.id = sol.product_id
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                WHERE so.company_id = %s AND so.state = 'sale' AND so.partner_id = t.pid
                ORDER BY so.date_order DESC, sol.price_subtotal DESC
                LIMIT 3
            ) lat
            """,
            (pids, tz, cid),
        )
        by_p: dict[int, list[str]] = {}
        for pid, prod, dt in self.env.cr.fetchall():
            by_p.setdefault(pid, []).append(f"{prod} ({dt})")
        for r in rows:
            r["ultimos_produtos"] = by_p.get(r["partner_id"], [])
        return rows

    # ── AI Batch Pitch Generation ──────────────────────────────────────────

    def _generate_ai_pitches(self, candidates: list[dict]) -> dict[int, dict]:
        if not OpenAI or not candidates:
            return {}
        conn = self.env["ai.connection"].sudo().search([("active", "=", True)], limit=1)
        if not conn or not conn.openai_api_key:
            return {}

        payload = [
            {
                "partner_id": c["partner_id"],
                "nome": c["partner_name"],
                "cidade": c.get("city") or "",
                "ultima_compra": str(c["ultima_compra"]),
                "qtd_pedidos": int(c["qtd_pedidos"]),
                "total_gasto": float(c["total_gasto"]),
                "ultimos_produtos": c["ultimos_produtos"],
            }
            for c in candidates
        ]
        client_kwargs = {"api_key": conn.openai_api_key, "timeout": 45.0, "max_retries": 1}
        if conn.url:
            client_kwargs["base_url"] = conn.url.strip()

        prompt = (
            "Você é o estrategista comercial da Somaza Móveis. Para cada cliente inativo abaixo, "
            "gere um objeto JSON onde a chave é o partner_id (string) e o valor tem: "
            "'gancho' (motivo curto de 1 frase para o vendedor) e 'abordagem' (mensagem curta e cordial "
            "para WhatsApp em português do Brasil citando o estilo/categoria dos últimos produtos comprados). "
            "Retorne APENAS JSON válido no formato {\"123\": {\"gancho\": \"...\", \"abordagem\": \"...\"}}.\n\n"
            f"Clientes:\n{json.dumps(payload, ensure_ascii=False)}"
        )
        try:
            client = OpenAI(**client_kwargs)
            resp = self.env["somaza.ai.chat"]._create_completion(
                client,
                conn.model or "gpt-4o-mini",
                [{"role": "user", "content": prompt}],
                0.3,
                reasoning_effort=self.reasoning_effort or "low",
            )
            raw = (resp.choices[0].message.content or "").strip() if resp.choices else ""
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return {int(k): v for k, v in parsed.items() if str(k).isdigit() and isinstance(v, dict)}
        except Exception:
            _logger.exception("Falha ao gerar abordagens de reativação via IA (regra %s)", self.id)
        return {}

    @staticmethod
    def _build_lead_description(c: dict, pitch: dict | None) -> str:
        prods_html = "".join(f"<li>{escape(p)}</li>" for p in c["ultimos_produtos"]) or "<li>Sem itens detalhados</li>"
        gancho = escape((pitch or {}).get("gancho") or "Cliente recorrente sem compras recentes — oportunidade de reativação.")
        abordagem = escape(
            (pitch or {}).get("abordagem")
            or f"Olá {c['partner_name']}! Tudo bem? Faz um tempo desde a sua última visita aqui na Somaza Móveis e chegaram novidades que combinam com o que você já levou."
        )
        total_br = f"{float(c['total_gasto']):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return (
            f"<p><strong>Resumo do Histórico ({escape(str(c['ultima_compra']))})</strong></p>"
            f"<ul>"
            f"<li><strong>Total histórico:</strong> R$ {total_br} ({int(c['qtd_pedidos'])} pedidos)</li>"
            f"<li><strong>Últimos itens:</strong><ul>{prods_html}</ul></li>"
            f"</ul>"
            f"<p><strong>Gancho comercial:</strong> {gancho}</p>"
            f"<p><strong>Sugestão de WhatsApp:</strong><br/><em>{abordagem}</em></p>"
        )

    # ── Execution & Cron ───────────────────────────────────────────────────

    def _run_reactivation(self) -> int:
        self.ensure_one()
        candidates = self._find_candidates()
        if not candidates:
            self.write({
                "last_run_at": fields.Datetime.now(),
                "last_run_summary": "0 oportunidades criadas (nenhum cliente elegível encontrado).",
            })
            return 0

        pitches = self._generate_ai_pitches(candidates)
        lead_vals = []
        fallback_uid = (
            self.fallback_user_id.id
            if self.fallback_user_id
            and self.fallback_user_id.active
            and not self.fallback_user_id.share
            and self.company_id in self.fallback_user_id.company_ids
            else False
        )
        tag_cmd = [(4, self.tag_id.id)] if self.tag_id else []

        for c in candidates:
            uid = c["raw_user_id"] if c.get("raw_user_id") and c.get("user_valid") else fallback_uid
            avg_ticket = round(float(c["total_gasto"]) / max(int(c["qtd_pedidos"]), 1), 2)
            vals = {
                "name": f"[Reativação] {c['partner_name'][:80]}",
                "type": "opportunity",
                "company_id": self.company_id.id,
                "partner_id": c["partner_id"],
                "user_id": uid,
                "expected_revenue": avg_ticket,
                "description": self._build_lead_description(c, pitches.get(c["partner_id"])),
            }
            if tag_cmd:
                vals["tag_ids"] = tag_cmd
            lead_vals.append(vals)

        leads = self.env["crm.lead"].with_company(self.company_id.id).create(lead_vals)
        ai_note = "com abordagem IA" if pitches else "com resumo padrão (sem IA)"
        self.write({
            "last_run_at": fields.Datetime.now(),
            "last_run_summary": f"{len(leads)} oportunidade(s) criada(s) {ai_note}.",
        })
        return len(leads)

    def action_run_now(self):
        if not (
            self.env.user.has_group("sales_team.group_sale_manager")
            or self.env.user.has_group("base.group_system")
        ):
            raise UserError("Apenas gerentes de vendas ou administradores podem executar a reativação.")
        total = sum(rec._run_reactivation() for rec in self)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": "Reativação CRM",
                "message": f"{total} oportunidade(s) criada(s) no CRM.",
                "type": "success" if total else "info",
            },
        }

    def _cron_run_all(self):
        for cfg in self.search([("active", "=", True)]):
            try:
                with self.env.cr.savepoint():
                    cfg._run_reactivation()
                if not self.env.registry.in_test_mode():
                    self.env.cr.commit()
            except Exception:
                _logger.exception("Erro na reativação automática (regra %s)", cfg.id)

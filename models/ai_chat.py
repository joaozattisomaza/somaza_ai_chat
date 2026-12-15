import json
import logging
from datetime import date, timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_sales",
            "description": "Consulta vendas (sale.order confirmadas) na empresa atual, retornando totais e principais pedidos.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date_from": {"type": "string", "description": "Data inicial YYYY-MM-DD"},
                    "date_to": {"type": "string", "description": "Data final YYYY-MM-DD"},
                    "partner_name": {"type": "string", "description": "Parte do nome do cliente"},
                    "salesperson_name": {"type": "string", "description": "Parte do nome do vendedor"},
                    "limit": {"type": "integer", "description": "Limite de pedidos detalhados (padrao 15, max 30)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_products_stock",
            "description": "Busca produtos por nome, referencia ou codigo de barras e mostra estoque atual, preco de venda e custo na empresa atual.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Nome, referencia interna ou codigo de barras"},
                    "only_in_stock": {"type": "boolean", "description": "Se true, retorna apenas produtos com estoque > 0"},
                    "limit": {"type": "integer", "description": "Quantidade maxima (padrao 20, max 50)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_customers",
            "description": "Busca clientes/fornecedores por nome, CPF/CNPJ ou cidade, mostrando telefone, email e vendedor.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Nome, CPF/CNPJ ou cidade"},
                    "limit": {"type": "integer", "description": "Padrao 15, max 30"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_receivables_payables",
            "description": "Consulta contas a receber (out_invoice) ou contas a pagar (in_invoice) em aberto na empresa atual.",
            "parameters": {
                "type": "object",
                "properties": {
                    "move_type": {"type": "string", "enum": ["out_invoice", "in_invoice"]},
                    "overdue_only": {"type": "boolean", "description": "Se true, filtra apenas vencidos"},
                    "partner_name": {"type": "string", "description": "Parte do nome do cliente/fornecedor"},
                    "limit": {"type": "integer", "description": "Padrao 20, max 40"},
                },
                "required": ["move_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_inactive_customers",
            "description": "Lista clientes que nao compram ha pelo menos X dias na empresa atual, ordenados por valor total historico.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days_without_buy": {"type": "integer", "description": "Dias sem comprar (ex: 180 ou 365)"},
                    "min_spent": {"type": "number", "description": "Valor minimo historico em R$ (ex: 5000)"},
                    "limit": {"type": "integer", "description": "Padrao 20, max 50"},
                },
                "required": ["days_without_buy"],
            },
        },
    },
]


class SomazaAIChat(models.Model):
    _name = "somaza.ai.chat"
    _description = "Conversa com Assistente IA"
    _order = "write_date desc, id desc"

    name = fields.Char(string="Assunto", default="Nova Consulta", required=True)
    user_id = fields.Many2one("res.users", string="Usuário", default=lambda self: self.env.user, required=True)
    company_id = fields.Many2one("res.company", string="Empresa", default=lambda self: self.env.company, required=True)
    connection_id = fields.Many2one(
        "ai.connection",
        string="Conexão IA",
        default=lambda self: self.env["ai.connection"].search([("active", "=", True)], limit=1),
        required=True,
    )
    question = fields.Text(string="Sua pergunta")
    message_ids = fields.One2many("somaza.ai.chat.message", "chat_id", string="Mensagens")

    def _can_see_costs_and_payables(self) -> bool:
        u = self.env.user
        return (
            u.has_group("account.group_account_readonly")
            or u.has_group("purchase.group_purchase_user")
            or u.has_group("base.group_system")
        )

    def _exec_tool(self, name: str, args: dict) -> str:
        if self.company_id not in self.env.user.company_ids:
            raise UserError("Você não tem permissão para consultar dados desta empresa.")
        cid = self.company_id.id
        if name == "search_sales":
            domain = [("company_id", "=", cid), ("state", "=", "sale")]
            if args.get("date_from"):
                domain.append(("date_order", ">=", f"{args['date_from']} 00:00:00"))
            if args.get("date_to"):
                domain.append(("date_order", "<=", f"{args['date_to']} 23:59:59"))
            if args.get("partner_name"):
                domain.append(("partner_id.name", "ilike", args["partner_name"]))
            if args.get("salesperson_name"):
                domain.append(("user_id.name", "ilike", args["salesperson_name"]))
            so = self.env["sale.order"].with_company(cid)
            agg = so.read_group(domain, ["amount_total:sum"], [])
            lim = min(int(args.get("limit") or 15), 30)
            rows = so.search_read(
                domain,
                ["name", "date_order", "partner_id", "user_id", "amount_total"],
                limit=lim,
                order="date_order desc",
            )
            return json.dumps({"summary": agg, "orders": rows}, default=str, ensure_ascii=False)

        if name == "search_products_stock":
            q = (args.get("query") or "").strip()
            if len(q) < 2:
                return json.dumps({"error": "Informe ao menos 2 caracteres para buscar produtos."})
            domain = ["|", "|", ("name", "ilike", q), ("default_code", "ilike", q), ("barcode", "ilike", q)]
            if args.get("only_in_stock"):
                domain = ["&", ("qty_available", ">", 0)] + domain
            lim = min(int(args.get("limit") or 20), 50)
            flds = ["default_code", "name", "barcode", "qty_available", "virtual_available", "list_price"]
            if self._can_see_costs_and_payables():
                flds.append("standard_price")
            rows = self.env["product.product"].with_company(cid).search_read(domain, flds, limit=lim)
            return json.dumps(rows, default=str, ensure_ascii=False)

        if name == "search_customers":
            q = (args.get("query") or "").strip()
            domain = ["|", "|", ("name", "ilike", q), ("vat", "ilike", q), ("city", "ilike", q)]
            lim = min(int(args.get("limit") or 15), 30)
            rows = self.env["res.partner"].with_company(cid).search_read(
                domain,
                ["name", "vat", "phone", "mobile", "email", "city", "state_id", "user_id", "credit"],
                limit=lim,
            )
            return json.dumps(rows, default=str, ensure_ascii=False)

        if name == "get_receivables_payables":
            if args["move_type"] == "in_invoice" and not self._can_see_costs_and_payables():
                return json.dumps({"error": "Sem permissão para consultar contas a pagar."})
            domain = [
                ("company_id", "=", cid),
                ("move_type", "=", args["move_type"]),
                ("state", "=", "posted"),
                ("payment_state", "in", ["not_paid", "partial"]),
            ]
            if args.get("overdue_only"):
                domain.append(("invoice_date_due", "<", date.today().isoformat()))
            if args.get("partner_name"):
                domain.append(("partner_id.name", "ilike", args["partner_name"]))
            am = self.env["account.move"].with_company(cid)
            agg = am.read_group(domain, ["amount_residual:sum"], [])
            lim = min(int(args.get("limit") or 20), 40)
            rows = am.search_read(
                domain,
                ["name", "ref", "partner_id", "invoice_date_due", "amount_residual"],
                limit=lim,
                order="invoice_date_due asc",
            )
            return json.dumps({"summary": agg, "items": rows}, default=str, ensure_ascii=False)

        if name == "get_inactive_customers":
            self.env["sale.order"].check_access_rights("read")
            self.env["res.partner"].check_access_rights("read")
            days = max(1, int(args.get("days_without_buy") or 180))
            cutoff = (date.today() - timedelta(days=days)).isoformat()
            min_spent = float(args.get("min_spent") or 0.0)
            lim = min(int(args.get("limit") or 20), 50)
            self.env.cr.execute(
                """
                SELECT p.id, p.name, p.phone, p.mobile, COALESCE(up.name, u.login) AS vendedor,
                       MAX(so.date_order)::date AS ultima_compra,
                       COUNT(so.id) AS qtd_pedidos,
                       ROUND(SUM(so.amount_total)::numeric, 2) AS total_gasto
                FROM sale_order so
                JOIN res_partner p ON p.id = so.partner_id
                LEFT JOIN res_users u ON u.id = p.user_id
                LEFT JOIN res_partner up ON up.id = u.partner_id
                WHERE so.company_id = %s
                  AND so.state = 'sale'
                  AND COALESCE(p.ref, '') != '1'
                GROUP BY p.id, p.name, p.phone, p.mobile, up.name, u.login
                HAVING MAX(so.date_order)::date < %s
                   AND SUM(so.amount_total) >= %s
                ORDER BY total_gasto DESC
                LIMIT %s
                """,
                (cid, cutoff, min_spent, lim),
            )
            cols = [d[0] for d in self.env.cr.description]
            rows = [dict(zip(cols, r)) for r in self.env.cr.fetchall()]
            return json.dumps(rows, default=str, ensure_ascii=False)

        return json.dumps({"error": f"Tool desconhecida: {name}"})

    def action_ask(self):
        self.ensure_one()
        if not OpenAI:
            raise UserError("Biblioteca Python 'openai' não instalada no servidor.")
        question = (self.question or "").strip()
        if not question:
            raise UserError("Digite uma pergunta antes de enviar.")
        conn = self.connection_id
        if not conn or not conn.openai_api_key:
            raise UserError("Configure a API Key na AI Connection antes de usar.")

        if self.name == "Nova Consulta":
            self.name = question[:60]

        self.env["somaza.ai.chat.message"].create({
            "chat_id": self.id,
            "role": "user",
            "content": question,
        })
        self.question = False

        client_kwargs = {"api_key": conn.openai_api_key}
        if conn.url:
            client_kwargs["base_url"] = conn.url.strip()
        client = OpenAI(**client_kwargs)

        sys_prompt = (
            f"Você é o Assistente IA interno da Somaza Móveis no Odoo 18. "
            f"Empresa selecionada: {self.company_id.name} (ID {self.company_id.id}). "
            f"Data atual: {date.today().isoformat()}. "
            "Responda sempre em português do Brasil, de forma objetiva e com valores formatados em R$. "
            "Use as ferramentas disponíveis para consultar dados reais antes de responder."
        )
        messages = [{"role": "system", "content": sys_prompt}]
        for m in self.message_ids.sorted("id")[-10:]:
            messages.append({"role": m.role, "content": m.content})

        answer = ""
        for _ in range(5):
            try:
                resp = client.chat.completions.create(
                    model=conn.model or "gpt-4o-mini",
                    messages=messages,
                    tools=TOOLS,
                    temperature=conn.temperature if conn.temperature is not None else 0.2,
                )
            except Exception as exc:
                detail = getattr(exc, "body", None) or getattr(getattr(exc, "response", None), "text", "") or str(exc)
                raise UserError(f"Erro na API de IA ({conn.model}): {detail}") from exc
            msg = resp.choices[0].message
            if not msg.tool_calls:
                answer = msg.content or ""
                break
            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ],
            })
            for tc in msg.tool_calls:
                args = json.loads(tc.function.arguments or "{}")
                try:
                    result = self._exec_tool(tc.function.name, args)
                except Exception as exc:
                    _logger.exception("Erro na tool %s", tc.function.name)
                    result = json.dumps({"error": str(exc)})
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })

        if not answer:
            answer = "Não consegui concluir a resposta dentro do limite de consultas."

        self.env["somaza.ai.chat.message"].create({
            "chat_id": self.id,
            "role": "assistant",
            "content": answer,
        })
        return True

    def action_ask_api(self, question: str):
        self.ensure_one()
        self.question = question
        self.action_ask()
        return {
            "id": self.id,
            "name": self.name,
            "messages": [
                {"id": m.id, "role": m.role, "content": m.content}
                for m in self.message_ids.sorted("id")
            ],
        }

    def get_chat_data(self):
        self.ensure_one()
        return {
            "id": self.id,
            "name": self.name,
            "company_name": self.company_id.name,
            "model": self.connection_id.model,
            "messages": [
                {"id": m.id, "role": m.role, "content": m.content}
                for m in self.message_ids.sorted("id")
            ],
        }


class SomazaAIChatMessage(models.Model):
    _name = "somaza.ai.chat.message"
    _description = "Mensagem do Assistente IA"
    _order = "id asc"

    chat_id = fields.Many2one("somaza.ai.chat", required=True, ondelete="cascade")
    role = fields.Selection([("user", "Usuário"), ("assistant", "Assistente")], required=True)
    content = fields.Text(required=True)

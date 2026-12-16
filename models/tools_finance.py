"""Finance, Credit, Customers, CRM, Inactive Customers, and Briefing read-only tools."""

from __future__ import annotations

import json
from datetime import date, timedelta

from odoo import models


class FinanceToolsMixin(models.AbstractModel):
    _name = "somaza.ai.tools.finance"
    _description = "Somaza AI Finance & CRM Tools Mixin"

    def _apply_ar_scope_sql(self, where: list[str], params: list, partner_alias: str = "p", move_alias: str = "am") -> None:
        if self._is_restricted_salesperson():
            where.append(f"({partner_alias}.user_id = %s OR {move_alias}.invoice_user_id = %s)")
            params.extend([self.env.uid, self.env.uid])

    def _fetch_account_balances(self, cid: int, acc_ids: list[int] | None = None) -> dict[int, float]:
        self.env["account.move.line"].check_access_rights("read")
        where = ["aml.company_id = %s", "aml.parent_state = 'posted'"]
        params: list = [cid]
        if acc_ids is not None:
            if not acc_ids:
                return {}
            where.append("aml.account_id = ANY(%s)")
            params.append(acc_ids)
        self._apply_ir_rule_sql(where, params, "account.move.line", "aml", [cid])
        self.env.cr.execute(
            f"SELECT aml.account_id, ROUND(COALESCE(SUM(aml.balance), 0)::numeric, 2) "
            f"FROM account_move_line aml WHERE {' AND '.join(where)} GROUP BY aml.account_id",
            tuple(params),
        )
        return {aid: float(bal) for aid, bal in self.env.cr.fetchall()}

    def _fetch_bank_balances(self, cid: int) -> list[dict]:
        self.env["account.journal"].check_access_rights("read")
        journals = self.env["account.journal"].with_company(cid).search_read(
            [("company_id", "=", cid), ("active", "=", True), ("type", "in", ["bank", "cash"])],
            ["name", "type", "default_account_id"],
            order="type, name",
        )
        acc_ids = [j["default_account_id"][0] for j in journals if j.get("default_account_id")]
        bal_map = self._fetch_account_balances(cid, acc_ids)
        return [
            {
                "diario": j["name"],
                "tipo": j["type"],
                "saldo": bal_map.get(j["default_account_id"][0], 0.0) if j.get("default_account_id") else 0.0,
            }
            for j in journals
        ]

    def _tool_search_customers(self, args: dict) -> str:
        self.env["res.partner"].check_access_rights("read")
        cid = self.company_id.id
        q = self._clean_query(args.get("query"))
        city = self._clean_query(args.get("city"))
        uf = self._clean_query(args.get("state_code"))[:2]
        sp = self._clean_query(args.get("salesperson_name"))
        role = args.get("role") or "all"
        overdue_only = bool(args.get("only_with_credit_overdue"))

        if not self._has_min_chars(q, 2) and not city and not uf and not sp and not overdue_only:
            return json.dumps({"error": "Informe ao menos 2 caracteres (ou cidade/UF/vendedor)."})

        domain: list = [("company_id", "in", [cid, False]), ("active", "=", True)]
        if self._is_restricted_salesperson():
            domain.append(("user_id", "=", self.env.uid))
        if overdue_only:
            self.env["account.move"].check_access_rights("read")
            today_str = self._today().isoformat()
            am_dom = [
                ("company_id", "=", cid),
                ("move_type", "=", "out_invoice"),
                ("state", "=", "posted"),
                ("payment_state", "in", ["not_paid", "partial"]),
                ("invoice_date_due", "<", today_str),
            ]
            overdue_groups = self.env["account.move"].with_company(cid).read_group(am_dom, ["partner_id"], ["partner_id"])
            overdue_pids = [g["partner_id"][0] for g in overdue_groups if g.get("partner_id")]
            if not overdue_pids:
                return json.dumps([])
            domain.append(("id", "in", overdue_pids))
        if self._has_min_chars(q, 2):
            domain += ["|", "|", ("name", "ilike", q), ("vat", "ilike", q), ("city", "ilike", q)]
        if city:
            domain.append(("city", "ilike", city))
        if uf:
            domain.extend([("state_id.code", "=ilike", uf), ("state_id.country_id.code", "=", "BR")])
        if sp:
            domain.append(("user_id.name", "ilike", sp))
        if role == "customer":
            domain.append(("customer_rank", ">", 0))
        elif role == "supplier":
            domain.append(("supplier_rank", ">", 0))
        elif role == "carrier":
            domain.append(("category_id.name", "ilike", "transport"))

        lim = self._clamp_limit(args.get("limit"), 15, 30)
        flds = ["name", "vat", "phone", "mobile", "email", "city", "state_id", "user_id"]
        if args.get("include_credit") and self.env["account.move"].check_access_rights("read", raise_exception=False):
            flds.append("credit")
        rows = self.env["res.partner"].with_company(cid).search_read(domain, flds, limit=lim)
        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_get_receivables_payables(self, args: dict) -> str:
        self.env["account.move"].check_access_rights("read")
        mt = args.get("move_type")
        if mt not in ("out_invoice", "in_invoice"):
            return json.dumps({"error": "move_type deve ser 'out_invoice' ou 'in_invoice'."})
        if mt == "in_invoice" and not self._can_see_payables():
            return json.dumps({"error": "Sem permissão para consultar contas a pagar."})

        cid = self.company_id.id
        today_str = self._today().isoformat()
        domain: list = [
            ("company_id", "=", cid),
            ("move_type", "=", mt),
            ("state", "=", "posted"),
            ("payment_state", "in", ["not_paid", "partial"]),
        ]
        if mt == "out_invoice" and self._is_restricted_salesperson():
            domain += ["|", ("invoice_user_id", "=", self.env.uid), ("partner_id.user_id", "=", self.env.uid)]
        if args.get("overdue_only"):
            domain.append(("invoice_date_due", "<", today_str))
        df = self._parse_date(args.get("due_from"))
        dt = self._parse_date(args.get("due_to"))
        if df:
            domain.append(("invoice_date_due", ">=", df))
        if dt:
            domain.append(("invoice_date_due", "<=", dt))
        if args.get("partner_name"):
            domain.append(("partner_id.name", "ilike", self._clean_query(args["partner_name"])))
        if args.get("salesperson_name"):
            sp = self._clean_query(args["salesperson_name"])
            domain += ["|", ("invoice_user_id.name", "ilike", sp), ("partner_id.user_id.name", "ilike", sp)]
        if args.get("min_amount") is not None:
            domain.append(("amount_residual", ">=", self._to_float(args["min_amount"])))

        am = self.env["account.move"].with_company(cid)
        agg = am.read_group(domain, ["amount_residual:sum"], [])
        summary = {
            "amount_residual": round(float(agg[0]["amount_residual"] or 0.0), 2) if agg else 0.0,
            "count": agg[0]["__count"] if agg else 0,
        }
        lim = self._clamp_limit(args.get("limit"), 20, 40)
        order_dir = "invoice_date_due desc" if args.get("sort_desc") else "invoice_date_due asc"
        rows = am.search_read(
            domain,
            ["name", "ref", "partner_id", "invoice_date_due", "amount_residual"],
            limit=lim,
            order=order_dir,
        )
        return json.dumps({"summary": summary, "items": rows}, default=str, ensure_ascii=False)

    def _tool_get_aging_report(self, args: dict) -> str:
        self.env["account.move"].check_access_rights("read")
        mt = args.get("move_type") or "out_invoice"
        if mt not in ("out_invoice", "in_invoice"):
            return json.dumps({"error": "move_type invalido."})
        if mt == "in_invoice" and not self._can_see_payables():
            return json.dumps({"error": "Sem permissão para consultar contas a pagar."})

        cid = self.company_id.id
        today_str = self._today().isoformat()
        where = [
            "am.company_id = %s",
            "am.move_type = %s",
            "am.state = 'posted'",
            "am.payment_state IN ('not_paid', 'partial')",
        ]
        params: list = [cid, mt]
        if mt == "out_invoice":
            self._apply_ar_scope_sql(where, params, "p", "am")
        self._apply_ir_rule_sql(where, params, "account.move", "am", [cid])
        if args.get("partner_name"):
            where.append("p.name ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["partner_name"])))

        buckets = self._query_dicts(
            f"""
            SELECT CASE
                     WHEN am.invoice_date_due >= %s::date THEN 'a_vencer'
                     WHEN (%s::date - am.invoice_date_due) <= 30 THEN 'vencido_1_30d'
                     WHEN (%s::date - am.invoice_date_due) <= 60 THEN 'vencido_31_60d'
                     WHEN (%s::date - am.invoice_date_due) <= 90 THEN 'vencido_61_90d'
                     ELSE 'vencido_mais_90d'
                   END AS faixa,
                   COUNT(am.id) AS titulos,
                   ROUND(SUM(am.amount_residual)::numeric, 2) AS valor
            FROM account_move am
            LEFT JOIN res_partner p ON p.id = am.partner_id
            WHERE {' AND '.join(where)}
            GROUP BY 1
            ORDER BY 1
            """,
            [today_str, today_str, today_str, today_str] + params,
        )
        return json.dumps({"move_type": mt, "as_of": today_str, "buckets": buckets}, default=str, ensure_ascii=False)

    def _tool_get_cashflow_forecast(self, args: dict) -> str:
        self.env["account.move"].check_access_rights("read")
        cid = self.company_id.id
        today_d = self._today()
        today_str = today_d.isoformat()
        horizon = max(1, min(self._to_int(args.get("horizon_days"), 30), 180))
        end_str = (today_d + timedelta(days=horizon)).isoformat()
        can_ap = self._can_see_payables()
        mts = ["out_invoice", "in_invoice"] if can_ap else ["out_invoice"]

        where = [
            "am.company_id = %s",
            "am.move_type = ANY(%s)",
            "am.state = 'posted'",
            "am.payment_state IN ('not_paid', 'partial')",
        ]
        params: list = [cid, mts]
        if not can_ap:
            self._apply_ar_scope_sql(where, params, "p", "am")
        self._apply_ir_rule_sql(where, params, "account.move", "am", [cid])

        rows = self._query_dicts(
            f"""
            SELECT am.move_type,
                   CASE
                     WHEN am.invoice_date_due < %s::date THEN 'vencido'
                     WHEN am.invoice_date_due > %s::date THEN 'apos_horizonte'
                     WHEN am.invoice_date_due <= (%s::date + 7) THEN 'prox_7d'
                     WHEN am.invoice_date_due <= (%s::date + 15) THEN '8_a_15d'
                     ELSE '16d_ao_horizonte'
                   END AS periodo,
                   COUNT(am.id) AS titulos,
                   ROUND(SUM(am.amount_residual)::numeric, 2) AS valor
            FROM account_move am
            LEFT JOIN res_partner p ON p.id = am.partner_id
            WHERE {' AND '.join(where)}
            GROUP BY 1, 2
            ORDER BY 1, 2
            """,
            [today_str, end_str, today_str, today_str] + params,
        )
        out: dict = {"as_of": today_str, "horizon_days": horizon, "payables_included": can_ap, "forecast": rows}
        if can_ap and self._bool_arg(args, "include_bank_balances", True):
            out["bank_balances"] = self._fetch_bank_balances(cid)
        return json.dumps(out, default=str, ensure_ascii=False)

    def _tool_get_top_debtors(self, args: dict) -> str:
        self.env["account.move"].check_access_rights("read")
        self.env["res.partner"].check_access_rights("read")
        cid = self.company_id.id
        today_str = self._today().isoformat()
        where = [
            "am.company_id = %s",
            "am.move_type = 'out_invoice'",
            "am.state = 'posted'",
            "am.payment_state IN ('not_paid', 'partial')",
            "COALESCE(p.ref, '') != '1'",
        ]
        params: list = [cid]
        self._apply_ar_scope_sql(where, params, "p", "am")
        self._apply_ir_rule_sql(where, params, "account.move", "am", [cid])
        self._apply_ir_rule_sql(where, params, "res.partner", "p", [cid])

        if args.get("salesperson_name"):
            where.append("COALESCE(up.name, u.login) ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["salesperson_name"])))
        having = ["1=1"]
        if self._bool_arg(args, "overdue_only", True):
            having.append("SUM(CASE WHEN am.invoice_date_due < %s::date THEN am.amount_residual ELSE 0 END) > 0")
            params.append(today_str)
        min_days = max(0, min(self._to_int(args.get("min_overdue_days"), 0), 36500))
        if min_days > 0:
            having.append("MAX(%s::date - am.invoice_date_due) >= %s")
            params.extend([today_str, min_days])

        lim = self._clamp_limit(args.get("limit"), 20, 50)
        rows = self._query_dicts(
            f"""
            SELECT p.id, p.name AS cliente, p.vat AS cpf_cnpj, p.phone, p.mobile, p.city,
                   COALESCE(up.name, u.login) AS vendedor,
                   COUNT(am.id) AS titulos,
                   ROUND(SUM(am.amount_residual)::numeric, 2) AS total_aberto,
                   ROUND(SUM(CASE WHEN am.invoice_date_due < %s::date THEN am.amount_residual ELSE 0 END)::numeric, 2) AS total_vencido,
                   MIN(am.invoice_date_due) AS vencimento_mais_antigo,
                   GREATEST(0, MAX(%s::date - am.invoice_date_due)) AS dias_atraso_max
            FROM account_move am
            JOIN res_partner p ON p.id = am.partner_id
            LEFT JOIN res_users u ON u.id = p.user_id
            LEFT JOIN res_partner up ON up.id = u.partner_id
            WHERE {' AND '.join(where)}
            GROUP BY p.id, p.name, p.vat, p.phone, p.mobile, p.city, up.name, u.login
            HAVING {' AND '.join(having)}
            ORDER BY total_vencido DESC, total_aberto DESC
            LIMIT %s
            """,
            [today_str, today_str] + params + [lim],
        )
        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_check_customer_credit(self, args: dict) -> str:
        self.env["res.partner"].check_access_rights("read")
        self.env["account.move"].check_access_rights("read")
        q = self._clean_query(args.get("query"))
        if not self._has_min_chars(q, 2):
            return json.dumps({"error": "Informe ao menos 2 caracteres do cliente."})
        cid = self.company_id.id
        today_str = self._today().isoformat()
        p_domain: list = [
            ("company_id", "in", [cid, False]),
            ("active", "=", True),
            "|", "|", ("name", "ilike", q), ("vat", "ilike", q), ("ref", "=", q),
        ]
        if self._is_restricted_salesperson():
            p_domain.append(("user_id", "=", self.env.uid))
        partners = self.env["res.partner"].with_company(cid).search_read(
            p_domain,
            ["id", "name", "vat", "phone", "mobile", "credit_limit", "user_id"],
            limit=5,
        )
        if not partners:
            return json.dumps({"error": "Cliente não encontrado (ou sem permissão para este cliente)."})
        if len(partners) > 1:
            return json.dumps({"multiple_matches": partners}, default=str, ensure_ascii=False)

        p = partners[0]
        ar_where = [
            "am.company_id = %s",
            "am.partner_id = %s",
            "am.move_type = 'out_invoice'",
            "am.state = 'posted'",
            "am.payment_state IN ('not_paid', 'partial')",
        ]
        ar_params: list = [cid, p["id"]]
        self._apply_ar_scope_sql(ar_where, ar_params, "rp", "am")
        self._apply_ir_rule_sql(ar_where, ar_params, "account.move", "am", [cid])
        ar = self._query_dicts(
            f"""
            SELECT COUNT(am.id) AS titulos_abertos,
                   ROUND(COALESCE(SUM(am.amount_residual), 0)::numeric, 2) AS total_aberto,
                   COUNT(am.id) FILTER (WHERE am.invoice_date_due < %s::date) AS titulos_vencidos,
                   ROUND(COALESCE(SUM(am.amount_residual) FILTER (WHERE am.invoice_date_due < %s::date), 0)::numeric, 2) AS total_vencido,
                   MIN(am.invoice_date_due) FILTER (WHERE am.invoice_date_due < %s::date) AS vencimento_mais_antigo,
                   GREATEST(0, COALESCE(MAX(%s::date - am.invoice_date_due), 0)) AS dias_atraso_max
            FROM account_move am
            JOIN res_partner rp ON rp.id = am.partner_id
            WHERE {' AND '.join(ar_where)}
            """,
            [today_str, today_str, today_str, today_str] + ar_params,
        )[0]
        status = "ok"
        if ar["total_vencido"] and float(ar["total_vencido"]) > 0:
            status = "blocked_overdue" if (ar["dias_atraso_max"] or 0) > 15 else "warning_overdue"
        elif p.get("credit_limit") and float(ar["total_aberto"] or 0) > float(p["credit_limit"]):
            status = "over_limit"
        return json.dumps({"partner": p, "receivables": ar, "status": status}, default=str, ensure_ascii=False)

    def _tool_lookup_invoice_or_bill(self, args: dict) -> str:
        self.env["account.move"].check_access_rights("read")
        q = self._clean_query(args.get("doc_number"))
        if len(q) < 2:
            return json.dumps({"error": "Informe ao menos 2 caracteres do documento."})
        mt = args.get("move_type") or "all"
        if mt not in ("all", "out_invoice", "in_invoice", "out_refund", "in_refund"):
            return json.dumps({"error": "move_type inválido."})
        can_ap = self._can_see_payables()
        if mt in ("in_invoice", "in_refund") and not can_ap:
            return json.dumps({"error": "Sem permissão para consultar documentos de fornecedores."})

        cid = self.company_id.id
        allowed_mts = ["out_invoice", "out_refund"] + (["in_invoice", "in_refund"] if can_ap else [])
        domain: list = [("company_id", "=", cid)]
        domain.append(("move_type", "=", mt) if mt != "all" else ("move_type", "in", allowed_mts))
        if self._is_restricted_salesperson():
            domain += ["|", ("invoice_user_id", "=", self.env.uid), ("partner_id.user_id", "=", self.env.uid)]
        domain += ["|", "|", ("name", "ilike", q), ("ref", "ilike", q), ("invoice_origin", "ilike", q)]

        lim = self._clamp_limit(args.get("limit"), 10, 20)
        rows = self.env["account.move"].with_company(cid).search_read(
            domain,
            ["name", "ref", "move_type", "state", "payment_state", "partner_id", "invoice_date", "invoice_date_due", "amount_total", "amount_residual"],
            limit=lim,
        )
        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_list_bank_cash_journals(self, args: dict) -> str:
        self.env["account.journal"].check_access_rights("read")
        jt = args.get("journal_type") or "all"
        if jt not in ("all", "bank", "cash"):
            return json.dumps({"error": "journal_type deve ser 'all', 'bank' ou 'cash'."})
        cid = self.company_id.id
        types = ["bank", "cash"] if jt == "all" else [jt]
        can_bank_details = self._can_see_payables() or self.env.user.has_group("account.group_account_invoice")
        flds = ["name", "code", "type", "default_account_id"]
        if can_bank_details:
            flds.extend(["bank_id", "bank_acc_number"])
        rows = self.env["account.journal"].with_company(cid).search_read(
            [("company_id", "=", cid), ("active", "=", True), ("type", "in", types)],
            flds,
        )
        if self._bool_arg(args, "include_balances", True) and self._can_see_payables():
            acc_ids = [r["default_account_id"][0] for r in rows if r.get("default_account_id")]
            bal_map = self._fetch_account_balances(cid, acc_ids)
            for r in rows:
                aid = r["default_account_id"][0] if r.get("default_account_id") else None
                r["saldo_contabil"] = bal_map.get(aid, 0.0) if aid else 0.0
        for r in rows:
            r.pop("default_account_id", None)
        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_get_inactive_customers(self, args: dict) -> str:
        self.env["sale.order"].check_access_rights("read")
        self.env["res.partner"].check_access_rights("read")
        cid = self.company_id.id
        tz = self._user_tz()
        today_d = self._today()
        days = max(1, min(self._to_int(args.get("days_without_buy"), 180), 3650))
        cutoff = (today_d - timedelta(days=days)).isoformat()
        min_spent = self._to_float(args.get("min_spent"), 0.0)
        lim = self._clamp_limit(args.get("limit"), 20, 50)

        so_where = ["so.company_id = %s", "so.state = 'sale'"]
        so_params: list = [cid]
        self._apply_sales_scope_sql(so_where, so_params, "so")
        self._apply_ir_rule_sql(so_where, so_params, "sale.order", "so", [cid])

        p_where = [
            "p.active = TRUE",
            "COALESCE(p.ref, '') != '1'",
            "s.ultima_compra < %s::date",
            "s.total_gasto >= %s",
        ]
        p_params: list = [cutoff, min_spent]
        self._apply_ir_rule_sql(p_where, p_params, "res.partner", "p", [cid])
        if self._is_restricted_salesperson():
            p_where.append("p.user_id = %s")
            p_params.append(self.env.uid)

        if args.get("max_days_without_buy"):
            max_d = max(days, min(self._to_int(args["max_days_without_buy"], days), 3650))
            min_cut = (today_d - timedelta(days=max_d)).isoformat()
            p_where.append("s.ultima_compra >= %s::date")
            p_params.append(min_cut)
        if args.get("salesperson_name"):
            p_where.append("COALESCE(up.name, u.login) ILIKE %s ESCAPE '\\'")
            p_params.append(self._like_param(self._clean_query(args["salesperson_name"])))
        if args.get("city"):
            p_where.append("p.city ILIKE %s ESCAPE '\\'")
            p_params.append(self._like_param(self._clean_query(args["city"])))
        if args.get("brand"):
            self.env["sale.order.line"].check_access_rights("read")
            b_w = ["so2.partner_id = p.id", "so2.company_id = %s", "so2.state = 'sale'"]
            b_p: list = [cid]
            self._apply_sales_scope_sql(b_w, b_p, "so2")
            self._add_brand_sql(b_w, b_p, args["brand"], "pt")
            p_where.append(
                "EXISTS (SELECT 1 FROM sale_order so2 JOIN sale_order_line sol ON sol.order_id = so2.id "
                "JOIN product_product pp ON pp.id = sol.product_id JOIN product_template pt ON pt.id = pp.product_tmpl_id "
                f"WHERE {' AND '.join(b_w)})"
            )
            p_params.extend(b_p)
        if args.get("exclude_delinquent"):
            self.env["account.move"].check_access_rights("read")
            p_where.append(
                "NOT EXISTS (SELECT 1 FROM account_move am WHERE am.partner_id = p.id AND am.company_id = %s "
                "AND am.move_type = 'out_invoice' AND am.state = 'posted' "
                "AND am.payment_state IN ('not_paid', 'partial') AND am.invoice_date_due < %s::date)"
            )
            p_params.extend([cid, today_d.isoformat()])

        rows = self._query_dicts(
            f"""
            WITH s AS (
                SELECT so.partner_id,
                       MAX((so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s)::date) AS ultima_compra,
                       COUNT(so.id) AS qtd_pedidos,
                       ROUND(SUM(so.amount_total)::numeric, 2) AS total_gasto
                FROM sale_order so
                WHERE {' AND '.join(so_where)}
                GROUP BY so.partner_id
            )
            SELECT p.id, p.name, p.phone, p.mobile, p.city,
                   COALESCE(up.name, u.login) AS vendedor,
                   s.ultima_compra, s.qtd_pedidos, s.total_gasto
            FROM s
            JOIN res_partner p ON p.id = s.partner_id
            LEFT JOIN res_users u ON u.id = p.user_id
            LEFT JOIN res_partner up ON up.id = u.partner_id
            WHERE {' AND '.join(p_where)}
            ORDER BY s.total_gasto DESC
            LIMIT %s
            """,
            [tz] + so_params + p_params + [lim],
        )

        if self._bool_arg(args, "include_last_products", True) and rows:
            self.env["sale.order.line"].check_access_rights("read")
            pids = [r["id"] for r in rows]
            lat_w = ["so.company_id = %s", "so.state = 'sale'", "so.partner_id = t.pid"]
            lat_p: list = [cid]
            self._apply_sales_scope_sql(lat_w, lat_p, "so")
            self.env.cr.execute(
                f"""
                SELECT t.pid, lat.produto, lat.data_compra
                FROM UNNEST(%s::int[]) AS t(pid)
                CROSS JOIN LATERAL (
                    SELECT {self._pt_name_sql('pt')} AS produto,
                           (so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s)::date AS data_compra
                    FROM sale_order so
                    JOIN sale_order_line sol ON sol.order_id = so.id
                    JOIN product_product pp ON pp.id = sol.product_id
                    JOIN product_template pt ON pt.id = pp.product_tmpl_id
                    WHERE {' AND '.join(lat_w)}
                    ORDER BY so.date_order DESC, sol.price_subtotal DESC
                    LIMIT 3
                ) lat
                """,
                tuple([pids, tz] + lat_p),
            )
            by_p: dict[int, list] = {}
            for pid, prod, dt in self.env.cr.fetchall():
                by_p.setdefault(pid, []).append(f"{prod} ({dt})")
            for r in rows:
                r["ultimos_produtos"] = by_p.get(r["id"], [])

        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_get_crm_leads(self, args: dict) -> str:
        if "crm.lead" not in self.env:
            return json.dumps({"error": "Módulo CRM não instalado."})
        self.env["crm.lead"].check_access_rights("read")
        cid = self.company_id.id
        domain: list = [("company_id", "in", [cid, False]), ("active", "=", True)]
        if self._bool_arg(args, "only_open", True):
            domain.extend([("stage_id.is_won", "=", False), ("probability", "<", 100)])
        if args.get("salesperson_name"):
            domain.append(("user_id.name", "ilike", self._clean_query(args["salesperson_name"])))
        if args.get("stage_name"):
            domain.append(("stage_id.name", "ilike", self._clean_query(args["stage_name"])))
        if args.get("partner_name"):
            domain.append(("partner_id.name", "ilike", self._clean_query(args["partner_name"])))
        if args.get("overdue_deadline_only"):
            domain.append(("date_deadline", "<", self._today().isoformat()))

        crm = self.env["crm.lead"].with_company(cid)
        agg = crm.read_group(domain, ["expected_revenue:sum"], ["stage_id"])
        lim = self._clamp_limit(args.get("limit"), 20, 40)
        rows = crm.search_read(
            domain,
            ["name", "partner_id", "user_id", "stage_id", "expected_revenue", "date_deadline", "phone", "city"],
            limit=lim,
            order="date_deadline asc, id desc",
        )
        return json.dumps({"by_stage": agg, "leads": rows}, default=str, ensure_ascii=False)

    def _tool_get_executive_daily_briefing(self, args: dict) -> str:
        self.env["sale.order"].check_access_rights("read")
        self.env["account.move"].check_access_rights("read")
        cid = self.company_id.id
        ref_str = self._parse_date(args.get("ref_date")) or self._today().isoformat()
        ref_d = date.fromisoformat(ref_str)
        month_start_d = ref_d.replace(day=1)

        month_start_utc = self._local_day_start_utc_str(month_start_d)
        day_start_utc = self._local_day_start_utc_str(ref_d)
        next_day_utc = self._local_day_start_utc_str(ref_d + timedelta(days=1))

        so_where = ["so.company_id = %s", "so.state = 'sale'", "so.date_order >= %s", "so.date_order < %s"]
        so_params: list = [cid, month_start_utc, next_day_utc]
        self._apply_sales_scope_sql(so_where, so_params, "so")
        self._apply_ir_rule_sql(so_where, so_params, "sale.order", "so", [cid])
        w_so = " AND ".join(so_where)

        sales_summary = self._query_dicts(
            f"""
            SELECT COUNT(*) FILTER (WHERE so.date_order >= %s) AS vendas_hoje_qtd,
                   ROUND(COALESCE(SUM(so.amount_total) FILTER (WHERE so.date_order >= %s), 0)::numeric, 2) AS vendas_hoje_valor,
                   COUNT(*) AS vendas_mes_qtd,
                   ROUND(COALESCE(SUM(so.amount_total), 0)::numeric, 2) AS vendas_mes_valor
            FROM sale_order so
            WHERE {w_so}
            """,
            [day_start_utc, day_start_utc] + so_params,
        )[0]

        top_vendedores = self._query_dicts(
            f"""
            SELECT COALESCE(up.name, u.login, 'Sem Vendedor') AS vendedor,
                   COUNT(so.id) AS pedidos,
                   ROUND(COALESCE(SUM(so.amount_total), 0)::numeric, 2) AS total
            FROM sale_order so
            LEFT JOIN res_users u ON u.id = so.user_id
            LEFT JOIN res_partner up ON up.id = u.partner_id
            WHERE {w_so}
            GROUP BY 1
            ORDER BY total DESC
            LIMIT 5
            """,
            so_params,
        )

        ar_where = [
            "am.company_id = %s",
            "am.move_type = 'out_invoice'",
            "am.state = 'posted'",
            "am.payment_state IN ('not_paid', 'partial')",
        ]
        ar_params: list = [cid]
        self._apply_ar_scope_sql(ar_where, ar_params, "p", "am")
        self._apply_ir_rule_sql(ar_where, ar_params, "account.move", "am", [cid])
        rec_summary = self._query_dicts(
            f"""
            SELECT ROUND(COALESCE(SUM(am.amount_residual), 0)::numeric, 2) AS receber_aberto,
                   ROUND(COALESCE(SUM(am.amount_residual) FILTER (WHERE am.invoice_date_due < %s::date), 0)::numeric, 2) AS receber_vencido,
                   ROUND(COALESCE(SUM(am.amount_residual) FILTER (WHERE am.invoice_date_due BETWEEN %s::date AND (%s::date + 7)), 0)::numeric, 2) AS receber_prox_7d
            FROM account_move am
            LEFT JOIN res_partner p ON p.id = am.partner_id
            WHERE {' AND '.join(ar_where)}
            """,
            [ref_str, ref_str, ref_str] + ar_params,
        )[0]

        pay_summary: dict = {"restricted": True}
        bank_balances: list | dict = {"restricted": True}
        if self._can_see_payables():
            pay_where = [
                "am.company_id = %s",
                "am.move_type = 'in_invoice'",
                "am.state = 'posted'",
                "am.payment_state IN ('not_paid', 'partial')",
            ]
            pay_params: list = [cid]
            self._apply_ir_rule_sql(pay_where, pay_params, "account.move", "am", [cid])
            pay_summary = self._query_dicts(
                f"""
                SELECT ROUND(COALESCE(SUM(am.amount_residual), 0)::numeric, 2) AS pagar_aberto,
                       ROUND(COALESCE(SUM(am.amount_residual) FILTER (WHERE am.invoice_date_due < %s::date), 0)::numeric, 2) AS pagar_vencido,
                       ROUND(COALESCE(SUM(am.amount_residual) FILTER (WHERE am.invoice_date_due BETWEEN %s::date AND (%s::date + 7)), 0)::numeric, 2) AS pagar_prox_7d
                FROM account_move am
                WHERE {' AND '.join(pay_where)}
                """,
                [ref_str, ref_str, ref_str] + pay_params,
            )[0]
            bank_balances = self._fetch_bank_balances(cid)

        return json.dumps({
            "ref_date": ref_str,
            "company": self.company_id.name,
            "sales": sales_summary,
            "top_vendedores_mes": top_vendedores,
            "receivables": rec_summary,
            "payables": pay_summary,
            "bank_balances": bank_balances,
        }, default=str, ensure_ascii=False)

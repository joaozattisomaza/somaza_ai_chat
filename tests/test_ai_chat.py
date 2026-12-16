import json
from types import SimpleNamespace
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestSomazaAIChat(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env["res.company"].create({"name": "Filial Teste"})
        cls.user_a = cls.env["res.users"].create({
            "name": "Vendedor A",
            "login": "vendedor_a_test",
            "company_id": cls.company_a.id,
            "company_ids": [(6, 0, [cls.company_a.id])],
            "groups_id": [(6, 0, [
                cls.env.ref("base.group_user").id,
                cls.env.ref("sales_team.group_sale_salesman").id,
                cls.env.ref("account.group_account_invoice").id,
            ])],
        })
        cls.user_b = cls.env["res.users"].create({
            "name": "Vendedor B",
            "login": "vendedor_b_test",
            "company_id": cls.company_a.id,
            "company_ids": [(6, 0, [cls.company_a.id])],
            "groups_id": [(6, 0, [
                cls.env.ref("base.group_user").id,
                cls.env.ref("sales_team.group_sale_salesman").id,
            ])],
        })
        cls.buyer = cls.env["res.users"].create({
            "name": "Comprador Teste",
            "login": "comprador_test",
            "company_id": cls.company_a.id,
            "company_ids": [(6, 0, [cls.company_a.id])],
            "groups_id": [(6, 0, [
                cls.env.ref("base.group_user").id,
                cls.env.ref("purchase.group_purchase_user").id,
                cls.env.ref("sales_team.group_sale_salesman_all_leads").id,
            ])],
        })
        cls.conn = cls.env["ai.connection"].create({
            "name": "Test Conn",
            "kind": "openai",
            "model": "gpt-4o-mini",
            "openai_api_key": "test-key",
        })
        cls.product = cls.env["product.product"].create({
            "name": "Sofa Teste Audit",
            "default_code": "SOFA-TEST",
            "description": "Marca: Somaza | NCM: 94016100",
            "list_price": 1500.0,
            "standard_price": 800.0,
        })
        cls.partner = cls.env["res.partner"].create({
            "name": "Cliente Teste Audit B",
            "user_id": cls.user_b.id,
        })
        cls.order_b = cls.env["sale.order"].create({
            "partner_id": cls.partner.id,
            "user_id": cls.user_b.id,
            "company_id": cls.company_a.id,
            "state": "sale",
            "order_line": [(0, 0, {
                "product_id": cls.product.id,
                "product_uom_qty": 1.0,
                "price_unit": 1500.0,
            })],
        })

    def test_user_and_company_isolation_ir_rule(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({
            "name": "Chat A",
        })
        found_b = self.env["somaza.ai.chat"].with_user(self.user_b).search([("id", "=", chat_a.id)])
        self.assertFalse(found_b, "User B must not see User A's chat")

        with self.assertRaises(AccessError):
            self.env["somaza.ai.chat.message"].with_user(self.user_a).create({
                "chat_id": chat_a.id,
                "role": "assistant",
                "content": "Fake",
            })

    def test_company_access_blocked(self):
        with self.assertRaises(AccessError):
            self.env["somaza.ai.chat"].with_user(self.user_a).create({
                "name": "Cross Company",
                "company_id": self.company_b.id,
            })
        chat_sudo = self.env["somaza.ai.chat"].sudo().create({
            "name": "Cross Company Sudo",
            "user_id": self.user_a.id,
            "company_id": self.company_b.id,
        })
        with self.assertRaises(UserError):
            chat_sudo.with_user(self.user_a)._exec_tool("search_sales", {})

    def test_salesperson_and_buyer_permission_split(self):
        chat_v = self.env["somaza.ai.chat"].with_user(self.user_a).create({"name": "Perms Vendedor"})
        res_prod = json.loads(chat_v._exec_tool("search_products_stock", {"query": "Sofa Teste"}))
        self.assertTrue(res_prod)
        self.assertNotIn("standard_price", res_prod[0])

        res_oos = json.loads(chat_v._exec_tool("search_products_stock", {"query": "Sofa Teste", "stock_status": "out_of_stock"}))
        self.assertTrue(res_oos)

        res_margin = json.loads(chat_v._exec_tool("get_margin_analysis", {}))
        self.assertIn("error", res_margin)

        for bad_mt in ("in_invoice", "in_refund"):
            self.assertIn("error", json.loads(chat_v._exec_tool("get_receivables_payables", {"move_type": bad_mt})))

        for bad_lookup in ("in_invoice", "in_refund", "in_receipt", "entry"):
            self.assertIn("error", json.loads(chat_v._exec_tool("lookup_invoice_or_bill", {"doc_number": "BILL", "move_type": bad_lookup})))

        # Restricted salesperson A cannot see salesperson B's orders, credit, or inactive customers
        res_sa = json.loads(chat_v._exec_tool("get_sales_analytics", {"group_by": "brand", "brand": "Somaza"}))
        self.assertEqual(res_sa["rows"], [])
        res_cr = json.loads(chat_v._exec_tool("check_customer_credit", {"query": "Cliente Teste Audit B"}))
        self.assertIn("error", res_cr)

        # Buyer can see costs and margin, but NOT payables
        chat_b = self.env["somaza.ai.chat"].with_user(self.buyer).create({"name": "Perms Comprador"})
        res_prod_b = json.loads(chat_b._exec_tool("search_products_stock", {"query": "Sofa Teste"}))
        self.assertIn("standard_price", res_prod_b[0])
        res_m_b = json.loads(chat_b._exec_tool("get_margin_analysis", {"group_by": "brand", "brand": "Somaza"}))
        self.assertTrue(res_m_b["rows"])
        self.assertAlmostEqual(float(res_m_b["rows"][0]["lucro"]), 700.0, places=2)
        self.assertIn("error", json.loads(chat_b._exec_tool("get_receivables_payables", {"move_type": "in_invoice"})))

        # Briefing & aging execute cleanly
        brief = json.loads(chat_v._exec_tool("get_executive_daily_briefing", {}))
        self.assertIn("sales", brief)
        self.assertTrue(brief["payables"]["restricted"])

    def test_wildcard_and_short_query_rejected(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({"name": "Short Query"})
        for bad in ("a", "%%", "__"):
            self.assertIn("error", json.loads(chat_a._exec_tool("search_products_stock", {"query": bad})))
            self.assertIn("error", json.loads(chat_a._exec_tool("search_customers", {"query": bad})))

    def test_action_ask_api_tool_loop_and_bad_json(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({"name": "Nova Consulta"})
        tc_bad = SimpleNamespace(
            id="tc_1",
            function=SimpleNamespace(name="search_products_stock", arguments='{"query": "Sofa'),
            model_dump=lambda exclude_none=True: {
                "id": "tc_1",
                "type": "function",
                "function": {"name": "search_products_stock", "arguments": '{"query": "Sofa'},
                "extra_content": {"google": {"thought_signature": "sig123"}},
            },
        )
        r1 = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tc_bad]))])
        r2 = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Resposta final OK", tool_calls=[]))])

        with patch("odoo.addons.somaza_ai_chat.models.ai_chat.OpenAI") as mock_cls:
            mock_cls.return_value.chat.completions.create.side_effect = [r1, r2]
            data = chat_a.action_ask_api("Tem sofa?", reasoning_effort="low")
        self.assertEqual(data["name"], "Tem sofa?")
        self.assertEqual(data["reasoning_effort"], "low")
        self.assertEqual(data["messages"][-1]["content"], "Resposta final OK")
        self.assertEqual(mock_cls.return_value.chat.completions.create.call_args.kwargs["reasoning_effort"], "low")

    def test_invoice_only_user_restricted_and_bank_fields_hidden(self):
        invoice_only = self.env["res.users"].create({
            "name": "Faturista",
            "login": "faturista_test",
            "company_id": self.company_a.id,
            "company_ids": [(6, 0, [self.company_a.id])],
            "groups_id": [(6, 0, [
                self.env.ref("base.group_user").id,
                self.env.ref("account.group_account_invoice").id,
            ])],
        })
        plain_user = self.env["res.users"].create({
            "name": "Comum",
            "login": "comum_test",
            "company_id": self.company_a.id,
            "company_ids": [(6, 0, [self.company_a.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        chat_inv = self.env["somaza.ai.chat"].with_user(invoice_only).create({"name": "Faturista"})
        self.assertTrue(chat_inv._is_restricted_salesperson())
        self.assertEqual(json.loads(chat_inv._exec_tool("get_top_debtors", {})), [])
        self.assertEqual(json.loads(chat_inv._exec_tool("get_aging_report", {}))["buckets"], [])
        self.assertEqual(json.loads(chat_inv._exec_tool("get_cashflow_forecast", {}))["forecast"], [])

        chat_plain = self.env["somaza.ai.chat"].with_user(plain_user).create({"name": "Comum"})
        journals = json.loads(chat_plain._exec_tool("list_bank_cash_journals", {}))
        for j in journals:
            self.assertNotIn("bank_id", j)
            self.assertNotIn("bank_acc_number", j)

    def test_underscore_code_price_filter_date_bounds_and_supplier_isolation(self):
        prod_us = self.env["product.product"].create({
            "name": "Mesa_Especial",
            "default_code": "MESA_01",
            "list_price": 2500.0,
        })
        prod_b = self.env["product.product"].create({
            "name": "Exclusivo Filial B",
            "default_code": "EXCL_B",
            "company_id": self.company_b.id,
            "list_price": 3000.0,
        })
        sup_b = self.env["res.partner"].create({"name": "Fornecedor B", "company_id": self.company_b.id})
        self.env["product.supplierinfo"].create({
            "partner_id": sup_b.id,
            "product_tmpl_id": prod_b.product_tmpl_id.id,
            "price": 1200.0,
        })

        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({"name": "Catalogo"})
        by_code = json.loads(chat_a._exec_tool("search_products_stock", {"query": "MESA_01"}))
        self.assertTrue(any(r["id"] == prod_us.id for r in by_code))
        by_price = json.loads(chat_a._exec_tool("search_products_stock", {"price_min": 2400, "price_max": 2600}))
        self.assertTrue(any(r["id"] == prod_us.id for r in by_price))
        sups = json.loads(chat_a._exec_tool("search_product_suppliers", {"product_query": "Exclusivo Filial B"}))
        self.assertEqual(sups, [])

        self.assertIsNone(chat_a._parse_date("9999-12-31"))
        self.assertIn("error", json.loads(chat_a.with_user(self.buyer)._exec_tool("get_margin_analysis", {"group_by": "invalid"})))

    def test_tool_sql_error_uses_savepoint_and_does_not_abort_chat(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({"name": "Nova Consulta"})
        tc = SimpleNamespace(
            id="tc_err",
            function=SimpleNamespace(name="search_sales", arguments="{}"),
            model_dump=lambda exclude_none=True: {
                "id": "tc_err",
                "type": "function",
                "function": {"name": "search_sales", "arguments": "{}"},
            },
        )
        r1 = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tc]))])
        r2 = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Recuperado OK", tool_calls=[]))])

        def boom(*_args, **_kwargs):
            chat_a.env.cr.execute("SELECT 1 / 0")

        with patch("odoo.addons.somaza_ai_chat.models.ai_chat.OpenAI") as mock_cls, \
             patch.object(type(chat_a), "_tool_search_sales", side_effect=boom):
            mock_cls.return_value.chat.completions.create.side_effect = [r1, r2]
            data = chat_a.action_ask_api("Teste savepoint")
        self.assertEqual(data["messages"][-1]["content"], "Recuperado OK")

    def test_crm_reactivation_creates_deduplicated_leads(self):
        vip = self.env["res.partner"].create({
            "name": "Cliente VIP Inativo",
            "phone": "49999990000",
            "user_id": self.user_b.id,
        })
        self.env["sale.order"].create({
            "partner_id": vip.id,
            "user_id": self.user_b.id,
            "company_id": self.company_a.id,
            "state": "sale",
            "date_order": "2025-01-10 12:00:00",
            "order_line": [(0, 0, {
                "product_id": self.product.id,
                "product_uom_qty": 4.0,
                "price_unit": 1500.0,
            })],
        })
        cfg = self.env["somaza.ai.reactivation.config"].create({
            "company_id": self.company_a.id,
            "min_days_inactive": 180,
            "max_days_inactive": 1500,
            "min_total_spent": 5000.0,
        })
        ai_json = json.dumps({str(vip.id): {"gancho": "Cliente VIP", "abordagem": "Oi VIP, temos sofas novos!"}})
        r_ai = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=ai_json))])
        with patch("odoo.addons.somaza_ai_chat.models.ai_reactivation.OpenAI") as mock_cls:
            mock_cls.return_value.chat.completions.create.return_value = r_ai
            created = cfg._run_reactivation()
        self.assertGreaterEqual(created, 1)
        lead = self.env["crm.lead"].search([("partner_id", "=", vip.id)], limit=1)
        self.assertTrue(lead)
        self.assertEqual(lead.user_id, self.user_b)
        self.assertIn("Oi VIP, temos sofas novos!", lead.description)
        self.assertIn("6.000,00", lead.description)

        # Second run must not duplicate even if renamed
        lead.write({"name": "VIP Renomeado", "active": False})
        self.assertEqual(cfg._run_reactivation(), 0)

        # Non-manager cannot trigger reactivation
        with self.assertRaises(UserError):
            cfg.with_user(self.user_a).action_run_now()

        # Invalid interval raises ValidationError
        with self.assertRaises(ValidationError):
            cfg.write({"min_days_inactive": 400, "max_days_inactive": 100})

        # Fallback works when AI errors out, and overdue customer is excluded
        delinq = self.env["res.partner"].create({"name": "VIP Inadimplente", "phone": "49999991111"})
        self.env["sale.order"].create({
            "partner_id": delinq.id,
            "company_id": self.company_a.id,
            "state": "sale",
            "date_order": "2025-01-10 12:00:00",
            "order_line": [(0, 0, {"product_id": self.product.id, "product_uom_qty": 4.0, "price_unit": 1500.0})],
        })
        inv = self.env["account.move"].create({
            "move_type": "out_invoice",
            "partner_id": delinq.id,
            "company_id": self.company_a.id,
            "invoice_date": "2025-02-01",
            "invoice_date_due": "2025-02-10",
            "invoice_line_ids": [(0, 0, {"product_id": self.product.id, "quantity": 1, "price_unit": 500.0})],
        })
        inv.action_post()
        vip2 = self.env["res.partner"].create({"name": "VIP Adimplente 2", "phone": "49999992222"})
        self.env["sale.order"].create({
            "partner_id": vip2.id,
            "company_id": self.company_a.id,
            "state": "sale",
            "date_order": "2025-01-10 12:00:00",
            "order_line": [(0, 0, {"product_id": self.product.id, "product_uom_qty": 4.0, "price_unit": 1500.0})],
        })
        with patch("odoo.addons.somaza_ai_chat.models.ai_reactivation.OpenAI") as mock_cls:
            mock_cls.return_value.chat.completions.create.side_effect = RuntimeError("API down")
            created2 = cfg._run_reactivation()
        self.assertEqual(created2, 1)
        self.assertFalse(self.env["crm.lead"].search([("partner_id", "=", delinq.id)]))
        self.assertTrue(self.env["crm.lead"].search([("partner_id", "=", vip2.id)]))

    def test_reasoning_effort_fallback_on_unsupported_model(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({"name": "Nova Consulta"})
        r_ok = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="OK sem effort", tool_calls=[]))])
        with patch("odoo.addons.somaza_ai_chat.models.ai_chat.OpenAI") as mock_cls:
            mock_cls.return_value.chat.completions.create.side_effect = [
                Exception("Error 400: Unknown parameter: 'reasoning_effort'"),
                r_ok,
            ]
            data = chat_a.action_ask_api("Oi", reasoning_effort="high")
        self.assertEqual(data["messages"][-1]["content"], "OK sem effort")
        self.assertEqual(mock_cls.return_value.chat.completions.create.call_count, 2)
        self.assertNotIn("reasoning_effort", mock_cls.return_value.chat.completions.create.call_args.kwargs)

    def test_export_spreadsheet_and_render_chart_attachments(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({"name": "Exports"})
        res_xls = json.loads(chat_a._exec_tool("export_spreadsheet", {
            "title": "Vendas Mensais",
            "columns": ["Mês", "Total"],
            "rows": [["2026-01", 15000.5], ["2026-02", 22000.0]],
        }))
        self.assertIn("/web/content/", res_xls["download_url"])
        att_xls = self.env["ir.attachment"].browse(res_xls["attachment_id"])
        self.assertEqual(att_xls.res_model, "somaza.ai.chat")
        self.assertEqual(att_xls.res_id, chat_a.id)
        # User B must not read User A's attachment
        with self.assertRaises(AccessError):
            att_xls.with_user(self.user_b).check("read")

        for ctype in ("bar", "line", "pie"):
            res_svg = json.loads(chat_a._exec_tool("render_chart", {
                "chart_type": ctype,
                "title": f"Teste {ctype}",
                "labels": ["Jan", "Fev"],
                "values": [1000, 2500],
                "unit": "R$",
            }))
            att_svg = self.env["ir.attachment"].browse(res_svg["attachment_id"])
            self.assertEqual(att_svg.mimetype, "image/svg+xml")
            self.assertIn("<svg", att_svg.raw.decode("utf-8"))

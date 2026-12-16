import json
from types import SimpleNamespace
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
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
            data = chat_a.action_ask_api("Tem sofa?")
        self.assertEqual(data["name"], "Tem sofa?")
        self.assertEqual(data["messages"][-1]["content"], "Resposta final OK")

import json

from odoo.exceptions import UserError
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
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.user_b = cls.env["res.users"].create({
            "name": "Vendedor B",
            "login": "vendedor_b_test",
            "company_id": cls.company_a.id,
            "company_ids": [(6, 0, [cls.company_a.id])],
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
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
            "list_price": 1500.0,
            "standard_price": 800.0,
        })

    def test_user_isolation_ir_rule(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({
            "name": "Chat A",
            "connection_id": self.conn.id,
        })
        found_b = self.env["somaza.ai.chat"].with_user(self.user_b).search([("id", "=", chat_a.id)])
        self.assertFalse(found_b, "User B must not see User A's chat")

    def test_company_access_blocked(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({
            "name": "Cross Company",
            "company_id": self.company_b.id,
            "connection_id": self.conn.id,
        })
        with self.assertRaises(UserError):
            chat_a._exec_tool("search_sales", {})

    def test_salesperson_cannot_see_cost_or_payables(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({
            "name": "Perms",
            "connection_id": self.conn.id,
        })
        res_prod = json.loads(chat_a._exec_tool("search_products_stock", {"query": "Sofa Teste"}))
        self.assertTrue(res_prod)
        self.assertNotIn("standard_price", res_prod[0])

        res_pay = json.loads(chat_a._exec_tool("get_receivables_payables", {"move_type": "in_invoice"}))
        self.assertIn("error", res_pay)

    def test_short_product_query_rejected(self):
        chat_a = self.env["somaza.ai.chat"].with_user(self.user_a).create({
            "name": "Short Query",
            "connection_id": self.conn.id,
        })
        res = json.loads(chat_a._exec_tool("search_products_stock", {"query": "a"}))
        self.assertIn("error", res)

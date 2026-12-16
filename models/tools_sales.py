"""Sales, Margin, Product, Stock, Supplier, and Cross-Sell read-only tools."""

from __future__ import annotations

import json
from datetime import timedelta

from odoo import models

VALID_SALES_GROUP_BY = {"month", "year", "salesperson", "customer", "city", "uf", "product", "brand", "company"}
VALID_MARGIN_GROUP_BY = {"product", "brand", "salesperson", "customer", "month", "order", "company"}


class SalesToolsMixin(models.AbstractModel):
    _name = "somaza.ai.tools.sales"
    _description = "Somaza AI Sales & Catalog Tools Mixin"

    def _tool_search_sales(self, args: dict) -> str:
        self.env["sale.order"].check_access_rights("read")
        self.env["res.partner"].check_access_rights("read")
        cids = self._resolve_allowed_companies(args.get("cross_company"))
        tz = self._user_tz()
        where = ["so.company_id = ANY(%s)", "so.state = 'sale'"]
        params: list = [cids]
        self._apply_sales_scope_sql(where, params, "so")
        self._apply_ir_rule_sql(where, params, "sale.order", "so", cids)
        self._apply_ir_rule_sql(where, params, "res.partner", "p", cids)
        self._add_date_range_sql(where, params, args.get("date_from"), args.get("date_to"))

        if args.get("partner_name"):
            where.append("p.name ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["partner_name"])))
        if args.get("salesperson_name"):
            where.append("COALESCE(up.name, u.login) ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["salesperson_name"])))
        if args.get("city"):
            where.append("p.city ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["city"])))
        if args.get("state_code"):
            where.append("st.code ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["state_code"])[:2], wrap=False))
        if args.get("min_amount") is not None:
            where.append("so.amount_total >= %s")
            params.append(self._to_float(args["min_amount"]))
        if args.get("max_amount") is not None:
            where.append("so.amount_total <= %s")
            params.append(self._to_float(args["max_amount"]))

        pq = self._clean_query(args.get("product_query"))
        bq = self._clean_query(args.get("brand"))
        if pq or bq:
            self.env["sale.order.line"].check_access_rights("read")
            self.env["product.product"].check_access_rights("read")
            sub_where = ["sol.order_id = so.id"]
            if pq:
                lpq = self._like_param(pq)
                sub_where.append(
                    f"({self._pt_name_sql('pt')} ILIKE %s ESCAPE '\\' OR pp.default_code ILIKE %s ESCAPE '\\' OR pp.barcode ILIKE %s ESCAPE '\\')"
                )
                params.extend([lpq, lpq, lpq])
            if bq:
                self._add_brand_sql(sub_where, params, bq, "pt")
            where.append(
                "EXISTS (SELECT 1 FROM sale_order_line sol "
                "JOIN product_product pp ON pp.id = sol.product_id "
                "JOIN product_template pt ON pt.id = pp.product_tmpl_id "
                f"WHERE {' AND '.join(sub_where)})"
            )

        w_sql = " AND ".join(where)
        joins = (
            "FROM sale_order so "
            "JOIN res_partner p ON p.id = so.partner_id "
            "LEFT JOIN res_country_state st ON st.id = p.state_id "
            "LEFT JOIN res_users u ON u.id = so.user_id "
            "LEFT JOIN res_partner up ON up.id = u.partner_id "
            "JOIN res_company rc ON rc.id = so.company_id "
        )
        self.env.cr.execute(
            f"SELECT COUNT(so.id) AS total_orders, COALESCE(ROUND(SUM(so.amount_total)::numeric, 2), 0) AS total_revenue {joins} WHERE {w_sql}",
            tuple(params),
        )
        tot = self.env.cr.fetchone()

        sort_map = {
            "date_desc": "so.date_order DESC",
            "date_asc": "so.date_order ASC",
            "amount_desc": "so.amount_total DESC",
            "amount_asc": "so.amount_total ASC",
        }
        order_by = sort_map.get(args.get("sort_by") or "date_desc", "so.date_order DESC")
        lim = self._clamp_limit(args.get("limit"), 15, 30)
        orders = self._query_dicts(
            f"""
            SELECT so.id, so.name,
                   (so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s)::date AS data,
                   p.name AS cliente, p.city AS cidade,
                   COALESCE(up.name, u.login) AS vendedor,
                   rc.name AS empresa, ROUND(so.amount_total::numeric, 2) AS total
            {joins}
            WHERE {w_sql}
            ORDER BY {order_by}
            LIMIT %s
            """,
            [tz] + params + [lim],
        )

        if args.get("include_lines") and orders:
            self.env["sale.order.line"].check_access_rights("read")
            oids = [o["id"] for o in orders]
            lines = self.env["sale.order.line"].with_context(allowed_company_ids=cids).search_read(
                [("order_id", "in", oids)],
                ["order_id", "product_id", "product_uom_qty", "price_unit", "price_subtotal"],
            )
            by_oid: dict[int, list] = {}
            for ln in lines:
                by_oid.setdefault(ln["order_id"][0], []).append({
                    "produto": ln["product_id"][1] if ln.get("product_id") else "",
                    "qtd": ln["product_uom_qty"],
                    "unit": ln["price_unit"],
                    "subtotal": ln["price_subtotal"],
                })
            for o in orders:
                o["itens"] = by_oid.get(o["id"], [])

        return json.dumps({
            "summary": {"total_orders": tot[0], "total_revenue": float(tot[1])},
            "orders": orders,
        }, default=str, ensure_ascii=False)

    def _tool_get_sales_analytics(self, args: dict) -> str:
        self.env["sale.order"].check_access_rights("read")
        self.env["res.partner"].check_access_rights("read")
        gb = args.get("group_by") or "month"
        if gb not in VALID_SALES_GROUP_BY:
            return json.dumps({"error": f"group_by inválido: {gb}"})
        cids = self._resolve_allowed_companies(args.get("cross_company") or gb == "company")
        tz = self._user_tz()
        where = ["so.company_id = ANY(%s)", "so.state = 'sale'"]
        params: list = [cids]
        self._apply_sales_scope_sql(where, params, "so")
        self._apply_ir_rule_sql(where, params, "sale.order", "so", cids)
        self._apply_ir_rule_sql(where, params, "res.partner", "p", cids)
        self._add_date_range_sql(where, params, args.get("date_from"), args.get("date_to"))

        if args.get("partner_name"):
            where.append("p.name ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["partner_name"])))
        if args.get("salesperson_name"):
            where.append("COALESCE(up.name, u.login) ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["salesperson_name"])))
        if args.get("city"):
            where.append("p.city ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["city"])))
        if args.get("state_code"):
            where.append("st.code ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["state_code"])[:2], wrap=False))

        pq = self._clean_query(args.get("product_query"))
        bq = self._clean_query(args.get("brand"))
        need_lines = gb in ("product", "brand") or bool(pq or bq)
        if gb == "customer":
            where.append("COALESCE(p.ref, '') != '1'")

        if need_lines:
            self.env["sale.order.line"].check_access_rights("read")
            self.env["product.product"].check_access_rights("read")
            if pq:
                lpq = self._like_param(pq)
                where.append(
                    f"({self._pt_name_sql('pt')} ILIKE %s ESCAPE '\\' OR pp.default_code ILIKE %s ESCAPE '\\' OR pp.barcode ILIKE %s ESCAPE '\\')"
                )
                params.extend([lpq, lpq, lpq])
            if bq:
                self._add_brand_sql(where, params, bq, "pt")

        desc_expr = self._pt_desc_sql("pt")
        dim_params: list = []
        if gb == "month":
            dim_expr = "TO_CHAR(so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s, 'YYYY-MM')"
            dim_params.append(tz)
        elif gb == "year":
            dim_expr = "TO_CHAR(so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s, 'YYYY')"
            dim_params.append(tz)
        elif gb == "salesperson":
            dim_expr = "COALESCE(up.name, u.login, 'Sem Vendedor')"
        elif gb == "customer":
            dim_expr = "p.name"
        elif gb == "city":
            dim_expr = "COALESCE(p.city, 'Sem Cidade')"
        elif gb == "uf":
            dim_expr = "COALESCE(st.code, 'Sem UF')"
        elif gb == "company":
            dim_expr = "rc.name"
        elif gb == "product":
            dim_expr = f"COALESCE(NULLIF({self._pt_name_sql('pt')}, ''), 'Produto')"
        else:  # brand
            dim_expr = f"COALESCE(NULLIF(TRIM(substring({desc_expr} from 'Marca:\\s*([^|]+)')), ''), 'Sem Marca')"

        group_cols = "1, p.id" if gb == "customer" else "1"
        rev_expr = "SUM(sol.price_subtotal)" if need_lines else "SUM(so.amount_total)"
        qty_expr = "SUM(sol.product_uom_qty)" if need_lines else "0"
        line_join = (
            "JOIN sale_order_line sol ON sol.order_id = so.id "
            "JOIN product_product pp ON pp.id = sol.product_id "
            "JOIN product_template pt ON pt.id = pp.product_tmpl_id "
            if need_lines else ""
        )
        joins = (
            "FROM sale_order so "
            f"{line_join}"
            "JOIN res_partner p ON p.id = so.partner_id "
            "LEFT JOIN res_country_state st ON st.id = p.state_id "
            "LEFT JOIN res_users u ON u.id = so.user_id "
            "LEFT JOIN res_partner up ON up.id = u.partner_id "
            "JOIN res_company rc ON rc.id = so.company_id "
        )
        w_sql = " AND ".join(where)
        sort_map = {
            "revenue_desc": "receita DESC",
            "qty_desc": "qtd DESC, receita DESC",
            "orders_desc": "pedidos DESC",
            "period_asc": "grupo ASC",
        }
        default_sort = "period_asc" if gb in ("month", "year") else "revenue_desc"
        order_by = sort_map.get(args.get("sort_by") or default_sort, "receita DESC")
        lim = self._clamp_limit(args.get("limit"), 25, 50)

        if args.get("abc_curve"):
            sql = f"""
                WITH agg AS (
                    SELECT {dim_expr} AS grupo,
                           COUNT(DISTINCT so.id) AS pedidos,
                           ROUND(COALESCE({qty_expr}, 0)::numeric, 2) AS qtd,
                           ROUND(COALESCE({rev_expr}, 0)::numeric, 2) AS receita
                    {joins}
                    WHERE {w_sql}
                    GROUP BY {group_cols}
                ), ranked AS (
                    SELECT grupo, pedidos, qtd, receita,
                           ROUND((SUM(receita) OVER (ORDER BY receita DESC) * 100.0 / NULLIF(SUM(receita) OVER (), 0))::numeric, 2) AS pct_acum
                    FROM agg
                )
                SELECT grupo, pedidos, qtd, receita, pct_acum,
                       CASE WHEN pct_acum <= 80 THEN 'A' WHEN pct_acum <= 95 THEN 'B' ELSE 'C' END AS classe_abc
                FROM ranked
                ORDER BY {order_by}
                LIMIT %s
            """
        else:
            sql = f"""
                SELECT {dim_expr} AS grupo,
                       COUNT(DISTINCT so.id) AS pedidos,
                       ROUND(COALESCE({qty_expr}, 0)::numeric, 2) AS qtd,
                       ROUND(COALESCE({rev_expr}, 0)::numeric, 2) AS receita
                {joins}
                WHERE {w_sql}
                GROUP BY {group_cols}
                ORDER BY {order_by}
                LIMIT %s
            """
        rows = self._query_dicts(sql, dim_params + params + [lim])
        return json.dumps({"group_by": gb, "rows": rows}, default=str, ensure_ascii=False)

    def _tool_get_margin_analysis(self, args: dict) -> str:
        if not self._can_see_costs():
            return json.dumps({"error": "Sem permissão para consultar custos e margens."})
        self.env["sale.order.line"].check_access_rights("read")
        self.env["sale.order"].check_access_rights("read")
        self.env["product.product"].check_access_rights("read")
        gb = args.get("group_by") or "product"
        if gb not in VALID_MARGIN_GROUP_BY:
            return json.dumps({"error": f"group_by inválido: {gb}"})
        cids = self._resolve_allowed_companies(args.get("cross_company") or gb == "company")
        tz = self._user_tz()
        where = ["so.company_id = ANY(%s)", "so.state = 'sale'"]
        params: list = [cids]
        self._apply_sales_scope_sql(where, params, "so")
        self._apply_ir_rule_sql(where, params, "sale.order", "so", cids)
        self._apply_ir_rule_sql(where, params, "res.partner", "p", cids)
        self._add_date_range_sql(where, params, args.get("date_from"), args.get("date_to"))

        pq = self._clean_query(args.get("product_query"))
        if pq:
            lpq = self._like_param(pq)
            where.append(f"({self._pt_name_sql('pt')} ILIKE %s ESCAPE '\\' OR pp.default_code ILIKE %s ESCAPE '\\')")
            params.extend([lpq, lpq])
        if args.get("brand"):
            self._add_brand_sql(where, params, args["brand"], "pt")
        if args.get("salesperson_name"):
            where.append("COALESCE(up.name, u.login) ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["salesperson_name"])))

        desc_expr = self._pt_desc_sql("pt")
        dim_params: list = []
        if gb == "brand":
            dim_expr = f"COALESCE(NULLIF(TRIM(substring({desc_expr} from 'Marca:\\s*([^|]+)')), ''), 'Sem Marca')"
        elif gb == "salesperson":
            dim_expr = "COALESCE(up.name, u.login, 'Sem Vendedor')"
        elif gb == "customer":
            dim_expr = "p.name"
        elif gb == "month":
            dim_expr = "TO_CHAR(so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s, 'YYYY-MM')"
            dim_params.append(tz)
        elif gb == "order":
            dim_expr = "so.name"
        elif gb == "company":
            dim_expr = "rc.name"
        else:
            dim_expr = f"COALESCE(NULLIF({self._pt_name_sql('pt')}, ''), 'Produto')"

        group_cols = "1, p.id" if gb == "customer" else "1"
        having = ["1=1"]
        if args.get("negative_margin_only"):
            having.append("(SUM(sol.price_subtotal) - SUM(sol.product_uom_qty * COALESCE((pp.standard_price->>so.company_id::text)::numeric, 0))) < 0")

        sort_map = {
            "profit_desc": "lucro DESC",
            "margin_pct_asc": "margem_pct ASC NULLS LAST",
            "margin_pct_desc": "margem_pct DESC NULLS LAST",
            "revenue_desc": "receita DESC",
        }
        order_by = sort_map.get(args.get("sort_by") or "profit_desc", "lucro DESC")
        lim = self._clamp_limit(args.get("limit"), 25, 50)
        rows = self._query_dicts(
            f"""
            WITH calc AS (
                SELECT {dim_expr} AS grupo,
                       ROUND(SUM(sol.price_subtotal)::numeric, 2) AS receita,
                       ROUND(SUM(sol.product_uom_qty * COALESCE((pp.standard_price->>so.company_id::text)::numeric, 0))::numeric, 2) AS custo_est
                FROM sale_order_line sol
                JOIN sale_order so ON so.id = sol.order_id
                JOIN product_product pp ON pp.id = sol.product_id
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                JOIN res_partner p ON p.id = so.partner_id
                LEFT JOIN res_users u ON u.id = so.user_id
                LEFT JOIN res_partner up ON up.id = u.partner_id
                JOIN res_company rc ON rc.id = so.company_id
                WHERE {' AND '.join(where)}
                GROUP BY {group_cols}
                HAVING {' AND '.join(having)}
            )
            SELECT grupo, receita, custo_est,
                   ROUND((receita - custo_est)::numeric, 2) AS lucro,
                   CASE WHEN receita > 0 THEN ROUND(((receita - custo_est) * 100.0 / receita)::numeric, 2) ELSE NULL END AS margem_pct
            FROM calc
            ORDER BY {order_by}
            LIMIT %s
            """,
            dim_params + params + [lim],
        )
        return json.dumps({"cost_basis": "current_standard_price", "rows": rows}, default=str, ensure_ascii=False)

    def _tool_search_products_stock(self, args: dict) -> str:
        self.env["product.product"].check_access_rights("read")
        cids = self._resolve_allowed_companies(args.get("cross_warehouse"))
        cid = self.company_id.id
        q = self._clean_query(args.get("query"))
        bq = self._clean_query(args.get("brand"))
        ncm = self._clean_query(args.get("ncm"))
        status = args.get("stock_status") or "all"

        has_price = args.get("price_min") is not None or args.get("price_max") is not None
        if not self._has_min_chars(q, 2) and not bq and not ncm and status == "all" and not has_price:
            return json.dumps({"error": "Informe ao menos 2 caracteres (ou marca/NCM/preço/status de estoque)."})

        where = ["pp.active = TRUE", "pt.active = TRUE", "(pt.company_id = ANY(%s) OR pt.company_id IS NULL)"]
        params: list = [cids]
        self._apply_ir_rule_sql(where, params, "product.product", "pp", cids)
        self._apply_ir_rule_sql(where, params, "product.template", "pt", cids)
        if self._has_min_chars(q, 2):
            lq = self._like_param(q)
            where.append(f"({self._pt_name_sql('pt')} ILIKE %s ESCAPE '\\' OR pp.default_code ILIKE %s ESCAPE '\\' OR pp.barcode ILIKE %s ESCAPE '\\')")
            params.extend([lq, lq, lq])
        if bq:
            self._add_brand_sql(where, params, bq, "pt")
        if ncm:
            where.append(f"{self._pt_desc_sql('pt')} ILIKE %s ESCAPE '\\'")
            params.append(f"%NCM: {self._like_param(ncm, wrap=False)}%")
        if args.get("price_min") is not None:
            where.append("pt.list_price >= %s")
            params.append(self._to_float(args["price_min"]))
        if args.get("price_max") is not None:
            where.append("pt.list_price <= %s")
            params.append(self._to_float(args["price_max"]))

        stock_cids = cids if args.get("cross_warehouse") else [cid]
        st_cte = ""
        st_join = ""
        st_params: list = []
        if status in ("in_stock", "low_stock", "out_of_stock"):
            self.env["stock.quant"].check_access_rights("read")
            thresh = self._to_float(args.get("low_stock_threshold"), 3.0)
            sq_where = ["sq.company_id = ANY(%s)", "sl.usage = 'internal'"]
            st_params.append(stock_cids)
            self._apply_ir_rule_sql(sq_where, st_params, "stock.quant", "sq", stock_cids)
            st_cte = (
                "WITH st AS ("
                "SELECT sq.product_id, COALESCE(SUM(sq.quantity), 0) AS qty "
                "FROM stock_quant sq "
                "JOIN stock_location sl ON sl.id = sq.location_id "
                f"WHERE {' AND '.join(sq_where)} "
                "GROUP BY sq.product_id) "
            )
            st_join = "LEFT JOIN st ON st.product_id = pp.id "
            if status == "in_stock":
                where.append("COALESCE(st.qty, 0) > 0")
            elif status == "low_stock":
                where.append("COALESCE(st.qty, 0) > 0 AND COALESCE(st.qty, 0) <= %s")
                params.append(thresh)
            else:
                where.append("COALESCE(st.qty, 0) <= 0")

        lim = self._clamp_limit(args.get("limit"), 20, 50)
        matched = self._query_dicts(
            f"""
            {st_cte}
            SELECT pp.id
            FROM product_product pp
            JOIN product_template pt ON pt.id = pp.product_tmpl_id
            {st_join}
            WHERE {' AND '.join(where)}
            ORDER BY pp.id ASC
            LIMIT %s
            """,
            st_params + params + [lim],
        )
        pids = [r["id"] for r in matched]
        if not pids:
            return json.dumps([])

        flds = ["default_code", "name", "barcode", "qty_available", "virtual_available", "list_price"]
        if self._can_see_costs():
            flds.append("standard_price")
        prod_env = self.env["product.product"].with_company(cid)
        if args.get("cross_warehouse"):
            prod_env = prod_env.with_context(allowed_company_ids=cids)
        rows = prod_env.search_read([("id", "in", pids)], flds)

        if args.get("cross_warehouse") and rows and len(cids) > 1:
            self.env["stock.quant"].check_access_rights("read")
            cw_where = ["sq.company_id = ANY(%s)", "sq.product_id = ANY(%s)", "sl.usage = 'internal'"]
            cw_params: list = [cids, pids]
            self._apply_ir_rule_sql(cw_where, cw_params, "stock.quant", "sq", cids)
            self.env.cr.execute(
                f"""
                SELECT sq.product_id, rc.name AS empresa, ROUND(SUM(sq.quantity)::numeric, 2) AS qty
                FROM stock_quant sq
                JOIN stock_location sl ON sl.id = sq.location_id
                JOIN res_company rc ON rc.id = sq.company_id
                WHERE {' AND '.join(cw_where)}
                GROUP BY sq.product_id, rc.name
                """,
                tuple(cw_params),
            )
            by_p: dict[int, dict] = {}
            for pid, emp, qty in self.env.cr.fetchall():
                by_p.setdefault(pid, {})[emp] = float(qty)
            for r in rows:
                r["estoque_por_empresa"] = by_p.get(r["id"], {})

        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_get_stock_alerts_and_turnover(self, args: dict) -> str:
        self.env["stock.quant"].check_access_rights("read")
        self.env["product.product"].check_access_rights("read")
        cids = self._resolve_allowed_companies(args.get("cross_company"))
        mode = args.get("mode") or "rupture_best_sellers"
        lookback = max(1, min(self._to_int(args.get("lookback_days"), 90), 1095))
        thresh = self._to_float(args.get("low_stock_threshold"), 3.0)
        lim = self._clamp_limit(args.get("limit"), 25, 50)
        cutoff_utc = self._local_day_start_utc_str(self._today() - timedelta(days=lookback))

        b_where: list[str] = []
        b_params: list = []
        self._add_brand_sql(b_where, b_params, args.get("brand"), "pt")
        b_sql = f"AND {' AND '.join(b_where)}" if b_where else ""

        if mode == "stock_valuation":
            cost_col = (
                "ROUND(SUM(sq.quantity * COALESCE((pp.standard_price->>sq.company_id::text)::numeric, 0))::numeric, 2) AS valor_custo,"
                if self._can_see_costs() else ""
            )
            val_w = ["sq.company_id = ANY(%s)", "sl.usage = 'internal'", "sq.quantity > 0", "pp.active = TRUE", "pt.active = TRUE"]
            val_p: list = [cids]
            self._apply_ir_rule_sql(val_w, val_p, "stock.quant", "sq", cids)
            self._apply_ir_rule_sql(val_w, val_p, "product.product", "pp", cids)
            rows = self._query_dicts(
                f"""
                SELECT rc.name AS empresa,
                       COUNT(DISTINCT sq.product_id) AS skus,
                       ROUND(SUM(sq.quantity)::numeric, 2) AS unidades,
                       {cost_col}
                       ROUND(SUM(sq.quantity * pt.list_price)::numeric, 2) AS valor_venda
                FROM stock_quant sq
                JOIN stock_location sl ON sl.id = sq.location_id
                JOIN product_product pp ON pp.id = sq.product_id
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                JOIN res_company rc ON rc.id = sq.company_id
                WHERE {' AND '.join(val_w)} {b_sql}
                GROUP BY rc.name
                """,
                val_p + b_params,
            )
        elif mode in ("rupture_best_sellers", "low_stock"):
            self.env["sale.order"].check_access_rights("read")
            self.env["sale.order.line"].check_access_rights("read")
            qty_filter = "COALESCE(st.qty, 0) <= 0" if mode == "rupture_best_sellers" else "COALESCE(st.qty, 0) > 0 AND COALESCE(st.qty, 0) <= %s"
            extra = [] if mode == "rupture_best_sellers" else [thresh]
            so_w = ["so.company_id = ANY(%s)", "so.state = 'sale'", "so.date_order >= %s"]
            so_p: list = [cids, cutoff_utc]
            self._apply_sales_scope_sql(so_w, so_p, "so")
            self._apply_ir_rule_sql(so_w, so_p, "sale.order", "so", cids)
            sq_w = ["sq.company_id = ANY(%s)", "sl.usage = 'internal'"]
            sq_p: list = [cids]
            self._apply_ir_rule_sql(sq_w, sq_p, "stock.quant", "sq", cids)
            prod_w = ["pp.active = TRUE", "pt.active = TRUE", qty_filter]
            prod_p: list = list(extra)
            self._apply_ir_rule_sql(prod_w, prod_p, "product.product", "pp", cids)
            rows = self._query_dicts(
                f"""
                WITH sold AS (
                    SELECT sol.product_id, so.company_id, SUM(sol.product_uom_qty) AS qtd_vendida
                    FROM sale_order_line sol
                    JOIN sale_order so ON so.id = sol.order_id
                    WHERE {' AND '.join(so_w)}
                    GROUP BY sol.product_id, so.company_id
                ), st AS (
                    SELECT sq.product_id, sq.company_id, SUM(sq.quantity) AS qty
                    FROM stock_quant sq
                    JOIN stock_location sl ON sl.id = sq.location_id
                    WHERE {' AND '.join(sq_w)}
                    GROUP BY sq.product_id, sq.company_id
                )
                SELECT pp.default_code, {self._pt_name_sql('pt')} AS produto,
                       rc.name AS empresa,
                       ROUND(COALESCE(st.qty, 0)::numeric, 2) AS estoque_atual,
                       ROUND(sold.qtd_vendida::numeric, 2) AS vendido_periodo
                FROM sold
                JOIN product_product pp ON pp.id = sold.product_id
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                JOIN res_company rc ON rc.id = sold.company_id
                LEFT JOIN st ON st.product_id = sold.product_id AND st.company_id = sold.company_id
                WHERE {' AND '.join(prod_w)} {b_sql}
                ORDER BY sold.qtd_vendida DESC
                LIMIT %s
                """,
                so_p + sq_p + prod_p + b_params + [lim],
            )
        else:  # slow_moving
            self.env["sale.order"].check_access_rights("read")
            self.env["sale.order.line"].check_access_rights("read")
            sq_w = ["sq.company_id = ANY(%s)", "sl.usage = 'internal'"]
            sq_p: list = [cids]
            self._apply_ir_rule_sql(sq_w, sq_p, "stock.quant", "sq", cids)
            sm_w = [
                "pp.active = TRUE",
                "pt.active = TRUE",
                """NOT EXISTS (
                    SELECT 1 FROM sale_order_line sol
                    JOIN sale_order so ON so.id = sol.order_id
                    WHERE sol.product_id = st.product_id
                      AND so.company_id = st.company_id
                      AND so.state = 'sale'
                      AND so.date_order >= %s
                )""",
            ]
            sm_p: list = [cutoff_utc]
            self._apply_ir_rule_sql(sm_w, sm_p, "product.product", "pp", cids)
            rows = self._query_dicts(
                f"""
                WITH st AS (
                    SELECT sq.product_id, sq.company_id, SUM(sq.quantity) AS qty
                    FROM stock_quant sq
                    JOIN stock_location sl ON sl.id = sq.location_id
                    WHERE {' AND '.join(sq_w)}
                    GROUP BY sq.product_id, sq.company_id
                    HAVING SUM(sq.quantity) > 0
                )
                SELECT pp.default_code, {self._pt_name_sql('pt')} AS produto,
                       rc.name AS empresa, ROUND(st.qty::numeric, 2) AS estoque_atual,
                       ROUND((st.qty * pt.list_price)::numeric, 2) AS valor_venda_parado
                FROM st
                JOIN product_product pp ON pp.id = st.product_id
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                JOIN res_company rc ON rc.id = st.company_id
                WHERE {' AND '.join(sm_w)} {b_sql}
                ORDER BY valor_venda_parado DESC
                LIMIT %s
                """,
                sq_p + sm_p + b_params + [lim],
            )
        return json.dumps({"mode": mode, "rows": rows}, default=str, ensure_ascii=False)

    def _tool_search_product_suppliers(self, args: dict) -> str:
        self.env["product.supplierinfo"].check_access_rights("read")
        self.env["product.template"].check_access_rights("read")
        self.env["res.partner"].check_access_rights("read")
        cids = self._resolve_allowed_companies(args.get("cross_company"))
        where = [
            "(si.company_id = ANY(%s) OR si.company_id IS NULL)",
            "(pt.company_id = ANY(%s) OR pt.company_id IS NULL)",
            "(p.company_id = ANY(%s) OR p.company_id IS NULL)",
            "pt.active = TRUE",
            "p.active = TRUE",
        ]
        params: list = [cids, cids, cids]
        self._apply_ir_rule_sql(where, params, "product.supplierinfo", "si", cids)
        self._apply_ir_rule_sql(where, params, "product.template", "pt", cids)
        self._apply_ir_rule_sql(where, params, "res.partner", "p", cids)
        pq = self._clean_query(args.get("product_query"))
        sq = self._clean_query(args.get("supplier_name"))
        bq = self._clean_query(args.get("brand"))
        if not pq and not sq and not bq:
            return json.dumps({"error": "Informe produto, fornecedor ou marca."})
        if pq:
            lpq = self._like_param(pq)
            where.append(f"({self._pt_name_sql('pt')} ILIKE %s ESCAPE '\\' OR pt.default_code ILIKE %s ESCAPE '\\' OR si.product_code ILIKE %s ESCAPE '\\')")
            params.extend([lpq, lpq, lpq])
        if sq:
            lsq = self._like_param(sq)
            where.append("(p.name ILIKE %s ESCAPE '\\' OR p.vat ILIKE %s ESCAPE '\\')")
            params.extend([lsq, lsq])
        if bq:
            self._add_brand_sql(where, params, bq, "pt")

        price_col = "ROUND(si.price::numeric, 2) AS ultimo_custo," if self._can_see_costs() else ""
        lim = self._clamp_limit(args.get("limit"), 25, 50)
        rows = self._query_dicts(
            f"""
            SELECT pt.default_code, {self._pt_name_sql('pt')} AS produto,
                   p.name AS fornecedor, p.vat AS cnpj, p.phone AS telefone,
                   si.product_code AS cod_fornecedor, {price_col}
                   COALESCE(rc.name, 'Compartilhado') AS empresa
            FROM product_supplierinfo si
            JOIN product_template pt ON pt.id = si.product_tmpl_id
            JOIN res_partner p ON p.id = si.partner_id
            LEFT JOIN res_company rc ON rc.id = si.company_id
            WHERE {' AND '.join(where)}
            ORDER BY si.id DESC
            LIMIT %s
            """,
            params + [lim],
        )
        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_get_customer_purchase_history(self, args: dict) -> str:
        self.env["sale.order.line"].check_access_rights("read")
        self.env["sale.order"].check_access_rights("read")
        self.env["res.partner"].check_access_rights("read")
        cids = self._resolve_allowed_companies(args.get("cross_company"))
        pn = self._clean_query(args.get("partner_name"))
        pq = self._clean_query(args.get("product_query"))
        bq = self._clean_query(args.get("brand"))
        if not pn and not pq and not bq:
            return json.dumps({"error": "Informe cliente, produto ou marca."})

        tz = self._user_tz()
        where = ["so.company_id = ANY(%s)", "so.state = 'sale'"]
        params: list = [cids]
        self._apply_sales_scope_sql(where, params, "so")
        self._apply_ir_rule_sql(where, params, "sale.order", "so", cids)
        self._apply_ir_rule_sql(where, params, "res.partner", "p", cids)
        self._add_date_range_sql(where, params, args.get("date_from"), args.get("date_to"))

        if pn:
            where.append("p.name ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(pn))
        else:
            where.append("COALESCE(p.ref, '') != '1'")
        if pq:
            lpq = self._like_param(pq)
            where.append(f"({self._pt_name_sql('pt')} ILIKE %s ESCAPE '\\' OR pp.default_code ILIKE %s ESCAPE '\\')")
            params.extend([lpq, lpq])
        if bq:
            self._add_brand_sql(where, params, bq, "pt")
        if args.get("city"):
            where.append("p.city ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["city"])))
        if args.get("salesperson_name"):
            where.append("COALESCE(up.name, u.login) ILIKE %s ESCAPE '\\'")
            params.append(self._like_param(self._clean_query(args["salesperson_name"])))

        lim = self._clamp_limit(args.get("limit"), 30, 50)
        rows = self._query_dicts(
            f"""
            SELECT p.name AS cliente, p.phone AS telefone, p.city AS cidade,
                   {self._pt_name_sql('pt')} AS produto,
                   MAX((so.date_order AT TIME ZONE 'UTC' AT TIME ZONE %s)::date) AS ultima_compra,
                   ROUND(SUM(sol.product_uom_qty)::numeric, 2) AS qtd_total,
                   ROUND(SUM(sol.price_subtotal)::numeric, 2) AS valor_total
            FROM sale_order_line sol
            JOIN sale_order so ON so.id = sol.order_id
            JOIN res_partner p ON p.id = so.partner_id
            JOIN product_product pp ON pp.id = sol.product_id
            JOIN product_template pt ON pt.id = pp.product_tmpl_id
            LEFT JOIN res_users u ON u.id = so.user_id
            LEFT JOIN res_partner up ON up.id = u.partner_id
            WHERE {' AND '.join(where)}
            GROUP BY p.id, p.name, p.phone, p.city, {self._pt_name_sql('pt')}
            ORDER BY ultima_compra DESC, valor_total DESC
            LIMIT %s
            """,
            [tz] + params + [lim],
        )
        return json.dumps(rows, default=str, ensure_ascii=False)

    def _tool_get_products_bought_together(self, args: dict) -> str:
        self.env["sale.order.line"].check_access_rights("read")
        self.env["sale.order"].check_access_rights("read")
        self.env["product.product"].check_access_rights("read")
        self.env["stock.quant"].check_access_rights("read")
        pq = self._clean_query(args.get("product_query"))
        if not self._has_min_chars(pq, 2):
            return json.dumps({"error": "Informe ao menos 2 caracteres do produto."})
        cid = self.company_id.id
        min_co = max(1, min(self._to_int(args.get("min_co_occurrences"), 2), 100000))
        lim = self._clamp_limit(args.get("limit"), 15, 30)
        cutoff_utc = self._local_day_start_utc_str(self._today() - timedelta(days=365))
        stock_having = "AND COALESCE(st.qty, 0) > 0" if args.get("only_in_stock") else ""

        lpq = self._like_param(pq)
        so_w = [
            "so.company_id = %s",
            "so.state = 'sale'",
            "so.date_order >= %s",
            f"({self._pt_name_sql('pt')} ILIKE %s ESCAPE '\\' OR pp.default_code ILIKE %s ESCAPE '\\')",
        ]
        so_p: list = [cid, cutoff_utc, lpq, lpq]
        self._apply_sales_scope_sql(so_w, so_p, "so")
        self._apply_ir_rule_sql(so_w, so_p, "sale.order", "so", [cid])
        sq_w = ["sq.company_id = %s", "sl.usage = 'internal'"]
        sq_p: list = [cid]
        self._apply_ir_rule_sql(sq_w, sq_p, "stock.quant", "sq", [cid])
        prod_w = ["1=1"]
        prod_p: list = []
        if stock_having:
            prod_w.append("COALESCE(st.qty, 0) > 0")
        self._apply_ir_rule_sql(prod_w, prod_p, "product.product", "pp2", [cid])

        rows = self._query_dicts(
            f"""
            WITH anchor_orders AS (
                SELECT DISTINCT sol.order_id, sol.product_id, so.date_order
                FROM sale_order_line sol
                JOIN sale_order so ON so.id = sol.order_id
                JOIN product_product pp ON pp.id = sol.product_id
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                WHERE {' AND '.join(so_w)}
                ORDER BY so.date_order DESC
                LIMIT 2000
            ), st AS (
                SELECT sq.product_id, SUM(sq.quantity) AS qty
                FROM stock_quant sq
                JOIN stock_location sl ON sl.id = sq.location_id
                WHERE {' AND '.join(sq_w)}
                GROUP BY sq.product_id
            )
            SELECT pp2.default_code, {self._pt_name_sql('pt2')} AS produto_relacionado,
                   COUNT(DISTINCT sol2.order_id) AS compras_juntas,
                   ROUND(pt2.list_price::numeric, 2) AS preco_venda,
                   ROUND(COALESCE(st.qty, 0)::numeric, 2) AS estoque_atual
            FROM anchor_orders ao
            JOIN sale_order_line sol2 ON sol2.order_id = ao.order_id AND sol2.product_id != ao.product_id
            JOIN product_product pp2 ON pp2.id = sol2.product_id
            JOIN product_template pt2 ON pt2.id = pp2.product_tmpl_id
            LEFT JOIN st ON st.product_id = pp2.id
            WHERE {' AND '.join(prod_w)}
            GROUP BY pp2.id, pp2.default_code, {self._pt_name_sql('pt2')}, pt2.list_price, st.qty
            HAVING COUNT(DISTINCT sol2.order_id) >= %s
            ORDER BY compras_juntas DESC
            LIMIT %s
            """,
            so_p + sq_p + prod_p + [min_co, lim],
        )
        return json.dumps(rows, default=str, ensure_ascii=False)

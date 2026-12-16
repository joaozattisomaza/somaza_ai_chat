"""OpenAI-compatible function-calling schemas for Somaza AI Chat (100% read-only)."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_sales",
            "description": "Consulta pedidos de venda confirmados com filtros detalhados (periodo, cliente, vendedor, cidade, UF, produto, marca, valor, multi-empresa).",
            "parameters": {
                "type": "object",
                "properties": {
                    "date_from": {"type": "string", "description": "Data inicial YYYY-MM-DD"},
                    "date_to": {"type": "string", "description": "Data final YYYY-MM-DD"},
                    "partner_name": {"type": "string"},
                    "salesperson_name": {"type": "string"},
                    "city": {"type": "string"},
                    "state_code": {"type": "string", "description": "UF 2 letras, ex: SC"},
                    "product_query": {"type": "string", "description": "Nome, referencia ou codigo de barras do produto"},
                    "brand": {"type": "string"},
                    "min_amount": {"type": "number"},
                    "max_amount": {"type": "number"},
                    "include_lines": {"type": "boolean"},
                    "cross_company": {"type": "boolean"},
                    "sort_by": {"type": "string", "enum": ["date_desc", "date_asc", "amount_desc", "amount_asc"]},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sales_analytics",
            "description": "Agrupa faturamento, pedidos e ticket medio por mes, ano, vendedor, cliente, cidade, UF, produto, marca ou filial, com curva ABC opcional.",
            "parameters": {
                "type": "object",
                "properties": {
                    "group_by": {
                        "type": "string",
                        "enum": ["month", "year", "salesperson", "customer", "city", "uf", "product", "brand", "company"],
                    },
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "salesperson_name": {"type": "string"},
                    "partner_name": {"type": "string"},
                    "city": {"type": "string"},
                    "state_code": {"type": "string"},
                    "product_query": {"type": "string"},
                    "brand": {"type": "string"},
                    "cross_company": {"type": "boolean"},
                    "abc_curve": {"type": "boolean"},
                    "sort_by": {"type": "string", "enum": ["revenue_desc", "qty_desc", "orders_desc", "period_asc"]},
                    "limit": {"type": "integer"},
                },
                "required": ["group_by"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_margin_analysis",
            "description": "Analise de lucro e margem % (restrito a gerencia/compras/contabil), inclusive itens vendidos abaixo do custo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "group_by": {
                        "type": "string",
                        "enum": ["product", "brand", "salesperson", "customer", "month", "order", "company"],
                    },
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "product_query": {"type": "string"},
                    "brand": {"type": "string"},
                    "salesperson_name": {"type": "string"},
                    "negative_margin_only": {"type": "boolean"},
                    "cross_company": {"type": "boolean"},
                    "sort_by": {"type": "string", "enum": ["profit_desc", "margin_pct_asc", "margin_pct_desc", "revenue_desc"]},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_products_stock",
            "description": "Busca produtos por nome, referencia, EAN, marca ou NCM, com filtro de estoque e comparacao entre depositos (Xaxim vs Entre Rios).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Nome, referencia ou EAN"},
                    "brand": {"type": "string"},
                    "ncm": {"type": "string"},
                    "stock_status": {"type": "string", "enum": ["all", "in_stock", "out_of_stock", "low_stock"]},
                    "low_stock_threshold": {"type": "number"},
                    "price_min": {"type": "number"},
                    "price_max": {"type": "number"},
                    "cross_warehouse": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock_alerts_and_turnover",
            "description": "Alertas de estoque: ruptura de mais vendidos, estoque baixo, produtos encalhados sem venda e valoracao do estoque.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["rupture_best_sellers", "low_stock", "slow_moving", "stock_valuation"]},
                    "lookback_days": {"type": "integer"},
                    "low_stock_threshold": {"type": "number"},
                    "brand": {"type": "string"},
                    "cross_company": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_product_suppliers",
            "description": "Consulta fornecedores de um produto ou catalogo de produtos de um fornecedor (codigo do fabricante e ultimo custo se permitido).",
            "parameters": {
                "type": "object",
                "properties": {
                    "product_query": {"type": "string"},
                    "supplier_name": {"type": "string"},
                    "brand": {"type": "string"},
                    "cross_company": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_customers",
            "description": "Busca clientes, fornecedores ou transportadoras por nome, CPF/CNPJ, cidade, UF, vendedor ou inadimplencia.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "role": {"type": "string", "enum": ["all", "customer", "supplier", "carrier"]},
                    "city": {"type": "string"},
                    "state_code": {"type": "string"},
                    "salesperson_name": {"type": "string"},
                    "only_with_credit_overdue": {"type": "boolean"},
                    "include_credit": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_customer_purchase_history",
            "description": "Historico bidirecional: o que o cliente X comprou OU quais clientes compraram o produto/marca Y.",
            "parameters": {
                "type": "object",
                "properties": {
                    "partner_name": {"type": "string"},
                    "product_query": {"type": "string"},
                    "brand": {"type": "string"},
                    "date_from": {"type": "string"},
                    "date_to": {"type": "string"},
                    "city": {"type": "string"},
                    "salesperson_name": {"type": "string"},
                    "cross_company": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_products_bought_together",
            "description": "Cross-sell: quais produtos costumam ser comprados juntos com um determinado produto.",
            "parameters": {
                "type": "object",
                "properties": {
                    "product_query": {"type": "string"},
                    "only_in_stock": {"type": "boolean"},
                    "min_co_occurrences": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["product_query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_receivables_payables",
            "description": "Consulta contas a receber (out_invoice) ou contas a pagar (in_invoice) em aberto com filtro de vencimento, atraso, cliente/fornecedor e vendedor.",
            "parameters": {
                "type": "object",
                "properties": {
                    "move_type": {"type": "string", "enum": ["out_invoice", "in_invoice"]},
                    "overdue_only": {"type": "boolean"},
                    "due_from": {"type": "string", "description": "YYYY-MM-DD"},
                    "due_to": {"type": "string", "description": "YYYY-MM-DD"},
                    "partner_name": {"type": "string"},
                    "salesperson_name": {"type": "string"},
                    "min_amount": {"type": "number"},
                    "sort_desc": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": ["move_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_aging_report",
            "description": "Faixas de atraso (1-30, 31-60, 61-90, >90 dias e a vencer) de contas a receber ou a pagar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "move_type": {"type": "string", "enum": ["out_invoice", "in_invoice"]},
                    "partner_name": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_cashflow_forecast",
            "description": "Previsao de fluxo de caixa para os proximos dias (7, 15, 30 dias), mais atrasados e saldos bancarios para financeiro.",
            "parameters": {
                "type": "object",
                "properties": {
                    "horizon_days": {"type": "integer"},
                    "include_bank_balances": {"type": "boolean"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_top_debtors",
            "description": "Ranking de clientes com maiores valores em atraso ou em aberto no contas a receber.",
            "parameters": {
                "type": "object",
                "properties": {
                    "overdue_only": {"type": "boolean"},
                    "min_overdue_days": {"type": "integer"},
                    "salesperson_name": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_customer_credit",
            "description": "Checagem pre-venda de credito e inadimplencia de um cliente (limite, titulos vencidos, maior atraso e historico).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Nome, CPF/CNPJ ou codigo do cliente"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_invoice_or_bill",
            "description": "Busca direta de fatura/boleto por numero do documento (INV/..., BILL/..., referencia BMsoft).",
            "parameters": {
                "type": "object",
                "properties": {
                    "doc_number": {"type": "string"},
                    "move_type": {"type": "string", "enum": ["all", "out_invoice", "in_invoice", "out_refund", "in_refund"]},
                    "limit": {"type": "integer"},
                },
                "required": ["doc_number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_bank_cash_journals",
            "description": "Lista bancos e caixas ativos da empresa com agencia/conta e saldo contabil (saldo restrito ao financeiro).",
            "parameters": {
                "type": "object",
                "properties": {
                    "journal_type": {"type": "string", "enum": ["all", "bank", "cash"]},
                    "include_balances": {"type": "boolean"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_inactive_customers",
            "description": "Lista clientes ativos que nao compram ha pelo menos X dias, respeitando escopo do vendedor, com filtro opcional de marca/cidade/inadimplencia e ultimos produtos.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days_without_buy": {"type": "integer"},
                    "max_days_without_buy": {"type": "integer"},
                    "min_spent": {"type": "number"},
                    "salesperson_name": {"type": "string"},
                    "city": {"type": "string"},
                    "brand": {"type": "string"},
                    "exclude_delinquent": {"type": "boolean"},
                    "include_last_products": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": ["days_without_buy"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_crm_leads",
            "description": "Consulta oportunidades e leads abertos no CRM (por estagio, vendedor, cliente ou prazo vencido).",
            "parameters": {
                "type": "object",
                "properties": {
                    "only_open": {"type": "boolean"},
                    "salesperson_name": {"type": "string"},
                    "stage_name": {"type": "string"},
                    "partner_name": {"type": "string"},
                    "overdue_deadline_only": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_executive_daily_briefing",
            "description": "Resumo executivo completo do dia e do mes: vendas, top vendedores, contas a receber vencidas/a vencer, contas a pagar e saldo bancario (se permitido).",
            "parameters": {
                "type": "object",
                "properties": {
                    "ref_date": {"type": "string", "description": "YYYY-MM-DD (padrao hoje)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "export_spreadsheet",
            "description": "Gera uma planilha Excel (.xlsx) ou CSV com os dados consultados e retorna o link markdown de download.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Nome do arquivo/relatorio"},
                    "columns": {"type": "array", "items": {"type": "string"}},
                    "rows": {"type": "array", "items": {"type": "array", "items": {}}},
                },
                "required": ["title", "columns", "rows"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "render_chart",
            "description": "Gera um grafico visual (barra, linha ou pizza) em SVG e retorna o markdown da imagem para exibir no chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "chart_type": {"type": "string", "enum": ["bar", "line", "pie"]},
                    "title": {"type": "string"},
                    "labels": {"type": "array", "items": {"type": "string"}},
                    "values": {"type": "array", "items": {"type": "number"}},
                    "unit": {"type": "string", "description": "Ex: R$, un, %"},
                },
                "required": ["chart_type", "title", "labels", "values"],
            },
        },
    },
]

{
    "name": "Somaza - Assistente IA",
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "summary": "Chat de IA interno conectado às vendas, estoque, clientes e financeiro da Somaza.",
    "author": "Somaza",
    "license": "LGPL-3",
    "depends": [
        "base",
        "sale_management",
        "stock",
        "account",
        "ai_connection_openai",
    ],
    "data": [
        "security/ir.model.access.csv",
        "views/ai_chat_views.xml",
    ],
    "application": True,
    "installable": True,
}

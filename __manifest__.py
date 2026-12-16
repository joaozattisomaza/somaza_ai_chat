{
    "name": "Somaza - Assistente IA",
    "version": "18.0.2.0.0",
    "category": "Productivity",
    "summary": "Chat de IA interno conectado às vendas, estoque, clientes, financeiro e CRM da Somaza.",
    "author": "Somaza",
    "license": "LGPL-3",
    "depends": [
        "base",
        "web",
        "sale",
        "purchase",
        "stock",
        "account",
        "ai_connection_openai",
    ],
    "external_dependencies": {
        "python": ["openai"],
    },
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule.xml",
        "views/ai_chat_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "somaza_ai_chat/static/src/components/ai_chat_client.js",
            "somaza_ai_chat/static/src/components/ai_chat_client.xml",
            "somaza_ai_chat/static/src/components/ai_chat_client.css",
        ],
    },
    "application": True,
    "installable": True,
}

/** @odoo-module **/

import { Component, markup, onMounted, onWillStart, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

function escapeHtml(str) {
    return (str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}

function formatMessageHtml(text) {
    let safe = escapeHtml(text);
    // Bold **text**
    safe = safe.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    // Inline code `text`
    safe = safe.replace(/`([^`]+)`/g, "<code>$1</code>");
    // Newlines
    safe = safe.replace(/\n/g, "<br/>");
    return markup(safe);
}

export class SomazaAIChatClient extends Component {
    static template = "somaza_ai_chat.ChatClient";

    setup() {
        this.orm = useService("orm");
        this.messagesEndRef = useRef("messagesEnd");
        this.state = useState({
            chats: [],
            activeChatId: null,
            activeChatName: "Nova Consulta",
            companyName: "",
            modelName: "",
            messages: [],
            input: "",
            loading: false,
            error: "",
        });

        onWillStart(async () => {
            await this.loadChats();
        });

        onMounted(() => {
            this.scrollToBottom();
        });
    }

    scrollToBottom() {
        setTimeout(() => {
            if (this.messagesEndRef.el) {
                this.messagesEndRef.el.scrollIntoView({ behavior: "smooth" });
            }
        }, 50);
    }

    formatHtml(text) {
        return formatMessageHtml(text);
    }

    async loadChats() {
        const chats = await this.orm.searchRead(
            "somaza.ai.chat",
            [],
            ["id", "name", "company_id"],
            { order: "write_date desc, id desc", limit: 50 }
        );
        this.state.chats = chats;
        if (chats.length > 0 && !this.state.activeChatId) {
            await this.selectChat(chats[0].id);
        } else if (chats.length === 0) {
            await this.newChat();
        }
    }

    async selectChat(chatId) {
        this.state.error = "";
        const data = await this.orm.call("somaza.ai.chat", "get_chat_data", [[chatId]]);
        this.state.activeChatId = data.id;
        this.state.activeChatName = data.name;
        this.state.companyName = data.company_name || "";
        this.state.modelName = data.model || "";
        this.state.messages = data.messages || [];
        this.scrollToBottom();
    }

    async newChat() {
        this.state.error = "";
        const [chatId] = await this.orm.create("somaza.ai.chat", [{ name: "Nova Consulta" }]);
        await this.loadChats();
        await this.selectChat(chatId);
    }

    async deleteChat(chatId, ev) {
        ev.stopPropagation();
        await this.orm.unlink("somaza.ai.chat", [chatId]);
        if (this.state.activeChatId === chatId) {
            this.state.activeChatId = null;
            this.state.messages = [];
        }
        await this.loadChats();
    }

    async onKeyDown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey) {
            ev.preventDefault();
            await this.sendMessage();
        }
    }

    async sendMessage(presetText = null) {
        const text = (presetText ?? this.state.input).trim();
        if (!text || this.state.loading) {
            return;
        }
        if (!this.state.activeChatId) {
            await this.newChat();
        }
        this.state.input = "";
        this.state.error = "";
        this.state.messages.push({ id: Date.now(), role: "user", content: text });
        this.state.loading = true;
        this.scrollToBottom();

        try {
            const res = await this.orm.call(
                "somaza.ai.chat",
                "action_ask_api",
                [[this.state.activeChatId], text]
            );
            this.state.activeChatName = res.name;
            this.state.messages = res.messages;
            // Refresh sidebar title
            const idx = this.state.chats.findIndex((c) => c.id === res.id);
            if (idx >= 0) {
                this.state.chats[idx].name = res.name;
            }
        } catch (err) {
            this.state.error = err?.data?.message || err?.message || "Erro ao consultar a IA.";
        } finally {
            this.state.loading = false;
            this.scrollToBottom();
        }
    }
}

registry.category("actions").add("somaza_ai_chat.chat_client", SomazaAIChatClient);

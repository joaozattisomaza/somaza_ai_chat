/** @odoo-module **/

import { Component, markup, onMounted, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

function escapeHtml(str) {
    return (str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function formatMessageHtml(text) {
    let safe = escapeHtml(text).replace(/\u0000/g, "");
    const codeBlocks = [];
    safe = safe.replace(/```[\w]*\n?([\s\S]*?)```/g, (_, body) => {
        const idx = codeBlocks.length;
        codeBlocks.push(`<pre class="somaza-code-block"><code>${body.replace(/\n$/, "")}</code></pre>`);
        return `\u0000CB_${idx}\u0000`;
    });
    safe = safe.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    safe = safe.replace(/^### (.+)\n?/gm, "<h6>$1</h6>");
    safe = safe.replace(/^## (.+)\n?/gm, "<h5>$1</h5>");
    safe = safe.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    safe = safe.replace(/^[\*\-] (.+)$/gm, "• $1");
    safe = safe.replace(/\n/g, "<br/>");
    safe = safe.replace(/\u0000CB_(\d+)\u0000/g, (_, idx) => codeBlocks[Number(idx)] || "");
    return markup(safe);
}

function withFormattedHtml(messages) {
    return (messages || []).map((m) => ({
        ...m,
        html: m.html || formatMessageHtml(m.content),
    }));
}

export class SomazaAIChatClient extends Component {
    static template = "somaza_ai_chat.ChatClient";

    setup() {
        this.orm = useService("orm");
        this.companyService = useService("company");
        this.messagesEndRef = useRef("messagesEnd");
        this.scrollTimer = null;
        this.selectSeq = 0;

        this.state = useState({
            chats: [],
            activeChatId: null,
            activeChatName: "Nova Consulta",
            chatCompanyId: null,
            companyName: this.companyService.currentCompany?.name || "",
            modelName: "",
            messages: [],
            input: "",
            creatingChat: false,
            loadingChatIds: {},
            loadingChat: false,
            sidebarOpen: false,
            error: "",
            currentYear: new Date().getFullYear(),
        });

        onWillStart(async () => {
            await this.loadChats();
        });

        onMounted(() => {
            this.scrollToBottom();
        });

        onWillUnmount(() => {
            if (this.scrollTimer) {
                clearTimeout(this.scrollTimer);
            }
        });
    }

    get companyMismatch() {
        const cur = this.companyService.currentCompany?.id;
        return Boolean(this.state.chatCompanyId && cur && this.state.chatCompanyId !== cur);
    }

    get isActiveLoading() {
        return (
            this.state.creatingChat
            || this.state.loadingChat
            || Boolean(this.state.activeChatId !== null && this.state.loadingChatIds[this.state.activeChatId])
        );
    }

    scrollToBottom() {
        if (this.scrollTimer) {
            clearTimeout(this.scrollTimer);
        }
        this.scrollTimer = setTimeout(() => {
            if (this.messagesEndRef.el) {
                this.messagesEndRef.el.scrollIntoView({ behavior: "smooth" });
            }
        }, 60);
    }

    toggleSidebar() {
        this.state.sidebarOpen = !this.state.sidebarOpen;
    }

    clearError() {
        this.state.error = "";
    }

    async loadChats() {
        try {
            const chats = await this.orm.searchRead(
                "somaza.ai.chat",
                [],
                ["id", "name", "company_id"],
                { order: "write_date desc, id desc", limit: 50 }
            );
            this.state.chats = chats;
            if (chats.length > 0 && !this.state.activeChatId) {
                await this.selectChat(chats[0].id);
            }
        } catch (err) {
            this.state.error = err?.data?.message || err?.message || "Erro ao carregar conversas.";
        }
    }

    async selectChat(chatId) {
        const seq = ++this.selectSeq;
        this.state.error = "";
        this.state.loadingChat = true;
        this.state.messages = [];
        this.state.sidebarOpen = false;
        try {
            const data = await this.orm.call("somaza.ai.chat", "get_chat_data", [[chatId]]);
            if (seq !== this.selectSeq) {
                return;
            }
            this.state.activeChatId = data.id;
            this.state.activeChatName = data.name;
            this.state.chatCompanyId = data.company_id || null;
            this.state.companyName = data.company_name || "";
            this.state.modelName = data.model || "";
            this.state.messages = withFormattedHtml(data.messages);
            this.scrollToBottom();
        } catch (err) {
            if (seq === this.selectSeq) {
                this.state.error = err?.data?.message || err?.message || "Erro ao abrir conversa.";
            }
        } finally {
            if (seq === this.selectSeq) {
                this.state.loadingChat = false;
            }
        }
    }

    startLocalNewChat() {
        this.selectSeq++;
        this.state.loadingChat = false;
        this.state.error = "";
        this.state.activeChatId = null;
        this.state.activeChatName = "Nova Consulta";
        this.state.chatCompanyId = this.companyService.currentCompany?.id || null;
        this.state.companyName = this.companyService.currentCompany?.name || "";
        this.state.messages = [];
        this.state.sidebarOpen = false;
    }

    async deleteChat(chatId, ev) {
        ev.stopPropagation();
        if (!window.confirm("Excluir esta conversa permanentemente?")) {
            return;
        }
        this.selectSeq++;
        delete this.state.loadingChatIds[chatId];
        try {
            await this.orm.unlink("somaza.ai.chat", [chatId]);
            this.state.chats = this.state.chats.filter((c) => c.id !== chatId);
            if (this.state.activeChatId === chatId) {
                this.startLocalNewChat();
            }
        } catch (err) {
            this.state.error = err?.data?.message || err?.message || "Erro ao excluir conversa.";
        }
    }

    async onKeyDown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey) {
            ev.preventDefault();
            await this.sendMessage();
        }
    }

    async sendMessage(presetText = null) {
        const text = (presetText ?? this.state.input).trim();
        if (!text || this.isActiveLoading) {
            return;
        }
        this.state.error = "";
        let targetChatId = this.state.activeChatId;

        if (!targetChatId) {
            const seqBefore = this.selectSeq;
            this.state.creatingChat = true;
            try {
                const [newId] = await this.orm.create("somaza.ai.chat", [{
                    name: "Nova Consulta",
                    company_id: this.companyService.currentCompany?.id || false,
                }]);
                if (seqBefore !== this.selectSeq) {
                    return;
                }
                targetChatId = newId;
                this.state.activeChatId = newId;
                this.state.chatCompanyId = this.companyService.currentCompany?.id || null;
                this.state.companyName = this.companyService.currentCompany?.name || "";
                this.state.chats.unshift({
                    id: newId,
                    name: "Nova Consulta",
                    company_id: [this.state.chatCompanyId, this.state.companyName],
                });
            } catch (err) {
                this.state.error = err?.data?.message || err?.message || "Não foi possível criar a conversa.";
                return;
            } finally {
                this.state.creatingChat = false;
            }
        }

        const tempMsg = { id: `tmp_${Date.now()}`, role: "user", content: text, html: formatMessageHtml(text) };
        this.state.input = "";
        this.state.messages.push(tempMsg);
        this.state.loadingChatIds[targetChatId] = true;
        this.scrollToBottom();

        try {
            const res = await this.orm.call("somaza.ai.chat", "action_ask_api", [[targetChatId], text]);
            const idx = this.state.chats.findIndex((c) => c.id === res.id);
            if (idx >= 0) {
                const [item] = this.state.chats.splice(idx, 1);
                item.name = res.name;
                this.state.chats.unshift(item);
            }
            if (this.state.activeChatId === targetChatId) {
                this.state.activeChatName = res.name;
                this.state.messages = withFormattedHtml(res.messages);
                this.state.modelName = res.model || this.state.modelName;
            }
        } catch (err) {
            if (this.state.activeChatId === targetChatId) {
                this.state.messages = this.state.messages.filter((m) => m.id !== tempMsg.id);
                this.state.input = text;
                this.state.error = err?.data?.message || err?.message || "Erro ao consultar a IA.";
            }
        } finally {
            delete this.state.loadingChatIds[targetChatId];
            this.scrollToBottom();
        }
    }
}

registry.category("actions").add("somaza_ai_chat.chat_client", SomazaAIChatClient);

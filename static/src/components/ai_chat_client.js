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
    const inlineCodes = [];
    const attachments = [];
    safe = safe.replace(/```[^\n]*\n?([\s\S]*?)```/g, (_, body) => {
        const idx = codeBlocks.length;
        codeBlocks.push(`<pre class="somaza-code-block"><code>${body.replace(/\n$/, "")}</code></pre>`);
        return `\u0000CB_${idx}\u0000`;
    });
    safe = safe.replace(/`([^`\n]+)`/g, (_, body) => {
        const idx = inlineCodes.length;
        inlineCodes.push(`<code>${body}</code>`);
        return `\u0000IC_${idx}\u0000`;
    });
    safe = safe.replace(/!\[([^\]]*)\]\((\/web\/content\/\d+)\)/g, (_, alt, url) => {
        const idx = attachments.length;
        attachments.push(`<img class="somaza-chat-img" src="${url}" alt="${alt}" loading="lazy"/>`);
        return `\u0000AT_${idx}\u0000`;
    });
    safe = safe.replace(/\[([^\]]+)\]\((\/web\/content\/\d+(?:\?download=true)?)\)/g, (_, label, url) => {
        const idx = attachments.length;
        attachments.push(`<a class="somaza-download-btn" href="${url}" target="_blank" rel="noopener">&#128206; ${label}</a>`);
        return `\u0000AT_${idx}\u0000`;
    });
    safe = safe.replace(/^### (.+)\n?/gm, "<h6>$1</h6>");
    safe = safe.replace(/^## (.+)\n?/gm, "<h5>$1</h5>");
    safe = safe.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    safe = safe.replace(/^[\*\-] (.+)$/gm, "• $1");
    safe = safe.replace(/\n/g, "<br/>");
    safe = safe.replace(/\u0000AT_(\d+)\u0000/g, (_, idx) => attachments[Number(idx)] || "");
    safe = safe.replace(/\u0000IC_(\d+)\u0000/g, (_, idx) => inlineCodes[Number(idx)] || "");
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
        this.loadingTargetChatId = null;
        this.pendingByChat = {};
        this.onGlobalKeyDown = (ev) => {
            if (ev.key === "Escape" && this.state.sidebarOpen) {
                this.state.sidebarOpen = false;
            }
        };

        this.state = useState({
            chats: [],
            activeChatId: null,
            activeChatName: "Nova Consulta",
            chatCompanyId: null,
            companyName: this.companyService.currentCompany?.name || "",
            modelName: "",
            reasoningEffort: "medium",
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
            window.addEventListener("keydown", this.onGlobalKeyDown);
            this.scrollToBottom();
        });

        onWillUnmount(() => {
            window.removeEventListener("keydown", this.onGlobalKeyDown);
            if (this.scrollTimer) {
                clearTimeout(this.scrollTimer);
            }
        });
    }

    get companyMismatch() {
        const cur = this.companyService.currentCompany?.id;
        return Boolean(this.state.chatCompanyId && cur && this.state.chatCompanyId !== cur);
    }

    get isWaitingAiResponse() {
        return (
            this.state.creatingChat
            || Boolean(this.state.activeChatId !== null && this.state.loadingChatIds[this.state.activeChatId])
        );
    }

    get isActiveLoading() {
        return this.state.loadingChat || this.isWaitingAiResponse;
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
        if (this.state.creatingChat) {
            return;
        }
        const seq = ++this.selectSeq;
        this.loadingTargetChatId = chatId;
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
            this.state.reasoningEffort = data.reasoning_effort || "medium";
            const msgs = withFormattedHtml(data.messages);
            if (this.state.loadingChatIds[chatId] && this.pendingByChat[chatId]) {
                msgs.push(this.pendingByChat[chatId]);
            }
            this.state.messages = msgs;
            this.scrollToBottom();
        } catch (err) {
            if (seq === this.selectSeq) {
                this.state.error = err?.data?.message || err?.message || "Erro ao abrir conversa.";
            }
        } finally {
            if (seq === this.selectSeq) {
                this.state.loadingChat = false;
                this.loadingTargetChatId = null;
            }
        }
    }

    startLocalNewChat() {
        if (this.state.creatingChat) {
            return;
        }
        this.selectSeq++;
        this.loadingTargetChatId = null;
        this.state.loadingChat = false;
        this.state.error = "";
        this.state.activeChatId = null;
        this.state.activeChatName = "Nova Consulta";
        this.state.chatCompanyId = this.companyService.currentCompany?.id || null;
        this.state.companyName = this.companyService.currentCompany?.name || "";
        this.state.reasoningEffort = "medium";
        this.state.messages = [];
        this.state.sidebarOpen = false;
    }

    async deleteChat(chatId, ev) {
        ev.stopPropagation();
        if (this.state.creatingChat) {
            return;
        }
        if (!window.confirm("Excluir esta conversa permanentemente?")) {
            return;
        }
        try {
            await this.orm.unlink("somaza.ai.chat", [chatId]);
            delete this.state.loadingChatIds[chatId];
            delete this.pendingByChat[chatId];
            this.state.chats = this.state.chats.filter((c) => c.id !== chatId);
            if (this.state.activeChatId === chatId || this.loadingTargetChatId === chatId) {
                this.startLocalNewChat();
            }
        } catch (err) {
            this.state.error = err?.data?.message || err?.message || "Erro ao excluir conversa.";
        }
    }

    async onKeyDown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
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
        const selectedEffort = this.state.reasoningEffort || "medium";

        if (!targetChatId) {
            this.state.creatingChat = true;
            try {
                const [newId] = await this.orm.create("somaza.ai.chat", [{
                    name: "Nova Consulta",
                    company_id: this.companyService.currentCompany?.id || false,
                    reasoning_effort: selectedEffort,
                }]);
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
        this.pendingByChat[targetChatId] = tempMsg;
        this.state.input = "";
        this.state.messages.push(tempMsg);
        this.state.loadingChatIds[targetChatId] = true;
        this.scrollToBottom();

        try {
            const res = await this.orm.call("somaza.ai.chat", "action_ask_api", [[targetChatId], text, selectedEffort]);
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
                this.state.reasoningEffort = res.reasoning_effort || selectedEffort;
            }
        } catch (err) {
            const errMsg = err?.data?.message || err?.message || "Erro ao consultar a IA.";
            this.state.error = errMsg;
            if (this.state.activeChatId === targetChatId) {
                this.state.messages = this.state.messages.filter((m) => m.id !== tempMsg.id);
                this.state.input = text;
            }
        } finally {
            delete this.state.loadingChatIds[targetChatId];
            delete this.pendingByChat[targetChatId];
            if (this.state.activeChatId === targetChatId) {
                this.scrollToBottom();
            }
        }
    }
}

registry.category("actions").add("somaza_ai_chat.chat_client", SomazaAIChatClient);

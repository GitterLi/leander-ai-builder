const composer = document.querySelector("#composer");
const promptField = document.querySelector("#prompt");
const sendButton = document.querySelector("#send");
const searchToggle = document.querySelector("#web-search");
const newChatButton = document.querySelector("#new-chat");
const sidebar = document.querySelector("#conversations");
const thread = document.querySelector("#thread");
const messages = document.querySelector("#messages");
const welcome = document.querySelector("#welcome");
const title = document.querySelector("#chat-title");
const status = document.querySelector("#status");
const quotaLabel = document.querySelector("#chat-quota");
const modelTrigger = document.querySelector("#choose-model");
const modelDialog = document.querySelector("#model-dialog");
const modelOptions = document.querySelector("#model-options");
const modelExample = document.querySelector("#model-example");
const modelPricing = document.querySelector("#model-pricing");
const selectedModelLabel = document.querySelector("#selected-model-label");
const activeChatKey = "ai-builder-active-chat";
const outboxPrefix = "ai-builder-pending-job:";
const modelKey = "ai-builder-model";
const numberFormat = new Intl.NumberFormat("zh-CN");
const cnyFormat = new Intl.NumberFormat("zh-CN", {
    style: "currency", currency: "CNY", minimumFractionDigits: 2, maximumFractionDigits: 8,
});

let conversations = [];
let activeId = null;
let activeJob = null;
let loading = false;
let snapshotKey = "";
let snapshotRequest = 0;
let pollTimer;
const submitting = new Set();
let selectedModel = "deepseek-ai/DeepSeek-V4.1-Flash";
let catalog = null;
let quota;
let quotaTimer;
let quotaRequest = 0;

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
}

function externalLink(label, url) {
    try {
        const parsed = new URL(url);
        if (!["http:", "https:"].includes(parsed.protocol)) return node("span", label);
        const anchor = node("a", label);
        anchor.href = parsed.href;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        return anchor;
    } catch {
        return node("span", label);
    }
}

function inlineContent(container, text) {
    const pattern = /\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;
    let offset = 0;
    for (const match of text.matchAll(pattern)) {
        container.append(text.slice(offset, match.index));
        if (match[1]) container.append(node("strong", match[1]));
        else if (match[2]) container.append(node("code", match[2]));
        else container.append(externalLink(match[3], match[4]));
        offset = match.index + match[0].length;
    }
    container.append(text.slice(offset));
}

function splitCells(line) {
    return line.trim().replace(/^\||\|$/g, "").split("|").map(cell => cell.trim());
}

function markdown(container, text) {
    const lines = text.split("\n");
    for (let index = 0; index < lines.length;) {
        const line = lines[index];
        const heading = line.match(/^#{1,6}\s+(.+)$/);
        const list = line.match(/^\s*(?:([-*])|\d+\.)\s+(.+)$/);
        const divider = lines[index + 1];
        if (!line.trim()) {
            index += 1;
        } else if (line.startsWith("```")) {
            const code = [];
            index += 1;
            while (index < lines.length && !lines[index].startsWith("```")) code.push(lines[index++]);
            const block = node("pre");
            block.append(node("code", code.join("\n")));
            container.append(block);
            if (index < lines.length) index += 1;
        } else if (line.includes("|") && divider?.includes("|") &&
                   splitCells(divider).every(cell => /^:?-{3,}:?$/.test(cell))) {
            const wrapper = node("div", undefined, "table-wrap");
            const table = node("table");
            const head = table.createTHead().insertRow();
            for (const cell of splitCells(line)) {
                const th = node("th");
                th.scope = "col";
                inlineContent(th, cell);
                head.append(th);
            }
            const body = table.createTBody();
            index += 2;
            while (lines[index]?.includes("|")) {
                const row = body.insertRow();
                for (const cell of splitCells(lines[index++])) inlineContent(row.insertCell(), cell);
            }
            wrapper.append(table);
            container.append(wrapper);
        } else if (heading) {
            const item = node("h3");
            inlineContent(item, heading[1]);
            container.append(item);
            index += 1;
        } else if (list) {
            const pattern = list[1] ? /^\s*[-*]\s+(.+)$/ : /^\s*\d+\.\s+(.+)$/;
            const items = node(list[1] ? "ul" : "ol");
            for (let match; (match = lines[index]?.match(pattern)); index += 1) {
                const item = node("li");
                inlineContent(item, match[1]);
                items.append(item);
            }
            container.append(items);
        } else {
            const paragraph = node("p");
            inlineContent(paragraph, line);
            container.append(paragraph);
            index += 1;
        }
    }
}

function modelLabel(id) {
    return catalog?.models.find(model => model.id === id)?.label || id;
}

function displayNumber(value) {
    return value == null ? "未返回" : numberFormat.format(value);
}

function turnCost({ model, usage, billing }) {
    if (!usage) return null;
    const tokens = usage.siliconflow?.tokens;
    const search = usage.tavily;
    const details = node("details", undefined, "turn-cost");
    const amount = billing?.total_cny;
    const estimate = amount != null
        ? "本轮约 " + cnyFormat.format(amount)
        : billing?.siliconflow_cny != null
            ? "模型约 " + cnyFormat.format(billing.siliconflow_cny) + "，搜索费用未核实"
            : "本轮费用未估算";
    const credit = search?.credits == null ? "搜索用量未返回"
        : "Tavily " + displayNumber(search.credits) + (search.credits === 1 ? " credit" : " credits");
    details.append(node("summary", [estimate, displayNumber(tokens?.total_tokens) + " tokens", credit].join(" · ")));
    const lines = [];
    if (model) lines.push("模型 " + modelLabel(model));
    if (tokens) {
        let split = "输入 " + displayNumber(tokens.prompt_tokens) + " · 输出 " + displayNumber(tokens.completion_tokens);
        if (tokens.cached_prompt_tokens != null) split += " · 缓存命中 " + displayNumber(tokens.cached_prompt_tokens);
        lines.push(split);
    }
    lines.push("硅基流动 " + (billing?.siliconflow_cny == null
        ? "暂无费用估算"
        : "约 " + cnyFormat.format(billing.siliconflow_cny)) + "（含本轮所有模型调用）");
    if (search) {
        const fee = billing?.tavily_free_quota ? "，免费额度内 ¥0"
            : search.search_requests === 0 ? "，¥0" : "，扣款未核实";
        lines.push("Tavily " + displayNumber(search.search_requests) + " 次搜索" + fee);
    }
    if (usage.pages_read) lines.push("读取 " + displayNumber(usage.pages_read) + " 页，无单独搜索 credit");
    if (billing?.cache_assumed_miss) lines.push("部分调用未返回缓存用量，按未命中估算。");
    if (billing) lines.push("按公开价估算，实际余额和券抵扣以服务商账单为准。");
    const list = node("ul");
    for (const line of lines) list.append(node("li", line));
    details.append(list);
    return details;
}

function message(role, text, sources = [], turn = null) {
    const item = node("div", undefined, "message " + role);
    const bubble = node("div", undefined, "bubble");
    if (role === "user") {
        bubble.append(node("div", text, "message-text"));
    } else {
        markdown(bubble, text);
        if (sources.length) {
            const details = node("details");
            details.append(node("summary", "来源（" + sources.length + "）"));
            const list = node("ul");
            for (const source of sources) {
                const link = node("li");
                link.append(externalLink(source.title || source.url, source.url));
                list.append(link);
            }
            details.append(list);
            bubble.append(details);
        }
        const cost = turn && turnCost(turn);
        if (cost) bubble.append(cost);
    }
    item.append(node("p", role === "user" ? "你" : "助手", "speaker"), bubble);
    messages.append(item);
    welcome.hidden = true;
    return item;
}

function thinking(jobStatus) {
    const item = node("div", undefined, "message assistant");
    const bubble = node("div", undefined, "bubble thinking");
    const dots = node("span", undefined, "dots");
    dots.setAttribute("aria-hidden", "true");
    dots.append(node("span"), node("span"), node("span"));
    bubble.append(dots, node("span", jobStatus === "queued" ? "正在排队…" : "正在思考…"));
    item.append(node("p", "助手", "speaker"), bubble);
    messages.append(item);
    return item;
}

function scrollToLatest() {
    thread.scrollTop = thread.scrollHeight;
}

function updateComposer() {
    promptField.style.height = "auto";
    promptField.style.height = Math.min(promptField.scrollHeight, 160) + "px";
    sendButton.disabled = loading || quota === undefined || quota?.remaining === 0 || quota?.network_blocked ||
        submitting.has(activeId) || isActive(activeJob) || !promptField.value.trim();
}

function isActive(job) {
    return job?.status === "queued" || job?.status === "running";
}

function setActive(id) {
    activeId = id;
    try {
        sessionStorage.setItem(activeChatKey, id ?? "");
        if (id) localStorage.setItem(activeChatKey, id);
    } catch {
        // Browsers can disable session storage.
    }
    const address = new URL(window.location.href);
    if (id) address.searchParams.set("chat", id);
    else address.searchParams.delete("chat");
    window.history.replaceState(null, "", address);
    renderSidebar();
}

function renderSidebar() {
    const match = conversations.find(conversation => conversation.id === activeId);
    title.textContent = match?.title || "新对话";
    sidebar.replaceChildren();
    if (!conversations.length) {
        sidebar.append(node("p", "还没有对话", "no-history"));
        return;
    }
    for (const conversation of conversations) {
        const button = node("button", conversation.title, "conversation");
        button.type = "button";
        button.title = conversation.title;
        if (conversation.active) {
            button.classList.add("working");
            button.title = conversation.title + " · 后台处理中";
            button.setAttribute("aria-label", button.title);
        }
        if (conversation.id === activeId) button.setAttribute("aria-current", "true");
        button.addEventListener("click", () => openConversation(conversation.id));
        sidebar.append(button);
    }
}

async function api(path, options = {}) {
    const response = await fetch(path, { cache: "no-store", ...options });
    const data = await response.json();
    if (!response.ok) {
        const detail = typeof data.detail === "string" ? data.detail : data.detail?.message;
        const error = new Error(detail || "请求失败，请重试。");
        error.status = response.status;
        throw error;
    }
    return data;
}

async function refreshQuota() {
    const request = ++quotaRequest;
    const latest = await api("/chat/quota");
    if (request !== quotaRequest) return;
    quota = latest;
    clearTimeout(quotaTimer);
    quotaLabel.hidden = quota === null;
    if (quota !== null) {
        if (quota.network_blocked) {
            quotaLabel.textContent = "当前网络今日免费额度已用完 · 北京时间 00:00 恢复";
        } else if (quota.remaining === 0) {
            quotaLabel.textContent = "今日免费体验已用完 · 北京时间 00:00 恢复";
        } else {
            quotaLabel.textContent = `今日免费体验剩余 ${quota.remaining} / ${quota.limit} 次 · 北京时间 00:00 刷新`;
        }
        quotaLabel.classList.toggle("exhausted", quota.network_blocked || quota.remaining === 0);
        const untilReset = Date.parse(quota.resets_at) - Date.now();
        quotaTimer = setTimeout(() => refreshQuota().catch(() => {}), Math.max(1000, untilReset + 1000));
    }
    updateComposer();
}

async function loadModelCatalog() {
    if (catalog) return;
    catalog = await api("/chat/models");
    let saved = null;
    try {
        saved = localStorage.getItem(modelKey);
    } catch {
        // The default model is still available when storage is blocked.
    }
    selectedModel = catalog.models.some(model => model.id === saved) ? saved : catalog.default_model;
    selectedModelLabel.textContent = modelLabel(selectedModel);
}

function formatRates(rate) {
    let text = "输入 " + cnyFormat.format(rate.input) + " / 输出 " + cnyFormat.format(rate.output);
    if (rate.cached_input != null) text += " / 缓存命中 " + cnyFormat.format(rate.cached_input);
    return text;
}

function modelSample(model) {
    const sample = rate => cnyFormat.format(
        (catalog.example_input_tokens * Number(rate.input) + catalog.example_output_tokens * Number(rate.output)) / 1_000_000
    );
    return model.overnight_rate ? sample(model.overnight_rate) + "–" + sample(model.rate) : sample(model.rate);
}

function renderModelOptions() {
    modelExample.textContent =
        "按输入 " + displayNumber(catalog.example_input_tokens) + "、输出 " +
        displayNumber(catalog.example_output_tokens) + " tokens 比较单次费用。例子按无缓存、不联网估算。";
    modelPricing.replaceChildren(
        node("span", "单价为每百万 tokens。价格核对于 " + catalog.checked_on + " · "),
        externalLink("硅基流动官方价目", catalog.pricing_url),
    );
    modelOptions.replaceChildren();
    for (const model of catalog.models) {
        const card = node("button", undefined, "model-option");
        card.type = "button";
        card.setAttribute("aria-pressed", model.id === selectedModel);
        const heading = node("span", undefined, "model-heading");
        const price = node("span", undefined, "model-price");
        price.append(node("b", model.tier + " · "), node("span", modelSample(model)));
        heading.append(node("strong", model.label), price);
        card.append(
            heading, node("span", model.strength, "model-strength"),
            node("span", formatRates(model.rate) + (model.overnight_rate ? "（常规）" : ""), "model-rate"),
        );
        if (model.overnight_rate) {
            card.append(node("span", "北京时间 02:00–08:00 · " + formatRates(model.overnight_rate), "model-rate"));
        }
        card.addEventListener("click", () => {
            selectedModel = model.id;
            selectedModelLabel.textContent = model.label;
            try {
                localStorage.setItem(modelKey, model.id);
            } catch {
                // The selection still applies to this tab.
            }
            modelDialog.close();
        });
        modelOptions.append(card);
    }
}

modelTrigger.addEventListener("click", async () => {
    modelDialog.showModal();
    modelExample.textContent = "正在读取模型和价格…";
    try {
        await loadModelCatalog();
        renderModelOptions();
    } catch {
        modelExample.textContent = "暂时无法读取模型列表，关闭后可以重试。";
    }
});

async function refreshSidebar() {
    const latest = await api("/conversations");
    if (JSON.stringify(latest) !== JSON.stringify(conversations) || !sidebar.childElementCount) {
        conversations = latest;
        renderSidebar();
    }
}

function renderSnapshot({ turns, job }) {
    const key = JSON.stringify([activeId, turns.length, job?.id, job?.status, job?.error]);
    activeJob = job;
    if (snapshotKey !== key) {
        snapshotKey = key;
        messages.replaceChildren();
        welcome.hidden = turns.length > 0;
        for (const turn of turns) {
            message("user", turn.question);
            message("assistant", turn.answer, turn.sources, turn);
        }
        if (isActive(job)) {
            message("user", job.question);
            thinking(job.status);
        } else if (job?.status === "failed") {
            message("user", job.question);
            const failed = node("div", undefined, "message assistant");
            const retry = node("button", "重新发送", "retry-message");
            retry.type = "button";
            retry.addEventListener("click", () => {
                promptField.value = job.question;
                updateComposer();
                promptField.focus();
            });
            failed.append(node("p", job.error || "后台任务失败。", "status"), retry);
            messages.append(failed);
        }
        scrollToLatest();
    }
    updateComposer();
}

async function loadSnapshot(id) {
    const request = ++snapshotRequest;
    const snapshot = await api("/conversations/" + encodeURIComponent(id) + "/state");
    if (activeId === id && request === snapshotRequest) {
        const released = isActive(activeJob) && snapshot.job?.status === "failed";
        renderSnapshot(snapshot);
        if (released) await refreshQuota().catch(() => {});
    }
}

function pollProgress() {
    clearTimeout(pollTimer);
    if (isActive(activeJob) || conversations.some(conversation => conversation.active)) {
        pollTimer = setTimeout(updateProgress, 1400);
    }
}

async function updateProgress() {
    const id = activeId;
    const hadActiveJob = isActive(activeJob);
    try {
        await refreshSidebar();
        if (id && id === activeId && !submitting.has(id) &&
            (hadActiveJob || conversations.find(item => item.id === id)?.active)) {
            await loadSnapshot(id);
        }
    } catch {
        // Keep the last known task state while the connection is unavailable.
    } finally {
        pollProgress();
    }
}

async function openConversation(id) {
    if (id === activeId && loading) return;
    const switched = id !== activeId;
    if (switched) {
        setActive(id);
        activeJob = null;
        snapshotKey = "";
        messages.replaceChildren();
        welcome.hidden = true;
        promptField.value = "";
    }
    loading = true;
    updateComposer();
    status.textContent = "正在读取会话…";
    try {
        await loadSnapshot(id);
        if (id === activeId) status.textContent = "";
    } catch (error) {
        if (id === activeId) status.textContent = error.message;
    } finally {
        if (id === activeId) {
            loading = false;
            updateComposer();
        }
        pollProgress();
    }
}

function rememberSubmission(payload) {
    try {
        localStorage.setItem(outboxPrefix + payload.job_id, JSON.stringify(payload));
    } catch {
        // Backend execution does not depend on browser storage.
    }
}

function forgetSubmission(id) {
    try {
        localStorage.removeItem(outboxPrefix + id);
    } catch {
        // Storage may be disabled.
    }
}

async function submitJob(payload) {
    const body = JSON.stringify(payload);
    try {
        const job = await api("/chat/jobs", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body,
            keepalive: new TextEncoder().encode(body).length < 60_000,
        });
        forgetSubmission(payload.job_id);
        return job;
    } catch (error) {
        if (error.status >= 400 && error.status < 500) forgetSubmission(payload.job_id);
        throw error;
    }
}

async function restoreSubmissions() {
    let pending = [];
    try {
        pending = Object.keys(localStorage).filter(key => key.startsWith(outboxPrefix))
            .map(key => JSON.parse(localStorage.getItem(key)));
    } catch {
        return;
    }
    const results = await Promise.allSettled(pending.map(payload => submitJob(payload)));
    if (results.some(result => result.status === "rejected" && !(result.reason.status < 500))) {
        status.textContent = "有消息的提交状态暂时无法确认。";
    }
}

async function sendPrompt(event) {
    event.preventDefault();
    const text = promptField.value.trim();
    if (!text || sendButton.disabled) return;
    const id = activeId || crypto.randomUUID();
    const payload = {
        job_id: crypto.randomUUID(), conversation_id: id, question: text,
        model: selectedModel, use_web_search: searchToggle.checked,
    };
    rememberSubmission(payload);
    submitting.add(id);
    if (!conversations.some(item => item.id === id)) conversations.unshift({ id, title: text, active: true });
    setActive(id);
    status.textContent = "";
    promptField.value = "";
    activeJob = { id: payload.job_id, question: text, status: "queued" };
    const outgoing = message("user", text);
    const pending = thinking("queued");
    updateComposer();
    scrollToLatest();
    try {
        const job = await submitJob(payload);
        if (id === activeId) activeJob = job;
    } catch (error) {
        if (id === activeId) {
            pending.remove();
            outgoing.remove();
            activeJob = null;
            welcome.hidden = messages.childElementCount > 0;
            if (error.status >= 400 && error.status < 500 && !promptField.value.trim()) {
                promptField.value = text;
            }
            status.textContent = error.status
                ? error.message
                : "暂时无法确认提交结果。重新打开聊天页后会自动检查这条任务。";
        }
    } finally {
        await refreshQuota().catch(() => {});
        submitting.delete(id);
        if (id === activeId) updateComposer();
        const updates = [refreshSidebar()];
        if (id === activeId) updates.push(loadSnapshot(id));
        await Promise.allSettled(updates);
        pollProgress();
    }
}

newChatButton.addEventListener("click", () => {
    setActive(null);
    activeJob = null;
    snapshotKey = "";
    loading = false;
    snapshotRequest += 1;
    messages.replaceChildren();
    welcome.hidden = false;
    status.textContent = "";
    promptField.value = "";
    updateComposer();
    promptField.focus();
});
for (const suggestion of document.querySelectorAll("[data-prompt]")) {
    suggestion.addEventListener("click", () => {
        promptField.value = suggestion.dataset.prompt;
        updateComposer();
        promptField.focus();
    });
}
promptField.addEventListener("input", updateComposer);
promptField.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        if (!sendButton.disabled) composer.requestSubmit();
    }
});
composer.addEventListener("submit", sendPrompt);

async function init() {
    loading = true;
    updateComposer();
    loadModelCatalog().catch(() => {});
    let requested = new URLSearchParams(location.search).get("chat");
    if (requested === null) {
        try {
            requested = sessionStorage.getItem(activeChatKey) ?? localStorage.getItem(activeChatKey);
        } catch {
            // Fall back to the most recent conversation.
        }
    }
    try {
        await refreshQuota();
        await restoreSubmissions();
        await Promise.all([refreshSidebar(), refreshQuota()]);
    } catch {
        status.textContent = quota === undefined ? "暂时无法读取体验额度，请刷新重试。" : "无法加载会话历史。";
    } finally {
        loading = false;
        updateComposer();
    }
    const selected = requested === "" ? null : conversations.find(item => item.id === requested) || conversations[0];
    if (selected) await openConversation(selected.id);
    else pollProgress();
}

document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && quota !== undefined) {
        refreshQuota().catch(() => {});
        if (activeId && !submitting.has(activeId)) loadSnapshot(activeId).catch(() => {});
        updateProgress();
    }
});

init();

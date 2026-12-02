const state = {
    user: null,
    homeworks: [],
    currentHw: null,
    search: "",
    statusFilter: "all",
    subjectFilter: "all",
};

const qs = (id) => document.getElementById(id);

function showToast(message, type = "info") {
    const box = qs("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => el.remove(), 3800);
}

async function api(url, options = {}) {
    const resp = await fetch(url, options);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.ok === false) {
        throw new Error(data.error || `Ошибка запроса (${resp.status})`);
    }
    return data;
}

function initTheme() {
    const saved = localStorage.getItem("journal_theme") || "dark";
    document.documentElement.setAttribute("data-theme", saved);
}

function toggleTheme() {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("journal_theme", next);
}

function switchTab(tabName) {
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
    document.querySelectorAll(".side-link, .mobile-nav-btn").forEach((b) => b.classList.remove("active"));
    qs(`tab-${tabName}`)?.classList.remove("hidden");
    document.querySelectorAll(`.side-link[data-tab="${tabName}"], .mobile-nav-btn[data-tab="${tabName}"]`)
        .forEach((b) => b.classList.add("active"));
    qs("sidebar")?.classList.remove("open");
    if (tabName === "history") loadHistory();
}
window.switchTab = switchTab;

window.applyPreset = (url, model) => {
    qs("ai-base-url").value = url;
    qs("ai-model").value = model;
    showToast(`Выбран пресет: ${model}`, "info");
};

async function checkSession() {
    try {
        const me = await api("/api/me");
        if (!me.authenticated) {
            qs("auth-view").classList.remove("hidden");
            qs("app-shell").classList.add("hidden");
            return;
        }
        state.user = me;
        qs("auth-view").classList.add("hidden");
        qs("app-shell").classList.remove("hidden");
        qs("sidebar-fullname").textContent = me.full_name || me.username;
        qs("sidebar-group").textContent = me.group_name || "Journal Top Academy";
        qs("sidebar-avatar").textContent = (me.full_name || me.username || "S")[0].toUpperCase();
        qs("mode-badge").textContent = me.demo_mode ? "Демо-режим" : "Journal Online";
        qs("ai-model-badge").textContent = me.ai.model || "AI";
        qs("ai-base-url").value = me.ai.base_url || "";
        qs("ai-model").value = me.ai.model || "";
        qs("key-status-text").textContent = me.ai.has_api_key ? "API-ключ сохранён" : "API-ключ не задан";
        await loadHomeworks();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function loadHomeworks(force = false) {
    const statusParam = qs("api-status-filter")?.value || "";
    const params = new URLSearchParams();
    if (statusParam) params.set("status", statusParam);
    if (force) params.set("force", "1");
    const q = params.toString();
    const url = q ? `/api/homeworks?${q}` : "/api/homeworks";
    const btn = qs("refresh-hw-btn");
    if (btn) {
        btn.disabled = true;
        btn.textContent = force ? "Синхронизация..." : "Загрузка...";
    }
    try {
        const res = await api(url);
        state.homeworks = res.items || [];
        populateSubjectFilter();
        renderAll();
    } catch (err) {
        showToast(err.message, "error");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = "Обновить ДЗ";
        }
    }
}

function populateSubjectFilter() {
    const sel = qs("filter-subject");
    const prev = sel.value;
    const subjects = [...new Set(state.homeworks.map((h) => h.subject))];
    sel.innerHTML = `<option value="all">Все предметы</option>` +
        subjects.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
    if (subjects.includes(prev)) sel.value = prev;
}

function getFilteredHomeworks() {
    const q = state.search.trim().toLowerCase();
    return state.homeworks.filter((h) => {
        if (state.statusFilter !== "all" && h.status_label !== state.statusFilter) return false;
        if (state.subjectFilter !== "all" && h.subject !== state.subjectFilter) return false;
        if (q && !`${h.subject} ${h.theme} ${h.description}`.toLowerCase().includes(q)) return false;
        return true;
    });
}

function renderAll() {
    const total = state.homeworks.length;
    const pending = state.homeworks.filter((h) => h.status_label === "Текущее").length;
    const review = state.homeworks.filter((h) => h.status_label === "На проверке").length;
    const overdue = state.homeworks.filter((h) => h.status_label === "Просрочено").length;
    const done = state.homeworks.filter((h) => h.status_label === "Проверено").length;

    qs("kpi-pending").textContent = pending;
    qs("kpi-review").textContent = review;
    qs("kpi-overdue").textContent = overdue;
    qs("kpi-done").textContent = done;
    qs("nav-active-count").textContent = pending + overdue;
    if (qs("mobile-nav-count")) qs("mobile-nav-count").textContent = pending + overdue;

    const pct = (v) => (total ? `${Math.round((v / total) * 100)}%` : "0%");
    qs("bar-pending").style.width = pct(pending);
    qs("bar-review").style.width = pct(review);
    qs("bar-overdue").style.width = pct(overdue);
    qs("bar-done").style.width = pct(done);

    renderDashboardRecent();
    renderHomeworkTable();
}

window.downloadTask = async (hwId) => {
    try {
        const resp = await fetch(`/api/homeworks/${hwId}/download-task`);
        if (!resp.ok) {
            const errData = await resp.json().catch(() => ({}));
            throw new Error(errData.error || `Ошибка скачивания (${resp.status})`);
        }
        const blob = await resp.blob();
        const cd = resp.headers.get("Content-Disposition") || "";
        let filename = `homework_${hwId}`;
        const utfMatch = cd.match(/filename\*=UTF-8''([^;]+)/i);
        const plainMatch = cd.match(/filename="?([^";]+)"?/i);
        if (utfMatch && utfMatch[1]) filename = decodeURIComponent(utfMatch[1]);
        else if (plainMatch && plainMatch[1]) filename = plainMatch[1];

        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        showToast(`Файл ${filename} скачан`, "success");
    } catch (err) {
        showToast(err.message, "error");
    }
};

function renderDashboardRecent() {
    const container = qs("dashboard-recent-list");
    const active = state.homeworks.filter((h) => h.status_label === "Текущее" || h.status_label === "Просрочено");
    const items = (active.length ? active : state.homeworks).slice(0, 5);
    if (!items.length) {
        container.innerHTML = `<p class="text-muted">Домашние задания не найдены.</p>`;
        return;
    }
    container.innerHTML = items.map((h) => `
        <div class="hw-item">
            <div>
                <div class="hw-item-title">${escapeHtml(h.subject)} — ${escapeHtml(h.theme)}</div>
                <div class="text-muted">Срок: ${escapeHtml(h.deadline)} | Статус: <span class="badge badge-${h.status_badge}">${escapeHtml(h.status_label)}</span>${h.has_draft ? ' <span class="badge badge-warning">Черновик AI</span>' : ""}</div>
            </div>
            <div class="footer-right">
                <button class="btn btn-soft btn-sm" onclick="downloadTask(${h.id})">Скачать ДЗ</button>
                <button class="btn btn-primary btn-sm" onclick="openHwModal(${h.id})">Открыть</button>
            </div>
        </div>
    `).join("");
}

function renderHomeworkTable() {
    const tbody = qs("hw-table-body");
    const items = getFilteredHomeworks();
    if (!items.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="text-muted">Нет заданий по выбранным фильтрам.</td></tr>`;
        return;
    }
    tbody.innerHTML = items.map((h) => `
        <tr>
            <td>#${h.id}</td>
            <td><strong>${escapeHtml(h.subject)}</strong></td>
            <td>${escapeHtml(h.theme)}</td>
            <td>${escapeHtml(h.deadline)}</td>
            <td>
                <span class="badge badge-${h.status_badge}">${escapeHtml(h.status_label)}</span>
                ${h.has_draft ? '<span class="badge badge-warning">Черновик</span>' : ""}
            </td>
            <td>${h.mark !== null ? `<strong>${escapeHtml(String(h.mark))}</strong>` : "—"}</td>
            <td class="text-right">
                <button class="btn btn-soft btn-sm" onclick="downloadTask(${h.id})">Скачать ДЗ</button>
                <button class="btn btn-primary btn-sm" onclick="openHwModal(${h.id})">Решить / Сдать</button>
            </td>
        </tr>
    `).join("");
}

window.openHwModal = (hwId) => {
    const hw = state.homeworks.find((h) => h.id === hwId);
    if (!hw) return;
    state.currentHw = hw;
    qs("modal-subject").textContent = hw.subject;
    qs("modal-theme").textContent = hw.theme;
    qs("modal-id").textContent = `#${hw.id}`;
    qs("modal-deadline").textContent = hw.deadline;
    qs("modal-description").textContent = hw.description;
    qs("solution-editor").value = hw.draft_solution || "";
    qs("solution-filename").value = hw.draft_filename || `hw_${hw.id}.txt`;
    qs("custom-upload-file").value = "";
    if (qs("report-student-name")) {
        const savedAuthor = localStorage.getItem("journal_report_author") || "";
        const fallbackAuthor = state.user?.demo_mode ? "Тычинин В.А." : (state.user?.full_name || "Тычинин В.А.");
        qs("report-student-name").value = savedAuthor || fallbackAuthor;
    }
    if (qs("zip-entry-wrap")) qs("zip-entry-wrap").classList.add("hidden");
    if (qs("zip-entry-select")) qs("zip-entry-select").innerHTML = '<option value="">Весь архив целиком (.zip)</option>';
    if (qs("ai-photo-files")) qs("ai-photo-files").value = "";
    qs("modal-att-preview-wrap").classList.add("hidden");
    qs("modal-att-preview").textContent = "";

    if (hw.mark !== null) {
        qs("modal-mark").textContent = hw.mark;
        qs("modal-mark-wrap").classList.remove("hidden");
    } else {
        qs("modal-mark-wrap").classList.add("hidden");
    }

    if (hw.teacher_comment) {
        qs("modal-teacher-comment").textContent = `Комментарий преподавателя: ${hw.teacher_comment}`;
        qs("modal-teacher-comment").classList.remove("hidden");
    } else {
        qs("modal-teacher-comment").classList.add("hidden");
    }

    if (hw.file_url) {
        qs("att-status-badge").className = "badge badge-primary";
        qs("att-status-badge").textContent = "Файл в Journal";
        qs("att-filename").textContent = "Нажмите кнопку слева — файл скачается и откроется для AI";
    } else {
        qs("att-status-badge").className = "badge badge-soft";
        qs("att-status-badge").textContent = "Только текст";
        qs("att-filename").textContent = "Вложения нет (скачается .txt с условием)";
    }

    qs("hw-modal").classList.remove("hidden");
};

async function solveCurrentHomework() {
    const hw = state.currentHw;
    if (!hw) return;
    const btn = qs("ai-solve-btn");
    btn.disabled = true;
    btn.textContent = "Генерация...";
    try {
        const photoInput = qs("ai-photo-files");
        const photos = photoInput && photoInput.files ? Array.from(photoInput.files) : [];
        let res;
        if (photos.length > 0) {
            const fd = new FormData();
            fd.append("subject", hw.subject);
            fd.append("theme", hw.theme);
            fd.append("description", hw.description);
            fd.append("file_url", hw.file_url || "");
            fd.append("cover_image", hw.cover_image || "");
            fd.append("mode", qs("ai-solve-mode").value);
            fd.append("extra_instructions", qs("ai-extra-instructions").value);
            fd.append("filename", qs("solution-filename").value);
            photos.forEach((f) => fd.append("images", f));
            res = await api(`/api/homeworks/${hw.id}/solve`, { method: "POST", body: fd });
        } else {
            res = await api(`/api/homeworks/${hw.id}/solve`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    subject: hw.subject,
                    theme: hw.theme,
                    description: hw.description,
                    file_url: hw.file_url,
                    cover_image: hw.cover_image || "",
                    mode: qs("ai-solve-mode").value,
                    extra_instructions: qs("ai-extra-instructions").value,
                    filename: qs("solution-filename").value,
                }),
            });
        }
        qs("solution-editor").value = res.solution;
        showToast("AI-решение сгенерировано и сохранено", "success");
        await loadHomeworks();
    } catch (err) {
        showToast(err.message, "error");
    } finally {
        btn.disabled = false;
        btn.textContent = "Решить с AI";
    }
}

async function saveCurrentDraft() {
    const hw = state.currentHw;
    if (!hw) return;
    try {
        await api(`/api/homeworks/${hw.id}/save-draft`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                subject: hw.subject,
                theme: hw.theme,
                solution: qs("solution-editor").value,
                filename: qs("solution-filename").value,
            }),
        });
        showToast("Черновик сохранён", "success");
        await loadHomeworks();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function deleteCurrentDraft() {
    const hw = state.currentHw;
    if (!hw) return;
    try {
        await api(`/api/homeworks/${hw.id}/draft`, { method: "DELETE" });
        qs("solution-editor").value = "";
        hw.draft_solution = "";
        hw.has_draft = false;
        showToast("Черновик удалён", "info");
        await loadHomeworks();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function submitCurrentHomework(submitMode) {
    const hw = state.currentHw;
    if (!hw) return;
    const customFile = qs("custom-upload-file").files[0];
    const zipEntry = qs("zip-entry-select")?.value || "";
    try {
        if (submitMode === "docx") {
            await api(`/api/homeworks/${hw.id}/submit`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    submit_mode: "docx",
                    answer_text: "Практическая работа во вложенном файле .docx.",
                }),
            });
        } else if (submitMode === "file" && customFile) {
            const fd = new FormData();
            fd.append("submit_mode", "file");
            fd.append("answer_text", qs("solution-editor").value || "Решение во вложенном файле.");
            fd.append("zip_entry", zipEntry);
            fd.append("file", customFile);
            await api(`/api/homeworks/${hw.id}/submit`, { method: "POST", body: fd });
        } else {
            await api(`/api/homeworks/${hw.id}/submit`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    submit_mode: submitMode,
                    answer_text: qs("solution-editor").value,
                    filename: qs("solution-filename").value,
                    zip_entry: zipEntry,
                }),
            });
        }
        showToast("Домашнее задание отправлено!", "success");
        qs("hw-modal").classList.add("hidden");
        await loadHomeworks();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function loadHistory() {
    const box = qs("history-list");
    try {
        const res = await api("/api/history");
        const items = res.items || [];
        if (!items.length) {
            box.innerHTML = `<p class="text-muted">Журнал действий пока пуст.</p>`;
            return;
        }
        box.innerHTML = items.map((item) => `
            <div class="timeline-item">
                <div>
                    <strong>${escapeHtml(item.action)}</strong> ${item.hw_id ? `<span class="badge badge-soft">#${item.hw_id}</span>` : ""}
                    <div class="text-muted">${escapeHtml(item.details)}</div>
                </div>
                <span class="text-muted">${escapeHtml(item.created_at)}</span>
            </div>
        `).join("");
    } catch (err) {
        box.innerHTML = `<p class="text-muted">${escapeHtml(err.message)}</p>`;
    }
}

function escapeHtml(str) {
    return String(str ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    checkSession();

    qs("login-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        qs("login-error").classList.add("hidden");
        const btn = qs("login-btn");
        btn.disabled = true;
        try {
            await api("/api/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    username: qs("login-username").value,
                    password: qs("login-password").value,
                }),
            });
            await checkSession();
        } catch (err) {
            qs("login-error").textContent = err.message;
            qs("login-error").classList.remove("hidden");
        } finally {
            btn.disabled = false;
        }
    });

    qs("demo-login-btn").addEventListener("click", async () => {
        try {
            await api("/api/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ demo: true }),
            });
            await checkSession();
        } catch (err) {
            showToast(err.message, "error");
        }
    });

    qs("logout-btn").addEventListener("click", async () => {
        await api("/api/logout", { method: "POST" });
        state.user = null;
        await checkSession();
    });

    qs("theme-toggle-btn").addEventListener("click", toggleTheme);
    qs("mobile-menu-btn").addEventListener("click", () => qs("sidebar").classList.toggle("open"));
    document.querySelectorAll(".side-link").forEach((b) => {
        b.addEventListener("click", () => switchTab(b.dataset.tab));
    });

    qs("global-search").addEventListener("input", (e) => {
        state.search = e.target.value;
        renderHomeworkTable();
    });
    qs("filter-status").addEventListener("change", (e) => {
        state.statusFilter = e.target.value;
        renderHomeworkTable();
    });
    qs("filter-subject").addEventListener("change", (e) => {
        state.subjectFilter = e.target.value;
        renderHomeworkTable();
    });
    qs("api-status-filter").addEventListener("change", () => loadHomeworks(true));
    qs("refresh-hw-btn").addEventListener("click", () => loadHomeworks(true));
    qs("refresh-history-btn").addEventListener("click", loadHistory);

    qs("ai-settings-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            const res = await api("/api/settings/ai", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    base_url: qs("ai-base-url").value,
                    model: qs("ai-model").value,
                    api_key: qs("ai-api-key").value,
                }),
            });
            qs("ai-api-key").value = "";
            qs("ai-model-badge").textContent = res.model;
            qs("key-status-text").textContent = res.has_api_key ? "API-ключ сохранён" : "API-ключ не задан";
            showToast("Настройки AI сохранены", "success");
        } catch (err) {
            showToast(err.message, "error");
        }
    });

    qs("close-modal-btn").addEventListener("click", () => qs("hw-modal").classList.add("hidden"));
    qs("ai-solve-btn").addEventListener("click", solveCurrentHomework);
    qs("save-draft-btn").addEventListener("click", saveCurrentDraft);
    qs("delete-draft-btn").addEventListener("click", deleteCurrentDraft);
    qs("submit-text-btn").addEventListener("click", () => submitCurrentHomework("text"));
    qs("submit-file-btn").addEventListener("click", () => submitCurrentHomework("file"));
    qs("submit-docx-btn").addEventListener("click", () => submitCurrentHomework("docx"));

    qs("custom-upload-file").addEventListener("change", async (e) => {
        const hw = state.currentHw;
        const file = e.target.files?.[0];
        const wrap = qs("zip-entry-wrap");
        const sel = qs("zip-entry-select");
        if (!hw || !file || !file.name.toLowerCase().endsWith(".zip")) {
            wrap.classList.add("hidden");
            sel.innerHTML = '<option value="">Весь архив целиком (.zip)</option>';
            return;
        }
        const fd = new FormData();
        fd.append("file", file);
        try {
            const res = await api(`/api/homeworks/${hw.id}/inspect-zip`, { method: "POST", body: fd });
            if (res.is_zip && res.entries?.length) {
                sel.innerHTML = '<option value="">Весь архив целиком (.zip)</option>' +
                    res.entries.map((name) => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`).join("");
                wrap.classList.remove("hidden");
                showToast(`Найдено файлов в ZIP: ${res.entries.length}`, "info");
            }
        } catch (err) {
            showToast(err.message, "error");
        }
    });

    qs("download-sol-btn").addEventListener("click", async () => {
        if (!state.currentHw) return;
        await saveCurrentDraft();
        window.location.href = `/api/homeworks/${state.currentHw.id}/download-solution`;
    });

    qs("generate-docx-btn").addEventListener("click", async () => {
        const hw = state.currentHw;
        if (!hw) return;
        const btn = qs("generate-docx-btn");
        btn.disabled = true;
        btn.textContent = "Генерация .docx...";
        const studentAuthor = (qs("report-student-name")?.value || "").trim() || (state.user?.demo_mode ? "Тычинин В.А." : (state.user?.full_name || "Тычинин В.А."));
        localStorage.setItem("journal_report_author", studentAuthor);
        try {
            const res = await api(`/api/homeworks/${hw.id}/generate-docx`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    subject: hw.subject,
                    theme: hw.theme,
                    description: hw.description,
                    file_url: hw.file_url || "",
                    student_name: studentAuthor,
                    solution_text: qs("solution-editor").value,
                }),
            });
            showToast(`Готово: ${res.filename} (${res.tasks_count} задач, ${res.images_count} картинок)`, "success");
            window.location.href = `/api/homeworks/${hw.id}/download-docx?t=${Date.now()}`;
        } catch (err) {
            showToast(err.message, "error");
        } finally {
            btn.disabled = false;
            btn.textContent = "Отчёт .docx (с картинками)";
        }
    });

    qs("download-task-btn").addEventListener("click", async () => {
        const hw = state.currentHw;
        if (!hw) return;
        const btn = qs("download-task-btn");
        btn.disabled = true;
        btn.textContent = "Скачивание...";
        try {
            await window.downloadTask(hw.id);
            if (hw.file_url) {
                const res = await api(`/api/homeworks/${hw.id}/download`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ file_url: hw.file_url }),
                });
                if (res.downloaded) {
                    qs("att-status-badge").className = "badge badge-success";
                    qs("att-status-badge").textContent = "Готово для AI";
                    qs("att-filename").textContent = `${res.filename}` + (res.images_count ? ` (+${res.images_count} фото)` : "");
                    if (res.preview) {
                        qs("modal-att-preview").textContent = res.preview;
                        qs("modal-att-preview-wrap").classList.remove("hidden");
                    }
                }
            }
        } finally {
            btn.disabled = false;
            btn.textContent = "Скачать ДЗ и загрузить в AI";
        }
    });
});

// ==========================================
// KRYVION PRELOADER, MOTION & PWA BOOTSTRAP
// ==========================================
(function initKryvionMotion() {
    const preloader = qs("preloader");
    const badges = [qs("loader-badge-1"), qs("loader-badge-2"), qs("loader-badge-3")];
    const connectors = [qs("loader-conn-1"), qs("loader-conn-2")];
    const letters = Array.from(document.querySelectorAll("#loader-letters .loader-letter"));
    const loaderSub = qs("loader-sub");
    const progressBar = qs("loader-progress-bar");
    const percentEl = qs("loader-percent");
    const stageLabelEl = qs("loader-stage-label");

    function finishPreloader() {
        if (preloader) preloader.classList.add("is-hidden");
        document.body.classList.add("page-ready");
    }

    if (preloader && progressBar && percentEl && stageLabelEl) {
        const totalDuration = 1850;
        const startTs = performance.now();
        let stageFlag = 0;

        function easeInOutQuart(t) {
            return t < 0.5 ? 8 * t * t * t * t : 1 - Math.pow(-2 * t + 2, 4) / 2;
        }

        function tickProgress(now) {
            const rawT = Math.min(1, Math.max(0, (now - startTs) / totalDuration));
            const pctFloat = easeInOutQuart(rawT) * 100;
            const pctInt = Math.round(pctFloat);

            progressBar.style.width = pctFloat.toFixed(2) + "%";
            percentEl.textContent = String(pctInt).padStart(2, "0") + "%";

            if (stageFlag < 1 && pctFloat >= 6) {
                stageFlag = 1;
                badges[0]?.classList.add("is-visible", "is-active");
                stageLabelEl.textContent = "CORE";
            }
            if (stageFlag < 2 && pctFloat >= 35) {
                stageFlag = 2;
                connectors[0]?.classList.add("is-expanded");
                badges[0]?.classList.remove("is-active");
                badges[1]?.classList.add("is-visible", "is-active");
                stageLabelEl.textContent = "MOTION";
            }
            if (stageFlag < 3 && pctFloat >= 66) {
                stageFlag = 3;
                connectors[1]?.classList.add("is-expanded");
                badges[1]?.classList.remove("is-active");
                badges[2]?.classList.add("is-visible", "is-active");
                stageLabelEl.textContent = "RENDER";
                letters.forEach((el, idx) => {
                    setTimeout(() => el.classList.add("is-visible"), idx * 55);
                });
            }
            if (stageFlag < 4 && pctFloat >= 95) {
                stageFlag = 4;
                loaderSub?.classList.add("is-visible");
                stageLabelEl.textContent = "READY";
            }

            if (rawT < 1) {
                requestAnimationFrame(tickProgress);
            } else {
                progressBar.style.width = "100%";
                percentEl.textContent = "100%";
                stageLabelEl.textContent = "READY";
                setTimeout(finishPreloader, 240);
            }
        }
        requestAnimationFrame(tickProgress);
    } else {
        document.body.classList.add("page-ready");
    }

    // Scroll Progress Hairline
    const scrollBar = qs("scroll-progress");
    if (scrollBar) {
        window.addEventListener("scroll", () => {
            const docH = document.documentElement.scrollHeight - window.innerHeight;
            const pct = docH > 0 ? Math.min(100, (window.scrollY / docH) * 100) : 0;
            scrollBar.style.width = pct.toFixed(1) + "%";
        }, { passive: true });
    }

    // Pointer Spotlight on KPI / Team Cards
    document.querySelectorAll(".team-card").forEach((card) => {
        card.addEventListener("pointermove", (e) => {
            const rect = card.getBoundingClientRect();
            card.style.setProperty("--mx", `${e.clientX - rect.left}px`);
            card.style.setProperty("--my", `${e.clientY - rect.top}px`);
        });
    });

    // Register Service Worker for PWA / APK offline shell
    if ("serviceWorker" in navigator) {
        navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
})();

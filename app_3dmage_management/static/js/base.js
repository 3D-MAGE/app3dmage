function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return cookieValue;
}

function showToast(message, type = 'success') {
    const toastEl = document.getElementById('appToast');
    if (!toastEl) return;
    const toastBody = toastEl.querySelector('.toast-body');

    // Rimuove le classi di colore precedenti
    toastEl.classList.remove('bg-success', 'bg-danger', 'bg-warning', 'bg-info');

    // Aggiunge la nuova classe di colore
    const bgColor = type === 'error' ? 'danger' : type; // 'error' diventa 'danger'
    toastEl.classList.add(`bg-${bgColor}`);

    toastBody.textContent = message;
    new bootstrap.Toast(toastEl).show();
}

// NUOVO: Funzioni per gestire l'overlay di caricamento
function showLoader() {
    document.getElementById('loading-overlay')?.classList.remove('d-none');
}

function hideLoader() {
    document.getElementById('loading-overlay')?.classList.add('d-none');
}

// --- Gestione Blocchi Concorrenza ---
let lockHeartbeatInterval = null;

async function acquireLock(model, id) {
    try {
        const response = await fetch(`/ajax/lock/${model}/${id}/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': getCookie('csrftoken') }
        });
        const data = await response.json();
        if (response.status === 403) {
            showToast(data.message, 'warning');
            return false;
        }
        return data.status === 'ok';
    } catch (e) {
        console.error('Errore durante acquisizione blocco:', e);
        return false;
    }
}

async function releaseLock(model, id) {
    if (!id) return;
    const url = `/ajax/unlock/${model}/${id}/`;
    const csrfToken = getCookie('csrftoken');
    
    // Prefer sendBeacon for unload/navigation scenarios
    if (navigator.sendBeacon) {
        const formData = new FormData();
        formData.append('csrfmiddlewaretoken', csrfToken);
        // sendBeacon uses POST by default, but doesn't support custom headers easily for CSRF if not FormData
        // Django expects CSRF token in cookie OR header OR form data. FormData is safest for beacon.
        const success = navigator.sendBeacon(url, formData);
        if (success) return;
    }

    try {
        await fetch(url, {
            method: 'POST',
            headers: { 
                'X-CSRFToken': csrfToken,
                'Content-Type': 'application/x-www-form-urlencoded' 
            },
            keepalive: true // Fallback for modern browsers if beacon fails or not used
        });
    } catch (e) {
        console.error('Errore durante rilascio blocco:', e);
    }
}

function startLockHeartbeat(model, id) {
    if (lockHeartbeatInterval) clearInterval(lockHeartbeatInterval);
    lockHeartbeatInterval = setInterval(() => acquireLock(model, id), 60000); // Ogni minuto
    
    // Rilascio automatico alla chiusura
    window.addEventListener('beforeunload', () => releaseLock(model, id));
}

// --- Gestione Notifiche Globali ---
function escapeNotificationHtml(str) {
    return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function markNotificationAsRead(id) {
    fetch(`/api/notifications/${id}/read/`, {
        method: 'POST',
        headers: {
            'X-CSRFToken': getCookie('csrftoken'),
        },
        keepalive: true,
    }).catch(() => {});
}

async function dismissDropdownNotification(e, id) {
    if (e) {
        e.preventDefault();
        e.stopPropagation();
    }
    try {
        const res = await fetch(`/api/notifications/${id}/delete/`, {
            method: 'POST',
            headers: {
                'X-CSRFToken': getCookie('csrftoken'),
                'Content-Type': 'application/json'
            }
        });
        if (res.ok) {
            fetchNotifications();
        }
    } catch (err) {
        console.error('Errore dismissDropdownNotification:', err);
    }
}

async function fetchNotifications() {
    const badge = document.getElementById('notificationsBadge');
    const list = document.getElementById('notificationsList');
    if (!badge || !list) return;

    try {
        const response = await fetch('/api/notifications/');
        if (!response.ok) return;
        const data = await response.json();
        try {
            sessionStorage.setItem('notifications_last_fetch', String(Date.now()));
        } catch (storageErr) {
            // Ignora errori di storage
        }

        if (data.count > 0) {
            badge.textContent = data.count > 9 ? '9+' : data.count;
            badge.classList.remove('d-none');
        } else {
            badge.classList.add('d-none');
        }

        if (data.notifications && data.notifications.length > 0) {
            list.innerHTML = data.notifications.map(n => {
                let icon = 'bi-info-circle text-info';
                let iconBg = 'bg-info bg-opacity-25';
                if (n.level === 'WARNING') {
                    icon = 'bi-exclamation-triangle-fill text-warning';
                    iconBg = 'bg-warning bg-opacity-25';
                } else if (n.level === 'DANGER') {
                    icon = 'bi-exclamation-octagon-fill text-danger';
                    iconBg = 'bg-danger bg-opacity-25';
                } else if (n.level === 'SUCCESS') {
                    icon = 'bi-check-circle-fill text-success';
                    iconBg = 'bg-success bg-opacity-25';
                }

                const link = n.related_url ? escapeNotificationHtml(n.related_url) : '#';
                const safeMsg = escapeNotificationHtml(n.message);
                const safeTime = n.time_ago ? escapeNotificationHtml(n.time_ago) : '';
                return `
                    <li class="px-3 py-2 border-bottom border-secondary border-opacity-25 list-group-item bg-transparent text-light d-flex align-items-start gap-2">
                        <a href="${link}" onclick="markNotificationAsRead(${n.id})" class="text-decoration-none text-light d-flex align-items-start gap-2 flex-grow-1 overflow-hidden">
                            <span class="badge rounded-circle p-2 ${iconBg} mt-1 flex-shrink-0">
                                <i class="bi ${icon} fs-6"></i>
                            </span>
                            <div class="flex-grow-1 overflow-hidden">
                                <div class="small fw-semibold text-white text-break">${safeMsg}</div>
                                ${safeTime ? `<div class="text-white-50 small mt-1" style="font-size: 0.75rem;"><i class="bi bi-clock me-1"></i>${safeTime}</div>` : ''}
                            </div>
                        </a>
                        <button type="button" class="btn btn-sm btn-link text-white-50 p-0 ms-1 flex-shrink-0" onclick="dismissDropdownNotification(event, ${n.id})" title="Ignora notifica" aria-label="Ignora notifica">
                            <i class="bi bi-x-lg"></i>
                        </button>
                    </li>
                `;
            }).join('');
        } else {
            list.innerHTML = '<li class="p-3 text-center text-muted small"><i class="bi bi-bell-slash me-1"></i>Nessuna notifica non letta</li>';
        }
    } catch (e) {
        console.error('Errore durante fetch notifiche:', e);
    }
}

async function markAllNotificationsAsRead(e) {
    if (e) {
        e.preventDefault();
        e.stopPropagation();
    }
    try {
        const res = await fetch('/api/notifications/mark-read/', {
            method: 'POST',
            headers: {
                'X-CSRFToken': getCookie('csrftoken'),
                'Content-Type': 'application/json'
            }
        });
        if (res.ok) {
            const badge = document.getElementById('notificationsBadge');
            if (badge) badge.classList.add('d-none');
            const list = document.getElementById('notificationsList');
            if (list) list.innerHTML = '<li class="p-3 text-center text-muted small"><i class="bi bi-check2 me-1"></i>Tutte le notifiche lette</li>';
        }
    } catch (err) {
        console.error('Errore markAllNotificationsAsRead:', err);
    }
}

// --- Gestione Offcanvas Note Rapide ---
async function loadQuickNotes() {
    const badge = document.getElementById('quickNotesBadge');
    const offcanvasBadge = document.getElementById('offcanvasActiveBadge');
    const list = document.getElementById('offcanvasNotesList');
    if (!list) return;

    try {
        const res = await fetch('/notes/api/quick/');
        if (!res.ok) return;
        const data = await res.json();

        const count = data.count || 0;
        if (badge) {
            if (count > 0) {
                badge.textContent = count > 9 ? '9+' : count;
                badge.classList.remove('d-none');
            } else {
                badge.classList.add('d-none');
            }
        }
        if (offcanvasBadge) {
            offcanvasBadge.textContent = count;
        }

        if (data.notes && data.notes.length > 0) {
            const priorityClassMap = {
                LOW: 'bg-priority-low',
                MEDIUM: 'bg-priority-medium',
                HIGH: 'bg-priority-high',
                URGENT: 'bg-priority-urgent',
            };

            list.innerHTML = data.notes.map(n => {
                let badgeClass = 'bg-secondary';
                if (n.category_code === 'PURCHASE') badgeClass = 'bg-warning text-dark';
                else if (n.category_code === 'MAINTENANCE') badgeClass = 'bg-info text-dark';
                else if (n.category_code === 'PRODUCTION') badgeClass = 'bg-success';

                const priorityClass = priorityClassMap[n.priority] || 'bg-secondary';
                const safePriority = n.priority_label ? escapeNotificationHtml(n.priority_label) : '';
                const priorityHtml = safePriority
                    ? `<span class="badge ${priorityClass}" style="font-size: 0.65rem;">${safePriority}</span>`
                    : '';

                let dueHtml = '';
                if (n.is_overdue) {
                    dueHtml = `<span class="badge bg-danger text-white" style="font-size:0.65rem;">Scaduta</span>`;
                } else if (n.is_due_today) {
                    dueHtml = `<span class="badge bg-warning text-dark" style="font-size:0.65rem;">Oggi</span>`;
                } else if (n.due_date) {
                    dueHtml = `<small class="text-muted" style="font-size:0.7rem;">${escapeNotificationHtml(n.due_date)}</small>`;
                }

                const safeTitle = escapeNotificationHtml(n.title);
                const safeCategory = escapeNotificationHtml(n.category);

                const rawDesc = typeof n.description === 'string' ? n.description.trim() : '';
                let descHtml = '';
                if (rawDesc) {
                    const isLongDesc = rawDesc.length > 120 || rawDesc.includes('\n');
                    const safeDesc = escapeNotificationHtml(rawDesc);
                    descHtml = `
                        <div class="quick-note-desc small text-white-50 mt-1${isLongDesc ? ' quick-note-desc-clamped' : ''}">${safeDesc}</div>
                        ${isLongDesc ? '<button type="button" class="btn btn-link btn-sm p-0 text-warning text-decoration-none quick-note-toggle-btn" aria-expanded="false" onclick="toggleQuickNoteDescription(this)">Mostra tutto</button>' : ''}
                    `;
                }

                let linksHtml = '';
                if (Array.isArray(n.links) && n.links.length > 0) {
                    const linkChips = n.links.map(link => {
                        const safeLabel = escapeNotificationHtml(link.label || '');
                        if (!safeLabel) return '';
                        if (link.type === 'filament') {
                            const hasValidHex = typeof link.color_hex === 'string' && /^#[0-9a-fA-F]{3,8}$/.test(link.color_hex);
                            const dotStyle = hasValidHex ? ` style="background-color: ${link.color_hex};"` : '';
                            return `<span class="badge bg-dark-card-lighter text-light border border-secondary quick-note-link-chip"><span class="quick-note-color-dot me-1"${dotStyle}></span>${safeLabel}</span>`;
                        }
                        if (link.type === 'raw_material') {
                            return `<span class="badge bg-dark-card-lighter text-light border border-secondary quick-note-link-chip"><i class="bi bi-box-seam me-1"></i>${safeLabel}</span>`;
                        }
                        if (link.type === 'printer') {
                            return `<span class="badge bg-dark-card-lighter text-light border border-secondary quick-note-link-chip"><i class="bi bi-printer me-1"></i>${safeLabel}</span>`;
                        }
                        if (link.type === 'work_order' && link.url) {
                            const safeUrl = escapeNotificationHtml(link.url);
                            return `<a href="${safeUrl}" class="badge bg-primary text-decoration-none quick-note-link-chip"><i class="bi bi-receipt me-1"></i>${safeLabel}</a>`;
                        }
                        return '';
                    }).filter(Boolean).join('');
                    if (linkChips) {
                        linksHtml = `<div class="d-flex align-items-center gap-1 mt-1 flex-wrap">${linkChips}</div>`;
                    }
                }

                return `
                    <div class="card bg-dark border-secondary border-opacity-50 mb-2 p-2" id="quick-note-${n.id}">
                        <div class="d-flex align-items-start gap-2">
                            <input type="checkbox" class="form-check-input mt-1 flex-shrink-0"
                                   style="cursor: pointer; width: 1.15rem; height: 1.15rem;"
                                   onchange="toggleQuickNote(${n.id}, this)">
                            <div class="flex-grow-1 overflow-hidden">
                                <div class="small fw-semibold text-white text-break">${safeTitle}</div>
                                ${descHtml}
                                <div class="d-flex align-items-center gap-1 mt-1 flex-wrap">
                                    <span class="badge ${badgeClass}" style="font-size: 0.65rem;">${safeCategory}</span>
                                    ${priorityHtml}
                                    ${dueHtml}
                                </div>
                                ${linksHtml}
                            </div>
                        </div>
                    </div>
                `;
            }).join('');
        } else {
            list.innerHTML = `
                <div class="text-center py-4 text-muted">
                    <i class="bi bi-journal-check fs-2 d-block mb-2 text-secondary"></i>
                    Nessun promemoria attivo!
                </div>
            `;
        }
    } catch (e) {
        console.error('Errore durante caricamento note rapide:', e);
    }
}

function toggleQuickNoteDescription(btn) {
    const descEl = btn ? btn.previousElementSibling : null;
    if (!descEl) return;
    const isClamped = descEl.classList.toggle('quick-note-desc-clamped');
    const expanded = !isClamped;
    btn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    btn.textContent = expanded ? 'Mostra meno' : 'Mostra tutto';
}

async function toggleQuickNote(noteId, checkboxEl) {
    try {
        const res = await fetch(`/notes/${noteId}/toggle/`, {
            method: 'POST',
            headers: {
                'X-CSRFToken': getCookie('csrftoken'),
                'Content-Type': 'application/json'
            }
        });
        const data = await res.json();
        if (data.status === 'ok') {
            const card = document.getElementById(`quick-note-${noteId}`);
            if (card) {
                card.style.transition = 'opacity 0.3s ease, transform 0.3s ease';
                card.style.opacity = '0.3';
                card.style.transform = 'translateX(20px)';
                setTimeout(() => loadQuickNotes(), 300);
            } else {
                loadQuickNotes();
            }
            // Se siamo nella pagina note, aggiorna anche la tabella
            if (typeof submitFilter === 'function') {
                submitFilter();
            }
        }
    } catch (e) {
        console.error('Errore toggle nota rapida:', e);
    }
}

// Inizializzazione globale al caricamento DOM
document.addEventListener('DOMContentLoaded', function() {
    // Caricamento differito notifiche solo se non controllate negli ultimi 5 minuti
    let shouldCheckNotifications = true;
    try {
        const lastFetch = parseInt(sessionStorage.getItem('notifications_last_fetch') || '0', 10);
        if (lastFetch && (Date.now() - lastFetch) < 300000) {
            shouldCheckNotifications = false;
        }
    } catch (e) {
        shouldCheckNotifications = true;
    }
    if (shouldCheckNotifications) {
        setTimeout(() => {
            if (document.visibilityState === 'visible') {
                fetchNotifications();
            }
        }, 1500);
    }

    // Polling notifiche ogni 5 minuti solo se la tab è visibile
    setInterval(() => {
        if (document.visibilityState === 'visible') {
            fetchNotifications();
        }
    }, 300000);

    // Refresh notifiche all'apertura del dropdown
    const notifDropdownEl = document.getElementById('notificationsDropdown');
    if (notifDropdownEl) {
        notifDropdownEl.addEventListener('show.bs.dropdown', function() {
            fetchNotifications();
        });
    }

    // Event listener per aggiunta nota da Offcanvas
    const offcanvasForm = document.getElementById('offcanvasQuickAddForm');
    if (offcanvasForm) {
        offcanvasForm.addEventListener('submit', async function(e) {
            e.preventDefault();
            const input = document.getElementById('offcanvasNoteTitle');
            const title = input.value.trim();
            if (!title) return;

            const formData = new FormData();
            formData.append('title', title);

            try {
                const res = await fetch('/notes/quick-add/', {
                    method: 'POST',
                    headers: { 'X-CSRFToken': getCookie('csrftoken') },
                    body: formData
                });
                const data = await res.json();
                if (data.status === 'ok') {
                    input.value = '';
                    loadQuickNotes();
                    showToast(`Promemoria "${data.title}" aggiunto!`, 'success');
                    if (typeof submitFilter === 'function') {
                        submitFilter();
                    }
                } else {
                    showToast(data.message || 'Errore', 'danger');
                }
            } catch (err) {
                console.error(err);
            }
        });
    }

    // Refresh note all'apertura dell'offcanvas
    const offcanvasEl = document.getElementById('quickNotesOffcanvas');
    if (offcanvasEl) {
        offcanvasEl.addEventListener('show.bs.offcanvas', function() {
            loadQuickNotes();
        });
    }
});

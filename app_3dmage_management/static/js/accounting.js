document.addEventListener('DOMContentLoaded', function() {
    const getCookie = (name) => {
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
    };
    const csrftoken = getCookie('csrftoken');

    const showToast = (message, type = 'success') => {
        const toastEl = document.getElementById('appToast');
        if (toastEl) {
            const toastBody = toastEl.querySelector('.toast-body');
            toastEl.classList.remove('bg-success', 'bg-danger', 'bg-warning', 'bg-info');
            const bgColor = type === 'error' ? 'danger' : type;
            toastEl.classList.add(`bg-${bgColor}`);
            toastBody.textContent = message;
            new bootstrap.Toast(toastEl).show();
        } else {
            console.log(`Toast (${type}): ${message}`);
        }
    };

    const formatFormErrors = (errorsJson) => {
        try {
            const parsed = JSON.parse(errorsJson);
            return Object.values(parsed)
                .flat()
                .map(err => err.message || err)
                .join(' ');
        } catch (e) {
            return 'Errore di validazione.';
        }
    };

    const toastMessage = sessionStorage.getItem('toastMessage');
    if (toastMessage) {
        const toastType = sessionStorage.getItem('toastType') || 'success';
        showToast(toastMessage, toastType);
        sessionStorage.removeItem('toastMessage');
        sessionStorage.removeItem('toastType');
    }

    // --- Helper centralizzato per il Modal di Conferma ---
    const confirmModalEl = document.getElementById('confirmationModal');
    const confirmModal = confirmModalEl ? new bootstrap.Modal(confirmModalEl) : null;
    const confirmModalTitle = document.getElementById('confirmationModalTitle');
    const confirmModalBody = document.getElementById('confirmationModalBody');
    const confirmActionBtn = document.getElementById('confirmActionBtn');

    const openConfirmModal = ({ title, body, onConfirm }) => {
        if (!confirmModal || !confirmActionBtn) return;
        if (confirmModalTitle) confirmModalTitle.textContent = title;
        if (confirmModalBody) confirmModalBody.textContent = body;
        confirmActionBtn.onclick = () => {
            confirmActionBtn.onclick = null;
            if (typeof onConfirm === 'function') onConfirm();
        };
        confirmModal.show();
    };

    // --- Logica popup modifica saldo ---
    const correctBalanceModalEl = document.getElementById('correctBalanceModal');
    if (correctBalanceModalEl) {
        const form = correctBalanceModalEl.querySelector('form');

        correctBalanceModalEl.addEventListener('show.bs.modal', function(event) {
            const button = event.relatedTarget;
            if (!button) return;
            form.action = `/payment_method/${button.dataset.methodId}/correct/`;
            correctBalanceModalEl.querySelector('.modal-title').textContent = `Modifica Saldo: ${button.dataset.methodName}`;
            form.querySelector('[name="new_balance"]').value = button.dataset.methodBalance;
        });

        form.addEventListener('submit', function(e) {
            e.preventDefault();

            const balanceInput = form.querySelector('[name="new_balance"]');
            const originalVal = balanceInput.value;
            balanceInput.value = originalVal.replace(',', '.');

            const formData = new FormData(form);

            fetch(form.action, {
                method: 'POST',
                body: formData,
                headers: { 'X-CSRFToken': csrftoken }
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    const modal = bootstrap.Modal.getInstance(correctBalanceModalEl);
                    modal.hide();
                    showToast('Saldo aggiornato con successo!', 'success');
                    setTimeout(() => window.location.reload(), 1000);
                } else {
                    balanceInput.value = originalVal;
                    showToast('Errore: ' + (data.errors ? formatFormErrors(data.errors) : data.message || 'Errore sconosciuto'), 'error');
                }
            })
            .catch(err => {
                console.error(err);
                balanceInput.value = originalVal;
                showToast('Errore di connessione.', 'error');
            });
        });
    }

    // --- Validazione client-side aggiunta Trasferimento ---
    const addTransferForm = document.getElementById('addTransferForm');
    if (addTransferForm) {
        addTransferForm.addEventListener('submit', function(e) {
            const amountInput = addTransferForm.querySelector('[name="amount"]');
            const sourceSelect = addTransferForm.querySelector('[name="source"]');
            const destSelect = addTransferForm.querySelector('[name="destination"]');

            if (amountInput && amountInput.value) {
                amountInput.value = amountInput.value.replace(',', '.');
            }
            if (sourceSelect && destSelect && sourceSelect.value && sourceSelect.value === destSelect.value) {
                e.preventDefault();
                showToast('Il conto di origine e destinazione non possono essere gli stessi.', 'warning');
            }
        });
    }

    // --- Logica Modifica/Elimina Spesa ---
    const editExpenseModalEl = document.getElementById('editExpenseModal');
    const editExpenseModal = editExpenseModalEl ? new bootstrap.Modal(editExpenseModalEl) : null;
    if (editExpenseModalEl) {
        const form = editExpenseModalEl.querySelector('form');
        const deleteBtn = document.getElementById('deleteExpenseBtn');

        form.addEventListener('submit', function(e) {
            e.preventDefault();
            const amountInput = form.querySelector('[name="amount"]');
            if (amountInput && amountInput.value) {
                amountInput.value = amountInput.value.replace(',', '.');
            }
            fetch(this.action, {
                method: 'POST',
                body: new FormData(this),
                headers: { 'X-CSRFToken': csrftoken }
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    showToast('Modifiche salvate con successo!', 'success');
                    setTimeout(() => window.location.reload(), 1000);
                } else {
                    showToast('Errore durante la modifica.', 'error');
                }
            })
            .catch(() => showToast('Errore di connessione.', 'error'));
        });

        deleteBtn?.addEventListener('click', function() {
            const deleteUrl = this.dataset.deleteUrl;
            openConfirmModal({
                title: 'Conferma Eliminazione Spesa',
                body: "Sei sicuro di voler eliminare questa spesa? L'importo verrà riaccreditato sulla cassa selezionata.",
                onConfirm: () => {
                    fetch(deleteUrl, { method: 'POST', headers: { 'X-CSRFToken': csrftoken } })
                    .then(res => res.json())
                    .then(data => {
                        confirmModal?.hide();
                        if (data.status === 'ok') {
                            showToast('Spesa eliminata con successo.', 'success');
                            editExpenseModal?.hide();
                            setTimeout(() => window.location.reload(), 500);
                        } else {
                            showToast(data.message || "Errore durante l'eliminazione.", 'error');
                        }
                    })
                    .catch(() => showToast('Errore di connessione.', 'error'));
                }
            });
        });
    }

    // --- Logica Modifica/Elimina Trasferimento ---
    const editTransferModalEl = document.getElementById('editTransferModal');
    const editTransferModal = editTransferModalEl ? new bootstrap.Modal(editTransferModalEl) : null;
    if (editTransferModalEl) {
        const form = document.getElementById('editTransferForm');
        const deleteBtn = document.getElementById('deleteTransferBtn');

        form.addEventListener('submit', function(e) {
            e.preventDefault();
            const amountInput = form.querySelector('[name="amount"]');
            const sourceSelect = form.querySelector('[name="source"]');
            const destSelect = form.querySelector('[name="destination"]');

            if (amountInput && amountInput.value) {
                amountInput.value = amountInput.value.replace(',', '.');
            }
            if (sourceSelect && destSelect && sourceSelect.value && sourceSelect.value === destSelect.value) {
                showToast('Il conto di origine e destinazione non possono essere gli stessi.', 'warning');
                return;
            }

            fetch(this.action, {
                method: 'POST',
                body: new FormData(this),
                headers: { 'X-CSRFToken': csrftoken }
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    editTransferModal?.hide();
                    showToast('Trasferimento aggiornato con successo!', 'success');
                    setTimeout(() => window.location.reload(), 800);
                } else {
                    const msg = data.errors ? formatFormErrors(data.errors) : (data.message || 'Errore durante la modifica.');
                    showToast(msg, 'error');
                }
            })
            .catch(() => showToast('Errore di connessione.', 'error'));
        });

        deleteBtn?.addEventListener('click', function() {
            const deleteUrl = this.dataset.deleteUrl;
            openConfirmModal({
                title: 'Conferma Eliminazione Trasferimento',
                body: 'Sei sicuro di voler eliminare questo trasferimento? I saldi di entrambi i conti coinvolti verranno ripristinati.',
                onConfirm: () => {
                    fetch(deleteUrl, { method: 'POST', headers: { 'X-CSRFToken': csrftoken } })
                    .then(res => res.json())
                    .then(data => {
                        confirmModal?.hide();
                        if (data.status === 'ok') {
                            showToast('Trasferimento eliminato e saldi ripristinati.', 'success');
                            editTransferModal?.hide();
                            setTimeout(() => window.location.reload(), 500);
                        } else {
                            showToast(data.message || "Errore durante l'eliminazione.", 'error');
                        }
                    })
                    .catch(() => showToast('Errore di connessione.', 'error'));
                }
            });
        });
    }

    // --- Delegazione click unificata per le righe della tabella movimenti ---
    const movementsContainer = document.getElementById('accounting-movements-container');
    movementsContainer?.addEventListener('click', function(e) {
        const row = e.target.closest('tr.clickable-row');
        if (!row || e.target.closest('button, a')) return;

        const action = row.dataset.action;
        const itemId = row.dataset.id;

        if (action === 'edit-expense' && editExpenseModalEl && editExpenseModal) {
            const form = editExpenseModalEl.querySelector('form');
            const deleteBtn = document.getElementById('deleteExpenseBtn');
            form.action = `/expense/${itemId}/edit/`;
            if (deleteBtn) deleteBtn.dataset.deleteUrl = `/expense/${itemId}/delete/`;

            fetch(`/expense/${itemId}/details/`)
                .then(res => res.json())
                .then(data => {
                    for (const key in data) {
                        const field = form.querySelector(`[name="${key}"]`);
                        if (field) field.value = data[key] ?? '';
                    }
                    editExpenseModal.show();
                })
                .catch(() => showToast('Impossibile caricare i dettagli della spesa.', 'error'));
        } else if (action === 'edit-transfer' && editTransferModalEl && editTransferModal) {
            const form = document.getElementById('editTransferForm');
            const deleteBtn = document.getElementById('deleteTransferBtn');
            form.action = `/transfer/${itemId}/edit/`;
            if (deleteBtn) deleteBtn.dataset.deleteUrl = `/transfer/${itemId}/delete/`;

            fetch(`/transfer/${itemId}/details/`)
                .then(res => res.json())
                .then(data => {
                    for (const key in data) {
                        const field = form.querySelector(`[name="${key}"]`);
                        if (field) field.value = data[key] ?? '';
                    }
                    editTransferModal.show();
                })
                .catch(() => showToast('Impossibile caricare i dettagli del trasferimento.', 'error'));
        } else if (action === 'reverse') {
            openConfirmModal({
                title: 'Conferma Storno Vendita',
                body: `Sei sicuro di voler annullare la vendita per "${row.dataset.name}"? L'importo verrà stornato e l'oggetto/entrata verrà rimosso o ripristinato.`,
                onConfirm: () => {
                    fetch(`/sale/${itemId}/reverse/`, {
                        method: 'POST',
                        headers: {
                            'X-CSRFToken': csrftoken,
                            'X-Requested-With': 'XMLHttpRequest',
                            'Accept': 'application/json'
                        }
                    })
                    .then(response => {
                        const contentType = response.headers.get('content-type');
                        if (response.ok && contentType && contentType.indexOf('application/json') !== -1) {
                            return response.json();
                        }
                        if (response.ok) {
                            return { redirect_url: window.location.href, status: 'ok' };
                        }
                        return response.text().then(() => {
                            throw new Error('Errore del server.');
                        });
                    })
                    .then(data => {
                        confirmModal?.hide();
                        if (data.redirect_url) {
                            sessionStorage.setItem('toastMessage', 'Operazione di storno completata!');
                            sessionStorage.setItem('toastType', 'success');
                            window.location.href = data.redirect_url;
                        } else {
                            showToast('Operazione di storno completata!', 'success');
                            setTimeout(() => window.location.reload(), 1000);
                        }
                    })
                    .catch(error => {
                        confirmModal?.hide();
                        showToast(error.message || 'Errore durante lo storno della vendita.', 'error');
                    });
                }
            });
        }
    });

    // --- Logica scroll per Back to Top ---
    const backToTopBtn = document.getElementById('backToTop');

    window.addEventListener('scroll', function() {
        if (window.scrollY > 400) {
            if (backToTopBtn) backToTopBtn.style.display = 'flex';
        } else {
            if (backToTopBtn) backToTopBtn.style.display = 'none';
        }
    });

    backToTopBtn?.addEventListener('click', function() {
        window.scrollTo({
            top: 0,
            behavior: 'smooth'
        });
    });
});

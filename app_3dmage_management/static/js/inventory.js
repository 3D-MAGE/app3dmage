// --- STATO GLOBALE ---
let currentItemData = null;
let editModal = null;
let sellModal = null;
let confirmDeleteModal = null;
let isTransitioning = false;

// Utility globale per il calcolo del prezzo netto (commissioni)
window.calculateNetPrice = function (grossPrice, methodName, soldAt) {
    if (isNaN(grossPrice)) return grossPrice;

    const method = methodName.toLowerCase();
    const grossCents = Math.round(grossPrice * 100);
    let feeBps = 0;

    if (method.includes('satispay business')) {
        // Se la data di vendita è antecedente al 04/09/2026, mantiene la vecchia commissione 1%
        if (soldAt && soldAt < '2026-09-04') {
            feeBps = 100; // 1% fee storica
        } else if (grossPrice < 10) {
            return grossCents / 100; // 0% fee sotto i 10€
        } else {
            feeBps = 95; // 0.95% fee da 10€ in su
        }
    } else if (method.includes('sumup') || method.includes('sum up')) {
        feeBps = 195; // 1.95% fee
    } else {
        return grossPrice;
    }

    const feeCents = Math.floor((grossCents * feeBps + 5000) / 10000);
    return (grossCents - feeCents) / 100;
};

// --- INIZIALIZZAZIONE STATICA (UNA SOLA VOLTA) ---
function initStaticModules() {
    const editModalEl = document.getElementById('editStockItemModal');
    const sellModalEl = document.getElementById('sellStockItemModal');
    const confirmDeleteModalEl = document.getElementById('confirmDeleteModal');
    
    if (editModalEl) editModal = new bootstrap.Modal(editModalEl);
    if (sellModalEl) sellModal = new bootstrap.Modal(sellModalEl);
    if (confirmDeleteModalEl) confirmDeleteModal = new bootstrap.Modal(confirmDeleteModalEl);

    // Listener chiusura modale modifica (rilascio lock)
    if (editModalEl) {
        editModalEl.addEventListener('hidden.bs.modal', async function() {
            if (currentItemData && !isTransitioning) {
                await releaseLock('stock_item', currentItemData.id);
                // Trigger refresh immediato per sbloccare visivamente l'oggetto
                htmx.trigger('body', 'refreshInventory');
            }
        });
    }

    // Apertura modale vendita dal modale di modifica
    const openSellBtn = document.getElementById('openSellModalBtn');
    if (openSellBtn) {
        openSellBtn.addEventListener('click', function () {
            if (currentItemData) {
                // Nascondiamo il modale di modifica senza rilasciare il lock
                isTransitioning = true;
                editModal.hide();
                sellModal.show();
                
                // Reset della flag dopo un breve delay per permettere all'evento hidden di scattare
                setTimeout(() => { isTransitioning = false; }, 500);
                
                // Popola i campi del modale vendita
                document.getElementById('sell_original_quantity').value = currentItemData.quantity;
                document.getElementById('sell_suggested_price_hidden').value = currentItemData.suggested_price;
                document.getElementById('sell_name').value = currentItemData.name;

                const qtyInput = document.getElementById('sell_quantity');
                qtyInput.max = currentItemData.quantity;
                qtyInput.value = 1;
                document.getElementById('sell_available_qty').textContent = currentItemData.quantity;

                document.getElementById('sell_date').valueAsDate = new Date();
                const priceInput = document.getElementById('sell_price');
                priceInput.value = currentItemData.suggested_price;

                document.getElementById('sell_sold_to').value = '';
                document.getElementById('sell_notes').value = '';
                
                const sellForm = document.getElementById('sellStockItemForm');
                const paySelect = sellForm.querySelector('[name="payment_method"]');
                if (paySelect) paySelect.selectedIndex = 0;

                updateNetPreview();
            }
        });
    }

    // Gestione eliminazione (apertura conferma)
    const deleteBtn = document.getElementById('deleteStockItemBtn');
    if (deleteBtn) {
        deleteBtn.addEventListener('click', function () {
            if (currentItemData) {
                document.getElementById('itemNameToDelete').textContent = currentItemData.name;
                isTransitioning = true;
                editModal.hide();
                confirmDeleteModal.show();
                setTimeout(() => { isTransitioning = false; }, 500);
            }
        });
    }

    // Conferma eliminazione effettiva
    const confirmDelBtn = document.getElementById('confirmDeleteBtn');
    if (confirmDelBtn) {
        confirmDelBtn.addEventListener('click', function () {
            if (!currentItemData) return;
            fetch(`/ajax/stock_item/${currentItemData.id}/delete/`, {
                method: 'POST',
                headers: { 'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value }
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') window.location.reload();
                else alert(data.message || 'Errore durante l\'eliminazione');
            });
        });
    }

    // Salvataggio Modifiche (Form Modifica)
    const editForm = document.getElementById('editStockItemForm');
    if (editForm) {
        editForm.addEventListener('submit', function (e) {
            e.preventDefault();
            const formData = new FormData(editForm);
            const actionUrl = editForm.action;

            fetch(actionUrl, {
                method: 'POST',
                body: formData,
                headers: { 'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value }
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    window.location.reload();
                } else {
                    alert(data.message || 'Errore durante l\'aggiornamento');
                }
            })
            .catch(err => {
                console.error(err);
                alert('Errore di comunicazione con il server.');
            });
        });
    }

    // Aggiunta Oggetto Manuale (Form Aggiunta)
    const addForm = document.getElementById('addStockItemForm');
    if (addForm) {
        addForm.addEventListener('submit', function (e) {
            e.preventDefault();
            const formData = new FormData(addForm);

            fetch(addForm.action, {
                method: 'POST',
                body: formData,
                headers: { 'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value }
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    window.location.reload();
                } else {
                    // Gestione errori del form
                    let errorMsg = 'Errore durante l\'aggiunta:\n';
                    if (data.errors) {
                        try {
                            const errors = JSON.parse(data.errors);
                            for (const field in errors) {
                                errorMsg += `- ${field}: ${errors[field].map(e => e.message).join(', ')}\n`;
                            }
                        } catch (e) {
                            errorMsg += 'Dati non validi.';
                        }
                    } else {
                        errorMsg += data.message || 'Verifica i dati inseriti.';
                    }
                    alert(errorMsg);
                }
            })
            .catch(err => {
                console.error(err);
                alert('Errore di comunicazione con il server.');
            });
        });
    }

    // Salvataggio Vendita (Form Vendita)
    const sellForm = document.getElementById('sellStockItemForm');
    if (sellForm) {
        const priceInput = document.getElementById('sell_price');
        const paySelect = sellForm.querySelector('[name="payment_method"]');
        
        const qtyInput = document.getElementById('sell_quantity');
        const dateInput = document.getElementById('sell_date');
        
        if (priceInput) priceInput.addEventListener('input', updateNetPreview);
        if (qtyInput) qtyInput.addEventListener('input', updateNetPreview);
        if (dateInput) dateInput.addEventListener('change', updateNetPreview);
        if (paySelect) paySelect.addEventListener('change', updateNetPreview);

        sellForm.addEventListener('submit', function (e) {
            e.preventDefault();
            const formData = new FormData(sellForm);
            const itemId = currentItemData.id;

            fetch(`/ajax/stock_item/${itemId}/update/`, {
                method: 'POST',
                body: formData,
                headers: { 'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value }
            })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'ok') {
                    if (data.empty_stock_name) {
                        const reprintModalEl = document.getElementById('reprintConfirmModal');
                        if (reprintModalEl) {
                            document.getElementById('reprintItemName').textContent = `${data.empty_stock_name}`;
                            const reprintModal = new bootstrap.Modal(reprintModalEl, { backdrop: 'static' }); // Prevent closing without pressing
                            reprintModal.show();
                            
                            const btn = document.getElementById('confirmReprintBtn');
                            btn.onclick = () => {
                                btn.disabled = true;
                                btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>In Coda...';
                                const createData = new FormData();
                                if (data.project_id) {
                                    createData.append('project_id', data.project_id);
                                }
                                createData.append('name', data.empty_stock_name);
                                createData.append('quantity', 1);
                                createData.append('priority', 'MEDIUM');
                                createData.append('status', 'TODO');
                                
                                fetch('/project/add/', {
                                    method: 'POST',
                                    body: createData,
                                    headers: { 
                                        'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value,
                                        'Accept': 'application/json'
                                    }
                                }).then(() => {
                                    window.location.reload();
                                }).catch(() => window.location.reload());
                            };
                            
                            // If they dismiss
                            const cancelBtn = document.getElementById('cancelReprintBtn');
                            cancelBtn.onclick = () => {
                                window.location.reload();
                            };
                        } else {
                            window.location.reload();
                        }
                    } else {
                        window.location.reload();
                    }
                } else {
                    alert(data.message || 'Errore durante la vendita');
                }
            })
            .catch(err => {
                console.error(err);
            });
        });
    }

    // Anche per il Sell Modal e Confirm Delete Modal vogliamo rilasciare il lock se chiusi direttamente
    if (sellModalEl) {
        sellModalEl.addEventListener('hidden.bs.modal', async function() {
            if (currentItemData && !isTransitioning) {
                await releaseLock('stock_item', currentItemData.id);
                htmx.trigger('body', 'refreshInventory');
            }
        });
    }
    if (confirmDeleteModalEl) {
        confirmDeleteModalEl.addEventListener('hidden.bs.modal', async function() {
            if (currentItemData && !isTransitioning) {
                await releaseLock('stock_item', currentItemData.id);
                htmx.trigger('body', 'refreshInventory');
            }
        });
    }
}

function updateNetPreview() {
    const priceInput = document.getElementById('sell_price');
    const qtyInput = document.getElementById('sell_quantity');
    const dateInput = document.getElementById('sell_date');
    const previewDiv = document.getElementById('sell_net_preview');
    const sellForm = document.getElementById('sellStockItemForm');
    if (!sellForm) return;
    const paySelect = sellForm.querySelector('[name="payment_method"]');
    
    if (!priceInput || !previewDiv || !paySelect) return;

    const unitPrice = parseFloat(priceInput.value.replace(',', '.'));
    const qty = qtyInput ? (parseFloat(qtyInput.value) || 1) : 1;
    const selectedOption = paySelect.options[paySelect.selectedIndex];
    const methodName = selectedOption ? selectedOption.text.trim() : '';
    const soldAt = dateInput ? dateInput.value : '';

    if (isNaN(unitPrice)) {
        previewDiv.textContent = '';
        return;
    }

    const totalGross = unitPrice * qty;
    const netTotal = window.calculateNetPrice(totalGross, methodName, soldAt);
    
    if (netTotal !== totalGross) {
        const feeAmount = (totalGross - netTotal).toFixed(2);
        if (qty > 1) {
            previewDiv.textContent = `Netto totale: ${netTotal.toFixed(2)}€ (-${feeAmount}€ commissioni su ${totalGross.toFixed(2)}€)`;
        } else {
            previewDiv.textContent = `Netto ricevuto: ${netTotal.toFixed(2)}€ (commissioni -${feeAmount}€)`;
        }
    } else {
        if (methodName.toLowerCase().includes('satispay business') && totalGross < 10) {
            previewDiv.textContent = `Nessuna commissione applicata (Satispay < 10€: 0%)`;
        } else {
            previewDiv.textContent = 'Nessuna commissione applicata';
        }
    }
}

// --- INIZIALIZZAZIONE DINAMICA (TABELLA HTMX) ---
function initInventoryBoard() {
    // Gestione click sulle righe della tabella (delegation o ri-aggancio)
    // Dato che HTMX ricarica il body, ri-agganciamo i listener alle nuove righe.
    document.querySelectorAll('#inventory-table-body tr[data-item-id]').forEach(row => {
        row.removeAttribute('data-bs-toggle');
        row.removeAttribute('data-bs-target');
        
        row.addEventListener('click', async function() {
            const itemId = this.dataset.itemId;
            
            // 1. Tenta di acquisire il LOCK
            const hasLock = await acquireLock('stock_item', itemId);
            if (!hasLock) return;

            // 2. Se ho il lock, inizio heartbeat
            startLockHeartbeat('stock_item', itemId);

            // 3. Carico i dati
            loadItemData(itemId);
        });
    });

    document.querySelectorAll('.stock-online-toggle-btn').forEach(btn => {
        btn.addEventListener('click', async function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (btn.disabled) return;
            btn.disabled = true;

            const itemId = btn.dataset.itemId;
            const csrfInput = document.querySelector('[name=csrfmiddlewaretoken]');
            const csrfToken = csrfInput ? csrfInput.value : (typeof getCookie === 'function' ? getCookie('csrftoken') : '');

            try {
                const res = await fetch(`/ajax/stock_item/${itemId}/toggle-online/`, {
                    method: 'POST',
                    headers: { 'X-CSRFToken': csrfToken }
                });
                const data = await res.json();
                if (!res.ok || data.status !== 'ok') {
                    const msg = data.message || 'Errore durante l\'aggiornamento dello stato online.';
                    if (typeof showToast === 'function') showToast(msg, 'danger');
                    else alert(msg);
                    return;
                }

                const isOnline = Boolean(data.is_listed_online);
                btn.classList.toggle('btn-info', isOnline);
                btn.classList.toggle('text-dark', isOnline);
                btn.classList.toggle('fw-semibold', isOnline);
                btn.classList.toggle('btn-outline-secondary', !isOnline);
                btn.classList.toggle('text-white-50', !isOnline);
                btn.setAttribute('aria-pressed', isOnline ? 'true' : 'false');
                btn.title = isOnline
                    ? 'In vendita online (clicca per rimuovere)'
                    : 'Non online (clicca per segnare come online)';
                btn.innerHTML = `<i class="bi bi-globe2 me-1"></i>${isOnline ? 'Online' : 'No'}`;

                if (typeof htmx !== 'undefined') {
                    htmx.trigger('body', 'refreshInventory');
                }
            } catch (err) {
                console.error('Errore toggle online:', err);
                const msg = 'Errore di comunicazione con il server.';
                if (typeof showToast === 'function') showToast(msg, 'danger');
                else alert(msg);
            } finally {
                btn.disabled = false;
            }
        });
    });
}

function loadItemData(itemId) {
    const form = document.getElementById('editStockItemForm');
    if (!form) return;
    form.action = `/ajax/stock_item/${itemId}/update/`;

    fetch(`/ajax/stock_item/${itemId}/details/`)
        .then(response => response.json())
        .then(data => {
            currentItemData = data;
            document.getElementById('editStockItemModalLabel').textContent = `Modifica: ${data.name}`;
            document.getElementById('itemProjectName').textContent = data.project_name || 'N/A';
            document.getElementById('itemProjectID').textContent = data.project_id || 'N/A';
            document.getElementById('itemStockID').textContent = data.custom_id ? `#${data.custom_id}` : 'N/A';
            
            form.querySelector('[name="name"]').value = data.name;
            form.querySelector('[name="quantity"]').value = data.quantity;
            form.querySelector('[name="suggested_price"]').value = data.suggested_price;
            form.querySelector('[name="status"]').value = data.status;
            const onlineCheckbox = form.querySelector('[name="is_listed_online"]');
            if (onlineCheckbox) onlineCheckbox.checked = Boolean(data.is_listed_online);
            
            document.getElementById('itemMaterialCost').textContent = `${parseFloat(data.production_cost_per_unit).toFixed(2)}€`;
            document.getElementById('itemLaborCost').textContent = `${parseFloat(data.labor_cost_unit_per_unit || data.labor_cost_per_unit).toFixed(2)}€`;

            const notesWrapper = document.getElementById('work-order-notes-wrapper');
            const notesTextarea = document.getElementById('id_work_order_notes');
            if (data.work_order_notes) {
                notesWrapper.style.display = 'block';
                notesTextarea.value = data.work_order_notes;
                notesTextarea.readOnly = true;
            } else {
                notesWrapper.style.display = 'none';
            }

            if (editModal) editModal.show();
        });
}

// --- EVENTI D'AVVIO ---
document.addEventListener('DOMContentLoaded', () => {
    initStaticModules();
    initInventoryBoard();
});

document.addEventListener('htmx:afterSettle', function(evt) {
    if (evt.detail.target.id === 'inventory-table-container') {
        initInventoryBoard();
    }
});

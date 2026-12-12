document.addEventListener('DOMContentLoaded', function() {
    let costs = { electricity_cost_kwh: 0.25, filaments: [], printers: [], raw_materials: [] };
    const AVG_PRINTER_WATTAGE = 150;
    const csrftoken = getCookie('csrftoken');

    const materialsContainer = document.getElementById('materials-container');
    const addMaterialBtn = document.getElementById('add-material-btn');
    const rowTemplate = document.getElementById('material-row-template');
    const rawMaterialsContainer = document.getElementById('raw-materials-container');
    const addRawMaterialBtn = document.getElementById('add-raw-material-btn');
    const rawMaterialRowTemplate = document.getElementById('raw-material-row-template');
    const quoteNameInput = document.getElementById('quoteName');
    const pieceQuantityInput = document.getElementById('pieceQuantity');
    const printerSelect = document.getElementById('printerSelect');
    const printDaysInput = document.getElementById('printDays');
    const printHoursInput = document.getElementById('printHours');
    const printMinutesInput = document.getElementById('printMinutes');
    const laborCostInput = document.getElementById('laborCost');
    const quoteNotesInput = document.getElementById('quoteNotes');
    const resultTitle = document.getElementById('result-title');
    const costBreakdown = document.getElementById('cost-breakdown');
    const totalCostEl = document.getElementById('total-cost');
    const suggestedPriceEl = document.getElementById('suggested-price');
    const unitPriceLabel = document.getElementById('unit-price-label');
    const saveQuoteBtn = document.getElementById('save-quote-btn');
    const createProjectBtn = document.getElementById('create-project-btn');
    const savedQuotesTable = document.getElementById('saved-quotes-table');

    const createProjectConfirmModalEl = document.getElementById('createProjectConfirmModal');
    const createProjectConfirmModal = new bootstrap.Modal(createProjectConfirmModalEl);
    const confirmCreateProjectBtn = document.getElementById('confirmCreateProjectBtn');
    const projectNameInModal = document.getElementById('projectNameInModal');

    const escapeHtml = (str) => {
        return String(str ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    };

    const getContrastYIQ = (hex) => {
        if (!hex) return 'white';
        const c = hex.substring(1);
        const rgb = parseInt(c, 16);
        const r = (rgb >> 16) & 0xff;
        const g = (rgb >> 8) & 0xff;
        const b = (rgb >> 0) & 0xff;
        const yiq = ((r * 299) + (g * 587) + (b * 114)) / 1000;
        return (yiq >= 128) ? 'black' : 'white';
    };

    function calculateAndDisplay() {
        const quantity = parseInt(pieceQuantityInput ? pieceQuantityInput.value : 1, 10) || 1;
        const days = parseFloat(printDaysInput.value) || 0;
        const hours = parseFloat(printHoursInput.value) || 0;
        const minutes = parseFloat(printMinutesInput.value) || 0;
        const singleHours = (days * 24) + hours + (minutes / 60);
        const totalHours = singleHours * quantity;

        let printerWattage = AVG_PRINTER_WATTAGE;
        let printerLabelInfo = "";
        if (printerSelect && printerSelect.value && costs.printers) {
            const selectedP = costs.printers.find(p => p.id == printerSelect.value);
            if (selectedP) {
                printerWattage = selectedP.power_consumption || AVG_PRINTER_WATTAGE;
                printerLabelInfo = ` (${selectedP.name} - ${printerWattage}W, `;
            }
        }
        if (!printerLabelInfo) {
            printerLabelInfo = ` (${printerWattage}W, `;
        }

        const electricityKwh = totalHours * (printerWattage / 1000);
        const electricityCost = electricityKwh * costs.electricity_cost_kwh;

        let totalMaterialCost = 0;
        let breakdownHtml = "";
        if (quantity > 1) {
            breakdownHtml += `<p class="d-flex justify-content-between mb-1"><span>Pezzi da Stampare</span> <span class="fw-bold text-white">${quantity}</span></p>`;
        }
        breakdownHtml += `<p class="d-flex justify-content-between mb-1"><span>Costo Elettricità <small class="text-muted">${printerLabelInfo}${electricityKwh.toFixed(2)} kWh)</small></span> <span>${electricityCost.toFixed(2)}€</span></p>`;

        materialsContainer.querySelectorAll('.material-row').forEach(row => {
            const selectElement = row.querySelector('select'); // Prende il select standard (ora gestito da TomSelect)
            const filamentId = selectElement.value;
            const singleGrams = parseFloat(row.querySelector('.grams-input').value) || 0;

            if (filamentId && singleGrams > 0) {
                const filament = costs.filaments.find(f => f.id == filamentId);
                if (filament) {
                    const totalGrams = singleGrams * quantity;
                    const materialCost = totalGrams * filament.cost_per_gram;
                    totalMaterialCost += materialCost;
                    const weightLabel = quantity > 1 ? `${totalGrams}g tot (${singleGrams}g/pz)` : `${singleGrams}g`;
                    breakdownHtml += `<p class="d-flex justify-content-between mb-1"><span>${escapeHtml(filament.name)} <small class="text-muted">(${weightLabel})</small></span> <span>${materialCost.toFixed(2)}€</span></p>`;
                }
            }
        });

        let totalRawMaterialCost = 0;
        if (rawMaterialsContainer) {
            rawMaterialsContainer.querySelectorAll('.raw-material-row').forEach(row => {
                const selectElement = row.querySelector('select');
                const rawMaterialId = selectElement ? selectElement.value : '';
                const singleQty = parseInt(row.querySelector('.raw-material-qty-input').value, 10) || 0;

                if (rawMaterialId && singleQty > 0) {
                    const rm = (costs.raw_materials || []).find(item => item.id == rawMaterialId);
                    if (rm) {
                        const totalQty = singleQty * quantity;
                        const rmCost = totalQty * rm.average_unit_cost;
                        totalRawMaterialCost += rmCost;
                        const qtyLabel = quantity > 1 ? `${totalQty} pz tot (${singleQty}/pz)` : `x${singleQty}`;
                        breakdownHtml += `<p class="d-flex justify-content-between mb-1"><span>${escapeHtml(rm.name)} <small class="text-muted">(${qtyLabel})</small></span> <span>${rmCost.toFixed(2)}€</span></p>`;
                    }
                }
            });
        }

        const singleLaborCost = parseFloat(laborCostInput.value) || 0;
        const totalLaborCost = singleLaborCost * quantity;
        if (totalLaborCost > 0) {
            const laborLabel = quantity > 1 ? `Manodopera (${singleLaborCost.toFixed(2)}€/pz)` : `Manodopera`;
            breakdownHtml += `<p class="d-flex justify-content-between mb-1"><span>${laborLabel}</span> <span>${totalLaborCost.toFixed(2)}€</span></p>`;
        }

        const totalProductionCost = electricityCost + totalMaterialCost + totalRawMaterialCost;
        const totalCost = totalProductionCost + totalLaborCost;

        let suggestedPrice = 0;
        let taxAmount = 0;
        let unitPrice = 0;

        if (totalProductionCost > 0 || totalLaborCost > 0) {
            const rawPrice = (totalProductionCost * 1.5) + (totalProductionCost * 9.2) / (totalProductionCost + 1.0) + totalLaborCost;
            const priceWithTax = (rawPrice / 0.95) * 1.20;
            suggestedPrice = Math.ceil(priceWithTax * 2) / 2;
            taxAmount = suggestedPrice * 0.05;
            unitPrice = suggestedPrice / quantity;
        }

        if (suggestedPrice > 0) {
            breakdownHtml += `<p class="d-flex justify-content-between mb-1 text-info"><span>Tasse (5% Forfettario)</span> <span>${taxAmount.toFixed(2)}€</span></p>`;
        }

        costBreakdown.innerHTML = breakdownHtml || '<p class="text-muted">Nessun costo da mostrare.</p>';
        totalCostEl.textContent = `${totalCost.toFixed(2)}€`;
        suggestedPriceEl.textContent = `${suggestedPrice.toFixed(2)}€`;

        if (unitPriceLabel) {
            unitPriceLabel.textContent = quantity > 1 ? `Prezzo unitario: ${unitPrice.toFixed(2)}€/pz` : `Prezzo unitario: ${suggestedPrice.toFixed(2)}€`;
        }

        const name = quoteNameInput.value.trim();
        resultTitle.textContent = name ? `Riepilogo Costi: ${name}` : 'Riepilogo Costi';
    }

    function addMaterialRow(usage = {}) {
        const newRow = rowTemplate.content.cloneNode(true).firstElementChild;
        const selectContainer = newRow.querySelector('.select-container');
        const gramsInput = newRow.querySelector('.grams-input');

        // Crea dinamicamente l'elemento SELECT
        const selectEl = document.createElement('select');
        selectEl.classList.add('form-select');
        selectEl.setAttribute('placeholder', 'Cerca codice, colore o materiale...');
        selectContainer.appendChild(selectEl);

        // Prepara le opzioni per Tom Select
        const options = costs.filaments.map(f => ({
            id: f.id,
            title: f.name,
            color_name: f.color_name || '',
            material: f.material || '',
            color_code: f.color_code || '',
            brand: f.brand || '',
            cost: f.cost_per_gram,
            color: f.color_hex,
            contrast: getContrastYIQ(f.color_hex)
        }));

        // Inizializza Tom Select
        const ts = new TomSelect(selectEl, {
            options: options,
            valueField: 'id',
            labelField: 'title',
            searchField: ['title', 'color_name', 'material', 'color_code', 'brand'],
            maxOptions: null,
            placeholder: 'Cerca codice, colore o materiale...',
            render: {
                option: function(data, escape) {
                    const colorLabel = data.color_name ? ` - ${escape(data.color_name)}` : '';
                    return `<div>
                        <span style="display:inline-block; width:10px; height:10px; border-radius:50%; background-color:${escape(data.color)}; margin-right:5px;"></span>
                        ${escape(data.title)}${colorLabel} (~${parseFloat(data.cost).toFixed(3)}€/g)
                    </div>`;
                },
                item: function(data, escape) {
                    return `<div title="${escape(data.color_name || '')}" style="background-color: ${escape(data.color)}; color: ${escape(data.contrast)}; border-radius: 99px; padding: 2px 10px; font-weight: 500;">
                        ${escape(data.title)}
                    </div>`;
                }
            },
            onChange: function(value) {
                calculateAndDisplay();
            }
        });

        // Imposta valore iniziale se presente
        if (usage.filament_id) {
            ts.setValue(usage.filament_id);
        }
        if (usage.grams) {
            gramsInput.value = usage.grams;
        }

        gramsInput.addEventListener('input', calculateAndDisplay);

        newRow.querySelector('.remove-row-btn').addEventListener('click', () => {
            ts.destroy(); // Pulisci l'istanza Tom Select
            newRow.remove();
            calculateAndDisplay();
        });

        materialsContainer.appendChild(newRow);
    }

    function addRawMaterialRow(usage = {}) {
        if (!rawMaterialsContainer || !rawMaterialRowTemplate) return;

        const newRow = rawMaterialRowTemplate.content.cloneNode(true).firstElementChild;
        const selectContainer = newRow.querySelector('.raw-material-select-container');
        const qtyInput = newRow.querySelector('.raw-material-qty-input');

        const selectEl = document.createElement('select');
        selectEl.classList.add('form-select');
        selectEl.setAttribute('placeholder', 'Cerca materia prima...');
        selectContainer.appendChild(selectEl);

        const options = (costs.raw_materials || []).map(rm => ({
            id: rm.id,
            name: rm.name,
            cost: rm.average_unit_cost,
            available: rm.available_quantity
        }));

        const ts = new TomSelect(selectEl, {
            options: options,
            valueField: 'id',
            labelField: 'name',
            searchField: ['name'],
            maxOptions: null,
            placeholder: 'Cerca materia prima...',
            render: {
                option: function(data, escape) {
                    return `<div>${escape(data.name)} <small class="text-muted">(~${parseFloat(data.cost).toFixed(2)}€/pz · disp: ${escape(String(data.available))})</small></div>`;
                },
                item: function(data, escape) {
                    return `<div>${escape(data.name)}</div>`;
                }
            },
            onChange: function() {
                calculateAndDisplay();
            }
        });

        if (usage.raw_material_id) {
            ts.setValue(usage.raw_material_id);
        }
        if (usage.quantity) {
            qtyInput.value = usage.quantity;
        }

        qtyInput.addEventListener('input', calculateAndDisplay);

        newRow.querySelector('.remove-raw-material-row-btn').addEventListener('click', () => {
            ts.destroy();
            newRow.remove();
            calculateAndDisplay();
        });

        rawMaterialsContainer.appendChild(newRow);
    }

    function getQuoteData() {
        const quoteName = quoteNameInput.value.trim();
        const days = parseInt(printDaysInput.value, 10) || 0;
        const hours = parseInt(printHoursInput.value, 10) || 0;
        const minutes = parseInt(printMinutesInput.value, 10) || 0;
        const labor = parseFloat(laborCostInput.value) || 0;

        if (!quoteName) {
            showToast('Inserisci un nome per il preventivo.', 'error');
            return null;
        }
        if (days === 0 && hours === 0 && minutes === 0) {
            showToast('Inserisci un tempo di stampa valido.', 'error');
            return null;
        }

        const materials = [];
        let hasInvalidMaterial = false;
        materialsContainer.querySelectorAll('.material-row').forEach(row => {
            // Con Tom Select, il valore è sull'elemento select originale (che è nascosto ma aggiornato)
            // O meglio, cerchiamo il select dentro .select-container
            const selectEl = row.querySelector('select');
            const filamentId = selectEl.value;
            const grams = row.querySelector('.grams-input').value;

            if (filamentId && grams && parseFloat(grams) > 0) {
                materials.push({
                    filament_id: filamentId,
                    grams: grams,
                });
            } else if (filamentId || (grams && parseFloat(grams) > 0)) {
                hasInvalidMaterial = true;
            }
        });

        if (materials.length === 0) {
            showToast('Aggiungi almeno un materiale con un peso valido.', 'error');
            return null;
        }
        if (hasInvalidMaterial) {
            showToast('Completa tutte le righe dei materiali o rimuovi quelle vuote.', 'error');
            return null;
        }

        const rawMaterialsMap = new Map();
        let hasInvalidRawMaterial = false;
        if (rawMaterialsContainer) {
            rawMaterialsContainer.querySelectorAll('.raw-material-row').forEach(row => {
                const selectEl = row.querySelector('select');
                const rawMaterialId = selectEl ? selectEl.value : '';
                const qtyRaw = row.querySelector('.raw-material-qty-input').value;
                const qty = parseInt(qtyRaw, 10);

                if (rawMaterialId) {
                    if (!Number.isFinite(qty) || qty <= 0) {
                        hasInvalidRawMaterial = true;
                    } else {
                        const key = String(rawMaterialId);
                        rawMaterialsMap.set(key, (rawMaterialsMap.get(key) || 0) + qty);
                    }
                }
            });
        }
        if (hasInvalidRawMaterial) {
            showToast('Inserisci una quantità valida per tutte le materie prime selezionate.', 'error');
            return null;
        }

        const rawMaterials = Array.from(rawMaterialsMap.entries()).map(([raw_material_id, qty]) => ({
            raw_material_id: raw_material_id,
            quantity: qty
        }));

        const quantity = parseInt(pieceQuantityInput ? pieceQuantityInput.value : 1, 10) || 1;
        return {
            name: quoteName,
            quantity: quantity,
            printer_id: printerSelect ? printerSelect.value : null,
            days: days,
            hours: hours,
            minutes: minutes,
            labor: labor,
            total_cost: parseFloat(totalCostEl.textContent.replace('€', '')),
            suggested_price: parseFloat(suggestedPriceEl.textContent.replace('€', '')),
            notes: quoteNotesInput ? quoteNotesInput.value.trim() : '',
            materials: materials,
            raw_materials: rawMaterials
        };
    }

    function initializeApp() {
        if (printerSelect && costs.printers && costs.printers.length > 0) {
            printerSelect.innerHTML = '<option value="">-- Seleziona Stampante (Default: 150W) --</option>';
            costs.printers.forEach(p => {
                const opt = document.createElement('option');
                opt.value = p.id;
                opt.textContent = `${p.name}${p.model ? ' (' + p.model + ')' : ''} - ${p.power_consumption}W`;
                printerSelect.appendChild(opt);
            });
            printerSelect.addEventListener('change', calculateAndDisplay);
        }

        addMaterialRow();
        calculateAndDisplay();

        addMaterialBtn.addEventListener('click', () => addMaterialRow());
        if (addRawMaterialBtn) {
            addRawMaterialBtn.addEventListener('click', () => addRawMaterialRow());
        }
        if (pieceQuantityInput) pieceQuantityInput.addEventListener('input', calculateAndDisplay);
        quoteNameInput.addEventListener('input', calculateAndDisplay);
        printDaysInput.addEventListener('input', calculateAndDisplay);
        printHoursInput.addEventListener('input', calculateAndDisplay);
        printMinutesInput.addEventListener('input', calculateAndDisplay);
        laborCostInput.addEventListener('input', calculateAndDisplay);

        saveQuoteBtn.addEventListener('click', function() {
            const quoteData = getQuoteData();
            if (!quoteData) return;

            const dataToSave = {
                name: quoteData.name,
                total_cost: quoteData.total_cost,
                details: quoteData
            };

            fetch("/quotes/save/", {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrftoken},
                body: JSON.stringify(dataToSave)
            }).then(res => {
                if (res.ok) {
                    showToast('Preventivo salvato!');
                    setTimeout(() => window.location.reload(), 1000);
                } else { showToast('Errore nel salvataggio.', 'error'); }
            });
        });

        createProjectBtn.addEventListener('click', function() {
            const quoteData = getQuoteData();
            if (!quoteData) return;

            projectNameInModal.textContent = quoteData.name;
            createProjectConfirmModal.show();
        });

        confirmCreateProjectBtn.addEventListener('click', function() {
            const quoteData = getQuoteData();
            if (!quoteData) return;

            createProjectConfirmModal.hide();

            fetch("/quotes/create_project/", {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrftoken},
                body: JSON.stringify(quoteData)
            }).then(res => res.json()).then(data => {
                if (data.status === 'ok') {
                    showToast('Progetto creato con successo!');
                    window.location.href = data.project_url;
                } else {
                    showToast(data.message || 'Errore nella creazione del progetto.', 'error');
                }
            }).catch(err => {
                showToast('Errore di comunicazione con il server.', 'error');
            });
        });

        savedQuotesTable.addEventListener('click', function(e) {
            const target = e.target;
            const row = target.closest('tr.saved-quote-row');
            if (!row) return;

            if (target.closest('.delete-quote-btn')) {
                e.stopPropagation();
                if (confirm('Sei sicuro di voler eliminare questo preventivo?')) {
                    const quoteId = target.closest('.delete-quote-btn').dataset.id;
                    fetch(`/quotes/${quoteId}/delete/`, { method: 'POST', headers: {'X-CSRFToken': csrftoken} })
                    .then(res => {
                        if (res.ok) {
                            row.remove();
                            showToast('Preventivo eliminato.');
                            if (savedQuotesTable.getElementsByTagName('tr').length === 0) {
                                savedQuotesTable.innerHTML = '<tr><td colspan="4" class="text-center text-muted py-4">Nessun preventivo salvato.</td></tr>';
                            }
                        } else {
                            showToast('Errore durante l\'eliminazione.', 'error');
                        }
                    });
                }
            } else {
                const quoteId = row.dataset.quoteId;
                fetch(`/quotes/${quoteId}/details/`)
                .then(res => res.json())
                .then(data => {
                    const details = data.details;
                    quoteNameInput.value = details.name || '';
                    if (pieceQuantityInput) pieceQuantityInput.value = details.quantity || 1;
                    if (printerSelect) printerSelect.value = details.printer_id || '';
                    printDaysInput.value = details.days || 0;
                    printHoursInput.value = details.hours || 0;
                    printMinutesInput.value = details.minutes || 0;
                    laborCostInput.value = details.labor || 0;
                    if (quoteNotesInput) quoteNotesInput.value = details.notes || '';

                    materialsContainer.querySelectorAll('select').forEach(sel => sel.tomselect?.destroy());
                    materialsContainer.innerHTML = '';
                    if(details.materials && details.materials.length > 0) {
                        details.materials.forEach(mat => addMaterialRow(mat));
                    } else {
                        addMaterialRow();
                    }

                    if (rawMaterialsContainer) {
                        rawMaterialsContainer.querySelectorAll('select').forEach(sel => sel.tomselect?.destroy());
                        rawMaterialsContainer.innerHTML = '';
                        if (details.raw_materials && details.raw_materials.length > 0) {
                            details.raw_materials.forEach(rm => addRawMaterialRow(rm));
                        }
                    }

                    setTimeout(() => {
                        calculateAndDisplay();
                        window.scrollTo({ top: 0, behavior: 'smooth' });
                    }, 50);

                }).catch(err => {
                    console.error("Failed to load quote details:", err);
                    showToast("Impossibile caricare i dati del preventivo.", "error");
                });
            }
        });
    }

    fetch("/api/costs/").then(res => res.json()).then(data => {
        costs = data;
        initializeApp();
    }).catch(err => {
        console.error("Could not load cost data:", err);
        costBreakdown.innerHTML = `<p class="text-danger">Errore nel caricamento dei dati iniziali.</p>`;
    });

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
});

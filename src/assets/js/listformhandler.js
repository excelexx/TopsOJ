function initializeListHandlers({ formId, listId, inputName, buttonId, inputId, capitalizeFirstChar = true }) {
    const [form, list, input, button] = [formId, listId, inputId, buttonId].map(id => document.getElementById(id));
    // A row submits its data-value when it has one, so server-rendered rows can
    // show a name, a kind badge and a member count without those words ending up
    // in the payload. Rows added here carry no data-value and fall back to text.
    const rowValue = li => (li.dataset.value ?? li.textContent).trim();
    const updateHiddenInput = () => form.appendChild(Object.assign(form.querySelector(`input[name="${inputName}[]"]`) || document.createElement('input'), {
        // Blank rows (the server-rendered empty-state placeholder) submit nothing.
        type: 'hidden', name: `${inputName}[]`, value: JSON.stringify([...list.children].map(rowValue).filter(Boolean))
    }));
    const removeRow = li => (li.remove(), updateHiddenInput());
    const addListItem = text => {
        const formatted = text.trim().replace(/^./, c => capitalizeFirstChar ? c.toUpperCase() : c);
        if (!formatted || [...list.children].some(li => rowValue(li) === formatted)) return alert(`Value already added or cannot be empty!`);
        const li = Object.assign(document.createElement('li'), {
            className: 'list-group-item d-flex justify-content-between align-items-center', textContent: formatted
        });
        list.querySelector('[data-empty]')?.remove();
        li.appendChild(buildRemoveButton(formatted, () => removeRow(li)));
        list.appendChild(li); input.value = ""; updateHiddenInput();
    };
    button.addEventListener("click", () => addListItem(input.value));
    input.addEventListener("keydown", e => e.key === "Enter" && (e.preventDefault(), button.click()));
    [...list.children].forEach(li =>
        li.querySelector('.lf-remove, img')?.addEventListener("click", () => removeRow(li))
    );
    updateHiddenInput();
}

// A real button rather than a bare <img>: the old markup could not be reached by
// keyboard, exposed no accessible name beyond alt="Remove" (identical on every
// row), and gave no focus ring.
function buildRemoveButton(label, onRemove) {
    const remove = Object.assign(document.createElement('button'), {
        type: 'button', className: 'btn btn-sm lf-remove', onclick: onRemove
    });
    remove.setAttribute('aria-label', `Remove ${label}`);
    remove.setAttribute('title', `Remove ${label}`);
    remove.appendChild(Object.assign(document.createElement('img'), {
        src: "../../assets/images/trash.svg", alt: "", className: "svg-brand lf-remove-icon"
    }));
    return remove;
}

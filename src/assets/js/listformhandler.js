function initializeListHandlers({ formId, listId, inputName, buttonId, inputId, capitalizeFirstChar = true }, capitalize=true) {
    const [form, list, input, button] = [formId, listId, inputId, buttonId].map(id => document.getElementById(id));
    const updateHiddenInput = () => form.appendChild(Object.assign(form.querySelector(`input[name="${inputName}[]"]`) || document.createElement('input'), {
        type: 'hidden', name: `${inputName}[]`, value: JSON.stringify([...list.children].map(li => li.textContent.trim()))
    }));
    const addListItem = text => {
        console.log(capitalize);
        if(capitalize){
            var formatted = text.trim().replace(/^./, c => c.toUpperCase());
        }
        else{
            var formatted = text.trim();
        }
        const formatted = text.trim().replace(/^./, c => capitalizeFirstChar ? c.toUpperCase() : c);
        if (!formatted || [...list.children].some(li => li.textContent.trim() === formatted)) return alert(`Value already added or cannot be empty!`);
        const li = Object.assign(document.createElement('li'), {
            className: 'list-group-item d-flex justify-content-between align-items-center', textContent: formatted
        });
        li.appendChild(Object.assign(document.createElement('img'), {
            src: "../../assets/images/trash.svg", style: "height:16px;width:16px;cursor:pointer;", alt: "Remove", className: "svg-brand",
            onclick: () => (li.remove(), updateHiddenInput())
        }));
        list.appendChild(li); input.value = ""; updateHiddenInput();
    };        
    button.addEventListener("click", () => addListItem(input.value));
    input.addEventListener("keydown", e => e.key === "Enter" && (e.preventDefault(), button.click()));
    [...list.children].forEach(li => 
        li.querySelector('img')?.addEventListener("click", () => (li.remove(), updateHiddenInput()))
    );
    updateHiddenInput();
}

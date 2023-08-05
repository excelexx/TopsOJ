function renderLatex() {
    const katex = document.querySelectorAll('span[class^="katex--"]');
    const len = katex.length;
    if (len > 0) {
        for(let i = len-1 ; i >= 0; i--) {
            let currElement = katex[i];
            let katexDefinition = currElement.textContent;
            try {
                let katexHTML = katex.renderToString(katexDefinition, {displayMode: currElement.className=="katex--display"});
                currElement.insertAdjacentHTML('beforebegin', katexHTML);
                currElement.remove();
            } catch(err) {
                alert(err);
            }
        }
    }
}
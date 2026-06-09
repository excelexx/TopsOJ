function updateSeeMoreVisibility(card, wrapper) {
    if (card.dataset.seeMoreExpanded === "true") {
        wrapper.classList.add("hidden");
        return;
    }
    // Show the link only when the card's content is actually clipped by its max-height.
    const clipped = card.scrollHeight > card.clientHeight + 1;
    wrapper.classList.toggle("hidden", !clipped);
}

function seeMore() {
    document.querySelectorAll(".see-more").forEach(link => {
        const wrapper = link.parentElement;
        const card = wrapper ? wrapper.parentElement : null;
        if (!wrapper || !card) {
            return;
        }

        if (!link.dataset.seeMoreBound) {
            link.dataset.seeMoreBound = "true";
            link.addEventListener("click", event => {
                event.preventDefault();
                card.style.maxHeight = "none";
                card.dataset.seeMoreExpanded = "true";
                wrapper.classList.add("hidden");
            });

            // Content height changes after the initial call (API-loaded markdown,
            // KaTeX rendering, images), so re-evaluate whenever sizes change.
            if (window.ResizeObserver) {
                const observer = new ResizeObserver(() => updateSeeMoreVisibility(card, wrapper));
                observer.observe(card);
                const content = card.querySelector(".smarkdown");
                if (content) {
                    observer.observe(content);
                }
            }
        }

        updateSeeMoreVisibility(card, wrapper);
    });
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", seeMore);
} else {
    seeMore();
}
window.addEventListener("load", seeMore);
window.addEventListener("resize", seeMore);

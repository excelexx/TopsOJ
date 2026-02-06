(function() {
    const overlay = document.getElementById('zen-onboarding');
    if (!overlay) {
        return;
    }

    const config = window.ZenOnboardingConfig || {};
    const queryParams = new URLSearchParams(window.location.search);
    const forceKey = 'zen_onboarding_force';
    const shouldForce = window.localStorage && window.localStorage.getItem(forceKey) === '1';
    const shouldShow = Boolean(config.shouldShow || shouldForce || queryParams.get('onboarding') === '1');

    if (!shouldShow) {
        return;
    }

    if (shouldForce && window.localStorage) {
        window.localStorage.removeItem(forceKey);
    }

    const steps = [
        {
            id: 'problem',
            target: '#zen-problem-area',
            title: 'Problem focus',
            body: 'Read the statement, review the tags, and keep your attention on the current prompt.',
        },
        {
            id: 'answer',
            target: '#zen-answer-form',
            title: 'Answer & submit',
            body: 'Type your answer and submit when you are ready. You can retry as needed.',
        },
        {
            id: 'next',
            target: '#zen-next',
            title: 'Next problem',
            body: 'Move on to the next prompt whenever you want a fresh challenge.',
        },
        {
            id: 'stats',
            target: '#zen-session-stats',
            title: 'Session stats',
            body: 'Track how many problems you have worked on and how many you have solved.',
        },
        {
            id: 'settings',
            target: '#zen-settings',
            title: 'Zen settings',
            body: 'Fine-tune your Zen preferences or replay this tutorial later.',
        },
    ];

    const highlight = overlay.querySelector('.zen-onboarding-highlight');
    const card = overlay.querySelector('.zen-onboarding-card');
    const title = overlay.querySelector('#zen-onboarding-title');
    const body = overlay.querySelector('#zen-onboarding-body');
    const stepLabel = overlay.querySelector('#zen-onboarding-step');
    const optOut = overlay.querySelector('#zen-onboarding-opt-out');
    const nextButton = overlay.querySelector('[data-action="next"]');
    const finishButton = overlay.querySelector('[data-action="finish"]');
    const skipButton = overlay.querySelector('[data-action="skip"]');

    let stepIndex = 0;
    let isActive = false;

    function getTarget() {
        const step = steps[stepIndex];
        if (!step) {
            return null;
        }
        return document.querySelector(step.target);
    }

    function clamp(value, min, max) {
        return Math.min(Math.max(value, min), max);
    }

    function positionHighlight() {
        if (!highlight || !card) {
            return;
        }
        const target = getTarget();
        if (!target) {
            highlight.style.opacity = '0';
            return;
        }
        const rect = target.getBoundingClientRect();
        const padding = 8;
        const top = clamp(rect.top - padding, 8, window.innerHeight - 40);
        const left = clamp(rect.left - padding, 8, window.innerWidth - 40);
        highlight.style.opacity = '1';
        highlight.style.top = `${top}px`;
        highlight.style.left = `${left}px`;
        highlight.style.width = `${Math.max(rect.width + padding * 2, 24)}px`;
        highlight.style.height = `${Math.max(rect.height + padding * 2, 24)}px`;

        const cardRect = card.getBoundingClientRect();
        const spaceBelow = window.innerHeight - rect.bottom;
        const preferBelow = spaceBelow > cardRect.height + 24;
        const cardTop = preferBelow
            ? rect.bottom + 16
            : rect.top - cardRect.height - 16;
        const cardLeft = clamp(rect.left, 16, window.innerWidth - cardRect.width - 16);
        card.style.top = `${clamp(cardTop, 16, window.innerHeight - cardRect.height - 16)}px`;
        card.style.left = `${cardLeft}px`;
    }

    function updateButtons() {
        if (stepIndex === steps.length - 1) {
            nextButton.hidden = true;
            finishButton.hidden = false;
        } else {
            nextButton.hidden = false;
            finishButton.hidden = true;
        }
    }

    function showStep(index) {
        stepIndex = clamp(index, 0, steps.length - 1);
        const step = steps[stepIndex];
        if (!step) {
            return;
        }
        stepLabel.textContent = `Step ${stepIndex + 1} of ${steps.length}`;
        title.textContent = step.title;
        body.textContent = step.body;
        updateButtons();
        requestAnimationFrame(positionHighlight);
    }

    function closeOverlay() {
        overlay.hidden = true;
        overlay.setAttribute('aria-hidden', 'true');
        isActive = false;
    }

    async function persistCompletion(completed) {
        if (!config.isAuthenticated) {
            return;
        }
        try {
            await fetch('/api/zen/onboarding', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': config.csrfToken || '',
                },
                body: JSON.stringify({ completed: Boolean(completed) }),
            });
        } catch (err) {
            console.error('Unable to persist Zen onboarding state', err);
        }
    }

    function handleSkip() {
        const shouldPersist = optOut && optOut.checked;
        if (shouldPersist) {
            persistCompletion(true);
        }
        closeOverlay();
    }

    function handleFinish() {
        persistCompletion(true);
        closeOverlay();
    }

    function handleNext() {
        if (stepIndex >= steps.length - 1) {
            handleFinish();
            return;
        }
        showStep(stepIndex + 1);
    }

    function handleKeydown(event) {
        if (!isActive) {
            return;
        }
        if (event.key === 'Escape') {
            handleSkip();
        }
        if (event.key === 'ArrowRight') {
            handleNext();
        }
    }

    nextButton.addEventListener('click', handleNext);
    finishButton.addEventListener('click', handleFinish);
    skipButton.addEventListener('click', handleSkip);
    window.addEventListener('resize', positionHighlight);
    window.addEventListener('scroll', positionHighlight, true);
    window.addEventListener('keydown', handleKeydown);

    overlay.hidden = false;
    overlay.setAttribute('aria-hidden', 'false');
    isActive = true;
    showStep(0);
})();
